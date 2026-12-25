"""Kaltura caption matching, caption choice, and the kaltura/ download layout."""

from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path

from tvutil.catalog import caption_files_in, open_folder, save, videos_in
from tvutil.kaltura import (
    KalturaClient,
    LocalVideo,
    RemoteEntry,
    caption_source,
    kaltura_rel,
    match_videos,
    pick_caption,
    pull,
    should_adopt,
)


MINI_SRT = "1\n00:00:00,000 --> 00:00:01,000\nHello from Kaltura\n"
AUTO_SRT = "1\n00:00:00,000 --> 00:00:01,000\nHello automatic\n"
EDIT_SRT = "1\n00:00:00,000 --> 00:00:01,000\nHello from DJ free\n"
EDIT_SRT_V2 = "1\n00:00:00,000 --> 00:00:01,000\nHello again from DJ free\n"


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


def english_asset(caption_id: str, label: str, accuracy: int = 99) -> dict:
    return {
        "id": caption_id,
        "status": 2,
        "languageCode": "en",
        "label": label,
        "accuracy": accuracy,
        "fileExt": "srt",
    }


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
                english_asset("1_auto", "English Automatic", 96),
                english_asset("1_edit", "English", 99),
            ]
        )
        self.assertEqual(chosen["id"], "1_edit")
        self.assertEqual(caption_source(chosen), "edited")
        self.assertEqual(caption_source(english_asset("1_auto", "English Automatic")), "automatic")

    def test_kaltura_path_mirrors_captions_layout(self) -> None:
        self.assertEqual(
            kaltura_rel("01-Origins/01-03-Origins-Digital.m4v"),
            "kaltura/01-Origins/01-03-Origins-Digital.srt",
        )

    def test_automatic_does_not_replace_whisper_or_rev(self) -> None:
        whisper = LocalVideo("clip.m4v", "Clip", 60, "1_abc", caption_by="whisper")
        rev = LocalVideo("clip.m4v", "Clip", 60, "1_abc", caption_by="rev")
        self.assertFalse(
            should_adopt(whisper, source="automatic", hash_changed=True, force=False, has_caption=True)
        )
        self.assertFalse(
            should_adopt(rev, source="automatic", hash_changed=True, force=True, has_caption=True)
        )
        self.assertFalse(
            should_adopt(rev, source="edited", hash_changed=True, force=True, has_caption=True)
        )
        self.assertTrue(
            should_adopt(whisper, source="automatic", hash_changed=True, force=False, has_caption=False)
        )
        self.assertTrue(
            should_adopt(whisper, source="edited", hash_changed=True, force=False, has_caption=True)
        )


class DownloadTests(unittest.TestCase):
    def test_apply_bootstraps_id_hashes_raw_caption_and_adopts_edited(self) -> None:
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
                "    duration: 663\n",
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
            (captions / "01-03-Origins-Digital.vtt").write_text(
                "WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nHello from Whisper\n",
                encoding="utf-8",
            )
            whisper = folder / "whisper"
            whisper.mkdir()
            (whisper / "dj4e-captions-replacements.txt").write_text(
                "DJ free => DJ4E\n",
                encoding="utf-8",
            )
            raw = EDIT_SRT.encode()
            client = FakeClient(
                [RemoteEntry("1_bznlkgqc", "01-03-Origins-Digital", 663)],
                {"1_bznlkgqc": [english_asset("1_cap", "English")]},
                {"1_cap": raw},
            )
            opened = open_folder(folder)
            code, wrote = pull(opened, client, apply=True, force=False)
            self.assertEqual(code, 0)
            self.assertTrue(wrote)
            save(opened)
            dest = folder / "kaltura" / "01-Origins" / "01-03-Origins-Digital.srt"
            self.assertEqual(dest.read_bytes(), raw)
            self.assertIn("Hello from Whisper", (captions / "01-03-Origins-Digital.srt").read_text(encoding="utf-8"))
            entry = opened.entries["01-Origins/01-03-Origins-Digital.m4v"]
            self.assertEqual(entry["kaltura_id"], "1_bznlkgqc")
            self.assertEqual(entry["kaltura_caption_by"], "edited")
            self.assertEqual(entry["kaltura_caption_sha256"], hashlib.sha256(raw).hexdigest())
            self.assertNotEqual(entry.get("caption_by"), "rev")

            opened = open_folder(folder)
            code, wrote = pull(opened, client, apply=True, force=False, adopt=True)
            self.assertEqual(code, 0)
            save(opened)
            adopted = (captions / "01-03-Origins-Digital.srt").read_text(encoding="utf-8")
            self.assertIn("Hello from DJ4E", adopted)
            self.assertTrue((captions / "01-03-Origins-Digital.vtt").read_text(encoding="utf-8").startswith("WEBVTT"))
            self.assertEqual(opened.entries["01-Origins/01-03-Origins-Digital.m4v"]["caption_by"], "kaltura")
            self.assertEqual(opened.entries["01-Origins/01-03-Origins-Digital.m4v"]["kaltura_caption_by"], "edited")
            self.assertEqual(videos_in(folder), ["01-Origins/01-03-Origins-Digital.m4v"])
            self.assertEqual(
                caption_files_in(folder),
                [
                    "captions/01-Origins/01-03-Origins-Digital.srt",
                    "captions/01-Origins/01-03-Origins-Digital.vtt",
                ],
            )

            opened = open_folder(folder)
            (captions / "01-03-Origins-Digital.srt").write_text("kept\n", encoding="utf-8")
            code, wrote = pull(opened, client, apply=True, force=False, adopt=True)
            self.assertEqual(code, 0)
            self.assertEqual((captions / "01-03-Origins-Digital.srt").read_text(encoding="utf-8"), "kept\n")

            client.files["1_cap"] = EDIT_SRT_V2.encode()
            code, wrote = pull(opened, client, apply=True, force=False, adopt=True)
            self.assertEqual(code, 0)
            save(opened)
            self.assertIn("Hello again from DJ4E", (captions / "01-03-Origins-Digital.srt").read_text(encoding="utf-8"))

    def test_automatic_fills_missing_captions_and_later_edited_upgrades(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            write_collection(
                folder,
                "kaltura_partner_id: 1038472\n"
                "kaltura_playlist_id: 1_play\n"
                "entries:\n"
                "  clip.m4v:\n"
                "    title: Clip\n"
                "    duration: 60\n"
                "    kaltura_id: 1_abc\n",
            )
            (folder / "clip.m4v").write_bytes(b"video")
            client = FakeClient(
                [RemoteEntry("1_abc", "Clip", 60)],
                {"1_abc": [english_asset("1_auto", "English Automatic", 96)]},
                {"1_auto": AUTO_SRT.encode()},
            )
            opened = open_folder(folder)
            self.assertEqual(pull(opened, client, apply=True, force=False)[0], 0)
            save(opened)
            self.assertFalse((folder / "captions" / "clip.srt").exists())
            self.assertEqual(opened.entries["clip.m4v"]["kaltura_caption_by"], "automatic")

            opened = open_folder(folder)
            self.assertEqual(pull(opened, client, apply=True, force=False, adopt=True)[0], 0)
            save(opened)
            self.assertIn("Hello automatic", (folder / "captions" / "clip.srt").read_text(encoding="utf-8"))
            self.assertEqual(opened.entries["clip.m4v"]["caption_by"], "kaltura")

            client.caption_map["1_abc"] = [
                english_asset("1_auto", "English Automatic", 96),
                english_asset("1_edit", "English", 99),
            ]
            client.files["1_edit"] = EDIT_SRT.encode()
            opened = open_folder(folder)
            self.assertEqual(pull(opened, client, apply=True, force=False, adopt=True)[0], 0)
            save(opened)
            self.assertIn("Hello from DJ free", (folder / "captions" / "clip.srt").read_text(encoding="utf-8"))
            self.assertEqual(opened.entries["clip.m4v"]["caption_by"], "kaltura")
            self.assertEqual(opened.entries["clip.m4v"]["kaltura_caption_by"], "edited")

            client.caption_map["1_abc"] = [english_asset("1_auto", "English Automatic", 96)]
            opened = open_folder(folder)
            kept = (folder / "captions" / "clip.srt").read_text(encoding="utf-8")
            self.assertEqual(pull(opened, client, apply=True, force=False, adopt=True)[0], 0)
            self.assertEqual((folder / "captions" / "clip.srt").read_text(encoding="utf-8"), kept)
            self.assertEqual(opened.entries["clip.m4v"]["caption_by"], "kaltura")
            self.assertEqual(opened.entries["clip.m4v"]["kaltura_caption_by"], "edited")

    def test_adopt_leaves_a_rev_caption_alone(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            write_collection(
                folder,
                "kaltura_partner_id: 1038472\n"
                "kaltura_playlist_id: 1_play\n"
                "entries:\n"
                "  clip.m4v:\n"
                "    title: Clip\n"
                "    duration: 60\n"
                "    kaltura_id: 1_abc\n"
                "    caption_by: rev\n",
            )
            (folder / "clip.m4v").write_bytes(b"video")
            captions = folder / "captions"
            captions.mkdir()
            (captions / "clip.srt").write_text(
                "1\n00:00:00,000 --> 00:00:01,000\nHello from Rev\n",
                encoding="utf-8",
            )
            (captions / "clip.vtt").write_text(
                "WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nHello from Rev\n",
                encoding="utf-8",
            )
            client = FakeClient(
                [RemoteEntry("1_abc", "Clip", 60)],
                {"1_abc": [english_asset("1_edit", "English")]},
                {"1_edit": EDIT_SRT.encode()},
            )
            opened = open_folder(folder)
            self.assertEqual(pull(opened, client, apply=True, force=True, adopt=True)[0], 0)
            save(opened)
            self.assertIn("Hello from Rev", (captions / "clip.srt").read_text(encoding="utf-8"))
            self.assertEqual(opened.entries["clip.m4v"]["caption_by"], "rev")
            self.assertEqual(opened.entries["clip.m4v"]["kaltura_caption_by"], "edited")

    def test_missing_captions_wait_for_a_later_pull(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            write_collection(
                folder,
                "kaltura_partner_id: 1038472\n"
                "kaltura_playlist_id: 1_play\n"
                "entries:\n"
                "  clip.m4v:\n"
                "    title: Clip\n"
                "    duration: 60\n",
            )
            (folder / "clip.m4v").write_bytes(b"video")
            client = FakeClient(
                [RemoteEntry("1_abc", "Clip", 60)],
                {"1_abc": []},
                {},
            )
            opened = open_folder(folder)
            code, wrote = pull(opened, client, apply=True, force=False)
            self.assertEqual(code, 0)
            self.assertTrue(wrote)
            save(opened)
            self.assertEqual(opened.entries["clip.m4v"]["kaltura_id"], "1_abc")
            self.assertFalse((folder / "kaltura" / "clip.srt").exists())
            self.assertFalse((folder / "captions" / "clip.vtt").exists())

    def test_dry_run_does_not_write_id_or_captions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            write_collection(
                folder,
                "kaltura_partner_id: 1038472\n"
                "kaltura_playlist_id: 1_play\n"
                "entries:\n"
                "  clip.m4v:\n"
                "    title: Clip\n"
                "    duration: 60\n",
            )
            (folder / "clip.m4v").write_bytes(b"video")
            client = FakeClient(
                [RemoteEntry("1_abc", "Clip", 60)],
                {"1_abc": [english_asset("1_cap", "English")]},
                {"1_cap": MINI_SRT.encode()},
            )
            opened = open_folder(folder)
            code, wrote = pull(opened, client, apply=False, force=False, adopt=True)
            self.assertEqual(code, 0)
            self.assertFalse(wrote)
            self.assertNotIn("kaltura_id", opened.entries["clip.m4v"])
            self.assertFalse((folder / "kaltura").exists())
            self.assertFalse((folder / "captions").exists())
