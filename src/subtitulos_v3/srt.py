"""
srt.py — SRT subtitle file generation.

Handles:
  • Proper HH:MM:SS,mmm timestamp formatting
  • UTF-8 BOM output for maximum media-player compatibility
  • Overlap prevention (end time capped to next segment's start)
  • Basic XML/special character escaping
"""

import logging
import re
from typing import List

logger = logging.getLogger(__name__)

# Characters that must be escaped in SRT text for compatibility with
# some players that partially interpret HTML/XML tags.
_ESCAPE_MAP = {
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
}


def _escape(text: str) -> str:
    for ch, entity in _ESCAPE_MAP.items():
        text = text.replace(ch, entity)
    return text


def _format_timestamp(seconds: float) -> str:
    """Convert *seconds* to ``HH:MM:SS,mmm`` SRT timestamp format."""
    # Round to milliseconds to avoid floating-point drift
    total_ms = round(seconds * 1000)
    ms = total_ms % 1000
    total_s = total_ms // 1000
    s = total_s % 60
    m = (total_s // 60) % 60
    h = total_s // 3600
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _prevent_overlaps(segments: List[dict]) -> List[dict]:
    """
    Ensure no segment's end time exceeds the next segment's start time.

    Adds a 10 ms gap between adjacent segments when they would otherwise
    overlap.
    """
    GAP = 0.010  # seconds
    fixed = list(segments)
    for i in range(len(fixed) - 1):
        if fixed[i]["end"] > fixed[i + 1]["start"]:
            fixed[i] = dict(fixed[i], end=fixed[i + 1]["start"] - GAP)
    return fixed


def write_srt(segments: List[dict], output_path: str) -> None:
    """
    Write *segments* to an SRT file at *output_path*.

    The file is written with a UTF-8 BOM (``utf-8-sig``) for compatibility
    with VLC, Windows Media Player, and other players that require it.

    Args:
        segments:    List of dicts with ``start`` (float), ``end`` (float),
                     and ``text`` (str) keys.
        output_path: Destination file path (will be overwritten if exists).
    """
    segments = _prevent_overlaps(segments)
    logger.info("Writing SRT: %s (%d subtitles)", output_path, len(segments))

    with open(output_path, "w", encoding="utf-8-sig") as fh:
        for i, seg in enumerate(segments, start=1):
            start = _format_timestamp(seg["start"])
            end = _format_timestamp(seg["end"])
            text = _escape(seg["text"].strip())
            fh.write(f"{i}\n{start} --> {end}\n{text}\n\n")

    logger.info("SRT written successfully.")
