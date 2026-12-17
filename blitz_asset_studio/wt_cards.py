"""Read the uncompressed UI table only. Decode individual AVIF copies on demand."""
from collections import defaultdict
from functools import lru_cache
import json
from pathlib import Path
import re
import shutil
import struct
import subprocess

from .unpack import input_path


RANKS = Path(__file__).resolve().parents[1] / ".local/wt/ranks.json"
CATEGORIES = {"Корабли": "ships", "Самолёты": "aircrafts", "Танки": "tanks"}


def records(stream, size):
    header = stream.read(48)
    if header[:4] != b"VRFs" or len(header) != 48 or struct.unpack_from("<I", header, 12)[0] not in (0, 0x80000000):
        return
    names, count, entries, length = struct.unpack_from("<II8xII", header, 16)
    end = entries + 16 * count
    if count != length or not 0 < count <= 100000 or not names + 8*count <= entries or end > min(size-16, 16 << 20):
        return
    stream.seek(16)
    table = stream.read(end)
    for i in range(count):
        start = struct.unpack_from("<Q", table, names+8*i)[0]
        if not names+count*8 <= start < entries:
            continue
        stop = table.find(b"\0", start, min(entries, start+512))
        if stop < 0:
            continue
        name = table[start:stop].decode("utf8", "replace").lower()
        offset, n = struct.unpack_from("<II", table, entries+16*i)
        if name.endswith(".avif") and end <= offset and 0 < n <= 2 << 20 and 16+offset+n <= size:
            yield name[:-5], (16+offset, n)


def key(name):
    return re.sub("[^a-z0-9]", "", name.lower())


def candidates(tank):
    code, package = tank.code.lower(), Path(tank.folder).stem.lower()
    if tank.kind == "Самолёты":
        yield code
    else:
        prefix = package.partition("_")[0]
        yield prefix + "_" + code
        alias = {"se": "sw", "ger": "germ", "jap": "jp", "isr": "il", "usa": "us"}.get(prefix)
        if alias:
            yield alias + "_" + code
        if code.endswith("_spaag"):
            yield prefix + "_" + code[:-6]
        if package == "ussr_t_34_1941" and code == "t_34_1939_l_11":
            yield package + "_l_11"
        yield code
    if package not in ("air", "pships", "tanks") and key(package).endswith(key(code)):
        yield package


def attach(catalog):
    path = catalog.root / "ui/tex.vromfs.bin"
    cards = defaultdict(dict)
    ranks = defaultdict(set)
    if RANKS.is_file():
        try:
            for name, value in json.loads(RANKS.read_text("utf8")).items():
                if type(value) is int and 1 <= value <= 12:
                    ranks[key(name)].add(value)
        except (OSError, ValueError, AttributeError) as exc:
            catalog.warnings.append(str(exc))
    if path.is_file():
        try:
            path = input_path(catalog.root, path)
            stat = path.stat()
            with path.open("rb") as stream:
                for name, (offset, size) in records(stream, stat.st_size):
                    group, _, unit = name.partition("/")
                    cards[group, key(unit)][unit] = (path, stat.st_mtime_ns, offset, size)
        except (OSError, ValueError, struct.error) as exc:
            catalog.warnings.append(str(exc))
    catalog.cards = {}
    for tank in catalog.tanks:
        for unit in candidates(tank):
            k = key(unit)
            matches = cards.get((CATEGORIES[tank.kind], k), {})
            if tank.path not in catalog.cards and (unit in matches or len(matches) == 1):
                catalog.cards[tank.path] = matches.get(unit) or next(iter(matches.values()))
            if not tank.level and len(ranks[k]) == 1:
                tank.level = str(next(iter(ranks[k])))


@lru_cache(maxsize=384)
def thumbnail(path, modified, offset, size, large=False):
    exe = shutil.which("ffmpeg")
    if not exe or modified != path.stat().st_mtime_ns:
        return b""
    with path.open("rb") as stream:
        stream.seek(offset)
        data = stream.read(size)
    if data[4:12] != b"ftypavif":
        return b""
    bounds = "560:300" if large else "172:84"
    result = subprocess.run([exe, "-v", "error", "-nostdin", "-protocol_whitelist", "pipe",
                             "-threads", "1", "-i", "pipe:0", "-frames:v", "1", "-vf",
                             f"scale={bounds}:force_original_aspect_ratio=decrease:flags=lanczos",
                             "-f", "image2pipe", "-c:v", "png", "pipe:1"],
                            input=data, capture_output=True, timeout=8,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return result.stdout if not result.returncode else b""
