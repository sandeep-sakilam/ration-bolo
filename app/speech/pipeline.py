"""Speech pipeline: convert audio, pick the session's engine, transcribe.

First choice is Wispr Flow; after two failures the dialogue engine moves the session
to the backup engine (Sarvam). With no keys there is no server engine and the
simulator uses the browser's own speech recognition instead.
"""

from __future__ import annotations

from app import reliability
from app.models import DialogueSession
from app.packs import get_pack
from app.services import Services
from app.speech.audio import AudioError, to_wav16k
from app.speech.stt import SpeechToText, Transcript


def engine_for(services: Services, session: DialogueSession) -> SpeechToText | None:
    """The session's engine, skipping any whose circuit breaker is open (F51)."""
    ladder = engines(services, session)
    return ladder[0] if ladder else None


def engines(services: Services, session: DialogueSession) -> list[SpeechToText]:
    order = [services.stt_primary, services.stt_backup]
    if session.engine == "backup":
        order.reverse()
    seen: list[SpeechToText] = []
    for engine in order:
        if engine is not None and engine not in seen:
            seen.append(engine)
    return [e for e in seen if reliability.available(f"stt:{e.name}")]


def transcribe(services: Services, session: DialogueSession, audio: bytes) -> Transcript:
    """Never raises: a failure comes back as a Transcript with ``error`` set, which the
    dialogue engine counts as one failed attempt."""
    configured = [e for e in (services.stt_primary, services.stt_backup) if e is not None]
    if not configured:
        return Transcript(text="", engine="none", error="no server speech-to-text configured")
    engine = engine_for(services, session)
    if engine is None:
        # Every server engine is resting (breakers open): the browser's own recognition.
        return Transcript(text="", engine="none", error="speech engines busy",
                          notice="use_browser_speech")  # fmt: skip
    ladder = [engine, *[e for e in engines(services, session) if e is not engine]]
    try:
        wav = to_wav16k(audio)
    except AudioError as exc:
        return Transcript(text="", engine=engine.name, error=str(exc))
    pack = get_pack(session.state_pack)
    key = "sarvam" if engine.name.startswith("sarvam") else "wispr"
    hints = pack.speech_hints(key)
    if key == "sarvam":
        hints = list(dict.fromkeys(hints))
        # Pin the caller's current language: with several hints Sarvam auto-detects
        # per turn and was heard writing Telugu speech in Hindi script on the live demo.
        current = [h for h in hints if h.split("-")[0] == (session.language or "")]
        if current:
            hints = current[:1]
    result = _transcribe_with_breaker(engine, wav, hints)
    if not result.ok and result.error and len(ladder) > 1:
        # Fail over within the same turn to the next engine in the ladder (F51).
        nxt = ladder[1]
        nhints = pack.speech_hints("sarvam" if nxt.name.startswith("sarvam") else "wispr")
        if nxt.name.startswith("sarvam"):
            current = [
                h for h in dict.fromkeys(nhints) if h.split("-")[0] == (session.language or "")
            ]
            nhints = current[:1] or list(dict.fromkeys(nhints))
        result = _transcribe_with_breaker(nxt, wav, nhints)
        result.notice = f"switched_to:{nxt.name}"
    del wav  # caller audio is dropped right after transcription
    return result


def _transcribe_with_breaker(engine: SpeechToText, wav: bytes, hints: list[str]) -> Transcript:
    real = not engine.name.startswith("mock")
    result = reliability.with_retry(
        lambda: engine.transcribe(wav, hints),
        lambda r: r.ok or not r.error,
        retries=1 if real else 0,
    )
    if real or result.error:
        reliability.record(f"stt:{engine.name}", result.error is None)
    return result
