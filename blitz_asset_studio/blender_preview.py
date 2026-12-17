"""Render a catalog image directly from prepared SCG and SC2 files."""

import math
from pathlib import Path
import struct
import sys

import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from blitz_asset_studio.geometry import import_prepared
from blitz_asset_studio.blender_view import select_base_textures
from blitz_asset_studio.scene import read_scene


def lobby_camera(sc2):
    """Read the default lobby view when it is stored in the scene."""
    _, _, body, _ = read_scene(sc2)
    remaining = list(body["#hierarchy"])
    overview = None
    steepest = -1
    while remaining:
        node = remaining.pop()
        remaining.extend(node.get("#hierarchy", ()))
        name = str(node.get("name", "")).casefold()
        if name not in {"camera_default", "camera"}:
            continue
        for component in node.get("components", {}).values():
            if not isinstance(component, dict) or component.get("comp.typename") != "CameraComponent":
                continue
            data = component.get("cc.camera", {})
            position, target = data.get("cam.position"), data.get("cam.target")
            fov = data.get("cam.fov", 70)
            if not all(isinstance(value, memoryview) and len(value) == 12 for value in (position, target)):
                continue
            position, target = (Vector(struct.unpack("<3f", value)) for value in (position, target))
            delta = target - position
            if not (0 < fov < 180 and all(map(math.isfinite, (*position, *target))) and delta.length):
                continue
            if name == "camera_default":
                return position + Vector((0, 0, 4)), target + Vector((0, 0, 1.2)), fov
            down = -delta.normalized().z
            if down > steepest:
                overview = position, target, fov
                steepest = down
    return overview


def render_preview(output, camera_view=None, hangar=False):
    scene = bpy.context.scene
    for obj in scene.objects:
        if obj.type != "MESH":
            continue
        shadow = any(material and material.name.casefold().startswith("shadow_material")
                     for material in obj.data.materials)
        name = obj.parent.name.casefold() if obj.parent else obj.name.casefold()
        if shadow or hangar and (name.startswith(("outline_", "glow_")) or name.split(".")[0] in {
            "slot1", "slot2", "slot3",
        }):
            obj.hide_render = True
            obj.hide_set(True)
    bpy.context.view_layer.update()
    meshes = [obj for obj in scene.objects if obj.type == "MESH" and obj.visible_get()]
    if not meshes:
        raise ValueError("В сцене нет видимой геометрии для изображения")

    camera = bpy.data.objects.new("Preview Camera", bpy.data.cameras.new("Preview Camera"))
    scene.collection.objects.link(camera)
    scene.camera = camera
    scene.render.resolution_x = 608
    scene.render.resolution_y = 352
    scene.render.resolution_percentage = 100
    camera.data.clip_end = 10000
    if camera_view:
        camera.location, target, fov = camera_view
        camera.data.angle = math.radians(fov)
        camera.rotation_euler = (target - camera.location).to_track_quat("-Z", "Y").to_euler()
    else:
        points = [obj.matrix_world @ Vector(point) for obj in meshes for point in obj.bound_box]
        center = Vector([(min(p[axis] for p in points) + max(p[axis] for p in points)) / 2 for axis in range(3)])
        offset = Vector((1, -1.5, 0.9)).normalized()
        rotation = (-offset).to_track_quat("-Z", "Y")
        inverse = rotation.inverted()
        projected = [inverse @ (point - center) for point in points]
        width, height, depth = (max(p[i] for p in projected) - min(p[i] for p in projected) for i in range(3))
        target = center + rotation @ Vector([
            (min(p[i] for p in projected) + max(p[i] for p in projected)) / 2 for i in (0, 1)
        ] + [0])
        camera.location = target + offset * (max(width, height, depth) + 1)
        camera.rotation_euler = rotation.to_euler()
        camera.data.type = "ORTHO"
        camera.data.ortho_scale = 1.14 * max(width, height * scene.render.resolution_x / scene.render.resolution_y)

    select_base_textures()
    scene.render.engine = "BLENDER_WORKBENCH"
    shading = scene.display.shading
    shading.light = "STUDIO"
    shading.color_type = "TEXTURE"
    shading.show_shadows = True
    shading.show_cavity = False
    shading.show_specular_highlight = False
    scene.view_settings.view_transform = "Standard"
    scene.view_settings.exposure = 0.5
    scene.render.film_transparent = not camera_view
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.render.filepath = str(output)
    bpy.ops.render.render(write_still=True)


def main():
    path, label, sc2, source, root, dvpl, output, mode = sys.argv[sys.argv.index("--") + 1:]
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    import_prepared(Path(path), label, Path(sc2), Path(source), Path(root), Path(dvpl) if dvpl else None)
    hangar = mode == "hangar"
    render_preview(Path(output), lobby_camera(Path(sc2)) if hangar else None, hangar)


if __name__ == "__main__":
    main()
