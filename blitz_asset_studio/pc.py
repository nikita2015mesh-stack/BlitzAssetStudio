"""Read-only PC client inventory and selection staging."""
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
import gettext
import io
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory, SpooledTemporaryFile
from zipfile import ZipFile, BadZipFile
from xml.etree.ElementTree import ParseError
import struct

from .bigworld import section
from .pc_names import COUNTRIES, CLASSES, NATIVE, level_query, vehicle_name
from .unpack import input_path, output_path, publish

LOCAL = Path(__file__).resolve().parents[1] / ".local" / "tanki"
NATIONS = dict(american="usa", russian="ussr", german="germany", french="france",
               british="uk", chinese="china")
TYPES = dict(lightTank="ЛТ", mediumTank="СТ", heavyTank="ТТ", AT_SPG="ПТ-САУ", SPG="САУ")
PRIM = (".primitives_processed", ".primitives")
MODELS = PRIM + (".model", ".visual_processed", ".visual")
DATA_ERRORS = (ValueError, ParseError, struct.error, OSError, BadZipFile, RuntimeError, EOFError)


@dataclass(slots=True)
class File:
    path: str
    size: int
    package: str = ""

    @property
    def key(self):
        return f"{self.package}::{self.path}" if self.package else self.path


@dataclass(slots=True)
class Tank:
    path: str
    name: str
    kind: str
    nation: str
    level: str
    config: File | None
    icon: bytes = b""
    original: str = ""
    folder: str = ""
    token: str = ""
    localized: bool = False

    @property
    def code(self):
        return self.path.rsplit("/", 1)[-1]

    @property
    def key(self):
        return self.path


class Copies(ExitStack):
    """Only ZIP directory metadata is scanned in place. Decode from private copies."""
    def __init__(self, root):
        super().__init__()
        self.root = root
        self.archives = {}

    def __enter__(self):
        output_path(self.root, LOCAL / "stage-check")
        LOCAL.mkdir(parents=True, exist_ok=True)
        self.folder = Path(self.enter_context(TemporaryDirectory(dir=LOCAL)))
        return self

    @contextmanager
    def stream(self, item):
        if hasattr(item, "copied_data"):
            with io.BytesIO(item.copied_data(self.root)) as stream:
                yield stream
            return
        if not item.package:
            with input_path(self.root, Path(item.path)).open("rb") as source:
                yield source
            return
        if item.package not in self.archives:
            path = input_path(self.root, Path(item.package))
            source = self.enter_context(path.open("rb"))
            self.archives[item.package] = source, self.enter_context(ZipFile(source))
        source, archive = self.archives[item.package]
        info = archive.getinfo(item.path)
        if info.flag_bits & 0x41:
            raise ValueError("Зашифрованные записи не поддерживаются")
        if max(info.compress_size, info.file_size) >= 0xffffffff:
            raise ValueError("Записи ZIP64 размером от 4 ГБ не поддерживаются")
        # Preserve the local header and compressed bytes verbatim. Give the copy
        # a single central-directory entry so zipfile checks names, flags and CRC.
        source.seek(info.header_offset)
        header = source.read(30)
        if len(header) != 30 or header[:4] != b"PK\x03\x04":
            raise ValueError("Повреждён заголовок ZIP")
        namesize, extra = struct.unpack_from("<HH", header, 26)
        remaining = namesize + extra + info.compress_size
        if info.header_offset + 30 + remaining > archive.start_dir:
            raise ValueError("Запись за пределами данных ZIP")
        with SpooledTemporaryFile(max_size=4 << 20, dir=self.folder) as copy:
            copy.write(header)
            while remaining:
                block = source.read(min(remaining, 1 << 20))
                if not block:
                    raise ValueError("Неполная запись ZIP")
                copy.write(block)
                remaining -= len(block)
            filename = info.orig_filename.encode("utf8" if info.flag_bits & 0x800 else "cp437")
            start = copy.tell()
            copy.write(struct.pack("<4s6H3I5H2I", b"PK\x01\x02", 20, info.extract_version,
                                   info.flag_bits, info.compress_type, 0, 33, info.CRC,
                                   info.compress_size, info.file_size, len(filename), 0, 0, 0, 0, 0, 0))
            copy.write(filename)
            copy.write(struct.pack("<4s4H2IH", b"PK\x05\x06", 0, 0, 1, 1, copy.tell() - start, start, 0))
            with ZipFile(copy) as staged, staged.open(item.path) as stream:
                yield stream

    def read(self, item):
        with self.stream(item) as source:
            data = source.read(256 * 1024**2 + 1)
        if len(data) > 256 * 1024**2:
            raise ValueError(f"Слишком большой ресурс для импорта: {item.path}")
        return data


class _MissingMessage(gettext.NullTranslations):
    # A real client name can be identical to its gettext key (e.g. Wespe).
    def gettext(self, message):
        return ""


class Catalog:
    client_names = False
    game = "Мир танков"

    def __init__(self, root, progress=lambda message: None):
        self.root = Path(root).resolve(strict=True)
        if not (self.root / "res").is_dir():
            raise ValueError(f"Выберите папку «{self.game}», содержащую res")
        self.files, self.lookup, self.tanks, self.warnings = [], {}, [], []
        vehicles = {}
        for folder, dirs, names in self.root.walk(on_error=lambda e: self.warnings.append(str(e))):
            dirs[:] = sorted(d for d in dirs if not (folder / d).is_junction()
                             and not (folder / d).is_symlink() and d != ".local")
            for name in sorted(names):
                path = folder / name
                if path.is_symlink():
                    continue
                rel = path.relative_to(self.root).as_posix()
                try:
                    item = File(rel, path.stat().st_size)
                    self.files.append(item)
                    self.lookup[rel.removeprefix("res/").lower()] = item
                    if path.suffix.lower() != ".pkg":
                        continue
                    progress(f"Чтение каталога {name}…")
                    with ZipFile(path) as archive:
                        for info in archive.infolist():
                            if info.is_dir():
                                continue
                            item = File(info.filename, info.file_size, rel)
                            self.files.append(item)
                            self.lookup.setdefault(item.path.lower(), item)
                except DATA_ERRORS as exc:
                    self.warnings.append(f"{rel}: {exc}")
        lists = {}
        for key, item in self.lookup.items():
            if key.startswith("scripts/item_defs/vehicles/") and key.endswith("/list.xml") and key.count("/") == 4:
                lists[key.split("/")[3]] = item
            if key.startswith("vehicles/") and key.endswith(PRIM):
                parts = item.path.split("/")
                if len(parts) >= 5 and ("/normal/" in key or "/crash/" in key):
                    nation = NATIONS.get(parts[1].lower(), parts[1].lower())
                    vehicles.setdefault((nation, parts[2].lower()), "/".join(parts[:3]))
        progress("Названия и классы техники…")
        self.available = set(vehicles.values())
        self.countries = {}
        self.by_folder = {}
        with Copies(self.root) as copies:
            dictionaries = {}

            def translate(domain, key, locale="ru"):
                if (domain, locale) not in dictionaries:
                    dictionary = _MissingMessage()
                    mo = self.lookup.get(f"text/{locale.lower()}/lc_messages/{domain}.mo")
                    if self.client_names:
                        mo = self.lookup.get(f"text/lc_messages/{domain}.mo") or mo
                    if mo:
                        try:
                            dictionary = gettext.GNUTranslations(io.BytesIO(copies.read(mo)))
                            dictionary.add_fallback(_MissingMessage())
                        except DATA_ERRORS as exc:
                            self.warnings.append(f"{domain}: {exc}")
                    dictionaries[domain, locale] = dictionary
                return dictionaries[domain, locale].gettext(key)

            configs = {}
            for nation, listing in lists.items():
                try:
                    for node in section(copies.read(listing)):
                        if node.find("id") is not None or node.find("level") is not None:
                            configs[nation, node.tag.lower()] = node
                except DATA_ERRORS as exc:
                    self.warnings.append(f"{listing.path}: {exc}")
            for nation, code in sorted(vehicles.keys() | configs.keys()):
                label = translate("nations", nation)
                self.countries[nation] = label if label and label != nation else COUNTRIES.get(nation, nation)
                node = configs.get((nation, code))
                folder = vehicles.get((nation, code), "")
                config = self.lookup.get(f"scripts/item_defs/vehicles/{nation}/{code}.xml")
                tags, level, token = [], "", ""
                if node is not None:
                    tags = node.findtext("tags", "").replace("AT-SPG", "AT_SPG").split()
                    level = node.findtext("level", "")
                    token = node.findtext("userString", "").lstrip("#")
                domain, _, key = token.partition(":")
                original = ""
                if key:
                    locales = ("ru",) if self.client_names else (NATIVE.get(nation, "en"), "en", "ru")
                    for locale in dict.fromkeys(locales):
                        candidate = translate(domain, key, locale)
                        if candidate and candidate != "?empty?" and (self.client_names or candidate != key):
                            original = candidate
                            break
                identifier = node.tag if node is not None else folder.split("/")[-1]
                localized = bool(original and original != "?empty?" and original != identifier)
                if not localized:
                    original = identifier
                kind = next((v for k, v in TYPES.items() if k in tags), "Прочее")
                # A variant can use another nation's geometry. Its identity stays
                # tied to its own XML, never to the shared folder.
                if not folder and config:
                    try:
                        hull = section(copies.read(config)).findtext("hull/models/undamaged", "")
                        if hull.lower().startswith("vehicles/"):
                            folder = "/".join(hull.split("/")[:3])
                            if self.mesh(hull, copies):
                                self.available.add(folder)
                    except DATA_ERRORS as exc:
                        self.warnings.append(f"{config.path}: {exc}")
                path = vehicles.get((nation, code), f"vehicles/{nation}/{identifier}")
                name = original if self.client_names else vehicle_name(nation, identifier, original if localized else "")
                tank = Tank(path, name, kind, nation, level, config,
                            original=original, folder=folder, token=token, localized=localized)
                self.tanks.append(tank)
                if folder:
                    self.by_folder.setdefault(folder.lower(), []).append(tank)
            self.tanks.sort(key=lambda t: (self.countries[t.nation], t.name.casefold(), t.code))
            progress("Миниатюры техники…")
            for tank in self.tanks:
                icon = self.lookup.get(f"gui/maps/icons/vehicle/small/{tank.nation}-{tank.code.lower()}.png")
                if icon and icon.size < 512 * 1024:
                    try:
                        data = copies.read(icon)
                        if data.startswith(b"\x89PNG") and struct.unpack_from(">II", data, 16) in ((124, 31), (160, 35)):
                            tank.icon = data
                    except DATA_ERRORS as exc:
                        self.warnings.append(f"{icon.path}: {exc}")
            for variants in self.by_folder.values():
                variants.sort(key=lambda t: t.path != t.folder)
                for variant in variants[1:]:
                    if not variant.icon:
                        variant.icon = variants[0].icon
        self.models = [f for f in self.files if f.path.lower().endswith(MODELS)]

    def tank_text(self, tank):
        return " ".join((tank.path, tank.name, tank.original, tank.token, tank.nation,
                         self.countries[tank.nation], tank.kind, CLASSES.get(tank.kind, tank.kind), tank.level)).casefold()

    def search(self, query="", mode="Техника", kind="", nation=""):
        level, query = level_query(query) if mode in ("Техника", "Модели") else (None, query)
        terms = query.casefold().split()
        if nation:
            nation = next((key for key, label in self.countries.items()
                           if label.casefold() == nation.casefold()), nation.lower())
        if mode == "Техника":
            for tank in self.tanks:
                if level and tank.level != level:
                    continue
                if kind and kind not in (tank.kind, CLASSES.get(tank.kind, tank.kind)) or nation and tank.nation != nation:
                    continue
                text = self.tank_text(tank)
                if all(t in text for t in terms):
                    yield tank
            return
        if mode == "Модели":
            if not terms and not nation and not level:
                yield from self.models
                return
            aliases = {path: " ".join(self.tank_text(t) for t in tanks)
                       for path, tanks in self.by_folder.items()} if terms else {}
            for item in self.models:
                folder = model_folder(item.path)
                if level and not any(t.level == level for t in self.by_folder.get(folder, ())):
                    continue
                country = model_country(folder)
                if nation and nation != country:
                    continue
                if terms:
                    text = item.key.casefold() + " " + aliases.get(folder, "") + " " + model_label(item.path).casefold()
                    if not all(t in text for t in terms):
                        continue
                yield item
            return
        for item in self.files:
            if terms:
                text = item.key.casefold()
                if not all(t in text for t in terms):
                    continue
            yield item

    def mesh(self, path, copies=None):
        stem = path.lower().rsplit(".", 1)[0]
        mesh = next((self.lookup[stem + ext] for ext in PRIM if stem + ext in self.lookup), None)
        if not mesh and copies and path.lower().endswith(".model") and path.lower() in self.lookup:
            root = section(copies.read(self.lookup[path.lower()]))
            visual = root.findtext("nodefullVisual") or root.findtext("nodelessVisual")
            if visual:
                return self.mesh(visual + ".visual")
        return mesh

    def parts(self, row, copies):
        if isinstance(row, File):
            mesh = row if row.path.lower().endswith(PRIM) else self.mesh(row.path, copies)
            if not mesh:
                raise ValueError("Нет одноимённой геометрии primitives")
            return [(mesh, (0, 0, 0))]
        if not row.config:
            raise ValueError("Нет XML сборки. Откройте отдельные сетки в разделе «Модели».")
        xml = section(copies.read(row.config))
        chassis = xml.find("chassis/*")
        turret = xml.find("turrets0/*")
        if chassis is None or turret is None:
            raise ValueError("Неизвестная конфигурация машины")
        result = []
        offset = (0, 0, 0)
        for node, shift in [(chassis, None), (xml.find("hull"), chassis.findtext("hullPosition")),
                            (turret, xml.findtext("hull/turretPositions/turret")),
                            (turret.find("guns/*"), turret.findtext("gunPosition"))]:
            if shift:
                offset = tuple(a + float(b) for a, b in zip(offset, shift.split(), strict=True))
            path = node.findtext("models/undamaged", "") if node is not None else ""
            mesh = self.mesh(path, copies)
            if not mesh:
                raise ValueError(f"Нет сетки для {path or row.path}. Доступны отдельные модели.")
            result.append((mesh, offset))
        return result

    def extract(self, item, target):
        target = output_path(self.root, Path(target))
        target.parent.mkdir(parents=True, exist_ok=True)
        with Copies(self.root) as copies, TemporaryDirectory(dir=target.parent) as tmp:
            out = Path(tmp) / "copy"
            with copies.stream(item) as src, out.open("xb") as dst:
                shutil.copyfileobj(src, dst)
            publish(out, target)
        return target

    def export(self, row, blender, target, *, use_textures=True):
        if isinstance(row, File) and not row.path.lower().endswith(MODELS + (".geometry", ".dynmodel")):
            raise ValueError("Выберите модель или сетку")
        target = output_path(self.root, Path(target))
        if target.suffix.lower() != ".blend":
            raise ValueError("Нужен файл .blend")
        target.parent.mkdir(parents=True, exist_ok=True)
        with Copies(self.root) as copies, TemporaryDirectory(dir=target.parent) as tmp:
            scene = []
            folder = copies.folder
            maps = {}
            for i, (mesh, offset) in enumerate(self.parts(row, copies)):
                (folder / f"{i}.bin").write_bytes(copies.read(mesh))
                if mesh.path.lower().endswith(".dynmodel"):
                    colours = self.stage_model(mesh, folder, copies, use_textures)
                    scene.append((Path(mesh.path).name, offset, colours))
                    continue
                if mesh.path.lower().endswith(".geometry"):
                    scene.append((Path(mesh.path).name, offset, self.textures(mesh, folder, copies, maps) if use_textures else {}))
                    continue
                stem = mesh.path.lower().rsplit(".", 1)[0]
                visual = self.lookup.get(stem + ".visual_processed") or self.lookup.get(stem + ".visual")
                textures = {}
                if use_textures and visual:
                    for geom in section(copies.read(visual)).iter("geometry"):
                        key = geom.findtext("primitive", "indices")
                        for group in geom.findall("primitiveGroup"):
                            for prop in group.findall("material/property"):
                                tex = colour_texture(prop, self.lookup)
                                if tex:
                                    if tex.key not in maps:
                                        maps[tex.key] = f"map{len(maps)}.dds"
                                        (folder / maps[tex.key]).write_bytes(copies.read(tex))
                                    slot = (group.text or "").strip() or "0"
                                    textures.setdefault(key.strip() or "indices", {})[slot] = maps[tex.key]
                                    break
                part = Path(mesh.path).stem
                if isinstance(self, WorldOfTanks) and isinstance(row, Tank):
                    part = f"{row.name} · {part}"
                scene.append((part, offset, textures))
            (folder / "scene.json").write_text(json.dumps(scene), encoding="utf8")
            out = Path(tmp) / "scene.blend"
            worker = Path(__file__).with_name("blender_pc.py")
            run = subprocess.run([str(blender), "-b", "--factory-startup", "--python-exit-code", "1",
                                  "--python", str(worker), "--", str(folder), str(out)],
                                 capture_output=True, encoding="utf8", errors="replace")
            if run.returncode or not out.is_file():
                raise RuntimeError((run.stdout + run.stderr)[-1500:])
            publish(out, target)
        return target

class WorldOfTanks(Catalog):
    client_names = True
    game = "World of Tanks"


def colour_texture(prop, lookup):
    if (prop.text or "").strip().lower() not in {"diffusemap", "diffusetexture", "basecolormap", "albedomap"}:
        return None
    path = prop.findtext("Texture", "").strip().lower().replace("\\", "/").lstrip("/")
    path = path.removeprefix("res/")
    return lookup.get(path) or (lookup.get(path[:-4] + ".dds") if path.endswith((".tga", ".png")) else None)


def model_folder(path):
    if path.startswith("content/gameplay/") and "/ship/" in path:
        return path.rsplit("/", 1)[0].lower()
    parts = path.split("/", 3)
    return "/".join(parts[:3]).lower() if len(parts) == 4 and parts[0].lower() == "vehicles" else ""


def model_country(folder):
    if not folder:
        return "other"
    if folder.startswith("content/gameplay/"):
        return folder.split("/")[2]
    country = folder.split("/")[1]
    return NATIONS.get(country, country)


PARTS = {"hull": "Корпус", "chassis": "Ходовая", "turret": "Башня", "gun": "Орудие",
         "track": "Гусеница", "tracks": "Гусеницы", "wheel": "Колесо", "segment": "Трак",
         "lamp": "Фара", "hatch": "Люк", "antenna": "Антенна", "panel": "Панель"}
GROUPS = {"content": "Окружение", "particles": "Эффекты", "spaces": "Карты",
          "objects": "Объекты", "system": "Системные модели", "vehicles": "Техника"}


def model_label(path):
    stem = path.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    part, _, index = stem.partition("_")
    return (PARTS[part.lower()] + " " + index).strip() if part.lower() in PARTS else stem
