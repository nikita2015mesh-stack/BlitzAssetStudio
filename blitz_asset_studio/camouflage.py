"""Vehicle-specific skins and shared tileable camouflage textures."""

from collections import defaultdict
from dataclasses import dataclass
import json
from pathlib import Path, PurePosixPath
import re
import xml.etree.ElementTree as ET

from .catalog import scan
from .formats import unpacked_name
from .scene_model import companion, resolve_reference
from .tank_catalog import _main_folder, _short_id, build_tank_index
from .unpack import input_path, prepared_copy
from .vehicle import _read_yaml, _scalar


@dataclass(frozen=True)
class Camouflage:
    identifier: str
    name: str
    vehicle: str
    preset: str
    icon: str
    parts: tuple[tuple[str, str], ...]
    group: str = "legendary"
    pattern: str = ""
    opacity: float = 0.8
    scale: tuple[float, float] = (0.5, 0.5)


def _read_localization(root, asset, dvpl, wanted):
    decoder = json.JSONDecoder()
    labels = {}
    with prepared_copy(input_path(root, Path(asset.path)), dvpl) as path:
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            if line.startswith('"'):
                key, _, tail = line[1:].partition('":')
                if key in wanted:
                    try:
                        labels[key] = decoder.raw_decode(tail.lstrip())[0]
                    except ValueError:
                        continue
    return labels


def _icon_path(catalog, *references):
    for ref in filter(None, references):
        logical = ref.removeprefix("~res:/").removesuffix(".txt")
        for prefix in ("Data/", ""):
            for suffix in ("@2x.packed.webp", ".packed.webp"):
                if asset := catalog.by_path(prefix + logical + suffix):
                    return asset.path
    return ""


def _part_paths(path):
    parts = {}
    name = None
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        if line.startswith("- "):
            name = None
        if line.startswith("- Name: "):
            name = _scalar(line.removeprefix("- Name: ").strip())
        if name and line.startswith("  Path: "):
            parts[name] = _scalar(line.removeprefix("  Path: ").strip())
    return parts


GROUPS = {"legendary": "Легендарные", "special": "Эпические", "improved": "Редкие", "standard": "Обычные"}


def pattern_asset(catalog, definition):
    for field in ("colorMap", "texture"):
        name = definition.get((field,))
        if not isinstance(name, str) or ".." in name:
            continue
        base = "3d/Tanks/Camouflages/" + name
        for prefix in ("Data/", ""):
            for ext in (".dx11.dds", ".dds", ".dx11.pvr", ".pvr"):
                asset = catalog.by_path(prefix + base + ext)
                if asset:
                    return asset
    return None


def read_camouflages(catalog, dvpl):
    def resource(relative):
        asset = catalog.by_path("Data/" + relative) or catalog.by_path(relative)
        return input_path(catalog.root, Path(asset.path)) if asset else None

    xml = resource("XML/item_defs/vehicles/common/camouflages.xml")
    yaml = resource("camouflages.yaml")
    slots = resource("3d/Customization.yaml")
    if xml is None or yaml is None:
        return ()
    with prepared_copy(xml, dvpl) as path:
        try:
            entries = [entry for entry in ET.parse(path).getroot().findall("camouflages/*")
                       if entry.findtext("group") in GROUPS]
        except ET.ParseError as exc:
            raise ValueError(f"Ошибка чтения {xml.name}: {exc}") from exc
    definitions = defaultdict(dict)
    with prepared_copy(yaml, dvpl) as path:
        for (key, *fields), value in _read_yaml(path).items():
            definitions[key.casefold()][tuple(fields)] = _scalar(value)
        scales = {}
        current = None
        for match in re.finditer(r"^(\S+):\s*$|^    scale:\s*\n    - ([\d.]+)\s*\n    - ([\d.]+)", path.read_text(encoding="utf-8-sig"), re.M):
            if match[1]:
                current = match[1].casefold()
            elif current and match[2]:
                scales[current] = (float(match[2]), float(match[3]))
    part_paths = {}
    if slots:
        with prepared_copy(slots, dvpl) as path:
            part_paths = _part_paths(path)

    language = catalog.by_path("Data/Strings/ru.yaml") or catalog.by_path("Strings/ru.yaml")
    labels = {}
    if language:
        wanted = {e.findtext("userString") for e in entries}
        wanted.update(value for entry in definitions.values() for key, value in entry.items()
                      if key == ("userString",))
        labels = _read_localization(catalog.root, language, dvpl, wanted)

    skins = []
    for entry in entries:
        definition = definitions.get(entry.tag.casefold(), {})
        group = entry.findtext("group")
        if group != "legendary":
            asset = pattern_asset(catalog, definition)
            if asset:
                name = labels.get(entry.findtext("userString")) or entry.tag
                opacity = definition.get(("alpha",), 0.8)
                opacity = max(0, min(1, opacity)) if isinstance(opacity, (float, int)) else 0.8
                path = "~res:/" + asset.logical_path.removeprefix("Data/")
                skins.append(Camouflage(entry.tag, name, "*", "Default", asset.path, (), group, path,
                                        opacity, scales.get(entry.tag.casefold(), (0.5, 0.5))))
            continue
        preset = definition.get(("preset",), "")
        if definition.get(("type",)) == 2 or not preset:
            continue
        parts = tuple(
            (key[1], part_paths.get(item, ""))
            for key, item in definition.items()
            if len(key) == 3 and key[0] == "customEntities" and key[2] == "item"
        )
        name = (labels.get(entry.findtext("userString")) or labels.get(definition.get(("userString",)))
                or entry.tag)
        icon = _icon_path(catalog, definition.get(("iconBig",)), entry.findtext("icon"))
        for target in entry.findall("vehicleFilter/include/vehicle/name"):
            if target.text:
                skins.append(Camouflage(entry.tag, name, target.text, preset, icon, parts))
    return tuple(skins)


def index_camouflages(catalog, tanks, skins):
    exact = defaultdict(set)
    aliases = defaultdict(set)
    for tank in tanks.models:
        nation = _main_folder(PurePosixPath(tank.scene.path.casefold()).parts, catalog.root)
        for identifier in (tank.game_id, tank.identifier.casefold()):
            exact[f"{nation}:{identifier}"].add(tank.scene.logical_path.casefold())
            for alias in (re.sub(r"[^a-z0-9]", "", identifier), _short_id(identifier)):
                aliases[nation, alias].add(tank.scene.logical_path.casefold())
    result = defaultdict(list)
    for skin in skins:
        if skin.pattern:
            result["*"].append(skin)
            continue
        nation, _, identifier = skin.vehicle.casefold().partition(":")
        scenes = exact.get(skin.vehicle.casefold()) or aliases.get((nation, _short_id(identifier)), ())
        if len(scenes) == 1:
            result[next(iter(scenes))].append(skin)
    return {scene: tuple(sorted(choices, key=lambda skin: (skin.name.casefold(), skin.identifier)))
            for scene, choices in result.items()}


def choices_for_asset(index, asset):
    if asset and asset.format in {"sc2", "scg"}:
        scene = PurePosixPath(asset.logical_path).with_suffix(".sc2").as_posix().casefold()
        return index.get(scene, ()) + index.get("*", ())
    return ()


def list_camouflages(root, source, dvpl):
    source = input_path(root, source)
    catalog = scan(root)
    asset = catalog.by_path(unpacked_name(source.relative_to(catalog.root).as_posix()))
    skins = read_camouflages(catalog, dvpl)
    if not skins:
        return ()
    tanks, _ = build_tank_index(catalog, dvpl)
    if not asset or not tanks.for_asset(asset):
        return ()
    return choices_for_asset(index_camouflages(catalog, tanks, skins), asset)


def select_camouflage(root, source, dvpl, identifier):
    if isinstance(identifier, Camouflage) and identifier.pattern:
        # The launcher has already indexed this client. The worker resolves
        # the reference inside the selected client before loading the image.
        return identifier
    for skin in list_camouflages(root, source, dvpl):
        if skin.identifier.casefold() == identifier.casefold():
            return skin
    raise ValueError(f"Камуфляж «{identifier}» отсутствует у выбранной модели")


def camouflage_parts(root, source, scene, parts):
    """Resolve parts only at attachment points declared by the base SC2."""
    references = dict(parts)
    resolved = []
    matched = set()
    for index, entity in enumerate(scene.entities):
        for name, transform in entity.slots:
            if name in references:
                matched.add(name)
                ref = references[name]
                path = resolve_reference(root, source, ref) if ref else None
                if path and companion(path, ".scg"):
                    resolved.append((index, name, transform, path))
    loaded = {name for _, name, _, _ in resolved}
    warnings = [f"Нет SC2/SCG для детали камуфляжа: {name}" for name in sorted(matched - loaded)]
    warnings.extend(f"Нет точки крепления камуфляжа в SC2: {name}" for name in sorted(references.keys() - matched))
    return resolved, warnings
