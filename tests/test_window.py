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
    from kuluchi import config
    from kuluchi.choices import Choices
    from kuluchi.gpt_signin import Account
    from kuluchi.window import Window

    config.save = lambda *_: None

    class Claude:
        @staticmethod
        def status():
            return {"loggedIn": True}

    settings = config.Settings(brain=brain)
    choices = Choices(settings, lambda: window.show(models=True), Claude(), Account(Path(tempfile.mkdtemp()) / "none"))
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


def _on_the_page(window) -> list[str]:
    found, todo = [], [window._page._frame]
    while todo:
        widget = todo.pop(0)
        todo += widget.winfo_children()
        if widget.winfo_class() == "Label":
            found.append(widget)
    return [label["text"] for label in found]


@scene
def everything_has_its_place():
    window = _window()
    for size in ("570x840", "300x300", "1500x700", "700x1000"):
        window._root.geometry(size)
        window.show(you="what's the weather like in Lahore tomorrow", state="speaking")
        _run(window)
        window._say("Tomorrow will be sunny and mild in Lahore, with a high of about nineteen degrees, so take a light jacket.")
        _run(window, 0.1)
        canvas = window._canvas
        assert "Lahore" in _text(window, window._you) and "nineteen" in _text(window, window._kuluchi)
        boxes = [canvas.bbox(item) for item in (window._bird, window._status, window._you, window._kuluchi, window._mind)]
        boxes.append(canvas.bbox("button Mute"))
        for upper, lower in zip(boxes, boxes[1:]):
            assert upper[3] <= lower[1] + 6, (size, boxes)
        assert boxes[0][1] >= 0 and boxes[-1][3] <= canvas.winfo_height() and canvas.bbox("button Mute")[0] >= 0
        assert canvas.bbox("button More")[2] <= canvas.winfo_width() and _text(window, window._mind) == "Claude"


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
    assert {"Online models", "Local models", "Use Claude", "Continue with ChatGPT", "Can be downloaded"} <= set(page)
    window._back(None)
    _run(window, 0.3)
    assert not window._page.is_open and _text(window, window._mind) == "No model chosen yet"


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
    assert window.events == [NewBrain("gpt", "GPT")] and "ChatGPT plan" in _text(window, window._mind)


@pytest.mark.parametrize("name", ["everything_has_its_place", "full_screen_and_back", "the_first_time", "the_models_page"])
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
