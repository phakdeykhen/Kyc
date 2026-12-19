"""Spoken welcome for face recognition (front desk / shop entrance), self-hosted.

The line is built on the server from a finished recognition session, so a caller cannot make the
voice say arbitrary text. The Khmer line is spoken on this server by the Zio TTS model (VITS, ONNX,
CC BY-SA 4.0, provisioned with scripts/download_khmer_tts_model.py): no outside service, and the
name never leaves the server. Without the model, or for English, the browser speaks the same text
with the device voice.
"""

from __future__ import annotations

import io
import json
import logging
from datetime import datetime
from pathlib import Path
import re
from threading import Lock
import wave
from zoneinfo import ZoneInfo

import numpy as np

LOCAL_TIME = ZoneInfo("Asia/Phnom_Penh")
KHMER = re.compile(r"[\u1780-\u17ff]")
INVISIBLE = re.compile(r"[\u200b-\u200d\u2060\ufeff]")


def _part_of_day(at: datetime | None) -> str:
    hour = (at or datetime.now(LOCAL_TIME)).astimezone(LOCAL_TIME).hour
    return "morning" if 4 <= hour < 12 else "afternoon" if hour < 17 else "evening"


# Written word by word (spaces between words): the voice was trained on word-spaced Khmer, and the
# browser's voice reads the spaced form just as well.
GREETING_KM = {"morning": "អរុណ សួស្តី", "afternoon": "ទិវា សួស្តី", "evening": "សាយ័ណ្ហ សួស្តី"}
GREETING_EN = {"morning": "Good morning", "afternoon": "Good afternoon", "evening": "Good evening"}
TITLE_KM = {"M": "លោក", "F": "អ្នកនាង"}
TITLE_EN = {"M": "Mr.", "F": "Ms."}


def welcome_lines(*, khmer: str | None, english: str | None, sex: str | None, store: str | None,
                  at: datetime | None = None) -> dict:
    """The MC-style welcome. With no name (a person who has not done KYC) it is a plain shop welcome."""
    part = _part_of_day(at)
    store = (store or "").strip()
    sex = (sex or "").strip().upper()[:1]
    to_km = f"សូម ស្វាគមន៍ មក កាន់ {store} ។" if store else "សូម ស្វាគមន៍ ។"
    to_en = f"Welcome to {store}." if store else "Welcome."
    name_en = (english or "").strip().title() or None
    name_km = INVISIBLE.sub("", khmer or "").strip() or None
    if not (name_km or name_en):
        return {"text_km": to_km, "text_en": to_en}
    title_km, title_en = TITLE_KM.get(sex, ""), TITLE_EN.get(sex, "")
    who_km = " ".join(filter(None, (title_km, name_km))) if name_km else None
    who_en = " ".join(filter(None, (title_en, name_en or name_km)))
    return {"text_km": f"{GREETING_KM[part]} {who_km} ! {to_km} សូម រីករាយ !" if who_km else None,
            "text_en": f"{GREETING_EN[part]}, {who_en}! {to_en} Enjoy your visit!"}


def welcome_parts_km(*, khmer: str | None, sex: str | None, store: str | None, at: datetime | None = None) -> list[tuple[str, bool]]:
    """The Khmer welcome as spoken pieces, (text, may_cache). Only the name piece is made fresh; the
    greeting and shop phrases are reused, so a welcome is quick even on a small server."""
    store = (store or "").strip()
    to_km = f"សូម ស្វាគមន៍ មក កាន់ {store} ។" if store else "សូម ស្វាគមន៍ ។"
    name_km = INVISIBLE.sub("", khmer or "").strip()
    if not name_km:
        return [(to_km, True)]
    title = TITLE_KM.get((sex or "").strip().upper()[:1], "")
    return [(GREETING_KM[_part_of_day(at)], True), (" ".join(filter(None, (title, name_km))), False),
            (f"{to_km} សូម រីករាយ", True)]


def spoken_khmer(text: str) -> str:
    """What the Khmer voice reads: Latin words (a shop name such as "OPS Mart") are left out, since the
    voice only speaks Khmer and would garble them; the browser line keeps them."""
    words = [word for word in text.split() if KHMER.search(word) or word in ("!", "?", ",")]
    return re.sub(r"\s+", " ", " ".join(words)).strip()


def wav_bytes(samples: np.ndarray, rate: int, lead_ms: int = 120) -> bytes:
    """16-bit mono WAV, peak-normalised, with a short silence first so speakers do not clip the start."""
    audio = np.asarray(samples, dtype=np.float32).reshape(-1)
    peak = float(np.max(np.abs(audio))) if audio.size else 0.0
    if peak > 0:
        audio = audio * (0.89 / peak)
    audio = np.concatenate([np.zeros(int(rate * lead_ms / 1000), np.float32), audio])
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())
    return buffer.getvalue()


class KhmerVoice:
    """Zio TTS (VITS) through onnxruntime on the CPU. Loaded on first use."""

    media_type = "audio/wav"

    def __init__(self, directory: Path, voice: str, threads: int = 2):
        self.directory, self.voice, self.threads = directory, voice, threads
        vocab = json.loads((directory / "vocab.json").read_text(encoding="utf-8"))
        self.char_to_id: dict[str, int] = vocab["char_to_id"]
        self.blank = int(vocab["blank_id"])
        self.rate = int(vocab.get("sample_rate", 24000))
        voices: dict[str, int] = vocab.get("voices") or {}
        if voices and voice not in voices:
            raise ValueError(f"Unknown Khmer voice {voice!r}; see vocab.json")
        self.speaker = voices.get(voice) if voices else None
        self._session = None
        self._lock = Lock()
        self._cache: dict[str, np.ndarray] = {}

    def ids(self, text: str) -> list[int]:
        characters = [self.char_to_id[c] for c in text.lower() if c in self.char_to_id]
        ids = [self.blank] * (2 * len(characters) + 1)  # VITS: a blank between every character
        ids[1::2] = characters
        return ids

    def session(self):
        if self._session is None:
            import onnxruntime as ort
            options = ort.SessionOptions()
            options.intra_op_num_threads = self.threads  # a shared VM: do not take every core
            options.inter_op_num_threads = 1
            self._session = ort.InferenceSession(str(self.directory / "zio-tts.onnx"), options,
                                                 providers=["CPUExecutionProvider"])
        return self._session

    def _samples(self, text: str) -> np.ndarray:
        ids = self.ids(spoken_khmer(text))
        if len(ids) < 3:
            return np.zeros(0, np.float32)
        feed = {"input": np.array([ids], dtype=np.int64), "input_lengths": np.array([len(ids)], dtype=np.int64),
                # [noise, 1/speed, duration noise]: steadier than the default, slightly unhurried, like an MC.
                "scales": np.array([0.5, 1.08, 0.7], dtype=np.float32)}
        if self.speaker is not None:
            feed["sid"] = np.array([self.speaker], dtype=np.int64)
        with self._lock:  # one synthesis at a time keeps CPU use predictable
            samples = self.session().run(None, feed)[0]
        audio = np.asarray(samples, dtype=np.float32).reshape(-1)
        peak = float(np.max(np.abs(audio))) if audio.size else 0.0
        return audio * (0.89 / peak) if peak > 0 else audio

    def speak_parts(self, parts: list[tuple[str, bool]], pause_ms: int = 220) -> bytes:
        """Speaks the pieces with a short MC pause between them. Pieces marked cacheable (no name in them)
        are kept in memory; a name is never kept."""
        gap = np.zeros(int(self.rate * pause_ms / 1000), np.float32)
        pieces = []
        for text, cacheable in parts:
            if cacheable and text in self._cache:
                audio = self._cache[text]
            else:
                audio = self._samples(text)
                if cacheable:
                    if len(self._cache) > 64:
                        self._cache.clear()
                    self._cache[text] = audio
            if audio.size:
                pieces += [audio, gap]
        if not pieces:
            raise ValueError("Nothing to say in Khmer.")
        return wav_bytes(np.concatenate(pieces[:-1]), self.rate)

    def speak(self, text: str, cache: bool = False) -> bytes:
        return self.speak_parts([(text, cache)])


def from_settings(settings) -> KhmerVoice | None:
    """The voice, or None (device voice) when it is not installed. A broken install never stops the API."""
    directory = getattr(settings, "speech_khmer_model_dir", None)
    if directory is None or not (Path(directory) / "zio-tts.onnx").is_file() or not (Path(directory) / "vocab.json").is_file():
        return None
    try:
        return KhmerVoice(Path(directory), settings.speech_khmer_voice, settings.speech_threads)
    except (OSError, ValueError, KeyError) as error:
        logging.getLogger(__name__).warning("Khmer voice not loaded: %s", error)
        return None
