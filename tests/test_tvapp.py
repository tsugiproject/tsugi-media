"""Desktop app startup folder selection."""

from __future__ import annotations

import os
import unittest
from pathlib import Path
from unittest.mock import patch

from tvapp.app import start_folder


class StartFolderTests(unittest.TestCase):
    def test_command_line_wins_over_media_root(self) -> None:
        with patch.dict(os.environ, {"MEDIA_ROOT": "/tmp/from-env"}):
            self.assertEqual(start_folder(["/tmp/from-arg"]), Path("/tmp/from-arg"))

    def test_media_root_is_used_when_no_folder_is_passed(self) -> None:
        with patch.dict(os.environ, {"MEDIA_ROOT": "/tmp/pyfree-media"}):
            self.assertEqual(start_folder([]), Path("/tmp/pyfree-media"))

    def test_missing_media_root_leaves_the_last_repository(self) -> None:
        env = {key: value for key, value in os.environ.items() if key != "MEDIA_ROOT"}
        with patch.dict(os.environ, env, clear=True):
            self.assertIsNone(start_folder([]))
