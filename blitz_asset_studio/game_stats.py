"""Read game UI values from the selected client or a local data snapshot."""
import hashlib
import json
from math import isfinite
from pathlib import Path
from xml.etree import ElementTree as ET

from .bigworld import section
from .pc import Copies, DATA_ERRORS, LOCAL
from .tank_catalog import _FOLDERS
from .unpack import input_path, prepared_copy
from .wt_cards import candidates


def number(value):
    try:
        n = float(value)
        if isfinite(n) and n >= 0:
            return f"{n:g}"
    except (ValueError, TypeError):
        pass
    return ""


def armor(node):
    values = {part.tag: number(part.text) for part in node.findall("armor/*")}
    keys = node.findtext("primaryArmor", "").split()
    if keys and all(values.get(key) for key in keys):
        return " / ".join(values[key] for key in keys)
    return ""


def tank_stats(xml, guns, shells, engines=None, *, casemate=False):
    lines = []

    def add(label, value):
        if value:
            lines.append(f"{label}  {value}")

    def span(values):
        numbers = sorted({float(n) for v in values if (n := number(v))})
        if not numbers:
            return ""
        if len(numbers) == 1:
            return number(numbers[0])
        return f"{numbers[0]:g}–{numbers[-1]:g}"

    variants = xml.findall("turrets0/*")
    base = number(xml.findtext("hull/maxHealth"))
    if base:
        add("Прочность", span(float(base) + float(extra) for v in variants
                              if (extra := number(v.findtext("maxHealth")))))
    crew = xml.findall("crew/*")
    if crew:
        add("Экипаж, чел.", str(len(crew)))
    add("Обзор, м", span(v.findtext("circularVisionRadius") for v in variants))
    add("Вперёд, км/ч", number(xml.findtext("speedLimits/forward")))
    add("Назад, км/ч", number(xml.findtext("speedLimits/backward")))
    powers = {node.tag: node.findtext("power") for node in engines.findall("shared/*")} if engines is not None else {}
    add("Мотор, л. с.", span(e.findtext("power", powers.get(e.tag)) for e in xml.findall("engines/*")))
    add("Поворот шасси, °/с", span(c.text for c in xml.findall("chassis/*/rotationSpeed")))
    hull = xml.find("hull")
    if hull is not None:
        add("Броня корпуса, мм", armor(hull))
    protection = list(dict.fromkeys(value for v in variants if (value := armor(v))))
    if casemate and not protection:
        add("Рубка", "Есть")
    label = "Броня рубки, мм" if casemate else "Броня башни, мм"
    for i, value in enumerate(protection):
        add(label if not i else "Вариант, мм", value)
    shared = {g.tag: g for g in guns.findall("shared/*")}
    damage = {s.tag: s.findtext("damage/armor") for s in shells}
    seen = set()
    for slot in xml.findall("turrets0/*/guns/*"):
        shots = slot.find("shots")
        if shots is None and slot.tag in shared and (slot.text or "").strip() == "shared":
            shots = shared[slot.tag].find("shots")
        if shots is None:
            continue
        values = [number(shot.findtext("shell/damage/armor", damage.get(shot.tag))) for shot in shots]
        value = " / ".join(v or "—" for v in values)
        if any(values) and value not in seen:
            add("Урон" if not seen else "Вариант урона", value)
            seen.add(value)
    return lines


def layer_profile(xml):
    """XML entries describe the vehicle, without any correspondence to visual triangles."""
    return {
        "hull": armor(xml.find("hull")) if xml.find("hull") is not None else "",
        "variants": [[node.tag, value] for node in xml.findall("turrets0/*") if (value := armor(node))],
        "crew": [node.tag for node in xml.findall("crew/*")],
        "modules": list(dict.fromkeys(node.tag for path in (
            "chassis/*", "engines/*", "radios/*", "fuelTanks/*", "turrets0/*", "turrets0/*/guns/*"
        ) for node in xml.findall(path))),
    }


def blitz_layer_profile(root, scene, dvpl, vehicle_id=""):
    from .vehicle import find_vehicle

    try:
        vehicle = find_vehicle(root, scene, dvpl, vehicle_id)
        with prepared_copy(vehicle.xml, dvpl) as path:
            return layer_profile(ET.parse(path).getroot())
    except DATA_ERRORS:
        return {}


def card_options(xml, read, *, blitz, casemate=False, screenshot=False):
    from .card_profiles import IS5_SCREEN, profiles

    keys = ("guns", "shells", "engines", "fuelTanks") if blitz else ("guns", "shells", "engines", "fuelTanks", "radios")
    parts = {k: read(k) for k in keys}
    choices = profiles(xml, parts, casemate=casemate, blitz=blitz)
    if not choices:
        return tank_stats(xml, parts["guns"], parts["shells"], parts["engines"], casemate=casemate)
    if screenshot:
        choices["ИС-5 · снимок экрана"] = IS5_SCREEN
    return choices


def blitz_stats(catalog, row, dvpl, *, casemate=False):
    nation = _FOLDERS.get(Path(row.scene.logical_path).parent.name.casefold())
    if not nation:
        return ["Рубка  Есть"] if casemate else []

    def read(name):
        for prefix in ("Data/", ""):
            asset = catalog.by_path(f"{prefix}XML/item_defs/vehicles/{nation}/{name}.xml")
            if asset and (dvpl or not asset.packed):
                try:
                    with prepared_copy(input_path(catalog.root, Path(asset.path)), dvpl) as path:
                        return ET.parse(path).getroot()
                except DATA_ERRORS:
                    break
        return ET.Element("missing")

    xml = read(row.game_id or row.identifier)
    if not len(xml):
        return ["Рубка  Есть"] if casemate else []
    return card_options(xml, lambda key: read("components/" + key), blitz=True, casemate=casemate,
                        screenshot=nation == "ussr" and (row.game_id or row.identifier).lower() == "r113_object_730")


def pc_stats(catalog, row):
    if not row.config:
        return []
    with Copies(catalog.root) as copies:
        def read(item):
            if item:
                try:
                    return section(copies.read(item))
                except DATA_ERRORS:
                    pass
            return ET.Element("missing")

        prefix = f"scripts/item_defs/vehicles/{row.nation}/components/"
        return card_options(read(row.config), lambda key: read(catalog.lookup.get(prefix + key.lower() + ".xml")),
                            blitz=False)


def snapshot_stats(catalog, row, ships):
    if not hasattr(catalog, "_card_data"):
        if ships:
            item = catalog.lookup.get("content/gameparams_py3.data")
            if not item:
                return []
            digest = hashlib.sha256(item.copied_data(catalog.root)).hexdigest()
            path = LOCAL.parent / f"ship-cards-{digest}.json"
        else:
            path = LOCAL.parent / "wt/card-costs-source.blkx"
        catalog._card_data = json.loads(path.read_text(encoding="utf8")) if path.is_file() else {}
    data = catalog._card_data
    lines = []
    if ships:
        for name, hp, speed in data.get(row.token, []):
            lines.extend([name, f"Прочность  {number(hp)}", f"Скорость  {number(speed)}", ""])
    else:
        matches = set(candidates(row)).intersection(data)
        if len(matches) != 1:
            return []
        unit = data[matches.pop()]
        if row.level and str(unit.get("rank")) != row.level:
            return []
        for key, label in (("reqExp", "Исследование · ОИ"), ("value", "Цена · SL"),
                           ("trainCost", "Обучение · SL"), ("repairCostArcade", "Ремонт АБ · SL"),
                           ("repairCostHistorical", "Ремонт РБ · SL"), ("repairCostSimulation", "Ремонт СБ · SL")):
            if value := number(unit.get(key)):
                lines.append(f"{label}  {value}")
        if lines:
            lines.insert(0, "War Thunder Datamine · снимок")
    return lines


def desktop_stats(catalog, row, ships, war_thunder):
    try:
        if ships or war_thunder:
            return snapshot_stats(catalog, row, ships)
        return pc_stats(catalog, row)
    except DATA_ERRORS + (KeyError, TypeError, AttributeError):
        return []
