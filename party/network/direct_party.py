"""Authenticated UDP fallback when friends exchange their current direct tokens."""

import asyncio
import base64
import hashlib
import hmac
import ipaddress
import json
import secrets
import socket
import time

from .stun_client import StunClient
from utils.core.logging import get_logger

PREFIX = "ROSE:D:"
MAX_PACKET = 4096
MAX_PEERS = 8
log = get_logger()


class DirectParty:
    def __init__(self, summoner_id, name, changed):
        self.sid = summoner_id
        self.name = name
        self.changed = changed
        self.secret = secrets.token_bytes(32)
        self.sockets = {}
        self.addresses = []
        self.peers = {}
        self.received = {}
        self.tasks = []
        self.state = None
        self.sequence = 0
        self.mapping = None
        self.mapping_description = "aarose-" + secrets.token_hex(8)

    async def start(self):
        import psutil

        interfaces = list(psutil.net_if_addrs().values())
        for family, bind in ((socket.AF_INET, "0.0.0.0"), (socket.AF_INET6, "::")):
            try:
                sock = socket.socket(family, socket.SOCK_DGRAM)
            except OSError:
                continue
            try:
                if family == socket.AF_INET6:
                    sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
                sock.bind((bind, 0))
                sock.setblocking(False)
            except OSError:
                sock.close()
                continue
            self.sockets[family] = sock
            port = sock.getsockname()[1]
            candidates = []
            for entries in interfaces:
                for entry in entries:
                    if entry.family != family:
                        continue
                    ip = ipaddress.ip_address(entry.address.split("%", 1)[0])
                    if not (ip.is_loopback or ip.is_link_local or ip.is_unspecified):
                        candidates.append((str(ip), port))
            self.addresses.extend(sorted(set(candidates), key=lambda a: not ipaddress.ip_address(a[0]).is_global)[:4])
        if socket.AF_INET in self.sockets:
            port = self.sockets[socket.AF_INET].getsockname()[1]
            endpoint = await asyncio.to_thread(self._map_port, port)
            if endpoint:
                self.addresses.insert(0, endpoint)
                self.tasks.append(asyncio.create_task(self._renew_mapping()))
            try:
                mapped = await asyncio.wait_for(StunClient(timeout=1).discover(self.sockets[socket.AF_INET]), 3)
                if mapped:
                    self.addresses.insert(0, (mapped.external_ip, mapped.external_port))
            except (OSError, TimeoutError):
                pass
        if not self.addresses:
            raise RuntimeError("No usable IPv4 or IPv6 address for direct Party Mode")
        self.tasks.extend(asyncio.create_task(self._receive(sock)) for sock in self.sockets.values())
        self.tasks.append(asyncio.create_task(self._send_loop()))

    def token(self):
        payload = json.dumps([self.sid, self.secret.hex(), self.addresses], separators=(",", ":"))
        return PREFIX + base64.urlsafe_b64encode(payload.encode()).decode()

    def add(self, token):
        if not token.startswith(PREFIX) or len(token) > 1600:
            raise ValueError("Invalid direct token")
        sid, raw_key, endpoints = json.loads(base64.urlsafe_b64decode(token[len(PREFIX):]))
        key = bytes.fromhex(raw_key)
        if type(sid) is not int or sid <= 0 or sid == self.sid or len(key) != 32:
            raise ValueError("Invalid direct peer")
        if sid not in self.peers and len(self.peers) >= MAX_PEERS:
            raise ValueError("Too many direct peers")
        if not isinstance(endpoints, list) or not 1 <= len(endpoints) <= 10:
            raise ValueError("Invalid direct endpoints")
        addresses = []
        for host, port in endpoints:
            ip = ipaddress.ip_address(host)
            if ip.is_multicast or ip.is_unspecified or ip.is_link_local or type(port) is not int or not 1 <= port <= 65535:
                raise ValueError("Invalid direct endpoint")
            addresses.append((str(ip), port))
        shared = hashlib.sha256(b"aarose-party-v1" + b"".join(sorted((key, self.secret)))).digest()
        if sid not in self.peers or self.peers[sid][0] != shared:
            self.received.pop(sid, None)
        self.peers[sid] = (shared, addresses)
        return sid

    def members(self):
        now = time.monotonic()
        return [record for _, seen, record in self.received.copy().values() if now - seen < 8]

    def _map_port(self, port):
        try:
            import miniupnpc
            router = miniupnpc.UPnP()
            router.discoverdelay = 400
            if not router.discover():
                return None
            router.selectigd()
            external = ipaddress.IPv4Address(router.externalipaddress())
            if not external.is_global or router.getspecificportmapping(port, "UDP"):
                return None
            if router.addportmapping(port, "UDP", router.lanaddr, port, self.mapping_description, "", 120):
                self.mapping = (router, port)
                return str(external), port
        except Exception as error:
            log.debug("[PARTY] UPnP unavailable: %s", error)
        return None

    def _update_mapping(self, remove=False):
        router, port = self.mapping
        try:
            entry = router.getspecificportmapping(port, "UDP")
            if entry and entry[:3] == (router.lanaddr, port, self.mapping_description):
                if remove:
                    router.deleteportmapping(port, "UDP")
                else:
                    router.addportmapping(port, "UDP", router.lanaddr, port, self.mapping_description, "", 120)
        except Exception as error:
            log.debug("[PARTY] UPnP mapping update failed: %s", error)

    async def _renew_mapping(self):
        while True:
            await asyncio.sleep(60)
            renewal = asyncio.create_task(asyncio.to_thread(self._update_mapping))
            try:
                await asyncio.shield(renewal)
            except asyncio.CancelledError:
                await renewal
                raise

    async def _receive(self, sock):
        loop = asyncio.get_running_loop()
        while True:
            try:
                packet, source = await loop.sock_recvfrom(sock, MAX_PACKET + 1)
                if len(packet) > MAX_PACKET or len(packet) < 33:
                    continue
                signature, body = packet[:32], packet[32:]
                sid, recipient, seq, name, skin = json.loads(body)
                if type(sid) is not int or recipient != self.sid or sid not in self.peers:
                    continue
                key, addresses = self.peers[sid]
                if not hmac.compare_digest(signature, hmac.digest(key, body, "sha256")):
                    continue
                previous = self.received.get(sid)
                if type(seq) is not int or (previous and seq <= previous[0]):
                    continue
                if not isinstance(name, str) or (skin is not None and not isinstance(skin, dict)):
                    continue
                address = source[:2]
                if address not in addresses and len(addresses) < 12:
                    addresses.append(address)
                record = {"summoner_id": sid, "summoner_name": name[:100], "skin": skin}
                self.received[sid] = (seq, time.monotonic(), record)
                if not previous or previous[2] != record or time.monotonic() - previous[1] >= 8:
                    self.changed()
            except (ValueError, TypeError, OSError, RecursionError):
                await asyncio.sleep(0.01)

    async def send(self):
        self.sequence += 1
        loop = asyncio.get_running_loop()
        for sid, (key, addresses) in list(self.peers.items()):
            body = json.dumps([self.sid, sid, self.sequence, self.name, self.state],
                              separators=(",", ":")).encode()
            packet = hmac.digest(key, body, "sha256") + body
            if len(packet) > MAX_PACKET:
                continue
            for host, port in list(addresses):
                family = socket.AF_INET6 if ":" in host else socket.AF_INET
                sock = self.sockets.get(family)
                if sock:
                    try:
                        await loop.sock_sendto(sock, packet, (host, port))
                    except OSError:
                        continue

    async def _send_loop(self):
        online = set()
        while True:
            await self.send()
            current = {member["summoner_id"] for member in self.members()}
            if online != current:
                online = current
                self.changed()
            await asyncio.sleep(0.5)

    async def close(self):
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        for sock in self.sockets.values():
            sock.close()
        if self.mapping:
            await asyncio.to_thread(self._update_mapping, True)
