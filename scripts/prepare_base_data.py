"""Prepare pinned, verified base data during builds, never during app startup."""
import hashlib
import json
from pathlib import Path
import requests

ROOT=Path(__file__).resolve().parents[1]

def git_sha(data):
    return hashlib.sha1(b'blob %d\0'%len(data)+data).hexdigest()

def prepare(root=ROOT):
    from concurrent.futures import ThreadPoolExecutor
    assets=root/'assets/base-data'
    sources=json.loads((assets/'sources.json').read_text(encoding='utf-8'))
    stage=root/'build/base-data-parts';stage.mkdir(parents=True,exist_ok=True)
    def fetch(row):
        path=stage/row['name']
        data=path.read_bytes() if path.is_file() else b''
        if len(data)!=row['size'] or git_sha(data)!=row['sha']:
            response=requests.get(row['url'],timeout=(10,90));response.raise_for_status();data=response.content
            if len(data)!=row['size'] or git_sha(data)!=row['sha']:raise ValueError('Base data checksum mismatch: '+row['name'])
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(data)
        return row['name'],data
    with ThreadPoolExecutor(max_workers=3) as pool:parts=dict(pool.map(fetch,sources['files']))
    target=root/'injection/tools/hashes.game.txt';target.parent.mkdir(parents=True,exist_ok=True)
    temporary=target.with_suffix('.tmp')
    checksum=hashlib.sha256()
    with temporary.open('wb') as output:
        for index in range(9):
            data=parts[f'hashes.game.txt.{index}'].rstrip(b'\n')+b'\n';output.write(data);checksum.update(data)
    temporary.replace(target)
    manifest=json.loads(parts['skin-manifest.json'])
    if not any(p.startswith('skins/') for p,sha,size in manifest.get('files',[])):raise ValueError('Empty skin manifest')
    (assets/'skin-manifest.json').write_bytes(parts['skin-manifest.json'])
    resources=[{'name':p,'size':size,'sha':sha,'url':f"https://raw.githubusercontent.com/Alban1911/LeagueSkins/{manifest['commit']}/{p}"} for p,sha,size in manifest['files'] if p.startswith('resources/') and '..' not in Path(p).parts]
    with ThreadPoolExecutor(max_workers=3) as pool:
        for name,data in pool.map(fetch,resources):
            dest=assets/name;dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(data)
    (assets/'bundle.json').write_text(json.dumps({'schema':1,'hash_bytes':target.stat().st_size,'hash_sha256':checksum.hexdigest(),'hash_commit':sources['hash_commit'],'skin_commit':manifest['commit']},indent=2),encoding='utf-8')
    print('Verified bundled hashes:',target.stat().st_size,'bytes; skin metadata:',len(manifest['files']),'entries')

if __name__=='__main__':prepare()
