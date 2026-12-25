"""whisper-one captions a single file beside itself, with no collection required."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tvutil.whisper_one import (
    collection_near,
    course_hint,
    find_named_upward,
    replacement_sidecars_near,
    sidecar_near,
)

ROOT = Path(__file__).resolve().parents[1]
WHISPER_ONE = ROOT / "bin" / "whisper-one"


class WhisperOneTests(unittest.TestCase):
    def test_help(self) -> None:
        result = subprocess.run([str(WHISPER_ONE), "--help"], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Writes .txt, .srt, and .vtt next to the input.", result.stdout)
        self.assertIn("Prints the transcript as Whisper decodes it.", result.stdout)

    def test_missing_file(self) -> None:
        result = subprocess.run(
            [str(WHISPER_ONE), "no-such-lecture.mp4"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("file not found", result.stderr)

    def test_sidecar_next_to_the_file_beats_a_parent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lesson = root / "lesson"
            lesson.mkdir()
            nearby = lesson / "course-whisper-vocabulary.txt"
            nearby.write_text("Nearby\n", encoding="utf-8")
            (root / "parent-whisper-vocabulary.txt").write_text("Parent\n", encoding="utf-8")
            found = find_named_upward(lesson, "whisper-vocabulary")
            self.assertEqual(found, [nearby.resolve()])

    def test_sidecar_in_whisper_folder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            whisper = root / "whisper"
            whisper.mkdir()
            vocab = whisper / "dj4e-whisper-vocabulary.txt"
            vocab.write_text("Django\n", encoding="utf-8")
            found = find_named_upward(root, "whisper-vocabulary")
            self.assertEqual(found, [vocab.resolve()])

    def test_collection_uses_media_yaml_sidecars_and_hint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lesson = root / "12-HTTP"
            lesson.mkdir()
            whisper = root / "whisper"
            whisper.mkdir()
            vocab = whisper / "dj4e-whisper-vocabulary.txt"
            vocab.write_text("Django\n", encoding="utf-8")
            rules = whisper / "dj4e-captions-replacements.txt"
            rules.write_text("d jango => Django\n", encoding="utf-8")
            (root / "media.yaml").write_text(
                "course_hint: Django for Everybody\n"
                "entries:\n",
                encoding="utf-8",
            )
            source = lesson / "clip.mp4"
            source.write_bytes(b"not a video")
            folder = collection_near(source)
            self.assertIsNotNone(folder)
            assert folder is not None
            self.assertEqual(folder.path, root.resolve())
            with patch.dict(os.environ, {"COURSE_HINT": ""}, clear=False):
                os.environ.pop("COURSE_HINT", None)
                self.assertEqual(course_hint(folder), "Django for Everybody")
            self.assertEqual(
                sidecar_near(source, folder, "whisper_vocabulary", "whisper-vocabulary"),
                [vocab.resolve()],
            )
            self.assertEqual(
                replacement_sidecars_near(source, folder),
                [rules.resolve()],
            )

    def test_course_hint_env_wins(self) -> None:
        with patch.dict(os.environ, {"COURSE_HINT": "From the shell"}):
            self.assertEqual(course_hint(None), "From the shell")


if __name__ == "__main__":
    unittest.main()
