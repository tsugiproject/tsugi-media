"""Round-trip media.yaml and the catalog commands on a tiny folder."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

from tvutil.captions import apply_rules, load_rules
from tvutil.catalog import (
    add_missing,
    logical_key_from_path,
    open_folder,
    problems,
    check_folder,
    save,
)
from tvutil.yamlio import dumps, loads

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = Path("/Users/csev/Desktop/teach/sx64-dj/SX64-2026-Fall-Media/media.yaml")
TV = ROOT / "bin" / "tv"


class YamlTests(unittest.TestCase):
    def test_sample_round_trip_values(self) -> None:
        original = SAMPLE.read_text(encoding="utf-8")
        preamble, doc = loads(original)
        self.assertEqual(len(preamble), 2)
        self.assertEqual(len(doc["entries"]), 3)
        again_preamble, again = loads(dumps(preamble, doc))
        self.assertEqual(again_preamble, preamble)
        self.assertEqual(again["course_hint"], doc["course_hint"])
        self.assertEqual(again["entries"].keys(), doc["entries"].keys())
        for path, entry in doc["entries"].items():
            self.assertEqual(again["entries"][path]["title"], entry["title"])
            self.assertEqual(again["entries"][path]["logical_key"], entry["logical_key"])
            self.assertEqual(again["entries"][path]["size"], entry["size"])
            self.assertEqual(again["entries"][path]["sha256"], entry["sha256"])
            self.assertEqual(again["entries"][path]["description"], entry["description"])

    def test_php_parser_accepts_dump(self) -> None:
        preamble, doc = loads(SAMPLE.read_text(encoding="utf-8"))
        dumped = dumps(preamble, doc)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "media.yaml"
            path.write_text(dumped, encoding="utf-8")
            script = r"""
require "/Users/csev/htdocs/tsugi-video/src/bootstrap.php";
$doc = parse_media_yaml(file_get_contents($argv[1]));
if (!isset($doc["entries"]) || count($doc["entries"]) !== 3) { fwrite(STDERR, "bad entries\n"); exit(1); }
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
            entry = checked.entries["week/intro.m4v"]
            self.assertEqual(entry["logical_key"], "week_intro")
            self.assertEqual(entry["size"], clip.stat().st_size)
            self.assertEqual(checked.doc["course_hint"], "Sample course")

    def test_replacements_leave_timestamps_alone(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rules = Path(tmp) / "sample-whisper-replacements.txt"
            rules.write_text("Django => django\n00:00:01.000 => nope\n", encoding="utf-8")
            loaded = load_rules([rules])
            text = "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nLearn Django\n"
            cleaned = apply_rules(text, loaded, ".vtt")
            self.assertIn("00:00:01.000 --> 00:00:02.000", cleaned)
            self.assertIn("Learn django", cleaned)
            self.assertNotIn("nope", cleaned)


class CliTests(unittest.TestCase):
    def test_check_real_folder(self) -> None:
        result = subprocess.run([str(TV), "check", str(SAMPLE.parent)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("3 entries", result.stdout)
        self.assertIn("In step.", result.stdout)


if __name__ == "__main__":
    unittest.main()
