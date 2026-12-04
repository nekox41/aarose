"""GitHub download routing using the node catalog published by github.akams.cn."""
import json
import re
import threading
import time
from urllib.parse import urlsplit
import requests
from config import APP_USER_AGENT,get_config_float,get_config_option
from utils.core.paths import get_assets_dir,get_user_data_dir
from utils.core.atomic_file import write_text_atomic

GITHUB_HOSTS=frozenset({'github.com','api.github.com','raw.githubusercontent.com','gist.githubusercontent.com','codeload.github.com','objects.githubusercontent.com','release-assets.githubusercontent.com'})

class NodePool:
    def __init__(self,nodes=None,path=None):
        self.nodes=nodes;self.path=path;self.preferred={};self.failed={};self.lock=threading.RLock();self.loaded=False

    def _load(self):
        if self.loaded:return
        if self.nodes is None:
            data=json.loads((get_assets_dir()/'github-accelerator-nodes.json').read_text(encoding='utf-8'))
            self.nodes=[host for host in data['nodes'] if isinstance(host,str) and re.fullmatch(r'[a-z0-9.-]+\.[a-z0-9-]+',host)]
        self.path=self.path or get_user_data_dir()/'state/github-accelerator.json'
        try:
            data=json.loads(self.path.read_text(encoding='utf-8'))
            if time.time()-float(data.get('updated',0))<86400:
                self.preferred={host:node for host,node in data.get('preferred',{}).items() if host in GITHUB_HOSTS and node in self.nodes}
        except (OSError,ValueError,TypeError):pass
        self.loaded=True

    def candidates(self,host):
        with self.lock:
            self._load()
            candidates=list(dict.fromkeys([self.preferred.get(host)]+self.nodes))
            return [node for node in candidates if node and self.failed.get((host,node),0)<time.monotonic()][:3]

    def reset_failures(self):
        with self.lock:self.failed.clear()

    def reject(self,host,node):
        with self.lock:
            self._load();self.failed[host,node]=time.monotonic()+300
            if self.preferred.get(host)==node:self.preferred.pop(host,None)

    def success(self,host,node):
        with self.lock:
            self._load()
            if self.preferred.get(host)==node:return
            self.preferred[host]=node
            try:write_text_atomic(self.path,json.dumps({'updated':time.time(),'preferred':self.preferred}))
            except OSError:pass

_pool=NodePool()

class RoutedSession(requests.Session):
    def __init__(self,mode='accelerated',proxy_url=''):
        super().__init__()
        self.mode='accelerated' if mode=='system' else mode
        self.deadline=None
        self.trust_env=False  # Never inherit OS/environment proxies implicitly.
        self.headers['User-Agent']=APP_USER_AGENT
        self.accelerator_node=None
        if self.mode=='custom':
            parsed=urlsplit(proxy_url)
            if parsed.scheme not in ('http','https','socks5','socks5h') or not parsed.hostname:raise ValueError('Invalid download proxy URL')
            self.proxies.update(http=proxy_url,https=proxy_url)
        elif self.mode not in ('accelerated','direct'):raise ValueError('Invalid download route')

    def request(self,method,url,**kwargs):
        parsed=urlsplit(url);host=parsed.hostname
        headers=requests.structures.CaseInsensitiveDict(self.headers)
        headers.update(kwargs.get('headers') or {})
        public=(not self.auth and not kwargs.get('auth') and not parsed.username and
                not headers.get('Authorization') and not headers.get('Cookie') and not kwargs.get('cookies'))
        if self.mode!='accelerated' or host not in GITHUB_HOSTS or method.upper() not in ('GET','HEAD') or not public or kwargs.get('proxies'):
            return super().request(method,url,**kwargs)
        if parsed.scheme!='https':raise ValueError('GitHub acceleration requires HTTPS')
        deadline=self.deadline or time.monotonic()+max(1,min(120,get_config_float('Downloads','wait_seconds',15)))
        final_response=None
        for node in _pool.candidates(host):
            remaining=deadline-time.monotonic()
            if remaining<=0:break
            route=dict(kwargs)
            requested=route.get('timeout') or (3,5)
            if isinstance(requested,(int,float)):requested=(requested,requested)
            route['timeout']=(min(requested[0] or 3,3,remaining),min(requested[1] or 5,5,remaining))
            try:
                response=super().request(method,'https://'+node+'/'+url,**route)
            except requests.RequestException:
                _pool.reject(host,node);continue
            response.aarose_accelerator_node=node
            response.aarose_origin_host=host
            official_redirect=(urlsplit(response.url or '').hostname in GITHUB_HOSTS and kwargs.get('allow_redirects',True))
            html=response.status_code==200 and 'text/html' in response.headers.get('Content-Type','').lower()
            if official_redirect or response.status_code in (401,403,404,408,429) or response.status_code>=500 or html:
                _pool.reject(host,node)
                if final_response is not None:final_response.close()
                final_response=response
                continue
            if final_response is not None:final_response.close()
            self.accelerator_node=node
            _pool.success(host,node)
            return response
        if final_response is not None:
            # A real 404 must remain distinguishable from a network failure.
            if final_response.status_code==404:return final_response
            final_response.close()
        raise requests.ConnectionError('GitHub 加速节点不可用，请更换网络或在代理设置中指定代理。')

    def reject_response(self,response):
        node=getattr(response,'aarose_accelerator_node',None)
        host=getattr(response,'aarose_origin_host',None)
        if node and host:_pool.reject(host,node)
        return bool(node and host)

def create_network_session():
    return RoutedSession(get_config_option('Downloads','proxy_mode','accelerated') or 'accelerated',get_config_option('Downloads','proxy_url','') or '')
