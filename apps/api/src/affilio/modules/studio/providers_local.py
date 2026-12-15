"""Recognition and voice on this machine's GPU (S1.2): Whisper with Silero VAD, VieNeu-TTS.

Their libraries (torch, transformers, silero-vad, vieneu) are not dependencies of AFFILIO: they
are installed only on the worker that localizes, and imported here on first use. Settings as
measured on the PC worker (docs/milestones/S1.2): fp16, one window at a time, word timestamps.
"""

from __future__ import annotations

import subprocess
import wave
from pathlib import Path
from typing import Any

from affilio.core.config import Settings
from affilio.modules.studio.providers import (
    Phrase,
    ProviderError,
    Transcript,
    language_of,
    tidy_phrases,
)
from affilio.modules.studio.screen_text import Found

SAMPLE_RATE = 16_000
WINDOW_SECONDS = 28  # Whisper hears 30 s at a time
# Less speech than this in the whole video is a noise, not something said: Whisper makes up
# words for it ("G-g-g-g…", production 2026-12-11) and the video is treated as having none.
MIN_SPEECH_MS = 1500


def token_cap(seconds: float) -> int:
    """Most tokens a window of speech may come back as. Nobody says more than about twelve
    a second; without a bound, a made-up answer runs to the model's limit, and the word
    timestamps of 448 tokens of nothing took 15 GB (production, 2026-12-11)."""
    return int(min(440, 24 + 12 * max(seconds, 0.0)))


PAUSE_MS = 250  # a silence this long ends a phrase
MAX_PHRASE_CHARS = 16
MAX_PHRASE_MS = 3000
VOICE_SAMPLE_RATE = 48_000


def _missing(what: str, exc: Exception) -> ProviderError:
    return ProviderError(
        "provider_not_installed", f"{what} is not installed on this worker ({exc})", retry=False
    )


def phrases_from_words(words: list[tuple[int, int, str]]) -> list[Phrase]:
    """Join timed words into phrases a person would say in one breath: a new one after a
    pause, when it would grow too long to read, or after three seconds. For Chinese the
    recogniser's "words" are already short phrases, and most stay as they are."""
    phrases: list[Phrase] = []
    start = end = 0
    text = ""
    for word_start, word_end, word in words:
        piece = word.strip()
        if not piece:
            continue
        too_long = len(text) + len(piece) > MAX_PHRASE_CHARS or word_end - start > MAX_PHRASE_MS
        if text and (word_start - end >= PAUSE_MS or too_long):
            phrases.append(Phrase(start, end, text))
            text = ""
        if not text:
            start = word_start
        text += piece if not text or not piece.isascii() else " " + piece
        end = max(word_end, word_start)
    if text:
        phrases.append(Phrase(start, end, text))
    return phrases


def windows_of(
    spans: list[tuple[int, int]], limit: int = WINDOW_SECONDS * SAMPLE_RATE
) -> list[tuple[int, int]]:
    """Stretches of speech (in samples) gathered into windows the recogniser hears at once,
    none longer than `limit`. Stretches close together share a window. One stretch longer
    than a window, as when people talk over music for minutes without a pause, is cut into
    equal pieces: given whole, it took the entire GPU and the video failed (production,
    2026-12-15). A cut may fall inside a word; that beats no transcript."""
    windows: list[list[int]] = []
    for start, end in spans:
        if end <= start:
            continue
        if windows and end - windows[-1][0] <= limit:
            windows[-1][1] = end
            continue
        pieces = -(-(end - start) // limit)  # how many windows this stretch needs
        size = -(-(end - start) // pieces)
        for index in range(pieces):
            windows.append([start + index * size, min(end, start + (index + 1) * size)])
    return [(a, b) for a, b in windows]


def free_gpu() -> None:
    """Give back the GPU memory this process reserved and no longer uses. The loaded models
    keep theirs."""
    import gc

    import torch

    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()


def recognise(asr, samples, bound: dict, *, out_of_memory: type[BaseException], free) -> dict:
    """One window of speech through the recogniser. With word timestamps first; when those do
    not fit in the GPU's memory, the same window with a time for each sentence, which takes a
    fraction of it: coarser phrases beat no video.

    Each attempt gets a request of its own. The recogniser takes "raw" out of the dictionary
    it is given, so asking again with the same one failed as "needs a raw key" and a video
    that only needed the coarser pass was lost (production, 2026-12-15)."""

    def ask(timestamps):
        clip = {"raw": samples, "sampling_rate": SAMPLE_RATE}
        return asr(clip, return_timestamps=timestamps, generate_kwargs=bound)

    try:
        return ask("word")
    except out_of_memory:
        free()
        try:
            return ask(True)
        except out_of_memory as exc:
            free()  # an idle worker does not sit on the whole card
            raise ProviderError("gpu_out_of_memory", str(exc)[:200], retry=True) from exc


class WhisperTranscriber:
    name = "whisper-local"

    free = staticmethod(free_gpu)

    def __init__(self, settings: Settings) -> None:
        self.model = settings.studio_whisper_model
        self._asr: Any = None
        self._vad: Any = None

    def _load(self) -> None:
        if self._asr is not None:
            return
        try:
            import torch
            from silero_vad import load_silero_vad
            from transformers import pipeline
        except ImportError as exc:
            raise _missing("Whisper (torch, transformers, silero-vad)", exc) from exc
        if not torch.cuda.is_available():
            raise ProviderError("no_gpu", "this worker has no usable GPU", retry=False)
        self._vad = load_silero_vad()
        self._asr = pipeline(
            "automatic-speech-recognition",
            model=self.model,
            torch_dtype=torch.float16,
            device="cuda:0",
        )

    def transcribe(self, audio: Path) -> Transcript:
        self._load()
        import numpy as np
        import torch
        from silero_vad import get_speech_timestamps

        with wave.open(str(audio), "rb") as handle:
            if handle.getframerate() != SAMPLE_RATE or handle.getnchannels() != 1:
                raise ProviderError("audio_format", "expected 16 kHz mono WAV", retry=False)
            raw = handle.readframes(handle.getnframes())
        samples = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
        duration_ms = round(len(samples) * 1000 / SAMPLE_RATE)
        spans = get_speech_timestamps(
            torch.from_numpy(samples),
            self._vad,
            sampling_rate=SAMPLE_RATE,
            min_silence_duration_ms=300,
            speech_pad_ms=120,
        )
        speech = [
            (round(s["start"] * 1000 / SAMPLE_RATE), round(s["end"] * 1000 / SAMPLE_RATE))
            for s in spans
        ]
        speech_ms = sum(b - a for a, b in speech)
        if speech_ms < MIN_SPEECH_MS:
            return Transcript(None, (), 0, duration_ms)
        windows = windows_of([(span["start"], span["end"]) for span in spans])
        words: list[tuple[int, int, str]] = []
        for start, end in windows:  # one at a time: word timestamps need the memory
            bound = {"task": "transcribe", "max_new_tokens": token_cap((end - start) / SAMPLE_RATE)}
            out = recognise(
                self._asr,
                samples[start:end],
                bound,
                out_of_memory=torch.OutOfMemoryError,
                free=torch.cuda.empty_cache,
            )
            offset = start * 1000 / SAMPLE_RATE
            for chunk in out.get("chunks", []):
                begin, finish = chunk.get("timestamp") or (None, None)
                if begin is None:
                    continue
                finish = begin if finish is None else finish
                words.append(
                    (round(offset + begin * 1000), round(offset + finish * 1000), chunk["text"])
                )
            torch.cuda.empty_cache()
        language = language_of("".join(word for _a, _b, word in words))
        phrases = tidy_phrases(phrases_from_words(words), speech, duration_ms)
        return Transcript(language, phrases, speech_ms, duration_ms)


class VieneuSpeaker:
    """VieNeu-TTS v3 Turbo with its preset voices. Its voice cloning is never called."""

    name = "vieneu-local"
    model = "VieNeu-TTS-v3-Turbo"

    def __init__(self, settings: Settings) -> None:
        self._tts: Any = None
        self._voices: set[str] = set()

    def _load(self) -> None:
        if self._tts is not None:
            return
        try:
            from vieneu import Vieneu
        except ImportError as exc:
            raise _missing("VieNeu-TTS (vieneu)", exc) from exc
        self._tts = Vieneu()
        self._voices = {str(voice_id) for _label, voice_id in self._tts.list_preset_voices()}

    def speak(self, text: str, voice: str, target: Path) -> None:
        self._load()
        import numpy as np

        if voice not in self._voices:
            raise ProviderError("voice_unknown", f"{voice!r} is not a preset voice", retry=False)
        audio = np.clip(np.asarray(self._tts.infer(text, voice=voice), dtype=np.float32), -1, 1)
        if len(audio) < VOICE_SAMPLE_RATE // 10:
            raise ProviderError("voice_empty", "the voice returned no sound", retry=True)
        with wave.open(str(target), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(VOICE_SAMPLE_RATE)
            handle.writeframes((audio * 32767).astype("<i2").tobytes())


def extract_audio(settings: Settings, source: Path, target: Path, *, timeout: float) -> bool:
    """The source's sound as 16 kHz mono WAV. False when it has no sound at all."""
    done = subprocess.run(  # noqa: S603 - fixed argv
        [
            settings.media_ffmpeg_path,
            *("-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-i", str(source)),
            *("-vn", "-ac", "1", "-ar", str(SAMPLE_RATE), "-c:a", "pcm_s16le", "-f", "wav"),
            str(target),
        ],
        capture_output=True,
        timeout=timeout,
        check=False,
        stdin=subprocess.DEVNULL,
    )
    return done.returncode == 0 and target.is_file() and target.stat().st_size > 1000


class RapidOcrReader:
    """PP-OCR through RapidOCR on ONNX Runtime, on the CPU: about 0.2 s a frame on the Studio
    PC (2026-12-11), its models inside the package, nothing fetched. Loaded on first use."""

    name = "rapidocr"
    model = "ppocr-onnx-1.4"

    def __init__(self) -> None:
        self._engine: Any = None

    def read(self, frames: list[Path]) -> list[list[Found]]:
        try:
            import cv2
            from rapidocr_onnxruntime import RapidOCR
        except ImportError as exc:
            raise ProviderError(
                "not_configured", f"OCR is not installed: {exc}", retry=False
            ) from exc
        if self._engine is None:
            self._engine = RapidOCR()
        out: list[list[Found]] = []
        for path in frames:
            image = cv2.imread(str(path))
            if image is None:
                out.append([])
                continue
            height, width = image.shape[:2]
            result, _elapsed = self._engine(image)
            found = []
            for box, text, score in result or []:
                xs, ys = [point[0] for point in box], [point[1] for point in box]
                found.append(
                    Found(
                        str(text),
                        float(score),
                        min(xs) / width * 100,
                        min(ys) / height * 100,
                        max(xs) / width * 100,
                        max(ys) / height * 100,
                    )
                )
            out.append(found)
        return out
