"""Caption source generation plans, adoption, and status."""

from __future__ import annotations

import tempfile
import unittest
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from tvutil.catalog import file_sha256, open_folder, videos_in
from tvutil.sources import (
    OLLAMA_FAILED_REASON,
    OLLAMA_FAILED_WHISPER_SHA,
    OLLAMA_STATUS,
    OLLAMA_WHISPER_SHA,
    SOURCE_SHA,
    adopt_captions,
    adopt_plan,
    caption_status,
    generate_ollama,
    ollama_plan,
    valid_source_file,
    whisper_plan,
    write_published,
)

MINI_SRT = "1\n00:00:00,000 --> 00:00:02,000\nHello from DJ free\n"
WHISPER_SRT = "1\n00:00:00,000 --> 00:00:02,000\nHello from Whisper\n"
OLLAMA_SRT = "1\n00:00:00,000 --> 00:00:02,000\nHello from Ollama\n"
REV_SRT = "1\n00:00:00,000 --> 00:00:02,000\nHello from Rev\n"
KALTURA_SRT = "1\n00:00:00,000 --> 00:00:02,000\nHello from Kaltura\n"
MINI_VTT = "WEBVTT\n\n00:00:00.000 --> 00:00:02.000\nHello from DJ free\n"


def write_caption(stem: Path, srt: str) -> None:
    stem.parent.mkdir(parents=True, exist_ok=True)
    stem.with_suffix(".srt").write_text(srt, encoding="utf-8")
    spoken = srt.strip().splitlines()[-1]
    stem.with_suffix(".vtt").write_text(
        f"WEBVTT\n\n00:00:00.000 --> 00:00:02.000\n{spoken}\n",
        encoding="utf-8",
    )
    stem.with_suffix(".txt").write_text(spoken + "\n", encoding="utf-8")


def write_collection(folder: Path) -> None:
    (folder / "clip.m4v").write_bytes(b"not a video")
    (folder / "media.yaml").write_text(
        "entries:\n"
        "  clip.m4v:\n"
        "    title: Clip\n"
        "    size: 11\n",
        encoding="utf-8",
    )
    whisper = folder / "whisper"
    whisper.mkdir()
    (whisper / "sample-captions-replacements.txt").write_text(
        "DJ free => DJ4E\n",
        encoding="utf-8",
    )


class PlanTests(unittest.TestCase):
    def test_whisper_plan_writes_sources_and_leaves_published_alone(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            write_collection(folder)
            opened = open_folder(folder)
            self.assertEqual(
                whisper_plan(opened, only=[], force=False),
                [("clip.m4v", "transcribe -> caption-sources/whisper/clip.vtt")],
            )
            self.assertFalse((folder / "captions").exists())

    def test_ollama_plan_skips_a_missing_whisper_source(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            write_collection(folder)
            opened = open_folder(folder)
            self.assertEqual(
                ollama_plan(opened, only=[], force=False),
                [("clip.m4v", "missing caption-sources/whisper")],
            )

    def test_ollama_plan_cleans_only_new_whisper_unless_forced(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            write_collection(folder)
            write_caption(folder / "caption-sources" / "whisper" / "clip", WHISPER_SRT)
            write_caption(folder / "caption-sources" / "ollama" / "clip", OLLAMA_SRT)
            opened = open_folder(folder)
            self.assertEqual(
                ollama_plan(opened, only=[], force=False),
                [("clip.m4v", "adopt hash caption-sources/ollama/clip.vtt")],
            )
            whisper = valid_source_file(folder, "whisper", "clip.m4v")
            ollama = valid_source_file(folder, "ollama", "clip.m4v")
            self.assertIsNotNone(whisper)
            self.assertIsNotNone(ollama)
            opened.entries["clip.m4v"][SOURCE_SHA["whisper"]] = file_sha256(whisper)
            opened.entries["clip.m4v"][SOURCE_SHA["ollama"]] = file_sha256(ollama)
            opened.entries["clip.m4v"][OLLAMA_WHISPER_SHA] = file_sha256(whisper)
            self.assertEqual(
                ollama_plan(opened, only=[], force=False),
                [("clip.m4v", "have caption-sources/ollama/clip.vtt")],
            )
            self.assertEqual(
                ollama_plan(opened, only=[], force=True),
                [("clip.m4v", "clean -> caption-sources/ollama/clip.vtt")],
            )
            write_caption(folder / "caption-sources" / "whisper" / "clip", OLLAMA_SRT)
            self.assertEqual(
                ollama_plan(opened, only=[], force=False),
                [("clip.m4v", "clean -> caption-sources/ollama/clip.vtt  whisper hash changed")],
            )


class AdoptTests(unittest.TestCase):
    def test_adopt_uses_precedence_and_applies_replacements(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            write_collection(folder)
            write_caption(folder / "caption-sources" / "whisper" / "clip", WHISPER_SRT)
            write_caption(folder / "caption-sources" / "ollama" / "clip", OLLAMA_SRT)
            write_caption(folder / "caption-sources" / "kaltura" / "clip", KALTURA_SRT)
            write_caption(folder / "caption-sources" / "rev" / "clip", MINI_SRT)
            opened = open_folder(folder)
            self.assertEqual(
                adopt_plan(opened, only=[], force=False, source=None),
                [("clip.m4v", "adopt captions/clip.vtt from rev")],
            )
            code, wrote = adopt_captions(opened, apply=True, only=[], force=False, source=None)
            self.assertEqual(code, 0)
            self.assertTrue(wrote)
            published = (folder / "captions" / "clip.srt").read_text(encoding="utf-8")
            self.assertIn("Hello from DJ4E", published)
            self.assertEqual(opened.entries["clip.m4v"]["caption_by"], "rev")
            rev = valid_source_file(folder, "rev", "clip.m4v")
            self.assertIsNotNone(rev)
            self.assertEqual(opened.entries["clip.m4v"]["caption_source_sha256"], file_sha256(rev))
            source = (folder / "caption-sources" / "rev" / "clip.srt").read_text(encoding="utf-8")
            self.assertIn("Hello from DJ free", source)
            self.assertEqual(
                adopt_plan(opened, only=[], force=False, source=None),
                [("clip.m4v", "keep captions/clip.vtt")],
            )

    def test_explicit_source_does_not_fall_back(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            write_collection(folder)
            write_caption(folder / "caption-sources" / "whisper" / "clip", WHISPER_SRT)
            opened = open_folder(folder)
            self.assertEqual(
                adopt_plan(opened, only=[], force=False, source="ollama"),
                [("clip.m4v", "missing ollama source")],
            )
            code, wrote = adopt_captions(opened, apply=True, only=[], force=False, source="ollama")
            self.assertEqual(code, 0)
            self.assertFalse(wrote)
            self.assertFalse((folder / "captions" / "clip.vtt").exists())

    def test_existing_published_captions_stay_unless_forced(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            write_collection(folder)
            write_caption(folder / "captions" / "clip", REV_SRT)
            write_caption(folder / "caption-sources" / "whisper" / "clip", WHISPER_SRT)
            opened = open_folder(folder)
            opened.entries["clip.m4v"]["caption_by"] = "rev"
            self.assertEqual(
                adopt_plan(opened, only=[], force=False, source=None),
                [("clip.m4v", "keep captions/clip.vtt")],
            )
            code, wrote = adopt_captions(opened, apply=True, only=[], force=False, source=None)
            self.assertEqual(code, 0)
            self.assertTrue(wrote)
            self.assertIn("Hello from Rev", (folder / "captions" / "clip.srt").read_text(encoding="utf-8"))
            whisper = valid_source_file(folder, "whisper", "clip.m4v")
            self.assertIsNotNone(whisper)
            self.assertEqual(opened.entries["clip.m4v"][SOURCE_SHA["whisper"]], file_sha256(whisper))
            code, wrote = adopt_captions(opened, apply=True, only=[], force=True, source="whisper")
            self.assertEqual(code, 0)
            self.assertTrue(wrote)
            self.assertIn("Hello from Whisper", (folder / "captions" / "clip.srt").read_text(encoding="utf-8"))
            self.assertEqual(opened.entries["clip.m4v"]["caption_by"], "whisper")
            whisper = valid_source_file(folder, "whisper", "clip.m4v")
            self.assertIsNotNone(whisper)
            self.assertEqual(opened.entries["clip.m4v"]["caption_source_sha256"], file_sha256(whisper))

    def test_adopt_republishes_when_the_same_source_hash_changes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            write_collection(folder)
            write_caption(folder / "caption-sources" / "whisper" / "clip", WHISPER_SRT)
            opened = open_folder(folder)
            code, wrote = adopt_captions(opened, apply=True, only=[], force=False, source="whisper")
            self.assertEqual(code, 0)
            self.assertTrue(wrote)
            self.assertEqual(opened.entries["clip.m4v"]["caption_by"], "whisper")
            write_caption(folder / "caption-sources" / "whisper" / "clip", OLLAMA_SRT)
            self.assertEqual(
                adopt_plan(opened, only=[], force=False, source=None),
                [("clip.m4v", "replace captions/clip.vtt from whisper")],
            )
            code, wrote = adopt_captions(opened, apply=True, only=[], force=False, source=None)
            self.assertEqual(code, 0)
            self.assertTrue(wrote)
            self.assertIn("Hello from Ollama", (folder / "captions" / "clip.srt").read_text(encoding="utf-8"))
            whisper = valid_source_file(folder, "whisper", "clip.m4v")
            self.assertIsNotNone(whisper)
            self.assertEqual(opened.entries["clip.m4v"]["caption_source_sha256"], file_sha256(whisper))

    def test_adopt_keeps_a_published_caption_when_a_higher_source_appears(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            write_collection(folder)
            write_caption(folder / "caption-sources" / "whisper" / "clip", WHISPER_SRT)
            opened = open_folder(folder)
            self.assertEqual(adopt_captions(opened, apply=True, only=[], force=False, source="whisper")[0], 0)
            write_caption(folder / "caption-sources" / "rev" / "clip", REV_SRT)
            self.assertEqual(
                adopt_plan(opened, only=[], force=False, source=None),
                [("clip.m4v", "keep captions/clip.vtt")],
            )
            code, wrote = adopt_captions(opened, apply=True, only=[], force=False, source=None)
            self.assertEqual(code, 0)
            self.assertIn("Hello from Whisper", (folder / "captions" / "clip.srt").read_text(encoding="utf-8"))
            self.assertEqual(opened.entries["clip.m4v"]["caption_by"], "whisper")

    def test_adopt_records_a_blank_source_hash_without_rewriting(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            write_collection(folder)
            write_caption(folder / "captions" / "clip", WHISPER_SRT)
            write_caption(folder / "caption-sources" / "whisper" / "clip", WHISPER_SRT)
            opened = open_folder(folder)
            opened.entries["clip.m4v"]["caption_by"] = "whisper"
            self.assertEqual(
                adopt_plan(opened, only=[], force=False, source=None),
                [("clip.m4v", "adopt hash captions/clip.vtt from whisper")],
            )
            code, wrote = adopt_captions(opened, apply=True, only=[], force=False, source=None)
            self.assertEqual(code, 0)
            self.assertTrue(wrote)
            self.assertIn("Hello from Whisper", (folder / "captions" / "clip.srt").read_text(encoding="utf-8"))
            whisper = valid_source_file(folder, "whisper", "clip.m4v")
            self.assertIsNotNone(whisper)
            self.assertEqual(opened.entries["clip.m4v"]["caption_source_sha256"], file_sha256(whisper))

    def test_kaltura_source_lives_under_caption_sources(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            write_collection(folder)
            write_caption(folder / "caption-sources" / "kaltura" / "clip", KALTURA_SRT)
            write_caption(folder / "kaltura" / "clip", WHISPER_SRT)
            opened = open_folder(folder)
            found = valid_source_file(folder, "kaltura", "clip.m4v")
            self.assertIsNotNone(found)
            self.assertEqual(found, folder / "caption-sources" / "kaltura" / "clip.srt")
            code, wrote = adopt_captions(opened, apply=True, only=[], force=False, source="kaltura")
            self.assertEqual(code, 0)
            self.assertTrue(wrote)
            self.assertIn("Hello from Kaltura", (folder / "captions" / "clip.srt").read_text(encoding="utf-8"))
            self.assertEqual(videos_in(folder), ["clip.m4v"])

    def test_write_published_applies_replacements_only_then(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            write_collection(folder)
            source = folder / "caption-sources" / "whisper" / "clip.srt"
            write_caption(source.with_suffix(""), MINI_SRT)
            write_published(folder, "clip.m4v", source, [("DJ free", "DJ4E")])
            self.assertIn("DJ free", source.read_text(encoding="utf-8"))
            self.assertIn("DJ4E", (folder / "captions" / "clip.srt").read_text(encoding="utf-8"))


class StatusTests(unittest.TestCase):
    def test_status_counts_sources_and_published_captions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            write_collection(folder)
            write_caption(folder / "caption-sources" / "whisper" / "clip", WHISPER_SRT)
            write_caption(folder / "captions" / "clip", WHISPER_SRT)
            opened = open_folder(folder)
            opened.entries["clip.m4v"]["caption_by"] = "whisper"
            buf = StringIO()
            with patch("sys.stdout", buf):
                self.assertEqual(caption_status(opened), 0)
            text = buf.getvalue()
            self.assertIn("media: 1", text)
            self.assertIn("whisper: 1", text)
            self.assertIn("ollama: 0", text)
            self.assertIn("ollama failed: 0", text)
            self.assertIn("published: 1", text)
            self.assertIn("adopted whisper: 1", text)
            self.assertIn("missing published: 0", text)


class OllamaCommandTests(unittest.TestCase):
    def test_ollama_requires_a_model(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            write_collection(folder)
            write_caption(folder / "caption-sources" / "whisper" / "clip", WHISPER_SRT)
            opened = open_folder(folder)
            env = {"OLLAMA_MODEL": "", "OLLAMA_URL": ""}
            with patch.dict("os.environ", env, clear=False):
                with self.assertRaises(SystemExit) as raised:
                    generate_ollama(opened, only=[], force=False)
            self.assertIn("OLLAMA_MODEL", str(raised.exception))

    def test_ollama_apply_reads_the_configured_model(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            write_collection(folder)
            write_caption(folder / "caption-sources" / "whisper" / "clip", WHISPER_SRT)
            opened = open_folder(folder)
            env = {"OLLAMA_MODEL": "qwen3-coder:30b", "OLLAMA_URL": "http://localhost:11434"}

            def fake_enhance(root: Path, rel: str) -> None:
                write_caption(root / "caption-sources" / "ollama" / "clip", OLLAMA_SRT)

            with patch.dict("os.environ", env, clear=False):
                with patch("tvutil.sources.ollama_unavailable", return_value=None):
                    with patch("tvutil.sources.enhance_one", side_effect=fake_enhance) as enhance:
                        failures, wrote = generate_ollama(opened, only=[], force=False)
            self.assertEqual(failures, 0)
            self.assertTrue(wrote)
            enhance.assert_called_once()
            ollama = valid_source_file(folder, "ollama", "clip.m4v")
            self.assertIsNotNone(ollama)
            self.assertEqual(opened.entries["clip.m4v"][SOURCE_SHA["ollama"]], file_sha256(ollama))

    def test_unchanged_ollama_cleanup_is_kept_and_skipped_later(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            write_collection(folder)
            write_caption(folder / "caption-sources" / "whisper" / "clip", WHISPER_SRT)
            opened = open_folder(folder)
            env = {"OLLAMA_MODEL": "qwen3-coder:30b", "OLLAMA_URL": "http://localhost:11434"}

            def fake_cleanup(stem: Path) -> tuple[float, str]:
                return 0.1, ""

            buf = StringIO()
            with patch.dict("os.environ", env, clear=False):
                with patch("tvutil.sources.ollama_unavailable", return_value=None):
                    with patch("tvutil.sources.cleanup_written", side_effect=fake_cleanup):
                        with patch("sys.stdout", buf):
                            failures, wrote = generate_ollama(opened, only=[], force=False)
            self.assertEqual(failures, 0)
            self.assertTrue(wrote)
            self.assertIn("time  ollama ", buf.getvalue())
            ollama = valid_source_file(folder, "ollama", "clip.m4v")
            whisper = valid_source_file(folder, "whisper", "clip.m4v")
            self.assertIsNotNone(ollama)
            self.assertIsNotNone(whisper)
            self.assertEqual(ollama.read_text(encoding="utf-8"), whisper.read_text(encoding="utf-8"))
            self.assertEqual(opened.entries["clip.m4v"][SOURCE_SHA["ollama"]], file_sha256(ollama))
            self.assertEqual(opened.entries["clip.m4v"][OLLAMA_WHISPER_SHA], file_sha256(whisper))
            saved = open_folder(folder)
            self.assertEqual(saved.entries["clip.m4v"][SOURCE_SHA["ollama"]], file_sha256(ollama))
            self.assertEqual(saved.entries["clip.m4v"][OLLAMA_WHISPER_SHA], file_sha256(whisper))
            self.assertEqual(
                ollama_plan(opened, only=[], force=False),
                [("clip.m4v", "have caption-sources/ollama/clip.vtt")],
            )

    def test_ollama_failure_reports_the_reason_and_writes_no_source(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            write_collection(folder)
            write_caption(folder / "caption-sources" / "whisper" / "clip", WHISPER_SRT)
            opened = open_folder(folder)
            env = {"OLLAMA_MODEL": "qwen3-coder:30b", "OLLAMA_URL": "http://localhost:11434"}

            def fake_cleanup(stem: Path) -> tuple[float, str]:
                return 0.1, "Ollama truncated the caption cleanup"

            buf = StringIO()
            with patch.dict("os.environ", env, clear=False):
                with patch("tvutil.sources.ollama_unavailable", return_value=None):
                    with patch("tvutil.sources.cleanup_written", side_effect=fake_cleanup):
                        with patch("sys.stdout", buf):
                            failures, wrote = generate_ollama(opened, only=[], force=False)
            self.assertEqual(failures, 1)
            self.assertTrue(wrote)
            self.assertIn("fail  clip.m4v  Ollama truncated the caption cleanup", buf.getvalue())
            self.assertIn("time  ollama ", buf.getvalue())
            self.assertIsNone(valid_source_file(folder, "ollama", "clip.m4v"))
            self.assertEqual(opened.entries["clip.m4v"][OLLAMA_STATUS], "failed")
            self.assertEqual(
                opened.entries["clip.m4v"][OLLAMA_FAILED_REASON],
                "Ollama truncated the caption cleanup",
            )
            whisper = valid_source_file(folder, "whisper", "clip.m4v")
            self.assertIsNotNone(whisper)
            self.assertEqual(opened.entries["clip.m4v"][OLLAMA_FAILED_WHISPER_SHA], file_sha256(whisper))
            saved = open_folder(folder)
            self.assertEqual(saved.entries["clip.m4v"][OLLAMA_STATUS], "failed")
            self.assertEqual(
                saved.entries["clip.m4v"][OLLAMA_FAILED_REASON],
                "Ollama truncated the caption cleanup",
            )
            self.assertEqual(
                ollama_plan(opened, only=[], force=False),
                [("clip.m4v", "failed caption-sources/ollama/clip.vtt  Ollama truncated the caption cleanup")],
            )

    def test_failed_ollama_is_skipped_unless_forced(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            write_collection(folder)
            write_caption(folder / "caption-sources" / "whisper" / "clip", WHISPER_SRT)
            opened = open_folder(folder)
            whisper = valid_source_file(folder, "whisper", "clip.m4v")
            self.assertIsNotNone(whisper)
            opened.entries["clip.m4v"][OLLAMA_STATUS] = "failed"
            opened.entries["clip.m4v"][OLLAMA_FAILED_REASON] = "Ollama truncated the caption cleanup"
            opened.entries["clip.m4v"][OLLAMA_FAILED_WHISPER_SHA] = file_sha256(whisper)
            env = {"OLLAMA_MODEL": "qwen3-coder:30b", "OLLAMA_URL": "http://localhost:11434"}

            def fake_enhance(root: Path, rel: str) -> None:
                write_caption(root / "caption-sources" / "ollama" / "clip", OLLAMA_SRT)

            buf = StringIO()
            with patch.dict("os.environ", env, clear=False):
                with patch("tvutil.sources.ollama_unavailable", return_value=None):
                    with patch("tvutil.sources.enhance_one", side_effect=fake_enhance) as enhance:
                        with patch("sys.stdout", buf):
                            failures, wrote = generate_ollama(opened, only=[], force=False)
            self.assertEqual(failures, 0)
            self.assertFalse(wrote)
            enhance.assert_not_called()
            self.assertIn("skip  clip.m4v  failed caption-sources/ollama/clip.vtt", buf.getvalue())
            self.assertIsNone(valid_source_file(folder, "ollama", "clip.m4v"))

            with patch.dict("os.environ", env, clear=False):
                with patch("tvutil.sources.ollama_unavailable", return_value=None):
                    with patch("tvutil.sources.enhance_one", side_effect=fake_enhance) as enhance:
                        failures, wrote = generate_ollama(opened, only=[], force=True)
            self.assertEqual(failures, 0)
            self.assertTrue(wrote)
            enhance.assert_called_once()
            self.assertIsNotNone(valid_source_file(folder, "ollama", "clip.m4v"))
            self.assertNotIn(OLLAMA_STATUS, opened.entries["clip.m4v"])
            self.assertNotIn(OLLAMA_FAILED_REASON, opened.entries["clip.m4v"])
            self.assertNotIn(OLLAMA_FAILED_WHISPER_SHA, opened.entries["clip.m4v"])

    def test_failed_ollama_retries_when_the_whisper_hash_changes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            write_collection(folder)
            write_caption(folder / "caption-sources" / "whisper" / "clip", WHISPER_SRT)
            opened = open_folder(folder)
            whisper = valid_source_file(folder, "whisper", "clip.m4v")
            self.assertIsNotNone(whisper)
            opened.entries["clip.m4v"][OLLAMA_STATUS] = "failed"
            opened.entries["clip.m4v"][OLLAMA_FAILED_WHISPER_SHA] = file_sha256(whisper)
            write_caption(folder / "caption-sources" / "whisper" / "clip", OLLAMA_SRT)
            self.assertEqual(
                ollama_plan(opened, only=[], force=False),
                [("clip.m4v", "clean -> caption-sources/ollama/clip.vtt  whisper hash changed")],
            )

    def test_forced_ollama_failure_keeps_the_existing_source(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            write_collection(folder)
            write_caption(folder / "caption-sources" / "whisper" / "clip", WHISPER_SRT)
            write_caption(folder / "caption-sources" / "ollama" / "clip", OLLAMA_SRT)
            opened = open_folder(folder)
            env = {"OLLAMA_MODEL": "qwen3-coder:30b", "OLLAMA_URL": "http://localhost:11434"}

            def fake_cleanup(stem: Path) -> tuple[float, str]:
                stem.with_suffix(".srt").write_text(WHISPER_SRT, encoding="utf-8")
                return 0.1, "model did not return valid SRT"

            with patch.dict("os.environ", env, clear=False):
                with patch("tvutil.sources.ollama_unavailable", return_value=None):
                    with patch("tvutil.sources.cleanup_written", side_effect=fake_cleanup):
                        failures, wrote = generate_ollama(opened, only=[], force=True)
            self.assertEqual(failures, 1)
            self.assertFalse(wrote)
            kept = (folder / "caption-sources" / "ollama" / "clip.srt").read_text(encoding="utf-8")
            self.assertEqual(kept, OLLAMA_SRT)
            self.assertNotIn(OLLAMA_STATUS, opened.entries["clip.m4v"])

    def test_ollama_source_stays_unreplaced_and_unsegmented(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            write_collection(folder)
            write_caption(folder / "caption-sources" / "whisper" / "clip", MINI_SRT)
            opened = open_folder(folder)
            env = {"OLLAMA_MODEL": "qwen3-coder:30b", "OLLAMA_URL": "http://localhost:11434"}

            def fake_cleanup(stem: Path) -> tuple[float, str]:
                return 0.1, ""

            with patch.dict("os.environ", env, clear=False):
                with patch("tvutil.sources.ollama_unavailable", return_value=None):
                    with patch("tvutil.sources.cleanup_written", side_effect=fake_cleanup):
                        failures, _wrote = generate_ollama(opened, only=[], force=False)
            self.assertEqual(failures, 0)
            source = (folder / "caption-sources" / "ollama" / "clip.srt").read_text(encoding="utf-8")
            self.assertIn("Hello from DJ free", source)
            self.assertNotIn("DJ4E", source)
