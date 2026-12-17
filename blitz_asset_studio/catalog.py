"""Read-only recursive inventory of the selected root."""

from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path
import re
import stat
from typing import Callable

from .formats import ANIMATIONS, AUDIO, SCENES, TEXTURES, extension, unpacked_name


CATEGORIES = {
    "tanks": "Танки",
    "maps": "Карты",
    "hangars": "Ангары",
    "environment": "Объекты окружения",
    "textures": "Текстуры",
    "animations": "Анимации",
    "audio": "Звуки",
    "all": "Все файлы",
}

NATIONS = {
    "china": "Китай", "european": "Европа", "france": "Франция",
    "gb": "Великобритания", "uk": "Великобритания", "german": "Германия", "germany": "Германия",
    "japan": "Япония", "usa": "США", "ussr": "СССР", "other": "Прочие",
}


@dataclass(frozen=True)
class Asset:
    path: str
    format: str
    packed: bool
    size: int
    category: str
    nation: str

    @property
    def name(self) -> str:
        return Path(self.path).name

    @property
    def logical_path(self) -> str:
        return unpacked_name(self.path)


def classify(parts: tuple[str, ...], fmt: str) -> tuple[str, str]:
    folders = tuple(part.casefold() for part in parts[:-1])
    if "wwisesound" in folders or fmt in AUDIO:
        return "audio", ""
    if fmt in TEXTURES:
        return "textures", ""
    if fmt in ANIMATIONS:
        return "animations", ""
    if "maps" in folders:
        map_folders = folders[folders.index("maps") + 1:]
        if any(name.startswith(("hangar", "hg_")) for name in map_folders):
            return "hangars", ""
        return "maps", ""
    if "tanks" in folders and fmt in SCENES:
        tank_folders = folders[folders.index("tanks") + 1:]
        return "tanks", next((NATIONS[name] for name in tank_folders if name in NATIONS), "")
    if fmt in SCENES and any(folder.startswith(("hangar", "hg_")) for folder in folders):
        return "hangars", ""
    if fmt in SCENES or "objects" in folders:
        return "environment", ""
    return "all", ""


def animation_label(asset):
    if asset.format == "animation":
        return "Анимация интерфейса"
    return motion_label(asset.logical_path) if asset.format == "anim" else ""


def motion_label(path, *, tank=False):
    path = path.replace("\\", "/").casefold()
    words = re.sub(r"[^a-z0-9]+", " ", Path(path).stem).split()
    compact = "".join(words)
    if "startbattle" in compact or "battlestart" in compact:
        return "Начало боя"
    if {"idle", "rest"} & set(words):
        return "Ожидание"
    if tank or "/tanks/" in "/" + path:
        if {"onshoot", "shoot", "shot", "fire"} & set(words):
            return "Выстрел"
        if {"kill", "onkill"} & set(words):
            return "Уничтожение"
        if "reload" in words:
            return "Перезарядка"
        if "sidebron" in compact:
            return "Бортовая броня"
    return "Клип 3D"


def is_link(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


class Catalog:
    def __init__(self, root: Path, assets: list[Asset], errors: list[str]):
        self.root = root
        self.assets = assets
        self.errors = errors
        self._logical: dict[str, Asset] = {}
        for asset in assets:
            key = asset.logical_path.casefold()
            if key not in self._logical or not asset.packed:
                self._logical[key] = asset

    def search(self, query="", fmt="", category="all", nation=""):
        terms = query.casefold().split()
        fmt = fmt.casefold().removeprefix(".")
        for asset in self.assets:
            if category != "all" and asset.category != category:
                continue
            if nation and asset.nation != nation:
                continue
            if fmt and not (asset.format == fmt or fmt == "dvpl" and asset.packed):
                continue
            if all(term in asset.path.casefold() for term in terms):
                yield asset

    def companion(self, asset: Asset) -> Asset | None:
        if asset.format not in SCENES:
            return None
        other = ".sc2" if asset.format == "scg" else ".scg"
        return self.by_path(Path(asset.logical_path).with_suffix(other).as_posix())

    def by_path(self, logical_path: str) -> Asset | None:
        return self._logical.get(logical_path.casefold())

    def inventory(self) -> dict:
        plain = Counter(asset.format for asset in self.assets if not asset.packed)
        packed = Counter(asset.format for asset in self.assets if asset.packed)
        return {
            "files": len(self.assets),
            "dvpl": sum(packed.values()),
            "formats": {
                name or "(без расширения)": {"plain": plain[name], "dvpl": packed[name]}
                for name in sorted(plain.keys() | packed.keys())
            },
            "categories": dict(sorted(Counter(a.category for a in self.assets).items())),
            "scg_with_sc2": sum(
                self.companion(a) is not None for a in self.assets if a.format == "scg"
            ),
            "errors": self.errors,
        }

    def export(self) -> dict:
        return {
            "root": str(self.root),
            "inventory": self.inventory(),
            "assets": [asdict(asset) for asset in self.assets],
        }


def scan(root: Path, progress: Callable[[int], None] | None = None) -> Catalog:
    root = root.resolve(strict=True)
    if not root.is_dir():
        raise ValueError(f"Ожидалась папка: {root}")
    assets = []
    errors = []
    for folder, dirs, names in root.walk(on_error=lambda exc: errors.append(str(exc))):
        for dirname in sorted(dirs, key=str.casefold):
            try:
                if is_link(folder / dirname):
                    dirs.remove(dirname)
            except OSError as exc:
                dirs.remove(dirname)
                errors.append(str(exc))
        dirs.sort(key=str.casefold)
        for name in sorted(names, key=str.casefold):
            full = folder / name
            try:
                if is_link(full):
                    continue
                info = full.stat()
            except OSError as exc:
                errors.append(str(exc))
                continue
            if not stat.S_ISREG(info.st_mode):
                continue
            relative = full.relative_to(root)
            inner = unpacked_name(name)
            fmt = extension(inner)
            category, nation = classify(relative.parts, fmt)
            assets.append(Asset(relative.as_posix(), fmt, inner != name, info.st_size, category, nation))
            if progress and len(assets) % 512 == 0:
                progress(len(assets))
    if progress:
        progress(len(assets))
    return Catalog(root, assets, errors)

