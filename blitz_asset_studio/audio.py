"""List and extract embedded Wwise media from a little-endian BNK."""

from dataclasses import dataclass
from pathlib import Path
import struct
from tempfile import TemporaryDirectory

from .unpack import input_path, output_path, prepared_copy


@dataclass(frozen=True)
class BankMedia:
    id: int
    offset: int
    length: int


def bank_media(path: Path) -> list[BankMedia]:
    size = path.stat().st_size
    with path.open("rb") as stream:
        if stream.read(4) != b"BKHD":
            raise ValueError("Сигнатура банка Wwise BKHD отсутствует")
        stream.seek(0)
        chunks = {}
        while stream.tell() < size:
            header = stream.read(8)
            if len(header) != 8:
                raise ValueError("Неполный заголовок блока BNK")
            tag, length = struct.unpack("<4sI", header)
            start = stream.tell()
            if start + length > size:
                raise ValueError(f"Блок BNK выходит за границы файла: {tag!r}")
            if tag in {b"DIDX", b"DATA"}:
                if tag in chunks:
                    raise ValueError(f"Повторный блок BNK: {tag!r}")
                chunks[tag] = (start, length)
            stream.seek(length, 1)
        if b"DIDX" not in chunks:
            return []
        index_start, index_size = chunks[b"DIDX"]
        if not index_size:
            return []
        if index_size % 12 or b"DATA" not in chunks:
            raise ValueError("В банке BNK повреждён индекс DIDX или отсутствует DATA")
        data_start, data_size = chunks[b"DATA"]
        stream.seek(index_start)
        media = []
        ids = set()
        for _ in range(index_size // 12):
            identifier, offset, length = struct.unpack("<III", stream.read(12))
            if identifier in ids or offset + length > data_size:
                raise ValueError(f"Некорректная запись BNK: {identifier}")
            ids.add(identifier)
            if length:
                media.append(BankMedia(identifier, data_start + offset, length))
        return media


def extract_bank(root: Path, source: Path, destination: Path, dvpl: Path | None, progress=None):
    source = input_path(root, source)
    target = output_path(root, destination)
    with prepared_copy(source, dvpl) as bank:
        entries = bank_media(bank)
        if not entries:
            raise ValueError("Этот банк не содержит встроенных записей DIDX/DATA")
        target.parent.mkdir(parents=True, exist_ok=True)
        with bank.open("rb") as stream, TemporaryDirectory(prefix="blitz-", dir=target.parent) as work:
            staging = Path(work) / "media"
            staging.mkdir()
            for index, entry in enumerate(entries, start=1):
                stream.seek(entry.offset)
                with (staging / f"{entry.id}.wem").open("wb") as file:
                    remaining = entry.length
                    while remaining:
                        chunk = stream.read(min(remaining, 1024 * 1024))
                        if not chunk:
                            raise ValueError(f"Неполная запись BNK: {entry.id}")
                        file.write(chunk)
                        remaining -= len(chunk)
                if progress:
                    progress(index, len(entries))
            staging.rename(target)
    return [target / f"{entry.id}.wem" for entry in entries]

