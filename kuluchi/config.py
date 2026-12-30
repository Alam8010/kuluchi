"""Where things live, and the settings you can change in settings.toml."""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tomllib
from dataclasses import dataclass, fields
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
# True in the version that anybody can download and install. Anthropic doesn't allow such a program to offer the sign-in
# to a Claude plan, so there Claude needs a key. (https://code.claude.com/docs/en/legal-and-compliance)
INSTALLED = bool(getattr(sys, "frozen", False))

# Programs, models and Kuluchi's memory live here, outside the code folder, so
# the code can be moved or updated without losing anything.
HOME = Path(os.environ.get("KULUCHI_HOME") or Path.home() / ".kuluchi")
SETTINGS_FILE = (HOME if INSTALLED else PROJECT) / "settings.toml"
MODELS = HOME / "models"
DATA = HOME / "data"
LOGS = HOME / "logs"
LOCAL = HOME / "local"  # models that run on this PC, and the program that runs them
READY = HOME / "ready"  # this file exists once setup has worked

# Supertonic's voices (M and F) start talking soonest. Kokoro's are the British ones.
VOICES = {
    "M3": "Man, refined and commanding",
    "M2": "Man, deep and calm",
    "M5": "Man, warm and quiet",
    "M1": "Man, energetic and cheerful",
    "M4": "Man, gentle and friendly",
    "F1": "Woman, steady and composed",
    "F3": "Woman, clear like a news reader",
    "F5": "Woman, kind and soft",
    "F4": "Woman, sharp and self-assured",
    "F2": "Woman, playful and bubbly",
    "bm_george": "George, British (slower to answer)",
    "bm_fable": "Fable, British (slower to answer)",
    "bm_lewis": "Lewis, British (slower to answer)",
    "bf_emma": "Emma, British (slower to answer)",
    "bf_isabella": "Isabella, British (slower to answer)",
}


def sounds_like_a_woman(voice: str) -> bool:
    return voice.startswith(("F", "bf"))


_RETIRED = {"wake_sensitivity"}  # settings that older files may still have


def model_setting(brain: str) -> str:
    """The setting that says which model of Claude, GPT or another service it should be."""
    return "everyday_model" if brain == "claude" else f"{brain}_model"


@dataclass
class Settings:
    voice: str = "M3"
    speaking_speed: float = 1.0
    urdu: bool = True
    personality: str = "warm, sharp and quietly witty, like a trusted butler who has become a friend"
    brain: str = ""  # "claude", "gpt", "gemini", "deepseek", "openrouter", "local:" and the name of a model, or nothing yet
    everyday_model: str = "sonnet"
    expert_model: str = "opus"
    gpt_model: str = ""
    gemini_model: str = ""
    deepseek_model: str = ""
    openrouter_model: str = ""
    follow_up_seconds: float = 10.0
    patience_seconds: float = 2.0
    let_me_interrupt: bool = True
    microphone: str = ""
    speaker: str = ""

    @classmethod
    def load(cls, path: Path = SETTINGS_FILE) -> Settings:
        """Reads settings.toml; anything missing keeps its default, anything wrong is explained."""
        settings = cls()
        if not path.exists():
            return settings
        try:
            values = tomllib.loads(path.read_text(encoding="utf-8"))
        except tomllib.TOMLDecodeError as mistake:
            raise ValueError(f"settings.toml has a mistake in it: {mistake}") from None
        known = {f.name: f for f in fields(cls)}
        for name, value in values.items():
            if name in _RETIRED:
                continue
            if name not in known:
                raise ValueError(f"settings.toml: I don't know the setting '{name}'.")
            wanted = type(getattr(settings, name))
            if wanted is float and isinstance(value, int) and not isinstance(value, bool):
                value = float(value)
            if type(value) is not wanted:
                example, found = json.dumps(getattr(settings, name)), json.dumps(value, default=str)
                raise ValueError(f"settings.toml: '{name}' should look like {example}, not {found}.")
            setattr(settings, name, value)
        return settings


def prepare() -> None:
    """The installed version keeps its settings with his memory, because the folder of a program can't be written to."""
    if INSTALLED and not SETTINGS_FILE.exists():
        HOME.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(PROJECT / "settings.toml", SETTINGS_FILE)


def save(name: str, value: str, path: Path = SETTINGS_FILE) -> None:
    """Changes one setting in the file, and leaves everything else in it alone."""
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    line = f"{name} = {json.dumps(value)}"
    changed, count = re.subn(rf"(?m)^{name}\s*=.*$", lambda _: line, text, count=1)
    path.write_text(changed if count else f"{line}\n{text}", encoding="utf-8")
