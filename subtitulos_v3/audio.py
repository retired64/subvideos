"""
audio.py — Audio extraction and chunking utilities.

Handles FFmpeg/FFprobe interactions, audio extraction from video,
and adaptive chunking for slow network uploads.
"""

import logging
import math
import os
import subprocess
import tempfile
from typing import List

logger = logging.getLogger(__name__)

CHUNK_MAX_MB: int = 8  # Maximum chunk size in MB


class AudioError(Exception):
    """Raised when audio extraction or chunking fails."""


def _run_ffmpeg(cmd: List[str]) -> subprocess.CompletedProcess:
    """Run an FFmpeg/FFprobe command, raising AudioError on failure."""
    try:
        return subprocess.run(cmd, check=True, capture_output=True, text=True)
    except FileNotFoundError:
        raise AudioError(
            "FFmpeg not found. Please install FFmpeg and ensure it is in your PATH.\n"
            "  Linux: sudo apt install ffmpeg\n"
            "  macOS: brew install ffmpeg\n"
            "  Windows: https://ffmpeg.org/download.html"
        )
    except subprocess.CalledProcessError as exc:
        raise AudioError(f"FFmpeg error: {exc.stderr.strip()}") from exc


def get_duration(audio_path: str) -> float:
    """Return audio duration in seconds using FFprobe."""
    cmd = [
        "ffprobe", "-v", "quiet",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        audio_path,
    ]
    result = _run_ffmpeg(cmd)
    try:
        return float(result.stdout.strip())
    except ValueError as exc:
        raise AudioError(f"Could not parse duration from ffprobe output: {result.stdout!r}") from exc


def extract_audio(video_path: str, output_path: str) -> str:
    """
    Extract audio from *video_path* to *output_path* as a mono 16 kHz 64 kbps MP3.

    Optimised for slow-network uploads: small file size without sacrificing
    transcription quality.

    Args:
        video_path:  Path to the source video file.
        output_path: Destination path for the extracted MP3.

    Returns:
        The resolved *output_path*.

    Raises:
        AudioError: If FFmpeg is missing or extraction fails.
    """
    logger.info("Extracting audio from: %s", video_path)
    cmd = [
        "ffmpeg", "-i", video_path,
        "-vn", "-acodec", "libmp3lame",
        "-ar", "16000", "-ac", "1", "-b:a", "64k",
        "-y", output_path,
    ]
    _run_ffmpeg(cmd)
    size_mb = os.path.getsize(output_path) / (1024 * 1024)
    logger.info("Audio extracted: %.2f MB → %s", size_mb, output_path)
    return output_path


def split_audio(audio_path: str, tmp_dir: str) -> List[str]:
    """
    Split *audio_path* into chunks of at most CHUNK_MAX_MB.

    Chunks are written to *tmp_dir*. If the file is already small enough,
    ``[audio_path]`` is returned unchanged and no files are created.

    Args:
        audio_path: Path to the audio file to split.
        tmp_dir:    Directory where chunk files will be written.

    Returns:
        Ordered list of chunk paths (may be ``[audio_path]`` for small files).

    Raises:
        AudioError: If FFprobe or FFmpeg fails.
    """
    size_mb = os.path.getsize(audio_path) / (1024 * 1024)
    if size_mb <= CHUNK_MAX_MB:
        return [audio_path]

    logger.info("Audio is %.1f MB — splitting into %d-MB chunks", size_mb, CHUNK_MAX_MB)
    duration = get_duration(audio_path)

    ratio = CHUNK_MAX_MB / size_mb
    chunk_dur = max(duration * ratio, 60.0)  # at least 1 minute per chunk
    num_chunks = math.ceil(duration / chunk_dur)

    base = os.path.splitext(os.path.basename(audio_path))[0]
    chunks: List[str] = []

    for idx in range(num_chunks):
        start = idx * chunk_dur
        chunk_path = os.path.join(tmp_dir, f"{base}_chunk{idx:03d}.mp3")
        cmd = [
            "ffmpeg", "-i", audio_path,
            "-ss", str(start), "-t", str(chunk_dur),
            "-acodec", "copy", "-y", chunk_path,
        ]
        try:
            _run_ffmpeg(cmd)
            mb = os.path.getsize(chunk_path) / (1024 * 1024)
            logger.debug("Chunk %d/%d: %.1f MB", idx + 1, num_chunks, mb)
            chunks.append(chunk_path)
        except AudioError as exc:
            logger.warning("Skipping chunk %d: %s", idx, exc)

    return chunks or [audio_path]
