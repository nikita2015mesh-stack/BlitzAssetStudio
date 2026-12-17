import json
from http.client import HTTPConnection
from types import SimpleNamespace
import unittest

from blitz_asset_studio.builder import Builder, GAMES


class BuilderTests(unittest.TestCase):
    def setUp(self):
        self.app = Builder(dict.fromkeys(GAMES, "local"), None, None, "ru")
        self.addCleanup(self.app.close)

    def call(self, endpoint="", origin=None, method="POST"):
        conn = HTTPConnection(self.app.host, timeout=5)
        try:
            conn.request(method, self.app.prefix + endpoint, headers={
                "Origin": origin or "http://" + self.app.host, "X-Builder": "1"})
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()

    def test_catalogue_and_scope(self):
        status, page = self.call(method="GET")
        self.assertEqual(status, 200)
        for key in GAMES:
            self.assertIn(key.encode(), page)
            row = SimpleNamespace(name="Demo", nation="uk")
            self.app.catalogs[key] = None, [(row, False)]
            status, body = self.call(key)
            self.assertEqual((status, json.loads(body)), (200, [["Demo", "uk", False]]))
            self.assertEqual(self.call(key + "/0")[0], 400)
        self.assertEqual(self.call("game", origin="https://example.org")[0], 403)
        self.assertEqual(self.call("game/../example")[0], 403)
