"""Shared desktop vehicle preview."""
import tkinter as tk
from tkinter import messagebox, ttk
from urllib.parse import urlencode
import webbrowser

from .desktop_levels import badge
from .pc_names import CLASSES
from .print_card import card_html, save_card


def vehicle_card(parent, app, row, picture, nation, level_label="Уровень", stats=(), *, root):
    tr = app.tr
    window = tk.Toplevel(parent)
    window.title(row.name)
    window.bind("<Escape>", lambda _: window.destroy())
    frame = ttk.Frame(window, padding=18)
    frame.pack(fill="both", expand=True)
    ttk.Label(frame, text=row.name, style="Title.TLabel", wraplength=700).grid(
        columnspan=2, sticky="w", pady=(0, 12))
    left = ttk.Frame(frame)
    left.grid(row=1, column=0, sticky="nw")
    try:
        window.picture = tk.PhotoImage(data=picture) if picture else None
    except tk.TclError:
        window.picture = None
    if window.picture:
        ttk.Label(left, image=window.picture).pack(pady=(0, 10))
    right = ttk.Frame(frame)
    right.grid(row=1, column=1, sticky="nw", padx=(24, 0))
    fields = []
    for label, value in ((level_label, badge(row.level) if row.level else ""),
                         ("Класс", CLASSES.get(row.kind, row.kind)), ("Нация", nation)):
        if value:
            fields.append((tr(label), tr(value)))
            ttk.Label(right, text=tr(label), style="Muted.TLabel").pack(anchor="w")
            ttk.Label(right, text=tr(value), wraplength=240).pack(anchor="w", pady=(0, 10))
    options = stats if isinstance(stats, dict) else {}
    labels = [f"База {i} · {key}" if key != "ИС-5 · снимок экрана" else key
              for i, key in enumerate(options, 1)]
    if options:
        selector = ttk.Combobox(right, width=39, state="readonly", values=labels)
        selector.current(0)
        selector.pack(fill="x", pady=(0, 5))

    def selected_stats():
        return options[list(options)[selector.current()]] if options else stats

    if stats:
        box = ttk.Frame(right)
        box.pack(fill="both", expand=True)
        text = tk.Text(box, width=44, height=min(16, len(selected_stats())+2), wrap="word",
                       font="TkDefaultFont", relief="flat", padx=8, pady=6,
                       bg="#1c293b", fg="#edf2fa")
        bar = ttk.Scrollbar(box, command=text.yview)
        text.configure(yscrollcommand=bar.set)
        text.tag_configure("section", foreground="#ffce65", spacing1=6, spacing3=3)

        def populate(*_):
            text.configure(state="normal")
            text.delete("1.0", "end")
            for line in selected_stats():
                text.insert("end", line + "\n", "section" if "  " not in line else "value")
            text.yview_moveto(0)
            text.configure(state="disabled")

        if options:
            selector.bind("<<ComboboxSelected>>", populate)
        populate()
        bar.pack(side="right", fill="y")
        text.pack(fill="both", expand=True)

    if options:
        from .card_compare import comparison

        def compare_selected():
            comparison(window, app, row.name, selected_stats(), labels[selector.current()])

        ttk.Button(left, text=tr("Сравнить характеристики"), command=compare_selected).pack(anchor="w", pady=4)

    def print_card():
        try:
            source = labels[selector.current()].split(" · ")[0] if options else ""
            if source == "ИС-5":
                source = "Снимок экрана"
            html = card_html(row.name, picture, fields, selected_stats(), app.settings.language, tr, source=source)
            path = save_card(root, row.name, html)
            app.log_line(str(path))
            if not webbrowser.open(path.as_uri()):
                messagebox.showinfo(tr("Карточка для печати"), str(path), parent=window)
        except (OSError, ValueError, webbrowser.Error) as exc:
            messagebox.showerror(tr("Карточка для печати"), str(exc), parent=window)

    url = f"https://{app.settings.language}.wikipedia.org/wiki/Special:Search?" + urlencode({"search": row.name})
    ttk.Button(frame, text="Wikipedia ↗", command=lambda: webbrowser.open(url)).grid(
        row=2, column=0, sticky="w", pady=(16, 0))
    ttk.Button(frame, text=tr("Карточка для печати"), command=print_card, style="Accent.TButton").grid(
        row=2, column=1, sticky="e", pady=(16, 0))
    return window, left
