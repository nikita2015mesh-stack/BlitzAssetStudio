"""Static ENCD streams via Blender's bundled meshoptimizer."""
import ctypes
from pathlib import Path
import struct
from collections import defaultdict


def paired_groups(data, n, a, b, indices):
    """The vertex and triangle tables can be ordered independently."""
    groups = defaultdict(list)
    batches = defaultdict(list)
    for i in range(n):
        vi, tag, first, length = struct.unpack_from("<HHII", data, a + 16*i + 4)
        ii, index_tag, start, total = struct.unpack_from("<HHII", data, b + 16*i + 4)
        if ii >= len(indices) or total % 3 or start + total > len(indices[ii]):
            raise ValueError("Неверная группа индексов geometry")
        ids = indices[ii][start:start+total]
        groups[tag].append((length, i, vi, first))
        batches[index_tag].append((max(ids, default=-1), i, ids))
    result = {}
    for tag, parts in groups.items():
        if len(parts) != len(batches[tag]):
            raise ValueError("Не совпадают группы geometry")
        # Repeated tags need a one-to-one fit. Keep file order on ties.
        for (length, i, vi, first), (last, _, ids) in zip(sorted(parts), sorted(batches[tag])):
            if last >= length:
                raise ValueError("Индекс за границей geometry")
            result[i] = vi, first, length, ids
    return (result[i] for i in range(n))


def ship_meshes(data):
    import bpy
    lib = ctypes.WinDLL(str(Path(bpy.app.binary_path).parent / "blender.shared/meshoptimizer.dll"))
    nv, ni, n, m, _, _, a, b, c, h = struct.unpack_from("<6I4Q", data)
    if n != m or not n or max(nv, ni) > 1024:
        raise ValueError("Неподдерживаемая таблица geometry")
    vertices, indices = [], []
    for i in range(nv + ni):
        if i < nv:
            pos = c + 32 * i
            offset, size, stride = struct.unpack_from("<Q16xII", data, pos)
            fn = lib.meshopt_decodeVertexBuffer
        else:
            pos = h + 16 * (i - nv)
            offset, size, stride = struct.unpack_from("<QI2xH", data, pos)
            fn = lib.meshopt_decodeIndexBuffer
        start = pos + offset
        magic, count = struct.unpack_from("<4sI", data, start)
        valid = 20 <= stride <= 256 and stride % 4 == 0 if i < nv else stride in (2, 4) and count % 3 == 0
        if (magic != b"ENCD" or not valid or count * stride > 128 << 20 or not count
                or size < 9 or start + size > len(data)):
            raise ValueError("Неподдерживаемый поток geometry")
        buf = ctypes.create_string_buffer(count * stride)
        if fn(buf, count, stride, data[start+8:start+size], size-8):
            raise ValueError("Ошибка чтения meshoptimizer")
        if i < nv:
            vertices.append((buf.raw, stride))
        else:
            indices.append(memoryview(buf.raw).cast("H" if stride == 2 else "I"))
    bounds = None
    for vi, first, length, ids in paired_groups(data, n, a, b, indices):
        if not length or not ids:
            continue
        if vi >= nv:
            raise ValueError("Неверная группа geometry")
        raw, stride = vertices[vi]
        if (first + length)*stride > len(raw):
            raise ValueError("Индекс за границей geometry")
        verts, uv = [], []
        for x,y,z,u,v in struct.iter_unpack(f"<3f4x2e{stride-20}x", raw[first*stride:(first+length)*stride]):
            verts.append((x, -z, y))
            uv.append((u, 1-v))
        # Repeated extents of the first surface usually start another LOD.
        if vi == 0 and length > 100:
            low, high = min(v[1] for v in verts), max(v[1] for v in verts)
            if bounds and high-low > 0 and max(abs(low-bounds[0]),abs(high-bounds[1])) < .018*(high-low):
                break
            if bounds is None:
                bounds = low, high
        faces = list(zip(ids[::3], ids[1::3], ids[2::3]))
        yield ("Deck" if vi else "Hull"), verts, faces, uv, [(0, len(faces))]

