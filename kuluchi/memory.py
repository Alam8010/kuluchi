"""What Kuluchi keeps between conversations: facts about you, notes and reminders.

These are plain files under ~/.kuluchi/data that you can open, edit or delete.
"""

from __future__ import annotations

import json
import threading
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path

from .config import DATA


class Lines:
    """A text file with one item per line: the facts, or the notes."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()

    def all(self) -> list[str]:
        if not self.path.exists():
            return []
        lines = self.path.read_text(encoding="utf-8").splitlines()
        return [line.removeprefix("- ").strip() for line in lines if line.strip()]

    def add(self, item: str) -> None:
        with self._lock:
            self._save([*self.all(), " ".join(item.split())])

    def remove(self, words: str) -> list[str]:
        """Removes the items that contain all of these words, and returns them."""
        wanted = words.lower().split()
        with self._lock:
            items = self.all()
            gone = [i for i in items if wanted and all(w in i.lower() for w in wanted)]
            if gone:
                self._save([i for i in items if i not in gone])
            return gone

    def _save(self, items: list[str]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        _write(self.path, "".join(f"- {item}\n" for item in items))


@dataclass
class Reminder:
    id: int
    about: str
    due: datetime
    repeat: str = ""  # "", "daily", "weekdays" or "weekly"

    def __str__(self) -> str:
        repeat = {"daily": ", every day", "weekdays": ", on weekdays", "weekly": ", every week"}.get(self.repeat, "")
        return f"[{self.id}] {self.about}: {self.due:%A %d %B, %I:%M %p}{repeat}"


class Reminders:
    def __init__(self, path: Path = DATA / "reminders.json") -> None:
        self._path = path
        self._lock = threading.Lock()
        self._items: list[Reminder] = []
        if path.exists():
            for item in json.loads(path.read_text(encoding="utf-8")):
                self._items.append(Reminder(**{**item, "due": datetime.fromisoformat(item["due"])}))

    def all(self) -> list[Reminder]:
        with self._lock:
            return sorted(self._items, key=lambda r: r.due)

    def add(self, about: str, due: datetime, repeat: str = "") -> Reminder:
        with self._lock:
            reminder = Reminder(max((r.id for r in self._items), default=0) + 1, about, due, repeat)
            self._items.append(reminder)
            self._save()
            return reminder

    def cancel(self, id: int) -> Reminder | None:
        with self._lock:
            found = next((r for r in self._items if r.id == id), None)
            if found:
                self._items.remove(found)
                self._save()
            return found

    def take_due(self, now: datetime) -> list[Reminder]:
        """The reminders whose time has come. Repeating ones move on to their next time."""
        with self._lock:
            due = [Reminder(**asdict(r)) for r in self._items if r.due <= now]
            if due:
                self._items = [r for r in self._items if r.due > now or self._move_on(r, now)]
                self._save()
            return due

    @staticmethod
    def _move_on(reminder: Reminder, now: datetime) -> bool:
        if not reminder.repeat:
            return False
        while reminder.due <= now or (reminder.repeat == "weekdays" and reminder.due.weekday() > 4):
            reminder.due += timedelta(days=7 if reminder.repeat == "weekly" else 1)
        return True

    def _save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        items = [{**asdict(r), "due": r.due.isoformat()} for r in self._items]
        _write(self._path, json.dumps(items, indent=2, ensure_ascii=False))


def _write(path: Path, text: str) -> None:
    """Writes to one side first, so a crash can't leave half a file."""
    temporary = path.with_suffix(".tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)
