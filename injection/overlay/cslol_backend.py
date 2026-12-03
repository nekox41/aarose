"""Builds and serves overlays with the bundled CSLOL runner."""

from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
import psutil
import requests

from utils.core.logging import get_logger
from utils.core.paths import get_injection_dir, get_user_data_dir
from ..mods.fingerprint import mod_fingerprint
from ..game.reconnect import MATCH_PHASES, PHASE_URI, kill_game, reconnect_to_game

log = get_logger()

TOOLS = {
    "mod-tools.exe": "25fa57eb81ed308dcf8e3e2aba1e3981e1697c99752f879e84746d1d90b4cb44",
    "cslol-dll.dll": "4a009619c6dea691780b2f20cf17e08de478a78b3f11cd72759dd71c00ad1c90",
}
VERIFIED_GAME = "DAD988446EBEC0B76169BDFF58056AF2664D823FF63EEA87DF0DB0CE01F743FA"
WAD_HEADER_SIZE = 268


def tool_error(tools_dir: Path) -> str | None:
    """Returns the first missing or mismatched bundled tool."""
    for name, digest in TOOLS.items():
        try:
            if sha256((tools_dir / name).read_bytes()).hexdigest() == digest:
                continue
        except OSError:
            pass
        return name
    return None


@dataclass
class Scan:
    work: tempfile.TemporaryDirectory
    process: subprocess.Popen
    fingerprint: tuple
    ready: threading.Event = field(default_factory=threading.Event)
    ended: threading.Event = field(default_factory=threading.Event)
    cancelled: threading.Event = field(default_factory=threading.Event)
    stop_lock: threading.Lock = field(default_factory=threading.Lock)
    found: bool = False
    redirected: bool = False
    stop: object = None


class CslolOverlayManager:
    """Owns the staged scan and the scan handed to a game."""

    def __init__(self, tools_dir, mods_dir, game_dir, process_manager):
        self.tools_dir = Path(tools_dir)
        self.mods_dir = Path(mods_dir)
        self.game_dir = game_dir
        self.process_manager = process_manager
        self.last_injection_timing = None
        self._lock = threading.RLock()
        self._staging = False
        self._staged = None
        self._verified = None

    def _validate(self):
        if self.game_dir is None:
            raise RuntimeError("Configure the League game directory in Settings.")
        game = Path(self.game_dir) / "League of Legends.exe"
        stamp = game.stat()
        key = (game, stamp.st_size, stamp.st_mtime_ns)
        if self._verified != key:
            if sha256(game.read_bytes()).hexdigest() != VERIFIED_GAME:
                log.warning("[CSLOL] Game build SHA256 %s is unverified; attempting bundled CN patcher. In-game compatibility has not been confirmed.", sha256(game.read_bytes()).hexdigest())
            missing = tool_error(self.tools_dir)
            if missing:
                raise RuntimeError(f"Reinstall aarose. The bundled file is missing or changed: {missing}")
            self._verified = key

    @staticmethod
    def _fingerprint(folder, names):
        if not names or any(name != Path(name).name or name in ("", ".", "..") for name in names):
            raise ValueError("Invalid mod folder name")
        return tuple((name, mod_fingerprint(Path(folder) / name)) for name in names)

    @staticmethod
    def _restore_headers(overlay, game):
        count = 0
        for target in overlay.rglob("*.wad.client"):
            source = game / target.relative_to(overlay)
            with source.open("rb") as original, target.open("r+b") as generated:
                header = original.read(WAD_HEADER_SIZE)
                if len(header) != WAD_HEADER_SIZE or header[:2] != b"RW" or generated.read(4) != header[:4]:
                    raise ValueError(f"WAD header mismatch: {target.name}")
                generated.write(header[4:])
                count += 1
        if not count:
            raise ValueError("CSLOL did not build an overlay WAD")

    def _build(self, folder, names, overlay, timeout):
        self._validate()
        game = Path(self.game_dir)
        started = time.monotonic()
        result = subprocess.run(
            [str(self.tools_dir / "mod-tools.exe"), "mkoverlay", str(folder), str(overlay),
             f"--game:{game}", f"--mods:{'/'.join(names)}", "--noTFT", "--ignoreConflict"],
            cwd=self.tools_dir, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if result.returncode:
            detail = (result.stderr or result.stdout).strip()[-1800:]
            raise RuntimeError(f"CSLOL could not build the overlay: {detail}")
        self._restore_headers(overlay, game)
        self.last_injection_timing = {"import_duration": time.monotonic() - started, "timestamp": time.time()}

    @staticmethod
    def _stop(scan, cancelled=True):
        if cancelled:
            scan.cancelled.set()
        with scan.stop_lock:
            if not scan.process.stdin.closed:
                scan.process.stdin.close()
            if scan.process.poll() is None:
                try:
                    scan.process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    scan.process.terminate()
                    scan.process.wait(timeout=3)

    @staticmethod
    def _read_scan(scan, log_path):
        try:
            with log_path.open("a", encoding="utf-8") as output, scan.process.stdout as pipe:
                for line in pipe:
                    output.write(line)
                    output.flush()
                    log.info("[CSLOL] %s", line.rstrip())
                    if "Waiting for league match to start" in line:
                        scan.ready.set()
                        if scan.found:
                            scan.ended.set()
                            break
                    elif "Found League" in line:
                        scan.found = True
                    elif "Redirected WAD to:" in line:
                        scan.redirected = True
                    elif "Exit in process!" in line:
                        scan.ended.set()
                        break
        finally:
            scan.ended.set()
            CslolOverlayManager._stop(scan, cancelled=False)
            scan.work.cleanup()

    def _late_game(self, since):
        executable = Path(self.game_dir) / "League of Legends.exe"
        for process in psutil.process_iter(["name", "exe", "create_time"]):
            info = process.info
            if (info["name"] or "").lower() != executable.name.lower():
                continue
            if info["exe"] and Path(info["exe"]) == executable and (info["create_time"] or 0) >= since:
                return process
        return None

    def _start(self, folder, names, timeout, wanted, recover=False):
        key = self._fingerprint(folder, names)
        current = self._staged
        if current and not recover and current.fingerprint == key and not current.ended.is_set():
            return current
        if current:
            self._staged = None
            self._stop(current)
        if not wanted():
            return None

        root = get_injection_dir() / "cslol"
        root.mkdir(parents=True, exist_ok=True)
        work = tempfile.TemporaryDirectory(prefix="session-", dir=root)
        connection = None
        try:
            directory = Path(work.name)
            overlay = directory / "overlay"
            self._build(folder, names, overlay, timeout)
            if not wanted():
                work.cleanup()
                return None
            logs = get_user_data_dir() / "logs"
            logs.mkdir(parents=True, exist_ok=True)
            # An already-created game may have read its WAD before CSLOL can hook it.
            # Only restart the verified executable during the current launch window.
            game = self._late_game(time.time() - 60)
            if game is not None:
                if not recover:
                    work.cleanup()
                    return None
                from lcu.core.lcu_connection import LCUConnection
                client = LCUConnection()
                if client.ok:
                    try:
                        phase = client.session.get(client.base + PHASE_URI, timeout=3)
                        if phase.ok and phase.json() in MATCH_PHASES and wanted() and kill_game(game):
                            connection = client
                            log.info("[CSLOL] Restarting game PID %s after a late skin selection", game.pid)
                    except (requests.RequestException, ValueError) as error:
                        log.warning("[CSLOL] Could not confirm match phase for restart: %s", error)
            if recover:
                from ..game.download_gate import gate
                held = gate.take()
                if held is not None:
                    connection = held
            process = subprocess.Popen(
                [str(self.tools_dir / "mod-tools.exe"), "runoverlay", str(overlay),
                 str(directory / "runoverlay.config"), f"--game:{self.game_dir}", "--opts:configless"],
                cwd=self.tools_dir, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace", creationflags=subprocess.CREATE_NO_WINDOW,
            )
        except BaseException:
            work.cleanup()
            if connection is not None:
                reconnect_to_game(connection, stopped=lambda: not wanted())
            raise
        scan = Scan(work, process, key)
        scan.stop = lambda: self._stop(scan)
        threading.Thread(target=self._read_scan, args=(scan, logs / f"cslol-{process.pid}.log"),
                         daemon=True, name="CSLOL status").start()
        deadline = time.monotonic() + 8
        while not scan.ready.wait(0.1):
            if scan.ended.is_set() or time.monotonic() >= deadline or not wanted():
                self._stop(scan)
                if connection is not None:
                    reconnect_to_game(connection, stopped=lambda: not wanted())
                return None
        if connection is not None and not reconnect_to_game(connection, stopped=lambda: not wanted()):
            self._stop(scan)
            return None
        return scan if not scan.ended.is_set() else None

    def start_patcher_early(self):
        """Starts are deferred until a selected mod has a WAD to serve."""

    def open_staging(self):
        self._staging = True

    def close_staging(self):
        self._staging = False

    def discard_early_patcher(self):
        self.close_staging()
        with self._lock:
            scan, self._staged = self._staged, None
            if scan:
                self._stop(scan)

    def pack_mods(self, folder_dir, mod_names):
        """Returns no archives because mod-tools reads the extracted folders."""
        return {}

    def stage_mods(self, folder_dir, mod_names, still_wanted=lambda: True, archives=None, selected_at=None):
        with self._lock:
            if not self._staging or not still_wanted():
                return False
            self._staged = self._start(folder_dir, mod_names, 120, still_wanted)
            return self._staged is not None

    def mk_run_overlay(self, mod_names, timeout=120, stop_callback=None):
        self.close_staging()
        self.process_manager.stopped_by_rose = False
        self.process_manager.stopped_by_user = False

        def wanted():
            return not (self.process_manager.stopped_by_rose or self.process_manager.stopped_by_user)

        try:
            with self._lock:
                scan = self._start(self.mods_dir, mod_names, timeout, wanted, recover=True)
                self._staged = None
                if not scan:
                    return 1 if wanted() else 0
                self.process_manager.set_session_stopper(scan.stop)
            try:
                while not scan.ended.wait(0.2):
                    if not wanted() or (not scan.found and stop_callback and stop_callback()):
                        self._stop(scan)
                        break
                return 0 if scan.cancelled.is_set() or scan.redirected else 1
            finally:
                self.process_manager.clear_session_stopper(scan.stop)
                self._stop(scan, cancelled=False)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            log.error("[CSLOL] %s", error)
            return 1

    def mk_overlay_only(self, mod_names, timeout=60):
        try:
            with tempfile.TemporaryDirectory() as directory:
                self._fingerprint(self.mods_dir, mod_names)
                self._build(self.mods_dir, mod_names, Path(directory) / "overlay", timeout)
            return 0
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            log.error("[CSLOL] %s", error)
            return 1

