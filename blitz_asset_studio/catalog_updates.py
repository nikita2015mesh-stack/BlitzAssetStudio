"""Per-installation inventory for comparing local scans. No game data is copied here."""
from dataclasses import dataclass, field
import gzip
from hashlib import sha256
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
import zlib

from .unpack import output_path

CACHE = Path(__file__).resolve().parents[1] / ".local" / "inventories"


@dataclass
class Changes:
    files: set = field(default_factory=set)
    vehicles: set = field(default_factory=set)
    first: bool = False
    error: str = ""


def inventory(game, catalog, tanks=None):
    """Compare names, then replace only our private index after a successful scan."""
    root = Path(catalog.root).resolve()
    token = sha256(f"{game}\0{str(root).casefold()}".encode("utf8")).hexdigest()
    target = CACHE / (token + ".json.gz")
    temporary = None
    try:
        output_path(root, CACHE / "write-check")
        if CACHE.resolve() != CACHE or target.is_symlink():
            raise ValueError("Недопустимый путь индекса")
        if tanks is None:
            files = {f.key for f in catalog.files}
            vehicles = {t.key for t in catalog.tanks}
        else:
            files = {f.logical_path for f in catalog.assets}
            vehicles = {t.scene.logical_path for t in tanks.models}
        changes = Changes(first=not target.exists())
        if not changes.first:
            with gzip.open(target, "rt", encoding="utf8") as stream:
                previous = json.load(stream)
            changes.files = files.difference(previous["files"])
            changes.vehicles = vehicles.difference(previous["vehicles"])
            if not files and previous["files"]:
                raise ValueError("Пустой каталог. Сохранён предыдущий индекс.")
            if not changes.files and not changes.vehicles and len(files) == len(previous["files"]) and len(vehicles) == len(previous["vehicles"]):
                return changes
        if getattr(catalog, "errors", ()) or getattr(catalog, "warnings", ()):
            changes.error = "Сканирование с предупреждениями. Индекс сравнения не обновлён."
            return changes
        CACHE.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=CACHE, delete=False) as raw:
            temporary = Path(raw.name)
            with gzip.open(raw, "wt", encoding="utf8", compresslevel=1) as stream:
                json.dump({"files": sorted(files), "vehicles": sorted(vehicles)}, stream, ensure_ascii=False)
        temporary.replace(target)
        return changes
    except (OSError, EOFError, ValueError, KeyError, TypeError, zlib.error) as exc:
        return Changes(error=str(exc))
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
