"""Full speed when it matters, and letting the PC sleep when it should.

Windows runs programs in the background at about half speed. That is fine while
Kuluchi only waits for his name, but too slow for a conversation.

Windows also keeps a PC awake while a microphone or speaker is in use. On newer
laptops that is so even with the lid closed. So Kuluchi lets go of both:

    at once              when someone closes the lid or chooses Sleep
    after ten minutes    when nobody uses the PC and it runs on battery

If only the screen went dark by itself, he keeps listening.
"""

from __future__ import annotations

import ctypes
import time
import uuid
from collections.abc import Callable
from ctypes import wintypes

import psutil
import win32api
import win32con
import win32gui
import win32security

_powrprof = ctypes.windll.powrprof

_SCREEN = "6fe69556-704a-47a0-8f24-c28d936fda47"  # 0 is off, 1 on, 2 dimmed
_LID = "ba3e0f4d-b817-4094-a2d1-d56379e6a0f3"  # 0 is closed, 1 open

_asked_at = float("-inf")  # when Kuluchi was last asked to put the PC to sleep


class _Throttling(ctypes.Structure):
    _fields_ = [("version", wintypes.ULONG), ("decided", wintypes.ULONG), ("slowed", wintypes.ULONG)]


def full_speed(on: bool) -> None:
    """Asks Windows not to slow Kuluchi down, or leaves it up to Windows again."""
    wish = _Throttling(1, int(on), 0)
    ctypes.windll.kernel32.SetProcessInformation(wintypes.HANDLE(-1), 4, ctypes.byref(wish), ctypes.sizeof(wish))


class Bedtime:
    """Knows whether the PC should be sleeping."""

    def __init__(self) -> None:
        self._screen_on = self._lid_open = True
        self._switched_off = False  # the screen, by a person rather than by itself
        _watch(_LID, self._lid_changed)
        _watch(_SCREEN, self._screen_changed)

    def _lid_changed(self, value: int) -> None:
        self._lid_open = value != 0

    def _screen_changed(self, value: int) -> None:
        # A screen only goes off by itself after a minute or more without anyone touching the PC.
        self._switched_off = value == 0 and (_seconds_untouched() < 50 or time.monotonic() - _asked_at < 20)
        self._screen_on = value != 0

    @property
    def now(self) -> bool:
        """Has someone closed the lid, chosen Sleep or pressed the power button?"""
        return not self._screen_on and (self._switched_off or not self._lid_open)

    @property
    def left_alone_on_battery(self) -> bool:
        battery = psutil.sensors_battery()
        return battery is not None and not battery.power_plugged and _seconds_untouched() > 600


def go_to_sleep() -> None:
    """Does the same as Sleep in the Start menu."""
    global _asked_at
    _asked_at = time.monotonic()
    abilities = (ctypes.c_ubyte * 256)()
    _powrprof.GetPwrCapabilities(abilities)
    if abilities[20]:  # "Modern Standby": switching the screen off is what puts these PCs to sleep
        win32gui.SendMessageTimeout(
            win32con.HWND_BROADCAST, win32con.WM_SYSCOMMAND, win32con.SC_MONITORPOWER, 2, win32con.SMTO_ABORTIFHUNG, 500
        )
        return
    access = win32con.TOKEN_ADJUST_PRIVILEGES | win32con.TOKEN_QUERY
    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), access)
    right = win32security.LookupPrivilegeValue(None, win32con.SE_SHUTDOWN_NAME)
    win32security.AdjustTokenPrivileges(token, False, [(right, win32con.SE_PRIVILEGE_ENABLED)])
    _powrprof.SetSuspendState(False, False, False)


def _seconds_untouched() -> float:
    return (win32api.GetTickCount() - win32api.GetLastInputInfo()) % 2**32 / 1000


# ---- being told about changes ----


class _Setting(ctypes.Structure):
    _fields_ = [("which", ctypes.c_byte * 16), ("length", wintypes.DWORD), ("value", wintypes.DWORD)]


_Handler = ctypes.WINFUNCTYPE(wintypes.ULONG, wintypes.LPVOID, wintypes.ULONG, ctypes.POINTER(_Setting))


class _Subscription(ctypes.Structure):
    _fields_ = [("handler", _Handler), ("context", wintypes.LPVOID)]


_subscriptions: list[_Subscription] = []  # Windows goes on using these, so they have to stay


def _watch(setting: str, changed: Callable[[int], None]) -> None:
    """Calls `changed` with the value of a Windows power setting: now, and whenever it changes."""

    def handler(context: int | None, kind: int, news) -> int:
        changed(news.contents.value)
        return 0

    subscription = _Subscription(_Handler(handler), None)
    _subscriptions.append(subscription)
    which = (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID(setting).bytes_le)
    error = _powrprof.PowerSettingRegisterNotification(
        which, 2, ctypes.byref(subscription), ctypes.byref(wintypes.HANDLE())
    )
    if error:
        raise ctypes.WinError(error)
