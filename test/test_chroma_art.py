import hashlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch
from PIL import Image
from utils.download.chroma_art import ChromaArtSync,card_urls,CARDS

ID='9fff377c-6bc3-45c4-830d-bcf1b245727d'

class ChromaArtTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.session=MagicMock()
        self.sync=ChromaArtSync(Path(self.temp.name),session_factory=lambda:self.session)
        self.skin={'skinId':'103053','heroId':'103','instanceId':ID,'chromasBelongId':'103002','chromas':'1'}

    def image(self,width=308,height=560):
        data=io.BytesIO();Image.new('RGB',(width,height),'blue').save(data,format='JPEG');return data.getvalue()

    def response(self,data,status=200):
        response=MagicMock();response.status_code=status
        response.__enter__.return_value=response
        response.iter_content.return_value=[data]
        return response

    def test_uses_actual_instance_loading_path_before_stale_metadata_path(self):
        self.skin['chromaImg']=CARDS+'103/'+ID+'.png'
        self.assertEqual(card_urls(self.skin)[0],CARDS+ID+'.jpg')

    def test_download_validates_and_resumes_without_network(self):
        self.session.get.return_value=self.response(self.image())
        row=self.sync.download(self.skin)
        self.assertEqual(row['status'],'available')
        self.assertTrue(self.sync.valid_cached(row))
        self.session.reset_mock()
        self.assertEqual(self.sync.download(self.skin)['sha256'],row['sha256'])
        self.session.get.assert_not_called()

    def test_404_is_not_recorded_as_available(self):
        self.session.get.return_value=self.response(b'not found',404)
        self.assertEqual(self.sync.download(self.skin)['status'],'not_available')
        self.assertFalse(list(Path(self.temp.name).glob('images/*')))

    def test_model_preview_is_rejected_as_loading_card(self):
        self.session.get.return_value=self.response(self.image(270,303))
        self.assertEqual(self.sync.download(self.skin)['status'],'not_loading_card')

    def test_shared_parent_art_is_identified(self):
        data=self.image();self.session.get.return_value=self.response(data)
        row=self.sync.download(self.skin,{'sha256':hashlib.sha256(data).hexdigest()})
        self.assertEqual(row['status'],'shares_parent')

    def test_unknown_image_urls_are_not_requested(self):
        self.skin.update(instanceId='../invalid',chromaImg='https://example.invalid/x.jpg')
        self.assertEqual(self.sync.download(self.skin)['status'],'unresolved')
        self.session.get.assert_not_called()

    def test_enumerates_each_hero_from_official_catalog(self):
        self.sync.json=Mock(return_value={'hero':[{'heroId':'103'},{'heroId':'67'}],'version':'test'})
        self.sync.hero=Mock()
        result=self.sync.run()
        self.assertEqual(result['catalog_heroes'],2)
        self.assertEqual({call.args[0] for call in self.sync.hero.call_args_list},{'103','67'})


    def test_official_hub_fallback(self):
        self.session.get.side_effect=[self.response(b'missing',404),self.response(self.image())]
        row=self.sync.download(self.skin)
        self.assertEqual(row['status'],'available')
        self.assertIn('game.gtimg.cn/images/lol/act/a20230715chromahub/skin/site5-',row['url'])

    def test_catalog_refresh_updates_existing_instance(self):
        self.session.get.return_value=self.response(self.image())
        old=self.sync.download(self.skin)
        data=io.BytesIO();Image.new('RGB',(308,560),'red').save(data,format='JPEG')
        self.session.get.return_value=self.response(data.getvalue())
        new=self.sync.download(self.skin,refresh=True)
        self.assertNotEqual(old['sha256'],new['sha256'])

    def test_refresh_failure_keeps_verified_old_card(self):
        self.session.get.return_value=self.response(self.image())
        old=self.sync.download(self.skin)
        self.session.get.side_effect=OSError('offline')
        new=self.sync.download(self.skin,refresh=True)
        self.assertEqual(new['sha256'],old['sha256'])
        self.assertTrue(new['refresh_failed'])

    def test_parent_comparison_also_applies_to_cached_card(self):
        self.session.get.return_value=self.response(self.image())
        old=self.sync.download(self.skin)
        self.assertEqual(self.sync.download(self.skin,{'sha256':old['sha256']})['status'],'shares_parent')

    def test_legacy_cache_is_verified_and_adopted(self):
        import json
        from utils.download.chroma_art_storage import adopt_legacy
        base=Path(self.temp.name);old=base/'chroma_art';target=base/'skins/.chroma_art'
        old.mkdir();(old/'images').mkdir()
        data=self.image();sha=hashlib.sha256(data).hexdigest()
        source=old/'images'/(sha+'.jpg');source.write_bytes(data)
        (old/'index.json').write_text(json.dumps({'schema':1,'heroes':{},'cards':{'103053':{'sha256':sha,'extension':'.jpg','status':'available'}}}))
        with patch('utils.download.chroma_art_storage.get_user_data_dir',return_value=base):adopt_legacy(target)
        self.assertEqual((target/'images'/(sha+'.jpg')).read_bytes(),data)
        self.assertFalse(source.exists())

    def test_process_guard_excludes_second_writer(self):
        from utils.download.chroma_art_storage import art_process_guard
        with patch('utils.download.chroma_art_storage.get_user_data_dir',return_value=Path(self.temp.name)):
            with art_process_guard() as first:
                self.assertTrue(first)
                with art_process_guard() as second:self.assertFalse(second)
            with art_process_guard() as released:self.assertTrue(released)
