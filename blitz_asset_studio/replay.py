"""Read-only experimental Tanks Blitz shot timeline. Times are replay clocks."""
import argparse
import json
import math
import struct
import zipfile


def packets(data, states=None):
    if len(data) < 12 or data[:4] != b'\x78\x56\x34\x12':
        raise ValueError("Invalid replay header")
    offset = 12 + struct.unpack_from("<I", data, 8)[0]
    while offset + 12 <= len(data):
        size, kind, clock = struct.unpack_from("<IIf", data, offset)
        offset += 12
        if offset + size > len(data) or not math.isfinite(clock):
            raise ValueError("Invalid replay packet")
        if kind == 0xffffffff:
            if offset + size != len(data):
                raise ValueError("Unexpected trailing bytes")
            return
        if kind == 32 and size in (12, 13) and states is not None:
            target, channel, length = struct.unpack_from('<IBI', data, offset)
            prefix = data[offset+9:offset+size-2]
            if channel == 1 and length == size-9 and prefix.hex() in ('a4','a540','a580','a8','a980'):
                index = struct.unpack_from('<H', data, offset+size-2)[0]
                states.append((clock, target, index, prefix.hex()))
        if kind == 8 and size >= 12:
            entity, method, length = struct.unpack_from("<III", data, offset)
            if length != size - 12:
                raise ValueError("Invalid method length")
            yield clock, entity, method, data[offset + 12:offset + size]
        offset += size
    raise ValueError("Missing replay footer")


def segment(start, velocity, gravity, end):
    result = dict(start=start, velocity=velocity, gravity=gravity, end=end)
    if end is None:
        return result
    vx, vy, vz = velocity
    speed2 = vx*vx + vz*vz
    if speed2:
        t = ((end[0]-start[0])*vx + (end[2]-start[2])*vz) / speed2
        if t > 0:
            predicted = [x + t*v for x, v in zip(start, velocity)]
            predicted[1] -= gravity*t*t/2
            result.update(flight_s=t, error=math.dist(predicted, end),
                          final_velocity=[vx, vy-gravity*t, vz])
    return result


def timeline(events, states=()):
    player = None
    shots, hits, changes, notices = {}, [], [], []
    for time, entity, method, data in events:
        match method, len(data):
            case 20, 11:
                target, action, index, source = struct.unpack('<IBHI', data)
                notices.append((time, target, index, source, action))
            case 15, 9:
                if player is None:
                    player = struct.unpack_from("<I", data)[0]
            case 35, 45:
                source, uid, tag, *values = struct.unpack_from("<IIB7f", data)
                if source != 0xffffffff:
                    shots[uid] = dict(id=uid, shooter=source, launch=time,
                                      tag=tag, segments=[])
                if uid in shots:
                    parts = shots[uid]["segments"]
                    if parts:
                        previous = parts.pop()
                        parts.append(segment(previous["start"], previous["velocity"],
                                             previous["gravity"], values[:3]))
                    parts.append(segment(values[:3], values[3:6], values[6], None))
            case 25, 16:
                uid, *end = struct.unpack("<I3f", data)
                if uid in shots:
                    shot = shots[uid]
                    shot["stop"] = time
                    part = shot["segments"].pop()
                    shot["segments"].append(segment(part["start"], part["velocity"],
                                                    part["gravity"], end))
            case 9, 21:
                source, target = struct.unpack_from("<II", data)
                if entity == target:
                    hits.append(dict(time=time, shooter=source, target=target,
                                     code=data[9], raw=data[8:].hex()))
            case 2, 7:
                hp, source, reason = struct.unpack("<hIB", data)
                changes.append(dict(time=time, shooter=source, target=entity,
                                    hp=hp, reason=reason))

    # No shot ID in the contact message. Leave ambiguous associations empty.
    for hit in hits:
        def nearby(event):
            return (event["shooter"] == hit["shooter"]
                    and event["target"] == hit["target"]
                    and abs(event["time"] - hit["time"]) < 0.1)

        hp = [change for change in changes if nearby(change)]
        hit["hp_after"] = hp[0]["hp"] if len(hp) == 1 else None
        candidates = [s for s in shots.values() if s["shooter"] == hit["shooter"]
                      and abs(s.get("stop", s["launch"]) - hit["time"]) < 0.15]
        hit["possible_shot"] = candidates[0]["id"] if len(candidates) == 1 else None
    link_states(hits, states, notices)
    return dict(possible_player=player, hits=hits, shots=list(shots.values()), changes=changes)


def link_states(hits, states, notices):
    """Keep simultaneous target updates separate from attacker-specific messages."""
    by_frame = {}
    for hit in hits:
        by_frame.setdefault((hit['time'], hit['target']), []).append(hit)
    messages = {}
    for time, target, index, source, action in notices:
        messages.setdefault((time, target, index), set()).add((source, action))
    for time, target, index, prefix in states:
        candidates = by_frame.get((time, target), [])
        if not candidates or not 31 <= index <= 44:
            continue
        matching = messages.get((time, target, index), set())
        if matching:
            candidates = [h for h in candidates if any(
                source == h['shooter'] and action in (4, 5, 10) for source, action in matching)]
        if len(candidates) == 1:
            markers = candidates[0].setdefault('states', [])
            if not any(m['index'] == index for m in markers):
                markers.append(dict(index=index, prefix=prefix, paired=bool(matching)))


def read_battle(path):
    with zipfile.ZipFile(path) as archive:
        def read(name, limit):
            if archive.getinfo(name).file_size > limit:
                raise ValueError("Replay entry too large")
            return archive.read(name)

        meta = json.loads(read("meta.json", 65536))
        if meta["version"] != "26.12.1_ruby":
            raise ValueError("Поддерживаются реплеи Tanks Blitz версии 26.12.1_ruby. Версия файла — " + str(meta["version"])[:60])
        data = read("data.replay", 32 << 20)
        states = []
        report = timeline(packets(data, states), states)
        report.update(vehicle=meta["playerVehicleName"], map=meta["mapName"])
        return report, meta, data


def inspect(path):
    return read_battle(path)[0]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("replay")
    args = parser.parse_args()
    print(json.dumps(inspect(args.replay), allow_nan=False, indent=2))
