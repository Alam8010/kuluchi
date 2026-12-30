"""The colours of Kuluchi's window, and its buttons and boxes with round corners."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from functools import lru_cache
from tkinter.font import Font

from PIL import Image, ImageDraw, ImageTk

BACKGROUND, CARD, TEXT, DIM = "#0b0f16", "#151d2a", "#eef3fb", "#9fb0c9"
BUTTON, BUTTON_HOVER, EDGE, EDGE_HOVER = "#2a3850", "#3a4d6d", "#53698f", "#8fa9d6"
MAIN, MAIN_HOVER, ON_MAIN = "#ffd03a", "#ffe07a", "#241c12"  # what matters most is as yellow as he is
GOOD, FIELD = "#7fe0a0", "#0e1420"


@lru_cache(maxsize=300)
def pill(width: int, height: int, fill: str, edge: str, behind: str, round_by: int, line: int = 1) -> ImageTk.PhotoImage:
    """A shape with round corners. It is drawn four times as large and made smaller, which gives smooth edges."""
    big = Image.new("RGB", (width * 4, height * 4), behind)
    ImageDraw.Draw(big).rounded_rectangle((0, 0, width * 4 - 1, height * 4 - 1), radius=round_by * 4, fill=fill, outline=edge, width=line * 4)
    return ImageTk.PhotoImage(big.resize((width, height), Image.Resampling.LANCZOS))


class Press(tk.Label):
    """A button. The `main` one is yellow; the others have a light edge, so that they can't be overlooked."""

    def __init__(self, parent: tk.Widget, text: str, pressed: Callable[[], None], px: Callable[[float], int], main: bool = False, size: int = 10) -> None:
        font = ("Segoe UI Semibold", size)
        height = px(size * 3.3)
        shape = Font(parent, font).measure(text) + px(26), height
        looks = [
            pill(*shape, fill, edge, parent["bg"], px(9), max(1, px(1)))
            for fill, edge in (((MAIN, MAIN), (MAIN_HOVER, "#ffffff")) if main else ((BUTTON, EDGE), (BUTTON_HOVER, EDGE_HOVER)))
        ]
        super().__init__(
            parent, text=text, image=looks[0], compound="center", bg=parent["bg"], fg=ON_MAIN if main else TEXT, font=font,
            borderwidth=0, padx=0, pady=0, cursor="hand2",
        )  # fmt: skip
        self.looks = looks  # Tk forgets pictures that nobody holds on to
        self.bind("<Button-1>", lambda _: pressed())
        self.bind("<Enter>", lambda _: self.configure(image=looks[1]))
        self.bind("<Leave>", lambda _: self.configure(image=looks[0]))


class Field(tk.Frame):
    """A box for typing something in."""

    def __init__(self, parent: tk.Widget, hint: str, px: Callable[[float], int], value: tk.StringVar | None = None, secret: bool = False) -> None:
        super().__init__(parent, bg=FIELD, highlightthickness=max(1, px(1)), highlightbackground=EDGE, highlightcolor=MAIN)
        self.value = value or tk.StringVar(self)
        self.entry = tk.Entry(
            self, textvariable=self.value, bg=FIELD, fg=TEXT, insertbackground=MAIN, relief="flat", font=("Segoe UI", 10),
            highlightthickness=0, borderwidth=0, show="•" if secret else "",
        )  # fmt: skip
        self.entry.pack(fill="both", expand=True, padx=px(10), pady=px(6))
        self._hint = tk.Label(self, text=hint, bg=FIELD, fg=DIM, font=("Segoe UI", 10), borderwidth=0, cursor="xterm")
        self._place = {"x": px(10), "rely": 0.5, "anchor": "w"}
        self._hint.bind("<Button-1>", lambda _: self.entry.focus_set())
        self.entry.bind("<FocusIn>", lambda _: self.configure(highlightbackground=MAIN))
        self.entry.bind("<FocusOut>", lambda _: self.configure(highlightbackground=EDGE))
        self._watch = self.value.trace_add("write", lambda *_: self._show_hint())
        self.bind("<Destroy>", self._unwatch)
        self._show_hint()

    def _show_hint(self) -> None:
        self._hint.place_forget() if self.value.get() else self._hint.place(**self._place)

    def _unwatch(self, event: tk.Event) -> None:
        if event.widget is self and self._watch:
            self.value.trace_remove("write", self._watch)
            self._watch = ""
