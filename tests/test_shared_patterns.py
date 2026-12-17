from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from blitz_asset_studio.catalog import scan
from blitz_asset_studio.camouflage import read_camouflages, index_camouflages, choices_for_asset
from blitz_asset_studio.tank_catalog import TankIndex
from blitz_asset_studio.pc import LOCAL


class Patterns(unittest.TestCase):
    def test_available_patterns(self):
        LOCAL.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=LOCAL) as tmp:
            root = Path(tmp)
            data = root / "Data"
            common = data / "XML/item_defs/vehicles/common"
            common.mkdir(parents=True)
            folder = data / "3d/Tanks/Camouflages/common"
            folder.mkdir(parents=True)
            (folder / "test.dx11.dds").touch()
            (data / "test.sc2").touch()
            (common / "camouflages.xml").write_text(
                "<root><camouflages><test><group>special</group></test>"
                "<missing><group>improved</group></missing></camouflages></root>")
            (data / "camouflages.yaml").write_text(
                'test:\n    scale:\n    - 0.3\n    - 0.4\n    texture: "common/test"\n'
                'missing:\n    texture: "common/absent"\n')
            catalog = scan(root)
            skins = read_camouflages(catalog, None)
            index = index_camouflages(catalog, TankIndex([]), skins)
            skin, = choices_for_asset(index, catalog.by_path("Data/test.sc2"))
            self.assertEqual(skin.group, "special")
            self.assertEqual(skin.scale, (0.3, 0.4))
            self.assertTrue(skin.pattern.endswith("test.dx11.dds"))
