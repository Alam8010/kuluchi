"""Keeps sign-ins and keys in files that only your own Windows account can read: Windows itself encrypts them."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import win32crypt

log = logging.getLogger("kuluchi.kept")


def load(path: Path) -> dict[str, Any]:
    try:
        return json.loads(win32crypt.CryptUnprotectData(path.read_bytes(), None, None, None, 0)[1])
    except FileNotFoundError:
        return {}
    except Exception:  # damaged, or from another PC or user
        log.warning("the kept sign-in %s can't be read; a new one is needed", path.name)
        return {}


def save(path: Path, data: dict[str, Any]) -> None:
    secret = win32crypt.CryptProtectData(json.dumps(data).encode(), "Kuluchi", None, None, None, 0)
    path.parent.mkdir(parents=True, exist_ok=True)
    fresh = path.with_suffix(".new")
    fresh.write_bytes(secret)
    fresh.replace(path)
