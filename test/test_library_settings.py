import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from contextlib import ExitStack
from utils.download import library_settings as lib

class LibrarySettingsTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.old=self.root/'old';self.old.mkdir()
        self.cards=self.root/'cards';self.cards.mkdir()
        (self.old/'a.zip').write_bytes(b'skin');(self.cards/'a.jpg').write_bytes(b'card')
        self.target=self.root/'new';self.config={}
        self.art=SimpleNamespace(root=self.cards,index_path=self.cards/'index.json',disk_lock=threading.RLock(),lock=threading.RLock(),save=lambda **kw:None)
        self.cache=SimpleNamespace(lock=threading.RLock(),transfers=threading.BoundedSemaphore(4),protected={},trim=lambda:None)
        self.stack=ExitStack();self.addCleanup(self.stack.close)
        for name,value in {'cache':self.cache,'get_skins_dir':lambda:Path(self.config.get('skin_directory',self.old)),'get_chroma_art_dir':lambda:Path(self.config.get('card_directory',self.cards)), 'get_config_option':lambda section,key,default='':self.config.get(key,default),'set_config_option':lambda section,key,value:self.config.__setitem__(key,value),'get_config_float':lambda section,key,default:self.config.get(key,default)}.items():self.stack.enter_context(patch.object(lib,name,value))
        self.stack.enter_context(patch('utils.download.chroma_art.shared_art_sync',return_value=self.art))
        self.stack.enter_context(patch('utils.download.chroma_art_storage.get_user_data_dir',return_value=self.root))
    def test_migrate_skins_and_cards(self):
        lib.migrate(str(self.target))
        self.assertEqual((self.target/'a.zip').read_bytes(),b'skin')
        self.assertEqual((self.target/'.chroma_art/a.jpg').read_bytes(),b'card')
        self.assertFalse((self.old/'a.zip').exists());self.assertFalse((self.cards/'a.jpg').exists())
        self.assertEqual(lib.snapshot()['skinCount'],1);self.assertEqual(lib.snapshot()['cardCount'],1)
        self.assertEqual(self.art.root.resolve(),(self.target/'.chroma_art').resolve())
    def test_copy_failure_retains_sources(self):
        with patch.object(lib.shutil,'copy2',side_effect=OSError('disk failed')):
            with self.assertRaises(OSError):lib.migrate(str(self.target))
        self.assertTrue((self.old/'a.zip').exists());self.assertTrue((self.cards/'a.jpg').exists())
        self.assertFalse((self.target/'a.zip').exists());self.assertFalse(self.config['skin_directory'])
    def test_configuration_failure_retains_sources(self):
        with patch.object(lib,'set_config_option',return_value=None):
            with self.assertRaises(ValueError):lib.migrate(str(self.target))
        self.assertTrue((self.old/'a.zip').exists());self.assertTrue((self.cards/'a.jpg').exists())
        self.assertFalse((self.target/'a.zip').exists())
    def test_busy_phase_rejected(self):
        with self.assertRaises(ValueError):lib.migrate(str(self.target),SimpleNamespace(phase='ChampSelect'))
        self.assertFalse(self.target.exists())
    def test_nested_directory_rejected(self):
        with self.assertRaises(ValueError):lib.migrate(str(self.old/'nested'))
    def test_unrelated_nonempty_target_rejected(self):
        self.target.mkdir();(self.target/'notes').write_text('keep')
        with self.assertRaises(ValueError):lib.migrate(str(self.target))
        self.assertEqual((self.target/'notes').read_text(),'keep')
    def test_conflicting_file_retains_sources(self):
        self.target.mkdir();(self.target/lib.MARKER).touch();(self.target/'a.zip').write_bytes(b'different')
        with self.assertRaises(ValueError):lib.migrate(str(self.target))
        self.assertEqual((self.target/'a.zip').read_bytes(),b'different');self.assertTrue((self.old/'a.zip').exists())
    def test_active_transfer_rejected(self):
        self.cache.transfers.acquire()
        with self.assertRaises(ValueError):lib.migrate(str(self.target))
        self.cache.transfers.release()
        self.assertTrue((self.old/'a.zip').exists())
    def test_insufficient_space(self):
        with patch.object(lib.shutil,'disk_usage',return_value=SimpleNamespace(free=0)):
            with self.assertRaises(ValueError):lib.migrate(str(self.target))
        self.assertTrue((self.old/'a.zip').exists())
    def test_settings_bounds(self):
        with self.assertRaises(ValueError):lib.apply_settings({'cacheCount':0,'waitSeconds':15})

if __name__=='__main__':unittest.main()
