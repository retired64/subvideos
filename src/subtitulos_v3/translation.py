"""
translation.py — LLM-based subtitle translation via Groq API.

Features:
  • Segment filtering (removes hallucinations, noise, invalid scripts)
  • Batch translation with adaptive batch sizing
  • Checkpoint/resume per batch
  • Configurable heuristics (whitelist, min-letter threshold)
  • Exponential-backoff retries + circuit breaker
"""

import logging
import re
from typing import List, Optional, Set

from groq import Groq

from .checkpoint import CheckpointManager
from .network import (
    BASE_TRANSLATION_TIMEOUT,
    CircuitBreaker,
    wait_for_connectivity,
    with_retries,
)

logger = logging.getLogger(__name__)

_cb = CircuitBreaker(name="Groq-LLM")

# ---------------------------------------------------------------------------
# Segment filtering
# ---------------------------------------------------------------------------

_UNWANTED_RANGES = [
    (0x4E00, 0x9FFF),   # CJK Unified Ideographs
    (0x3040, 0x30FF),   # Hiragana + Katakana
    (0x0400, 0x04FF),   # Cyrillic (excluded for CIS languages)
    (0xAC00, 0xD7AF),   # Hangul
    (0x0600, 0x06FF),   # Arabic
    (0x0900, 0x097F),   # Devanagari
]

_CYRILLIC_LANGUAGES: Set[str] = {"ru", "bg", "sr", "uk", "mk", "be"}

_WHISPER_HALLUCINATIONS: Set[str] = {
    "thank you", "thanks for watching", "subscribe", "like and subscribe",
    "see you next time", "goodbye", "bye", "you", "i", "the", "a",
    "gracias", "suscríbete", "hasta la próxima",
    "...", "…", "♪", "♫", "[ music ]", "[music]", "[silence]",
    "[applause]", "[laughter]", "[noise]", "[inaudible]",
}

# Short segments that are *valid* and should not be discarded
SHORT_SEGMENT_WHITELIST: Set[str] = {
    "ok", "sí", "no", "yes", "oui", "non", "ja", "nein",
    "da", "net", "hai", "iie",
}


def _contains_unwanted_script(text: str, source_language: str) -> bool:
    ranges = [
        (s, e) for s, e in _UNWANTED_RANGES
        if not (s == 0x0400 and source_language.lower() in _CYRILLIC_LANGUAGES)
    ]
    return any(s <= ord(ch) <= e for ch in text for s, e in ranges)


def is_valid_segment(seg: dict, source_language: str) -> bool:
    """
    Return True if *seg* contains meaningful speech.

    Discards:
    - Empty or whitespace-only text
    - Pure punctuation / symbols
    - Very short segments (< 2 letters) unless whitelisted
    - Known Whisper hallucinations
    - Text dominated by the wrong writing system
    - CJK-heavy text when not expected
    """
    text = seg.get("text", "").strip()
    if not text:
        return False

    clean = re.sub(r"[\W_]", "", text, flags=re.UNICODE)
    if not clean:
        return False

    lower = text.lower().strip(" .,!?…")
    if lower in SHORT_SEGMENT_WHITELIST:
        return True

    letters = re.sub(
        r"[^a-záéíóúàèìòùâêîôûäëïöüñçěšžýůřőű\u0400-\u04FF]",
        "", text.lower(),
        flags=re.IGNORECASE | re.UNICODE,
    )
    if len(letters) < 2:
        return False

    duration = seg.get("end", 0.0) - seg.get("start", 0.0)
    if duration < 0.4 and len(text) < 4:
        return False

    if lower in _WHISPER_HALLUCINATIONS:
        return False

    if _contains_unwanted_script(text, source_language):
        return False

    cjk_count = sum(1 for ch in text if 0x4E00 <= ord(ch) <= 0x9FFF)
    if cjk_count > 0 and cjk_count / len(text) > 0.3:
        return False

    return True


def filter_segments(segments: List[dict], source_language: str) -> List[dict]:
    valid = [s for s in segments if is_valid_segment(s, source_language)]
    discarded = len(segments) - len(valid)
    if discarded:
        logger.warning("%d segment(s) discarded (noise/hallucinations).", discarded)
    return valid


# ---------------------------------------------------------------------------
# Translation cleaning
# ---------------------------------------------------------------------------

_INVALID_TRANSLATIONS: Set[str] = {
    "muy corto", "muy corto.", "sin traducción", "sin traduccion",
    "inaudible", "[inaudible]", "[ruido]", "[música]", "[music]",
    "[silencio]", "...", "…", "n/a", "none", "null",
    "no hay nada", "no hay contenido", "sin contenido",
}


def _clean_translation(text: str) -> Optional[str]:
    if not text:
        return None
    text = text.strip()
    if text.lower().strip("[]().,! ") in _INVALID_TRANSLATIONS:
        return None
    cjk = sum(1 for ch in text if 0x4E00 <= ord(ch) <= 0x9FFF)
    if cjk > 0 and cjk / len(text) > 0.25:
        return None
    return text or None


# ---------------------------------------------------------------------------
# LLM call
# ---------------------------------------------------------------------------

_SYSTEM_PROMPT = (
    "Eres un traductor profesional especializado en subtítulos audiovisuales. "
    "Tu única función es traducir con FIDELIDAD ABSOLUTA al español. "
    "REGLAS ESTRICTAS:\n"
    "1. Traduce TODO el contenido tal como está, incluyendo groserías, insultos, "
    "lenguaje vulgar, jerga y expresiones coloquiales.\n"
    "2. NUNCA censures palabras con asteriscos ni uses sinónimos suaves.\n"
    "3. NUNCA omitas ni resumas ningún segmento.\n"
    "4. Mantén el tono, la agresividad y el estilo del hablante original.\n"
    "5. Mantén el formato [número] al inicio de cada línea.\n"
    "6. NO agregues advertencias, comentarios ni notas.\n"
    "7. Responde ÚNICAMENTE con las líneas traducidas en formato [número] texto.\n"
    "8. Si una línea contiene únicamente sonidos no verbales (tos, suspiro, etc.) "
    "escribe exactamente: [número] —\n"
    "9. NUNCA escribas 'muy corto', 'inaudible', caracteres chinos ni texto ajeno.\n"
    "Censurar o inventar contenido es un ERROR PROFESIONAL grave."
)


@with_retries(label="LLM-Translation")
def _call_llm(client: Groq, combined_text: str) -> str:
    if not _cb.can_call():
        raise RuntimeError("Translation circuit breaker is OPEN")
    try:
        response = (
            client.with_options(timeout=BASE_TRANSLATION_TIMEOUT)
            .chat.completions.create(
                model="llama-3.3-70b-versatile",
                messages=[
                    {"role": "system", "content": _SYSTEM_PROMPT},
                    {"role": "user", "content": f"Traduce estos subtítulos al español:\n\n{combined_text}"},
                ],
                temperature=0.1,
                max_tokens=2000,
            )
        )
        _cb.record_success()
        return response.choices[0].message.content.strip()
    except Exception:
        _cb.record_failure()
        raise


def _parse_batch_response(batch: List[dict], llm_output: str) -> List[dict]:
    lines = llm_output.split("\n")
    result: List[dict] = []
    for j, seg in enumerate(batch):
        translated: Optional[str] = None
        for line in lines:
            if line.startswith(f"[{j}]"):
                translated = line[len(f"[{j}]"):].strip()
                break
        if translated is None:
            result.append(seg)
            continue
        cleaned = _clean_translation(translated)
        if cleaned in ("—", "-", "–") or not cleaned:
            continue
        result.append({"start": seg["start"], "end": seg["end"], "text": cleaned})
    return result


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def translate(
    segments: List[dict],
    source_language: str,
    checkpoint: CheckpointManager,
    api_key: str,
    initial_batch_size: int = 10,
) -> List[dict]:
    """
    Translate *segments* to Spanish, with checkpoint/resume and adaptive batching.

    Batch size grows (up to 15) on success and shrinks (floor 3) on failure,
    balancing throughput against network reliability.

    Args:
        segments:           Raw transcription segments.
        source_language:    BCP-47 source language code.
        checkpoint:         CheckpointManager for this job.
        api_key:            Groq API key.
        initial_batch_size: Starting batch size (default 10).

    Returns:
        List of translated segments with ``start``, ``end``, and ``text``.
    """
    logger.info("Filtering segments before translation…")
    segments = filter_segments(segments, source_language)
    logger.info("Translating %d segments to Spanish…", len(segments))

    client = Groq(api_key=api_key)
    translated: List[dict] = []
    batch_size = initial_batch_size
    consecutive_failures = 0
    i = 0

    while i < len(segments):
        batch = segments[i : i + batch_size]

        if checkpoint.batch_done(i):
            cached = checkpoint.get_batch(i)
            translated.extend(cached)
            logger.info("Batch offset=%d restored from checkpoint.", i)
            i += batch_size
            continue

        texts = [seg["text"].strip() for seg in batch]
        combined = "\n".join(f"[{j}] {t}" for j, t in enumerate(texts))

        try:
            llm_output = _call_llm(client, combined)
            batch_result = _parse_batch_response(batch, llm_output)

            checkpoint.save_batch(i, batch_result)
            translated.extend(batch_result)

            progress = min(i + batch_size, len(segments))
            logger.info(
                "Translated: %d/%d (batch_size=%d)", progress, len(segments), batch_size
            )

            consecutive_failures = 0
            batch_size = min(batch_size + 1, 15)
            i += len(batch)

        except Exception as exc:
            consecutive_failures += 1
            logger.warning("Batch offset=%d failed: %s", i, exc)
            batch_size = max(batch_size // 2, 3)
            logger.info("Reduced batch size to %d.", batch_size)

            if consecutive_failures >= 3:
                logger.info("3 consecutive failures — checking connectivity…")
                wait_for_connectivity(attempts=10, base_interval=8.0)
                consecutive_failures = 0
            # Do not advance i — retry the same batch with smaller size

    logger.info("Translation complete: %d subtitle(s).", len(translated))
    return translated
