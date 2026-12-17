"""Read the Dagor material table and extract top-level colour maps from DxP2."""
import ctypes
import re
from functools import lru_cache
from pathlib import Path
import struct
import sys

from .ship_archive import decoder
from .unpack import input_path


def decompress(data):
    try:
        import zstandard
    except ImportError:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".local/wt/python"))
        try:
            import zstandard
        finally:
            sys.path.pop(0)
    try:
        return zstandard.ZstdDecompressor().decompress(data, max_output_size=64 << 20)
    except zstandard.ZstdError as exc:
        raise ValueError("Повреждён блок Zstandard") from exc


class Materials:
    """Standalone binary BLK. Rigid and skinned meshes have independent material indices."""
    def __init__(self, data):
        if data[:1] == b"\x02":
            data = decompress(data[4:])
        if data[:1] != b"\x01":
            raise ValueError("Неизвестный формат dynModelDesc")
        p = 1

        def var():
            nonlocal p
            value = 0
            for shift in range(0, 35, 7):
                b = data[p]
                p += 1
                value |= (b & 127) << shift
                if b < 128:
                    return value
            raise ValueError("Неверная длина BLK")

        count, length = var(), var()
        self.names = data[p:p+length].split(b"\0")
        p += length
        blocks, params, size = var(), var(), var()
        if count > len(self.names) or p+size+params*8+blocks*3 > len(data):
            raise ValueError("Неполная таблица BLK")
        self.strings = data[p:p+size]
        p += size
        self.params = memoryview(data)[p:p+params*8]
        p += params*8
        self.blocks = []
        start = 0
        for _ in range(blocks):
            name, n, children = var(), var(), var()
            first = var() if children else 0
            self.blocks.append((self.names[name-1] if name else b"", start, n, first, children))
            start += n
        self.models = {self.blocks[i][0].lower(): i for i in self.children(0)}

    def children(self, i):
        _, _, _, first, count = self.blocks[i]
        return range(first, first+count)

    def values(self, i):
        _, first, count, _, _ = self.blocks[i]
        for j in range(first, first+count):
            key, value = struct.unpack_from("<II", self.params, j*8)
            if key >> 24 == 1:
                if value >> 31:
                    value = self.names[value & 0x7fffffff]
                else:
                    value = self.strings[value:self.strings.index(0, value)]
            yield self.names[key & 0xffffff], value

    def colours(self, code):
        model = self.models.get(code.lower().encode())
        if model is None:
            return {}
        sections = {self.blocks[i][0]: i for i in self.children(model)}
        if not {b"tex", b"matR"} <= sections.keys():
            return {}
        names = [name.decode("utf8", "replace").split("*")[0].lower()
                 for key, name in self.values(sections[b"tex"]) if key == b"tex" and isinstance(name, bytes)]
        result = {}
        for section in (b"matR", b"matS"):
            if section not in sections:
                continue
            for index, mat in enumerate(self.children(sections[section])):
                slot = dict(self.values(mat)).get(b"t0")
                if isinstance(slot, int) and slot < len(names):
                    key = index if section == b"matR" else f"skin:{index}"
                    result[key] = names[slot]
        return result


@lru_cache(maxsize=2)
def _load_table(path, modified, size):
    return Materials(path.read_bytes())


def texture_records(stream):
    magic, version, count, size = struct.unpack("<4sIII", stream.read(16))
    if magic != b"DxP2" or version != 2 or not count or size > 32 << 20:
        return
    d = stream.read(size)
    names, headers, entries = struct.unpack_from("<I12xI12xI", d)
    if max(names+count*8, headers+count*32, entries+count*24) > len(d):
        raise ValueError("Неверная таблица DxP2")
    for i in range(count):
        address = struct.unpack_from("<I", d, names+8*i)[0]
        name = d[address:d.index(0, address)].decode("utf8", "replace").lower()
        head = d[headers+32*i:headers+32*(i+1)]
        offset, length = struct.unpack_from("<II", d, entries+24*i+12)
        if length and head[:4] == b"DDSx" and head[4:8] in (b"DXT1", b"DXT3", b"DXT5", b"BC7 "):
            yield name.split("*")[0].removesuffix("$hq"), (head, offset, length)


def dds(head, payload):
    """DDSx stores either generated mips or a chain ordered smallest first."""
    fmt, flags, width, height, levels = struct.unpack_from("<4x4sIHHB", head)
    length = struct.unpack_from("<I", head, 24)[0]
    if not width or not height or not 0 < length <= 128 << 20:
        raise ValueError("Неверные размеры DDSx")
    if flags >> 28 == 6:
        buf = ctypes.create_string_buffer(length)
        if decoder()(payload, len(payload), buf, length, 1, 0, 0, None, 0, None, None, None, 0, 3) != length:
            raise ValueError("Ошибка Oodle DDSx")
        payload = buf.raw
    elif flags >> 28 == 2:
        payload = decompress(payload)
    elif flags >> 28:
        raise ValueError("Неизвестное сжатие DDSx")
    linear = ((width+3)//4)*((height+3)//4)*(8 if fmt == b"DXT1" else 16)
    if len(payload) < linear:
        raise ValueError("Неполная карта DDSx")
    if flags & 0x40000 and levels > 1 and not flags & 0xc000:
        pixels = payload[-linear:]
    else:
        pixels = payload[:linear]
    extra = struct.pack("<5I", 98, 3, 0, 1, 0) if fmt == b"BC7 " else b""
    header = (b"DDS " + struct.pack("<7I",124,0x81007,height,width,linear,0,1) + bytes(44)
              + struct.pack("<II4s",32,4,b"DX10" if extra else fmt) + bytes(20)
              + struct.pack("<5I",0x1000,0,0,0,0))
    return header + extra + pixels


ERRORS = (ValueError, OSError, ImportError, IndexError, struct.error, AttributeError)


class TextureLibrary:
    def __init__(self, catalog):
        self.catalog = catalog
        self.root = catalog.root
        self.packs = [Path(f.path) for f in catalog.files if not f.package and f.path.lower().endswith(".dxp.bin")]
        self.seen = set()
        self.index = {}

    def add(self, pack):
        if pack in self.seen:
            return
        self.seen.add(pack)
        try:
            with input_path(self.root, pack).open("rb") as stream:
                for key, record in texture_records(stream):
                    self.index.setdefault(key, []).append((pack, record))
        except ERRORS as exc:
            self.catalog.warnings.append(f"{pack}: {exc}")

    def stage(self, item, folder):
        package = Path(item.package)
        base = next((p for p in package.parents if p.name == "res"), None)
        if not base:
            return {}
        table = input_path(self.root, base/"dynModelDesc.bin")
        stat = table.stat()
        colours = _load_table(table, stat.st_mtime_ns, stat.st_size).colours(Path(item.path).stem)
        if not colours:
            return {}
        stem = package.stem.lower()
        stems = {stem, stem.partition("_")[2], Path(item.path).stem.lower()}
        for p in self.packs:
            if (p.parent == package.parent or p.parent.parent == base and p.parent.name in ("aircrafts","tanks","ships")
                    or p.parent == base and p.name in ("aces.dxp.bin", "common.dxp.bin", "vehicles_ri.dxp.bin",
                                                      "tile_tex_c.dxp.bin", "pilots.dxp.bin", "cars_ri.dxp.bin",
                                                      "common_textures.dxp.bin", "tile_tex_metal_painted.dxp.bin")
                    or p.name.lower().removesuffix(".dxp.bin").removesuffix("-hq") in stems):
                self.add(p)
        # Shared scenery and HQ textures may live outside the model package.
        wanted = set(colours.values())
        if wanted.difference(self.index):
            for pack in self.packs:
                self.add(pack)
                if not wanted.difference(self.index):
                    break
        files = {}
        for name in sorted(wanted):
            options = self.index.get(name, [])
            for pack, (head, offset, length) in sorted(options, key=lambda x: struct.unpack_from("<H", x[1][0],12)[0], reverse=True):
                if length > 128 << 20:
                    continue
                try:
                    with input_path(self.root, pack).open("rb") as source:
                        source.seek(offset)
                        data = source.read(length)
                    if len(data) != length:
                        continue
                    image = dds(head, data)
                    safe = re.sub("[^a-zA-Z0-9_-]", "_", name)[:65]
                    filename = f"map{len(files)}_{safe}.dds"
                    (folder/filename).write_bytes(image)
                    files[name] = filename
                    break
                except ERRORS as exc:
                    self.catalog.warnings.append(f"{name}: {exc}")
        return {str(slot): files[name] for slot, name in colours.items() if name in files}

