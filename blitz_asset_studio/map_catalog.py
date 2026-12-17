"""Associate map resources with the client's loading-screen art."""

from pathlib import PurePosixPath
import re


_MAP_FOLDER = re.compile(r"\d{2,3}_(.+)")


def map_folder(asset):
    parts = asset.logical_path.casefold().split("/")
    if "maps" in parts:
        index = parts.index("maps") + 1
        if index < len(parts) - 1 and _MAP_FOLDER.fullmatch(parts[index]):
            return parts[index]
    return ""


def build_map_pictures(catalog):
    art = {}
    for asset in catalog.assets:
        parts = asset.logical_path.casefold().split("/")
        if (len(parts) >= 4 and parts[-3] == "battleloadingscreen"
                and parts[-1] == "backgroundloading.packed.webp"
                and catalog.by_path(asset.logical_path) == asset):
            art[parts[-2]] = asset
    names = sorted(art, key=len, reverse=True)
    pictures = {}
    folders = {map_folder(asset) for asset in catalog.assets}
    for folder in folders - {""}:
        identifier = _MAP_FOLDER.fullmatch(folder)[1]
        for name in names:
            if identifier == name or identifier.startswith(name + "_"):
                pictures[folder] = art[name]
                break
    return pictures


def map_art_label(asset):
    folder = map_folder(asset)
    return PurePosixPath(folder).name.replace("_", " ")
