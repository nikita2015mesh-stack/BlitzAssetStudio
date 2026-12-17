from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from blitz_asset_studio.catalog import animation_label, scan
from blitz_asset_studio.hangar_catalog import build_hangar_index
from blitz_asset_studio.model_preview import SceneAnimation, motion_choices
from blitz_asset_studio.tank_catalog import build_tank_index


class TankCatalogTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)

    def write(self, name, text=""):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def test_local_name_priority(self):
        for language, name in (("ru", "Лёве"), ("en", "Lion"), ("de", "Löwe")):
            self.write(f"Data/Strings/{language}.yaml", f'"#germany_vehicles:G42_Lowe_short": "{name}"\n')
        for ext in ("sc2", "scg"):
            self.write(f"Data/3d/Tanks/German/G42_Lowe.{ext}")
        index, warning = build_tank_index(scan(self.root), None)
        self.assertFalse(warning)
        self.assertEqual(index.models[0].name, "Löwe")

    def test_reads_names_and_uses_yaml_links_for_older_file_ids(self):
        self.write("Data/Strings/ru.yaml", (
            '"#ussr_vehicles:IS8_short": "ИС-8"\n'
            '"#ussr_vehicles:R10_Example_short": "Пример"\n'
        ))
        for scene in ("IS-8", "Legacy"):
            for ext in ("sc2", "scg"):
                self.write(f"Data/3d/Tanks/USSR/{scene}.{ext}")
        self.write("Data/Gfx/UI/BigTankIcons/ussr-IS8.packed.webp")
        self.write("Data/Gfx/UI/BigTankIcons/ussr-IS8@2x.packed.webp")
        self.write("Data/Gfx/UI/BattleScreenHUD/SmallTankIcons/ussr-image.packed.webp")
        self.write("Data/3d/Tanks/Parameters/ussr/R10_Example.yaml", (
            'resourcesPath:\n'
            '    blitzModelPath: "Tanks/USSR/Legacy.sc2"\n'
            '    smallIconPath: "~res:/Gfx/UI/BattleScreenHUD/SmallTankIcons/ussr-image"\n'
        ))
        self.write("Data/3d/Tanks/CollisionMeshes/ussr-IS8.scg")
        self.write("Data/3d/Tanks/USSR/images/Legacy_body.dds")
        self.write("Data/3d/Maps/scene/Legacy.scg")

        catalog = scan(self.root)
        index, warning = build_tank_index(catalog, None)
        self.assertFalse(warning)
        is8, = index.search("ИС-8")
        self.assertEqual((is8.identifier, is8.scene.name), ("IS-8", "IS-8.sc2"))
        self.assertEqual(is8.icon.name, "ussr-IS8@2x.packed.webp")
        legacy, = index.search("Пример")
        self.assertEqual(legacy.icon.name, "ussr-image.packed.webp")
        self.assertIs(index.for_asset(catalog.by_path("Data/3d/Tanks/CollisionMeshes/ussr-IS8.scg")), is8)
        self.assertIs(index.for_asset(catalog.by_path("Data/3d/Tanks/USSR/images/Legacy_body.dds")), legacy)
        self.assertIs(index.for_asset(catalog.by_path("Data/Gfx/UI/BigTankIcons/ussr-IS8.packed.webp")), is8)
        self.assertIsNone(index.for_asset(catalog.by_path("Data/3d/Maps/scene/Legacy.scg")))

    def test_prefers_portrait_from_the_same_tank_and_labels_its_animation(self):
        prefix = "Data/Gfx/UI/BigTankIcons/germany-"
        for name in ("G10_Example", "G10_Example_skin_g10_example", "G100_Example_skin_other"):
            self.write(prefix + name + "@2x.packed.webp")
        for ext in ("sc2", "scg"):
            self.write(f"Data/3d/Tanks/German/G10_Example.{ext}")
        onshoot = "Data/3d/Tanks/Animations/Skin_Example_turret_on_shoot.anim"
        unknown = "Data/3d/Tanks/Animations/FrogIdle.anim"
        for path in (onshoot, unknown):
            self.write(path)

        catalog = scan(self.root)
        index, _ = build_tank_index(catalog, None)
        tank, = index.models
        self.assertEqual(tank.picture.logical_path, prefix + "G10_Example_skin_g10_example@2x.packed.webp")
        self.assertIs(index.for_asset(catalog.by_path(onshoot)), tank)
        self.assertEqual(animation_label(catalog.by_path(onshoot)), "Выстрел")
        self.assertIsNone(index.for_asset(catalog.by_path(unknown)))

    def test_groups_full_hangar_and_decor_separately(self):
        hangar = "Data/3d/Maps/06_rudniki_rd/hangar_rudniki/"
        decor = "Data/3d/Maps/00_shared_content/hangar_customization/example/"
        fx = "Data/3d/FX/Maps/hangar_customization/example/fx"
        for stem in (hangar + "hangar_scene", hangar + "hangar_state_01", decor + "prop_a", decor + "prop_b", fx):
            self.write(stem + ".sc2")
            self.write(stem + ".scg")
        scenery = hangar + "images/paint.dds"
        ambiguous = decor + "images/shared.dds"
        self.write(scenery)
        self.write(ambiguous)

        index = build_hangar_index(scan(self.root))
        main = index[scenery.casefold()]
        self.assertEqual(main.scene.logical_path, hangar + "hangar_scene.sc2")
        self.assertFalse(main.decoration)
        self.assertIs(index[(hangar + "hangar_state_01.sc2").casefold()], main)
        self.assertTrue(index[(decor + "prop_a.scg").casefold()].decoration)
        self.assertNotEqual(index[(decor + "prop_a.sc2").casefold()], index[(decor + "prop_b.sc2").casefold()])
        self.assertNotIn(ambiguous.casefold(), index)
        self.assertNotIn((fx + ".sc2").casefold(), index)

    def test_links_numbered_and_legacy_chinese_skin_scenes(self):
        bases = ["China/Ch58_111_Vz51", "USA/A140_ASTRON_REX_105", "European/Pl15_60TP"]
        skins = ["Customization/skin_Ch_111_Vz51_hull", "Customization/Skin_02_A140_ASTRON_REX_105_hull",
                 "Customization/Skin_60_TP_style_hull"]
        prefix = "Data/3d/Tanks/"
        for stem in (*bases, *skins):
            for ext in (".sc2", ".scg"):
                self.write(prefix + stem + ext)
        catalog = scan(self.root)
        tanks, _ = build_tank_index(catalog, None)
        for base, skin in zip(bases, skins, strict=True):
            expected = tanks.for_asset(catalog.by_path(prefix + base + ".sc2"))
            self.assertIsNotNone(expected)
            self.assertIs(tanks.for_asset(catalog.by_path(prefix + skin + ".sc2")), expected)

    def test_motion_choices_keep_the_scene_and_exact_reference_for_each_tank_clip(self):
        base = "Data/3d/Tanks/German/G10_Example"
        skin = "Data/3d/Tanks/Customization/Skin_G10_Example_turret"
        other = "Data/3d/Tanks/Customization/Skin_G100_Other_turret"
        for stem in (base, skin, other):
            for ext in (".sc2", ".scg"):
                self.write(stem + ext)
        self.write(skin + ".sc2.dvpl")
        catalog = scan(self.root)
        tanks, _ = build_tank_index(catalog, None)
        tank, = tanks.models
        scene = catalog.by_path(skin + ".sc2")
        refs = ["~res:/3d/Tanks/Animations/a/onshoot.anim", "~res:/3d/Tanks/Animations/b/onshoot.anim"]
        options = dict.fromkeys(refs)
        options["idle.anim"] = "Нет подходящих костей"

        recoil = SceneAnimation(tank.scene, "Parameters/G10_Example.yaml", "turret_01/gun_01")
        with (
            patch("blitz_asset_studio.model_preview.inspect_motion_references",
                  side_effect=lambda _root, source, _dvpl: options if source.as_posix() == scene.path else {},
                  ) as inspect,
            patch("blitz_asset_studio.model_preview.vehicle_animation_choices", return_value=[recoil]) as fallback,
        ):
            choices, warnings = motion_choices(catalog, tanks, tank, None)
            self.assertEqual(choices, [recoil, *(SceneAnimation(scene, ref) for ref in refs)])
            self.assertEqual([call.args[1] for call in inspect.call_args_list], [Path(tank.scene.path), Path(scene.path)])
            self.assertIn("idle.anim", warnings[0])
            self.assertEqual(motion_choices(catalog, tanks, catalog.companion(scene), None), (choices[1:], warnings))
            fallback.assert_called_once()
            self.assertEqual(motion_choices(catalog, tanks, tank.scene, None), ([recoil], []))
