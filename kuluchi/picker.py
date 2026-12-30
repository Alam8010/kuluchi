"""The top of the main screen: which model he thinks with, a list for changing that, and a search through all models.

    the yellow box   the model in use; a click opens the list of those that can be used right now
    the search box   all models, online and for this PC, each with its status: signed in, downloaded, sign in, download
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter.font import Font
from typing import TYPE_CHECKING

from .looks import BACKGROUND, BUTTON, BUTTON_HOVER, CARD, DIM, EDGE, GOOD, MAIN, ON_MAIN, TEXT, Field, Press, pill

if TYPE_CHECKING:
    from .choices import Choices, Entry

MOST = 80  # so many rows are drawn at once; with OpenRouter there can be hundreds


class Picker:
    HEIGHT = 100  # of what is always there

    def __init__(self, root: tk.Tk, choices: Choices, px: Callable[[float], int], open_page: Callable[[str], None]) -> None:
        """`open_page` opens the Models page at the card with this name."""
        self._root, self._choices, self._px, self._open_page = root, choices, px, open_page
        self.is_open = False
        self._all = False  # all models, or only those that are ready
        self._bar = tk.Frame(root, bg=BACKGROUND)
        self._chip = tk.Canvas(self._bar, bg=BACKGROUND, highlightthickness=0, height=px(54), cursor="hand2")
        self._chip.pack(fill="x")
        self._chip.bind("<Button-1>", lambda _: self._toggle())
        self._chip.bind("<Configure>", lambda _: self._draw_chip())
        self._chip.bind("<Enter>", lambda _: self._draw_chip(hover=True))
        self._chip.bind("<Leave>", lambda _: self._draw_chip())
        self._search = Field(self._bar, "🔍  Search all models", px)
        self._search.pack(fill="x", pady=(px(8), 0))

        self._panel = tk.Frame(root, bg=CARD, highlightthickness=px(1), highlightbackground=EDGE)
        self._inside = Field(self._panel, "🔍  Search the models that are ready", px)
        self._more = Press(self._panel, "Sign in, add a key or download", self._to_the_page, px)
        self._rows = Rows(self._panel, px, self._picked)
        for field in (self._search, self._inside):
            field.value.trace_add("write", lambda *_, field=field: self._typed(field))
            for key, step in (("<Down>", 1), ("<Up>", -1)):
                field.entry.bind(key, lambda _, step=step: self._rows.move(step))
            field.entry.bind("<Return>", lambda _: self._rows.pick())
        self._search.entry.bind("<FocusIn>", lambda _: self._open(True), add="+")
        root.bind("<Button-1>", self._clicked, add="+")

    # ---- where it is ----

    def place(self, left: int, top: int, width: int, bottom: int) -> None:
        self._where = left, top, width, bottom
        self._bar.place(x=left, y=top, width=width)
        if self.is_open:
            self._place_panel()

    def _place_panel(self) -> None:
        left, top, width, bottom = self._where
        below = top + self._px(self.HEIGHT if self._all else 58)
        if width < self._px(560):  # in a narrow window it covers everything from side to side
            left, width = self._px(10), self._root.winfo_width() - self._px(20)
        self._panel.place(x=left, y=below, width=width, height=max(self._px(120), bottom - below))
        self._panel.lift()

    # ---- the model in use ----

    def _draw_chip(self, hover: bool = False) -> None:
        chip, px, width = self._chip, self._px, self._chip.winfo_width()
        if width < 50:
            return
        name = self._choices.in_use
        chip.delete("all")
        self._back = pill(width, px(54), "#2b2614" if name else CARD, "#ffffff" if hover else MAIN, BACKGROUND, px(12), px(2))
        chip.create_image(0, 0, image=self._back, anchor="nw")
        chip.create_oval(px(16), px(22), px(26), px(32), fill=MAIN if name else DIM, outline="")
        chip.create_text(px(38), px(7), text="CURRENT MODEL", fill=DIM, font=("Segoe UI Semibold", 7), anchor="nw")
        where = f"  ·  {self._choices.in_use_where}" if name else ""
        font = Font(self._root, ("Segoe UI Semibold", 13))
        text = cut(name or "None yet. Choose one", font, width - px(90))
        chip.create_text(px(38), px(20), text=text, fill=MAIN if name else TEXT, font=font, anchor="nw")
        after = px(38) + font.measure(text)
        chip.create_text(after, px(26), text=cut(where, Font(self._root, ("Segoe UI", 9)), width - px(44) - after), fill=DIM, font=("Segoe UI", 9), anchor="nw")
        middle = width - px(24)
        chip.create_line(
            middle - px(6), px(25), middle, px(31), middle + px(6), px(25), fill=TEXT, width=px(2.4), capstyle="round", joinstyle="round"
        )

    # ---- opening and closing ----

    def _toggle(self) -> None:
        if self.is_open and not self._all:
            self.close()
        else:
            self._open(False)

    def _open(self, everything: bool) -> None:
        if self.is_open and self._all == everything:
            return
        self.close(keep_focus=everything)
        self.is_open, self._all = True, everything
        for part in (self._inside, self._more, self._rows.frame):
            part.pack_forget()
        px = self._px
        if not everything:
            self._inside.pack(fill="x", padx=px(10), pady=(px(10), px(4)))
            self._more.pack(side="bottom", pady=px(9))
        self._rows.frame.pack(fill="both", expand=True, padx=(px(4), px(2)), pady=px(4))
        self._place_panel()
        self.refresh()
        self._rows.to_the_top()
        if not everything:
            self._inside.entry.focus_set()

    def close(self, keep_focus: bool = False) -> None:
        self.is_open = False
        self._panel.place_forget()
        for field in (self._search, self._inside):
            field.value.set("")
        if not keep_focus:
            self._root.focus_set()

    def _clicked(self, event: tk.Event) -> None:
        """A click anywhere else closes the list."""
        if self.is_open and not str(event.widget).startswith((str(self._panel), str(self._bar))):
            self.close()

    def _typed(self, field: Field) -> None:
        if self.is_open and (field is self._search) == self._all:
            self.refresh()
            self._rows.to_the_top()

    # ---- what is in the list ----

    def refresh(self) -> None:
        self._draw_chip()
        if not self.is_open:
            return
        wanted = (self._search if self._all else self._inside).value.get()
        entries = self._choices.everything(wanted, only_ready=not self._all)
        nothing = "No model fits these words." if wanted else "Nothing is ready yet. Press the button below, and choose one."
        self._rows.show(entries, nothing)

    def _picked(self, entry: Entry) -> None:
        if not self._choices.pick(entry):
            self.close()
            self._open_page(entry.id)
        elif entry.ready:
            self.close()

    def _to_the_page(self) -> None:
        self.close()
        self._open_page("")


class Rows:
    """The list itself: a name, where it runs, and its status."""

    def __init__(self, parent: tk.Widget, px: Callable[[float], int], picked: Callable[[Entry], None]) -> None:
        self._px, self._picked = px, picked
        self.frame = tk.Frame(parent, bg=CARD)
        self._canvas = tk.Canvas(self.frame, bg=CARD, highlightthickness=0, cursor="hand2")
        self._bar = ScrollBar(self.frame, self._canvas, px)
        self._canvas.pack(side="left", fill="both", expand=True)
        self._entries: list[Entry] = []
        self._shown: object = None
        self._nothing = ""
        self._tops: list[int] = []  # where each row begins
        self._at = -1  # the row that is highlighted
        self._canvas.bind("<Configure>", lambda _: self._draw())
        self._canvas.bind("<Motion>", lambda event: self._highlight(self._row_at(event)))
        self._canvas.bind("<Leave>", lambda _: self._highlight(-1))
        self._canvas.bind("<Button-1>", lambda event: self.pick(self._row_at(event)))

    def show(self, entries: list[Entry], nothing: str) -> None:
        if (entries, nothing) != self._shown:
            self._shown = entries, nothing
            self._entries, self._nothing = entries, nothing
            self._at = min(self._at, len(entries) - 1)
            self._draw()

    def to_the_top(self) -> None:
        self._canvas.yview_moveto(0)
        self._highlight(-1)

    def _draw(self) -> None:
        canvas, px, width = self._canvas, self._px, self._canvas.winfo_width()
        if width < 60:
            return
        canvas.delete("all")
        self._images, self._tops = [], []
        bold, small = Font(canvas, ("Segoe UI Semibold", 10)), Font(canvas, ("Segoe UI", 8))
        y, group = px(2), ""
        for number, entry in enumerate(self._entries[:MOST]):
            if entry.group != group:
                group = entry.group
                canvas.create_text(px(10), y + px(7), text=group.upper(), fill=DIM, font=("Segoe UI Semibold", 7), anchor="nw")
                y += px(25)
            self._tops.append(y)
            canvas.create_rectangle(px(3), y, width - px(3), y + px(44), fill=CARD, outline="", tags=f"row {number}")
            wide = self._status(entry, width - px(12), y + px(10), small)
            room = width - px(36) - wide
            canvas.create_text(px(12), y + px(5), text=cut(entry.name, bold, room), fill=MAIN if entry.in_use else TEXT, font=bold, anchor="nw")
            canvas.create_text(px(12), y + px(24), text=cut(entry.where, small, room), fill=DIM, font=small, anchor="nw")
            y += px(46)
        if not self._entries:
            canvas.create_text(px(12), y + px(8), text=self._nothing, fill=TEXT, font=("Segoe UI", 10), anchor="nw", width=width - px(24))
        elif len(self._entries) > MOST:
            canvas.create_text(px(12), y + px(6), text=f"{len(self._entries) - MOST} more. Type a part of the name to find them.", fill=DIM, font=small, anchor="nw")
            y += px(26)
        canvas.configure(scrollregion=(0, 0, width, y + px(4)))
        self._highlight(self._at, again=True)

    def _status(self, entry: Entry, right: int, top: int, font: Font) -> int:
        """In green if it is ready; what still has to be done looks like the button that it is. Returns how wide it is."""
        px, text = self._px, entry.status
        width, height = font.measure(text) + px(20), px(24)
        if entry.in_use:
            fill, edge, ink = MAIN, MAIN, ON_MAIN
        elif entry.ready:
            fill, edge, ink = "#16301f", "#2f6b45", GOOD
        else:
            fill, edge, ink = BUTTON, EDGE, TEXT
        image = pill(width, height, fill, edge, CARD, px(8), max(1, px(1)))
        self._images.append(image)
        self._canvas.create_image(right - width, top, image=image, anchor="nw")
        self._canvas.create_text(right - width / 2, top + height / 2, text=text, fill=ink, font=font)
        return width

    def _row_at(self, event: tk.Event) -> int:
        y = self._canvas.canvasy(event.y)
        return next((number for number, top in enumerate(self._tops) if top <= y < top + self._px(44)), -1)

    def _highlight(self, row: int, again: bool = False) -> None:
        if row != self._at or again:
            self._canvas.itemconfigure(f"row {self._at}", fill=CARD)
            self._canvas.itemconfigure(f"row {row}", fill=BUTTON_HOVER)
            self._at = row

    def move(self, step: int) -> None:
        if self._tops:
            self._highlight(max(0, min(len(self._tops) - 1, self._at + step)))
            total, seen = self._canvas.bbox("all")[3], self._canvas.winfo_height()
            top, now = self._tops[self._at], self._canvas.canvasy(0)
            if top < now or top + self._px(46) > now + seen:
                self._canvas.yview_moveto(max(0, top - seen / 2) / max(1, total))

    def pick(self, row: int | None = None) -> None:
        row = (self._at if self._at >= 0 else 0) if row is None else row
        if 0 <= row < len(self._tops):
            self._picked(self._entries[row])


class ScrollBar:
    """One of his own, because Windows' is white."""

    def __init__(self, parent: tk.Widget, canvas: tk.Canvas, px: Callable[[float], int]) -> None:
        self._canvas = canvas
        track = tk.Frame(parent, bg=parent["bg"], width=px(9))
        track.pack(side="right", fill="y", padx=px(2), pady=px(4))
        self._thumb = tk.Frame(track, bg=EDGE, cursor="hand2")
        self._thumb.bind(
            "<B1-Motion>", lambda event: canvas.yview_moveto((event.y_root - track.winfo_rooty()) / max(1, track.winfo_height()))
        )
        canvas.configure(yscrollcommand=self._show)
        canvas.winfo_toplevel().bind("<MouseWheel>", self._roll, add="+")

    def _show(self, first: str, last: str) -> None:
        if float(last) - float(first) >= 1:
            self._thumb.place_forget()
        else:
            self._thumb.place(relwidth=1, rely=float(first), relheight=float(last) - float(first))

    def _roll(self, event: tk.Event) -> None:
        inside = self._canvas.winfo_containing(event.x_root, event.y_root)
        if self._thumb.winfo_manager() and inside and str(inside).startswith(str(self._canvas.master)):
            self._canvas.yview_scroll(-round(event.delta / 60), "units")


def cut(text: str, font: Font, room: int) -> str:
    """As much of it as there is room for."""
    if font.measure(text) <= room:
        return text
    while text and font.measure(f"{text}…") > room:
        text = text[:-1]
    return f"{text.rstrip()}…" if text.strip(" ·") else ""
