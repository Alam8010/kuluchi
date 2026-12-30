"""Kuluchi's window: a small chicken that shows what he is doing, and what was just said.

    click the chicken   wake him, stop him talking, or send him back to sleep
    Mute                he stops listening altogether until you unmute him
    the yellow box      which model he thinks with, and a list for changing that (see picker.py)
    Models              sign in, add keys, and download models
    Voice               try another voice; the one you pick is kept
    F11, or the corner  full screen, and back again (Esc also leaves it)
"""

from __future__ import annotations

import ctypes
import math
import os
import queue
import subprocess
import time
import tkinter as tk
from collections.abc import Callable
from ctypes import wintypes
from tkinter.font import Font
from typing import TYPE_CHECKING, Any

from PIL import Image, ImageTk

from . import config
from .chicken import GREY, YELLOW, Chicken, Pose, between, mix
from .events import Muted, NewVoice, Tapped
from .looks import BACKGROUND, BUTTON, BUTTON_HOVER, DIM, EDGE, EDGE_HOVER, MAIN, TEXT, pill
from .models_page import ModelsPage
from .picker import Picker
from .urdu import is_urdu

if TYPE_CHECKING:
    from .audio import Audio  # slow to load, and the window should appear at once
    from .choices import Choices


STATES = {
    "starting": "Waking up…",
    "downloading": "Getting my ears and my voice…",
    "asleep": "Say “Hey Kuluchi” or “Hey Chicken”",
    "listening": "I'm listening",
    "thinking": "Thinking…",
    "speaking": "Click me and I'll stop",
    "muted": "Microphone off",
    "resting": "Resting while you're away",
    "problem": "Something's wrong",
}
LYING_DOWN = {"starting", "downloading", "asleep", "muted", "resting"}


class Actor:
    """Moves the chicken: every frame, each part of its pose goes a little way towards where it should be."""

    def __init__(self) -> None:
        self._pose = Pose()
        self._awake = self._grey = 0.0  # from asleep to awake, and from colourful to grey
        self._last = self._hopped = 0.0
        self.is_moving = True

    def play(self, mood: str, level: float, now: float) -> Pose:
        """`level` is how loud it is right now: his own voice, or theirs."""
        pose, step = self._pose, min(now - self._last, 0.2)
        self._last = now
        up = mood not in LYING_DOWN
        if up and self._awake < 0.05:
            self._hopped = now

        def towards(value: float, goal: float, speed: float) -> float:
            return goal + (value - goal) * math.exp(-step * speed)

        self._awake = towards(self._awake, float(up), 5)
        self._grey = towards(self._grey, float(mood in ("muted", "resting")), 5)
        blink = 0.0 if now % 4.3 < 0.13 or now % 11.9 < 0.13 else 1.0
        wander = math.sin(now * 0.9) + 0.5 * math.sin(now * 2.3)
        goals = {
            "eyes": blink if up else 0.0,
            "beak": min(1.0, level * 1.4) if mood == "speaking" else 0.0,
            "wings": {"speaking": 0.12 + 0.5 * level, "listening": 0.1 + 0.25 * level}.get(mood, 0.0),
            "look": {"thinking": 0.8 * math.sin(now * 1.1), "listening": 0.25 * wander, "speaking": 0.2 * wander}.get(mood, 0.0),
            "up": float(mood == "thinking"),
            "lean": {"listening": 3.5 + 2 * level, "speaking": 1.6 * math.sin(now * 3.1), "thinking": -2.0}.get(mood, 0.0),
            "worry": float(mood == "problem"),
            "glow": 0.3 + 0.4 * level if up else 0.14,
            "snore": {"asleep": 1.0, "muted": 0.35, "resting": 0.6}.get(mood, 0.0),
        }
        quick = {"beak": 26, "eyes": 24, "wings": 12}
        for name, goal in goals.items():
            setattr(pose, name, towards(getattr(pose, name), goal, quick.get(name, 6)))
        pose.stands = self._awake
        pose.colour = mix(between(self._awake) if self._awake < 0.995 else YELLOW, GREY, self._grey)
        since = now - self._hopped
        pose.hop = math.sin(math.pi * (since - 0.25) / 0.4) if 0.25 < since < 0.65 else 0.0  # for joy, when he wakes up
        self.is_moving = abs(self._awake - up) > 0.01
        pose.breath = math.sin(now * (1.5 if up else 1.1))
        return pose


class Window:
    WIDTH, HEIGHT = 400, 660  # to begin with; it can have any size, up to the whole screen

    def __init__(self, settings: config.Settings, choices: Choices) -> None:
        self._settings, self.choices = settings, choices
        self._news: queue.SimpleQueue[dict[str, Any]] = queue.SimpleQueue()
        self.audio: Audio | None = None  # these two are filled in once everything has loaded
        self.post: Callable[[object], None] = lambda event: None

        self._root = root = tk.Tk()
        root.title("Kuluchi")
        root.configure(bg=BACKGROUND)
        self._scale = root.winfo_fpixels("1i") / 96
        root.minsize(self._px(360), self._px(580))
        self._place()
        self._canvas = canvas = tk.Canvas(root, bg=BACKGROUND, highlightthickness=0)
        canvas.pack(fill="both", expand=True)

        self._chicken, self._actor = Chicken(_rgb(BACKGROUND)), Actor()
        self._state, self._problem, self._resting = "starting", "", False
        self._vigil, self._progress, self._try_again = "", None, None
        self._sentence = self._caption = ""  # what Kuluchi is saying, and what is shown of it
        self._icon = ImageTk.PhotoImage(self._chicken.draw(Pose(YELLOW, stands=1, eyes=1), 0, 64))
        root.iconphoto(True, self._icon)

        self._side, self._width, self._words_at = 0, float(self.WIDTH), 0.0  # the picture's side is in pixels
        self._bird = canvas.create_image(0, 0, anchor="n", tags="bird")
        self._status = self._label(TEXT)
        self._you = self._label(DIM)
        self._kuluchi = self._label(TEXT)
        self._track, self._arrived = (canvas.create_rectangle(0, 0, 0, 0, fill=colour, outline="") for colour in (BUTTON, MAIN))
        self._mute = self._button("Mute", self._toggle_mute)
        self._button("Models", lambda _: self.open_models())
        self._button("Voice", self._choose_voice)
        self._button("More", self._more)
        self._corner = canvas.create_text(0, 0, text="⛶", fill=DIM, anchor="ne", tags="corner")
        self._on_top = tk.BooleanVar(root, value=False)
        self._full = tk.BooleanVar(root, value=False)
        self._picker = Picker(root, choices, self._px, self.open_models)
        self._page = ModelsPage(root, choices, self._px, self._menu, self._pop_up)

        for tag, pressed in (("bird", lambda _: self._tapped()), ("corner", lambda _: self._fill_screen())):
            canvas.tag_bind(tag, "<Button-1>", pressed)
            canvas.tag_bind(tag, "<Enter>", lambda _: canvas.configure(cursor="hand2"))
            canvas.tag_bind(tag, "<Leave>", lambda _: canvas.configure(cursor=""))
        root.bind("<space>", lambda _: None if self._page.is_open or isinstance(root.focus_get(), tk.Entry) else self._tapped())
        root.bind("<F11>", lambda _: self._fill_screen())
        root.bind("<Escape>", self._back)
        canvas.bind("<Configure>", lambda _: self._arrange())
        self._use_dark_title_bar()
        self._update({"models": True})
        if not settings.brain:
            self.open_models()

    def run(self) -> None:
        """Shows the window until it is closed."""
        self.choices.look()
        self._tick()
        self._root.mainloop()

    def show(self, **news: Any) -> None:
        """Changes what the window shows: state, you, problem, resting, models, vigil (until when he stays awake), progress
        (of the first download) and try_again (what a click does after a problem). Can be called from any thread."""
        self._news.put(news)

    def open_models(self, at: str = "") -> None:
        self._page.open(at)

    def _tapped(self) -> None:
        if self._picker.is_open:
            return  # the click only closes the list
        if self._problem and self._try_again:
            again, self._try_again = self._try_again, None
            again()
        else:
            self.post(Tapped())

    @property
    def _mood(self) -> str:
        return "problem" if self._problem else "resting" if self._resting else self._state

    # ---- size and full screen ----

    def _fill_screen(self, on: bool | None = None) -> None:
        self._full.set(not self._full.get() if on is None else on)
        self._root.attributes("-fullscreen", self._full.get())

    def _back(self, _: tk.Event) -> None:
        if self._page.is_open:
            self._page.close()
        elif self._picker.is_open:
            self._picker.close()
        elif self._full.get():
            self._fill_screen(False)

    def _arrange(self) -> None:
        """Puts everything in its place for the size that the window has now. In a big window, everything is bigger."""
        canvas, px = self._canvas, self._px
        width, height = canvas.winfo_width() / self._scale, canvas.winfo_height() / self._scale
        if width < 50 or height < 50:
            return
        self._width = width
        above = 12.0 + self._picker.HEIGHT  # the model in use, and the search
        wide = min(width - 58, 560)
        self._picker.place(px((width - wide) / 2 - (13 if width < 640 else 0)), px(12), px(wide), px(height - 62))
        bigger = min(2.0, max(1.0, min(width / 400, height / 660)))
        room = height - above - 60
        side = max(150.0, min(width * 0.78, room - 220 * bigger if height > 760 else room * 0.56, 460))
        self._side = px(side)
        self._picture = ImageTk.PhotoImage(Image.new("RGB", (self._side, self._side), BACKGROUND))
        canvas.itemconfigure(self._bird, image=self._picture)
        used = side + 190 * bigger
        top = above + max(6.0, (room - used) / 2 if height > 760 else 6.0)
        middle = px(width / 2)
        canvas.coords(self._bird, middle, px(top))
        canvas.coords(self._status, middle, px(top + side + 4))
        self._words_at = top + side + 4 + 38 * bigger
        for label, size in ((self._status, 13), (self._you, 10), (self._kuluchi, 11), (self._corner, 15)):
            grows = 1 if label == self._corner else bigger
            canvas.itemconfigure(label, font=("Segoe UI", round(size * grows)))
            if label != self._corner:
                canvas.itemconfigure(label, width=px(min(width - 36, 900)))
        canvas.coords(self._you, middle, px(self._words_at))
        self._bar_at = px(width / 2 - 120), px(self._words_at), px(width / 2 + 120), px(self._words_at + 8)
        self._show_progress()
        canvas.coords(self._corner, px(width - 12), px(12))
        left = width / 2 - (4 * 80 + 3 * 8) / 2
        for number, tag in enumerate(("Mute", "Models", "Voice", "More")):
            back, label = canvas.find_withtag(f"button {tag}")
            canvas.coords(back, px(left + number * 88), px(height - 50))
            canvas.coords(label, px(left + number * 88 + 40), px(height - 33))
        self._put_words()
        self._draw(time.perf_counter())

    # ---- every frame ----

    def _tick(self) -> None:
        started = time.perf_counter()
        while not self._news.empty():
            self._update(self._news.get())
        if self._root.state() != "iconic" and not self._page.is_open:
            self._draw(started)
        # Barely any work while he sleeps, and never more than half of the time.
        took = 1000 * (time.perf_counter() - started)
        lively = self._mood not in LYING_DOWN - {"starting"} or self._actor.is_moving
        self._root.after(int(max(took, (33 if lively else 110) - took, 5)), self._tick)

    def _update(self, news: dict[str, Any]) -> None:
        self._state = news.get("state", self._state)
        self._problem = news.get("problem", self._problem)
        self._resting = news.get("resting", self._resting)
        self._vigil = news.get("vigil", self._vigil)
        self._try_again = news.get("try_again", self._try_again)
        if "progress" in news:
            self._progress = news["progress"]
            self._show_progress()
        status = self._problem or STATES[self._mood]
        if self._mood == "listening" and self._vigil:
            status = f"I'm listening, {self._vigil}"
        self._canvas.itemconfigure(self._status, text=status)
        self._canvas.itemconfigure(self._mute, text="Unmute" if self._state == "muted" else "Mute")
        if "models" in news:
            self._picker.refresh()
            self._page.refresh()
        if "you" in news:
            said = _shorten(news["you"], 90)
            self._sentence = self._caption = ""
            self._write(self._you, f"“{said[:1].upper()}{said[1:]}”")
            self._put_words()

    def _show_progress(self) -> None:
        """How much of the speech files has arrived, the very first time."""
        left, top, right, bottom = getattr(self, "_bar_at", (0, 0, 0, 0))
        share = self._progress
        if share is None:
            right = left = 0
        self._canvas.coords(self._track, left, top, right, bottom)
        self._canvas.coords(self._arrived, left, top, left + (right - left) * (share or 0), bottom)

    def _draw(self, now: float) -> None:
        if not self._side:
            return
        level = 0.0
        if self.audio:
            if self._state == "speaking":
                level = min(1.0, self.audio.speaker_level * 7)
            elif self._state == "listening":
                level = min(1.0, self.audio.microphone_level * 9)
            if (words := self.audio.saying()) and words != self._sentence:
                self._say(words)
        self._picture.paste(self._chicken.draw(self._actor.play(self._mood, level, now), now, self._side))

    def _say(self, words: str) -> None:
        """Shows what Kuluchi is saying, underneath what you said."""
        self._sentence = words
        # Long sentences reach the voice in parts; show the parts together.
        half_way = self._caption and not self._caption.endswith((".", "!", "?", "…", "۔", "؟"))
        self._caption = f"{self._caption} {words}" if half_way else words
        self._put_words()

    def _put_words(self) -> None:
        if not self._side:
            return
        box = self._canvas.bbox(self._you) if self._canvas.itemcget(self._you, "text") else None
        below = box[3] + self._px(8) if box else self._px(self._words_at)
        self._canvas.coords(self._kuluchi, self._px(self._width / 2), below)
        self._write(self._kuluchi, _shorten(self._caption, 210))

    def _write(self, label: int, text: str) -> None:
        """Urdu runs from right to left. Windows gets that right only one line at a time, if each line says so."""
        if is_urdu(text):
            font, width = Font(font=self._canvas.itemcget(label, "font")), self._px(min(self._width - 40, 890))
            lines = [""]
            for word in text.split():
                if lines[-1] and font.measure(f"{lines[-1]} {word}") > width:
                    lines.append(word)
                else:
                    lines[-1] = f"{lines[-1]} {word}".strip()
            text = "\n".join(f"\u202b{line}\u202c" for line in lines)
        self._canvas.itemconfigure(label, text=text)

    # ---- buttons ----

    def _toggle_mute(self, _: tk.Event) -> None:
        self.post(Muted(self._state != "muted"))

    def _choose_voice(self, event: tk.Event) -> None:
        menu = self._menu()
        chosen = tk.StringVar(self._root, value=self._settings.voice)
        for name, description in config.VOICES.items():
            menu.add_radiobutton(
                label=description, value=name, variable=chosen, command=lambda name=name: self._use_voice(name)
            )
        self._pop_up(menu, event)

    def _use_voice(self, name: str) -> None:
        self._settings.voice = name
        config.save("voice", name)
        self.post(NewVoice(name))

    def _more(self, event: tk.Event) -> None:
        menu = self._menu()
        menu.add_checkbutton(label="Full screen (F11)", variable=self._full, command=lambda: self._fill_screen(self._full.get()))
        menu.add_checkbutton(
            label="Keep this window on top",
            variable=self._on_top,
            command=lambda: self._root.attributes("-topmost", self._on_top.get()),
        )
        menu.add_command(
            label="Change settings", command=lambda: subprocess.Popen(["notepad.exe", str(config.SETTINGS_FILE)])
        )
        menu.add_command(label="See notes and memory", command=lambda: os.startfile(config.DATA))
        menu.add_command(label="See the log", command=lambda: os.startfile(config.LOGS))
        menu.add_separator()
        menu.add_command(label="Quit Kuluchi", command=self._root.destroy)
        self._pop_up(menu, event)

    def _menu(self) -> tk.Menu:
        return tk.Menu(
            self._root, tearoff=False, font=("Segoe UI", 10), bg=BUTTON, fg=TEXT, selectcolor=TEXT,
            activebackground=BUTTON_HOVER, activeforeground=TEXT, borderwidth=0,
        )  # fmt: skip

    def _pop_up(self, menu: tk.Menu, event: tk.Event) -> None:
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    # ---- building blocks ----

    def _px(self, length: float) -> int:
        """Lengths are written for an ordinary screen; this makes them right for sharper ones."""
        return round(length * self._scale)

    def _label(self, colour: str) -> int:
        return self._canvas.create_text(0, 0, anchor="n", justify="center", fill=colour, font=("Segoe UI", 10))

    def _button(self, text: str, pressed: Callable[[tk.Event], None]) -> int:
        """A rounded button for the row along the bottom. Returns its text, so that it can be changed."""
        px = self._px
        looks = [pill(px(80), px(34), fill, edge, BACKGROUND, px(12), max(1, px(1))) for fill, edge in ((BUTTON, EDGE), (BUTTON_HOVER, EDGE_HOVER))]
        tag = f"button {text}"
        back = self._canvas.create_image(0, 0, image=looks[0], anchor="nw", tags=(tag,))
        label = self._canvas.create_text(0, 0, text=text, fill=TEXT, font=("Segoe UI Semibold", 10), tags=(tag,))
        self._canvas.tag_bind(tag, "<Button-1>", pressed)
        self._canvas.tag_bind(tag, "<Enter>", lambda _: self._canvas.itemconfigure(back, image=looks[1]))
        self._canvas.tag_bind(tag, "<Leave>", lambda _: self._canvas.itemconfigure(back, image=looks[0]))
        return label

    def _place(self) -> None:
        """Starts in the bottom right corner, just above the taskbar."""
        area = wintypes.RECT()
        ctypes.windll.user32.SystemParametersInfoW(0x30, 0, ctypes.byref(area), 0)  # the screen without the taskbar
        width, height = self._px(self.WIDTH), self._px(self.HEIGHT)
        margin, title_bar = self._px(16), self._px(32)
        left = area.right - width - margin
        self._root.geometry(f"{width}x{height}+{left}+{max(0, area.bottom - height - margin - title_bar)}")

    def _use_dark_title_bar(self) -> None:
        self._root.update_idletasks()
        handle = ctypes.windll.user32.GetParent(self._root.winfo_id())
        ctypes.windll.dwmapi.DwmSetWindowAttribute(wintypes.HWND(handle), 20, ctypes.byref(ctypes.c_int(1)), 4)


def _rgb(colour: str) -> tuple[int, int, int]:
    return tuple(int(colour[i : i + 2], 16) for i in (1, 3, 5))


def _shorten(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + "…"
