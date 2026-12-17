"""Readable vehicle labels derived from Dagor resource identifiers."""
import re

from .pc_names import vehicle_name

PREFIX = dict(t="Т", kv="КВ", isu="ИСУ", su="СУ", asu="АСУ", pt="ПТ", bt="БТ",
              rbt="РБТ", ba="БА", bm="БМ", bmd="БМД", bmp="БМП", btr="БТР", bmpt="БМПТ",
              zis="ЗиС", zsu="ЗСУ", zut="ЗУТ", to="ТО", it="ИТ", gaz="ГАЗ")
PREFIX["is"] = "ИС"
LETTERS = str.maketrans({"a":"А","b":"Б","v":"В","m":"М","p":"П","u":"У","d":"Д","k":"К",
                        "s":"С","n":"Н","e":"Э","f":"Ф","t":"Т","r":"Р","l":"Л","y":"У"})
LABELS = {
    "t_34_1939_l_11": "Т-34 (1939) Л-11", "t_34_1941_l_11": "Т-34 (1941) Л-11",
    "t_34_1941_57": "Т-34-57 (1941)", "t_34_1941_cast_turret": "Т-34 (1941, литая башня)",
    "t_34_85_d5t": "Т-34-85 (Д-5Т)", "t_34_85_e": "Т-34-85Э",
    "t_34_85_zis_53": "Т-34-85 (ЗиС-С-53)", "t_34_85_stp_s53": "Т-34-85 (СТП-С-53)",
    "t_34_e": "Т-34Э", "t_34_e_stz_1942": "Т-34Э СТЗ (1942)",
    "t_64_a_1971": "Т-64А (1971)", "t_64_bv_1987": "Т-64БВ (1987)",
    "t_55_am": "Т-55АМ", "t_72av_turms": "Т-72АВ (TURMS)", "t_72m2_moderna": "Т-72М2 Moderna",
    "kv_1_l_11": "КВ-1 (Л-11)", "kv_1_zis_5": "КВ-1 (ЗиС-5)", "kv_2_zis_6": "КВ-2 (ЗиС-6)",
    "bmpt_terminator": "БМПТ «Терминатор»", "smk": "СМК", "2s38": "2С38",
    "2s1": "2С1 «Гвоздика»", "2s3m": "2С3М «Акация»", "2s6": "2С6 «Тунгуска»",
    "pantsyr_s1": "Панцирь-С1", "pantsyr_sm_sv": "Панцирь-СМ-СВ",
    "panzerjager_panther": "Jagdpanther", "panzerjager_tiger": "Jagdtiger",
    "pzkpfw_viii_maus": "Panzer VIII Maus", "m1_ip_abrams": "IPM1 Abrams",
}
WORDS = {"pzkpfw":"Pz.Kpfw.", "pzbefwg":"Pz.Bef.Wg.", "ausf":"Ausf.", "sdkfz":"Sd.Kfz.",
         "flpz":"Flakpanzer", "panzerjager":"Panzerjäger", "mk":"Mk.", "type":"Type",
         "strv":"Strv", "strf":"Strf", "pvkv":"Pvkv", "leclerc":"Leclerc", "sxxi":"SXXI",
         "otomatic":"OTOMATIC", "adats":"ADATS", "merkava":"Merkava", "pso":"PSO",
         "late":"(late)", "early":"(early)", "arena":"Arena", "turms":"TURMS"}


def word(token):
    if token in WORDS:
        return WORDS[token]
    if re.fullmatch("mk[0-9]+", token):
        return "Mk." + token[2:]
    if re.fullmatch("(19|20)[0-9]{2}", token):
        return f"({token})"
    if len(token) <= 3 or any(c.isdigit() for c in token) or re.fullmatch("[ivx]+", token):
        return token.upper()
    return token.capitalize()


def tank_name(code, nation):
    key = code.lower()
    kit = re.search(r"_kit_(\d+)rank$", key)
    if kit:
        return f"{tank_name(key[:kit.start()], nation)} · Kit {kit[1]}"
    if key in LABELS:
        return vehicle_name(nation, code, LABELS[key])
    fields = key.split("_")
    prefix = fields[0]
    if nation == "ussr":
        if prefix == "object":
            fields[0] = "Объект"
        elif prefix in PREFIX and len(fields)>1:
            fields = [PREFIX[prefix] + "-" + fields[1].translate(LETTERS).upper(), *fields[2:]]
            if len(fields)>1 and fields[1].isdigit() and len(fields[1]) < 4:
                fields[0] += "-" + fields.pop(1)
            return " ".join([fields[0], *map(word, fields[1:])])
        elif re.fullmatch(r"[29][asp]\d+\w*",prefix):
            fields[0] = prefix.translate(LETTERS).upper()
    if prefix in ("amx", "arl", "fcm", "ztz", "zbd", "wz", "btr", "vt") and len(fields)>1:
        fields = [prefix+"-"+fields[1], *fields[2:]]
    return " ".join(map(word, fields))

