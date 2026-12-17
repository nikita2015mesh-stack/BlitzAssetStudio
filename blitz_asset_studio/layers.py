"""Offline geometry viewer. Only freshly exported local scenes are opened."""
from html import escape
from base64 import b64encode
import json
import re
from collections import Counter
from .i18n import translate, LANGUAGES
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from uuid import uuid4
import webbrowser

from .unpack import output_path

CACHE = Path(__file__).resolve().parents[1] / ".local" / "layers"


SECTIONS = {"bow": "Нос", "stern": "Корма", "midfront": "Передняя секция", "midback": "Задняя секция"}
PARTS = {
    "jerrycan": "Канистра", "jerrycans": "Канистра", "fuelcan": "Канистра",
    "canister": "Канистра", "kanistra": "Канистра", "canisters": "Канистра",
    "crate": "Ящик", "toolbox": "Ящик", "oildrum": "Бочка", "fueldrum": "Бочка",
    "luggage": "Багаж", "backpack": "Багаж", "suitcase": "Багаж",
    "steeringwheel": "Рулевое колесо", "dashboard": "Панель приборов",
    "instrumentpanel": "Панель приборов", "enginecover": "Крышка двигателя",
    "engineblock": "Двигатель", "enginemesh": "Двигатель", "engineroom": "Внутренние детали",
    "driverseat": "Сиденье", "passengerseat": "Сиденье", "seats": "Сиденье",
    "deck": "Палуба", "superstructure": "Надстройка", "mast": "Мачта",
    "propeller": "Винт", "rudder": "Руль", "framing": "Каркас", "decor": "Декор",
    "antenna": "Антенна", "seat": "Сиденье", "flap": "Закрылок", "aileron": "Элерон",
    "tail": "Хвост", "fuselage": "Фюзеляж", "body": "Корпус",
    "engine": "Двигатель", "motor": "Двигатель", "gearbox": "Трансмиссия",
    "transmission": "Трансмиссия", "cockpit": "Кабина", "cabin": "Кабина",
    "interior": "Внутренние детали", "tracklink": "Трак", "track": "Гусеница",
    "tracks": "Гусеница", "wheel": "Колесо", "wheels": "Колесо",
    "suspension": "Подвеска", "chassis": "Ходовая", "hull": "Корпус",
    "turret": "Башня", "wing": "Крыло", "bow": "Нос", "stern": "Корма",
    "midfront": "Средняя секция", "midback": "Средняя секция",
}
ACCESSORIES = {"Канистра", "Ящик", "Бочка", "Багаж", "Декор"}
INTERIOR = {"Рулевое колесо", "Панель приборов","Двигатель", "Трансмиссия", "Кабина", "Сиденье", "Внутренние детали"}


def part_info(raw):
    name = raw.casefold().split(".dynmodel ")[-1].replace("track_link", "tracklink")
    prefix, _, node = name.rpartition(".geometry ")
    for pair in ("jerry can", "fuel can", "tool box", "oil drum", "fuel drum", "engine cover",
                 "steering wheel", "instrument panel", "engine room", "gear box"):
        node = re.sub(r"(?<![a-z])" + pair.replace(" ", r"[_ .-]+") + r"(?![a-z])", pair.replace(" ", ""), node)
    tokens = set(re.findall("[a-z]+", node))
    if tokens.intersection({"exhaust", "smoke", "flame", "effect", "grille", "hood", "vent"}):
        tokens.difference_update({"engine", "motor"})
    section = SECTIONS.get(prefix.rsplit("_", 1)[-1], "")
    side = "Слева" if tokens & {"l", "left"} else "Справа" if tokens & {"r", "right"} else ""
    if re.fullmatch(r"gear_[lrc](?:[._0-9]*)", node):
        return "Шасси", side
    if node == "fuse" and ".dynmodel " in raw.casefold():
        return "Фюзеляж", ""
    label = next((title for key, title in PARTS.items() if key in tokens), "Группа геометрии")
    return label, section or side


def part_label(raw):
    return part_info(raw)[0]


def localize_parts(payload, locale):
    parts = [(part_info(item[0]), item) for item in payload]
    parts.sort(key=lambda pair: pair[0][0] not in ("Корпус", "Фюзеляж"))
    totals = Counter(info for info, item in parts)
    counts = Counter()
    for info, item in parts:
        label, detail = info
        counts[info] += 1
        item[0] = " · ".join(translate(value, locale) for value in info if value)
        if totals[info] > 1:
            item[0] += f" {counts[info]}"
        item.extend((label in INTERIOR, label in ACCESSORIES))
    return [item for info, item in parts]


def read_layers(folder, blender, export):
    with TemporaryDirectory(dir=folder) as tmp:
        scene = Path(tmp) / "preview.blend"
        export(scene)
        data = Path(tmp) / "layers.json"
        script = Path(__file__).with_name("blender_layers.py")
        result = subprocess.run([blender, "-b", "--factory-startup", "--disable-autoexec", scene,
                                 "--python-exit-code", "1", "--python", script, "--", data],
                                capture_output=True, timeout=180, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if result.returncode or not data.is_file():
            raise ValueError("Не удалось получить слои модели")
        payload = json.loads(data.read_text("utf8"))
        if not payload:
            raise ValueError("Нет видимых частей модели")
        return payload


def branded_page(filename):
    page = Path(__file__).with_name(filename).read_text("utf8")
    icon = b64encode(Path(__file__).with_name("studio.png").read_bytes()).decode("ascii")
    return page.replace("<title>", f'<link rel="icon" href="data:image/png;base64,{icon}"><title>', 1)


def make_view(root, blender, name, export, language="ru", *, profile=None):
    target = output_path(root, CACHE / (uuid4().hex + ".html"))
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = read_layers(target.parent, blender, export)
    locale = language if language in LANGUAGES else "ru"
    payload = localize_parts(payload, locale)
    with target.open("x", encoding="utf8") as file:
        file.write(render_layers(name, payload, locale, profile))
    return target


def render_layers(name, payload, locale, profile=None):
    template = branded_page("layers.html")
    template = template.replace('lang="ru"', f'lang="{locale}"')
    template = re.sub(r"[А-Яа-яЁё][А-Яа-яЁё ·]*(?:WebGL 2|[.])?",
                      lambda m: translate(m.group(), locale), template)
    values = {"__TITLE__": escape(name), "__DATA__": json.dumps(payload, ensure_ascii=False),
              "__PROFILE__": json.dumps(profile, ensure_ascii=False)}
    page = re.sub(r"__TITLE__|__DATA__|__PROFILE__", lambda m: values[m[0]].replace("<", "\\u003c"), template)
    return page


def open_layers(app, catalog, row, export, *, load_profile=None):
    if app.future:
        return
    blender = app.require_blender()
    if blender:
        app.submit("Подготовка 3D-слоёв…",
                   lambda: make_view(catalog.root, blender, row.name, lambda path: export(blender, path),
                                     app.settings.language, profile=load_profile() if load_profile else None),
                   lambda path: webbrowser.open(path.as_uri()))
