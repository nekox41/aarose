import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from injection.overlay.cslol_backend import CslolOverlayManager

class BuildValidationTests(unittest.TestCase):
    def test_unknown_game_attempts_patcher_without_claiming_verification(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, 'League of Legends.exe').write_bytes(b'updated game')
            manager = CslolOverlayManager(folder, folder, folder, None)
            with patch('injection.overlay.cslol_backend.tool_error', return_value=None), patch('injection.overlay.cslol_backend.log') as log:
                manager._validate()
                log.warning.assert_called_once()

    def test_unknown_game_still_rejects_modified_tools(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, 'League of Legends.exe').write_bytes(b'updated game')
            manager = CslolOverlayManager(folder, folder, folder, None)
            with patch('injection.overlay.cslol_backend.tool_error', return_value='cslol-dll.dll'):
                with self.assertRaisesRegex(RuntimeError, 'Reinstall aarose'):
                    manager._validate()
