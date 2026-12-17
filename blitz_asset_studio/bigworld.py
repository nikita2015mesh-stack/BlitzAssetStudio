"""Read the subset of BigWorld data sections used by the PC catalog."""
import struct
from xml.etree import ElementTree as ET


def section(data):
    if not data.startswith(b"EN\xa1b\0"):
        return ET.fromstring(data)
    end = data.index(b"\0\0", 5)
    keys = data[5:end].decode().split("\0")

    def read(node, start, stop, depth):
        count, own = struct.unpack_from("<HI", data, start)
        base = start + 6 + 6 * count
        if depth > 64 or base > stop:
            raise ValueError("Повреждён заголовок DataSection")
        pos = base
        for i in range(-1, count):
            if i == -1:
                child, field = node, own
            else:
                index, field = struct.unpack_from("<HI", data, start + 6 + i * 6)
                if index >= len(keys):
                    raise ValueError("Нет ключа DataSection")
                child = ET.SubElement(node, keys[index])
            kind = field >> 28
            limit = base + (field & 0x0fffffff)
            if not pos <= limit <= stop:
                raise ValueError("Повреждён размер DataSection")
            if kind == 0 and limit > pos:
                read(child, pos, limit, depth + 1)
            elif kind == 1:
                child.text = data[pos:limit].decode("utf8", "replace")
            elif kind == 2:
                child.text = str(int.from_bytes(data[pos:limit], "little", signed=True))
            elif kind == 3:
                child.text = " ".join(str(x[0]) for x in struct.iter_unpack("<f", data[pos:limit]))
            pos = limit

    root = ET.Element("root")
    read(root, end + 2, len(data), 0)
    return root

def meshes(data):
    """Yield named BPVT vertex streams and their matching triangle lists."""
    if len(data) < 8 or not data.startswith(b"eN\xa1B"):
        raise ValueError("Нет заголовка primitives")
    end = len(data) - 4
    cursor = end - struct.unpack_from("<I", data, end)[0]
    offset = 4
    streams = {}
    if cursor < 4:
        raise ValueError("Повреждён каталог primitives")
    table = cursor
    while cursor < end:
        size, length = struct.unpack_from("<I16xI", data, cursor)
        cursor += 24
        if cursor + length > end or offset + size > table:
            raise ValueError("Повреждён поток primitives")
        name = data[cursor:cursor + length].decode("utf8")
        streams[name] = memoryview(data)[offset:offset + size]
        cursor += (length + 3) & ~3
        offset += (size + 3) & ~3
    found = False
    for name, buf in streams.items():
        if not name.endswith("vertices"):
            continue
        indices = name[:-8] + "indices"
        if indices not in streams:
            raise ValueError(f"Нет потока {indices}")
        idx = streams[indices]
        fmt = bytes(buf[:64]).split(b"\0")[0]
        kind = bytes(idx[:64]).split(b"\0")[0]
        width = {b"list": 2, b"list32": 4}.get(kind)
        if not fmt.startswith(b"BPVTxyznuv") or not width:
            raise ValueError(f"Неизвестный формат {fmt!r}, {kind!r}")
        count = struct.unpack_from("<I", buf, 132)[0]
        stride, rest = divmod(len(buf) - 136, count or 1)
        total, groups = struct.unpack_from("<II", idx, 64)
        stop = 72 + total * width
        if (rest or not count or stride not in (24, 28, 32, 36, 40, 44, 48)
                or not total or total % 3 or stop + groups * 16 > len(idx)):
            raise ValueError(f"Некорректная сетка {name}, шаг {stride}")
        vertices, uv = [], []
        skinned = b"iii" in fmt
        for x, y, z, u, v in struct.iter_unpack(f"<3f4x2f{stride-24}x", buf[136:]):
            vertices.append((x, z if skinned else -z, y))
            uv.append((u, 1 - v))
        faces = list(struct.iter_unpack("<3H" if width == 2 else "<3I", idx[72:stop]))
        if any(max(face) >= count for face in faces):
            raise ValueError("Индекс за границей сетки")
        # A group starts at an index offset, but its length counts triangles.
        ranges = [struct.unpack_from("<II", idx, stop + i * 16) for i in range(groups)]
        if any(first % 3 or first // 3 + length > len(faces) for first, length in ranges):
            raise ValueError("Группа за границей сетки")
        found = True
        yield indices, vertices, faces, uv, [(first // 3, length) for first, length in ranges]
    if not found:
        raise ValueError("Нет сеток BPVT")
