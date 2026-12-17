import base64
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from blitz_asset_studio.vehicle import demo_aim, entity_indices, find_vehicle, vehicle_mounts


class VehicleTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.data = self.root / "Data"

    def write(self, name, data):
        path = self.data / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data, encoding="utf-8")
        return path

    def test_links_yaml_alias_and_uses_xml_mounts_with_recoil(self):
        wheel = base64.b64encode(struct.pack("<Iff", 1, 0.125, 0.25)).decode("ascii")
        track = base64.b64encode(struct.pack("<ffI", -2.0, 0.125, 1)).decode("ascii")
        xml = self.write("XML/item_defs/vehicles/germany/G123_Test.xml", """
            <root><hull><turretPositions><turret>1 1.25 -3</turret></turretPositions></hull>
            <chassis><Track><hullPosition>0 .75 0</hullPosition></Track></chassis>
            <turrets0><Sample>
              <models><undamaged>vehicles/sample/Turret_01.model</undamaged></models>
              <yawLimits>-12 12</yawLimits><gunPosition>0 .5 1</gunPosition>
              <guns><Other><models><undamaged>vehicles/sample/Gun_03.model</undamaged></models>
                <pitchLimits>-20 8</pitchLimits></Other></guns>
            </Sample></turrets0></root>""")
        yaml = self.write("3d/Tanks/Parameters/germany/G123_Test.yaml", f"""
resourcesPath:
    blitzModelPath: "Tanks/German/Test.sc2"
    collisionMesh: "CollisionMeshes/test.sc2"
collision:
    turret_01:
        points: [-1, 3, -2]
    gun_03:
        points: [-1, 2, -2.5]
suspension:
    wheels: "{wheel}\\f"
    leftTrackChains:
        00: "{track}\\f"
gunRecoil:
    gun_03:
        enabled: true
        distance: 0.5
        durationForward: 1.0
        durationBackward: 0.125
""")
        scene = self.write("3d/Tanks/German/Test.sc2", "")
        self.write("3d/Tanks/CollisionMeshes/test.sc2", "")
        result = find_vehicle(self.root, scene, None)
        self.assertEqual((result.xml, result.yaml, result.scene), (xml, yaml, scene))
        chosen = result.select("default")
        self.assertEqual(chosen, result.select("turret_01/gun_03"))
        self.assertEqual(chosen, result.select("turret_01/gun_03@Sample/Other"))
        self.assertEqual(chosen.hull_offset, (0, 0, 0.75))
        self.assertEqual(chosen.turret_pivot, (1, -3, 2))
        self.assertEqual(chosen.gun_pivot, (1, -2, 2.5))
        self.assertEqual((chosen.turret_collision_delta, chosen.gun_collision_delta), (0, 0))
        self.assertEqual(chosen.recoil.backward_seconds, 0.125)
        self.assertEqual(result.suspension["wheel_records_flags_and_values"], [(1, 0.125, 0.25)])
        self.assertEqual(result.suspension["leftTrackChains"]["00"], [(-2, 0.125, 1)])
        self.assertEqual(result.resources["collisionMesh"]["file"], "Data/3d/Tanks/CollisionMeshes/test.sc2")
        with self.assertRaisesRegex(ValueError, "turret_01/gun_03"):
            result.select("turret_01/gun_01")
        self.assertEqual(find_vehicle(self.root, yaml, None), result)

    def test_flat_scene_and_fixed_casemate_keep_the_same_gun_mount(self):
        from blitz_asset_studio.model_preview import has_casemate
        variant = SimpleNamespace(turret="turret_01", gun="gun_01", key="turret_01/gun_01",
                                  turret_pivot=(0, 0, 1), gun_pivot=(0, 1, 1),
                                  xml_yaw=(-10, 11), xml_pitch=(-20, 7))
        hull = SimpleNamespace(name="hull", parent=None)
        gun = SimpleNamespace(name="gun_01", parent=None)
        turret = SimpleNamespace(name="turret_01", parent=None)
        scene = SimpleNamespace(entities=[hull, gun, turret])
        vehicle = SimpleNamespace(variants=[variant], extra_turret_slots=())
        self.assertFalse(has_casemate(scene, vehicle))
        self.assertEqual(vehicle_mounts(scene, entity_indices(scene), variant), (2, 1, None))
        scene.entities.pop()
        self.assertTrue(has_casemate(scene, vehicle))
        self.assertEqual(vehicle_mounts(scene, entity_indices(scene), variant), (None, 1, None))
        scene.entities.append(SimpleNamespace(name="gun_01", parent=1))
        self.assertEqual(vehicle_mounts(scene, entity_indices(scene), variant), (None, 1, None))
        self.assertEqual(demo_aim(variant), ("x", 8))
        variant.xml_yaw = (-180, 180)
        self.assertFalse(has_casemate(scene, vehicle))
        with self.assertRaisesRegex(ValueError, "turret_01"):
            vehicle_mounts(scene, entity_indices(scene), variant)
