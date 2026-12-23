"""GitHub download routing: jsDelivr multi-edge CDN + parallel accelerator node pool."""
import concurrent.futures
import json
import os
import re
import threading
import time
from typing import List, Optional
from urllib.parse import urlsplit

import requests
from config import APP_USER_AGENT, get_config_float
from utils.core.atomic_file import write_text_atomic
from utils.core.paths import get_assets_dir, get_user_data_dir

GITHUB_HOSTS = frozenset({
    'github.com',
    'api.github.com',
    'raw.githubusercontent.com',
    'gist.githubusercontent.com',
    'codeload.github.com',
    'objects.githubusercontent.com',
    'release-assets.githubusercontent.com',
})

JSDELIVR_HOSTS = (
    'fastly.jsdelivr.net',
    'gcore.jsdelivr.net',
    'testingcf.jsdelivr.net',
)

BATCH_SIZE = 5
MAX_BATCHES = 3
_HOST_RE = re.compile(r'^[a-z0-9.-]+\.[a-z0-9-]+$')


def _valid_hosts(items) -> List[str]:
    if not isinstance(items, list):
        return []
    return [h for h in items if isinstance(h, str) and _HOST_RE.fullmatch(h)]


def to_jsdelivr_url(url: str, cdn_host: str) -> Optional[str]:
    """Rewrite a raw.githubusercontent.com URL to a jsDelivr CDN URL.

    Skips hashes.game.txt shards (exceed jsDelivr's 20 MB per-file limit).
    """
    parsed = urlsplit(url)
    if parsed.scheme != 'https' or parsed.hostname != 'raw.githubusercontent.com':
        return None
    if 'hashes.game.txt' in parsed.path.lower():
        return None
    parts = parsed.path.lstrip('/').split('/')
    if len(parts) < 4:
        return None
    owner, repo, ref = parts[0], parts[1], parts[2]
    rest = '/'.join(parts[3:])
    if not owner or not repo or not ref or not rest:
        return None
    return f'https://{cdn_host}/gh/{owner}/{repo}@{ref}/{rest}'


def _is_bad_response(response, allow_redirects: bool = True) -> bool:
    official_redirect = (
        urlsplit(response.url or '').hostname in GITHUB_HOSTS and allow_redirects
    )
    html = (
        response.status_code == 200
        and 'text/html' in response.headers.get('Content-Type', '').lower()
    )
    return (
        official_redirect
        or response.status_code in (401, 403, 404, 408, 429)
        or response.status_code >= 500
        or html
    )


class NodePool:
    def __init__(self, nodes=None, path=None, priority_nodes=None):
        self.nodes = list(nodes) if nodes is not None else None
        self.priority_nodes = list(priority_nodes) if priority_nodes is not None else []
        self.path = path
        self.preferred = {}
        self.failed = {}
        self.lock = threading.RLock()
        self.loaded = False
        self._refreshing = False

    def _cache_path(self):
        return get_user_data_dir() / 'state/github-accelerator-nodes-cache.json'

    def _load(self):
        if self.loaded:
            return
        if self.nodes is None:
            data = json.loads(
                (get_assets_dir() / 'github-accelerator-nodes.json').read_text(encoding='utf-8')
            )
            self.priority_nodes = _valid_hosts(data.get('priority_nodes'))
            base_nodes = _valid_hosts(data.get('nodes'))
            cached_nodes = []
            try:
                cache_data = json.loads(self._cache_path().read_text(encoding='utf-8'))
                cached_nodes = _valid_hosts(cache_data.get('nodes'))
            except (OSError, ValueError, TypeError):
                pass
            self.nodes = list(dict.fromkeys(self.priority_nodes + base_nodes + cached_nodes))
        self.path = self.path or get_user_data_dir() / 'state/github-accelerator.json'
        try:
            data = json.loads(self.path.read_text(encoding='utf-8'))
            if time.time() - float(data.get('updated', 0)) < 86400:
                allowed = set(GITHUB_HOSTS) | {'jsdelivr'}
                known = set(self.nodes) | set(self.priority_nodes) | set(JSDELIVR_HOSTS)
                self.preferred = {
                    host: node
                    for host, node in data.get('preferred', {}).items()
                    if host in allowed and node in known
                }
        except (OSError, ValueError, TypeError):
            pass
        self.loaded = True

    def _env_mirror(self) -> Optional[str]:
        mirror = (os.environ.get('AAROSE_GITHUB_MIRROR_HOST') or '').strip().lower()
        return mirror if mirror and _HOST_RE.fullmatch(mirror) else None

    def candidates(self, host: str) -> List[str]:
        with self.lock:
            self._load()
            now = time.monotonic()
            env_mirror = self._env_mirror()
            ordered = list(dict.fromkeys(
                ([env_mirror] if env_mirror else [])
                + ([self.preferred.get(host)] if self.preferred.get(host) else [])
                + self.priority_nodes
                + self.nodes
            ))
            return [node for node in ordered if node and self.failed.get((host, node), 0) < now]

    def jsdelivr_candidates(self) -> List[str]:
        with self.lock:
            self._load()
            now = time.monotonic()
            pref = self.preferred.get('jsdelivr')
            ordered = list(dict.fromkeys(([pref] if pref else []) + list(JSDELIVR_HOSTS)))
            return [node for node in ordered if node and self.failed.get(('jsdelivr', node), 0) < now]

    def reset_failures(self):
        with self.lock:
            self.failed.clear()

    def reject(self, host: str, node: str):
        with self.lock:
            self._load()
            self.failed[host, node] = time.monotonic() + 300
            if self.preferred.get(host) == node:
                self.preferred.pop(host, None)

    def success(self, host: str, node: str):
        with self.lock:
            self._load()
            if self.preferred.get(host) == node:
                return
            self.preferred[host] = node
            try:
                write_text_atomic(
                    self.path,
                    json.dumps({'updated': time.time(), 'preferred': self.preferred}),
                )
            except OSError:
                pass

    def refresh_node_catalog_async(self, url: str):
        """Non-blocking background refresh of the node catalog with a 24h cooldown."""
        if not url:
            return
        with self.lock:
            if self._refreshing:
                return
            cache_path = self._cache_path()
            try:
                existing = json.loads(cache_path.read_text(encoding='utf-8'))
                if time.time() - float(existing.get('updated', 0)) < 86400:
                    return
            except (OSError, ValueError, TypeError):
                pass
            self._refreshing = True

        def _worker():
            try:
                with requests.Session() as s:
                    s.trust_env = False
                    s.headers['User-Agent'] = APP_USER_AGENT
                    r = s.get(url, timeout=(3, 5))
                    r.raise_for_status()
                    data = r.json()
                    nodes = _valid_hosts(data.get('nodes') if isinstance(data, dict) else data)
                    if nodes:
                        write_text_atomic(
                            cache_path,
                            json.dumps({'updated': time.time(), 'nodes': nodes}),
                        )
            except Exception:
                pass
            finally:
                with self.lock:
                    self._refreshing = False

        threading.Thread(target=_worker, daemon=True, name='NodeCatalogRefresh').start()


_pool = NodePool()


class RoutedSession(requests.Session):
    def __init__(self):
        super().__init__()
        self.deadline = None
        self.trust_env = False  # Never inherit OS/environment proxies implicitly.
        self.headers['User-Agent'] = APP_USER_AGENT
        self.accelerator_node = None

    def _try_single(self, method, target_url, origin_host, node, deadline, kwargs, connect_cap=3.0):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None, None
        route = dict(kwargs)
        requested = route.get('timeout') or (connect_cap, 5)
        if isinstance(requested, (int, float)):
            requested = (requested, requested)
        route['timeout'] = (
            min(requested[0] or connect_cap, connect_cap, remaining),
            min(requested[1] or 5, 5, remaining),
        )
        try:
            response = super().request(method, target_url, **route)
        except requests.RequestException:
            _pool.reject(origin_host, node)
            return None, None
        response.aarose_accelerator_node = node
        response.aarose_origin_host = origin_host
        allow_redirects = kwargs.get('allow_redirects', True)
        if _is_bad_response(response, allow_redirects=allow_redirects):
            _pool.reject(origin_host, node)
            return None, response
        return response, None

    def request(self, method, url, **kwargs):
        parsed = urlsplit(url)
        host = parsed.hostname
        headers = requests.structures.CaseInsensitiveDict(self.headers)
        headers.update(kwargs.get('headers') or {})
        public = (
            not self.auth
            and not kwargs.get('auth')
            and not parsed.username
            and not headers.get('Authorization')
            and not headers.get('Cookie')
            and not kwargs.get('cookies')
        )
        if (
            host not in GITHUB_HOSTS
            or method.upper() not in ('GET', 'HEAD')
            or not public
            or kwargs.get('proxies')
        ):
            return super().request(method, url, **kwargs)
        if parsed.scheme != 'https':
            raise ValueError('GitHub acceleration requires HTTPS')

        deadline = self.deadline or (
            time.monotonic() + max(1, min(120, get_config_float('Downloads', 'wait_seconds', 15)))
        )
        final_response = None

        # Priority 1: jsDelivr multi-edge CDN for raw.githubusercontent.com (skip hashes.game.txt)
        if to_jsdelivr_url(url, JSDELIVR_HOSTS[0]) is not None:
            for cdn_host in _pool.jsdelivr_candidates():
                if deadline - time.monotonic() <= 0:
                    break
                cdn_url = to_jsdelivr_url(url, cdn_host)
                ok_resp, bad_resp = self._try_single(
                    method, cdn_url, 'jsdelivr', cdn_host, deadline, kwargs, connect_cap=2.5
                )
                if ok_resp is not None:
                    if final_response is not None:
                        final_response.close()
                    self.accelerator_node = cdn_host
                    _pool.success('jsdelivr', cdn_host)
                    return ok_resp
                if bad_resp is not None:
                    if final_response is not None:
                        final_response.close()
                    final_response = bad_resp

        # Priority 2: Accelerator node pool (hot path first, then concurrent batches of 5)
        candidates = _pool.candidates(host)
        if candidates:
            with _pool.lock:
                pref = _pool.preferred.get(host)
            if pref and pref in candidates and deadline - time.monotonic() > 0:
                candidates.remove(pref)
                ok_resp, bad_resp = self._try_single(
                    method, 'https://' + pref + '/' + url, host, pref, deadline, kwargs
                )
                if ok_resp is not None:
                    if final_response is not None:
                        final_response.close()
                    self.accelerator_node = pref
                    _pool.success(host, pref)
                    return ok_resp
                if bad_resp is not None:
                    if final_response is not None:
                        final_response.close()
                    final_response = bad_resp

            for batch_idx in range(MAX_BATCHES):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                batch = candidates[batch_idx * BATCH_SIZE:(batch_idx + 1) * BATCH_SIZE]
                if not batch:
                    break
                winner = None
                executor = concurrent.futures.ThreadPoolExecutor(max_workers=len(batch))
                try:
                    futures = {
                        executor.submit(
                            self._try_single,
                            method,
                            'https://' + node + '/' + url,
                            host,
                            node,
                            deadline,
                            kwargs,
                        ): node
                        for node in batch
                    }
                    for fut in concurrent.futures.as_completed(futures, timeout=max(0.01, remaining)):
                        ok_resp, bad_resp = fut.result()
                        if ok_resp is not None:
                            if winner is None:
                                winner = ok_resp
                            else:
                                ok_resp.close()
                        elif bad_resp is not None:
                            if final_response is not None:
                                final_response.close()
                            final_response = bad_resp
                    if winner is not None:
                        break
                except concurrent.futures.TimeoutError:
                    pass
                finally:
                    executor.shutdown(wait=False, cancel_futures=True)
                if winner is not None:
                    break

            if winner is not None:
                if final_response is not None:
                    final_response.close()
                self.accelerator_node = winner.aarose_accelerator_node
                _pool.success(host, winner.aarose_accelerator_node)
                return winner

        if final_response is not None:
            # A real 404 must remain distinguishable from a network failure.
            if final_response.status_code == 404:
                return final_response
            final_response.close()
        raise requests.ConnectionError('GitHub 加速节点不可用，请检查网络连接或稍后重试。')

    def reject_response(self, response):
        node = getattr(response, 'aarose_accelerator_node', None)
        host = getattr(response, 'aarose_origin_host', None)
        if node and host:
            _pool.reject(host, node)
        return bool(node and host)


def create_network_session():
    return RoutedSession()
