"""Read-only local Crossout reference for the desktop launcher."""
import json
from pathlib import Path
import tkinter as tk
from tkinter import ttk
import subprocess
import webbrowser
from urllib.parse import quote

from .crossout import ROOT, find_client, prepare, scan


KINDS = {"weapon": "Оружие", "movement": "Ходовая", "structure": "Броня",
         "cabin": "Кабины", "module": "Модули", "frame": "Рамы",
         "decor": "Декор", "generator": "Генераторы"}
# Main components only, https://crossout.net/ru/news/522
BUILDS = {
    "Химера": {"Quantum": 1, "Executioner 88mm": 2, "Icarus IV": 4},
    "Чтец духов · элитный": {"Manitou": 1, "Nagual": 2, "Omni": 4},
    "Вороний пир": {"Jannabi": 1, "Varun": 1, "Sabbath": 4, "Stallion": 2},
    "Бестия": {"Harpy": 1, "Yokai": 1, "Camber": 2, "Camber ST": 2},
}


def load_parts(root):
    stats = json.loads((root / "stats.json").read_bytes())
    names = json.loads((root / "names.json").read_bytes())["parts"]
    paths = {name: [] for name in stats["items"]}
    for path in sorted(names.keys() | stats["paths"].keys()):
        name = stats["paths"].get(path) or names[path]["name"]
        paths.setdefault(name, []).append(path)
    rows = {}
    for name in sorted(paths, key=str.casefold):
        info = stats["items"].get(name, {})
        group = KINDS.get(info.get("kind"), "Прочее")
        values = (name, group, info.get("type", "—"), info.get("hp", "—"),
                  info.get("mass", "—"), len(paths[name]))
        search = " ".join((*values[:3], *paths[name], *(names.get(p, {}).get("name", "") for p in paths[name])))
        rows[name] = (values, paths[name], search.casefold())
    return rows



FIELDS = {
    "health": "Прочность", "physical_mass": "Масса, кг", "power": "Энергия",
    "required_power": "Расход энергии", "tonnage": "Грузоподъёмность, кг",
    "crit_mass": "Предельная масса, кг", "engine_max_speed": "Скорость, км/ч",
    "engine_power": "Мощность", "ammo": "Боезапас", "shooting_cooldown": "Перезарядка, с",
    "damage_type_direct": "Тип урона", "damage_rating": "Урон", "blast_damage_rating": "Взрыв",
    "accuracy_rating": "Точность", "range_rating": "Дальность", "firerate_rating": "Скорострельность",
    "overheat_rating": "Перегрев", "tonnage_add": "Грузоподъёмность, кг", "speed_limit": "Макс. скорость, км/ч",
    "engine_power_mul": "Изменение мощности", "radio_radius": "Радиус связи, м",
    "radar_radius": "Обнаружение, м", "crit_mass_add": "К предельной массе, кг",
    "engine_max_speed_mul": "Изменение скорости", "work_time": "Время работы, с",
    "ammo_mul": "К боезапасу", "shooting_cooldown_mul": "Перезарядка", "detection_radius": "Радиус, м",
}
WIKI = "https://crossout.fandom.com/ru/wiki/"
RARITY = {"base": "Базовая", "common": "Обычная", "rare": "Редкая", "special": "Особая",
          "epic": "Эпическая", "legendary": "Легендарная", "relic": "Реликтовая"}


def card(data, wiki_stats):
    lines = []
    if wiki_stats:
        lines.append(f"Очки мощи   {wiki_stats[0]}  ·  Вики")
    for key, label in FIELDS.items():
        if key in data:
            lines.append(f"{label}    {data[key]}")
    if wiki_stats:
        for key, v in zip(("engine_max_speed", "tonnage", "crit_mass", "power", "health", "physical_mass"), wiki_stats[1:]):
            if data.get(key) != v:
                lines.append(f"Вики · {FIELDS[key]}    {v}")
    return "\n".join(lines) or "Характеристики не опубликованы"


class CrossoutBrowser(ttk.Frame):
    ships = False

    def __init__(self, studio):
        super().__init__(studio.content)
        self.app = studio
        self.sources = {}
        self.checked = None
        self.parts = None
        self.keys = {}
        bar = ttk.Frame(self)
        bar.pack(fill="x", pady=(0, 10))
        self.query = tk.StringVar(self)
        ttk.Label(bar, text="Поиск").pack(side="left")
        ttk.Entry(bar, textvariable=self.query).pack(side="left", fill="x", expand=True, padx=8, ipady=4)
        self.group = ttk.Combobox(bar, state="readonly", width=18, values=("Все категории", *KINDS.values(), "Прочее"))
        self.build = ttk.Combobox(bar, state="readonly", width=23, values=("Все детали", *BUILDS))
        for combo in (self.group, self.build):
            combo.pack(side="left", padx=4)
            combo.current(0)
        ttk.Button(bar, text="Сбросить", command=self.clear).pack(side="left")
        self.count = ttk.Label(self, style="Muted.TLabel")
        self.count.pack(anchor="w", pady=(0, 6))
        side = ttk.Frame(self, width=320)
        side.pack(side="right", fill="y", padx=(12, 0))
        side.pack_propagate(False)
        self.name = ttk.Label(side, style="Brand.TLabel", wraplength=290)
        self.name.pack(fill="x")
        self.origin = ttk.Label(side, style="Muted.TLabel", wraplength=308)
        self.origin.pack(fill="x", pady=5)
        self.open_button = ttk.Button(side, text="Открыть в Blender", style="Accent.TButton", command=self.open_model)
        self.open_button.pack(side="bottom", fill="x")
        self.models = ttk.Combobox(side, state="readonly")
        self.models.pack(side="bottom", fill="x", pady=6)
        self.models.bind("<<ComboboxSelected>>", self.availability)
        self.hint = ttk.Label(side, wraplength=308, style="Muted.TLabel")
        self.hint.pack(side="bottom", fill="x")
        links = ttk.Frame(side)
        links.pack(side="bottom", fill="x", pady=6)
        self.wiki_button = ttk.Button(links, text="Crossout Вики", command=lambda: webbrowser.open(self.wiki_url))
        self.wiki_button.pack(side="left")
        self.calc_button = ttk.Button(links, text="Crosscalc", command=lambda: webbrowser.open(self.calc_url))
        self.calc_button.pack(side="right")
        self.stats = tk.Text(side, bg="#161e2c", fg="#f3f6ff", font=("Segoe UI", 10), relief="flat",
                             padx=10, pady=8, spacing3=4, wrap="word", state="disabled")
        stats_scroll = ttk.Scrollbar(side, command=self.stats.yview)
        self.stats.configure(yscrollcommand=stats_scroll.set)
        stats_scroll.pack(side="right", fill="y")
        self.stats.pack(fill="both", expand=True)
        columns = ("Название", "Категория", "Шт.", "3D")
        self.tree = ttk.Treeview(self, columns=columns, show="headings", selectmode="browse")
        for key, width in zip(columns, (235, 110, 46, 50)):
            self.tree.heading(key, text=key, anchor="w")
            self.tree.column(key, width=width, minwidth=35, stretch=key in columns[:2])
        scroll = ttk.Scrollbar(self, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self.details)
        self.tree.bind("<Double-1>", self.open_model)
        self.tree.bind("<Return>", self.open_model)
        self.query.trace_add("write", self.refresh)
        self.group.bind("<<ComboboxSelected>>", self.refresh)
        self.build.bind("<<ComboboxSelected>>", lambda _: self.clear(False))

    def clear(self, reset=True):
        self.group.current(0)
        if reset:
            self.build.current(0)
        self.query.set("")

    def reset_folder(self):
        self.checked = None
        self.sources.clear()
        if self.app.pc is self:
            self.refresh()
            if self.app.settings.crossout:
                self.scan()

    def activate(self):
        if self.checked != self.app.settings.crossout and self.app.future is None:
            self.scan()

    def scan(self):
        folder = self.app.settings.crossout
        root = Path(folder) if folder else None
        if not root or not root.is_dir() or root in (Path.home() / "Documents", Path(root.anchor)):
            root = find_client()
        if not root:
            self.checked = folder
            self.sources.clear()
            self.refresh()
            self.app.log_line("Crossout · доступны только сведения о деталях. Нужна папка с архивами .index и .grp или моделями .mdl.")
            return

        def done(sources):
            if folder == self.app.settings.crossout:
                self.checked = folder
                self.sources = sources
                if sources and str(root) != folder:
                    self.app.paths["crossout"].set(str(root))
                    self.app.settings.crossout = str(root)
                    self.checked = str(root)
                    self.app.update_game_path()
                self.refresh()
                self.app.log_line(f"Crossout · найдено моделей: {len(sources)}" if sources else
                                  f"Crossout · в {root} нет моделей. Выберите папку data с парами .index и .grp.")

        self.app.submit("Crossout · чтение локальных индексов", lambda: scan(root), done)

    def refresh(self, *_):
        if self.app.pc is not self:
            return
        if self.parts is None:
            try:
                self.ru = json.loads((ROOT / "localized.json").read_bytes())
                self.wiki = json.loads((ROOT / "wiki.json").read_bytes())
                self.info = json.loads((ROOT / "stats.json").read_bytes())["items"]
                self.parts = load_parts(ROOT)
            except (OSError, ValueError, KeyError) as exc:
                self.count.configure(text=f"Нет справочника Crossout · {exc}")
                return
        previous = self.tree.selection()
        self.tree.delete(*self.tree.get_children())
        self.keys.clear()
        term = self.query.get().strip().casefold().replace("ё", "е")
        recipe = BUILDS.get(self.build.get(), {})
        mode = self.app.view
        rows = []
        known = set()
        for key, (values, paths, search) in self.parts.items():
            known.update(paths)
            name = self.ru[key]["name"]
            if recipe and key not in recipe or self.group.current() and values[1] != self.group.get():
                continue
            if term not in (name.casefold()+" "+search).replace("ё", "е"):
                continue
            if mode == "pc_files":
                for path in paths:
                    if path in self.sources:
                        rows.append((path, key, values[1], [path]))
            elif mode == "pc_models":
                for path in paths:
                    rows.append((name+" · "+Path(path).stem, key, values[1], [path]))
            else:
                rows.append((name, key, values[1], paths))
        if mode in ("pc_models", "pc_files") and not recipe and not self.group.current():
            for path in self.sources:
                if path not in known and term in path.casefold():
                    rows.append((path, None, "MDL", [path]))
        for label, key, category, paths in sorted(rows, key=lambda row: row[0].casefold()):
            iid = paths[0] if mode in ("pc_models", "pc_files") else key
            self.keys[iid] = key, paths
            available = any(p in self.sources for p in paths)
            self.tree.insert("", "end", iid=iid, values=(label, category, recipe.get(key, "—"), "Есть" if available else "—"))
        status = f"Локальных моделей: {len(self.sources)}" if self.sources else "Только справочник · файлы 3D не подключены"
        self.count.configure(text=f"Показано: {len(rows)}   ·   {status}" +
                             ("   ·   Основные узлы крафта" if recipe else ""))
        if self.keys:
            selected = previous[0] if previous and previous[0] in self.keys else next(iter(self.keys))
            self.tree.selection_set(selected)
            self.tree.see(selected)
        self.details()

    def details(self, *_):
        selected = self.tree.selection()
        key, paths = self.keys.get(selected[0], (None, [])) if selected else (None, [])
        data = dict(self.ru.get(key, {}))
        name = data.get("name", Path(paths[0]).stem if paths else "Нет результатов")
        info = self.info.get(key, {})
        for old, field in (("hp", "health"), ("mass", "physical_mass")):
            if old in info:
                data.setdefault(field, info[old])
        wiki_stats = self.wiki.get(name) if not data.get("variant") else None
        self.name.configure(text=name)
        origin = "Архив Crossout 0.9 · Grimcold" if data.get("archive") else "Элемент модели · описание" if data.get("variant") else "Crosscalc · Grimcold" if key else ""
        rarity = RARITY.get(info.get("rarity"), "")
        self.origin.configure(text=" · ".join(filter(None, (rarity, origin, "Crossout Вики" if wiki_stats else ""))))
        self.stats.configure(state="normal")
        self.stats.delete("1.0", "end")
        self.stats.insert("1.0", card(data, wiki_stats) if key else (paths[0] if paths else ""))
        self.stats.configure(state="disabled")
        self.wiki_url = WIKI + (quote(name.replace(" ", "_")) if wiki_stats else "Special:Search?query="+quote(name))
        self.calc_url = "https://crosscalc.net/ru/items/" + str(data.get("id", "")) + "/"
        self.wiki_button.state(["!disabled" if key else "disabled"])
        self.calc_button.state(["!disabled" if data.get("id") else "disabled"])
        self.models.configure(values=paths)
        if paths:
            self.models.current(next((i for i,p in enumerate(paths) if p in self.sources), 0))
        else:
            self.models.set("")
        self.availability()

    def availability(self, *_):
        path = self.models.get()
        ready = path in self.sources
        self.open_button.state(["!disabled" if ready else "disabled"])
        self.hint.configure(text="Статическая геометрия без текстур" if ready else
                            "Сканирование не скачивает модели. Выберите папку с архивами Crossout (.index и .grp) или файлами .mdl." if not self.sources else
                            "Модель не найдена. Проверьте папку и обновите каталог." if path else "Путь к модели неизвестен")

    def open_model(self, *_):
        source = self.sources.get(self.models.get())
        if not source:
            return
        blender = self.app.require_blender()
        if blender:
            script = Path(__file__).with_name("blender_crossout.py")
            self.app.submit("Crossout · подготовка геометрии", lambda: prepare(source),
                            lambda obj: subprocess.Popen([str(blender), "--python", str(script), "--", str(obj)]))
