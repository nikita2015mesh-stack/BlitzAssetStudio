from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile, ZIP_DEFLATED

from blitz_asset_studio.bigworld import meshes, section
from blitz_asset_studio.pc import Catalog, Copies, LOCAL


def triangle(index=2, split=False):
    indices = struct.pack("<64sII3H4I", b"list", 3, 1, 0, 1, index, 0, 1, 0, 3)
    if split:
        indices = struct.pack("<64sII6H8I", b"list", 6, 2, 0, 1, 2, 2, 1, 0,
                              0, 1, 0, 3, 3, 1, 0, 3)
    vertices = struct.pack("<132sI", b"BPVTxyznuvtb", 3)
    for x, y in ((0, 0), (1, 0), (0, 1)):
        vertices += struct.pack("<3f4x2f8x", x, y, 0, x, y)
    table = b""
    body = b"eN\xa1B"
    for name, data in [(b"indices", indices), (b"vertices", vertices)]:
        body += data + bytes(-len(data) % 4)
        table += struct.pack("<I16xI", len(data), len(name)) + name + bytes(-len(name) % 4)
    return body + table + struct.pack("<I", len(table))


class PCClient(unittest.TestCase):
    def setUp(self):
        LOCAL.mkdir(parents=True, exist_ok=True)
        tmp = TemporaryDirectory(dir=LOCAL)
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.root = self.folder / "client"
        packages = self.root / "res/packages"
        packages.mkdir(parents=True)
        self.archive = packages / "test.pkg"
        self.path = "vehicles/american/Demo/normal/lod0/Hull.primitives_processed"
        with ZipFile(self.archive, "w", ZIP_DEFLATED) as z:
            z.writestr(self.path, triangle())
            z.writestr("scripts/item_defs/vehicles/usa/list.xml",
                       "<root><Demo><level>5</level><tags>mediumTank</tags></Demo></root>")
            z.writestr("../тест.txt", b"example")
        self.before = self.archive.read_bytes()
        self.catalog = Catalog(self.root)

    def test_wot_client_names(self):
        from blitz_asset_studio.pc import WorldOfTanks
        texts = self.root / "res/text/lc_messages"
        texts.mkdir(parents=True)
        # One little-endian GNU MO entry, with identical key and value.
        (texts / "germany_vehicles.mo").write_bytes(
            struct.pack("<11I", 0x950412de, 0, 1, 28, 36, 0, 0, 5, 44, 5, 50)
            + b"Wespe\0Wespe\0")
        with ZipFile(self.archive, "a") as z:
            z.writestr("scripts/item_defs/vehicles/germany/list.xml",
                       "<root><G19_Wespe><level>3</level><userString>#germany_vehicles:Wespe</userString>"
                       "</G19_Wespe></root>")
        catalog = WorldOfTanks(self.root)
        self.assertEqual(next(catalog.search("G19_Wespe")).name, "Wespe")
        self.assertEqual(next(catalog.search("Demo")).name, "Demo")

    def test_level_search(self):
        row, = self.catalog.tanks
        row.name = "Demo XI"
        self.assertFalse(list(self.catalog.search("XI")))
        self.assertEqual(list(self.catalog.search("Demo XI")), [row])
        row.level = "11"
        self.assertEqual(list(self.catalog.search("xi")), [row])
        self.assertEqual(list(self.catalog.search("уровень 11 Demo")), [row])
        self.assertEqual(next(self.catalog.search("XI", "Модели")).path, self.path)
        self.assertFalse(list(self.catalog.search("XI", "Файлы")))

    def test_inventory(self):
        self.assertEqual(len(self.catalog.files), 4)
        self.assertEqual(next(self.catalog.search("DEMO", kind="СТ", nation="usa")).level, "5")
        self.assertFalse(list(self.catalog.search(kind="САУ")))
        self.assertEqual(next(self.catalog.search("lod0", "Модели")).path, self.path)

    def test_copy_and_protection(self):
        item = next(self.catalog.search("тест", "Файлы"))
        target = self.folder / "out"
        self.catalog.extract(item, target)
        self.assertEqual(target.read_bytes(), b"example")
        self.assertFalse((self.folder / "тест.txt").exists())
        with self.assertRaises(FileExistsError):
            self.catalog.extract(item, target)
        with self.assertRaises(ValueError):
            self.catalog.extract(item, self.root / "out")
        self.assertEqual(self.before, self.archive.read_bytes())

    def test_mesh(self):
        with Copies(self.root) as copies:
            data = copies.read(self.catalog.mesh(self.path))
        key, vertices, faces, uv, groups = next(meshes(data))
        self.assertEqual(vertices[2], (0, 0, 1))
        self.assertEqual(faces, [(0, 1, 2)])
        self.assertEqual(uv[0], (0, 1))
        self.assertEqual(groups, [(0, 1)])
        self.assertEqual(next(meshes(triangle(split=True)))[-1], [(0, 1), (1, 1)])
        with self.assertRaises(ValueError):
            list(meshes(triangle(3)))

    def test_packed_section(self):
        header = b"EN\xa1b\0label\0\0"
        data = header + struct.pack("<HIHI", 1, 1 << 28, 0, (1 << 28) + 4) + b"Demo"
        self.assertEqual(section(data).findtext("label"), "Demo")
        with self.assertRaises(ValueError):
            section(data[:-1])

    def test_bad_package_is_still_listed(self):
        self.archive.write_bytes(b"not zip")
        catalog = Catalog(self.root)
        self.assertEqual(len(catalog.warnings), 1)
        self.assertEqual(len(catalog.files), 1)
