"""Bounded process shutdown and cancellation of installer download workers."""
import os
import threading
import uuid
from utils.core.paths import get_user_data_dir
from utils.core.atomic_file import write_text_atomic

class ShutdownWatchdog:
    """A cleanup deadlock or unregistered executor must not keep the process alive."""
    def __init__(self,timeout=8.0,exit_process=os._exit):
        self.timeout=timeout;self.exit_process=exit_process
        self.requested=threading.Event();self.lock=threading.Lock();self.thread=None

    def request(self):
        self.requested.set()
        with self.lock:
            if self.thread is not None:return
            def enforce():
                # No logging, locks or cleanup here: any of them could be stuck.
                threading.Event().wait(self.timeout)
                self.exit_process(0)
            self.thread=threading.Thread(target=enforce,daemon=True,name='ShutdownDeadline')
            self.thread.start()

_watchdog=ShutdownWatchdog()

def shutdown_requested():return _watchdog.requested.is_set()

def download_stop_path():return get_user_data_dir()/'state/background-download-stop.txt'

def _stop_token(path):
    try:return path.read_text(encoding='utf-8')
    except OSError:return ''

def request_shutdown(state=None,signal_downloads=True):
    if state is not None:state.stop=True
    _watchdog.request()  # Arm before any I/O or potentially blocking cleanup.
    if signal_downloads:
        try:write_text_atomic(download_stop_path(),uuid.uuid4().hex)
        except OSError:pass

class BackgroundDownloadState:
    """Observe only quit requests made after this worker started, including across processes."""
    phase=None
    def __init__(self,path=None,started_at=None):
        self.path=path or download_stop_path();self.token=_stop_token(self.path)
        if started_at is not None:
            try:
                if self.path.stat().st_mtime>=started_at:self.token=""
            except OSError:pass
        self.finished=threading.Event()
    @property
    def stop(self):return _stop_token(self.path)!=self.token

    def watch_for_quit(self):
        def watch():
            while not self.finished.wait(.1):
                if self.stop:
                    request_shutdown(signal_downloads=False)
                    return
        thread=threading.Thread(target=watch,daemon=True,name='InstallerDownloadQuit')
        thread.start();return thread
