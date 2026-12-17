"""Import a MotionComponent clip and its SC2 skeleton into Blender."""

from bisect import bisect_right
import math
from operator import itemgetter
import struct

import bpy
from mathutils import Matrix, Quaternion, Vector

from .animation import read_clip, skeletal_channels
from .scene_model import resolve_reference
from .unpack import prepared_copy


def _dava_matrix(flat):
    return Matrix([flat[index:index + 4] for index in range(0, 16, 4)]).transposed()


def _absolute(joints, local):
    matrices = []
    for joint, matrix in zip(joints, local):
        matrices.append(matrices[joint.parent] @ matrix if joint.parent is not None else matrix)
    return matrices


def _quat(value):
    x, y, z, w = value
    return Quaternion((w, x, y, z)).normalized()


def _sample_keys(keys, second, semantic):
    after = bisect_right(keys, second, key=itemgetter(0))
    before_time, *before = keys[max(0, after - 1)]
    if after == 0 or after == len(keys) or second == before_time:
        return _quat(before) if semantic == 1 else before
    after_time, *following = keys[after]
    fraction = (second - before_time) / (after_time - before_time)
    if semantic == 1:
        return _quat(before).slerp(_quat(following), fraction)
    return tuple(left + (right - left) * fraction for left, right in zip(before, following))


def _local_animation(joints, clip):
    by_id, timestamps = skeletal_channels(clip, {joint.uid for joint in joints})

    def at(joint, second, bind):
        location, rotation, scale = bind.decompose()
        channels = by_id.get(joint.uid, {})
        for semantic, keys in channels.items():
            value = _sample_keys(keys, second, semantic)
            if semantic == 0:
                location = Vector(value)
            elif semantic == 1:
                rotation = value
            else:
                scale = Vector((value[0],) * 3)
        return Matrix.LocRotScale(location, rotation, scale)

    binds = [_dava_matrix(joint.bind_pose) for joint in joints]
    return [(t, [at(joint, t, bind) for joint, bind in zip(joints, binds)]) for t in timestamps]


def _weight_rows(obj, batch, record):
    from io_scene_dava.Geometry.PolygonGroup import VertexFormat

    layout = VertexFormat(record["vertexFormat"])
    vertices = record["vertices"]
    if record.get("packing", 0) or len(vertices) != layout.stride * len(obj.data.vertices):
        raise ValueError(f"Упакованные скиннинговые вершины SCG {batch.geometry} не поддерживаются")
    for index in range(len(obj.data.vertices)):
        base = index * layout.stride
        if layout.JOINTINDEX >= 0 and layout.JOINTWEIGHT >= 0:
            indices = struct.unpack_from("<4f", vertices, base + layout.JOINTINDEX)
            weights = struct.unpack_from("<4f", vertices, base + layout.JOINTWEIGHT)
        elif layout.HARD_JOINTINDEX >= 0:
            indices = struct.unpack_from("<f", vertices, base + layout.HARD_JOINTINDEX)
            weights = (1.0,)
        else:
            raise ValueError(f"Вершины группы {batch.geometry} не содержат скиннинговых индексов")
        mapped = {}
        for slot, weight in zip(indices, weights):
            if not math.isfinite(weight) or weight < 0:
                raise ValueError(f"Некорректный вес вершин SCG {batch.geometry}")
            if weight:
                if not math.isfinite(slot) or not slot.is_integer() or not 0 <= slot < len(batch.targets):
                    raise ValueError(f"Индекс вершины вне палитры SCG {batch.geometry}")
                joint = batch.targets[int(slot)]
                mapped[joint] = mapped.get(joint, 0) + weight
        if abs(sum(mapped.values()) - 1.0) > 0.001:
            raise ValueError(f"Веса вершины SCG {batch.geometry} не нормированы")
        yield index, mapped


def import_motion(root, source, dvpl, reference, entity, handle, meshes, collection):
    if not entity.has_skinned_mesh:
        raise ValueError(f"Для {entity.name} нет подтверждённого скелета и палитры меша")
    path = resolve_reference(root, source, reference)
    if path is None:
        raise ValueError(f"Клип не найден: {reference}")
    with prepared_copy(path, dvpl) as prepared:
        clip = read_clip(prepared)
    if bpy.context.mode != "OBJECT":
        raise ValueError("Переключите Blender в Object Mode для импорта скелета")
    joints = entity.joints
    if len({joint.name for joint in joints}) != len(joints):
        raise ValueError(f"Повторяющиеся имена костей в {entity.name}")
    frames = _local_animation(joints, clip)
    binds = _absolute(joints, [_dava_matrix(joint.bind_pose) for joint in joints])
    weighted_joints = {index for _, batch, _ in meshes for index in batch.targets}
    for index in weighted_joints:
        if index >= len(joints):
            raise ValueError(f"Палитра меша {entity.name} ссылается за границу скелета")
        verify = binds[index] @ _dava_matrix(joints[index].inverse_bind_pose)
        if max(abs(verify[i][j] - float(i == j)) for i in range(4) for j in range(4)) > 0.001:
            raise ValueError(f"Обратная матрица привязки не совпала: {joints[index].name}")

    armature = bpy.data.armatures.new(entity.name)
    rig = bpy.data.objects.new(entity.name + " · Rig", armature)
    rig.parent = handle
    collection.objects.link(rig)
    rig["DAVA animation"] = reference
    scene = bpy.context.scene
    fps = scene.render.fps / scene.render.fps_base
    rig["DAVA last frame"] = 1.0 + clip.seconds * fps
    layer = bpy.context.view_layer
    previous_active = layer.objects.active
    try:
        layer.objects.active = rig
        bpy.ops.object.mode_set(mode="EDIT")
        for joint, bind in zip(joints, binds):
            bone = armature.edit_bones.new(joint.name)
            if joint.parent is not None:
                bone.parent = armature.edit_bones[joints[joint.parent].name]
            bone.length = 0.15
            bone.matrix = Matrix.LocRotScale(bind.to_translation(), bind.to_quaternion(), None)
    finally:
        if rig.mode == "EDIT":
            bpy.ops.object.mode_set(mode="OBJECT")
        layer.objects.active = previous_active

    for obj, batch, raw in meshes:
        if not batch.targets:
            continue
        groups = {index: obj.vertex_groups.new(name=joints[index].name) for index in batch.targets}
        for vertex, weights in _weight_rows(obj, batch, raw):
            for index, weight in weights.items():
                groups[index].add([vertex], weight, "REPLACE")
        deform = obj.modifiers.new("DAVA Skin", "ARMATURE")
        deform.object = rig

    bones = [rig.pose.bones[joint.name] for joint in joints]
    rest = [bone.bone.matrix_local.copy() for bone in bones]
    bind_to_rest = [bind.inverted() @ bone for bind, bone in zip(binds, rest)]
    previous = {}
    for second, local in frames:
        poses = [pose @ delta for pose, delta in zip(_absolute(joints, local), bind_to_rest)]
        for index, (joint, bone, pose) in enumerate(zip(joints, bones, poses)):
            parent = joint.parent
            basis = bone.bone.convert_local_to_pose(
                pose, rest[index], parent_matrix=poses[parent], parent_matrix_local=rest[parent], invert=True
            ) if parent is not None else rest[index].inverted() @ pose
            location, rotation, scale = basis.decompose()
            if index in previous:
                rotation.make_compatible(previous[index])
            previous[index] = rotation.copy()
            bone.rotation_mode = "QUATERNION"
            bone.location, bone.rotation_quaternion, bone.scale = location, rotation, scale
            for prop in ("location", "rotation_quaternion", "scale"):
                bone.keyframe_insert(data_path=prop, frame=1.0 + second * fps, group=joint.name)
    action = rig.animation_data.action
    action.name = reference.replace("\\", "/").rsplit("/", 1)[-1]
    curves = action.layers[0].strips[0].channelbag(rig.animation_data.action_slot).fcurves
    for curve in curves:
        for point in curve.keyframe_points:
            point.interpolation = "LINEAR"
    return {"reference": reference, "bones": len(joints), "sampled_frames": len(frames),
            "seconds": clip.seconds, "version": clip.version}
