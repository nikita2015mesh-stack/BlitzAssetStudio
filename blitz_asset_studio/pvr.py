"""Convert the top level of the client's uncompressed PVR v3 textures to PNG."""

import struct
import zlib


_HEADER = struct.Struct("<4sI8s9I")


def _rgba4444(data):
    high = bytes((value >> 4) * 17 for value in range(256))
    low = bytes((value & 15) * 17 for value in range(256))
    first, second = data[::2], data[1::2]
    rgba = bytearray(len(data) * 2)
    rgba[0::4] = second.translate(high)
    rgba[1::4] = second.translate(low)
    rgba[2::4] = first.translate(high)
    rgba[3::4] = first.translate(low)
    return rgba


def _rgba8(data, order):
    step = len(order)
    count = len(data) // step
    planes = {channel: data[offset::step] for offset, channel in enumerate(order)}
    luminance = planes.get(ord("l"))
    fallback = luminance if luminance is not None else bytes(count)
    if order == b"a":
        fallback = b"\xff" * count
    rgba = bytearray(count * 4)
    for offset, channel in enumerate(b"rgba"):
        rgba[offset::4] = planes.get(channel, fallback if channel != ord("a") else b"\xff" * count)
    return rgba


def _chunk(kind, data):
    checksum = zlib.crc32(data, zlib.crc32(kind))
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", checksum)


def write_pvr_png(source, destination):
    with source.open("rb") as stream:
        header = stream.read(_HEADER.size)
        if len(header) != _HEADER.size:
            raise ValueError("Неполный заголовок PVR")
        magic, flags, descriptor, color_space, channel_type, height, width, depth, surfaces, faces, mips, metadata = (
            _HEADER.unpack(header)
        )
        if (magic != b"PVR\x03" or flags & 2 or color_space not in {0, 1} or channel_type != 0
                or (depth, surfaces, faces) != (1, 1, 1) or not (width and height and mips)):
            raise ValueError("Неподдерживаемая структура PVR v3")
        order = descriptor[:4].rstrip(b"\0")
        sizes = descriptor[4:]
        rgba4444 = order == b"rgba" and sizes == b"\x04" * 4
        if rgba4444:
            step = 2
        elif (order and len(set(order)) == len(order) and set(order) <= set(b"rgbal")
              and sizes == b"\x08" * len(order) + bytes(4 - len(order))):
            step = len(order)
        else:
            raise ValueError(f"Формат пикселей PVR не поддерживается ({descriptor.hex()})")

        offset = _HEADER.size + metadata
        size = width * height * step
        if offset + size > stream.seek(0, 2):
            raise ValueError("Неполные данные изображения PVR")
        stream.seek(offset)
        data = stream.read(size)
    rgba = _rgba4444(data) if rgba4444 else _rgba8(data, order)
    stride = width * 4
    compressor = zlib.compressobj(3)
    view = memoryview(rgba)
    encoded = []
    for begin in range(0, len(rgba), stride):
        encoded.append(compressor.compress(b"\0"))
        encoded.append(compressor.compress(view[begin:begin + stride]))
    encoded.append(compressor.flush())

    with destination.open("xb") as output:
        output.write(b"\x89PNG\r\n\x1a\n")
        output.write(_chunk(b"IHDR", struct.pack(">2I5B", width, height, 8, 6, 0, 0, 0)))
        output.write(_chunk(b"IDAT", b"".join(encoded)))
        output.write(_chunk(b"IEND", b""))
