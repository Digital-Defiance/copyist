"""The audio-language judges (copyist/llm_judge.py): reading the models' answers, and set-up errors."""
import os
import tempfile
import unittest
from unittest import mock

from copyist import llm_judge


class ParseTests(unittest.TestCase):
    def test_reads_json_ratings_and_comment(self):
        row = llm_judge.parse('Sure: {"pitch": 8, "vocal_naturalness": 6, "musicality": 7, '
                              '"audio_quality": 9, "overall": 7, "comment": "Clean but stiff."}')
        self.assertEqual(row["pitch"], 8)
        self.assertEqual(row["comment"], "Clean but stiff.")
        self.assertAlmostEqual(row["Mean"], 7.4)

    def test_out_of_range_ratings_are_dropped(self):
        row = llm_judge.parse('{"pitch": 0, "overall": 11, "musicality": 5}')
        self.assertNotIn("pitch", row)
        self.assertNotIn("overall", row)
        self.assertEqual(row["Mean"], 5)

    def test_falls_back_to_plain_text_ratings(self):
        row = llm_judge.parse("Pitch: 4\nOverall = 3")
        self.assertEqual((row["pitch"], row["overall"]), (4, 3))

    def test_no_ratings_gives_no_mean(self):
        self.assertIsNone(llm_judge.parse("I can't hear anything.")["Mean"])


class SetupTests(unittest.TestCase):
    def test_missing_judge_says_how_to_set_it_up(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"COPYIST_JUDGE_DIR": tmp}):
            with self.assertRaises(llm_judge.JudgeError) as cm:
                llm_judge.find("flamingo")
        self.assertIn("setup-judges.sh flamingo", str(cm.exception))


class TableTests(unittest.TestCase):
    def test_missing_ratings_show_a_dash(self):
        text = llm_judge.table([{"path": "/a/b.wav", "pitch": 5.0, "Mean": 5.0, "comment": "a|b"}])
        self.assertIn("| b.wav | 5.0 | – |", text)
        self.assertIn("a/b", text)


if __name__ == "__main__":
    unittest.main()
