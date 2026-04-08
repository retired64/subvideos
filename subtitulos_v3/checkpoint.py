"""
checkpoint.py — SQLite-backed checkpoint manager for resume support.

Replaces the original JSON-file approach, which could grow very large for
long videos. SQLite gives us atomic writes, efficient key lookups, and
a much smaller on-disk footprint.
"""

import hashlib
import json
import logging
import os
import sqlite3
import time
from typing import List, Optional

logger = logging.getLogger(__name__)

CHECKPOINT_DIR: str = ".subtitulos_cache"


class CheckpointError(Exception):
    """Raised when checkpoint persistence fails."""


class CheckpointManager:
    """
    Persists transcription and translation progress in a SQLite database.

    Schema
    ------
    kv(key TEXT PRIMARY KEY, value TEXT, updated_at INTEGER)

    Keys used:
      ``transcription``           — JSON-encoded list of original segments.
      ``batch:<offset>``          — JSON-encoded list of translated segments for
                                    the batch starting at *offset*.

    All writes are wrapped in an explicit transaction, so an interrupted
    ``INSERT OR REPLACE`` can never leave the database in a corrupt state.
    """

    def __init__(self, video_path: str, language: str):
        os.makedirs(CHECKPOINT_DIR, exist_ok=True)
        file_hash = self._hash_file(video_path)
        db_name = f"{file_hash}_{language}.db"
        self._db_path = os.path.join(CHECKPOINT_DIR, db_name)
        self._conn = self._open()

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _hash_file(path: str) -> str:
        """SHA-256 of the first 512 KB — fast even for multi-GB videos."""
        h = hashlib.sha256()
        try:
            with open(path, "rb") as fh:
                h.update(fh.read(524_288))
        except OSError:
            h.update(path.encode())
        return h.hexdigest()[:16]

    def _open(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._db_path, check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL")   # safe concurrent reads
        conn.execute("PRAGMA synchronous=NORMAL") # fast yet crash-safe
        conn.execute(
            "CREATE TABLE IF NOT EXISTS kv "
            "(key TEXT PRIMARY KEY, value TEXT, updated_at INTEGER)"
        )
        conn.commit()
        existing = conn.execute("SELECT COUNT(*) FROM kv").fetchone()[0]
        if existing:
            logger.info("Checkpoint found (%s rows) — will resume.", existing)
        return conn

    def _get(self, key: str) -> Optional[str]:
        row = self._conn.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        return row[0] if row else None

    def _set(self, key: str, value: str) -> None:
        now = int(time.time())
        with self._conn:
            self._conn.execute(
                "INSERT OR REPLACE INTO kv(key, value, updated_at) VALUES (?,?,?)",
                (key, value, now),
            )

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    @property
    def db_path(self) -> str:
        return self._db_path

    # --- Transcription ------------------------------------------------

    def has_transcription(self) -> bool:
        return self._get("transcription") is not None

    def get_transcription(self) -> List[dict]:
        raw = self._get("transcription")
        return json.loads(raw) if raw else []

    def save_transcription(self, segments: List[dict]) -> None:
        self._set("transcription", json.dumps(segments, ensure_ascii=False))
        logger.info("Transcription checkpoint saved (%d segments).", len(segments))

    # --- Translation batches ------------------------------------------

    def batch_done(self, offset: int) -> bool:
        return self._get(f"batch:{offset}") is not None

    def get_batch(self, offset: int) -> List[dict]:
        raw = self._get(f"batch:{offset}")
        return json.loads(raw) if raw else []

    def save_batch(self, offset: int, segments: List[dict]) -> None:
        self._set(f"batch:{offset}", json.dumps(segments, ensure_ascii=False))

    # --- Housekeeping -------------------------------------------------

    def clear(self) -> None:
        """Remove the checkpoint database after successful completion."""
        self._conn.close()
        try:
            os.remove(self._db_path)
            logger.info("Checkpoint removed (job complete).")
        except OSError:
            pass

    def purge_old(self, max_age_days: int = 30) -> None:
        """
        Delete checkpoint databases older than *max_age_days*.

        Call this from ``main()`` to prevent unbounded cache growth.
        """
        cutoff = time.time() - max_age_days * 86_400
        for fname in os.listdir(CHECKPOINT_DIR):
            if not fname.endswith(".db"):
                continue
            fpath = os.path.join(CHECKPOINT_DIR, fname)
            try:
                if os.path.getmtime(fpath) < cutoff:
                    os.remove(fpath)
                    logger.debug("Purged old checkpoint: %s", fname)
            except OSError:
                pass
