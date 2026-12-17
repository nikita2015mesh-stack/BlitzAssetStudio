"""Model-level catalog for the desktop tank tab."""

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import json
from pathlib import Path, PurePosixPath
import re

from .catalog import Asset
from .pc_names import NATIVE, level_query, vehicle_name
from .unpack import input_path, prepared_copy


_FOLDERS = {
    "china": "china", "european": "european", "france": "france",
    "gb": "uk", "uk": "uk", "german": "germany", "germany": "germany",
    "japan": "japan", "usa": "usa", "ussr": "ussr", "other": "other",
}
_LABEL = re.compile(r'^"\#([a-z]+)_vehicles:([\w-]+)"\s*:\s*(".*)')
_ICON = re.compile(r"([a-z]+)-([\w-]+?)(@2x)?\.packed\.webp", re.I)
_PREFIX = re.compile(r"^[A-Za-z]+\d+_")
_PROFILE = re.compile(r'^ +(?P<key>blitzModelPath|bigIconPath|smallIconPath):\s+(?P<value>".*")\s*$')
_STYLED = re.compile(r"^skin\d*_")
_NUMBERED_STYLE = re.compile(r"^skin_\d+_(.+)$")
_PORTRAIT_VARIANT = re.compile(r"_skin\d*_")


def _short_id(identifier):
    return re.sub(r"[\W_]+", "", _PREFIX.sub("", identifier).casefold())


def _words(value):
    return re.sub(r"[\W_]+", " ", value.casefold()).split()


def _read_names(path):
    decoder = json.JSONDecoder()
    names = {}
    with path.open(encoding="utf-8-sig") as stream:
        for line in stream:
            if not (match := _LABEL.match(line)):
                continue
            nation, identifier, label = match.groups()
            try:
                name = decoder.raw_decode(label)[0].strip()
            except ValueError:
                continue
            if name:
                names[nation, identifier.casefold()] = name
    return names


@dataclass(frozen=True)
class Tank:
    name: str
    identifier: str
    scene: Asset
    geometry: Asset
    icon: Asset | None
    game_id: str = ""
    portrait: Asset | None = None
    level: str = ""
    kind: str = ""

    @property
    def size(self):
        return self.scene.size + self.geometry.size

    @property
    def nation(self):
        return self.scene.nation

    @property
    def picture(self):
        return self.portrait or self.icon


class TankIndex:
    def __init__(self, models, related=None):
        self.models = models
        self._by_path = dict(related or {})
        self._by_path.update({
            asset.logical_path.casefold(): tank
            for tank in models for asset in (tank.scene, tank.geometry)
        })

    def for_asset(self, asset):
        return self._by_path.get(asset.logical_path.casefold())

    def search(self, query="", nation=""):
        level, query = level_query(query)
        terms = _words(query)
        for tank in self.models:
            if level and tank.level != level:
                continue
            if nation and tank.nation != nation:
                continue
            label = " ".join(_words(f"{tank.name} {tank.scene.path} {tank.nation}"))
            if all(word in label for word in terms):
                yield tank


def _main_folder(parts, root):
    if len(parts) == 5 and parts[:3] == ("data", "3d", "tanks"):
        return _FOLDERS.get(parts[3])
    if len(parts) == 4 and parts[:2] == ("3d", "tanks"):
        return _FOLDERS.get(parts[2])
    if len(parts) == 2 and root.name.casefold() == "tanks":
        return _FOLDERS.get(parts[0])
    return None


def _profile_links(root, asset, dvpl):
    return asset, _resource_paths(root / asset.path, dvpl)


def _resource_paths(source, dvpl):
    try:
        links = {}
        with prepared_copy(source, dvpl) as path, path.open(encoding="utf-8-sig") as stream:
            in_resources = False
            for line in stream:
                if line.rstrip() == "resourcesPath:":
                    in_resources = True
                    continue
                if not in_resources:
                    continue
                if line.strip() and not line.startswith((" ", "\t")):
                    break
                if match := _PROFILE.fullmatch(line.rstrip()):
                    links[match["key"]] = json.loads(match["value"])
        return links
    except (OSError, RuntimeError, ValueError):
        return {}


def _one(values):
    values = set(values)
    return next(iter(values)) if len(values) == 1 else None


def _related_assets(assets, tanks, root):
    by_nation = defaultdict(set)
    by_name = defaultdict(set)
    by_icon = defaultdict(set)
    aliases = defaultdict(set)
    for tank in tanks:
        nation = _main_folder(tuple(tank.scene.path.casefold().split("/")), root)
        for icon in (tank.icon, tank.portrait):
            if icon:
                path = icon.logical_path.casefold().removesuffix(".packed.webp").removesuffix("@2x")
                by_icon[path].add(tank)
        for value in (tank.identifier, tank.game_id):
            if value:
                by_nation[nation, value.casefold()].add(tank)
                by_name[value.casefold()].add(tank)
                alias = _short_id(value)
                if len(alias) >= 3:
                    aliases[nation, alias].add(tank)
                    aliases[None, alias].add(tank)

    def named_tank(name, nation):
        names = []
        numbered = _NUMBERED_STYLE.fullmatch(name)
        styled = _STYLED.sub("", name)
        legacy_chinese = nation is None and styled != name and styled.startswith("ch_")
        name = styled
        while name:
            names.append(name)
            candidates = by_nation.get((nation, name), ()) if nation else by_name.get(name, ())
            if candidates:
                return _one(candidates)
            name = name.rpartition("_")[0]
        for name in names:
            if candidates := aliases.get((nation, _short_id(name))):
                return _one(candidates)
        if numbered:
            return named_tank(numbered.group(1), nation)
        if legacy_chinese:
            return named_tank(styled.removeprefix("ch_"), "china")
        return None

    related = {}
    for asset in assets:
        logical = asset.logical_path
        parts = logical.casefold().split("/")
        if (len(parts) >= 5 and parts[:3] == ["data", "3d", "tanks"]
                or len(parts) >= 4 and parts[:2] == ["3d", "tanks"]):
            folder = parts[parts.index("tanks") + 1]
        elif len(parts) >= 7 and parts[:5] == ["data", "3d", "vfx", "tanks", "customization"]:
            folder = "customization"
        elif root.name.casefold() == "tanks" and len(parts) >= 2:
            folder = parts[0]
        else:
            if asset.format == "webp":
                path = logical.casefold().removesuffix(".packed.webp").removesuffix("@2x")
                tank = _one(by_icon.get(path, ()))
                if not tank and any(part in {"bigtankicons", "camouflageshop", "smalltankicons"} for part in parts):
                    if match := _ICON.fullmatch(parts[-1]):
                        nation, identifier, _ = match.groups()
                        tank = named_tank(identifier, nation)
                if tank:
                    related[logical.casefold()] = tank
            continue
        nation = _FOLDERS.get(folder)
        name = parts[-1].split(".")[0]
        if folder == "collisionmeshes":
            prefix, _, name = name.partition("-")
            tank = _one(by_nation.get((prefix, name), ()))
        elif nation or folder in {"animations", "customization"}:
            tank = named_tank(name, nation)
            if not tank:
                for parent in reversed(parts[parts.index(folder) + 1:-1]):
                    if tank := named_tank(parent, nation):
                        break
        else:
            tank = None
        if tank:
            related[logical.casefold()] = tank
    return related


def read_levels(catalog, dvpl, kinds=None):
    from .pc import TYPES
    classes = {**TYPES, "AT-SPG": TYPES["AT_SPG"]}
    from xml.etree import ElementTree as ET
    levels = {}
    for asset in catalog.assets:
        path = asset.logical_path.casefold().split("/")
        if path[-1] != "list.xml" or path[-5:-2] != ["xml", "item_defs", "vehicles"]:
            continue
        if asset.packed and not dvpl:
            continue
        try:
            with prepared_copy(catalog.root / asset.path, dvpl) as source:
                for node in ET.parse(source).getroot():
                    if kinds is not None:
                        tags = node.findtext("tags", "").split()
                        kinds[path[-2], node.tag.lower()] = next((classes[tag] for tag in tags if tag in classes), "")
                    level = node.findtext("level", "").strip()
                    if level.isdecimal() and 1 <= int(level) <= 11:
                        levels[path[-2], node.tag.lower()] = str(int(level))
        except (OSError, ValueError, RuntimeError, ET.ParseError):
            continue
    return levels


def build_tank_index(catalog, dvpl: Path | None):
    names = {}
    warning = ""
    # Load fallback labels first. A native dictionary only overrides its own nation.
    for locale in dict.fromkeys(("ru", "en", *NATIVE.values())):
        language = catalog.by_path(f"Data/Strings/{locale}.yaml") or catalog.by_path(f"Strings/{locale}.yaml")
        if not language:
            continue
        try:
            with prepared_copy(input_path(catalog.root, Path(language.path)), dvpl) as path:
                for key, name in _read_names(path).items():
                    native = NATIVE.get(key[0])
                    if locale == "ru" or locale == native or (locale == "en" and (native != "ru" or key not in names)):
                        names[key] = name
        except (OSError, RuntimeError, ValueError) as exc:
            warning = f"Не удалось прочитать игровые названия танков: {exc}"
    aliases = defaultdict(list)
    for nation, key in names:
        if key.endswith("_short"):
            aliases[nation, _short_id(key.removesuffix("_short"))].append(key.removesuffix("_short"))

    icons = {}
    icon_paths = {}
    models = []
    profiles = []
    for asset in catalog.assets:
        parts = tuple(part.casefold() for part in PurePosixPath(asset.path).parts)
        big = parts[-4:-1] == ("gfx", "ui", "bigtankicons")
        small = parts[-4:-1] == ("ui", "battlescreenhud", "smalltankicons")
        if big or small:
            if match := _ICON.fullmatch(PurePosixPath(asset.logical_path).name):
                nation, identifier, double = match.groups()
                key = nation.casefold(), identifier.casefold()
                rank = (big, bool(double), not asset.packed)
                previous = icons.get(key)
                if previous is None or rank > previous[0]:
                    icons[key] = rank, asset
                stem = asset.logical_path.casefold().removesuffix(".packed.webp").removesuffix("@2x")
                if (previous := icon_paths.get(stem)) is None or rank > previous[0]:
                    icon_paths[stem] = rank, asset
        if asset.format == "sc2" and (nation := _main_folder(parts, catalog.root)):
            if catalog.by_path(asset.logical_path) == asset and (geometry := catalog.companion(asset)):
                models.append((asset, geometry, nation))
        if asset.format == "yaml" and parts[-3:-2] == ("parameters",) and catalog.by_path(asset.logical_path) == asset:
            profiles.append(asset)
    icon_aliases = defaultdict(list)
    portraits = defaultdict(list)
    for nation, identifier in icons:
        icon_aliases[nation, _short_id(identifier)].append(identifier)
        if (variant := _PORTRAIT_VARIANT.search(identifier)) and icons[nation, identifier][0][0]:
            base = identifier[:variant.start()]
            portraits[nation, base].append((identifier[variant.end():] != base, identifier))

    def label(nation, identifier):
        return names.get((nation, identifier + "_short")) or names.get((nation, identifier))

    pending = []
    claimed = set()
    for scene, geometry, nation in models:
        identifier = PurePosixPath(scene.logical_path).stem
        lower = identifier.casefold()
        name_id = lower if label(nation, lower) else _one(aliases[nation, _short_id(identifier)])
        icon_id = lower if (nation, lower) in icons else _one(icon_aliases[nation, _short_id(identifier)])
        name = label(nation, name_id) if name_id else None
        icon = icons[nation, icon_id][1] if icon_id else None
        if name and icon and name_id == icon_id:
            claimed.add((nation, name_id))
        pending.append((scene, geometry, nation, identifier, name, icon, name_id or icon_id or lower))

    # Older models sometimes use a different file name from the vehicle ID.
    # Look up the remaining models by explicit YAML links rather than guessing.
    missing = {row[0].logical_path.casefold() for row in pending if not row[4] or not row[5]}
    nations = {row[2] for row in pending if row[0].logical_path.casefold() in missing}
    profile_matches = defaultdict(list)
    if missing:
        candidates = [
            asset for asset in profiles if (p := PurePosixPath(asset.logical_path)).parent.name.casefold() in nations
            and (p.parent.name.casefold(), p.stem.casefold()) not in claimed and (dvpl or not asset.packed)
        ]
        with ThreadPoolExecutor(max_workers=4) as executor:
            for yaml, links in executor.map(lambda asset: _profile_links(catalog.root, asset, dvpl), candidates):
                scene_ref = links.get("blitzModelPath", "").replace("\\", "/").casefold()
                if scene_ref.startswith("~res:/"):
                    scene_ref = scene_ref.removeprefix("~res:/")
                else:
                    scene_ref = "3d/" + scene_ref
                key = next((path for path in (scene_ref, "data/" + scene_ref) if path in missing), None)
                if key:
                    profile_matches[key].append((yaml, links))

    kinds = {}
    levels = read_levels(catalog, dvpl, kinds)
    tanks = []
    for scene, geometry, nation, identifier, name, icon, game_id in pending:
        matches = profile_matches.get(scene.logical_path.casefold(), ())
        if len(matches) == 1:
            yaml, links = matches[0]
            game_id = PurePosixPath(yaml.logical_path).stem.casefold()
            name = label(nation, game_id) or name
            for field in ("bigIconPath", "smallIconPath"):
                ref = links.get(field, "").removeprefix("~res:/").replace("\\", "/").casefold()
                exact = icon_paths.get(ref) or icon_paths.get("data/" + ref)
                if exact:
                    icon = exact[1]
                    break
        variants = portraits.get((nation, game_id)) or portraits.get((nation, identifier.casefold()))
        portrait = icons[nation, min(variants)[1]][1] if variants else None
        tanks.append(Tank(vehicle_name(nation, identifier, name), identifier, scene, geometry, icon, game_id, portrait,
                          levels.get((nation, game_id), levels.get((nation, identifier.lower()), "")),
                          kinds.get((nation, game_id), kinds.get((nation, identifier.lower()), ""))))
    return TankIndex(tanks, _related_assets(catalog.assets, tanks, catalog.root)), warning


def scene_ids(root, models=(), dvpl=None):
    """Match complete SC2/SCG pairs by stem, regardless of nation or DVPL wrapping."""
    if not root:
        return None
    base = Path(root) / "Data/3d/Tanks"
    if not base.is_dir():
        return None
    scenes, meshes = set(), set()
    for folder in base.iterdir():
        if folder.name.lower() not in _FOLDERS or not folder.is_dir() or folder.is_symlink() or folder.is_junction():
            continue
        for file in folder.iterdir():
            name = file.name.casefold().removesuffix(".dvpl")
            if name.endswith((".sc2", ".scg")) and file.is_file() and not file.is_symlink():
                (scenes if name.endswith(".sc2") else meshes).add((folder.name.lower(), name[:-4]))
    pairs = scenes & meshes
    ids = {stem for _, stem in pairs}
    # A renamed scene can retain its original vehicle ID in Parameters.
    missing = {t.game_id.casefold() for t in models if t.identifier.casefold() not in ids}
    params = base / "Parameters"
    if missing and params.is_dir() and not params.is_symlink() and not params.is_junction():
        for folder in params.iterdir():
            if folder.name.casefold() not in _FOLDERS or not folder.is_dir() or folder.is_symlink() or folder.is_junction():
                continue
            for file in folder.iterdir():
                name = file.name.casefold().removesuffix(".dvpl")
                if not name.endswith(".yaml") or name[:-5] not in missing or file.is_symlink() or not file.is_file():
                    continue
                path = _resource_paths(file, dvpl).get("blitzModelPath", "")
                ref = PurePosixPath(path.replace("\\", "/").casefold())
                if (ref.parent.name, ref.stem) in pairs:
                    ids.add(name[:-5])
    return ids or None
