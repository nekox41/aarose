import hashlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock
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

    def test_mirror_manifest_rejects_path_traversal(self):
        from utils.download.chroma_art_mirror import validate_manifest
        row={'hero_id':'103','parent_skin_id':'103002','skin_id':'103053','extension':'.jpg','sha256':'a'*64,'bytes':100,'path':'Skin/../secret.jpg'}
        with self.assertRaises(ValueError):validate_manifest({'schema':1,'count':1,'files':[row]})

    def test_mirror_reuses_verified_local_card(self):
        from utils.download.chroma_art_mirror import sync_github
        self.session.get.return_value=self.response(self.image())
        cached=self.sync.download(self.skin)
        row=dict(cached,path='Skin/103/103002/103053.jpg')
        self.sync.json=Mock(return_value={'schema':1,'count':1,'files':[row]})
        self.session.reset_mock()
        result=sync_github(self.sync)
        self.assertTrue(result['mirror_complete'])
        self.session.get.assert_not_called()
