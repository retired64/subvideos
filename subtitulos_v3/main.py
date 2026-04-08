"""
main.py — CLI entry point for the Spanish subtitle generator.

Usage:
    python -m subtitulos_v3 <video.mp4> <source-language>
    python main.py video.mp4 ru

Common source languages:
    en  English      ru  Russian     fr  French
    de  German       ja  Japanese    zh  Chinese
    pt  Portuguese   it  Italian     ko  Korean

If the process is interrupted, re-run with the same arguments — it will
resume from the last successful checkpoint.
"""

import argparse
import logging
import os
import sys
import tempfile

from .audio import AudioError, extract_audio, split_audio
from .checkpoint import CheckpointManager
from .config import ConfigError, Settings, load_api_key, settings
from .srt import write_srt
from .transcription import TranscriptionError, transcribe
from .translation import translate


# ---------------------------------------------------------------------------
# Logging setup
# ---------------------------------------------------------------------------

def _setup_logging(level: str, log_file: str | None) -> None:
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    if log_file:
        handlers.append(logging.FileHandler(log_file, encoding="utf-8"))
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
        handlers=handlers,
    )


# ---------------------------------------------------------------------------
# CLI argument parsing
# ---------------------------------------------------------------------------

def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="subtitulos",
        description="Generate Spanish subtitles from a video file.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  subtitulos video.mp4 ru\n"
            "  subtitulos movie.mp4 en --batch-size 12\n"
            "  GROQ_API_KEY=gsk_... subtitulos film.mkv fr\n\n"
            "Tip: If interrupted, re-run the same command — it will resume automatically."
        ),
    )
    p.add_argument("video", help="Path to the input video file")
    p.add_argument("language", help="Source language BCP-47 code (e.g. ru, en, fr)")
    p.add_argument(
        "--batch-size",
        type=int,
        default=settings.batch_size,
        metavar="N",
        help=f"Initial translation batch size (default: {settings.batch_size})",
    )
    p.add_argument(
        "--chunk-mb",
        type=int,
        default=settings.chunk_max_mb,
        metavar="MB",
        help=f"Max audio chunk size in MB (default: {settings.chunk_max_mb})",
    )
    p.add_argument(
        "--log-level",
        default=settings.log_level,
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="Logging verbosity (default: INFO)",
    )
    p.add_argument("--log-file", metavar="PATH", help="Also write logs to this file")
    p.add_argument(
        "--keep-cache",
        action="store_true",
        help="Do not delete checkpoint after successful completion",
    )
    return p


# ---------------------------------------------------------------------------
# Main pipeline
# ---------------------------------------------------------------------------

def run(args: argparse.Namespace) -> int:
    """
    Execute the full subtitle generation pipeline.

    Returns an integer exit code (0 = success).
    """
    _setup_logging(args.log_level, args.log_file)

    logger = logging.getLogger(__name__)
    logger.info("=" * 60)
    logger.info("  SPANISH SUBTITLE GENERATOR v3")
    logger.info("  Resilient mode — slow/unstable network support")
    logger.info("=" * 60)

    # --- Validate inputs ------------------------------------------------
    if not os.path.exists(args.video):
        logger.error("Video file not found: %s", args.video)
        return 1

    try:
        api_key = load_api_key()
    except ConfigError as exc:
        logger.error("%s", exc)
        return 1

    base_name = os.path.splitext(args.video)[0]
    srt_path = f"{base_name}.es.srt"

    logger.info("Video:    %s", args.video)
    logger.info("Language: %s", args.language)
    logger.info("Output:   %s", srt_path)

    checkpoint = CheckpointManager(args.video, args.language)
    # Purge stale checkpoints from previous jobs
    checkpoint.purge_old(max_age_days=30)

    # --- Pipeline -------------------------------------------------------
    try:
        # 1. Extract audio
        with tempfile.TemporaryDirectory(prefix="subtitulos_") as tmp_dir:
            audio_path = os.path.join(tmp_dir, "audio.mp3")
            extract_audio(args.video, audio_path)

            # 2. Split into chunks if needed
            chunks = split_audio(audio_path, tmp_dir)

            # 3. Transcribe
            segments_orig = transcribe(
                audio_path=audio_path,
                language=args.language,
                checkpoint=checkpoint,
                api_key=api_key,
                chunks=chunks,
            )

        # 4. Translate
        segments_es = translate(
            segments=segments_orig,
            source_language=args.language,
            checkpoint=checkpoint,
            api_key=api_key,
            initial_batch_size=args.batch_size,
        )

        # 5. Write SRT
        write_srt(segments_es, srt_path)

    except AudioError as exc:
        logger.error("Audio error: %s", exc)
        return 1
    except TranscriptionError as exc:
        logger.error("Transcription error: %s", exc)
        logger.error("Progress saved. Re-run to resume from checkpoint: %s", checkpoint.db_path)
        return 1
    except RuntimeError as exc:
        logger.error("%s", exc)
        logger.error("Progress saved. Re-run to resume.")
        return 1

    # --- Clean up -------------------------------------------------------
    if not args.keep_cache:
        checkpoint.clear()

    logger.info("=" * 60)
    logger.info("✅  DONE")
    logger.info("=" * 60)
    logger.info("Generated: %s", srt_path)
    logger.info("Load the .srt in VLC, MPV, or any compatible media player.")
    return 0


def main() -> None:
    parser = _build_parser()
    args = parser.parse_args()
    sys.exit(run(args))


if __name__ == "__main__":
    main()
