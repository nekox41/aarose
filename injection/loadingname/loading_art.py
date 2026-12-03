"""Replace loading-card textures only; leave model/BIN/audio resources untouched."""
import io
import struct
from pathlib import Path
from PIL import Image
from utils.core.logging import get_logger
from utils.download.chroma_art import cached_chroma_card
from injection.loadingname.loading_name import champion_aliases,_read_entry,_xxh64

log=get_logger()


def encode_tex(image,template):
    if len(template)<12 or template[:4]!=b'TEX\0':raise ValueError('Unsupported loading-card container')
    width,height=struct.unpack_from('<HH',template,4)
    expected=((width+3)//4)*((height+3)//4)*8
    if template[8:12]!=b'\x01\x0a\x00\x00' or len(template)!=12+expected or width%4 or height%4:
        raise ValueError('Unsupported loading-card format/mipmap layout')
    pixels=image.convert('RGB').resize((width,height),Image.Resampling.LANCZOS)
    output=io.BytesIO();pixels.save(output,format='DDS',pixel_format='DXT1')
    dds=output.getvalue()
    if dds[:4]!=b'DDS ' or dds[84:88]!=b'DXT1' or len(dds)!=128+expected:
        raise ValueError('Unexpected DDS encoder output')
    return template[:12]+dds[128:]


def build(game_dir,mod_folder,skin_id,parent_id):
    if not skin_id or skin_id==parent_id:return 0
    image_path=cached_chroma_card(skin_id)
    if not image_path:
        from utils.download.chroma_art_mirror import ensure_cached_card
        image_path=ensure_cached_card(skin_id)
    if not image_path:
        log.warning("[LOADART] No verified independent card for chroma %s",skin_id)
        return 0
    count=0
    with Image.open(image_path) as image:
        for alias in champion_aliases(Path(mod_folder)):
            wad=Path(game_dir)/'DATA'/'FINAL'/'Champions'/(alias+'.wad.client')
            if not wad.is_file():continue
            # The game may ask for default-slot art or the mod's inherited
            # parent portrait. Cover only those slots, including bordered art.
            for number in dict.fromkeys([0,int(parent_id)%1000,int(skin_id)%1000]):
                folder='base' if number==0 else f'skin{number:02d}'
                for suffix in ('','_le'):
                    path=f'assets/characters/{alias.lower()}/skins/{folder}/{alias.lower()}loadscreen_{number}{suffix}.tex'
                    template=_read_entry(wad,_xxh64(path.encode()))
                    if template is None:continue
                    try:converted=encode_tex(image,template)
                    except ValueError as error:
                        log.warning('[LOADART] %s: %s',path,error);continue
                    target=Path(mod_folder)/'RAW'/path
                    target.parent.mkdir(parents=True,exist_ok=True)
                    target.write_bytes(converted);count+=1
    log.info('[LOADART] Chroma %s: generated %s loading-card texture overrides',skin_id,count)
    return count
