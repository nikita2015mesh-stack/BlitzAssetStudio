"""Game card rows for one loadout, in the order used by the desktop and print views."""
from itertools import product
from math import isfinite

from .game_stats import armor, number

KINDS = {"ARMOR_PIERCING": "ББ", "ARMOR_PIERCING_CR": "БП", "HOLLOW_CHARGE": "КС",
         "HIGH_EXPLOSIVE": "ОФ", "ARMOR_PIERCING_HE": "ББФ", "HIGH_EXPLOSIVE_SQUASH_HEAD": "HESH"}


def numeric(value):
    try:
        n = float(value)
        return n if isfinite(n) else None
    except (TypeError, ValueError):
        return None


def vector(value, count):
    values = [numeric(v) for v in (value or "").split()]
    return values if len(values) == count and None not in values else []


def display(value):
    if value is None or value == "":
        return "—"
    if isinstance(value, float):
        return f"{value:.3f}".rstrip("0").rstrip(".")
    return str(value)


def pitch_range(curve):
    """BigWorld encodes alternating turret positions and signed pitch limits."""
    fields = (curve or "").split()
    if not fields or len(fields) % 2:
        return None
    samples = vector(curve, len(fields))
    if not samples:
        return None
    angles = [-v for v in samples[1::2]]
    low, high = min(angles), max(angles)
    return f"{low:g}…{high:g}" if low != high else f"{low:g}"


def profiles(xml, parts, *, casemate=False, blitz=True):
    """Use only the selected vehicle's entries. Shared definitions supply missing fields."""
    shared = {key: {n.tag: n for n in root.findall("shared/*")} for key, root in parts.items()}
    shells = {n.tag: n for n in parts["shells"]}

    def field(node, group, key):
        if node is None:
            return None
        fallback = shared.get(group, {}).get(node.tag)
        return node.findtext(key, fallback.findtext(key) if fallback is not None else None)

    def options(group):
        return xml.findall(group + "/*") or [None]

    result = {}
    for turret in xml.findall("turrets0/*"):
        for gun, engine, chassis in product(turret.findall("guns/*") or [None], options("engines"), options("chassis")):
            lines = []

            def add(label, value):
                lines.append(f"{label}  {display(value)}")

            lines.append("Выживаемость")
            hp = [numeric(xml.findtext("hull/maxHealth")), numeric(turret.findtext("maxHealth"))]
            add("Прочность", sum(hp) if None not in hp else None)
            add("Броня, мм", "лоб / борт / корма")
            add("Рубка" if casemate else "Башня", armor(turret))
            hull = xml.find("hull")
            add("Корпус", armor(hull) if hull is not None else None)
            fire = numeric(field(engine, "engines", "fireStartingChance"))
            add("Пожар двигателя, %", fire * 100 if fire is not None else None)
            add("Обзор, м", number(turret.findtext("circularVisionRadius")))
            still = numeric(xml.findtext("invisibility/still"))
            moving = numeric(xml.findtext("invisibility/moving"))
            factor = numeric(field(gun, "guns", "invisibilityFactorAtShot"))
            add("Маскировка, %", "стоя / ход / выстрел")
            values = [still, moving, still * factor if None not in (still, factor) else None]
            add("Без бонусов", " / ".join(display(round(v*100) if v is not None else None) for v in values))
            if xml.findall("crew/*"):
                add("Экипаж, чел.", len(xml.findall("crew/*")))

            lines.append("Стрельба")
            reload_time = numeric(field(gun, "guns", "reloadTime"))
            common = shared["guns"].get(gun.tag) if gun is not None else None
            shots = gun.find("shots") if gun is not None else None
            if shots is None and common is not None:
                shots = common.find("shots")
            ammo = []
            for shot in shots if shots is not None else ():
                shell = shells.get(shot.tag)
                def stat(path):
                    return shot.findtext("shell/" + path, shell.findtext(path) if shell is not None else None)
                kind = stat("kind")
                ref = common.find("shots/" + shot.tag) if common is not None else None
                power = shot.findtext("piercingPower", ref.findtext("piercingPower") if ref is not None else None)
                ammo.append((KINDS.get(kind, "№" + str(len(ammo)+1)), number((power or " ").split(" ")[0]),
                             number(stat("damage/armor"))))
            automatic = any(n is not None and n.find("autoReload") is not None for n in (gun, common))
            clip = next((n.find("clip") for n in (gun, common)
                         if n is not None and n.find("clip") is not None), None)
            dpm = None
            if ammo and ammo[0][2] and reload_time and reload_time > 0 and not automatic:
                if clip is None:
                    dpm = round(float(ammo[0][2]) * 60 / reload_time)
                else:
                    count, rate = numeric(clip.findtext("count")), numeric(clip.findtext("rate"))
                    if count and count >= 1 and rate and rate > 0:
                        cycle = reload_time + (count - 1) * 60 / rate
                        dpm = round(float(ammo[0][2]) * count * 60 / cycle)
            add("Урон/мин · баз.", dpm)
            add("Перезарядка, с", reload_time)
            if ammo:
                add("Снаряд", "пробитие, мм / урон")
                for kind, power, damage in ammo:
                    add(kind, f"{display(power)} / {display(damage)}")
            add("Сведение, с", number(field(gun, "guns", "aimingTime")))
            add("Разброс на 100 м, м", number(field(gun, "guns", "shotDispersionRadius")))
            pitch = vector(field(gun, "guns", "pitchLimits"), 2)
            if pitch:
                limits = f"{-pitch[1]:g} / {-pitch[0]:g}"
            else:
                down = pitch_range(field(gun, "guns", "pitchLimits/maxPitch"))
                up = pitch_range(field(gun, "guns", "pitchLimits/minPitch"))
                limits = f"{down} / {up}" if down and up else None
            add("Вниз / вверх, °", limits)

            lines.append("Манёвренность")
            forward = number(xml.findtext("speedLimits/forward"))
            reverse = number(xml.findtext("speedLimits/backward"))
            add("Вперёд / назад, км/ч", f"{display(forward)} / {display(reverse)}")
            add("Средняя, км/ч", number(xml.findtext("averageSpeed")))
            weights = [numeric(xml.findtext("hull/weight")), numeric(turret.findtext("weight"))]
            for part, key in [(gun, "guns"), (engine, "engines"), (chassis, "chassis"),
                              (xml.find("fuelTanks/*"), "fuelTanks")]:
                weights.append(numeric(field(part, key, "weight")))
            if not blitz:
                weights.append(numeric(field(xml.find("radios/*"), "radios", "weight")))
            mass = sum(weights)/1000 if None not in weights and all(v >= 0 for v in weights) else None
            power = numeric(field(engine, "engines", "power"))
            add("Уд. мощность, л. с./т", round(power/mass, 1) if mass and power is not None else None)
            add("Масса, т", f"{mass:.2f}" if mass else None)
            if not casemate:
                add("Поворот башни, °/с", number(turret.findtext("rotationSpeed")))
            add("Поворот корпуса, °/с", number(field(chassis, "chassis", "rotationSpeed")))
            terrain = vector(field(chassis, "chassis", "terrainResistance"), 3)
            add("Проходимость, %", "дорога / грунт / вода" if blitz else "тв. / ср. / мягк.")
            add("Без бонусов", " / ".join(str(round(100/v)) if v > 0 else "—" for v in terrain))
            add("Мотор, л. с.", power)
            label = " · ".join(n.tag.lstrip("_") for n in (gun, engine, chassis, turret) if n is not None)
            result[label] = lines
    return result


# The supplied screenshot is a separate game snapshot. It never replaces client data.
IS5_SCREEN = [
    "Выживаемость", "Прочность  1 850", "Броня, мм  лоб / борт / корма",
    "Башня  230 / 129 / 90", "Корпус  130 / 120 / 60", "Пожар двигателя, %  15",
    "Обзор, м  253.4", "Маскировка, %  стоя / ход / выстрел", "Значения  12 / 6 / 2",
    "Стрельба", "Урон в минуту  2 193", "Перезарядка, с  10.95", "Снаряд  пробитие, мм / урон",
    "БП  221 / 400", "КС  270 / 340", "ОФ  61 / 500", "Сведение, с  4.5", "Разброс на 100 м, м  0.362",
    "Вниз / вверх, °  —",
    "Манёвренность", "Вперёд / назад, км/ч  42 / 14", "Средняя, км/ч  27",
    "Уд. мощность, л. с./т  14.3", "Масса, т  48.95", "Поворот башни, °/с  26.51",
    "Поворот корпуса, °/с  30.44", "Проходимость, %  дорога / грунт / вода",
    "Значения  92 / 74 / 58", "Мотор, л. с.  700",
]
