"""Shared numeric filters. A missing tier is a separate choice, never zero."""
from collections import Counter
from tkinter import ttk

from .pc_names import ROMAN


BADGES = {str(n): roman for n, roman in enumerate(ROMAN) if n}


def badge(level):
    return BADGES.get(level, "—")


class LevelBar(ttk.Frame):
    def __init__(self, parent, tr, refresh, ranks=False):
        super().__init__(parent)
        self.tr, self.refresh = tr, refresh
        self.label = "Ранг" if ranks else "Уровень"
        self.value = None
        self.buttons = {}
        self.caption = ttk.Label(self, style="Muted.TLabel")
        self.caption.pack(side="left", padx=(0, 10))
        for value in (None, *map(str, range(1, len(ROMAN))), ""):
            self.buttons[value] = ttk.Button(self, command=lambda v=value: self.select(v))

    def select(self, value):
        self.value = value
        self.refresh()

    def filter(self, rows, model_levels=None):
        def levels(row):
            return (row.level,) if model_levels is None else model_levels.get(id(row), ("",))
        counts = Counter(level for row in rows for level in levels(row))
        self.caption.configure(text=self.tr(self.label))
        for value, button in self.buttons.items():
            button.pack_forget()
            if value is not None and value not in counts and value != self.value:
                continue
            label = self.tr("Все") if value is None else self.tr("Без данных") if not value else badge(value)
            button.configure(text=label, width=max(3, len(label)+1),
                             style="Active.Level.TButton" if value == self.value else "Level.TButton")
            button.pack(side="left", padx=(0, 3))
        return rows if self.value is None else [row for row in rows if self.value in levels(row)]
