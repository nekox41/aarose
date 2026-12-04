"""Interruptible client startup wait shared with shutdown regression tests."""
import time
from utils.system.shutdown import shutdown_requested

def wait_for_connection(connection,state):
    while not state.stop and not shutdown_requested():
        if connection.is_connected:return True
        time.sleep(.1)
    return False
