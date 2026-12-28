"""Caption inventory, preview HTML, and the localhost preview server."""

from __future__ import annotations

import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from tvapp.preview_server import PreviewServer
from tvutil.catalog import open_folder
from tvutil.preview import caption_as_vtt, inventory_preview, preview_html, preview_url


VTT_CURRENT = "WEBVTT\n\n00:00:00.000 --> 00:00:38.000\nHello from production\n"
VTT_STALE = "WEBVTT\n\n00:00:00.000 --> 00:00:02.000\nOld recording\n"
SRT_WHISPER = "1\n00:00:00,000 --> 00:00:39,000\nHello from Whisper\n"


def _collection(folder: Path) -> None:
    (folder / "week").mkdir()
    (folder / "week" / "intro.m4v").write_bytes(b"fake-video-bytes-0123456789")
    (folder / "media.yaml").write_text(
        "entries:\n"
        "  week/intro.m4v:\n"
        "    title: Intro lecture\n"
        "    description: A short hello.\n"
        "    duration: 40\n",
        encoding="utf-8",
    )


class PreviewInventoryTests(unittest.TestCase):
    def test_valid_sources_become_radio_choices(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _collection(folder)
            captions = folder / "captions" / "week"
            captions.mkdir(parents=True)
            (captions / "intro.vtt").write_text(VTT_CURRENT, encoding="utf-8")
            whisper = folder / "caption-sources" / "whisper" / "week"
            whisper.mkdir(parents=True)
            (whisper / "intro.srt").write_text(SRT_WHISPER, encoding="utf-8")
            ollama = folder / "caption-sources" / "ollama" / "week"
            ollama.mkdir(parents=True)
            (ollama / "intro.vtt").write_text(VTT_STALE, encoding="utf-8")
            inventory = inventory_preview(open_folder(folder), "week/intro.m4v")
            self.assertEqual([choice.source for choice in inventory.valid], ["production", "whisper"])
            self.assertEqual([choice.source for choice in inventory.stale], ["ollama"])
            self.assertEqual(inventory.default_source, "production")
            page = preview_html(inventory)
            self.assertIn('video id="video"', page)
            self.assertIn("Preview captions", page)
            self.assertIn("Raw Whisper", page)
            self.assertIn("Ollama out of date", page)
            self.assertNotIn('value="ollama"', page)
            self.assertIn("/media/week/intro.m4v", page)
            self.assertIn("A short hello.", page)

    def test_stale_production_captions_are_reported(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _collection(folder)
            captions = folder / "captions" / "week"
            captions.mkdir(parents=True)
            (captions / "intro.vtt").write_text(VTT_STALE, encoding="utf-8")
            inventory = inventory_preview(open_folder(folder), "week/intro.m4v")
            self.assertEqual(inventory.valid, ())
            page = preview_html(inventory)
            self.assertIn("Captions out of date", page)
            self.assertNotIn("Preview captions", page)
            self.assertIn("No current captions", page)

    def test_no_captions_plays_the_video_alone(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _collection(folder)
            inventory = inventory_preview(open_folder(folder), "week/intro.m4v")
            self.assertEqual(inventory.choices, ())
            page = preview_html(inventory)
            self.assertIn("<video id=\"video\"", page)
            self.assertNotIn("preview-chooser", page)
            self.assertNotIn("<track ", page)

    def test_srt_is_served_as_webvtt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "intro.srt"
            path.write_text(SRT_WHISPER, encoding="utf-8")
            text = caption_as_vtt(path)
            self.assertTrue(text.startswith("WEBVTT\n"))
            self.assertIn("00:00:00.000 --> 00:00:39.000", text)
            self.assertIn("Hello from Whisper", text)


class PreviewServerTests(unittest.TestCase):
    def test_server_serves_page_video_range_and_captions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _collection(folder)
            captions = folder / "captions" / "week"
            captions.mkdir(parents=True)
            (captions / "intro.vtt").write_text(VTT_CURRENT, encoding="utf-8")
            whisper = folder / "caption-sources" / "whisper" / "week"
            whisper.mkdir(parents=True)
            (whisper / "intro.srt").write_text(SRT_WHISPER, encoding="utf-8")
            server = PreviewServer()
            origin = server.ensure(folder)
            try:
                page = urllib.request.urlopen(origin + preview_url("week/intro.m4v")).read().decode("utf-8")
                self.assertIn("Intro lecture", page)
                self.assertIn("Raw Whisper", page)
                request = urllib.request.Request(
                    origin + "/media/week/intro.m4v",
                    headers={"Range": "bytes=0-3"},
                )
                with urllib.request.urlopen(request) as response:
                    self.assertEqual(response.status, 206)
                    self.assertEqual(response.read(), b"fake")
                vtt = urllib.request.urlopen(origin + "/captions/whisper/week/intro.vtt").read().decode("utf-8")
                self.assertTrue(vtt.startswith("WEBVTT"))
                self.assertIn("Hello from Whisper", vtt)
                css = urllib.request.urlopen(origin + "/assets/style.css").read().decode("utf-8")
                self.assertIn("player-page", css)
                with self.assertRaises(urllib.error.HTTPError) as raised:
                    urllib.request.urlopen(origin + "/media/../media.yaml")
                self.assertEqual(raised.exception.code, 404)
                raised.exception.close()
            finally:
                server.stop()
