"""
tests/test_checkpoint.py — Unit tests for SQLite checkpoint manager.
"""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

# Patch CHECKPOINT_DIR to use a temp directory for tests
import subtitulos_v3.checkpoint as cp_module


class TestCheckpointManager(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        cp_module.CHECKPOINT_DIR = self._tmp.name
        # Create a dummy video file
        self._video = os.path.join(self._tmp.name, "test.mp4")
        with open(self._video, "wb") as f:
            f.write(b"\x00" * 1024)
        self.cp = cp_module.CheckpointManager(self._video, "en")

    def tearDown(self):
        self._tmp.cleanup()

    def test_no_transcription_initially(self):
        self.assertFalse(self.cp.has_transcription())

    def test_save_and_load_transcription(self):
        segs = [{"start": 0.0, "end": 1.0, "text": "Hello"}]
        self.cp.save_transcription(segs)
        self.assertTrue(self.cp.has_transcription())
        loaded = self.cp.get_transcription()
        self.assertEqual(loaded, segs)

    def test_batch_roundtrip(self):
        batch = [{"start": 0.0, "end": 1.0, "text": "Hola"}]
        self.assertFalse(self.cp.batch_done(0))
        self.cp.save_batch(0, batch)
        self.assertTrue(self.cp.batch_done(0))
        self.assertEqual(self.cp.get_batch(0), batch)

    def test_clear_removes_db(self):
        db_path = self.cp.db_path
        self.cp.clear()
        self.assertFalse(os.path.exists(db_path))


if __name__ == "__main__":
    unittest.main()
