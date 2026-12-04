"""Enumerate and cache Tencent's real chroma loading cards in the background."""
import hashlib
import io
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import urlsplit
from PIL import Image
from utils.core.atomic_file import write_text_atomic, atomic_write
from utils.core.paths import get_user_data_dir,get_chroma_art_dir
from utils.core.logging import get_logger
from utils.download.skin_cache import network_session

CATALOG='https://game.gtimg.cn/images/lol/act/img/js/heroList/hero_list.js'
HERO='https://game.gtimg.cn/images/lol/act/img/js/hero/{}.js'
CARDS='https://game.gtimg.cn/images/lol/act/img/skinloading/'
HUB='https://game.gtimg.cn/images/lol/act/a20230715chromahub/skin/site5-'
UUID=re.compile(r'^[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}$')
log=get_logger()


def card_urls(skin):
    """Only explicit loading paths and validated native instance IDs, no parent fallback."""
    result=[]
    identity=str(skin.get('instanceId') or '')
    if UUID.fullmatch(identity):
        result.extend([CARDS+identity.lower()+'.jpg',HUB+identity.lower()+'.jpg'])
    for field in ('loadingImg','chromaImg'):
        value=skin.get(field)
        if isinstance(value,str) and value.startswith(CARDS):
            parsed=urlsplit(value)
            if parsed.scheme=='https' and parsed.netloc=='game.gtimg.cn':result.append(value)
    return list(dict.fromkeys(result))


class ChromaArtSync:
    def __init__(self,root=None,state=None,session_factory=network_session,workers=2):
        self.root=Path(root) if root else get_chroma_art_dir()
        self.index_path=self.root/'index.json'
        self.state=state
        self.session_factory=session_factory
        self.workers=max(1,min(8,workers))
        self.deadline=None
        self.disk_lock=threading.RLock()
        self.lock=threading.RLock()
        self.local=threading.local()
        self.last_save=0
        try:
            self.index=json.loads(self.index_path.read_text(encoding='utf-8'))
            if not isinstance(self.index,dict) or self.index.get('schema')!=1 or not isinstance(self.index.get('heroes'),dict) or not isinstance(self.index.get('cards'),dict):raise ValueError()
        except (OSError,ValueError):self.index={'schema':1,'heroes':{},'cards':{}}

    def session(self):
        if not hasattr(self.local,'session'):self.local.session=self.session_factory()
        return self.local.session

    def wait(self):
        if self.deadline and time.monotonic()>=self.deadline:raise TimeoutError('Card deadline')
        while self.state and getattr(self.state,'phase',None) in ('ChampSelect','FINALIZATION','GameStart','InProgress','Reconnect'):
            if getattr(self.state,'stop',False):raise InterruptedError('Application stopping')
            time.sleep(.25)
        if self.state and getattr(self.state,'stop',False):raise InterruptedError('Application stopping')

    def save(self,force=False):
        with self.lock:
            if force or time.monotonic()-self.last_save>2:
                self.root.mkdir(parents=True,exist_ok=True)
                write_text_atomic(self.index_path,json.dumps(self.index,ensure_ascii=False,separators=(',',':')))
                self.last_save=time.monotonic()

    def json(self,url):
        self.wait()
        response=self.session().get(url,timeout=(3,10))
        response.raise_for_status()
        if len(response.content)>8*1024*1024:raise ValueError('Oversized metadata')
        return json.loads(response.content)

    def valid_cached(self,row):
        digest=row.get('sha256','')
        if not re.fullmatch('[0-9a-f]{64}',digest):return False
        extension=row.get('extension','.jpg')
        if extension not in ('.jpg','.png','.webp'):return False
        if row.get('reference_only'):return True
        path=self.root/'images'/(digest+extension)
        try:return hashlib.sha256(path.read_bytes()).hexdigest()==digest
        except OSError:return False

    def download(self,skin,parent=None,refresh=False):
        self.wait()
        with self.disk_lock:
            return self._download(skin,parent,refresh)

    def _download(self,skin,parent=None,refresh=False):
        key=str(skin['skinId'])
        with self.lock:old=dict(self.index['cards'].get(key,{}))
        if not refresh and old.get('instance_id')==skin.get('instanceId') and self.valid_cached(old):
            if parent and parent.get('sha256')==old.get('sha256'):old['status']='shares_parent'
            return old
        row={'skin_id':key,'hero_id':str(skin.get('heroId','')),'parent_skin_id':str(skin.get('chromasBelongId','')),'name':skin.get('name',''),'instance_id':skin.get('instanceId',''),'candidates':card_urls(skin),'status':'unresolved'}
        transient=False
        invalid=False
        row["attempts"]=[]
        for url in row['candidates']:
            self.wait()
            try:
                with self.session().get(url,stream=True,timeout=(3,5)) as response:
                    row["attempts"].append({"url":url,"http":response.status_code})
                    if response.status_code==404:
                        # Consume small error bodies so the CDN connection can
                        # be reused across thousands of missing normal chromas.
                        consumed=0
                        for chunk in response.iter_content(4096):
                            consumed+=len(chunk)
                            if consumed>8192:break
                        continue
                    response.raise_for_status()
                    data=bytearray();deadline=min(time.monotonic()+15,self.deadline or float('inf'))
                    for chunk in response.iter_content(65536):
                        if time.monotonic()>deadline:raise TimeoutError('Card deadline')
                        data.extend(chunk)
                        if len(data)>8*1024*1024:raise ValueError('Oversized card')
                with Image.open(io.BytesIO(data)) as image:
                    width,height=image.size
                    if image.format not in ('JPEG','PNG','WEBP') or width<100 or height<width*1.3 or max(width,height)>4096:
                        raise ValueError('Not a portrait loading card')
                    image.verify()
                digest=hashlib.sha256(data).hexdigest()
                # Store the original encoded bytes with their real extension.
                extension='.png' if data[:8]==b'\x89PNG\r\n\x1a\n' else '.webp' if data[:4]==b'RIFF' else '.jpg'
                path=self.root/'images'/(digest+extension)
                if str(skin.get('chromas'))=='1':
                    path.parent.mkdir(parents=True,exist_ok=True)
                    with atomic_write(path,'wb',durable=False) as handle:handle.write(data)
                row.update(status='available',url=url,sha256=digest,extension=extension,width=width,height=height,bytes=len(data),reference_only=str(skin.get('chromas'))!='1')
                if parent and parent.get('sha256')==digest:row['status']='shares_parent'
                break
            except InterruptedError:raise
            except ValueError:
                invalid=True
            except Exception:
                transient=True
        if row['status']=='unresolved':
            row['status']='failed' if transient else 'not_loading_card' if invalid else 'not_available' if row['candidates'] else 'unresolved'
        if row['status']=='failed' and old.get('status')=='available' and self.valid_cached(old):
            row=dict(old,refresh_failed=True)
        with self.lock:self.index['cards'][key]=row
        self.save()
        return row

    def hero(self,identity,version):
        key=str(identity)
        with self.lock:
            if self.index['heroes'].get(key,{}).get('version')==version and self.index['heroes'][key].get('complete'):
                rows=[row for row in self.index['cards'].values() if row.get('hero_id')==key]
                if all(row.get('status') in ('not_available','not_loading_card','unresolved') or self.valid_cached(row) for row in rows):return
        data=self.json(HERO.format(key));skins=data.get('skins')
        if not isinstance(skins,list):raise ValueError('Invalid hero metadata')
        parents={str(s['skinId']):s for s in skins if isinstance(s,dict) and s.get('skinId')}
        complete=True
        parent_rows={}
        for skin in skins:
            if not isinstance(skin,dict) or str(skin.get('chromas'))!='1':continue
            parent=parents.get(str(skin.get('chromasBelongId')))
            parent_key=str(skin.get('chromasBelongId'))
            if parent and parent_key not in parent_rows:parent_rows[parent_key]=self.download(parent,refresh=True)
            parent_row=parent_rows.get(parent_key)
            row=self.download(skin,parent_row,refresh=True)
            if row['status']=='failed' or row.get('refresh_failed'):complete=False
        with self.lock:self.index['heroes'][key]={'version':version,'complete':complete}
        self.save()

    def prune_reference_images(self):
        """Parents are downloaded to compare hashes, not kept as extra art cache."""
        with self.lock:
            keep={row.get('sha256') for row in self.index['cards'].values() if row.get('parent_skin_id') not in ('','0',None)}
            for row in self.index['cards'].values():
                if row.get('parent_skin_id') not in ('','0',None):continue
                digest=row.get('sha256','');extension=row.get('extension','.jpg')
                if not re.fullmatch('[0-9a-f]{64}',digest) or extension not in ('.jpg','.png','.webp'):continue
                row['reference_only']=True
                if digest not in keep:
                    path=self.root/'images'/(digest+extension)
                    try:path.unlink(missing_ok=True)
                    except OSError:pass

    def run(self):
        catalog=self.json(CATALOG)
        heroes=catalog.get('hero')
        if not isinstance(heroes,list) or not heroes:raise ValueError('Empty hero catalog')
        identities=sorted({str(hero['heroId']) for hero in heroes if str(hero.get('heroId','')).isdigit()},key=int)
        version=str(catalog.get('version',''))+'|'+str(catalog.get('fileTime',''))
        errors=0
        try:
            with ThreadPoolExecutor(max_workers=self.workers,thread_name_prefix='ChromaCards') as pool:
                futures={pool.submit(self.hero,identity,version):identity for identity in identities}
                for future in as_completed(futures):
                    try:future.result()
                    except InterruptedError:
                        for job in futures:job.cancel()
                        raise
                    except Exception:
                        errors+=1
                        log.warning('[CHROMA-ART] Hero %s lookup failed; will retry next startup',futures[future])
            with self.lock:
                self.index['catalog_version']=version
                self.index['catalog_heroes']=len(identities)
                self.index['enumeration_complete']=errors==0
                statuses={}
                for row in self.index['cards'].values():
                    if not row.get('parent_skin_id') or row['parent_skin_id']=='0':continue
                    status=row['status'];statuses[status]=statuses.get(status,0)+1
                self.index['summary']=statuses
            log.info('[CHROMA-ART] %s heroes enumerated; %s; errors=%s',len(identities),statuses,errors)
        finally:
            self.prune_reference_images()
            self.save(force=True)
        return self.index

_start_lock=threading.RLock()
_active_sync=None

def shared_art_sync():
    global _active_sync
    with _start_lock:
        if _active_sync is None:_active_sync=ChromaArtSync()
        return _active_sync

_thread=None

def start_chroma_art_sync(state):
    global _thread
    with _start_lock:
        if _thread and _thread.is_alive():return
        def work():
            try:
                run_background_sync(state)
            except InterruptedError:log.info('[CHROMA-ART] Stopped; will resume on next startup')
            except Exception:log.warning('[CHROMA-ART] Catalog unavailable; will retry next startup')
        _thread=threading.Thread(target=work,daemon=True,name='ChromaArtStartup')
        _thread.start()


def cached_chroma_card(skin_id):
    """Return a verified independent loading image, never a preview/parent fallback."""
    sync=shared_art_sync()
    try:
        latest=json.loads(sync.index_path.read_text(encoding='utf-8'))
        row=latest.get('cards',{}).get(str(skin_id),{})
    except (OSError,ValueError):row=sync.index['cards'].get(str(skin_id),{})
    if row.get('status')!='available' or row.get('reference_only') or not sync.valid_cached(row):return None
    return sync.root/'images'/(row['sha256']+row.get('extension','.jpg'))


def run_background_sync(state=None):
    from utils.download.chroma_art_storage import art_process_guard, adopt_legacy
    while not getattr(state,'stop',False):
        with art_process_guard() as acquired:
            if acquired:
                sync=shared_art_sync()
                adopt_legacy(sync.root)
                # Another process (installer) may have populated the cache.
                with sync.lock:
                    try:sync.index=json.loads(sync.index_path.read_text(encoding='utf-8'))
                    except (OSError,ValueError):pass
                sync.state=state
                return sync.run()
        if state is None:return
        time.sleep(.5)


def ensure_cached_card(skin_id):
    """Fetch a selected chroma from Tencent only, if the background has not reached it."""
    cached=cached_chroma_card(skin_id)
    if cached:return cached
    from utils.download.chroma_art_storage import art_process_guard
    with art_process_guard() as acquired:
        if not acquired:return None
        sync=shared_art_sync()
        # Do not pause this demand behind champ-select background suspension.
        demand=ChromaArtSync(sync.root,session_factory=sync.session_factory,workers=1)
        demand.deadline=time.monotonic()+15
        try:
            data=demand.json(HERO.format(int(skin_id)//1000))
            skins=data.get('skins',[])
            skin=next((s for s in skins if str(s.get('skinId'))==str(skin_id) and str(s.get('chromas'))=='1'),None)
            if skin is None:return None
            parent=next((s for s in skins if str(s.get('skinId'))==str(skin.get('chromasBelongId'))),None)
            row=demand.download(skin,demand.download(parent) if parent else None)
            demand.save(force=True)
            with sync.lock:sync.index=demand.index
            return cached_chroma_card(skin_id) if row.get('status')=='available' else None
        except Exception:
            log.warning('[CHROMA-ART] Selected card unavailable from Tencent: %s',skin_id)
            return None


def run_installer_prefetch():
    from utils.system.shutdown import BackgroundDownloadState
    import psutil
    state=BackgroundDownloadState(started_at=psutil.Process().create_time())
    state.watch_for_quit()
    try:return run_background_sync(state)
    finally:state.finished.set()
