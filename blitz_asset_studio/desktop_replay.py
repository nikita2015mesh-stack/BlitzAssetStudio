"""Tanks Blitz replay picker. Asset decoding runs on the Studio worker."""
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import webbrowser

from .replay_session import Battle


class ReplayWindow:
    def __init__(self, app):
        self.app = app
        self.battle = None
        self.busy = False
        self.folder = Path.home() / 'Documents/TanksBlitz/replays'
        self.window = tk.Toplevel(app.window)
        self.window.title('Blitz Asset Studio · Реплеи Tanks Blitz')
        self.window.geometry('1100x610')
        self.window.minsize(790, 420)
        self.window.transient(app.window)
        body = ttk.Frame(self.window, padding=18)
        body.pack(fill='both', expand=True)
        top = ttk.Frame(body)
        top.pack(fill='x')
        self.heading = ttk.Label(top, text='Реплеи Tanks Blitz', style='Title.TLabel')
        self.heading.pack(side='left')
        self.open = ttk.Button(top, text='Открыть реплей…', command=self.choose)
        self.open.pack(side='right')
        self.file = ttk.Label(body, text='Записи .tbreplay · 26.12.1_ruby', style='Muted.TLabel')
        self.file.pack(anchor='w', pady=(4, 12))
        bar = ttk.Frame(body)
        bar.pack(fill='x', pady=(0, 10))
        self.buttons = []
        self.mode = 0
        for i, caption in enumerate(('Все события', 'Мои выстрелы', 'По мне')):
            button = ttk.Button(bar, text=caption, command=lambda i=i: self.filter(i))
            button.pack(side='left', padx=(0, 6))
            self.buttons.append(button)
        self.marked = tk.BooleanVar(self.window)
        ttk.Checkbutton(bar, text='Модули и экипаж', variable=self.marked,
                        command=lambda: self.filter(self.mode)).pack(side='left', padx=4)
        self.view = ttk.Button(bar, text='Открыть в 3D ↗', style='Accent.TButton', command=self.show)
        self.view.pack(side='right')
        self.view.state(['disabled'])
        self.status = ttk.Label(body, style='Muted.TLabel', wraplength=745,
                                text='Выберите запись боя. Двойной щелчок по событию откроет 3D в браузере.')
        self.status.pack(side='bottom', anchor='w', pady=(12, 0))
        columns = ('time', 'direction', 'vehicle', 'part', 'hp', 'state')
        self.tree = ttk.Treeview(body, columns=columns, show='headings', selectmode='browse')
        for col, label, width in zip(columns, ('Время', 'Направление', 'Вторая машина', 'Контакт', 'HP цели', 'Модули и экипаж'),
                                     (85, 122, 200, 245, 82, 280)):
            self.tree.heading(col, text=label)
            self.tree.column(col, width=width, minwidth=65, stretch=col in ('vehicle', 'part', 'state'))
        scroll = ttk.Scrollbar(body, command=self.tree.yview)
        scroll.pack(side='right', fill='y')
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(fill='both', expand=True)
        self.tree.bind('<Double-1>', lambda event: self.show() if self.tree.identify_row(event.y) else None)
        self.tree.bind('<Return>', lambda _: self.show())
        self.window.after_idle(self.choose)

    def choose(self):
        if self.busy or not self.window.winfo_exists():
            return
        path = filedialog.askopenfilename(parent=self.window, title='Открыть реплей Tanks Blitz',
                                          initialdir=str(self.folder), filetypes=[('Tanks Blitz', '*.tbreplay')])
        if path:
            self.load(Path(path))

    def load(self, path):
        self.folder = path.parent
        root, tool = Path(self.app.settings.game), self.app.tool()
        if not (root / 'Data/XML/item_defs/vehicles').is_dir() or not tool or not tool.is_file():
            messagebox.showerror('Реплеи', 'Укажите папку Tanks Blitz и dvpl.exe в настройках.', parent=self.window)
            return
        self.run('Чтение реплея…', lambda: Battle(path, root, tool), self.loaded)

    def run(self, caption, work, done):
        if self.busy or self.app.future is not None:
            self.status.configure(text='Дождитесь завершения текущей операции.')
            return
        self.busy = True
        self.open.state(['disabled'])
        self.view.state(['disabled'])
        self.status.configure(text=caption)

        def execute():
            try:
                return work()
            except Exception as exc:
                return exc

        def finish(result):
            if not self.window.winfo_exists():
                return
            self.busy = False
            self.open.state(['!disabled'])
            if self.tree.selection():
                self.view.state(['!disabled'])
            if isinstance(result, Exception):
                self.status.configure(text=f'Ошибка · {result}')
            else:
                done(result)
        self.app.submit(caption, execute, finish)

    def loaded(self, battle):
        self.battle = battle
        self.heading.configure(text=f'{battle.label(battle.player)} · {battle.meta["mapName"]}')
        self.file.configure(text=battle.path.name)
        self.marked.set(False)
        self.filter(0)

    def filter(self, mode):
        if not self.battle or self.busy:
            return
        self.mode = mode
        for i, button in enumerate(self.buttons):
            button.configure(style='Accent.TButton' if i == mode else 'TButton')
        self.tree.delete(*self.tree.get_children())
        for i, row in enumerate(self.battle.rows):
            if mode and row['outgoing'] != (mode == 1):
                continue
            markers = self.battle.markers(row)
            if self.marked.get() and not markers:
                continue
            state = ', '.join(m['label'] + ('' if m['paired'] else ' (?)') for m in markers)
            t = row['time']
            values = (f'{t:.2f} с'.replace('.', ','), 'Мой выстрел' if row['outgoing'] else 'По мне',
                      *self.battle.details(row), state or '—')
            self.tree.insert('', 'end', iid=str(i), values=values)
        items = self.tree.get_children()
        if items:
            self.tree.selection_set(items[0])
            self.tree.focus(items[0])
            self.view.state(['!disabled'])
        else:
            self.view.state(['disabled'])
        self.status.configure(text=f'Событий · {len(items)}. Двойной щелчок открывает 3D. (?) — совпали время и цель, стрелок не подтверждён.')

    def show(self):
        if not self.tree.selection() or self.busy:
            return
        index = int(self.tree.selection()[0])
        def launch(path):
            opened = webbrowser.open(path.as_uri())
            self.status.configure(text=('Открыто в браузере · ' if opened else 'Файл 3D · ') + str(path))
        self.run('Подготовка 3D…', lambda: self.battle.page(index), launch)

