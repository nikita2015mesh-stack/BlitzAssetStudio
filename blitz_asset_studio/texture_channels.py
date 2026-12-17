"""Channel layouts used by the client's packed DDS and PVR maps."""

import struct


def texture_channels(header, suffix):
    if suffix == "pvr":
        return {b"a\0\0\0": ("Alpha",), b"l\0\0\0": ("Red",)}.get(header[8:12])
    if suffix != "dds" or len(header) < 128 or not header.startswith(b"DDS "):
        return None

    flags, code = struct.unpack_from("<I4s", header, 80)
    if code in {b"BC5U", b"BC5S", b"ATI2"}:
        return ("Red", "Green")
    if code == b"DXT5":
        return ("Alpha", "Green")
    if code in {b"BC4U", b"BC4S", b"ATI1"} or flags & 0x20000:
        return ("Red",)
    if code == b"DX10" and len(header) >= 148:
        dxgi, = struct.unpack_from("<I", header, 128)
        if dxgi in {83, 84}:
            return ("Red", "Green")
        if dxgi in {77, 78}:
            return ("Alpha", "Green")
        if dxgi in {61, 80, 81}:
            return ("Red",)
        if dxgi == 65:
            return ("Alpha",)
    if flags & 0x2:
        return ("Alpha",)
    return None
