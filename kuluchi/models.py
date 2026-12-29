"""Downloads the speech models Kuluchi needs (about 1.7 GB, one time only).

Everything here runs on your PC. The models come from Hugging Face, plus the
"Hey Jarvis" wake word from the openWakeWord project on GitHub. Versions are
pinned, so a later change to one of those pages can't change your Kuluchi.

Run on its own with:  python -m kuluchi.models
"""

from __future__ import annotations

import hashlib
import os
import shutil
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from .config import MODELS

KOKORO_VOICES = ("bm_george", "bm_fable", "bm_lewis", "bf_emma", "bf_isabella")

# (repository, pinned commit, file in the repository, where it goes under models/)
_PARAKEET = ("istupakov/parakeet-tdt-0.6b-v2-onnx", "13288b36e8b7a7e90d46f10cae60d9c5ec7b1d45")
_GIGAAM = ("umairmukati/urdu-gigaam", "a598e92814dbdcf272ac79bc0c6ef23eb3c2d0bf")
_SUPERTONIC = ("Supertone/supertonic-3", "3cadd1ee6394adea1bd021217a0e650ede09a323")
_KOKORO = ("onnx-community/Kokoro-82M-v1.0-ONNX", "1939ad2a8e416c0acfeecc08a694d14ef25f2231")
_TURN = ("pipecat-ai/smart-turn-v3", "f766f81d3cfdf7737ac64aad813d91bbfd56bf93")
_VAD = ("istupakov/silero-vad-onnx", "4eb445749f1adca3812a6a971e870c7d344d733d")

HF_FILES = [  # fmt: skip
    # Speech to text: NVIDIA Parakeet TDT 0.6B v2 (English)
    (*_PARAKEET, "encoder-model.int8.onnx", "stt/encoder-model.int8.onnx"),
    (*_PARAKEET, "decoder_joint-model.int8.onnx", "stt/decoder_joint-model.int8.onnx"),
    (*_PARAKEET, "nemo128.onnx", "stt/nemo128.onnx"),
    (*_PARAKEET, "vocab.txt", "stt/vocab.txt"),
    (*_PARAKEET, "config.json", "stt/config.json"),
    # Speech to text: GigaAM Urdu
    (*_GIGAAM, "urdu-gigaam-Q8_0.gguf", "stt-urdu/urdu-gigaam.gguf"),
    # Text to speech, in English and Urdu: Supertonic 3
    *[
        (*_SUPERTONIC, f"onnx/{f}", f"supertonic/onnx/{f}")
        for f in (
            "duration_predictor.onnx", "text_encoder.onnx", "vector_estimator.onnx", "vocoder.onnx",
            "tts.json", "unicode_indexer.json",
        )
    ],
    *[(*_SUPERTONIC, f"voice_styles/{v}.json", f"supertonic/voice_styles/{v}.json")
      for v in ("M1", "M2", "M3", "M4", "M5", "F1", "F2", "F3", "F4", "F5")],
    # Text to speech with British voices: Kokoro 82M
    (*_KOKORO, "onnx/model.onnx", "tts/model.onnx"),
    *[(*_KOKORO, f"voices/{v}.bin", f"tts/voices/{v}.bin") for v in KOKORO_VOICES],
    # "Has the person finished talking?": Smart Turn v3.2
    (*_TURN, "smart-turn-v3.2-cpu.onnx", "turn/smart-turn.onnx"),
    # "Is anyone talking?": Silero VAD
    (*_VAD, "silero_vad_16k_op15.onnx", "vad/silero_vad.onnx"),
]

# "Hey Jarvis" wake word: openWakeWord (free for non-commercial use), with the fingerprint of each file
_OWW = "https://github.com/dscripka/openWakeWord/releases/download/v0.5.1/"
URL_FILES = [
    (_OWW + "hey_jarvis_v0.1.onnx", "wake/hey_jarvis.onnx",
     "94a13cfe60075b132f6a472e7e462e8123ee70861bc3fb58434a73712ee0d2cb"),
    (_OWW + "melspectrogram.onnx", "wake/melspectrogram.onnx",
     "ba2b0e0f8b7b875369a2c89cb13360ff53bac436f2895cced9f479fa65eb176f"),
    (_OWW + "embedding_model.onnx", "wake/embedding_model.onnx",
     "70d164290c1d095d1d4ee149bc5e00543250a7316b59f31d056cff7bd3075c1f"),
]  # fmt: skip

VOICES_FILE = MODELS / "tts" / "voices.npz"


def _from_hub(item: tuple[str, str, str, str]) -> None:
    os.environ.setdefault("HF_HUB_VERBOSITY", "error")  # it would suggest signing in, which isn't needed
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    from huggingface_hub import hf_hub_download

    repo, commit, source, target = item
    destination = MODELS / target
    if destination.exists():
        return
    cached = hf_hub_download(repo, source, revision=commit, local_dir=MODELS / ".partial" / repo.replace("/", "_"))
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(cached, destination)
    print(f"  {target}  ({destination.stat().st_size / 1e6:.0f} MB)", flush=True)


def _from_url(item: tuple[str, str, str]) -> None:
    url, target, fingerprint = item
    destination = MODELS / target
    if destination.exists():
        return
    data = urllib.request.urlopen(url, timeout=60).read()  # noqa: S310 (fixed https address)
    if hashlib.sha256(data).hexdigest() != fingerprint:
        raise RuntimeError(f"{url} isn't the file it should be")
    destination.parent.mkdir(parents=True, exist_ok=True)
    unfinished = destination.with_suffix(".part")
    unfinished.write_bytes(data)
    unfinished.replace(destination)
    print(f"  {target}  ({len(data) / 1e6:.0f} MB)", flush=True)


def missing() -> list[Path]:
    wanted = [MODELS / t for *_, t in HF_FILES] + [MODELS / t for _, t, _ in URL_FILES]
    return [p for p in wanted if not p.exists()]


def download() -> None:
    if not missing() and VOICES_FILE.exists():
        return
    print("Downloading speech models (about 1.7 GB, one time only)...", flush=True)
    MODELS.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(8) as pool:
        jobs = [pool.submit(_from_hub, f) for f in HF_FILES] + [pool.submit(_from_url, f) for f in URL_FILES]
        for job in jobs:
            job.result()

    # Kokoro's voices ship as one raw file each; the voice library wants them together.
    voices = {
        v: np.fromfile(MODELS / "tts" / "voices" / f"{v}.bin", dtype=np.float32).reshape(-1, 1, 256)
        for v in KOKORO_VOICES
    }
    np.savez(VOICES_FILE, **voices)
    shutil.rmtree(MODELS / ".partial", ignore_errors=True)
    print("Speech models are ready.")


if __name__ == "__main__":
    download()
