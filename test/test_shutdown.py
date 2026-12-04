"""Regressions for exit before LCU connects and hanging background downloads."""
from contextlib import ExitStack
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch
from utils.system.shutdown import ShutdownWatchdog,BackgroundDownloadState

class ShutdownTests(unittest.TestCase):
    def test_deadline_is_armed_once(self):
        called=threading.Event();exit_process=Mock(side_effect=lambda code:called.set())
        guard=ShutdownWatchdog(.03,exit_process)
        guard.request();guard.request();guard.request()
        self.assertTrue(called.wait(1));exit_process.assert_called_once_with(0)

    def test_old_stop_request_does_not_cancel_new_worker(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'stop';path.write_text('previous instance')
            state=BackgroundDownloadState(path)
            self.assertFalse(state.stop)
            path.write_text('new quit request');self.assertTrue(state.stop)
            self.assertFalse(BackgroundDownloadState(path).stop)

    def test_stop_during_worker_import_is_not_missed(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'stop';path.write_text('quit during import')
            modified=path.stat().st_mtime
            self.assertTrue(BackgroundDownloadState(path,started_at=modified-1).stop)
            self.assertFalse(BackgroundDownloadState(path,started_at=modified+1).stop)

    def test_installer_worker_exits_even_if_download_thread_is_stuck(self):
        with tempfile.TemporaryDirectory() as folder:
            marker=Path(folder)/'stop'
            code="""
import sys,threading,time
from pathlib import Path
import utils.system.shutdown as shutdown
shutdown._watchdog=shutdown.ShutdownWatchdog(.15)
state=shutdown.BackgroundDownloadState(Path(sys.argv[1]))
state.watch_for_quit()
threading.Thread(target=lambda:threading.Event().wait(60),daemon=False).start()
print('ready',flush=True)
while not state.stop:time.sleep(.01)
# Simulate the executor's blocking join during cleanup.
threading.Event().wait(60)
"""
            child=subprocess.Popen([sys.executable,'-u','-c',code,str(marker)],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,cwd=Path(__file__).resolve().parents[1])
            try:
                self.assertEqual(child.stdout.readline().strip(),'ready')
                marker.write_text('quit')
                output,error=child.communicate(timeout=5)
                self.assertEqual(child.returncode,0,error)
            finally:
                if child.poll() is None:child.kill();child.communicate()

    def test_deadline_survives_interpreter_executor_shutdown(self):
        code="""
from concurrent.futures import ThreadPoolExecutor
import threading
from utils.system.shutdown import ShutdownWatchdog
pool=ThreadPoolExecutor(max_workers=1)
pool.submit(threading.Event().wait,60)
ShutdownWatchdog(.15).request()
# Return normally: Python now waits on its executor shutdown hook.
"""
        result=subprocess.run([sys.executable,'-c',code],capture_output=True,timeout=5,cwd=Path(__file__).resolve().parents[1])
        self.assertEqual(result.returncode,0,result.stderr)

    def test_wait_for_client_can_be_cancelled(self):
        from main.runtime.startup import wait_for_connection
        state=SimpleNamespace(stop=False);result=[]
        with patch('main.runtime.startup.shutdown_requested',return_value=False):
            worker=threading.Thread(target=lambda:result.append(wait_for_connection(SimpleNamespace(is_connected=False),state)),daemon=True)
            worker.start();state.stop=True;worker.join(1)
        self.assertFalse(worker.is_alive());self.assertEqual(result,[False])

    def test_thread_join_budget_is_shared(self):
        from utils.threading.thread_manager import ThreadManager
        stop=threading.Event();manager=ThreadManager();workers=[]
        try:
            for index in range(4):
                worker=threading.Thread(target=lambda:stop.wait(10),daemon=True);worker.start();workers.append(worker);manager.register(str(index),worker)
            pending,elapsed=manager.stop_all(timeout=.15)
            self.assertEqual(len(pending),4);self.assertLess(elapsed,.45)
        finally:
            stop.set()
            for worker in workers:worker.join(1)

    def run_cancelled_startup(self,raise_during_activation=False):
        import main
        state=SimpleNamespace(stop=False,inject_batch='')
        tray=Mock();manager=Mock();connection=SimpleNamespace(is_connected=False)
        with ExitStack() as stack:
            for name in ['check_single_instance','_update_registry_version','setup_logging_and_cleanup','create_lcu_disconnection_handler','_setup_pengu_and_injection','run_main_loop']:
                stack.enter_context(patch.object(main,name))
            stack.enter_context(patch.object(main,'AppStatus'))
            stack.enter_context(patch.object(main,'initialize_tray_manager',return_value=tray))
            stack.enter_context(patch.object(main,'initialize_core_components',return_value=(Mock(),Mock(),state,SimpleNamespace(injection_threshold=1))))
            stack.enter_context(patch.object(main,'initialize_threads',return_value=(manager,Mock(),Mock(),SimpleNamespace(connection=connection),Mock())))
            cleanup=stack.enter_context(patch.object(main,'perform_cleanup'))
            stack.enter_context(patch('utils.system.shutdown.shutdown_requested',return_value=False))
            stack.enter_context(patch.object(main.pengu_loader,'cleanup_if_dirty'))
            def activate(*args):
                if raise_during_activation:raise RuntimeError('startup failed')
                tray.quit_callback();return True
            stack.enter_context(patch.object(main.pengu_loader,'activate_on_start',side_effect=activate))
            if raise_during_activation:
                with self.assertRaises(RuntimeError):main.run_league_unlock(args=SimpleNamespace(dev=True))
            else:main.run_league_unlock(args=SimpleNamespace(dev=True))
            cleanup.assert_called_once();main.run_main_loop.assert_not_called();main._setup_pengu_and_injection.assert_not_called()
            if not raise_during_activation:self.assertTrue(state.stop)

    def test_quit_without_league_reaches_cleanup(self):self.run_cancelled_startup()
    def test_startup_exception_reaches_cleanup(self):self.run_cancelled_startup(True)

if __name__=='__main__':unittest.main()
