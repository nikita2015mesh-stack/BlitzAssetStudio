import struct
import unittest

from blitz_asset_studio.replay import link_states, packets, timeline
from blitz_asset_studio.replay_armor import interior_span


class ModuleEvents(unittest.TestCase):
    def test_notice_and_state_in_either_order(self):
        def packet(kind, body):
            return struct.pack('<IIf', len(body), kind, 2.) + body

        def method(entity, key, payload):
            return packet(8, struct.pack('<III', entity, key, len(payload)) + payload)

        hit = method(5, 9, struct.pack('<II13x', 6, 5))
        notice = method(7, 20, struct.pack('<IBHI', 5, 4, 33, 6))
        update = packet(32, struct.pack('<IBIBH', 5, 1, 3, 0xa4, 33))
        for body in (hit+notice+update, update+notice+hit):
            data = struct.pack('<III', 0x12345678, 0, 0)+body+packet(0xffffffff, b'')
            states = []
            result = timeline(packets(data, states), states)
            self.assertEqual(result['hits'][0]['states'], [dict(index=33, paired=True, prefix='a4')])

    def test_ambiguous_time_and_repair_are_not_assigned(self):
        hits = [dict(time=1, target=1, shooter=i) for i in [3, 4]]
        link_states(hits, [(1, 1, 31, 'a4')], [])
        link_states(hits, [(1, 1, 31, 'a4')], [(1, 1, 31, 3, 18)])
        self.assertTrue(all('states' not in h for h in hits))
        link_states(hits, [(1, 1, 31, 'a4')], [(1, 1, 31, 4, 5)])
        self.assertNotIn('states', hits[0])
        self.assertTrue(hits[1]['states'][0]['paired'])

    def test_state_only(self):
        h = dict(time=2, target=5, shooter=7)
        link_states([h], [(2, 5, 40, 'a540'), (2, 5, 40, 'a540')], [])
        self.assertEqual(h['states'], [dict(index=40, prefix='a540', paired=False)])

    def test_chord_starts_after_screen_and_requires_evidence(self):
        first = dict(distance=1, part='hull', screen=True, mm=6)
        plates = [first, dict(first, distance=1.5, screen=False), dict(first, distance=1.501, screen=False),
                  dict(first, distance=2, part='turret_01', screen=False), dict(first, distance=4, screen=False)]
        hit = dict(code=3, hp_after=0)
        self.assertEqual(interior_span(hit, first, plates), [.5, 3])
        for h in (dict(hit, code=0), dict(hit, hp_after=None), dict(hit, code=4)):
            self.assertIsNone(interior_span(h, first, plates))
        self.assertIsNone(interior_span(hit, first, plates[:-1]))
