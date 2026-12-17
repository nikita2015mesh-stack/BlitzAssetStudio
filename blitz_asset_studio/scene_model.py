"""Connect DAVA entities, draw batches, materials and texture references."""

from collections import Counter
from dataclasses import dataclass
from pathlib import Path
import re
import struct

from .formats import unpacked_name
from .scene import SceneReadError, read_scene


_BATCH_KEY = re.compile(r"[0-9]+")


def resource_id(value):
    if isinstance(value, int):
        return value
    if isinstance(value, memoryview) and len(value) in {4, 8}:
        return int.from_bytes(value, "little")
    return None


def existing_resource(path):
    for candidate in (path, path.with_name(path.name + ".dvpl")):
        if candidate.is_file():
            return candidate
    return None


def companion(path, suffix):
    logical = path.with_name(unpacked_name(path.name))
    return existing_resource(logical.with_suffix(suffix))


def resolve_reference(root, scene_source, reference):
    ref = reference.replace("\\", "/")
    if ref.startswith("~res:/"):
        data = next((p for p in scene_source.parents if p.name.casefold() == "data"), root / "Data")
        requested = data / ref.removeprefix("~res:/")
    else:
        requested = scene_source.parent / ref
    requested = requested.resolve()
    if not requested.is_relative_to(root.resolve()):
        return None
    paths = [requested]
    if requested.suffix.casefold() == ".tex":
        paths = [requested.with_suffix(ext) for ext in (".dx11.dds", ".dds", ".dx11.pvr", ".pvr")]
    for path in paths:
        candidate = existing_resource(path)
        if candidate and candidate.resolve().is_relative_to(root.resolve()):
            return candidate
    return None


@dataclass(frozen=True)
class Batch:
    geometry: int
    material: int | None
    lod: int
    switch: int | None
    targets: tuple[int, ...] = ()


@dataclass(frozen=True)
class Joint:
    name: str
    uid: str
    parent: int | None
    bind_pose: tuple
    inverse_bind_pose: tuple


@dataclass(frozen=True)
class Entity:
    name: str
    identifier: int | None
    parent: int | None
    translation: tuple
    rotation: tuple
    scale: tuple
    components: tuple[str, ...]
    batches: tuple[Batch, ...]
    joints: tuple[Joint, ...]
    motions: tuple[str, ...]
    slots: tuple[tuple[str, tuple], ...] = ()

    @property
    def has_skinned_mesh(self):
        return bool(self.joints and any(batch.targets for batch in self.batches))


def _batches(render):
    archive = render.get("ro.batches", {})
    if not isinstance(archive, dict):
        return
    for index, value in archive.items():
        if not isinstance(value, dict) or not _BATCH_KEY.fullmatch(index):
            continue
        group = resource_id(value.get("rb.datasource"))
        if group is not None:
            prefix = f"rb{int(index)}."
            palette = f"skinnedObject.batch{int(index)}."
            raw = render.get(palette + "targetsData", b"")
            targets = ()
            if len(raw) and len(raw) == 4 * render.get(palette + "targetsCount", 0):
                targets = tuple(value for value, in struct.iter_unpack("<I", raw))
            yield Batch(group, resource_id(value.get("rb.nmatname")),
                        render.get(prefix + "lodIndex", -1), render.get(prefix + "switchIndex"), targets)


def _joints(component):
    joints = component.get("joints", {})
    indices = sorted((int(key), value) for key, value in joints.items()
                     if _BATCH_KEY.fullmatch(key) and isinstance(value, dict))
    if [index for index, _ in indices] != list(range(component.get("jointsCount", 0))):
        return ()
    result = []
    for _, joint in indices:
        parent = joint.get("joint.parentIndex", 0xffffff)
        name, uid, bind, inverse = (joint.get(key) for key in (
            "joint.name", "joint.uid", "joint.bindPose", "joint.invBindPose"
        ))
        if not isinstance(name, str) or not isinstance(uid, str) or any(
            not isinstance(matrix, tuple) or len(matrix) != 16 for matrix in (bind, inverse)
        ):
            return ()
        if parent != 0xffffff and (not isinstance(parent, int) or not 0 <= parent < len(result)):
            return ()
        result.append(Joint(name, uid, None if parent == 0xffffff else parent, bind, inverse))
    return tuple(result)


def _entities(roots):
    output = []

    def visit(node, parent):
        components = {
            entry["comp.typename"]: entry for entry in node.get("components", {}).values()
            if isinstance(entry, dict) and "comp.typename" in entry
        }
        transform = components.get("TransformComponent", {})
        render = components.get("RenderComponent", {}).get("rc.renderObj", {})
        slots = components.get("NewSlotComponent", {}).get("slots", {})
        index = len(output)
        output.append(Entity(
            node.get("name") or f"Entity {index}", resource_id(node.get("id")), parent,
            transform.get("tc.localTranslation", (0.0, 0.0, 0.0)),
            transform.get("tc.localRotation", (0.0, 0.0, 0.0, 1.0)),
            transform.get("tc.localScale", (1.0, 1.0, 1.0)),
            tuple(components), tuple(_batches(render)),
            _joints(components.get("SkeletonComponent", {})),
            tuple(components.get("MotionComponent", {}).get("motion.filePaths", [])),
            tuple((slot["name"], slot["transform"]) for slot in slots.values()
                  if isinstance(slot, dict) and isinstance(slot.get("name"), str)
                  and isinstance(slot.get("transform"), tuple) and len(slot["transform"]) == 10),
        ))
        for child in node.get("#hierarchy", []):
            visit(child, index)

    for node in roots:
        visit(node, None)
    return output


@dataclass
class Scene:
    version: int
    entities: list[Entity]
    materials: dict[int, dict]
    ignored_tail: int


def select_motion_references(scene, query):
    """Use a complete SC2 reference if supplied, or retain legacy substring matching."""
    exact = any(query in entity.motions for entity in scene.entities)
    folded = query.casefold()
    selected = {}
    for index, entity in enumerate(scene.entities):
        if exact:
            if query in entity.motions:
                selected[index] = query
            continue
        choices = [ref for ref in dict.fromkeys(entity.motions) if folded in ref.casefold()]
        if len(choices) > 1:
            raise ValueError(f"Уточните имя клипа для {entity.name}: {', '.join(choices)}")
        if choices:
            selected[index] = choices[0]
    if not selected:
        raise ValueError(f"В MotionComponent этой сцены клип «{query}» отсутствует")
    return selected


def load_scene(path):
    version, _count, body, tail = read_scene(path)
    if not isinstance(body.get("#hierarchy"), list):
        raise SceneReadError("Архив SC2 не содержит массива #hierarchy")
    materials = {}
    for entry in body.get("#dataNodes", []):
        if entry.get("##name") == "NMaterial" and (key := resource_id(entry.get("#id"))) is not None:
            materials[key] = entry
    return Scene(version, _entities(body["#hierarchy"]), materials, tail)


def material_config(scene, identifier, config="Default"):
    """Return a merged material configuration and the ID that defines its base."""
    chain = []
    seen = set()
    while identifier in scene.materials and identifier not in seen:
        seen.add(identifier)
        chain.append((identifier, scene.materials[identifier]))
        identifier = resource_id(chain[-1][1].get("parentMaterialKey"))
    merged = {}
    for _, material in reversed(chain):
        configs = {
            value.get("configName"): value for key, value in material.items()
            if key.startswith("configArchive_") and isinstance(value, dict)
        }
        selected = configs.get(config, configs.get("Default", {}))
        for slot in ("textures", "flags", "properties", "enabledPresets"):
            merged.setdefault(slot, {}).update(material.get(slot, {}))
            merged[slot].update(selected.get(slot, {}))
        for key in ("materialName", "fxName"):
            if key in material:
                merged[key] = material[key]
            if key in selected:
                merged[key] = selected[key]
    return merged, chain[-1][0] if chain else None


def describe_scene(scene, root, source):
    batches = [batch for entity in scene.entities for batch in entity.batches]
    materials = {}
    for identifier, material in scene.materials.items():
        config, base = material_config(scene, identifier)
        if base != identifier:
            continue
        textures = {}
        for slot, reference in config["textures"].items():
            actual = resolve_reference(root, source, reference)
            textures[slot] = {"reference": reference, "file": actual.relative_to(root).as_posix() if actual else None}
        materials[identifier] = {
            "name": material.get("materialName"), "shader": config.get("fxName"),
            "configs": [value.get("configName") for key, value in material.items()
                        if key.startswith("configArchive_") and isinstance(value, dict)],
            "textures": textures,
        }
    return {
        "version": scene.version, "unparsed_bytes": scene.ignored_tail,
        "entity_count": len(scene.entities), "batch_count": len(batches),
        "geometry_ids": sorted({batch.geometry for batch in batches}),
        "lod_batches": dict(sorted(Counter(batch.lod for batch in batches).items())),
        "base_materials": materials,
        "entities": [{
            "name": x.name, "id": x.identifier, "parent": x.parent,
            "translation": x.translation, "rotation_xyzw": x.rotation, "scale": x.scale,
            "components": x.components,
            "batches": [vars(batch) for batch in x.batches],
            "joints": [vars(joint) for joint in x.joints],
            "motion_references": [{
                "reference": ref,
                "file": actual.relative_to(root).as_posix() if (actual := resolve_reference(root, source, ref)) else None,
            } for ref in x.motions],
        } for x in scene.entities],
    }
