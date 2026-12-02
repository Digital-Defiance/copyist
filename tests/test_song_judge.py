"""`copyist evaluate` (copyist/song_judge.py): set-up errors in plain English, and the table it prints.
SongEval itself is optional and never runs in the tests."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from copyist import song_judge


class SetupTests(unittest.TestCase):
    def test_missing_songeval_says_how_to_set_it_up(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"COPYIST_SONGEVAL_DIR": tmp}):
            with self.assertRaises(song_judge.EvaluateError) as cm:
                song_judge.find_songeval()
        self.assertIn("setup-songeval.sh", str(cm.exception))

    def test_finds_a_complete_setup(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"COPYIST_SONGEVAL_DIR": tmp}):
            for f in ("env/bin/python", "src/ckpt/model.safetensors"):
                p = Path(tmp) / f
                p.parent.mkdir(parents=True)
                p.write_text("")
            python, src = song_judge.find_songeval()
        self.assertEqual(src, Path(tmp) / "src")


class TableTests(unittest.TestCase):
    def test_one_row_per_file_with_every_axis(self):
        row = {"path": "/x/take.wav", **{a: 3.0 for a in song_judge.AXES}}
        lines = song_judge.table([row]).splitlines()
        self.assertEqual(len(lines), 3)
        self.assertTrue(lines[2].startswith("| take.wav | 3.00"))
        self.assertEqual(lines[2].count("|"), len(song_judge.AXES) + 2)


if __name__ == "__main__":
    unittest.main()
