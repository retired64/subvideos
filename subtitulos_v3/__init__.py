"""
subtitulos_v3 — Spanish subtitle generator.

Modules:
    audio          FFmpeg audio extraction and chunking
    checkpoint     SQLite-backed resume/checkpoint system
    config         Configuration and API key loading
    network        Retries, circuit breaker, connectivity helpers
    srt            SRT file generation
    transcription  Whisper-based transcription via Groq
    translation    LLM-based translation via Groq

Entry point:
    python -m subtitulos_v3 video.mp4 ru
"""

__version__ = "3.0.0"
