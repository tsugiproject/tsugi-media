"""Caption replacements within a cue and across adjacent cue boundaries."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tvutil.captions import apply_rules, load_rules
from tvutil.wrap import wrap_srt


def rules_from(text: str) -> list[tuple[str, str]]:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "sample-captions-replacements.txt"
        path.write_text(text, encoding="utf-8")
        return load_rules([path])


class CrossCueReplacementTests(unittest.TestCase):
    def test_phrase_split_across_adjacent_srt_cues(self) -> None:
        rules = rules_from("pie charm => PyCharm\n")
        before = (
            "1\n00:00:01,000 --> 00:00:02,000\nWe are going to install pie\n"
            "\n"
            "2\n00:00:02,000 --> 00:00:03,500\ncharm on your computer.\n"
        )
        after = apply_rules(before, rules, ".srt")
        self.assertIn("1\n00:00:01,000 --> 00:00:02,000\nWe are going to install PyCharm\n", after)
        self.assertIn("2\n00:00:02,000 --> 00:00:03,500\non your computer.\n", after)
        self.assertNotIn("pie", after)
        self.assertNotIn("charm", after)

    def test_phrase_split_across_adjacent_vtt_cues(self) -> None:
        rules = rules_from("pie charm => PyCharm\n")
        before = (
            "WEBVTT\n\n"
            "00:00:01.000 --> 00:00:02.000\nWe are going to install pie\n"
            "\n"
            "00:00:02.000 --> 00:00:03.500\ncharm on your computer.\n"
        )
        after = apply_rules(before, rules, ".vtt")
        self.assertIn("00:00:01.000 --> 00:00:02.000\nWe are going to install PyCharm\n", after)
        self.assertIn("00:00:02.000 --> 00:00:03.500\non your computer.\n", after)

    def test_gap_greater_than_one_second_is_left_alone(self) -> None:
        rules = rules_from("pie charm => PyCharm\n")
        before = (
            "1\n00:00:01,000 --> 00:00:02,000\nWe are going to install pie\n"
            "\n"
            "2\n00:00:03,100 --> 00:00:04,000\ncharm on your computer.\n"
        )
        after = apply_rules(before, rules, ".srt")
        self.assertEqual(after, before)

    def test_gap_of_one_second_still_matches(self) -> None:
        rules = rules_from("pie charm => PyCharm\n")
        before = (
            "1\n00:00:01,000 --> 00:00:02,000\nWe are going to install pie\n"
            "\n"
            "2\n00:00:03,000 --> 00:00:04,000\ncharm on your computer.\n"
        )
        after = apply_rules(before, rules, ".srt")
        self.assertIn("We are going to install PyCharm", after)
        self.assertIn("on your computer.", after)

    def test_replacement_that_would_empty_the_next_cue_is_skipped(self) -> None:
        rules = rules_from("pie charm => PyCharm\n")
        before = (
            "1\n00:00:01,000 --> 00:00:02,000\npie\n"
            "\n"
            "2\n00:00:02,000 --> 00:00:03,000\ncharm\n"
        )
        after = apply_rules(before, rules, ".srt")
        self.assertEqual(after, before)

    def test_within_cue_replacement_still_runs(self) -> None:
        rules = rules_from("pie charm => PyCharm\n")
        before = "1\n00:00:01,000 --> 00:00:02,000\ninstall pie charm now\n"
        after = apply_rules(before, rules, ".srt")
        self.assertIn("install PyCharm now", after)

    def test_case_and_word_boundaries_stay_the_same(self) -> None:
        rules = rules_from("pie charm => PyCharm\n")
        before = (
            "1\n00:00:01,000 --> 00:00:02,000\ninstall Pie\n"
            "\n"
            "2\n00:00:02,000 --> 00:00:03,000\ncharm on your computer.\n"
            "\n"
            "3\n00:00:03,000 --> 00:00:04,000\ninstall pie\n"
            "\n"
            "4\n00:00:04,000 --> 00:00:05,000\ncharming on your computer.\n"
        )
        after = apply_rules(before, rules, ".srt")
        self.assertEqual(after, before)

    def test_cross_cue_replacement_happens_before_wrapping(self) -> None:
        rules = rules_from("pie charm => PyCharm\n")
        before = (
            "1\n00:00:01,000 --> 00:00:02,000\nWe are going to install pie\n"
            "\n"
            "2\n00:00:02,000 --> 00:00:03,500\ncharm on your computer.\n"
        )
        replaced = apply_rules(before, rules, ".srt")
        wrapped = wrap_srt(replaced, 36)
        self.assertIn("PyCharm", wrapped)
        self.assertIn("00:00:01,000 --> 00:00:02,000", wrapped)
        self.assertIn("00:00:02,000 --> 00:00:03,500", wrapped)
        self.assertNotIn("pie", wrapped)
