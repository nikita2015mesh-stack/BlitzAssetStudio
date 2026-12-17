"""Read DAVA keyed archives in SFV2 scene files and SCPG geometry."""

from pathlib import Path
import struct


class SceneReadError(ValueError):
    pass


_PRIMITIVES = {
    1: "?", 2: "i", 3: "f", 7: "I", 9: "q", 10: "Q", 11: "2f",
    12: "3f", 13: "4f", 14: "4f", 15: "9f", 16: "16f", 17: "4f",
    19: "6f", 21: "d", 22: "b", 23: "B", 24: "h", 25: "H", 29: "10f",
}


class _Reader:
    def __init__(self, data, offset=0):
        self.data = memoryview(data)
        self.position = 0
        self.offset = offset

    def error(self, message):
        return SceneReadError(f"{message} (0x{self.offset + self.position:x})")

    def take(self, size):
        start = self.position
        if size > len(self.data) - start:
            raise self.error("Неполная запись DAVA")
        self.position += size
        return self.data[start:self.position]

    def get(self, fmt):
        layout = struct.Struct("<" + fmt)
        values = layout.unpack(self.take(layout.size))
        return values[0] if len(values) == 1 else values

    def count(self, stride=1):
        size = self.get("I")
        if size > (len(self.data) - self.position) // stride:
            raise self.error(f"Недопустимый размер массива DAVA: {size}")
        return size

    def string(self, length, encoding="utf-8"):
        try:
            return bytes(self.take(length)).decode(encoding)
        except UnicodeDecodeError as exc:
            raise self.error("Неизвестная кодировка строки DAVA") from exc

    def name(self, names):
        key = self.get("I")
        try:
            return names[key]
        except KeyError as exc:
            raise self.error(f"Неизвестный индекс строки DAVA: {key}") from exc

    def value(self, names, depth, material_label=False):
        if depth > 80:
            raise self.error("Слишком глубокий архив DAVA")
        kind = self.get("B")
        if kind in _PRIMITIVES:
            return self.get(_PRIMITIVES[kind])
        if kind == 0:
            return None
        if kind in {4, 5, 18, 20}:
            if names is not None:
                name = self.name(names)
                if isinstance(name, bytes):
                    if material_label:
                        return "DAVA material " + name.hex()
                    raise self.error("Неизвестная кодировка строки DAVA")
                return name
            if kind == 5:
                return self.string(2 * self.count(2), "utf-16-le")
            return self.string(self.count())
        if kind == 6:
            return self.take(self.count())
        if kind == 8:
            count = self.count()
            reader = _Reader(self.take(count), self.offset + self.position - count)
            value = reader.archive(names, depth + 1)
            if reader.position != count:
                raise reader.error("Не прочитан конец вложенного архива")
            return value
        if kind == 27:
            return [self.value(names, depth + 1) for _ in range(self.count())]
        raise self.error(f"Неизвестный тип DAVA: {kind}")

    def archive(self, names=None, depth=0):
        if self.take(2) != b"KA":
            raise self.error("Сигнатура Keyed Archive отсутствует")
        version = self.get("H")
        if version == 0xff02:
            return {}
        if version == 2:
            strings = []
            for _ in range(self.count(6)):
                raw = bytes(self.take(self.get("H")))
                try:
                    strings.append(raw.decode("utf-8"))
                except UnicodeDecodeError:
                    strings.append(raw)
            names = {self.get("I"): name for name in strings}
        elif version == 1:
            names = None
        elif version != 0x0102 or names is None:
            raise self.error(f"Неподдерживаемая версия Keyed Archive: 0x{version:x}")
        result = {}
        for _ in range(self.count(5 if names is not None else 2)):
            key = self.name(names) if names is not None else self.value(None, depth)
            if not isinstance(key, str):
                raise self.error("Ключ архива DAVA не является строкой")
            result[key] = self.value(names, depth, material_label=key == "materialName")
        return result


def read_scene(path: Path):
    data = path.read_bytes()
    reader = _Reader(data)
    if reader.take(4) != b"SFV2":
        raise reader.error("Сигнатура SFV2 отсутствует")
    version, archive_count = reader.get("II")
    reader.archive()
    reader.take(reader.count())
    # Recent files can advertise more than one top-level record even though this
    # section is serialized as one root archive. Keep the header value for analysis.
    body = reader.archive()
    return version, archive_count, body, len(data) - reader.position


def read_geometry_records(path: Path):
    reader = _Reader(path.read_bytes())
    if reader.take(4) != b"SCPG" or reader.get("I") != 1:
        raise reader.error("Ожидался SCPG версии 1")
    count = reader.count(8)
    if reader.get("I") != count:
        raise reader.error("Счётчики записей SCG расходятся")
    return [reader.archive() for _ in range(count)]
