"""The Models page: what Kuluchi can think with, and the buttons for signing in, downloading and choosing.

It covers the whole window while it is open. What is on it comes from choices.py.
"""

from __future__ import annotations

import dataclasses
import tkinter as tk
from collections.abc import Callable
from tkinter import messagebox
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .choices import Card, Choices

BACKGROUND, CARD, TEXT, DIM = "#0b0f16", "#131a25", "#e9eff8", "#8f9fb8"
BUTTON, BUTTON_HOVER = "#232d3d", "#303d52"
MAIN, MAIN_HOVER, ON_MAIN = "#ffd03a", "#ffde70", "#2c2226"  # the button that matters most is as yellow as he is
GOOD = "#7ddc9a"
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

        self._frame = tk.Frame(root, bg=BACKGROUND)
        head = tk.Frame(self._frame, bg=BACKGROUND)
        head.pack(fill="x", padx=px(14), pady=(px(12), px(4)))
        self._press(head, "‹ Back", self.close).pack(side="left")
        tk.Label(head, text="Models", bg=BACKGROUND, fg=TEXT, font=("Segoe UI Semibold", 14)).pack(side="left", padx=px(12))
        self._canvas = tk.Canvas(self._frame, bg=BACKGROUND, highlightthickness=0)
        # A scroll bar of his own, because Windows' is white.
        track = tk.Frame(self._frame, bg=BACKGROUND, width=px(8))
        track.pack(side="right", fill="y", padx=px(3), pady=px(4))
        self._thumb = tk.Frame(track, bg=BUTTON_HOVER, cursor="hand2")
        self._thumb.bind("<B1-Motion>", lambda event: self._canvas.yview_moveto((event.y_root - track.winfo_rooty()) / max(1, track.winfo_height())))
        self._canvas.configure(yscrollcommand=self._show_place)
        self._canvas.pack(side="left", fill="both", expand=True)
        self._list = tk.Frame(self._canvas, bg=BACKGROUND)
        self._place = self._canvas.create_window(0, 0, window=self._list, anchor="nw")
        self._canvas.bind("<Configure>", lambda _: self._fit())
        self._list.bind("<Configure>", lambda _: self._canvas.configure(scrollregion=self._canvas.bbox("all")))
        root.bind("<MouseWheel>", self._roll)

    def open(self) -> None:
        self.is_open = True
        self._frame.place(relwidth=1, relheight=1)
        self._frame.lift()
        self.refresh()

    def close(self) -> None:
        self.is_open = False
        self._frame.place_forget()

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
        self._title("Online models", "With your own account. These are the cleverest, and need the internet.")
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
        box = tk.Frame(self._list, bg=CARD, highlightthickness=px(1), highlightbackground=MAIN if card.in_use else CARD)
        box.pack(fill="x", padx=px(14), pady=px(5))
        top = tk.Frame(box, bg=CARD)
        top.pack(fill="x", padx=px(12), pady=(px(9), px(2)))
        tk.Label(top, text=card.name, bg=CARD, fg=TEXT, font=("Segoe UI Semibold", 12)).pack(side="left")
        if card.in_use:
            tk.Label(top, text="In use", bg=CARD, fg=MAIN, font=("Segoe UI Semibold", 9)).pack(side="right")
        self._line(card.about, box)
        if card.note:
            self._line(card.note, box, GOOD if card.note.startswith(("Signed in", "Works")) else TEXT)
        if card.progress is not None:
            self._bar(card, box)
        if card.models:
            self._model_choice(card, box)
        row = tk.Frame(box, bg=CARD)
        row.pack(fill="x", padx=px(12), pady=(px(4), px(11)))
        for number, (action, text) in enumerate(card.buttons):
            main = number == 0 and action in ("use", "sign in", "download")
            self._press(row, text, lambda action=action: self._pressed(card, action), main).pack(side="left", padx=(0, px(7)))

    def _bar(self, card: Card, box: tk.Frame) -> None:
        row = tk.Frame(box, bg=CARD)
        row.pack(fill="x", padx=self._px(12), pady=self._px(4))
        percent = tk.Label(row, text="0%", bg=CARD, fg=TEXT, font=("Segoe UI", 9), width=5, anchor="e")
        percent.pack(side="right")
        back = tk.Frame(row, bg=BUTTON, height=self._px(7))
        back.pack(side="left", fill="x", expand=True)
        self._bars[card.id] = tk.Frame(back, bg=MAIN), percent

    def _model_choice(self, card: Card, box: tk.Frame) -> None:
        """Which of Claude's or GPT's models it should be."""
        named = dict(card.models).get(card.model, card.model)
        label = tk.Label(
            box, text=f"{named}  ▾", bg=BUTTON, fg=TEXT, font=("Segoe UI", 9), anchor="w", padx=self._px(10), pady=self._px(5), cursor="hand2"
        )
        label.pack(anchor="w", padx=self._px(12), pady=self._px(4))

        def choose(event: tk.Event) -> None:
            menu, chosen = self._menu(), tk.StringVar(self._root, value=card.model)
            for name, text in card.models:
                menu.add_radiobutton(
                    label=text, value=name, variable=chosen, command=lambda name=name: self._choices.choose_model(card.id, name)
                )
            self._pop_up(menu, event)

        label.bind("<Button-1>", choose)

    def _press(self, parent: tk.Widget, text: str, pressed: Callable[[], None], main: bool = False) -> tk.Label:
        back, over, ink = (MAIN, MAIN_HOVER, ON_MAIN) if main else (BUTTON, BUTTON_HOVER, TEXT)
        button = tk.Label(
            parent, text=text, bg=back, fg=ink, font=("Segoe UI Semibold" if main else "Segoe UI", 9),
            padx=self._px(11), pady=self._px(5), cursor="hand2",
        )  # fmt: skip
        button.bind("<Button-1>", lambda _: pressed())
        button.bind("<Enter>", lambda _: button.configure(bg=over))
        button.bind("<Leave>", lambda _: button.configure(bg=back))
        return button

    def _pressed(self, card: Card, action: str) -> None:
        if action == "delete" and not messagebox.askyesno(
            "Kuluchi", f"Delete {card.name} from this PC?\n\nYou can download it again later.", parent=self._root
        ):
            return
        self._choices.press(card.id, action)

    # ---- size and scrolling ----

    def _fit(self) -> None:
        room = self._canvas.winfo_width()
        width = min(room, self._px(WIDEST))  # on a full screen, lines right across would be hard to read
        self._canvas.itemconfigure(self._place, width=width)
        self._canvas.coords(self._place, (room - width) // 2, 0)

    def _show_place(self, first: str, last: str) -> None:
        if float(last) - float(first) >= 1:
            self._thumb.place_forget()
        else:
            self._thumb.place(relwidth=1, rely=float(first), relheight=float(last) - float(first))

    def _roll(self, event: tk.Event) -> None:
        if self.is_open and self._list.winfo_height() > self._canvas.winfo_height():
            self._canvas.yview_scroll(-round(event.delta / 60), "units")
