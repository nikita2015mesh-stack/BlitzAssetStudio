from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest
from zlib import crc32

from blitz_asset_studio.korabli import Ships
from blitz_asset_studio.pc import LOCAL
from blitz_asset_studio.ship_archive import records


class FleetTest(unittest.TestCase):
    def test_index_extract_and_version(self):
        LOCAL.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=LOCAL) as tmp:
            root = Path(tmp) / "game"
            packages = root / "res_packages"
            packages.mkdir(parents=True)
            (root / "bin/9/idx").mkdir(parents=True)
            idx = root / "bin/10/idx"
            idx.mkdir(parents=True)
            raw = b"demo"
            (packages / "ships.pkg").write_bytes(raw)
            path = b"content/gameplay/usa/ship/cruiser/Demo_Test/Demo_Test_Bow.geometry\0"
            header = b"ISFP" + bytes(12) + struct.pack("<4I3Q", 1, 1, 1, 0, 40, 72, 120)
            node = struct.pack("<4Q", len(path), 104, 1, 0)
            item = struct.pack("<QQQIIIIQ", 1, 2, 0, 6, 0, 4, crc32(raw), 4)
            package = struct.pack("<3Q", 10, 24 + len(path), 2)
            (idx / "ships.idx").write_bytes(header + node + item + package + path + b"ships.pkg\0")
            catalog = Ships(root)
            ship, = catalog.search(nation="США")
            self.assertEqual(ship.kind, "Крейсер")
            model, = catalog.search("demo", "Модели", nation="usa")
            self.assertEqual(catalog.extract(model, Path(tmp)/"copy").read_bytes(), raw)
            (packages / "ships.pkg").write_bytes(b"oops")
            with self.assertRaises(ValueError):
                catalog.extract(model, Path(tmp)/"invalid")

    def test_bad_index(self):
        with self.assertRaises(ValueError):
            list(records(b"invalid"))


class GeometryGroups(unittest.TestCase):
    def test_reordered_and_repeated_tags(self):
        from blitz_asset_studio.ship_geometry import paired_groups
        vertices = [(0, 7, 0, 4), (0, 8, 4, 3), (0, 7, 7, 5)]
        triangles = [(0, 7, 0, 3), (0, 7, 3, 3), (0, 8, 6, 3)]
        data = b"".join(struct.pack("<4xHHII", *r) for r in vertices + triangles)
        ids = [0, 1, 4, 0, 1, 3, 0, 1, 2]
        result = list(paired_groups(data, 3, 0, 48, [ids]))
        self.assertEqual([max(r[-1]) for r in result], [3, 2, 4])
        ids[2] = 5
        with self.assertRaises(ValueError):
            list(paired_groups(data, 3, 0, 48, [ids]))
