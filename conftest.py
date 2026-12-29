"""For every test: the real mouse and keyboard are out of reach. A key would go to whatever window happens to be in front."""

import pytest
import win32api
import win32gui
import win32process

from kuluchi import screen


@pytest.fixture(autouse=True)
def hands_off(monkeypatch):
    def refuse(*_):
        raise AssertionError("a test was about to use the real mouse or keyboard")

    for owner, name in (
        (screen, "_send"), (win32api, "keybd_event"), (win32api, "mouse_event"), (win32api, "SetCursorPos"),
        (win32gui, "SetForegroundWindow"), (win32gui, "BringWindowToTop"), (win32process, "AttachThreadInput"),
    ):  # fmt: skip
        monkeypatch.setattr(owner, name, refuse)
