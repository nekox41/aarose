import hashlib
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
import requests
from utils.download.network_route import RoutedSession,NodePool
from utils.download.skin_cache import BudgetSession,SkinCache
from utils.download.skin_sync import Manifest

URL='https://raw.githubusercontent.com/Alban1911/LeagueSkins/commit/skins/1/1001.fantome'

def response(url,data=b'ok',status=200,kind='application/octet-stream'):
    r=requests.Response();r.status_code=status;r.url=url;r.headers['Content-Type']=kind
    r._content=data;r._content_consumed=True
    return r

class RoutingTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.pool=NodePool(['a.example','b.example','c.example'],self.root/'nodes.json')
        patcher=patch('utils.download.network_route._pool',self.pool);patcher.start();self.addCleanup(patcher.stop)

    def test_default_accelerates_without_system_proxy(self):
        seen=[]
        def send(request,**kwargs):seen.append((request.url,kwargs));return response(request.url)
        with patch.dict(os.environ,{'HTTPS_PROXY':'http://127.0.0.1:1'}),patch('requests.Session.send',side_effect=send):
            with RoutedSession() as session:
                session.get(URL)
                self.assertFalse(session.trust_env)
        self.assertEqual(seen[0][0],'https://a.example/'+URL)
        self.assertEqual(seen[0][1]['proxies'],{})

    def test_runtime_factory_defaults_to_acceleration(self):
        from utils.download.skin_cache import network_session
        with patch('utils.download.skin_cache.get_config_option',side_effect=lambda section,key,default:default),patch('requests.Session.send',side_effect=lambda request,**kw:response(request.url)) as send:
            with network_session() as session:session.get(URL)
        self.assertTrue(send.call_args.args[0].url.startswith('https://a.example/'))
        self.assertEqual(send.call_args.kwargs['proxies'],{})

    def test_release_redirect_is_preserved(self):
        def send(request,**kwargs):
            r=response(request.url,status=302,kind='text/html');r.headers['Location']='https://github.com/owner/repo/releases/tag/v1';return r
        with patch('requests.Session.send',side_effect=send):
            with RoutedSession() as session:r=session.get('https://github.com/owner/repo/releases/latest',allow_redirects=False)
        self.assertEqual(r.status_code,302)
        self.assertTrue(r.headers['Location'].endswith('/tag/v1'))

    def test_github_text_inside_another_hostname_is_not_rewritten(self):
        url='https://github.com.example.invalid/raw.githubusercontent.com/file'
        with patch('requests.Session.send',side_effect=lambda request,**kw:response(request.url)) as send:
            with RoutedSession() as session:session.get(url)
        self.assertEqual(send.call_args.args[0].url,url)

    def test_custom_proxy_uses_original_url(self):
        seen=[]
        def send(request,**kwargs):seen.append((request.url,kwargs));return response(request.url)
        with patch('requests.Session.send',side_effect=send):
            with RoutedSession('custom','socks5h://127.0.0.1:1080') as session:session.get(URL)
        self.assertEqual(seen[0][0],URL)
        self.assertEqual(seen[0][1]['proxies']['https'],'socks5h://127.0.0.1:1080')
        self.assertEqual(self.pool.preferred,{})

    def test_legacy_system_mode_is_acceleration_without_proxy(self):
        with patch('requests.Session.send',side_effect=lambda request,**kw:response(request.url)) as send:
            with RoutedSession('system') as session:session.get(URL)
        self.assertTrue(send.call_args.args[0].url.startswith('https://a.example/'))
        self.assertEqual(send.call_args.kwargs['proxies'],{})

    def test_tencent_lcu_and_explicit_direct_are_not_rewritten(self):
        with patch('requests.Session.send',side_effect=lambda request,**kw:response(request.url)) as send:
            for url in ['https://game.gtimg.cn/images/lol/card.jpg','https://127.0.0.1:1234/lcu']:
                with RoutedSession() as session:session.get(url)
                self.assertEqual(send.call_args.args[0].url,url)
            with RoutedSession('direct') as session:session.get(URL)
            self.assertEqual(send.call_args.args[0].url,URL)

    def test_failed_node_switches_and_caches_success(self):
        def send(request,**kwargs):return response(request.url,status=502 if 'a.example/' in request.url else 200)
        with patch('requests.Session.send',side_effect=send) as calls:
            with RoutedSession() as session:
                session.get(URL);session.get(URL)
        urls=[c.args[0].url for c in calls.call_args_list]
        self.assertEqual(urls,['https://a.example/'+URL,'https://b.example/'+URL,'https://b.example/'+URL])
        self.assertTrue((self.root/'nodes.json').is_file())

    def test_html_success_page_is_not_accepted_as_file(self):
        def send(request,**kwargs):return response(request.url,kind='text/html' if 'a.example/' in request.url else 'application/json')
        with patch('requests.Session.send',side_effect=send):
            with RoutedSession() as session:r=session.get(URL)
        self.assertTrue(r.url.startswith('https://b.example/'))

    def test_authorization_is_never_forwarded_to_public_node(self):
        with patch('requests.Session.send',side_effect=lambda request,**kw:response(request.url)) as send:
            with RoutedSession() as session:session.get(URL,headers={'Authorization':'Bearer private'})
        self.assertEqual(send.call_args.args[0].url,URL)
        self.assertEqual(self.pool.preferred,{})

    def test_all_failed_nodes_do_not_fall_back_to_direct(self):
        with patch('requests.Session.send',side_effect=lambda request,**kw:response(request.url,status=502)) as send:
            with RoutedSession() as session:
                with self.assertRaises(requests.ConnectionError):session.get(URL)
        self.assertEqual(send.call_count,3)
        self.assertTrue(all(call.args[0].url!=URL for call in send.call_args_list))

    def test_deadline_prevents_network(self):
        with patch('requests.Session.send') as send:
            with BudgetSession() as session:
                session.deadline=time.monotonic()-1
                with self.assertRaises(requests.Timeout):session.get(URL)
            send.assert_not_called()

    def test_corrupt_node_retries_without_replacing_old_archive(self):
        data=b'verified skin';sha=hashlib.sha1(b'blob %d\0'%len(data)+data).hexdigest()
        target=self.root/'skin.fantome';target.write_bytes(b'old')
        def send(request,**kwargs):
            if 'a.example/' in request.url:return response(request.url,b'bad')
            self.assertEqual(target.read_bytes(),b'old')
            return response(request.url,data)
        with patch('requests.Session.send',side_effect=send),patch('utils.download.skin_cache.network_session',side_effect=BudgetSession):
            SkinCache().fetch(Manifest('commit',{'skins/1/1001.fantome':(sha,len(data))}),'skins/1/1001.fantome',target,time.monotonic()+15)
        self.assertEqual(target.read_bytes(),data)
        self.assertEqual(self.pool.preferred['raw.githubusercontent.com'],'b.example')

if __name__=='__main__':unittest.main()
