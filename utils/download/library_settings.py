"""Download preferences, usage statistics and verified library migration."""
import hashlib
import shutil
import time
from pathlib import Path
from config import get_config_option,get_config_float,set_config_option
from utils.core.paths import get_skins_dir,get_chroma_art_dir
from utils.download.skin_cache import cache

BUSY_PHASES={'ChampSelect','FINALIZATION','GameStart','InProgress','Reconnect'}
MARKER='.aarose-skin-library'


def digest(path):
    result=hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):result.update(block)
    return result.digest()


def files(root):
    if not root.exists():return []
    result=[]
    for path in root.rglob('*'):
        if path.is_symlink() or path.is_junction():raise ValueError('目录包含链接，无法安全迁移，请先移除链接。')
        if path.is_file() and path.suffix.lower() not in ('.tmp','.part'):
            if not path.resolve().is_relative_to(root.resolve()):raise ValueError('目录链接超出皮肤目录。')
            result.append(path)
    return result


def snapshot():
    root=get_skins_dir();arts=get_chroma_art_dir()
    library_files=files(root)
    archives=[path for path in library_files if path.suffix.lower() in ('.zip','.fantome')]
    art_files=files(arts)
    return {'directory':str(root),'cardDirectory':str(arts),'cacheCount':int(get_config_float('Downloads','cache_count',100)),
            'waitSeconds':int(get_config_float('Downloads','wait_seconds',15)),
            'skinCount':len(archives),'skinBytes':sum(p.stat().st_size for p in archives),
            'cardCount':sum(p.suffix.lower() in ('.jpg','.png','.webp') for p in art_files),
            'cardBytes':sum(p.stat().st_size for p in art_files),
            'totalBytes':sum(p.stat().st_size for p in set(library_files+art_files))}


def migrate(destination,state=None):
    if str(destination).strip() and Path(destination).is_absolute() and Path(destination).resolve()==get_skins_dir().resolve():return
    from utils.download.chroma_art_storage import art_process_guard
    with art_process_guard() as acquired:
        if not acquired:raise ValueError("卡面正在后台下载，请稍后迁移目录。")
        return _migrate(destination,state)


def _migrate(destination,state=None):
    raw=str(destination).strip()
    if raw.startswith(('\\\\','//')):raise ValueError('请选择本机绝对路径，不支持网络共享目录。')
    target=Path(raw)
    if not target.is_absolute() or target==Path(target.anchor):raise ValueError('请选择专用皮肤文件夹，不能使用磁盘根目录。')
    old=get_skins_dir().resolve();target=target.resolve();old_art=get_chroma_art_dir().resolve()
    if old==target:return
    if old.is_relative_to(target) or target.is_relative_to(old):raise ValueError('新旧目录不能互相包含。')
    if target==old_art or target.is_relative_to(old_art) or old_art.is_relative_to(target):raise ValueError('不能将卡面缓存目录作为迁移目标。')
    if getattr(state,'phase',None) in BUSY_PHASES:raise ValueError('选人或对局期间不能迁移皮肤。')
    if target.exists() and any(target.iterdir()) and not (target/MARKER).is_file():raise ValueError('目标文件夹必须为空或已有 aarose 皮肤目录，避免误清理其他文件。')
    if not cache.lock.acquire(blocking=False):raise ValueError('皮肤正在下载或校验，请稍后重试。')
    slots=0;created=[];art_locked=False;committed=False
    from utils.download.chroma_art import shared_art_sync
    art=shared_art_sync()
    previous_skin=get_config_option('Downloads','skin_directory','') or ''
    previous_art=get_config_option('Downloads','card_directory','') or ''
    try:
        for _ in range(4):
            if not cache.transfers.acquire(blocking=False):raise ValueError('下载任务尚未结束，请稍后重试。')
            slots+=1
        if any(expiry>time.monotonic() for expiry in cache.protected.values()):raise ValueError('皮肤正在准备，请稍后重试。')
        art_locked=art.disk_lock.acquire(timeout=16)
        if not art_locked:raise ValueError('卡面正在下载，请稍后重试。')
        with art.lock:
            art.save(force=True)
            files(target)  # Reject links in an existing managed destination too.
            source_files=files(old)
            art_source=files(old_art) if not old_art.is_relative_to(old) else []
            pairs=[(p,target/p.relative_to(old)) for p in source_files]
            pairs.extend((p,target/'.chroma_art'/p.relative_to(old_art)) for p in art_source)
            target.mkdir(parents=True,exist_ok=True)
            required=sum(p.stat().st_size for p,q in pairs if not q.exists())
            if shutil.disk_usage(target).free<required+16*1024*1024:raise ValueError('目标磁盘剩余空间不足。')
            for source,dest in pairs:
                checksum=digest(source)
                if dest.exists():
                    if not dest.is_file() or digest(dest)!=checksum:raise ValueError('目标目录存在不同内容的同名文件，迁移已取消。')
                else:
                    dest.parent.mkdir(parents=True,exist_ok=True)
                    created.append(dest)
                    shutil.copy2(source,dest)
                    if digest(dest)!=checksum:raise ValueError('文件校验失败，原目录保持不变。')
            if getattr(state,'phase',None) in BUSY_PHASES:raise ValueError('已进入选人或对局，迁移取消，原目录保持不变。')
            marker=target/MARKER
            if not marker.exists():created.append(marker);marker.write_text('aarose skin library\n',encoding='ascii')
            set_config_option('Downloads','skin_directory',str(target))
            set_config_option('Downloads','card_directory',str(target/'.chroma_art'))
            if get_skins_dir().resolve()!=target or get_chroma_art_dir().resolve()!=target/'.chroma_art':
                set_config_option('Downloads','skin_directory',previous_skin)
                set_config_option('Downloads','card_directory',previous_art)
                raise ValueError('无法保存目录设置，原目录保持不变。')
            art.root=target/'.chroma_art';art.index_path=art.root/'index.json'
            art.save(force=True)
            committed=True
            # Delete files only after both copies and the selected paths are verified.
            # Absolute roots were validated above; never recursively delete a directory.
            for source,dest in pairs:
                try:
                    if source.resolve().is_relative_to(old) or source.resolve().is_relative_to(old_art):
                        if source.is_file() and digest(source)==digest(dest):source.unlink()
                except OSError:pass
    finally:
        if not committed:
            set_config_option('Downloads','skin_directory',previous_skin)
            set_config_option('Downloads','card_directory',previous_art)
            art.root=old_art;art.index_path=old_art/'index.json'
            for path in reversed(created):
                try:
                    if path.resolve().is_relative_to(target) and path.is_file():path.unlink()
                except OSError:pass
        if art_locked:art.disk_lock.release()
        for _ in range(slots):cache.transfers.release()
        cache.lock.release()


def apply_settings(payload,state=None):
    count=int(payload.get('cacheCount',100));seconds=int(payload.get('waitSeconds',15))
    if not 1<=count<=10000 or not 1<=seconds<=120:raise ValueError('缓存数量应为1–10000，等待时间应为1–120秒。')
    if getattr(state,'phase',None) in BUSY_PHASES:raise ValueError('选人或对局期间不能修改下载设置。')
    migrate(payload.get('directory',''),state)
    set_config_option('Downloads','cache_count',str(count))
    set_config_option('Downloads','wait_seconds',str(seconds))
    cache.trim()
    return snapshot()
