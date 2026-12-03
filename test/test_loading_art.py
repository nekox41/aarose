import io
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image
from injection.loadingname.loading_art import encode_tex,build

class LoadingArtTests(unittest.TestCase):
    def template(self):return b'TEX\0'+struct.pack('<HH',8,8)+b'\x01\x0a\x00\x00'+bytes(32)

    def test_bc1_tex_roundtrip_preserves_container_and_dimensions(self):
        image=Image.new('RGB',(308,560),'blue')
        result=encode_tex(image,self.template())
        header=io.BytesIO();Image.new('RGB',(8,8)).save(header,format='DDS',pixel_format='DXT1')
        decoded=Image.open(io.BytesIO(header.getvalue()[:128]+result[12:])).convert('RGB')
        self.assertEqual(result[:12],self.template()[:12])
        self.assertEqual(decoded.size,(8,8))
        self.assertGreater(decoded.getpixel((3,3))[2],200)

    def test_unsupported_container_is_rejected(self):
        with self.assertRaises(ValueError):encode_tex(Image.new('RGB',(8,8)),b'bad')

    def test_regular_skin_does_not_fetch_chroma_card(self):
        with patch('injection.loadingname.loading_art.cached_chroma_card') as cached:
            self.assertEqual(build(None,None,103002,103002),0)
            cached.assert_not_called()

    def test_missing_card_does_not_modify_skin_mod(self):
        with tempfile.TemporaryDirectory() as folder,patch('injection.loadingname.loading_art.cached_chroma_card',return_value=None),patch('utils.download.chroma_art_mirror.ensure_cached_card',return_value=None):
            p=Path(folder)/'original.bin';p.write_bytes(b'preserve-model-audio')
            self.assertEqual(build(None,folder,103053,103002),0)
            self.assertEqual(p.read_bytes(),b'preserve-model-audio')
            self.assertFalse((Path(folder)/'RAW').exists())
