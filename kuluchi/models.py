"""The speech files that Kuluchi needs (about 1.7 GB, one time only).

Everything here runs on your PC. The files come from Hugging Face. Each one is
pinned to one version and has to have the right fingerprint, so a later change
to one of those pages can't change your Kuluchi. A download that was stopped
goes on where it left off.

Run on its own with:  python -m kuluchi.models
"""

from __future__ import annotations

import shutil
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from . import library
from .config import MODELS
from .library import File

_PARAKEET = "istupakov/parakeet-tdt-0.6b-v2-onnx/resolve/13288b36e8b7a7e90d46f10cae60d9c5ec7b1d45"
_GIGAAM = "umairmukati/urdu-gigaam/resolve/a598e92814dbdcf272ac79bc0c6ef23eb3c2d0bf"
_SUPERTONIC = "Supertone/supertonic-3/resolve/3cadd1ee6394adea1bd021217a0e650ede09a323"
_KOKORO = "onnx-community/Kokoro-82M-v1.0-ONNX/resolve/1939ad2a8e416c0acfeecc08a694d14ef25f2231"
_TURN = "pipecat-ai/smart-turn-v3/resolve/f766f81d3cfdf7737ac64aad813d91bbfd56bf93"
_VAD = "istupakov/silero-vad-onnx/resolve/4eb445749f1adca3812a6a971e870c7d344d733d"

# (where it is on Hugging Face, the file there, where it goes under models/, its size, its fingerprint)
_TABLE = (
    # Speech to text: NVIDIA Parakeet TDT 0.6B v2 (English)
    (_PARAKEET, "encoder-model.int8.onnx", "stt/encoder-model.int8.onnx", 636386400, "4aa078000b297e76b2620d1d07becfb1fd612971845fd3e27fcca35e9114d89d"),
    (_PARAKEET, "decoder_joint-model.int8.onnx", "stt/decoder_joint-model.int8.onnx", 9716793, "097d6c656ab40d266b8030c369a4d836934cb7f3aaea7b8827a37784a1b6ee19"),
    (_PARAKEET, "nemo128.onnx", "stt/nemo128.onnx", 138778, "52a876971ab68a567d3654ae5790234601146ca2808381204e00fdc5b99a3c07"),
    (_PARAKEET, "vocab.txt", "stt/vocab.txt", 9384, "ec182b70dd42113aff6c5372c75cac58c952443eb22322f57bbd7f53977d497d"),
    (_PARAKEET, "config.json", "stt/config.json", 221, "eaab520009b972fb278a2ecdadb80661031aac7d14cda8b23b6a89eefe1ddd1c"),
    # Speech to text: GigaAM Urdu
    (_GIGAAM, "urdu-gigaam-Q8_0.gguf", "stt-urdu/urdu-gigaam.gguf", 271973120, "eb125d0f3f858ade1ab5b3583e67126d979608b52d4d8481f3e436ee8282e45d"),
    # Text to speech, in English and Urdu: Supertonic 3
    (_SUPERTONIC, "onnx/duration_predictor.onnx", "supertonic/onnx/duration_predictor.onnx", 3700147, "c3eb91414d5ff8a7a239b7fe9e34e7e2bf8a8140d8375ffb14718b1c639325db"),
    (_SUPERTONIC, "onnx/text_encoder.onnx", "supertonic/onnx/text_encoder.onnx", 36416150, "c7befd5ea8c3119769e8a6c1486c4edc6a3bc8365c67621c881bbb774b9902ff"),
    (_SUPERTONIC, "onnx/vector_estimator.onnx", "supertonic/onnx/vector_estimator.onnx", 256534781, "883ac868ea0275ef0e991524dc64f16b3c0376efd7c320af6b53f5b780d7c61c"),
    (_SUPERTONIC, "onnx/vocoder.onnx", "supertonic/onnx/vocoder.onnx", 101424195, "085de76dd8e8d5836d6ca66826601f615939218f90e519f70ee8a36ed2a4c4ba"),
    (_SUPERTONIC, "onnx/tts.json", "supertonic/onnx/tts.json", 8253, "42078d3aef1cd43ab43021f3c54f47d2d75ceb4e75f627f118890128b06a0d09"),
    (_SUPERTONIC, "onnx/unicode_indexer.json", "supertonic/onnx/unicode_indexer.json", 277676, "9bf7346e43883a81f8645c81224f786d43c5b57f3641f6e7671a7d6c493cb24f"),
    (_SUPERTONIC, "voice_styles/M1.json", "supertonic/voice_styles/M1.json", 291748, "e35604687f5d23694b8e91593a93eec0e4eca6c0b02bb8ed69139ab2ea6b0a5b"),
    (_SUPERTONIC, "voice_styles/M2.json", "supertonic/voice_styles/M2.json", 292055, "b76cbf62bac707c710cf0ae5aba5e31eea1a6339a9734bfae33ab98499534a50"),
    (_SUPERTONIC, "voice_styles/M3.json", "supertonic/voice_styles/M3.json", 290198, "ea1ac35ccb91b0d7ecad533a2fbd0eec10c91513d8951e3b25fbba99954e159b"),
    (_SUPERTONIC, "voice_styles/M4.json", "supertonic/voice_styles/M4.json", 291522, "ca8eefad4fcd989c9379032ff3e50738adc547eeb5e221b82593a6d7b3bac303"),
    (_SUPERTONIC, "voice_styles/M5.json", "supertonic/voice_styles/M5.json", 291469, "dd22b92740314321f8ae11c5e87f8dd60d060f15dd3a632b5adf77f471f77af2"),
    (_SUPERTONIC, "voice_styles/F1.json", "supertonic/voice_styles/F1.json", 292046, "bbdec6ee00231c2c742ad05483df5334cab3b52fda3ba38e6a07059c4563dbc2"),
    (_SUPERTONIC, "voice_styles/F2.json", "supertonic/voice_styles/F2.json", 292423, "7c722c6a72707b1a77f035d67f0d1351ba187738e06f7683e8c72b1df3477fc6"),
    (_SUPERTONIC, "voice_styles/F3.json", "supertonic/voice_styles/F3.json", 290794, "12f6ef2573baa2defa1128069cb59f203e3ab67c92af77b42df8a0e3a2f7c6ab"),
    (_SUPERTONIC, "voice_styles/F4.json", "supertonic/voice_styles/F4.json", 291808, "c2fa764c1225a76dfc3e2c73e8aa4f70d9ee48793860eb34c295fff01c2e032b"),
    (_SUPERTONIC, "voice_styles/F5.json", "supertonic/voice_styles/F5.json", 291479, "45966e73316415626cf41a7d1c6f3b4c70dbc1ba2bee5c1978ef0ce33244fc8d"),
    # Text to speech with British voices: Kokoro 82M
    (_KOKORO, "onnx/model.onnx", "tts/model.onnx", 325532232, "8fbea51ea711f2af382e88c833d9e288c6dc82ce5e98421ea61c058ce21a34cb"),
    (_KOKORO, "voices/bm_george.bin", "tts/voices/bm_george.bin", 522240, "c4b235a4c1f2cd3b939fed08b899ce9385638b763f7b73a59616c4fc9bd6c9bc"),
    (_KOKORO, "voices/bm_fable.bin", "tts/voices/bm_fable.bin", 522240, "f889083196807b4adb15e9204252165f503b8d33d3982e681c52443c49d798f1"),
    (_KOKORO, "voices/bm_lewis.bin", "tts/voices/bm_lewis.bin", 522240, "b8f671cef828c30e66fdf0b0756a76bba58f6bb3398cbbf27058642acbcedb97"),
    (_KOKORO, "voices/bf_emma.bin", "tts/voices/bf_emma.bin", 522240, "669fe0647f9dd04fcab92f1439a40eeb4c8b4ab1f82e4996fe3d918ce4a63b73"),
    (_KOKORO, "voices/bf_isabella.bin", "tts/voices/bf_isabella.bin", 522240, "3754352c4aaa46d17f27654ab7518d65b62ad6163a0f55a5f4330c2da2c4e94f"),
    # "Has the person finished talking?": Smart Turn v3.2
    (_TURN, "smart-turn-v3.2-cpu.onnx", "turn/smart-turn.onnx", 8679182, "2bb026316b14a660486a75b1733cd3fbab8c2fd0314dc9af7be49f8cca967e4f"),
    # "Is anyone talking?": Silero VAD
    (_VAD, "silero_vad_16k_op15.onnx", "vad/silero_vad.onnx", 1250932, "59892301a48e373121ff29ef512598b4e5ff7ebba1a461e05d490fb3c21b354b"),
)  # fmt: skip
FILES = {target: File(f"https://huggingface.co/{place}/{name}", size, print_) for place, name, target, size, print_ in _TABLE}
VOICES_FILE = "tts/voices.npz"  # Kokoro's voices come as one file each; the voice library wants them together


def missing(folder: Path = MODELS) -> list[str]:
    """What still has to be downloaded or, for the voices, put together."""
    lacking = [target for target, file in FILES.items() if not _is_complete(folder / target, file.size)]
    return lacking or ([] if (folder / VOICES_FILE).exists() else [VOICES_FILE])


def _is_complete(path: Path, size: int) -> bool:
    return path.exists() and path.stat().st_size == size


def download(progress: Callable[[float], None], cancelled: threading.Event, folder: Path = MODELS) -> None:
    """Gets what is missing. `progress` hears how much of everything is here, from 0 to 1."""
    lacking = missing(folder)
    if not lacking:
        return
    total = sum(file.size for file in FILES.values())
    here = {target: 0 if target in lacking else file.size for target, file in FILES.items()}

    def get(target: str) -> None:
        def arrived(share: float) -> None:
            here[target] = round(share * FILES[target].size)
            progress(sum(here.values()) / total)

        path = folder / target
        if path.exists() and not _is_complete(path, FILES[target].size):
            path.unlink()  # it was damaged
        library.fetch(FILES[target], path, arrived, cancelled)

    # The big ones first; four at a time use the connection well.
    wanted = sorted((target for target in lacking if target in FILES), key=lambda target: -FILES[target].size)
    with ThreadPoolExecutor(4) as pool:
        for job in [pool.submit(get, target) for target in wanted]:
            job.result()
    _put_the_voices_together(folder)
    shutil.rmtree(folder / ".partial", ignore_errors=True)  # from older versions


def _put_the_voices_together(folder: Path) -> None:
    parts = [folder / target for target in FILES if target.startswith("tts/voices/")]
    unfinished = folder / "tts" / "voices.new.npz"
    np.savez(unfinished, **{part.stem: np.fromfile(part, dtype=np.float32).reshape(-1, 1, 256) for part in parts})
    unfinished.replace(folder / VOICES_FILE)


def download_and_tell() -> None:
    """For the text window: a line for every tenth."""
    if not missing():
        return
    print("Downloading the speech files (about 1.7 GB, one time only)...", flush=True)
    told = 0

    def progress(share: float) -> None:
        nonlocal told
        if int(share * 10) > told:
            told = int(share * 10)
            print(f"  {told * 10}%", flush=True)

    download(progress, threading.Event())
    print("The speech files are ready.")


if __name__ == "__main__":
    download_and_tell()
