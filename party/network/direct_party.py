"""Authenticated UDP fallback when friends exchange their current direct tokens."""

import asyncio
import base64
import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import socket
import struct
import tempfile
import time
from pathlib import Path

from .stun_client import StunClient
from utils.core.logging import get_logger

PREFIX = "ROSE:D:"
MAX_PACKET = 4096
MAX_PEERS = 8
# File transfer constants (MTU-safe chunk payload)
MSG_SKIN_OFFER = b"\x01"
MSG_SKIN_NEED = b"\x02"
MSG_SKIN_HAVE = b"\x03"
MSG_SKIN_CHUNK = b"\x04"
MSG_SKIN_ACK = b"\x05"
CHUNK_SIZE = 1100
SLIDING_WINDOW = 16
CHUNK_TIMEOUT = 0.25
MAX_CHUNK_RETRIES = 5
_CHUNK_HEADER = struct.Struct(">QQII8s")

log = get_logger()


def get_party_cache_dir() -> Path:
    """Return %LOCALAPPDATA%\\aarose\\skins\\party_cache (created on demand)."""
    base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    cache_dir = Path(base) / "aarose" / "skins" / "party_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    return cache_dir


def find_cached_party_skin(skin_id: int, sha256: str = "") -> Path | None:
    """Find a cached party skin zip by exact sha256 prefix or skin_id."""
    cache_dir = get_party_cache_dir()
    if sha256:
        exact = cache_dir / f"{skin_id}_{sha256[:8]}.zip"
        if exact.is_file():
            return exact
    matches = sorted(cache_dir.glob(f"{skin_id}_*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
    return matches[0] if matches else None


def _sort_endpoints(endpoints):
    """Order candidate addresses: public IPv6 > public IPv4 (UPnP/STUN) > LAN IPv4."""
    def key(ep):
        host, _ = ep
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            return (9, host)
        if ip.version == 6 and ip.is_global:
            return (0, host)
        if ip.version == 4 and ip.is_global:
            return (1, host)
        if ip.version == 4:
            return (2, host)
        return (3, host)
    seen = set()
    ordered = []
    for ep in sorted(endpoints, key=key):
        if ep not in seen:
            seen.add(ep)
            ordered.append(ep)
    return ordered[:10]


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
        # File transfer state
        self._on_skin_status = None
        self._outgoing = {}   # (sid, sha256) -> dict(chunks, total, acked, event)
        self._incoming = {}   # (sid, sha256_prefix) -> dict(skin_id, sha256, size, total, chunks)
        self._transfer_tasks = set()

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
        self.addresses = _sort_endpoints(self.addresses)
        self.tasks.extend(asyncio.create_task(self._receive(sock)) for sock in self.sockets.values())
        self.tasks.append(asyncio.create_task(self._send_loop()))

    def token(self):
        payload = json.dumps([self.sid, self.secret.hex(), self.addresses], separators=(",", ":"))
        return PREFIX + base64.urlsafe_b64encode(payload.encode()).decode()

    def set_skin_status_callback(self, callback):
        """callback(sid, status) where status is 'ready' | 'receiving' | 'downloading'."""
        self._on_skin_status = callback

    def add_peer_signal(self, sid, raw_key, endpoints):
        """Register or update a peer from Worker signaling (endpoints + 32-byte hex key)."""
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
        addresses = _sort_endpoints(addresses)
        shared = hashlib.sha256(b"aarose-party-v1" + b"".join(sorted((key, self.secret)))).digest()
        if sid not in self.peers or self.peers[sid][0] != shared:
            self.received.pop(sid, None)
        self.peers[sid] = (shared, addresses)
        return sid

    def is_peer_direct(self, sid) -> bool:
        entry = self.received.get(sid)
        return bool(entry and time.monotonic() - entry[1] < 8)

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
                if body[:1] in (MSG_SKIN_OFFER, MSG_SKIN_NEED, MSG_SKIN_HAVE, MSG_SKIN_CHUNK, MSG_SKIN_ACK):
                    await self._handle_transfer_packet(signature, body, source)
                    continue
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

    async def _send_raw(self, sid, body: bytes):
        entry = self.peers.get(sid)
        if not entry:
            return
        key, addresses = entry
        packet = hmac.digest(key, body, "sha256") + body
        if len(packet) > MAX_PACKET:
            return
        loop = asyncio.get_running_loop()
        for host, port in list(addresses):
            family = socket.AF_INET6 if ":" in host else socket.AF_INET
            sock = self.sockets.get(family)
            if sock:
                try:
                    await loop.sock_sendto(sock, packet, (host, port))
                except OSError:
                    continue

    async def offer_skin(self, sid: int, zip_path: Path, skin_id: int, chroma_id=None, champion_id=None):
        """Broadcast a SKIN_OFFER to a connected direct peer."""
        if sid not in self.peers or not zip_path.is_file():
            return False
        data = await asyncio.to_thread(zip_path.read_bytes)
        sha256 = hashlib.sha256(data).hexdigest()
        chunks = [data[i:i + CHUNK_SIZE] for i in range(0, len(data), CHUNK_SIZE)] or [b""]
        self._outgoing[(sid, sha256)] = {
            "chunks": chunks,
            "total": len(chunks),
            "acked": set(),
            "event": asyncio.Event(),
        }
        payload = json.dumps({
            "from": self.sid,
            "to": sid,
            "skin_id": int(skin_id),
            "chroma_id": chroma_id,
            "champion_id": champion_id,
            "filename": zip_path.name,
            "size": len(data),
            "sha256": sha256,
            "total_chunks": len(chunks),
        }, separators=(",", ":")).encode()
        await self._send_raw(sid, MSG_SKIN_OFFER + payload)
        return True

    def _notify_skin_status(self, sid: int, status: str):
        if self._on_skin_status:
            try:
                self._on_skin_status(sid, status)
            except Exception:
                pass

    async def _handle_transfer_packet(self, signature: bytes, body: bytes, source):
        msg_type = body[:1]
        if msg_type == MSG_SKIN_CHUNK:
            if len(body) < 1 + _CHUNK_HEADER.size:
                return
            sid, recipient, seq, total, sha_prefix = _CHUNK_HEADER.unpack_from(body, 1)
            chunk_data = body[1 + _CHUNK_HEADER.size:]
            if recipient != self.sid or sid not in self.peers:
                return
            key, addresses = self.peers[sid]
            if not hmac.compare_digest(signature, hmac.digest(key, body, "sha256")):
                return
            key_hex = sha_prefix.hex()
            state = self._incoming.get((sid, key_hex))
            if not state or total != state["total"] or seq >= total:
                return
            state["chunks"][seq] = chunk_data
            ack = json.dumps({
                "from": self.sid,
                "to": sid,
                "sha256": state["sha256"],
                "seq": seq,
            }, separators=(",", ":")).encode()
            await self._send_raw(sid, MSG_SKIN_ACK + ack)
            if len(state["chunks"]) == total:
                self._incoming.pop((sid, key_hex), None)
                raw = b"".join(state["chunks"][i] for i in range(total))
                if hashlib.sha256(raw).hexdigest() == state["sha256"]:
                    dest = get_party_cache_dir() / f"{state['skin_id']}_{state['sha256'][:8]}.zip"
                    tmp = dest.with_suffix(".zip.tmp")
                    await asyncio.to_thread(tmp.write_bytes, raw)
                    await asyncio.to_thread(os.replace, tmp, dest)
                    log.info("[PARTY] Received skin %s via direct P2P (%d bytes)", dest.name, len(raw))
                    self._notify_skin_status(sid, "ready")
                else:
                    log.warning("[PARTY] SHA-256 mismatch for skin %s from %s", state["skin_id"], sid)
            return

        payload = json.loads(body[1:])
        sid = payload.get("from")
        recipient = payload.get("to")
        if type(sid) is not int or recipient != self.sid or sid not in self.peers:
            return
        key, _ = self.peers[sid]
        if not hmac.compare_digest(signature, hmac.digest(key, body, "sha256")):
            return

        if msg_type == MSG_SKIN_OFFER:
            skin_id = int(payload.get("skin_id") or 0)
            sha256 = str(payload.get("sha256") or "")
            total = int(payload.get("total_chunks") or 0)
            size = int(payload.get("size") or 0)
            if not skin_id or len(sha256) != 64 or total <= 0:
                return
            if find_cached_party_skin(skin_id, sha256):
                reply = json.dumps({"from": self.sid, "to": sid, "sha256": sha256, "skin_id": skin_id}, separators=(",", ":")).encode()
                await self._send_raw(sid, MSG_SKIN_HAVE + reply)
                self._notify_skin_status(sid, "ready")
                return
            prefix_hex = bytes.fromhex(sha256[:16]).hex()
            self._incoming[(sid, prefix_hex)] = {
                "skin_id": skin_id,
                "sha256": sha256,
                "size": size,
                "total": total,
                "chunks": {},
            }
            self._notify_skin_status(sid, "receiving")
            reply = json.dumps({"from": self.sid, "to": sid, "sha256": sha256, "skin_id": skin_id}, separators=(",", ":")).encode()
            await self._send_raw(sid, MSG_SKIN_NEED + reply)
        elif msg_type == MSG_SKIN_HAVE:
            sha256 = str(payload.get("sha256") or "")
            self._outgoing.pop((sid, sha256), None)
            self._notify_skin_status(sid, "ready")
        elif msg_type == MSG_SKIN_NEED:
            sha256 = str(payload.get("sha256") or "")
            if (sid, sha256) in self._outgoing:
                task = asyncio.create_task(self._send_chunks(sid, sha256))
                self._transfer_tasks.add(task)
                task.add_done_callback(self._transfer_tasks.discard)
        elif msg_type == MSG_SKIN_ACK:
            sha256 = str(payload.get("sha256") or "")
            seq = payload.get("seq")
            out = self._outgoing.get((sid, sha256))
            if out and type(seq) is int:
                out["acked"].add(seq)
                out["event"].set()

    async def _send_chunks(self, sid: int, sha256: str):
        out = self._outgoing.get((sid, sha256))
        if not out:
            return
        chunks = out["chunks"]
        total = out["total"]
        acked = out["acked"]
        event = out["event"]
        sha_prefix = bytes.fromhex(sha256[:16])

        base = 0
        while base < total and (sid, sha256) in self._outgoing:
            end = min(total, base + SLIDING_WINDOW)
            pending = [i for i in range(base, end) if i not in acked]
            for attempt in range(MAX_CHUNK_RETRIES + 1):
                if not pending:
                    break
                for seq in pending:
                    header = _CHUNK_HEADER.pack(self.sid, sid, seq, total, sha_prefix)
                    await self._send_raw(sid, MSG_SKIN_CHUNK + header + chunks[seq])
                event.clear()
                try:
                    await asyncio.wait_for(event.wait(), timeout=CHUNK_TIMEOUT)
                except asyncio.TimeoutError:
                    pass
                pending = [i for i in range(base, end) if i not in acked]
            if pending:
                log.warning("[PARTY] Direct skin transfer to %s timed out at chunk %d/%d", sid, pending[0], total)
                break
            while base < total and base in acked:
                base += 1

        self._outgoing.pop((sid, sha256), None)

    async def close(self):
        for task in list(self._transfer_tasks) + self.tasks:
            task.cancel()
        await asyncio.gather(*list(self._transfer_tasks) + self.tasks, return_exceptions=True)
        for sock in self.sockets.values():
            sock.close()
        if self.mapping:
            await asyncio.to_thread(self._update_mapping, True)
