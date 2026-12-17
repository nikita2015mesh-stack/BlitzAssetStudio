import struct
import unittest

from blitz_asset_studio.replay import packets, timeline


class ReplayTests(unittest.TestCase):
    def test_packet_bounds(self):
        header = struct.pack("<III", 0x12345678, 42, 0)
        packet = struct.pack("<IIfIII", 13, 8, 2.5, 6, 9, 1) + b"x"
        footer = struct.pack("<IIf", 0, 0xffffffff, 0)
        self.assertEqual(list(packets(header + packet + footer)), [(2.5, 6, 9, b"x")])
        for bad in [header + packet, header + packet[:-1], header + packet + footer + b"x"]:
            with self.assertRaises(ValueError):
                list(packets(bad))

    def test_two_segments(self):
        first = struct.pack("<IIB7f8x", 5, 7, 1, 0, 0, 0, 10, 0, 0, 6)
        second = struct.pack("<IIB7f8x", 0xffffffff, 7, 1, 10, -3, 0, 0, 5, 10, 6)
        report = timeline([(1, 8, 35, first), (2, 8, 35, second),
                           (2, 8, 25, struct.pack("<I3f", 7, 10, -1, 10)),
                           (2, 6, 9, struct.pack("<II13x", 5, 6))])
        self.assertEqual([p["error"] for p in report["shots"][0]["segments"]], [0, 0])
        self.assertEqual(report["hits"][0]["possible_shot"], 7)
        self.assertIsNone(report["hits"][0]["hp_after"])

    def test_hp_requires_same_pair(self):
        hit = struct.pack("<IIxB11x", 5, 6, 3)
        hp = struct.pack("<hIB", 222, 5, 0)
        events = [(1, 6, 9, hit), (1, 7, 2, hp), (2, 6, 2, hp)]
        self.assertIsNone(timeline(events)["hits"][0]["hp_after"])
        events.append((1, 6, 2, hp))
        self.assertEqual(timeline(events)["hits"][0]["hp_after"], 222)
