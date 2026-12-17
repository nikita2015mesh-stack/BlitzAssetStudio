"""Verify the assembled controls in a saved .blend opened by Blender."""

import math
import sys

import bpy
from mathutils import Matrix, Vector


def main():
    s = bpy.context.scene
    expected_variant, = sys.argv[sys.argv.index("--") + 1:]
    collection, = [c for c in bpy.data.collections if "Blitz vehicle variant" in c]
    assert collection["Blitz vehicle variant"] == expected_variant
    tn, gn = expected_variant.split("/")
    yaw, pitch, recoil = [next(o for o in collection.all_objects if o.name.startswith(prefix))
                          for prefix in ("Поворот башни", "Подъём орудия", "Отдача")]
    gun, turret, hull = [bpy.data.objects[name] for name in (gn, tn, "hull")]
    mask = bpy.data.objects.get(gn + "_mask")
    assert gun.parent == recoil and turret.parent == yaw
    if mask is not None:
        assert mask.parent == pitch
    assert s.frame_current == 1

    def frame(t):
        s.frame_set(int(t), subframe=t - int(t))

    def world(obj, point):
        return obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).matrix_world @ point

    point = Vector((0.3, 5, 2))
    start = {o: world(o, point) for o in (gun, turret, mask, hull) if o is not None}
    for obj, position in start.items():
        assert (position - point).length < 0.0001, (obj.name, position)
    if expected_variant == "turret_02/gun_06":
        assert all(bpy.data.objects[name].hide_viewport for name in ("turret_01", "gun_02", "gun_05"))
        assert not gun.hide_viewport and not turret.hide_viewport
    yaw.rotation_euler.z = math.radians(30)
    bpy.context.view_layer.update()
    pivot = yaw.matrix_world.translation.copy()
    rotated = pivot + Matrix.Rotation(math.radians(30), 3, "Z") @ (point - pivot)
    assert (world(gun, point) - rotated).length < 0.0001
    assert (world(turret, point) - rotated).length < 0.0001
    assert (world(hull, point) - start[hull]).length < 0.0001

    yaw.rotation_euler.z = 0
    pitch.rotation_euler.x = math.pi / 2
    bpy.context.view_layer.update()
    limit = pitch.constraints[0].max_x
    pivot = pitch.matrix_world.translation.copy()
    rotated = pivot + Matrix.Rotation(limit, 3, "X") @ (point - pivot)
    assert (world(gun, point) - rotated).length < 0.0001
    assert (world(turret, point) - start[turret]).length < 0.0001
    pitch.rotation_euler.x = 0

    fps = s.render.fps / s.render.fps_base
    frame(1 + recoil["Blitz recoil backward seconds"] * fps)
    measured = world(gun, point) - start[gun]
    assert (measured - Vector((0, -recoil["Blitz recoil distance"], 0))).length < 0.0001
    if mask is not None:
        assert (world(mask, point) - start[mask]).length < 0.0001
    frame(recoil["DAVA last frame"])
    assert (world(gun, point) - start[gun]).length < 0.0001
    print(f"{expected_variant}: rest and alternative geometry, yaw, pitch limit and recoil verified")


if __name__ == "__main__":
    main()
