"""Caption line wrapping, Whisper segmentation flags, and content preservation."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tvutil.captions import whisper_cmd, whisper_max_len, whisper_split_on_word
from tvutil.cleanup import parse_srt, parse_vtt, timestamps_of
from tvutil.wrap import caption_line_width, wrap_caption_text, wrap_srt, wrap_vtt, wrap_written

LONG_CUE = "We need to talk about lists, dictionaries, and tuples today."
ORIGINAL_SRT = (
    "1\n"
    "00:00:00,000 --> 00:00:02,500\n"
    f"{LONG_CUE}\n"
    "\n"
    "2\n"
    "00:00:02,500 --> 00:00:04,000\n"
    "Short cue.\n"
)
ORIGINAL_VTT = (
    "WEBVTT\n"
    "\n"
    "00:00:00.000 --> 00:00:02.500\n"
    f"{LONG_CUE}\n"
    "\n"
    "00:00:02.500 --> 00:00:04.000\n"
    "Short cue.\n"
)
ORIGINAL_TXT = f"{LONG_CUE}\nShort cue.\n"


def spoken_words(text: str) -> list[str]:
    return text.split()


class WrapTextTests(unittest.TestCase):
    def test_short_caption_stays_one_line(self) -> None:
        self.assertEqual(wrap_caption_text("Hello world.", 36), ["Hello world."])

    def test_wraps_near_target_width_on_a_phrase_boundary(self) -> None:
        lines = wrap_caption_text(LONG_CUE, 36)
        self.assertEqual(lines, ["We need to talk about lists,", "dictionaries, and tuples today."])
        self.assertTrue(all(len(line) <= 36 for line in lines))
        self.assertLessEqual(len(lines), 2)

    def test_never_splits_words(self) -> None:
        text = "Supercalifragilisticexpialidocious is a long word."
        lines = wrap_caption_text(text, 36)
        self.assertEqual(spoken_words(" ".join(lines)), spoken_words(text))
        for word in spoken_words(text):
            self.assertTrue(any(word in line.split() for line in lines))

    def test_long_word_may_exceed_the_line_width(self) -> None:
        word = "pneumonoultramicroscopicsilicovolcanoconiosis"
        lines = wrap_caption_text(f"See {word} in the notes.", 36)
        self.assertIn(word, " ".join(lines).split())
        self.assertTrue(any(len(line) > 36 for line in lines))

    def test_long_caption_keeps_every_word(self) -> None:
        text = (
            "This is a much longer caption that will not fit on two lines of "
            "thirty-six characters, so wrapping has to continue without dropping any words."
        )
        lines = wrap_caption_text(text, 36)
        self.assertGreater(len(lines), 2)
        self.assertEqual(spoken_words(" ".join(lines)), spoken_words(text))


class WrapFileTests(unittest.TestCase):
    def test_srt_wrap_preserves_numbers_timestamps_and_words(self) -> None:
        wrapped = wrap_srt(ORIGINAL_SRT, 36)
        original = parse_srt(ORIGINAL_SRT)
        got = parse_srt(wrapped)
        self.assertEqual([cue.ident for cue in got], [cue.ident for cue in original])
        self.assertEqual(timestamps_of(wrapped), timestamps_of(ORIGINAL_SRT))
        self.assertEqual(len(got), len(original))
        for before, after in zip(original, got):
            self.assertEqual(spoken_words(after.flat), spoken_words(before.flat))
            self.assertEqual(after.flat, before.flat)
        self.assertIn("00:00:00,000 --> 00:00:02,500", wrapped)
        self.assertIn("We need to talk about lists,\n", wrapped)

    def test_vtt_wrap_preserves_timestamps_and_words(self) -> None:
        wrapped = wrap_vtt(ORIGINAL_VTT, 36)
        original = parse_vtt(ORIGINAL_VTT)
        got = parse_vtt(wrapped)
        self.assertTrue(wrapped.startswith("WEBVTT\n"))
        self.assertEqual([cue.timing for cue in got], [cue.timing for cue in original])
        self.assertEqual(len(got), len(original))
        for before, after in zip(original, got):
            self.assertEqual(after.flat, before.flat)
        self.assertIn("00:00:00.000 --> 00:00:02.500", wrapped)
        self.assertIn("We need to talk about lists,\n", wrapped)

    def test_width_zero_leaves_srt_and_vtt_unchanged(self) -> None:
        self.assertEqual(wrap_srt(ORIGINAL_SRT, 0), ORIGINAL_SRT)
        self.assertEqual(wrap_vtt(ORIGINAL_VTT, 0), ORIGINAL_VTT)

    def test_wrap_written_updates_srt_and_vtt_and_leaves_txt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            stem = Path(tmp) / "lecture"
            stem.with_suffix(".srt").write_text(ORIGINAL_SRT, encoding="utf-8")
            stem.with_suffix(".vtt").write_text(ORIGINAL_VTT, encoding="utf-8")
            stem.with_suffix(".txt").write_text(ORIGINAL_TXT, encoding="utf-8")
            with patch.dict(os.environ, {"CAPTION_LINE_WIDTH": "36"}, clear=False):
                wrap_written(stem)
            srt = stem.with_suffix(".srt").read_text(encoding="utf-8")
            vtt = stem.with_suffix(".vtt").read_text(encoding="utf-8")
            txt = stem.with_suffix(".txt").read_text(encoding="utf-8")
            self.assertEqual(timestamps_of(srt), timestamps_of(ORIGINAL_SRT))
            self.assertEqual(parse_srt(srt)[0].flat, LONG_CUE)
            self.assertEqual(parse_vtt(vtt)[0].flat, LONG_CUE)
            self.assertIn("lists,\n", srt)
            self.assertIn("lists,\n", vtt)
            self.assertEqual(txt, ORIGINAL_TXT)

    def test_caption_line_width_zero_disables_wrap_written(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            stem = Path(tmp) / "lecture"
            stem.with_suffix(".srt").write_text(ORIGINAL_SRT, encoding="utf-8")
            stem.with_suffix(".vtt").write_text(ORIGINAL_VTT, encoding="utf-8")
            with patch.dict(os.environ, {"CAPTION_LINE_WIDTH": "0"}, clear=False):
                wrap_written(stem)
            self.assertEqual(stem.with_suffix(".srt").read_text(encoding="utf-8"), ORIGINAL_SRT)
            self.assertEqual(stem.with_suffix(".vtt").read_text(encoding="utf-8"), ORIGINAL_VTT)


class WhisperFlagTests(unittest.TestCase):
    def command(self, **env: str) -> list[str]:
        with patch.dict(os.environ, env, clear=False):
            for name in ("WHISPER_MAX_LEN", "WHISPER_SPLIT_ON_WORD", "CAPTION_LINE_WIDTH"):
                if name not in env:
                    os.environ.pop(name, None)
            return whisper_cmd(
                "whisper-cli",
                Path("/models/ggml.bin"),
                Path("/tmp/audio.wav"),
                Path("/tmp/out"),
                "",
            )

    def test_default_command_passes_max_len_and_split_on_word(self) -> None:
        cmd = self.command()
        self.assertIn("--max-len", cmd)
        self.assertEqual(cmd[cmd.index("--max-len") + 1], "72")
        self.assertIn("--split-on-word", cmd)
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("WHISPER_MAX_LEN", None)
            os.environ.pop("WHISPER_SPLIT_ON_WORD", None)
            os.environ.pop("CAPTION_LINE_WIDTH", None)
            self.assertEqual(whisper_max_len(), 72)
            self.assertTrue(whisper_split_on_word())
            self.assertEqual(caption_line_width(), 36)

    def test_configured_values_are_passed_through(self) -> None:
        cmd = self.command(WHISPER_MAX_LEN="60", WHISPER_SPLIT_ON_WORD="false")
        self.assertEqual(cmd[cmd.index("--max-len") + 1], "60")
        self.assertNotIn("--split-on-word", cmd)

    def test_max_len_zero_omits_the_flag(self) -> None:
        cmd = self.command(WHISPER_MAX_LEN="0")
        self.assertNotIn("--max-len", cmd)
        self.assertIn("--split-on-word", cmd)


if __name__ == "__main__":
    unittest.main()
