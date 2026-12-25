"""Staging videos with no kaltura_id into a sibling kaltura-upload folder."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tvutil.catalog import open_folder, videos_in
from tvutil.kaltura_upload import pending_uploads, stage_uploads, upload_dir, upload_name


def write_collection(folder: Path, body: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "media.yaml").write_text(body, encoding="utf-8")


class UploadNameTests(unittest.TestCase):
    def test_nested_path_flattens_like_a_logical_key(self) -> None:
        self.assertEqual(
            upload_name("00-Welcome/00-01-Intro-NoBrand.m4v", "CA4E"),
            "CA4E_00_Welcome_00_01_Intro_NoBrand.m4v",
        )


class StageUploadTests(unittest.TestCase):
    def test_apply_clones_only_videos_without_kaltura_id(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "ca4e-media"
            write_collection(
                folder,
                "collection: CA4E\n"
                "entries:\n"
                "  00-Welcome/00-01-Intro.m4v:\n"
                "    kaltura_id: null\n"
                "  lesson/clip.m4v:\n"
                "    kaltura_id: 1_abc\n",
            )
            intro = folder / "00-Welcome" / "00-01-Intro.m4v"
            intro.parent.mkdir()
            intro.write_bytes(b"intro-bytes")
            clip = folder / "lesson" / "clip.m4v"
            clip.parent.mkdir()
            clip.write_bytes(b"clip-bytes")
            opened = open_folder(folder)
            dest_dir = root / "ca4e-media-kaltura-upload"
            self.assertEqual(upload_dir(opened), dest_dir.resolve())
            self.assertEqual(
                pending_uploads(opened),
                [("00-Welcome/00-01-Intro.m4v", "CA4E_00_Welcome_00_01_Intro.m4v")],
            )
            self.assertEqual(stage_uploads(opened, apply=False), 0)
            self.assertFalse((folder / "kaltura-upload").exists())
            self.assertFalse(dest_dir.exists())
            self.assertEqual(stage_uploads(opened, apply=True), 0)
            dest = dest_dir / "CA4E_00_Welcome_00_01_Intro.m4v"
            self.assertFalse(dest.is_symlink())
            self.assertEqual(dest.read_bytes(), b"intro-bytes")
            self.assertFalse((dest_dir / "CA4E_lesson_clip.m4v").exists())
            self.assertFalse((folder / "kaltura-upload").exists())
            self.assertEqual(
                videos_in(folder),
                ["00-Welcome/00-01-Intro.m4v", "lesson/clip.m4v"],
            )
