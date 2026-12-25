"""Kaltura caption matching, caption choice, and the kaltura/ download layout."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tvutil.catalog import caption_files_in, open_folder, videos_in
from tvutil.kaltura import (
    KalturaClient,
    LocalVideo,
    RemoteEntry,
    kaltura_rel,
    match_videos,
    pick_caption,
    pull,
)


MINI_SRT = "1\n00:00:00,000 --> 00:00:01,000\nHello from Kaltura\n"


class FakeClient(KalturaClient):
    def __init__(self, entries: list[RemoteEntry], captions: dict[str, list[dict]], files: dict[str, bytes]) -> None:
        super().__init__("1038472")
        self.entries = entries
        self.caption_map = captions
        self.files = files
        self.started = False

    def start(self) -> None:
        self.started = True
        self.ks = "widget"

    def playlist(self, playlist_id: str) -> list[RemoteEntry]:
        return list(self.entries)

    def captions(self, entry_id: str) -> list[dict]:
        return list(self.caption_map.get(entry_id, []))

    def serve(self, caption_id: str) -> bytes:
        return self.files[caption_id]


def write_collection(folder: Path, body: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "media.yaml").write_text(body, encoding="utf-8")


class MatchTests(unittest.TestCase):
    def test_stored_kaltura_id_wins(self) -> None:
        local = [LocalVideo("clip.m4v", "Wrong Title (1:00)", 60, "1_abc")]
        remote = [
            RemoteEntry("1_abc", "Actual Kaltura Name", 60),
            RemoteEntry("1_other", "Wrong Title", 60),
        ]
        matches = match_videos(local, remote)
        self.assertEqual(matches[0].remote.id, "1_abc")
        self.assertEqual(matches[0].how, "id")

    def test_title_and_duration_match_when_id_is_blank(self) -> None:
        local = [LocalVideo("lesson/clip.m4v", "DJ 01.01 Welcome (7:33)", 453, "")]
        remote = [RemoteEntry("1_rivimz4s", "DJ 01.01 Welcome (7:33)", 453)]
        matches = match_videos(local, remote)
        self.assertEqual(matches[0].remote.id, "1_rivimz4s")
        self.assertEqual(matches[0].how, "title")

    def test_file_name_matches_kaltura_title(self) -> None:
        local = [LocalVideo("01-Origins/01-03-Origins-Digital.m4v", "CA 01 03 Early digital computers (11:03)", 663, "")]
        remote = [RemoteEntry("1_bznlkgqc", "01-03-Origins-Digital", 663)]
        matches = match_videos(local, remote)
        self.assertEqual(matches[0].remote.id, "1_bznlkgqc")
        self.assertEqual(matches[0].how, "file")

    def test_duration_must_be_close(self) -> None:
        local = [LocalVideo("clip.m4v", "Same Title", 60, "")]
        remote = [RemoteEntry("1_abc", "Same Title", 90)]
        matches = match_videos(local, remote)
        self.assertIsNone(matches[0].remote)

    def test_ambiguous_names_are_left_unmatched(self) -> None:
        local = [LocalVideo("clip.m4v", "Same Title", 60, "")]
        remote = [
            RemoteEntry("1_one", "Same Title", 60),
            RemoteEntry("1_two", "Same Title", 61),
        ]
        matches = match_videos(local, remote)
        self.assertIsNone(matches[0].remote)


class CaptionChoiceTests(unittest.TestCase):
    def test_prefers_edited_english_over_automatic(self) -> None:
        chosen = pick_caption(
            [
                {
                    "id": "1_auto",
                    "status": 2,
                    "languageCode": "en",
                    "label": "English Automatic",
                    "accuracy": 96,
                    "fileExt": "srt",
                },
                {
                    "id": "1_edit",
                    "status": 2,
                    "languageCode": "en",
                    "label": "English",
                    "accuracy": 99,
                    "fileExt": "srt",
                },
            ]
        )
        self.assertEqual(chosen["id"], "1_edit")

    def test_kaltura_path_mirrors_captions_layout(self) -> None:
        self.assertEqual(
            kaltura_rel("01-Origins/01-03-Origins-Digital.m4v"),
            "kaltura/01-Origins/01-03-Origins-Digital.srt",
        )


class DownloadTests(unittest.TestCase):
    def test_apply_writes_mirrored_srt_and_skips_kaltura_in_scans(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            write_collection(
                folder,
                "kaltura_partner_id: 1038472\n"
                "kaltura_service_url: https://www.kaltura.com\n"
                "kaltura_playlist_id: 1_play\n"
                "entries:\n"
                "  01-Origins/01-03-Origins-Digital.m4v:\n"
                "    title: 01 03 Origins Digital (11:03)\n"
                "    duration: 663\n"
                "    kaltura_id: 1_bznlkgqc\n",
            )
            video = folder / "01-Origins" / "01-03-Origins-Digital.m4v"
            video.parent.mkdir()
            video.write_bytes(b"video")
            captions = folder / "captions" / "01-Origins"
            captions.mkdir(parents=True)
            (captions / "01-03-Origins-Digital.srt").write_text(
                "1\n00:00:00,000 --> 00:00:01,000\nHello from Whisper\n",
                encoding="utf-8",
            )
            client = FakeClient(
                [RemoteEntry("1_bznlkgqc", "01-03-Origins-Digital", 663)],
                {
                    "1_bznlkgqc": [
                        {
                            "id": "1_cap",
                            "status": 2,
                            "languageCode": "en",
                            "label": "English",
                            "accuracy": 100,
                            "fileExt": "srt",
                        }
                    ]
                },
                {"1_cap": MINI_SRT.encode()},
            )
            opened = open_folder(folder)
            self.assertEqual(pull(opened, client, apply=True, force=False), 0)
            dest = folder / "kaltura" / "01-Origins" / "01-03-Origins-Digital.srt"
            self.assertEqual(dest.read_text(encoding="utf-8"), MINI_SRT)
            self.assertEqual(videos_in(folder), ["01-Origins/01-03-Origins-Digital.m4v"])
            self.assertEqual(caption_files_in(folder), ["captions/01-Origins/01-03-Origins-Digital.srt"])

            dest.write_text("old\n", encoding="utf-8")
            self.assertEqual(pull(opened, client, apply=True, force=False), 0)
            self.assertEqual(dest.read_text(encoding="utf-8"), "old\n")
            self.assertEqual(pull(opened, client, apply=True, force=True), 0)
            self.assertEqual(dest.read_text(encoding="utf-8"), MINI_SRT)
