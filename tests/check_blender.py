"""Run with Blender --background --python-exit-code 1 --python this-file -- GAME DVPL ZIP."""

import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import bpy


def main():
    game, dvpl, archive = sys.argv[sys.argv.index("--") + 1:]
    with TemporaryDirectory(prefix="blitz-panel-") as work:
        os.environ["BLITZ_SETTINGS"] = str(Path(work) / "settings.json")
        installed = bpy.ops.preferences.addon_install(filepath=str(Path(archive).resolve()))
        assert "FINISHED" in installed, installed
        enabled = bpy.ops.preferences.addon_enable(module="blitz_asset_studio")
        assert "FINISHED" in enabled, enabled
        settings = bpy.context.window_manager.blitz_options
        settings.game = str(Path(game).resolve())
        settings.dvpl = str(Path(dvpl).resolve())
        settings.query = "tiger_maus"
        assert "FINISHED" in bpy.ops.blitz_assets.scan()
        settings.active = next(index for index, result in enumerate(settings.results)
                               if result.name == "G167_Tiger_Maus.scg.dvpl")
        assert "FINISHED" in bpy.ops.blitz_assets.import_geometry()
        imported = bpy.data.collections["G167_Tiger_Maus"]
        counts = len(imported.objects), sum(len(obj.data.polygons) for obj in imported.objects)
        assert counts == (78, 13147), counts
        print(f"Installed panel: {counts[0]} editable meshes, {counts[1]} faces")
        assert bpy.ops.blitz_assets.import_geometry(structured=True, camouflage="skin_g167_tiger_maus") == {"FINISHED"}
        (skin,) = [item for item in bpy.data.collections if item.get("DAVA camouflage") == "skin_g167_tiger_maus"]
        assert skin["DAVA material preset"] == "Skin_01"
        slots = {part.get("DAVA camouflage slot") for part in skin.children} - {None}
        assert slots == {"Skin_01_hull", "Skin_01_turret_01", "Skin_01_gun_01", "Skin_01_gun_01_mask"}, slots
        materials = {obj.active_material for obj in skin.all_objects if obj.type == "MESH" and obj.active_material}
        tiger_material = next(mat for mat in materials if "G167_Tiger_Maus_skin_BC" in mat.get("DAVA baseColorMap", "")
                              and mat.get("DAVA decalmask"))
        nodes = tiger_material.node_tree.nodes
        expected = {"baseColorMap", "baseNormalMap", "baseRMMap", "miscMap", "maskMap", "decalmask"}
        packed = {node.label for node in nodes if node.type == "TEX_IMAGE" and node.image and node.image.packed_file}
        assert expected <= packed, packed
        shader = next(node for node in nodes if node.type == "BSDF_PRINCIPLED")
        assert all(shader.inputs[name].is_linked for name in (
            "Base Color", "Normal", "Roughness", "Metallic", "Emission Color", "Emission Strength",
        ))
        strength = shader.inputs["Emission Strength"].links[0].from_node
        assert abs(strength.inputs[1].default_value - 3.0) < 0.001
        assert nodes.active.label == "baseColorMap"
        assert nodes.active.image.packed_file.data.startswith(b"DDS ")
        print(f"Installed panel: Tiger Maus legendary camouflage with {len(slots)} attached scenes")
        settings.query = "e_25"
        settings.active = next(index for index, result in enumerate(settings.results)
                               if result.name == "E_25.sc2.dvpl" and "/German/" in result.path)
        assert bpy.ops.blitz_assets.import_geometry(structured=True, camouflage="skin_e25") == {"FINISHED"}
        assert any(image.name.startswith("E_25_track.dx11.pvr") and image.packed_file for image in bpy.data.images)
        print("Installed panel: E 25 with its original PVR track texture packed")
        settings.query = "tiger_maus_turret_01"
        settings.active = next(index for index, result in enumerate(settings.results)
                               if result.name == "Skin_G167_Tiger_Maus_turret_01.sc2.dvpl")
        settings.animations = True
        settings.motion = "onshoot"
        assert "FINISHED" in bpy.ops.blitz_assets.import_geometry(structured=True)
        assert any(obj.type == "ARMATURE" and len(obj.data.bones) == 19 for obj in bpy.context.scene.objects)
        settings.query = "cz02_t50"
        settings.active = next(index for index, result in enumerate(settings.results)
                               if result.name == "Cz02_T50.sc2.dvpl" and "/European/" in result.path)
        settings.animations = False
        settings.vehicle = True
        settings.vehicle_variant = "turret_02/gun_06"
        assert "FINISHED" in bpy.ops.blitz_assets.import_geometry(structured=True)
        assert bpy.data.collections["Cz02_T50"]["Blitz vehicle variant"] == "turret_02/gun_06"
        settings.query = "06_rudniki_rd"
        settings.active = next(index for index, result in enumerate(settings.results)
                               if result.name == "06_rudniki_rd.sc2.dvpl")
        settings.vehicle = False
        assert "FINISHED" in bpy.ops.blitz_assets.import_geometry(structured=True)
        map_collection = bpy.data.collections["06_rudniki_rd"]
        assert any(obj.type == "MESH" for obj in map_collection.all_objects)
        print("Installed panel: opened Rudniki SC2 with editable meshes")


if __name__ == "__main__":
    main()
