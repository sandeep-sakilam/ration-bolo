"""Text-to-speech adapters for reply voice."""

from __future__ import annotations

import base64
import hashlib
import re
import subprocess
from pathlib import Path
from typing import Protocol

import httpx

from app import reliability
from app.speech.stt import describe_error


class TextToSpeech(Protocol):
    name: str

    def synthesize(self, text: str, language_code: str) -> bytes | None:
        """WAV bytes, or None when this engine can't speak (callers then fall back)."""
        ...


class MockTTS:
    """No server voice: the simulator uses the browser's speech synthesis and the
    phone line uses Twilio <Say>."""

    name = "mock"

    def synthesize(self, text: str, language_code: str) -> bytes | None:
        return None


class SarvamTTS:
    """Sarvam AI Bulbul text-to-speech. Returns WAV bytes."""

    name = "sarvam"

    def __init__(
        self,
        api_key: str,
        base_url: str,
        model: str,
        speaker: str,
        timeout: float = 6.0,
        client: httpx.Client | None = None,
    ) -> None:
        self.api_key, self.base_url = api_key, base_url.rstrip("/")
        self.model, self.speaker, self.timeout = model, speaker, timeout
        self.client = client or httpx.Client()

    last_error: str | None = None

    def synthesize(self, text: str, language_code: str) -> bytes | None:
        self.last_error = None
        body = {
            "text": text[:2500],
            "language_code": language_code,
            "model": self.model,
            "speaker": self.speaker,
            "speech_sample_rate": 16000,
        }
        try:
            resp = self.client.post(
                f"{self.base_url}/text-to-speech",
                json=body,
                timeout=self.timeout,
                headers={"api-subscription-key": self.api_key},
            )
            resp.raise_for_status()
            audios = resp.json().get("audios") or []
            return base64.b64decode(audios[0]) if audios else None
        except (httpx.HTTPError, ValueError, IndexError) as exc:
            self.last_error = describe_error(exc)
            return None


class ReplyVoice:
    """Reply audio cached by text and language, so each sentence is synthesised once.

    Fixed prompts (phrases with no placeholders) can be generated ahead of time with
    ``scripts/generate_prompts.py``; they land in the same cache.
    """

    ID_RE = re.compile(r"^[0-9a-f]{40}$")

    def __init__(self, tts: TextToSpeech, cache_dir: str) -> None:
        self.tts = tts
        self.dir = Path(cache_dir)

    @staticmethod
    def audio_id(text: str, language_code: str) -> str:
        return hashlib.sha1(f"{language_code}|{text}".encode()).hexdigest()

    def path(self, audio_id: str, fmt: str = "wav") -> Path | None:
        """Cached file for an id. ``fmt="ogg"`` makes (once) an OGG/Opus copy, the
        format WhatsApp plays as a voice note."""
        if not self.ID_RE.match(audio_id) or fmt not in ("wav", "ogg"):
            return None
        wav = self.dir / f"{audio_id}.wav"
        if fmt == "wav" or not wav.exists():
            return wav if fmt == "wav" else None
        ogg = self.dir / f"{audio_id}.ogg"
        if not ogg.exists():
            proc = subprocess.run(
                [
                    "ffmpeg",
                    "-loglevel",
                    "error",
                    "-y",
                    "-i",
                    str(wav),
                    "-c:a",
                    "libopus",
                    "-b:a",
                    "24k",
                    str(ogg),
                ],
                capture_output=True,
                timeout=20,
                check=False,
            )
            if proc.returncode != 0:
                return None
        return ogg

    def get(self, text: str, language_code: str) -> str | None:
        """Audio id for this reply (synthesising it if needed), or None if no voice."""
        if not text:
            return None
        audio_id = self.audio_id(text, language_code)
        path = self.dir / f"{audio_id}.wav"
        if path.exists():
            return audio_id
        real = getattr(self.tts, "name", "mock") != "mock"
        if real and not reliability.available("reply_voice"):
            return None  # breaker open (F51): the browser speaks the reply instead
        try:
            audio = reliability.with_retry(
                lambda: self.tts.synthesize(text, language_code), bool, retries=1 if real else 0
            )
        except Exception:  # noqa: BLE001 - a voice failure must never break the reply
            audio = None
        if real:
            reliability.record("reply_voice", bool(audio))
        if not audio:
            return None
        self.dir.mkdir(parents=True, exist_ok=True)
        path.write_bytes(audio)
        return audio_id
