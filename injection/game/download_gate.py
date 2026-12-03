"""Bounded game-start guard while the final selection is prepared."""
import threading
import time
from pathlib import Path
import psutil
from injection.game.reconnect import PHASE_URI, MATCH_PHASES, kill_game, reconnect_to_game
from utils.core.logging import get_logger
log=get_logger()

class LaunchGate:
    def __init__(self):
        self.stop=threading.Event()
        self.thread=None
        self.connection=None
        self.lock=threading.RLock()

    def start(self,game_dir):
        self.finish()
        self.stop.clear()
        self.connection=None
        self.thread=threading.Thread(target=self.watch,args=(game_dir,time.time()),daemon=True,name='SkinPreparationGate')
        self.thread.start()

    def watch(self,game_dir,since):
        if not game_dir: return
        from lcu.core.lcu_connection import LCUConnection
        client=LCUConnection()
        deadline=time.monotonic()+135
        executable=(Path(game_dir)/'League of Legends.exe').resolve()
        while not self.stop.wait(.1) and time.monotonic()<deadline:
            try:
                if not client.ok: continue
                phase=client.session.get(client.base+PHASE_URI,timeout=1)
                if not phase.ok or phase.json() not in MATCH_PHASES: continue
                for game in psutil.process_iter(['name','exe','create_time']):
                    info=game.info
                    if not info['exe'] or Path(info['exe']).resolve()!=executable: continue
                    if (info['create_time'] or 0)<since-60: continue
                    if self.stop.is_set():return
                    if kill_game(game):
                        with self.lock:self.connection=client
                        log.info('[DOWNLOAD] Game closed while final skin is preparing; reconnect after scan is ready')
                        return
            except (OSError,ValueError,psutil.Error):
                continue

    def take(self):
        self.stop.set()
        if self.thread:self.thread.join(timeout=12)
        if self.thread and self.thread.is_alive():raise RuntimeError('Game preparation guard could not stop')
        with self.lock:
            connection=self.connection
            self.connection=None
            return connection

    def finish(self):
        client=self.take()
        if client:reconnect_to_game(client)

gate=LaunchGate()
