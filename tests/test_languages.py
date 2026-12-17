import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

from blitz_asset_studio.settings import load, save, Settings
from blitz_asset_studio.i18n import LANGUAGES, translate
from blitz_asset_studio.pc_names import vehicle_name
from blitz_asset_studio.wt_names import tank_name
from blitz_asset_studio.pc import colour_texture


class LauncherPreferences(unittest.TestCase):
    def test_native_model_names(self):
        self.assertEqual(vehicle_name("germany", "G42_Lowe", "Löwe"), "Löwe")
        self.assertEqual(vehicle_name("germany", "G42_Tiger", "Тигр"), "Tiger")
        self.assertEqual(vehicle_name("usa", "M4_Sherman", "Шерман"), "M4 Sherman")
        self.assertEqual(vehicle_name("japan", "Yamato", "Ямато"), "Yamato")
        self.assertEqual(vehicle_name("russia", "Orlan", "Орлан"), "Орлан")
        self.assertEqual(tank_name("t_34_1939_l_11", "germ"), "t 34 1939 l 11")
        self.assertEqual(tank_name("leopard_kit_1rank", "germ"), "Leopard · Kit 1")

    def test_persistence(self):
        with TemporaryDirectory() as folder, patch.dict(os.environ, {"BLITZ_SETTINGS": str(Path(folder)/"prefs.json")}):
            self.assertTrue(load().textures)
            for lang in LANGUAGES:
                save(Settings(language=lang, textures=False))
                self.assertEqual(load().language, lang)
                self.assertFalse(load().textures)
            save(Settings(language="unknown"))
            self.assertEqual(load().language, "ru")

    def test_captions(self):
        self.assertEqual([translate("Корабли", lang) for lang in LANGUAGES],
                         ["Корабли", "Ships", "Schiffe", "Кораблі", "Navires",
                          "Buques", "Navi", "Okręty", "Navios", "Schepen", "Lodě"])
        self.assertEqual(translate("Действия ▾", "fr"), "Actions ▾")
        self.assertEqual(translate("T_34.geometry", "de"), "T_34.geometry")

    def test_colour_maps(self):
        prop = ET.fromstring(r"<property> BaseColorMap <Texture>res\Hull.TGA</Texture></property>")
        self.assertEqual(colour_texture(prop, {"hull.dds": 42}), 42)
        prop.text = "normalMap"
        self.assertIsNone(colour_texture(prop, {"hull.dds": 42}))
