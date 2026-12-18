import struct
import unittest

from blitz_asset_studio.armor_model import decode_model, preview


def field(tag, data):
    size = len(data)
    length = bytes([size]) if size < 128 else bytes([128 | (size & 127), size >> 7])
    return bytes([8*tag+2]) + length + data


def vertex(x, y, z):
    return struct.pack('<BfBfBf', 13, x, 21, y, 29, z)


def triangle(kind, x=0):
    return field(1, field(1, vertex(x, 0, 0)) + field(2, vertex(x+1, 0, 0)) +
                 field(3, vertex(x, 0, 1)) + bytes([32, kind]))


def entry(name, value):
    return field(1, field(1, name.encode()) + field(2, value))


def sample():
    sub = entry('gun', field(1, triangle(31)))
    model = field(1, triangle(41)) + field(2, vertex(1, 2, 3)) + field(3, vertex(0, 1, 0)) + field(4, sub)
    return entry('turret', entry('01', model)) + field(2, triangle(1) + triangle(29, 1.5))


class ArmorModelTests(unittest.TestCase):
    def test_nested_geometry_and_offsets(self):
        turret, gun, hull = decode_model(sample())
        self.assertEqual(turret.position, (0, 1, 0))
        self.assertEqual(turret.subpart_position, (1, 2, 3))
        self.assertEqual(gun.path, ('parts', 'turret', '01', 'gun'))
        self.assertEqual(hull.triangles[1][1][0], (1.5, 0, 0))
        self.assertEqual(hull.triangles[1][0], 29)

    def test_filter(self):
        page = preview(decode_model(sample())[-1], {1:'armor_1', 29:'fuelTank'})
        self.assertIn('29 · Топливный бак', page)
        self.assertIn('1 · armor_1', page)

    def test_defaults(self):
        point = field(1, b'') + field(2, vertex(0, 1, 0)) + field(3, vertex(1, 0, 0))
        hull, = decode_model(field(2, field(1, point)))
        self.assertEqual(hull.triangles[0][1][0], (0, 0, 0))

    def test_invalid(self):
        for data in [b'', sample()[:-1], field(2, triangle(1, float('nan'))), b'\x0a\xff', b'\x00']:
            with self.assertRaises(ValueError):
                decode_model(data)
