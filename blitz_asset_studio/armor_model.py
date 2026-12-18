"""Inspect a local FullVehicleModel protobuf, one BSP coordinate frame at a time."""
import argparse
from base64 import b64encode
from collections import Counter, defaultdict
from dataclasses import dataclass
import math
from pathlib import Path
import struct
from uuid import uuid4
import xml.etree.ElementTree as ET

from .layers import render_layers
from .unpack import output_path, prepared_copy

CACHE = Path(__file__).resolve().parents[1] / '.local' / 'armor-models'
LABELS = {
    'engine': 'Двигатель', 'fuelTank': 'Топливный бак', 'ammoBay': 'Боеукладка',
    'gunBreech': 'Казённик', 'turretRotator': 'Механизм поворота башни',
    'surveyingDevice': 'Приборы наблюдения', 'radio': 'Радиостанция',
    'commander': 'Командир', 'driver': 'Механик-водитель',
    'gunner_1': 'Наводчик', 'gunner_2': 'Второй наводчик',
    'radioman_1': 'Радист', 'radioman_2': 'Второй радист',
    'loader_1': 'Заряжающий', 'loader_2': 'Второй заряжающий',
}


def _integer(data, offset):
    value = 0
    for shift in range(0, 64, 7):
        if offset >= len(data):
            break
        byte = data[offset]
        offset += 1
        value |= (byte & 127) << shift
        if byte < 128:
            return value, offset
    raise ValueError('Некорректное целое protobuf')


def _fields(data):
    pos = 0
    while pos < len(data):
        tag, pos = _integer(data, pos)
        number, wire = tag >> 3, tag & 7
        if not number or wire not in (0, 1, 2, 5):
            raise ValueError('Неверное поле protobuf')
        if wire == 0:
            value, pos = _integer(data, pos)
        else:
            if wire == 2:
                size, pos = _integer(data, pos)
            else:
                size = 4 if wire == 5 else 8
            if pos + size > len(data):
                raise ValueError('Оборванное сообщение protobuf')
            value = data[pos:pos+size]
            pos += size
        yield number, wire, value


def _message(data, schema):
    result = {}
    for number, wire, value in _fields(data):
        if number in schema:
            if wire != schema[number] or number in result:
                raise ValueError('Поле не соответствует схеме ArmorViewer')
            result[number] = value
    return result


def _vertex(data):
    fields = _message(data, {1:5, 2:5, 3:5})
    point = tuple(struct.unpack('<f', fields[i])[0] if i in fields else 0. for i in (1, 2, 3))
    if not all(math.isfinite(x) for x in point):
        raise ValueError('Некорректные координаты')
    return point


def _triangles(data):
    for number, wire, raw in _fields(data):
        if number != 1:
            continue
        if wire != 2:
            raise ValueError('Ожидался Triangle')
        f = _message(raw, {1:2, 2:2, 3:2, 4:0})
        if not {1, 2, 3} <= f.keys():
            raise ValueError('Треугольник без вершин')
        yield f.get(4, 0), tuple(_vertex(f[i]) for i in (1, 2, 3))


@dataclass
class Mesh:
    path: tuple
    triangles: list
    position: tuple | None = None
    subpart_position: tuple | None = None


def _entries(data):
    for number, wire, raw in _fields(data):
        if number == 1 and wire == 2:
            entry = _message(raw, {1:2, 2:2})
            if 1 not in entry or 2 not in entry or len(entry[1]) > 256:
                raise ValueError('Неверная запись карты моделей')
            yield bytes(entry[1]).decode('utf8'), entry[2]


def _parts(data, path):
    if len(path) > 16:
        raise ValueError('Слишком много уровней деталей')
    for key, raw in _entries(data):
        fields = _message(raw, {1:2, 2:2, 3:2, 4:2})
        current = path + (key,)
        if 1 in fields:
            yield Mesh(current, list(_triangles(fields[1])),
                       _vertex(fields[3]) if 3 in fields else None,
                       _vertex(fields[2]) if 2 in fields else None)
        if 4 in fields:
            yield from _parts(fields[4], current)


def decode_model(data):
    """Preserve raw coordinates. Parent offsets have not been calibrated."""
    raw = memoryview(data)
    meshes = []
    for key, part in _entries(raw):
        meshes.extend(_parts(part, ('parts', key)))
    for number, wire, value in _fields(raw):
        if number == 2 and wire == 2:
            meshes.append(Mesh(('hull',), list(_triangles(value))))
    if not any(m.triangles for m in meshes):
        raise ValueError('В FullVehicleModel не найдены треугольники')
    return meshes


def material_kinds(root, dvpl):
    CACHE.mkdir(parents=True, exist_ok=True)
    with prepared_copy(root / 'Data/XML/material_kinds.xml.dvpl', dvpl, CACHE) as path:
        return {int(k.findtext('id')): k.findtext('desc') for k in ET.parse(path).findall('kind')}


def preview(mesh, kinds):
    groups = defaultdict(bytearray)
    for kind, triangle in mesh.triangles:
        for point in triangle:
            groups[kind].extend(struct.pack('<3f', *point))
    layers = []
    for kind, vertices in sorted(groups.items()):
        name = kinds.get(kind, 'Неизвестный материал')
        indices = b''.join(struct.pack('<I', i) for i in range(len(vertices)//12))
        layers.append([f'{kind} · {LABELS.get(name, name)}', b64encode(vertices).decode(),
                       b64encode(indices).decode(), name in LABELS, False])
    return render_layers('Локальные координаты · ' + ' / '.join(mesh.path), layers, 'ru')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('model', type=Path)
    parser.add_argument('--game', type=Path, required=True)
    parser.add_argument('--dvpl', type=Path, required=True)
    parser.add_argument('--view', type=int, help='Номер сетки для локального 3D-просмотра')
    args = parser.parse_args()
    if args.model.stat().st_size > 16 << 20:
        parser.error('Размер файла превышает 16 МиБ')
    try:
        meshes = decode_model(args.model.read_bytes())
        kinds = material_kinds(args.game, args.dvpl)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    for index, mesh in enumerate(meshes, 1):
        print(index, mesh.path, 'position', mesh.position, 'subPartPosition', mesh.subpart_position)
        for kind, count in Counter(k for k, _ in mesh.triangles).items():
            print(' ', kind, kinds.get(kind, '?'), count)
    if args.view is not None:
        if not 1 <= args.view <= len(meshes) or not meshes[args.view-1].triangles:
            parser.error('Выберите непустую сетку из списка')
        target = output_path(args.game, CACHE / (uuid4().hex + '.html'))
        with target.open('x', encoding='utf8') as stream:
            stream.write(preview(meshes[args.view-1], kinds))
        print(target)


if __name__ == '__main__':
    main()
