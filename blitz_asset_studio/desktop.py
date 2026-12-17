"""Russian Windows desktop interface for browsing and preparing assets."""

from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from math import ceil, floor
from pathlib import Path
from queue import Empty, SimpleQueue
import os
import subprocess
from tempfile import mkdtemp
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .animation import read_clip
from .audio import bank_media, extract_bank
from .camouflage import GROUPS as CAMO_GROUPS, choices_for_asset, index_camouflages, read_camouflages
from .catalog import CATEGORIES, NATIONS, animation_label, motion_label, scan
from .desktop_pc import PCBrowser
from .formats import SCENES, inspect_file, unpacked_name
from .geometry import export_blend
from .desktop_levels import LevelBar, badge
from .catalog_updates import Changes, inventory
from .i18n import LANGUAGES, translate
from .hangar_catalog import build_hangar_index
from .map_catalog import build_map_pictures, map_art_label, map_folder
from .media import AUDIO_INPUTS, IMAGE_INPUTS, convert, listen
from .game_stats import blitz_stats, blitz_layer_profile
from .layers import open_layers
from .desktop_card import vehicle_card
from .model_preview import (THUMBNAIL_SIZE, describe_model, find_animation_scene, hangar_picture,
                            motion_choices, picture_preview, thumbnail)
from .player import launch_player, prepare_playable
from .settings import load, save
from .tank_catalog import Tank, TankIndex, build_tank_index, scene_ids
from .unpack import input_path, prepared_copy, unpack_batch


GAME_KEYS = ("game", "tanki", "korabli", "war_thunder", "wg_blitz", "wot", "crossout")
BLITZ_KEYS = ("game", "wg_blitz")
BG = "#10151e"
PANEL = "#161e2c"
CONTROL = "#233247"
TEXT = "#f3f6ff"
MUTED = "#a5b6d1"
ACCENT = "#ffbc68"
PAGE_SIZE = 300
THUMBNAIL_WORKERS = 3
THUMBNAIL_CACHE_SIZE = 384
ROW_ACTION = "Действия ▾"


class Studio:
    def __init__(self, window):
        self.window = window
        self.settings = load()
        self.blitz_key = "game"
        self.blitz_cache = {}
        self.other_ids = None
        self.exclusive = tk.BooleanVar()
        self.catalog = None
        self.tanks = TankIndex([])
        self.camouflages = {}
        self.hangars = {}
        self.map_pictures = {}
        self.page = 0
        self.view = "all"
        self.listed = []
        self.matches = []
        self.query = tk.StringVar()
        self.extension = tk.StringVar()
        self.nation = tk.StringVar()
        self.tank_files = tk.BooleanVar()
        self.hangar_files = tk.BooleanVar()
        self.hangar_kind = tk.StringVar(value="Все")
        self.sorting = {}
        self.status = tk.StringVar(value="Выберите папку игры и запустите сканирование")
        self.details = tk.StringVar()
        self.events = SimpleQueue()
        self.executor = ThreadPoolExecutor(max_workers=1)
        self.icon_executor = ThreadPoolExecutor(max_workers=THUMBNAIL_WORKERS)
        self.icon_jobs = {}
        self.hangar_jobs = set()
        self.icons = OrderedDict()
        self.icon_timer = None
        self.show_picture_column = False
        width, height = THUMBNAIL_SIZE
        self.empty_thumbnail = tk.PhotoImage(master=window, width=width, height=height)
        self.future = None
        self.on_done = None
        self.search_timer = None
        self.actions = []
        self.window.title("Blitz Asset Studio")
        self.window.iconbitmap(default=str(Path(__file__).with_name("studio.ico")))
        self.window.geometry("1340x820")
        self.window.minsize(1160, 660)
        self.window.configure(bg=BG)
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.style()
        self.build()
        self.captions = {}
        self.combo_sources = {}
        self.collect_labels(window)
        self.localize()
        self.switch_game()
        for field in (self.query, self.extension, self.nation, self.hangar_kind):
            field.trace_add("write", self.schedule_search)
        self.poll_timer = self.window.after(100, self.poll)

    def tr(self, text):
        return translate(text, self.settings.language)

    def collect_labels(self, parent):
        # Capture fixed captions once. Model names, paths and log entries stay verbatim.
        for child in parent.winfo_children():
            if isinstance(child, (ttk.Button, ttk.Checkbutton, ttk.Label)) and child.cget("text"):
                self.captions[child] = child.cget("text")
            elif isinstance(child, ttk.Combobox) and child not in (self.language, self.selector):
                self.combo_sources[child] = tuple(child["values"])
            self.collect_labels(child)

    def localize(self):
        for widget, source in self.captions.items():
            widget.configure(text=self.tr(source))
        self.nav["pc_tanks"].configure(text=self.tr(self.sections["pc_tanks"]))
        for box, choices in self.combo_sources.items():
            index = box.current()
            box.configure(values=[self.tr(value) for value in choices])
            if index >= 0:
                box.current(index)
        self.tree.heading("actions", text=self.tr("Действия"))
        for pane in (self.tanki, self.wot, self.korabli, self.war_thunder):
            pane.tree.heading("#0", text=self.tr("Вид"))

    def preferences(self, *_):
        lang = tuple(LANGUAGES)[self.language.current()]
        changed = lang != self.settings.language
        self.settings.language = lang
        self.settings.textures = self.texture_option.get()
        if changed:
            self.localize()
            self.update_game_path()
            self.show(self.view)
            self.status.set(self.tr("Выберите ресурс или запустите сканирование"))
        try:
            save(self.settings)
        except OSError as exc:
            self.log_line(str(exc))

    def style(self):
        style = ttk.Style(self.window)
        style.theme_use("clam")
        style.configure(".", font=("Segoe UI", 10), background=BG, foreground=TEXT)
        style.configure("TFrame", background=BG)
        style.configure("Sidebar.TFrame", background=PANEL)
        style.configure("TButton", background=CONTROL, foreground=TEXT, padding=(10, 7), borderwidth=0)
        style.map("TButton", background=[("active", "#354b69")], foreground=[("disabled", MUTED)])
        style.configure("Accent.TButton", background=ACCENT, foreground="#101b20")
        style.map("Accent.TButton", background=[("active", "#ffd093")])
        style.configure("Nav.TButton", background=PANEL, anchor="w", padding=(12, 7))
        style.configure("Selected.Nav.TButton", background=CONTROL, foreground=ACCENT)
        style.configure("TLabel", background=BG, foreground=TEXT)
        style.configure("Title.TLabel", font=("Segoe UI", 23, "bold"))
        style.configure("Muted.TLabel", foreground=MUTED)
        style.configure("Clip.TLabel", background=PANEL, padding=(12, 8))
        style.configure("Brand.TLabel", background=PANEL, foreground=ACCENT, font=("Segoe UI", 13, "bold"))
        style.configure("TEntry", background=CONTROL, fieldbackground=CONTROL, insertcolor=TEXT)
        style.configure("TCombobox", fieldbackground=CONTROL, selectbackground=CONTROL)
        style.map("TCombobox", fieldbackground=[("readonly", CONTROL)], foreground=[("readonly", TEXT)])
        style.configure("Treeview", background=PANEL, fieldbackground=PANEL, foreground=TEXT, rowheight=31)
        style.configure("Tank.Treeview", rowheight=64, font=("Segoe UI", 10))
        style.configure("Card.Treeview", rowheight=92, font=("Segoe UI", 10), indent=0)
        style.configure("Level.TButton", padding=(4, 5), font=("Segoe UI Semibold", 10))
        style.configure("Active.Level.TButton", background=ACCENT, foreground=BG)
        style.map("Active.Level.TButton", background=[("active", "#ffcf91")])
        style.configure("TCheckbutton", background=BG, foreground=TEXT)
        style.map("TCheckbutton", background=[("active", CONTROL)])
        style.configure("TScrollbar", background=CONTROL, troughcolor=BG, borderwidth=0, arrowsize=13)
        style.configure("Treeview", borderwidth=0)
        style.configure("TProgressbar", thickness=4, borderwidth=0)
        style.configure("Treeview.Heading", padding=(5, 7), font=("Segoe UI Semibold", 10), background=CONTROL, foreground=TEXT, relief="flat")
        style.map("Treeview", background=[("selected", "#354c6d")], foreground=[("selected", TEXT)])
        style.configure("Horizontal.TProgressbar", background=ACCENT, troughcolor=CONTROL)

    def build(self):
        rail = ttk.Frame(self.window, style="Sidebar.TFrame", padding=(16, 20))
        rail.pack(side="left", fill="y")
        brand = tk.Canvas(rail, width=194, height=48, background=PANEL, highlightthickness=0)
        brand.pack(fill="x", pady=(0, 10))
        self.logo = tk.PhotoImage(master=self.window, file=str(Path(__file__).with_name("studio.png")))
        brand.create_image(24, 24, image=self.logo)
        brand.create_text(56, 14, anchor="w", text="BLITZ", fill=TEXT, font=("Segoe UI", 14, "bold"))
        brand.create_text(57, 33, anchor="w", text="A S S E T   S T U D I O", fill=MUTED, font=("Segoe UI", 9))
        self.nav = {}
        self.selector = ttk.Combobox(rail, values=("Tanks Blitz", "Мир танков", "Мир кораблей", "War Thunder", "WoT Blitz · WG Steam", "World of Tanks", "Crossout"), width=22, state="readonly")
        self.selector.current(0)
        self.selector.pack(fill="x", pady=(0, 10))
        self.selector.bind("<<ComboboxSelected>>", self.switch_game)
        self.actions.append(self.selector)
        self.builder = None
        self.builder_button = self.button(rail, "Конструктор 3D", self.open_builder)
        self.builder_button.pack(fill="x", pady=(0, 6))
        self.language = ttk.Combobox(rail, values=tuple(LANGUAGES.values()), height=len(LANGUAGES), width=18, state="readonly")
        self.language.current(tuple(LANGUAGES).index(self.settings.language))
        self.language.pack(fill="x", pady=(0, 6))
        self.language.bind("<<ComboboxSelected>>", self.preferences)
        self.texture_option = tk.BooleanVar(value=self.settings.textures)
        textures = ttk.Checkbutton(rail, text="Текстуры в Blender", variable=self.texture_option,
                                   command=self.preferences)
        textures.pack(fill="x", pady=(0, 6))
        self.actions.extend((self.language, textures))
        self.sections = {**CATEGORIES, "pc_tanks": "Техника", "pc_models": "3D-модели", "pc_files": "Все файлы",
                         "settings": "Настройки", "log": "Журнал операций"}
        for key, label in self.sections.items():
            button = ttk.Button(rail, text=label, style="Nav.TButton", command=lambda key=key: self.show(key))
            button.pack(fill="x", pady=2)
            self.nav[key] = button

        body = ttk.Frame(self.window, padding=(24, 20))
        body.pack(side="left", fill="both", expand=True)
        header = ttk.Frame(body)
        header.pack(fill="x", pady=(0, 12))
        self.title = ttk.Label(header, style="Title.TLabel")
        self.title.pack(side="left")
        self.replay_button = self.button(header, "Реплеи", self.open_replay)
        self.button(header, "Сканировать ресурсы", self.scan_game, accent=True).pack(side="right")
        self.button(header, "Выбрать папку игры", self.choose_game).pack(side="right", padx=(0, 8))
        row = ttk.Frame(body)
        row.pack(fill="x", pady=(0, 10))
        self.button(row, "Обновить каталог · F5", self.update_catalog).pack(side="right")
        self.window.bind("<F5>", self.update_catalog)
        self.changes = {}
        self.new_only = tk.BooleanVar()
        self.new_toggle = ttk.Checkbutton(row, text="Только новое", variable=self.new_only,
                                          command=self.filter_updates)
        self.new_toggle.pack(side="right", padx=12)
        self.new_toggle.state(["disabled"])
        self.game_path = ttk.Label(row, style="Muted.TLabel")
        self.game_path.pack(side="left", fill="x", expand=True)

        self.content = ttk.Frame(body)
        self.content.pack(fill="both", expand=True)
        self.browser = self.build_browser()
        self.tanki = self.pc = PCBrowser(self)
        self.wot = PCBrowser(self, wot=True)
        self.korabli = PCBrowser(self, ships=True)
        self.war_thunder = PCBrowser(self, war_thunder=True)
        from .desktop_crossout import CrossoutBrowser
        self.crossout = CrossoutBrowser(self)
        self.form = self.build_settings()
        self.log_panel = ttk.Frame(self.content)
        self.log = tk.Text(self.log_panel, bg=PANEL, fg=TEXT, relief="flat", padx=12, pady=10,
                           wrap="word", state="disabled", font=("Consolas", 10))
        self.log.pack(fill="both", expand=True)
        self.progress = ttk.Progressbar(body, mode="indeterminate")
        self.progress.pack(fill="x", pady=(15, 8))
        ttk.Label(body, textvariable=self.status, style="Muted.TLabel").pack(anchor="w")
        self.update_game_path()

    def button(self, parent, label, command, accent=False):
        button = ttk.Button(parent, text=label, command=command,
                            style="Accent.TButton" if accent else "TButton")
        self.actions.append(button)
        return button

    def build_browser(self):
        pane = ttk.Frame(self.content)
        filters = ttk.Frame(pane)
        filters.pack(fill="x", pady=(0, 10))
        ttk.Label(filters, text="Название или путь").pack(side="left", padx=(0, 6))
        ttk.Entry(filters, textvariable=self.query, width=25).pack(side="left", padx=(0, 14), ipady=3)
        self.file_filter = ttk.Frame(filters)
        ttk.Label(self.file_filter, text="Расширение").pack(side="left", padx=(0, 6))
        ttk.Entry(self.file_filter, textvariable=self.extension, width=8).pack(side="left", ipady=3)
        self.nation_filter = ttk.Frame(filters)
        ttk.Label(self.nation_filter, text="Нация").pack(side="left", padx=(0, 6))
        self.country = ttk.Combobox(self.nation_filter, width=15, state="readonly", textvariable=self.nation,
                     values=["", *sorted(set(NATIONS.values()))])
        self.country.pack(side="left")
        self.files_toggle = ttk.Checkbutton(filters, text="Показать файлы", variable=self.tank_files,
                                            command=self.update_filters)
        self.hangar_filter = ttk.Combobox(filters, width=16, state="readonly", textvariable=self.hangar_kind,
                                         values=("Все", "Ангары", "Кастомизация"))

        table = ttk.Frame(pane)
        table.pack(fill="both", expand=True)
        self.levels = LevelBar(pane, self.tr, self.refresh_search)
        self.only_here = ttk.Checkbutton(self.levels, text="Только здесь", variable=self.exclusive,
                                        command=self.refresh_search)
        self.blitz_table = table
        self.tree = ttk.Treeview(table, columns=("name", "format", "nation", "size", "actions"),
                                 show="headings", selectmode="extended")
        self.tree.tag_configure("stripe", background="#1b2637")
        self.tree.heading("#0", text="Танк", command=lambda: self.sort_by("tank"))
        self.tree.column("#0", width=236, minwidth=160, stretch=False)
        for key, width in (
            ("name", 270), ("format", 96), ("nation", 102), ("size", 94),
        ):
            self.tree.heading(key, command=lambda key=key: self.sort_by(key))
            self.tree.column(key, width=width, stretch=key == "name")
        self.tree.heading("actions", text="Действия")
        self.tree.column("actions", width=108, minwidth=108, anchor="center", stretch=False)
        self.row_menu = tk.Menu(self.tree, tearoff=False)
        scroll = ttk.Scrollbar(table, orient="vertical", command=self.tree.yview)

        def scrolling(first, last):
            scroll.set(first, last)
            self.schedule_icons()

        self.tree.configure(yscrollcommand=scrolling)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.tree.bind("<Configure>", lambda _event: self.schedule_icons())
        self.tree.bind("<<TreeviewSelect>>", lambda _event: self.selection_changed())
        self.tree.bind("<Button-1>", self.click_row_action)
        self.tree.bind("<Button-3>", self.click_row_menu)
        for key in ("<Return>", "<Menu>", "<Shift-F10>"):
            self.tree.bind(key, self.keyboard_row_menu)

        footer = ttk.Frame(pane)
        footer.pack(fill="x", pady=(8, 4))
        self.count = ttk.Label(footer, style="Muted.TLabel")
        self.count.pack(side="left")
        self.unpack_folder_button = self.button(footer, "Распаковать папку…", self.unpack_folder)
        self.unpack_folder_button.pack(side="left", padx=(14, 0))
        self.card_button = ttk.Button(footer, text="Просмотр", command=self.preview_selection)
        self.next = ttk.Button(footer, text="Следующая", command=lambda: self.move_page(1))
        self.next.pack(side="right")
        self.previous = ttk.Button(footer, text="Предыдущая", command=lambda: self.move_page(-1))
        self.previous.pack(side="right", padx=(0, 6))
        detail = ttk.Label(pane, textvariable=self.details, style="Muted.TLabel", wraplength=750)
        detail.pack(fill="x", pady=(4, 8))

        return pane

    def build_settings(self):
        pane = ttk.Frame(self.content)
        self.paths = {}
        for row, (key, label) in enumerate((
            ("game", "Tanks Blitz"), ("wg_blitz", "World of Tanks Blitz · Steam"),
            ("tanki", "Мир танков"), ("wot", "World of Tanks"), ("korabli", "Мир кораблей"),
            ("war_thunder", "War Thunder"), ("crossout", "Crossout"),
            ("dvpl", "Распаковщик DVPL"), ("blender", "Исполняемый файл Blender"),
        )):
            ttk.Label(pane, text=label).grid(row=row, column=0, sticky="w", pady=9, padx=(0, 12))
            field = tk.StringVar(value=getattr(self.settings, key))
            self.paths[key] = field
            ttk.Entry(pane, textvariable=field).grid(row=row, column=1, sticky="ew", ipady=4)
            self.button(pane, "Обзор…", lambda key=key: self.browse_setting(key)).grid(
                row=row, column=2, padx=(8, 0)
            )
        self.button(pane, "Сохранить настройки", self.save_form, accent=True).grid(
            row=len(self.paths), column=1, sticky="w", pady=12
        )
        pane.columnconfigure(1, weight=1)
        return pane

    def open_replay(self):
        from .desktop_replay import ReplayWindow
        dialog = getattr(self, 'replay_dialog', None)
        if dialog and dialog.window.winfo_exists():
            dialog.window.lift()
        else:
            self.replay_dialog = ReplayWindow(self)

    def switch_game(self, *_):
        self.game_key = GAME_KEYS[self.selector.current()]
        if self.game_key == 'game':
            self.replay_button.pack(side="left", padx=16)
        else:
            self.replay_button.pack_forget()
        self.is_pc = self.game_key not in BLITZ_KEYS
        self.set_changes(self.changes.get(self.game_key, Changes()))
        if not self.is_pc and self.blitz_key != self.game_key:
            self.blitz_cache[self.blitz_key] = (self.catalog, self.tanks, self.camouflages,
                                                self.hangars, self.map_pictures, self.other_ids)
            self.blitz_key = self.game_key
            (self.catalog, self.tanks, self.camouflages, self.hangars, self.map_pictures,
             self.other_ids) = self.blitz_cache.pop(self.blitz_key, (None, TankIndex([]), {}, {}, {}, None))
            self.levels.value = None
            self.exclusive.set(False)
            self.query.set("")
            self.country.current(0)
            self.tank_files.set(False)
        self.pc.pack_forget()
        self.pc = getattr(self, self.game_key) if self.is_pc else self.tanki
        self.builder_button.configure(text=self.tr("3D-модели" if self.pc is self.crossout else "Конструктор 3D"))
        self.sections["pc_files"] = "Файлы моделей" if self.pc is self.crossout else "Все файлы"
        self.nav["pc_files"].configure(text=self.tr(self.sections["pc_files"]))
        self.sections["pc_tanks"] = "Детали" if self.pc is self.crossout else "Корабли" if self.pc.ships else "Техника"
        self.nav["pc_tanks"].configure(text=self.tr(self.sections["pc_tanks"]))
        for key, button in self.nav.items():
            button.pack_forget()
            if key in ("settings", "log") or key.startswith("pc_") == self.is_pc:
                button.pack(fill="x", pady=2)
        self.update_game_path()
        self.show("pc_tanks" if self.is_pc else "tanks")
        self.status.set(self.tr("Выберите ресурс или запустите сканирование"))
        if self.pc is self.crossout:
            self.crossout.activate()

    def show(self, key):
        self.view = key
        self.title.configure(text=self.tr(self.sections[key]))
        for name, button in self.nav.items():
            button.configure(style="Selected.Nav.TButton" if name == key else "Nav.TButton")
        for pane in (self.form, self.browser, self.log_panel, self.pc):
            pane.pack_forget()
        if key.startswith("pc_"):
            self.pc.pack(fill="both", expand=True)
            self.pc.refresh()
            return
        panes = {"settings": self.form, "log": self.log_panel}
        panes.get(key, self.browser).pack(fill="both", expand=True)
        self.update_filters()

    @property
    def tank_rows(self):
        return self.view == "tanks" and not self.tank_files.get()

    @property
    def hangar_rows(self):
        return self.view == "hangars" and not self.hangar_files.get()

    def update_filters(self):
        self.levels.pack_forget()
        if self.tank_rows:
            self.levels.pack(fill="x", before=self.blitz_table, pady=(0, 10))
        self.file_filter.pack_forget()
        self.nation_filter.pack_forget()
        self.files_toggle.pack_forget()
        self.hangar_filter.pack_forget()
        if not (self.tank_rows or self.hangar_rows):
            self.file_filter.pack(side="left", padx=(0, 12))
        if self.view == "tanks":
            self.nation_filter.pack(side="left", padx=(0, 12))
            self.files_toggle.configure(variable=self.tank_files)
            self.files_toggle.pack(side="left")
        if self.view == "hangars":
            self.hangar_filter.pack(side="left", padx=(0, 12))
            self.files_toggle.configure(variable=self.hangar_files)
            self.files_toggle.pack(side="left")
        self.refresh_search()

    def schedule_search(self, *_):
        if self.search_timer is not None:
            self.window.after_cancel(self.search_timer)
        self.search_timer = self.window.after(180, self.refresh_search)

    def refresh_search(self):
        if self.search_timer is not None:
            self.window.after_cancel(self.search_timer)
            self.search_timer = None
        self.matches = []
        if self.tank_rows:
            self.matches = list(self.tanks.search(self.query.get(), self.combo_sources[self.country][max(0, self.country.current())]))
            self.only_here.pack_forget()
            if self.other_ids:
                self.only_here.pack(side="right")
                if self.exclusive.get():
                    self.matches = [t for t in self.matches if t.identifier.casefold() not in self.other_ids
                                    and t.game_id.casefold() not in self.other_ids]
            if self.new_only.get():
                added = self.changes[self.blitz_key].vehicles
                self.matches = [t for t in self.matches if t.scene.logical_path in added]
            self.matches = self.levels.filter(self.matches)
        elif self.catalog and self.view in CATEGORIES:
            nation = self.combo_sources[self.country][max(0, self.country.current())] if self.view == "tanks" else ""
            query = self.query.get()
            category = "all" if self.view == "hangars" else self.view
            ext = "" if self.hangar_rows else self.extension.get()
            candidates = self.catalog.search("", ext, category, nation)
            if self.view == "hangars":
                candidates = (asset for asset in candidates if self.match_hangar(asset))
            wanted_tanks = set(self.tanks.search(query)) if query else set()
            terms = query.casefold().split()
            if terms:
                self.matches = [asset for asset in candidates
                                if self.matches_text(asset, terms) or self.tanks.for_asset(asset) in wanted_tanks]
            else:
                self.matches = list(candidates)
            if self.new_only.get() and not self.is_pc:
                added = self.changes[self.blitz_key].files
                self.matches = [f for f in self.matches if f.logical_path in added]
        self.show_picture_column = self.view in {"tanks", "all", "textures", "animations", "hangars"}
        self.show_picture_column |= self.view in {"maps", "environment"}
        self.tree.configure(show="tree headings" if self.show_picture_column else "headings",
                            style="Tank.Treeview" if self.show_picture_column else "Treeview")
        self.apply_sort()
        self.page = 0
        self.render_page()

    def match_hangar(self, asset):
        model = self.hangar_for_asset(asset)
        kind = self.combo_sources[self.hangar_filter][max(0, self.hangar_filter.current())]
        if kind != "Все" and (model is None or model.decoration != (kind == "Кастомизация")):
            return False
        if self.hangar_rows:
            return model is not None and asset == model.scene
        return model is not None or asset.category == "hangars"

    def matches_text(self, asset, terms):
        model = self.hangar_for_asset(asset)
        label = f"{model.name} {model.kind}" if model else ""
        tank = self.tanks.for_asset(asset)
        name = tank.name if tank else ""
        text = f"{asset.path} {name} {label} {animation_label(asset)}".casefold()
        return all(term in text for term in terms)

    def apply_sort(self):
        column, descending = self.sorting.get((self.view, self.tank_rows or self.hangar_rows), self.default_sort())
        if column == "tank" and not self.show_picture_column:
            column, descending = "name", False
        keys = {
            "tank": lambda row: (
                self.view == "hangars" and bool((model := self.hangar_for_asset(self.file_for_row(row)))
                                                and model.decoration),
                int(row.level or 999) if isinstance(row, Tank) else 0,
                self.picture_label(row).casefold(),
            ),
            "name": lambda row: self.file_for_row(row).name.casefold(),
            "format": lambda row: "sc2 + scg" if isinstance(row, Tank) else row.format.casefold(),
            "nation": lambda row: row.nation.casefold(),
            "size": lambda row: row.size,
        }
        self.matches.sort(key=keys[column], reverse=descending)
        labels = {
            "tank": {"tanks": "Танк", "hangars": "Ангар или декор",
                     "textures": "Миниатюра / танк", "maps": "Карта"}.get(self.view, "Объект"),
            "name": "Файл",
            "format": "Формат",
            "nation": "Нация",
            "size": "Размер",
        }
        for key, label in labels.items():
            indicator = (" ↓" if descending else " ↑") if key == column else ""
            self.tree.heading("#0" if key == "tank" else key, text=self.tr(label) + indicator)

    def default_sort(self):
        return "tank" if self.view in {"tanks", "hangars"} else "name", False

    def sort_by(self, column):
        key = self.view, self.tank_rows or self.hangar_rows
        old_column, descending = self.sorting.get(key, self.default_sort())
        self.sorting[key] = (column, not descending if column == old_column else column == "size")
        self.apply_sort()
        self.page = 0
        self.render_page()

    def preview_selection(self):
        rows = self.selected_rows()
        if len(rows) == 1 and self.future is None:
            self.preview_model(rows[0])

    def render_page(self):
        if self.tank_rows:
            self.card_button.pack(side="left", padx=8)
        else:
            self.card_button.pack_forget()
        start = self.page * PAGE_SIZE
        self.listed = self.matches[start:start + PAGE_SIZE]
        self.tree.delete(*self.tree.get_children())
        for index, row in enumerate(self.listed):
            asset = self.file_for_row(row)
            tank = self.tank_for_row(row)
            activity = animation_label(asset) if self.view == "animations" else ""
            if isinstance(row, Tank):
                fmt = "SC2 + SCG"
            else:
                fmt = asset.format.upper() or "—"
                if asset.packed:
                    fmt += " · DVPL"
            self.tree.insert("", "end", iid=str(index), tags=("stripe",) if index % 2 else (), text=self.picture_label(row),
                             image=self.empty_thumbnail if self.show_picture_column else "", values=(
                                 f"{activity} · {asset.name}" if activity else asset.name,
                                 fmt, self.tr(tank.nation if tank else asset.nation),
                                 f"{row.size / 1024:,.1f} {self.tr('КБ')}",
                                 self.tr(ROW_ACTION),
                             ))
        self.tree.yview_moveto(0)
        end = start + len(self.listed)
        count = "Моделей нет" if self.tank_rows or self.hangar_rows else "Файлов нет"
        self.count.configure(text=f"{start + 1}–{end} {self.tr('из')} {len(self.matches):,}" if end else self.tr(count))
        self.previous.state(["!disabled" if self.page else "disabled"])
        self.next.state(["!disabled" if end < len(self.matches) else "disabled"])
        self.selection_changed()
        self.schedule_icons()

    def schedule_icons(self):
        if self.icon_timer is None:
            self.icon_timer = self.window.after(55, self.refresh_icons)

    def refresh_icons(self):
        self.icon_timer = None
        for key, job in list(self.icon_jobs.items()):
            if job.done():
                del self.icon_jobs[key]
                rendered = key in self.hangar_jobs
                self.hangar_jobs.discard(key)
                try:
                    picture = tk.PhotoImage(master=self.window, data=job.result())
                    self.icons[key] = picture.subsample(8) if rendered else picture
                except (OSError, ValueError, RuntimeError, tk.TclError):
                    self.icons[key] = None
        if self.catalog and self.show_picture_column and self.listed and self.tree.winfo_ismapped():
            first, last = self.tree.yview()
            size = len(self.listed)
            root, dvpl, blender = self.catalog.root, self.tool(), self.blender_tool()
            for index in range(floor(first * size), min(ceil(last * size), size)):
                row = self.listed[index]
                asset = self.file_for_row(row)
                tank = self.tank_for_row(row)
                picture = (tank.picture if tank else None) or self.map_picture(asset)
                if self.view == "textures" and asset.format in IMAGE_INPUTS:
                    picture = asset
                hangar = self.hangar_for_asset(asset) if self.view in {"hangars", "animations"} else None
                if picture:
                    key = root, picture.path, dvpl
                elif hangar and blender and blender.is_file():
                    key = root, hangar.scene.path, dvpl, blender
                else:
                    continue
                if key in self.icons:
                    self.icons.move_to_end(key)
                    if (icon := self.icons[key]) is not None:
                        self.tree.item(str(index), image=icon)
                elif key not in self.icon_jobs and len(self.icon_jobs) < THUMBNAIL_WORKERS:
                    if picture:
                        self.icon_jobs[key] = self.icon_executor.submit(thumbnail, root, picture, dvpl)
                    elif not self.hangar_jobs:
                        self.hangar_jobs.add(key)
                        self.icon_jobs[key] = self.icon_executor.submit(hangar_picture, root, hangar, dvpl, blender)
        while len(self.icons) > THUMBNAIL_CACHE_SIZE:
            self.icons.popitem(last=False)
        if self.icon_jobs:
            self.schedule_icons()

    @staticmethod
    def file_for_row(row):
        return row.scene if isinstance(row, Tank) else row

    def tank_for_row(self, row):
        return row if isinstance(row, Tank) else self.tanks.for_asset(row)

    def hangar_for_asset(self, asset):
        return self.hangars.get(asset.logical_path.casefold())

    def map_picture(self, asset):
        return self.map_pictures.get(map_folder(asset))

    def picture_label(self, row):
        if tank := self.tank_for_row(row):
            return f"{badge(tank.level)}   {tank.name}" if self.tank_rows else tank.name
        if hangar := self.hangar_for_asset(self.file_for_row(row)):
            return hangar.name
        asset = self.file_for_row(row)
        return map_art_label(asset) if self.map_picture(asset) else ""

    def move_page(self, offset):
        self.page += offset
        self.render_page()

    def selected_rows(self):
        return [self.listed[int(item)] for item in self.tree.selection()]

    def selection_changed(self):
        rows = self.selected_rows()
        detail = ""
        if len(rows) == 1:
            row = rows[0]
            asset = self.file_for_row(row)
            detail = f"{row.name}  •  {row.nation}  •  {row.identifier}" if isinstance(row, Tank) else asset.path
            tank = self.tank_for_row(row)
            if tank and not isinstance(row, Tank):
                detail = f"{tank.name}  •  {detail}"
            if hangar := self.hangar_for_asset(asset):
                detail = f"{hangar.kind}  •  {hangar.name}  •  {detail}"
            if activity := animation_label(asset):
                detail = f"{activity}  •  {detail}"
            companion = self.catalog.companion(asset)
            if companion and not isinstance(row, Tank):
                detail += f"  •  Соседний файл: {companion.name}"
        elif rows:
            detail = f"Выбрано {'моделей' if self.tank_rows or self.hangar_rows else 'файлов'}: {len(rows)}"
        self.card_button.state(["!disabled" if len(rows) == 1 else "disabled"])
        self.details.set(detail)
        self.unpack_folder_button.state(["!disabled" if self.catalog and self.future is None else "disabled"])

    def click_row_action(self, event):
        column = self.tree.identify_column(event.x)
        if (column and self.tree.column(column, option="id") == "actions"
                and self.tree.identify_region(event.x, event.y) == "cell"):
            self.show_row_actions(self.tree.identify_row(event.y))
            return "break"

    def click_row_menu(self, event):
        item = self.tree.identify_row(event.y)
        if item:
            self.show_row_menu(item, event.x_root, event.y_root)
            return "break"

    def keyboard_row_menu(self, _event):
        item = self.tree.focus()
        if item:
            self.tree.see(item)
            self.tree.update_idletasks()
            self.show_row_actions(item)
            return "break"

    def show_row_actions(self, item):
        if item and (bounds := self.tree.bbox(item, "actions")):
            x, y, _, height = bounds
            self.show_row_menu(item, self.tree.winfo_rootx() + x, self.tree.winfo_rooty() + y + height)

    def show_row_menu(self, item, x, y):
        if self.future is not None:
            return
        if item not in self.tree.selection():
            self.tree.selection_set(item)
        self.tree.focus(item)
        self.tree.focus_set()
        row = self.listed[int(item)]
        asset = self.file_for_row(row)
        menu = self.row_menu
        menu.delete(0, "end")
        companion = self.catalog.companion(asset)
        if companion:
            menu.add_command(label=self.tr("Открыть в Blender…"), command=lambda: self.open_selected_model(
                self.catalog, self.tanks, asset, self.tool(), structured=True,
            ))
            menu.add_command(label=self.tr("Анимация в Blender…"), command=lambda: self.open_motion(row))
        is_tank = isinstance(row, Tank)
        preview = "Просмотр карточки танка" if is_tank else "Предварительный просмотр"
        menu.add_command(label=self.tr(preview), command=lambda: self.preview_asset(row))
        if companion:
            if not is_tank:
                menu.add_command(label=self.tr("Сохранить сцену .blend…"), command=lambda: self.import_asset(asset, True))
            if asset.category == "tanks":
                menu.add_command(label=self.tr("Управление танком"), command=lambda: self.import_asset(asset, True, vehicle=True))
        elif asset.format == "scg":
            menu.add_command(label=self.tr("Импортировать геометрию SCG…"), command=lambda: self.import_asset(asset, False))
        if asset.format in IMAGE_INPUTS or asset.format in AUDIO_INPUTS:
            menu.add_command(label=self.tr("Конвертировать…"), command=lambda: self.convert_asset(asset))
        if asset.format == "bnk":
            menu.add_command(label=self.tr("Извлечь WEM…"), command=lambda: self.extract_wem(asset))
        menu.add_separator()
        if paths := self.packed_paths([row]):
            menu.add_command(label=self.tr("Распаковать…"), command=lambda: self.unpack(paths))
        rows = self.selected_rows()
        if len(rows) > 1 and (batch := self.packed_paths(rows)):
            menu.add_command(label=f"Распаковать выбранные DVPL ({len(batch)})…", command=lambda: self.unpack(batch))
        menu.add_command(label=self.tr("Открыть папку ресурса"), command=lambda: self.open_folder(asset))
        try:
            menu.tk_popup(x, y)
        finally:
            menu.grab_release()

    def update_game_path(self):
        path = getattr(self.settings, GAME_KEYS[self.selector.current()])
        self.game_path.configure(text=path or self.tr("Папка игры не выбрана"))

    def choose_game(self):
        key = self.game_key
        picked = filedialog.askdirectory(parent=self.window, title="Папка " + self.selector.get(),
                                         initialdir=getattr(self.settings, key) or None)
        if picked:
            self.paths[key].set(picked)
            self.save_form()

    def browse_setting(self, key):
        if key in GAME_KEYS:
            picked = filedialog.askdirectory(parent=self.window, title="Папка игры")
        else:
            picked = filedialog.askopenfilename(parent=self.window, filetypes=[("Приложение Windows", "*.exe")])
        if picked:
            self.paths[key].set(picked)

    def save_form(self):
        for key in GAME_KEYS:
            if self.paths[key].get().strip() != getattr(self.settings, key):
                self.changes.pop(key, None)
                if self.game_key == key:
                    self.set_changes(Changes())
        for key in ("tanki", "wot", "korabli", "war_thunder"):
            if self.paths[key].get().strip() != getattr(self.settings, key):
                pane = getattr(self, key)
                pane.catalog = None
                pane.mode = None
                pane.refresh()
        if any(self.paths[key].get().strip() != getattr(self.settings, key) for key in BLITZ_KEYS):
            self.blitz_cache.clear()
            self.other_ids = None
            self.exclusive.set(False)
            self.catalog = None
            self.tanks = TankIndex([])
            self.camouflages = {}
            self.hangars = {}
            self.map_pictures = {}
            self.refresh_search()
        changed_xo = self.paths["crossout"].get().strip() != self.settings.crossout
        for key, field in self.paths.items():
            setattr(self.settings, key, field.get().strip())
        self.update_game_path()
        if changed_xo:
            self.crossout.reset_folder()
        try:
            save(self.settings)
            self.log_line("Настройки сохранены")
        except OSError as exc:
            self.log_line(f"Ошибка записи настроек: {exc}")

    def log_line(self, text):
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")
        self.status.set(self.tr(text.split("\n", 1)[0]))

    def submit(self, label, work, done):
        if self.future is not None:
            return
        self.log_line(label)
        self.on_done = done
        self.future = self.executor.submit(work)
        self.progress.configure(mode="indeterminate")
        self.progress.start(14)
        for button in self.actions:
            button.state(["disabled"])

    def poll(self):
        try:
            while True:
                self.status.set(self.events.get_nowait())
        except Empty:
            pass
        if self.future is not None and self.future.done():
            future, self.future = self.future, None
            self.progress.stop()
            for button in self.actions:
                button.state(["!disabled"])
            try:
                self.on_done(future.result())
            except Exception as exc:
                self.log_line(f"Ошибка: {exc}")
                messagebox.showerror("Blitz Asset Studio", str(exc), parent=self.window)
            self.selection_changed()
        self.poll_timer = self.window.after(100, self.poll)

    def filter_updates(self):
        if self.is_pc:
            if not self.view.startswith("pc_"):
                self.show("pc_tanks")
            else:
                self.pc.refresh()
        elif self.view in CATEGORIES:
            self.refresh_search()
        else:
            self.show("tanks")

    def set_changes(self, changes):
        self.changes[self.game_key] = changes
        self.new_only.set(False)
        self.new_toggle.state(["!disabled" if changes.files or changes.vehicles else "disabled"])

    def report_changes(self, changes):
        if changes.error:
            self.log_line(changes.error)
        elif changes.first:
            self.log_line(self.tr("Каталог сохранён"))
        else:
            self.log_line(f"{self.tr('Новая техника')} +{len(changes.vehicles):,}   •   "
                          f"{self.tr('Новые файлы')} +{len(changes.files):,}")

    def update_catalog(self, *_):
        if self.future is not None:
            return
        if not self.is_pc:
            self.query.set("")
            self.extension.set("")
            self.country.current(0)
            self.hangar_filter.current(0)
            self.exclusive.set(False)
            if self.view not in CATEGORIES:
                self.show("tanks")
        self.scan_game()

    def scan_game(self):
        if self.is_pc:
            if not self.view.startswith("pc_"):
                self.show("pc_tanks")
            self.pc.scan()
            return
        if not getattr(self.settings, self.blitz_key):
            self.choose_game()
        if not getattr(self.settings, self.blitz_key):
            return
        root = Path(getattr(self.settings, self.blitz_key))
        other = self.settings.game if self.blitz_key == "wg_blitz" else self.settings.wg_blitz

        def finish(result):
            catalog, self.tanks, self.camouflages, self.hangars, self.map_pictures, self.other_ids, warnings, changes = result
            self.set_changes(changes)
            self.icons.clear()
            for task in self.icon_jobs.values():
                task.cancel()
            self.icon_jobs.clear()
            self.hangar_jobs.clear()
            self.catalog = catalog
            self.levels.value = None
            if self.view not in CATEGORIES:
                self.show("all")
            else:
                self.refresh_search()
            info = catalog.inventory()
            self.log_line(f"Файлов: {info['files']:,}  •  DVPL: {info['dvpl']:,}  •  Форматов: {len(info['formats'])}")
            self.log_line("Формат · открытые / DVPL\n" + "\n".join(
                f"{fmt} · {count['plain']} / {count['dvpl']}" for fmt, count in info["formats"].items()
            ))
            for error in catalog.errors:
                self.log_line(f"Ошибка сканирования: {error}")
            for warning in warnings:
                self.log_line(warning)
            self.log_line(f"Камуфляжей: {sum(map(len, self.camouflages.values())):,}"
                          f"  •  Общих узоров: {len(self.camouflages.get('*', ())):,}")
            self.status.set(f"Танков: {len(self.tanks.models):,}  •  Файлов: {info['files']:,}")

            self.report_changes(changes)

        key = self.blitz_key
        dvpl = self.tool()

        def work():
            catalog = scan(root, lambda count: self.events.put(f"Проверено файлов: {count:,}"))
            self.events.put("Собираю список танков…")
            tank_index, warning = build_tank_index(catalog, dvpl)
            warnings = [warning] if warning else []
            camouflages = {}
            try:
                camouflages = index_camouflages(catalog, tank_index, read_camouflages(catalog, dvpl))
            except (OSError, RuntimeError, ValueError) as exc:
                warnings.append(f"Не удалось прочитать легендарные камуфляжи: {exc}")
            try:
                other_ids = scene_ids(other, tank_index.models, dvpl)
            except OSError as exc:
                warnings.append(str(exc))
                other_ids = None
            return (catalog, tank_index, camouflages, build_hangar_index(catalog),
                    build_map_pictures(catalog), other_ids, warnings, inventory(key, catalog, tank_index))

        self.submit("Сканирование ресурсов…", work, finish)

    @staticmethod
    def packed_paths(rows):
        assets = []
        for row in rows:
            assets.extend((row.scene, row.geometry) if isinstance(row, Tank) else (row,))
        return list(dict.fromkeys(Path(asset.path) for asset in assets if asset.packed))

    def unpack_folder(self):
        if self.catalog is None:
            self.log_line("Сначала просканируйте папку игры")
            return
        folder = filedialog.askdirectory(parent=self.window, initialdir=self.catalog.root,
                                         title="Папка внутри каталога игры")
        if folder:
            folder = Path(folder).resolve()
            if not folder.is_relative_to(self.catalog.root):
                messagebox.showerror("Распаковка", "Выберите папку внутри каталога игры", parent=self.window)
                return
            self.unpack([Path(item.path) for item in self.catalog.assets
                         if item.packed and (self.catalog.root / item.path).is_relative_to(folder)])

    def tool(self):
        return Path(self.settings.dvpl) if self.settings.dvpl else None

    def blender_tool(self):
        return Path(self.settings.blender) if self.settings.blender else None

    def unpack(self, sources):
        if not sources:
            self.log_line("Файлы DVPL не найдены")
            return
        executable = self.tool()
        if executable is None or not executable.is_file():
            self.show("settings")
            self.log_line("Укажите dvpl.exe в настройках")
            return
        out = filedialog.askdirectory(parent=self.window, title="Куда сохранить распакованные файлы")
        if not out:
            return
        root = self.catalog.root

        def finish(result):
            outputs, errors = result
            self.log_line(f"Папка результатов: {out}")
            for error in errors:
                self.log_line(error)
            self.log_line(f"Распаковано: {len(outputs)}  •  Ошибок: {len(errors)}")

        self.submit("Распаковка DVPL…", lambda: unpack_batch(
            root, sources, Path(out), executable,
            lambda count: self.events.put(f"Обработано: {count} из {len(sources)}"),
        ), finish)

    def require_blender(self):
        blender = self.blender_tool()
        if blender is None or not blender.is_file():
            self.show("settings")
            self.log_line("Укажите blender.exe в настройках")
            return None
        return blender

    def import_asset(self, asset, structured, vehicle=False):
        blender = self.require_blender()
        if blender is None:
            return
        root, dvpl = self.catalog.root, self.tool()
        if vehicle:
            self.start_drive(asset, root, dvpl, blender)
            return
        camouflage = self.choose_camouflage(
            asset, self.catalog, self.tanks, dvpl, button_text="Выбрать файл .blend…",
        ) if structured else ""
        if camouflage is not None:
            self.save_import(asset, root, dvpl, blender, structured, camouflage=camouflage)

    def indexed_pattern(self, root, identifier):
        if identifier and self.catalog and root == self.catalog.root:
            return next((skin for skin in self.camouflages.get("*", ()) if skin.identifier == identifier), identifier)
        return identifier

    def choose_camouflage(self, asset, catalog, tanks, dvpl, parent=None, *, button_text="Открыть в Blender"):
        if not self.settings.textures:
            return ""
        tank = tanks.for_asset(asset)
        if tank is None or asset.logical_path not in {tank.scene.logical_path, tank.geometry.logical_path}:
            return ""
        choices = choices_for_asset(self.camouflages, asset) if catalog is self.catalog else ()
        owner = parent if parent is not None else self.window
        popup = tk.Toplevel(owner, bg=BG)
        popup.title(self.tr("Выбор модели для Blender"))
        popup.transient(owner)
        popup.resizable(False, False)
        ttk.Label(popup, text=tank.name, style="Title.TLabel", padding=(18, 12)).pack(anchor="w")
        groups = [g for g in CAMO_GROUPS if any(s.group == g for s in choices)]
        category = ttk.Combobox(popup, state="readonly", width=48,
                                values=[self.tr("Все"), *(self.tr(CAMO_GROUPS[g]) for g in groups)])
        category.pack(fill="x", padx=18, pady=(0, 6))
        category.current(0)
        selector = ttk.Combobox(popup, state="readonly", width=48)
        selector.pack(fill="x", padx=18, pady=(0, 12))
        visible = []
        picture = ttk.Label(popup, anchor="center")
        picture.pack(fill="x", padx=18)
        photos = {}

        def update_picture(_event=None):
            selection = selector.current()
            icon = catalog.by_path(unpacked_name(visible[selection - 1].icon)) if selection > 0 else tank.icon
            if icon and icon not in photos:
                try:
                    photos[icon] = tk.PhotoImage(data=picture_preview(catalog.root, icon, dvpl))
                except (OSError, RuntimeError, ValueError, tk.TclError):
                    photos[icon] = None
            image = photos.get(icon)
            picture.configure(image=image if image else "")

        def filter_skins(*_):
            group = groups[category.current()-1] if category.current() else None
            visible[:] = [s for s in choices if group is None or s.group == group]
            labels = [self.tr("Базовая модель")]
            labels.extend(f"{self.tr(CAMO_GROUPS[s.group])} · {s.name}  ({s.identifier})" for s in visible)
            selector.configure(values=labels)
            selector.current(1 if group and visible else 0)
            update_picture()

        category.bind("<<ComboboxSelected>>", filter_skins)
        selector.bind("<<ComboboxSelected>>", update_picture)
        filter_skins()
        if not choices:
            ttk.Label(popup, text=self.tr("Легендарные камуфляжи в каталоге не найдены."),
                      style="Muted.TLabel").pack(anchor="w", padx=18)
        buttons = ttk.Frame(popup)
        buttons.pack(anchor="e", padx=18, pady=14)
        selected = None

        def accept():
            nonlocal selected
            index = selector.current()
            selected = visible[index - 1].identifier if index > 0 else ""
            popup.destroy()

        ttk.Button(buttons, text=self.tr("Отмена"), command=popup.destroy).pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text=self.tr(button_text), style="Accent.TButton", command=accept).pack(side="left")
        popup.bind("<Return>", lambda _event: accept())
        popup.bind("<Escape>", lambda _event: popup.destroy())
        popup.wait_visibility()
        popup.grab_set()
        selector.focus_set()
        owner.wait_window(popup)
        return selected

    def start_drive(self, asset, root, dvpl, blender):
        def finish(result):
            executable, data, stats, warning = result
            if warning:
                self.log_line(warning)
            for clip in stats["scene"]["animations"]:
                self.log_line(f"Клип полигона: {clip['reference']}")
            launch_player(executable, data)
            self.log_line(f"Запущен полигон Unity  •  {asset.name}")

        self.submit("Подготовка танка и отдельного приложения Unity…", lambda: prepare_playable(
            root, Path(asset.path), dvpl, blender,
        ), finish)

    def open_motion(self, row, *, parent=None, catalog=None, tanks=None):
        catalog = self.catalog if catalog is None else catalog
        tanks = self.tanks if tanks is None else tanks
        dvpl = self.tool()
        name = row.name if isinstance(row, Tank) else Path(row.logical_path).name

        def finish(result):
            choices, warnings = result
            for warning in warnings:
                self.log_line(warning)
            owner = parent if parent is not None and parent.winfo_exists() else self.window
            selected = self.choose_motion(name, choices, bool(warnings), parent=owner)
            if selected is None:
                return
            choice, save = selected
            camouflage = self.choose_camouflage(
                choice.scene, catalog, tanks, dvpl, owner,
                button_text="Выбрать файл .blend…" if save else "Открыть в Blender",
            )
            if camouflage is None:
                return
            motion = "" if choice.variant else choice.reference
            options = {"motion": motion, "variant": choice.variant, "aim_demo": choice.aim_demo,
                       "configuration": choice.reference if choice.variant else "", "camouflage": camouflage}
            if save:
                if blender := self.require_blender():
                    self.save_import(choice.scene, catalog.root, dvpl, blender, structured=True, parent=owner, **options)
            else:
                self.open_model_preview(catalog.root, choice.scene, dvpl, structured=True, **options)

        self.submit(f"Проверка анимаций  •  {name}…", lambda: motion_choices(catalog, tanks, row, dvpl), finish)

    def choose_motion(self, name, choices, has_warnings, *, parent):
        if not choices:
            message = f"Для «{name}» не найдены совместимые клипы или параметры движения орудия."
            if has_warnings:
                message += " Причины указаны в журнале операций."
            self.log_line(message)
            messagebox.showinfo(self.tr("Анимация в Blender"), message, parent=parent)
            return None

        self.log_line(f"Доступно анимаций: {len(choices)}  •  {name}")
        popup = tk.Toplevel(parent, bg=BG)
        popup.title(self.tr("Анимация в Blender"))
        popup.transient(parent)
        popup.minsize(630, 260)
        pane = ttk.Frame(popup, padding=18)
        pane.pack(fill="both", expand=True)
        ttk.Label(pane, text=name, wraplength=750, style="Title.TLabel").pack(anchor="w")

        table = ttk.Frame(pane)
        table.pack(fill="both", expand=True, pady=(12, 0))
        clips = ttk.Treeview(table, columns=("action", "file", "scene"), show="headings", selectmode="browse",
                             height=min(max(len(choices), 3), 9))
        for key, label, width in (
            ("action", "Анимация", 130), ("file", "Источник", 330), ("scene", "Сцена SC2", 275),
        ):
            clips.heading(key, text=self.tr(label))
            clips.column(key, width=width, minwidth=width if key == "action" else 230, stretch=key != "action")
        scroll = ttk.Scrollbar(table, orient="vertical", command=clips.yview)
        horizontal = ttk.Scrollbar(table, orient="horizontal", command=clips.xview)
        clips.configure(yscrollcommand=scroll.set, xscrollcommand=horizontal.set)
        clips.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")
        horizontal.grid(row=1, column=0, sticky="ew")
        table.columnconfigure(0, weight=1)
        table.rowconfigure(0, weight=1)
        for index, choice in enumerate(choices):
            if choice.variant:
                label = "Демо наведения" if choice.aim_demo else "Демо отдачи"
                source = choice.variant
            else:
                label = motion_label(choice.reference, tank=choice.scene.category == "tanks")
                source = Path(choice.reference.replace("\\", "/")).name
            clips.insert("", "end", iid=str(index), values=(label, source, Path(choice.scene.logical_path).name))
        clips.selection_set("0")
        clips.focus("0")
        detail = ttk.Label(pane, wraplength=730, justify="left", style="Clip.TLabel")
        detail.pack(fill="x", pady=(8, 0))

        def show_source(_event=None):
            if items := clips.selection():
                choice = choices[int(items[0])]
                detail.configure(text=f"{choice.scene.logical_path}\n{choice.reference}")

        clips.bind("<<TreeviewSelect>>", show_source)
        show_source()
        if has_warnings:
            ttk.Label(pane, text=self.tr("Подробности проверки указаны в журнале операций."),
                      style="Muted.TLabel").pack(anchor="w", pady=(6, 0))
        selected = None

        def accept(save=False):
            nonlocal selected
            if items := clips.selection():
                selected = choices[int(items[0])], save
                popup.destroy()

        def open_clicked_clip(event):
            if item := clips.identify_row(event.y):
                clips.selection_set(item)
                accept()

        buttons = ttk.Frame(pane)
        buttons.pack(fill="x", pady=(12, 0))
        ttk.Label(buttons, text=self.tr("Пробел запускает анимацию в Blender"), style="Muted.TLabel").pack(side="left")
        ttk.Button(buttons, text=self.tr("Открыть в Blender"), command=accept, style="Accent.TButton").pack(side="right")
        ttk.Button(buttons, text=self.tr("Сохранить .blend…"), command=lambda: accept(save=True)).pack(side="right", padx=8)
        ttk.Button(buttons, text=self.tr("Отмена"), command=popup.destroy).pack(side="right")
        clips.bind("<Double-Button-1>", open_clicked_clip)
        clips.bind("<Return>", lambda _event: accept())
        popup.bind("<Escape>", lambda _event: popup.destroy())
        popup.wait_visibility()
        popup.grab_set()
        clips.focus_set()
        self.window.wait_window(popup)
        return selected

    def save_import(self, asset, root, dvpl, blender, structured, motion="", variant="", configuration="",
                    aim_demo=False, parent=None, camouflage=""):
        filename = motion.replace("\\", "/") if motion else asset.logical_path
        suffix = "-aim.blend" if aim_demo else "-recoil.blend" if variant and not motion else ".blend"
        output = filedialog.asksaveasfilename(
            parent=parent if parent is not None else self.window,
            title="Сохранить новую сцену Blender", defaultextension=".blend",
            initialfile=Path(filename).stem + (f"-{camouflage}" if camouflage else "") + suffix,
            confirmoverwrite=False,
            filetypes=[("Сцена Blender", "*.blend")],
        )
        if not output:
            return

        def finish(stats):
            self.log_line(f"Импортировано объектов: {stats['objects']}  •  Граней: {stats['faces']}")
            if scene := stats.get("scene"):
                self.log_line(f"Сцена: {scene['entities']} узлов, {scene['batches']} групп отрисовки")
                for animation in scene["animations"]:
                    self.log_line(f"Клип: {animation['reference']}, костей: {animation['bones']}")
                if vehicle_info := scene.get("vehicle"):
                    self.log_line(f"Управление машиной: {vehicle_info['variant']}")
                if skin := scene.get("camouflage"):
                    self.log_line(f"Камуфляж: {skin['name']}  •  Деталей: {len(skin['parts'])}")
                for warning in scene["warnings"]:
                    self.log_line(warning)
            self.log_line(f"Сцена сохранена: {output}")
            self.launch_blender(blender, Path(output).resolve())

        self.submit("Подготовка геометрии и импорт в Blender…", lambda: export_blend(
            root, Path(configuration or asset.path), dvpl, blender, Path(output), structured=structured, textures=self.settings.textures, complete_materials=True,
            motion=motion, vehicle_variant=variant, aim_demo=aim_demo, camouflage=self.indexed_pattern(root, camouflage),
        ), finish)

    def preview_asset(self, row):
        asset = self.file_for_row(row)
        if asset.format in SCENES:
            self.preview_model(row)
            return
        catalog, tanks, dvpl = self.catalog, self.tanks, self.tool()
        root = catalog.root
        tank = tanks.for_asset(asset)
        hangar = self.hangar_for_asset(asset)
        map_image = self.map_picture(asset)
        blender = self.blender_tool()
        activity = animation_label(asset)

        def inspect():
            source = input_path(root, Path(asset.path))
            with prepared_copy(source, dvpl) as path:
                info = inspect_file(path, source.name)
                with path.open("rb") as stream:
                    fragment = stream.read(8192) if info.format in {"xml", "yaml", "txt", "animation"} else b""
                text = fragment.decode("utf-8-sig", errors="replace") if b"\0" not in fragment else ""
                if info.detected_format == "bnk":
                    entries = bank_media(path)
                    text = f"Встроенных записей: {len(entries)}\n\n" + "\n".join(
                        f"{entry.id}.wem    {entry.length:,} байт" for entry in entries[:300]
                    )
                if info.detected_format == "anim":
                    try:
                        clip = read_clip(path)
                        text = f"Длительность: {clip.seconds:.3f} с  ·  треков: {len(clip.tracks)}\n\n"
                        text += "\n".join(f"{track.name or track.target}  ·  каналов: {len(track.channels)}"
                                          for track in clip.tracks[:300])
                    except ValueError as exc:
                        text = str(exc)
                png = path.read_bytes() if info.detected_format == "png" and info.size <= 10_000_000 else b""
            try:
                if asset.format in IMAGE_INPUTS and not png:
                    png = picture_preview(root, asset, dvpl)
                elif activity and tank and tank.picture:
                    png = picture_preview(root, tank.picture, dvpl)
                elif activity and hangar and blender:
                    png = hangar_picture(root, hangar, dvpl, blender)
                elif map_image:
                    png = picture_preview(root, map_image, dvpl)
            except (OSError, RuntimeError, ValueError) as exc:
                text = (text + "\n\n" if text else "") + str(exc).split("\n", 1)[0]
            return info, text, png

        def finish(result):
            info, text, png = result
            popup = tk.Toplevel(self.window, bg=BG)
            popup.title(asset.name)
            header = f"Формат: {info.format or 'не определён'}  •  {info.size:,} байт"
            if info.version is not None:
                header += f"  •  Версия: {info.version}"
            ttk.Label(popup, text=header, padding=14).pack(anchor="w")
            labels = [activity, f"Танк  •  {tank.name}" if tank else "",
                      f"{hangar.kind}  •  {hangar.name}" if hangar else ""]
            if any(labels):
                ttk.Label(popup, text="  •  ".join(filter(None, labels)), padding=(14, 0, 14, 8)).pack(anchor="w")
            if png:
                picture = tk.PhotoImage(data=png)
                factor = max(1, (max(picture.width(), picture.height()) + 719) // 720)
                popup.picture = picture.subsample(factor)
                ttk.Label(popup, image=popup.picture, padding=12).pack()
            if text or not png:
                preview = tk.Text(popup, bg=PANEL, fg=TEXT, wrap="word", width=82, height=20 if text else 4)
                preview.insert("end", text or "Для этого формата визуальный просмотр пока недоступен.")
                preview.configure(state="disabled")
                preview.pack(fill="both", expand=True, padx=14, pady=(0, 14))
            if info.format in AUDIO_INPUTS:
                ttk.Button(popup, text=self.tr("Прослушать первые 12 секунд"), command=lambda: self.submit(
                    "Подготовка аудио…", lambda: listen(root, Path(asset.path), dvpl),
                    lambda _: self.log_line(f"Прослушано: {asset.name}")
                )).pack(anchor="w", padx=14, pady=(0, 14))
            controls = ttk.Frame(popup)
            controls.pack(fill="x", padx=14, pady=(0, 12))
            image_asset = asset if asset.format in IMAGE_INPUTS else map_image
            if image_asset and png:
                ttk.Button(controls, text=self.tr("Открыть изображение в Blender"), command=lambda: self.open_image_preview(
                    root, image_asset, dvpl,
                )).pack(side="left", padx=(0, 8))
            if asset.format == "anim":
                ttk.Button(controls, text=self.tr("Открыть клип со сценой в Blender"), command=lambda: self.open_animation_preview(
                    asset, catalog, tanks, tank, hangar, dvpl,
                )).pack(side="left", padx=(0, 8))
            if tank and activity:
                ttk.Button(controls, text=self.tr("Открыть модель танка"), command=lambda: self.open_selected_model(
                    catalog, tanks, tank.scene, dvpl, True, popup,
                )).pack(side="left")
            self.log_line(f"Открыт просмотр: {asset.name}")

        self.submit("Подготовка предварительного просмотра…", inspect, finish)

    def preview_model(self, row):
        catalog, tanks, dvpl = self.catalog, self.tanks, self.tool()
        asset = self.file_for_row(row)
        tank = self.tank_for_row(row)
        hangar = self.hangar_for_asset(asset)
        map_image = self.map_picture(asset)
        blender = self.blender_tool()
        name = tank.name if tank else hangar.name if hangar else Path(asset.logical_path).stem
        structured = catalog.companion(asset) is not None

        def work():
            result = describe_model(catalog, asset, tank, dvpl)
            picture, caption = result.picture, ""
            if hangar:
                try:
                    picture = hangar_picture(catalog.root, hangar, dvpl, blender)
                    caption = f"{hangar.kind}  •  Рендер из ресурсов клиента"
                except (OSError, ValueError, RuntimeError) as exc:
                    caption = str(exc).split("\n", 1)[0]
            elif map_image:
                try:
                    picture = picture_preview(catalog.root, map_image, dvpl)
                    caption = "Загрузочное изображение карты из клиента"
                except (OSError, ValueError, RuntimeError) as exc:
                    caption = str(exc).split("\n", 1)[0]
            stats = blitz_stats(catalog, row, dvpl, casemate=result.casemate) if isinstance(row, Tank) else []
            return result.text, picture, caption, stats

        def finish(result):
            details, png, caption, stats = result
            if isinstance(row, Tank):
                popup, controls = vehicle_card(self.window, self, row, png, row.nation, stats=stats, root=catalog.root)
                if structured:
                    def layers():
                        open_layers(self, catalog, row, lambda exe, dest: export_blend(
                            catalog.root, Path(asset.path), dvpl, exe, dest, structured=True, textures=False),
                            load_profile=lambda: blitz_layer_profile(catalog.root, Path(asset.path), dvpl, row.game_id))
                    ttk.Button(controls, text=self.tr("3D-слои ↗"), command=layers).pack(anchor="w", pady=4)
            else:
                popup = tk.Toplevel(self.window, bg=BG)
                popup.title(name)
                ttk.Label(popup, text=name, style="Title.TLabel", padding=(18, 12)).pack(anchor="w")
                if png:
                    popup.picture = tk.PhotoImage(data=png)
                    ttk.Label(popup, image=popup.picture, padding=(18, 6)).pack()
                if caption:
                    ttk.Label(popup, text=caption, style="Muted.TLabel", padding=(18, 0)).pack(anchor="w")
                ttk.Label(popup, text=details, wraplength=610, justify="left",
                          padding=(18, 12)).pack(anchor="w")
                controls = popup
            if structured or asset.format == "scg":
                buttons = ttk.Frame(controls)
                buttons.pack(anchor="w", padx=18, pady=(0, 16))
                animated = structured and tank is not None
                if animated:
                    ttk.Button(buttons, text=self.tr("Открыть с анимацией…"), style="Accent.TButton",
                               command=lambda: self.open_motion(row, parent=popup, catalog=catalog, tanks=tanks)
                               ).pack(side="left", padx=(0, 8))
                static_label = "Открыть статическую 3D-модель" if animated else "Открыть 3D в Blender"
                ttk.Button(buttons, text=self.tr(static_label),
                           command=lambda: self.open_selected_model(catalog, tanks, asset, dvpl, structured, popup)
                           ).pack(side="left")
            if map_image and png and not hangar:
                ttk.Button(popup, text=self.tr("Открыть изображение карты в Blender"), command=lambda: self.open_image_preview(
                    catalog.root, map_image, dvpl,
                )).pack(anchor="w", padx=18, pady=(0, 16))
            self.log_line(f"Открыт просмотр: {name}")

        self.submit("Подготовка предпросмотра модели…", work, finish)

    @staticmethod
    def launch_blender(blender, path, image=False):
        command = [str(blender.resolve())]
        if image:
            worker = Path(__file__).with_name("blender_launch.py").resolve()
            command += ["--factory-startup", "--python", str(worker), "--"]
        command.append(str(path))
        subprocess.Popen(command)

    @staticmethod
    def preview_output(asset, suffix):
        cache = Path(__file__).resolve().parents[1] / ".local" / "previews"
        cache.mkdir(parents=True, exist_ok=True)
        folder = Path(mkdtemp(prefix="asset-", dir=cache))
        return folder / (Path(asset.logical_path).stem + suffix)

    def open_image_preview(self, root, asset, dvpl):
        blender = self.blender_tool()
        if blender is None or not blender.is_file():
            self.log_line("Укажите blender.exe в настройках")
            return
        self.submit("Подготовка изображения для Blender…", lambda: convert(
            root, Path(asset.path), self.preview_output(asset, ".png"), dvpl,
        ), lambda output: self.launch_blender(blender, output, image=True))

    def open_animation_preview(self, asset, catalog, tanks, tank, hangar, dvpl):
        blender = self.blender_tool()
        if blender is None or not blender.is_file():
            self.log_line("Укажите blender.exe в настройках")
            return

        def work():
            scene, motion = find_animation_scene(catalog, asset, tanks, tank, hangar, dvpl)
            output = self.preview_output(asset, ".blend")
            export_blend(catalog.root, Path(scene.path), dvpl, blender, output, structured=True, textures=self.settings.textures, complete_materials=True,
                         motion=motion, preview=True)
            return output

        self.submit("Поиск модели и импорт анимации в Blender…", work,
                    lambda output: self.launch_blender(blender, output))

    def open_selected_model(self, catalog, tanks, asset, dvpl, structured, parent=None):
        camouflage = self.choose_camouflage(asset, catalog, tanks, dvpl, parent) if structured and self.settings.textures else ""
        if camouflage is not None:
            self.open_model_preview(catalog.root, asset, dvpl, structured, camouflage=camouflage)

    def open_model_preview(self, root, asset, dvpl, structured, motion="", variant="", configuration="", aim_demo=False,
                           camouflage=""):
        blender = self.require_blender()
        if blender is None:
            return

        def work():
            suffix = "-aim.blend" if aim_demo else "-recoil.blend" if variant else "-animation.blend" if motion else ".blend"
            if camouflage:
                suffix = f"-{camouflage}" + suffix
            output = self.preview_output(asset, suffix)
            stats = export_blend(root, Path(configuration or asset.path), dvpl, blender, output, structured=structured, textures=self.settings.textures, complete_materials=True,
                                 motion=motion, vehicle_variant=variant, preview=True, aim_demo=aim_demo,
                                 camouflage=self.indexed_pattern(root, camouflage))
            return output, stats.get("scene", {}).get("warnings", ()) if camouflage else ()

        def finish(result):
            output, warnings = result
            for warning in warnings:
                self.log_line(warning)
            self.launch_blender(blender, output)
            self.log_line(f"Предпросмотр открыт в Blender: {output.name}")

        label = "Подготовка сцены с анимацией…" if motion or variant else "Подготовка 3D для Blender…"
        self.submit(label, work, finish)

    def convert_asset(self, asset):
        if asset.format in IMAGE_INPUTS:
            extensions = [("Изображение PNG", "*.png")]
        else:
            extensions = [("Аудио WAV", "*.wav"), ("Аудио OGG", "*.ogg")]
        target = filedialog.asksaveasfilename(
            parent=self.window, title="Конвертировать ресурс", filetypes=extensions,
            defaultextension=extensions[0][1][1:], confirmoverwrite=False,
            initialfile=Path(unpacked_name(asset.name)).stem,
        )
        if target:
            root, dvpl = self.catalog.root, self.tool()
            self.submit("Конвертация ресурса…", lambda: convert(
                root, Path(asset.path), Path(target), dvpl
            ), lambda result: self.log_line(f"Сохранено: {result}"))

    def extract_wem(self, asset):
        folder = filedialog.askdirectory(parent=self.window, title="Куда извлечь WEM")
        if folder:
            root, dvpl = self.catalog.root, self.tool()
            target = Path(folder) / Path(unpacked_name(asset.name)).stem
            self.submit("Извлечение аудио из BNK…", lambda: extract_bank(
                root, Path(asset.path), target, dvpl,
                lambda count, total: self.events.put(f"Извлечено: {count} из {total}"),
            ), lambda outputs: self.log_line(f"Сохранено файлов WEM: {len(outputs)}  •  {target}"))

    def open_folder(self, asset):
        try:
            os.startfile(input_path(self.catalog.root, Path(asset.path)).parent)
        except (OSError, ValueError) as exc:
            self.log_line(f"Ошибка: {exc}")

    def open_builder(self):
        if self.game_key == "crossout":
            self.show("pc_models")
            return
        from .builder import Builder
        blender = self.require_blender()
        if not blender:
            return
        roots = {key: getattr(self.settings, key) for key in GAME_KEYS if key != "crossout"}
        config = (roots, self.tool(), blender, self.settings.language)
        if self.builder is None or self.builder.config != config:
            if self.builder:
                self.builder.close()
            self.builder = Builder(*config)
        self.builder.open(self.game_key)

    def close(self):
        if self.future is not None:
            self.status.set("Дождитесь завершения операции перед закрытием")
            return
        if self.builder:
            self.builder.close()
        self.window.after_cancel(self.poll_timer)
        self.executor.shutdown(wait=False, cancel_futures=True)
        self.icon_executor.shutdown(wait=False, cancel_futures=True)
        if self.icon_timer is not None:
            self.window.after_cancel(self.icon_timer)
        self.window.destroy()


def main():
    window = tk.Tk()
    Studio(window)
    window.mainloop()
