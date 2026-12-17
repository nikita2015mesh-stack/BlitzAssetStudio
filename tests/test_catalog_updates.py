from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from blitz_asset_studio.catalog_updates import inventory
from blitz_asset_studio.pc import File, LOCAL


class CatalogUpdates(unittest.TestCase):
    def test_compare_and_recover(self):
        LOCAL.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=LOCAL) as tmp:
            base = Path(tmp).resolve()
            data = SimpleNamespace(root=base / "game", files=[File("old", 1)], tanks=[], warnings=[])
            with patch("blitz_asset_studio.catalog_updates.CACHE", base / "indexes"):
                self.assertTrue(inventory("a", data).first)
                data.files.append(File("new.dds", 2))
                data.tanks.append(File("vehicle", 0))
                data.warnings.append("bad package")
                self.assertTrue(inventory("a", data).error)
                data.warnings.clear()
                change = inventory("a", data)
                self.assertEqual(change.files, {"new.dds"})
                self.assertEqual(change.vehicles, {"vehicle"})
                self.assertFalse(inventory("a", data).files)
                self.assertTrue(inventory("b", data).first)
                data.root = base / "second"
                self.assertTrue(inventory("a", data).first)
