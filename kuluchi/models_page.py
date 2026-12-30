"""The Models page: what Kuluchi can think with, and the buttons for signing in, downloading and choosing.

It covers the whole window while it is open. What is on it comes from choices.py.
"""

from __future__ import annotations

import dataclasses
import tkinter as tk
from collections.abc import Callable
from tkinter import messagebox
from typing import TYPE_CHECKING

from .looks import BACKGROUND, BUTTON, CARD, DIM, EDGE, GOOD, MAIN, ON_MAIN, TEXT, Field, Press
from .picker import ScrollBar

if TYPE_CHECKING:
    from .choices import Card, Choices

WIDEST = 640


class ModelsPage:
    def __init__(
        self, root: tk.Tk, choices: Choices, px: Callable[[float], int],
        menu: Callable[[], tk.Menu], pop_up: Callable[[tk.Menu, tk.Event], None],
    ) -> None:  # fmt: skip
        self._choices, self._px, self._menu, self._pop_up = choices, px, menu, pop_up
        self._root = root
        self.is_open = False
        self._shown: object = None  # what is on the page now; only a change makes it worth drawing again
        self._bars: dict[str, tuple[tk.Frame, tk.Label]] = {}
        self._cards: dict[str, tk.Frame] = {}
        self._typed: dict[str, tk.StringVar] = {}  # what they have typed into a card so far

        self._frame = tk.Frame(root, bg=BACKGROUND)
        head = tk.Frame(self._frame, bg=BACKGROUND)
        head.pack(fill="x", padx=px(14), pady=(px(12), px(4)))
        Press(head, "←  Back", self.close, px, size=11).pack(side="left")
        tk.Label(head, text="Models", bg=BACKGROUND, fg=TEXT, font=("Segoe UI Semibold", 15)).pack(side="left", padx=px(14))
        self._canvas = tk.Canvas(self._frame, bg=BACKGROUND, highlightthickness=0)
        ScrollBar(self._frame, self._canvas, px)
        self._canvas.pack(side="left", fill="both", expand=True)
        self._list = tk.Frame(self._canvas, bg=BACKGROUND)
        self._place = self._canvas.create_window(0, 0, window=self._list, anchor="nw")
        self._canvas.bind("<Configure>", lambda _: self._fit())
        self._list.bind("<Configure>", lambda _: self._canvas.configure(scrollregion=self._canvas.bbox("all")))

    def open(self, at: str = "") -> None:
        """`at` is the card that they want to see."""
        self.is_open = True
        self._frame.place(relwidth=1, relheight=1)
        self._frame.lift()
        self._frame.focus_set()
        self.refresh()
        self._root.update_idletasks()
        card = self._cards.get(at)
        self._canvas.yview_moveto(max(0, card.winfo_y() - self._px(8)) / max(1, self._list.winfo_height()) if card else 0)

    def close(self) -> None:
        self.is_open = False
        self._frame.place_forget()
        self._typed.clear()
        self._shown = None
        self._root.focus_set()

    def refresh(self) -> None:
        if not self.is_open:
            return
        online, ready, more = self._choices.online(), self._choices.on_this_pc(), self._choices.to_download()
        everything = [*online, *ready, *more]
        now = [dataclasses.replace(card, progress=None if card.progress is None else 0.0) for card in everything], len(online), len(ready)
        if now != self._shown:
            self._shown = now
            self._draw(online, ready, more)
        for card in everything:
            if card.progress is not None and card.id in self._bars:
                bar, percent = self._bars[card.id]
                bar.place(relwidth=max(0.004, card.progress), relheight=1)
                percent.configure(text=f"{card.progress:.0%}")

    # ---- drawing ----

    def _draw(self, online: list[Card], ready: list[Card], more: list[Card]) -> None:
        for widget in self._list.winfo_children():
            widget.destroy()
        self._bars.clear()
        self._cards.clear()
        self._title("Online models", "With your own account or key. These are the cleverest, and need the internet.")
        for card in online:
            self._card(card)
        self._title("Local models", "They run on this PC: free, private, and they work without internet. They are simpler and slower.")
        self._smaller_title("Available on this PC")
        for card in ready:
            self._card(card)
        if not ready:
            self._line("None yet. Download one below, so that I can also think when there is no internet.")
        if more:
            self._smaller_title("Can be downloaded")
        for card in more:
            self._card(card)
        tk.Frame(self._list, bg=BACKGROUND, height=self._px(20)).pack()
        self._fit()

    def _title(self, text: str, about: str) -> None:
        tk.Label(self._list, text=text, bg=BACKGROUND, fg=TEXT, font=("Segoe UI Semibold", 13), anchor="w").pack(
            fill="x", padx=self._px(14), pady=(self._px(14), 0)
        )
        self._line(about)

    def _smaller_title(self, text: str) -> None:
        tk.Label(self._list, text=text, bg=BACKGROUND, fg=TEXT, font=("Segoe UI Semibold", 10), anchor="w").pack(
            fill="x", padx=self._px(14), pady=(self._px(10), 0)
        )

    def _line(self, text: str, inside: tk.Widget | None = None, colour: str = DIM) -> tk.Label:
        parent = inside or self._list
        label = tk.Label(
            parent, text=text, bg=parent["bg"], fg=colour, font=("Segoe UI", 9), anchor="w", justify="left",
        )  # fmt: skip
        label.pack(fill="x", padx=self._px(12 if inside else 14), pady=(0, self._px(4)))
        label.bind("<Configure>", lambda event: label.configure(wraplength=event.width))
        return label

    def _card(self, card: Card) -> None:
        px = self._px
        box = tk.Frame(self._list, bg=CARD, highlightthickness=px(2 if card.in_use else 1), highlightbackground=MAIN if card.in_use else "#26324a")
        self._cards[card.id] = box
        box.pack(fill="x", padx=px(14), pady=px(5))
        top = tk.Frame(box, bg=CARD)
        top.pack(fill="x", padx=px(12), pady=(px(9), px(2)))
        tk.Label(top, text=card.name, bg=CARD, fg=TEXT, font=("Segoe UI Semibold", 12)).pack(side="left")
        if card.in_use:
            tk.Label(top, text="In use", bg=MAIN, fg=ON_MAIN, font=("Segoe UI Semibold", 9), padx=px(9), pady=px(1)).pack(side="right")
        self._line(card.about, box)
        if card.note:
            self._line(card.note, box, GOOD if card.note.startswith(("Signed in", "Works", "Key added")) else TEXT)
        if card.progress is not None:
            self._bar(card, box)
        if card.models:
            self._model_choice(card, box)
        row = tk.Frame(box, bg=CARD)
        for number, (action, text) in enumerate(card.buttons):
            if card.asks and number == 1:  # first comes the website, then the box for the key, then the button for keeping it
                row.pack(fill="x", padx=px(12), pady=px(4))
                typed = self._typed.setdefault(card.id, tk.StringVar(self._root))
                field = Field(box, card.asks, px, typed, secret=True)
                field.pack(fill="x", padx=px(12), pady=px(4))
                field.entry.bind("<Return>", lambda _, action=action: self._pressed(card, action))
                row = tk.Frame(box, bg=CARD)
            main = number == 0 and action in ("use", "sign in", "download") or action == "add key"
            Press(row, text, lambda action=action: self._pressed(card, action), px, main).pack(side="left", padx=(0, px(7)))
        row.pack(fill="x", padx=px(12), pady=(px(4), px(11)))

    def _bar(self, card: Card, box: tk.Frame) -> None:
        row = tk.Frame(box, bg=CARD)
        row.pack(fill="x", padx=self._px(12), pady=self._px(4))
        percent = tk.Label(row, text="0%", bg=CARD, fg=TEXT, font=("Segoe UI", 9), width=5, anchor="e")
        percent.pack(side="right")
        back = tk.Frame(row, bg=BUTTON, height=self._px(7))
        back.pack(side="left", fill="x", expand=True)
        self._bars[card.id] = tk.Frame(back, bg=MAIN), percent

    def _model_choice(self, card: Card, box: tk.Frame) -> None:
        """Which of their models it should be."""
        named = dict(card.models).get(card.model, card.model)
        few = card.models if len(card.models) <= 14 else card.models[:9]  # OpenRouter has hundreds
        if len(few) < len(card.models):
            self._line("The list shows a few of them. All of them are in the search on the main screen.", box)
        label = tk.Label(
            box, text=f"{named}  ▾", bg=BUTTON, fg=TEXT, font=("Segoe UI", 10), anchor="w", padx=self._px(10), pady=self._px(5), cursor="hand2",
            highlightthickness=1, highlightbackground=EDGE,
        )
        label.pack(anchor="w", padx=self._px(12), pady=self._px(4))

        def choose(event: tk.Event) -> None:
            menu, chosen = self._menu(), tk.StringVar(self._root, value=card.model)
            for name, text in few:
                menu.add_radiobutton(
                    label=text, value=name, variable=chosen, command=lambda name=name: self._choices.choose_model(card.id, name)
                )
            self._pop_up(menu, event)

        label.bind("<Button-1>", choose)

    def _pressed(self, card: Card, action: str) -> None:
        if action == "delete" and not messagebox.askyesno(
            "Kuluchi", f"Delete {card.name} from this PC?\n\nYou can download it again later.", parent=self._root
        ):
            return
        typed = self._typed.pop(card.id, None) if action == "add key" else None
        self._choices.press(card.id, action, typed.get() if typed else "")

    # ---- size and scrolling ----

    def _fit(self) -> None:
        room = self._canvas.winfo_width()
        width = min(room, self._px(WIDEST))  # on a full screen, lines right across would be hard to read
        self._canvas.itemconfigure(self._place, width=width)
        self._canvas.coords(self._place, (room - width) // 2, 0)
