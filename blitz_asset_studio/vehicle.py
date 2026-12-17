"""Read vehicle XML and the scalar/mapping subset used by DAVA parameter files."""

import base64
import binascii
from dataclasses import dataclass
from functools import lru_cache
import json
import math
from pathlib import Path, PurePosixPath
import re
import struct
import xml.etree.ElementTree as ET

from .catalog import NATIONS
from .formats import extension, unpacked_name
from .scene_model import companion, resolve_reference
from .unpack import input_path, prepared_copy


_YAML_LINE = re.compile(r"^( *)([A-Za-z0-9_-]+):(?:[ \t]+(.*))?$")
_SCENE_PART = re.compile(r"(?:turret|gun)_[0-9]+")
_VEHICLE_PREFIX = re.compile(r"^[A-Za-z]+[0-9]+_")
_TUTORIAL_BOT = re.compile(r"_tutorial_bot[0-9]*$", re.I)


def _read_yaml(path):
    """Keep scalar paths in ordinary indented mappings, as used in Parameters."""
    data = {}
    parents = []
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        if not (match := _YAML_LINE.fullmatch(line)):
            continue
        indent, key, scalar = match.groups()
        while parents and len(indent) <= parents[-1][0]:
            parents.pop()
        if not scalar or not scalar.strip():
            parents.append((len(indent), key))
        else:
            data[tuple(item[1] for item in parents) + (key,)] = scalar.strip()
    return data


def _scalar(value):
    if value is None:
        return None
    try:
        return json.loads(value)
    except ValueError:
        return value


def _numbers(value, count=None):
    if value is None:
        return None
    if isinstance(value, str):
        value = value.strip().strip("[]").replace(",", " ").split()
    try:
        result = tuple(float(part) for part in value)
    except (TypeError, ValueError):
        return None
    if not result or count is not None and len(result) != count or not all(map(math.isfinite, result)):
        return None
    return result


def _ranged(value):
    pair = _numbers(value, 2)
    return pair if pair and pair[0] <= pair[1] else None


def _axes(vector):
    if vector is not None:
        x, y, z = vector
        return x, z, y
    return None


def _model_name(reference):
    if reference:
        return PurePosixPath(reference.replace("\\", "/")).stem.casefold()
    return None


def _models(node):
    return {entry.tag: entry.text.strip() for entry in node.findall("models/*") if entry.text}


@dataclass(frozen=True)
class Recoil:
    distance: float
    backward_seconds: float
    forward_seconds: float


@dataclass(frozen=True)
class Variant:
    turret: str
    gun: str
    turret_definition: str
    gun_definition: str
    hull_offset: tuple
    turret_pivot: tuple | None
    gun_pivot: tuple | None
    xml_yaw: tuple | None
    xml_pitch: tuple | None
    turret_collision_delta: float | None
    gun_collision_delta: float | None
    recoil: Recoil | None
    turret_models: dict
    gun_models: dict

    @property
    def key(self):
        return f"{self.turret}/{self.gun}"

    @property
    def xml_key(self):
        return f"{self.key}@{self.turret_definition}/{self.gun_definition}"


@dataclass(frozen=True)
class Vehicle:
    yaml: Path
    xml: Path
    scene: Path
    variants: tuple[Variant, ...]
    resources: dict
    suspension: dict
    hull_models: dict
    chassis_hull_offsets: dict
    extra_turret_slots: tuple[str, ...]

    def select(self, key: str) -> Variant:
        if not self.variants or self.extra_turret_slots:
            raise ValueError("Для этой схемы установок пока нельзя создать однозначные органы управления")
        if key == "default":
            return self.variants[0]
        matches = [variant for variant in self.variants if key.casefold() in
                   {variant.key, variant.xml_key.casefold()}]
        if len(matches) == 1:
            return matches[0]
        if matches:
            options = ", ".join(variant.xml_key for variant in matches)
            raise ValueError(f"Модели {key} используются в нескольких вариантах XML. Укажите {options}")
        available = ", ".join(dict.fromkeys(variant.key for variant in self.variants))
        raise ValueError(f"Вариант «{key}» не найден. Доступны {available}")


def entity_indices(scene):
    names = {}
    for index, entity in enumerate(scene.entities):
        names.setdefault(entity.name.casefold(), []).append(index)
    return names


def demo_aim(variant):
    """Choose one short movement inside the supplied limits from the neutral pose."""
    for axis, limits in (("x", variant.xml_pitch), ("z", variant.xml_yaw)):
        if limits and limits[0] <= 0 <= limits[1] and limits[0] != limits[1]:
            low, high = limits if axis == "z" else (-limits[1], -limits[0])
            angle = high if high >= -low else low
            return axis, max(-8.0, min(8.0, angle))
    return None


def vehicle_mounts(scene, names, variant):
    """Resolve the turret, gun and shared root for the selected XML loadout."""
    if variant.turret_pivot is None or variant.gun_pivot is None:
        raise ValueError(f"В XML отсутствует точка установки для {variant.key}")
    def outer_parts(name):
        indices = names.get(name, ())
        nested = set()
        for index in indices:
            parent = scene.entities[index].parent
            while parent is not None:
                if parent in indices:
                    nested.add(index)
                    break
                parent = scene.entities[parent].parent
        return [index for index in indices if index not in nested]

    guns, turrets = outer_parts(variant.gun), outer_parts(variant.turret)
    if len(guns) != 1:
        raise ValueError(f"SC2 должен содержать один узел {variant.gun} для варианта {variant.key}")
    gun, = guns

    def root(index):
        while (parent := scene.entities[index].parent) is not None:
            index = parent
        return index

    hulls = names.get("hull", ())
    if len(turrets) == 1:
        turret, = turrets
        anchor = turret
    elif (not turrets and len(hulls) == 1 and not any(re.fullmatch(r"turret_[0-9]+", name) for name in names)
          and variant.xml_yaw and variant.xml_yaw[1] - variant.xml_yaw[0] <= 90):
        # A casemate uses the XML traverse pivot even though it has no separate turret mesh.
        turret = None
        anchor, = hulls
    else:
        raise ValueError(f"SC2 должен содержать один узел {variant.turret} для варианта {variant.key}")

    body = root(anchor)
    if body in (anchor, gun) or body != root(gun) or any(root(hull) != body for hull in hulls):
        # Legacy SC2 files can put the hull, turret, and gun at the top level in model coordinates.
        body = None
    return turret, gun, body


def _base64_records(value, record):
    if not isinstance(value, str):
        return None
    try:
        data = base64.b64decode(value.removesuffix("\f"), validate=True)
    except (ValueError, binascii.Error):
        return None
    if len(data) % struct.calcsize(record):
        return None
    return list(struct.iter_unpack(record, data))


def _suspension(data):
    report = {}
    for key in ("enabled", "wheelsReactionSpeed", "chunkPrototypeExtending"):
        if (value := data.get(("suspension", key))) is not None:
            report[key] = _scalar(value)
    records = _base64_records(_scalar(data.get(("suspension", "wheels"))), "<Iff")
    if records is not None and all(row[0] in {0, 1} and all(map(math.isfinite, row[1:])) for row in records):
        report["wheel_records_flags_and_values"] = records
    for key in ("leftTrackChains", "rightTrackChains", "trackBendingInfo", "trackLayingInfo"):
        section = {}
        for fields, value in data.items():
            if len(fields) != 3 or fields[:2] != ("suspension", key):
                continue
            scalar = _scalar(value)
            if key.endswith("Chains"):
                scalar = _base64_records(scalar, "<ffI")
            section[fields[-1]] = scalar
        if section:
            report[key] = section
    return report


def _delta(data, part, point):
    observed = _numbers(data.get(("collision", part, "points")), 3)
    return math.dist(tuple(-x for x in observed), point) if observed is not None and point is not None else None


def _recoil(data, part):
    block = ("gunRecoil", part)
    if _scalar(data.get((*block, "enabled"))) is not True:
        return None
    values = [_scalar(data.get((*block, k))) for k in ("distance", "durationBackward", "durationForward")]
    if all(type(value) in {int, float} and math.isfinite(value) and value > 0 for value in values):
        return Recoil(*values)
    return None


def _variants(xml, data, hull_offset):
    turret_pivot = _axes(_numbers(xml.findtext("hull/turretPositions/turret"), 3))
    if turret_pivot is not None:
        turret_pivot = tuple(a + b for a, b in zip(hull_offset, turret_pivot))
    result = []
    for turret in xml.findall("turrets0/*"):
        tm = _models(turret)
        tn = _model_name(tm.get("undamaged"))
        gun_offset = _axes(_numbers(turret.findtext("gunPosition"), 3))
        gun_pivot = tuple(a + b for a, b in zip(turret_pivot, gun_offset)) if turret_pivot and gun_offset else None
        for gun in turret.findall("guns/*"):
            gm = _models(gun)
            gn = _model_name(gm.get("undamaged"))
            if not tn or not gn or not all(_SCENE_PART.fullmatch(name) for name in (tn, gn)):
                continue
            result.append(Variant(tn, gn, turret.tag, gun.tag, hull_offset, turret_pivot, gun_pivot,
                                  _ranged(turret.findtext("yawLimits")), _ranged(gun.findtext("pitchLimits")),
                                  _delta(data, tn, turret_pivot), _delta(data, gn, gun_pivot),
                                  _recoil(data, gn), tm, gm))
    return tuple(result)


def _read_vehicle(root, data_root, yaml_path, dvpl, required_scene):
    yaml_path = input_path(root, yaml_path)
    with prepared_copy(yaml_path, dvpl) as path:
        data = _read_yaml(path)
    ref = _scalar(data.get(("resourcesPath", "blitzModelPath")))
    if not isinstance(ref, str):
        if required_scene is None:
            raise ValueError(f"{yaml_path.name} не задаёт resourcesPath.blitzModelPath")
        return None
    scene = resolve_reference(root, data_root / "3d" / "_", ref)
    if scene is None or required_scene is not None and scene.resolve() != required_scene:
        return None
    stem = Path(unpacked_name(yaml_path.name)).stem
    definitions = data_root / "XML" / "item_defs" / "vehicles" / yaml_path.parent.name
    xml_path = companion(definitions / stem, ".xml")
    if xml_path is None:
        raise ValueError(f"Не найден XML машины {stem}")
    xml_path = input_path(root, xml_path)
    with prepared_copy(xml_path, dvpl) as path:
        try:
            xml = ET.parse(path).getroot()
        except ET.ParseError as exc:
            raise ValueError(f"Не прочитан XML машины {stem}: {exc}") from exc
    resources = {}
    for key in ("blitzModelPath", "collisionMesh", "smokeEffectPath", "fireEffectPathAlive", "fireEffectPathDead"):
        if isinstance(reference := _scalar(data.get(("resourcesPath", key))), str):
            anchor = data_root / "3d" / "_"
            if key == "collisionMesh" and reference.startswith("CollisionMeshes/"):
                anchor = data_root / "3d" / "Tanks" / "_"
            actual = resolve_reference(root, anchor, reference)
            resources[key] = {"reference": reference, "file": actual.relative_to(root).as_posix() if actual else None}
    extra = tuple(node.tag for node in xml if re.fullmatch(r"turrets[1-9][0-9]*", node.tag) and len(node))
    chassis_offsets = {node.tag: _axes(_numbers(node.findtext("hullPosition"), 3))
                       for node in xml.findall("chassis/*") if node.find("hullPosition") is not None}
    hull_offset = next((value for value in chassis_offsets.values() if value is not None), (0.0, 0.0, 0.0))
    hull = xml.find("hull")
    return Vehicle(yaml_path, xml_path, scene, _variants(xml, data, hull_offset), resources, _suspension(data),
                   _models(hull) if hull is not None else {}, chassis_offsets, extra)


@lru_cache(maxsize=2048)
def _profile_scene_reference(path, dvpl, size, mtime_ns):
    with prepared_copy(path, dvpl) as prepared:
        return _scalar(_read_yaml(prepared).get(("resourcesPath", "blitzModelPath")))


def _profiles_for_scene(root, data_root, candidates, required_scene, dvpl):
    for candidate in candidates:
        try:
            path = input_path(root, candidate)
            stat = path.stat()
            ref = _profile_scene_reference(path, dvpl, stat.st_size, stat.st_mtime_ns)
        except (OSError, RuntimeError, ValueError):
            continue
        if isinstance(ref, str) and resolve_reference(root, data_root / "3d" / "_", ref) == required_scene:
            yield path


def find_vehicle(root, source, dvpl, vehicle_id=""):
    root = root.resolve()
    source = input_path(root, source)
    data_root = root if root.name.casefold() == "data" else root / "Data"
    parameters = data_root / "3d" / "Tanks" / "Parameters"
    required_scene = None
    fmt = extension(unpacked_name(source.name))
    if fmt in {"yaml", "yml"}:
        candidates = [source]
    elif fmt in {"sc2", "scg"}:
        required_scene = source if fmt == "sc2" else companion(source, ".sc2")
        if required_scene is None:
            raise ValueError("У выбранной геометрии нет соседней сцены SC2")
        required_scene = required_scene.resolve()
        stem = Path(unpacked_name(source.name)).stem.casefold()
        def normalized(identifier):
            return re.sub(r"[\W_]+", "", _VEHICLE_PREFIX.sub("", identifier.casefold()))

        wanted = {normalized(stem), normalized(vehicle_id)} - {""}
        candidates = sorted(path for path in parameters.glob("*/*.yaml*") if
                            normalized(Path(unpacked_name(path.name)).stem) in wanted
                            and extension(unpacked_name(path.name)) == "yaml")
    else:
        raise ValueError("Выберите сцену SC2, геометрию SCG или файл Parameters/*.yaml")

    def collect(paths):
        found = {}
        for candidate in paths:
            key = candidate.with_name(unpacked_name(candidate.name)).as_posix().casefold()
            if key not in found and (vehicle := _read_vehicle(root, data_root, candidate, dvpl, required_scene)):
                found[key] = vehicle
        return found

    found = collect(candidates)
    if not found and required_scene and required_scene.parent.parent == parameters.parent:
        nation = NATIONS.get(required_scene.parent.name.casefold())
        profiles = sorted(
            (path for path in parameters.glob("*/*.yaml*") if nation and NATIONS.get(path.parent.name.casefold()) == nation
             and extension(unpacked_name(path.name)) == "yaml"),
            key=lambda path: (path.suffix.casefold() == ".dvpl", path.name.casefold()),
        )
        matches = list(_profiles_for_scene(root, data_root, profiles, required_scene, dvpl))
        main = [path for path in matches if not _TUTORIAL_BOT.search(Path(unpacked_name(path.name)).stem)]
        found = collect(main or matches)
    if len(found) != 1:
        raise ValueError(f"Для {source.name} найдено подходящих YAML: {len(found)}. Укажите файл Parameters напрямую")
    return next(iter(found.values()))
