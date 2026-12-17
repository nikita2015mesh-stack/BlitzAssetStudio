"""Read-only Crossout TGP2 and static TCF MODEL geometry.

Format notes: https://github.com/Nrnis/Grimcold/blob/main/CROSSOUT_FORMATS.md
"""
from dataclasses import dataclass
import math
import os
from pathlib import Path
import struct
import sys
from tempfile import mkdtemp

ROOT = Path(__file__).resolve().parents[1] / ".local" / "crossout-dec17"
LIMIT = 64 << 20


def decompress(blob, size):
    if not 0 < size <= LIMIT:
        raise ValueError("Недопустимый размер блока")
    lib = str(ROOT / "lib")
    if lib not in sys.path:
        sys.path.append(lib)
    import zstandard as zstd
    if zstd.frame_content_size(blob) not in (-1, size):
        raise ValueError("Размер кадра Zstandard не совпадает с индексом")
    raw = zstd.ZstdDecompressor(max_window_size=65536).decompress(blob, max_output_size=size)
    if len(raw) != size:
        raise ValueError("Повреждён сжатый блок")
    return raw


@dataclass(frozen=True)
class Source:
    file: Path
    offset: int
    size: int
    chunks: tuple = ()
    step: int = 131072

    def read(self):
        if not 0 < self.size <= LIMIT:
            raise ValueError("Модель должна занимать не более 64 МБ")
        result = bytearray()
        with self.file.open("rb") as stream:
            stream.seek(self.offset)
            for packed in self.chunks or (0,):
                length = min(self.step, self.size - len(result)) if self.chunks else self.size
                block = stream.read(packed or length)
                result.extend(decompress(block, length) if packed else block)
        if len(result) != self.size:
            raise ValueError("Файл модели обрезан")
        return result


def pack_models(index):
    group = index.with_suffix(".grp")
    if index.stat().st_size > LIMIT or not group.is_file() or group.is_symlink():
        return
    raw = index.read_bytes()
    magic, version, count, step = struct.unpack_from("<4sIII", raw)
    if magic != b"TGP2" or version not in (4, 5):
        return
    if not count:
        return
    if not 4096 <= step <= LIMIT or count > 500000:
        raise ValueError("Неизвестный размер блока или число записей")
    base, = struct.unpack_from("<Q", raw, 24)
    pos = 56 if version == 4 else 104
    size, packed = struct.unpack_from("<II", raw, pos)
    pos += 8
    names = decompress(raw[pos:pos+packed], size)
    pos += packed
    packed, = struct.unpack_from("<I", raw, pos)
    pos += 4
    entries = decompress(raw[pos:pos+packed], count * 64)
    pos += packed
    length, = struct.unpack_from("<I", raw, pos)
    table = raw[pos+4:pos+4+length]
    if len(table) != length or length % 3:
        raise ValueError("Обрыв таблицы блоков")
    for pos in range(0, len(entries), 64):
        if version == 4:
            size, offset, first, name, n = struct.unpack_from("<QQI4xQI", entries, pos)
        else:
            size, offset, name, n, first = struct.unpack_from("<QQQII", entries, pos)
        if n > 1024 or name+n > len(names):
            raise ValueError("Повреждено имя в индексе")
        path = names[name:name+n].rstrip(b"\0").decode("utf8", "replace").replace("\\", "/").lower()
        if not path.endswith(".mdl") or not 0 < size <= LIMIT:
            continue
        end = (first + (size + step - 1) // step) * 3
        if end > len(table):
            raise ValueError("Модель за пределами таблицы блоков")
        chunks = tuple(int.from_bytes(table[i:i+3], "little") for i in range(first*3, end, 3))
        yield path, Source(group, base + offset, size, chunks, step)


def find_client(candidates=None):
    """Only accept client folders containing a matching part pack or loose models."""
    if candidates is None:
        from .settings import steam_libraries
        local = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local"))
        candidates = [ROOT / "steam-models", local / "Crossout Launcher", local / "Crossout",
                      *(lib / "steamapps/common/Crossout" for lib in steam_libraries()),
                      *(Path(drive + ":/Games/Crossout") for drive in "CDE")]
    for folder in candidates:
        data = folder / "data" if (folder / "data").is_dir() else folder
        if not data.is_dir():
            continue
        for pattern in ("models_constructor*.index", "models_weapons*.index"):
            if any(p.with_suffix(".grp").is_file() for p in data.glob(pattern)):
                return folder
        if any((data / "models/constructor").rglob("*.mdl")):
            return folder
    return None


def scan(folder):
    root = Path(folder).resolve(strict=True)
    data = root / "data" if (root / "data").is_dir() else root
    if not data.resolve().is_relative_to(root):
        raise ValueError("Каталог data вне выбранной папки")
    found = {}
    if data == Path.home() / "Documents" or data == Path(data.anchor):
        raise ValueError("Выберите папку Crossout или Crossout/data. Поиск по диску и документам не загружает модели.")
    for directory, _, files in data.walk():
        for filename in files:
            if not filename.lower().endswith((".mdl", ".index")):
                continue
            path = directory / filename
            if not path.resolve().is_relative_to(root):
                continue
            if path.suffix.lower() == ".index":
                group = path.with_suffix(".grp")
                if group.is_file() and group.resolve().is_relative_to(root):
                    found.update(pack_models(path))
                continue
            with path.open("rb") as stream:
                if stream.read(9) != b"TCF MODEL":
                    continue
            key = path.relative_to(data).as_posix().lower()
            if data.name.lower() == "models":
                key = "models/" + key
            found[key] = Source(path, 0, path.stat().st_size)
    return found


def meshes(raw):
    if len(raw) < 32 or not raw.startswith(b"TCF MODEL"):
        raise ValueError("Ожидается модель Crossout TCF MODEL")
    version, count, directory = struct.unpack_from("<IIQ", raw, 16)
    if version not in (8, 9) or count > 8192 or directory + count * 16 > len(raw):
        raise ValueError("Неподдерживаемая версия или каталог MDL")
    blocks = []
    end = count
    for i in range(count):
        kind, length, start = struct.unpack_from("<IIQ", raw, directory + i*16)
        if start+length > len(raw):
            raise ValueError("Обрыв блока MDL")
        block = memoryview(raw)[start:start+length]
        if kind == 13:
            if version == 8:
                end = min((n for n in struct.unpack_from("<4H", block, 32) if n), default=count)
            elif length >= 82 and struct.unpack_from("<H", block, 78)[0] > 1:
                end = struct.unpack_from("<H", block, 80)[0]
        if kind == 0:
            blocks.append(block)
    budget = LIMIT
    for block in blocks[:end]:
        budget -= len(block)
        if budget < 0 or len(block) < 176:
            raise ValueError("Повреждён блок геометрии")
        fmt = "<3e" if block[0] & 16 else "<3f"
        stride = block[63]
        nv, ni = struct.unpack_from("<II", block, 68)
        idx = 176 + nv * stride
        if block[60] != 1 or stride < struct.calcsize(fmt) or nv > 65535 or ni % 3 or ni > 3000000 or idx+ni*2 > len(block):
            raise ValueError("Неподдерживаемая раскладка вершин MDL")
        vertices = [struct.unpack_from(fmt, block, 176+i*stride) for i in range(nv)]
        faces = list(struct.iter_unpack("<3H", block[idx:idx+ni*2]))
        if any(max(f) >= nv for f in faces) or any(not math.isfinite(x) for v in vertices for x in v):
            raise ValueError("Некорректная геометрия MDL")
        if faces:
            yield vertices, faces


def prepare(source):
    raw = source.read()
    ROOT.mkdir(parents=True, exist_ok=True)
    if not ROOT.resolve().is_relative_to(Path(__file__).resolve().parents[1]):
        raise ValueError("Недопустимая папка результата")
    folder = Path(mkdtemp(dir=ROOT, prefix="model-"))
    (folder / "copy.mdl").write_bytes(raw)
    target = folder / "geometry.obj"
    offset = 1
    with target.open("x", encoding="ascii") as output:
        for i, (vertices, faces) in enumerate(meshes(raw)):
            output.write(f"o Mesh_{i}\n")
            for x, y, z in vertices:
                # Left-handed Y-up to Blender's right-handed Z-up.
                output.write(f"v {x} {z} {y}\n")
            for a, b, c in faces:
                output.write(f"f {a+offset} {b+offset} {c+offset}\n")
            offset += len(vertices)
    if offset == 1:
        raise ValueError("Нет треугольников в модели")
    return target
