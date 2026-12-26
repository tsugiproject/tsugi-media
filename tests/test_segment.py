"""Deterministic caption segmentation after Whisper and optional cleanup."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tvutil.catalog import open_folder
from tvutil.cleanup import parse_srt, parse_vtt
from tvutil.cli import main
from tvutil.segment import (
    Segment,
    render_srt,
    render_txt,
    render_vtt,
    resegment_captions,
    segment_cues,
    segment_srt,
    segment_written,
    spoken_words,
)


def cues_from_srt(text: str) -> list[Segment]:
    parsed = parse_srt(text)
    out: list[Segment] = []
    for cue in parsed:
        start, end = cue.timing.split("-->")
        out.append(Segment(_ms(start), _ms(end), cue.flat))
    return out


def _ms(stamp: str) -> int:
    stamp = stamp.strip().replace(",", ".")
    hours, minutes, rest = stamp.split(":")
    seconds, millis = rest.split(".")
    return ((int(hours) * 60 + int(minutes)) * 60 + int(seconds)) * 1000 + int(millis)


def assert_valid(test: unittest.TestCase, cues: list[Segment]) -> None:
    previous_end = None
    for cue in cues:
        test.assertGreater(cue.end_ms, cue.start_ms)
        test.assertTrue(cue.text)
        if previous_end is not None:
            test.assertGreaterEqual(cue.start_ms, previous_end)
        previous_end = cue.end_ms


class SegmentCueTests(unittest.TestCase):
    def test_merges_short_caption_with_neighbor(self) -> None:
        cues = [
            Segment(0, 400, "Hello"),
            Segment(400, 2400, "there everyone."),
            Segment(2400, 4000, "Next sentence."),
        ]
        got = segment_cues(cues, max_len=72, line_width=36)
        self.assertEqual(spoken_words(got), spoken_words(cues))
        self.assertEqual(len(got), 2)
        self.assertEqual(got[0].text, "Hello there everyone.")
        self.assertEqual(got[0].start_ms, 0)
        self.assertEqual(got[0].end_ms, 2400)
        assert_valid(self, got)

    def test_does_not_merge_across_significant_silence(self) -> None:
        cues = [
            Segment(0, 400, "Hello"),
            Segment(2000, 4000, "After a pause."),
        ]
        got = segment_cues(cues, max_len=72, line_width=36)
        self.assertEqual([cue.text for cue in got], ["Hello", "After a pause."])
        self.assertEqual(got[0].end_ms, 400)
        assert_valid(self, got)

    def test_does_not_merge_past_configured_length(self) -> None:
        cues = [
            Segment(0, 400, "Short"),
            Segment(400, 2400, "This neighbor caption is already quite long for one cue."),
        ]
        got = segment_cues(cues, max_len=40, line_width=36)
        self.assertEqual(len(got), 2)
        self.assertEqual(spoken_words(got), spoken_words(cues))

    def test_zero_duration_caption_keeps_its_text(self) -> None:
        cues = [
            Segment(0, 1500, "Keep this"),
            Segment(1500, 1500, "lost"),
            Segment(1500, 3000, "words."),
        ]
        got = segment_cues(cues, max_len=72, line_width=36)
        self.assertEqual(spoken_words(got), ["Keep", "this", "lost", "words."])
        self.assertTrue(all(cue.duration_ms > 0 for cue in got))
        assert_valid(self, got)

    def test_leading_zero_duration_caption_keeps_its_text(self) -> None:
        cues = [
            Segment(0, 0, "Start"),
            Segment(0, 2000, "here."),
        ]
        got = segment_cues(cues, max_len=72, line_width=36)
        self.assertEqual(spoken_words(got), ["Start", "here."])
        assert_valid(self, got)

    def test_wraps_and_splits_captions_longer_than_two_lines(self) -> None:
        text = (
            "This is a much longer caption that will not fit on two lines of "
            "thirty-six characters, so wrapping has to continue without dropping any words."
        )
        cues = [Segment(0, 6000, text)]
        got = segment_cues(cues, max_len=72, line_width=36)
        self.assertGreater(len(got), 1)
        self.assertEqual(spoken_words(got), text.split())
        self.assertEqual(got[0].start_ms, 0)
        self.assertEqual(got[-1].end_ms, 6000)
        for cue in got:
            wrapped = render_srt([cue], 36)
            body = wrapped.split("\n", 2)[2].strip().splitlines()
            self.assertLessEqual(len(body), 2)
            self.assertTrue(all(len(line) <= 36 or len(line.split()) == 1 for line in body))
            self.assertEqual(" ".join(body).split(), cue.text.split())
        assert_valid(self, got)

    def test_split_allocates_time_in_order_without_overlap(self) -> None:
        text = (
            "This is a much longer caption that will not fit on two lines of "
            "thirty-six characters, so wrapping has to continue without dropping any words."
        )
        got = segment_cues([Segment(1000, 7000, text)], max_len=72, line_width=36)
        self.assertEqual(got[0].start_ms, 1000)
        self.assertEqual(got[-1].end_ms, 7000)
        for left, right in zip(got, got[1:]):
            self.assertEqual(left.end_ms, right.start_ms)
        assert_valid(self, got)

    def test_one_second_caption_is_not_merged(self) -> None:
        cues = [
            Segment(0, 1000, "One second."),
            Segment(1000, 3000, "Stays separate."),
        ]
        got = segment_cues(cues, max_len=72, line_width=36)
        self.assertEqual(len(got), 2)

    def test_second_pass_is_stable(self) -> None:
        cues = [
            Segment(0, 300, "Hi"),
            Segment(300, 1800, "there."),
            Segment(4000, 4000, "Zero"),
            Segment(4000, 9000, "This is a much longer caption that will not fit on two lines of thirty-six characters."),
        ]
        first = segment_cues(cues, max_len=72, line_width=36)
        second = segment_cues(first, max_len=72, line_width=36)
        self.assertEqual(first, second)
        self.assertEqual(spoken_words(first), spoken_words(cues))
        assert_valid(self, first)


class SegmentFileTests(unittest.TestCase):
    def test_renumbers_srt_and_regenerates_vtt_and_txt(self) -> None:
        srt = (
            "1\n00:00:00,000 --> 00:00:00,400\nHello\n"
            "\n"
            "2\n00:00:00,400 --> 00:00:02,000\nthere everyone.\n"
            "\n"
            "3\n00:00:02,000 --> 00:00:02,000\nKeep\n"
            "\n"
            "4\n00:00:02,000 --> 00:00:04,000\nthese words.\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            stem = Path(tmp) / "lecture"
            stem.with_suffix(".srt").write_text(srt, encoding="utf-8")
            stem.with_suffix(".vtt").write_text("WEBVTT\n\n", encoding="utf-8")
            stem.with_suffix(".txt").write_text("old\n", encoding="utf-8")
            with patch.dict(os.environ, {"CAPTION_LINE_WIDTH": "36", "WHISPER_MAX_LEN": "72"}, clear=False):
                self.assertTrue(segment_written(stem))
            new_srt = stem.with_suffix(".srt").read_text(encoding="utf-8")
            new_vtt = stem.with_suffix(".vtt").read_text(encoding="utf-8")
            new_txt = stem.with_suffix(".txt").read_text(encoding="utf-8")
            parsed = parse_srt(new_srt)
            self.assertEqual([cue.ident for cue in parsed], [str(i) for i in range(1, len(parsed) + 1)])
            self.assertTrue(new_vtt.startswith("WEBVTT\n"))
            self.assertEqual(len(parse_vtt(new_vtt)), len(parsed))
            self.assertEqual(new_txt, "\n".join(cue.flat for cue in parsed) + "\n")
            words = " ".join(cue.flat for cue in parsed).split()
            self.assertEqual(words, ["Hello", "there", "everyone.", "Keep", "these", "words."])
            for cue in parsed:
                start, end = cue.timing.split("-->")
                self.assertLess(_ms(start), _ms(end))

    def test_segment_srt_round_trip_matches_render(self) -> None:
        srt = "1\n00:00:00,000 --> 00:00:02,000\nHello world.\n"
        with patch.dict(os.environ, {"CAPTION_LINE_WIDTH": "36", "WHISPER_MAX_LEN": "72"}, clear=False):
            got = segment_srt(srt)
        cues = segment_cues(cues_from_srt(srt), max_len=72, line_width=36)
        self.assertEqual(got, render_srt(cues, 36))
        self.assertEqual(render_vtt(cues, 36).splitlines()[0], "WEBVTT")
        self.assertEqual(render_txt(cues), "Hello world.\n")


class ResegmentCommandTests(unittest.TestCase):
    def write_collection(self, folder: Path) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "media.yaml").write_text(
            "entries:\n"
            "  clip.m4v:\n"
            "    caption_by: whisper\n"
            "  other.m4v:\n"
            "    caption_by: whisper\n",
            encoding="utf-8",
        )
        (folder / "clip.m4v").write_bytes(b"video")
        (folder / "other.m4v").write_bytes(b"video")
        captions = folder / "captions"
        captions.mkdir()
        (captions / "clip.srt").write_text(
            "1\n00:00:00,000 --> 00:00:00,400\nHello\n"
            "\n"
            "2\n00:00:00,400 --> 00:00:02,000\nthere.\n",
            encoding="utf-8",
        )
        (captions / "clip.vtt").write_text(
            "WEBVTT\n\n00:00:00.000 --> 00:00:00.400\nHello\n\n00:00:00.400 --> 00:00:02.000\nthere.\n",
            encoding="utf-8",
        )
        (captions / "clip.txt").write_text("Hello\nthere.\n", encoding="utf-8")
        (captions / "other.srt").write_text(
            "1\n00:00:00,000 --> 00:00:02,000\nAlready fine.\n",
            encoding="utf-8",
        )
        (captions / "other.vtt").write_text(
            "WEBVTT\n\n00:00:00.000 --> 00:00:02.000\nAlready fine.\n",
            encoding="utf-8",
        )
        (captions / "other.txt").write_text("Already fine.\n", encoding="utf-8")

    def test_dry_run_leaves_captions_alone(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            self.write_collection(folder)
            opened = open_folder(folder)
            self.assertEqual(resegment_captions(opened, apply=False), 0)
            self.assertIn("00:00:00,400", (folder / "captions" / "clip.srt").read_text(encoding="utf-8"))
            self.assertEqual(opened.entries["clip.m4v"]["caption_by"], "whisper")

    def test_apply_rewrites_captions_and_keeps_caption_by(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            self.write_collection(folder)
            opened = open_folder(folder)
            with patch.dict(os.environ, {"CAPTION_LINE_WIDTH": "36", "WHISPER_MAX_LEN": "72"}, clear=False):
                self.assertEqual(resegment_captions(opened, apply=True), 0)
            srt = (folder / "captions" / "clip.srt").read_text(encoding="utf-8")
            txt = (folder / "captions" / "clip.txt").read_text(encoding="utf-8")
            self.assertIn("Hello there.", srt)
            self.assertEqual(txt, "Hello there.\n")
            self.assertEqual(opened.entries["clip.m4v"]["caption_by"], "whisper")
            self.assertIn("Already fine.", (folder / "captions" / "other.srt").read_text(encoding="utf-8"))

    def test_cli_segment_apply(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            self.write_collection(folder)
            with patch.dict(os.environ, {"CAPTION_LINE_WIDTH": "36", "WHISPER_MAX_LEN": "72"}, clear=False):
                self.assertEqual(main(["segment", str(folder)]), 0)
                self.assertIn("00:00:00,400", (folder / "captions" / "clip.srt").read_text(encoding="utf-8"))
                self.assertEqual(main(["segment", str(folder), "--apply"]), 0)
            self.assertIn("Hello there.", (folder / "captions" / "clip.srt").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
