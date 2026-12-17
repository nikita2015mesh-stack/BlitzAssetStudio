import json
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile

from blitz_asset_studio import replay_session as session
from blitz_asset_studio.replay_armor import poses


def packet(kind, body):
    return struct.pack('<IIf', len(body), kind, 2.5) + body


def creation(entity=4, name=b'owner'):
    data = bytearray(struct.pack('<IH56xB', entity, 2, len(name)))
    data[47:51] = struct.pack('<BHB', 2, 32768, 3)
    return packet(5, data + name + struct.pack('<BHH6xHHx', 15, 0x4f21, 12, 21, 34))


class ReplaySessionTests(unittest.TestCase):
    def setUp(self):
        self.meta = dict(playerName='owner', vehicleCompDescriptor=0x4f21,
                         version='26.12.1_ruby', playerVehicleName='A116_XM551', mapName='plant')
        self.header = struct.pack('<III', 0x12345678, 0, 0)

    def test_owner_without_reload_event(self):
        data = self.header + creation(1, b'other') + creation()
        player, ids = session.player_records(data, self.meta)
        self.assertEqual(player, 4)
        self.assertEqual(ids[player], (0x4f21, (12, 21, 34)))
        with self.assertRaises(ValueError):
            session.player_records(data + creation(3), self.meta)

    def test_starting_aim_without_updates(self):
        hit = packet(8, struct.pack('<III21x', 4, 9, 21))
        t, pose, yaw, elevation = next(poses(self.header + creation() + hit, 4))
        self.assertEqual((t, yaw), (2.5, 0))

    def test_directions_unmatched_and_no_duplicate(self):
        shots = [dict(id=i, shooter=who, launch=i) for i, who in [(1,4), (2,4), (3,7)]]
        hits = [dict(shooter=4, target=7, time=1.1, possible_shot=1),
                dict(shooter=7, target=4, time=3.1, possible_shot=3),
                dict(shooter=7, target=8, time=4, possible_shot=None)]
        rows = session.event_list(dict(hits=hits, shots=shots), 4)
        self.assertEqual([r['outgoing'] for r in rows], [True, True, False])
        self.assertEqual([r['time'] for r in rows], [1.1, 2, 3.1])
        self.assertIsNone(rows[1]['hit'])

    def test_read_only_and_cached_flight(self):
        Path('.local').mkdir(exist_ok=True)
        with TemporaryDirectory(dir='.local') as tmp:
            root = Path(tmp).resolve()
            source = root / 'sample.tbreplay'
            body = struct.pack('<IIB7f8x', 4, 7, 1, 0, 0, 0, 10, 0, 0, 6)
            shot = packet(8, struct.pack('<III', 8, 35, len(body))+body)
            with zipfile.ZipFile(source, 'w') as archive:
                archive.writestr('meta.json', json.dumps(self.meta))
                archive.writestr('data.replay', self.header + creation() + shot + packet(0xffffffff, b''))
            original = source.read_bytes()
            with patch.object(session, 'CACHE', root/'cache'):
                battle = session.Battle(source, root/'game', None)
                page = battle.page(0)
                self.assertEqual(page, battle.page(0))
                self.assertIn('const {shot,reason}', page.read_text(encoding='utf8'))
                self.assertEqual(original, source.read_bytes())
                with self.assertRaises(FileExistsError):
                    session.render('replay_flight.html', {}, page)

    def test_safe_script_payload(self):
        Path('.local').mkdir(exist_ok=True)
        with TemporaryDirectory(dir='.local') as tmp:
            page = session.render('replay_flight.html', {'reason':'</script><script>'}, Path(tmp)/'test.html')
            self.assertNotIn('</script><script>', page.read_text(encoding='utf8'))
