"""The very first start: the speech files are downloaded, a problem can be tried again, and nothing is downloaded twice."""

import asyncio
import hashlib
import threading
from types import SimpleNamespace

import numpy as np
import pytest
from test_brains import Web

from kuluchi import __main__ as start
from kuluchi import config, library, models
from kuluchi.library import File


@pytest.fixture
def web():
    web = Web()
    yield web
    web.close()


@pytest.fixture
def small(web, monkeypatch, tmp_path):
    """Two small files in the place of the real ones."""
    voice = np.arange(512, dtype=np.float32).tobytes()
    contents = {"stt/words.txt": b"hello " * 1000, "tts/voices/bm_one.bin": voice}
    asked = []

    def give(name: str):
        def answer(request):
            asked.append(name)
            return 200, contents[name]

        return answer

    for name in contents:
        web.answers[f"/{name}"] = give(name)
    files = {name: File(f"{web.url}/{name}", len(data), hashlib.sha256(data).hexdigest()) for name, data in contents.items()}
    monkeypatch.setattr(models, "FILES", files)
    return SimpleNamespace(folder=tmp_path / "models", asked=asked, web=web, contents=contents)


def test_everything_is_downloaded_once(small):
    heard = []
    assert models.missing(small.folder) == list(small.contents)
    models.download(heard.append, threading.Event(), small.folder)
    assert not models.missing(small.folder) and heard[-1] == 1 and heard == sorted(heard)
    assert np.load(small.folder / "tts/voices.npz")["bm_one"].shape == (2, 1, 256)
    models.download(heard.append, threading.Event(), small.folder)
    assert sorted(small.asked) == sorted(small.contents)


def test_a_damaged_file_is_downloaded_again(small):
    models.download(lambda _: None, threading.Event(), small.folder)
    (small.folder / "stt/words.txt").write_bytes(b"half")
    assert models.missing(small.folder) == ["stt/words.txt"]
    models.download(lambda _: None, threading.Event(), small.folder)
    assert (small.folder / "stt/words.txt").read_bytes() == small.contents["stt/words.txt"]


def test_a_changed_file_is_refused(small):
    small.web.answers["/stt/words.txt"] = lambda _: (200, b"HELLO " * 1000)
    with pytest.raises(library.LibraryProblem):
        models.download(lambda _: None, threading.Event(), small.folder)
    assert "stt/words.txt" in models.missing(small.folder)


def test_a_click_goes_on_after_a_problem(small, monkeypatch):
    monkeypatch.setattr(models, "missing", lambda folder=small.folder, real=models.missing: real(folder))
    monkeypatch.setattr(models, "download", lambda *a, real=models.download: real(*a, small.folder))
    good = small.web.answers["/stt/words.txt"]
    small.web.answers["/stt/words.txt"] = lambda _: (503, b"")
    shown = []

    def show(**news):
        shown.append(news)
        if again := news.get("try_again"):
            small.web.answers["/stt/words.txt"] = good
            again()

    mind = start.Mind(None, SimpleNamespace(show=show))
    asyncio.run(asyncio.wait_for(mind._get_ears_and_voice(), 20))
    assert [news["state"] for news in shown if "state" in news] == ["downloading", "problem", "downloading", "starting"]
    assert "Click on me" in next(news["problem"] for news in shown if news.get("state") == "problem")


def test_the_real_table():
    assert len(models.FILES) == 30 and 1.6e9 < sum(file.size for file in models.FILES.values()) < 1.7e9
    assert all(file.url.startswith("https://huggingface.co/") and len(file.fingerprint) == 64 for file in models.FILES.values())


def test_settings_of_the_installed_version(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "INSTALLED", True)
    monkeypatch.setattr(config, "HOME", tmp_path / "home")
    monkeypatch.setattr(config, "SETTINGS_FILE", tmp_path / "home" / "settings.toml")
    config.prepare()
    mine = config.SETTINGS_FILE
    assert config.Settings.load(mine).voice == "M3"
    config.save("voice", "F1", mine)
    config.prepare()  # what they changed stays
    assert config.Settings.load(mine).voice == "F1"


def test_an_older_settings_file_still_works(tmp_path):
    old = tmp_path / "settings.toml"
    old.write_text('voice = "M1"\nwake_sensitivity = 0.5\nbrain = "claude"\n', encoding="utf-8")
    assert config.Settings.load(old).brain == "claude"


def test_a_shortcut_with_the_chicken(monkeypatch, tmp_path):
    from win32com.client import Dispatch

    from kuluchi import shortcut

    monkeypatch.setattr(shortcut, "HOME", tmp_path)
    [made] = shortcut.make([tmp_path])
    link = Dispatch("WScript.Shell").CreateShortcut(str(made))
    assert link.TargetPath.lower().endswith("pythonw.exe") and link.Arguments == "-m kuluchi"
    assert link.WorkingDirectory == str(config.PROJECT) and link.IconLocation == f"{tmp_path / 'kuluchi.ico'},0"
    assert (tmp_path / "kuluchi.ico").stat().st_size > 5000
