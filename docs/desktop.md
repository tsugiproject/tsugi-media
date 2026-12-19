# Desktop app

A native window for one local media collection: the videos, `media.yaml`, and captions. It uses the same folder layout and the same `media.yaml` format as `tv`. It does not invent a new manifest.

The window opens a repository, shows the inventory, lets you edit metadata, and saves `media.yaml` safely. Archive moves a video and its captions into the folder named by `MEDIA_ARCHIVE`. It does not transcribe, draft titles, or upload.

## Install

From this repo:

```bash
bin/install-app.sh
```

That creates `.venv` and installs PySide6 from `requirements-app.txt`. Re-run it whenever you like.

## Launch

```bash
bin/tv-media
```

or:

```bash
.venv/bin/python -m tvapp
```

Pass a collection folder to open it on start:

```bash
bin/tv-media /path/to/SX64-2026-Fall-Media
```

The app remembers the last repository, recent repositories, and window size in Qt settings. Paths are not hardcoded.

Open a folder with File → Open Repository. If you pick a subfolder, the app walks up until it finds `media.yaml`. A folder of videos with no manifest yet still opens; Save writes `media.yaml` after you add entries.

## What the window shows

The inventory is a sorted folder tree. The collection name sits at the top, then folders and files under the same relative paths they have on disk. Folders expand and collapse. Columns are the name, logical key, title, duration, whether the video file is present, caption status, whether the row is in the manifest, and a short status. A folder row shows how many visible items it holds.

Missing files, rows that are not in the manifest, missing captions, and stale captions (`caption_media_size` no longer matches the file) are highlighted. Click a column header to sort within each folder. Search and the filter menu keep matching files and the folders that contain them. Media → Expand All and Collapse All open or close the tree.

The details pane changes with the selection. The collection page edits `media.yaml` fields such as `course_hint` and `extra_tags`, and sets `MEDIA_ARCHIVE` in `media.env`. The rest of `media.env` stays read-only. A folder page shows that folder's path, counts, and the videos inside it. A video page edits that item's title, key, tags, description, and other stored fields. Unknown fields stay in the file. Size, sha256, and duration text are shown and left for `tv meta` to refresh. An archived slot stays in the tree with status `archived`.

## Actions

- Save writes `media.yaml` only when the catalog changed. An unmodified save leaves the file alone.
- Revert reloads `media.yaml` from disk.
- Refresh rescans videos and captions without discarding unsaved metadata. If a video is sitting in an archived slot again, Refresh keeps that `media.yaml` entry and clears the archived mark. The replacement may use a new extension, such as `.mov` in place of `.mp4`; the path in `media.yaml` changes and the title, key, and description stay. Save writes that catalog change.
- Validate reports save errors and the same catalog checks as `tv check`.
- Add to Manifest adds the selected discovered videos, using the same keys and titles as `tv init`. Save still has to be pressed.
- Archive Video moves the selected file into `MEDIA_ARCHIVE`, using the same subfolder, and adds today's date as `YYYY-MM-DD` before the extension. Matching `.vtt`, `.srt`, and `.txt` captions move to `captions/` under that archive folder with the same date. The `media.yaml` entry stays, with `archived`, `archived_at`, and `archived_file`, so the same path can receive the next recording. Save writes `MEDIA_ARCHIVE` when that setting changed.
- Unarchive Video moves that dated archive copy and its captions back to the live names and clears the archived mark. It refuses if a file is already in the live slot. The video page shows Archive or Unarchive for the selected slot.
- Replace Video, on an archived slot, opens a file picker and copies the chosen video into that slot. The live name keeps the old stem and takes the new file's extension. The `media.yaml` entry stays. The source file is left where it is.
- Refresh Metadata updates size, sha256, and duration for the selected video. Titles, keys, and descriptions stay.
- Make Captions runs Whisper for the selected video, the same way `tv captions --apply --only` does.
- Play Video and Open Caption use the default system application.
- Reveal in Finder shows the file. The video details pane also has a magnifying glass next to the filename for the same action.
- Copy Logical Key and Copy Filename put the value on the clipboard.

The app does not delete media. Archive and Unarchive are the moves: files go to the archive folder with a date in the name, or come back to the live names.

## YAML

`media.yaml` is read and written with `tvutil.yamlio`, the same subset `tv` uses. Leading comments, key order produced by that writer, unknown fields, and nested descriptions are kept. Lists, tabs, and folded scalars are still rejected, because Tsugi Video's parser rejects them too.

Before a write the app checks logical keys and the document shape. The file is replaced atomically. If `media.yaml` changed on disk after it was opened, Save asks before overwriting.

## Tests

```bash
.venv/bin/python -m unittest tests.test_repository
```

The tests use temporary folders. They do not open a real course collection.

## Package a macOS app

The packaged `.app` should run without a separate Python or Qt install.

```bash
.venv/bin/pyside6-deploy main.py --name "Tsugi Media" --extra-ignore-dirs=.venv,qa-results,tests,docs
```

`pyside6-deploy` installs Nuitka into the virtual environment, writes `pysidedeploy.spec` on the first run, and produces a standalone `Tsugi Media.app`. Later builds:

```bash
.venv/bin/pyside6-deploy -c pysidedeploy.spec
```

Nuitka needs a C compiler from the Xcode command line tools. The spec file records local paths, so it is gitignored and regenerated on each machine.

Build products (`*.app`, `*.dist`, `*.build`, `deployment/`) are gitignored.

## Limitations

- Title drafts stay on the `tv` command line.
- `tv qa` is unchanged.
- The YAML writer is the existing subset parser, not a general YAML editor. A file `tv` cannot read will not open here either.
- Reveal in Finder uses `open -R` on macOS. Other systems open the containing folder.
