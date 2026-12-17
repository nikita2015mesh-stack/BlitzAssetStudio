"""Connect the verified texture channels of a legendary camouflage in Blender."""

import struct


_COLOR_SLOTS = {
    "albedo", "baseColorMap", "diffuseMap", "albedoMap", "cubemap", "detail", "decalColorMap", "emissiveMap", "lightmap",
    "pbrDecalColorRoughnessMap", "pbrDetailColorMap",
}


def _math(nodes, links, location, operation, *values):
    node = nodes.new("ShaderNodeMath")
    node.operation, node.location = operation, location
    for socket, value in zip(node.inputs, values):
        if isinstance(value, (int, float)):
            socket.default_value = value
        else:
            links.new(value, socket)
    return node.outputs[0]


def _split(nodes, links, texture, layout, label, y):
    separate = nodes.new("ShaderNodeSeparateColor")
    separate.label, separate.location = label, (-875, y)
    links.new(texture.outputs["Color"], separate.inputs["Color"])
    return tuple((texture if key == "Alpha" else separate).outputs[key] for key in layout)


def _connect_normal(nodes, links, bsdf, texture, layout, packed):
    red, green, blue = _split(nodes, links, texture, (*layout, "Blue"), "Каналы нормали", 240)
    # _add_uvs mirrors V, so the component along the Blender bitangent changes sign.
    y = _math(nodes, links, (-690, 125), "SUBTRACT", 1.0, green)
    if packed:
        nx = _math(nodes, links, (-690, 550), "SUBTRACT", red, 0.5)
        ny = _math(nodes, links, (-690, 830), "SUBTRACT", green, 0.5)
        xx = _math(nodes, links, (-510, 550), "MULTIPLY", nx, nx)
        yy = _math(nodes, links, (-510, 830), "MULTIPLY", ny, ny)
        radius_squared = _math(nodes, links, (-330, 830), "ADD", xx, yy)
        z_squared = _math(nodes, links, (-150, 830), "SUBTRACT", 0.25, radius_squared)
        clamped = _math(nodes, links, (30, 830), "MAXIMUM", 0.0, z_squared)
        z = _math(nodes, links, (210, 830), "SQRT", clamped)
        blue = _math(nodes, links, (390, 830), "ADD", 0.5, z)
    combined = nodes.new("ShaderNodeCombineColor")
    combined.location = (570, 520)
    for value, channel in zip((red, y, blue), ("Red", "Green", "Blue")):
        links.new(value, combined.inputs[channel])
    normal = nodes.new("ShaderNodeNormalMap")
    normal.uv_map, normal.location = "UV0", (750, 520)
    links.new(combined.outputs["Color"], normal.inputs["Color"])
    links.new(normal.outputs["Normal"], bsdf.inputs["Normal"])


def _property(config, name, default):
    raw = config["properties"].get(name)
    if isinstance(raw, memoryview) and len(raw) == 5 + 4 * len(default):
        count, = struct.unpack_from("<I", raw, 1)
        if count == 1:
            return struct.unpack_from("<" + "f" * len(default), raw, 5)
    return default


def connect_camouflage_maps(nodes, links, bsdf, config, images, color_slot):
    bsdf.location = (980, 380)
    next(node for node in nodes if node.type == "OUTPUT_MATERIAL").location = (1320, 380)
    color = images.get(color_slot, (None, None))[0]
    for slot in ("baseNormalMap", "normalmap"):
        if slot not in images:
            continue
        texture, layout = images[slot]
        if texture:
            packed = slot == "baseNormalMap" or layout == ("Red", "Green")
            channels = layout if packed and layout and len(layout) == 2 else ("Red", "Green")
            _connect_normal(nodes, links, bsdf, texture, channels, packed)
            break
    if color_slot == "albedo" and color and not config["enabledPresets"].get("AlphaTest"):
        links.new(color.outputs["Alpha"], bsdf.inputs["Specular IOR Level"])

    alpha_mask, alpha_layout = images.get("alphamask", (None, None))
    for texture in (alpha_mask, images.get("vertexDisplacementMap", (None, None))[0]):
        if texture:
            uv = nodes.new("ShaderNodeUVMap")
            uv.uv_map, uv.location = "UV1", (texture.location.x - 180, texture.location.y)
            links.new(uv.outputs["UV"], texture.inputs["Vector"])
    if alpha_mask or config["enabledPresets"].get("AlphaTest"):
        alpha = color.outputs["Alpha"] if color else 1.0
        if alpha_mask:
            value, = _split(nodes, links, alpha_mask, (alpha_layout or ("Alpha",))[:1],
                            "Маска прозрачности", alpha_mask.location.y)
            alpha = _math(nodes, links, (120, -820), "MULTIPLY", alpha, value)
        if config["enabledPresets"].get("AlphaTest"):
            threshold, = _property(config, "alphatestThreshold", (0.0,))
            alpha = _math(nodes, links, (340, -820), "GREATER_THAN", alpha, threshold)
        links.new(alpha, bsdf.inputs["Alpha"])

    miscellaneous, layout = images.get("miscMap", (None, None))
    if miscellaneous:
        channels = layout if layout and len(layout) == 2 else ("Red", "Green")
        occlusion, emission = _split(nodes, links, miscellaneous, channels,
                                     "Окклюзия / эмиссия", -490)
        if color:
            mix = nodes.new("ShaderNodeMixRGB")
            mix.label, mix.blend_type, mix.location = "Затенение по карте AO", "MULTIPLY", (700, -240)
            mix.inputs["Fac"].default_value = 1.0
            links.new(color.outputs["Color"], mix.inputs[1])
            links.new(occlusion, mix.inputs[2])
            links.new(mix.outputs["Color"], bsdf.inputs["Base Color"])

        flags = config["flags"]
        if color and flags.get("EMISSIVE_ALBEDO"):
            factor, = _property(config, "emissiveAlbedoFactor", (1.0,))
            links.new(color.outputs["Color"], bsdf.inputs["Emission Color"])
            strength = _math(nodes, links, (700, -500), "MULTIPLY", emission, max(0.0, factor))
            links.new(strength, bsdf.inputs["Emission Strength"])
        elif flags.get("EMISSIVE_COLOR"):
            rgb = _property(config, "emissiveColor", (1.0, 1.0, 1.0))
            bsdf.inputs["Emission Color"].default_value = (*rgb, 1.0)
            links.new(emission, bsdf.inputs["Emission Strength"])

    mask, layout = images.get("maskMap", (None, None))
    if mask:
        channels = layout if layout and len(layout) == 2 else ("Red", "Green")
        _split(nodes, links, mask, channels, "Маска декали / грязи DAVA", -760)


def is_color_slot(slot):
    return slot in _COLOR_SLOTS
