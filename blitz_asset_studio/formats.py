"""Format metadata and explicit registration for prepared-file handlers."""

from dataclasses import dataclass
from pathlib import Path
import struct
from typing import Callable


TEXTURES = frozenset("dds png tga pvr tex webp jpg jpeg bmp ktx ktx2".split())
ANIMATIONS = frozenset({"anim", "animation"})
AUDIO = frozenset("bnk wem wav ogg mp3 flac opus aac m4a".split())
SCENES = frozenset({"scg", "sc2"})


def extension(name: str) -> str:
    return Path(name).suffix.removeprefix(".").casefold()


def unpacked_name(name: str) -> str:
    return name[:-5] if name.casefold().endswith(".dvpl") else name


def detect_format(header: bytes) -> str | None:
    for signature, name in (
        (b"SCPG", "scg"), (b"SFV2", "sc2"), (b"DVAF", "anim"), (b"DDS ", "dds"),
        (b"\x89PNG\r\n\x1a\n", "png"), (b"PVR\x03", "pvr"),
        (b"\x03RVP", "pvr"), (b"BKHD", "bnk"), (b"AKPK", "pck"),
        (b"OggS", "ogg"), (b"fLaC", "flac"),
        (b"\xff\xd8\xff", "jpg"),
    ):
        if header.startswith(signature):
            return name
    if header.startswith(b"RIFF"):
        # WEM can use the RIFF/WAVE container too.
        return {b"WAVE": "wave", b"WEBP": "webp"}.get(header[8:12])
    return None


@dataclass(frozen=True)
class Inspection:
    declared_format: str
    detected_format: str | None
    size: int
    version: int | None
    header_hex: str

    @property
    def format(self) -> str:
        if self.detected_format == "wave" and self.declared_format in {"wav", "wem"}:
            return self.declared_format
        return self.detected_format or self.declared_format


def inspect_file(path: Path, original_name: str | None = None) -> Inspection:
    with path.open("rb") as stream:
        header = stream.read(32)
    declared = extension(unpacked_name(original_name or path.name))
    detected = detect_format(header)
    version = None
    if detected in SCENES | {"anim"} and len(header) >= 8:
        version = struct.unpack_from("<I", header, 4)[0]
    return Inspection(declared, detected, path.stat().st_size, version, header.hex(" "))


Handler = Callable[[Path, Inspection], object]


class FormatHandlers:
    def __init__(self) -> None:
        self._handlers: dict[str, Handler] = {}

    def register(self, format_name: str, handler: Handler) -> None:
        key = format_name.casefold().removeprefix(".")
        if not key or key in self._handlers:
            raise ValueError(f"Недопустимый или повторный формат: {format_name}")
        self._handlers[key] = handler

    def dispatch(self, path: Path, inspection: Inspection) -> object:
        handler = self._handlers.get(inspection.format)
        if handler is None:
            raise ValueError(f"Обработчик формата {inspection.format or 'без расширения'} отсутствует")
        return handler(path, inspection)

