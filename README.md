# subtitulos_v3

A command-line tool that generates Spanish subtitle files (.srt) from any video file. It transcribes the audio using Whisper via the Groq API and then translates the result to Spanish using an LLM. The whole process is designed to survive slow or unstable internet connections — if it crashes halfway through, you re-run the same command and it picks up exactly where it left off.

---

## What it does

You give it a video and a source language. It extracts the audio, sends it to Whisper for transcription with timestamps, translates those segments to Spanish, and writes a properly formatted .srt file next to your video.

It handles large files by splitting the audio into chunks before uploading. It retries failed API calls automatically with exponential backoff. It saves progress after every batch so a dropped connection or a power cut does not mean starting over.

---

## Requirements

- Python 3.11 or higher
- FFmpeg installed and available in your PATH
- A Groq API key (free tier works fine for most videos)

FFmpeg installation:

```bash
# Ubuntu / Debian
sudo apt install ffmpeg

# macOS
brew install ffmpeg

# Windows
# Download from https://ffmpeg.org/download.html and add to PATH
```

---

## Installation

Clone the repository and install the Python dependency:

```bash
git clone https://github.com/retired64/subvideos.git
cd subvideos
pip install -r requirements.txt
```

There is only one dependency: the `groq` Python SDK.

---

## API key setup

The tool reads your Groq API key in this order of priority:

**Option 1 — environment variable (recommended)**

```bash
export GROQ_API_KEY=gsk_xxxxxxxxxxxxxxxxxxxx
```

Add that line to your `.bashrc` or `.zshrc` so you do not have to repeat it every session.

**Option 2 — key file (legacy)**

Create a file named `api_key.txt` in the directory where you run the script and paste your key in it:

```
gsk_xxxxxxxxxxxxxxxxxxxx
```

The tool also checks `.groq_api_key` and `~/.groq_api_key` if you prefer to keep the key in your home directory.

Do not commit any of these files to version control. Add them to `.gitignore`:

```
api_key.txt
.groq_api_key
.subtitulos_cache/
```

Get your API key at https://console.groq.com.

---

## Basic usage

```bash
python -m subtitulos_v3 video.mp4 ru
```

The first argument is the video file. The second is the source language as a BCP-47 code. The output .srt file is written to the same directory as the video with `.es.srt` appended to the base name.

```
video.mp4  →  video.es.srt
```

Common language codes:

| Code | Language   | Code | Language   |
|------|------------|------|------------|
| en   | English    | ru   | Russian    |
| fr   | French     | de   | German     |
| it   | Italian    | pt   | Portuguese |
| ja   | Japanese   | zh   | Chinese    |
| ko   | Korean     | ar   | Arabic     |

---

## Examples

Translate a Russian documentary:

```bash
python -m subtitulos_v3 documentary.mp4 ru
```

Translate an English lecture, with more verbose logging written to a file:

```bash
python -m subtitulos_v3 lecture.mp4 en --log-level DEBUG --log-file lecture.log
```

Translate a French film with a larger batch size to speed up translation (good for stable connections):

```bash
python -m subtitulos_v3 film.mkv fr --batch-size 14
```

Resume an interrupted job — just re-run the exact same command:

```bash
python -m subtitulos_v3 video.mp4 ru
# Progress saved. Re-run to resume from checkpoint: .subtitulos_cache/a3f1b2c4_ru.db
python -m subtitulos_v3 video.mp4 ru  # continues from where it left off
```

Keep the checkpoint after completion (useful if you want to re-generate the SRT without re-transcribing):

```bash
python -m subtitulos_v3 video.mp4 en --keep-cache
```

---

## CLI options

```
usage: subtitulos [-h] [--batch-size N] [--chunk-mb MB]
                  [--log-level {DEBUG,INFO,WARNING,ERROR}]
                  [--log-file PATH] [--keep-cache]
                  video language

positional arguments:
  video                 Path to the input video file
  language              Source language BCP-47 code (e.g. ru, en, fr)

optional arguments:
  --batch-size N        Initial translation batch size (default: 10)
  --chunk-mb MB         Max audio chunk size in MB (default: 8)
  --log-level LEVEL     Logging verbosity (default: INFO)
  --log-file PATH       Also write logs to this file
  --keep-cache          Do not delete checkpoint after completion
```

---

## Environment variables

All settings can be configured via environment variables, which is useful for CI environments or Docker containers where you do not want to pass arguments every time.

| Variable                  | Default              | Description                                      |
|---------------------------|----------------------|--------------------------------------------------|
| `GROQ_API_KEY`            | —                    | Groq API key (required if no key file exists)    |
| `SUBTITULOS_BATCH_SIZE`   | 10                   | Initial translation batch size                   |
| `SUBTITULOS_CHUNK_MAX_MB` | 8                    | Max audio chunk size in MB                       |
| `SUBTITULOS_MAX_RETRIES`  | 6                    | Max retry attempts per API call                  |
| `SUBTITULOS_CACHE_DIR`    | `.subtitulos_cache`  | Directory for checkpoint databases               |
| `SUBTITULOS_LOG_LEVEL`    | INFO                 | Logging level                                    |
| `SUBTITULOS_LOG_FILE`     | —                    | Path to an optional log file                     |

Example for a Docker environment:

```bash
docker run --rm \
  -e GROQ_API_KEY=gsk_xxx \
  -e SUBTITULOS_LOG_LEVEL=WARNING \
  -v /videos:/videos \
  subtitulos python -m subtitulos_v3 /videos/film.mp4 ru
```

---

## Project structure

```
subtitulos_v3/
├── subtitulos_v3/
│   ├── __init__.py         Package metadata and version
│   ├── __main__.py         Entry point for python -m subtitulos_v3
│   ├── main.py             CLI argument parsing and pipeline orchestration
│   ├── audio.py            FFmpeg audio extraction and chunk splitting
│   ├── checkpoint.py       SQLite-backed progress persistence and resume
│   ├── config.py           API key loading and settings from env vars
│   ├── network.py          Retry decorator, circuit breaker, connectivity helpers
│   ├── srt.py              SRT file formatting and writing
│   ├── transcription.py    Whisper API calls with offset correction
│   └── translation.py      LLM translation with batch management and filtering
├── tests/
│   ├── test_checkpoint.py  Tests for SQLite checkpoint roundtrip
│   ├── test_network.py     Tests for retry logic and circuit breaker states
│   ├── test_srt.py         Tests for timestamp formatting and overlap prevention
│   └── test_translation.py Tests for segment filtering and translation cleaning
└── requirements.txt
```

### What each module is responsible for

**audio.py** — Everything FFmpeg. Extracts a mono 16 kHz 64 kbps MP3 from the video (small file, good enough for Whisper). If the resulting audio exceeds the chunk size limit, it splits it into sequential chunks using `ffmpeg -acodec copy` so there is no re-encoding cost. If FFmpeg is not installed or fails, it raises `AudioError` with a human-readable message.

**checkpoint.py** — Saves progress to a SQLite database in `.subtitulos_cache/`. Each job gets its own database named after a hash of the first 512 KB of the video file plus the source language, so two different jobs never collide. Stores the full transcription once and each translated batch individually. On resume, the transcription step is skipped entirely and only untranslated batches are sent to the API.

**config.py** — Loads the API key and runtime settings. Checks the environment variable first, then falls back to key files on disk. Raises `ConfigError` with clear instructions if nothing is found. All numeric settings can be overridden via environment variables without touching code.

**network.py** — Provides the `@with_retries` decorator (exponential backoff with jitter) and the `CircuitBreaker` class. The circuit breaker opens after four consecutive failures and stops sending requests for 60 seconds, preventing the tool from hammering a down API and burning through rate limits. Also provides `wait_for_connectivity()`, which blocks and retries until a TCP connection to `api.groq.com:443` succeeds.

**transcription.py** — Sends audio chunks to the Whisper `whisper-large-v3-turbo` model. Corrects timestamps for each chunk by adding the cumulative duration of previous chunks. Uses a per-file dynamic timeout so a large chunk on a slow connection does not time out prematurely.

**translation.py** — Filters out noise and Whisper hallucinations before sending anything to the LLM. Sends segments in numbered batches (`[0] text`, `[1] text`, ...) and parses the LLM response back to individual segments. Batch size starts at 10 and adjusts dynamically: grows by 1 on success (up to 15), halves on failure (floor 3). After three consecutive failures it calls `wait_for_connectivity()` before retrying.

**srt.py** — Formats segment timestamps to `HH:MM:SS,mmm`, prevents overlapping subtitles by capping end times, escapes `&`, `<`, `>` characters, and writes the file as UTF-8 with BOM for compatibility with VLC, MPV, and Windows Media Player.

**main.py** — Parses CLI arguments, calls the modules in order, handles exceptions at the top level (no `sys.exit` in library code), and manages the temporary directory for audio files using `tempfile.TemporaryDirectory` so chunks are always cleaned up on exit.

---

## How checkpointing works

When transcription completes, the full segment list is saved to the SQLite database. When each translation batch completes, it is saved immediately. If the process dies at any point:

- If it dies during transcription, it restarts transcription from scratch (Whisper calls are fast relative to translation).
- If it dies during translation, it reloads the transcription from the database and skips all already-translated batches.

The database is deleted automatically on successful completion unless you pass `--keep-cache`. Old databases (older than 30 days) are purged at the start of each run.

---

## Running the tests

```bash
python -m pytest tests/ -v
```

Or with the standard library runner if you do not have pytest:

```bash
python -m unittest discover tests/
```

The tests do not make any network calls or require FFmpeg. They test the SRT formatting logic, retry and circuit breaker behaviour, segment filtering heuristics, and checkpoint read/write roundtrips using a temporary directory.

---

## Supported video formats

Any container that FFmpeg can read: mp4, mkv, avi, mov, webm, flv, and others. The audio track format does not matter — FFmpeg handles the conversion.

---

## Limitations

- Output language is always Spanish. The translation prompt and model are hardcoded for Spanish. Adapting to other output languages requires editing `translation.py`.
- The tool transcribes the primary audio track. Multi-track files (e.g. a film with separate audio streams) will use the default stream selected by FFmpeg.
- Very long videos (several hours) will generate large checkpoints and may hit Groq's rate limits. If you hit rate limits, reduce `--batch-size` to slow down the translation phase.
- Groq's free tier has per-minute and per-day token limits. If you exceed them the retry logic will keep trying until the rate limit window resets, which could mean waiting several minutes between batches.

---

## License

MIT


## Run the app

### uv

Run as a desktop app:

```bash
uv run flet run
```

Run as a web app:

```bash
uv run flet run --web
```

For more details on running the app, refer to the [Getting Started Guide](https://flet.dev/docs/).

## Build the app

### Android

```bash
flet build apk -v
```

For more details on building and signing `.apk` or `.aab`, refer to the [Android Packaging Guide](https://flet.dev/docs/publish/android/).

### iOS

```bash
flet build ipa -v
```

For more details on building and signing `.ipa`, refer to the [iOS Packaging Guide](https://flet.dev/docs/publish/ios/).

### macOS

```bash
flet build macos -v
```

For more details on building macOS package, refer to the [macOS Packaging Guide](https://flet.dev/docs/publish/macos/).

### Linux

```bash
flet build linux -v
```

For more details on building Linux package, refer to the [Linux Packaging Guide](https://flet.dev/docs/publish/linux/).

### Windows

```bash
flet build windows -v
```

For more details on building Windows package, refer to the [Windows Packaging Guide](https://flet.dev/docs/publish/windows/).

### Web

```bash
flet build web -v
```

For more details on building Web app, refer to the [Web Packaging Guide](https://flet.dev/docs/publish/web/).
