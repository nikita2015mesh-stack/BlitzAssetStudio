from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest
from types import SimpleNamespace

from blitz_asset_studio.dagor import skin_draws
from blitz_asset_studio.pc import LOCAL
from blitz_asset_studio.tank_catalog import scene_ids


class SkinDraws(unittest.TestCase):
    def test_draws_and_material_slots(self):
        data = bytearray(24 + 2*160)
        struct.pack_into("<II", data, 0, 7, 42)
        for i in range(2):
            start = 24 + i*160
            struct.pack_into("<II", data, start+16, 144, 1)
            struct.pack_into("<II", data, start+56, 96, 1)
            struct.pack_into("<I4x8I", data, start+104, i, 3, 0, 0, 11, 12, 24, 4, 0)
        self.assertEqual(list(skin_draws(data, 2, {42})), [(42, 3, 11, 12, 24, 12, 0, "skin:1")])
        with self.assertRaises(ValueError):
            list(skin_draws(data[:-1], 2, {42}))

    def test_partial_pairs(self):
        LOCAL.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=LOCAL) as folder:
            root = Path(folder)
            self.assertIsNone(scene_ids(root))
            nation = root / "Data/3d/Tanks/German"
            nation.mkdir(parents=True)
            for name in ("Test.sc2.dvpl", "Test.scg", "Other.sc2"):
                (nation / name).touch()
            self.assertEqual(scene_ids(root), {"test"})

            params = root / "Data/3d/Tanks/Parameters/germany"
            params.mkdir(parents=True)
            spec = params / "G01_Renamed.yaml"
            spec.write_text('resourcesPath:\n    blitzModelPath: "Tanks/German/Test.sc2"\n')
            row = SimpleNamespace(identifier="Renamed", game_id="G01_Renamed")
            self.assertEqual(scene_ids(root, [row]), {"test", "g01_renamed"})
