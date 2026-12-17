"""Shared local settings for the Windows app and Blender add-on."""

from dataclasses import dataclass, fields
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from .i18n import LANGUAGES


@dataclass
class Settings:
    game: str = ""
    dvpl: str = ""
    blender: str = ""
    tanki: str = ""
    korabli: str = ""
    war_thunder: str = ""
    language: str = "ru"
    textures: bool = True
    wg_blitz: str = ""
    wot: str = ""
    crossout: str = ""


def settings_path() -> Path:
    override = os.environ.get("BLITZ_SETTINGS")
    if override:
        return Path(override)
    return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "BlitzAssetStudio" / "settings.json"


def steam_libraries():
    import re
    libraries = [Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)")) / "Steam"]
    try:
        index = (libraries[0] / "steamapps/libraryfolders.vdf").read_text(encoding="utf-8-sig")
        libraries.extend(Path(path.replace("\\\\", "\\")) for path in re.findall(r'"path"\s+"([A-Za-z]:[\\/][^"]+)"', index))
    except (OSError, ValueError):
        pass
    libraries.extend(Path(drive + ":/SteamLibrary") for drive in "CDE")
    return dict.fromkeys(libraries)


def steam_wot():
    for library in steam_libraries():
        base = library / "steamapps/common/World of Tanks"
        try:
            if base.is_dir():
                for folder in (base, base / "ru", *sorted(base.iterdir())):
                    if (folder / "res/packages").is_dir():
                        return str(folder)
        except OSError:
            continue
    return ""


def steam_blitz():
    for library in steam_libraries():
        folder = library / "steamapps/common/World of Tanks Blitz"
        if (folder / "Data/3d/Tanks").is_dir():
            return str(folder)
    return ""


def load() -> Settings:
    candidates = Settings(
        wg_blitz=steam_blitz(), wot=steam_wot(),
        war_thunder=next((str(folder) for drive in ("D:", "C:", "E:")
                          for sub in ("SteamLibrary/steamapps/common/War Thunder",
                                      "Program Files (x86)/Steam/steamapps/common/War Thunder", "Games/War Thunder")
                          if ((folder := Path(drive + "/") / sub) / "content/base/res").is_dir()), ""),
        korabli=next((str(folder) for drive in ("D:", "C:", "E:")
                      if ((folder := Path(drive + "/Games/Korabli")) / "res_packages").is_dir()), ""),
        tanki=next((str(folder) for drive in ("D:", "C:", "E:")
                    for name in ("Games/Tanki", "Games/Mir_Tankov", "Lesta Games/Tanki")
                    if ((folder := Path(drive + "/") / name) / "res/packages").is_dir()), ""),
        game=r"C:\Games\Tanks_Blitz",
        blender=r"C:\Program Files\Blender Foundation\Blender 5.3\blender.exe",
    )
    defaults = {}
    for field in fields(candidates):
        value = getattr(candidates, field.name)
        defaults[field.name] = value if field.name in ("language", "textures") or (value and Path(value).exists()) else ""
    try:
        data = json.loads(settings_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if isinstance(data, dict):
        defaults.update({key: data[key] for key in defaults if isinstance(data.get(key), type(defaults[key]))})
    if defaults["language"] not in LANGUAGES:
        defaults["language"] = "ru"
    return Settings(**defaults)


def save(settings: Settings) -> None:
    path = settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        json.dump(vars(settings), stream, ensure_ascii=False, indent=2)
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)

