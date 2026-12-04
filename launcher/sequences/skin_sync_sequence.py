"""Seed the bundled listing without downloading skins or measuring the network."""
import json
from utils.core.paths import get_assets_dir,get_skins_dir,get_user_data_dir
from utils.core.atomic_file import write_text_atomic
from utils.download.skin_sync import SkinSync,MANIFEST_COPY

class SkinSyncSequence:
    def perform_skin_sync(self,dialog,test_fail=False):
        if test_fail:raise RuntimeError('模拟基础数据初始化失败')
        source=get_assets_dir()/'base-data/skin-manifest.json'
        data=json.loads(source.read_text(encoding='utf-8'))
        if SkinSync._parse_manifest(data) is None:raise RuntimeError('安装包内皮肤目录数据无效')
        target=get_skins_dir()/MANIFEST_COPY
        try:valid=SkinSync._parse_manifest(json.loads(target.read_text(encoding='utf-8'))) is not None
        except (OSError,ValueError):valid=False
        if not valid:write_text_atomic(target,json.dumps(data,separators=(',',':')))
        for resource in (source.parent/'resources').rglob('*.json'):
            dest=get_user_data_dir()/'resources'/resource.relative_to(source.parent/'resources')
            if not dest.is_file():
                dest.parent.mkdir(parents=True,exist_ok=True)
                write_text_atomic(dest,resource.read_text(encoding='utf-8'))
        dialog.set_status('基础数据已就绪；代理与测速可在启动后设置')
        dialog.pump_messages()
