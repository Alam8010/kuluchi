"""The speech models, each behind one small class. All of them run on this PC.

    WakeWord          did someone say "Hey Jarvis"?          every 80 ms, even while asleep
    SpeechDetector    is someone talking right now?          every 32 ms
    TurnDetector      have they finished, or just paused?    at each pause
    Transcriber       what did they say, if it was English?  at each pause
    Voice             says Kuluchi's reply out loud, in English and Urdu

Urdu is heard at the same time as English, by hearing_urdu.py.

Audio is mono float32 between -1 and 1; 16 kHz going in, 44.1 kHz coming out.
"""

from __future__ import annotations

import time
import unicodedata

import numpy as np
import onnxruntime as ort

from .config import MODELS, VOICES
from .urdu import for_the_voice, is_urdu

HEARING_RATE = 16_000
SPEAKING_RATE = 44_100


def _options(threads: int) -> ort.SessionOptions:
    options = ort.SessionOptions()
    options.intra_op_num_threads = threads
    options.inter_op_num_threads = 1
    # Without this, idle threads burn CPU (and battery) waiting for the next call.
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    options.log_severity_level = 3
    return options


def _load(path: str, threads: int = 1) -> ort.InferenceSession:
    return ort.InferenceSession(MODELS / path, _options(threads), providers=["CPUExecutionProvider"])


class WakeWord:
    """openWakeWord's "Hey Jarvis" model, fed 80 ms (1,280 samples) at a time."""

    CHUNK = 1280
    _OVERLAP = 480  # earlier samples the spectrogram needs, so chunks join up exactly

    def __init__(self) -> None:
        self._spectrogram = _load("wake/melspectrogram.onnx")
        self._embedding = _load("wake/embedding_model.onnx")
        self._classifier = _load("wake/hey_jarvis.onnx")
        self.reset()

    def reset(self) -> None:
        """Forgets recent audio, so one "Hey Jarvis" can't trigger twice."""
        self._tail = np.zeros(self._OVERLAP, np.float32)
        self._mels = np.ones((76, 32), np.float32)
        self._features = np.zeros((16, 96), np.float32)
        quiet = np.random.default_rng(0).normal(0, 1e-3, self.CHUNK).astype(np.float32)
        for _ in range(16):  # fill the 1.3 s memory with ordinary room noise
            self(quiet)

    def __call__(self, chunk: np.ndarray) -> float:
        """How sure it is, 0 to 1, that "Hey Jarvis" was just said."""
        audio = np.concatenate([self._tail, chunk * 32767.0]).astype(np.float32)
        self._tail = audio[-self._OVERLAP :]
        mels = self._run(self._spectrogram, audio[None]).reshape(-1, 32) / 10 + 2
        self._mels = np.concatenate([self._mels, mels])[-76:]
        feature = self._run(self._embedding, self._mels[None, :, :, None]).reshape(1, 96)
        self._features = np.concatenate([self._features, feature])[-16:]
        return float(self._run(self._classifier, self._features[None]).reshape(-1)[0])

    @staticmethod
    def _run(model: ort.InferenceSession, value: np.ndarray) -> np.ndarray:
        return model.run(None, {model.get_inputs()[0].name: value.astype(np.float32)})[0]


class SpeechDetector:
    """Silero VAD, fed 32 ms (512 samples) at a time."""

    CHUNK = 512
    _CONTEXT = 64

    def __init__(self) -> None:
        self._model = _load("vad/silero_vad.onnx")
        self._inputs = {i.name for i in self._model.get_inputs()}
        self.reset()

    def reset(self) -> None:
        self._state = np.zeros((2, 1, 128), np.float32)
        self._context = np.zeros((1, self._CONTEXT), np.float32)

    def __call__(self, chunk: np.ndarray) -> float:
        """How sure it is, 0 to 1, that this chunk contains speech."""
        frame = chunk.astype(np.float32)[None]
        feed = {"input": np.concatenate([self._context, frame], axis=1), "state": self._state}
        if "sr" in self._inputs:
            feed["sr"] = np.array(HEARING_RATE, np.int64)
        probability, self._state = self._model.run(None, feed)
        self._context = frame[:, -self._CONTEXT :]
        return float(probability.reshape(-1)[0])


class TurnDetector:
    """Smart Turn v3.2: tells a finished sentence from a mid-thought pause by how it sounds.

    It listens to the last 8 seconds as a Whisper-style log-mel spectrogram.
    """

    SECONDS = 8

    def __init__(self) -> None:
        self._model = _load("turn/smart-turn.onnx", threads=2)
        self._window = np.hanning(401)[:-1].astype(np.float32)
        self._filters = _mel_filters()

    def __call__(self, audio: np.ndarray) -> float:
        """How sure it is, 0 to 1, that the speaker has finished."""
        wanted = self.SECONDS * HEARING_RATE
        audio = audio[-wanted:].astype(np.float32)
        audio = np.pad(audio, (wanted - len(audio), 0))
        return float(self._model.run(None, {"input_features": self.features(audio)[None]})[0].reshape(-1)[0])

    def features(self, audio: np.ndarray) -> np.ndarray:
        audio = (audio - audio.mean()) / np.sqrt(audio.var() + 1e-7)
        padded = np.pad(audio, 200, mode="reflect")
        frames = np.lib.stride_tricks.sliding_window_view(padded, 400)[::160][:-1]
        power = np.abs(np.fft.rfft(frames * self._window, axis=1)) ** 2
        mels = np.log10(np.maximum(self._filters @ power.T, 1e-10))
        return ((np.maximum(mels, mels.max() - 8.0) + 4.0) / 4.0).astype(np.float32)


def goes_up(audio: np.ndarray) -> bool:
    """Does the voice rise at the end, as in "Yes?" It takes a single word; in sentences the tone does other things too."""
    size, highest, lowest = HEARING_RATE // 25, HEARING_RATE // 400, HEARING_RATE // 70  # voices are between 70 and 400 Hz
    frames = np.lib.stride_tricks.sliding_window_view(audio, size)[:: HEARING_RATE // 100]
    loudness = frames.std(axis=1)
    frames = frames[loudness > 0.25 * loudness.max()]

    def likeness(sound: np.ndarray) -> np.ndarray:  # with itself, a little later
        return np.fft.irfft(np.abs(np.fft.rfft(sound, 2 * size)) ** 2)[..., : lowest + 2]

    window = np.hanning(size)
    match = likeness((frames - frames.mean(axis=1, keepdims=True)) * window) / likeness(window)
    match = match[:, highest:] / match[:, :1]
    peaks = match[:, 1:-1] * ((match[:, 1:-1] > match[:, :-2]) & (match[:, 1:-1] >= match[:, 2:]))
    best = peaks.max(axis=1, keepdims=True)
    pitch = HEARING_RATE / (highest + 1 + (peaks > 0.88 * best).argmax(axis=1))[best[:, 0] > 0.6]  # not in noises like "s"
    end = len(pitch) // 4
    return end >= 2 and bool(1.13 < np.median(pitch[-end:]) / np.median(pitch[:-end]) < 2)


def _mel_filters(count: int = 80, bins: int = 201, top: float = 8000.0) -> np.ndarray:
    """The Slaney mel filter bank that Whisper-family models are trained on."""

    def to_mel(hz: np.ndarray) -> np.ndarray:
        return np.where(hz < 1000, hz * 3 / 200, 15 + np.log(np.maximum(hz, 1e-9) / 1000) * 27 / np.log(6.4))

    def to_hz(mel: np.ndarray) -> np.ndarray:
        return np.where(mel < 15, mel * 200 / 3, 1000 * np.exp((mel - 15) * np.log(6.4) / 27))

    edges = to_hz(np.linspace(0, to_mel(np.array(top)), count + 2))
    frequencies = np.linspace(0, top, bins)
    rising = (frequencies - edges[:-2, None]) / (edges[1:-1] - edges[:-2])[:, None]
    falling = (edges[2:, None] - frequencies) / (edges[2:] - edges[1:-1])[:, None]
    return np.maximum(0, np.minimum(rising, falling)) * (2 / (edges[2:] - edges[:-2]))[:, None]


class Transcriber:
    """NVIDIA Parakeet TDT 0.6B v2: English speech to text, with punctuation."""

    def __init__(self, threads: int = 4) -> None:
        import onnx_asr

        self._model = onnx_asr.load_model(
            "nemo-parakeet-tdt-0.6b-v2",
            MODELS / "stt",
            quantization="int8",
            sess_options=_options(threads),
            providers=["CPUExecutionProvider"],
        ).with_timestamps()

    def __call__(self, audio: np.ndarray) -> tuple[str, float]:
        """What was said, and how sure it is: 0 is certain, -0.5 is a wild guess."""
        heard = self._model.recognize(audio.astype(np.float32), sample_rate=HEARING_RATE)
        return heard.text.strip(), float(np.mean(heard.logprobs)) if heard.logprobs else -1.0


# Some voices rush and some dawdle; this brings them all to a relaxed three and a bit words a second.
_PACE = {
    "M1": 0.95, "M2": 0.93, "M3": 0.82, "M4": 0.93, "M5": 1.02,
    "F1": 0.99, "F2": 0.89, "F3": 1.06, "F4": 0.87, "F5": 0.96,
}  # fmt: skip
_URDU_PACE = 1.06  # people talk a little faster in Urdu
_FULL_STOPS = (".", "!", "?", "…", "।", "۔", "؟")


class Voice:
    """Turns text into natural-sounding speech."""

    def __init__(self, name: str, speed: float = 1.0) -> None:
        self.speed = speed
        self.name = ""
        self._letters_a_second = 60.0  # how many it can prepare; measured as he talks
        self._engine: _Supertonic | _Kokoro | None = None
        self._stand_in: _Supertonic | None = None
        self.use(name)

    def use(self, name: str) -> None:
        if name not in VOICES:
            raise ValueError(f"There's no voice called '{name}'. Choose one of: {', '.join(VOICES)}")
        if "_" not in name and not isinstance(self._engine, _Supertonic):
            self._engine, self._stand_in = self._stand_in or _Supertonic(), None
        elif "_" in name and not isinstance(self._engine, _Kokoro):
            self._engine, self._stand_in = _Kokoro(), self._engine
        self.name = name

    def _speaker(self, urdu: bool) -> tuple[_Supertonic | _Kokoro, str, float]:
        """Who says it, and how fast."""
        engine, name = self._engine, self.name
        if urdu and "_" in name:  # the British voices don't speak Urdu, so one of the others stands in
            self._stand_in = engine = self._stand_in or _Supertonic()
            name = "F1" if name.startswith("bf") else "M3"
        speed = self.speed * _PACE.get(name, 1.08) * (_URDU_PACE if urdu else 1)
        return engine, name, min(1.6, max(0.7, speed))

    _START = 25  # every piece takes a moment to begin with, as long as this many letters

    def seconds_for(self, text: str) -> float:
        """About how long it takes to prepare this, without hurrying."""
        return (len(text) + self._START) / self._letters_a_second

    def letters_within(self, seconds: float) -> float:
        """About how many letters it can prepare in this time, if it hurries."""
        return seconds * self._letters_a_second / self._engine.HURRIED - self._START

    def __call__(self, text: str, hurry: bool = False) -> np.ndarray:
        """Speech at SPEAKING_RATE. `hurry` trades a little polish for a faster start."""
        started, in_urdu = time.perf_counter(), is_urdu(text)
        engine, name, speed = self._speaker(in_urdu)
        text = for_the_voice(text) if in_urdu else text
        audio = _at_speaking_rate(*engine(text, name, speed, hurry))
        work = (len(text) + self._START) * (engine.HURRIED if hurry else 1)
        self._letters_a_second += 0.4 * (work / (time.perf_counter() - started) - self._letters_a_second)
        loud = np.flatnonzero(np.abs(audio) > 0.01)
        if not len(loud):
            return np.zeros(0, np.float32)
        # Cut the silence at both ends, even out the volume, then leave a natural pause.
        audio = audio[max(0, loud[0] - SPEAKING_RATE // 40) : loud[-1] + SPEAKING_RATE // 20]
        audio = audio * min(0.09 / np.sqrt(np.mean(audio**2)), 0.95 / np.abs(audio).max())
        pause = 0.2 if text.rstrip("\"')\u201d\u2019").endswith(_FULL_STOPS) else 0.05
        return np.concatenate([audio, np.zeros(int(pause * SPEAKING_RATE))]).astype(np.float32)


class _Supertonic:
    """Supertonic 3, by Supertone."""

    HURRIED = 0.65  # the share of the time that is needed in a hurry
    # Hindi speakers don't have these two sounds; with the letters from Arabic it says them the Urdu way.
    _URDU_SOUNDS = {"ख\u093c": "خ", "ग\u093c": "غ"}

    def __init__(self) -> None:
        from supertonic.core import Supertonic, UnicodeProcessor
        from supertonic.loader import load_configs

        folder = MODELS / "supertonic"
        parts = ("duration_predictor", "text_encoder", "vector_estimator", "vocoder")
        models = [_load(f"supertonic/onnx/{part}.onnx", threads=4) for part in parts]
        self._text = UnicodeProcessor(str(folder / "onnx" / "unicode_indexer.json"))
        self._model = Supertonic(load_configs(folder), self._text, *models)
        self._styles: dict[str, object] = {}

    def __call__(self, text: str, voice: str, speed: float, hurry: bool) -> tuple[np.ndarray, int]:
        from supertonic.loader import load_voice_style_from_name

        if voice not in self._styles:
            self._styles[voice] = load_voice_style_from_name(MODELS / "supertonic", voice)
        language = "hi" if is_urdu(text) else "en"
        text = unicodedata.normalize("NFKD", text)
        if language == "hi":
            for dotted, urdu in self._URDU_SOUNDS.items():
                text = text.replace(dotted, urdu)
        known = self._text.supported_character_set
        text = "".join(c for c in text if c in known or c.isspace())
        audio, _ = self._model([text], self._styles[voice], 5 if hurry else 8, speed, language)
        return audio[0], self._model.sample_rate


class _Kokoro:
    """Kokoro 82M."""

    HURRIED = 1.0

    def __init__(self) -> None:
        from kokoro_onnx import Kokoro

        self._model = Kokoro.from_session(_load("tts/model.onnx", threads=4), str(MODELS / "tts" / "voices.npz"))

    def __call__(self, text: str, voice: str, speed: float, hurry: bool) -> tuple[np.ndarray, int]:
        # Voice names start with a (American) or b (British); that sets the accent.
        return self._model.create(text, voice, speed, "en-gb" if voice.startswith("b") else "en-us")


def _at_speaking_rate(audio: np.ndarray, rate: int) -> np.ndarray:
    if rate == SPEAKING_RATE:
        return audio
    count = round(len(audio) * SPEAKING_RATE / rate)
    return np.fft.irfft(np.fft.rfft(audio), count) * (count / len(audio))
