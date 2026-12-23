import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from injection.loadingname.loading_name import _xxh64
from injection.mods.skin_sounds import (
    FOLDER_PREFIX,
    MANIFEST,
    build,
    sound_mods,
)

ENTRY_STRUCT = struct.Struct("<QIIIBBHQ")
HEADER_V34 = b"RW\x03\x04" + bytes(264)

SFX_FROM = "ASSETS/Sounds/Wwise2016/SFX/Characters/Yasuo/Skins/Skin09/Yasuo_Skin09_SFX_audio.bnk"
SFX_TO = "ASSETS/Sounds/Wwise2016/SFX/Characters/Yasuo/Skins/Base/Yasuo_Base_SFX_audio.bnk"
VO_FROM = "ASSETS/Sounds/Wwise2016/VO/en_US/Characters/Yasuo/Skins/Skin09/Yasuo_Skin09_VO_audio.bnk"
VO_TO = "ASSETS/Sounds/Wwise2016/VO/en_US/Characters/Yasuo/Skins/Base/Yasuo_Base_VO_audio.bnk"


def _make_wad(path: Path, entries):
    """Write a minimal WAD v3.4 file. entries: list of (name_hash, raw_bytes, uncomp_size, type_flags, sha_prefix)."""
    entries_sorted = sorted(entries, key=lambda e: e[0])
    offset = 272 + len(entries_sorted) * ENTRY_STRUCT.size
    table = bytearray()
    data = bytearray()
    for name_hash, raw, uncomp_size, type_flags, sha_prefix in entries_sorted:
        table.extend(ENTRY_STRUCT.pack(name_hash, offset, len(raw), uncomp_size, type_flags, 0, 0, sha_prefix))
        data.extend(raw)
        offset += len(raw)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(HEADER_V34 + struct.pack("<I", len(entries_sorted)) + table + data)


def _read_wad_map(path: Path):
    blob = path.read_bytes()
    assert blob[:4] == b"RW\x03\x04"
    count = struct.unpack_from("<I", blob, 268)[0]
    result = {}
    for i in range(count):
        name_hash, offset, comp_size, uncomp_size, type_flags, dup, pad, sha_prefix = ENTRY_STRUCT.unpack_from(blob, 272 + i * 32)
        result[name_hash] = (blob[offset:offset + comp_size], uncomp_size, type_flags, sha_prefix)
    return result


class SkinSoundsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.game_dir = root / "Game"
        self.mods_dir = root / "mods"
        self.mods_dir.mkdir(parents=True)

        # Config/LeagueClientSettings.yaml sits next to Game/
        cfg = root / "Config" / "LeagueClientSettings.yaml"
        cfg.parent.mkdir(parents=True)
        cfg.write_text('install:\n    globals:\n        locale: "zh_CN"\n', encoding="utf-8")

        self.sfx_bytes = b"SFX_RAW_COMPRESSED_DATA"
        self.vo_bytes = b"VO_RAW_COMPRESSED_DATA"
        champions = self.game_dir / "DATA" / "FINAL" / "Champions"
        _make_wad(
            champions / "Yasuo.wad.client",
            [(_xxh64(SFX_FROM.lower().encode("utf-8")), self.sfx_bytes, 100, 3, 0x1122334455667788)],
        )
        _make_wad(
            champions / "Yasuo.zh_CN.wad.client",
            [(_xxh64(VO_FROM.lower().encode("utf-8")), self.vo_bytes, 200, 4, 0x8877665544332211)],
        )

    def _write_manifest(self, mod_name: str, copies):
        manifest_path = self.mods_dir / mod_name / MANIFEST
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        manifest_path.write_text(json.dumps({"version": 1, "copies": copies}), encoding="utf-8")

    def test_copies_sfx_and_localized_vo_preserving_raw_bytes(self):
        mod_name = "Yasuo_Skin09"
        self._write_manifest(mod_name, [
            {"wad": "Yasuo", "localized": False, "packagedLocales": [], "from": SFX_FROM, "to": SFX_TO},
            {"wad": "Yasuo", "localized": True, "packagedLocales": [], "from": VO_FROM, "to": VO_TO},
        ])

        result = build(self.game_dir, self.mods_dir, mod_name)
        self.assertEqual(result, f"{FOLDER_PREFIX}{mod_name}")

        out_dir = self.mods_dir / result
        info = json.loads((out_dir / "META" / "info.json").read_text(encoding="utf-8"))
        self.assertEqual(info["Author"], "aarose")
        self.assertEqual(info["Description"], mod_name)

        sfx_map = _read_wad_map(out_dir / "WAD" / "Yasuo.wad.client")
        sfx_to_hash = _xxh64(SFX_TO.lower().encode("utf-8"))
        self.assertEqual(sfx_map[sfx_to_hash], (self.sfx_bytes, 100, 3, 0x1122334455667788))

        vo_map = _read_wad_map(out_dir / "WAD" / "Yasuo.zh_CN.wad.client")
        vo_to_hash = _xxh64(VO_TO.lower().encode("utf-8"))
        self.assertEqual(vo_map[vo_to_hash], (self.vo_bytes, 200, 4, 0x8877665544332211))

    def test_skips_vo_when_locale_is_packaged(self):
        mod_name = "Yasuo_Packaged"
        self._write_manifest(mod_name, [
            {"wad": "Yasuo", "localized": True, "packagedLocales": ["zh_CN"], "from": VO_FROM, "to": VO_TO},
        ])

        result = build(self.game_dir, self.mods_dir, mod_name)
        self.assertIsNone(result)
        self.assertFalse((self.mods_dir / f"{FOLDER_PREFIX}{mod_name}").exists())

    def test_no_manifest_returns_none_without_creating_dir(self):
        mod_name = "Yasuo_NoSounds"
        (self.mods_dir / mod_name).mkdir()
        result = build(self.game_dir, self.mods_dir, mod_name)
        self.assertIsNone(result)
        self.assertFalse((self.mods_dir / f"{FOLDER_PREFIX}{mod_name}").exists())

    def test_sound_mods_skips_prefixed_and_deduplicates(self):
        mod_name = "Yasuo_Party"
        self._write_manifest(mod_name, [
            {"wad": "Yasuo", "localized": False, "packagedLocales": [], "from": SFX_FROM, "to": SFX_TO},
        ])
        generated = sound_mods(self.game_dir, self.mods_dir, [mod_name, f"{FOLDER_PREFIX}{mod_name}", mod_name])
        self.assertEqual(generated, [f"{FOLDER_PREFIX}{mod_name}"])

    def test_prepare_skin_mods_includes_sound_mod(self):
        from injection.core.injector import SkinInjector

        mod_name = "Yasuo_Injected"
        self._write_manifest(mod_name, [
            {"wad": "Yasuo", "localized": False, "packagedLocales": [], "from": SFX_FROM, "to": SFX_TO},
        ])
        fake_zip = self.mods_dir / f"{mod_name}.fantome"
        fake_zip.write_bytes(b"zip")

        injector = SkinInjector.__new__(SkinInjector)
        injector.game_dir = self.game_dir
        injector.mods_dir = self.mods_dir
        injector.zips_dir = self.mods_dir
        injector.zip_resolver = MagicMock()
        injector.zip_resolver.resolve_zip.return_value = fake_zip
        injector.mod_manager = MagicMock()
        injector.mod_manager.extract_zip_to_mod.return_value = self.mods_dir / mod_name

        with patch("injection.core.injector.build_loading_name", return_value=None), \
             patch("injection.loadingname.loading_art.build"):
            mod_names = injector.prepare_skin_mods("skin_157009", self.mods_dir, champion_id=157, classic=False)

        self.assertEqual(mod_names, [mod_name, f"{FOLDER_PREFIX}{mod_name}"])


if __name__ == "__main__":
    unittest.main()
