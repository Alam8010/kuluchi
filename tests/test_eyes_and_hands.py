"""His eyes and hands: waiting for pages, places on several screens, the mouse and the keyboard.

Nothing here touches the real mouse, keyboard or screen. One test opens a real
page in Edge, on a desktop that nobody sees.
"""

import contextlib
import ctypes
import os
import random
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import psutil
import pytest
import win32con
import win32gui
import win32process
import win32service
from PIL import Image

from kuluchi import caution, screen
from kuluchi.approval import Brake, Sorry, Stopped
from kuluchi.screen import KEYS, Picture, Screen, claude_size, mouse_units, real_pixels
from kuluchi.looking import Thing, Window, find
from tests.desk import CHROME, button, heading, link, page, text

LAPTOP = (0, 0, 1920, 1080)
SCREENS = {
    "one screen": [LAPTOP],
    "a larger one on the right": [LAPTOP, (1920, -200, 4480, 1240)],
    "one on the left": [(-2560, -360, 0, 1080), LAPTOP],
    "one above": [(-320, -1440, 2240, 0), LAPTOP],
    "three, one of them upright": [(-1080, -420, 0, 1500), LAPTOP, (1920, 0, 5760, 2160)],
}


# ---- places on several screens, with display scaling ----


def _where_windows_puts_it(units, screens):
    """Windows divides all screens together into 65536 steps each way."""
    left, top = min(s[0] for s in screens), min(s[1] for s in screens)
    width, height = max(s[2] for s in screens) - left, max(s[3] for s in screens) - top
    return left + units[0] * width // 65536, top + units[1] * height // 65536


@pytest.mark.parametrize("screens", SCREENS.values(), ids=SCREENS)
def test_the_mouse_goes_to_the_right_pixel_on_every_screen(screens):
    chance = random.Random(1)
    for left, top, right, bottom in screens:
        corners = [(left, top), (right - 1, top), (left, bottom - 1), (right - 1, bottom - 1)]
        for place in corners + [(chance.randrange(left, right), chance.randrange(top, bottom)) for _ in range(500)]:
            assert _where_windows_puts_it(mouse_units(*place, screens), screens) == place


@pytest.mark.parametrize("screens", SCREENS.values(), ids=SCREENS)
def test_places_in_a_picture_are_places_on_that_screen(screens):
    for area in screens:
        left, top, right, bottom = area
        picture = Picture.of(Image.new("RGB", (right - left, bottom - top)), area, None)
        width, height = picture.image.size
        scale = (right - left) / width
        for across, down in ((0, 0), (0.5, 0.5), (0.25, 0.9), (0.999, 0.999)):
            x, y = picture.place(int(width * across), int(height * down))
            assert left <= x < right and top <= y < bottom
            assert abs(x - (left + (right - left) * across)) <= scale + 1 and abs(y - (top + (bottom - top) * down)) <= scale + 1
        for outside in ((-1, 5), (5, -1), (width, 5), (5, height)):
            with pytest.raises(Sorry):
                picture.place(*outside)


@pytest.mark.parametrize("size", [(1920, 1080), (3840, 2160), (2560, 1440), (1080, 1920), (3440, 1440), (1280, 800), (640, 480)])
def test_pictures_have_the_size_in_which_claude_sees_them(size):
    width, height = claude_size(*size)
    assert max(width, height) <= 1568 and -(-width // 28) * -(-height // 28) <= 1568
    assert abs(width / height - size[0] / size[1]) < 0.01
    assert (width, height) == size or max(width, height) == 1568 or width * height > 1_100_000  # not smaller than necessary


def test_real_pixels_whatever_the_display_scaling():
    user32 = screen._user32
    user32.GetThreadDpiAwarenessContext.restype = ctypes.c_void_p
    user32.AreDpiAwarenessContextsEqual.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    before = user32.GetThreadDpiAwarenessContext()
    with real_pixels():
        assert user32.AreDpiAwarenessContextsEqual(user32.GetThreadDpiAwarenessContext(), -4)
    assert user32.AreDpiAwarenessContextsEqual(user32.GetThreadDpiAwarenessContext(), before)


def test_the_picture_shows_the_screen_that_the_window_is_on(monkeypatch):
    left = (-2560, -360, 0, 1080)
    monkeypatch.setattr(Screen, "_window", lambda self, where: CHROME)
    monkeypatch.setattr(screen.win32api, "MonitorFromWindow", lambda handle, how: "the left one")
    monkeypatch.setattr(screen.win32api, "GetMonitorInfo", lambda monitor: {"Monitor": left} if monitor == "the left one" else None)
    monkeypatch.setattr(screen.ImageGrab, "grab", lambda area, all_screens: Image.new("RGB", (area[2] - area[0], area[3] - area[1])))
    picture = Screen(Brake()).picture()
    assert picture.area == left and picture.place(0, 0) == (-2560, -360)


# ---- the mouse ----


class Hands(Screen):
    """Real hands, but what they send to Windows is only written down."""

    def __init__(self, monkeypatch, screens=SCREENS["one on the left"]) -> None:
        super().__init__(Brake())
        self.brake, self.events, self.at = self._brake, [], (0, 0)
        self.when = lambda: None  # happens with every event
        self.clear, self.in_use = True, True
        monkeypatch.setattr(screen, "_send", self._write_down)
        monkeypatch.setattr(screen, "screens", lambda: screens)
        monkeypatch.setattr(screen.win32gui, "GetCursorPos", lambda: self.at)
        monkeypatch.setattr(screen.win32api, "GetSystemMetrics", lambda which: 0)
        monkeypatch.setattr(screen, "bring_to_front", lambda handle: self.events.append("to the front"))
        self._screens = screens

    def _write_down(self, *events) -> None:
        for event in events:
            if event.type == 0:
                names = {0x2: "left down", 0x4: "left up", 0x8: "right down", 0x10: "right up", 0x800: "wheel", 0x1000: "wheel"}
                if event.mouse.flags & 1:
                    self.at = _where_windows_puts_it((event.mouse.x, event.mouse.y), self._screens)
                else:
                    self.events.append(names[event.mouse.flags])
            elif event.keyboard.flags & 4:
                if not event.keyboard.flags & 2:
                    self.events.append(event.keyboard.scan)
            else:
                self.events.append((event.keyboard.vk, "up" if event.keyboard.flags & 2 else "down"))
            self.when()

    def _is_clear(self, x, y, window):
        return self.clear

    def is_in_use(self, window):
        return self.in_use


@pytest.fixture
def hands(monkeypatch):
    return Hands(monkeypatch)


@pytest.mark.parametrize("place", [(960, 540), (-1, 5), (-2560, -360), (-1300, 1079)])
def test_clicking(hands, place):
    hands.click_at(*place, CHROME)
    assert hands.at == place and hands.events == ["left down", "left up"]
    hands.events.clear()
    hands.click_at(*place, CHROME, "right click")
    hands.click_at(*place, CHROME, "double click")
    assert hands.events == ["right down", "right up"] + ["left down", "left up"] * 2


def test_clicking_with_swapped_buttons(hands, monkeypatch):
    monkeypatch.setattr(screen.win32api, "GetSystemMetrics", lambda which: which == win32con.SM_SWAPBUTTON)
    hands.click_at(5, 5, CHROME)
    assert hands.events == ["right down", "right up"]  # what Windows then takes for the left one


def test_no_click_if_something_lies_over_it_or_the_mouse_is_somewhere_else(hands, monkeypatch):
    hands.clear = False
    with pytest.raises(Sorry, match="Another window"):
        hands.click_at(5, 5, CHROME)
    hands.clear = True
    monkeypatch.setattr(screen.win32gui, "GetCursorPos", lambda: (700, 700))  # they are holding the mouse
    with pytest.raises(Sorry, match="using it themselves"):
        hands.click_at(5, 5, CHROME)
    assert not hands.events


def test_stop_comes_before_the_click(hands):
    hands.when = hands.brake.stop  # they say it while the mouse is on its way
    with pytest.raises(Stopped):
        hands.click_at(5, 5, CHROME, "double click")
    assert not hands.events


class Eyes:
    """Pretend eyes that know what is at which place."""

    seen: dict[tuple[int, int], str] = {}
    default = "it"
    scrolled: list[bool] = []

    def what_is_at(self, x, y, thing):
        return self.seen.get((x, y), self.default)

    def bring_into_view(self, thing, further=False):
        self.scrolled.append(further)
        thing.box = (100, 100, 200, 120)

    def scroll_the_page(self, window, direction, pages):
        return None  # a program that doesn't say how it can be scrolled

    scroll_the_largest_part = scroll_the_page


@pytest.fixture
def eyes(monkeypatch):
    monkeypatch.setattr(Eyes, "seen", {})
    monkeypatch.setattr(Eyes, "default", "it")
    monkeypatch.setattr(Eyes, "scrolled", [])
    monkeypatch.setattr(screen, "_Eyes", Eyes)
    return Eyes


def test_what_is_out_of_view_is_scrolled_to_first(hands, eyes):
    far = button("Imprint", box=(100, 5000, 200, 5020), shown=False, where=frozenset({"page"}))
    hands.click(far, CHROME)
    assert eyes.scrolled == [False] and hands.at == (150, 110) and hands.events == ["left down", "left up"]


def test_a_link_on_two_lines_has_a_hole_in_its_middle(hands, eyes):
    long = link("the very long story", box=(100, 100, 200, 140), where=frozenset({"page"}))
    eyes.seen[150, 120] = 'text "something else"'
    hands.click(long, CHROME)
    assert hands.at == (120, 120)


def test_nothing_is_clicked_that_lies_over_the_right_thing(hands, eyes):
    eyes.default = 'button "Accept all"'  # a cookie notice
    with pytest.raises(Sorry, match='link "Reviews" can\'t be reached, because button "Accept all" lies over it'):
        hands.click(link("Reviews", box=(100, 100, 200, 120), where=frozenset({"page"})), CHROME)
    assert not hands.events and eyes.scrolled == [True, True]  # he has tried to get it out from under there


# ---- scrolling ----


class ScrollBar:
    """As UI Automation shows them. A busy page only says after a while that it has moved."""

    CurrentVerticallyScrollable, CurrentHorizontallyScrollable, CurrentVerticalViewSize = True, False, 10.0

    def __init__(self, clock, place, busy) -> None:
        self.clock, self.place, self.busy, self.goal, self.asked = clock, place, busy, place, 0.0

    @property
    def CurrentVerticalScrollPercent(self):
        return self.goal if self.clock.now >= self.asked + self.busy else self.place

    def SetScrollPercent(self, across, down):
        assert across == -1  # stays as it is
        self.goal, self.asked = down, self.clock.now


@pytest.mark.parametrize(("place", "direction", "busy", "moved", "goal", "takes"), [
    (0.0, "down", 0.4, True, 5.6, 0.5), (50.0, "up", 0.0, True, 44.4, 0.1), (50.0, "to the bottom", 0.0, True, 100.0, 0.1),
    (99.95, "down", 0.0, False, 99.95, 0.0), (0.0, "to the top", 0.0, False, 0.0, 0.0),  # at the end already
    (0.0, "down", 99.0, None, 5.6, 2.1), (0.0, "right", 0.0, None, 0.0, 0.0),  # doesn't do it, and can't do it
])  # fmt: skip
def test_the_scrollbar_says_whether_it_has_moved(monkeypatch, place, direction, busy, moved, goal, takes):
    clock = Clock()
    bar = ScrollBar(clock, place, busy)
    monkeypatch.setattr(screen, "time", clock)
    mine = screen._Eyes.__new__(screen._Eyes)  # without Windows behind it
    mine._ids, mine._u = {"IsScrollPatternAvailable": 1}, SimpleNamespace(UIA_ScrollPatternId=2, IUIAutomationScrollPattern=3)
    element = SimpleNamespace(GetCurrentPropertyValue=lambda _: True, GetCurrentPattern=lambda _: SimpleNamespace(QueryInterface=lambda _: bar))
    assert mine._scroll(element, direction, 0.5) is moved
    assert bar.goal == pytest.approx(goal, abs=0.05) and clock.now - 100 <= takes


@pytest.mark.parametrize("moves", [True, False])
def test_the_wheel_is_for_programs_that_do_not_tell(hands, eyes, monkeypatch, moves):
    before, after = page(OLD, link("Kim")), page(OLD, link("Kim"))
    after.things[0].box = (100, 40, 500, 70) if moves else before.things[0].box
    monkeypatch.setattr(hands, "_window", lambda where: CHROME)
    monkeypatch.setattr(hands, "look", lambda: before)
    monkeypatch.setattr(hands, "settled", lambda: after)
    monkeypatch.setattr(screen, "_shows_web_pages", lambda handle: True)
    assert hands.scroll("down", 1) is moves and set(hands.events) == {"wheel"}


# ---- the keyboard ----


def test_typing_in_any_language_without_ever_pressing_enter(hands):
    said = "Kim کی کتاب\nقیمت؟ 😀 1,150"
    hands.type(said, CHROME)
    typed = b"".join(unit.to_bytes(2, "little") for unit in hands.events).decode("utf-16-le")
    assert typed == "Kim کی کتاب قیمت؟ 😀 1,150"


def test_which_boxes_have_many_lines():
    """In those he adds to the text. In the others he takes out what was there, so this had better be right."""
    for style, many in ((win32con.ES_MULTILINE, True), (0, False)):
        handle = win32gui.CreateWindow("EDIT", "", style, 0, 0, 300, 200, 0, 0, 0, None)  # never shown
        try:
            for tall in (True, False):  # it knows that better than its height does
                assert screen._has_many_lines(handle, tall) == many
        finally:
            win32gui.DestroyWindow(handle)
    assert screen._has_many_lines(0, True) and not screen._has_many_lines(0, False)
    assert screen._is_tall((0, 0, 300, 200), 0) and not screen._is_tall((0, 0, 300, 34), 0)


def test_stop_in_the_middle_of_typing(hands):
    hands.when = lambda: len(hands.events) == 5 and hands.brake.stop()
    with pytest.raises(Stopped):
        hands.type("a long message to somebody", CHROME)
    assert "".join(map(chr, hands.events)) == "a lon"


def test_typing_ends_if_another_window_comes_to_the_front(hands):
    def someone_calls():
        hands.in_use = len(hands.events) < 3

    hands.when = someone_calls
    with pytest.raises(Sorry, match="Another window came to the front"):
        hands.type("my notes", CHROME)
    assert "".join(map(chr, hands.events)) == "my "


def test_keys(hands):
    hands.press("shift tab", CHROME)
    assert hands.events == [(0x10, "down"), (0x09, "down"), (0x09, "up"), (0x10, "up")]
    hands.events.clear()
    hands.press("down", CHROME, times=3)
    assert hands.events == [(0x28, "down"), (0x28, "up")] * 3
    assert all(screen._key(code).keyboard.flags & 1 for name in ("up", "home", "delete", "page down") for code in KEYS[name])


def test_keys_only_go_to_the_right_window(hands):
    hands.in_use = False
    with pytest.raises(Sorry, match="doesn't come to the front"):
        hands.press("enter", CHROME)
    assert hands.events == ["to the front"]


# ---- windows ----


@pytest.fixture
def start_menu(monkeypatch):
    """Start is two windows: a small one with the search box, which has the keyboard, and a large one with all the rest."""
    browser, search, start, notifications = 1, 2, 3, 4
    there = {
        browser: Window(browser, "News", "Chrome", "chrome.exe", (0, 0, 900, 700)),
        search: Window(search, "Search", "Search", "searchhost.exe", (360, 54, 1560, 1008)),
        start: Window(start, "Start", "Start", "startmenuexperiencehost.exe", (0, 0, 1920, 1008)),
        notifications: Window(notifications, "Notifications", "", "shellexperiencehost.exe", (0, 0, 1920, 1080)),
    }
    order = [0, *there, 0]
    menu = SimpleNamespace(browser=browser, search=search, start=start, front=search, pressed=[])
    monkeypatch.setattr(screen, "_describe", there.get)
    monkeypatch.setattr(screen, "_cloaked", lambda handle: handle == notifications)  # that isn't open
    monkeypatch.setattr(screen, "_alt_tab", lambda: [browser])
    for name, does in {
        "GetForegroundWindow": lambda: menu.front, "IsWindowVisible": lambda handle: True, "IsIconic": lambda handle: False,
        "GetAncestor": lambda handle, how: handle, "GetClassName": lambda handle: "", "GetWindow": lambda handle, which: 0,
        "GetWindowText": lambda handle: there[handle].title, "FindWindowEx": lambda parent, last, kind, title: order[order.index(last) + 1],
        "SetForegroundWindow": lambda handle: menu.pressed.append("to the front"),
    }.items():  # fmt: skip
        monkeypatch.setattr(screen.win32gui, name, does)
    return menu


def test_the_start_menu_is_in_front_while_it_is_open(start_menu):
    eyes = Screen(Brake())
    window = eyes._window("front window")
    assert window.title == "Start" and screen._menus_of(window) == [start_menu.search]
    assert eyes.is_in_use(window) and not screen._belongs_to(start_menu.browser, window)  # its search box has the keyboard
    start_menu.front = start_menu.browser
    assert eyes._window("front window").title == "News" and not eyes.is_in_use(window)


@pytest.mark.parametrize("coming", ["the menu itself", "something else in the menu", "a program"])
def test_he_waits_for_the_start_menu_and_for_what_is_opened_there(start_menu, monkeypatch, coming):
    clock, before = Clock(), start_menu.browser if coming == "the menu itself" else start_menu.search
    after = start_menu.browser if coming == "a program" else start_menu.search
    monkeypatch.setattr(screen, "time", clock)
    monkeypatch.setattr(screen.win32gui, "GetForegroundWindow", lambda: before if clock.now < 100.7 else after)
    eyes = Screen(Brake())
    eyes.opening(by_click=True)
    eyes._wait_for_what_is_coming()
    assert 0.7 < clock.now - 100 < 1.2


def test_a_page_that_is_called_the_same_as_the_one_before(start_menu, monkeypatch):
    clock, notes = Clock(), 5
    monkeypatch.setattr(screen, "time", clock)
    monkeypatch.setattr(screen, "_browser", lambda: "chrome.exe")
    monkeypatch.setattr(screen, "_alt_tab", lambda: [notes, start_menu.browser])
    monkeypatch.setattr(screen, "_describe", lambda handle: Window(handle, "", "", "chrome.exe" if handle == start_menu.browser else "notepad.exe", (0, 0, 9, 9)))
    monkeypatch.setattr(screen.win32gui, "GetWindowText", lambda handle: "News")
    monkeypatch.setattr(screen, "bring_to_front", start_menu.pressed.append)
    start_menu.front = notes
    eyes = Screen(Brake())
    eyes.opening(page=True)
    eyes._wait_for_what_is_coming()
    assert start_menu.pressed == [start_menu.browser] and 4 < clock.now - 100 < 5


def test_nothing_comes_to_the_front_before_the_start_menu_is_closed(start_menu, monkeypatch):
    def press(key, scan, flags, more):
        if not flags & win32con.KEYEVENTF_KEYUP:
            start_menu.pressed.append({win32con.VK_ESCAPE: "escape", win32con.VK_MENU: "alt"}[key])
        if start_menu.pressed.count("escape") == 2:  # the first one may only empty the search box
            start_menu.front = start_menu.browser

    clock = Clock()
    monkeypatch.setattr(screen.win32api, "keybd_event", press)
    monkeypatch.setattr(screen, "time", clock)
    screen.bring_to_front(start_menu.browser)
    assert start_menu.pressed == ["escape", "escape", "alt", "to the front"] and clock.now - 100 < 1  # he waited in between, but not after it
    start_menu.pressed.clear()
    screen.bring_to_front(start_menu.browser)
    assert start_menu.pressed == ["alt", "to the front"]
    start_menu.pressed.clear()
    start_menu.front = start_menu.search
    Screen(Brake()).opening(by_click=True)  # a click on something in there
    assert not start_menu.pressed
    Screen(Brake()).opening()
    assert start_menu.pressed == ["escape", "escape"]


@pytest.mark.parametrize("case", ["it helps", "it doesn't help", "a program hangs"])
def test_when_the_taskbar_holds_on_to_the_keyboard(start_menu, monkeypatch, case):
    """After Start was open, Windows refuses everybody who doesn't share the keyboard with both windows."""
    taskbar, shared, ever_shared = 9, set(), []

    def share(mine, thread, on):
        if on:
            shared.add(thread)
            ever_shared.append(thread)
        else:
            shared.remove(thread)

    def show(handle):
        if case != "it helps" or shared != {10 * taskbar, 10 * start_menu.browser}:
            raise screen.pywintypes.error(0, "SetForegroundWindow", "No error message is available")
        start_menu.pressed.append("to the front")

    monkeypatch.setattr(screen, "_panels", list)
    monkeypatch.setattr(screen, "_tap", lambda key: None)
    monkeypatch.setattr(screen, "_user32", SimpleNamespace(IsHungAppWindow=lambda handle: case == "a program hangs"))
    monkeypatch.setattr(screen.win32process, "GetWindowThreadProcessId", lambda handle: (10 * handle, handle))
    monkeypatch.setattr(screen.win32process, "AttachThreadInput", share)
    monkeypatch.setattr(screen.win32gui, "BringWindowToTop", lambda handle: None)
    monkeypatch.setattr(screen.win32gui, "SetForegroundWindow", show)
    start_menu.front = taskbar
    with contextlib.nullcontext() if case == "it helps" else pytest.raises(screen.pywintypes.error):
        screen.bring_to_front(start_menu.browser)
    assert start_menu.pressed == (["to the front"] if case == "it helps" else [])
    assert not shared and bool(ever_shared) == (case != "a program hangs")  # only for that moment


def test_a_menu_is_only_read_once(monkeypatch):
    """A folder window counts its right-click menu in, although that is a window as well. Other programs don't."""
    entries = [Thing("menu item", name, (10, y, 90, y + 20)) for name, y in (("Open", 10), ("Rename", 30))]
    trees = {CHROME.handle: [text("note"), *entries], 2: [Thing("group", "Pop-up"), *entries], 3: [text("A hint"), *entries]}

    class Eyes:
        def take_in(self, handle, look):
            look.things += trees[handle]

    monkeypatch.setattr(screen, "_Eyes", Eyes)
    monkeypatch.setattr(screen, "_menus_of", lambda window: [2, 3])
    monkeypatch.setattr(screen, "_runs_as_administrator", lambda handle: False)
    monkeypatch.setattr(screen, "_shows_web_pages", lambda handle: False)
    monkeypatch.setattr(Screen, "_window", lambda self, where: CHROME)
    seen = Screen(Brake()).look()
    assert [t.name for t in seen.things] == ["note", "Open", "Rename", "A hint", "Open", "Rename"] and len(find(seen, "Open")) == 1


# ---- waiting until a page is there ----


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def waiting(monkeypatch):
    """Waits for pages that come at certain times, without taking any. Says what it saw in the end, and when."""
    clock = Clock()
    monkeypatch.setattr(screen, "time", clock)

    def wait_for(show, leaving="", brake=None, takes=0.0, known=False):
        eyes, began = Screen(brake or Brake()), clock.now
        eyes._took = takes if known else 0.0

        def look(where="front window"):
            seen = show(clock.now - began)  # how it was when the look began
            clock.sleep(takes)
            return seen

        monkeypatch.setattr(eyes, "look", look)
        return eyes.settled(leaving=leaving), clock.now - began

    return wait_for


def _full(address, loading=False, count=40, title="Results"):
    return page(address, heading("Results"), *(link(f"Book {n}", f"{address}{n}") for n in range(count)), title=title, loading=loading)


OLD, NEW = "https://shop.example/", "https://shop.example/search"


def test_a_finished_page_is_read_at_once(waiting):
    seen, took = waiting(lambda now: _full(NEW))
    assert seen.address == NEW and took < 1


def test_he_waits_for_the_next_page(waiting):
    def show(now):
        return _full(OLD, loading=True) if now < 4 else page(NEW, text("..."), loading=True) if now < 5 else _full(NEW, loading=now < 5.5)

    seen, took = waiting(show, leaving=OLD)
    assert seen.address == NEW and len(seen.things) > 40 and 5.5 < took < 7


def test_he_does_not_wait_for_the_adverts(waiting):
    seen, took = waiting(lambda now: _full(OLD if now < 1 else NEW, loading=True), leaving=OLD)
    assert seen.address == NEW and took < 3


def test_he_waits_for_what_a_page_fetches_later(waiting):
    seen, _ = waiting(lambda now: _full(NEW, count=2 if now < 0.5 else 40))
    assert len(seen.things) > 40


@pytest.mark.parametrize("known", [True, False])
def test_on_a_long_page_the_look_does_not_come_too_soon(waiting, known):
    """One look at it takes two seconds, but what a click does there shows only after a moment."""
    seen, took = waiting(lambda now: _full(OLD, count=40 if now < 0.4 else 80), takes=2, known=known)
    assert len(seen.things) > 80 and took < (3 if known else 5)


def test_some_pages_never_come_to_rest(waiting):
    seen, took = waiting(lambda now: _full(NEW, count=30 + 20 * (int(now * 5) % 2)))
    assert seen.address == NEW and took < 4


def test_and_some_never_come_at_all(waiting):
    seen, took = waiting(lambda now: _full(OLD, loading=True), leaving=OLD)
    assert seen.loading and 12 < took < 13


def test_stop_while_waiting(waiting):
    brake = Brake()

    def show(now):
        if now > 1:
            brake.stop()
        return _full(OLD, loading=True)

    with pytest.raises(Stopped):
        waiting(show, leaving=OLD, brake=brake)


# ---- a real page ----

EDGE = Path(os.environ.get("ProgramFiles(x86)", "")) / r"Microsoft\Edge\Application\msedge.exe"
PAGE = """<!DOCTYPE html><html lang="en"><meta charset="utf-8"><title>Lahore Bookshop</title><body>
<nav><a href="https://shop.example/">Home</a> <a href="/files/reader.exe">Free reader</a></nav>
<form role="search"><input placeholder="Search books"><button>Go</button></form>
<main><h1>New this week</h1>
<h2>Moth Smoke</h2><p>By <a href="https://shop.example/hamid">Mohsin Hamid</a>, a story about Lahore.</p><button>Add to basket</button>
<h2>کم</h2><p>لاہور کی کہانی</p><button>Add to basket</button>
<label><input type="checkbox" checked> Send me offers</label>
<label>City <select><option>Lahore</option><option>Karachi</option></select></label>
<form><label>Message <textarea>Hello</textarea></label><label>Password <input type="password" value="hunter2"></label><button>Submit</button></form>
<div style="height:3000px"></div><button>Down here</button></main></body></html>"""


@pytest.mark.skipif(not EDGE.exists(), reason="needs Microsoft Edge")
def test_a_real_page(tmp_path, monkeypatch):
    monkeypatch.setattr(screen, "_send", lambda *_: pytest.fail("the real mouse or keyboard was used"))
    (tmp_path / "shop.html").write_text(PAGE, encoding="utf-8")
    result = []

    def visit():
        try:
            with _on_a_hidden_desktop((tmp_path / "shop.html").as_uri()), real_pixels():
                result.append(_read_the_shop(Screen(Brake())))
        except BaseException as problem:
            result.append(problem)

    visitor = threading.Thread(target=visit)  # only this thread moves to the other desktop
    visitor.start()
    visitor.join(60)
    assert result == ["done"]


def _read_the_shop(eyes):
    deadline = time.monotonic() + 20
    while True:
        with contextlib.suppress(Sorry):  # the browser is still starting
            seen = eyes.settled()
            if seen.title == "Lahore Bookshop":
                break
        assert time.monotonic() < deadline, "the page didn't come"
        time.sleep(0.2)

    def one(name, kind="anything"):
        (thing,) = find(seen, name, kind)
        return thing

    assert [t.near for t in find(seen, "Add to basket")] == ["Moth Smoke", "کم"]
    assert one("Send me offers").state == "ticked" and one("City").value == "Lahore" and one("Message").value == "Hello"
    assert one("Password").secret and "hunter2" not in seen.text()
    assert caution.is_search_box(one("Search books", "text box")) and not caution.is_search_box(one("Message", "text box"))
    needs = {name: caution.why_ask_before_click(one(name), seen) for name in ("Home", "Go", "Free reader", "Submit")}
    assert [name for name, why in needs.items() if why] == ["Free reader", "Submit"]
    lines = seen.text().splitlines()
    assert "By [Mohsin Hamid], a story about Lahore." in lines and "لاہور کی کہانی" in lines

    far = one("Down here")
    assert not far.shown
    x, y = eyes._place_on(far, seen.window)  # scrolls to it, and makes sure that a click there would hit it
    assert 0 < y < seen.window.box[3]
    assert eyes.scroll("to the top", 1) and not eyes.scroll("up", 1)
    assert find(eyes.settled(), "New this week")[0].shown
    assert eyes.scroll("to the bottom", 1) and not eyes.scroll("down", 1)
    return "done"


@contextlib.contextmanager
def _on_a_hidden_desktop(address):
    name, profile = f"KuluchiTest{os.getpid()}", tempfile.mkdtemp(prefix="kuluchi-test-")
    desktop = win32service.CreateDesktop(name, 0, win32con.MAXIMUM_ALLOWED, None)
    start = win32process.STARTUPINFO()
    start.lpDesktop = name
    options = ["--no-first-run", "--disable-sync", "--mute-audio", "--window-size=1000,700", "--disable-features=CalculateNativeWinOcclusion"]
    command = subprocess.list2cmdline([str(EDGE), f"--user-data-dir={profile}", *options, address])
    win32process.CreateProcess(None, command, None, None, False, 0, None, None, start)
    desktop.SetThreadDesktop()
    try:
        yield
    finally:
        mine = [p for p in psutil.process_iter(["cmdline"]) if any(profile in part for part in p.info["cmdline"] or ())]
        for process in mine:
            with contextlib.suppress(psutil.Error):
                process.kill()
        psutil.wait_procs(mine, 10)
        shutil.rmtree(profile, ignore_errors=True)
