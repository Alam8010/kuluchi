"""A pretend screen, to test what Kuluchi does on it without touching the real one.

Windows and pages are made of things. Clicks and key presses are only written
down, and a test can say beforehand what the screen shows after each of them.
"""

from __future__ import annotations

import time

from PIL import Image

from kuluchi.approval import Brake
from kuluchi.looking import Look, Thing, Window, put_near
from kuluchi.screen import Picture

CHROME = Window(1, "Google Chrome", "Google Chrome", "chrome.exe", (0, 0, 1920, 1080))


def page(address: str, *parts: Thing | tuple[Thing, list], title: str = "A page", loading: bool = False) -> Look:
    """A web page. A part is a thing, or a thing with a list of others that are inside it."""
    seen = Look(CHROME, [], title, address, loading)
    _place(seen, parts, frozenset({"page"}))
    put_near(seen.things)
    return seen


def program(process: str, title: str, *parts: Thing | tuple[Thing, list], handle: int = 2) -> Look:
    seen = Look(Window(handle, title, title, process, (200, 100, 1200, 900)), [])
    _place(seen, parts, frozenset())
    put_near(seen.things)
    return seen


def _place(seen: Look, parts: tuple | list, where: frozenset[str]) -> None:
    for part in parts:
        thing, inside = part if isinstance(part, tuple) else (part, [])
        thing.where = thing.where | where
        thing.start = len(seen.things)
        top = 100 + 40 * thing.start
        thing.box = (100, top, 500, top + 30)
        seen.things.append(thing)
        _place(seen, inside, thing.where)
        thing.end = len(seen.things)


def button(name: str, **more) -> Thing:
    return Thing("button", name, role="button", **more)


def link(name: str, address: str = "https://example.com/somewhere", **more) -> Thing:
    return Thing("link", name, value=address, role="link", **more)


def text(words: str) -> Thing:
    return Thing("text", words)


def heading(words: str) -> Thing:
    return Thing("heading", words)


def box(name: str, value: str = "", **more) -> Thing:
    return Thing("text box", name, value=value, role="textbox", **more)


def search_box(name: str = "Search", value: str = "", **more) -> Thing:
    return Thing("text box", name, value=value, role="searchbox", **more)


def dialog(name: str, *inside: Thing) -> tuple[Thing, list[Thing]]:
    return Thing("group", name, role="dialog", where=frozenset({"dialog"})), list(inside)


class Desk:
    """Stands in for kuluchi.screen.Screen."""

    def __init__(self, brake: Brake, now: Look | None = None) -> None:
        self._brake = brake
        self.now = now or program("notepad.exe", "Notepad", text("Nothing here"))
        self.done: list[str] = []
        self.then: dict[str, Look] = {}  # what the screen shows after something was done
        self.elsewhere: dict[str, Look] = {}  # the taskbar and the desktop
        self.in_use = True

    def _do(self, what: str) -> None:
        self._brake.check()
        self.done.append(what)
        self.now = self.then.get(what, self.now)

    def look(self, where: str = "front window") -> Look:
        return self.now if where == "front window" else self.elsewhere[where]

    def settled(self, where: str = "front window", leaving: str = "") -> Look:
        self._brake.check()
        return self.look(where)

    def opening(self, page: bool = False, by_click: bool = False) -> None:
        pass

    def picture(self) -> Picture:
        return Picture(Image.new("RGB", (1456, 819)), (0, 0, 1920, 1080), self.now.window, time.monotonic())

    def is_in_use(self, window: Window) -> bool:
        return self.in_use

    def click(self, thing: Thing, window: Window, how: str = "click") -> None:
        self._do(f"{how} {thing.name}")

    def click_at(self, x: int, y: int, window: Window, how: str = "click") -> None:
        self._do(f"{how} at {x}, {y}")

    def scroll(self, direction: str, pages: float) -> bool:
        before = self.now
        self._do(f"scroll {direction}")
        return self.now is not before

    def press(self, key: str, window: Window, times: int = 1) -> None:
        self._do(f"press {key}" + (f" {times} times" if times > 1 else ""))

    def type(self, text: str, window: Window) -> None:
        self._do(f"type {text}")

    def go_to(self, box: Thing, window: Window) -> None:
        self._do(f"go to {box.name}")
