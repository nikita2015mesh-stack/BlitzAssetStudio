import json
from pathlib import Path
import struct
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zlib

from blitz_asset_studio.audio import bank_media, extract_bank
from blitz_asset_studio.blender_worker import read_request
from blitz_asset_studio.catalog import scan
from blitz_asset_studio.formats import FormatHandlers, inspect_file
from blitz_asset_studio.geometry import export_blend, prepare_geometry
from blitz_asset_studio.media import convert
from blitz_asset_studio.unpack import check_dvpl, output_path, unpack_batch


class WorkspaceTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.temp = Path(temporary.name)
        self.root = self.temp / "Tanks Blitz"
        self.root.mkdir()

    def write(self, name, data=b""):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def test_pvr_conversion_preserves_rgba4444_and_mask_channels(self):
        examples = (
            (b"rgba\x04\x04\x04\x04", b"\x2f\xb6", bytes((187, 102, 34, 255))),
            (b"a\0\0\0\x08\0\0\0", b"\x7f", bytes((255, 255, 255, 127))),
            (b"l\0\0\0\x08\0\0\0", b"\x60", bytes((96, 96, 96, 255))),
        )
        for index, (descriptor, pixel, expected) in enumerate(examples):
            with self.subTest(descriptor=descriptor):
                header = struct.pack("<4sI8s9I", b"PVR\x03", 0, descriptor, 0, 0, 1, 1, 1, 1, 1, 1, 0)
                source = self.write(f"mask-{index}.pvr", header + pixel)
                target = self.temp / f"mask-{index}.png"
                with patch("blitz_asset_studio.media.shutil.which", return_value=None):
                    self.assertEqual(convert(self.root, source, target, None), target)
                png = target.read_bytes()
                length, kind = struct.unpack_from(">I4s", png, 33)
                self.assertEqual(kind, b"IDAT")
                self.assertEqual(zlib.decompress(png[41:41 + length]), b"\0" + expected)
                self.assertEqual(source.read_bytes(), header + pixel)

    def test_inventory_and_same_directory_relationship(self):
        self.write("Data/3d/Tanks/German/Test.SCG.DVPL")
        self.write("Data/3d/Tanks/German/Test.sc2")
        self.write("Data/3d/Tanks/GB/Test.sc2")
        self.write("Data/3d/Maps/hg_event/door.sc2")
        self.write("Data/WwiseSound/common/engine.PCK.dvpl")
        self.write("Data/odd.future")
        self.write("Data/no-suffix")
        catalog = scan(self.root)
        self.assertEqual(catalog.inventory()["files"], 7)
        self.assertEqual(catalog.inventory()["formats"]["future"], {"plain": 1, "dvpl": 0})
        self.assertEqual(catalog.inventory()["formats"]["(без расширения)"]["plain"], 1)
        asset, = catalog.search("test", ".SCG", "tanks", "Германия")
        self.assertTrue(asset.packed)
        self.assertEqual(catalog.companion(asset).path, "Data/3d/Tanks/German/Test.sc2")
        self.assertEqual(len(list(catalog.search(fmt="dvpl"))), 2)
        self.assertEqual(next(catalog.search(category="hangars")).name, "door.sc2")
        self.assertEqual(next(catalog.search(category="audio")).format, "pck")

    def test_prepare_geometry_checks_signature_and_uses_a_copy(self):
        source = self.write("tests/Tank.scg", b"SCPG" + struct.pack("<I", 1))
        sc2 = self.write("tests/Tank.sc2", b"SFV2" + struct.pack("<I", 52))
        with prepare_geometry(self.root, sc2, None) as (copy, title):
            self.assertEqual(title, "Tank")
            self.assertNotEqual(copy, source)
            self.assertEqual(copy.read_bytes(), source.read_bytes())
            self.assertEqual(inspect_file(copy).version, 1)
        self.assertFalse(copy.exists())
        fake = self.write("bad.scg", b"DDS ")
        with self.assertRaisesRegex(ValueError, "SCPG"):
            with prepare_geometry(self.root, fake, None):
                self.fail("An unrelated file was passed to Blender")

    def test_blender_export_passes_named_request_with_optional_scene_settings(self):
        source = self.write("Карты/Рудники.sc2", b"SFV2" + struct.pack("<I", 52))
        self.write("Карты/Рудники.scg", b"SCPG" + struct.pack("<I", 1))
        blender = self.temp / "blender.exe"
        blender.touch()

        def fake_blender(command, **_kwargs):
            request_path, = command[command.index("--") + 1:]
            request = read_request([request_path])
            self.assertEqual(request["label"], "Рудники")
            self.assertTrue(request["preview"])
            self.assertTrue(Path(request["geometry"]).is_file())
            scene = request["scene"]
            self.assertEqual(Path(scene["source"]), source)
            self.assertNotEqual(Path(scene["scene_path"]), source)
            self.assertTrue(Path(scene["scene_path"]).is_file())
            self.assertIsNone(scene["dvpl"])
            self.assertFalse(scene["textures"])
            self.assertFalse(scene["aim_demo"])
            self.assertEqual((scene["motion"], scene["vehicle_variant"], scene["vehicle_yaml"]), ("", "", ""))
            Path(request["destination"]).write_bytes(b"blend")
            Path(request["receipt"]).write_text(json.dumps({"objects": 1}), encoding="utf-8")
            return CompletedProcess(command, 0)

        output = self.temp / "Карта.blend"
        with patch("blitz_asset_studio.geometry.subprocess.run", side_effect=fake_blender):
            self.assertEqual(export_blend(self.root, source, None, blender, output,
                                          structured=True, textures=False, preview=True), {"objects": 1})
        self.assertEqual(output.read_bytes(), b"blend")

    def test_blender_worker_accepts_both_legacy_scene_requests(self):
        base = ["geometry", "map", "scene.blend", "receipt.json", "preview"]
        scene = ["sc2", "original", "root", "dvpl.exe", "textures", "", "", ""]
        self.assertIsNone(read_request(base)["scene"])
        legacy = read_request(base + scene)
        self.assertFalse(legacy["scene"]["aim_demo"])
        self.assertTrue(legacy["scene"]["textures"])
        self.assertEqual(legacy, read_request(base + scene + [""]))
        vehicle_scene = scene[:6] + ["tank.yaml", "turret_01/gun_01"]
        aiming = read_request(base + vehicle_scene + ["aim"])["scene"]
        self.assertTrue(aiming["aim_demo"])
        self.assertEqual(aiming["vehicle_variant"], "turret_01/gun_01")

    def test_output_guard_protects_client_even_for_external_source(self):
        self.write("tanksblitz.exe")
        with self.assertRaises(ValueError):
            output_path(self.temp / "samples", self.root / "Data" / "new.blend")
        with self.assertRaises(ValueError):
            output_path(self.root, self.root / "data.bin")

    def test_unpack_batch_handles_invalid_input_and_prevents_overwrite(self):
        data = b"SCPG"
        source = self.write("Data/model.scg.dvpl", data + struct.pack("<IIII4s", 4, 4, 0, 0, b"DVPL"))
        broken = self.write("Data/broken.scg.dvpl", b"no footer")
        self.assertEqual(check_dvpl(source), 4)
        destination = self.temp / "out"

        def fake_unpack(_executable, folder):
            input_copy = folder / "payload.dvpl"
            expected = check_dvpl(input_copy)
            output = folder / "payload"
            output.write_bytes(input_copy.read_bytes()[:expected])
            input_copy.unlink()
            return output

        with patch("blitz_asset_studio.unpack.run_dvpl", side_effect=fake_unpack):
            outputs, errors = unpack_batch(self.root, [source, broken], destination, None)
            self.assertEqual(len(outputs), 1)
            self.assertEqual(len(errors), 1)
            self.assertEqual(outputs[0].read_bytes(), data)
            self.assertEqual(check_dvpl(source), 4)
            outputs_again, errors_again = unpack_batch(self.root, [source], destination, None)
            self.assertFalse(outputs_again)
            self.assertEqual(len(errors_again), 1)
            self.assertEqual(outputs[0].read_bytes(), data)

    def test_unknown_format_handler_can_be_registered(self):
        path = self.write("unknown.newtype", b"example")
        info = inspect_file(path)
        registry = FormatHandlers()
        with self.assertRaises(ValueError):
            registry.dispatch(path, info)
        registry.register(".NEWTYPE", lambda source, _info: source.read_bytes())
        self.assertEqual(registry.dispatch(path, info), b"example")

    def test_bnk_extraction_validates_offsets(self):
        def chunk(name, data):
            return struct.pack("<4sI", name, len(data)) + data

        content = b"RIFF-test"
        bank = self.write("test.bnk", chunk(b"BKHD", bytes(28))
                          + chunk(b"DIDX", struct.pack("<III", 7, 0, len(content)))
                          + chunk(b"DATA", content))
        target = self.temp / "extracted"
        files = extract_bank(self.root, bank, target, None)
        self.assertEqual(files, [target / "7.wem"])
        self.assertEqual(files[0].read_bytes(), content)
        bad = self.write("broken.bnk", chunk(b"BKHD", bytes(28))
                         + chunk(b"DIDX", struct.pack("<III", 7, 1, len(content)))
                         + chunk(b"DATA", content))
        with self.assertRaises(ValueError):
            bank_media(bad)


if __name__ == "__main__":
    unittest.main()
