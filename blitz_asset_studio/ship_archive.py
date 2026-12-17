"""Read Lesta ISFP indexes and decode individual copied package records."""
import ctypes
from dataclasses import dataclass
from functools import lru_cache
import hashlib
from pathlib import Path
import struct
import zlib

from .pc import File
from .unpack import input_path


@lru_cache(maxsize=1)
def decoder():
    # Only the locally verified signed build. Do not search PATH or the selected client.
    dll = Path("C:/Games/cc/oo2core_8_win64.dll")
    digest = "d6911f74df6296559bc26d9d1a690ad4a09714d0a71e73ec63b861534881a367"
    if not dll.is_file() or hashlib.sha256(dll.read_bytes()).hexdigest() != digest:
        raise ValueError("Нет проверенной локальной библиотеки Oodle для сжатых записей")
    return ctypes.WinDLL(str(dll), winmode=0x800).OodleLZ_Decompress


def inflate(data, expected):
    header, codec, version, plain, stored, count, block = struct.unpack_from("<QIIQQII", data)
    header += 8
    if (header != 56 + 4 * count or header > len(data) or plain != expected or not block
            or not count or count != (plain + block - 1) // block or plain > 256 << 20
            or version != 1 or stored + header != len(data)):
        raise ValueError(f"Неизвестный блок Oodle ({codec}, {version})")
    lengths = struct.unpack_from(f"<{count}I", data, 56)
    if sum(lengths) + header != len(data):
        raise ValueError("Неполный блок Oodle")
    result = bytearray()
    for size in lengths:
        n = min(block, plain - len(result))
        buf = ctypes.create_string_buffer(n)
        chunk = data[header:header + size]
        if decoder()(chunk, size, buf, n, 1, 0, 0, None, 0, None, None, None, 0, 3) != n:
            raise ValueError("Не удалось распаковать блок Oodle")
        result.extend(buf.raw)
        header += size
    return bytes(result)


@dataclass(slots=True)
class Record(File):
    offset: int = 0
    packed: int = 0
    codec: int = 0
    crc: int = 0

    def copied_data(self, root):
        if self.packed > 256 << 20 or self.size > 256 << 20:
            raise ValueError("Размер записи превышает 256 МиБ")
        source = input_path(root, Path(self.package))
        with source.open("rb") as stream:
            stream.seek(self.offset)
            data = stream.read(self.packed)
        if self.codec == 7:
            data = inflate(data, self.size)
        elif self.codec:
            raise ValueError(f"Неизвестное сжатие {self.codec}")
        if len(data) != self.size or zlib.crc32(data) != self.crc:
            raise ValueError(f"Не совпала контрольная сумма {self.path}")
        return data


def records(data):
    if data[:4] != b"ISFP":
        raise ValueError("Нет сигнатуры ISFP")
    n, m, k, _, i, j, h = struct.unpack_from("<4I3Q", data, 16)

    def label(offset, length, delta):
        start = offset + delta
        if not length or start + length > len(data):
            raise ValueError("Повреждено имя в IDX")
        return data[start:start + length - 1].decode("utf8")

    nodes, packages = {}, {}
    for a in range(i + 16, i + 16 + 32 * n, 32):
        length, delta, key, parent = struct.unpack_from("<4Q", data, a)
        nodes[key] = label(a, length, delta), parent
    for a in range(h + 16, h + 16 + 24 * k, 24):
        length, delta, key = struct.unpack_from("<3Q", data, a)
        package = label(a, length, delta)
        if not package.lower().endswith(".pkg") or Path(package).name != package or ":" in package:
            raise ValueError("Недопустимый путь к пакету")
        packages[key] = "res_packages/" + package
    for a in range(j + 16, j + 16 + 48 * m, 48):
        key, pid, pos, _, codec, size, crc, plain = struct.unpack_from("<QQQIIIIQ", data, a)
        parts = []
        while key in nodes:
            part, key = nodes[key]
            parts.append(part)
            if len(parts) > 256:
                raise ValueError("Циклический путь в IDX")
        if not parts or pid not in packages:
            raise ValueError("Нет ссылки на пакет в IDX")
        yield Record("/".join(reversed(parts)), plain, packages[pid], pos, size, codec, crc)

