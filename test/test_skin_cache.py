import hashlib
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, MagicMock, patch
import requests
from utils.download.skin_cache import SkinCache, network_session
from utils.download.skin_sync import Manifest

class CacheTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)/'skins';self.root.mkdir()
        self.paths=patch('utils.download.skin_cache.get_skins_dir',return_value=self.root);self.paths.start();self.addCleanup(self.paths.stop)
        self.paths2=patch('utils.download.repo_downloader.get_skins_dir',return_value=self.root);self.paths2.start();self.addCleanup(self.paths2.stop)
        self.cache=SkinCache()

    def test_lru_count_excludes_shared_files_and_protected_skin(self):
        for number in range(4):
            p=self.root/f'{number}.fantome';p.write_bytes(b'x');os.utime(p,(number+1,number+1))
        metadata=self.root/'manifest.json';metadata.write_text('{}')
        self.cache.protected[(self.root/'0.fantome').resolve()]=time.monotonic()+30
        with patch('utils.download.skin_cache.get_config_float',return_value=2):self.cache.trim()
        self.assertEqual({p.name for p in self.root.glob('*.fantome')},{'0.fantome','3.fantome'})
        self.assertTrue(metadata.exists())

    def test_cached_skin_is_verified_and_reused_without_download(self):
        data=b'skin';sha=hashlib.sha1(b'blob 4\0'+data).hexdigest()
        p=self.root/'1/1001/1001.fantome';p.parent.mkdir(parents=True);p.write_bytes(data)
        self.cache.manifest=Manifest('abc',{'skins/1/1001/1001.fantome':(sha,4)})
        with patch.object(self.cache,'fetch') as fetch:
            self.assertEqual(self.cache.ensure(1001),p)
            fetch.assert_not_called()

    def test_bad_download_does_not_replace_existing_archive(self):
        p=self.root/'x.fantome';p.write_bytes(b'old')
        manifest=Manifest('abc',{'skins/x.fantome':('f'*40,4)})
        session=MagicMock();response=session.get.return_value.__enter__.return_value
        response.iter_content.return_value=[b'bad!']
        with patch('utils.download.skin_cache.network_session',return_value=session):
            with self.assertRaises(ValueError):self.cache.fetch(manifest,'skins/x.fantome',p,time.monotonic()+15)
        self.assertEqual(p.read_bytes(),b'old')
        session.close.assert_called_once()

    def test_deadline_prevents_starting_network_request(self):
        with patch('utils.download.skin_cache.network_session') as session:
            with self.assertRaises(TimeoutError):self.cache.fetch(Manifest('abc',{'skins/x':('0'*40,1)}),'skins/x',self.root/'x',time.monotonic()-1)
            session.assert_not_called()

    def test_proxy_modes_do_not_change_lcu_sessions(self):
        with patch('utils.download.skin_cache.get_config_option',side_effect=lambda section,key,default: {'proxy_mode':'custom','proxy_url':'socks5h://127.0.0.1:1080'}.get(key,default)):
            session=network_session()
            self.assertFalse(session.trust_env)
            self.assertEqual(session.proxies['https'],'socks5h://127.0.0.1:1080')
            session.close()

    def test_startup_downloads_resources_and_one_speed_sample_only(self):
        self.cache.manifest=Manifest('abc',{'resources/en/ids.json':('0'*40,2),'skins/1/1001/1001.fantome':('0'*40,4),'skins/1/1002/1002.fantome':('0'*40,8)})
        with patch.object(self.cache,'listing',return_value=self.cache.manifest),patch.object(self.cache,'fetch') as fetch:
            self.cache.initialize()
            paths=[call.args[1] for call in fetch.call_args_list]
            self.assertEqual(paths,['resources/en/ids.json','skins/1/1001/1001.fantome'])

    def test_wait_deadline_returns_even_if_transfer_thread_is_blocked(self):
        import threading
        release=threading.Event()
        try:
            with patch.object(self.cache,'fetch',side_effect=lambda *args:release.wait(1)):
                started=time.monotonic()
                with self.assertRaises(TimeoutError):self.cache.transfer(None,'x',self.root/'x',started+.03)
                self.assertLess(time.monotonic()-started,.5)
        finally:release.set()
