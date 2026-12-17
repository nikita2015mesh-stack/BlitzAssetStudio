import unittest
from xml.etree import ElementTree as ET

from blitz_asset_studio.game_stats import card_options
from blitz_asset_studio.print_card import card_html


class DetailedCards(unittest.TestCase):
    def setUp(self):
        self.xml = ET.fromstring("""<tank>
            <hull><maxHealth>100</maxHealth></hull>
            <turrets0><A><maxHealth>20</maxHealth><guns>
            <one><reloadTime>10</reloadTime><shots><a><shell>shared</shell></a></shots></one>
            <two><reloadTime>15</reloadTime><shots><b><shell>shared</shell></b></shots></two>
            </guns></A></turrets0>
            <invisibility><still>0.1</still><moving>0.05</moving></invisibility>
            </tank>""")
        self.parts = {
            "guns": ET.fromstring("<root><shared><one><shots><a><piercingPower>40 30</piercingPower>"
                                  "</a></shots></one></shared></root>"),
            "shells": ET.fromstring("<root><a><kind>HIGH_EXPLOSIVE</kind><damage><armor>80</armor></damage></a>"
                                    "<b><kind>HOLLOW_CHARGE</kind><damage><armor>90</armor></damage></b></root>"),
        }

    def read(self, key):
        return self.parts.get(key, ET.Element("empty"))

    def test_isolated_loadouts(self):
        first, second = card_options(self.xml, self.read, blitz=True).values()
        self.assertIn("ОФ  40 / 80", first)
        self.assertIn("КС  — / 90", second)
        self.assertNotIn("ОФ  40 / 80", second)
        self.assertIn("Масса, т  —", first)
        self.assertIn("Урон/мин · баз.  480", first)
        self.assertIn("Урон/мин · баз.  360", second)
        self.assertIn("Прочность  120", first)

    def test_reference_separate_from_client(self):
        first, second, example = card_options(self.xml, self.read, blitz=True, screenshot=True).values()
        self.assertNotIn("Обзор, м  253.4", first)
        self.assertIn("Обзор, м  253.4", example)
        html = card_html("ИС-5", None, [], example, "ru", str)
        self.assertEqual(html.count("<article>"), 2)
        self.assertIn('class="fold"', html)
        for label in ("Выживаемость", "Орудие", "Манёвренность", "На месте, %", "По воде, %"):
            self.assertIn(label, html)

    def test_casemate(self):
        first, second = card_options(self.xml, self.read, blitz=True, casemate=True).values()
        self.assertIn("Рубка  —", first)
        self.assertFalse(any("башн" in item.lower() for item in second))
