"""Editable rigid vehicle controls derived from the vehicle configuration."""

import math
import re

import bpy
from mathutils import Matrix, Vector

from .vehicle import demo_aim, entity_indices, vehicle_mounts


_MUZZLE = re.compile(r"hp_gunfire_([0-9]+)(?:\.[0-9]+)?")


def _control(collection, name, parent, location):
    obj = bpy.data.objects.new(name, None)
    collection.objects.link(obj)
    obj.parent = parent
    obj.location = location
    obj.empty_display_type = "ARROWS"
    obj.empty_display_size = 0.22
    obj.show_in_front = True
    obj.rotation_mode = "XYZ"
    obj.lock_scale = (True, True, True)
    return obj


def _limit(control, axis, limits):
    control.lock_location = (True, True, True)
    control.lock_rotation = tuple(index != "xyz".index(axis) for index in range(3))
    if limits and limits[1] - limits[0] < 360.0:
        constraint = control.constraints.new("LIMIT_ROTATION")
        constraint.name = "Пределы поворота из XML"
        constraint.owner_space = "LOCAL"
        constraint.use_transform_limit = True
        setattr(constraint, "use_limit_" + axis, True)
        setattr(constraint, "min_" + axis, math.radians(limits[0]))
        setattr(constraint, "max_" + axis, math.radians(limits[1]))


def _attach(obj, parent):
    previous = obj.matrix_world.copy()
    obj.parent = parent
    obj.matrix_parent_inverse = Matrix.Identity(4)
    obj.matrix_basis = parent.matrix_world.inverted() @ previous


def _recoil_keys(control, variant):
    settings = variant.recoil
    scene = bpy.context.scene
    fps = scene.render.fps / scene.render.fps_base
    frame = float(max(1, scene.frame_current))
    peak = frame + settings.backward_seconds * fps
    end = peak + settings.forward_seconds * fps
    for t, displacement in ((frame, 0), (peak, -settings.distance), (end, 0)):
        control.location.y = displacement
        control.keyframe_insert(data_path="location", index=1, frame=t)
    animation = control.animation_data
    action = animation.action
    action.name = f"Демо отдачи · {variant.gun}"
    for curve in action.layers[0].strips[0].channelbag(animation.action_slot).fcurves:
        for key in curve.keyframe_points:
            key.interpolation = "LINEAR"
    control["DAVA last frame"] = end
    control["Blitz recoil distance"] = settings.distance
    control["Blitz recoil backward seconds"] = settings.backward_seconds
    control["Blitz recoil forward seconds"] = settings.forward_seconds
    return end


def _aim_keys(yaw, pitch, variant):
    aim = demo_aim(variant)
    if not aim:
        raise ValueError(f"В XML нет диапазона для демонстрации наведения {variant.key}")
    axis, angle = aim
    control, index = (pitch, 0) if axis == "x" else (yaw, 2)
    scene = bpy.context.scene
    fps = scene.render.fps / scene.render.fps_base
    start = float(max(1, scene.frame_current))
    end = start + 2 * fps
    for frame, value in ((start, 0), (start + fps, math.radians(angle)), (end, 0)):
        control.rotation_euler[index] = value
        control.keyframe_insert(data_path="rotation_euler", index=index, frame=frame)
    control.animation_data.action.name = f"Демо наведения · {variant.gun}"
    control["DAVA last frame"] = end
    control["Blitz aim demo axis"] = axis
    return {"axis": axis, "degrees": angle}


def apply_vehicle_controls(vehicle, key, scene, objects, collection, aim_demo=False):
    variant = vehicle.select(key)
    names = entity_indices(scene)
    turret_index, gun_index, root_index = vehicle_mounts(scene, names, variant)
    controls = bpy.data.collections.new("Управление машиной")
    collection.children.link(controls)
    if root_index is None:
        root = _control(controls, "Корень машины", None, (0.0, 0.0, 0.0))
        bpy.context.view_layer.update()
        for entity, obj in zip(scene.entities, objects, strict=True):
            if entity.parent is None:
                _attach(obj, root)
    else:
        root = objects[root_index]
    yaw = _control(controls, f"Поворот башни · {variant.turret}", root, variant.turret_pivot)
    pitch = _control(controls, f"Подъём орудия · {variant.gun}", yaw,
                     Vector(variant.gun_pivot) - Vector(variant.turret_pivot))
    _limit(yaw, "z", variant.xml_yaw)
    pitch_limits = (-variant.xml_pitch[1], -variant.xml_pitch[0]) if variant.xml_pitch else None
    _limit(pitch, "x", pitch_limits)
    recoil = _control(controls, f"Отдача · {variant.gun}", pitch, (0.0, 0.0, 0.0))
    recoil.lock_location = (True, False, True)
    recoil.lock_rotation = (True, True, True)
    bpy.context.view_layer.update()

    if turret_index is not None:
        _attach(objects[turret_index], yaw)
    _attach(objects[gun_index], recoil)
    for index in names.get(variant.gun + "_mask", ()):
        _attach(objects[index], pitch)
    gun_number = variant.gun.removeprefix("gun_")
    for name, indices in names.items():
        if (match := _MUZZLE.fullmatch(name)) and match[1] == gun_number:
            for index in indices:
                _attach(objects[index], recoil)

    alternatives = {item.turret for item in vehicle.variants} - {variant.turret}
    other_guns = {item.gun for item in vehicle.variants} - {variant.gun}
    muzzle_numbers = {name.removeprefix("gun_") for name in other_guns}
    alternatives.update(other_guns | {name + "_mask" for name in other_guns})
    for name in names:
        if (match := _MUZZLE.fullmatch(name)) and match[1] in muzzle_numbers:
            alternatives.add(name)
    hidden = []
    for name in sorted(alternatives):
        for index in names.get(name, ()):
            obj = objects[index]
            for item in (obj, *obj.children_recursive):
                item.hide_viewport = True
                item.hide_render = True
            hidden.append(name)

    collection["Blitz vehicle variant"] = variant.key
    collection["Blitz drive controls"] = [root.name, yaw.name, pitch.name, recoil.name]
    collection["Blitz XML variant"] = variant.xml_key
    collection["Blitz vehicle XML"] = vehicle.xml.name
    collection["Blitz vehicle YAML"] = vehicle.yaml.name
    aim = _aim_keys(yaw, pitch, variant) if aim_demo else None
    if variant.recoil and not aim_demo:
        _recoil_keys(recoil, variant)
    warnings = []
    for label, delta in (("башня", variant.turret_collision_delta), ("орудие", variant.gun_collision_delta)):
        if delta is not None and delta >= 0.025:
            warnings.append(f"Точка XML и смещение коллизии расходятся ({label}, {delta:.3f} ед. сцены)")
    if len(set(vehicle.chassis_hull_offsets.values()) - {None}) > 1:
        warnings.append("Использован первый hullPosition из XML. В файле есть другие смещения шасси")
    return {
        "variant": variant.key, "xml_variant": variant.xml_key, "hull_offset": variant.hull_offset,
        "turret_pivot": variant.turret_pivot, "gun_pivot": variant.gun_pivot,
        "xml_yaw": variant.xml_yaw, "xml_pitch": variant.xml_pitch, "blender_pitch": pitch_limits,
        "turret_collision_delta": variant.turret_collision_delta, "gun_collision_delta": variant.gun_collision_delta,
        "hidden_alternatives": hidden, "recoil_demo": vars(variant.recoil) if variant.recoil and not aim_demo else None,
        "aim_demo": aim,
        "warnings": warnings,
    }
