"""Collection discovery, manifest editing, validation, and safe saving."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from datetime import date

from tvutil.collection import (
    ArchiveError,
    ManifestConflict,
    ManifestInvalid,
    CaptionError,
    CollectionError,
    accept_replacements,
    add_discovered,
    add_folder,
    add_video_file,
    archive_item,
    bootstrap_collection,
    delete_folder,
    delete_video,
    folders_in,
    archived_files,
    replace_archived,
    replacement_destinations,
    unarchive_item,
    check_messages,
    collection_keys,
    visible_collection_keys,
    discovered_files,
    extra_entry_fields,
    find_collection,
    inventory,
    is_dirty,
    missing_files,
    open_collection,
    caption_duration_matches,
    human_caption_check,
    make_captions,
    refresh_metadata,
    save_collection,
    set_collection_field,
    set_entry_field,
    set_media_archive,
    tsugi_media_root,
    validate_save,
    write_media_env_var,
)
from tvutil.yamlio import loads

SAMPLE = """# Drop this folder on Upload. Tsugi Video reads media.yaml.
# collection is omitted so the selected collection is used.

course_hint: Sample course
extra_tags: sample
entries:
  missing.m4v:
    logical_key: missing
    title: Gone
    size: 4
  week/intro.m4v:
    logical_key: week_intro
    title: Intro
    tags: sample
    size: 11
    sha256: abc
    youtube_id: keep-me
    description: |
      Kept description.
"""


def _write_sample(folder: Path) -> None:
    (folder / "week").mkdir()
    (folder / "week" / "intro.m4v").write_bytes(b"not a video")
    (folder / "new-clip.m4v").write_bytes(b"another clip")
    captions = folder / "captions" / "week"
    captions.mkdir(parents=True)
    (captions / "intro.vtt").write_text("WEBVTT\n", encoding="utf-8")
    (folder / "media.yaml").write_text(SAMPLE, encoding="utf-8")


class DiscoveryTests(unittest.TestCase):
    def test_finds_media_yaml_in_the_selected_folder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _write_sample(folder)
            self.assertEqual(find_collection(folder), folder.resolve())

    def test_walks_up_from_a_subfolder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _write_sample(folder)
            self.assertEqual(find_collection(folder / "week"), folder.resolve())

    def test_opens_a_folder_that_has_no_manifest_yet(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "clip.m4v").write_bytes(b"clip")
            collection = open_collection(folder)
            self.assertFalse(collection.folder.exists)
            self.assertEqual(discovered_files(collection), ["clip.m4v"])
            self.assertFalse(collection.yaml_path.exists())

    def test_rejects_a_missing_path(self) -> None:
        with self.assertRaises(CollectionError):
            find_collection(Path("/no/such/tsugi-media-folder"))


class InventoryTests(unittest.TestCase):
    def test_inventory_shows_manifest_rows_and_discovered_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _write_sample(folder)
            collection = open_collection(folder)
            rows = {row.rel: row for row in inventory(collection)}
            self.assertEqual(set(rows), {"week/intro.m4v", "missing.m4v", "new-clip.m4v"})
            intro = rows["week/intro.m4v"]
            self.assertTrue(intro.in_manifest)
            self.assertTrue(intro.video_exists)
            self.assertEqual(intro.logical_key, "week_intro")
            self.assertEqual(intro.caption_status, "present")
            self.assertEqual(rows["missing.m4v"].video_status, "missing")
            self.assertTrue(rows["missing.m4v"].problem)
            self.assertFalse(rows["new-clip.m4v"].in_manifest)
            self.assertEqual(discovered_files(collection), ["new-clip.m4v"])
            self.assertEqual(missing_files(collection), ["missing.m4v"])

    def test_inventory_without_probe_keeps_media_findings(self) -> None:
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _write_sample(folder)
            collection = open_collection(folder)
            rows = inventory(collection)
            intro = next(row for row in rows if row.rel == "week/intro.m4v")
            media = [text for text in intro.findings if text.startswith("media:")]
            self.assertTrue(media)
            set_entry_field(collection, "week/intro.m4v", "title", "Renamed")
            with patch("tvutil.catalog.video_problem") as probe:
                refreshed = {
                    row.rel: row for row in inventory(collection, probe=False, previous=rows)
                }
                probe.assert_not_called()
            self.assertEqual(refreshed["week/intro.m4v"].title, "Renamed")
            self.assertEqual(
                [text for text in refreshed["week/intro.m4v"].findings if text.startswith("media:")],
                media,
            )

    def test_check_messages_include_new_and_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _write_sample(folder)
            messages = check_messages(open_collection(folder))
            joined = "\n".join(messages)
            self.assertIn("new: new-clip.m4v", joined)
            self.assertIn("missing: missing.m4v", joined)


class EditTests(unittest.TestCase):
    def test_read_drops_ai_title_without_marking_dirty(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _write_sample(folder)
            path = folder / "media.yaml"
            text = path.read_text(encoding="utf-8").replace(
                "    title: Intro\n",
                "    title: Intro\n    title_ai: New draft\n    ai_title: Old draft\n",
            )
            path.write_text(text, encoding="utf-8")
            collection = open_collection(folder)
            entry = collection.folder.entries["week/intro.m4v"]
            self.assertEqual(entry["title_ai"], "New draft")
            self.assertNotIn("ai_title", entry)
            self.assertFalse(is_dirty(collection))
            self.assertIn("ai_title: Old draft", path.read_text(encoding="utf-8"))
            set_entry_field(collection, "week/intro.m4v", "title", "Intro lecture")
            self.assertTrue(save_collection(collection))
            saved = path.read_text(encoding="utf-8")
            self.assertNotIn("ai_title:", saved)
            self.assertIn("title_ai: New draft", saved)

    def test_edit_keeps_unknown_fields_and_marks_dirty(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _write_sample(folder)
            collection = open_collection(folder)
            self.assertFalse(is_dirty(collection))
            set_entry_field(collection, "week/intro.m4v", "title", "Why Program")
            set_entry_field(collection, "week/intro.m4v", "logical_key", "INTRO")
            set_collection_field(collection, "course_hint", "Updated hint")
            self.assertTrue(is_dirty(collection))
            self.assertTrue(save_collection(collection))
            loaded = open_collection(folder)
            entry = loaded.folder.entries["week/intro.m4v"]
            self.assertEqual(entry["title"], "Why Program")
            self.assertEqual(entry["logical_key"], "INTRO")
            self.assertEqual(entry["youtube_id"], "keep-me")
            extras = extra_entry_fields(loaded, "week/intro.m4v")
            self.assertNotIn("youtube_id", extras)
            self.assertNotIn("md5", extras)
            self.assertNotIn("kaltura_id", extras)
            self.assertIn("Kept description.", entry["description"])
            self.assertEqual(loaded.folder.doc["course_hint"], "Updated hint")
            self.assertEqual(loaded.folder.preamble[0], "# Drop this folder on Upload. Tsugi Video reads media.yaml.")

    def test_collection_edit_keeps_null_and_integer_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "media.yaml").write_text(
                "course_hint: Sample\n"
                "title_ordinal_start: 0\n"
                "kaltura_partner_id: null\n"
                "entries:\n",
                encoding="utf-8",
            )
            collection = open_collection(folder)
            self.assertEqual(collection_keys(collection)[:2], ["course_hint", "extra_tags"])
            self.assertIn("title_ordinal_start", collection_keys(collection))
            set_collection_field(collection, "course_hint", "Updated")
            set_collection_field(collection, "title_ordinal_start", "0")
            set_collection_field(collection, "kaltura_partner_id", "")
            self.assertEqual(collection.folder.doc["title_ordinal_start"], 0)
            self.assertIsNone(collection.folder.doc["kaltura_partner_id"])
            self.assertTrue(save_collection(collection))
            loaded = open_collection(folder)
            self.assertEqual(loaded.folder.doc["course_hint"], "Updated")
            self.assertEqual(loaded.folder.doc["title_ordinal_start"], 0)
            self.assertIsNone(loaded.folder.doc["kaltura_partner_id"])
            self.assertNotIn("kaltura_partner_id", visible_collection_keys(loaded))

    def test_kaltura_fields_show_together_when_one_is_set(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "media.yaml").write_text(
                "kaltura_partner_id: 12345\n"
                "kaltura_service_url: null\n"
                "entries:\n"
                "  clip.m4v:\n"
                "    title: Clip\n"
                "    kaltura_id: null\n",
                encoding="utf-8",
            )
            collection = open_collection(folder)
            shown = visible_collection_keys(collection)
            self.assertIn("kaltura_partner_id", shown)
            self.assertIn("kaltura_service_url", shown)
            self.assertIn("kaltura_category_id", shown)
            self.assertIn("kaltura_playlist_id", shown)
            self.assertIn("kaltura_id", extra_entry_fields(collection, "clip.m4v"))

    def test_add_discovered_does_not_rewrite_existing_titles(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _write_sample(folder)
            collection = open_collection(folder)
            notes = add_discovered(collection, ["new-clip.m4v"])
            self.assertTrue(any(line.startswith("add ") for line in notes))
            self.assertEqual(collection.folder.entries["week/intro.m4v"]["title"], "Intro")
            self.assertEqual(collection.folder.entries["new-clip.m4v"]["logical_key"], "new_clip")
            self.assertEqual(collection.folder.entries["new-clip.m4v"]["added_at"], date.today().isoformat())
            self.assertNotIn("added_at", collection.folder.entries["week/intro.m4v"])
            self.assertEqual(discovered_files(collection), [])
            self.assertTrue(is_dirty(collection))


class SaveTests(unittest.TestCase):
    def test_unmodified_save_does_not_rewrite_the_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _write_sample(folder)
            path = folder / "media.yaml"
            before = path.read_bytes()
            mtime = path.stat().st_mtime_ns
            collection = open_collection(folder)
            self.assertFalse(save_collection(collection))
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(path.stat().st_mtime_ns, mtime)

    def test_save_writes_entries_in_folder_file_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _write_sample(folder)
            path = folder / "media.yaml"
            path.write_text(
                "course_hint: Sample course\n"
                "entries:\n"
                "  week/intro.m4v:\n"
                "    logical_key: week_intro\n"
                "    title: Intro\n"
                "  missing.m4v:\n"
                "    logical_key: missing\n"
                "    title: Gone\n",
                encoding="utf-8",
            )
            collection = open_collection(folder)
            self.assertEqual(list(collection.folder.entries), ["week/intro.m4v", "missing.m4v"])
            self.assertTrue(is_dirty(collection))
            self.assertTrue(save_collection(collection))
            _preamble, doc = loads(path.read_text(encoding="utf-8"))
            self.assertEqual(list(doc["entries"]), ["missing.m4v", "week/intro.m4v"])

    def test_save_is_atomic_and_round_trips(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _write_sample(folder)
            collection = open_collection(folder)
            set_entry_field(collection, "week/intro.m4v", "tags", "sample, intro")
            self.assertTrue(save_collection(collection))
            self.assertFalse((folder / "media.yaml.tmp").exists())
            preamble, doc = loads((folder / "media.yaml").read_text(encoding="utf-8"))
            self.assertEqual(preamble[0], "# Drop this folder on Upload. Tsugi Video reads media.yaml.")
            self.assertEqual(doc["entries"]["week/intro.m4v"]["tags"], "sample, intro")
            self.assertEqual(doc["entries"]["week/intro.m4v"]["youtube_id"], "keep-me")

    def test_detects_an_external_edit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _write_sample(folder)
            collection = open_collection(folder)
            set_entry_field(collection, "week/intro.m4v", "title", "Changed here")
            path = folder / "media.yaml"
            path.write_text(path.read_text(encoding="utf-8") + "\n# external\n", encoding="utf-8")
            with self.assertRaises(ManifestConflict):
                save_collection(collection)
            self.assertIn("Changed here", collection.folder.entries["week/intro.m4v"]["title"])
            self.assertTrue(save_collection(collection, overwrite=True))
            self.assertIn("Changed here", path.read_text(encoding="utf-8"))

    def test_duplicate_logical_key_blocks_save(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _write_sample(folder)
            collection = open_collection(folder)
            set_entry_field(collection, "missing.m4v", "logical_key", "week_intro")
            errors = validate_save(collection)
            self.assertTrue(any("also used by" in line for line in errors))
            with self.assertRaises(ManifestInvalid):
                save_collection(collection)
            self.assertIn("title: Intro", (folder / "media.yaml").read_text(encoding="utf-8"))

    def test_invalid_logical_key_blocks_save(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _write_sample(folder)
            collection = open_collection(folder)
            set_entry_field(collection, "week/intro.m4v", "logical_key", "bad key")
            with self.assertRaises(ManifestInvalid):
                save_collection(collection)


class ArchiveTests(unittest.TestCase):
    def test_media_env_keeps_other_lines_when_archive_is_set(self) -> None:
        original = "export MEDIA_ROOT=/tmp/course\nexport PATH=\"$HOME/bin:$PATH\"\n"
        updated = write_media_env_var(original, "MEDIA_ARCHIVE", "/tmp/course-archive")
        self.assertIn("export MEDIA_ROOT=/tmp/course\n", updated)
        self.assertIn("export MEDIA_ARCHIVE=/tmp/course-archive\n", updated)
        self.assertIn('export PATH="$HOME/bin:$PATH"\n', updated)
        again = write_media_env_var(updated, "MEDIA_ARCHIVE", "../course-archive")
        self.assertEqual(again.count("MEDIA_ARCHIVE"), 1)
        self.assertIn("export MEDIA_ARCHIVE=../course-archive\n", again)

    def test_save_writes_media_archive_without_rewriting_yaml(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _write_sample(folder)
            (folder / "media.env").write_text("export MEDIA_ROOT=/tmp/course\n", encoding="utf-8")
            yaml_before = (folder / "media.yaml").read_bytes()
            collection = open_collection(folder)
            set_media_archive(collection, str(folder.parent / "course-archive"))
            self.assertTrue(is_dirty(collection))
            self.assertTrue(save_collection(collection))
            self.assertEqual((folder / "media.yaml").read_bytes(), yaml_before)
            self.assertIn("MEDIA_ARCHIVE=", (folder / "media.env").read_text(encoding="utf-8"))
            loaded = open_collection(folder)
            self.assertEqual(loaded.archive_value, str(folder.parent / "course-archive"))

    def test_archive_moves_video_and_captions_and_keeps_the_slot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "course"
            archive = Path(tmp) / "course-archive"
            folder.mkdir()
            _write_sample(folder)
            (folder / "captions" / "week" / "intro.srt").write_text("1\n", encoding="utf-8")
            (folder / "captions" / "week" / "intro.txt").write_text("hello\n", encoding="utf-8")
            collection = open_collection(folder)
            set_media_archive(collection, str(archive))
            archive.mkdir()
            moved = archive_item(collection, "week/intro.m4v", when=date(2026, 12, 19))
            self.assertFalse((folder / "week" / "intro.m4v").exists())
            self.assertFalse((folder / "captions" / "week" / "intro.vtt").exists())
            self.assertTrue(moved.video.is_file())
            self.assertEqual(moved.video, (archive / "week" / "intro-2026-12-19.m4v").resolve())
            self.assertTrue((archive / "captions" / "week" / "intro-2026-12-19.vtt").is_file())
            self.assertTrue((archive / "captions" / "week" / "intro-2026-12-19.srt").is_file())
            self.assertTrue((archive / "captions" / "week" / "intro-2026-12-19.txt").is_file())
            loaded = open_collection(folder)
            entry = loaded.folder.entries["week/intro.m4v"]
            self.assertEqual(entry["logical_key"], "week_intro")
            self.assertEqual(entry["title"], "Intro")
            self.assertTrue(entry["archived"])
            self.assertEqual(entry["archived_at"], "2026-12-19")
            self.assertEqual(entry["archived_file"], "week/intro-2026-12-19.m4v")
            rows = {row.rel: row for row in inventory(loaded)}
            self.assertEqual(rows["week/intro.m4v"].status, "archived")
            self.assertFalse(rows["week/intro.m4v"].problem)
            self.assertEqual(missing_files(loaded), ["missing.m4v"])
            self.assertEqual(archived_files(loaded), ["week/intro.m4v"])
            self.assertNotIn("missing: week/intro.m4v", "\n".join(check_messages(loaded)))

    def test_archive_refuses_to_overwrite_and_needs_a_folder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "course"
            archive = Path(tmp) / "course-archive"
            folder.mkdir()
            _write_sample(folder)
            collection = open_collection(folder)
            with self.assertRaises(ArchiveError):
                archive_item(collection, "week/intro.m4v", when=date(2026, 12, 19))
            set_media_archive(collection, str(archive))
            with self.assertRaises(ArchiveError):
                archive_item(collection, "week/intro.m4v", when=date(2026, 12, 19))
            dest = archive / "week"
            dest.mkdir(parents=True)
            (dest / "intro-2026-12-19.m4v").write_bytes(b"already here")
            with self.assertRaises(ArchiveError):
                archive_item(collection, "week/intro.m4v", when=date(2026, 12, 19))
            self.assertTrue((folder / "week" / "intro.m4v").is_file())
            self.assertEqual((dest / "intro-2026-12-19.m4v").read_bytes(), b"already here")

    def test_unarchive_restores_video_captions_and_clears_the_mark(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "course"
            archive = Path(tmp) / "course-archive"
            folder.mkdir()
            _write_sample(folder)
            (folder / "captions" / "week" / "intro.srt").write_text("1\n", encoding="utf-8")
            (folder / "captions" / "week" / "intro.txt").write_text("hello\n", encoding="utf-8")
            collection = open_collection(folder)
            set_media_archive(collection, str(archive))
            archive.mkdir()
            archive_item(collection, "week/intro.m4v", when=date(2026, 12, 19))
            loaded = open_collection(folder)
            restored = unarchive_item(loaded, "week/intro.m4v")
            self.assertTrue((folder / "week" / "intro.m4v").is_file())
            self.assertTrue((folder / "captions" / "week" / "intro.vtt").is_file())
            self.assertTrue((folder / "captions" / "week" / "intro.srt").is_file())
            self.assertTrue((folder / "captions" / "week" / "intro.txt").is_file())
            self.assertFalse((archive / "week" / "intro-2026-12-19.m4v").exists())
            self.assertEqual(restored.video, (folder / "week" / "intro.m4v").resolve())
            entry = open_collection(folder).folder.entries["week/intro.m4v"]
            self.assertNotIn("archived", entry)
            self.assertNotIn("archived_at", entry)
            self.assertNotIn("archived_file", entry)
            self.assertEqual(entry["title"], "Intro")
            rows = {row.rel: row for row in inventory(open_collection(folder))}
            self.assertEqual(rows["week/intro.m4v"].video_status, "present")
            self.assertEqual(rows["week/intro.m4v"].caption_status, "present")

    def test_refresh_accepts_a_video_dropped_into_an_archived_slot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "course"
            archive = Path(tmp) / "course-archive"
            folder.mkdir()
            _write_sample(folder)
            collection = open_collection(folder)
            set_media_archive(collection, str(archive))
            archive.mkdir()
            archive_item(collection, "week/intro.m4v", when=date(2026, 12, 19))
            loaded = open_collection(folder)
            (folder / "week" / "intro.m4v").write_bytes(b"new recording")
            found = accept_replacements(loaded)
            self.assertEqual(found, ["week/intro.m4v"])
            self.assertTrue(is_dirty(loaded))
            self.assertNotIn("archived", loaded.folder.entries["week/intro.m4v"])
            self.assertTrue(save_collection(loaded))
            entry = open_collection(folder).folder.entries["week/intro.m4v"]
            self.assertNotIn("archived", entry)
            self.assertEqual(entry["logical_key"], "week_intro")
            self.assertEqual(entry["size"], len(b"new recording"))
            self.assertEqual(entry["added_at"], date.today().isoformat())
            self.assertNotEqual(entry["sha256"], "abc")
            self.assertTrue((archive / "week" / "intro-2026-12-19.m4v").is_file())

    def test_refresh_keeps_the_entry_when_the_replacement_extension_changes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "course"
            archive = Path(tmp) / "course-archive"
            folder.mkdir()
            _write_sample(folder)
            collection = open_collection(folder)
            set_media_archive(collection, str(archive))
            archive.mkdir()
            archive_item(collection, "week/intro.m4v", when=date(2026, 12, 19))
            loaded = open_collection(folder)
            (folder / "week" / "intro.mov").write_bytes(b"new mov recording")
            found = accept_replacements(loaded)
            self.assertEqual(found, ["week/intro.mov"])
            self.assertNotIn("week/intro.m4v", loaded.folder.entries)
            entry = loaded.folder.entries["week/intro.mov"]
            self.assertEqual(entry["logical_key"], "week_intro")
            self.assertEqual(entry["title"], "Intro")
            self.assertEqual(entry["youtube_id"], "keep-me")
            self.assertEqual(entry["size"], len(b"new mov recording"))
            self.assertEqual(entry["added_at"], date.today().isoformat())
            self.assertNotIn("archived", entry)
            self.assertTrue(save_collection(loaded))
            saved = open_collection(folder)
            self.assertIn("week/intro.mov", saved.folder.entries)
            self.assertNotIn("week/intro.m4v", saved.folder.entries)
            self.assertEqual(saved.folder.entries["week/intro.mov"]["title"], "Intro")
            rows = {row.rel: row for row in inventory(saved)}
            self.assertEqual(set(rows), {"week/intro.mov", "missing.m4v", "new-clip.m4v"})
            self.assertTrue(rows["week/intro.mov"].in_manifest)
            self.assertTrue((archive / "week" / "intro-2026-12-19.m4v").is_file())

    def test_replace_archived_copies_a_new_video_and_keeps_the_entry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "course"
            archive = Path(tmp) / "course-archive"
            incoming = Path(tmp) / "lecture.mov"
            folder.mkdir()
            _write_sample(folder)
            incoming.write_bytes(b"replacement mov")
            collection = open_collection(folder)
            set_media_archive(collection, str(archive))
            archive.mkdir()
            archive_item(collection, "week/intro.m4v", when=date(2026, 12, 19))
            loaded = open_collection(folder)
            dest_rel = replace_archived(loaded, "week/intro.m4v", incoming)
            self.assertEqual(dest_rel, "week/intro.mov")
            self.assertTrue(incoming.is_file())
            self.assertEqual((folder / "week" / "intro.mov").read_bytes(), b"replacement mov")
            self.assertFalse((folder / "week" / "intro.m4v").exists())
            saved = open_collection(folder)
            self.assertNotIn("week/intro.m4v", saved.folder.entries)
            entry = saved.folder.entries["week/intro.mov"]
            self.assertEqual(entry["logical_key"], "week_intro")
            self.assertEqual(entry["title"], "Intro")
            self.assertEqual(entry["youtube_id"], "keep-me")
            self.assertEqual(entry["size"], len(b"replacement mov"))
            self.assertEqual(entry["added_at"], date.today().isoformat())
            self.assertNotEqual(entry["sha256"], "abc")
            self.assertNotIn("archived", entry)
            rows = {row.rel: row for row in inventory(saved)}
            self.assertNotIn("size mismatch", rows["week/intro.mov"].status)
            self.assertTrue((archive / "week" / "intro-2026-12-19.m4v").is_file())

    def test_replace_fills_a_missing_file_and_keeps_the_entry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            incoming = Path(tmp) / "lecture.mov"
            _write_sample(folder)
            incoming.write_bytes(b"found the file")
            collection = open_collection(folder)
            dest_rel = replace_archived(collection, "missing.m4v", incoming, dest_rel="missing.mov")
            self.assertEqual(dest_rel, "missing.mov")
            self.assertEqual((folder / "missing.mov").read_bytes(), b"found the file")
            saved = open_collection(folder)
            self.assertNotIn("missing.m4v", saved.folder.entries)
            entry = saved.folder.entries["missing.mov"]
            self.assertEqual(entry["logical_key"], "missing")
            self.assertEqual(entry["title"], "Gone")
            self.assertEqual(entry["size"], len(b"found the file"))
            self.assertEqual(entry["added_at"], date.today().isoformat())

    def test_replacement_destinations_keep_the_new_suffix(self) -> None:
        former, original = replacement_destinations("week/intro.m4v", Path("/tmp/lecture.mov"))
        self.assertEqual(former, "week/intro.mov")
        self.assertEqual(original, "week/lecture.mov")
        same_former, same_original = replacement_destinations("week/intro.m4v", Path("/tmp/intro.mov"))
        self.assertEqual(same_former, "week/intro.mov")
        self.assertEqual(same_original, "week/intro.mov")

    def test_replace_archived_can_keep_the_incoming_file_name(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "course"
            archive = Path(tmp) / "course-archive"
            incoming = Path(tmp) / "lecture.mov"
            folder.mkdir()
            _write_sample(folder)
            incoming.write_bytes(b"replacement mov")
            collection = open_collection(folder)
            set_media_archive(collection, str(archive))
            archive.mkdir()
            archive_item(collection, "week/intro.m4v", when=date(2026, 12, 19))
            loaded = open_collection(folder)
            dest_rel = replace_archived(loaded, "week/intro.m4v", incoming, dest_rel="week/lecture.mov")
            self.assertEqual(dest_rel, "week/lecture.mov")
            self.assertTrue(incoming.is_file())
            self.assertEqual((folder / "week" / "lecture.mov").read_bytes(), b"replacement mov")
            self.assertFalse((folder / "week" / "intro.mov").exists())
            saved = open_collection(folder)
            self.assertNotIn("week/intro.m4v", saved.folder.entries)
            entry = saved.folder.entries["week/lecture.mov"]
            self.assertEqual(entry["logical_key"], "week_intro")
            self.assertEqual(entry["title"], "Intro")
            self.assertEqual(entry["youtube_id"], "keep-me")
            self.assertEqual(entry["size"], len(b"replacement mov"))
            self.assertEqual(entry["added_at"], date.today().isoformat())
            self.assertNotIn("archived", entry)
            self.assertTrue((archive / "week" / "intro-2026-12-19.m4v").is_file())

    def test_replace_swaps_a_live_video_and_keeps_the_entry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            incoming = Path(tmp) / "lecture.mov"
            _write_sample(folder)
            incoming.write_bytes(b"replacement mov")
            collection = open_collection(folder)
            dest_rel = replace_archived(collection, "week/intro.m4v", incoming)
            self.assertEqual(dest_rel, "week/intro.mov")
            self.assertTrue(incoming.is_file())
            self.assertEqual((folder / "week" / "intro.mov").read_bytes(), b"replacement mov")
            self.assertFalse((folder / "week" / "intro.m4v").exists())
            self.assertTrue((folder / "captions" / "week" / "intro.vtt").is_file())
            saved = open_collection(folder)
            self.assertNotIn("week/intro.m4v", saved.folder.entries)
            entry = saved.folder.entries["week/intro.mov"]
            self.assertEqual(entry["logical_key"], "week_intro")
            self.assertEqual(entry["title"], "Intro")
            self.assertEqual(entry["youtube_id"], "keep-me")
            self.assertEqual(entry["size"], len(b"replacement mov"))
            self.assertEqual(entry["added_at"], date.today().isoformat())

    def test_replace_live_video_can_keep_the_incoming_file_name(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            incoming = Path(tmp) / "lecture.mov"
            _write_sample(folder)
            incoming.write_bytes(b"replacement mov")
            collection = open_collection(folder)
            dest_rel = replace_archived(collection, "week/intro.m4v", incoming, dest_rel="week/lecture.mov")
            self.assertEqual(dest_rel, "week/lecture.mov")
            self.assertEqual((folder / "week" / "lecture.mov").read_bytes(), b"replacement mov")
            self.assertFalse((folder / "week" / "intro.m4v").exists())
            self.assertFalse((folder / "captions" / "week" / "intro.vtt").exists())
            self.assertTrue((folder / "captions" / "week" / "lecture.vtt").is_file())
            saved = open_collection(folder)
            self.assertNotIn("week/intro.m4v", saved.folder.entries)
            entry = saved.folder.entries["week/lecture.mov"]
            self.assertEqual(entry["logical_key"], "week_intro")
            self.assertEqual(entry["title"], "Intro")

    def test_replace_updates_a_title_clock_from_the_new_file(self) -> None:
        ffmpeg = subprocess.run(["ffmpeg", "-version"], capture_output=True)
        if ffmpeg.returncode != 0:
            self.skipTest("ffmpeg is not installed")
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            incoming = Path(tmp) / "lecture.m4v"
            _write_sample(folder)
            for dest, seconds in ((folder / "week" / "intro.m4v", 1), (incoming, 2)):
                made = subprocess.run(
                    [
                        "ffmpeg",
                        "-y",
                        "-v",
                        "error",
                        "-f",
                        "lavfi",
                        "-i",
                        f"color=c=black:s=160x120:d={seconds}",
                        "-f",
                        "lavfi",
                        "-i",
                        "anullsrc=r=16000:cl=mono",
                        "-shortest",
                        "-c:v",
                        "libx264",
                        "-c:a",
                        "aac",
                        str(dest),
                    ],
                    capture_output=True,
                )
                self.assertEqual(made.returncode, 0, made.stderr.decode())
            yaml_path = folder / "media.yaml"
            yaml_path.write_text(
                yaml_path.read_text(encoding="utf-8").replace(
                    "    title: Intro\n",
                    "    title: Intro (0:05)\n    title_ai: Draft (0:05)\n",
                    1,
                ),
                encoding="utf-8",
            )
            collection = open_collection(folder)
            dest_rel = replace_archived(collection, "week/intro.m4v", incoming)
            self.assertEqual(dest_rel, "week/intro.m4v")
            saved = open_collection(folder)
            entry = saved.folder.entries["week/intro.m4v"]
            self.assertEqual(entry["title"], "Intro (0:02)")
            self.assertEqual(entry["title_ai"], "Draft (0:02)")
            self.assertEqual(entry["duration"], 2)
            self.assertEqual(entry["logical_key"], "week_intro")

    def test_refresh_metadata_updates_size_and_hash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _write_sample(folder)
            collection = open_collection(folder)
            notes = refresh_metadata(collection, "week/intro.m4v")
            self.assertTrue(any(line.startswith("meta ") for line in notes))
            self.assertTrue(is_dirty(collection))
            self.assertEqual(open_collection(folder).folder.entries["week/intro.m4v"]["sha256"], "abc")
            entry = collection.folder.entries["week/intro.m4v"]
            self.assertEqual(entry["size"], 11)
            self.assertEqual(entry["title"], "Intro")
            self.assertNotEqual(entry["sha256"], "abc")
            self.assertNotIn("added_at", entry)
            rows = {row.rel: row for row in inventory(collection)}
            self.assertNotIn("size mismatch", rows["week/intro.m4v"].status)
            self.assertTrue(save_collection(collection))
            loaded = open_collection(folder)
            self.assertNotEqual(loaded.folder.entries["week/intro.m4v"]["sha256"], "abc")

    def test_make_captions_needs_a_video_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _write_sample(folder)
            collection = open_collection(folder)
            with self.assertRaises(CaptionError) as raised:
                make_captions(collection, "missing.m4v")
            self.assertIn("missing.m4v", str(raised.exception))
            self.assertEqual(collection.folder.entries["missing.m4v"]["title"], "Gone")

    def test_make_captions_publishes_whisper_replacements_and_skips_ollama(self) -> None:
        whisper_srt = "1\n00:00:00,000 --> 00:00:02,000\nHello from DJ free\n"
        kaltura_srt = "1\n00:00:00,000 --> 00:00:02,000\nHello from Kaltura\n"
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "week").mkdir()
            (folder / "week" / "intro.m4v").write_bytes(b"not a video")
            (folder / "media.yaml").write_text(
                "entries:\n"
                "  week/intro.m4v:\n"
                "    title: Intro\n"
                "    size: 11\n",
                encoding="utf-8",
            )
            whisper = folder / "whisper"
            whisper.mkdir()
            (whisper / "sample-captions-replacements.txt").write_text(
                "DJ free => DJ4E\n",
                encoding="utf-8",
            )
            kaltura = folder / "caption-sources" / "kaltura" / "week"
            kaltura.mkdir(parents=True)
            (kaltura / "intro.srt").write_text(kaltura_srt, encoding="utf-8")
            collection = open_collection(folder)

            def fake_whisper(opened, *, only, force):
                dest = folder / "caption-sources" / "whisper" / "week"
                dest.mkdir(parents=True, exist_ok=True)
                (dest / "intro.srt").write_text(whisper_srt, encoding="utf-8")
                (dest / "intro.vtt").write_text(
                    "WEBVTT\n\n00:00:00.000 --> 00:00:02.000\nHello from DJ free\n",
                    encoding="utf-8",
                )
                (dest / "intro.txt").write_text("Hello from DJ free\n", encoding="utf-8")
                return 0, True

            env = {"OLLAMA_MODEL": "qwen3-coder:30b", "OLLAMA_URL": "http://localhost:11434"}
            with patch.dict("os.environ", env, clear=False):
                with patch("tvutil.collection.generate_whisper", side_effect=fake_whisper):
                    with patch("tvutil.sources.generate_ollama") as ollama:
                        with patch("tvutil.collection.generate_ai_text", return_value="Intro"):
                            caption = make_captions(collection, "week/intro.m4v")
            ollama.assert_not_called()
            published = Path(caption)
            self.assertTrue(published.is_file())
            self.assertIn("Hello from DJ4E", published.read_text(encoding="utf-8"))
            self.assertNotIn("Kaltura", published.read_text(encoding="utf-8"))
            self.assertTrue((folder / "caption-sources" / "whisper" / "week" / "intro.srt").is_file())
            self.assertFalse((folder / "caption-sources" / "ollama").exists())
            saved = open_collection(folder)
            self.assertEqual(saved.folder.entries["week/intro.m4v"]["caption_by"], "whisper")

    def test_human_caption_check_matches_kaltura_duration(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "week").mkdir()
            (folder / "week" / "intro.m4v").write_bytes(b"not a video")
            (folder / "media.yaml").write_text(
                "entries:\n"
                "  week/intro.m4v:\n"
                "    title: Intro\n"
                "    size: 11\n"
                "    duration: 12\n"
                "    caption_by: kaltura\n",
                encoding="utf-8",
            )
            captions = folder / "captions" / "week"
            captions.mkdir(parents=True)
            (captions / "intro.vtt").write_text(
                "WEBVTT\n\n00:00:00.000 --> 00:00:10.000\nHello from Kaltura\n",
                encoding="utf-8",
            )
            collection = open_collection(folder)
            check = human_caption_check(collection, "week/intro.m4v")
            self.assertIsNotNone(check)
            assert check is not None
            self.assertEqual(check.source, "kaltura")
            self.assertTrue(check.matches)
            self.assertTrue(check.published)
            self.assertTrue(caption_duration_matches(12, 10.0))
            self.assertFalse(caption_duration_matches(40, 10.0))

    def test_human_caption_check_ignores_whisper_published_captions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "week").mkdir()
            (folder / "week" / "intro.m4v").write_bytes(b"not a video")
            (folder / "media.yaml").write_text(
                "entries:\n"
                "  week/intro.m4v:\n"
                "    title: Intro\n"
                "    size: 11\n"
                "    duration: 12\n"
                "    caption_by: whisper\n",
                encoding="utf-8",
            )
            captions = folder / "captions" / "week"
            captions.mkdir(parents=True)
            (captions / "intro.vtt").write_text(
                "WEBVTT\n\n00:00:00.000 --> 00:00:10.000\nHello from Whisper\n",
                encoding="utf-8",
            )
            kaltura = folder / "caption-sources" / "kaltura" / "week"
            kaltura.mkdir(parents=True)
            (kaltura / "intro.srt").write_text(
                "1\n00:00:00,000 --> 00:00:10,000\nHello from Kaltura\n",
                encoding="utf-8",
            )
            collection = open_collection(folder)
            self.assertIsNone(human_caption_check(collection, "week/intro.m4v"))

    def test_add_folder_and_file_then_delete_them(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "course"
            incoming = Path(tmp) / "lecture.mov"
            folder.mkdir()
            _write_sample(folder)
            incoming.write_bytes(b"new lecture")
            collection = open_collection(folder)
            self.assertEqual(add_folder(collection, "week2"), "week2")
            self.assertTrue((folder / "week2").is_dir())
            self.assertIn("week2", folders_in(collection))
            rel = add_video_file(collection, incoming, folder="week2")
            self.assertEqual(rel, "week2/lecture.mov")
            self.assertEqual((folder / "week2" / "lecture.mov").read_bytes(), b"new lecture")
            self.assertTrue(incoming.is_file())
            saved = open_collection(folder)
            self.assertIn("week2/lecture.mov", saved.folder.entries)
            self.assertEqual(saved.folder.entries["week2/lecture.mov"]["size"], len(b"new lecture"))
            delete_video(saved, "week2/lecture.mov")
            self.assertFalse((folder / "week2" / "lecture.mov").exists())
            self.assertNotIn("week2/lecture.mov", open_collection(folder).folder.entries)
            loaded = open_collection(folder)
            delete_folder(loaded, "week")
            self.assertFalse((folder / "week").exists())
            self.assertFalse((folder / "captions" / "week" / "intro.vtt").exists())
            self.assertNotIn("week/intro.m4v", open_collection(folder).folder.entries)
            self.assertIn("week2", folders_in(open_collection(folder)))


class BootstrapTests(unittest.TestCase):
    def test_bootstrap_creates_media_env_and_starter_yaml(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "pyfree-media"
            root = bootstrap_collection(folder)
            self.assertEqual(root, folder.resolve())
            env = (root / "media.env").read_text(encoding="utf-8")
            self.assertIn(f"export MEDIA_ROOT={root}", env)
            self.assertIn(f"export TSUGI_MEDIA={tsugi_media_root()}", env)
            self.assertIn('export LLAMA_CPP_MODEL="$HOME/models/Qwen3-4B-Q4_K_M.gguf"', env)
            self.assertIn("# export OLLAMA_URL=http://localhost:11434", env)
            self.assertIn("# export OLLAMA_MODEL=qwen3-coder:30b", env)
            self.assertNotIn("\nexport OLLAMA_MODEL=", env)
            self.assertIn('# export OLLAMA_PROMPT="$MEDIA_ROOT/whisper/caption-cleanup.txt"', env)
            self.assertIn("# export WHISPER_MAX_LEN=72", env)
            self.assertIn("# export WHISPER_SPLIT_ON_WORD=true", env)
            self.assertIn("# export CAPTION_LINE_WIDTH=36", env)
            self.assertNotIn("MEDIA_ARCHIVE", env)
            preamble, doc = loads((root / "media.yaml").read_text(encoding="utf-8"))
            self.assertEqual(preamble[0], "# Drop this folder on Upload. Tsugi Video reads media.yaml.")
            self.assertIn(doc["entries"], ({}, None))
            self.assertEqual(open_collection(root).folder.entries, {})
            self.assertFalse((root / "captions").exists())
            self.assertFalse((root / "whisper").exists())

    def test_bootstrap_adopts_videos_and_keeps_existing_yaml(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "course"
            folder.mkdir()
            (folder / "clip.m4v").write_bytes(b"clip")
            yaml_path = folder / "media.yaml"
            yaml_path.write_text("entries:\n  clip.m4v:\n    title: Clip\n", encoding="utf-8")
            before = yaml_path.read_bytes()
            bootstrap_collection(folder)
            self.assertEqual((folder / "clip.m4v").read_bytes(), b"clip")
            self.assertEqual(yaml_path.read_bytes(), before)
            self.assertTrue((folder / "media.env").is_file())

    def test_bootstrap_refuses_an_existing_media_env(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "course"
            folder.mkdir()
            (folder / "media.env").write_text("export MEDIA_ROOT=/tmp/course\n", encoding="utf-8")
            with self.assertRaises(CollectionError) as raised:
                bootstrap_collection(folder)
            self.assertIn("already has media.env", str(raised.exception))
            self.assertIn("Open that collection instead", str(raised.exception))
            self.assertFalse((folder / "media.yaml").exists())


if __name__ == "__main__":
    unittest.main()
