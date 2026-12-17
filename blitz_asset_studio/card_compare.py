"""Compare two game loadouts without changing either card or its printout."""
from collections import Counter
import tkinter as tk
from tkinter import ttk

from .card_profiles import IS5_SCREEN


def indexed(lines):
    section = ""
    result = {}
    counts = Counter()
    terrain = ()
    for line in lines:
        label, sep, value = line.partition("  ")
        if not sep:
            section = label
            continue
        if label == "Проходимость, %":
            terrain = value.split(" / ")
            continue
        if label in ("Броня, мм", "Маскировка, %", "Снаряд"):
            continue
        if label in ("Урон/мин · баз.", "Урон в минуту"):
            label = "Урон в минуту"
        parts = value.split(" / ")
        titles = ()
        if label in ("Башня", "Корпус", "Рубка"):
            titles = [f"Броня · {label.lower()} · {side}, мм" for side in ("лоб", "борт", "корма")]
        elif label in ("Значения", "Без бонусов"):
            if section == "Выживаемость":
                titles = [f"Маскировка · {mode}, %" for mode in ("стоя", "в движении", "выстрел")]
            else:
                titles = [f"Проходимость · {mode}, %" for mode in terrain]
        elif label == "Вперёд / назад, км/ч":
            titles = ("Вперёд, км/ч", "Назад, км/ч")
        elif section == "Стрельба" and len(parts) == 2 and label != "Вниз / вверх, °":
            titles = (f"{label} · пробитие, мм", f"{label} · урон")
        if len(titles) != len(parts):
            if titles and value == "—":
                continue
            titles, parts = (label,), (value,)
        for title, part in zip(titles, parts, strict=True):
            counts[section, title] += 1
            result[section, title, counts[section, title]] = part
    return result


def compare(left, right, query="", different=False):
    a, b = indexed(left), indexed(right)
    words = query.casefold().replace("ё", "е").split()
    keys = dict.fromkeys((*a, *b))
    for group in dict.fromkeys(k[0] for k in keys):
        for key in keys:
            if key[0] != group:
                continue
            label = key[1]
            if key[2] > 1:
                label += f" ({key[2]})"
            x, y = a.get(key, "—"), b.get(key, "—")
            if different and x.replace(" ", "") == y.replace(" ", ""):
                continue
            text = " ".join((group, label, x, y)).casefold().replace("ё", "е")
            if all(word in text for word in words):
                yield group, label, x, y


def comparison(parent, app, name, lines, variant=""):
    current = (name, tuple(lines), variant)
    example = ("ИС-5 · скриншоты", tuple(IS5_SCREEN), "Данные с четырёх скриншотов Blitz")
    saved = getattr(app, "comparison_card", None)
    targets = [example]
    if saved and saved != example:
        targets.insert(0, saved)
    win = tk.Toplevel(parent)
    win.title("Сравнение · " + name)
    win.bind("<Escape>", lambda _: win.destroy())
    box = ttk.Frame(win, padding=14)
    box.pack(fill="both", expand=True)
    box.columnconfigure(0, weight=1)
    box.rowconfigure(3, weight=1)
    tools = ttk.Frame(box)
    tools.grid(sticky="ew")
    ttk.Label(tools, text="Поиск").pack(side="left")
    query = tk.StringVar(win)
    entry = ttk.Entry(tools, textvariable=query, width=19)
    entry.pack(side="left", padx=8)
    diff = tk.BooleanVar(win)
    ttk.Checkbutton(tools, text="Только отличия", variable=diff).pack(side="left")
    selector = ttk.Combobox(tools, state="readonly", width=23, values=[t[0] for t in targets])
    selector.current(0)
    selector.pack(side="right")
    ttk.Label(tools, text="Сравнить с").pack(side="right", padx=8)
    first = ttk.Label(box, text=f"{name} · {variant}" if variant else name, wraplength=720)
    first.grid(row=1, sticky="w", pady=(10, 2))
    second = ttk.Label(box, style="Muted.TLabel", wraplength=720)
    second.grid(row=2, sticky="w", pady=(0, 10))
    table = ttk.Treeview(box, columns=("field", "a", "b"), show="headings", height=13)
    for col, width in zip(table["columns"], (296, 222, 222)):
        table.column(col, width=width, anchor="w" if col == "field" else "center")
    table.heading("field", text="Характеристика")
    table.heading("a", text=name)
    table.tag_configure("section", background="#32465f", foreground="#ffc579")
    table.grid(row=3, sticky="nsew")
    bar = ttk.Scrollbar(box, command=table.yview)
    bar.grid(row=3, column=1, sticky="ns")
    table.configure(yscrollcommand=bar.set)
    footer = ttk.Frame(box)
    footer.grid(row=4, sticky="ew", pady=(10, 0))
    note = ttk.Label(footer, text="Закрепи танк и открой другую карточку для сравнения.")
    note.pack(side="left")

    def refresh(*_):
        other, values, detail = targets[selector.current()]
        second.configure(text=f"{other} · {detail}" if detail else other)
        table.heading("b", text=other)
        table.delete(*table.get_children())
        previous = None
        for group, label, a, b in compare(lines, values, query.get(), diff.get()):
            if group != previous:
                table.insert("", "end", values=(group, "", ""), tags=("section",))
                previous = group
            table.insert("", "end", values=(label, a, b))
        if previous is None:
            table.insert("", "end", values=("Нет совпадений", "", ""))

    def pin():
        app.comparison_card = current
        note.configure(text=f"Закреплено до закрытия приложения · {name}")

    ttk.Button(footer, text="Закрепить " + name, command=pin).pack(side="right")
    query.trace_add("write", refresh)
    diff.trace_add("write", refresh)
    selector.bind("<<ComboboxSelected>>", refresh)
    win.bind("<Control-f>", lambda _: entry.focus_set())
    refresh()
    entry.focus_set()
    return win
