import json
import struct
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from blitz_asset_studio.crossout import find_client, meshes, scan
from blitz_asset_studio.desktop_crossout import card, load_parts


class CrossoutCatalog(unittest.TestCase):
    def test_variants_and_missing_paths(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            stats = {"items": {"Cab": {"kind": "cabin"}, "Wheel": {}},
                     "paths": {"a.mdl": "Cab", "b.mdl": "Cab"}}
            names = {"parts": {"b.mdl": {"name": "Cab skin"}, "c.mdl": {"name": "Trim"}}}
            (root / "stats.json").write_text(json.dumps(stats))
            (root / "names.json").write_text(json.dumps(names))
            rows = load_parts(root)
            self.assertEqual(rows["Cab"][1], ["a.mdl", "b.mdl"])
            self.assertIn("cab skin", rows["Cab"][2])
            self.assertEqual(rows["Wheel"][1], [])
            self.assertEqual(rows["Trim"][1], ["c.mdl"])

    def test_card_keeps_disagreement(self):
        text = card({"engine_max_speed": "82"}, ["1500", "80"])
        for value in ("82", "80", "1500", "Вики"):
            self.assertIn(value, text)


def triangle():
    block = bytearray(176)
    block[0], block[60], block[63] = 3, 1, 12
    struct.pack_into("<II", block, 68, 3, 3)
    block.extend(struct.pack("<9f3H", 0,0,0, 1,0,0, 0,1,0, 0,1,2))
    return struct.pack("<16sIIQIIQ", b"TCF MODEL", 9, 1, 32, 0, len(block), 48) + block


class CrossoutGeometry(unittest.TestCase):
    def test_find_only_paired_packs(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = root / "data"
            data.mkdir()
            index = data / "models_constructor_01.index"
            index.touch()
            self.assertIsNone(find_client([root]))
            index.with_suffix(".grp").touch()
            self.assertEqual(find_client([root]), root)

    def test_models_folder_and_foreign_format(self):
        with TemporaryDirectory() as tmp:
            models = Path(tmp) / "models"
            models.mkdir()
            (models / "unrelated.mdl").write_bytes(b"other game")
            (models / "cab.mdl").write_bytes(triangle())
            self.assertEqual(list(scan(models)), ["models/cab.mdl"])

    def test_loose(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "data/models/Test.mdl"
            path.parent.mkdir(parents=True)
            path.write_bytes(triangle())
            source = scan(tmp)["models/test.mdl"]
            points, faces = next(meshes(source.read()))
            self.assertEqual(points[1], (1, 0, 0))
            self.assertEqual(faces, [(0, 1, 2)])
            self.assertEqual(path.read_bytes(), triangle())

    def test_invalid_model(self):
        for raw in (triangle()[:-2], triangle()[:-2]+b"\x03\x00", b"TCF"):
            with self.assertRaises(ValueError):
                list(meshes(raw))
