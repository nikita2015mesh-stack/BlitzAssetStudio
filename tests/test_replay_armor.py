import math
import struct
import unittest

from blitz_asset_studio.replay_armor import decode, intersection, poses, world_vector


class ArmorTests(unittest.TestCase):
    def test_bounds(self):
        self.assertEqual(decode(([-1, 0, 1], [1, 2, 4]), (0, 255, 85)), [-1, 2, 2])

    def test_oblique_hit(self):
        triangle = [[0, 0, 0], [1, 0, 0], [0, 1, 0]]
        d = math.sqrt(.5)
        t, normal = intersection([-.8, .2, 1], [d, 0, -d], triangle)
        self.assertAlmostEqual(t, math.sqrt(2))
        self.assertEqual(normal, [0, 0, 1])
        self.assertIsNone(intersection([2, 2, 1], [0, 0, -1], triangle))
        self.assertIsNone(intersection([0, 0, 1], [1, 0, 0], triangle))

    def test_pose_before_contact(self):
        def packet(k, data):
            return struct.pack('<IIf', len(data), k, 1.) + data
        pose = packet(10, struct.pack('<I8x3f12x3fB', 5, 1, 2, 3, 0, 0, 0, 1))
        aim = packet(7, struct.pack('<IIIH', 5, 2, 2, 32768))
        hit = packet(8, struct.pack('<III21x', 5, 9, 21))
        data = bytes(12)+hit+pose+aim+hit
        self.assertEqual(list(poses(data, 5)), [(1., (1, 2, 3, 0, 0, 0), 0., math.radians(20))])
        self.assertEqual(list(poses(data, 6)), [])

    def test_world_axes(self):
        self.assertEqual(world_vector([1, 2, 3], (0, 0, 0)), [1, 3, 2])
        self.assertAlmostEqual(world_vector([0, 1, 0], (math.pi/2, 0, 0))[0], 1)

class OutgoingTests(unittest.TestCase):
    def test_creation_descriptor(self):
        from blitz_asset_studio.replay_armor import descriptors
        record = struct.pack('<IH56xB', 123, 2, 3) + b'abc' + struct.pack('<BH13x', 15, 0x5f01)
        packet = struct.pack('<IIf', len(record), 5, 0) + record
        self.assertEqual(descriptors(bytes(12)+packet), {123:0x5f01})
        self.assertEqual(descriptors(bytes(12)+packet[:-16]+bytes(16)), {})

    def test_reflection_requires_outgoing_segment_and_code(self):
        from blitz_asset_studio.replay_armor import ricochet
        result = dict(pose=[0]*6, tangent=[.8, 0, -.6], world=[0]*3,
                      first=dict(normal=[0, 0, 1]))
        segments = [dict(end=[0]*3), dict(start=[0]*3, velocity=[8, 6, 0])]
        ricochet(result, segments, 3)
        ricochet(result, segments[:1], 0)
        self.assertNotIn('outgoing', result)
        ricochet(result, segments, 0)
        self.assertAlmostEqual(result['mirror_error'], 0)
        self.assertAlmostEqual(result['bend'], 73.739795, places=5)

    def test_track_bbox_is_not_an_armor_plate(self):
        from blitz_asset_studio.replay_armor import reconstruct
        model = ({'chassis': ([], [[-1]*3, [1]*3])}, [0]*3, [0]*3, (-15, 5))
        hit = dict(raw='01040000e4d71bd8c80c480201', time=1, hp_after=1164)
        result = reconstruct(model, hit, [0]*6, 0, 0, None)
        self.assertEqual(result['first']['part'], 'chassis')
        self.assertNotIn('angle', result['first'])
