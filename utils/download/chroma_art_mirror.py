"""Verified incremental art downloads from the aarose GitHub mirror."""
import hashlib
import io
import re
import time
from concurrent.futures import ThreadPoolExecutor,as_completed
from PIL import Image
from utils.core.atomic_file import atomic_write

BASE='https://raw.githubusercontent.com/nekox41/aarose/master/'
MANIFEST=BASE+'Skin/manifest.json'

def validate_manifest(data):
    if not isinstance(data,dict) or data.get('schema')!=1 or not isinstance(data.get('files'),list):raise ValueError('Invalid card manifest')
    seen=set()
    for row in data['files']:
        hero,parent,skin=(str(row.get(key,'')) for key in ('hero_id','parent_skin_id','skin_id'))
        ext=row.get('extension')
        if not all(value.isdigit() for value in (hero,parent,skin)) or ext not in ('.jpg','.png','.webp'):raise ValueError('Invalid card identity')
        if row.get('path')!=f'Skin/{hero}/{parent}/{skin}{ext}' or skin in seen:raise ValueError('Unsafe or duplicate card path')
        if not re.fullmatch('[0-9a-f]{64}',row.get('sha256','')) or not isinstance(row.get('bytes'),int) or not 0<row['bytes']<=8*1024*1024:raise ValueError('Invalid card checksum or size')
        seen.add(skin)
    if data.get('count')!=len(seen):raise ValueError('Card manifest count mismatch')
    return data


def download_mirror_card(sync,source,pause=True,deadline=None):
    with sync.disk_lock:
        return _download_mirror_card(sync,source,pause,deadline)

def _download_mirror_card(sync,source,pause=True,deadline=None):
    key=source['skin_id']
    with sync.lock:old=dict(sync.index['cards'].get(key,{}))
    if old.get('sha256')==source['sha256'] and sync.valid_cached(old):return
    if pause:sync.wait()
    row=dict(source,status='failed',reference_only=False)
    try:
        with sync.session().get(BASE+source['path'],stream=True,timeout=(3,5)) as response:
            response.raise_for_status();data=bytearray();deadline=deadline or time.monotonic()+15
            for chunk in response.iter_content(65536):
                if time.monotonic()>deadline:raise TimeoutError('Card download timeout')
                data.extend(chunk)
                if len(data)>source['bytes']:raise ValueError('Card size mismatch')
        if len(data)!=source['bytes'] or hashlib.sha256(data).hexdigest()!=source['sha256']:raise ValueError('Card checksum mismatch')
        with Image.open(io.BytesIO(data)) as image:
            if image.size!=(source['width'],source['height']):raise ValueError('Card dimensions mismatch')
            image.verify()
        path=sync.root/'images'/(source['sha256']+source['extension']);path.parent.mkdir(parents=True,exist_ok=True)
        with atomic_write(path,'wb',durable=False) as handle:handle.write(data)
        row.update(status='available',url=BASE+source['path'])
    except InterruptedError:raise
    except Exception:
        if sync.valid_cached(old):return
    with sync.lock:sync.index['cards'][key]=row
    sync.save()

def sync_github(sync):
    manifest=validate_manifest(sync.json(MANIFEST))
    from utils.core.atomic_file import write_text_atomic
    import json
    with sync.disk_lock:
        sync.root.mkdir(parents=True,exist_ok=True)
        write_text_atomic(sync.root/'github-manifest.json',json.dumps(manifest,ensure_ascii=False))
    def fetch(source):
        return download_mirror_card(sync,source)
    try:
        with ThreadPoolExecutor(max_workers=sync.workers,thread_name_prefix='GithubChromaArt') as pool:
            jobs=[pool.submit(fetch,row) for row in manifest['files']]
            for job in as_completed(jobs):
                try:job.result()
                except InterruptedError:
                    for pending in jobs:pending.cancel()
                    raise
        with sync.lock:
            sync.index['mirror_source']=MANIFEST
            sync.index['mirror_catalog_version']=manifest.get('catalog_version')
            sync.index['mirror_count']=manifest['count']
            sync.index['mirror_complete']=all(sync.index['cards'].get(row['skin_id'],{}).get('sha256')==row['sha256'] and sync.valid_cached(sync.index['cards'][row['skin_id']]) for row in manifest['files'])
    finally:sync.save(force=True)
    return sync.index


def ensure_cached_card(skin_id):
    import json
    from utils.download.chroma_art import shared_art_sync,cached_chroma_card
    from utils.core.atomic_file import write_text_atomic
    cached=cached_chroma_card(skin_id)
    if cached:return cached
    sync=shared_art_sync();deadline=time.monotonic()+15
    try:
        try:manifest=validate_manifest(json.loads((sync.root/'github-manifest.json').read_text(encoding='utf-8')))
        except (OSError,ValueError):
            response=sync.session().get(MANIFEST,timeout=(3,5));response.raise_for_status()
            manifest=validate_manifest(json.loads(response.content))
            with sync.disk_lock:
                sync.root.mkdir(parents=True,exist_ok=True)
                write_text_atomic(sync.root/'github-manifest.json',json.dumps(manifest,ensure_ascii=False))
        row=next((row for row in manifest['files'] if row['skin_id']==str(skin_id)),None)
        if row and time.monotonic()<deadline:
            download_mirror_card(sync,row,pause=False,deadline=deadline)
            sync.save(force=True)
    except Exception:
        return None
    return cached_chroma_card(skin_id)
