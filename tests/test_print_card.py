import unittest
from xml.etree import ElementTree as ET

from blitz_asset_studio.game_stats import tank_stats
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from blitz_asset_studio import print_card


class PrintCardTests(unittest.TestCase):
    def test_casemate_caption(self):
        xml = ET.fromstring("<tank><turrets0><a><primaryArmor>x</primaryArmor>"
                            "<armor><x>12</x></armor></a></turrets0></tank>")
        empty = ET.Element("root")
        self.assertEqual(tank_stats(xml, empty, empty), ["Броня башни, мм  12"])
        stats = tank_stats(xml, empty, empty, casemate=True)
        html = print_card.card_html("Test", None, [], stats, "ru", str)
        self.assertIn("Броня рубки, мм", html)
        self.assertNotIn("башни", html)
        self.assertEqual(tank_stats(empty, empty, empty, casemate=True), ["Рубка  Есть"])

    def test_complete_card(self):
        stats = ["\nРаздел"] + [f"Строка {n}  {n}" for n in range(50)]
        html = print_card.card_html("<name>", b"png", [("Класс", "A&B")], stats, "ru", str)
        self.assertIn("&lt;name&gt;", html)
        self.assertIn("A&amp;B", html)
        self.assertIn("data:image/png;base64,cG5n", html)
        self.assertIn("<h2>Раздел</h2>", html)
        self.assertEqual(html.count("<p>"), 50)
        self.assertIn("window.print()", html)

        self.assertIn("width:50mm; height:100mm", html)

    def test_game_variants(self):
        xml = ET.fromstring("""<tank><crew><a/><b/></crew><hull><maxHealth>100</maxHealth></hull>
            <turrets0><a><maxHealth>10</maxHealth></a><b><maxHealth>20</maxHealth></b></turrets0>
            <engines><a>shared</a><b><power>300</power></b></engines>
            <chassis><a><rotationSpeed>27</rotationSpeed></a></chassis></tank>""")
        engines = ET.fromstring("<root><shared><a><power>200</power></a></shared></root>")
        empty = ET.Element("root")
        stats = tank_stats(xml, empty, empty, engines)
        self.assertIn("Прочность  110–120", stats)
        self.assertIn("Экипаж, чел.  2", stats)
        self.assertIn("Мотор, л. с.  200–300", stats)
        self.assertIn("Поворот шасси, °/с  27", stats)
        self.assertFalse(any("Башня 1" in line for line in stats))

    def test_missing_data(self):
        html = print_card.card_html("Test", None, [], [], "ru", str)
        self.assertNotIn("<img", html)
        self.assertIn("Нет данных", html)

    def test_output_is_unique_and_outside_client(self):
        local = print_card.DIRECTORY.parent
        local.mkdir(exist_ok=True)
        with TemporaryDirectory(dir=local) as folder:
            target = Path(folder) / "cards"
            with patch.object(print_card, "DIRECTORY", target):
                root = Path(folder) / "game"
                first = print_card.save_card(root, "../Test", "первая")
                second = print_card.save_card(root, "../Test", "вторая")
                self.assertEqual(first.parent, target)
                self.assertNotEqual(first, second)
                self.assertEqual(first.read_text(encoding="utf8"), "первая")
                with self.assertRaises(ValueError):
                    print_card.save_card(Path(folder), "Test", "blocked")
