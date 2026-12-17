"""Keep vehicle names separate from localizable interface labels."""
import re

COUNTRIES = dict(usa="США", uk="Великобритания", ussr="СССР", germany="Германия",
                 china="Китай", czech="Чехословакия", france="Франция", poland="Польша",
                 sweden="Швеция", intunion="Сборная наций", japan="Япония", italy="Италия")
CLASSES = {"ЛТ": "Лёгкий танк", "СТ": "Средний танк", "ТТ": "Тяжёлый танк",
           "ПТ-САУ": "ПТ-САУ", "САУ": "САУ", "Прочее": "Прочее"}

NATIVE = {"germany": "de", "france": "fr", "usa": "en", "uk": "en", "ussr": "ru",
          "japan": "ja", "china": "zh-Hans", "italy": "it", "poland": "pl", "czech": "cs"}
_CYRILLIC = re.compile(r"[А-Яа-яЁё]")
ROMAN = ("", "I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII")


def level_query(query):
    """Keep model numbers searchable unless the user explicitly asks for a tier."""
    text = query.strip().upper()
    if text in ROMAN[1:]:
        return str(ROMAN.index(text)), ""
    match = re.search(r"(?<!\S)(?:УРОВЕНЬ|РАНГ|TIER|RANK)[: ]+([IVX]+|\d+)(?!\S)", query, re.I)
    if match:
        value = match[1].upper()
        if value in ROMAN[1:]:
            value = str(ROMAN.index(value))
        if value.isdecimal():
            return value, query[:match.start()] + " " + query[match.end():]
    return None, query


def vehicle_name(nation, identifier, label):
    """Use a resource name when a foreign model only has a Russian translation."""
    if label and label != "?empty?" and (nation in {"ussr", "russia"} or not _CYRILLIC.search(label)):
        return label
    stem = re.sub(r"^(?:A|Ch|Cz|F|G|GB|It|J|Pl|R|S|Sw)\d{2,}_", "", identifier) or identifier
    return stem.replace("_", " ").strip() or identifier
