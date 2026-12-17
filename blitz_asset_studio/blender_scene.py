"""Rebuild the editable static scene on top of the installed DAVA geometry operator."""

from array import array
from pathlib import Path
import re
import shutil
import struct
from tempfile import TemporaryDirectory

import bpy

from .camouflage import camouflage_parts
from .blender_texture_nodes import connect_camouflage_maps, is_color_slot
from .formats import extension, unpacked_name
from .media import convert
from .pvr import write_pvr_png
from .scene import read_geometry_records
from .scene_model import material_config, resource_id, resolve_reference, select_motion_references
from .texture_channels import texture_channels
from .unpack import prepared_copy


_GROUP_NAME = re.compile(r"PolygonGroup([0-9]+)(?:\.[0-9]+)?")


def _raw_groups(path, objects):
    records = {resource_id(node["#id"]): node for node in read_geometry_records(path)
               if node.get("##name") == "PolygonGroup"}
    matches = {}
    for obj in objects:
        match = _GROUP_NAME.fullmatch(obj.name)
        if match and int(match[1]) in records:
            matches[int(match[1])] = obj
    if matches.keys() != records.keys():
        raise ValueError("Имена объектов импортёра DAVA не совпали с идентификаторами SCG")
    return records, matches


def _add_uvs(mesh, record):
    from io_scene_dava.Geometry.PolygonGroup import VertexFormat

    layout = VertexFormat(record["vertexFormat"])
    vertices = record["vertices"]
    if record.get("packing", 0) != 0 or len(vertices) != layout.stride * len(mesh.vertices):
        return False
    uv_reader = struct.Struct("<2f")
    for i in range(4):
        offset = getattr(layout, f"TEXCOORD{i}")
        if offset < 0:
            continue
        coords = [uv_reader.unpack_from(vertices, v.index * layout.stride + offset) for v in mesh.vertices]
        mapped = array("f")
        for loop in mesh.loops:
            u, v = coords[loop.vertex_index]
            mapped.extend((u, 1.0 - v))
        layer = mesh.uv_layers.new(name=f"UV{i}")
        layer.uv.foreach_set("vector", mapped)
    if mesh.uv_layers:
        mesh.uv_layers.active_index = 0
    return bool(mesh.uv_layers)


def _bucket(collection, buckets, role, lod):
    if (role, lod) not in buckets:
        title = role if lod < 0 else f"{role} · LOD {lod}"
        child = bpy.data.collections.new(title)
        child.hide_render = role != "Основная геометрия" or lod > 0
        child.hide_viewport = child.hide_render
        collection.children.link(child)
        buckets[role, lod] = child
    return buckets[role, lod]


def _role(entity, parent_role):
    tokens = entity.name.casefold().split("_")
    if tokens[0] == "hp" or parent_role == "Точки крепления":
        return "Точки крепления"
    if "crash" in tokens or parent_role == "Повреждённые детали":
        return "Повреждённые детали"
    return "Основная геометрия"


class _Materials:
    def __init__(self, root, source, scene, dvpl, preset, complete):
        self.root, self.source, self.scene, self.dvpl = root, source, scene, dvpl
        self.preset = preset
        self.complete = complete
        self.materials = {}
        self.images = {}
        self.warnings = set()

    def image(self, ref, noncolor=False):
        source = resolve_reference(self.root, self.source, ref)
        if source is None:
            self.warnings.add(f"Файл текстуры отсутствует: {ref}")
            return None, None
        key = source, noncolor
        if key in self.images:
            return self.images[key]
        image, channels = None, None
        try:
            with TemporaryDirectory(prefix="blitz-texture-") as work, prepared_copy(source, self.dvpl) as path:
                work = Path(work)
                name = unpacked_name(source.name)
                suffix = extension(name)
                with path.open("rb") as stream:
                    channels = texture_channels(stream.read(148), suffix)
                staged = work / name
                if suffix == "pvr":
                    staged = staged.with_suffix(".png")
                    write_pvr_png(path, staged)
                else:
                    shutil.copyfile(path, staged)
                try:
                    if suffix not in {"dds", "png", "pvr"}:
                        raise RuntimeError(f"Формат текстуры {suffix} требует отдельного декодера")
                    image = bpy.data.images.load(str(staged))
                    if not all(image.size) or not image.has_data:
                        raise RuntimeError("Blender не прочитал текстуру")
                except RuntimeError:
                    if image is not None:
                        bpy.data.images.remove(image)
                        image = None
                    staged = convert(self.root, source, work / "decoded.png", self.dvpl)
                    image = bpy.data.images.load(str(staged))
                image.name = name
                image.alpha_mode = "CHANNEL_PACKED"
                if noncolor:
                    image.colorspace_settings.name = "Non-Color"
                if self.complete and staged.suffix.casefold() == ".dds":
                    payload = staged.read_bytes()
                    image.pack(data=payload, data_len=len(payload))
                else:
                    image.pack()
                image.filepath = "//" + staged.name
        except (OSError, RuntimeError, ValueError) as exc:
            if image is not None:
                bpy.data.images.remove(image)
            self.warnings.add(f"Текстура {ref}: {exc}")
            image = None
        self.images[key] = image, channels
        return self.images[key]

    def material(self, identifier):
        if identifier not in self.scene.materials:
            return None
        config, base = material_config(self.scene, identifier, self.preset)
        textures = config["textures"]
        shader = config.get("fxName", "")
        flags = config["flags"]
        properties = tuple(sorted((key, bytes(value)) for key, value in config["properties"].items()
                                  if isinstance(value, memoryview)))
        key = (base, tuple(sorted(textures.items())), shader, tuple(sorted(flags.items())),
               tuple(sorted(config["enabledPresets"].items())), properties)
        if key in self.materials:
            return self.materials[key]
        name = self.scene.materials[base].get("materialName") or f"Материал {base}"
        material = bpy.data.materials.new(name)
        self.materials[key] = material
        material["DAVA shader"] = shader
        material["DAVA material ID"] = str(base)
        for slot, path in textures.items():
            material[f"DAVA {slot}"] = path
        material.use_nodes = True
        nodes, links = material.node_tree.nodes, material.node_tree.links
        bsdf = next(node for node in nodes if node.type == "BSDF_PRINCIPLED")

        image_nodes = {}

        def image_node(slot, y):
            if slot in image_nodes:
                return image_nodes[slot]
            noncolor = not is_color_slot(slot)
            image, channels = self.image(textures[slot], noncolor)
            node = None
            if image is not None:
                node = nodes.new("ShaderNodeTexImage")
                node.label, node.image, node.location = slot, image, (-1120, y)
            image_nodes[slot] = node, channels
            return image_nodes[slot]

        color_slot = None
        for slot in ("baseColorMap", "albedo", "diffuseMap", "albedoMap"):
            if slot not in textures:
                continue
            node, _ = image_node(slot, 400)
            if node:
                color_slot = slot
                node["DAVA Base Color"] = True
                nodes.active = node
                links.new(node.outputs["Color"], bsdf.inputs["Base Color"])
                if config["enabledPresets"].get("AlphaTest"):
                    links.new(node.outputs["Alpha"], bsdf.inputs["Alpha"])
                break

        if "baseRMMap" in textures:
            y = -50 if self.complete else 90
            node, channels = image_node("baseRMMap", y)
            if self.complete and node and (channels is None or len(channels) != 2):
                channels = ("Red", "Green")
            if node and channels and len(channels) == 2:
                split = nodes.new("ShaderNodeSeparateColor")
                split.label, split.location = "Шероховатость / металличность", (-875, y)
                links.new(node.outputs["Color"], split.inputs["Color"])
                for src, dst in zip(channels, ("Roughness", "Metallic")):
                    links.new((node if src == "Alpha" else split).outputs[src], bsdf.inputs[dst])
            elif node:
                self.warnings.add(f"Каналы roughness/metallic не определены: {textures['baseRMMap']}")
        if self.complete:
            order = ("baseNormalMap", "normalmap", "miscMap", "maskMap")
            locations = {"baseNormalMap": 240, "normalmap": 240 if "baseNormalMap" not in textures else -1050,
                         "miscMap": -490, "maskMap": -760}
            slots = [slot for slot in order if slot in textures]
            extra = sorted(textures.keys() - set(slots) - {color_slot, "baseRMMap"})
            for slot in slots:
                image_node(slot, locations[slot])
            for index, slot in enumerate(extra):
                image_node(slot, -1340 - 290 * index)
            connect_camouflage_maps(nodes, links, bsdf, config, image_nodes, color_slot)
            if color_slot:
                nodes.active = image_nodes[color_slot][0]
        return material


def _attach_camouflage(root, source, scene, instances, collection, dvpl, textures, skin):
    from .geometry import import_prepared, prepare_geometry

    attachments, warnings = camouflage_parts(root, source, scene, skin.parts)
    parts = []
    scene_root = bpy.context.scene.collection
    for index, slot, transform, original in attachments:
        existing = {child.as_pointer() for child in scene_root.children}
        try:
            with prepare_geometry(root, original, dvpl) as (geometry, label), prepared_copy(original, dvpl) as sc2:
                result = import_prepared(geometry, label, sc2, original, root, dvpl, textures,
                                         complete_materials=True)
        except (OSError, RuntimeError, ValueError) as exc:
            warnings.append(f"Деталь камуфляжа {slot}: {exc}")
            continue
        part = next(child for child in scene_root.children if child.as_pointer() not in existing)
        collection.children.link(part)
        scene_root.children.unlink(part)
        mount = bpy.data.objects.new(slot, None)
        part.objects.link(mount)
        mount.parent = instances[index]
        mount.empty_display_size = 0.1
        mount.location = transform[:3]
        mount.scale = transform[3:6]
        x, y, z, w = transform[6:]
        mount.rotation_mode = "QUATERNION"
        mount.rotation_quaternion = (w, x, y, z)
        for item in tuple(part.objects):
            if item != mount and item.parent is None:
                item.parent = mount
        part["DAVA camouflage slot"] = slot
        part["DAVA source"] = original.relative_to(root).as_posix()
        parts.append({"slot": slot, "file": part["DAVA source"], "batches": result["scene"]["batches"],
                      "packed_textures": result["scene"]["packed_textures"]})
        warnings.extend(result["scene"]["warnings"])
    return parts, warnings


def apply_pattern(materials, skin, origin):
    image, _ = materials.image(skin.pattern)
    if not image:
        raise ValueError(f"Недоступна текстура {skin.pattern}")
    applied = 0
    for mat in materials.materials.values():
        nodes, links = mat.node_tree.nodes, mat.node_tree.links
        base = next((node for node in nodes if node.get("DAVA Base Color")), None)
        if not base or any(s in base.image.name.casefold() for s in ("track", "caterpillar")):
            continue
        shader = next(node for node in nodes if node.type == "BSDF_PRINCIPLED")
        socket = shader.inputs["Base Color"]
        if not socket.is_linked:
            continue
        previous = socket.links[0].from_socket
        coords = nodes.new("ShaderNodeTexCoord")
        coords.object, coords.location = origin, (-500, 1080)
        mapping = nodes.new("ShaderNodeMapping")
        x, y = skin.scale
        mapping.inputs["Scale"].default_value = (x, x, y)
        mapping.location = (-260, 1080)
        pattern = nodes.new("ShaderNodeTexImage")
        pattern.image, pattern.label = image, skin.name
        pattern.projection, pattern.projection_blend = "BOX", 0.15
        pattern.location = (20, 1080)
        mix = nodes.new("ShaderNodeMixRGB")
        mix.label, mix.location = skin.name, (580, 830)
        mix.blend_type = "OVERLAY"
        mix.inputs[0].default_value = skin.opacity
        links.new(coords.outputs["Object"], mapping.inputs["Vector"])
        links.new(mapping.outputs["Vector"], pattern.inputs["Vector"])
        links.new(previous, mix.inputs[1])
        links.new(pattern.outputs["Color"], mix.inputs[2])
        links.new(mix.outputs[0], socket)
        mat["DAVA pattern"] = skin.pattern
        applied += 1
    if not applied:
        raise ValueError("Нет цветового материала для узора")


def rebuild_scene(path, scene, source, root, dvpl, raw_objects, collection, textures=True, motion="",
                  vehicle=None, vehicle_variant="", aim_demo=False, camouflage=None, complete_materials=False):
    if scene.ignored_tail:
        raise ValueError(f"Остались непрочитанные данные SC2: {scene.ignored_tail} байт")
    selected_motions = select_motion_references(scene, motion) if motion else {}
    records, objects = _raw_groups(path, raw_objects)
    used = set()
    referenced = {batch.geometry for entity in scene.entities for batch in entity.batches}
    if missing := referenced - objects.keys():
        raise ValueError(f"Группы SCG для сцены отсутствуют: {sorted(missing)[:20]}")
    if not referenced:
        raise ValueError("SC2 не содержит поддерживаемых ссылок RenderBatch на соседний SCG")
    buckets = {}
    instances = []
    roles = []
    uv_count = sum(_add_uvs(objects[key].data, raw) for key, raw in records.items())
    materials = _Materials(root, source, scene, dvpl, camouflage.preset if camouflage else "Default",
                           complete_materials or bool(camouflage))
    motions = []
    for index, entity in enumerate(scene.entities):
        handle = bpy.data.objects.new(entity.name, None)
        handle.empty_display_size = 0.1
        collection.objects.link(handle)
        parent_role = ""
        if entity.parent is not None:
            handle.parent = instances[entity.parent]
            parent_role = roles[entity.parent]
        x, y, z, w = entity.rotation
        handle.rotation_mode = "QUATERNION"
        handle.rotation_quaternion = (w, x, y, z)
        handle.location, handle.scale = entity.translation, entity.scale
        if entity.identifier is not None:
            handle["DAVA entity ID"] = str(entity.identifier)
        handle["DAVA components"] = ", ".join(entity.components)
        role = _role(entity, parent_role)
        roles.append(role)
        instances.append(handle)
        entity_meshes = []
        for batch in entity.batches:
            obj = objects[batch.geometry]
            if batch.geometry in used:
                obj = obj.copy()
                obj.data = obj.data.copy()
            else:
                collection.objects.unlink(obj)
            used.add(batch.geometry)
            _bucket(collection, buckets, role, batch.lod).objects.link(obj)
            obj.parent = handle
            obj.name = f"{entity.name} · PG {batch.geometry}"
            obj["DAVA geometry ID"] = str(batch.geometry)
            obj["DAVA LOD"] = batch.lod
            if batch.switch is not None:
                obj["DAVA switch index"] = batch.switch
            if batch.material is not None:
                obj["DAVA material ID"] = str(batch.material)
                if textures and (material := materials.material(batch.material)):
                    obj.data.materials.clear()
                    obj.data.materials.append(material)
            entity_meshes.append((obj, batch, records[batch.geometry]))
        if reference := selected_motions.get(index):
            from .blender_motion import import_motion

            motions.append(import_motion(root, source, dvpl, reference, entity, handle, entity_meshes, collection))

    for key in objects.keys() - used:
        collection.objects.unlink(objects[key])
        _bucket(collection, buckets, "Несвязанные группы", -1).objects.link(objects[key])
    collection["DAVA SC2 version"] = scene.version
    if camouflage and camouflage.pattern:
        apply_pattern(materials, camouflage, instances[0])
    info = {"entities": len(instances), "batches": sum(len(e.batches) for e in scene.entities),
            "unique_groups": len(used), "uv_meshes": uv_count, "materials": len(materials.materials),
            "packed_textures": sum(image is not None for image, _ in materials.images.values()),
            "animations": motions, "warnings": sorted(materials.warnings)}
    if camouflage:
        parts, warnings = _attach_camouflage(root, source, scene, instances, collection, dvpl, textures, camouflage)
        has_preset = camouflage.preset != "Default" and any(
            isinstance(config, dict) and config.get("configName") == camouflage.preset
            for material in scene.materials.values() for key, config in material.items()
            if key.startswith("configArchive_")
        )
        if camouflage.preset != "Default" and not has_preset:
            warnings.append(f"Набор материалов камуфляжа отсутствует в SC2: {camouflage.preset}")
        if not parts and not has_preset and not camouflage.pattern:
            details = ". ".join(warnings) or "В SC2 отсутствуют материалы и детали облика"
            raise ValueError(f"Не удалось применить камуфляж «{camouflage.name}». {details}")
        collection["DAVA camouflage"] = camouflage.identifier
        collection["DAVA material preset"] = camouflage.preset
        info["camouflage"] = {"id": camouflage.identifier, "name": camouflage.name,
                              "preset": camouflage.preset, "parts": parts, "pattern": camouflage.pattern}
        info["warnings"].extend(warnings)
    if vehicle is not None:
        from .blender_vehicle import apply_vehicle_controls

        info["vehicle"] = apply_vehicle_controls(vehicle, vehicle_variant, scene, instances, collection, aim_demo)
        info["warnings"].extend(info["vehicle"]["warnings"])
    return info
