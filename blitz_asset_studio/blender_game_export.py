"""Export an assembled Blender vehicle to the independent player's mesh data."""

import json
import math
from pathlib import Path
import sys

import bpy
from mathutils import Vector


def axes(vector):
    return [round(vector.x, 6), round(vector.z, 6), round(vector.y, 6)]


def material_image(material):
    if not material or not material.node_tree:
        return None
    shader = next((node for node in material.node_tree.nodes if node.type == "BSDF_PRINCIPLED"), None)
    if shader and shader.inputs["Base Color"].links:
        texture = shader.inputs["Base Color"].links[0].from_node
        if texture.type == "TEX_IMAGE":
            return texture.image
    return None


def limits(control, axis, fallback):
    for constraint in control.constraints:
        if constraint.type == "LIMIT_ROTATION" and getattr(constraint, "use_limit_" + axis):
            low, high = (math.degrees(getattr(constraint, key + axis)) for key in ("min_", "max_"))
            return [-high, -low]
    return fallback


def nearest_control(obj, groups, root):
    parent = obj.parent
    while parent is not None and parent != root:
        if parent in groups:
            return parent
        parent = parent.parent
    return root


def wheel_center(obj, meshes):
    inverse = obj.matrix_world.inverted()
    points = [inverse @ (mesh.matrix_world @ Vector(vertex)) for mesh in meshes if mesh.parent == obj
              for vertex in mesh.bound_box]
    if not points:
        return None
    low, high = (Vector([fn(point[i] for point in points) for i in range(3)]) for fn in (min, max))
    radius = (high.z - low.z) / 2
    if radius > 0.02:
        return obj.matrix_world @ ((low + high) / 2), radius
    return None


def mesh_parts(obj, inverse, group, offset, texture_for):
    mesh = obj.data
    mesh.calc_loop_triangles()
    transform = inverse @ obj.matrix_world
    normal_matrix = transform.to_3x3().inverted_safe().transposed()
    uv = mesh.uv_layers.active
    parts = {}
    source_indices = {}
    for triangle in mesh.loop_triangles:
        key = triangle.material_index
        if key not in parts:
            material = mesh.materials[key] if key < len(mesh.materials) else None
            image = material_image(material)
            parts[key] = {"group": group, "texture": texture_for(image),
                          "vertices": [], "normals": [], "uv": [], "frames": []}
            source_indices[key] = []
        part = parts[key]
        # Swapping the vertical and forward axes reverses winding.
        for loop_index in reversed(triangle.loops):
            index = mesh.loops[loop_index].vertex_index
            part["vertices"].extend(axes(transform @ mesh.vertices[index].co - offset))
            part["normals"].extend(axes((normal_matrix @ mesh.corner_normals[loop_index].vector).normalized()))
            part["uv"].extend(list(uv.data[loop_index].uv) if uv else (0, 0))
            source_indices[key].append(index)
    return [(part, source_indices[key]) for key, part in parts.items()]


def export_game(folder):
    scene = bpy.context.scene
    collection, = (c for c in scene.collection.children_recursive if "Blitz drive controls" in c)
    root, turret, gun, recoil = (scene.objects[name] for name in collection["Blitz drive controls"])
    scene.frame_set(1)
    scene.view_settings.view_transform = "Standard"
    meshes = [obj for obj in root.children_recursive if obj.type == "MESH" and obj.visible_get()]
    if not meshes:
        raise ValueError("У танка отсутствуют видимые сетки")
    root_inverse = root.matrix_world.inverted()
    groups = {root: (0, root_inverse, Vector()), turret: (1, turret.matrix_world.inverted(), Vector()),
              recoil: (2, recoil.matrix_world.inverted(), Vector())}
    wheels = []
    for handle in root.children_recursive:
        if handle.type == "EMPTY" and handle.name.casefold().startswith("chassis_wheel_"):
            wheel = wheel_center(handle, meshes)
            if wheel:
                center, radius = wheel
                local_center = root_inverse @ center
                groups[handle] = (len(wheels) + 3, root_inverse, local_center)
                wheels.append({"center": axes(local_center), "radius": radius})
    lowest = min((root_inverse @ obj.matrix_world @ Vector(vertex)).z
                 for obj in meshes for vertex in obj.bound_box)
    images = {}

    def texture_for(image):
        if not image:
            return ""
        if image not in images:
            name = f"paint-{len(images)}.png"
            image.save_render(str(folder / name), scene=scene)
            images[image] = name
        return images[image]

    parts = []
    animated = []
    gun_points = []
    for obj in meshes:
        parent = nearest_control(obj, groups, root)
        group, inverse, offset = groups[parent]
        if parent == recoil:
            transform = inverse @ obj.matrix_world
            gun_points.extend(transform @ v.co for v in obj.data.vertices)
        fragments = mesh_parts(obj, inverse, group, offset, texture_for)
        parts.extend(part for part, _ in fragments)
        if any(modifier.type == "ARMATURE" for modifier in obj.modifiers):
            animated.append((obj, parent, group, offset, fragments))

    if not gun_points:
        raise ValueError("У выбранного орудия отсутствует видимая геометрия")
    front = max(point.y for point in gun_points)
    tip = [point for point in gun_points if point.y > front - 0.16]
    muzzle = sum(tip, Vector()) / len(tip) + Vector((0, 0.18, 0))
    fps = scene.render.fps / scene.render.fps_base
    last = max((obj.get("DAVA last frame", 1.0) for obj in collection.all_objects if obj.type == "ARMATURE"),
               default=1.0)
    frames = min(math.ceil(last), 24) if animated and last > 1 else 0
    for frame_index in range(frames):
        frame = 1 + (last - 1) * frame_index / (frames - 1)
        scene.frame_set(int(frame), subframe=frame - int(frame))
        depsgraph = bpy.context.evaluated_depsgraph_get()
        for obj, parent, group, offset, fragments in animated:
            result = obj.evaluated_get(depsgraph)
            matrix = (root if group > 2 else parent).matrix_world.inverted() @ result.matrix_world
            for part, indices in fragments:
                vertices = [coord for index in indices for coord in axes(matrix @ result.data.vertices[index].co - offset)]
                part["frames"].append({"vertices": vertices})

    document = {
        "name": collection.name,
        "groundOffset": -lowest,
        "turretPivot": axes(root_inverse @ turret.matrix_world.translation),
        "gunOffset": axes(turret.matrix_world.inverted() @ gun.matrix_world.translation),
        "muzzle": axes(muzzle),
        "yawLimits": limits(turret, "z", [-180, 180]),
        "pitchLimits": limits(gun, "x", [-24, 14]),
        "recoil": [recoil.get(key, 0) for key in ("Blitz recoil distance", "Blitz recoil backward seconds",
                                               "Blitz recoil forward seconds")],
        "clipSeconds": (last - 1) / fps if frames else 0,
        "wheels": wheels,
        "parts": parts,
    }
    (folder / "vehicle.json").write_text(json.dumps(document, ensure_ascii=False, separators=(",", ":")),
                                        encoding="utf-8")


if __name__ == "__main__":
    export_game(Path(sys.argv[sys.argv.index("--") + 1]))
