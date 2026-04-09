"""
network.py — Network resilience utilities.

Provides:
  • Dynamic timeout calculation based on file size
  • Connectivity checks and blocking wait
  • Exponential-backoff retry decorator
  • Circuit breaker pattern
"""

import functools
import logging
import random
import socket
import threading
import time
from typing import Any, Callable, Tuple, Type, TypeVar

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Default configuration (can be overridden via config.py or env vars)
# ---------------------------------------------------------------------------

MIN_SPEED_BPS: int = 6_750          # 54 kbps expressed as bytes/second
BASE_TRANSCRIPTION_TIMEOUT: int = 120
BASE_TRANSLATION_TIMEOUT: int = 45
PING_TIMEOUT: int = 5

MAX_RETRIES: int = 6
BACKOFF_BASE: float = 2.0
BACKOFF_MAX: float = 120.0
JITTER_FACTOR: float = 0.3

CIRCUIT_FAILURE_THRESHOLD: int = 4
CIRCUIT_RESET_TIME: float = 60.0

F = TypeVar("F", bound=Callable[..., Any])

# ---------------------------------------------------------------------------
# Dynamic timeout
# ---------------------------------------------------------------------------


def dynamic_timeout(file_path: str, speed_bps: int = MIN_SPEED_BPS) -> int:
    """
    Compute a conservative upload/API timeout for *file_path*.

    Formula::

        timeout = (file_bytes / speed_bps) * safety_factor + overhead_base

    Clamped to [BASE_TRANSCRIPTION_TIMEOUT, 900] seconds.
    """
    try:
        size = os.path.getsize(file_path)
    except OSError:
        return BASE_TRANSCRIPTION_TIMEOUT

    transfer_secs = size / speed_bps
    timeout = int(transfer_secs * 3.0 + 30)
    timeout = max(timeout, BASE_TRANSCRIPTION_TIMEOUT)
    timeout = min(timeout, 900)
    logger.debug(
        "Dynamic timeout for %s (%.1f MB): %ds",
        file_path,
        size / (1024 * 1024),
        timeout,
    )
    return timeout


# ---------------------------------------------------------------------------
# Connectivity helpers
# ---------------------------------------------------------------------------

import os  # noqa: E402 — imported late to keep the module header clean


def check_connectivity(host: str = "api.groq.com", port: int = 443) -> bool:
    """Return True if a TCP connection to *host*:*port* succeeds."""
    try:
        sock = socket.create_connection((host, port), timeout=PING_TIMEOUT)
        sock.close()
        return True
    except (socket.timeout, socket.error, OSError):
        return False


def wait_for_connectivity(
    attempts: int = 20,
    base_interval: float = 10.0,
    host: str = "api.groq.com",
) -> None:
    """
    Block until connectivity to *host* is restored, or raise RuntimeError.

    Uses linearly increasing back-off (capped at 120 s) to avoid hammering a
    down server.
    """
    for i in range(1, attempts + 1):
        if check_connectivity(host):
            if i > 1:
                logger.info("Connectivity restored on attempt %d.", i)
            return
        wait = min(base_interval * i, 120.0)
        logger.warning(
            "No connection to %s — attempt %d/%d — retrying in %.0fs",
            host, i, attempts, wait,
        )
        time.sleep(wait)
    raise RuntimeError(
        f"No connection to {host} after {attempts} attempts. "
        "Check your internet connection and re-run the script."
    )


# ---------------------------------------------------------------------------
# Retry decorator
# ---------------------------------------------------------------------------


def with_retries(
    max_attempts: int = MAX_RETRIES,
    backoff_base: float = BACKOFF_BASE,
    backoff_max: float = BACKOFF_MAX,
    jitter: float = JITTER_FACTOR,
    fatal_exceptions: Tuple[Type[BaseException], ...] = (KeyboardInterrupt, SystemExit),
    label: str = "",
) -> Callable[[F], F]:
    """
    Decorator: retry *func* up to *max_attempts* times with exponential backoff.

    Wait formula::

        t = min(backoff_base ** attempt, backoff_max) * (1 ± jitter)

    *fatal_exceptions* are never retried.

    Example::

        @with_retries(label="Whisper-API")
        def call_whisper(...): ...
    """
    def decorator(func: F) -> F:
        @functools.wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            name = label or func.__name__
            for attempt in range(1, max_attempts + 1):
                try:
                    return func(*args, **kwargs)
                except fatal_exceptions:
                    raise
                except Exception as exc:
                    if attempt == max_attempts:
                        logger.error("[%s] Failed after %d attempts: %s", name, max_attempts, exc)
                        raise
                    base_wait = min(backoff_base ** attempt, backoff_max)
                    variation = base_wait * jitter * random.uniform(-1, 1)
                    wait = max(1.0, base_wait + variation)
                    logger.warning(
                        "[%s] Attempt %d/%d failed (%s: %s) — retrying in %.1fs",
                        name, attempt, max_attempts, type(exc).__name__, exc, wait,
                    )
                    time.sleep(wait)
        return wrapper  # type: ignore[return-value]
    return decorator


# ---------------------------------------------------------------------------
# Circuit breaker
# ---------------------------------------------------------------------------


class CircuitBreaker:
    """
    Three-state circuit breaker (CLOSED → OPEN → HALF-OPEN).

    Prevents cascading failures when a downstream service is unavailable,
    saving API quota and reducing unnecessary load.

    States
    ------
    CLOSED     — normal operation.
    OPEN       — too many failures; calls are rejected immediately.
    HALF-OPEN  — after reset timeout; one probe call is allowed.
    """

    _CLOSED = "CLOSED"
    _OPEN = "OPEN"
    _HALF_OPEN = "HALF-OPEN"

    def __init__(
        self,
        threshold: int = CIRCUIT_FAILURE_THRESHOLD,
        reset_time: float = CIRCUIT_RESET_TIME,
        name: str = "CircuitBreaker",
    ) -> None:
        self.name = name
        self._threshold = threshold
        self._reset_time = reset_time
        self._state = self._CLOSED
        self._failures = 0
        self._last_failure: float = 0.0
        self._lock = threading.Lock()

    # --- State machine ------------------------------------------------

    @property
    def state(self) -> str:
        with self._lock:
            if self._state == self._OPEN:
                if time.time() - self._last_failure >= self._reset_time:
                    self._state = self._HALF_OPEN
                    logger.info("[%s] Circuit → HALF-OPEN (probing…)", self.name)
            return self._state

    def record_success(self) -> None:
        with self._lock:
            if self._state != self._CLOSED:
                logger.info("[%s] Circuit → CLOSED (recovered)", self.name)
            self._failures = 0
            self._state = self._CLOSED

    def record_failure(self) -> None:
        with self._lock:
            self._failures += 1
            self._last_failure = time.time()
            if self._failures >= self._threshold and self._state != self._OPEN:
                logger.warning(
                    "[%s] Circuit → OPEN (%d failures — pausing %.0fs)",
                    self.name, self._failures, self._reset_time,
                )
                self._state = self._OPEN

    def can_call(self) -> bool:
        s = self.state
        if s in (self._CLOSED, self._HALF_OPEN):
            return True
        remaining = self._reset_time - (time.time() - self._last_failure)
        logger.warning("[%s] Circuit OPEN — retry in %.0fs", self.name, remaining)
        return False

    # --- Use as decorator --------------------------------------------

    def __call__(self, func: F) -> F:
        @functools.wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            if not self.can_call():
                raise RuntimeError(f"[{self.name}] Circuit OPEN — call blocked")
            try:
                result = func(*args, **kwargs)
                self.record_success()
                return result
            except Exception:
                self.record_failure()
                raise
        return wrapper  # type: ignore[return-value]
