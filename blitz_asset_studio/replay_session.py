"""Local session shared by the replay picker and the single-event CLI."""
import argparse
import json
from pathlib import Path
import tempfile
import xml.etree.ElementTree as ET
import zipfile

from .replay import read_battle
from .replay_armor import creations, exterior, load_model, poses, reconstruct, ricochet
from .unpack import output_path, prepared_copy

CACHE = Path(__file__).resolve().parents[1] / '.local' / 'replays'
NATIONS = ('ussr', 'germany', 'usa', 'china', 'france', 'uk', 'japan', 'other', 'european')
LABELS = {'R132_T100LT':'Т-100 ЛТ', 'G144_Kpz_50t':'Kpz 50 t', 'A116_XM551':'XM551 Sheridan'}
HEALTH = {
    'engineHealth': 'Двигатель', 'ammoBayHealth': 'Боеукладка', 'fuelTankHealth': 'Топливный бак',
    'leftTrackHealth': 'Левая гусеница', 'rightTrackHealth': 'Правая гусеница',
    'gunHealth': 'Орудие', 'turretRotatorHealth': 'Механизм поворота башни',
    'surveyingDeviceHealth': 'Приборы наблюдения', 'commanderHealth': 'Командир',
    'driverHealth': 'Механик-водитель', 'gunner1Health': 'Наводчик', 'gunner2Health': 'Второй наводчик',
    'loader1Health': 'Заряжающий', 'loader2Health': 'Второй заряжающий',
}


def event_list(report, player):
    shots = {s['id']: s for s in report['shots']}
    linked = set()
    rows = []
    for hit in report['hits']:
        if player not in (hit['shooter'], hit['target']):
            continue
        shot = shots.get(hit['possible_shot'])
        if shot:
            linked.add(shot['id'])
        rows.append(dict(time=hit['time'], outgoing=hit['shooter']==player, hit=hit, shot=shot))
    for uid, shot in shots.items():
        if shot['shooter'] == player and uid not in linked:
            rows.append(dict(time=shot['launch'], outgoing=True, hit=None, shot=shot))
    return sorted(rows, key=lambda row: row['time'])


def player_records(data, meta):
    ids, players = {}, set()
    for entity, descriptor, equipment, name in creations(data):
        ids[entity] = descriptor, equipment
        if descriptor == int(meta['vehicleCompDescriptor']) and name == meta['playerName'].encode():
            players.add(entity)
    if len(players) != 1:
        raise ValueError('Не удалось однозначно определить машину игрока в записи.')
    return players.pop(), ids


def render(template, data, target):
    text = Path(__file__).with_name(template).read_text(encoding='utf8')
    payload = json.dumps(data, allow_nan=False, separators=(',', ':')).replace('<', r'\u003c')
    with target.open('x', encoding='utf8') as stream:
        stream.write(text.replace('__RESULTS__', payload))
    return target


class Battle:
    def __init__(self, path, root, dvpl):
        self.root, self.dvpl = root, dvpl
        self.path = Path(path)
        try:
            report, self.meta, self.data = read_battle(self.path)
            self.player, self.ids = player_records(self.data, self.meta)
        except (zipfile.BadZipFile, KeyError, TypeError, json.JSONDecodeError) as exc:
            raise ValueError('Не удалось прочитать запись Tanks Blitz (.tbreplay).') from exc
        self.rows = event_list(report, self.player)
        CACHE.mkdir(parents=True, exist_ok=True)
        self.stage = Path(tempfile.mkdtemp(dir=CACHE))
        self.vehicles = {}
        self.models = {}
        self.pages = {}
        self.health = {}
        common = root / 'Data/XML/item_defs/vehicles/common/vehicle.xml.dvpl'
        if common.is_file():
            with prepared_copy(common, dvpl, self.stage) as tmp:
                self.health = {int(n.get('index')): HEALTH[n.tag] for n in ET.parse(tmp).iter()
                               if n.tag in HEALTH and n.get('index')}
        for nation in NATIONS:
            source = root / 'Data/XML/item_defs/vehicles' / nation / 'list.xml.dvpl'
            if not source.is_file():
                continue
            with prepared_copy(source, dvpl, self.stage) as tmp:
                for node in ET.parse(tmp).getroot():
                    if node.findtext('id'):
                        code = (int(node.findtext('id')) << 8) | (NATIONS.index(nation) << 4) | 1
                        self.vehicles[code] = nation, node.tag

    def label(self, entity):
        descriptor = self.ids.get(entity, (None,))[0]
        if descriptor not in self.vehicles:
            return f'Машина №{entity}'
        vehicle = self.vehicles[descriptor][1]
        return LABELS.get(vehicle, vehicle)

    def details(self, row):
        hit, shot = row['hit'], row['shot']
        if not hit:
            return '—', 'Нет связанного контакта', '—'
        other = hit['target'] if row['outgoing'] else hit['shooter']
        part = {0:'Ходовая', 1:'Корпус', 2:'Башня', 3:'Орудие'}.get(bytes.fromhex(hit['raw'])[2], 'Контакт')
        if hit['code'] == 0 and shot and len(shot['segments']) == 2:
            part += ' · возможный рикошет'
        return self.label(other), part, hit['hp_after'] if hit['hp_after'] is not None else '—'

    def markers(self, row):
        return [dict(marker, label=self.health[marker['index']])
                for marker in (row['hit'] or {}).get('states', []) if marker['index'] in self.health]

    def scene(self, index):
        row = self.rows[index]
        hit, shot = row['hit'], row['shot']
        entity = hit['target']
        descriptor, equipment = self.ids.get(entity, (None, None))
        if descriptor not in self.vehicles:
            raise ValueError('Для цели нет записи в каталоге клиента Tanks Blitz.')
        nation, vehicle = self.vehicles[descriptor]
        key = descriptor, equipment
        if key not in self.models:
            self.models[key] = load_model(self.root, self.dvpl, self.stage, nation, vehicle, equipment)
        model = self.models[key]
        frame = next((f for t, *f in poses(self.data, entity, model[-1]) if t == hit['time']), None)
        if not frame:
            raise ValueError('Нет данных о положении корпуса или башни к моменту контакта.')
        part = bytes.fromhex(hit['raw'])[2]
        if part > 3 or ('chassis','hull','turret_01','gun_01')[part] not in model[0]:
            raise ValueError('Для указанной детали в клиенте нет сетки брони.')
        result = reconstruct(model, hit, *frame, shot['segments'][0] if shot else None)
        if result is None:
            raise ValueError('Луч не пересекает сетку указанной детали.')
        result.update(vehicle=self.label(entity), shooter=self.label(hit['shooter']), mine=row['outgoing'],
                      markers=self.markers(row))
        if shot and len(shot['segments']) > 1:
            result['interior'] = None
        if shot and part:
            ricochet(result, shot['segments'], hit['code'])
        ref = model[0].visual
        if ref:
            visual = Path(ref)
            if visual.parts and visual.parts[0].lower() == 'tanks' and '..' not in visual.parts:
                name = str(Path(*visual.parts[1:]).with_suffix(''))
                try:
                    result['visual'] = exterior(self.root, self.dvpl, self.stage, name, model, *frame[1:])
                except (FileNotFoundError, ValueError, KeyError):
                    result['visual'] = []
                if not result['visual']:
                    del result['visual']
        return result

    def page(self, index):
        if index in self.pages:
            return self.pages[index]
        row = self.rows[index]
        target = output_path(self.root, self.stage / f'event-{index+1}.html')
        reason = 'В реплее не найден однозначно связанный контакт с танком.'
        if row['hit']:
            try:
                scene = self.scene(index)
            except (ValueError, KeyError, IndexError, FileNotFoundError, ZeroDivisionError) as exc:
                reason = f'Модель контакта недоступна. {exc}'
            else:
                self.pages[index] = render('replay_armor.html', [scene], target)
                return target
        if not row['shot']:
            raise ValueError(reason + ' Нет связанной траектории.')
        self.pages[index] = render('replay_flight.html', dict(shot=row['shot'], reason=reason), target)
        return target


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('replay', type=Path)
    parser.add_argument('--game', required=True, type=Path)
    parser.add_argument('--dvpl', required=True, type=Path)
    parser.add_argument('--event', type=int)
    args = parser.parse_args()
    battle = Battle(args.replay, args.game, args.dvpl)
    if args.event is None:
        for i, row in enumerate(battle.rows, 1):
            print(i, round(row['time'], 2), '→' if row['outgoing'] else '←', *battle.details(row),
                  ', '.join(m['label'] + ('' if m['paired'] else ' (?)') for m in battle.markers(row)))
    elif 1 <= args.event <= len(battle.rows):
        print(battle.page(args.event-1))
    else:
        parser.error('Нет события с таким номером')
