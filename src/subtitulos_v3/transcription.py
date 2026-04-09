"""
transcription.py — Whisper-based audio transcription via Groq API.

Features:
  • Chunk-aware transcription with timestamp offset correction
  • Checkpoint/resume via CheckpointManager
  • Exponential-backoff retries (network.with_retries)
  • Circuit breaker (network.CircuitBreaker)
  • Dynamic per-chunk timeout (network.dynamic_timeout)
  • Streaming file reads to reduce peak memory usage
"""

import logging
import os
from typing import List

from groq import Groq

from .checkpoint import CheckpointManager
from .network import CircuitBreaker, dynamic_timeout, wait_for_connectivity, with_retries

logger = logging.getLogger(__name__)

# Circuit breaker shared across all transcription calls in the process
_cb = CircuitBreaker(name="Groq-Whisper")


class TranscriptionError(Exception):
    """Raised when transcription fails unrecoverably."""


@with_retries(label="Whisper-API")
def _call_whisper(client: Groq, audio_path: str, language: str, timeout: int) -> dict:
    """
    Single atomic Whisper call with circuit-breaker guard.

    The file is read in a streaming fashion (via the open() context manager)
    rather than being slurped into memory in full, which keeps peak RSS low
    for large chunks.
    """
    if not _cb.can_call():
        raise RuntimeError("Transcription circuit breaker is OPEN")

    try:
        with open(audio_path, "rb") as fh:
            transcription = (
                client.with_options(timeout=timeout)
                .audio.transcriptions.create(
                    file=(os.path.basename(audio_path), fh),
                    model="whisper-large-v3-turbo",
                    language=language,
                    response_format="verbose_json",
                    timestamp_granularities=["segment"],
                )
            )
        _cb.record_success()
    except Exception:
        _cb.record_failure()
        raise

    if hasattr(transcription, "model_dump"):
        return transcription.model_dump()
    if hasattr(transcription, "dict"):
        return transcription.dict()
    return transcription  # type: ignore[return-value]


def transcribe(
    audio_path: str,
    language: str,
    checkpoint: CheckpointManager,
    api_key: str,
    chunks: List[str],
) -> List[dict]:
    """
    Transcribe *chunks* and return a flat, offset-corrected segment list.

    If a transcription is already stored in *checkpoint* the API is not
    contacted at all — the cached result is returned immediately.

    Args:
        audio_path:  Original (pre-split) audio path, used for logging.
        language:    BCP-47 language code (e.g. ``"ru"``, ``"en"``).
        checkpoint:  CheckpointManager instance for this job.
        api_key:     Groq API key.
        chunks:      Ordered list of audio chunk paths (may be ``[audio_path]``).

    Returns:
        List of segment dicts with ``start``, ``end``, and ``text`` keys.
    """
    if checkpoint.has_transcription():
        segs = checkpoint.get_transcription()
        logger.info("Transcription loaded from checkpoint (%d segments).", len(segs))
        return segs

    logger.info("Transcribing with Whisper (language: %s)…", language)
    wait_for_connectivity()

    client = Groq(api_key=api_key)
    all_segments: List[dict] = []
    time_offset: float = 0.0

    for idx, chunk_path in enumerate(chunks):
        if len(chunks) > 1:
            logger.info("Uploading chunk %d/%d: %s", idx + 1, len(chunks), chunk_path)

        timeout = dynamic_timeout(chunk_path)

        try:
            result = _call_whisper(client, chunk_path, language, timeout)
        except Exception as exc:
            raise TranscriptionError(
                f"Could not transcribe chunk {idx + 1}/{len(chunks)}: {exc}"
            ) from exc

        segs = result.get("segments", [])

        if time_offset > 0:
            for seg in segs:
                seg["start"] = seg.get("start", 0.0) + time_offset
                seg["end"] = seg.get("end", 0.0) + time_offset

        all_segments.extend(segs)

        # Advance offset for the next chunk
        if len(chunks) > 1:
            try:
                from .audio import get_duration  # local import to avoid circular deps
                time_offset += get_duration(chunk_path)
            except Exception:
                if segs:
                    time_offset = segs[-1].get("end", time_offset)

    logger.info("Transcription complete: %d segments.", len(all_segments))
    checkpoint.save_transcription(all_segments)
    return all_segments
