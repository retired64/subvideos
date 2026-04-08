"""
tests/test_network.py — Unit tests for retry decorator and circuit breaker.
"""

import os
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from subtitulos_v3.network import CircuitBreaker, with_retries


class TestWithRetries(unittest.TestCase):
    def test_succeeds_first_try(self):
        calls = []

        @with_retries(max_attempts=3, label="test")
        def ok():
            calls.append(1)
            return "ok"

        self.assertEqual(ok(), "ok")
        self.assertEqual(len(calls), 1)

    def test_retries_on_failure(self):
        calls = []

        @with_retries(max_attempts=3, backoff_base=0.01, label="test")
        def flaky():
            calls.append(1)
            if len(calls) < 3:
                raise ValueError("not yet")
            return "done"

        self.assertEqual(flaky(), "done")
        self.assertEqual(len(calls), 3)

    def test_raises_after_max_attempts(self):
        @with_retries(max_attempts=2, backoff_base=0.01, label="test")
        def always_fails():
            raise RuntimeError("boom")

        with self.assertRaises(RuntimeError):
            always_fails()

    def test_fatal_exception_not_retried(self):
        calls = []

        @with_retries(max_attempts=5, label="test")
        def interrupt():
            calls.append(1)
            raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            interrupt()
        self.assertEqual(len(calls), 1)


class TestCircuitBreaker(unittest.TestCase):
    def test_opens_after_threshold(self):
        cb = CircuitBreaker(threshold=3, reset_time=60, name="test")

        @cb
        def fail():
            raise ValueError("oops")

        for _ in range(3):
            try:
                fail()
            except ValueError:
                pass

        self.assertFalse(cb.can_call())

    def test_half_open_after_reset(self):
        cb = CircuitBreaker(threshold=2, reset_time=0.05, name="test")
        cb.record_failure()
        cb.record_failure()
        self.assertFalse(cb.can_call())
        time.sleep(0.1)
        self.assertTrue(cb.can_call())  # half-open

    def test_closed_after_success(self):
        cb = CircuitBreaker(threshold=3, reset_time=0.01, name="test")
        cb.record_failure()
        cb.record_failure()
        cb.record_failure()
        time.sleep(0.05)
        cb.record_success()
        self.assertTrue(cb.can_call())


if __name__ == "__main__":
    unittest.main()
