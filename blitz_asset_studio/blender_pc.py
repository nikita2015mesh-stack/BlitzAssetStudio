"""Blender-only static BigWorld mesh builder."""
import json
from pathlib import Path
import sys

import bpy

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from blitz_asset_studio.bigworld import meshes
else:
    from .bigworld import meshes


def build(data, label, offset=(0, 0, 0), textures=None, folder=None):
    objects = []
    dagor = label.lower().endswith(".dynmodel")
    material_cache = {}
    reader = meshes
    if label.lower().endswith(".dynmodel"):
        if __name__ == "__main__":
            from blitz_asset_studio.dagor import dagor_meshes
        else:
            from .dagor import dagor_meshes
        path = folder / "skeleton.bin" if folder else None
        skeleton = path.read_bytes() if path and path.is_file() else None
        reader = lambda raw: dagor_meshes(raw, skeleton=skeleton)
    if label.lower().endswith(".geometry"):
        if __name__ == "__main__":
            from blitz_asset_studio.ship_geometry import ship_meshes as reader
        else:
            from .ship_geometry import ship_meshes as reader
    for key, vertices, faces, uv, groups in list(reader(data)):
        mesh = bpy.data.meshes.new((label + " " + key.removesuffix("indices").rstrip(".")).strip())
        mesh.from_pydata(vertices, [], faces)
        layer = mesh.uv_layers.new()
        layer.data.foreach_set("uv", [value for loop in mesh.loops for value in uv[loop.vertex_index]])
        obj = bpy.data.objects.new(mesh.name, mesh)
        bpy.context.collection.objects.link(obj)
        obj.location = offset[0], -offset[2], offset[1]
        objects.append(obj)
        maps = (textures or {}).get(key, (textures or {}).get("Hull", {}))
        if dagor:
            maps = textures or {}
        if maps:
            for index, group in enumerate(groups):
                first, length = group[:2]
                slot = str(group[2] if dagor else index)
                filename = maps.get(slot)
                cache_key = (slot, filename, maps.get("ao"))
                if cache_key not in material_cache:
                    material_cache[cache_key] = bpy.data.materials.new(f"{label} {slot}")
                mat = material_cache[cache_key]
                mesh.materials.append(mat)
                for i in range(first, first + length):
                    mesh.polygons[i].material_index = index
                if not filename or mat.get("studio_colour"):
                    continue
                image = bpy.data.images.load(str(folder / filename), check_existing=True)
                image.alpha_mode = "CHANNEL_PACKED"
                if not image.packed_file:
                    image.pack()
                mat.use_nodes = True
                nodes = mat.node_tree.nodes
                shader = next(n for n in nodes if n.type == "BSDF_PRINCIPLED")
                tex = nodes.new("ShaderNodeTexImage")
                tex.image = image
                tex.location = (-460, 300)
                colour = tex.outputs["Color"]
                if maps.get("ao"):
                    try:
                        mask = bpy.data.images.load(str(folder / maps["ao"]), check_existing=True)
                        if all(mask.size):
                            mask.colorspace_settings.name = "Non-Color"
                            if not mask.packed_file:
                                mask.pack()
                            occlusion = nodes.new("ShaderNodeTexImage")
                            occlusion.image, occlusion.location = mask, (-700, -60)
                            tex.location = (-700, 300)
                            mix = nodes.new("ShaderNodeMixRGB")
                            mix.blend_type, mix.location = "MULTIPLY", (-360, 300)
                            mix.inputs[0].default_value = 1.0
                            mat.node_tree.links.new(colour, mix.inputs[1])
                            mat.node_tree.links.new(occlusion.outputs["Color"], mix.inputs[2])
                            colour = mix.outputs[0]
                    except RuntimeError as exc:
                        print("AO", exc)
                nodes.active = tex
                mat.node_tree.links.new(colour, shader.inputs["Base Color"])
                mat["studio_colour"] = filename
        mesh.update()
    return objects


if __name__ == "__main__":
    folder, target = map(Path, sys.argv[-2:])
    bpy.ops.wm.read_factory_settings(use_empty=True)
    for i, (name, offset, textures) in enumerate(json.loads((folder / "scene.json").read_text("utf8"))):
        build((folder / f"{i}.bin").read_bytes(), name, offset, textures, folder)
    if not bpy.data.objects:
        raise ValueError("Нет читаемых сеток")
    ship = name.lower().endswith(".geometry")
    dagor = name.lower().endswith(".dynmodel")
    if dagor:
        corners = [v for obj in bpy.data.objects for v in obj.bound_box]
        limits = [(min(axis), max(axis)) for axis in zip(*corners)]
    for area in bpy.context.screen.areas:
        if area.type == "VIEW_3D":
            space = area.spaces.active
            space.shading.color_type = "TEXTURE"
            # Keep Blender's selection outline without covering the model with the floor grid.
            overlay = space.overlay
            overlay.show_overlays = True
            overlay.show_outline_selected = True
            overlay.show_floor = False
            overlay.show_axis_x = overlay.show_axis_y = False
            overlay.show_cursor = False
            space.region_3d.view_location = (0, 0, 1.3)
            space.region_3d.view_distance = 32 if ship else 13
            if dagor:
                space.region_3d.view_location = tuple((lo+hi)/2 for lo,hi in limits)
                space.region_3d.view_distance = max(1, max(hi-lo for lo,hi in limits)*1.5)
    bpy.ops.wm.save_as_mainfile(filepath=str(target))
