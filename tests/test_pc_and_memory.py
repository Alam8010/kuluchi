"""The safety rules, reminders and notes. Nothing on the PC is opened or changed."""

import time
from datetime import datetime, timedelta

import pytest

from kuluchi import config, pc
from kuluchi.memory import Lines, Reminders
from kuluchi.approval import NeedsYes, Sorry
from kuluchi.pc import PC, tools_for
from tests.desk import Desk


@pytest.fixture
def mine(tmp_path, monkeypatch):
    """A PC that writes down what it would have done."""
    done = []
    monkeypatch.setattr(pc.subprocess, "run", lambda command, **_: done.append(command))
    monkeypatch.setattr(pc.subprocess, "Popen", lambda command, **_: done.append(command))
    monkeypatch.setattr(pc.os, "startfile", lambda target: done.append(str(target)))
    monkeypatch.setattr(pc, "go_to_sleep", lambda: done.append("sleep"))
    monkeypatch.setattr(pc.Approval, "SECOND_THOUGHTS", 0.1)
    computer = PC(data=tmp_path)
    computer.screen = Desk(computer.brake)
    computer.done = done
    return computer


# ---- the spoken yes ----


def test_shutting_down_needs_a_spoken_yes(mine):
    with pytest.raises(NeedsYes):
        mine.power("shut down")
    with pytest.raises(NeedsYes):  # Claude asking again by himself doesn't help
        mine.power("shut down")
    assert not mine.done
    mine.approval.heard("Yes, go ahead.")
    mine.power("shut down")
    assert not mine.done  # there is still time to call it off
    time.sleep(0.3)
    assert mine.done == [["shutdown", "/s", "/t", "0"]]
    with pytest.raises(NeedsYes):  # one yes is good for one time
        mine.power("shut down")


@pytest.mark.parametrize("second_thought", ["No, wait!", "Stop.", "Cancel that.", "Actually, don't."])
def test_a_restart_can_be_called_off(mine, second_thought):
    with pytest.raises(NeedsYes):
        mine.power("restart")
    mine.approval.heard("Yes.")
    mine.power("restart")
    assert mine.approval.heard(second_thought)
    time.sleep(0.3)
    assert not mine.done
    assert not mine.approval.heard(second_thought)  # nothing left to call off


@pytest.mark.parametrize("answer", ["No.", "Not now.", "What time is it?", "Yes, but wait.", "Okay, what's the time?", ""])
def test_anything_but_a_clear_yes_is_a_no(mine, answer):
    with pytest.raises(NeedsYes):
        mine.power("restart")
    mine.approval.heard(answer)
    mine.approval.heard("Yes.")  # too late: that yes was about something else
    with pytest.raises(NeedsYes):
        mine.power("restart")
    assert not mine.done


@pytest.mark.parametrize("pardon", ["What?", "Sorry?", "Sorry, what was that?", "Yes?", "جی؟", "کیا کہا"])
def test_he_may_be_asked_to_say_it_again(mine, pardon):
    with pytest.raises(NeedsYes):
        mine.power("restart")
    mine.approval.heard(pardon)
    with pytest.raises(NeedsYes):  # that was no yes
        mine.power("restart")
    mine.approval.heard(pardon)
    mine.approval.heard("Yes.")
    mine.power("restart")
    assert mine.approval.call_off()


def test_a_yes_covers_only_what_was_asked(mine):
    with pytest.raises(NeedsYes):
        mine.power("sleep")
    mine.approval.heard("Yes.")
    with pytest.raises(NeedsYes):
        mine.power("shut down")
    assert not mine.done


def test_a_yes_said_before_being_asked_does_not_count(mine):
    mine.approval.heard("Yes.")
    with pytest.raises(NeedsYes):
        mine.power("shut down")


# ---- opening things ----


def test_documents_open_but_programs_need_a_yes(mine, tmp_path):
    letter, program = tmp_path / "letter.txt", tmp_path / "setup.exe"
    letter.write_text("hello")
    program.write_text("")
    mine.open_file(str(letter))
    assert mine.done == [str(letter)]
    for name in ("setup.exe", "run.bat", "macro.xlsm", "page.html", "link.lnk", "noending"):
        (tmp_path / name).write_text("")
        with pytest.raises(NeedsYes):
            mine.open_file(str(tmp_path / name))
    assert len(mine.done) == 1


@pytest.mark.parametrize("path", ["letter.txt", r"\\server\share\x.txt", r"C:\there\is\nothing\here.txt"])
def test_vague_or_faraway_paths_are_refused(mine, path):
    with pytest.raises(Sorry):
        mine.open_file(path)
    assert not mine.done


@pytest.mark.parametrize(
    ("asked", "opened"),
    [
        ("youtube.com", "https://youtube.com"),
        ("https://example.com/a?b=1", "https://example.com/a?b=1"),
        ("best biryani in Lahore", "https://www.google.com/search?q=best+biryani+in+Lahore"),
    ],
)
def test_browser(mine, asked, opened):
    mine.open_in_browser(asked)
    assert mine.done == [opened]


@pytest.mark.parametrize("address", ["file:///C:/Windows", "javascript:alert(1)", r"C:\Windows\notepad.exe", "ms-settings:x"])
def test_only_web_addresses_go_to_the_browser(mine, address):
    with pytest.raises(Sorry):
        mine.open_in_browser(address)
    assert not mine.done


def test_every_tool_is_described(mine):
    tools = tools_for(mine)
    assert len(tools) == 30
    for tool in tools:
        assert tool.description
        assert tool.input_schema["type"] == "object"


# ---- reminders ----

NOON = datetime(2026, 12, 25, 12, 0)  # a Friday


def test_a_reminder_comes_once_and_survives_a_restart(tmp_path):
    Reminders(tmp_path / "r.json").add("call the bank", NOON)
    reminders = Reminders(tmp_path / "r.json")
    assert not reminders.take_due(NOON - timedelta(seconds=1))
    assert [r.about for r in reminders.take_due(NOON)] == ["call the bank"]
    assert not reminders.take_due(NOON + timedelta(days=1))
    assert not Reminders(tmp_path / "r.json").all()


@pytest.mark.parametrize(("repeat", "following"), [("daily", 26), ("weekdays", 28), ("weekly", 32)])
def test_repeating_reminders(tmp_path, repeat, following):
    reminders = Reminders(tmp_path / "r.json")
    reminders.add("stretch", NOON, repeat)
    assert [r.due for r in reminders.take_due(NOON)] == [NOON]
    assert reminders.all()[0].due == NOON + timedelta(days=following - 25)


def test_a_missed_repeating_reminder_comes_once(tmp_path):
    reminders = Reminders(tmp_path / "r.json")
    reminders.add("stretch", NOON, "daily")
    later = NOON + timedelta(days=5, hours=1)
    assert len(reminders.take_due(later)) == 1
    assert reminders.all()[0].due > later


def test_reminders_in_the_past_are_refused(mine):
    with pytest.raises(Sorry):
        mine.remind_me("wake up", at="2020-01-01T08:00")
    with pytest.raises(Sorry):
        mine.remind_me("wake up")
    assert "[1] tea" in mine.remind_me("tea", in_minutes=5)
    assert "tea" in mine.cancel_reminder(1)


# ---- notes, memory and settings ----


def test_notes_and_facts(tmp_path):
    lines = Lines(tmp_path / "x" / "facts.md")
    lines.add("Their name is Sam")
    lines.add("Likes\nstrong tea ☕")
    assert lines.all() == ["Their name is Sam", "Likes strong tea ☕"]
    assert lines.remove("strong TEA") == ["Likes strong tea ☕"]
    assert lines.remove("") == []
    assert lines.all() == ["Their name is Sam"]


def test_deleting_a_note_needs_a_yes(mine):
    mine.take_note("the gate code is on the fridge")
    with pytest.raises(NeedsYes, match="gate code"):
        mine.delete_note("gate")
    mine.approval.heard("Yes please.")
    mine.delete_note("gate")
    assert not mine.notes.all()


def test_settings(tmp_path):
    file = tmp_path / "settings.toml"
    file.write_text('# his voice\nvoice = "M3"\nfollow_up_seconds = 5\n', encoding="utf-8")
    config.save("voice", "F1", file)
    assert file.read_text(encoding="utf-8").startswith('# his voice\nvoice = "F1"\n')
    settings = config.Settings.load(file)
    assert (settings.voice, settings.follow_up_seconds) == ("F1", 5.0)
    for wrong in ("volume = 3", "voice = 3", "let_me_interrupt = 1"):
        file.write_text(wrong, encoding="utf-8")
        with pytest.raises(ValueError, match="settings.toml"):
            config.Settings.load(file)


def test_the_settings_file_that_comes_with_kuluchi():
    assert config.Settings.load() is not None
