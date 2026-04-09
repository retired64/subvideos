"""
config.py — Centralised configuration with environment-variable support.

All settings can be overridden via environment variables so that sensitive
values (API keys) never need to touch the filesystem.

Priority order (highest → lowest):
  1. Environment variable
  2. Key file on disk (legacy support)
  3. Built-in default
"""

import logging
import os
from typing import Optional

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# API key loading
# ---------------------------------------------------------------------------

_KEY_FILE_CANDIDATES = [
    "api_key.txt",
    ".groq_api_key",
    os.path.expanduser("~/.groq_api_key"),
    "key",
]


class ConfigError(Exception):
    """Raised when required configuration is missing or invalid."""


def load_api_key() -> str:
    """
    Load the Groq API key.

    Checks ``GROQ_API_KEY`` environment variable first, then falls back to
    known key-file locations.

    Returns:
        The API key string.

    Raises:
        ConfigError: If no key can be found.
    """
    # 1. Environment variable (preferred — never stored on disk)
    key = os.environ.get("GROQ_API_KEY", "").strip()
    if key:
        logger.debug("API key loaded from environment variable GROQ_API_KEY.")
        return key

    # 2. Key files (legacy / convenience)
    for path in _KEY_FILE_CANDIDATES:
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    key = fh.read().strip()
                if key:
                    logger.info("API key loaded from file: %s", path)
                    return key
            except OSError as exc:
                logger.warning("Could not read %s: %s", path, exc)

    raise ConfigError(
        "Groq API key not found.\n"
        "  Option A (recommended): export GROQ_API_KEY=your_key_here\n"
        "  Option B (legacy):      create a file named api_key.txt with your key\n"
        "Get your key at https://console.groq.com"
    )


# ---------------------------------------------------------------------------
# Runtime settings (overridable via env vars)
# ---------------------------------------------------------------------------

def _int_env(name: str, default: int) -> int:
    try:
        return int(os.environ[name])
    except (KeyError, ValueError):
        return default


def _float_env(name: str, default: float) -> float:
    try:
        return float(os.environ[name])
    except (KeyError, ValueError):
        return default


class Settings:
    """Immutable snapshot of runtime configuration."""

    chunk_max_mb: int = _int_env("SUBTITULOS_CHUNK_MAX_MB", 8)
    batch_size: int = _int_env("SUBTITULOS_BATCH_SIZE", 10)
    max_retries: int = _int_env("SUBTITULOS_MAX_RETRIES", 6)
    checkpoint_dir: str = os.environ.get("SUBTITULOS_CACHE_DIR", ".subtitulos_cache")
    log_level: str = os.environ.get("SUBTITULOS_LOG_LEVEL", "INFO")
    log_file: Optional[str] = os.environ.get("SUBTITULOS_LOG_FILE")  # None → stderr only


settings = Settings()
