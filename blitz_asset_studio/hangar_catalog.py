"""Find complete hangar scenes and individual decoration models."""

from collections import defaultdict
from dataclasses import dataclass
from pathlib import PurePosixPath

from .catalog import Asset


_HANGAR_NAMES = {
    "hangar_main_2024": "Основной ангар",
    "hangar_newyear_2027": "Новогодний ангар 2027",
    "hangar_rudniki": "Ангар «Рудники»",
    "hg_halloween_26": "Хэллоуинский ангар 2026",
}


@dataclass(frozen=True)
class Hangar:
    scene: Asset
    name: str
    decoration: bool

    @property
    def kind(self):
        return "Декор ангара" if self.decoration else "Ангар"


def _scope(asset):
    parts = PurePosixPath(asset.logical_path).parts[:-1]
    folded = tuple(part.casefold() for part in parts)
    if "maps" not in folded:
        return None
    maps = folded.index("maps")
    scene_tree = not maps or folded[maps - 1] == "3d"
    for index in range(maps + 1, len(folded)):
        part = folded[index]
        if part == "hangar_customization":
            if index + 1 < len(parts):
                return (True, folded[index + 1]), parts[index + 1], scene_tree and index + 2 == len(parts)
            return None
        if part.startswith(("hangar_", "hg_")):
            return (False, folded[:index + 1]), parts[index], scene_tree and index + 1 == len(parts)
    return None


def build_hangar_index(catalog):
    """Map scene pairs and unambiguous resources to their hangar or decoration."""
    assets = defaultdict(list)
    scenes = defaultdict(list)
    for asset in catalog.assets:
        if not (scope := _scope(asset)):
            continue
        key, name, direct = scope
        assets[key].append(asset)
        if direct and asset.format == "sc2" and catalog.by_path(asset.logical_path) == asset:
            if catalog.companion(asset):
                scenes[key].append((asset, name))
    related = {}
    for key, candidates in scenes.items():
        decoration, _ = key
        if not decoration and len(candidates) > 1:
            candidates = [(scene, name) for scene, name in candidates
                          if PurePosixPath(scene.logical_path).stem.casefold() in {name.casefold(), "hangar_scene"}]
        models = []
        for scene, name in candidates:
            if len(candidates) > 1:
                name = PurePosixPath(scene.logical_path).stem
            label = name.replace("_", " ")
            if not decoration:
                label = _HANGAR_NAMES.get(name.casefold(), label)
            model = Hangar(scene, label, decoration)
            models.append(model)
            for asset in (scene, catalog.companion(scene)):
                related[asset.logical_path.casefold()] = model
        if len(models) == 1:
            for asset in assets[key]:
                related[asset.logical_path.casefold()] = models[0]
    return related
