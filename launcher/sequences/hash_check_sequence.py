"""Offline startup validation; hash updates are an explicit post-launch action."""
from pathlib import Path
import sys

class HashCheckSequence:
    def perform_hash_check(self,dialog,dev_mode=False):
        if dev_mode:return
        root=Path(sys._MEIPASS) if getattr(sys,'frozen',False) and hasattr(sys,'_MEIPASS') else Path(__file__).resolve().parents[2]
        hashes=root/'injection/tools/hashes.game.txt'
        if not hashes.is_file() or hashes.stat().st_size==0:
            raise RuntimeError('安装包缺少基础哈希数据，请重新安装完整版。')
        dialog.set_status('已加载安装包内的基础哈希数据')
        dialog.pump_messages()
