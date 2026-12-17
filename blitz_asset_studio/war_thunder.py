"""Steam War Thunder. Read the resource table without unpacking whole GRP archives."""
from dataclasses import dataclass
from pathlib import Path
import struct
import re
from .pc import Catalog, File, Tank
from .unpack import input_path
from .wt_names import tank_name

DYNAMIC = 0xB4B7D9C4
KINDS = {"tanks": "Танки", "aircrafts": "Самолёты", "ships": "Корабли"}
NATIONS = dict(ussr="СССР", usa="США", uk="Великобритания", germ="Германия", ger="Германия",
               fr="Франция", it="Италия", jp="Япония", jap="Япония", se="Швеция", cn="Китай",
               il="Израиль", isr="Израиль", fn="Финляндия", cz="Чехословакия")
ALIASES = {"ger":"germ", "jap":"jp", "isr":"il"}


def compact(text):
    text = text.casefold()
    for src, dst in (("миг","mig"), ("як","yak"), ("су","su"), ("ил","il"),
                     ("кв","kv"), ("ис","is"), ("т","t")):
        text = text.replace(src, dst)
    return re.sub(r"[-_ .]+", "", text)


@dataclass(slots=True)
class Resource(File):
    offset: int = 0
    kind: str = ""
    nation: str = ""
    resource_id: int = 0

    def copied_data(self, root):
        if self.size > 256 << 20:
            raise ValueError("Размер записи превышает 256 МиБ")
        with input_path(root, Path(self.package)).open("rb") as stream:
            stream.seek(self.offset)
            data = stream.read(self.size)
        if len(data) != self.size:
            raise ValueError("Пакет изменён. Повторите сканирование")
        return data


def resources(stream, package, size):
    header = stream.read(64)
    if header[:4] != b"GRP2":
        raise ValueError("Неизвестный формат GRP")
    length, total, table, count, entries, number = struct.unpack_from("<4I8x2I", header, 8)
    if (length > 32 << 20 or total + 16 > size or table + count*4 > length+16
            or entries + number*12 > length+16):
        raise ValueError("Повреждён заголовок GRP")
    data = header + stream.read(max(0, length + 16 - len(header)))
    records = [struct.unpack_from("<IIH", data, entries+i*12) for i in range(number)]
    ends = sorted({offset for _,offset,_ in records} | {total+16})
    next_offset = dict(zip(ends, ends[1:]))
    for cls, offset, idx in records:
        if idx >= count or offset not in next_offset or offset < 64:
            continue
        name_pos = struct.unpack_from("<I", data, table + idx*4)[0]
        name = data[name_pos:data.index(0, name_pos)].decode("utf8", "replace")
        suffix = ".dynmodel" if cls == DYNAMIC else f".{cls:08x}.bin"
        yield Resource(name+suffix, next_offset[offset]-offset, package, offset, resource_id=cls)


class WarThunder(Catalog):
    def __init__(self, root, progress=lambda message: None):
        self.root = Path(root).resolve(strict=True)
        if not (self.root / "content/base/res").is_dir():
            raise ValueError("Выберите папку War Thunder с content/base/res")
        self.files, self.models, self.tanks, self.warnings = [], [], [], []
        self.countries, self.available = {}, set()
        self.skeletons = {}
        for directory, dirs, names in self.root.walk(on_error=lambda e: self.warnings.append(str(e))):
            dirs[:] = sorted(d for d in dirs if not (directory/d).is_symlink() and not (directory/d).is_junction())
            for name in sorted(names):
                path = directory / name
                if path.is_symlink():
                    continue
                rel = path.relative_to(self.root).as_posix()
                try:
                    size = path.stat().st_size
                    self.files.append(File(rel, size))
                    if path.suffix.lower() != ".grp":
                        continue
                    if not rel.startswith(("content/", "content.hq/")):
                        continue
                    kind = KINDS.get(directory.name, "")
                    nation = path.stem.lower().split("_")[0]
                    nation = ALIASES.get(nation, nation)
                    if nation not in NATIONS:
                        nation = "unknown"
                    if len(self.files) % 25 == 0:
                        progress(f"War Thunder · {directory.name} · {name}")
                    with path.open("rb") as source:
                        entries = list(resources(source, rel, size))
                        chars = {e.path.rsplit(".", 2)[0] for e in entries if e.resource_id == 0xa6f87a9b}
                        for item in entries:
                            self.files.append(item)
                            if item.resource_id == 0x56f81b6d:
                                self.skeletons[rel, item.path.rsplit(".", 2)[0].lower()] = item
                            if item.resource_id != DYNAMIC:
                                continue
                            item.nation = nation if kind else "other"
                            item.kind = kind or "Прочие модели"
                            self.models.append(item)
                            if not kind or name in ("tanks.grp", "aircraft_xray.grp") or "weaponry" in name:
                                continue
                            self.countries[nation] = NATIONS.get(nation, "Без кода нации")
                            code = item.path.removesuffix(".dynmodel")
                            if (code.lower().endswith(("_dmg", "_dm", "_destroyed", "_xray", "_cockpit", "_undercarriage"))
                                    or code.startswith("ships_debris_")
                                    or (name in ("air.grp", "pships.grp") and code+"_char" not in chars)):
                                continue
                            self.available.add(rel)
                            title = tank_name(code, nation) if kind == "Танки" else code.replace("_", " ")
                            self.tanks.append(Tank(rel+"/"+code, title, kind,
                                                   nation, "", item, original=code, folder=rel))
                except (OSError, ValueError, struct.error) as exc:
                    self.warnings.append(f"{rel}: {exc}")
        from .wt_cards import attach
        attach(self)
        self.tanks.sort(key=lambda t: (t.kind, self.countries[t.nation], t.name.casefold()))

    def search(self, query="", mode="Техника", kind="", nation=""):
        if mode == "Техника":
            terms = query.casefold().split()
            for vehicle in super().search("", mode, kind, nation):
                text = self.tank_text(vehicle)
                if all(word in text or compact(word) in compact(text) for word in terms):
                    yield vehicle
            return
        if mode != "Модели":
            yield from super().search(query, mode, kind, nation)
            return
        terms = query.casefold().split()
        for item in self.models:
            country = self.countries.get(item.nation, "Прочее")
            if nation and nation not in (country, item.nation):
                continue
            text = f"{item.key} {item.kind} {country}".casefold()
            if all(word in text or compact(word) in compact(text) for word in terms):
                yield item

    def parts(self, row, copies):
        return [(row.config if isinstance(row, Tank) else row, (0,0,0))]

    def stage_model(self, item, folder, copies, use_textures=True):
        from .dagor_textures import TextureLibrary, ERRORS
        key = item.path.removesuffix(".dynmodel").lower() + "_skeleton"
        skeleton = self.skeletons.get((item.package, key))
        if skeleton:
            (folder / "skeleton.bin").write_bytes(copies.read(skeleton))
        if not use_textures:
            return {}
        if not hasattr(self, "textures"):
            self.textures = TextureLibrary(self)
        try:
            return self.textures.stage(item, folder)
        except ERRORS as exc:
            self.warnings.append(f"Текстуры {item.path}: {exc}")
            return {}

