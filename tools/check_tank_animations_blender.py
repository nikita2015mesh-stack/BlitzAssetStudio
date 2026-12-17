"""Reopen exported tank scenes and evaluate the geometry at several frames."""

from array import array
import json
import math
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from blitz_asset_studio.geometry import import_scene_current


def frame_set(frame):
    base = math.floor(frame)
    bpy.context.scene.frame_set(base, subframe=frame - base)


def verify_recoil():
    collection, = [item for item in bpy.data.collections if "Blitz drive controls" in item]
    recoil = bpy.data.objects[collection["Blitz drive controls"][-1]]
    meshes = [mesh for mesh in recoil.children_recursive if mesh.type == "MESH" and mesh.visible_get()]
    if not meshes:
        raise ValueError("У анимированного орудия нет видимой сетки")
    scene = bpy.context.scene
    expected = recoil["Blitz recoil distance"]
    fps = scene.render.fps / scene.render.fps_base
    mesh = meshes[0]
    frame_set(1)
    rest = mesh.matrix_world.translation.copy()
    frame_set(1 + fps * recoil["Blitz recoil backward seconds"])
    travel = (mesh.matrix_world.translation - rest).length
    frame_set(recoil["DAVA last frame"])
    if not math.isclose(travel, expected, abs_tol=0.0001) or (mesh.matrix_world.translation - rest).length > 0.0001:
        raise ValueError(f"Ход сетки орудия {travel:.5f}, ожидается {expected:.5f} с возвратом")
    return travel


def verify_aim():
    control, = [obj for obj in bpy.context.scene.objects if "Blitz aim demo axis" in obj]
    meshes = [mesh for mesh in control.children_recursive if mesh.type == "MESH" and mesh.visible_get()]
    if not meshes:
        raise ValueError("У анимированного орудия нет видимой сетки")
    mesh = meshes[0]
    corners = [vertex.co.copy() for vertex in mesh.data.vertices[:16]]

    def positions(frame):
        frame_set(frame)
        return [mesh.matrix_world @ coordinate for coordinate in corners]

    start = positions(1)
    peak = positions((1 + control["DAVA last frame"]) / 2)
    end = positions(control["DAVA last frame"])
    movement = max((after - before).length for before, after in zip(start, peak, strict=True))
    if movement <= 0.00001 or max((after - before).length for before, after in zip(start, end, strict=True)) > 0.0001:
        raise ValueError("Сетка орудия не прошла движение наведения с возвратом")
    return movement


def verify_clip(reference):
    rigs = {obj for obj in bpy.context.scene.objects if obj.get("DAVA animation") == reference}
    meshes = [obj for obj in bpy.context.scene.objects if obj.type == "MESH" and obj.visible_get()
              and any(modifier.type == "ARMATURE" and modifier.object in rigs for modifier in obj.modifiers)]
    if not meshes:
        raise ValueError("В сцене нет видимой сетки со скелетом выбранного клипа")

    def positions(frame):
        frame_set(frame)
        graph = bpy.context.evaluated_depsgraph_get()
        for mesh in meshes:
            vertices = mesh.evaluated_get(graph).data.vertices
            coords = array("f", [0.0]) * (3 * len(vertices))
            vertices.foreach_get("co", coords)
            yield coords

    frames = {1.0, *(rig["DAVA last frame"] for rig in rigs)}
    changing_keys = set()
    for rig in rigs:
        animation = rig.animation_data
        curves = animation.action.layers[0].strips[0].channelbag(animation.action_slot).fcurves
        times = sorted({point.co.x for curve in curves for point in curve.keyframe_points})
        for curve in curves:
            values = {point.co.y for point in curve.keyframe_points}
            if len(values) > 1:
                changing_keys.update(point.co.x for point in curve.keyframe_points)
        if times:
            frames.update(times[round((len(times) - 1) * fraction / 12)] for fraction in range(13))
    rest = list(positions(1))

    def displacement(frame):
        movement = 0.0
        for original, current in zip(rest, positions(frame), strict=True):
            movement = max(movement, max((abs(a - b) for a, b in zip(original, current, strict=True)), default=0))
        return movement

    movement = max(map(displacement, sorted(frames - {1.0})), default=0)
    if movement > 0.00001:
        return movement
    for frame in sorted(changing_keys - frames):
        if (movement := displacement(frame)) > 0.00001:
            return movement
    raise ValueError("В проверенных кадрах видимая сетка не двигалась")


def check(root, dvpl, choice, folder):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    variant = choice["variant"]
    aim_demo = choice.get("aim_demo", False)
    reference = "" if variant else choice["reference"]
    source = choice["reference"] if variant else choice["scene"]
    stats = import_scene_current(root, Path(source), dvpl, motion=reference, vehicle_variant=variant, aim_demo=aim_demo)
    scene = bpy.context.scene
    end = max((obj["DAVA last frame"] for obj in scene.objects if "DAVA last frame" in obj), default=1)
    scene.frame_start, scene.frame_end = 1, math.ceil(end)
    frame_set(1)
    with TemporaryDirectory(prefix="scene-", dir=folder) as temp:
        blend = str(Path(temp) / "check.blend")
        if bpy.ops.wm.save_as_mainfile(filepath=blend) != {"FINISHED"}:
            raise RuntimeError("Blender не сохранил проверочную сцену")
        bpy.ops.wm.open_mainfile(filepath=blend, load_ui=False)
        if variant:
            collection, = [item for item in bpy.data.collections if "Blitz drive controls" in item]
            property_name = "Blitz XML variant" if "@" in variant else "Blitz vehicle variant"
            if collection.get(property_name) != variant:
                raise ValueError(f"В сохранённой сцене другая комплектация вместо {variant}")
            movement = verify_aim() if aim_demo else verify_recoil()
        else:
            movement = verify_clip(reference)
    return {"ok": True, "movement": movement, "meshes": stats["objects"]}


def main():
    source, output = map(Path, sys.argv[sys.argv.index("--") + 1:])
    batch = json.loads(source.read_text(encoding="utf-8"))
    root, dvpl = Path(batch["root"]), Path(batch["dvpl"])
    with output.open("a", encoding="utf-8", buffering=1) as stream:
        for job in batch["jobs"]:
            choice = job["choice"]
            try:
                status = check(root, dvpl, choice, output.parent)
            except Exception as exc:
                status = {"ok": False, "error": str(exc)}
            stream.write(json.dumps({**job, **status}, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
