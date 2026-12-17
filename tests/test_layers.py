from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

from blitz_asset_studio import layers
from blitz_asset_studio.game_stats import blitz_layer_profile, layer_profile


class LayerViewer(unittest.TestCase):
    def test_profile_keeps_xml_order_and_repeated_roles(self):
        xml = ET.fromstring("""<vehicle><crew><driver/><driver/></crew>
            <hull><armor><a>11</a><b>15</b></armor><primaryArmor>b a</primaryArmor></hull>
            <turrets0><one><primaryArmor>missing</primaryArmor></one>
            <two><armor><c>12.5</c></armor><primaryArmor>c</primaryArmor></two></turrets0>
            <engines><engineA/></engines></vehicle>""")
        self.assertEqual(layer_profile(xml), dict(hull="15 / 11", variants=[["two", "12.5"]],
                                                 crew=["driver", "driver"], modules=["engineA", "one", "two"]))

    def test_unconfirmed_profile_and_safe_html(self):
        with patch("blitz_asset_studio.vehicle.find_vehicle", side_effect=ValueError("ambiguous")):
            self.assertEqual(blitz_layer_profile(Path("."), Path("scene"), None), {})
        page = layers.render_layers("Demo", [], "en", {"modules": ["</script>__TITLE__"]})
        self.assertIn("Armor at point · No data", page)
        self.assertIn("No label coordinates.", page)
        self.assertIn(r"\u003c/script>__TITLE__", page)
        self.assertEqual(page.count("</script>"), 1)

    def test_labels(self):
        self.assertEqual(layers.part_label("model.dynmodel wheel_r_11"), "Колесо")
        self.assertEqual(layers.part_label("Chassis track_L_Shape"), "Гусеница")
        self.assertEqual(layers.part_label("track_link_03"), "Трак")
        self.assertEqual(layers.part_label("PG 12"), "Группа геометрии")

    def test_accessories(self):
        names = ["hull_jerry_can_l", "vehicle.dynmodel engine_block", "seat_02",
                 "engine_cover", "engine_exhaust", "steering_wheel", "tool_box"]
        parts = layers.localize_parts([[name, "", ""] for name in names], "en")
        self.assertEqual([p[0] for p in parts if p[3]], ["Engine", "Seat", "Steering wheel"])
        self.assertEqual([p[0] for p in parts if p[4]], ["Jerrycan · Left", "Crate"])
        self.assertEqual(parts[3][0], "Engine cover")

    def test_ship_labels(self):
        items = [["Ship_MidFront.geometry Deck"], ["Ship_Stern.geometry Hull"], ["wheel_l_01"]]
        self.assertEqual([r[0] for r in layers.localize_parts(items, "ru")],
                         ["Корпус · Корма", "Палуба · Передняя секция", "Колесо · Слева"])

    def test_isolated_viewer(self):
        cache = layers.CACHE
        cache.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=cache) as tmp:
            root = Path(tmp) / "game"
            root.mkdir()

            def run(args, **kwargs):
                self.assertIn("--disable-autoexec", args)
                Path(args[-1]).write_text('[["</script>", "", ""], ["engine_01", "", ""]]', encoding="utf8")
                return type("Result", (), {"returncode": 0})

            with patch.object(layers, "CACHE", Path(tmp)), patch.object(layers.subprocess, "run", run):
                def create():
                    return layers.make_view(root, Path("blender"), "<A>", lambda p: p.touch())
                first = create()
                self.assertNotEqual(first, create())
                html = first.read_text(encoding="utf8")
                self.assertIn("&lt;A&gt;", html)
                self.assertIn("Двигатель", html)
                for language in layers.LANGUAGES:
                    page = layers.make_view(root, Path("blender"), "Demo", lambda p: p.touch(), language)
                    content = page.read_text(encoding="utf8")
                    self.assertIn(layers.translate("Двигатель", language), content)
                    self.assertIn(layers.translate("Внутренние детали", language), content)
                    self.assertIn('lang="' + language + '"', content)
                self.assertEqual(html.count("</script>"), 1)
                self.assertFalse(list(Path(tmp).rglob("*.blend")))
            with patch.object(layers, "CACHE", root), self.assertRaises(ValueError):
                create()
