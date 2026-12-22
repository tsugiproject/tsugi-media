"""Repository discovery, manifest editing, validation, and safe saving."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from datetime import date

from tvutil.repository import (
    ArchiveError,
    ManifestConflict,
    ManifestInvalid,
    DescribeError,
    RepositoryError,
    accept_replacements,
    add_discovered,
    add_folder,
    add_video_file,
    archive_item,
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
    find_repository,
    inventory,
    is_dirty,
    missing_files,
    open_repository,
    generate_ai_text,
    refresh_metadata,
    save_repository,
    set_collection_field,
    set_entry_field,
    set_media_archive,
    validate_save,
    write_media_env_var,
)
from tvutil.yamlio import loads

SAMPLE = """# Drop this folder on Upload. Tsugi Video reads media.yaml.
# collection is omitted so the selected collection is used.

course_hint: Sample course
extra_tags: sample
entries:
  week/intro.m4v:
    logical_key: week_intro
    title: Intro
    tags: sample
    size: 11
    sha256: abc
    youtube_id: keep-me
    description: |
      Kept description.
  missing.m4v:
    logical_key: missing
    title: Gone
    size: 4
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
            self.assertEqual(find_repository(folder), folder.resolve())

    def test_walks_up_from_a_subfolder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _write_sample(folder)
            self.assertEqual(find_repository(folder / "week"), folder.resolve())

    def test_opens_a_folder_that_has_no_manifest_yet(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "clip.m4v").write_bytes(b"clip")
            repo = open_repository(folder)
            self.assertFalse(repo.folder.exists)
            self.assertEqual(discovered_files(repo), ["clip.m4v"])
            self.assertFalse(repo.yaml_path.exists())

    def test_rejects_a_missing_path(self) -> None:
        with self.assertRaises(RepositoryError):
            find_repository(Path("/no/such/tsugi-media-folder"))


class InventoryTests(unittest.TestCase):
    def test_inventory_shows_manifest_rows_and_discovered_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _write_sample(folder)
            repo = open_repository(folder)
            rows = {row.rel: row for row in inventory(repo)}
            self.assertEqual(set(rows), {"week/intro.m4v", "missing.m4v", "new-clip.m4v"})
            intro = rows["week/intro.m4v"]
            self.assertTrue(intro.in_manifest)
            self.assertTrue(intro.video_exists)
            self.assertEqual(intro.logical_key, "week_intro")
            self.assertEqual(intro.caption_status, "present")
            self.assertEqual(rows["missing.m4v"].video_status, "missing")
            self.assertTrue(rows["missing.m4v"].problem)
            self.assertFalse(rows["new-clip.m4v"].in_manifest)
            self.assertEqual(discovered_files(repo), ["new-clip.m4v"])
            self.assertEqual(missing_files(repo), ["missing.m4v"])

    def test_inventory_without_probe_keeps_media_findings(self) -> None:
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _write_sample(folder)
            repo = open_repository(folder)
            rows = inventory(repo)
            intro = next(row for row in rows if row.rel == "week/intro.m4v")
            media = [text for text in intro.findings if text.startswith("media:")]
            self.assertTrue(media)
            set_entry_field(repo, "week/intro.m4v", "title", "Renamed")
            with patch("tvutil.catalog.video_problem") as probe:
                refreshed = {
                    row.rel: row for row in inventory(repo, probe=False, previous=rows)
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
            messages = check_messages(open_repository(folder))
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
            repo = open_repository(folder)
            entry = repo.folder.entries["week/intro.m4v"]
            self.assertEqual(entry["title_ai"], "New draft")
            self.assertNotIn("ai_title", entry)
            self.assertFalse(is_dirty(repo))
            self.assertIn("ai_title: Old draft", path.read_text(encoding="utf-8"))
            set_entry_field(repo, "week/intro.m4v", "title", "Intro lecture")
            self.assertTrue(save_repository(repo))
            saved = path.read_text(encoding="utf-8")
            self.assertNotIn("ai_title:", saved)
            self.assertIn("title_ai: New draft", saved)

    def test_edit_keeps_unknown_fields_and_marks_dirty(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _write_sample(folder)
            repo = open_repository(folder)
            self.assertFalse(is_dirty(repo))
            set_entry_field(repo, "week/intro.m4v", "title", "Why Program")
            set_entry_field(repo, "week/intro.m4v", "logical_key", "INTRO")
            set_collection_field(repo, "course_hint", "Updated hint")
            self.assertTrue(is_dirty(repo))
            self.assertTrue(save_repository(repo))
            loaded = open_repository(folder)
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
            repo = open_repository(folder)
            self.assertEqual(collection_keys(repo)[:2], ["course_hint", "extra_tags"])
            self.assertIn("title_ordinal_start", collection_keys(repo))
            set_collection_field(repo, "course_hint", "Updated")
            set_collection_field(repo, "title_ordinal_start", "0")
            set_collection_field(repo, "kaltura_partner_id", "")
            self.assertEqual(repo.folder.doc["title_ordinal_start"], 0)
            self.assertIsNone(repo.folder.doc["kaltura_partner_id"])
            self.assertTrue(save_repository(repo))
            loaded = open_repository(folder)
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
            repo = open_repository(folder)
            shown = visible_collection_keys(repo)
            self.assertIn("kaltura_partner_id", shown)
            self.assertIn("kaltura_service_url", shown)
            self.assertIn("kaltura_category_id", shown)
            self.assertIn("kaltura_playlist_id", shown)
            self.assertIn("kaltura_id", extra_entry_fields(repo, "clip.m4v"))

    def test_add_discovered_does_not_rewrite_existing_titles(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _write_sample(folder)
            repo = open_repository(folder)
            notes = add_discovered(repo, ["new-clip.m4v"])
            self.assertTrue(any(line.startswith("add ") for line in notes))
            self.assertEqual(repo.folder.entries["week/intro.m4v"]["title"], "Intro")
            self.assertEqual(repo.folder.entries["new-clip.m4v"]["logical_key"], "new_clip")
            self.assertEqual(repo.folder.entries["new-clip.m4v"]["added_at"], date.today().isoformat())
            self.assertNotIn("added_at", repo.folder.entries["week/intro.m4v"])
            self.assertEqual(discovered_files(repo), [])
            self.assertTrue(is_dirty(repo))


class SaveTests(unittest.TestCase):
    def test_unmodified_save_does_not_rewrite_the_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _write_sample(folder)
            path = folder / "media.yaml"
            before = path.read_bytes()
            mtime = path.stat().st_mtime_ns
            repo = open_repository(folder)
            self.assertFalse(save_repository(repo))
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(path.stat().st_mtime_ns, mtime)

    def test_save_is_atomic_and_round_trips(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _write_sample(folder)
            repo = open_repository(folder)
            set_entry_field(repo, "week/intro.m4v", "tags", "sample, intro")
            self.assertTrue(save_repository(repo))
            self.assertFalse((folder / "media.yaml.tmp").exists())
            preamble, doc = loads((folder / "media.yaml").read_text(encoding="utf-8"))
            self.assertEqual(preamble[0], "# Drop this folder on Upload. Tsugi Video reads media.yaml.")
            self.assertEqual(doc["entries"]["week/intro.m4v"]["tags"], "sample, intro")
            self.assertEqual(doc["entries"]["week/intro.m4v"]["youtube_id"], "keep-me")

    def test_detects_an_external_edit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _write_sample(folder)
            repo = open_repository(folder)
            set_entry_field(repo, "week/intro.m4v", "title", "Changed here")
            path = folder / "media.yaml"
            path.write_text(path.read_text(encoding="utf-8") + "\n# external\n", encoding="utf-8")
            with self.assertRaises(ManifestConflict):
                save_repository(repo)
            self.assertIn("Changed here", repo.folder.entries["week/intro.m4v"]["title"])
            self.assertTrue(save_repository(repo, overwrite=True))
            self.assertIn("Changed here", path.read_text(encoding="utf-8"))

    def test_duplicate_logical_key_blocks_save(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _write_sample(folder)
            repo = open_repository(folder)
            set_entry_field(repo, "missing.m4v", "logical_key", "week_intro")
            errors = validate_save(repo)
            self.assertTrue(any("also used by" in line for line in errors))
            with self.assertRaises(ManifestInvalid):
                save_repository(repo)
            self.assertIn("title: Intro", (folder / "media.yaml").read_text(encoding="utf-8"))

    def test_invalid_logical_key_blocks_save(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _write_sample(folder)
            repo = open_repository(folder)
            set_entry_field(repo, "week/intro.m4v", "logical_key", "bad key")
            with self.assertRaises(ManifestInvalid):
                save_repository(repo)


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
            repo = open_repository(folder)
            set_media_archive(repo, str(folder.parent / "course-archive"))
            self.assertTrue(is_dirty(repo))
            self.assertTrue(save_repository(repo))
            self.assertEqual((folder / "media.yaml").read_bytes(), yaml_before)
            self.assertIn("MEDIA_ARCHIVE=", (folder / "media.env").read_text(encoding="utf-8"))
            loaded = open_repository(folder)
            self.assertEqual(loaded.archive_value, str(folder.parent / "course-archive"))

    def test_archive_moves_video_and_captions_and_keeps_the_slot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "course"
            archive = Path(tmp) / "course-archive"
            folder.mkdir()
            _write_sample(folder)
            (folder / "captions" / "week" / "intro.srt").write_text("1\n", encoding="utf-8")
            (folder / "captions" / "week" / "intro.txt").write_text("hello\n", encoding="utf-8")
            repo = open_repository(folder)
            set_media_archive(repo, str(archive))
            archive.mkdir()
            moved = archive_item(repo, "week/intro.m4v", when=date(2026, 12, 19))
            self.assertFalse((folder / "week" / "intro.m4v").exists())
            self.assertFalse((folder / "captions" / "week" / "intro.vtt").exists())
            self.assertTrue(moved.video.is_file())
            self.assertEqual(moved.video, (archive / "week" / "intro-2026-12-19.m4v").resolve())
            self.assertTrue((archive / "captions" / "week" / "intro-2026-12-19.vtt").is_file())
            self.assertTrue((archive / "captions" / "week" / "intro-2026-12-19.srt").is_file())
            self.assertTrue((archive / "captions" / "week" / "intro-2026-12-19.txt").is_file())
            loaded = open_repository(folder)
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
            repo = open_repository(folder)
            with self.assertRaises(ArchiveError):
                archive_item(repo, "week/intro.m4v", when=date(2026, 12, 19))
            set_media_archive(repo, str(archive))
            with self.assertRaises(ArchiveError):
                archive_item(repo, "week/intro.m4v", when=date(2026, 12, 19))
            dest = archive / "week"
            dest.mkdir(parents=True)
            (dest / "intro-2026-12-19.m4v").write_bytes(b"already here")
            with self.assertRaises(ArchiveError):
                archive_item(repo, "week/intro.m4v", when=date(2026, 12, 19))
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
            repo = open_repository(folder)
            set_media_archive(repo, str(archive))
            archive.mkdir()
            archive_item(repo, "week/intro.m4v", when=date(2026, 12, 19))
            loaded = open_repository(folder)
            restored = unarchive_item(loaded, "week/intro.m4v")
            self.assertTrue((folder / "week" / "intro.m4v").is_file())
            self.assertTrue((folder / "captions" / "week" / "intro.vtt").is_file())
            self.assertTrue((folder / "captions" / "week" / "intro.srt").is_file())
            self.assertTrue((folder / "captions" / "week" / "intro.txt").is_file())
            self.assertFalse((archive / "week" / "intro-2026-12-19.m4v").exists())
            self.assertEqual(restored.video, (folder / "week" / "intro.m4v").resolve())
            entry = open_repository(folder).folder.entries["week/intro.m4v"]
            self.assertNotIn("archived", entry)
            self.assertNotIn("archived_at", entry)
            self.assertNotIn("archived_file", entry)
            self.assertEqual(entry["title"], "Intro")
            rows = {row.rel: row for row in inventory(open_repository(folder))}
            self.assertEqual(rows["week/intro.m4v"].video_status, "present")
            self.assertEqual(rows["week/intro.m4v"].caption_status, "present")

    def test_refresh_accepts_a_video_dropped_into_an_archived_slot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "course"
            archive = Path(tmp) / "course-archive"
            folder.mkdir()
            _write_sample(folder)
            repo = open_repository(folder)
            set_media_archive(repo, str(archive))
            archive.mkdir()
            archive_item(repo, "week/intro.m4v", when=date(2026, 12, 19))
            loaded = open_repository(folder)
            (folder / "week" / "intro.m4v").write_bytes(b"new recording")
            found = accept_replacements(loaded)
            self.assertEqual(found, ["week/intro.m4v"])
            self.assertTrue(is_dirty(loaded))
            self.assertNotIn("archived", loaded.folder.entries["week/intro.m4v"])
            self.assertTrue(save_repository(loaded))
            entry = open_repository(folder).folder.entries["week/intro.m4v"]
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
            repo = open_repository(folder)
            set_media_archive(repo, str(archive))
            archive.mkdir()
            archive_item(repo, "week/intro.m4v", when=date(2026, 12, 19))
            loaded = open_repository(folder)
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
            self.assertTrue(save_repository(loaded))
            saved = open_repository(folder)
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
            repo = open_repository(folder)
            set_media_archive(repo, str(archive))
            archive.mkdir()
            archive_item(repo, "week/intro.m4v", when=date(2026, 12, 19))
            loaded = open_repository(folder)
            dest_rel = replace_archived(loaded, "week/intro.m4v", incoming)
            self.assertEqual(dest_rel, "week/intro.mov")
            self.assertTrue(incoming.is_file())
            self.assertEqual((folder / "week" / "intro.mov").read_bytes(), b"replacement mov")
            self.assertFalse((folder / "week" / "intro.m4v").exists())
            saved = open_repository(folder)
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
            repo = open_repository(folder)
            dest_rel = replace_archived(repo, "missing.m4v", incoming, dest_rel="missing.mov")
            self.assertEqual(dest_rel, "missing.mov")
            self.assertEqual((folder / "missing.mov").read_bytes(), b"found the file")
            saved = open_repository(folder)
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
            repo = open_repository(folder)
            set_media_archive(repo, str(archive))
            archive.mkdir()
            archive_item(repo, "week/intro.m4v", when=date(2026, 12, 19))
            loaded = open_repository(folder)
            dest_rel = replace_archived(loaded, "week/intro.m4v", incoming, dest_rel="week/lecture.mov")
            self.assertEqual(dest_rel, "week/lecture.mov")
            self.assertTrue(incoming.is_file())
            self.assertEqual((folder / "week" / "lecture.mov").read_bytes(), b"replacement mov")
            self.assertFalse((folder / "week" / "intro.mov").exists())
            saved = open_repository(folder)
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
            repo = open_repository(folder)
            dest_rel = replace_archived(repo, "week/intro.m4v", incoming)
            self.assertEqual(dest_rel, "week/intro.mov")
            self.assertTrue(incoming.is_file())
            self.assertEqual((folder / "week" / "intro.mov").read_bytes(), b"replacement mov")
            self.assertFalse((folder / "week" / "intro.m4v").exists())
            self.assertTrue((folder / "captions" / "week" / "intro.vtt").is_file())
            saved = open_repository(folder)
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
            repo = open_repository(folder)
            dest_rel = replace_archived(repo, "week/intro.m4v", incoming, dest_rel="week/lecture.mov")
            self.assertEqual(dest_rel, "week/lecture.mov")
            self.assertEqual((folder / "week" / "lecture.mov").read_bytes(), b"replacement mov")
            self.assertFalse((folder / "week" / "intro.m4v").exists())
            self.assertFalse((folder / "captions" / "week" / "intro.vtt").exists())
            self.assertTrue((folder / "captions" / "week" / "lecture.vtt").is_file())
            saved = open_repository(folder)
            self.assertNotIn("week/intro.m4v", saved.folder.entries)
            entry = saved.folder.entries["week/lecture.mov"]
            self.assertEqual(entry["logical_key"], "week_intro")
            self.assertEqual(entry["title"], "Intro")

    def test_refresh_metadata_updates_size_and_hash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _write_sample(folder)
            repo = open_repository(folder)
            notes = refresh_metadata(repo, "week/intro.m4v")
            self.assertTrue(any(line.startswith("meta ") for line in notes))
            self.assertTrue(is_dirty(repo))
            self.assertEqual(open_repository(folder).folder.entries["week/intro.m4v"]["sha256"], "abc")
            entry = repo.folder.entries["week/intro.m4v"]
            self.assertEqual(entry["size"], 11)
            self.assertEqual(entry["title"], "Intro")
            self.assertNotEqual(entry["sha256"], "abc")
            self.assertNotIn("added_at", entry)
            rows = {row.rel: row for row in inventory(repo)}
            self.assertNotIn("size mismatch", rows["week/intro.m4v"].status)
            self.assertTrue(save_repository(repo))
            loaded = open_repository(folder)
            self.assertNotEqual(loaded.folder.entries["week/intro.m4v"]["sha256"], "abc")

    def test_generate_ai_text_needs_caption_txt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            _write_sample(folder)
            repo = open_repository(folder)
            with self.assertRaises(DescribeError) as raised:
                generate_ai_text(repo, "week/intro.m4v")
            self.assertIn("captions/week/intro.txt", str(raised.exception))
            self.assertEqual(repo.folder.entries["week/intro.m4v"]["title"], "Intro")

    def test_add_folder_and_file_then_delete_them(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "course"
            incoming = Path(tmp) / "lecture.mov"
            folder.mkdir()
            _write_sample(folder)
            incoming.write_bytes(b"new lecture")
            repo = open_repository(folder)
            self.assertEqual(add_folder(repo, "week2"), "week2")
            self.assertTrue((folder / "week2").is_dir())
            self.assertIn("week2", folders_in(repo))
            rel = add_video_file(repo, incoming, folder="week2")
            self.assertEqual(rel, "week2/lecture.mov")
            self.assertEqual((folder / "week2" / "lecture.mov").read_bytes(), b"new lecture")
            self.assertTrue(incoming.is_file())
            saved = open_repository(folder)
            self.assertIn("week2/lecture.mov", saved.folder.entries)
            self.assertEqual(saved.folder.entries["week2/lecture.mov"]["size"], len(b"new lecture"))
            delete_video(saved, "week2/lecture.mov")
            self.assertFalse((folder / "week2" / "lecture.mov").exists())
            self.assertNotIn("week2/lecture.mov", open_repository(folder).folder.entries)
            loaded = open_repository(folder)
            delete_folder(loaded, "week")
            self.assertFalse((folder / "week").exists())
            self.assertFalse((folder / "captions" / "week" / "intro.vtt").exists())
            self.assertNotIn("week/intro.m4v", open_repository(folder).folder.entries)
            self.assertIn("week2", folders_in(open_repository(folder)))


if __name__ == "__main__":
    unittest.main()
