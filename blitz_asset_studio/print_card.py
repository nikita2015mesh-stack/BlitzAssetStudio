"""Standalone pocket version of the desktop card."""
from base64 import b64encode
from html import escape
from pathlib import Path
import re
from uuid import uuid4

from .unpack import output_path

DIRECTORY = Path(__file__).resolve().parents[1] / ".local" / "print-cards"

STYLE = """
@page {size:A4 portrait; margin:12mm}
* {box-sizing:border-box}
body {margin:0; color:#152b40; font:7.3pt/1.18 "Segoe UI",sans-serif; overflow-wrap:anywhere}
main {display:flex; flex-wrap:wrap; gap:3mm 0; align-items:start; break-inside:avoid}
article {width:50mm; height:100mm; padding:2.4mm; border:.2mm solid #687c88;
         background:white; break-inside:avoid}
header {display:flex; align-items:center; justify-content:space-between}
strong {font-size:6pt; letter-spacing:.3mm; color:#12645f}
h1 {font-size:12pt; margin:0 0 .6mm; border-bottom:.55mm solid #12645f}
img {display:block; width:100%; height:21mm; object-fit:contain}
.portrait {overflow:hidden;height:23mm}
.portrait img {height:23mm; transform:translate(5mm,3mm) scale(1.17)}
dl {display:flex; flex-wrap:wrap; gap:0 1.5mm; margin:.6mm 0 1mm; color:#12645f; font-weight:600}
dl div {display:flex; gap:.6mm}
dd {margin:0}
dt {display:none}
h2 {font-size:8pt; color:#12645f; margin:.8mm 0}
p {margin:0; padding:.37mm 0; border-top:.15mm solid #ced8de; display:flex;
   justify-content:space-between; gap:1mm}
b {text-align:right; font-variant-numeric:tabular-nums}
h1 small {float:right;font-size:6.5pt;line-height:14pt;color:#12645f}
article+article {border-left:0}
main.fold {width:100mm;flex-wrap:nowrap}
.fold article:first-child {border-right:.25mm dashed #687c88}
.fold article {flex:none}
.fit {display:flow-root}
article+article h1 {font-size:9pt}
article+article h2 {margin-top:.4mm}
article+article p {padding:.28mm 0}
article:first-child p {padding:.48mm 0}
button {border:0; border-radius:6px; background:#12645f; color:white; font:11pt "Segoe UI";
        padding:8px 18px; cursor:pointer}
nav {margin-bottom:5mm; font-size:10pt}
@media screen {body {background:#e8eef1; padding:18px}
article {box-shadow:0 2px 12px #132f451a}}
@media print {nav {display:none}}
"""

# Scale only the contents of a side, keeping the fold and outside edges fixed.
FIT = """
function fitCards() {
    for (const body of document.querySelectorAll(".fit")) {
        const card = body.parentElement;
        body.style.zoom = 1;
        for (let i = 0; i < 12 && card.scrollHeight > card.clientHeight; i++) {
            body.style.zoom = Number(body.style.zoom) * card.clientHeight / card.scrollHeight * .99;
        }
    }
}
fitCards();
window.addEventListener("beforeprint", fitCards);
document.fonts.ready.then(fitCards);
"""


def print_lines(stats):
    modes = ()
    lines = "\n".join(stats).splitlines()
    for prefix, before in (("Экипаж, чел.", "Маскировка, %"), ("Мотор, л. с.", "Проходимость, %")):
        row = next((s for s in lines if s.startswith(prefix + "  ")), None)
        heading = next((s for s in lines if s.startswith(before + "  ")), None)
        if row and heading:
            lines.remove(row)
            lines.insert(lines.index(heading), row)
    for line in lines:
        label, _, value = line.partition("  ")
        if label == "Маскировка, %":
            modes = ("На месте, %", "В движении, %", "При выстреле, %")
            yield "Маскировка"
        elif modes and label in ("Значения", "Без бонусов"):
            values = value.split(" / ")
            if len(values) == len(modes):
                for mode, item in zip(modes, values):
                    yield f"{mode}  {item}"
            else:
                yield line
            modes = ()
        elif label == "Проходимость, %" and value == "дорога / грунт / вода":
            modes = ("По дороге, %", "По грунту, %", "По воде, %")
            yield "Проходимость"
        else:
            yield line


def card_html(name, picture, fields, stats, language, tr, *, source=""):
    image = ""
    if picture:
        image = f'<img alt="" src="data:image/png;base64,{b64encode(picture).decode()}">'
        if source and int.from_bytes(picture[16:20], "big") == 608 and int.from_bytes(picture[20:24], "big") == 352:
            image = f'<div class="portrait">{image}</div>'
    meta = "".join(f"<div><dt>{escape(label)}</dt><dd>{escape(value)}</dd></div>"
                   for label, value in fields)
    front, back = [], []
    rows = front
    for line in print_lines(stats):
        if not line.strip():
            continue
        label, sep, value = line.strip().partition("  ")
        if not sep:
            if label == "Стрельба":
                rows = back
                label = "Орудие"
            rows.append(f"<h2>{escape(label)}</h2>")
        else:
            rows.append(f"<p><span>{escape(label)}</span><b>{escape(value)}</b></p>")
    title = escape(name)
    details = "".join(front) or escape(tr("Нет данных"))
    reverse = ""
    if back:
        reverse = (f'<article><div class="fit"><h1><small>2 / 2</small>{title}</h1>'
                   f'{"".join(back)}</div></article>')
        title = '<small>1 / 2</small>' + title
    return f"""<!doctype html>
<html lang="{escape(language)}"><head><meta charset="utf-8">
<title>{escape(name)} · Blitz Asset Studio</title><style>{STYLE}</style></head>
<body><nav>
<button onclick="window.print()">{escape(tr("Печать"))}</button> &nbsp; 50 × 100 mm · 100%</nav>
<main class="{'fold' if back else ''}"><article><div class="fit"><header><strong>BLITZ ASSET STUDIO</strong>{escape(source)}</header>
<h1>{title}</h1>{image}<dl>{meta}</dl>
{details}</div></article>{reverse}</main><script>{FIT}</script></body></html>"""


def save_card(root, name, html):
    slug = re.sub(r"[^\w-]+", "-", name).strip("-")[:60] or "card"
    if DIRECTORY.resolve() != DIRECTORY:
        raise ValueError(str(DIRECTORY))
    path = output_path(root, DIRECTORY / f"{slug}-{uuid4().hex[:12]}.html")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        stream.write(html)
    return path
