"""Numbered-text caption cleanup, SRT reconstruction, and Ollama failure paths."""

from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from tvutil.cleanup import (
    cleanup_written,
    fits_context,
    lecture_seconds,
    numbered_text,
    parse_cleaned_srt,
    parse_numbered,
    parse_srt,
    reconstruct_srt,
    timestamps_of,
)

ORIGINAL_SRT = (
    "6\n"
    "00:00:10,000 --> 00:00:12,000\n"
    "Okay, let's hand equals open clown dot txt.\n"
    "\n"
    "7\n"
    "00:00:12,000 --> 00:00:15,500\n"
    "Let's for line and hand colon print line dot strip.\n"
)

CLEANED_REPLY = (
    "6: Okay, let's hand = open('clown.txt').\n"
    "7: Let's for line in hand: print(line.strip).\n"
)

CLEANED_SRT = (
    "6\n"
    "00:00:10,000 --> 00:00:12,000\n"
    "Okay, let's hand = open('clown.txt').\n"
    "\n"
    "7\n"
    "00:00:12,000 --> 00:00:15,500\n"
    "Let's for line in hand: print(line.strip).\n"
)

ORIGINAL_VTT = (
    "WEBVTT\n"
    "\n"
    "00:00:10.000 --> 00:00:12.000\n"
    "Okay, let's hand equals open clown dot txt.\n"
    "\n"
    "00:00:12.000 --> 00:00:15.500\n"
    "Let's for line and hand colon print line dot strip.\n"
)

ORIGINAL_TXT = (
    "Okay, let's hand equals open clown dot txt.\n"
    "Let's for line and hand colon print line dot strip.\n"
)


class FakeResponse:
    def __init__(self, body: bytes, status: int = 200) -> None:
        self._body = body
        self.status = status
        self._stream = io.BytesIO(body)

    def read(self) -> bytes:
        return self._body

    def __iter__(self):
        return iter(self._stream)

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *args: object) -> None:
        return None


def tags_payload(model: str = "qwen3-coder:30b") -> bytes:
    return json.dumps({"models": [{"name": model, "model": model}]}).encode("utf-8")


def stream_payload(text: str, *, done_reason: str = "stop") -> bytes:
    lines = [
        json.dumps({"response": text, "done": False}),
        json.dumps({"response": "", "done": True, "done_reason": done_reason}),
    ]
    return ("\n".join(lines) + "\n").encode("utf-8")


class NumberedTextTests(unittest.TestCase):
    def test_numbered_text_uses_caption_ids_and_one_line_each(self) -> None:
        cues = parse_srt(ORIGINAL_SRT)
        self.assertEqual(
            numbered_text(cues),
            "6: Okay, let's hand equals open clown dot txt.\n"
            "7: Let's for line and hand colon print line dot strip.",
        )

    def test_multiline_caption_becomes_one_numbered_line(self) -> None:
        srt = "1\n00:00:00,000 --> 00:00:01,000\nHello\nworld\n"
        cues = parse_srt(srt)
        self.assertEqual(numbered_text(cues), "1: Hello world")


class ReconstructionTests(unittest.TestCase):
    def test_reconstructs_changed_text_and_keeps_timestamps(self) -> None:
        cues = parse_srt(ORIGINAL_SRT)
        texts = parse_numbered(CLEANED_REPLY, cues)
        rebuilt = reconstruct_srt(ORIGINAL_SRT, cues, texts)
        self.assertEqual(timestamps_of(rebuilt), timestamps_of(ORIGINAL_SRT))
        self.assertIn("00:00:10,000 --> 00:00:12,000", rebuilt)
        self.assertIn("00:00:12,000 --> 00:00:15,500", rebuilt)
        self.assertIn("hand = open('clown.txt')", rebuilt)
        self.assertIn("for line in hand: print(line.strip)", rebuilt)
        self.assertNotIn("clown dot txt", rebuilt)

    def test_unchanged_caption_keeps_original_bytes(self) -> None:
        srt = (
            "1\n"
            "00:00:00,000 --> 00:00:01,000\n"
            "Keep  this spacing.\n"
            "\n"
            "2\n"
            "00:00:01,000 --> 00:00:02,000\n"
            "Change me\n"
        )
        cues = parse_srt(srt)
        rebuilt = reconstruct_srt(srt, cues, ["Keep  this spacing.", "Changed."])
        self.assertIn("Keep  this spacing.\n", rebuilt)
        self.assertIn("Changed.\n", rebuilt)
        self.assertEqual(timestamps_of(rebuilt), timestamps_of(srt))

    def test_fourteen_minute_lecture_fits_context(self) -> None:
        blocks = []
        for index in range(1, 321):
            start = (index - 1) * 2
            end = start + 2
            blocks.append(
                f"{index}\n"
                f"00:{start // 60:02d}:{start % 60:02d},000 --> "
                f"00:{end // 60:02d}:{end % 60:02d},000\n"
                "Spoken lecture text for a dense fourteen minute caption cue."
            )
        text = "\n\n".join(blocks) + "\n"
        prompt = "Clean these captions.\n" + text
        self.assertLess(lecture_seconds(parse_srt(text)), 25 * 60)
        self.assertTrue(fits_context(prompt, text))

    def test_timestamp_preservation_after_cleanup(self) -> None:
        cues = parse_srt(ORIGINAL_SRT)
        rebuilt = reconstruct_srt(
            ORIGINAL_SRT,
            cues,
            ["Okay, let's hand = open('clown.txt').", "Let's for line in hand: print(line.strip)."],
        )
        self.assertEqual(
            timestamps_of(rebuilt),
            ["00:00:10,000 --> 00:00:12,000", "00:00:12,000 --> 00:00:15,500"],
        )


class InvalidResponseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.cues = parse_srt(ORIGINAL_SRT)

    def test_missing_caption_id_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            parse_numbered("6: Okay, let's hand = open('clown.txt').\n", self.cues)

    def test_duplicate_or_reordered_ids_are_rejected(self) -> None:
        with self.assertRaises(ValueError):
            parse_numbered(
                "7: Let's for line in hand: print(line.strip).\n"
                "6: Okay, let's hand = open('clown.txt').\n",
                self.cues,
            )

    def test_empty_caption_text_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            parse_numbered("6: \n7: Let's for line in hand: print(line.strip).\n", self.cues)

    def test_markdown_or_extra_lines_are_rejected(self) -> None:
        with self.assertRaises(ValueError):
            parse_numbered("```\n" + CLEANED_REPLY + "```\n", self.cues)
        with self.assertRaises(ValueError):
            parse_numbered(CLEANED_REPLY + "done\n", self.cues)

    def test_cleaned_srt_keeps_ids_and_timestamps(self) -> None:
        texts = parse_cleaned_srt(CLEANED_SRT, self.cues)
        self.assertEqual(
            texts,
            ["Okay, let's hand = open('clown.txt').", "Let's for line in hand: print(line.strip)."],
        )

    def test_cleaned_srt_keeps_original_timestamps_when_model_drifts(self) -> None:
        drifted = CLEANED_SRT.replace("00:00:10,000", "00:00:11,000")
        texts = parse_cleaned_srt(drifted, self.cues)
        rebuilt = reconstruct_srt(ORIGINAL_SRT, self.cues, texts)
        self.assertEqual(timestamps_of(rebuilt), timestamps_of(ORIGINAL_SRT))
        self.assertIn("hand = open('clown.txt')", rebuilt)

    def test_cleaned_srt_rejects_markdown(self) -> None:
        with self.assertRaises(ValueError):
            parse_cleaned_srt("```\n" + CLEANED_SRT + "```\n", self.cues)


class OllamaCleanupTests(unittest.TestCase):
    def write_captions(self, folder: Path) -> Path:
        stem = folder / "lecture"
        stem.with_suffix(".srt").write_text(ORIGINAL_SRT, encoding="utf-8")
        stem.with_suffix(".vtt").write_text(ORIGINAL_VTT, encoding="utf-8")
        stem.with_suffix(".txt").write_text(ORIGINAL_TXT, encoding="utf-8")
        prompt = folder / "caption-cleanup.txt"
        prompt.write_text("Clean these captions.\n", encoding="utf-8")
        return stem

    def cleanup_env(self, folder: Path, **extra: str) -> dict[str, str]:
        env = {
            "OLLAMA_MODEL": "qwen3-coder:30b",
            "OLLAMA_PROMPT": str(folder / "caption-cleanup.txt"),
        }
        env.update(extra)
        return env

    def fake_urlopen(self, generate_body: bytes, *, model: str = "qwen3-coder:30b"):
        def opener(request, timeout=None):
            url = request.full_url if hasattr(request, "full_url") else request.get_full_url()
            if url.endswith("/api/tags"):
                return FakeResponse(tags_payload(model))
            if url.endswith("/api/generate"):
                return FakeResponse(generate_body)
            raise AssertionError(url)

        return opener

    def test_successful_cleanup_replaces_srt_and_sidecars(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            stem = self.write_captions(Path(tmp))
            opener = self.fake_urlopen(stream_payload(CLEANED_SRT))
            with patch.dict(os.environ, self.cleanup_env(Path(tmp)), clear=False):
                with patch("tvutil.cleanup.urllib.request.urlopen", opener):
                    cleanup_written(stem)
            srt = stem.with_suffix(".srt").read_text(encoding="utf-8")
            self.assertIn("hand = open('clown.txt')", srt)
            self.assertEqual(timestamps_of(srt), timestamps_of(ORIGINAL_SRT))
            vtt = stem.with_suffix(".vtt").read_text(encoding="utf-8")
            self.assertIn("hand = open('clown.txt')", vtt)
            self.assertIn("00:00:10.000 --> 00:00:12.000", vtt)
            txt = stem.with_suffix(".txt").read_text(encoding="utf-8")
            self.assertIn("hand = open('clown.txt')", txt)
            leftovers = list(Path(tmp).glob(".*"))
            self.assertEqual(leftovers, [])

    def test_unchanged_valid_response_is_a_noop(self) -> None:
        reply = ORIGINAL_SRT
        with tempfile.TemporaryDirectory() as tmp:
            stem = self.write_captions(Path(tmp))
            before = stem.with_suffix(".srt").read_bytes()
            opener = self.fake_urlopen(stream_payload(reply))
            with patch.dict(os.environ, self.cleanup_env(Path(tmp)), clear=False):
                with patch("tvutil.cleanup.urllib.request.urlopen", opener):
                    _seconds, reason = cleanup_written(stem)
            self.assertEqual(reason, "")
            self.assertEqual(stem.with_suffix(".srt").read_bytes(), before)

    def test_ollama_down_keeps_original_srt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            stem = self.write_captions(Path(tmp))
            before = stem.with_suffix(".srt").read_bytes()

            def opener(request, timeout=None):
                raise urllib.error.URLError("connection refused")

            with patch.dict(os.environ, self.cleanup_env(Path(tmp)), clear=False):
                with patch("tvutil.cleanup.urllib.request.urlopen", opener):
                    cleanup_written(stem)
            self.assertEqual(stem.with_suffix(".srt").read_bytes(), before)
            self.assertEqual(stem.with_suffix(".vtt").read_text(encoding="utf-8"), ORIGINAL_VTT)

    def test_missing_model_keeps_original_srt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            stem = self.write_captions(Path(tmp))
            before = stem.with_suffix(".srt").read_bytes()
            opener = self.fake_urlopen(stream_payload(CLEANED_SRT), model="other:latest")
            with patch.dict(os.environ, self.cleanup_env(Path(tmp)), clear=False):
                with patch("tvutil.cleanup.urllib.request.urlopen", opener):
                    cleanup_written(stem)
            self.assertEqual(stem.with_suffix(".srt").read_bytes(), before)

    def test_invalid_model_response_keeps_original_srt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            stem = self.write_captions(Path(tmp))
            before = stem.with_suffix(".srt").read_bytes()
            opener = self.fake_urlopen(stream_payload("sorry, I cannot do that"))
            with patch.dict(os.environ, self.cleanup_env(Path(tmp)), clear=False):
                with patch("tvutil.cleanup.urllib.request.urlopen", opener):
                    cleanup_written(stem)
            self.assertEqual(stem.with_suffix(".srt").read_bytes(), before)

    def test_truncated_generation_keeps_original_srt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            stem = self.write_captions(Path(tmp))
            before = stem.with_suffix(".srt").read_bytes()
            opener = self.fake_urlopen(stream_payload(CLEANED_SRT, done_reason="length"))
            with patch.dict(os.environ, self.cleanup_env(Path(tmp)), clear=False):
                with patch("tvutil.cleanup.urllib.request.urlopen", opener):
                    cleanup_written(stem)
            self.assertEqual(stem.with_suffix(".srt").read_bytes(), before)

    def test_lecture_of_25_minutes_or_longer_is_skipped(self) -> None:
        long_srt = (
            "1\n"
            "00:24:50,000 --> 00:25:00,000\n"
            "This lecture is long enough to skip cleanup.\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            stem = folder / "lecture"
            stem.with_suffix(".srt").write_text(long_srt, encoding="utf-8")
            (folder / "caption-cleanup.txt").write_text("Clean these captions.\n", encoding="utf-8")
            before = stem.with_suffix(".srt").read_bytes()

            def opener(request, timeout=None):
                raise AssertionError("Ollama should not be called")

            with patch.dict(os.environ, self.cleanup_env(folder), clear=False):
                with patch("tvutil.cleanup.urllib.request.urlopen", opener):
                    cleanup_written(stem)
            self.assertEqual(stem.with_suffix(".srt").read_bytes(), before)

    def test_missing_ollama_prompt_falls_back_to_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            stem = self.write_captions(Path(tmp))
            opener = self.fake_urlopen(stream_payload(CLEANED_SRT))
            env = self.cleanup_env(Path(tmp))
            env.pop("OLLAMA_PROMPT")
            with patch.dict(os.environ, env, clear=False):
                os.environ.pop("OLLAMA_PROMPT", None)
                with patch("tvutil.cleanup.urllib.request.urlopen", opener):
                    cleanup_written(stem)
            srt = stem.with_suffix(".srt").read_text(encoding="utf-8")
            self.assertIn("hand = open('clown.txt')", srt)

    def test_media_yaml_caption_cleanup_is_used(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            stem = self.write_captions(folder)
            (folder / "whisper").mkdir()
            (folder / "whisper" / "caption-cleanup.txt").write_text(
                "Use the collection programming prompt.\n", encoding="utf-8"
            )
            (folder / "media.yaml").write_text(
                "caption_cleanup: caption-cleanup.txt\nentries:\n", encoding="utf-8"
            )
            seen: list[str] = []

            def opener(request, timeout=None):
                url = request.full_url if hasattr(request, "full_url") else request.get_full_url()
                if url.endswith("/api/tags"):
                    return FakeResponse(tags_payload())
                if url.endswith("/api/generate"):
                    body = json.loads(request.data.decode("utf-8"))
                    seen.append(body["prompt"])
                    return FakeResponse(stream_payload(CLEANED_SRT))
                raise AssertionError(url)

            env = self.cleanup_env(folder)
            env.pop("OLLAMA_PROMPT")
            with patch.dict(os.environ, env, clear=False):
                os.environ.pop("OLLAMA_PROMPT", None)
                with patch("tvutil.cleanup.urllib.request.urlopen", opener):
                    cleanup_written(stem)
            self.assertTrue(seen)
            self.assertIn("Use the collection programming prompt.", seen[0])
            srt = stem.with_suffix(".srt").read_text(encoding="utf-8")
            self.assertIn("hand = open('clown.txt')", srt)

    def test_cleanup_prints_prompt_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            stem = self.write_captions(folder)
            (folder / "whisper").mkdir()
            (folder / "whisper" / "caption-cleanup.txt").write_text(
                "Use the collection programming prompt.\n", encoding="utf-8"
            )
            (folder / "media.yaml").write_text(
                "caption_cleanup: caption-cleanup.txt\nentries:\n", encoding="utf-8"
            )
            opener = self.fake_urlopen(stream_payload(CLEANED_SRT))
            env = self.cleanup_env(folder)
            env.pop("OLLAMA_PROMPT")
            captured = io.StringIO()
            with patch.dict(os.environ, env, clear=False):
                os.environ.pop("OLLAMA_PROMPT", None)
                with patch("tvutil.cleanup.urllib.request.urlopen", opener):
                    with patch("sys.stdout", captured):
                        cleanup_written(stem)
            self.assertIn("cleanup: prompt whisper/caption-cleanup.txt", captured.getvalue())
            self.assertIn("cleanup: 2 caption lines patched by ollama pass", captured.getvalue())

    def test_cleanup_prompt_includes_full_vocabulary_and_replacements(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            stem = self.write_captions(folder)
            whisper = folder / "whisper"
            whisper.mkdir()
            vocab_lines = [f"Term{index}" for index in range(1, 41)]
            (whisper / "py4e-whisper-vocabulary.txt").write_text(
                "# course terms\n" + "\n".join(vocab_lines) + "\n",
                encoding="utf-8",
            )
            (whisper / "py4e-captions-replacements.txt").write_text(
                "# rules\ntry accept => try except\n",
                encoding="utf-8",
            )
            (folder / "media.yaml").write_text("entries:\n", encoding="utf-8")
            seen: list[str] = []

            def opener(request, timeout=None):
                url = request.full_url if hasattr(request, "full_url") else request.get_full_url()
                if url.endswith("/api/tags"):
                    return FakeResponse(tags_payload())
                if url.endswith("/api/generate"):
                    body = json.loads(request.data.decode("utf-8"))
                    seen.append(body["prompt"])
                    return FakeResponse(stream_payload(CLEANED_SRT))
                raise AssertionError(url)

            with patch.dict(os.environ, self.cleanup_env(folder), clear=False):
                with patch("tvutil.cleanup.urllib.request.urlopen", opener):
                    cleanup_written(stem)
            self.assertTrue(seen)
            prompt = seen[0]
            self.assertIn("The following vocabulary contains preferred spellings", prompt)
            self.assertIn("Term1", prompt)
            self.assertIn("Term40", prompt)
            self.assertIn("The replacement list contains known speech recognition", prompt)
            self.assertIn("try accept => try except", prompt)
            self.assertIn("Do not introduce terms or content that were not spoken.", prompt)
            self.assertLess(prompt.find("Term40"), prompt.find("Okay, let's hand equals open clown dot txt."))
            self.assertLess(
                prompt.find("try accept => try except"),
                prompt.find("Okay, let's hand equals open clown dot txt."),
            )

    def test_cleanup_prompt_omits_missing_vocabulary_and_replacements(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            stem = self.write_captions(folder)
            (folder / "media.yaml").write_text("entries:\n", encoding="utf-8")
            seen: list[str] = []

            def opener(request, timeout=None):
                url = request.full_url if hasattr(request, "full_url") else request.get_full_url()
                if url.endswith("/api/tags"):
                    return FakeResponse(tags_payload())
                if url.endswith("/api/generate"):
                    body = json.loads(request.data.decode("utf-8"))
                    seen.append(body["prompt"])
                    return FakeResponse(stream_payload(CLEANED_SRT))
                raise AssertionError(url)

            with patch.dict(os.environ, self.cleanup_env(folder), clear=False):
                with patch("tvutil.cleanup.urllib.request.urlopen", opener):
                    cleanup_written(stem)
            self.assertTrue(seen)
            self.assertNotIn("The following vocabulary contains preferred spellings", seen[0])
            self.assertNotIn("The replacement list contains known speech recognition", seen[0])
            self.assertIn("Okay, let's hand equals open clown dot txt.", seen[0])

    def test_named_yaml_prompt_file_missing_skips_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            stem = self.write_captions(folder)
            (folder / "media.yaml").write_text(
                "caption_cleanup: missing-cleanup.txt\nentries:\n", encoding="utf-8"
            )
            before = stem.with_suffix(".srt").read_bytes()

            def opener(request, timeout=None):
                raise AssertionError("Ollama should not be called")

            env = self.cleanup_env(folder)
            env.pop("OLLAMA_PROMPT")
            with patch.dict(os.environ, env, clear=False):
                os.environ.pop("OLLAMA_PROMPT", None)
                with patch("tvutil.cleanup.urllib.request.urlopen", opener):
                    cleanup_written(stem)
            self.assertEqual(stem.with_suffix(".srt").read_bytes(), before)

    def test_named_prompt_file_missing_skips_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            stem = self.write_captions(Path(tmp))
            before = stem.with_suffix(".srt").read_bytes()

            def opener(request, timeout=None):
                raise AssertionError("Ollama should not be called")

            env = self.cleanup_env(Path(tmp), OLLAMA_PROMPT=str(Path(tmp) / "missing-prompt.txt"))
            with patch.dict(os.environ, env, clear=False):
                with patch("tvutil.cleanup.urllib.request.urlopen", opener):
                    cleanup_written(stem)
            self.assertEqual(stem.with_suffix(".srt").read_bytes(), before)

    def test_empty_ollama_model_disables_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            stem = self.write_captions(Path(tmp))
            before = stem.with_suffix(".srt").read_bytes()

            def opener(request, timeout=None):
                raise AssertionError("Ollama should not be called")

            with patch.dict(os.environ, self.cleanup_env(Path(tmp), OLLAMA_MODEL=""), clear=False):
                with patch("tvutil.cleanup.urllib.request.urlopen", opener):
                    cleanup_written(stem)
            self.assertEqual(stem.with_suffix(".srt").read_bytes(), before)

    def test_unset_ollama_model_disables_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            stem = self.write_captions(Path(tmp))
            before = stem.with_suffix(".srt").read_bytes()

            def opener(request, timeout=None):
                raise AssertionError("Ollama should not be called")

            env = self.cleanup_env(Path(tmp))
            env.pop("OLLAMA_MODEL")
            with patch.dict(os.environ, env, clear=False):
                os.environ.pop("OLLAMA_MODEL", None)
                with patch("tvutil.cleanup.urllib.request.urlopen", opener):
                    cleanup_written(stem)
            self.assertEqual(stem.with_suffix(".srt").read_bytes(), before)

    def test_inference_error_keeps_original_srt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            stem = self.write_captions(Path(tmp))
            before = stem.with_suffix(".srt").read_bytes()

            def opener(request, timeout=None):
                url = request.full_url if hasattr(request, "full_url") else request.get_full_url()
                if url.endswith("/api/tags"):
                    return FakeResponse(tags_payload())
                raise urllib.error.URLError("timed out")

            with patch.dict(os.environ, self.cleanup_env(Path(tmp)), clear=False):
                with patch("tvutil.cleanup.urllib.request.urlopen", opener):
                    cleanup_written(stem)
            self.assertEqual(stem.with_suffix(".srt").read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
