import unittest

from blitz_asset_studio.card_compare import compare
from blitz_asset_studio.card_profiles import IS5_SCREEN, pitch_range


class Comparison(unittest.TestCase):
    def test_pitch_curve(self):
        self.assertEqual(pitch_range("0 -18 1 -18"), "18")
        self.assertEqual(pitch_range("0 6 0.5 1 1 6"), "-6…-1")
        self.assertIsNone(pitch_range("0 6 1"))
        self.assertIsNone(pitch_range("0 nan"))

    def test_screenshot(self):
        rows = list(compare(IS5_SCREEN, IS5_SCREEN))
        self.assertEqual(len([r for r in rows if "Броня" in r[1]]), 6)
        self.assertEqual(len([r for r in rows if "пробитие" in r[1]]), 3)
        self.assertEqual(list(compare(IS5_SCREEN, IS5_SCREEN, different=True)), [])
        self.assertEqual([r[2] for r in compare(IS5_SCREEN, [], "лоб")], ["230", "130"])
        self.assertEqual([r[2] for r in compare(IS5_SCREEN, [], "маневренность вода")], ["58"])

    def test_duplicate_ammo_and_missing(self):
        a = ["Стрельба", "БП  221 / 400", "БП  230 / 450", "Урон/мин · баз.  2193"]
        rows = list(compare(a, IS5_SCREEN, "урон", different=True))
        self.assertIn(("Стрельба", "БП · урон (2)", "450", "—"), rows)
        self.assertFalse(any("минуту" in row[1] for row in rows))
