"""The chicken and the window. The window opens on a desktop of its own that nobody sees, so nothing flashes up on the screen.

Each scene with a window runs in a new process:  python -m tests.test_window NAME
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
import pytest

from kuluchi.chicken import BLUE, YELLOW, Chicken, Pose, between

BACKGROUND = (11, 15, 22)
SCENES = {}


def scene(function):
    SCENES[function.__name__] = function
    return function


# ---- the chicken ----


def body_colour(picture) -> np.ndarray:
    """The most common colour that isn't the background."""
    pixels = np.asarray(picture).reshape(-1, 3)
    pixels = pixels[np.abs(pixels.astype(int) - BACKGROUND).sum(1) > 200]
    colours, counts = np.unique(pixels // 8, axis=0, return_counts=True)
    return colours[counts.argmax()] * 8 + 4


def height_of(picture) -> int:
    rows = (np.abs(np.asarray(picture).astype(int) - BACKGROUND).sum(2) > 200).any(1)
    return int(np.ptp(np.flatnonzero(rows)))


def test_blue_and_lying_down_asleep_yellow_and_standing_awake():
    chicken = Chicken(BACKGROUND)
    asleep = chicken.draw(Pose(), 0, 300)
    awake = chicken.draw(Pose(YELLOW, stands=1, eyes=1), 0, 300)
    assert asleep.size == awake.size == (300, 300)
    assert np.abs(body_colour(asleep) - np.array(BLUE)).max() < 25 and np.abs(body_colour(awake) - np.array(YELLOW)).max() < 25
    assert height_of(awake) > height_of(asleep) * 1.2
    assert between(0) == BLUE and between(1) == YELLOW


@pytest.mark.parametrize("size", [64, 201, 500, 900])
def test_every_size(size):
    assert Chicken(BACKGROUND).draw(Pose(YELLOW, 1, 1, 1, 1, 1, 1, 9, 1, 1, 1, 1, 1), 3.3, size).size == (size, size)


def test_waking_up_is_a_smooth_movement():
    from kuluchi.window import Actor

    actor, now, poses = Actor(), 100.0, []
    for frame in range(150):
        now += 1 / 30
        pose = actor.play("asleep" if frame < 30 else "listening", 0.0, now)
        poses.append((pose.stands, pose.colour, pose.eyes))
    assert poses[29][0] < 0.01 and poses[29][1][2] > 200 and poses[29][2] < 0.01
    assert poses[60][0] > 0.95 and poses[-1][1] == pytest.approx(YELLOW, abs=1)
    steps = np.diff([stands for stands, *_ in poses])
    assert steps.max() < 0.2 and steps.min() > -0.001
    for _ in range(90):
        now += 1 / 30
        pose = actor.play("asleep", 0.0, now)
    assert pose.stands < 0.01 and pose.colour == pytest.approx(BLUE, abs=3)


# ---- the window ----


def _window(brain: str = "claude"):
    from kuluchi import config, providers
    from kuluchi.choices import Choices
    from kuluchi.gpt_signin import Account
    from kuluchi.providers import Key
    from kuluchi.window import Window

    config.save = lambda *_: None
    folder = Path(tempfile.mkdtemp())

    class Claude:
        @staticmethod
        def status():
            return {"loggedIn": True}

    settings = config.Settings(brain=brain)
    choices = Choices(settings, lambda: window.show(models=True), Claude(), Account(folder / "none"), {id: Key(id, folder) for id in [*providers.ALL, "claude"]})
    window = Window(settings, choices)
    window.events = []
    window.post = choices.post = window.events.append
    choices.look()
    window._tick()
    return window


def _run(window, seconds: float = 0.6) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        window._root.update()
        time.sleep(0.005)


def _text(window, label: int) -> str:
    return window._canvas.itemcget(label, "text")


def _chip(window) -> str:
    chip = window._picker._chip
    return " ".join(chip.itemcget(item, "text") for item in chip.find_all() if chip.type(item) == "text")


def _in_the_list(window) -> list[str]:
    rows = window._picker._rows._canvas
    return [rows.itemcget(item, "text") for item in rows.find_all() if rows.type(item) == "text"]


def _on_the_page(window) -> list[str]:
    found, todo = [], [window._page._frame]
    window._root.update()
    while todo:
        widget = todo.pop(0)
        todo += widget.winfo_children()
        if widget.winfo_class() == "Label":
            found.append(widget)
    return [label["text"] for label in found]


@scene
def everything_has_its_place():
    window = _window()
    for size in ("600x990", "300x300", "1500x900", "2200x1300"):
        window._root.geometry(size)
        window.show(you="what's the weather like in Lahore tomorrow", state="speaking")
        _run(window)
        window._say("Tomorrow will be sunny and mild in Lahore, with a high of about nineteen degrees, so take a light jacket.")
        _run(window, 0.1)
        canvas = window._canvas
        assert "Lahore" in _text(window, window._you) and "nineteen" in _text(window, window._kuluchi)
        boxes = [canvas.bbox(item) for item in (window._bird, window._status, window._you, window._kuluchi)]
        boxes.append(canvas.bbox("button Mute"))
        for upper, lower in zip(boxes, boxes[1:]):
            assert upper[3] <= lower[1] + 6, (size, boxes)
        top = window._picker._bar
        assert boxes[0][1] >= top.winfo_y() + top.winfo_height() and boxes[-1][3] <= canvas.winfo_height() and canvas.bbox("button Mute")[0] >= 0
        assert canvas.bbox("button More")[2] <= canvas.winfo_width() and canvas.bbox(window._corner)[0] >= top.winfo_x() + top.winfo_width()
        assert "Claude Sonnet" in _chip(window)


@scene
def full_screen_and_back():
    window = _window()
    _run(window)
    root = window._root
    before = root.winfo_width(), root.winfo_height()
    window._fill_screen()
    _run(window, 1)
    assert (root.winfo_width(), root.winfo_height()) == (root.winfo_screenwidth(), root.winfo_screenheight())
    window._back(None)
    _run(window, 1)
    assert (root.winfo_width(), root.winfo_height()) == before


@scene
def the_first_time():
    window = _window(brain="")
    _run(window, 1)
    assert window._page.is_open  # there is nothing he could think with yet, so that comes first
    page = _on_the_page(window)
    assert {"Online models", "Local models", "Use Claude", "Continue with ChatGPT", "Sign in to OpenRouter", "2. Save the key", "Can be downloaded", "←  Back"} <= set(page)
    window._back(None)
    _run(window, 0.3)
    assert not window._page.is_open and "None yet" in _chip(window)


@scene
def the_models_page():
    from kuluchi.choices import _Work
    from kuluchi.events import NewBrain

    window = _window()
    window.open_models()
    _run(window)
    assert "In use" in _on_the_page(window)
    card = window.choices.to_download()[0].id
    window.choices._work[card] = _Work(progress=0.25)
    window.show(models=True)
    _run(window, 0.3)
    assert "25%" in _on_the_page(window) and "Cancel" in _on_the_page(window)
    label = window._page._bars[card][1]
    window.choices._work[card].progress = 0.5
    window.show(models=True)
    _run(window, 0.3)
    assert label["text"] == "50%"  # the same label: the page isn't built again for every step
    del window.choices._work[card]
    window.choices.press("gpt", "use")
    _run(window, 0.3)
    assert window.events == [NewBrain("gpt", "GPT")] and "ChatGPT plan" in _chip(window)


@scene
def the_lists_on_the_main_screen():
    from types import SimpleNamespace

    window = _window()
    _run(window)
    picker = window._picker
    picker._toggle()
    _run(window, 0.3)
    listed = _in_the_list(window)
    assert {"Claude Sonnet", "In use", "Claude Haiku", "Signed in"} <= set(listed) and "GPT" not in listed  # only what is ready
    picker._inside.value.set("haiku")
    _run(window, 0.2)
    assert "Claude Haiku" in _in_the_list(window) and "Claude Sonnet" not in _in_the_list(window)
    picker._rows.pick()
    _run(window, 0.2)
    assert not picker.is_open and "Claude Haiku" in _chip(window) and len(window.events) == 1
    # The search goes through all of them.
    picker._open(True)
    _run(window, 0.3)
    assert {"GPT", "Sign in", "Gemini 3.8 Flash", "Add a key"} <= set(_in_the_list(window))
    picker._search.value.set("deepseek")
    _run(window, 0.2)
    picker._rows.move(1)
    picker._rows.pick()
    _run(window, 0.3)
    assert window._page.is_open and not picker.is_open and window._page._list.winfo_ismapped()  # there they can add the key
    window._back(None)
    # A click anywhere else closes the list, and doesn't wake him.
    picker._open(True)
    window._tapped()
    window._root.update()
    picker._clicked(SimpleNamespace(widget=window._canvas))
    assert not picker.is_open and len(window.events) == 1


@scene
def typing_a_key():
    window = _window()
    pressed = []
    window.choices.press = lambda *what: pressed.append(what)
    window.open_models("gemini")
    _run(window, 0.3)
    window._page._typed["gemini"].set("my secret key")
    window.show(models=True)  # what was typed stays when something else changes on the page
    _run(window, 0.3)
    assert "my secret key" not in _on_the_page(window)
    window._page._pressed(next(card for card in window.choices.online() if card.id == "gemini"), "add key")
    assert pressed == [("gemini", "add key", "my secret key")] and "gemini" not in window._page._typed


@scene
def the_first_download_and_a_problem():
    window = _window()
    window.show(state="downloading", progress=0.5)
    _run(window, 0.3)
    left, _, right, _ = window._canvas.coords(window._track)
    assert window._canvas.coords(window._arrived)[2] == pytest.approx((left + right) / 2, abs=2)
    again = []
    window.show(progress=None, state="problem", problem="No internet. Click me to try again.", try_again=lambda: again.append(1))
    _run(window, 0.3)
    window._tapped()
    window._tapped()
    assert again == [1] and len(window.events) == 1
    window.show(state="listening", problem="", vigil="awake until 4:32 PM")
    _run(window, 0.3)
    assert _text(window, window._status) == "I'm listening, awake until 4:32 PM"


@pytest.mark.parametrize("name", list(SCENES))
def test_window(name):
    import win32con
    import win32service

    desktop = win32service.CreateDesktop(f"KuluchiTest-{name}", 0, win32con.MAXIMUM_ALLOWED, None)
    result = subprocess.run(
        [sys.executable, "-m", "tests.test_window", name, f"KuluchiTest-{name}"], capture_output=True, text=True, timeout=60,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )  # fmt: skip
    assert result.returncode == 0, result.stdout + result.stderr
    desktop.CloseDesktop()


if __name__ == "__main__":
    import ctypes

    import win32con
    import win32service

    ctypes.windll.shcore.SetProcessDpiAwareness(1)
    win32service.OpenDesktop(sys.argv[2], 0, False, win32con.MAXIMUM_ALLOWED).SetThreadDesktop()
    SCENES[sys.argv[1]]()
