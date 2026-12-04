import hashlib
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch

class BaseDataTests(unittest.TestCase):
    def test_startup_seeds_local_metadata_without_network(self):
        from launcher.sequences.hash_check_sequence import HashCheckSequence
        from launcher.sequences.skin_sync_sequence import SkinSyncSequence
        import launcher.sequences.hash_check_sequence as module
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'injection/tools').mkdir(parents=True);(root/'injection/tools/hashes.game.txt').write_bytes(b'local hashes')
            assets=root/'assets';(assets/'base-data/resources/zh').mkdir(parents=True)
            listing={'version':1,'commit':'a'*40,'files':[['skins/1/1001/1001.fantome','b'*40,10]]}
            (assets/'base-data/skin-manifest.json').write_text(json.dumps(listing))
            (assets/'base-data/resources/zh/skin_ids.json').write_text('{"1001":"skin"}')
            skins=root/'skins';skins.mkdir()
            with patch.object(module.sys,'frozen',True,create=True),patch.object(module.sys,'_MEIPASS',str(root),create=True),patch('launcher.sequences.skin_sync_sequence.get_assets_dir',return_value=assets),patch('launcher.sequences.skin_sync_sequence.get_skins_dir',return_value=skins),patch('launcher.sequences.skin_sync_sequence.get_user_data_dir',return_value=root/'user'),patch('requests.sessions.Session.request',side_effect=AssertionError('Startup attempted network')):
                HashCheckSequence().perform_hash_check(Mock())
                SkinSyncSequence().perform_skin_sync(Mock())
            self.assertTrue((skins/'.skin_manifest.json').is_file())
            self.assertTrue((root/'user/resources/zh/skin_ids.json').is_file())

    def test_missing_hashes_fails_locally_without_download(self):
        import launcher.sequences.hash_check_sequence as module
        with tempfile.TemporaryDirectory() as folder,patch.object(module.sys,'frozen',True,create=True),patch.object(module.sys,'_MEIPASS',folder,create=True),patch('requests.sessions.Session.request',side_effect=AssertionError('Startup attempted network')):
            with self.assertRaises(RuntimeError):module.HashCheckSequence().perform_hash_check(Mock())

    def test_build_prepares_verified_snapshot_and_resources(self):
        from scripts.prepare_base_data import prepare,git_sha
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);assets=root/'assets/base-data';assets.mkdir(parents=True)
            data={str(i):('hash%d\n'%i).encode() for i in range(9)}
            resource=b'{"1001":"skin"}';data['resource']=resource
            data['listing']=json.dumps({'version':1,'commit':'a'*40,'files':[['skins/1/1001/1001.fantome','b'*40,10],['resources/zh/skin_ids.json',git_sha(resource),len(resource)]]}).encode()
            rows=[{'name':f'hashes.game.txt.{i}','size':len(data[str(i)]),'sha':git_sha(data[str(i)]),'url':str(i)} for i in range(9)]
            rows.append({'name':'skin-manifest.json','size':len(data['listing']),'sha':git_sha(data['listing']),'url':'listing'})
            (assets/'sources.json').write_text(json.dumps({'hash_commit':'c'*40,'files':rows}))
            def response(url,**kwargs):return SimpleNamespace(content=data['resource'] if url.startswith('https://') else data[url],raise_for_status=lambda:None)
            with patch('scripts.prepare_base_data.requests.get',side_effect=response):prepare(root)
            bundle=json.loads((assets/'bundle.json').read_text())
            self.assertEqual(hashlib.sha256((root/'injection/tools/hashes.game.txt').read_bytes()).hexdigest(),bundle['hash_sha256'])
            self.assertEqual((assets/'resources/zh/skin_ids.json').read_bytes(),resource)
            with patch('scripts.prepare_base_data.requests.get',side_effect=AssertionError('Verified build cache was not reused')):prepare(root)

    def test_build_rejects_corrupt_remote_bytes(self):
        from scripts.prepare_base_data import prepare
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);assets=root/'assets/base-data';assets.mkdir(parents=True)
            (assets/'sources.json').write_text(json.dumps({'hash_commit':'a'*40,'files':[{'name':'hashes.game.txt.0','size':4,'sha':'b'*40,'url':'test'}]}))
            with patch('scripts.prepare_base_data.requests.get',return_value=SimpleNamespace(content=b'evil',raise_for_status=lambda:None)):
                with self.assertRaises(ValueError):prepare(root)
            self.assertFalse((root/'injection/tools/hashes.game.txt').exists())

    def test_hash_update_requires_test_of_current_proxy(self):
        from utils.download import network_setup as net
        options={}
        def get(section,key,default=''):return options.get(key,default)
        def put(section,key,value):options[key]=value
        with patch.object(net,'get_config_option',side_effect=get),patch.object(net,'set_config_option',side_effect=put),patch('utils.download.hash_updater.update_hash_files',return_value=True) as update:
            with self.assertRaises(ValueError):net.update_base_data()
            update.assert_not_called()
            first=net.proxy_profile();self.assertTrue(net.mark_connection_tested(first));self.assertTrue(net.update_base_data())
            options.update(proxy_mode='custom',proxy_url='http://127.0.0.1:7890')
            self.assertFalse(net.network_ready());self.assertFalse(net.mark_connection_tested(first))
            with self.assertRaises(ValueError):net.update_base_data()

if __name__=='__main__':unittest.main()
