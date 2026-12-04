#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Cleanup logic for application shutdown
"""


import utils.integration.pengu_loader as pengu_loader
from utils.core.logging import get_logger, log_section, log_success
from utils.threading.thread_manager import ThreadManager
from utils.integration.tray_manager import TrayManager
from state import SharedState
from config import THREAD_JOIN_TIMEOUT_S
from .lockfile import cleanup_lock_file
from .state import get_app_state
from main.setup.console import cleanup_console

log = get_logger()


def perform_cleanup(state: SharedState, thread_manager: ThreadManager, tray_manager: TrayManager, injection_manager=None) -> None:
    """Perform application cleanup"""
    from utils.system.shutdown import request_shutdown
    request_shutdown(state)
    get_app_state().shutting_down=True
    log_section(log, "Cleanup", "")

    # A game held for the patcher outlives Rose: resume it first, or quitting
    # Rose during the hold freezes the game for good
    try:
        from injection.game.game_monitor import resume_orphaned_game
        resume_orphaned_game()
    except Exception as e:
        log.warning(f"Error resuming a held game during cleanup: {e}")

    # Stop the injection runner before potentially blocking loader cleanup.
    if injection_manager:
        try:
            log.info("Killing LTK Manager processes...")
            injection_manager.kill_all_modtools_processes()
            log_success(log, "LTK Manager processes killed", "")
        except Exception as e:
            log.warning(f"Error killing LTK Manager processes: {e}")
    
    try:
        pengu_loader.deactivate_on_exit()
    except Exception as e:
        log.warning(f"Error deactivating Pengu Loader during cleanup: {e}")

    # Stop system tray
    if tray_manager:
        try:
            log.info("Stopping system tray...")
            tray_manager.stop()
            log_success(log, "System tray stopped", "✓")
        except Exception as e:
            log.warning(f"Error stopping system tray: {e}")
    
    # Stop all managed threads using ThreadManager
    still_alive, elapsed = thread_manager.stop_all(timeout=THREAD_JOIN_TIMEOUT_S)
    
    # Check if any threads are still alive
    if still_alive:
        log.warning(f"Some threads did not stop: {', '.join(still_alive)}")
        log.warning(f"Cleanup took {elapsed:.1f}s; shutdown deadline remains active")
        
    else:
        log_success(log, f"All threads stopped cleanly in {elapsed:.1f}s", "")
    
    # Clean up lock file on exit
    cleanup_lock_file()
    
    # Clean up console if we allocated one
    cleanup_console()

