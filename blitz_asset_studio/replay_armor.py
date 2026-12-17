"""Experimental XM551 contact reconstruction. Model axes: right, forward, up."""
import argparse
import json
import math
from pathlib import Path
import struct
import xml.etree.ElementTree as ET
import zipfile

from .replay import inspect
from .scene import read_geometry_records
from .scene_model import load_scene, resource_id
from .unpack import output_path, prepared_copy
from .vehicle import _read_yaml


def add(a, b):
    return [x+y for x, y in zip(a, b)]


def sub(a, b):
    return [x-y for x, y in zip(a, b)]


def mul(a, k):
    return [x*k for x in a]


def dot(a, b):
    return sum(x*y for x, y in zip(a, b))


def cross(a, b):
    x, y, z = a
    u, v, w = b
    return [y*w-z*v, z*u-x*w, x*v-y*u]


def unit(a):
    return mul(a, 1/math.hypot(*a))


def rotate(point, i, j, angle):
    result = list(point)
    c, s = math.cos(angle), math.sin(angle)
    result[i], result[j] = c*point[i]-s*point[j], s*point[i]+c*point[j]
    return result


def world_vector(v, angles):
    yaw, pitch, roll = angles
    p = rotate(rotate(rotate(v, 0, 2, roll), 1, 2, -pitch), 0, 1, -yaw)
    return [p[0], p[2], p[1]]


def intersection(origin, direction, triangle):
    a, b, c = triangle
    edge, side = sub(b, a), sub(c, a)
    p = cross(direction, side)
    det = dot(edge, p)
    if abs(det) < 1e-9:
        return None
    delta = sub(origin, a)
    q = cross(delta, edge)
    u, v = dot(delta, p)/det, dot(direction, q)/det
    if min(u, v, 1-u-v) < -1e-7:
        return None
    normal = unit(cross(edge, side))
    if dot(normal, direction) > 0:
        normal = mul(normal, -1)
    return dot(side, q)/det, normal


class Meshes(dict):
    hull = (0, 0, 0)
    visual = None
    parts = None


def load_model(root, dvpl, stage, nation='usa', vehicle='A116_XM551', equipment=None):
    def read(name, parser):
        with prepared_copy(root / 'Data' / (name+'.dvpl'), dvpl, stage) as path:
            return parser(path)

    xml = read(f'XML/item_defs/vehicles/{nation}/{vehicle}.xml', ET.parse)
    params = read(f'3d/Tanks/Parameters/{nation}/{vehicle}.yaml', _read_yaml)
    name = f'3d/Tanks/CollisionMeshes/{nation}-{vehicle}'
    scene = read(name+'.sc2', load_scene)
    groups = {resource_id(g['#id']): g for g in read(name+'.scg', read_geometry_records)
              if g.get('##name') == 'PolygonGroup'}

    def select(parent, group, index):
        options = parent.findall(group+'/*')
        if not equipment or len(options) == 1:
            return options[0]
        ids = read(f'XML/item_defs/vehicles/{nation}/components/{group.rstrip("0")}.xml', ET.parse)
        for option in options:
            if ids.findtext('ids/'+option.tag, '').strip() == str(equipment[index]):
                return option
        raise ValueError(f'Не определена комплектация {vehicle} ({group})')

    chassis = select(xml, 'chassis', 0)
    turret = select(xml, 'turrets0', 1)
    gun = select(turret, 'guns', 2)
    def part(node, default):
        path = node.findtext('hitTester/collisionModel') or node.findtext('models/undamaged')
        return Path(path.strip()).stem.lower() if path else default
    aliases = {'hull':'hull', part(turret, 'turret_01'):'turret_01', part(gun, 'gun_01'):'gun_01'}
    parts = {'hull': xml.find('hull'), 'turret_01': turret, 'gun_01': gun}
    meshes = Meshes()
    for entity in scene.entities:
        key = aliases.get(entity.name.lower())
        if not key or not entity.batches:
            continue
        g = groups[entity.batches[0].geometry]
        if g['vertexFormat'] != 519 or g['indexFormat'] != 0:
            raise ValueError('Unknown collision mesh format')
        vertices = list(struct.iter_unpack('<3f16xf', g['vertices']))
        triangles = []
        for face in struct.iter_unpack('<3H', g['indices']):
            material = int(vertices[face[0]][3])
            armor = parts[key].find(f'armor/armor_{material}')
            triangles.append(([vertices[i][:3] for i in face], material,
                              float(armor.text) if armor is not None else None,
                              armor is not None and float(armor.findtext('vehicleDamageFactor', '1')) == 0))
        bounds = [json.loads(params['collision', entity.name.lower(), 'bbox', k]) for k in ('min', 'max')]
        meshes[key] = triangles, bounds

    for source, key in [('chassis', 'chassis'), *aliases.items()]:
        if key not in meshes and ('collision', source, 'bbox', 'min') in params:
            meshes[key] = [], [json.loads(params['collision', source, 'bbox', k])
                               for k in ('min', 'max')]

    def offset(text):
        x, y, z = map(float, text.split())
        return [x, z, y]
    hull = offset(chassis.findtext('hullPosition', '0 0 0'))
    pivot = add(hull, offset(xml.findtext('hull/turretPositions/turret')))
    if equipment:
        from .vehicle import _scalar
        meshes.visual = _scalar(params.get(('resourcesPath', 'blitzModelPath')))
        meshes.parts = aliases
        meshes.hull = hull
    return meshes, pivot, offset(turret.findtext('gunPosition')), tuple(map(float, gun.findtext('pitchLimits', '-20 8').split()))


def poses(data, target, limits=(-20, 8)):
    offset = 12 + struct.unpack_from('<I', data, 8)[0]
    pose = aim = None
    while offset < len(data):
        size, kind, clock = struct.unpack_from('<IIf', data, offset)
        offset += 12
        if size >= 4 and struct.unpack_from('<I', data, offset)[0] == target:
            if (kind == 5 and size >= 63 and data[offset+4:offset+6] == b'\x02\x00'
                    and data[offset+47] == 2 and data[offset+50] == 3):
                pose = struct.unpack_from('<6f', data, offset+14)
                aim = struct.unpack_from('<H', data, offset+48)[0]
            if kind == 10 and size == 49:
                pose = struct.unpack_from('<3f12x3f', data, offset+12)
            if kind == 7 and size == 14 and struct.unpack_from('<II', data, offset+4) == (2, 2):
                aim = struct.unpack_from('<H', data, offset+12)[0]
            if kind == 8 and size == 33 and data[offset+4] == 9 and pose and aim is not None:
                yield clock, pose, (aim >> 6)*math.pi/512-math.pi, math.radians(-limits[0]-(limits[1]-limits[0])*(aim & 63)/63)
        offset += size


def decode(bounds, encoded):
    return [lo+(hi-lo)*value/255 for lo, hi, value in zip(*bounds, encoded)]


def interior_span(hit, first, contacts):
    """Hypothetical straight chord, not a reported travel distance."""
    if hit.get('code') != 3 or hit.get('hp_after') is None or first.get('bounds_only'):
        return None
    plates = [c for c in contacts if c['part'] in ('hull', 'turret_01')
              and not c['screen'] and c['mm'] and c['distance'] >= first['distance']-.001]
    if not plates:
        return None
    entry = plates[0]
    for other in plates[1:]:
        if other['part'] == entry['part'] and other['distance'] > entry['distance']+.01:
            return [entry['distance']-first['distance'], other['distance']-first['distance']]
    return None


def reconstruct(model, hit, pose, yaw, elevation, shot):
    meshes, pivot, mount, _ = model
    raw = bytes.fromhex(hit['raw'])
    key = {0:'chassis', 1:'hull', 2:'turret_01', 3:'gun_01'}[raw[2]]

    def place(part, point):
        if part == 'hull':
            return add(point, getattr(meshes, 'hull', (0,0,0)))
        if part == 'chassis':
            return list(point)
        if part == 'gun_01':
            point = add(mount, rotate(point, 1, 2, elevation))
        return add(pivot, rotate(point, 0, 1, -yaw))

    def local(data):
        x, y, z = data
        return place(key, decode(meshes[key][1], (x, z, y)))

    origin = local(raw[3:6])
    direction = unit(sub(local(raw[6:9]), origin))
    faces, contacts = [], []
    for part, (triangles, _) in meshes.items():
        for points, material, mm, screen in triangles:
            tri = [place(part, p) for p in points]
            index = len(faces)
            faces.append([tri, part, mm, screen])
            result = intersection(origin, direction, tri)
            if result:
                distance, normal = result
                cosine = min(1, -dot(normal, direction))
                contacts.append(dict(index=index, part=part, material=material, mm=mm,
                                     screen=screen, distance=distance, normal=normal,
                                     angle=math.degrees(math.acos(cosine)), los=mm/cosine if mm is not None else None))
    contacts.sort(key=lambda c: c['distance'])
    near = [c for c in contacts if c['part'] == key]
    if not near:
        # A part can have a bounding box but no intersected collision triangles.
        near = [dict(index=-1, part=key, distance=0, normal=[0,0,0], screen=False,
                     bounds_only=True)]
        contacts = near
    first = min(near, key=lambda c: abs(c['distance']))
    point = add(origin, mul(direction, first['distance']))
    world = add(pose[:3], world_vector(point, pose[3:]))
    result = dict(time=hit['time'], hp=hit['hp_after'], pose=pose, yaw=yaw, elevation=elevation,
                  interior=interior_span(hit, first, contacts),
                  point=point, direction=direction, faces=faces, first=first, world=world,
                  contacts=[c for c in contacts if -.01 <= c['distance']-first['distance'] <= .8])
    if shot and 'final_velocity' in shot:
        velocity = unit(shot['final_velocity'])
        cosine = dot(world_vector(direction, pose[3:]), velocity)
        delta = sub(shot['end'], world)
        offset = sub(delta, mul(velocity, dot(delta, velocity)))
        # Express the independent tangent in the same body frame as the contact.
        axes = [world_vector(axis, pose[3:]) for axis in ((1,0,0), (0,1,0), (0,0,1))]
        result.update(error=math.hypot(*offset),
                      deviation=math.degrees(math.acos(max(-1, min(1, cosine)))),
                      tangent=[dot(velocity, axis) for axis in axes],
                      nearest=add(point, [dot(offset, axis) for axis in axes]))
    return result


def analyze(path, model):
    report = inspect(path)
    if report['vehicle'] != 'A116_XM551':
        raise ValueError('Only A116_XM551 is calibrated')
    target = report['possible_player']
    with zipfile.ZipFile(path) as archive:
        frames = {t: frame for t, *frame in poses(archive.read('data.replay'), target)}
    shots = {s['id']: s['segments'][0] for s in report['shots']}
    results = []
    for hit in report['hits']:
        if hit['target'] == target and hit['time'] in frames and bytes.fromhex(hit['raw'])[2] in (1,2,3):
            result = reconstruct(model, hit, *frames[hit['time']], shots.get(hit['possible_shot']))
            if result:
                results.append(result)
    return results


# Compact descriptors verified against the national vehicle lists of 26.12.1.
TARGETS = {
    0x5f01: ('ussr', 'R132_T100LT', 'USSR/R132_VNII_100LT', 'Т-100 ЛТ'),
    0x5b11: ('germany', 'G144_Kpz_50t', 'German/G144_Kpz_50t', 'Kpz 50 t'),
}


def creations(data):
    """Read vehicle creation records, skipping the variable length player name."""
    offset = 12 + struct.unpack_from('<I', data, 8)[0]
    while offset < len(data):
        size, kind, _ = struct.unpack_from('<IIf', data, offset)
        offset += 12
        if kind == 5 and size >= 66 and data[offset+4:offset+6] == b'\x02\x00':
            start = offset + 63 + data[offset+62]
            if start+16 <= offset+size and data[start] == 15:
                entity = struct.unpack_from('<I', data, offset)[0]
                descriptor, chassis, turret, gun = struct.unpack_from('<HH6xHH', data, start+1)
                yield entity, descriptor, (chassis, turret, gun), data[offset+63:start]
        offset += size


def descriptors(data):
    return {entity: descriptor for entity, descriptor, _, _ in creations(data)}


def exterior(root, dvpl, stage, name, model, yaw, elevation):
    _, pivot, mount, _ = model
    base = root / 'Data/3d/Tanks' / name
    with prepared_copy(base.with_suffix('.sc2.dvpl'), dvpl, stage) as path:
        scene = load_scene(path)
    with prepared_copy(base.with_suffix('.scg.dvpl'), dvpl, stage) as path:
        groups = {resource_id(g['#id']): g for g in read_geometry_records(path)
                  if g.get('##name') == 'PolygonGroup'}
    result = []
    for entity in scene.entities:
        part = entity.name.split('_')[0]
        if part in ('gun', 'turret') and model[0].parts:
            if entity.name.removesuffix('_mask').lower() not in model[0].parts:
                continue
        if part not in ('turret', 'gun', 'hull', 'chassis') or 'crash' in entity.name:
            continue
        for batch in entity.batches:
            if batch.lod != 0:
                continue
            group = groups[batch.geometry]
            data = group['vertices']
            stride = len(data)//group['vertexCount']
            points = []
            for i in range(0, len(data), stride):
                p = struct.unpack_from('<3f', data, i)
                if part in ('gun', 'turret'):
                    p = sub(p, pivot)
                    if part == 'gun':
                        p = add(mount, rotate(sub(p, mount), 1, 2, elevation))
                    p = add(pivot, rotate(p, 0, 1, -yaw))
                points.append([round(x, 5) for x in p])
            fmt = '<I' if group['indexFormat'] else '<H'
            result.append((part, points, [i for i, in struct.iter_unpack(fmt, group['indices'])]))
    return result


def ricochet(result, segments, code):
    if code != 0 or len(segments) != 2 or 'tangent' not in result:
        return
    before, after = segments
    if math.dist(before['end'], after['start']) > .01:
        return
    axes = [world_vector(axis, result['pose'][3:]) for axis in ((1,0,0), (0,1,0), (0,0,1))]
    outgoing = [dot(unit(after['velocity']), axis) for axis in axes]
    incoming = result['tangent']
    normal = result['first']['normal']
    if dot(incoming, normal) >= 0 or dot(outgoing, normal) <= 0:
        return
    mirror = sub(incoming, mul(normal, 2*dot(incoming, normal)))
    result.update(outgoing=outgoing, bend=angle_between(incoming, outgoing),
                  mirror_error=angle_between(mirror, outgoing),
                  join_error=math.dist(before['end'], result['world']))
    result['contacts'] = [result['first']]


def angle_between(a, b):
    return math.degrees(math.acos(max(-1, min(1, dot(a, b)))))


def outgoing_hits(path, root, dvpl, stage):
    report = inspect(path)
    if report['vehicle'] != 'A116_XM551':
        raise ValueError('Only XM551 shots supported')
    with zipfile.ZipFile(path) as archive:
        data = archive.read('data.replay')
    ids = descriptors(data)
    player = report['possible_player']
    if ids.get(player) != 0x4f21:
        raise ValueError('Player descriptor mismatch')
    shots = {s['id']: s for s in report['shots'] if s['shooter'] == player}
    results = []
    for hit in report['hits']:
        descriptor = ids.get(hit['target'])
        shot = shots.get(hit['possible_shot'])
        if hit['shooter'] != player or descriptor not in TARGETS or not shot:
            continue
        nation, vehicle, visual, label = TARGETS[descriptor]
        model = load_model(root, dvpl, stage, nation, vehicle)
        frame = next((f for t, *f in poses(data, hit['target'], model[-1]) if t == hit['time']), None)
        if not frame or bytes.fromhex(hit['raw'])[2] > 3:
            continue
        result = reconstruct(model, hit, *frame, shot['segments'][0])
        if not result:
            continue
        result.update(vehicle=label, code=hit['code'], visual=exterior(root, dvpl, stage, visual, model, *frame[1:]))
        if result['first']['part'] != 'chassis':
            ricochet(result, shot['segments'], hit['code'])
        results.append(result)
    shown = {hit['possible_shot'] for hit in report['hits'] if hit['shooter'] == player}
    for result in results:
        result['unmatched'] = [s['launch'] for uid, s in shots.items() if uid not in shown]
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--outgoing', action='store_true')
    parser.add_argument('replay', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--game', required=True, type=Path)
    parser.add_argument('--dvpl', required=True, type=Path)
    args = parser.parse_args()
    target = output_path(args.game, args.output)
    if target.suffix.lower() != '.html':
        parser.error('Expected .html')
    if args.outgoing:
        results = outgoing_hits(args.replay, args.game, args.dvpl, target.parent)
    else:
        results = analyze(args.replay, load_model(args.game, args.dvpl, target.parent))
    if not results:
        parser.error('No supported hits')
    template = Path(__file__).with_suffix('.html').read_text(encoding='utf8')
    data = json.dumps(results, allow_nan=False, separators=(',', ':'))
    with target.open('x', encoding='utf8') as stream:
        stream.write(template.replace('__RESULTS__', data))


if __name__ == '__main__':
    main()
