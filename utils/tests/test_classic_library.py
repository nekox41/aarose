import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from utils.download.repo_downloader import RepoDownloader, cleanup_legacy_classic


class ClassicLibraryTests(unittest.TestCase):
    """LeagueSkins' classic/ folder is kept in %LOCALAPPDATA%/Rose/classic
    (the sync itself is tested in test_skin_sync)"""

    def setUp(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.root = Path(temp_dir.name)
        self.downloader = RepoDownloader(target_dir=self.root / 'skins')
        self.classic_dir = self.root / 'classic'

    def test_cleanup_removes_only_classic_and_is_repeatable(self):
        self.classic_dir.mkdir()
        (self.classic_dir / 'old.fantome').write_bytes(b'old')
        skins = self.root / 'skins'
        skins.mkdir()
        (skins / 'keep.fantome').write_bytes(b'keep')
        with patch('utils.download.repo_downloader.get_user_data_dir', return_value=self.root):
            cleanup_legacy_classic()
            cleanup_legacy_classic()
        self.assertFalse(self.classic_dir.exists())
        self.assertEqual((skins / 'keep.fantome').read_bytes(), b'keep')

    def test_cleanup_failure_does_not_block_startup(self):
        self.classic_dir.mkdir()
        with patch('utils.download.repo_downloader.get_user_data_dir', return_value=self.root), patch('utils.download.repo_downloader.shutil.rmtree', side_effect=PermissionError('locked')):
            cleanup_legacy_classic()
        self.assertTrue(self.classic_dir.exists())

    def test_cleanup_skips_redirected_directory(self):
        self.classic_dir.mkdir()
        with patch('utils.download.repo_downloader.get_user_data_dir', return_value=self.root), patch.object(Path, 'is_junction', return_value=True), patch('utils.download.repo_downloader.shutil.rmtree') as remove:
            cleanup_legacy_classic()
        remove.assert_not_called()

    def test_classic_folder_sits_next_to_the_skins(self):
        self.assertEqual(self.downloader.classic_dir, self.classic_dir)
        self.assertEqual(
            self.downloader._resolve_local_path('classic/1/1001/1001.fantome'),
            self.classic_dir / '1' / '1001' / '1001.fantome',
        )
        self.assertIsNone(self.downloader._resolve_local_path('classic/../outside.fantome'))

    def test_a_library_in_its_own_folder_keeps_its_resources_there(self):
        self.assertEqual(self.downloader.resources_dir, self.root / 'resources')
        self.assertIsNone(self.downloader._resolve_local_path('README.md'))


if __name__ == '__main__':
    unittest.main()
