"""
tests/test_srt.py — Unit tests for SRT generation.
"""

import os
import sys
import tempfile
import unittest

# Allow running tests from the repo root
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from subtitulos_v3.srt import _format_timestamp, _prevent_overlaps, write_srt


class TestFormatTimestamp(unittest.TestCase):
    def test_zero(self):
        self.assertEqual(_format_timestamp(0.0), "00:00:00,000")

    def test_one_hour(self):
        self.assertEqual(_format_timestamp(3600.0), "01:00:00,000")

    def test_milliseconds(self):
        self.assertEqual(_format_timestamp(1.5), "00:00:01,500")

    def test_rounding(self):
        # 1.9999 should round to 2.000
        result = _format_timestamp(1.9999)
        self.assertEqual(result, "00:00:02,000")


class TestPreventOverlaps(unittest.TestCase):
    def _seg(self, start, end, text="x"):
        return {"start": start, "end": end, "text": text}

    def test_no_overlap(self):
        segs = [self._seg(0, 1), self._seg(2, 3)]
        fixed = _prevent_overlaps(segs)
        self.assertEqual(fixed[0]["end"], 1)

    def test_overlap_fixed(self):
        segs = [self._seg(0, 3), self._seg(2, 4)]
        fixed = _prevent_overlaps(segs)
        self.assertLess(fixed[0]["end"], 2)  # must end before next starts

    def test_single_segment(self):
        segs = [self._seg(0, 5)]
        fixed = _prevent_overlaps(segs)
        self.assertEqual(fixed[0]["end"], 5)


class TestWriteSrt(unittest.TestCase):
    def test_output_format(self):
        segs = [
            {"start": 0.0, "end": 1.5, "text": "Hello"},
            {"start": 2.0, "end": 3.0, "text": "World"},
        ]
        with tempfile.NamedTemporaryFile(mode="r", suffix=".srt", delete=False, encoding="utf-8-sig") as f:
            path = f.name
        try:
            write_srt(segs, path)
            content = open(path, encoding="utf-8-sig").read()
            self.assertIn("1\n", content)
            self.assertIn("00:00:00,000 --> 00:00:01,500", content)
            self.assertIn("Hello", content)
        finally:
            os.unlink(path)

    def test_escape_special_chars(self):
        segs = [{"start": 0.0, "end": 1.0, "text": "A & B <tag>"}]
        with tempfile.NamedTemporaryFile(mode="r", suffix=".srt", delete=False, encoding="utf-8-sig") as f:
            path = f.name
        try:
            write_srt(segs, path)
            content = open(path, encoding="utf-8-sig").read()
            self.assertIn("&amp;", content)
            self.assertIn("&lt;tag&gt;", content)
        finally:
            os.unlink(path)


if __name__ == "__main__":
    unittest.main()
