"""Lesta Korabli client. Index the latest local build, keeping all model variants."""
from pathlib import Path
import gettext
import re
import struct
from .pc import Catalog, File, Tank, Copies, LOCAL, DATA_ERRORS
from .ship_archive import records
from .pc_names import vehicle_name
from .unpack import input_path

COUNTRIES = dict(usa="США", uk="Великобритания", russia="СССР", germany="Германия",
                 japan="Япония", france="Франция", italy="Италия", spain="Испания",
                 panasia="Пан-Азия", panamerica="Пан-Америка", europe="Европа",
                 commonwealth="Содружество", netherlands="Нидерланды", events="События")
KINDS = dict(cruiser="Крейсер", battleship="Линкор", destroyer="Эсминец",
             aircarrier="Авианосец", submarine="Подводная лодка", auxiliary="Вспомогательный")
SECTIONS = ("Bow", "MidFront", "MidBack", "Stern")


def normalized(name):
    ru = "абвгдеёжзийклмнопрстуфхцчшщъыьэюя"
    latin = "a b v g d e e zh z i y k l m n o p r s t u f kh ts ch sh shch - y - e yu ya"
    return re.sub("[^a-z0-9]", "", name.lower().translate(str.maketrans(dict(zip(ru, latin.split())))))


class Ships(Catalog):
    def __init__(self, root, progress=lambda message: None):
        self.root = Path(root).resolve(strict=True)
        builds = [p for p in (self.root / "bin").iterdir()
                  if p.name.isdigit() and (p / "idx").is_dir() and not p.is_junction()]
        if not builds or not (self.root / "res_packages").is_dir():
            raise ValueError("Выберите корневую папку «Мир кораблей»")
        build = max(builds, key=lambda p: int(p.name))
        self.files, self.lookup, self.tanks, self.warnings = [], {}, [], []
        self.by_folder, self.countries, self.available = {}, {}, set()
        for directory, dirs, names in self.root.walk(on_error=lambda e: self.warnings.append(str(e))):
            dirs[:] = [d for d in dirs if not (directory/d).is_symlink() and not (directory/d).is_junction()]
            for name in names:
                path = directory / name
                if not path.is_symlink():
                    self.files.append(File(path.relative_to(self.root).as_posix(), path.stat().st_size))
        for idx in sorted((build / "idx").glob("*.idx")):
            progress("Мир кораблей · " + idx.name)
            try:
                for item in records(input_path(self.root, idx).read_bytes()):
                    self.lookup[item.path.lower()] = item
                    self.files.append(item)
            except DATA_ERRORS as exc:
                self.warnings.append(f"{idx.name}: {exc}")
        self.models = [f for f in self.files if f.path.lower().endswith(".geometry")]
        names = {}
        mo = build / "res/texts/ru/LC_MESSAGES/global.mo"
        if mo.is_file():
            import io
            strings = gettext.GNUTranslations(io.BytesIO(input_path(self.root, mo).read_bytes()))
            for key, name in strings._catalog.items():
                if isinstance(key, str) and re.fullmatch("IDS_P.S.[0-9]{3}", key) and name and not name.startswith("["):
                    names.setdefault((key[5:8], normalized(name)), (name, key[4:]))
        self.sections = {}
        for item in self.models:
            parts = item.path.split("/")
            if len(parts) != 7 or parts[:2] != ["content", "gameplay"] or parts[3] != "ship":
                continue
            folder = item.path.rsplit("/", 1)[0]
            self.sections.setdefault(folder, []).append(item)
        progress("Корабли и варианты оформления…")
        for folder, items in sorted(self.sections.items()):
            _, _, nation, _, kind, code = folder.split("/")
            self.countries[nation] = COUNTRIES.get(nation, nation)
            words = code.split("_")[1:]
            label, token = " ".join(words) or code, ""
            for end in range(len(words), 0, -1):
                match = names.get((code[:3], normalized("".join(words[:end]))))
                if match:
                    name, token = match
                    label = " ".join([vehicle_name(nation, "_".join(words[:end]), name), *words[end:]])
                    break
            level = re.search("level([0-9]+)", items[0].package)
            ship = Tank(folder, label, KINDS.get(kind, kind), nation, level[1] if level else "",
                        items[0], original=code, folder=folder, token=token, localized=bool(token))
            self.tanks.append(ship)
            self.by_folder[folder.lower()] = [ship]
            self.available.add(folder)
        self.tanks.sort(key=lambda t: (self.countries[t.nation], t.name.casefold()))
        icons = {}
        for ship in self.tanks:
            icon = self.lookup.get(f"gui/ship_previews/{ship.token.lower()}.png")
            if icon and icon.size < 1024 * 1024:
                try:
                    if icon.path not in icons:
                        icons[icon.path] = icon.copied_data(self.root)
                    ship.icon = icons[icon.path]
                except DATA_ERRORS as exc:
                    self.warnings.append(str(exc))

    def parts(self, row, copies):
        if isinstance(row, File):
            return [(row, (0, 0, 0))]
        items = self.sections[row.folder]
        pieces = [i for i in items if i.path.endswith(tuple("_" + k + ".geometry" for k in SECTIONS))]
        return [(i, (0, 0, 0)) for i in (pieces or items)]

    def textures(self, item, folder, copies, maps):
        base = Path(item.path).parent
        prefix = (base.parent / "textures" / base.name).as_posix().lower()
        result = {}
        stem = Path(item.path).stem.lower()
        sibling = (base.parent / "textures" / stem).as_posix().lower()
        for slot, path in (("Hull", sibling + "_a.dds"), ("Hull", prefix + "_hull_a.dds"),
                           ("Hull", prefix + "_a.dds"), ("Deck", prefix + "_deckhouse_a.dds"),
                           ("Deck", prefix + "_deck_a.dds")):
            tex = self.lookup.get(path)
            if tex and slot not in result:
                if tex.key not in maps:
                    maps[tex.key] = f"map{len(maps)}.dds"
                    (folder / maps[tex.key]).write_bytes(copies.read(tex))
                result[slot] = {"0": maps[tex.key]}
                ao = self.lookup.get(path.removesuffix("_a.dds") + "_ao.dds")
                if ao:
                    try:
                        if ao.key not in maps:
                            filename = f"ao{len(maps)}.dds"
                            (folder / filename).write_bytes(copies.read(ao))
                            maps[ao.key] = filename
                        result[slot]["ao"] = maps[ao.key]
                    except DATA_ERRORS as exc:
                        self.warnings.append(str(exc))
        return result

