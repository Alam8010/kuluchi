"""Kuluchi's eyes and hands: what is on the screen, and the mouse and keyboard.

He looks with UI Automation, which Windows has for screen readers: it knows the
name, kind and place of every button, link and box, and what a web page says.
Only for what it doesn't know there is a picture, in which Claude points to the
place.

All places are in real pixels, counted from the top left corner of the main
screen. Display scaling doesn't change them, and on a screen to the left of the
main one they are negative.
"""

from __future__ import annotations

import contextlib
import ctypes
import functools
import math
import os
import re
import time
from collections.abc import Iterator
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple

import psutil
import pywintypes
import win32api
import win32con
import win32gui
import win32process
import win32security
from PIL import Image, ImageGrab

from .approval import Brake, Sorry
from .looking import CONTROLS, NO_CHANGE, Box, Look, Thing, Window, changes, much_the_same, put_near

_user32 = ctypes.WinDLL("user32")
_user32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
_user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p

_ALT, _SHIFT, _CTRL = 0x12, 0x10, 0x11
KEYS = {
    "enter": (0x0D,), "tab": (0x09,), "shift tab": (_SHIFT, 0x09), "escape": (0x1B,), "space": (0x20,), "backspace": (0x08,), "delete": (0x2E,),
    "up": (0x26,), "down": (0x28,), "left": (0x25,), "right": (0x27,), "page up": (0x21,), "page down": (0x22,), "home": (0x24,), "end": (0x23,),
    "back": (_ALT, 0x25), "forward": (_ALT, 0x27), "refresh": (0x74,), "select all": (_CTRL, 0x41), "end of text": (_CTRL, 0x23),
}  # fmt: skip


@contextlib.contextmanager
def real_pixels() -> Iterator[None]:
    """With display scaling, Windows gives most programs smaller numbers than there are pixels. Not in here."""
    before = _user32.SetThreadDpiAwarenessContext(-4)
    try:
        yield
    finally:
        if before:
            _user32.SetThreadDpiAwarenessContext(before)


# ---- screens and pictures ----


def screens() -> list[Box]:
    """Every connected screen, the main one with its corner at 0, 0."""
    return [tuple(box) for *_, box in win32api.EnumDisplayMonitors()]


def mouse_units(x: int, y: int, all_screens: list[Box]) -> tuple[int, int]:
    """Windows wants to hear where the mouse goes in steps from 0 to 65535, across all screens together."""
    left, top = min(s[0] for s in all_screens), min(s[1] for s in all_screens)
    width, height = max(s[2] for s in all_screens) - left, max(s[3] for s in all_screens) - top
    return math.ceil((x - left) * 65536 / width), math.ceil((y - top) * 65536 / height)


def claude_size(width: int, height: int) -> tuple[int, int]:
    """The largest size that Claude doesn't shrink any further. That would shift every place he points to.

    He looks at squares of 28 pixels: up to 1568 of them, and up to 56 in a row.
    """
    scale = min(1.0, 1568 / max(width, height))
    while math.ceil(width * scale / 28) * math.ceil(height * scale / 28) > 1568:
        scale *= 0.998
    return max(1, int(width * scale)), max(1, int(height * scale))


@dataclass(frozen=True)
class Picture:
    """A picture of one screen, in the size in which Claude sees it."""

    image: Image.Image
    area: Box  # where that screen is
    window: Window | None  # the one in front
    taken: float

    @classmethod
    def of(cls, image: Image.Image, area: Box, window: Window | None) -> Picture:
        small = image.convert("RGB").resize(claude_size(*image.size), Image.Resampling.LANCZOS)
        return cls(small, area, window, time.monotonic())

    def place(self, x: float, y: float) -> tuple[int, int]:
        """Where a point in the picture is on the screen."""
        left, top, right, bottom = self.area
        width, height = self.image.size
        if not (0 <= x < width and 0 <= y < height):
            raise Sorry(f"That is outside the picture, which is {width} pixels wide and {height} high.")
        return left + int((x + 0.5) * (right - left) / width), top + int((y + 0.5) * (bottom - top) / height)


# ---- windows ----


def windows() -> list[Window]:
    """The windows you would see in Alt+Tab, the one in use first, without Kuluchi's own."""
    return [_describe(handle) for handle in _alt_tab()]


def _alt_tab() -> list[int]:
    found = []

    def visit(handle: int, _: object) -> None:
        title = win32gui.GetWindowText(handle)
        extended = win32gui.GetWindowLong(handle, win32con.GWL_EXSTYLE)
        if not title or not win32gui.IsWindowVisible(handle) or extended & win32con.WS_EX_TOOLWINDOW:
            return
        if not _cloaked(handle) and _process_of(handle) != os.getpid() and title != "Program Manager":
            found.append(handle)

    win32gui.EnumWindows(visit, None)
    in_use = win32gui.GetForegroundWindow()
    return sorted(found, key=lambda handle: (handle != in_use, _always_on_top(handle)))


def _cloaked(handle: int) -> bool:
    """Sleeping Store apps and windows on other desktops count as visible, but aren't."""
    hidden = wintypes.DWORD()
    ctypes.windll.dwmapi.DwmGetWindowAttribute(wintypes.HWND(handle), 14, ctypes.byref(hidden), 4)
    return bool(hidden.value)


def _always_on_top(handle: int) -> bool:
    return bool(win32gui.GetWindowLong(handle, win32con.GWL_EXSTYLE) & win32con.WS_EX_TOPMOST)


def _process_of(handle: int) -> int:
    return win32process.GetWindowThreadProcessId(handle)[1]


def _describe(handle: int) -> Window:
    title = win32gui.GetWindowText(handle)
    try:
        process = psutil.Process(_process_of(handle))
        name, path = process.name().lower(), process.exe()
    except (psutil.Error, ValueError):
        name, path = "", ""
    try:
        box = win32gui.GetWindowRect(handle)
    except pywintypes.error:  # it has just closed
        box = (0, 0, 0, 0)
    return Window(handle, title, _app_name(path) or title.split(" - ")[-1], name, box)


@functools.cache
def _app_name(path: str) -> str:
    if not path or path.lower().endswith("applicationframehost.exe"):  # Store apps
        return ""
    try:
        language, codepage = win32api.GetFileVersionInfo(path, r"\VarFileInfo\Translation")[0]
        described = win32api.GetFileVersionInfo(path, rf"\StringFileInfo\{language:04x}{codepage:04x}\FileDescription")
        if described and described.strip():
            return described.strip()
    except (win32api.error, IndexError, TypeError):
        pass
    return Path(path).stem


@functools.cache
def _browser() -> str:
    """The program that opens web pages here, such as msedge.exe."""
    path, size = ctypes.create_unicode_buffer(500), wintypes.DWORD(500)
    ctypes.windll.shlwapi.AssocQueryStringW(0, 2, "https", None, path, ctypes.byref(size))
    return Path(path.value).name.lower()


# Start, search, quick settings and notifications. Alt+Tab leaves them out, but while one of them is open, it is what is in front.
_PANELS = {"startmenuexperiencehost.exe", "searchhost.exe", "searchapp.exe", "shellexperiencehost.exe", "shellhost.exe"}


def _panels() -> list[int]:
    """Those of them that are open, the largest first. Start, for one, has its search box in a window of its own."""
    front = win32gui.GetForegroundWindow()
    if not front or _describe(front).process not in _PANELS:
        return []
    found, last = [front], 0
    with contextlib.suppress(pywintypes.error):  # one of them has just closed
        for _ in range(200):  # the usual way to list windows leaves them out as well
            last = win32gui.FindWindowEx(0, last, "Windows.UI.Core.CoreWindow", None)
            if not last:
                break
            if last != front and win32gui.IsWindowVisible(last) and not _cloaked(last) and _describe(last).process in _PANELS:
                found.append(last)
    return sorted(found, key=lambda handle: _size(_describe(handle).box), reverse=True)


def _size(box: Box) -> int:
    return (box[2] - box[0]) * (box[3] - box[1])


def _close_panels() -> None:
    """As long as Start is open, Windows lets nothing else come to the front."""
    for _ in range(3):  # the first Escape may only empty its search box
        if not _panels():
            return
        _tap(win32con.VK_ESCAPE)
        for _ in range(16):  # it takes a moment to close, and one Escape too many would go to the window behind it
            time.sleep(0.05)
            if not _panels():
                return


def _tap(key: int) -> None:
    win32api.keybd_event(key, 0, 0, 0)
    win32api.keybd_event(key, 0, win32con.KEYEVENTF_KEYUP, 0)


def bring_to_front(handle: int) -> None:
    _close_panels()
    if win32gui.IsIconic(handle):
        win32gui.ShowWindow(handle, win32con.SW_RESTORE)
    _tap(win32con.VK_MENU)  # Windows only lets the active program change the front window; a tap on Alt counts as activity
    try:
        win32gui.SetForegroundWindow(handle)
    except pywintypes.error:
        # After Start was open, the taskbar may hold on to the keyboard. Then Windows only gives in to somebody who shares it.
        front = win32gui.GetForegroundWindow()
        if _user32.IsHungAppWindow(front) or _user32.IsHungAppWindow(handle):
            raise  # a program that doesn't answer would hold him up as well
        with _sharing_the_keyboard(front, handle):
            win32gui.BringWindowToTop(handle)
            win32gui.SetForegroundWindow(handle)


@contextlib.contextmanager
def _sharing_the_keyboard(*handles: int) -> Iterator[None]:
    """For a moment, Kuluchi counts as a part of the programs that these windows belong to."""
    mine, shared = win32api.GetCurrentThreadId(), []
    try:
        for thread in {win32process.GetWindowThreadProcessId(handle)[0] for handle in handles if handle}:
            win32process.AttachThreadInput(mine, thread, True)
            shared.append(thread)
        yield
    finally:
        for thread in shared:
            win32process.AttachThreadInput(mine, thread, False)


def _runs_as_administrator(handle: int) -> bool:
    try:
        process = win32api.OpenProcess(win32con.PROCESS_QUERY_LIMITED_INFORMATION, False, _process_of(handle))
        token = win32security.OpenProcessToken(process, win32con.TOKEN_QUERY)
        return bool(win32security.GetTokenInformation(token, win32security.TokenElevation))
    except pywintypes.error:  # not even that may be asked
        return True


def _belongs_to(handle: int, window: Window) -> bool:
    """Is it the window itself, something in it, or a menu or list that it has opened?"""
    root = win32gui.GetAncestor(handle, win32con.GA_ROOT) if handle else 0
    if not root or root == window.handle:
        return bool(root)
    if window.process in _PANELS:
        return _describe(root).process in _PANELS
    kind = win32gui.GetClassName(root)
    if kind in {"#32768", "ComboLBox"} or "Popup" in kind or window.title == "desktop" and kind == "WorkerW":
        return _process_of(root) == _process_of(window.handle)
    owner = win32gui.GetWindow(root, win32con.GW_OWNER)
    return bool(owner) and _belongs_to(owner, window)


def _menus_of(window: Window) -> list[int]:
    """Open menus, lists and small windows that belong to it, and lie over it."""
    if win32gui.GetClassName(window.handle).startswith("Chrome_WidgetWin"):
        return []  # browsers count them in
    if window.process in _PANELS:
        return [handle for handle in _panels() if handle != window.handle]
    found = []

    def visit(handle: int, _: object) -> None:
        if handle != window.handle and win32gui.IsWindowVisible(handle) and _belongs_to(handle, window) and not _cloaked(handle):
            found.append(handle)

    win32gui.EnumWindows(visit, None)
    return found


def _shows_web_pages(handle: int) -> bool:
    """Browsers, and the many apps that are web pages in disguise."""
    found = []

    def visit(child: int, _: object) -> bool:
        if win32gui.GetClassName(child) == "Chrome_RenderWidgetHostHWND" and win32gui.IsWindowVisible(child):
            found.append(child)
        return not found

    with contextlib.suppress(pywintypes.error):  # which is also how it says that `visit` has seen enough
        win32gui.EnumChildWindows(handle, visit, None)
    return bool(found)


# ---- the eyes and hands ----


class _Coming(NamedTuple):
    """Something is being opened. This is how things were before."""

    front: int
    titles: dict[int, str]
    page: bool  # a web page, which may appear in a browser window that is already there
    until: float


class Screen:
    """Looks at the front window and works in it. Every click and every key goes through the brake."""

    CALM = 0.6  # seconds without a change after which a page counts as finished
    ENOUGH = 1.5  # the same if the browser is still loading something, which may be nothing but adverts
    RESTLESS = 3.0  # some never come to rest; then this long after they have loaded
    PATIENCE = 12.0  # and this long for one that doesn't come at all

    def __init__(self, brake: Brake) -> None:
        self._brake = brake
        self._coming: _Coming | None = None
        self._took = 0.0  # how long the last look lasted; on a long page that can be seconds
        self._pageless: set[int] = set()  # windows that keep their web page to themselves
        self._behind: list[int] = []  # Kuluchi's own windows that have to come back to the top

    # ---- looking ----

    def look(self, where: str = "front window") -> Look:
        """Everything in the front window as it is right now, also what has to be scrolled to.

        If something was just opened, it waits for that first.
        """
        if self._coming:
            return self.settled(where)
        began, window = time.monotonic(), self._window(where)
        if _runs_as_administrator(window.handle) and not ctypes.windll.shell32.IsUserAnAdmin():
            raise Sorry(f"{window.app} runs as administrator, and Windows keeps me out of that. They have to do it themselves.")
        for _ in range(5):
            eyes, look = _Eyes(), Look(window, [])
            for handle in (window.handle, *_menus_of(window)):
                known, count = {(t.kind, t.name, t.box) for t in look.things}, len(look.things)
                eyes.take_in(handle, look)
                if known and not any(t.name and t.kind != "group" and (t.kind, t.name, t.box) not in known for t in look.things[count:]):
                    del look.things[count:]  # some windows count their menus in themselves
            if look.things:
                break
            self._brake.check()  # it may be busy for a moment
            time.sleep(0.3)
        else:
            raise Sorry(f"{window.app} doesn't answer, so I can't see what is in it.")
        put_near(look.things)
        if window.handle not in self._pageless and _shows_web_pages(window.handle) and not any("page" in t.where for t in look.things):
            look.loading = True  # browsers need a moment before they tell what is on the page
        self._took = time.monotonic() - began
        return look

    def settled(self, where: str = "front window", leaving: str = "") -> Look:
        """Waits until the page has loaded and nothing important changes any more, then says what is there.

        If a click may lead away from a page, `leaving` is its address. As long as the browser still shows that one and
        is loading, the next page hasn't come yet.
        """
        late_enough = bool(self._coming)  # the first look may come before a step shows any effect, but here it waits for that
        if self._coming:
            self._wait_for_what_is_coming()
        started = changed = busy = time.monotonic()
        if not late_enough and self._took > self.CALM:  # where one look takes that long, it should be enough
            time.sleep(self.CALM)
            late_enough = True
        look = self.look(where)
        while True:
            now = time.monotonic()
            if look.loading:
                busy = now
                here = look.address != leaving and sum("page" in t.where for t in look.things) > 20
                finished = here and now - changed > self.ENOUGH
            else:
                finished = now - changed > self.CALM or now - busy > self.RESTLESS
            if finished and late_enough or now - started > self.PATIENCE:
                return look
            self._brake.check()
            time.sleep(0.15)
            before, began, look = look, time.monotonic(), self.look(where)
            late_enough = True
            if not much_the_same(before, look):
                changed = began
            if look.loading and not look.address and began - started > 4:
                self._pageless.add(look.window.handle)

    def opening(self, page: bool = False, by_click: bool = False) -> None:
        """Comes right before something is opened. The next look then waits until it is there."""
        if not by_click:
            _close_panels()
        self._coming = _Coming(win32gui.GetForegroundWindow(), self._titles(), page, time.monotonic() + (8 if page else 5))

    @staticmethod
    def _titles() -> dict[int, str]:
        return {handle: win32gui.GetWindowText(handle) for handle in _alt_tab()}

    def _wait_for_what_is_coming(self) -> None:
        coming, self._coming = self._coming, None
        began, seen = time.monotonic(), 0.0
        in_panel = bool(coming.front) and _describe(coming.front).process in _PANELS
        while time.monotonic() < coming.until:
            self._brake.check()
            time.sleep(0.05)
            if not coming.page and (not in_panel or time.monotonic() - began > 1) and _panels():
                return  # Start has opened, or something in there has only led to something else in there
            front, titles = win32gui.GetForegroundWindow(), self._titles()
            new = [handle for handle, title in titles.items() if coming.titles.get(handle) != title or handle == front != coming.front]
            if coming.page:
                new = [handle for handle in new if _describe(handle).process == _browser()]
                if not new and time.monotonic() - began > 4:  # the new page may be called the same as the one before
                    new = [handle for handle in titles if _describe(handle).process == _browser()][:1]
            if front in new:
                return
            new = [handle for handle in new if coming.page or handle not in coming.titles]
            seen = seen or bool(new) and time.monotonic()
            if new and time.monotonic() - seen > 0.4:  # it stays behind the others
                with contextlib.suppress(pywintypes.error):
                    bring_to_front(new[0])
                return

    def _window(self, where: str) -> Window:
        if where != "front window":
            handle = win32gui.FindWindow("Shell_TrayWnd" if where == "taskbar" else "Progman", None)
            return Window(handle, where, f"the {where}", "explorer.exe", win32gui.GetWindowRect(handle))
        front = next(iter(_panels()), None) or next((handle for handle in _alt_tab() if not win32gui.IsIconic(handle)), None)
        if not front:
            raise Sorry("There is no window in front.")
        return _describe(front)

    def picture(self) -> Picture:
        """The screen that the front window is on."""
        window, area = None, next(screen for screen in screens() if screen[:2] == (0, 0))
        with contextlib.suppress(Sorry):
            window = self.look().window if self._coming else self._window("front window")
            area = tuple(win32api.GetMonitorInfo(win32api.MonitorFromWindow(window.handle, win32con.MONITOR_DEFAULTTONEAREST))["Monitor"])
        return Picture.of(ImageGrab.grab(area, all_screens=True), area, window)

    def is_in_use(self, window: Window) -> bool:
        """Does the keyboard go there?"""
        return _belongs_to(win32gui.GetForegroundWindow(), window)

    # ---- the mouse ----

    def click(self, thing: Thing, window: Window, how: str = "click") -> None:
        """Clicks on something, after scrolling it into view and making sure that nothing lies over it."""
        self._brake.check()
        if "drop-down list" in thing.where and how == "click" and _Eyes().choose(thing):
            return
        self.click_at(*self._place_on(thing, window), window, how)

    def click_at(self, x: int, y: int, window: Window, how: str = "click") -> None:
        try:
            there = self._move_mouse(x, y)
            time.sleep(0.05)  # what is under the mouse may light up or fold out first
            if not self._is_clear(x, y, window):
                raise Sorry("Another window lies over that place.")
            right = (how == "right click") != bool(win32api.GetSystemMetrics(win32con.SM_SWAPBUTTON))
            down, up = (0x0008, 0x0010) if right else (0x0002, 0x0004)
            for _ in range(2 if how == "double click" else 1):
                self._brake.check()
                _send(there, _mouse(down), _mouse(up))  # in one go, so that nobody can move the mouse in between
                time.sleep(0.06)
        finally:
            while self._behind:
                _put_behind(self._behind.pop(), win32con.HWND_TOPMOST)

    def scroll(self, direction: str, pages: float) -> bool:
        """Scrolls the front window, and says whether it has moved."""
        if self._coming:
            self._wait_for_what_is_coming()
        self._brake.check()
        window, eyes = self._window("front window"), _Eyes()
        moved = eyes.scroll_the_page(window, direction, pages) if _shows_web_pages(window.handle) else None
        if moved is None:
            look = self.look()
            self._brake.check()
            moved = eyes.scroll_the_largest_part(look, direction, pages)
        return self._turn_the_wheel(look, direction, pages) if moved is None else moved

    def _turn_the_wheel(self, look: Look, direction: str, pages: float) -> bool:
        x, y = _middle(look.window.box)
        self._move_mouse(x, y)
        if not self._is_clear(x, y, look.window):
            raise Sorry("Another window lies over it.")
        wheel = 0x1000 if direction in {"left", "right"} else 0x0800
        step = 120 if direction in {"up", "to the top", "right"} else -120
        for _ in range(60 if direction.startswith("to") else max(1, round(pages * 7))):
            self._brake.check()
            _send(_mouse(wheel, step))
            time.sleep(0.02)
        return changes(look, self.settled()) != NO_CHANGE

    def _move_mouse(self, x: int, y: int) -> _Input:
        there = _mouse(0x0001 | 0x4000 | 0x8000, 0, *mouse_units(x, y, screens()))  # move, on all screens, to exactly this place
        for _ in range(3):
            self._brake.check()
            _send(there)
            time.sleep(0.02)
            now = win32gui.GetCursorPos()
            if max(abs(now[0] - x), abs(now[1] - y)) <= 2:
                return there
        raise Sorry("The mouse doesn't go there. They may be using it themselves, so nothing was clicked.")

    def _place_on(self, thing: Thing, window: Window) -> tuple[int, int]:
        """Where to click on it."""
        eyes, over = _Eyes(), ""
        for attempt in range(3):
            self._brake.check()
            if attempt or not thing.shown:
                eyes.bring_into_view(thing, further=attempt > 0)
            nearly = None
            for x, y in _places_on(thing.box):
                if not self._is_clear(x, y, window):
                    over = over or "another window"
                    continue
                hit = eyes.what_is_at(x, y, thing)
                if hit == "it":
                    return x, y
                if hit == "around it":
                    nearly = nearly or (x, y)
                else:
                    over = hit or over
            # Lines of text aren't told apart from what they are part of, and some apps don't tell anything apart. In a page
            # that is different: if a button isn't at its own place, the page has hidden it.
            if nearly and (thing.kind not in CONTROLS or "page" not in thing.where):
                return nearly
        raise Sorry(f"The {thing.label} can't be reached{f', because {over} lies over it' if over else ''}.")

    def _is_clear(self, x: int, y: int, window: Window) -> bool:
        """Would a click there really go to this window? If only Kuluchi's own is in the way, it steps behind."""
        over = win32gui.WindowFromPoint((x, y))
        if over and _process_of(over) == os.getpid() and not _belongs_to(over, window):
            own = win32gui.GetAncestor(over, win32con.GA_ROOT)
            if _always_on_top(own):
                self._behind.append(own)
            _put_behind(own, window.handle)
            over = win32gui.WindowFromPoint((x, y))
        return _belongs_to(over, window)

    # ---- the keyboard ----

    def press(self, key: str, window: Window, times: int = 1) -> None:
        self._get_ready_to_type(window)
        for _ in range(times):
            self._brake.check()
            _send(*(_key(code) for code in KEYS[key]), *(_key(code, up=True) for code in reversed(KEYS[key])))
            time.sleep(0.04)

    def type(self, text: str, window: Window) -> None:
        """Types without ever pressing Enter: a new line becomes a space."""
        self._get_ready_to_type(window)
        raw = re.sub(r"\s+", " ", text).encode("utf-16-le")
        for i in range(0, len(raw), 2):
            self._brake.check()
            if not self.is_in_use(window):
                raise Sorry("Another window came to the front while I was typing, so it isn't all there.")
            letter = int.from_bytes(raw[i : i + 2], "little")
            _send(_letter(letter), _letter(letter, up=True))
            time.sleep(0.002)

    def go_to(self, box: Thing, window: Window) -> None:
        """Puts the cursor into a box."""
        self._get_ready_to_type(window)
        eyes = _Eyes()
        if not eyes.put_cursor_into(box):
            self.click(box, window)
            time.sleep(0.15)
            if not eyes.has_cursor(box):
                raise Sorry(f"The cursor doesn't go into the {box.label}. Look again: another box may have opened.")

    def _get_ready_to_type(self, window: Window) -> None:
        self._brake.check()
        if not self.is_in_use(window):
            with contextlib.suppress(pywintypes.error):
                bring_to_front(window.handle)
            time.sleep(0.2)
            if not self.is_in_use(window):
                raise Sorry(f"{window.app} doesn't come to the front. Ask them to click on it.")


def _put_behind(handle: int, other: int) -> None:
    keep = win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE
    win32gui.SetWindowPos(handle, other, 0, 0, 0, 0, keep)


def _middle(box: Box) -> tuple[int, int]:
    return (box[0] + box[2]) // 2, (box[1] + box[3]) // 2


def _places_on(box: Box) -> Iterator[tuple[int, int]]:
    """Its middle, and if that doesn't work, places nearer its ends. (A link can be spread over two lines.)"""
    left, top, right, bottom = box
    for across, down in ((0.5, 0.5), (0.2, 0.5), (0.8, 0.5), (0.9, 0.2), (0.1, 0.8), (0.5, 0.2), (0.5, 0.8)):
        yield int(left + (right - left) * across), int(top + (bottom - top) * down)


# ---- UI Automation ----

_KINDS = {
    50000: "button", 50031: "button", 50005: "link", 50004: "text box", 50003: "drop-down list", 50002: "checkbox",
    50013: "option", 50011: "menu item", 50019: "tab", 50007: "list item", 50029: "list item", 50024: "tree item",
    50015: "slider", 50016: "number box", 50020: "text", 50006: "picture",
}  # fmt: skip
_DOCUMENT, _MENU, _TITLE_BAR = 50030, 50009, 50037
_LANDMARKS = {80002: "main", 80003: "navigation", 80004: "search"}
_WANTED = (
    "Name", "ControlType", "BoundingRectangle", "IsOffscreen", "IsEnabled", "HasKeyboardFocus", "IsPassword", "HelpText", "AutomationId", "ClassName",
    "AriaRole", "AriaProperties", "LandmarkType", "HeadingLevel", "FullDescription", "IsDialog", "ValueValue", "ValueIsReadOnly",
    "IsTextPatternAvailable", "IsTogglePatternAvailable", "ToggleToggleState", "SelectionItemIsSelected", "ExpandCollapseExpandCollapseState",
    "IsScrollPatternAvailable", "NativeWindowHandle",
)  # fmt: skip


@functools.cache
def _interface() -> Any:
    """What UI Automation can do, for Python. comtypes writes that by itself, the first time."""
    import comtypes.client

    comtypes.client.GetModule("UIAutomationCore.dll")
    from comtypes.gen import UIAutomationClient

    return UIAutomationClient


class _Eyes:
    """One use of UI Automation. Its objects belong to the thread that made them, so nothing of it is kept for later."""

    def __init__(self) -> None:
        import comtypes
        import comtypes.client

        self._u = u = _interface()
        self._gone = comtypes.COMError  # things on a page can disappear while he is looking at them
        self._uia = comtypes.client.CreateObject(u.CUIAutomation8, interface=u.IUIAutomation2)
        self._uia.TransactionTimeout = 8000  # an app that hangs shouldn't hold him up for long
        self._uia.AutoSetFocus = False  # scrolling something shouldn't put the cursor there
        self._ids = {name: getattr(u, f"UIA_{name}PropertyId") for name in _WANTED}
        self._cache = self._uia.CreateCacheRequest()
        for number in self._ids.values():
            self._cache.AddProperty(number)
        self._cache.TreeScope = u.TreeScope_Subtree
        self._cache.TreeFilter = self._uia.ControlViewCondition

    # ---- looking ----

    def take_in(self, handle: int, look: Look) -> None:
        """Adds everything in a window to `look`."""
        with contextlib.suppress(self._gone):
            self._visit(self._uia.ElementFromHandleBuildCache(handle, self._cache), look, frozenset(), 0)

    def _visit(self, element: Any, look: Look, where: frozenset[str], depth: int) -> None:
        try:
            thing = self._describe(element, look, where)
            found = None if thing.kind == "text" and "page" in where else element.GetCachedChildren()
            children = [found.GetElement(i) for i in range(found.Length)] if found else []
        except self._gone:
            return
        thing.start = len(look.things)
        look.things.append(thing)
        for child in children if depth < 300 else ():
            self._visit(child, look, thing.where, depth + 1)
        thing.end = len(look.things)

    def _describe(self, element: Any, look: Look, where: frozenset[str]) -> Thing:
        def its(name: str) -> Any:
            return element.GetCachedPropertyValue(self._ids[name])

        # On a big page there are thousands of things, most of them text, so this doesn't ask for more than it needs.
        number, box = element.CachedControlType, element.CachedBoundingRectangle
        thing = Thing(_KINDS.get(number, "group"), _clean(element.CachedName), (box.left, box.top, box.right, box.bottom), where, element=element)
        thing.role, thing.shown = element.CachedAriaRole or "", not element.CachedIsOffscreen
        if thing.kind == "text":
            if thing.role == "heading" or "page" not in where and its("HeadingLevel") > 80050:
                thing.kind = "heading"
            return thing

        thing.focused = bool(element.CachedHasKeyboardFocus)
        name_in_code = element.CachedAutomationId or ""
        part = _LANDMARKS.get(its("LandmarkType"), "")
        if number == _DOCUMENT:
            address = _clean(its("ValueValue"))
            if name_in_code == "RootWebArea" or address.startswith("http"):
                part = "page"
                if not look.address:
                    look.address, look.title = address, thing.name
            elif "page" not in where:
                thing.kind, thing.many_lines = "text box", True  # a text editor
        elif number == _MENU:
            part = "menu"
        elif number == _TITLE_BAR:
            part = "title bar"
        elif thing.kind == "drop-down list":
            part = thing.kind
        elif its("IsDialog") or thing.role in {"dialog", "alertdialog"}:
            part = thing.role = "dialog"
        if part:
            thing.where = where | {part}
        if thing.kind not in CONTROLS:
            return thing

        in_code, about = element.CachedClassName or "", _clean(its("FullDescription"))
        if "CaptionButton" in in_code:
            thing.where = where | {"title bar"}
        elif "ReloadButton" in in_code:  # while a page is loading, this is a stop button
            look.loading = look.loading or about.startswith("Stop")
        said, unfolded = element.CachedAriaProperties or "", its("ExpandCollapseExpandCollapseState")
        thing.id = f"{name_in_code} {in_code}".strip()
        thing.enabled, thing.secret = bool(element.CachedIsEnabled), bool(element.CachedIsPassword)
        thing.hint = _clean(element.CachedHelpText) or ("" if thing.name else about)
        thing.opens = "haspopup" in said and "haspopup=false" not in said or unfolded in {0, 1}
        if not thing.secret:
            thing.value = self._text_in(element) if number == _DOCUMENT else _clean(value := its("ValueValue")) + ("\n" if value and value[-1] in "\r\n" else "")
        if thing.kind == "drop-down list" and (thing.role == "searchbox" or its("IsTextPatternAvailable") and not its("ValueIsReadOnly")):
            thing.kind, thing.where = "text box", where  # with suggestions
        if thing.kind == "text box" and not thing.many_lines:
            old_style = 0 if "page" in where else its("NativeWindowHandle") or 0
            tall = "page" not in where and _is_tall(thing.box, look.window.handle)
            thing.many_lines = "multiline=true" in said or bool(re.search(r"[\r\n]", thing.value)) or _has_many_lines(old_style, tall)
        if thing.kind == "text box" and its("ValueIsReadOnly") and "page" in where:
            thing.kind = "text"
        if its("IsTogglePatternAvailable") and thing.kind != "text box":
            on = its("ToggleToggleState") == 1
            thing.state = ("ticked" if on else "not ticked") if thing.kind == "checkbox" else "on" if on else ""
        elif its("SelectionItemIsSelected"):
            thing.state = "selected"
        elif unfolded == 1:
            thing.state = "open"
        return thing

    def _text_in(self, editor: Any) -> str:
        """What is written in a text editor, such as Notepad or Word."""
        pattern = editor.GetCurrentPattern(self._u.UIA_TextPatternId)
        return pattern.QueryInterface(self._u.IUIAutomationTextPattern).DocumentRange.GetText(20_000) if pattern else ""

    # ---- acting on something that was found ----

    def what_is_at(self, x: int, y: int, thing: Thing) -> str:
        """Would a click there hit this thing? "it", "around it" for what it is part of, or what else would be hit."""
        try:
            hit = self._uia.ElementFromPoint(wintypes.POINT(x, y))
            if hit and self._is_or_is_in(hit, thing.element, 12):
                return "it"
            if hit and (self._is_or_is_in(thing.element, hit, 60) or self._surrounds(hit, thing)):
                return "around it"
            return f'{_KINDS.get(hit.CurrentControlType, "something")} "{_clean(hit.CurrentName)[:60]}"' if hit and hit.CurrentName else ""
        except self._gone:
            return ""

    @staticmethod
    def _surrounds(hit: Any, thing: Thing) -> bool:
        """Some programs don't say that a menu or a pane is what the thing is in, but it is all around it."""
        box = hit.CurrentBoundingRectangle
        around = box.left <= thing.box[0] and box.top <= thing.box[1] and box.right >= thing.box[2] and box.bottom >= thing.box[3]
        return around and hit.CurrentControlType not in _KINDS

    def _is_or_is_in(self, inner: Any, outer: Any, levels: int) -> bool:
        for _ in range(levels):
            if not inner:
                return False
            if self._uia.CompareElements(inner, outer):
                return True
            inner = self._uia.RawViewWalker.GetParentElement(inner)
        return False

    def choose(self, thing: Thing) -> bool:
        """Picks something from an open drop-down list. That is a window of its own, where the mouse can't be sure of what it hits."""
        with contextlib.suppress(self._gone):
            if pattern := thing.element.GetCurrentPattern(self._u.UIA_SelectionItemPatternId):
                pattern.QueryInterface(self._u.IUIAutomationSelectionItemPattern).Select()
                return True
        return False

    def put_cursor_into(self, box: Thing) -> bool:
        with contextlib.suppress(self._gone):
            box.element.SetFocus()
            for _ in range(5):
                time.sleep(0.03)
                if self.has_cursor(box):
                    return True
        return False

    def has_cursor(self, box: Thing) -> bool:
        try:
            if box.element.CurrentHasKeyboardFocus:
                return True
            focus = self._uia.GetFocusedElement()
            return bool(focus) and self._is_or_is_in(focus, box.element, 6)
        except self._gone:
            return False

    def bring_into_view(self, thing: Thing, further: bool = False) -> None:
        """Scrolls to it, and notes where it is then.

        With `further` it moves on a little, away from the edge and from whatever covers it there.
        """
        with contextlib.suppress(self._gone, ValueError):
            if further:
                screen = win32api.GetMonitorInfo(win32api.MonitorFromPoint(_middle(thing.box), win32con.MONITOR_DEFAULTTONEAREST))["Monitor"]
                self._scroll_around(thing, "down" if _middle(thing.box)[1] > _middle(screen)[1] else "up")
            elif pattern := thing.element.GetCurrentPattern(self._u.UIA_ScrollItemPatternId):
                pattern.QueryInterface(self._u.IUIAutomationScrollItemPattern).ScrollIntoView()
            before = None
            for _ in range(20):  # until it has stopped gliding
                time.sleep(0.05)
                box = thing.element.CurrentBoundingRectangle
                thing.box = (box.left, box.top, box.right, box.bottom)
                if thing.box == before:
                    break
                before = thing.box

    def _scroll_around(self, thing: Thing, direction: str) -> None:
        """Scrolls whatever the thing is in by a small step."""
        around = thing.element
        for _ in range(60):
            around = self._uia.ControlViewWalker.GetParentElement(around)
            if not around or self._scroll(around, direction, 0.25):
                return

    def scroll_the_page(self, window: Window, direction: str, pages: float) -> bool | None:
        """Scrolls the web page in a browser, without the look at everything on it that takes seconds if it is long."""
        with contextlib.suppress(self._gone):
            page = self._uia.ElementFromHandle(window.handle).FindFirst(self._u.TreeScope_Descendants, self._uia.CreateAndCondition(
                self._uia.CreatePropertyCondition(self._ids["ControlType"], _DOCUMENT), self._uia.CreatePropertyCondition(self._ids["IsOffscreen"], False),
            ))  # fmt: skip
            if page:
                box = page.CurrentBoundingRectangle
                if _size((box.left, box.top, box.right, box.bottom)) > _size(window.box) / 2:  # not just a side bar
                    return self._scroll(page, direction, pages)
        return None

    def scroll_the_largest_part(self, look: Look, direction: str, pages: float) -> bool | None:
        for thing in sorted((t for t in look.things if t.shown and t.kind != "text"), key=lambda t: _size(t.box), reverse=True)[:60]:
            with contextlib.suppress(self._gone):
                moved = self._scroll(thing.element, direction, pages)
                if moved is not None:
                    return moved
        return None

    def _scroll(self, element: Any, direction: str, pages: float) -> bool | None:
        """Has it moved? False if it is at the end already, None if it can't be scrolled this way. (Not every app tells.)"""
        if not element.GetCurrentPropertyValue(self._ids["IsScrollPatternAvailable"]):
            return None
        pattern = element.GetCurrentPattern(self._u.UIA_ScrollPatternId).QueryInterface(self._u.IUIAutomationScrollPattern)
        across, leave = direction in {"left", "right"}, -1.0
        if not (pattern.CurrentHorizontallyScrollable if across else pattern.CurrentVerticallyScrollable):
            return None

        def place() -> float:
            return pattern.CurrentHorizontalScrollPercent if across else pattern.CurrentVerticalScrollPercent

        now = place()
        view = pattern.CurrentHorizontalViewSize if across else pattern.CurrentVerticalViewSize  # in percent of the whole
        if direction.startswith("to"):
            goal = 0.0 if direction == "to the top" else 100.0
        else:
            step = pages * 100 * view / max(1.0, 100 - view)
            goal = min(100.0, max(0.0, now + (step if direction in {"down", "right"} else -step)))
        if abs(goal - now) < view / 100:
            return False
        pattern.SetScrollPercent(goal if across else leave, leave if across else goal)
        for _ in range(40):  # a page that is busy takes a moment
            if place() != now:
                return True
            time.sleep(0.05)
        return None


def _has_many_lines(handle: int, tall: bool) -> bool:
    """A box in a program: the old kind, which is a window itself, knows whether it has several lines. For the others their height has to do."""
    if handle and "edit" in win32gui.GetClassName(handle).lower():
        return bool(win32gui.GetWindowLong(handle, win32con.GWL_STYLE) & win32con.ES_MULTILINE)
    return tall


def _is_tall(box: Box, window: int) -> bool:
    """Has it room for more than one line of text?"""
    return box[3] - box[1] > 48 * (_user32.GetDpiForWindow(window) or 96) / 96


def _clean(text: str | None) -> str:
    """Without invisible marks, such as those for the direction of writing."""
    if not text or text.isascii():
        return (text or "").strip()
    return re.sub("[\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]", "", text).strip()


# ---- mouse and keyboard events ----


class _MouseInput(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG), ("wheel", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]  # fmt: skip


class _KeyboardInput(ctypes.Structure):
    _fields_ = [("vk", wintypes.WORD), ("scan", wintypes.WORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]  # fmt: skip


class _Input(ctypes.Structure):
    class _Either(ctypes.Union):
        _fields_ = [("mouse", _MouseInput), ("keyboard", _KeyboardInput)]

    _anonymous_ = ("either",)
    _fields_ = [("type", wintypes.DWORD), ("either", _Either)]


def _mouse(flags: int, wheel: int = 0, x: int = 0, y: int = 0) -> _Input:
    return _Input(type=0, mouse=_MouseInput(x, y, wheel & 0xFFFFFFFF, flags, 0, 0))


def _key(code: int, up: bool = False) -> _Input:
    extended = 0x21 <= code <= 0x2E  # the arrows and their neighbours
    return _Input(type=1, keyboard=_KeyboardInput(code, win32api.MapVirtualKey(code, 0), extended * 0x0001 | up * 0x0002, 0, 0))


def _letter(letter: int, up: bool = False) -> _Input:
    """A letter of any alphabet, whatever language the keyboard is set to."""
    return _Input(type=1, keyboard=_KeyboardInput(0, letter, 0x0004 | up * 0x0002, 0, 0))


def _send(*events: _Input) -> None:
    if _user32.SendInput(len(events), (_Input * len(events))(*events), ctypes.sizeof(_Input)) != len(events):
        raise Sorry("Windows doesn't let me use the mouse and keyboard right now. The screen may be locked.")
