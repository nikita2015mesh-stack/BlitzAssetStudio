"""Verify an exported Tiger Maus motion demo after reopening it in Blender."""

import bpy


def main():
    scene = bpy.context.scene
    rig, = (obj for obj in scene.objects if obj.type == "ARMATURE")
    assert len(rig.data.bones) == 19
    assert rig.animation_data.action.name.endswith("onshoot.anim")
    assert (scene.frame_start, scene.frame_end) == (1, 25)
    meshes = [obj for obj in scene.objects if obj.type == "MESH" and obj.visible_get()
              and any(modifier.type == "ARMATURE" and modifier.object == rig for modifier in obj.modifiers)]
    assert meshes, "No visible skinned geometry"

    def points(frame):
        scene.frame_set(frame)
        graph = bpy.context.evaluated_depsgraph_get()
        return [
            vertex.co.copy() for obj in meshes for vertex in obj.evaluated_get(graph).data.vertices
        ]

    original = [vertex.co.copy() for obj in meshes for vertex in obj.data.vertices]
    rig.data.pose_position = "REST"
    resting = points(1)
    rig.data.pose_position = "POSE"
    first = points(1)
    displaced = points(10)
    rest_error = max((a - b).length for a, b in zip(original, resting, strict=True))
    movement = max((a - b).length for a, b in zip(first, displaced, strict=True))
    assert rest_error < 0.001, rest_error
    assert movement > 0.01, movement
    print(f"Rig: 19 bones, rest error {rest_error:.6f}, max mesh motion {movement:.6f}")


if __name__ == "__main__":
    main()
