from pathlib import Path
from types import SimpleNamespace
import struct
from tempfile import TemporaryDirectory
import unittest
import zlib

from blitz_asset_studio.animation import Channel, Clip, Track, read_clip, skeletal_channels
from blitz_asset_studio.scene import SceneReadError, _Reader, read_scene
from blitz_asset_studio.scene_model import Scene, material_config, resolve_reference, select_motion_references


def _clip(version, times):
    channels = b"DVAC" + struct.pack("<BBH", 3, 0, 0) if version == 1 else b"ACC2" + bytes((1, 1, 16, 0))
    keys = b"".join(struct.pack("<4f", time, 2.0, 3.0, 4.0) for time in times)
    track = b"node-hi\0hi\0\0DVAT" + struct.pack("<II", 1, 0) + channels + struct.pack("<I", len(times)) + keys
    data = struct.pack("<fI", 1.0, 1) + track + bytes(4)
    return b"DVAF" + struct.pack("<III", version, zlib.crc32(data), len(data)) + data


class ResearchTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)

    def test_animation_versions_preserve_key_order_and_check_crc(self):
        path = self.root / "example.anim"
        for version in (1, 2):
            with self.subTest(version=version):
                data = _clip(version, (0.0, 1.0, 0.5))
                path.write_bytes(data)
                clip = read_clip(path)
                self.assertEqual(clip.version, version)
                track, = clip.tracks
                self.assertEqual(track.target, "node-hi")
                channel, = track.channels
                self.assertEqual(channel.keys[1], (1.0, 2.0, 3.0, 4.0))
                self.assertFalse(channel.ordered)
                path.write_bytes(data[:-1] + b"\1")
                with self.assertRaisesRegex(SceneReadError, "CRC32"):
                    read_clip(path)

    def test_scene_reader_checks_archive_bounds(self):
        path = self.root / "scene.sc2"
        prefix = struct.pack("<4sII2sHII", b"SFV2", 53, 1, b"KA", 1, 0, 0)
        root_archive = struct.pack("<2sHIH", b"KA", 2, 1, 10) + b"#hierarchy"
        root_archive += struct.pack("<IIIBI", 12, 1, 12, 27, 0)
        path.write_bytes(prefix + root_archive)
        version, _, archive, tail = read_scene(path)
        self.assertEqual((version, archive, tail), (53, {"#hierarchy": []}, 0))
        path.write_bytes(prefix + root_archive[:-1])
        with self.assertRaises(SceneReadError):
            read_scene(path)

    def test_string_table_preserves_geometry_when_only_material_label_is_invalid(self):
        def archive(field):
            names = (field, b"\xe0O*\x0b\xff\x01")
            strings = b"".join(struct.pack("<H", len(name)) + name for name in names)
            return b"KA" + struct.pack("<HI", 2, 2) + strings + struct.pack("<IIIIBI", 7, 8, 1, 7, 4, 8)

        self.assertEqual(_Reader(archive(b"materialName")).archive(), {"materialName": "DAVA material e04f2a0bff01"})
        with self.assertRaisesRegex(SceneReadError, "кодировка"):
            _Reader(archive(b"name")).archive()

    def test_acc2_signed_rotation_and_half_time(self):
        channel = b"ACC2" + bytes((2, 3, 6, 1)) + struct.pack("<I", 1)
        channel += struct.pack("<e4b", 0.5, 63, 63, 63, -63)
        track = b"node-hi\0hi\0\0DVAT" + struct.pack("<IB", 1, 1) + bytes(3) + channel
        data = struct.pack("<fI", 1.0, 1) + track + bytes(4)
        path = self.root / "example.anim"
        path.write_bytes(b"DVAF" + struct.pack("<III", 2, zlib.crc32(data), len(data)) + data)
        channel, = read_clip(path).tracks[0].channels
        self.assertEqual(channel.keys, ((0.5, 0.5, 0.5, 0.5, -0.5),))

    def test_skeletal_channels_preserve_independent_translation_and_rotation_times(self):
        translation = Channel(0, 0, ((0.0, 0.0, 0.0, 0.0), (1.0, 1.0, 0.0, 0.0)))
        rotation = Channel(1, 1, ((0.25, 0.0, 0.0, 0.0, 1.0), (0.5, 0.0, 0.0, 1.0, 0.0)))
        clip = Clip(1, 1.0, (Track("bone", "Bone", (translation, rotation)),), 0, 0)
        channels, times = skeletal_channels(clip, {"bone"})
        self.assertEqual(times, (0.0, 0.25, 0.5, 1.0))
        self.assertEqual(channels, {"bone": {0: translation.keys, 1: rotation.keys}})

    def test_reference_resolves_platform_texture_and_rejects_escape(self):
        data = self.root / "Game" / "Data"
        data.mkdir(parents=True)
        source = data / "scene.sc2.dvpl"
        texture = data / "color.dx11.dds.dvpl"
        texture.touch()
        outside = self.root / "outside.dds"
        outside.touch()
        self.assertEqual(resolve_reference(data.parent, source, "~res:/color.tex"), texture)
        self.assertIsNone(resolve_reference(data.parent, source, "../../outside.dds"))

    def test_motion_selection_prefers_complete_reference_and_reports_unknown_query(self):
        onshoot = "../Animations/skin_onshoot.anim"
        nested = "other/" + onshoot
        scene = Scene(53, [
            SimpleNamespace(name="Башня", motions=(onshoot, onshoot, "skin_idle.anim")),
            SimpleNamespace(name="Корпус", motions=(nested,)),
        ], {}, 0)
        self.assertEqual(select_motion_references(scene, onshoot), {0: onshoot})
        self.assertEqual(select_motion_references(scene, "ONSHOOT"), {0: onshoot, 1: nested})
        with self.assertRaisesRegex(ValueError, "Уточните имя клипа"):
            select_motion_references(scene, "skin_")
        with self.assertRaisesRegex(ValueError, "клип «unknown» отсутствует"):
            select_motion_references(scene, "unknown")

    def test_material_uses_parent_default_and_child_overrides(self):
        parent = {"materialName": "Hull", "configArchive_0": {
            "configName": "Default", "textures": {"albedo": "hull.tex", "normalmap": "normal.tex"},
        }}
        child = {"parentMaterialKey": 3, "textures": {"albedo": "variant.tex"}}
        scene = Scene(53, [], {3: parent, 8: child}, 0)
        config, key = material_config(scene, 8)
        self.assertEqual(key, 3)
        self.assertEqual(config["textures"], {"albedo": "variant.tex", "normalmap": "normal.tex"})
        fallback, _ = material_config(scene, 8, "Skin_01")
        self.assertEqual(fallback["textures"], config["textures"])
