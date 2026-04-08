"""
tests/test_translation.py — Unit tests for segment filtering and translation helpers.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from subtitulos_v3.translation import (
    _clean_translation,
    filter_segments,
    is_valid_segment,
)


def _seg(text, start=0.0, end=2.0):
    return {"text": text, "start": start, "end": end}


class TestIsValidSegment(unittest.TestCase):
    def test_valid_english(self):
        self.assertTrue(is_valid_segment(_seg("Hello world"), "en"))

    def test_empty_text(self):
        self.assertFalse(is_valid_segment(_seg(""), "en"))

    def test_hallucination(self):
        self.assertFalse(is_valid_segment(_seg("thank you"), "en"))

    def test_whitelist_short(self):
        self.assertTrue(is_valid_segment(_seg("ok"), "en"))
        self.assertTrue(is_valid_segment(_seg("no"), "en"))

    def test_too_short_and_brief(self):
        self.assertFalse(is_valid_segment(_seg("X", start=0, end=0.3), "en"))

    def test_cyrillic_kept_for_russian(self):
        self.assertTrue(is_valid_segment(_seg("Привет мир"), "ru"))

    def test_cyrillic_removed_for_english(self):
        self.assertFalse(is_valid_segment(_seg("Привет мир"), "en"))


class TestFilterSegments(unittest.TestCase):
    def test_mixed_valid_invalid(self):
        segs = [_seg("Hello world"), _seg(""), _seg("thank you")]
        result = filter_segments(segs, "en")
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["text"], "Hello world")


class TestCleanTranslation(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(_clean_translation("Hola mundo"), "Hola mundo")

    def test_invalid_phrase(self):
        self.assertIsNone(_clean_translation("muy corto"))

    def test_empty(self):
        self.assertIsNone(_clean_translation(""))

    def test_strips_whitespace(self):
        self.assertEqual(_clean_translation("  hola  "), "hola")


if __name__ == "__main__":
    unittest.main()
