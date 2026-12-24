import hashlib
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from party.discovery.lobby_matcher import LobbyMatcher
from party.network import direct_party
from party.network.stun_client import STUN_SERVERS


class StunServersTests(unittest.TestCase):
    def test_domestic_stun_servers_are_first(self):
        self.assertEqual(
            STUN_SERVERS[:3],
            [
                ("stun.miwifi.com", 3478),
                ("stun.qq.com", 3478),
                ("stun.chat.bilibili.com", 3478),
            ],
        )


class LobbyMatcherPartyIdTests(unittest.TestCase):
    def test_get_lobby_party_id_returns_string(self):
        lcu = MagicMock()
        lcu.get.return_value = {"partyId": "abc-123-party"}
        matcher = LobbyMatcher(lcu, MagicMock())
        self.assertEqual(matcher.get_lobby_party_id(), "abc-123-party")

    def test_get_lobby_party_id_returns_none_when_missing(self):
        lcu = MagicMock()
        lcu.get.return_value = {}
        matcher = LobbyMatcher(lcu, MagicMock())
        self.assertIsNone(matcher.get_lobby_party_id())


class DirectPartyHelpersTests(unittest.TestCase):
    def test_endpoint_sorting_prefers_public_ipv6_then_ipv4_then_lan(self):
        endpoints = [
            ("192.168.1.10", 5000),
            ("1.2.3.4", 6000),
            ("2409:8a00::1", 7000),
        ]
        sorted_eps = direct_party._sort_endpoints(endpoints)
        self.assertEqual(sorted_eps[0][0], "2409:8a00::1")
        self.assertEqual(sorted_eps[1][0], "1.2.3.4")
        self.assertEqual(sorted_eps[2][0], "192.168.1.10")

    def test_find_cached_party_skin(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"LOCALAPPDATA": tmp}):
                cache_dir = direct_party.get_party_cache_dir()
                data = b"fake-zip-content"
                digest = hashlib.sha256(data).hexdigest()
                zip_path = cache_dir / f"103001_{digest[:8]}.zip"
                zip_path.write_bytes(data)

                found = direct_party.find_cached_party_skin(103001, digest)
                self.assertEqual(found, zip_path)
                self.assertIsNone(direct_party.find_cached_party_skin(999999))


if __name__ == "__main__":
    unittest.main()
