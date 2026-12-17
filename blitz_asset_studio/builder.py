"""Loopback-only catalogue of game meshes, with no user-supplied paths."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
from secrets import token_urlsafe
from threading import Lock, Thread
import webbrowser

from .catalog import scan
from .geometry import export_blend
from .korabli import Ships
from .layers import CACHE, branded_page, localize_parts, read_layers
from .pc import Catalog, WorldOfTanks
from .tank_catalog import build_tank_index
from .unpack import output_path
from .war_thunder import WarThunder

READERS = {"tanki": Catalog, "wot": WorldOfTanks, "korabli": Ships, "war_thunder": WarThunder}
GAMES = {"game": "Tanks Blitz", "wg_blitz": "WoT Blitz · WG Steam", "tanki": "Мир танков", "wot": "World of Tanks",
         "korabli": "Мир кораблей", "war_thunder": "War Thunder"}


class Builder:
    def __init__(self, roots, dvpl, blender, language):
        self.config = roots, dvpl, blender, language
        self.roots, self.dvpl, self.blender, self.language = self.config
        self.catalogs = {}
        self.lock = Lock()
        self.prefix = "/" + token_urlsafe(24) + "/"
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.http.builder = self
        self.host = "127.0.0.1:" + str(self.http.server_port)
        self.url = "http://" + self.host + self.prefix
        Thread(target=self.http.serve_forever, daemon=True).start()

    def open(self, game):
        webbrowser.open(self.url + "#" + game)

    def close(self):
        self.http.shutdown()
        self.http.server_close()

    def catalog(self, game):
        if game not in self.catalogs:
            root = Path(self.roots[game]).resolve(strict=True)
            if game in READERS:
                catalog = READERS[game](root)
                rows = [(r, bool(r.config and r.folder in catalog.available)) for r in catalog.tanks]
            else:
                catalog = scan(root)
                rows = [(r, True) for r in build_tank_index(catalog, self.dvpl)[0].models]
            self.catalogs[game] = catalog, rows
        return self.catalogs[game]

    def request(self, game, index):
        if game not in GAMES or not self.roots.get(game):
            raise ValueError("Выберите папку этой игры в настройках лаунчера")
        catalog, rows = self.catalog(game)
        if index is None:
            return [[row.name, row.nation, enabled] for row, enabled in rows]
        row, enabled = rows[int(index)]
        if not enabled:
            raise ValueError("Нет доступной геометрии")

        def export(dest):
            if game in READERS:
                catalog.export(row, self.blender, dest, use_textures=False)
            else:
                export_blend(catalog.root, Path(row.scene.path), self.dvpl, self.blender,
                             dest, structured=True, textures=False)

        output_path(catalog.root, CACHE / self.prefix.strip("/"))
        CACHE.mkdir(parents=True, exist_ok=True)
        return localize_parts(read_layers(CACHE, self.blender, export), self.language)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, code, body, mime="application/json"):
        data = body.encode("utf8")
        self.send_response(code)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; "
                         "style-src 'unsafe-inline'; connect-src 'self'; img-src data:; frame-ancestors 'none'")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        app = self.server.builder
        if self.headers.get("Host") != app.host or self.path != app.prefix:
            return self.send(404, "{}")
        page = branded_page("builder.html")
        self.send(200, page.replace("__GAMES__", json.dumps(GAMES)).replace(
            "__LANG__", json.dumps(app.language)), "text/html")

    def do_POST(self):
        app = self.server.builder
        route = re.fullmatch(r"([a-z_]+)(?:/([0-9]{1,6}))?", self.path.removeprefix(app.prefix))
        if (self.headers.get("Host") != app.host or self.headers.get("Origin") != "http://" + app.host
                or self.headers.get("X-Builder") != "1" or not self.path.startswith(app.prefix) or not route):
            return self.send(403, "{}")
        try:
            with app.lock:
                result = app.request(*route.groups())
        except Exception as exc:
            return self.send(400, json.dumps({"error": str(exc)[:280]}))
        self.send(200, json.dumps(result, ensure_ascii=False))
