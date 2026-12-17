from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest

from blitz_asset_studio.pc import LOCAL
from blitz_asset_studio.war_thunder import DYNAMIC, WarThunder


def package(code):
    label = code.encode() + bytes(1)
    header = struct.pack("<4s15I", b"GRP2", 112, 112, 116, 88, 1, 0, 0, 92, 1, 0, 0, 104, 0, 0, 0)
    return (header + label.ljust(24, b"\0") + struct.pack("<4I", 64, DYNAMIC, 128, 0)).ljust(128, b"\0") + b"test"


class WarThunderTest(unittest.TestCase):
    def setUp(self):
        LOCAL.mkdir(parents=True, exist_ok=True)
        tmp = TemporaryDirectory(dir=LOCAL)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)/"client"
        for folder, code in (("tanks","t_34"), ("aircrafts","mig_15"), ("ships","demo"), ("ships","demo_dmg")):
            source = self.root / "content/base/res" / folder / ("ussr_"+code+".grp")
            source.parent.mkdir(parents=True, exist_ok=True)
            source.write_bytes(package(code))
        self.catalog = WarThunder(self.root)

    def test_categories(self):
        self.assertEqual(len(self.catalog.tanks), 3)
        self.assertEqual(len(self.catalog.models), 4)
        self.assertEqual(next(self.catalog.search("МиГ-15", kind="Самолёты")).code, "mig_15")
        self.assertEqual(next(self.catalog.search("Т-34", nation="СССР")).kind, "Танки")
        self.assertEqual(len(list(self.catalog.search(kind="Корабли"))), 1)

    def test_copy(self):
        item = next(self.catalog.search("demo_dmg", "Модели"))
        output = self.root.parent / "mesh"
        self.assertEqual(self.catalog.extract(item, output).read_bytes(), b"test")
        with self.assertRaises(FileExistsError):
            self.catalog.extract(item, output)
        with self.assertRaises(ValueError):
            self.catalog.extract(item, self.root / "out")



class TankLabelsAndMaps(unittest.TestCase):
    def test_labels(self):
        from blitz_asset_studio.wt_names import tank_name
        for code, country, label in [
            ("t_34_1939_L_11", "ussr", "Т-34 (1939) Л-11"),
            ("t_80bvm", "ussr", "Т-80БВМ"),
            ("pzkpfw_VI_ausf_h1_tiger", "germ", "Pz.Kpfw. VI Ausf. H1 Tiger"),
            ("m1a2_abrams", "usa", "M1A2 Abrams"),
            ("leopard_2a6", "germ", "Leopard 2A6"),
        ]:
            self.assertEqual(tank_name(code, country), label)

    def test_ddsx_top_mip(self):
        from blitz_asset_studio.dagor_textures import dds
        head = struct.pack("<4s4sIHHB7xII", b"DDSx", b"DXT1", 0x40000, 8, 8, 2, 40, 0)
        data = dds(head, bytes(8)+bytes(range(32)))
        self.assertEqual(data[:4], b"DDS ")
        self.assertEqual(data[84:88], b"DXT1")
        self.assertEqual(data[128:], bytes(range(32)))
        with self.assertRaises(ValueError):
            dds(head, bytes(7))

    def test_material_index(self):
        from blitz_asset_studio.dagor_textures import Materials
        names = b".\0demo\0tex\0matR\0mat\0t0\0"
        strings = b"paint*\0"
        params = struct.pack("<IIII", 0x01000002, 0, 0x02000005, 0)
        blocks = bytes([1,0,1,1, 2,0,2,2, 3,1,0, 4,0,1,4, 5,1,0])
        table = Materials(bytes([1,6,len(names)])+names+bytes([5,2,len(strings)])+strings+params+blocks)
        self.assertEqual(table.colours("Demo"), {0: "paint"})
