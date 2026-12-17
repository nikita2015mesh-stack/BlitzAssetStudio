from io import BytesIO
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from blitz_asset_studio.desktop_levels import badge
from blitz_asset_studio.pc import LOCAL, Tank
from blitz_asset_studio.tank_catalog import read_levels
from blitz_asset_studio.wt_cards import attach, records


def atlas():
    data = bytearray(132)
    data[:4] = b"VRFs"
    struct.pack_into("<II8xII", data, 16, 48, 1, 80, 1)
    struct.pack_into("<Q", data, 64, 56)
    data[72:92] = b"ships/jp_demo.avif\0".ljust(20, b"\0")
    struct.pack_into("<II", data, 96, 96, 20)
    return data


class VehicleCards(unittest.TestCase):
    def setUp(self):
        LOCAL.mkdir(parents=True, exist_ok=True)
        tmp = TemporaryDirectory(dir=LOCAL)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_bounds(self):
        data = atlas()
        self.assertEqual(list(records(BytesIO(data), len(data))), [("ships/jp_demo", (112, 20))])
        self.assertFalse(list(records(BytesIO(data), 130)))
        data[15] = 192
        self.assertFalse(list(records(BytesIO(data), len(data))))

    def test_rank_and_picture(self):
        (self.root/"ui").mkdir()
        (self.root/"ui/tex.vromfs.bin").write_bytes(atlas())
        ranks = self.root/"ranks.json"
        ranks.write_text('{"jp_demo": 4, "jp_unknown": false}')
        rows = [Tank(code, code, "Корабли", "jp", "", None, folder="jap_demo.grp")
                for code in ("demo", "unknown")]
        catalog = SimpleNamespace(root=self.root, tanks=rows, warnings=[])
        with patch("blitz_asset_studio.wt_cards.RANKS", ranks):
            attach(catalog)
        self.assertEqual(list(catalog.cards), ["demo"])
        self.assertEqual([badge(row.level) for row in rows], ["IV", "—"])

    def test_blitz_tier(self):
        path = "Data/XML/item_defs/vehicles/china/list.xml"
        source = self.root/path
        source.parent.mkdir(parents=True)
        source.write_text("<root><Test><tags>event AT-SPG</tags><level>8</level></Test><Other/></root>")
        catalog = SimpleNamespace(root=self.root, assets=[SimpleNamespace(logical_path=path, path=path, packed=False)])
        kinds = {}
        self.assertEqual(read_levels(catalog, None, kinds), {("china", "test"): "8"})
        self.assertEqual(kinds["china", "test"], "ПТ-САУ")
