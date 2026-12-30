"""Tries every part once, without a sound:  Kuluchi.exe --self-test

For the finished program, in which a part could be missing. It says something
in each kind of voice, and listens to that itself. The result is in the log
folder, in self-test.txt. It uses no account, and asks no model anything.
"""

from __future__ import annotations

import tempfile
import threading
import traceback
from collections import deque
from pathlib import Path

import numpy as np

from .config import LOGS, Settings


def run() -> bool:
    lines, fine = [], True
    for name, part in PARTS:
        try:
            lines.append(f"good  {name}: {part()}")
        except Exception:
            fine = False
            lines.append(f"BAD   {name}:\n{traceback.format_exc()}")
    LOGS.mkdir(parents=True, exist_ok=True)
    (LOGS / "self-test.txt").write_text("\n".join([*lines, "all good" if fine else "something is missing"]), encoding="utf-8")
    return fine


def _said(voice: str, text: str) -> np.ndarray:
    """As the microphone would hear it."""
    from .speech import HEARING_RATE, SPEAKING_RATE, Voice

    sound = Voice(voice)(text)
    count = int(len(sound) * HEARING_RATE / SPEAKING_RATE)
    return np.interp(np.linspace(0, len(sound) - 1, count), np.arange(len(sound)), sound).astype(np.float32)


def _english(voice: str) -> str:
    from .speech import Transcriber

    text, _ = Transcriber()(_said(voice, "Hello, the weather is lovely today."))
    assert "weather" in text.lower(), text
    return text


def _urdu() -> str:
    from .hearing_urdu import UrduTranscriber

    listener = UrduTranscriber()
    try:
        text = listener(_said("M3", "آج موسم بہت اچھا ہے۔"))
    finally:
        listener.close()
    assert "موسم" in text, text
    return text


def _echo_and_devices() -> str:
    import sounddevice
    from livekit.rtc import AudioProcessingModule

    from .audio import _default_devices

    AudioProcessingModule(echo_cancellation=True)
    _default_devices()
    return f"{len(sounddevice.query_devices())} devices"


def _hands() -> str:
    from .screen import _Eyes, windows

    _Eyes()
    windows()
    return "ready"


def _brains() -> str:
    from . import cloud, providers, signin
    from .claude import Claude
    from .gpt import Gpt  # noqa: F401
    from .offline import Offline  # noqa: F401
    from .pc import PC, tools_for

    pc = PC(data=Path(tempfile.mkdtemp()))
    options = Claude(Settings(), pc, deque())._options()
    cloud.Cloud(Settings(), pc, deque(), providers.GEMINI)
    return f"{len(tools_for(pc))} tools; Claude's program: {Path(options.cli_path or '').name}, {'here' if signin.claude_program().exists() else 'not here'}"


def _keys() -> str:
    from .providers import Key

    folder = Path(tempfile.mkdtemp())
    Key("try", folder).put("something")
    assert Key("try", folder).get() == "something"
    return "kept encrypted"


def _download() -> str:
    from . import library, models

    file = models.FILES["vad/silero_vad.onnx"]
    target = Path(tempfile.mkdtemp()) / "file"
    library.fetch(file, target, lambda _: None, threading.Event())
    return f"{target.stat().st_size / 1e6:.1f} MB from Hugging Face"


PARTS = (
    ("voice and hearing", lambda: _english("M1")), ("British voice", lambda: _english("bm_george")), ("Urdu", _urdu),
    ("microphone and speaker", _echo_and_devices), ("hands", _hands), ("brains", _brains), ("keys", _keys), ("download", _download),
)  # fmt: skip
