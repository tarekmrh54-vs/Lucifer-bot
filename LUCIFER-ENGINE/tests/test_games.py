from __future__ import annotations

import unittest

from lucifer_engine.games import (
    ANSWERS_8BALL,
    DARES,
    FLAGS,
    QUESTIONS,
    TRUTHS,
    normalize_answer,
    pick,
)


class GamesDataTest(unittest.TestCase):
    def test_eightball_answers(self):
        self.assertEqual(len(ANSWERS_8BALL), 16)
        self.assertTrue(all(isinstance(a, str) and a for a in ANSWERS_8BALL))

    def test_flags(self):
        self.assertEqual(len(FLAGS), 63)
        for entry in FLAGS:
            self.assertIn("flag", entry)
            self.assertTrue(entry["names"])

    def test_truths_and_dares(self):
        self.assertEqual(len(TRUTHS), 20)
        self.assertEqual(len(DARES), 20)

    def test_questions(self):
        self.assertEqual(len(QUESTIONS), 30)
        for question in QUESTIONS:
            self.assertIn("q", question)
            self.assertIsInstance(question["a"], bool)

    def test_pick_uses_random_fn(self):
        self.assertEqual(pick(["a", "b", "c"], random_fn=lambda: 0), "a")
        self.assertEqual(pick(["a", "b", "c"], random_fn=lambda: 0.999), "c")

    def test_normalize_answer_arabic_variants(self):
        self.assertEqual(
            normalize_answer("  ALGERIA "), normalize_answer("algeria")
        )
        self.assertEqual(normalize_answer("إيران"), normalize_answer("ايران"))
        self.assertEqual(normalize_answer("مدرسة"), normalize_answer("مدرسه"))


if __name__ == "__main__":
    unittest.main()
