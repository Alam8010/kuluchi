"""What Kuluchi sees: finding things on the screen by name, reading a page, and noticing what has changed.

Nothing here touches the PC. Where the things come from, and the mouse and
keyboard, are in screen.py.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from functools import cached_property
from typing import Any
from urllib.parse import urlsplit

from . import words

Box = tuple[int, int, int, int]  # left, top, right and bottom, in real pixels

# What can be used with the mouse or the keyboard. Everything else is only there to be read.
CONTROLS = {
    "button", "link", "text box", "drop-down list", "checkbox", "option", "menu item", "tab", "list item", "tree item", "slider", "number box",
}  # fmt: skip


@dataclass(frozen=True)
class Window:
    handle: int
    title: str
    app: str  # as a person would say it: "Google Chrome"
    process: str  # chrome.exe
    box: Box = (0, 0, 0, 0)


@dataclass(eq=False)
class Thing:
    """Something on the screen: a button, a link, a box to type in, a line of text."""

    kind: str  # one of CONTROLS, or "text", "heading", "picture", "group"
    name: str = ""
    box: Box = (0, 0, 0, 0)
    where: frozenset[str] = frozenset()  # what it is part of: page, main, search, dialog, menu, title bar
    value: str = ""  # what a box holds, or where a link leads
    hint: str = ""  # its tooltip
    id: str = ""  # what the programmers called it
    role: str = ""  # what kind of thing a web page says it is
    state: str = ""  # such as "ticked" or "open"
    near: str = ""  # the row it is in, or the heading above it
    shown: bool = True  # False if it has to be scrolled into view
    enabled: bool = True
    focused: bool = False  # what is typed goes here
    secret: bool = False  # a password box
    many_lines: bool = False
    opens: bool = False  # a menu or something else that folds out
    start: int = 0  # its place in Look.things; those from there up to `end` are inside it
    end: int = 0
    element: Any = field(default=None, repr=False)  # UI Automation's own object for it

    @cached_property
    def plain(self) -> str:
        return _plain(self.name)

    @property
    def label(self) -> str:
        return f'{"password box" if self.secret else self.kind} "{shorten(self.name or self.hint or "without a name", 90)}"'

    @property
    def folded(self) -> bool:
        """In a menu that isn't open. Some programs tell what is in there all the same."""
        return self.kind == "menu item" and not _size(self.box)

    def contains(self, other: Thing) -> bool:
        return self.start < other.start < self.end


@dataclass(eq=False)
class Look:
    """One look at the front window: everything in it, in reading order."""

    window: Window
    things: list[Thing]
    title: str = ""  # of the web page
    address: str = ""  # and where it is
    loading: bool = False

    @property
    def focus(self) -> Thing | None:
        """What the keyboard goes to."""
        return next((t for t in reversed(self.things) if t.focused), None)

    @property
    def place(self) -> str:
        """The website or the app, as a person would say it."""
        site = urlsplit(self.address).hostname if self.address.startswith("http") else ""
        return (site or self.window.app or self.window.title or "this window").removeprefix("www.")

    @property
    def heading(self) -> str:
        if self.address:
            return f'Page "{shorten(self.title, 120)}" at {shorten(self.address, 100)}'
        return f'Window "{shorten(self.window.title, 120)}" ({self.window.app})'

    def text(self, part: int = 1, about: str = "", limit: int = 4500) -> str:
        """What it says. Long pages come in parts, or only the lines `about` something."""
        lines = self._lines()
        if not lines:
            return f"{self.heading}\nNothing in it can be read. look_at_screen shows a picture of it."
        if about:
            wanted = _plain(about).split()
            hits = [i for i, line in enumerate(lines) if all(w in _plain(line) for w in wanted)]
            lines = [lines[i] for i in sorted({j for i in hits for j in (i - 1, i, i + 1) if 0 <= j < len(lines)})]
            if not hits:
                return f'{self.heading}\nIt says nothing about "{about}".'
        parts, size = [[]], 0
        for line in lines:
            if size + len(line) > limit and parts[-1]:
                parts.append([])
                size = 0
            parts[-1].append(line)
            size += len(line) + 1
        if part > len(parts):
            return f"{self.heading}\nThat was all; there are only {len(parts)} parts."
        more = f"\n(Part {part} of {len(parts)}.)" if len(parts) > 1 else ""
        return "\n".join([self.heading, *parts[part - 1]]) + more

    def _lines(self) -> list[str]:
        """The part that matters most comes first: a dialog, then the page itself, then what is around it."""
        things = [t for t in self.things if "page" in t.where] or [t for t in self.things if "title bar" not in t.where and not t.folded]
        first = [t for t in things if "dialog" in t.where]
        main = [t for t in things if "main" in t.where and "dialog" not in t.where]
        rest = [t for t in things if not {"main", "dialog"} & t.where]
        if not main:
            return read(first) + read(rest)
        boxes = [t for t in rest if t.kind == "text box"]
        around = read([t for t in rest if t.kind != "text box"])
        return read(first) + read(boxes) + read(main) + (["Around it:", *around] if around else [])


# ---- finding ----


def find(look: Look, name: str, kind: str = "anything") -> list[Thing]:
    """Everything that fits the name best. Things that come to the same, like two links to one page, count once.

    More than one, or none, means that somebody has to be asked.
    """
    usable = [t for t in look.things if "title bar" not in t.where and (_size(t.box) or "drop-down list" in t.where)]
    controls = [t for t in usable if t.kind in CONTROLS]
    if not _plain(name):  # a sign, such as "×"
        return _different([t for t in controls if t.name.strip() == name.strip() != ""])
    asked_for = [t for t in controls if t.kind == kind]
    if kind == "text box":
        groups = [asked_for]
    elif kind == "anything":
        groups = [controls, usable]
    else:
        groups = [asked_for, controls, usable]
    for wanted in dict.fromkeys((_plain(name), _without_kind(name))):
        for fits in (_same, _all_words):
            for group in groups if wanted else ():
                if found := [t for t in group if fits(wanted, t)]:
                    return _different(found)
    return []


def _same(wanted: str, thing: Thing) -> bool:
    return wanted in (thing.plain, _plain(thing.hint))


_NOT = set("not no dont never without cancel undo نہ نہیں مت بغیر منسوخ".split())


def _all_words(wanted: str, thing: Thing) -> bool:
    """ "Delete" may mean "Delete file", but never "Don't delete"."""
    asked, called = set(wanted.split()), set(f"{thing.plain} {_plain(thing.hint)}".split())
    return asked <= called and _NOT & called <= asked


def in_closed_menu(look: Look, name: str) -> Thing | None:
    """The menu that has to be opened first to get at the entry with this name."""
    entry = next((t for t in look.things if t.folded and any(w and _all_words(w, t) for w in (_plain(name), _without_kind(name)))), None)
    return next((t for t in reversed(look.things) if entry and t.contains(entry) and t.kind == "menu item" and not t.folded), None)


def similar(look: Look, name: str, kind: str = "anything") -> list[Thing]:
    """What they may have meant, if nothing fits."""
    controls = [t for t in look.things if t.kind in CONTROLS and t.name and "title bar" not in t.where]
    controls = [t for t in controls if t.kind == kind] or controls
    likely = {t.plain: t for t in reversed(controls)}
    best = sorted(likely.values(), key=lambda t: -words.likeness(name, t.name))
    return [t for t in best[:4] if words.likeness(name, t.name) > 0.5]


def _different(found: list[Thing]) -> list[Thing]:
    """Leaves out what is only another part of the same thing."""
    if in_menu := [t for t in found if "menu" in t.where]:
        found = in_menu  # an open menu lies over everything else
    elif in_page := [t for t in found if "page" in t.where]:
        found = in_page  # the browser's own buttons are only meant if the page has nothing by that name
    kept: list[Thing] = []
    for thing in found:
        if any(k.contains(thing) and thing.kind not in CONTROLS for k in kept):
            continue  # the words on a button
        kept = [k for k in kept if not k.contains(thing)]  # the list item around a link
        if not any(k.box == thing.box or k.kind == thing.kind == "link" and k.value and k.value == thing.value for k in kept):
            kept.append(thing)
    return kept


def tell_apart(things: list[Thing], window: Window) -> list[str]:
    """Describes things with the same name, so that a person can say which one they mean."""
    labels = []
    for thing in things:
        near = f'near "{shorten(thing.near, 70)}"' if thing.near else ""
        labels.append(", ".join(filter(None, (thing.label, near, _position(thing, window)))))
    return labels


def _position(thing: Thing, window: Window) -> str:
    left, top, right, bottom = window.box
    if not thing.shown:
        return "further down" if thing.box[1] >= bottom else "further up" if thing.box[3] <= top else "not in view"
    across = ((thing.box[0] + thing.box[2]) / 2 - left) / max(1, right - left)
    down = ((thing.box[1] + thing.box[3]) / 2 - top) / max(1, bottom - top)
    rows, columns = ("top", "middle", "bottom"), ("left", "centre", "right")
    return f"{rows[min(2, max(0, int(down * 3)))]} {columns[min(2, max(0, int(across * 3)))]}"


def put_near(things: list[Thing]) -> None:
    """Notes for each thing which row it is in, or which heading it is under."""
    heading, rows, in_page = "", [], False
    for i, thing in enumerate(things):
        rows = [r for r in rows if i < r.end]
        if in_page != ("page" in thing.where):  # the browser's own buttons have nothing to do with the page
            heading, in_page = "", not in_page
        if thing.kind == "heading":
            heading = thing.name
        elif thing.role == "dialog":
            heading = thing.name  # what comes before a dialog has nothing to do with it
        row = next((r for r in reversed(rows) if r is not thing), None)
        said = row and (row.name or next((t.name for t in things[row.start + 1 : row.end] if t.name), ""))
        thing.near = said if said and _plain(said) != thing.plain else "" if thing.name == heading else heading
        if thing.kind == "list item" or thing.role == "row":
            rows.append(thing)


# ---- reading ----


def read(things: list[Thing], in_short: bool = False) -> list[str]:
    """What the things say, a line each, without repeating what was already said by something around them.

    Links within a text stay there, in [brackets]. With `in_short`, only the end of a long text that somebody is writing.
    """
    lines: list[str] = []
    said: list[tuple[Thing, str]] = []
    times: Counter[tuple[str, str]] = Counter()
    last: Thing | None = None  # the text or link at the end of the last line
    only_link = False  # ... which so far consists of nothing else
    cell: Thing | None = None  # the part of a table that the last line ends with
    told: set[int] = set()  # links that were part of a list item
    before = ""  # the letters of the thing before
    for i, thing in enumerate(things):
        said = [(t, letters) for t, letters in said if thing.start < t.end]
        letters = _letters(thing)
        if thing.kind in {"picture", "group"} or not letters and thing.kind != "text box" or thing.start in told:
            continue
        if thing.kind in {"text", "heading"} and (letters == before or any(letters in around for _, around in said)):
            continue
        before, name = letters, shorten(_tidy(thing.name), 700)
        if thing.kind == "list item":
            inside = [t for t in things[i + 1 : i + thing.end - thing.start] if t.start < thing.end and t.kind in CONTROLS and t.plain]
            name, links = _with_links(name, inside)
            told |= links
            if not links and _is_said_by(inside, letters):
                continue
            if cell and lines and thing.role in _CELLS and thing.box[1] == cell.box[1]:
                lines[-1] = f"{lines[-1]} | {name}"
                said.append((thing, letters))
                cell = thing
                continue
        elif thing.kind == "heading" and _is_said_by([t for t in things[i + 1 : i + 6] if t.start < thing.end and t.kind in CONTROLS], letters):
            continue
        if thing.kind in {"text", "link"}:
            goes_on = last and last.where == thing.where and last.near == thing.near and _same_line(last, thing)
            if goes_on and not (only_link and thing.kind == "link"):
                line = _in_brackets(_tidy(last.name)) if only_link else lines[-1]
                lines[-1] = _tidy(f"{line} {name if thing.kind == 'text' else _in_brackets(name)}")
                only_link = False
            else:
                lines.append(name if thing.kind == "text" else _line(thing, name, in_short))
                only_link = thing.kind == "link"
            last = thing
            if thing.kind == "link":
                said.append((thing, letters))
            continue
        if last and lines[-1] == name:  # the label in front of a box
            lines.pop()
        last = None
        said.append((thing, letters if thing.kind != "text box" else letters + _plain(thing.value).replace(" ", "")))
        times[thing.kind, letters] += 1
        if thing.kind == "button" and times[thing.kind, letters] > 2:
            continue  # "More options", next to everything
        lines.append(_line(thing, name, in_short))
        cell = thing if thing.role in _CELLS else None
    return lines


def _line(thing: Thing, name: str, in_short: bool) -> str:
    if thing.kind == "heading":
        return f"# {name}"
    if thing.kind == "list item":
        return f"- {name}{f' ({thing.state})' if thing.state else ''}"
    notes = [thing.state] if thing.state else []
    if not thing.enabled:
        notes.append("greyed out")
    if thing.kind in {"text box", "drop-down list", "number box", "slider"} and thing.value and not thing.secret:
        holds = _tidy(thing.value)
        holds = f"…{holds[-200:]}" if in_short and len(holds) > 200 else shorten(holds, 3000 if thing.many_lines else 200)
        notes.append(f'holds "{holds}"')
    kind = "password box" if thing.secret else thing.kind
    return f"{kind}: {name or _tidy(thing.hint) or 'without a name'}{f' ({", ".join(notes)})' if notes else ''}"


_CELLS = {"cell", "gridcell", "columnheader", "rowheader"}


def _is_said_by(controls: list[Thing], letters: str) -> bool:
    """A heading that is a link, or a list item with little more than that in it. Its own name may have the words in a wrong order."""
    left = Counter(letters)
    for control in controls:
        left -= Counter(_letters(control))
    return bool(controls) and left.total() < 3 + 0.3 * len(letters)


def _with_links(text: str, inside: list[Thing]) -> tuple[str, set[int]]:
    """Marks the links in a list item: "[Moth Smoke] by Mohsin Hamid". Says which ones it has found."""
    links = [t for t in inside if t.kind == "link"]
    names = [_tidy(t.name) for t in links]
    if not links or not all(name in text for name in names):
        return text, set()
    done = ""
    for name in names:
        before, found, after = text.partition(name)
        done, text = f"{done}{before}{_in_brackets(name) if found else ''}", after if found else text
    return done + text, {t.start for t in links}


def _in_brackets(name: str) -> str:
    return name if name.startswith("[") else f"[{name}]"


def _same_line(one: Thing, other: Thing) -> bool:
    """Pieces of one paragraph: a page is cut up wherever there is a link, or a word is bold."""
    height = min(40, max(1, one.box[3] - one.box[1]))
    gap = height * (0.8 if "link" in {one.kind, other.kind} else 0.3)
    return other.start - one.start < 12 and other.box[1] < one.box[3] + gap and other.box[3] > one.box[1]


# ---- noticing ----

NO_CHANGE = "Nothing on the screen seems to have changed. (If it may only be slow, read_screen looks again.)"


def changes(before: Look, after: Look) -> str:
    """What is different now. That tells whether a step has worked."""
    notes = []
    if after.loading:
        notes.append("The page is still loading.")
    if after.window.handle != before.window.handle:
        return "\n".join([*notes, "Another window is in front now.", after.text(limit=3000)])
    if after.address.split("#")[0] != before.address.split("#")[0]:
        return "\n".join([*notes, after.text()])
    known = Counter(_fingerprint(t) for t in before.things if not t.folded)
    new = []
    for t in after.things:
        if t.folded:
            continue
        if known[_fingerprint(t)] > 0:
            known[_fingerprint(t)] -= 1
        elif (t.name or t.value) and "title bar" not in t.where:
            new.append(t)
    if len(new) > 15 and len(new) > 0.4 * len(after.things):
        return "\n".join([*notes, after.text()])
    if after.heading != before.heading:
        notes.append(f"Now it is: {after.heading}")
    if after.address:  # the browser's tabs and buttons change all the time, and only matter if nothing else has changed
        new = [t for t in new if {"page", "menu", "dialog"} & t.where] or [t for t in new if t.kind not in {"tab", "text box", "text"}]
    if lines := read(new, in_short=True):
        notes.append("New on the screen:")
        while sum(map(len, lines)) > 2000:
            lines.pop()
        notes += lines
    if not notes:
        gone = [t for t in before.things if t.kind in CONTROLS and t.name and not t.folded and known[_fingerprint(t)] > 0]
        if gone:
            notes.append(f"Gone from the screen: {', '.join(t.label for t in gone[:5])}.")
        elif (after.focus and after.focus.start) != (before.focus and before.focus.start):
            notes.append(f"The cursor is now in: {after.focus.label}." if after.focus else "Nothing is selected now.")
        elif _where_things_are(before) != _where_things_are(after):
            notes.append("The page has moved.")
        else:
            notes.append(NO_CHANGE)
    return "\n".join(notes)


def much_the_same(one: Look, other: Look) -> bool:
    """True while nothing important happens. A clock or an advert may well go on changing."""
    if (one.window.handle, one.address, one.title, one.loading) != (other.window.handle, other.address, other.title, other.loading):
        return False
    return abs(len(one.things) - len(other.things)) <= 3 + 0.04 * len(one.things)


def _fingerprint(thing: Thing) -> tuple[str, str, str, str, bool]:
    value = thing.value if thing.kind != "link" else ""
    return thing.kind, thing.plain, value, thing.state, thing.enabled


def _where_things_are(look: Look) -> list[tuple[str, int]]:
    return [(t.plain, t.box[1]) for t in look.things if t.name and t.shown]


# ---- helpers ----


def _letters(thing: Thing) -> str:
    return thing.plain.replace(" ", "") or (thing.name.strip() if thing.kind == "button" else "")  # "×"


def _plain(name: str) -> str:
    return words.plain(re.sub(r"\((?:Ctrl|Alt|Shift|Win|F\d)[^)]*\)", "", name))  # "Refresh (Ctrl+R)"


def _without_kind(name: str) -> str:
    """People say "the search button" when it's called "Search"."""
    bare = re.sub(r"\b(?:the|button|link|box|field|bar|tab|icon|menu|item|option|checkbox|tick|text|بٹن|لنک|خانہ)\b", " ", _plain(name))
    return " ".join(bare.split())


def _size(box: Box) -> int:
    return max(0, box[2] - box[0]) * max(0, box[3] - box[1])


def _tidy(text: str) -> str:
    text = re.sub(r"\[Highlight (?:start|end)\]", "", text)  # Google's own marks
    return re.sub(r"\s+([.,;:!?،۔؟])", r"\1", " ".join(text.split()))


def shorten(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"
