import hashlib
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import requests
from utils.download.network_route import (
    JSDELIVR_HOSTS,
    NodePool,
    RoutedSession,
    to_jsdelivr_url,
)
from utils.download.skin_cache import BudgetSession, SkinCache
from utils.download.skin_sync import Manifest

URL = 'https://raw.githubusercontent.com/Alban1911/LeagueSkins/commit/skins/1/1001.fantome'
HASH_URL = 'https://raw.githubusercontent.com/CommunityDragon/Data/master/hashes.game.txt.0'
NON_RAW_URL = 'https://github.com/owner/repo/releases/latest'
JSDELIVR_URL = 'https://fastly.jsdelivr.net/gh/Alban1911/LeagueSkins@commit/skins/1/1001.fantome'


def response(url, data=b'ok', status=200, kind='application/octet-stream'):
    r = requests.Response()
    r.status_code = status
    r.url = url
    r.headers['Content-Type'] = kind
    r._content = data
    r._content_consumed = True
    return r


class RoutingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.pool = NodePool(['a.example', 'b.example', 'c.example'], self.root / 'nodes.json')
        patcher = patch('utils.download.network_route._pool', self.pool)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_raw_github_skin_prefers_jsdelivr_cdn(self):
        seen = []

        def send(request, **kwargs):
            seen.append((request.url, kwargs))
            return response(request.url)

        with patch.dict(os.environ, {'HTTPS_PROXY': 'http://127.0.0.1:1'}), \
             patch('requests.Session.send', side_effect=send):
            with RoutedSession() as session:
                session.get(URL)
                self.assertFalse(session.trust_env)
        self.assertEqual(seen[0][0], JSDELIVR_URL)
        self.assertEqual(seen[0][1]['proxies'], {})
        self.assertEqual(self.pool.preferred.get('jsdelivr'), 'fastly.jsdelivr.net')

    def test_large_hash_shard_skips_jsdelivr(self):
        self.assertIsNone(to_jsdelivr_url(HASH_URL, 'fastly.jsdelivr.net'))
        with patch('requests.Session.send', side_effect=lambda req, **kw: response(req.url)) as send:
            with RoutedSession() as session:
                session.get(HASH_URL)
        used_url = send.call_args.args[0].url
        self.assertFalse(any(h in used_url for h in JSDELIVR_HOSTS))
        self.assertTrue(used_url.endswith('/' + HASH_URL))

    def test_jsdelivr_failure_falls_back_to_accelerator_pool(self):
        seen = []

        def send(request, **kwargs):
            seen.append(request.url)
            if any(h in request.url for h in JSDELIVR_HOSTS):
                return response(request.url, status=502 if 'fastly' in request.url else 403)
            return response(request.url, status=200)

        with patch('requests.Session.send', side_effect=send):
            with RoutedSession() as session:
                r = session.get(URL)
        self.assertEqual(r.status_code, 200)
        self.assertFalse(any(h in r.url for h in JSDELIVR_HOSTS))
        self.assertTrue(any('fastly.jsdelivr.net' in u for u in seen))

    def test_parallel_probe_picks_healthy_node_beyond_first_three(self):
        pool = NodePool(
            ['n1.example', 'n2.example', 'n3.example', 'n4.example', 'n5.example'],
            self.root / 'nodes5.json',
        )

        def send(request, **kwargs):
            if 'n5.example/' in request.url:
                return response(request.url, status=200)
            return response(request.url, status=502)

        with patch('utils.download.network_route._pool', pool), \
             patch('requests.Session.send', side_effect=send):
            with RoutedSession() as session:
                r = session.get(HASH_URL)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.url, 'https://n5.example/' + HASH_URL)
        self.assertEqual(pool.preferred['raw.githubusercontent.com'], 'n5.example')

    def test_priority_node_and_env_override(self):
        pool = NodePool(
            ['default.example'],
            self.root / 'nodes_prio.json',
            priority_nodes=['priority.example'],
        )
        with patch.dict(os.environ, {'AAROSE_GITHUB_MIRROR_HOST': 'mirror.example'}):
            self.assertEqual(
                pool.candidates('github.com'),
                ['mirror.example', 'priority.example', 'default.example'],
            )

    def test_release_redirect_is_preserved(self):
        def send(request, **kwargs):
            r = response(request.url, status=302, kind='text/html')
            r.headers['Location'] = 'https://github.com/owner/repo/releases/tag/v1'
            return r

        with patch('requests.Session.send', side_effect=send):
            with RoutedSession() as session:
                r = session.get(NON_RAW_URL, allow_redirects=False)
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r.headers['Location'].endswith('/tag/v1'))

    def test_github_text_inside_another_hostname_is_not_rewritten(self):
        url = 'https://github.com.example.invalid/raw.githubusercontent.com/file'
        with patch('requests.Session.send', side_effect=lambda request, **kw: response(request.url)) as send:
            with RoutedSession() as session:
                session.get(url)
        self.assertEqual(send.call_args.args[0].url, url)

    def test_tencent_and_lcu_are_not_rewritten(self):
        with patch('requests.Session.send', side_effect=lambda request, **kw: response(request.url)) as send:
            for url in ['https://game.gtimg.cn/images/lol/card.jpg', 'https://127.0.0.1:1234/lcu']:
                with RoutedSession() as session:
                    session.get(url)
                self.assertEqual(send.call_args.args[0].url, url)

    def test_authorization_is_never_forwarded_to_public_node(self):
        with patch('requests.Session.send', side_effect=lambda request, **kw: response(request.url)) as send:
            with RoutedSession() as session:
                session.get(URL, headers={'Authorization': 'Bearer private'})
        self.assertEqual(send.call_args.args[0].url, URL)
        self.assertEqual(self.pool.preferred, {})

    def test_deadline_prevents_network(self):
        with patch('requests.Session.send') as send:
            with BudgetSession() as session:
                session.deadline = time.monotonic() - 1
                with self.assertRaises(requests.Timeout):
                    session.get(URL)
            send.assert_not_called()

    def test_corrupt_jsdelivr_response_rejects_and_retries(self):
        data = b'verified skin'
        sha = hashlib.sha1(b'blob %d\0' % len(data) + data).hexdigest()
        target = self.root / 'skin.fantome'
        target.write_bytes(b'old')

        def send(request, **kwargs):
            if 'fastly.jsdelivr.net/' in request.url:
                return response(request.url, b'bad')
            self.assertEqual(target.read_bytes(), b'old')
            return response(request.url, data)

        with patch('requests.Session.send', side_effect=send), \
             patch('utils.download.skin_cache.network_session', side_effect=BudgetSession):
            SkinCache().fetch(
                Manifest('commit', {'skins/1/1001.fantome': (sha, len(data))}),
                'skins/1/1001.fantome',
                target,
                time.monotonic() + 15,
            )
        self.assertEqual(target.read_bytes(), data)
        self.assertNotEqual(self.pool.preferred.get('jsdelivr'), 'fastly.jsdelivr.net')


if __name__ == '__main__':
    unittest.main()
