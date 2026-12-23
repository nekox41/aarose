"""Bounded on-demand skin downloads and count-limited archive cache."""
import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path

import requests
from config import get_config_option, get_config_float
from utils.core.paths import get_skins_dir
from utils.core.atomic_file import atomic_write
from utils.core.logging import get_logger
from utils.download.skin_sync import SkinSync, Manifest, blob_sha, RAW_BASE

log = get_logger()


from utils.download.network_route import RoutedSession


class BudgetSession(RoutedSession):
    def get(self, url, **kwargs):
        if self.deadline is not None:
            remaining = self.deadline-time.monotonic()
            if remaining<=0:raise requests.Timeout('Download time limit reached')
            kwargs['timeout']=(min(3,remaining),min(1,remaining))
        return super().get(url,**kwargs)


def network_session():
    return BudgetSession()


def wait_limit():
    return max(1, min(120, get_config_float('Downloads', 'wait_seconds', 15)))


def network_warning(tray, message):
    if tray and getattr(tray,'icon',None):
        tray.icon.notify(message,'aarose downloads')
    else:
        from utils.system.admin_utils import show_message_box_threaded
        show_message_box_threaded(message,'aarose 下载提示',0x30)


class SkinCache:
    def __init__(self):
        self.lock = threading.RLock()
        self.manifest = None
        self.protected = {}
        self.rate = None
        self.sample_seconds = None
        self.estimate_seconds = None
        self.last_node = None
        self._event_callback = None
        self.failures = {}
        self.transfers = threading.BoundedSemaphore(4)

    def set_event_callback(self, callback):
        self._event_callback = callback

    def _emit_event(self, **event):
        callback = self._event_callback
        if callback is None:
            return
        try:
            callback(**event)
        except Exception:
            log.debug('[DOWNLOAD] Event callback failed', exc_info=True)

    def sync(self):
        from utils.download.repo_downloader import RepoDownloader
        downloader = RepoDownloader()
        sync = SkinSync(downloader._resolve_local_path, [], get_skins_dir())
        sync._local.session = network_session()
        return sync

    def listing(self, refresh=False, deadline=None):
        with self.lock:
            if self.manifest is not None and not refresh:
                return self.manifest
            sync = self.sync()
            if not refresh:
                cached = sync._read_manifest_copy()
                if cached is not None:
                    self.manifest = cached
                    return cached
            sync._local.session.deadline = deadline or time.monotonic()+wait_limit()
            chosen_session=sync._local.session
            done=threading.Event();results=[]
            def read_listing():
                sync._local.session=chosen_session
                try:results.append(sync.fetch_manifest(sync._load_state()))
                except Exception:results.append(None)
                finally:
                    chosen_session.close()
                    done.set()
            threading.Thread(target=read_listing,daemon=True,name='SkinManifestFetch').start()
            # The worker owns the session; thread-local storage is intentionally
            # initialized there rather than shared through SkinSync._local.
            if not done.wait(max(0,sync._local.session.deadline-time.monotonic())):
                manifest=None
            else:
                manifest=results[0] if results else None
            if manifest is None:
                manifest = sync._read_manifest_copy()
            if manifest is None:
                raise RuntimeError('Skin manifest unavailable; please check your network connection or try again later')
            self.manifest = manifest
            return manifest

    def fetch(self, manifest, path, target, deadline):
        sha, size = manifest.files[path]
        target.parent.mkdir(parents=True, exist_ok=True)
        remaining = deadline-time.monotonic()
        if remaining <= 0: raise TimeoutError('Skin download exceeded waiting limit')
        # Pin to the manifest commit. Never silently accept different main content.
        url = f'{RAW_BASE}/{manifest.commit or "main"}/{requests.utils.quote(path)}'
        session = network_session()
        session.deadline=deadline
        try:
            for attempt in range(3):
                remaining=deadline-time.monotonic()
                if remaining<=0:raise TimeoutError("Skin download waiting limit reached")
                response=None
                try:
                    with session.get(url, stream=True, timeout=(min(3, remaining), min(1, remaining))) as response:
                        node = getattr(response, 'aarose_accelerator_node', None)
                        if node:
                            self.last_node = node
                        response.raise_for_status()
                        digest = hashlib.sha1(b'blob %d\0' % size)
                        received = 0
                        with atomic_write(target, 'wb', durable=False) as output:
                            for chunk in response.iter_content(65536):
                                if time.monotonic() >= deadline: raise TimeoutError('Skin download exceeded waiting limit')
                                if chunk:
                                    received += len(chunk)
                                    if received > size: raise ValueError('Skin size mismatch')
                                    digest.update(chunk)
                                    output.write(chunk)
                            if time.monotonic() >= deadline: raise TimeoutError("Skin download waiting limit reached")
                            if received != size or digest.hexdigest() != sha:
                                raise ValueError('Skin checksum mismatch')
                    return
                except (requests.RequestException,ValueError):
                    if response is None or not hasattr(session,'reject_response') or not session.reject_response(response) or attempt==2 or time.monotonic()>=deadline:raise
        finally:
            session.close()

    def transfer(self, manifest, path, target, deadline):
        # DNS/socket calls cannot always be interrupted by requests' read timeout.
        # Bound the caller's wait as well; late workers cannot commit expired data.
        remaining=deadline-time.monotonic()
        if remaining<=0 or not self.transfers.acquire(timeout=max(0,remaining)):
            raise TimeoutError('Skin download waiting limit reached')
        done=threading.Event();errors=[]
        def work():
            try:self.fetch(manifest,path,target,deadline)
            except Exception as error:errors.append(error)
            finally:
                self.transfers.release();done.set()
        threading.Thread(target=work,daemon=True,name='BoundedSkinTransfer').start()
        if not done.wait(max(0,deadline-time.monotonic())):
            raise TimeoutError('Skin download waiting limit reached')
        if errors:
            raise RuntimeError('Skin transfer failed; check network connection or checksum') from None

    def ensure(self, identifier):
        deadline = time.monotonic()+wait_limit()
        if not self.lock.acquire(timeout=wait_limit()):
            raise TimeoutError('Another skin download is still running')
        try:
            failed = self.failures.get(str(identifier), 0)
            if time.monotonic()-failed < 5:
                raise TimeoutError("Previous attempt failed; avoiding an immediate duplicate download")
            manifest = self.listing(deadline=deadline)
            if time.monotonic() >= deadline: raise TimeoutError('Skin listing exceeded waiting limit')
            matches = [path for path in manifest.files if path.startswith('skins/') and Path(path).stem == str(identifier) and Path(path).suffix.lower() in ('.zip', '.fantome')]
            if len(matches) != 1:
                raise RuntimeError(f'Skin {identifier} has no unique archive in the manifest')
            path = matches[0]
            from utils.download.repo_downloader import RepoDownloader
            target = RepoDownloader()._resolve_local_path(path)
            if target is None: raise ValueError('Unsafe skin path')
            if not target.is_file() or blob_sha(target) != manifest.files[path][0]:
                transfer_started = time.monotonic()
                self._emit_event(status="downloading", skin_id=str(identifier))
                try:
                    self.transfer(manifest, path, target, deadline)
                except Exception as err:
                    self._emit_event(status="failed", skin_id=str(identifier), error=str(err))
                    raise
                elapsed = time.monotonic() - transfer_started
                self._emit_event(
                    status="downloaded",
                    skin_id=str(identifier),
                    elapsed_s=round(elapsed, 2),
                    node=self.last_node or "",
                )
            os.utime(target, None)
            self.protected[target.resolve()] = time.monotonic()+120
            self.trim()
            return target
        except (OSError, ValueError, requests.RequestException, RuntimeError):
            self.failures[str(identifier)] = time.monotonic()
            raise
        finally:
            self.lock.release()

    def trim(self):
        with self.lock:
            root=get_skins_dir().resolve()
            limit=max(1,min(10000,int(get_config_float('Downloads','cache_count',100))))
            files=[]
            for path in root.rglob('*'):
                if path.suffix.lower() not in ('.zip','.fantome') or not path.is_file(): continue
                if path.is_symlink() or not path.resolve().is_relative_to(root): continue
                files.append(path)
            files.sort(key=lambda path:path.stat().st_mtime_ns)
            excess=len(files)-limit
            for path in files:
                if excess<=0: break
                if self.protected.get(path.resolve(),0)>time.monotonic(): continue
                try:
                    path.unlink();excess-=1
                except OSError:
                    log.warning('[CACHE] Could not remove an old cached archive')

    def release(self, path):
        with self.lock:
            if self.protected.pop(Path(path).resolve(),None) is not None:
                self.trim()

    def initialize(self, tray=None, notify=True):
        self.rate=None
        manifest=self.listing(refresh=True)
        # Only shared metadata is updated on startup. Archives remain on demand.
        deadline=time.monotonic()+wait_limit()
        from utils.download.repo_downloader import RepoDownloader
        downloader=RepoDownloader()
        for path,(sha,size) in manifest.files.items():
            if not path.startswith('resources/'): continue
            target=downloader._resolve_local_path(path)
            if target and (not target.exists() or blob_sha(target)!=sha):
                self.transfer(manifest,path,target,deadline)
        self.trim()
        # Measure one real skin through the configured route; it becomes cache.
        candidates=[(path,size) for path,(_,size) in manifest.files.items() if path.startswith('skins/') and Path(path).suffix.lower() in ('.zip','.fantome') and size>0]
        if candidates:
            path,size=min(candidates,key=lambda item:item[1])
            sync=self.sync();target=sync.resolve(path)
            started=time.monotonic()
            try:
                self.transfer(manifest,path,target,started+wait_limit())
                self.sample_seconds=time.monotonic()-started
                self.rate=size/max(.001,self.sample_seconds)
                typical=sorted(size for _,size in candidates)[len(candidates)//2]
                estimated=typical/self.rate
                self.estimate_seconds=estimated
                log.info('[DOWNLOAD] Test skin %.2fs; median-size estimate %.2fs (estimate only)',time.monotonic()-started,estimated)
                if estimated>wait_limit() and notify:
                    network_warning(tray,'预计下载时间超过等待上限。请检查网络连接或稍后重试。')
            except (OSError,requests.RequestException,ValueError,RuntimeError):
                if notify: network_warning(tray,'GitHub 皮肤测速失败或超时。请检查网络连接或稍后重试。')
            self.trim()
        return True

    def speed_test(self) -> dict:
        """Reset node cooldowns and run a real manifest + smallest-skin speed test."""
        from utils.download.network_route import _pool
        _pool.reset_failures()
        self.rate = None
        self.sample_seconds = None
        self.estimate_seconds = None
        try:
            self.initialize(notify=False)
            if self.rate and self.sample_seconds is not None and self.estimate_seconds is not None:
                limit = wait_limit()
                return {
                    "ok": True,
                    "node": self.last_node or "",
                    "sampleSeconds": round(self.sample_seconds, 2),
                    "estimateSeconds": round(self.estimate_seconds, 2),
                    "rateBytesPerSec": int(self.rate),
                    "waitSeconds": limit,
                    "withinLimit": bool(self.estimate_seconds <= limit),
                }
        except Exception:
            log.warning('[DOWNLOAD] Client speed test failed', exc_info=True)
        return {"ok": False, "error": "测速失败或超时，请检查网络连接后重试。"}


cache = SkinCache()
