"""Dagor rigid meshes and track skins in bind pose from a private resource copy."""
import ctypes
from pathlib import Path
import struct
import re
import zlib
from .ship_archive import decoder


def unpack_vertex_data(data, *, skin=False):
    header, _, _, streams, packed, block = struct.unpack_from("<6I", data)
    end = 24 + (block & 0x3fffffff)
    if not 24 < end <= len(data) or (not skin and header < 72) or not 0 < streams <= 1024:
        raise ValueError("Неизвестный заголовок DynModel")
    if block >> 30 != 2:
        raise ValueError("Не поддерживается этот способ сжатия DynModel")
    length = struct.unpack_from("<I", data, 24)[0]
    if length > 256 << 20 or length < (packed & 0x3fffffff) or end < 32:
        raise ValueError("Повреждён буфер DynModel")
    buf = ctypes.create_string_buffer(length)
    src = data[28:end]
    if decoder()(src, len(src), buf, length, 1, 0, 0, None, 0, None, None, None, 0, 3) != length:
        raise ValueError("Не удалось распаковать DynModel")
    return buf.raw, packed & 0x3fffffff, end, header


def rigid_groups(data, model, header):
    # The first LOD follows the node-name table. Each rigid owns a list
    # of 48-byte draw records. Large ships reuse 16-bit indices at new bases.
    pos = model + header
    pos += 4 + struct.unpack_from("<I", data, pos)[0]
    table, count = struct.unpack_from("<II", data, pos)
    cursor = pos + struct.unpack_from("<I", data, model + 72)[0]
    if count > 65536 or pos + table + count*32 > len(data):
        raise ValueError("Неверное число узлов DynModel")
    for i in range(count):
        size, node = struct.unpack_from("<I20xI", data, pos + table + 32*i)
        if size < 40 or (size-40) % 48 or cursor + size > len(data):
            raise ValueError("Неподдерживаемая группа DynModel")
        for j in range(cursor+40, cursor+size, 48):
            material = struct.unpack_from("<I", data, j+8)[0]
            stream, _, _, first, count_v, start, triangles, base = struct.unpack_from("<8I", data, j+16)
            if triangles:
                yield node, stream, first, count_v, start, triangles*3, base, material
        cursor += size


def buffers(raw, pos, lib):
    table, count = struct.unpack_from("<II", raw, 16)
    if table + count*32 > pos:
        raise ValueError("Повреждена таблица DynModel")
    result = {}
    for i in range(count):
        n, fmt, byte_count, flags, channels, num = struct.unpack_from("<6I", raw, table+32*i)
        stride, size = fmt & 255, fmt >> 8
        end = pos + n*stride
        size = size or byte_count
        if end+size > len(raw):
            raise ValueError("Поток выходит за границы DynModel")
        if flags & 0xf000:
            pos = end+size
            continue
        if channels + num*12 > table or not 0 < num <= 16:
            raise ValueError("Неизвестная схема вершин")
        layout = [struct.unpack_from("<HHII", raw, channels+j*12) for j in range(num)]
        offset = 0
        xyz = uv = None
        for _, dtype, usage, index in layout:
            if dtype == 10 and usage == 0:
                xyz = offset
            if dtype == 6 and usage == 3 and index == 0:
                uv = offset
            offset += {10:8, 6:4, 4:4, 2:12, 1:8, 3:16}.get(dtype, 4)
        if xyz is None or xyz+8 > stride or (uv is not None and uv+4 > stride):
            raise ValueError(f"Неизвестная упаковка вершин DynModel ({stride})")
        if not size or byte_count > 128 << 20 or byte_count % 6:
            raise ValueError("Неверный размер индексов DynModel")
        sequence = raw[end:end+size]
        if fmt >> 8:
            out = ctypes.create_string_buffer(byte_count)
            if lib.meshopt_decodeIndexSequence(out, byte_count//2, 2, sequence, size):
                raise ValueError("Не удалось декодировать индексы DynModel")
            sequence = out.raw
        result[i] = (pos, stride, n, xyz, uv, memoryview(sequence).cast("H"))
        pos = end+size
    return result


def node_names(data, pos):
    table, count, ids = struct.unpack_from("<II8xI", data, pos)
    if count > 65536 or pos+table+count*8 > len(data):
        raise ValueError("Повреждены имена DynModel")
    names = {}
    for i in range(count):
        start = pos + struct.unpack_from("<I", data, pos+table+8*i)[0]
        index = struct.unpack_from("<H", data, pos+ids+2*i)[0]
        names[index] = data[start:data.index(0, start)].decode("utf8", "replace")
    return names


def world_matrices(skeleton):
    if not skeleton:
        return {}
    size, count = struct.unpack_from("<II", skeleton)
    if count*160 > size or size+8 > len(skeleton):
        raise ValueError("Неподдерживаемая таблица скелета Dagor")
    matrices = {}
    for i in range(count):
        pos = 8+i*160
        name = 8+struct.unpack_from("<I", skeleton, pos+152)[0]
        key = skeleton[name:skeleton.index(0, name)].decode("utf8", "replace")
        matrices[key.casefold()] = struct.unpack_from("<16f", skeleton, pos+64)
    return matrices


def skin_draws(table, count, tracks):
    # LOD0 starts with node IDs and two floats per skin. The bone palettes
    # follow each mesh's draw table. Vertex positions are already in model space.
    cursor = count * 12
    if not 0 < count <= 4096 or cursor > len(table):
        raise ValueError("Неверное число сеток DynModel")
    for i in range(count):
        node = struct.unpack_from("<I", table, i*4)[0]
        end, palettes = struct.unpack_from("<II", table, cursor+16)
        start, draws = struct.unpack_from("<II", table, cursor+56)
        stop = cursor + end + palettes*16
        if start < 72 or start + draws*48 > end or stop > len(table):
            raise ValueError("Повреждена таблица сеток DynModel")
        if node in tracks:
            for j in range(cursor+start, cursor+start+48*draws, 48):
                material, stream, _, _, first, length, offset, triangles, base = struct.unpack_from("<I4x8I", table, j+8)
                if triangles:
                    yield node, stream, first, length, offset, triangles*3, base, f"skin:{material}"
        cursor = stop


def track_data(data, model, header, names, lib):
    tracks = {i for i, name in names.items() if re.fullmatch(r"track_[lr](?:_\d+)?", name.lower())}
    if not tracks:
        return None
    pos = model + header
    pos += 4 + struct.unpack_from("<I", data, pos)[0]
    count = struct.unpack_from("<I", data, pos+20)[0]
    if not count:
        return None
    lods = struct.unpack_from("<I", data, model+4)[0]
    if not 0 < lods <= (header-72)//16:
        raise ValueError("Неверное число LOD")
    for lod in range(lods):
        t, n = struct.unpack_from("<II", data, pos)
        if n > 65536 or pos+t+n*32 > len(data):
            raise ValueError("Повреждена таблица LOD")
        size = struct.unpack_from("<I", data, model+72+16*lod)[0]
        pos += size + sum(struct.unpack_from("<I", data, pos+t+i*32)[0] for i in range(n))
    if struct.unpack_from("<I", data, pos)[0] != 1:
        return None
    raw, start, end, _ = unpack_vertex_data(data[pos+12:], skin=True)
    obj = zlib.decompressobj()
    table = obj.decompress(data[pos+12+end:], 32 << 20)
    if not obj.eof:
        raise ValueError("Неполная таблица гусениц")
    draws = list(skin_draws(table, count, tracks))
    return raw, buffers(raw, start, lib), draws


def dagor_meshes(data, lib=None, skeleton=None):
    if lib is None:
        import bpy
        lib = ctypes.WinDLL(str(Path(bpy.app.binary_path).parent / "blender.shared/meshoptimizer.dll"))
    raw, pos, model, header = unpack_vertex_data(data)
    streams = buffers(raw, pos, lib)
    names = node_names(data, model+header+4)
    matrices = world_matrices(skeleton)
    cx, cy, cz, _, sx, sy, sz = struct.unpack_from("<7f", data, model+40)
    sx, sy, sz = sx/32767, sy/32767, sz/32767
    transform = cx, cy, cz, sx, sy, sz
    yield from mesh_groups(raw, streams, rigid_groups(data, model, header), names, matrices, transform)
    try:
        extra = track_data(data, model, header, names, lib)
        if extra and extra[2]:
            yield from mesh_groups(*extra, names, {}, transform)
    except (ValueError, struct.error, zlib.error) as exc:
        # Keep the rigid model usable for unsupported variants.
        print("DynModel tracks:", exc)


def mesh_groups(raw, streams, draws, names, matrices, transform):
    cx, cy, cz, sx, sy, sz = transform
    groups = {}
    for node, stream, first, length, start, total, base, material in draws:
        if stream not in streams:
            raise ValueError("Нет потока вершин для узла DynModel")
        offset, stride, n, xyz, tex, indices = streams[stream]
        ids = indices[start:start+total]
        if (len(ids) != total or first+length+base > n or min(ids) < first
                or max(ids) >= first+length):
            raise ValueError("Повреждён диапазон индексов DynModel")
        verts, faces, uv, ranges = groups.setdefault(node, ([], [], [], []))
        ranges.append((len(faces), total//3, material))
        matrix = matrices.get(names.get(node, "").casefold())
        shift = len(verts)-first
        for k in range(first+base, first+base+length):
            p = offset + stride*k
            x, y, z = struct.unpack_from("<3h", raw, p+xyz)
            x,y,z = cx+x*sx, cy+y*sy, cz+z*sz
            if matrix:
                x,y,z = (matrix[j]*x + matrix[j+4]*y + matrix[j+8]*z + matrix[j+12] for j in range(3))
            verts.append((x, -z, y))
            u, v = struct.unpack_from("<2h", raw, p+tex) if tex is not None else (0,0)
            uv.append((u/4096, 1-v/4096))
        faces.extend((a+shift,b+shift,c+shift) for a,b,c in zip(ids[::3],ids[1::3],ids[2::3]))
    if not groups:
        raise ValueError("Нет статических узлов DynModel")
    for node, (verts, faces, uv, ranges) in groups.items():
        yield names.get(node, f"Узел {node+1}"), verts, faces, uv, ranges

