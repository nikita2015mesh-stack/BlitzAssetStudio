"""Decode the observed DAVA DVAF track layouts."""

from dataclasses import dataclass
import math
from pathlib import Path
import zlib

from .scene import _Reader


_CHANNEL_WIDTHS = {0: 3, 1: 4, 2: 1}


@dataclass(frozen=True)
class Channel:
    semantic: int
    interpolation: int
    keys: tuple[tuple[float, ...], ...]

    @property
    def ordered(self):
        return all(previous[0] <= following[0] for previous, following in zip(self.keys, self.keys[1:]))


@dataclass(frozen=True)
class Track:
    target: str
    name: str
    channels: tuple[Channel, ...]


@dataclass(frozen=True)
class Clip:
    version: int
    seconds: float
    tracks: tuple[Track, ...]
    event_count: int
    event_bytes: int


def skeletal_channels(clip, joint_ids):
    """Keep timed keys by joint and channel, with the union of their animation times."""
    by_id = {}
    timestamps = set()
    for track in clip.tracks:
        if track.target in by_id:
            raise ValueError(f"Повторный трек: {track.target}")
        channels = {}
        for channel in track.channels:
            width = _CHANNEL_WIDTHS.get(channel.semantic)
            if width is None or channel.semantic in channels:
                raise ValueError(f"Неподдерживаемый тип канала: {channel.semantic}")
            if not channel.keys:
                continue
            if not channel.ordered:
                raise ValueError(f"В треке {track.target} ключи не упорядочены по времени")
            if any(len(key) != width + 1 for key in channel.keys):
                raise ValueError(f"Неподдерживаемая размерность канала: {channel.semantic}")
            if len(channel.keys) > 1:
                timestamps.update(key[0] for key in channel.keys)
            channels[channel.semantic] = channel.keys
        by_id[track.target] = channels
    if unmatched := by_id.keys() - joint_ids:
        raise ValueError(f"Цели клипа отсутствуют в скелете: {', '.join(sorted(unmatched)[:8])}")
    return by_id, tuple(sorted(timestamps)) or (0.0,)


def _padded_string(reader):
    remaining = reader.data[reader.position:reader.position + 4096].tobytes()
    length = remaining.find(b"\0")
    if length < 0:
        raise reader.error("Отсутствует конец имени трека")
    name = reader.string(length)
    reader.take(4 - (length % 4))
    return name


def _track(reader, duration, version):
    target, name = _padded_string(reader), _padded_string(reader)
    if reader.take(4) != b"DVAT":
        raise reader.error("Ожидался блок DVAT")
    channels = []
    for _ in range(reader.count(16)):
        semantic = reader.get("B")
        reader.take(3)
        signature = reader.take(4)
        quantized_rotation = False
        if version == 1 and signature == b"DVAC":
            dimensions, interpolation, encoding = reader.get("BBH")
            if encoding:
                raise reader.error(f"Неподдерживаемая упаковка DVAC: {encoding}")
            time_code, value_code, time_size, value_size = "f", "f", 4, 4
        elif version == 2 and signature == b"ACC2":
            time_kind, value_kind, stride, interpolation = reader.get("BBBB")
            scalar = {1: ("f", 4), 2: ("e", 2)}
            quantized_rotation = value_kind == 3 and semantic == 1
            if time_kind not in scalar or not (value_kind in scalar or quantized_rotation):
                raise reader.error(f"Неподдерживаемые типы ACC2: {time_kind}/{value_kind}")
            time_code, time_size = scalar[time_kind]
            value_code, value_size = ("b", 1) if quantized_rotation else scalar[value_kind]
            dimensions, remainder = divmod(stride - time_size, value_size)
            if remainder or quantized_rotation and dimensions != 4:
                raise reader.error(f"Неизвестный шаг ACC2: {stride}")
        else:
            raise reader.error(f"Неизвестный блок канала ANIM: {bytes(signature)!r}")
        if dimensions not in range(1, 5):
            raise reader.error(f"Неподдерживаемая размерность канала: {dimensions}")
        count = reader.count(time_size + dimensions * value_size)
        keys = tuple(reader.get(f"{time_code}{dimensions}{value_code}") for _ in range(count))
        if quantized_rotation:
            normalized = []
            for time, *quaternion in keys:
                norm = math.hypot(*quaternion)
                if not norm:
                    raise reader.error("Нулевой кватернион ACC2")
                normalized.append((time, *(component / norm for component in quaternion)))
            keys = tuple(normalized)
        # A binary16 sample can round above the binary32 duration.
        tolerance = max(0.0001, duration / 2048) if time_size == 2 else 0.0001
        if any(not all(map(math.isfinite, key)) or not 0 <= key[0] <= duration + tolerance for key in keys):
            raise reader.error("Некорректное время или значение ключа DVAC")
        channels.append(Channel(semantic, interpolation, keys))
    return Track(target, name, tuple(channels))


def read_clip(path: Path) -> Clip:
    reader = _Reader(path.read_bytes())
    if reader.take(4) != b"DVAF":
        raise reader.error("Сигнатура DVAF отсутствует")
    version = reader.get("I")
    if version not in {1, 2}:
        raise reader.error(f"Неподдерживаемая версия DVAF: {version}")
    crc, payload = reader.get("II")
    if payload != len(reader.data) - 16 or zlib.crc32(reader.data[16:]) != crc:
        raise reader.error("Размер или CRC32 полезной нагрузки DVAF не совпадает")
    duration = reader.get("f")
    if not math.isfinite(duration) or duration < 0:
        raise reader.error("Некорректная длительность DVAF")
    tracks = tuple(_track(reader, duration, version) for _ in range(reader.count(16)))
    events = reader.get("I")
    return Clip(version, duration, tracks, events, len(reader.data) - reader.position)


def describe_clip(clip, include_keys=False):
    tracks = []
    for track in clip.tracks:
        channels = []
        for channel in track.channels:
            row = {"semantic": channel.semantic, "interpolation_code": channel.interpolation,
                   "key_count": len(channel.keys), "ordered": channel.ordered}
            if channel.keys:
                row["first"] = channel.keys[0]
                row["last"] = channel.keys[-1]
                if include_keys:
                    row["keys"] = channel.keys
            channels.append(row)
        tracks.append({"target": track.target, "name": track.name, "channels": channels})
    return {"version": clip.version, "seconds": clip.seconds, "tracks": tracks,
            "event_count": clip.event_count, "unparsed_event_bytes": clip.event_bytes}
