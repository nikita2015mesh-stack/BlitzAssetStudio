"""PC catalog pane for the existing Tk launcher."""
from pathlib import Path
from subprocess import TimeoutExpired
from tempfile import TemporaryDirectory
import tkinter as tk
from tkinter import filedialog, ttk
from uuid import uuid4
from xml.etree import ElementTree as ET

from .bigworld import section
from .game_stats import desktop_stats
from .layers import open_layers
from .desktop_card import vehicle_card
from .desktop_levels import LevelBar, badge
from .wt_cards import thumbnail
from .catalog_updates import inventory
from .media import IMAGE_INPUTS, convert
from .pc import Catalog, WorldOfTanks, Tank, Copies, LOCAL, MODELS, GROUPS, model_country, model_folder, model_label
from .pc_names import CLASSES
from .korabli import Ships, KINDS
from .war_thunder import WarThunder, KINDS as WT_KINDS


def preview(catalog, item):
    suffix = Path(item.path).suffix.lower()
    with Copies(catalog.root) as copies:
        if suffix[1:] in IMAGE_INPUTS:
            path = copies.folder / ("image" + suffix)
            path.write_bytes(copies.read(item))
            with TemporaryDirectory(dir=LOCAL) as tmp:
                return convert(copies.folder, path, Path(tmp) / "preview.png", None,
                               image_size=(720, 440)).read_bytes()
        with copies.stream(item) as stream:
            data = stream.read(65536)
        if data.startswith(b"EN\xa1b\0") and item.size <= 8 << 20:
            root = section(copies.read(item))
            ET.indent(root)
            return ET.tostring(root, encoding="unicode")[:65536]
        if b"\0" not in data:
            return data.decode("utf-8-sig", "replace")
        return "\n".join(f"{i:06x}   {data[i:i+16].hex(' ')}" for i in range(0, min(len(data), 4096), 16))


class PCBrowser(ttk.Frame):
    def __init__(self, studio, ships=False, war_thunder=False, wot=False):
        self.reader = WorldOfTanks if wot else Catalog
        self.war_thunder = war_thunder
        self.ships = ships
        self.game = "War Thunder" if war_thunder else "Мир кораблей" if ships else self.reader.game
        super().__init__(studio.content)
        self.app = studio
        self.tr = studio.tr
        self.catalog = None
        self.timer = None
        self.rows = []
        self.queries = {}
        self.mode = None
        self.start = 0
        filters = ttk.Frame(self)
        filters.pack(fill="x", pady=(0, 10))
        self.levels = LevelBar(self, self.tr, self.refresh, war_thunder)
        self.model_bar = LevelBar(self, self.tr, self.refresh, war_thunder)
        self.model_levels = None
        self.card_jobs = {}
        self.card_timer = None
        self.images = {}
        self.query = tk.StringVar()
        ttk.Label(filters, text="Поиск").pack(side="left", padx=(0, 8))
        ttk.Entry(filters, textvariable=self.query).pack(side="left", expand=True, fill="x", ipady=4)
        self.query.trace_add("write", self.schedule)
        self.kind = ttk.Combobox(filters, values=["Все классы", *(WT_KINDS if war_thunder else KINDS if ships else CLASSES).values()],
                                 width=19, state="readonly")
        self.nation = ttk.Combobox(filters, values=["Все нации"], width=19, state="readonly")
        self.reset = ttk.Button(filters, text="Сбросить", command=self.clear)
        self.nations = {}
        for box in (self.kind, self.nation):
            box.current(0)
            box.bind("<<ComboboxSelected>>", self.refresh)
        self.table = table = ttk.Frame(self)
        table.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(table, columns=("name", "type", "nation", "path"), show="headings",
                                 selectmode="browse", height=7)
        self.bar = ttk.Scrollbar(table, command=self.scroll)
        self.bar.pack(side="right", fill="y")
        self.tree.configure(yscrollcommand=self.position)
        self.tree.bind("<Home>", lambda _: self.jump(0))
        self.tree.bind("<End>", lambda _: self.jump(len(self.rows) - 1))
        self.tree.pack(fill="both", expand=True)
        self.tree.column("#0", width=184, stretch=False, anchor="center")
        self.tree.tag_configure("stripe", background="#1b2637")
        self.tree.heading("#0", text="Вид")
        for key, width in zip(self.tree["columns"], (270, 134, 135, 186)):
            self.tree.column(key, width=width, minwidth=60, stretch=key in ("name", "path"))
        self.tree.bind("<<TreeviewSelect>>", self.selected)
        self.tree.bind("<Double-1>", self.activate)
        self.detail = ttk.Label(self, style="Muted.TLabel", wraplength=850)
        self.detail.pack(anchor="w", pady=8)
        bottom = ttk.Frame(self)
        bottom.pack(fill="x")
        self.count = ttk.Label(bottom)
        self.count.pack(side="left", padx=4)
        self.buttons = {}
        for key, label in (("open", "Открыть в Blender"), ("save", "Сохранить .blend"),
                           ("copy", "Копировать…"), ("preview", "Просмотр"), ("parts", "Детали")):
            button = ttk.Button(bottom, text=label, command=lambda key=key: self.action(key),
                                style="Accent.TButton" if key == "open" else "TButton")
            button.pack(side="right", padx=3)
            self.buttons[key] = button

    def scan(self):
        path = getattr(self.app.settings, self.app.game_key)
        if not path:
            self.app.choose_game()
            path = getattr(self.app.settings, self.app.game_key)
        if path:
            reader = WarThunder if self.war_thunder else Ships if self.ships else self.reader
            key = self.app.game_key

            def work():
                if self.war_thunder:
                    from .dagor_textures import _load_table
                    _load_table.cache_clear()
                    thumbnail.cache_clear()
                catalog = reader(path, self.app.events.put)
                return catalog, inventory(key, catalog)

            def done(result):
                catalog, changes = result
                self.app.set_changes(changes)
                self.loaded(catalog)
                self.app.report_changes(changes)

            self.app.submit(f"Сканирование «{self.game}»…", work, done)

    def loaded(self, catalog):
        self.model_levels = None
        self.catalog = catalog
        self.queries.clear()
        self.nations.clear()
        self.mode = None
        self.clear()
        for warning in catalog.warnings:
            self.app.log_line(warning)
        self.app.log_line(f"{self.game}   •   Записей {len(catalog.tanks):,}   •   Файлы {len(catalog.files):,}"
                          f"   •   Предупреждения {len(catalog.warnings)}")

    def clear(self):
        self.app.new_only.set(False)
        self.levels.value = None
        self.model_bar.value = None
        self.kind.current(0)
        self.nation.current(0)
        self.query.set("")
        self.refresh()

    def schedule(self, *_):
        if self.timer:
            self.after_cancel(self.timer)
        self.timer = self.after(250, self.refresh)

    def refresh(self, *_):
        if self.timer:
            self.after_cancel(self.timer)
            self.timer = None
        if self.app.pc is not self or self.app.view not in ("pc_tanks", "pc_models", "pc_files"):
            return
        self.tanks = self.app.view == "pc_tanks"
        self.models = self.app.view == "pc_models"
        if self.mode != self.app.view:
            self.queries[self.mode] = self.query.get()
            self.nations[self.mode] = self.app.combo_sources[self.nation][max(0, self.nation.current())]
            self.mode = self.app.view
            self.query.set(self.queries.get(self.mode, ""))
            self.after_cancel(self.timer)
            self.timer = None
            options = ["Все нации"]
            if self.catalog:
                options.extend(sorted(self.catalog.countries.values()))
            if self.models:
                options.append("Прочие модели")
            self.app.combo_sources[self.nation] = options
            self.nation.configure(values=[self.tr(x) for x in options], height=len(options))
            choice = self.nations.get(self.mode)
            self.nation.current(options.index(choice) if choice in options else 0)
        self.model_bar.pack_forget()
        if self.models:
            self.model_bar.pack(fill="x", before=self.table, pady=(0, 10))
        self.levels.pack_forget()
        if self.tanks:
            self.levels.pack(fill="x", before=self.table, pady=(0, 10))
        self.tree.configure(show="tree headings" if self.tanks else "headings",
                            style="Card.Treeview" if self.tanks and (self.ships or self.war_thunder) else "Tank.Treeview" if self.tanks else "Treeview")
        for box in (self.kind, self.nation, self.reset):
            box.pack_forget()
        for box in (self.kind, self.nation, self.reset):
            if self.tanks or box is self.reset or (self.models and box is self.nation):
                box.pack(side="left", padx=(8, 0))
        labels = ("Корабль" if self.ships else "Машина", "Класс", "Нация", "Индекс") if self.tanks else (
            ("Модель", "Тип ресурса", "Нация / раздел", "Файл") if self.models else ("Файл", "Формат", "КБ", "Путь"))
        for col, title in zip(self.tree["columns"], labels):
            self.tree.heading(col, text=self.tr(title))
        nation = self.app.combo_sources[self.nation][max(0, self.nation.current())] if self.nation.current() else ""
        if self.catalog:
            if self.models and not nation and not self.query.get().strip():
                self.rows = self.catalog.models
            elif not self.models and not self.tanks and not self.query.get().strip():
                self.rows = self.catalog.files
            else:
                mode = "Техника" if self.tanks else "Модели" if self.models else "Файлы"
                self.rows = list(self.catalog.search(self.query.get(), mode,
                                 self.app.combo_sources[self.kind][self.kind.current()] if self.tanks and self.kind.current() else "",
                                 "other" if nation == "Прочие модели" else nation))
        else:
            self.rows = []
        if self.app.new_only.get():
            changes = self.app.changes[self.app.game_key]
            added = changes.vehicles if self.tanks else changes.files
            self.rows = [row for row in self.rows if row.key in added]
        if self.tanks:
            self.rows = self.levels.filter(self.rows)
            cards = self.catalog.cards if self.war_thunder and self.catalog else {}
            self.rows.sort(key=lambda t: (int(t.level) if t.level.isdecimal() else 999,
                                          not (t.icon or t.path in cards)))
        elif self.models:
            if self.model_levels is None and self.catalog:
                if self.war_thunder:
                    self.model_levels = {id(t.config): (t.level,) for t in self.catalog.tanks if t.level}
                else:
                    folders = {key: tuple({t.level for t in tanks if t.level})
                               for key, tanks in self.catalog.by_folder.items()}
                    self.model_levels = {id(f): levels for f in self.catalog.models
                                         if (levels := folders.get(model_folder(f.path)))}
            self.rows = self.model_bar.filter(self.rows, self.model_levels or {})
        self.render(0)

    def values(self, row):
        if self.tanks:
            return (f"{badge(row.level)}   {row.name}", self.tr(CLASSES.get(row.kind, row.kind)), self.tr(self.catalog.countries[row.nation]), row.code)
        path = Path(row.path)
        if not self.models:
            return path.name, path.suffix, f"{row.size / 1024:,.1f}", row.path
        if self.war_thunder:
            from .wt_names import tank_name
            name = tank_name(path.stem, row.nation) if row.kind == "Танки" else path.stem
            return name, self.tr(row.kind), self.tr(self.catalog.countries.get(row.nation, "Прочее")), Path(row.package).name
        folder = model_folder(row.path)
        variants = self.catalog.by_folder.get(folder)
        title = model_label(row.path)
        if variants:
            if self.ships:
                section_name = path.stem.rsplit("_", 1)[-1]
                title = {"Bow": "Нос", "Stern": "Корма", "MidFront": "Передняя секция",
                         "MidBack": "Задняя секция"}.get(section_name, "Общая модель")
            title = variants[0].name + " · " + self.tr(title)
        group = GROUPS.get(row.path.split("/")[0].lower(), "Прочее")
        country = self.catalog.countries.get(model_country(folder), group)
        fmt = path.suffix.lower()
        kind = "Описание" if fmt == ".model" else "Материалы" if fmt.startswith(".visual") else "Сетка"
        return title, self.tr(kind), self.tr(country), path.name

    def render(self, top):
        # Keep the entire vehicle list native. For large resource lists, position
        # a moving window around the requested row and map the thumb to all rows.
        total = len(self.rows)
        top = max(0, min(top, total - 1))
        length = total if self.tanks else min(240, total)
        start = min(max(0, top - 80), total - length)
        self.start, self.length = start, length
        self.tree.delete(*self.tree.get_children())
        self.images = {}
        for i in range(start, start + length):
            row = self.rows[i]
            self.tree.insert("", "end", iid=str(i), values=self.values(row),
                             tags=("stripe",) if i % 2 else ())
        self.schedule_cards()
        self.tree.yview_moveto((top - start) / max(length, 1))
        self.count.configure(text=f"{self.tr('Найдено')} {total:,}".replace(",", " ") if total else self.tr("Нет результатов"))
        self.selected()

    def schedule_cards(self):
        if self.card_timer is None and self.rows and self.tanks:
            self.card_timer = self.after(30, self.draw_cards)

    def draw_cards(self):
        self.card_timer = None
        if not self.winfo_ismapped() or not self.tanks or not self.rows or not self.catalog:
            return
        first, last = self.tree.yview()
        lo = max(0, int(first * len(self.rows))-1)
        hi = min(len(self.rows), int(last * len(self.rows))+3)
        for i in list(self.images):
            if not lo <= i < hi:
                if self.tree.exists(str(i)):
                    self.tree.item(str(i), image="")
                del self.images[i]
        pending = False
        completed = {key for key, job in self.card_jobs.items() if job.done()}
        for i in range(lo, hi):
            if i in self.images:
                continue
            row = self.rows[i]
            card = self.catalog.cards.get(row.path) if self.war_thunder else None
            if card:
                if card not in self.card_jobs and len(self.card_jobs) < 6:
                    self.card_jobs[card] = self.app.icon_executor.submit(thumbnail, *card)
                job = self.card_jobs.get(card)
                if job is None or not job.done():
                    pending = True
                    continue
                try:
                    data = job.result()
                except Exception:
                    data = b""
            else:
                data = row.icon
            self.images[i] = None
            if data:
                try:
                    img = tk.PhotoImage(data=data)
                    factor = max(1, (img.width()+175)//176, (img.height()+87)//88)
                    self.images[i] = img.subsample(factor) if factor > 1 else img
                    self.tree.item(str(i), image=self.images[i])
                except tk.TclError:
                    pass
        for key in completed:
            del self.card_jobs[key]
        if pending:
            self.schedule_cards()

    def scroll(self, action, amount, unit=None):
        if action == "moveto" and not self.tanks:
            self.render(round(float(amount) * len(self.rows)))
        elif action == "moveto":
            self.tree.yview_moveto(float(amount))
        else:
            self.tree.yview_scroll(int(amount), unit)

    def position(self, first, last):
        total = len(self.rows)
        if not total:
            self.bar.set(0, 1)
            return
        top = self.start + round(float(first) * self.length)
        stop = self.start + round(float(last) * self.length)
        self.bar.set(top / total, stop / total)
        self.schedule_cards()
        if ((self.start and top - self.start < 15) or
                (self.start + self.length < total and self.start + self.length - stop < 15)):
            focus = self.tree.focus()
            selected = self.tree.selection()
            self.render(top)
            if focus and self.tree.exists(focus):
                self.tree.focus(focus)
            if selected and self.tree.exists(selected[0]):
                self.tree.selection_set(selected[0])

    def jump(self, index):
        if self.rows:
            if not self.tree.exists(str(index)):
                self.render(index)
            self.tree.see(str(index))
            self.tree.focus(str(index))
            self.tree.selection_set(str(index))
        return "break"

    def selected(self, *_):
        ids = self.tree.selection()
        row = self.rows[int(ids[0])] if ids else None
        self.detail.configure(text=row.key if row else self.tr("Выберите строку" if self.catalog else
                                                       "Нажмите «Сканировать ресурсы»"))
        if row and self.tanks:
            self.detail.configure(text=f"{row.code}  •  {row.folder or row.path}")
        model = row and (row.config and row.folder in self.catalog.available if self.tanks else row.path.lower().endswith(MODELS + (".geometry", ".dynmodel")))
        for key, btn in self.buttons.items():
            enabled = row and (self.tanks if key == "parts" else not self.tanks if key in ("copy", "preview") else model)
            btn.state(["!disabled" if enabled or (key == "preview" and self.tanks and row) else "disabled"])
        return row

    def activate(self, event):
        if self.tree.identify_row(event.y):
            self.action("open" if not self.buttons["open"].instate(["disabled"]) else
                        "parts" if self.tanks else "preview")

    def show_card(self, row, picture, stats=()):
        catalog = self.catalog
        window, left = vehicle_card(self, self.app, row, picture,
                                    catalog.countries[row.nation], self.levels.label, stats, root=catalog.root)
        if row.config and row.folder in catalog.available:
            def layers():
                open_layers(self.app, catalog, row, lambda exe, dest: catalog.export(
                    row, exe, dest, use_textures=False))
            ttk.Button(left, text=self.tr("3D-слои ↗"), command=layers).pack(anchor="w", pady=4)
            ttk.Button(left, text=self.tr("Открыть 3D в Blender"),
                       command=lambda: self.action("open", row, catalog)).pack(anchor="w")

    def action(self, key, vehicle=None, source=None):
        if vehicle is not None:
            if self.app.future or source is not self.catalog:
                return
            row = vehicle
        else:
            row = self.selected()
            if not row or self.app.future or self.buttons[key].instate(["disabled"]):
                return
        catalog = self.catalog
        if key == "preview" and self.tanks:
            def prepare():
                picture = row.icon
                if self.war_thunder and row.path in catalog.cards:
                    try:
                        picture = thumbnail(*catalog.cards[row.path], large=True) or picture
                    except (OSError, TimeoutExpired):
                        pass
                return picture, desktop_stats(catalog, row, self.ships, self.war_thunder)

            self.app.submit(self.tr("Просмотр"), prepare,
                            lambda result: self.show_card(row, *result) if catalog is self.catalog else None)
            return
        if key == "preview":
            self.app.submit("Чтение файла…", lambda: preview(catalog, row),
                            lambda result: self.display(row, result))
            return
        if key == "parts":
            self.app.new_only.set(False)
            self.model_bar.value = None
            self.queries["pc_models"] = row.folder + "::" if self.war_thunder else (row.folder or row.path) + "/"
            self.nations.pop("pc_models", None)
            self.app.show("pc_models")
            return
        if key == "copy":
            dest = filedialog.asksaveasfilename(parent=self, initialfile=Path(row.path).name)
            if dest:
                self.app.submit("Копирование…", lambda: catalog.extract(row, dest),
                                lambda path: self.app.log_line(f"Сохранено {path}"))
            return
        blender = self.app.require_blender()
        if not blender:
            return
        if key == "open":
            dest = (LOCAL.parent / self.app.game_key) / (uuid4().hex + ".blend")
        else:
            stem = Path(row.path).stem
            if isinstance(catalog, WorldOfTanks) and isinstance(row, Tank):
                import re
                stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", row.name).strip(" .") or stem
            dest = filedialog.asksaveasfilename(parent=self, initialfile=stem + ".blend",
                                                defaultextension=".blend")
            if not dest:
                return

        def done(path):
            if key == "open":
                self.app.launch_blender(blender, path)
            self.app.log_line(f"Сохранено {path}")

        self.app.submit("Копирование пакетов и сборка в Blender…", lambda: catalog.export(row, blender, dest, use_textures=self.app.settings.textures), done)
