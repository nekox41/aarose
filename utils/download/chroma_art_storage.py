"""Cross-process art-cache ownership and verified adoption of legacy cards."""
from contextlib import contextmanager
import hashlib
import json
import re
import shutil
from utils.core.paths import get_user_data_dir
from utils.core.atomic_file import write_text_atomic

@contextmanager
def art_process_guard():
    import msvcrt
    root=get_user_data_dir();root.mkdir(parents=True,exist_ok=True)
    handle=(root/'chroma-art.lock').open('a+b')
    acquired=False
    try:
        handle.seek(0,2)
        if handle.tell()==0:handle.write(b'0');handle.flush()
        handle.seek(0)
        try:msvcrt.locking(handle.fileno(),msvcrt.LK_NBLCK,1);acquired=True
        except OSError:pass
        yield acquired
    finally:
        if acquired:
            handle.seek(0);msvcrt.locking(handle.fileno(),msvcrt.LK_UNLCK,1)
        handle.close()


def adopt_legacy(target):
    """Reuse verified old cache bytes; never remove source before destination verifies."""
    old=get_user_data_dir()/'chroma_art'
    if old.resolve()==target.resolve() or not (old/'index.json').is_file():return
    try:
        legacy=json.loads((old/'index.json').read_text(encoding='utf-8'))
        if legacy.get('schema')!=1 or not isinstance(legacy.get('cards'),dict):return
        try:current=json.loads((target/'index.json').read_text(encoding='utf-8'))
        except (OSError,ValueError):current={'schema':1,'heroes':{},'cards':{}}
        migrated=[]
        for key,row in legacy['cards'].items():
            sha=row.get('sha256','');ext=row.get('extension','.jpg')
            if row.get('reference_only') or not re.fullmatch('[0-9a-f]{64}',sha) or ext not in ('.jpg','.png','.webp'):continue
            source=old/'images'/(sha+ext);dest=target/'images'/(sha+ext)
            if source.is_symlink() or source.parent.is_symlink() or source.parent.is_junction():continue
            if not source.is_file() or hashlib.sha256(source.read_bytes()).hexdigest()!=sha:continue
            dest.parent.mkdir(parents=True,exist_ok=True)
            if not dest.is_file() or hashlib.sha256(dest.read_bytes()).hexdigest()!=sha:shutil.copy2(source,dest)
            if hashlib.sha256(dest.read_bytes()).hexdigest()!=sha:raise ValueError('Legacy card copy verification failed')
            current['cards'].setdefault(key,row);migrated.append((source,dest))
        target.mkdir(parents=True,exist_ok=True)
        write_text_atomic(target/'index.json',json.dumps(current,ensure_ascii=False))
        for source,dest in migrated:
            if source.resolve().is_relative_to(old.resolve()) and source.read_bytes()==dest.read_bytes():source.unlink()
        # Keep legacy metadata: it is small and makes an interrupted adoption retryable.
    except (OSError,ValueError):
        from utils.core.logging import get_logger
        get_logger().warning('[CHROMA-ART] Legacy cache adoption incomplete; source retained')
