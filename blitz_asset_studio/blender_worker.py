"""Background Blender entry point for exporting the initial editable scene."""

import json
import math
from pathlib import Path
import sys


def read_request(args):
    if len(args) == 1:
        return json.loads(Path(args[0]).read_text(encoding="utf-8"))

    # An already running desktop process can still send the old positional request.
    path, label, destination, receipt, preview, *scene_args = args
    scene = None
    if scene_args:
        if len(scene_args) == 8:
            scene_args.append("")
        sc2, original, root, dvpl, textures, motion, yaml_path, variant, aim_demo = scene_args
        scene = {
            "scene_path": sc2, "source": original, "root": root, "dvpl": dvpl or None,
            "textures": bool(textures), "motion": motion, "vehicle_yaml": yaml_path,
            "vehicle_variant": variant, "aim_demo": bool(aim_demo),
        }
    return {
        "geometry": path, "label": label, "destination": destination, "receipt": receipt,
        "preview": bool(preview), "scene": scene,
    }


def main():
    import bpy

    from blitz_asset_studio.blender_view import select_base_textures, textured_view
    from blitz_asset_studio.camouflage import Camouflage
    from blitz_asset_studio.geometry import import_prepared
    from blitz_asset_studio.vehicle import find_vehicle

    request = read_request(sys.argv[sys.argv.index("--") + 1:])
    path, label = Path(request["geometry"]), request["label"]
    receipt = Path(request["receipt"])
    scene = request["scene"]
    for item in list(bpy.data.objects):
        bpy.data.objects.remove(item, do_unlink=True)
    if scene is not None:
        for key in ("scene_path", "source", "root"):
            scene[key] = Path(scene[key])
        if scene["dvpl"]:
            scene["dvpl"] = Path(scene["dvpl"])
        yaml_path = scene.pop("vehicle_yaml")
        if "camouflage" in scene:
            scene["camouflage"] = Camouflage(**scene["camouflage"])
        if scene["vehicle_variant"]:
            scene["vehicle_setup"] = find_vehicle(scene["root"], Path(yaml_path), scene["dvpl"])
        try:
            counts = import_prepared(path, label, **scene)
        except (OSError, RuntimeError, ValueError) as exc:
            if not (scene["motion"] or scene.get("camouflage")):
                raise
            receipt.write_text(json.dumps({"error": str(exc)}), encoding="utf-8")
            return
        last_frames = [item["DAVA last frame"] for item in bpy.context.scene.objects if "DAVA last frame" in item]
        if last_frames:
            bpy.context.scene.frame_end = math.ceil(max(last_frames))
            bpy.context.scene.frame_set(1)
    else:
        counts = import_prepared(path, label)
    preview = request["preview"]
    show_textures = preview or (scene is not None and scene["textures"])
    if show_textures:
        select_base_textures()
    for item in bpy.context.scene.objects:
        if item.type == "MESH" and item.visible_get():
            item.select_set(True)
    # Frame the mesh set for the initial view when the .blend is opened.
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type == "VIEW_3D":
                if show_textures:
                    textured_view(area.spaces.active)
                    if scene and getattr(scene.get("camouflage"), "pattern", ""):
                        area.spaces.active.shading.type = "MATERIAL"
                region = next(region for region in area.regions if region.type == "WINDOW")
                with bpy.context.temp_override(screen=screen, area=area, region=region):
                    if bpy.ops.view3d.view_selected.poll():
                        bpy.ops.view3d.view_selected(use_all_regions=False)
    bpy.ops.wm.save_as_mainfile(filepath=request["destination"])
    receipt.write_text(json.dumps(counts), encoding="utf-8")


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    main()

