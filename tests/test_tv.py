"""Round-trip media.yaml and the catalog commands on a tiny folder."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from datetime import date

from tvutil.captions import (
    apply_rules,
    caption_elapsed_line,
    finish_written,
    video_seconds,
    load_rules,
    note_caption,
    print_replacement_count,
    replace_written,
    replacement_files_line,
    srt_cues_changed,
)
from tvutil.catalog import (
    add_missing,
    apply_meta,
    file_sha256,
    format_elapsed,
    logical_key_from_path,
    open_folder,
    problems,
    check_folder,
    retitle_duration,
    save,
    title_clock,
)
from tvutil.describe import (
    AI_CAPTION_SHA,
    ai_title_prefix,
    assign_draft,
    assign_tags,
    caption_hash_stale,
    context_overflow,
    describe,
    draft_broken,
    drafts_broken,
    drafts_complete,
    fit_transcript,
    llama_argv,
    parse_draft,
    plan as describe_plan,
)
from tvutil.sources import whisper_plan
from tvutil.yamlio import dumps, loads

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = Path("/Users/csev/Desktop/teach/sx64-dj/SX64-2026-Fall-Media/media.yaml")
TV = ROOT / "bin" / "tv"
MINI_VTT = "WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nHello\n"
MINI_SRT = "1\n00:00:00,000 --> 00:00:01,000\nHello\n"


class YamlTests(unittest.TestCase):
    def test_sample_round_trip_values(self) -> None:
        original = SAMPLE.read_text(encoding="utf-8")
        preamble, doc = loads(original)
        self.assertEqual(len(preamble), 2)
        self.assertEqual(len(doc["entries"]), 4)
        again_preamble, again = loads(dumps(preamble, doc))
        self.assertEqual(again_preamble, preamble)
        self.assertEqual(again["course_hint"], doc["course_hint"])
        self.assertEqual(list(again["entries"]), sorted(doc["entries"], key=lambda path: (path.casefold(), path)))
        for path, entry in doc["entries"].items():
            self.assertEqual(again["entries"][path]["title"], entry["title"])
            self.assertEqual(again["entries"][path]["logical_key"], entry["logical_key"])
            self.assertEqual(again["entries"][path]["size"], entry["size"])
            self.assertEqual(again["entries"][path]["sha256"], entry["sha256"])
            self.assertEqual(again["entries"][path].get("description"), entry.get("description"))

    def test_dump_writes_entries_in_folder_file_order(self) -> None:
        doc = {
            "entries": {
                "05-Iterations/05-Iterations-Q-EX-05-01.mov": {"logical_key": "q"},
                "05-Iterations/05-Iterations-A.m4v": {"logical_key": "a"},
                "04-Functions/04-Functions-A.m4v": {"logical_key": "f"},
            }
        }
        _preamble, loaded = loads(dumps([], doc))
        self.assertEqual(
            list(loaded["entries"]),
            [
                "04-Functions/04-Functions-A.m4v",
                "05-Iterations/05-Iterations-A.m4v",
                "05-Iterations/05-Iterations-Q-EX-05-01.mov",
            ],
        )

    def test_format_elapsed_uses_clock_text(self) -> None:
        self.assertEqual(format_elapsed(0), "0:00")
        self.assertEqual(format_elapsed(75.4), "1:15")
        self.assertEqual(format_elapsed(3661), "1:01:01")

    def test_php_parser_accepts_dump(self) -> None:
        preamble, doc = loads(SAMPLE.read_text(encoding="utf-8"))
        dumped = dumps(preamble, doc)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "media.yaml"
            path.write_text(dumped, encoding="utf-8")
            script = r"""
require "/Users/csev/htdocs/tsugi-video/src/bootstrap.php";
$doc = parse_media_yaml(file_get_contents($argv[1]));
if (!isset($doc["entries"]) || count($doc["entries"]) !== 4) { fwrite(STDERR, "bad entries\n"); exit(1); }
$week = $doc["entries"]["2026-11-16-Week12.m4v"];
if ($week["logical_key"] !== "DJF26_12") { fwrite(STDERR, "key\n"); exit(1); }
if ((string) $week["size"] !== "592027748") { fwrite(STDERR, "size\n"); exit(1); }
if (strpos($week["title"], "Owned Rows") === false) { fwrite(STDERR, "title\n"); exit(1); }
echo "ok\n";
"""
            result = subprocess.run(["php", "-r", script, str(path)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ok", result.stdout)

    def test_logical_key_matches_tsugi(self) -> None:
        self.assertEqual(logical_key_from_path("2026-11-16-Week12.m4v"), "2026_11_16_Week12")
        self.assertEqual(logical_key_from_path("lesson-01/hello.mp4"), "lesson_01_hello")


class FolderTests(unittest.TestCase):
    def test_init_and_check_on_a_short_clip(self) -> None:
        ffmpeg = subprocess.run(["ffmpeg", "-version"], capture_output=True)
        if ffmpeg.returncode != 0:
            self.skipTest("ffmpeg is not installed")
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            clip = folder / "week" / "intro.m4v"
            clip.parent.mkdir()
            made = subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=black:s=160x120:d=1",
                    "-f",
                    "lavfi",
                    "-i",
                    "anullsrc=r=16000:cl=mono",
                    "-shortest",
                    "-c:v",
                    "libx264",
                    "-c:a",
                    "aac",
                    "-metadata",
                    "creation_time=2026-11-16T12:00:00Z",
                    str(clip),
                ],
                capture_output=True,
            )
            self.assertEqual(made.returncode, 0, made.stderr.decode())
            opened = open_folder(folder)
            notes = add_missing(opened, hint="Sample course")
            self.assertTrue(any(line.startswith("add ") for line in notes))
            save(opened)
            checked = open_folder(folder)
            self.assertEqual(problems(check_folder(checked, hashes=True)), [])
            self.assertFalse(any(item.kind == "media" for item in check_folder(checked, hashes=False)))
            entry = checked.entries["week/intro.m4v"]
            self.assertEqual(entry["logical_key"], "week_intro")
            self.assertEqual(entry["size"], clip.stat().st_size)
            self.assertEqual(entry["added_at"], date.today().isoformat())
            self.assertEqual(entry["container_creation"], "2026-11-16T12:00:00.000000Z")
            self.assertEqual(checked.doc["course_hint"], "Sample course")

    def test_meta_fills_missing_container_creation(self) -> None:
        ffmpeg = subprocess.run(["ffmpeg", "-version"], capture_output=True)
        if ffmpeg.returncode != 0:
            self.skipTest("ffmpeg is not installed")
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            clip = folder / "clip.m4v"
            made = subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=black:s=160x120:d=1",
                    "-f",
                    "lavfi",
                    "-i",
                    "anullsrc=r=16000:cl=mono",
                    "-shortest",
                    "-c:v",
                    "libx264",
                    "-c:a",
                    "aac",
                    "-metadata",
                    "creation_time=2026-12-07T20:00:00Z",
                    str(clip),
                ],
                capture_output=True,
            )
            self.assertEqual(made.returncode, 0, made.stderr.decode())
            digest = file_sha256(clip)
            (folder / "media.yaml").write_text(
                "entries:\n"
                "  clip.m4v:\n"
                "    logical_key: clip\n"
                "    title: Clip\n"
                f"    size: {clip.stat().st_size}\n"
                f"    sha256: {digest}\n"
                "    duration: 1\n"
                "    duration_text: '00:01'\n"
                "    added_at: '2026-12-01'\n",
                encoding="utf-8",
            )
            opened = open_folder(folder)
            notes = apply_meta(opened, only=[], everything=False)
            self.assertTrue(any("container_creation" in line for line in notes))
            save(opened)
            again = open_folder(folder)
            self.assertTrue(any(line.startswith("ok    ") for line in apply_meta(again, only=[], everything=False)))
            entry = open_folder(folder).entries["clip.m4v"]
            self.assertEqual(entry["container_creation"], "2026-12-07T20:00:00.000000Z")
            self.assertEqual(entry["added_at"], "2026-12-01")
            self.assertEqual(entry["title"], "Clip")

    def test_meta_says_missing_container_creation_is_not_essential(self) -> None:
        ffmpeg = subprocess.run(["ffmpeg", "-version"], capture_output=True)
        if ffmpeg.returncode != 0:
            self.skipTest("ffmpeg is not installed")
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            clip = folder / "clip.mp4"
            made = subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=black:s=160x120:d=1",
                    "-c:v",
                    "libx264",
                    str(clip),
                ],
                capture_output=True,
            )
            self.assertEqual(made.returncode, 0, made.stderr.decode())
            digest = file_sha256(clip)
            (folder / "media.yaml").write_text(
                "entries:\n"
                "  clip.mp4:\n"
                "    logical_key: clip\n"
                "    title: Clip\n"
                f"    size: {clip.stat().st_size}\n"
                f"    sha256: {digest}\n"
                "    duration: 1\n"
                "    duration_text: '00:01'\n",
                encoding="utf-8",
            )
            notes = apply_meta(open_folder(folder), only=[], everything=False)
            self.assertTrue(
                any("Could not read container creation time; not essential" in line for line in notes)
            )
            self.assertNotIn("container_creation", open_folder(folder).entries["clip.mp4"])

    def test_meta_fills_key_and_hash_without_dropping_tags(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            clip = folder / "01-Intro" / "01-Intro-A.m4v"
            clip.parent.mkdir()
            clip.write_bytes(b"not-a-video-but-bytes")
            (folder / "media.yaml").write_text(
                "entries:\n"
                "  01-Intro/01-Intro-A.m4v:\n"
                "    title: Why Program\n"
                "    ai_title: Kept AI title\n"
                "    tags: python, py4e\n"
                "    youtube_id: xyz\n"
                "    md5: abc\n"
                "    size: 1\n"
                "    duration: 751\n"
                "    duration_text: '12:31'\n"
                "    container_creation: '2026-11-16T12:00:00.000000Z'\n"
                "    description: |\n"
                "      Kept description.\n",
                encoding="utf-8",
            )
            opened = open_folder(folder)
            self.assertNotIn("ai_title", opened.entries["01-Intro/01-Intro-A.m4v"])
            self.assertIn("ai_title:", (folder / "media.yaml").read_text(encoding="utf-8"))
            notes = apply_meta(opened, only=[], everything=False)
            self.assertTrue(any("logical_key" in line and "sha256" in line for line in notes))
            save(opened)
            entry = open_folder(folder).entries["01-Intro/01-Intro-A.m4v"]
            self.assertEqual(entry["logical_key"], "01_Intro_01_Intro_A")
            self.assertEqual(entry["size"], clip.stat().st_size)
            self.assertEqual(len(entry["sha256"]), 64)
            self.assertEqual(entry["title"], "Why Program")
            self.assertNotIn("ai_title", entry)
            self.assertNotIn("ai_title:", (folder / "media.yaml").read_text(encoding="utf-8"))
            self.assertEqual(entry["tags"], "python, py4e")
            self.assertEqual(entry["youtube_id"], "xyz")
            self.assertEqual(entry["md5"], "abc")
            self.assertIn("Kept description.", entry["description"])
            again = apply_meta(open_folder(folder), only=[], everything=False)
            self.assertTrue(any(line.startswith("ok    ") for line in again))
            kept = open_folder(folder).entries["01-Intro/01-Intro-A.m4v"]
            self.assertEqual(kept["logical_key"], "01_Intro_01_Intro_A")
            self.assertEqual(kept["tags"], "python, py4e")
            self.assertEqual(kept["added_at"], date.today().isoformat())
            self.assertEqual(kept["container_creation"], "2026-11-16T12:00:00.000000Z")

    def test_retitle_duration_rewrites_only_a_trailing_clock(self) -> None:
        self.assertEqual(retitle_duration("Owned rows (7:54)", 492), "Owned rows (8:12)")
        self.assertEqual(retitle_duration("Owned rows (7:54)", 474), "Owned rows (7:54)")
        self.assertEqual(retitle_duration("Owned rows", 492), "Owned rows")
        self.assertEqual(retitle_duration("Week 12 (part 2)", 90), "Week 12 (part 2)")
        self.assertEqual(retitle_duration("Long lecture (1:02:03)", 3724), "Long lecture (1:02:04)")
        self.assertEqual(title_clock(492), "8:12")

    def test_meta_updates_a_title_clock_when_the_file_length_changes(self) -> None:
        ffmpeg = subprocess.run(["ffmpeg", "-version"], capture_output=True)
        if ffmpeg.returncode != 0:
            self.skipTest("ffmpeg is not installed")
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            clip = folder / "clip.m4v"
            made = subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=black:s=160x120:d=1",
                    "-f",
                    "lavfi",
                    "-i",
                    "anullsrc=r=16000:cl=mono",
                    "-shortest",
                    "-c:v",
                    "libx264",
                    "-c:a",
                    "aac",
                    str(clip),
                ],
                capture_output=True,
            )
            self.assertEqual(made.returncode, 0, made.stderr.decode())
            (folder / "media.yaml").write_text(
                "entries:\n"
                "  clip.m4v:\n"
                "    logical_key: clip\n"
                "    title: Owned rows (7:54)\n"
                "    title_ai: Draft title (7:54)\n"
                "    size: 1\n"
                "    duration: 474\n"
                "    duration_text: '07:54'\n",
                encoding="utf-8",
            )
            opened = open_folder(folder)
            notes = apply_meta(opened, only=[], everything=False)
            self.assertTrue(any("title duration" in line for line in notes))
            self.assertTrue(any("AI title duration" in line for line in notes))
            save(opened)
            entry = open_folder(folder).entries["clip.m4v"]
            self.assertEqual(entry["title"], "Owned rows (0:01)")
            self.assertEqual(entry["title_ai"], "Draft title (0:01)")
            self.assertEqual(entry["duration"], 1)

            opened = open_folder(folder)
            opened.entries["clip.m4v"]["title"] = "Owned rows"
            opened.entries["clip.m4v"]["title_ai"] = "Draft title"
            notes = apply_meta(opened, only=[], everything=True)
            self.assertFalse(any("title duration" in line for line in notes))
            self.assertEqual(opened.entries["clip.m4v"]["title"], "Owned rows")
            self.assertEqual(opened.entries["clip.m4v"]["title_ai"], "Draft title")

    def test_caption_plan_reruns_when_the_media_file_changes_size(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            clip = folder / "clip.m4v"
            clip.write_bytes(b"not a video")
            captions = folder / "captions"
            captions.mkdir()
            (captions / "clip.vtt").write_text(MINI_VTT, encoding="utf-8")
            whisper = folder / "caption-sources" / "whisper"
            whisper.mkdir(parents=True)
            (whisper / "clip.vtt").write_text(MINI_VTT, encoding="utf-8")
            (whisper / "clip.srt").write_text(MINI_SRT, encoding="utf-8")
            (folder / "media.yaml").write_text(
                "entries:\n"
                "  clip.m4v:\n"
                "    title: Clip\n"
                "    size: 11\n"
                "    caption_media_size: 11\n"
                "    caption_at: '2026-01-01'\n"
                "    caption_by: rev\n",
                encoding="utf-8",
            )
            opened = open_folder(folder)
            self.assertEqual(
                whisper_plan(opened, only=[], force=False),
                [("clip.m4v", "adopt hash caption-sources/whisper/clip.vtt")],
            )
            opened.entries["clip.m4v"]["whisper_caption_sha256"] = file_sha256(whisper / "clip.srt")
            self.assertEqual(
                whisper_plan(opened, only=[], force=False),
                [("clip.m4v", "have caption-sources/whisper/clip.vtt")],
            )
            findings = [item for item in check_folder(opened, hashes=False) if item.kind != "media"]
            self.assertEqual(problems(findings), [])
            self.assertEqual(findings, [])

            clip.write_bytes(b"not a video!")
            opened.entries["clip.m4v"]["size"] = clip.stat().st_size
            stale = whisper_plan(opened, only=[], force=False)
            self.assertEqual(
                stale,
                [("clip.m4v", "transcribe -> caption-sources/whisper/clip.vtt  size 11 -> 12")],
            )
            noted = [item for item in check_folder(opened, hashes=False) if item.kind != "media"]
            self.assertEqual(problems(noted), [])
            self.assertEqual(len(noted), 1)
            self.assertEqual(noted[0].kind, "captions")
            self.assertIn("caption_media_size 11", noted[0].detail)
            self.assertIn("file is 12", noted[0].detail)

            fresh = open_folder(folder)
            fresh.entries["clip.m4v"].pop("caption_media_size")
            fresh.entries["clip.m4v"]["whisper_caption_sha256"] = file_sha256(
                folder / "caption-sources" / "whisper" / "clip.srt"
            )
            self.assertEqual(
                whisper_plan(fresh, only=[], force=False),
                [("clip.m4v", "have caption-sources/whisper/clip.vtt")],
            )
            self.assertTrue(note_caption(fresh, "clip.m4v", by="whisper"))
            entry = fresh.entries["clip.m4v"]
            self.assertEqual(entry["caption_media_size"], 12)
            self.assertEqual(entry["caption_at"], date.today().isoformat())
            self.assertEqual(entry["caption_by"], "whisper")
            text = dumps([], fresh.doc)
            self.assertLess(text.index("caption_media_size"), text.index("caption_at"))
            self.assertLess(text.index("caption_at"), text.index("caption_by"))
            fresh.entries["clip.m4v"]["caption_source_sha256"] = "abc"
            text = dumps([], fresh.doc)
            self.assertLess(text.index("caption_by"), text.index("caption_source_sha256"))
            self.assertLess(text.index("size:"), text.index("caption_media_size"))

    def test_replacements_leave_timestamps_alone(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rules = Path(tmp) / "sample-captions-replacements.txt"
            rules.write_text("Django => django\n00:00:01.000 => nope\n", encoding="utf-8")
            loaded = load_rules([rules])
            text = "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nLearn Django\n"
            cleaned = apply_rules(text, loaded, ".vtt")
            self.assertIn("00:00:01.000 --> 00:00:02.000", cleaned)
            self.assertIn("Learn django", cleaned)
            self.assertNotIn("nope", cleaned)

    def test_replacement_does_not_rewrite_the_corrected_word(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rules = Path(tmp) / "sample-captions-replacements.txt"
            rules.write_text("TTsugi => Tsugi\nsugi => Tsugi\n", encoding="utf-8")
            loaded = load_rules([rules])
            text = "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nThe TTsugi server and sugi\n"
            cleaned = apply_rules(text, loaded, ".vtt")
            self.assertIn("The Tsugi server and Tsugi", cleaned)
            self.assertNotIn("TTsugi", cleaned)

    def test_replacements_run_again_after_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            stem = Path(tmp) / "clip"
            rules = Path(tmp) / "sample-captions-replacements.txt"
            rules.write_text("try accept => try except\n", encoding="utf-8")
            loaded = load_rules([rules])
            stem.with_suffix(".srt").write_text(
                "1\n00:00:01,000 --> 00:00:02,000\nuse a try accept block\n",
                encoding="utf-8",
            )
            stem.with_suffix(".vtt").write_text(
                "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nuse a try accept block\n",
                encoding="utf-8",
            )
            stem.with_suffix(".txt").write_text("use a try accept block\n", encoding="utf-8")
            replace_written(stem, loaded)
            self.assertIn("try except", stem.with_suffix(".srt").read_text(encoding="utf-8"))
            self.assertIn("try except", stem.with_suffix(".vtt").read_text(encoding="utf-8"))
            self.assertIn("try except", stem.with_suffix(".txt").read_text(encoding="utf-8"))
            self.assertIn("00:00:01,000 --> 00:00:02,000", stem.with_suffix(".srt").read_text(encoding="utf-8"))
            self.assertEqual(replace_written(stem, loaded), 0)

    def test_replacement_count_is_zero_when_nothing_changes(self) -> None:
        srt = "1\n00:00:01,000 --> 00:00:02,000\nhello world\n"
        self.assertEqual(srt_cues_changed(srt, srt), 0)
        with tempfile.TemporaryDirectory() as tmp:
            stem = Path(tmp) / "clip"
            rules = Path(tmp) / "sample-captions-replacements.txt"
            rules.write_text("try accept => try except\n", encoding="utf-8")
            loaded = load_rules([rules])
            stem.with_suffix(".srt").write_text(srt, encoding="utf-8")
            self.assertEqual(replace_written(stem, loaded), 0)
            self.assertEqual(stem.with_suffix(".srt").read_text(encoding="utf-8"), srt)

    def test_multiple_replacements_in_one_cue_count_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rules = Path(tmp) / "sample-captions-replacements.txt"
            rules.write_text("try accept => try except\nmbox short => mbox-short\n", encoding="utf-8")
            loaded = load_rules([rules])
            before = "1\n00:00:01,000 --> 00:00:02,000\ntry accept the mbox short file\n"
            after = apply_rules(before, loaded, ".srt")
            self.assertIn("try except", after)
            self.assertIn("mbox-short", after)
            self.assertEqual(srt_cues_changed(before, after), 1)

    def test_final_replacement_pass_counts_srt_cues(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            stem = Path(tmp) / "clip"
            rules = Path(tmp) / "sample-captions-replacements.txt"
            rules.write_text("try accept => try except\n", encoding="utf-8")
            loaded = load_rules([rules])
            stem.with_suffix(".srt").write_text(
                "1\n00:00:01,000 --> 00:00:02,000\nuse a try accept block\n"
                "\n"
                "2\n00:00:02,000 --> 00:00:03,000\nleave this line alone\n",
                encoding="utf-8",
            )
            stem.with_suffix(".vtt").write_text(
                "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nuse a try accept block\n",
                encoding="utf-8",
            )
            stem.with_suffix(".txt").write_text("use a try accept block\n", encoding="utf-8")
            self.assertEqual(replace_written(stem, loaded), 1)
            buf = StringIO()
            with patch("sys.stdout", buf):
                print_replacement_count(0, "before cleanup")
                print_replacement_count(1, "after cleanup")
            self.assertEqual(
                buf.getvalue(),
                "replacements: 0 caption lines patched (before cleanup)\n"
                "replacements: 1 caption line patched (after cleanup)\n",
            )
            buf = StringIO()
            with patch("sys.stdout", buf):
                print_replacement_count(0)
            self.assertEqual(buf.getvalue(), "replacements: 0 caption lines patched\n")
            self.assertEqual(
                replacement_files_line([rules], loaded, Path(tmp)),
                "replacements: sample-captions-replacements.txt (1 rule)",
            )
            self.assertEqual(replacement_files_line([], []), "replacements: not found")

    def test_caption_elapsed_line_omits_ollama_when_unconfigured(self) -> None:
        env = os.environ.copy()
        env.pop("OLLAMA_MODEL", None)
        env.pop("OLLAMA_URL", None)
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(caption_elapsed_line(81, 0), "whisper 1:21")
            self.assertEqual(caption_elapsed_line(81, 0, 751), "video 12:31  whisper 1:21")
        env["OLLAMA_MODEL"] = "qwen3-coder:30b"
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(
                caption_elapsed_line(81, 0),
                "whisper 1:21  ollama 0:00  file 1:21",
            )
            self.assertEqual(
                caption_elapsed_line(81, 0, 751),
                "video 12:31  whisper 1:21  ollama 0:00  file 1:21",
            )

    def test_video_seconds_prefers_stored_duration(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder_path = Path(tmp)
            (folder_path / "clip.m4v").write_bytes(b"clip")
            (folder_path / "media.yaml").write_text(
                "entries:\n  clip.m4v:\n    duration: 751\n",
                encoding="utf-8",
            )
            folder = open_folder(folder_path)
            with patch("tvutil.captions.probe_duration", return_value=12) as probe:
                self.assertEqual(video_seconds(folder, "clip.m4v"), 751)
                probe.assert_not_called()
            folder.entries["clip.m4v"] = {}
            with patch("tvutil.captions.probe_duration", return_value=12) as probe:
                self.assertEqual(video_seconds(folder, "clip.m4v"), 12)
                probe.assert_called_once()

    def test_second_replacement_pass_runs_only_when_cleanup_is_configured(self) -> None:
        srt = "1\n00:00:01,000 --> 00:00:03,000\nuse a try accept block\n"
        vtt = "WEBVTT\n\n00:00:01.000 --> 00:00:03.000\nuse a try accept block\n"
        with tempfile.TemporaryDirectory() as tmp:
            rules = Path(tmp) / "sample-captions-replacements.txt"
            rules.write_text("try accept => try except\n", encoding="utf-8")
            loaded = load_rules([rules])
            stem = Path(tmp) / "clip"
            stem.with_suffix(".srt").write_text(srt, encoding="utf-8")
            stem.with_suffix(".vtt").write_text(vtt, encoding="utf-8")
            stem.with_suffix(".txt").write_text("use a try accept block\n", encoding="utf-8")
            env = os.environ.copy()
            env.pop("OLLAMA_MODEL", None)
            env.pop("OLLAMA_URL", None)
            with patch.dict(os.environ, env, clear=True):
                finish_written(stem, loaded)
            self.assertIn("try accept", stem.with_suffix(".srt").read_text(encoding="utf-8"))

            stem.with_suffix(".srt").write_text(srt, encoding="utf-8")
            stem.with_suffix(".vtt").write_text(vtt, encoding="utf-8")
            stem.with_suffix(".txt").write_text("use a try accept block\n", encoding="utf-8")
            env["OLLAMA_MODEL"] = "qwen3-coder:30b"
            with patch.dict(os.environ, env, clear=True):
                with patch("tvutil.captions.cleanup_written", return_value=(0.0, "")):
                    finish_written(stem, loaded)
            self.assertIn("try except", stem.with_suffix(".srt").read_text(encoding="utf-8"))


class DescribeTests(unittest.TestCase):
    def test_llama_argv_is_one_shot(self) -> None:
        command = llama_argv("llama-cli", Path("/models/q.gguf"), Path("/tmp/prompt.txt"))
        self.assertEqual(command[0], "llama-cli")
        self.assertIn("--single-turn", command)
        self.assertIn("--simple-io", command)
        self.assertEqual(command[command.index("--reasoning") + 1], "off")
        self.assertIn("--no-display-prompt", command)
        self.assertEqual(command[command.index("-c") + 1], "32768")
        self.assertEqual(command[command.index("-n") + 1], "512")
        self.assertEqual(command[command.index("-m") + 1], "/models/q.gguf")
        self.assertEqual(command[command.index("-f") + 1], "/tmp/prompt.txt")

    def test_long_transcript_is_shortened_to_fit_context(self) -> None:
        overflow = context_overflow(
            "Error: request (16340 tokens) exceeds the available context size (8192 tokens), try increasing it"
        )
        self.assertIsNotNone(overflow)
        assert overflow is not None
        self.assertEqual(overflow.requested, 16340)
        self.assertEqual(overflow.available, 8192)
        transcript = ("lecture word " * 4000).strip()
        fitted = fit_transcript(transcript, overflow.requested, overflow.available)
        self.assertLess(len(fitted), len(transcript))
        self.assertIn("\n...\n", fitted)
        self.assertTrue(fitted.startswith("lecture word"))
        self.assertTrue(fitted.endswith("lecture word"))

    def test_parse_json_draft(self) -> None:
        raw = """Here you go:
```json
{"title": "Owned rows", "description": "The class walks through rows a user owns."}
```
"""
        title, description, tags = parse_draft(raw)
        self.assertEqual(title, "Owned rows")
        self.assertIn("rows a user owns", description)
        self.assertEqual(tags, "")

    def test_parse_json_tags_drop_short_ones(self) -> None:
        raw = '{"title": "Lists", "description": "A list holds items.", "tags": ["py", "lists", "C", "<html>"]}'
        title, description, tags = parse_draft(raw)
        self.assertEqual(title, "Lists")
        self.assertIn("holds items", description)
        self.assertEqual(tags, "lists, html")

    def test_parse_draft_strips_think_block(self) -> None:
        raw = """<think>scratch</think>
TITLE
Owned rows and crispy forms

DESCRIPTION
The lecture walks through rows a user owns.

Menus and crispy forms come next.
"""
        title, description, tags = parse_draft(raw)
        self.assertEqual(title, "Owned rows and crispy forms")
        self.assertIn("rows a user owns", description)
        self.assertIn("crispy forms", description)
        self.assertEqual(tags, "")

    def test_assign_draft_fills_blank_catalog_fields(self) -> None:
        entry = {"tags": "djf26", "duration": 474}
        placed = assign_draft(entry, "Owned rows (12:00)", "First paragraph.\n\nSecond paragraph.")
        self.assertEqual(placed, "title")
        self.assertEqual(entry["title"], "Owned rows (7:54)")
        self.assertTrue(entry["description"].endswith("\n"))
        self.assertNotIn("title_ai", entry)
        self.assertEqual(assign_tags(entry, "django, forms", "djf26, django"), "tags_ai")
        self.assertEqual(entry["tags"], "djf26")
        self.assertEqual(entry["tags_ai"], "django, forms, djf26")
        blank = {"duration": 10}
        self.assertEqual(assign_tags(blank, "py, lists"), "tags")
        self.assertEqual(blank["tags"], "lists")
        self.assertTrue(drafts_complete({
            "title": "old",
            "description": "kept",
            "title_ai": "draft",
            "description_ai": "draft",
            "tags": "py4e",
        }))
        self.assertFalse(drafts_complete({
            "title": "old",
            "description": "kept",
            "title_ai": "draft",
            "description_ai": "draft",
        }))
        broken = {
            "title": "A Reading of Chapter 7",
            "description": "Kept.",
            "title_ai": "Loading model... (46:02)",
            "description_ai": "available commands:\n  /exit or Ctrl+C",
            "tags": "cc4e",
        }
        self.assertTrue(draft_broken(broken["title_ai"]))
        self.assertTrue(drafts_broken(broken))
        self.assertFalse(drafts_complete(broken))
        self.assertFalse(draft_broken("C Standard I/O Library"))

    def test_assign_draft_keeps_an_existing_title(self) -> None:
        entry = {"title": "old", "tags": "djf26, si357", "duration": 474, "description": "Kept.\n"}
        placed = assign_draft(entry, "Owned rows (12:00)", "First paragraph.\n\nSecond paragraph.")
        self.assertEqual(placed, "title_ai")
        self.assertEqual(entry["title"], "old")
        self.assertEqual(entry["description"], "Kept.\n")
        self.assertEqual(entry["title_ai"], "Owned rows (7:54)")
        prefixed = {"title": "old", "description": "Kept.\n", "duration": 474}
        assign_draft(prefixed, "Owned rows (12:00)", "First paragraph.", prefix="DJ 04 01")
        self.assertEqual(prefixed["title_ai"], "DJ 04 01 Owned rows (7:54)")
        self.assertEqual(entry["tags"], "djf26, si357")
        self.assertIn("Second paragraph.", entry["description_ai"])
        self.assertEqual(assign_tags(entry, "python, C, <html>, python, loops"), "tags_ai")
        self.assertEqual(entry["tags"], "djf26, si357")
        self.assertEqual(entry["tags_ai"], "python, html, loops")
        text = dumps([], {"entries": {"clip.m4v": entry}})
        _preamble, doc = loads(text)
        saved = doc["entries"]["clip.m4v"]
        self.assertEqual(saved["title"], "old")
        self.assertEqual(saved["title_ai"], "Owned rows (7:54)")
        self.assertEqual(saved["tags"], "djf26, si357")
        self.assertEqual(saved["tags_ai"], "python, html, loops")
        self.assertIn("Second paragraph.", saved["description_ai"])

    def test_assign_draft_takes_the_ai_title_when_title_is_still_the_filename(self) -> None:
        entry = {
            "title": "01-Intro-01 (8:01)",
            "duration": 481,
            "description_ai": "Kept draft.\n",
        }
        placed = assign_draft(
            entry,
            "Why Program?",
            "First paragraph.",
            prefix="PY 01 01",
            rel="01-Intro/01-Intro-01.m4v",
        )
        self.assertEqual(placed, "title")
        self.assertEqual(entry["title"], "PY 01 01 Why Program? (8:01)")
        self.assertEqual(entry["title_ai"], "PY 01 01 Why Program? (8:01)")
        self.assertEqual(entry["description"], "First paragraph.\n")
        self.assertEqual(entry["description_ai"], "First paragraph.\n")
        assign_draft(
            entry,
            "A later draft",
            "Second paragraph.",
            prefix="PY 01 01",
            rel="01-Intro/01-Intro-01.m4v",
        )
        self.assertEqual(entry["title"], "PY 01 01 Why Program? (8:01)")
        self.assertEqual(entry["title_ai"], "PY 01 01 A later draft (8:01)")
        self.assertEqual(entry["description"], "First paragraph.\n")
        self.assertEqual(entry["description_ai"], "Second paragraph.\n")

    def test_ai_title_prefix_numbers_folders_and_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "dj-course"
            root.mkdir()
            entries = []
            for folder_name in ("aa", "bb", "cc", "dd"):
                for index, stem in enumerate(("one", "two"), start=1):
                    if folder_name != "dd" and index == 2:
                        continue
                    entries.append(f"  {folder_name}/{stem}.m4v:\n    title: Clip\n")
            (root / "media.yaml").write_text("entries:\n" + "".join(entries), encoding="utf-8")
            opened = open_folder(root)
            self.assertEqual(ai_title_prefix(opened, "aa/one.m4v"), "DJ 01 01")
            self.assertEqual(ai_title_prefix(opened, "dd/one.m4v"), "DJ 04 01")
            self.assertEqual(ai_title_prefix(opened, "dd/two.m4v"), "DJ 04 02")
            opened.doc["title_prefix"] = "course"
            opened.doc["title_ordinal_start"] = 0
            self.assertEqual(ai_title_prefix(opened, "aa/one.m4v"), "CO 01 01")
            numbered = Path(tmp) / "py-course"
            numbered.mkdir()
            (numbered / "media.yaml").write_text(
                "entries:\n"
                "  00-Install/00-Install-A.m4v:\n    title: Clip\n"
                "  00-Install/00-Install-B.m4v:\n    title: Clip\n"
                "  04-Django/12-forms.m4v:\n    title: Clip\n"
                "  04-Django/012-forms.m4v:\n    title: Clip\n"
                "  012-Advanced/012-intro.m4v:\n    title: Clip\n"
                "  012-Advanced/clip.m4v:\n    title: Clip\n"
                "  extras/clip.m4v:\n    title: Clip\n",
                encoding="utf-8",
            )
            numbered_folder = open_folder(numbered)
            self.assertEqual(ai_title_prefix(numbered_folder, "00-Install/00-Install-A.m4v"), "PY 00 01")
            self.assertEqual(ai_title_prefix(numbered_folder, "00-Install/00-Install-B.m4v"), "PY 00 02")
            self.assertEqual(ai_title_prefix(numbered_folder, "04-Django/12-forms.m4v"), "PY 04 12")
            self.assertEqual(ai_title_prefix(numbered_folder, "04-Django/012-forms.m4v"), "PY 04 012")
            self.assertEqual(ai_title_prefix(numbered_folder, "012-Advanced/012-intro.m4v"), "PY 012 01")
            self.assertEqual(ai_title_prefix(numbered_folder, "012-Advanced/clip.m4v"), "PY 012 02")
            self.assertEqual(ai_title_prefix(numbered_folder, "extras/clip.m4v"), "PY 04 01")
            flat = Path(tmp) / "sx-course"
            flat.mkdir()
            (flat / "media.yaml").write_text(
                "entries:\n"
                "  012-final.m4v:\n    title: Clip\n"
                "  12-week.m4v:\n    title: Clip\n"
                "  2026-date.m4v:\n    title: Clip\n"
                "  one.m4v:\n    title: Clip\n",
                encoding="utf-8",
            )
            flat_folder = open_folder(flat)
            self.assertEqual(ai_title_prefix(flat_folder, "012-final.m4v"), "SX 012")
            self.assertEqual(ai_title_prefix(flat_folder, "12-week.m4v"), "SX 12")
            self.assertEqual(ai_title_prefix(flat_folder, "2026-date.m4v"), "SX 03")
            self.assertEqual(ai_title_prefix(flat_folder, "one.m4v"), "SX 04")

    def test_describe_plan_needs_a_transcript(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "media.yaml").write_text(
                "entries:\n  clip.m4v:\n    title: Clip\n",
                encoding="utf-8",
            )
            opened = open_folder(folder)
            self.assertEqual(describe_plan(opened, only=[], force=False), [("clip.m4v", "missing captions/clip.txt")])
            captions = folder / "captions"
            captions.mkdir()
            (captions / "clip.txt").write_text("hello\n", encoding="utf-8")
            self.assertEqual(
                describe_plan(opened, only=[], force=False),
                [("clip.m4v", "draft from captions/clip.txt")],
            )

    def test_describe_adopts_a_hash_and_redrafts_when_the_caption_changes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "clip.m4v").write_bytes(b"not a video")
            captions = folder / "captions"
            captions.mkdir()
            (captions / "clip.vtt").write_text(MINI_VTT, encoding="utf-8")
            transcript = captions / "clip.txt"
            transcript.write_text("hello\n", encoding="utf-8")
            (folder / "media.yaml").write_text(
                "entries:\n"
                "  clip.m4v:\n"
                "    title: Clip\n"
                "    title_ai: Clip draft\n"
                "    tags: python\n"
                "    size: 11\n"
                "    description: |\n"
                "      Kept.\n"
                "    description_ai: |\n"
                "      Draft.\n",
                encoding="utf-8",
            )
            opened = open_folder(folder)
            self.assertEqual(describe_plan(opened, only=[], force=False), [("clip.m4v", "adopt hash")])
            self.assertFalse(caption_hash_stale(opened, "clip.m4v", opened.entries["clip.m4v"]))
            findings = [item for item in check_folder(opened, hashes=False) if item.kind != "media"]
            self.assertEqual(problems(findings), [])
            self.assertEqual(findings, [])

            failures, wrote = describe(opened, only=[], force=False, model=None, timeout=1)
            self.assertEqual(failures, 0)
            self.assertEqual(wrote, 1)
            digest = file_sha256(transcript)
            self.assertEqual(opened.entries["clip.m4v"][AI_CAPTION_SHA], digest)
            self.assertEqual(opened.entries["clip.m4v"]["title_ai"], "Clip draft")
            self.assertEqual(opened.entries["clip.m4v"]["title"], "Clip")
            self.assertEqual(describe_plan(opened, only=[], force=False), [("clip.m4v", "have drafts")])

            transcript.write_text("hello again\n", encoding="utf-8")
            self.assertTrue(caption_hash_stale(opened, "clip.m4v", opened.entries["clip.m4v"]))
            self.assertEqual(
                describe_plan(opened, only=[], force=False),
                [("clip.m4v", "draft from captions/clip.txt  caption hash changed")],
            )
            noted = [item for item in check_folder(opened, hashes=False) if item.kind != "media"]
            self.assertEqual(problems(noted), [])
            self.assertEqual(len(noted), 1)
            self.assertEqual(noted[0].kind, "describe")
            text = dumps([], opened.doc)
            self.assertIn(AI_CAPTION_SHA, text)
            self.assertLess(text.index("title_ai"), text.index(AI_CAPTION_SHA))

    def test_describe_adopts_an_ai_title_when_title_is_still_the_filename(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "01-Intro-01.m4v").write_bytes(b"not a video")
            captions = folder / "captions"
            captions.mkdir()
            (captions / "01-Intro-01.vtt").write_text(MINI_VTT, encoding="utf-8")
            transcript = captions / "01-Intro-01.txt"
            transcript.write_text("hello\n", encoding="utf-8")
            digest = file_sha256(transcript)
            (folder / "media.yaml").write_text(
                "entries:\n"
                "  01-Intro-01.m4v:\n"
                "    title: 01-Intro-01 (8:01)\n"
                "    title_ai: PY 01 01 Why Program? (8:01)\n"
                "    tags: python\n"
                "    size: 11\n"
                "    description_ai: |\n"
                "      Draft.\n"
                f"    ai_caption_sha256: {digest}\n",
                encoding="utf-8",
            )
            opened = open_folder(folder)
            self.assertEqual(
                describe_plan(opened, only=[], force=False),
                [("01-Intro-01.m4v", "adopt title and description")],
            )
            failures, wrote = describe(opened, only=[], force=False, model=None, timeout=1)
            self.assertEqual(failures, 0)
            self.assertEqual(wrote, 1)
            self.assertEqual(opened.entries["01-Intro-01.m4v"]["title"], "PY 01 01 Why Program? (8:01)")
            self.assertEqual(
                opened.entries["01-Intro-01.m4v"]["title_ai"],
                "PY 01 01 Why Program? (8:01)",
            )
            self.assertEqual(opened.entries["01-Intro-01.m4v"]["description"], "Draft.\n")
            self.assertEqual(
                describe_plan(opened, only=[], force=False),
                [("01-Intro-01.m4v", "have drafts")],
            )

    def test_describe_adopts_an_ai_description_when_description_is_blank(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "01-Intro-01.m4v").write_bytes(b"not a video")
            captions = folder / "captions"
            captions.mkdir()
            (captions / "01-Intro-01.vtt").write_text(MINI_VTT, encoding="utf-8")
            transcript = captions / "01-Intro-01.txt"
            transcript.write_text("hello\n", encoding="utf-8")
            digest = file_sha256(transcript)
            (folder / "media.yaml").write_text(
                "entries:\n"
                "  01-Intro-01.m4v:\n"
                "    title: PY 01 01 Why Program? (8:01)\n"
                "    title_ai: PY 01 01 Why Program? (8:01)\n"
                "    tags: python\n"
                "    size: 11\n"
                "    description_ai: |\n"
                "      Draft.\n"
                f"    ai_caption_sha256: {digest}\n",
                encoding="utf-8",
            )
            opened = open_folder(folder)
            self.assertEqual(
                describe_plan(opened, only=[], force=False),
                [("01-Intro-01.m4v", "adopt description")],
            )
            failures, wrote = describe(opened, only=[], force=False, model=None, timeout=1)
            self.assertEqual(failures, 0)
            self.assertEqual(wrote, 1)
            self.assertEqual(opened.entries["01-Intro-01.m4v"]["title"], "PY 01 01 Why Program? (8:01)")
            self.assertEqual(opened.entries["01-Intro-01.m4v"]["description"], "Draft.\n")
            self.assertEqual(
                describe_plan(opened, only=[], force=False),
                [("01-Intro-01.m4v", "have drafts")],
            )


class CliTests(unittest.TestCase):
    def test_check_rejects_a_jpeg_named_mov(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            fake = folder / "lecture.mov"
            fake.write_bytes(b"\xff\xd8\xff\xe0" + b"JFIF fake jpeg")
            (folder / "media.yaml").write_text(
                "entries:\n"
                "  lecture.mov:\n"
                "    logical_key: lecture\n"
                "    title: Lecture\n"
                f"    size: {fake.stat().st_size}\n",
                encoding="utf-8",
            )
            opened = open_folder(folder)
            findings = check_folder(opened, hashes=False)
            media = [item for item in findings if item.kind == "media"]
            self.assertEqual(len(media), 1)
            self.assertEqual(media[0].rel, "lecture.mov")
            self.assertIn("JPEG", media[0].detail)
            self.assertTrue(problems(findings))
            result = subprocess.run([str(TV), "check", str(folder)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("lecture.mov", result.stdout)
        self.assertIn("JPEG", result.stdout)
        self.assertIn("Replace a file that is not a video.", result.stdout)

    def test_check_rejects_bytes_that_are_not_video(self) -> None:
        ffprobe = subprocess.run(["ffprobe", "-version"], capture_output=True)
        if ffprobe.returncode != 0:
            self.skipTest("ffprobe is not installed")
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            clip = folder / "clip.m4v"
            clip.write_bytes(b"not a video")
            (folder / "media.yaml").write_text(
                "entries:\n"
                "  clip.m4v:\n"
                "    logical_key: clip\n"
                "    title: Clip\n"
                f"    size: {clip.stat().st_size}\n",
                encoding="utf-8",
            )
            findings = check_folder(open_folder(folder), hashes=False)
            media = [item for item in findings if item.kind == "media" and item.rel == "clip.m4v"]
            self.assertEqual(len(media), 1)
            self.assertIn("not a video", media[0].detail)

    def test_check_reads_caption_headers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            captions = folder / "captions"
            captions.mkdir()
            (captions / "good.vtt").write_text(MINI_VTT, encoding="utf-8")
            (captions / "good.srt").write_text(MINI_SRT, encoding="utf-8")
            (captions / "swapped.vtt").write_text(MINI_SRT, encoding="utf-8")
            (captions / "swapped.srt").write_text(MINI_VTT, encoding="utf-8")
            (captions / "empty.vtt").write_text("WEBVTT\n", encoding="utf-8")
            findings = check_folder(open_folder(folder), hashes=False)
            bad = {item.rel: item.detail for item in findings if item.kind == "caption"}
            self.assertNotIn("captions/good.vtt", bad)
            self.assertNotIn("captions/good.srt", bad)
            self.assertIn("SRT", bad["captions/swapped.vtt"])
            self.assertIn("WebVTT", bad["captions/swapped.srt"])
            self.assertIn("cue timing", bad["captions/empty.vtt"])
            result = subprocess.run([str(TV), "check", str(folder)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("captions/swapped.vtt", result.stdout)
        self.assertIn("1 of 3 vtt files format checked", result.stdout)
        self.assertIn("1 of 2 srt files format checked", result.stdout)
        self.assertIn("Fix the caption file.", result.stdout)

    def test_check_tells_you_to_init_a_new_video(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "2026-12-10-Final.m4v").write_bytes(b"not a video")
            result = subprocess.run([str(TV), "check", str(folder)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("2026-12-10-Final.m4v", result.stdout)
        self.assertIn("Run tv init, then tv init --apply.", result.stdout)

    def test_check_tells_you_which_meta_command(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            clip = folder / "clip.m4v"
            clip.write_bytes(b"not a video")
            (folder / "media.yaml").write_text(
                "entries:\n  clip.m4v:\n    size: 1\n    sha256: aaaa\n",
                encoding="utf-8",
            )
            sized = subprocess.run([str(TV), "check", str(folder)], capture_output=True, text=True)
            self.assertIn("Run tv meta, then tv meta --apply.", sized.stdout)
            (folder / "media.yaml").write_text(
                f"entries:\n  clip.m4v:\n    size: {clip.stat().st_size}\n    sha256: aaaa\n",
                encoding="utf-8",
            )
            hashed = subprocess.run([str(TV), "check", "--hashes", str(folder)], capture_output=True, text=True)
            self.assertIn("Run tv meta --all, then tv meta --all --apply.", hashed.stdout)
            self.assertNotIn("tv meta, then tv meta --apply.", hashed.stdout)

    def test_describe_drafts_only_new_captions_unless_forced(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "clip.m4v").write_bytes(b"not a video")
            captions = folder / "captions"
            captions.mkdir()
            (captions / "clip.vtt").write_text("WEBVTT\n", encoding="utf-8")
            transcript = captions / "clip.txt"
            transcript.write_text("hello\n", encoding="utf-8")
            yaml_path = folder / "media.yaml"
            yaml_path.write_text(
                "entries:\n"
                "  clip.m4v:\n"
                "    title: Clip\n"
                "    title_ai: Clip draft\n"
                "    tags: python\n"
                "    size: 11\n"
                "    description: |\n"
                "      Kept.\n"
                "    description_ai: |\n"
                "      Draft.\n",
                encoding="utf-8",
            )
            dry = subprocess.run([str(TV), "describe", str(folder)], capture_output=True, text=True)
            self.assertEqual(dry.returncode, 0, dry.stdout + dry.stderr)
            self.assertIn("adopt hash  clip.m4v", dry.stdout)
            self.assertIn("Dry run. Pass --apply to draft AI title, description, and tags from captions/.", dry.stdout)
            self.assertNotIn("ai_caption_sha256:", yaml_path.read_text(encoding="utf-8"))

            applied = subprocess.run(
                [str(TV), "describe", "--apply", str(folder)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
            self.assertIn("adopt  clip.m4v  ai_caption_sha256", applied.stdout)
            self.assertIn("Wrote ", applied.stdout)
            digest = file_sha256(transcript)
            self.assertIn(f"ai_caption_sha256: {digest}", yaml_path.read_text(encoding="utf-8"))
            self.assertIn("title_ai: Clip draft", yaml_path.read_text(encoding="utf-8"))

            again = subprocess.run([str(TV), "describe", str(folder)], capture_output=True, text=True)
            self.assertEqual(again.returncode, 0, again.stdout + again.stderr)
            self.assertIn("have drafts  clip.m4v", again.stdout)
            self.assertIn("Nothing to draft.", again.stdout)

            transcript.write_text("hello again\n", encoding="utf-8")
            changed = subprocess.run([str(TV), "describe", str(folder)], capture_output=True, text=True)
            self.assertEqual(changed.returncode, 0, changed.stdout + changed.stderr)
            self.assertIn("draft from captions/clip.txt  caption hash changed  clip.m4v", changed.stdout)

            forced = subprocess.run(
                [str(TV), "describe", "--force", str(folder)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(forced.returncode, 0, forced.stdout + forced.stderr)
            self.assertIn("draft from captions/clip.txt  clip.m4v", forced.stdout)

    def test_captions_apply_adopts_a_caption_hash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "clip.m4v").write_bytes(b"not a video")
            captions = folder / "captions"
            captions.mkdir()
            (captions / "clip.vtt").write_text("WEBVTT\n", encoding="utf-8")
            (captions / "clip.txt").write_text("hello\n", encoding="utf-8")
            yaml_path = folder / "media.yaml"
            yaml_path.write_text(
                "entries:\n"
                "  clip.m4v:\n"
                "    title: Clip\n"
                "    title_ai: Clip draft\n"
                "    tags: python\n"
                "    size: 11\n"
                "    description: |\n"
                "      Kept.\n"
                "    description_ai: |\n"
                "      Draft.\n",
                encoding="utf-8",
            )
            dry = subprocess.run([str(TV), "all", str(folder)], capture_output=True, text=True)
            self.assertEqual(dry.returncode, 0, dry.stdout + dry.stderr)
            self.assertIn("adopt hash  clip.m4v", dry.stdout)
            applied = subprocess.run(
                [str(TV), "all", "--apply", str(folder)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
            self.assertIn("adopt  clip.m4v  ai_caption_sha256", applied.stdout)
            self.assertIn("Wrote ", applied.stdout)
            text = yaml_path.read_text(encoding="utf-8")
            self.assertIn("ai_caption_sha256:", text)
            self.assertIn("title_ai: Clip draft", text)
            again = subprocess.run([str(TV), "all", str(folder)], capture_output=True, text=True)
            self.assertIn("have drafts  clip.m4v", again.stdout)

    def test_all_dry_run_does_not_write(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "clip.m4v").write_bytes(b"not a video")
            result = subprocess.run([str(TV), "all", str(folder)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("add   clip.m4v", result.stdout)
            self.assertIn("transcribe -> caption-sources/whisper/clip.vtt  clip.m4v", result.stdout)
            self.assertIn(
                "Dry run. Pass --apply to write media.yaml, generate captions, adopt, and draft titles.",
                result.stdout,
            )
            self.assertFalse((folder / "media.yaml").exists())

    def test_all_apply_writes_a_new_entry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "clip.m4v").write_bytes(b"not a video")
            captions = folder / "captions"
            captions.mkdir()
            (captions / "clip.vtt").write_text("WEBVTT\n", encoding="utf-8")
            result = subprocess.run([str(TV), "all", "--apply", str(folder)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("Wrote ", result.stdout)
            text = (folder / "media.yaml").read_text(encoding="utf-8")
            self.assertIn("logical_key: clip", text)
            self.assertIn("sha256:", text)
            self.assertIn("added_at:", text)

    def test_all_apply_leaves_a_finished_folder_alone(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            clip = folder / "clip.m4v"
            clip.write_bytes(b"not a video")
            captions = folder / "captions"
            captions.mkdir()
            (captions / "clip.vtt").write_text("WEBVTT\n", encoding="utf-8")
            (captions / "clip.txt").write_text("hello\n", encoding="utf-8")
            yaml_path = folder / "media.yaml"
            digest = file_sha256(captions / "clip.txt")
            yaml_path.write_text(
                "entries:\n"
                "  clip.m4v:\n"
                "    logical_key: clip\n"
                f"    title: Clip\n"
                "    title_ai: Clip draft\n"
                "    tags: python, loops\n"
                "    size: 11\n"
                "    sha256: abc\n"
                "    duration: 1\n"
                "    duration_text: '0:01'\n"
                "    container_creation: '2026-11-16T12:00:00.000000Z'\n"
                f"    ai_caption_sha256: {digest}\n"
                "    description_ai: |\n"
                "      Draft.\n"
                "    description: |\n"
                "      Kept.\n",
                encoding="utf-8",
            )
            before = yaml_path.read_text(encoding="utf-8")
            result = subprocess.run([str(TV), "all", "--apply", str(folder)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("Nothing to change.", result.stdout)
            self.assertEqual(yaml_path.read_text(encoding="utf-8"), before)

    def test_all_force_lists_a_rebuild_when_captions_exist(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "clip.m4v").write_bytes(b"not a video")
            captions = folder / "captions"
            captions.mkdir()
            (captions / "clip.vtt").write_text("WEBVTT\n", encoding="utf-8")
            (captions / "clip.txt").write_text("hello\n", encoding="utf-8")
            yaml_path = folder / "media.yaml"
            digest = file_sha256(captions / "clip.txt")
            yaml_path.write_text(
                "entries:\n"
                "  clip.m4v:\n"
                "    logical_key: clip\n"
                "    title: Clip\n"
                "    title_ai: Clip draft\n"
                "    tags: python, loops\n"
                "    size: 11\n"
                "    sha256: abc\n"
                "    duration: 1\n"
                "    duration_text: '0:01'\n"
                "    container_creation: '2026-11-16T12:00:00.000000Z'\n"
                f"    ai_caption_sha256: {digest}\n"
                "    description_ai: |\n"
                "      Draft.\n"
                "    description: |\n"
                "      Kept.\n",
                encoding="utf-8",
            )
            kept = subprocess.run([str(TV), "all", str(folder)], capture_output=True, text=True)
            self.assertEqual(kept.returncode, 0, kept.stdout + kept.stderr)
            self.assertIn("keep published captions  clip.m4v", kept.stdout)
            forced = subprocess.run(
                [str(TV), "all", "--force", str(folder)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(forced.returncode, 0, forced.stdout + forced.stderr)
            self.assertIn("transcribe -> caption-sources/whisper/clip.vtt  clip.m4v", forced.stdout)
            self.assertIn("draft from captions/clip.txt  clip.m4v", forced.stdout)
            self.assertNotIn("keep published captions  clip.m4v", forced.stdout)

    def test_new_creates_a_collection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "pyfree-media"
            created = subprocess.run([str(TV), "new", str(folder)], capture_output=True, text=True)
            self.assertEqual(created.returncode, 0, created.stdout + created.stderr)
            self.assertIn("Wrote media.env", created.stdout)
            self.assertIn("Wrote media.yaml", created.stdout)
            self.assertIn("source ./media.env", created.stdout)
            self.assertTrue((folder / "media.env").is_file())
            self.assertTrue((folder / "media.yaml").is_file())
            again = subprocess.run([str(TV), "new", str(folder)], capture_output=True, text=True)
            self.assertEqual(again.returncode, 1, again.stdout + again.stderr)
            self.assertIn("already has media.env", again.stderr)
            help_text = subprocess.run([str(TV), "help"], capture_output=True, text=True)
            self.assertIn("new", help_text.stdout)

    def test_passes_stop_and_explain_missing_tools(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "clip.m4v").write_bytes(b"not a video")
            captions = folder / "captions"
            captions.mkdir()
            (captions / "clip.txt").write_text("hello\n", encoding="utf-8")
            (folder / "media.yaml").write_text(
                "entries:\n  clip.m4v:\n    title: Clip\n    size: 11\n",
                encoding="utf-8",
            )
            env = os.environ.copy()
            env["WHISPER"] = "/no/such/whisper-cli"
            whisper_run = subprocess.run(
                [str(TV), "captions", "whisper", str(folder)],
                capture_output=True,
                text=True,
                env=env,
            )
            self.assertEqual(whisper_run.returncode, 1, whisper_run.stdout + whisper_run.stderr)
            self.assertIn("/no/such/whisper-cli is not on PATH", whisper_run.stderr)

            whisper = folder / "caption-sources" / "whisper"
            whisper.mkdir(parents=True)
            (whisper / "clip.srt").write_text(MINI_SRT, encoding="utf-8")
            (whisper / "clip.vtt").write_text(MINI_VTT, encoding="utf-8")
            env = os.environ.copy()
            env["OLLAMA_MODEL"] = ""
            env["OLLAMA_URL"] = ""
            ollama = subprocess.run(
                [str(TV), "captions", "ollama", str(folder)],
                capture_output=True,
                text=True,
                env=env,
            )
            self.assertEqual(ollama.returncode, 1, ollama.stdout + ollama.stderr)
            self.assertIn("OLLAMA_MODEL is unset", ollama.stderr)

            env = os.environ.copy()
            env["LLAMA"] = "/no/such/llama-cli"
            describe = subprocess.run(
                [str(TV), "describe", str(folder)],
                capture_output=True,
                text=True,
                env=env,
            )
            self.assertEqual(describe.returncode, 1, describe.stdout + describe.stderr)
            self.assertIn("/no/such/llama-cli is not on PATH", describe.stderr)

    def test_check_real_folder(self) -> None:
        result = subprocess.run([str(TV), "check", str(SAMPLE.parent)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("4 entries", result.stdout)
        self.assertIn("4 files validated as video", result.stdout)
        self.assertIn("4 vtt files format checked", result.stdout)
        self.assertIn("4 srt files format checked", result.stdout)
        self.assertIn("In step.", result.stdout)


if __name__ == "__main__":
    unittest.main()
