"""The models that can run on this PC: which there are, downloading them, and deleting them again.

They come from Hugging Face, and the program that runs them (llama.cpp's) from
GitHub. Every file is pinned to one version and has to have the right
fingerprint, so nothing else can slip in. A download that was stopped goes on
where it left off.
"""

from __future__ import annotations

import hashlib
import logging
import shutil
import threading
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import httpx2

from .config import LOCAL

log = logging.getLogger("kuluchi.library")

MODELS, ENGINE = LOCAL / "models", LOCAL / "engine"
PROGRAM = ENGINE / "llama-server.exe"
SPARE = 1_000_000_000  # so many bytes should stay free on the disk


class LibraryProblem(Exception):
    """Something the person should read; it is shown next to the model."""


class Cancelled(Exception):
    """They pressed Cancel. What has arrived so far is kept, for next time."""


@dataclass(frozen=True)
class File:
    url: str
    size: int  # in bytes
    fingerprint: str  # SHA-256


@dataclass(frozen=True)
class Model:
    id: str
    name: str
    about: str
    needs: int  # GB of free memory, to be comfortable
    file: File

    @property
    def path(self) -> Path:
        return MODELS / self.file.url.rpartition("/")[2]

    @property
    def is_here(self) -> bool:
        return self.path.exists()


def _on_hugging_face(repository: str, commit: str, file: str) -> str:
    return f"https://huggingface.co/{repository}/resolve/{commit}/{file}"


# All four are free (Apache 2.0 licence), can use tools, and know both of Kuluchi's languages.
CATALOGUE = (
    Model(
        "gemma-4-e2b", "Gemma 4 E2B", "By Google. The best choice for most laptops.", 3,
        File(
            _on_hugging_face("ggml-org/gemma-4-E2B-it-GGUF", "2a8538c2e2d4687953a86c422c7c623cfd022880", "gemma-4-E2B-it-Q4_0.gguf"),
            2841481184, "8e30dff3ac4c8434c49a7036fa15564bdbb6044e42bf04550bf1a096ad7e6a52",
        ),
    ),
    Model(
        "qwen-3.5-0.8b", "Qwen 3.5 0.8B", "By Alibaba. Small and quick, but makes more mistakes.", 1,
        File(
            _on_hugging_face("ggml-org/Qwen3.5-0.8B-GGUF", "1c0b5292de5ccd62235595d1557c0d70d46c3d9d", "Qwen3.5-0.8B-Q8_0.gguf"),
            833590240, "49738991d8d1441056f9048043a518bf61ff8c83bb51eed9b621358f7797da30",
        ),
    ),
    Model(
        "qwen-3.5-4b", "Qwen 3.5 4B", "By Alibaba. Cleverer, but slower to answer.", 4,
        File(
            _on_hugging_face("ggml-org/Qwen3.5-4B-GGUF", "8d43d974efc48399cb58957ad49c8b26bf5a109c", "Qwen3.5-4B-Q4_K_M.gguf"),
            3032091584, "217002fa8008ef4fc6d548353a3aebef055a96e6ff8e0e2c0953ef8254a89c14",
        ),
    ),
    Model(
        "gemma-4-e4b", "Gemma 4 E4B", "By Google. The cleverest here, for PCs with plenty of memory.", 6,
        File(
            _on_hugging_face("ggml-org/gemma-4-E4B-it-GGUF", "8903cb408c7df39cde2ed15fac397e6d7be92951", "gemma-4-E4B-it-Q4_0.gguf"),
            4590807392, "a555b900214b477d8880e7832e0b8925e139b0159640036b09fe472b6f2097f2",
        ),
    ),
)  # fmt: skip

ENGINE_FILE = File(
    "https://github.com/ggml-org/llama.cpp/releases/download/b13806/llama-b13806-bin-win-vulkan-x64.zip",
    31227278, "cad0fecb890914a5e32cf04291d42978d59bf6d82bf71a3013f842336313378e",
)  # fmt: skip


def find(id: str) -> Model | None:
    return next((model for model in CATALOGUE if model.id == id), None)


def download(model: Model, progress: Callable[[float], None], cancelled: threading.Event) -> None:
    """Gets a model, and the program that runs it if that isn't here yet. `progress` hears how much has arrived, from 0 to 1."""
    engine = 0 if PROGRAM.exists() else ENGINE_FILE.size
    total = model.file.size + engine
    try:
        if engine:
            zipped = LOCAL / "engine.zip"
            _get(ENGINE_FILE, zipped, lambda arrived: progress(arrived / total), cancelled)
            _unpack(zipped)
        _get(model.file, model.path, lambda arrived: progress((engine + arrived) / total), cancelled)
    except httpx2.HTTPError as error:
        log.warning("a download stopped: %r", error)
        raise LibraryProblem("The download stopped. Check the internet connection, then press Download to go on.") from error
    except OSError as error:
        log.exception("couldn't save a download")
        raise LibraryProblem(f"The download couldn't be saved: {error.strerror or error}") from error


def fetch(file: File, target: Path, progress: Callable[[float], None], cancelled: threading.Event) -> None:
    """Gets a single file that isn't a model."""
    try:
        _get(file, target, lambda arrived: progress(arrived / file.size), cancelled)
    except httpx2.HTTPError as error:
        log.warning("a download stopped: %r", error)
        raise LibraryProblem("The download stopped. Check the internet connection, then try again to go on.") from error
    except OSError as error:
        log.exception("couldn't save a download")
        raise LibraryProblem(f"The download couldn't be saved: {error.strerror or error}") from error


def delete(model: Model) -> None:
    for path in (model.path, _unfinished(model.path)):
        try:
            path.unlink(missing_ok=True)
        except PermissionError:
            raise LibraryProblem("It is still being used. Try again in a moment.") from None


def _unfinished(path: Path) -> Path:
    return path.with_name(path.name + ".part")


def _get(file: File, target: Path, arrived: Callable[[int], None], cancelled: threading.Event) -> None:
    if target.exists():
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    unfinished, fingerprint = _unfinished(target), hashlib.sha256()
    have = unfinished.stat().st_size if unfinished.exists() else 0
    if shutil.disk_usage(target.parent).free < file.size - have + SPARE:
        raise LibraryProblem(f"There isn't enough room on the disk. This needs {(file.size - have + SPARE) / 1e9:.0f} GB.")
    with unfinished.open("ab") as out:
        if 0 < have <= file.size:
            with unfinished.open("rb") as old:
                while block := old.read(1 << 22):
                    fingerprint.update(block)
                    _stop_if(cancelled)
        elif have:
            out.truncate(have := 0)
        if have < file.size:
            headers = {"Range": f"bytes={have}-"} if have else {}
            with httpx2.stream("GET", file.url, headers=headers, follow_redirects=True, timeout=30) as reply:
                reply.raise_for_status()
                if have and reply.status_code != 206:  # it sends everything from the start again
                    out.truncate(have := 0)
                    fingerprint = hashlib.sha256()
                for block in reply.iter_raw(1 << 20):
                    _stop_if(cancelled)
                    out.write(block)
                    fingerprint.update(block)
                    have += len(block)
                    arrived(have)
    if fingerprint.hexdigest() != file.fingerprint:
        if have >= file.size:  # complete but wrong: going on would never make it right
            unfinished.unlink()
        raise LibraryProblem("The download didn't arrive in one piece. Press Download to try again.")
    unfinished.replace(target)


def _stop_if(cancelled: threading.Event) -> None:
    if cancelled.is_set():
        raise Cancelled


def _unpack(zipped: Path) -> None:
    """Into a folder of its own first, so that a half unpacked program never looks like a finished one."""
    fresh = ENGINE.with_name("engine.new")
    shutil.rmtree(fresh, ignore_errors=True)
    with zipfile.ZipFile(zipped) as archive:
        archive.extractall(fresh)
    shutil.rmtree(ENGINE, ignore_errors=True)
    fresh.replace(ENGINE)
    zipped.unlink()
