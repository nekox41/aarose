#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Skin sound bank copier.

LeagueSkins packages include META/rose_sounds.json describing VO/SFX sound banks
that should be copied from the player's local game WADs into the base skin paths.
This module reads only the WAD entry tables and copies raw compressed entry bytes
without decompressing/recompressing, writing companion WAD v3.4 mods for CSLOL.
"""

import json
import re
import shutil
import struct
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from utils.core.logging import get_logger
from ..loadingname.loading_name import _client_locale, _xxh64

log = get_logger()

MANIFEST = "META/rose_sounds.json"
FOLDER_PREFIX = "ROSE-SkinSounds-"

_WAD_HEADER_V34 = b"RW\x03\x04" + bytes(264)
_ENTRY_STRUCT = struct.Struct("<QIIIBBHIQ")
_LOCALE_RE = re.compile(r"^[A-Za-z]{2}_[A-Za-z]{2}$")


def _path_hash(path: str) -> int:
    return _xxh64(path.lower().encode("utf-8"))


def locale_wad(game_dir: Path, wad: str) -> Optional[Path]:
    """Return the localized champion WAD matching the client locale, or None."""
    champions_dir = Path(game_dir) / "DATA" / "FINAL" / "Champions"
    if not champions_dir.is_dir():
        return None
    prefix = f"{wad}."
    suffix = ".wad.client"
    matches: List[Tuple[str, Path]] = []
    for path in sorted(champions_dir.glob(f"{wad}.*.wad.client")):
        name = path.name
        if not name.startswith(prefix) or not name.endswith(suffix):
            continue
        loc = name[len(prefix):-len(suffix)]
        if _LOCALE_RE.fullmatch(loc):
            matches.append((loc, path))
    if not matches:
        return None
    locale = _client_locale(game_dir)
    if locale:
        target = locale.lower()
        for loc, path in matches:
            if loc.lower() == target:
                return path
    return matches[0][1] if len(matches) == 1 else None


def _wad_locale(wad_path: Path, wad: str) -> Optional[str]:
    prefix = f"{wad}."
    suffix = ".wad.client"
    name = wad_path.name
    if name.startswith(prefix) and name.endswith(suffix):
        loc = name[len(prefix):-len(suffix)]
        if _LOCALE_RE.fullmatch(loc):
            return loc
    return None


def _read_wad_entries(wad_path: Path, wanted_hashes: Dict[int, List[int]]) -> List[Tuple[int, int, int, int, int, int, int, bytes]]:
    """Read raw compressed entries from a WAD v3 file without decompressing.

    wanted_hashes maps from_hash -> [to_hash, ...].
    Returns list of (to_hash, compressed_size, uncompressed_size, type_flags, duplicate, pad, sha256_prefix, raw_bytes).
    """
    results: List[Tuple[int, int, int, int, int, int, int, bytes]] = []
    with wad_path.open("rb") as f:
        header = f.read(272)
        if len(header) < 272 or header[:2] != b"RW" or header[2] != 3:
            log.warning(f"[SKINSOUNDS] {wad_path.name}: not a WAD v3 file")
            return results
        count = struct.unpack_from("<I", header, 268)[0]
        table_bytes = f.read(count * _ENTRY_STRUCT.size)
        if len(table_bytes) < count * _ENTRY_STRUCT.size:
            log.warning(f"[SKINSOUNDS] {wad_path.name}: truncated entry table")
            return results
        matched = []
        for i in range(count):
            entry = _ENTRY_STRUCT.unpack_from(table_bytes, i * _ENTRY_STRUCT.size)
            name_hash = entry[0]
            if name_hash in wanted_hashes:
                matched.append(entry)
        for name_hash, offset, comp_size, uncomp_size, type_flags, dup, pad, sha_prefix in matched:
            f.seek(offset)
            raw = f.read(comp_size)
            if len(raw) != comp_size:
                log.warning(f"[SKINSOUNDS] {wad_path.name}: truncated entry {name_hash:016x}")
                continue
            for to_hash in wanted_hashes[name_hash]:
                results.append((to_hash, comp_size, uncomp_size, type_flags, dup, pad, sha_prefix, raw))
    return results


def _write_wad_v34(out_path: Path, entries: List[Tuple[int, int, int, int, int, int, int, bytes]]) -> None:
    """Write a minimal WAD v3.4 file with entries sorted ascending by name_hash."""
    entries_sorted = sorted(entries, key=lambda e: e[0])
    data_offset = 272 + len(entries_sorted) * _ENTRY_STRUCT.size
    table = bytearray()
    chunks: List[bytes] = []
    offset = data_offset
    for to_hash, comp_size, uncomp_size, type_flags, dup, pad, sha_prefix, raw in entries_sorted:
        table.extend(_ENTRY_STRUCT.pack(to_hash, offset, comp_size, uncomp_size, type_flags, dup, pad, sha_prefix))
        chunks.append(raw)
        offset += len(raw)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("wb") as f:
        f.write(_WAD_HEADER_V34)
        f.write(struct.pack("<I", len(entries_sorted)))
        f.write(table)
        for chunk in chunks:
            f.write(chunk)


def read_copies(mod_dir: Path) -> List[dict]:
    """Read and validate copy instructions from META/rose_sounds.json."""
    manifest_path = Path(mod_dir) / MANIFEST
    if not manifest_path.is_file():
        return []
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError) as error:
        log.warning(f"[SKINSOUNDS] Failed to read {manifest_path}: {error}")
        return []
    if not isinstance(data, dict) or data.get("version") != 1:
        return []
    raw_copies = data.get("copies")
    if not isinstance(raw_copies, list):
        return []
    copies: List[dict] = []
    for item in raw_copies:
        if not isinstance(item, dict):
            continue
        if (
            isinstance(item.get("wad"), str)
            and isinstance(item.get("from"), str)
            and isinstance(item.get("to"), str)
        ):
            copies.append(item)
    return copies


def build(game_dir: Path, mods_dir: Path, mod_name: str) -> Optional[str]:
    """Build a companion sound mod for `mod_name` from local game WADs.

    Returns the generated mod folder name, or None if nothing was copied.
    Never raises: any error is logged as a warning so injection proceeds.
    """
    if not game_dir or not mod_name or mod_name.startswith(FOLDER_PREFIX):
        return None
    out_dir = Path(mods_dir) / f"{FOLDER_PREFIX}{mod_name}"
    try:
        mod_dir = Path(mods_dir) / mod_name
        copies = read_copies(mod_dir)
        if not copies:
            return None

        grouped: Dict[Path, Dict[int, List[int]]] = {}
        champions_dir = Path(game_dir) / "DATA" / "FINAL" / "Champions"
        for copy in copies:
            wad = copy["wad"]
            localized = bool(copy.get("localized", False))
            if localized:
                src_wad = locale_wad(game_dir, wad)
                if src_wad is None:
                    continue
                loc = _wad_locale(src_wad, wad)
                packaged = copy.get("packagedLocales") or []
                if loc and any(isinstance(p, str) and p.lower() == loc.lower() for p in packaged):
                    continue
            else:
                src_wad = champions_dir / f"{wad}.wad.client"
                if not src_wad.is_file():
                    continue
            from_hash = _path_hash(copy["from"])
            to_hash = _path_hash(copy["to"])
            grouped.setdefault(src_wad, {}).setdefault(from_hash, []).append(to_hash)

        if not grouped:
            return None

        copied_any = False
        wad_out_dir = out_dir / "WAD"
        for src_wad, wanted in grouped.items():
            entries = _read_wad_entries(src_wad, wanted)
            if not entries:
                continue
            _write_wad_v34(wad_out_dir / src_wad.name, entries)
            copied_any = True

        if not copied_any:
            if out_dir.exists():
                shutil.rmtree(out_dir, ignore_errors=True)
            return None

        meta_dir = out_dir / "META"
        meta_dir.mkdir(parents=True, exist_ok=True)
        info = {
            "Author": "aarose",
            "Name": "Skin sounds",
            "Description": mod_name,
            "Version": "1.0.0",
        }
        (meta_dir / "info.json").write_text(json.dumps(info, indent=2), encoding="utf-8")
        return out_dir.name
    except Exception as error:
        log.warning(f"[SKINSOUNDS] Failed to build sound mod for {mod_name}: {error}")
        if out_dir.exists():
            shutil.rmtree(out_dir, ignore_errors=True)
        return None


def sound_mods(game_dir: Optional[Path], mods_dir: Path, names: Sequence[str]) -> List[str]:
    """Build companion sound mods for each mod name in `names`."""
    if not game_dir:
        return []
    generated: List[str] = []
    for name in names:
        if not name or name.startswith(FOLDER_PREFIX):
            continue
        mod = build(game_dir, mods_dir, name)
        if mod and mod not in generated:
            generated.append(mod)
    return generated
