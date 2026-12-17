"""Use the imported Base Color textures in Blender's real-time solid view."""

import bpy


def select_base_textures():
    for material in bpy.data.materials:
        if not material.node_tree:
            continue
        shader = next((node for node in material.node_tree.nodes if node.type == "BSDF_PRINCIPLED"), None)
        if shader and shader.inputs["Base Color"].links:
            texture = next((node for node in material.node_tree.nodes if node.get("DAVA Base Color")),
                           shader.inputs["Base Color"].links[0].from_node)
            if texture.type == "TEX_IMAGE":
                material.node_tree.nodes.active = texture


def textured_view(space):
    space.shading.type = "SOLID"
    space.shading.color_type = "TEXTURE"
    space.shading.light = "STUDIO"
