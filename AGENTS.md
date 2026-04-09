# Agent Instructions

This repository contains two independent components:

1. **CLI subtitle generator** (`subtitulos_v3/`) – main tool for generating Spanish subtitles from videos
2. **Flet desktop app** (`src/`) – simple demo app (placeholder)

## Dependencies

### System dependencies
- FFmpeg must be installed and available in PATH (required by CLI)
- Python 3.11+ (CLI), Python 3.10+ (Flet app)

### Python dependencies
- CLI: `groq>=1.1.2` (see `requirements.txt`)
- Flet app: `flet>=0.84.0` (see `pyproject.toml`)

A virtual environment `.venv` already exists; activate it with `source .venv/bin/activate`.

### API key
The CLI requires a Groq API key, provided via environment variable `GROQ_API_KEY` or key file (`api_key.txt`, `.groq_api_key`, `~/.groq_api_key`). Do not commit key files.

## CLI Tool

Entry point: `python -m subtitulos_v3 <video.mp4> <source-language>`

Example:
```bash
python -m subtitulos_v3 video.mp4 ru
```

Common source languages: `en`, `ru`, `fr`, `de`, `ja`, `zh`, `pt`, `it`, `ko`.

Options:
- `--batch-size N` – initial translation batch size (default 10)
- `--chunk-mb MB` – max audio chunk size in MB (default 8)
- `--log-level LEVEL` – DEBUG, INFO, WARNING, ERROR
- `--log-file PATH` – write logs to file
- `--keep-cache` – keep checkpoint database after completion

The tool is resilient: if interrupted, re‑run the same command to resume from the last checkpoint.

Checkpoint databases are stored in `.subtitulos_cache/` (excluded from git). Old databases (>30 days) are purged automatically.

## Flet App

A minimal Flet demo (`src/main.py`). Run with:

```bash
uv run flet run          # desktop
uv run flet run --web    # web
```

If `uv` is not installed, use `flet run` directly (ensure `flet` is installed in the environment).

The app does **not** integrate with the subtitle generator; it is a separate counter demo.

## Testing

Tests are written with `unittest`. Run all tests with:

```bash
python -m pytest tests/ -v       # using pytest (if installed)
python -m unittest discover tests/   # using standard library
```

Tests do not require network calls or FFmpeg.

## Environment Variables

All CLI settings can be configured via environment variables (see README). Key ones:

- `GROQ_API_KEY` – required
- `SUBTITULOS_BATCH_SIZE` – default 10
- `SUBTITULOS_CHUNK_MAX_MB` – default 8
- `SUBTITULOS_MAX_RETRIES` – default 6
- `SUBTITULOS_CACHE_DIR` – default `.subtitulos_cache`
- `SUBTITULOS_LOG_LEVEL` – default INFO
- `SUBTITULOS_LOG_FILE` – optional

## Additional Scripts

- `youtube_download.py` – utility to download YouTube videos (requires `yt‑dlp` submodule). Not required for core functionality.
- `youtube_download.md` – usage notes.

## Development Notes

- No linting or type‑checking configuration is present. Do not assume `ruff`, `mypy`, `black`, etc.
- No pre‑commit hooks or CI workflows.
- The `yt‑dlp/` directory is a git submodule (excluded from git via `.gitignore`).
- The `flet/` directory is a local copy of the Flet SDK (excluded via `.gitignore`).
- Large video files (`.mp4`, `.mkv`, etc.) are excluded from git; do not commit them.
- The Flet app’s `pyproject.toml` defines a dev dependency group (`dev`) with `flet‑cli`, `flet‑desktop`, `flet‑web`.
- The CLI tool does **not** have a `setup.py` or `pyproject.toml` entry point; it is run as a module.