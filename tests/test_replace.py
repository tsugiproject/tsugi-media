"""Re-applying caption replacements to captions already on disk."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tvutil.captions import reapply_replacements
from tvutil.catalog import open_folder
from tvutil.cli import main


SRT = (
    "1\n00:00:00,000 --> 00:00:01,000\nHello from DJ free\n"
    "\n"
    "2\n00:00:01,000 --> 00:00:02,000\nKeep this line\n"
)
VTT = (
    "WEBVTT\n\n"
    "00:00:00.000 --> 00:00:01.000\nHello from DJ free\n"
    "\n"
    "00:00:01.000 --> 00:00:02.000\nKeep this line\n"
)


def write_collection(folder: Path) -> None:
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
    (captions / "clip.srt").write_text(SRT, encoding="utf-8")
    (captions / "clip.vtt").write_text(VTT, encoding="utf-8")
    (captions / "clip.txt").write_text("Hello from DJ free\nKeep this line\n", encoding="utf-8")
    (captions / "other.srt").write_text(
        "1\n00:00:00,000 --> 00:00:01,000\nAlready fine\n",
        encoding="utf-8",
    )
    whisper = folder / "whisper"
    whisper.mkdir()
    (whisper / "sample-captions-replacements.txt").write_text(
        "DJ free => DJ4E\n",
        encoding="utf-8",
    )


class ReapplyReplacementTests(unittest.TestCase):
    def test_dry_run_leaves_captions_alone(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            write_collection(folder)
            opened = open_folder(folder)
            self.assertEqual(reapply_replacements(opened, apply=False), 0)
            self.assertIn("DJ free", (folder / "captions" / "clip.srt").read_text(encoding="utf-8"))

    def test_apply_rewrites_caption_files_and_keeps_caption_by(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            write_collection(folder)
            opened = open_folder(folder)
            self.assertEqual(reapply_replacements(opened, apply=True), 0)
            srt = (folder / "captions" / "clip.srt").read_text(encoding="utf-8")
            vtt = (folder / "captions" / "clip.vtt").read_text(encoding="utf-8")
            txt = (folder / "captions" / "clip.txt").read_text(encoding="utf-8")
            self.assertIn("Hello from DJ4E", srt)
            self.assertIn("Hello from DJ4E", vtt)
            self.assertIn("Hello from DJ4E", txt)
            self.assertNotIn("DJ free", srt)
            self.assertIn("Already fine", (folder / "captions" / "other.srt").read_text(encoding="utf-8"))
            self.assertEqual(opened.entries["clip.m4v"]["caption_by"], "whisper")

    def test_only_limits_the_pass_to_one_video(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            write_collection(folder)
            (folder / "captions" / "other.srt").write_text(
                "1\n00:00:00,000 --> 00:00:01,000\nHello from DJ free\n",
                encoding="utf-8",
            )
            opened = open_folder(folder)
            self.assertEqual(reapply_replacements(opened, apply=True, only=["clip.m4v"]), 0)
            self.assertIn("DJ4E", (folder / "captions" / "clip.srt").read_text(encoding="utf-8"))
            self.assertIn("DJ free", (folder / "captions" / "other.srt").read_text(encoding="utf-8"))

    def test_cli_replace_apply(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            write_collection(folder)
            self.assertEqual(main(["replace", str(folder), "--apply"]), 0)
            self.assertIn("DJ4E", (folder / "captions" / "clip.srt").read_text(encoding="utf-8"))
