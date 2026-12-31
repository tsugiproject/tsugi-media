# Desktop app

A native window for one local media collection: the videos, `media.yaml`, and captions. It uses the same folder layout and the same `media.yaml` format as `tv`. It does not invent a new manifest.

The window opens a collection, shows the inventory, lets you edit metadata, and saves `media.yaml` safely. Save stays disabled until something needs writing. Archive moves a video and its captions into the folder named by `MEDIA_ARCHIVE`, such as `../media-archive/py4e-archive`, then writes `media.yaml`. It does not transcribe, draft titles, or upload.

## Install

From this repo:

```bash
bin/install-app.sh
```

That creates `.venv` and installs PySide6 from `requirements-app.txt`. Re-run it whenever you like.

## Launch

From a collection folder, source `media.env` first. That puts `tv` on `PATH` and sets `MEDIA_ROOT`. `tv` with no parameters starts the media management tool and opens that collection:

```bash
source ./media.env
tv
```

`tv-media` still opens the same window. On macOS the menu bar and Dock name the running app Tsugi Media, including About Tsugi Media. The window and Dock use the Tsugi Video icon. The Dock image sits in the same macOS padding as the other app icons.

From this repo:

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

A path on the command line wins. Otherwise the app opens `$MEDIA_ROOT` when that is set. If neither is set, it reopens the last collection. The app remembers recent collections and window size in Qt settings. Paths are not hardcoded.

Create a collection with File → New Collection. That asks for the collection name and the parent folder, writes `media.env` and a starter `media.yaml`, then opens the new folder. A folder that already has `media.env` is refused; open that one instead. Open a folder with File → Open Collection. If you pick a subfolder, the app walks up until it finds `media.yaml`. A folder of videos with no manifest yet still opens; Save writes `media.yaml` after you add entries. The window shows Loading… while the folder is read and each video is probed.

## What the window shows

The inventory is a sorted folder tree. The collection name sits at the top, then folders and files under the same relative paths they have on disk. Folders expand and collapse. Columns are the name, logical key, title, duration, whether the video file is present, caption status, whether the row is in the manifest, and a short status. A folder row shows how many visible items it holds. The window opens with a 50/50 split. Name starts wider than key and title. Key and title share a shorter width, enough for a prefix. A long value is elided until you drag that column edge. Nested rows use a short indent.

Missing files, rows that are not in the manifest, missing captions, stale captions (`caption_media_size` no longer matches the file), a broken AI draft, and an AI draft older than the caption transcript are highlighted. A Status value other than `ok` is tinted amber for a warning and red for a problem. Click a column header to sort within each folder. Search and the filter menu keep matching files and the folders that contain them. Media → Expand All and Collapse All open or close the tree.

The details pane changes with the selection. The collection page edits `media.yaml` fields such as `course_hint` and `extra_tags`, and sets `MEDIA_ARCHIVE` in `media.env`. Kaltura fields stay hidden while every Kaltura value is empty. If any Kaltura field is set, the collection page shows all of them. The rest of `media.env` stays read-only. A folder page shows that folder's path, counts, and the videos inside it. A video page edits that item's title, AI title, description, AI description, tags, and AI tags first, then the other stored fields. Multi-line boxes open tall enough to show their text. Drag the lower-right corner to make one taller or shorter. The information button beside title explains that description and tags are updated by hand: generate captions, copy between the AI fields and the regular fields, then Save. A filename title from Add to Manifest is replaced by the first AI title. A duration already at the end of the title or AI title is updated when the video file is replaced or its length is read again. Unknown fields stay in the file. A leftover `ai_title` is dropped when the file is read and leaves the disk on the next Save. `youtube_id`, `md5`, `added_at`, and `container_creation` are main fields and can be edited. Size, sha256, and duration text are shown and left for `tv meta` to refresh. An archived slot stays in the tree with status `archived`. Editing a field updates the tree from `media.yaml`. It does not probe every video again. Refresh and Check still probe the files.

## Actions

The toolbar has Open, Save, Revert, Refresh, Check, Add to Manifest, and Help. Collection actions such as Add Folder and Add File live on the collection page. A folder page has Add File and Delete Folder. Video actions such as Archive, Unarchive, Delete File, Refresh Metadata, Preview, and Generate Captions live on the video page, the Media menu, and the tree context menu.

Help opens the manual. It says you can manage `media.yaml` in this window, that Check is good to run right before upload, and that long-running work uses `tv` with a parameter. The command list is the same as `tv help`, including the colors. Type `tv help` in a terminal, or click Help in the window. About says this is TV, the Tsugi Video Management Tool, used to manage the media folder and `media.yaml` so the folder can then be uploaded to Tsugi Video for encoding and streaming.

- Save writes `media.yaml` only when the catalog changed. Entries are written in folder/file order, the same order as the tree. The Save action stays disabled until there are unsaved changes. An unmodified save leaves the file alone. An unsorted catalog counts as a change, so Save can put the entries in order.
- Revert reloads `media.yaml` from disk. It appears only when there are unsaved changes. The window shows Reverting… while the catalog is read and each video is probed.
- Refresh rescans videos and captions without discarding unsaved metadata. If a video is sitting in an archived slot again, Refresh keeps that `media.yaml` entry and clears the archived mark. The replacement may use a new extension, such as `.mov` in place of `.mp4`; the path in `media.yaml` changes and the key and description stay. Refresh then scans the new file and updates `size`, `sha256`, duration, `container_creation`, and `added_at`. A title or AI title that already ends with a duration gets that clock from the new file. Save writes that catalog change. The window shows Refreshing… while that scan runs.
- Check reports save errors and the same catalog checks as `tv check`, including a probe of each video file and the opening lines of each `.vtt` and `.srt`. Run it right before upload. The window shows Checking… while that runs, then replaces it with the result.
- Add to Manifest adds the selected discovered videos, using the same keys, titles, `added_at`, and `container_creation` as `tv init`. It stays disabled until a video or folder that is not in `media.yaml` is selected. Save still has to be pressed. The window shows Adding to manifest… while those files are probed.
- Add Folder, on the collection, asks for a folder name and creates that folder. Empty folders stay in the tree. The window shows Scanning… while the inventory is read again.
- Add File, on the collection or a folder, copies a chosen video into that place, writes a `media.yaml` entry, and saves. The source file is left where it is. The window shows Adding… while that runs.
- Delete File and Delete Folder warn what will be removed, then ask you to type `I am sure`. Delete File removes the video, its captions, and its `media.yaml` entry. Delete Folder removes that folder, the videos and captions in it, and those `media.yaml` entries. The window shows Deleting… while that runs.
- Archive Video appears only when `MEDIA_ARCHIVE` is set in `media.env` and that folder exists. It asks "Are you sure?" with Yes and No, then moves the selected file into `MEDIA_ARCHIVE`, using the same subfolder, and adds today's date as `YYYY-MM-DD` before the extension. Matching `.vtt`, `.srt`, and `.txt` captions move to `captions/` under that archive folder with the same date. The `media.yaml` entry stays, with `archived`, `archived_at`, and `archived_file`, so the same path can receive the next recording. The window shows Archiving… while that runs. Archive writes `media.yaml` itself, including any other unsaved catalog edits, and the status bar says that the file was saved.
- Unarchive Video appears only when that same archive folder is configured and exists. It moves the dated archive copy and its captions back to the live names and clears the archived mark. It refuses if a file is already in the live slot. The video page shows Archive or Unarchive for the selected slot. The window shows Unarchiving… while that runs. Unarchive writes `media.yaml` and says so in the status bar.
- Replace Video appears whenever the selected video file exists and is in `media.yaml`. It opens a file picker and copies the chosen video into that slot, replacing the current file. If the incoming name differs from the former name, Replace asks whether to keep the incoming file's own name or use the former stem with the new file's suffix. An old `.mp4` replaced by a `.mov` can become `old-name.mov`. The `media.yaml` entry stays: key and description are kept. Replace then scans the new file and updates `size`, `sha256`, duration, `container_creation`, and `added_at`. A title or AI title that already ends with a duration gets that clock from the new file. The source file is left where it is. The window shows Replacing… while that runs. Replace writes `media.yaml` and says so in the status bar.
- Add Video appears whenever a `media.yaml` entry has no video file, including an archived slot. It uses the same copy-in action as Replace Video. The window shows Adding… while that runs.
- Refresh Metadata updates size, sha256, duration, and `container_creation` for the selected video. Keys and descriptions stay. A title or AI title that already ends with a duration gets that clock from the file. `added_at` stays unless the size changed. Save writes that catalog change. The window shows Refreshing metadata… while that file is scanned.
- Generate Captions runs Whisper for the selected video, applies the replacement rules, and writes `captions/`. It does not run Ollama. Then it drafts the AI title, description, and tags from the caption `.txt` file. If the current captions come from Kaltura or Rev, the confirm dialog says so and compares the video duration with the end of those captions. Captions that finish within 20 seconds of the video length are treated as belonging to this recording. The dialog asks whether to generate new Whisper captions and overwrite `captions/`. The confirm dialog says a folder of missing captions can be made with `tv captions whisper --apply` and `tv captions adopt --source whisper --apply`. Existing title, description, and tags stay put; the new draft goes to the AI fields unless those catalog fields are blank. The drafted title starts with a prefix such as `PY 04 12`: two or three digits from the folder or file name when they are there, and a 1-based place otherwise. A collection with no subfolders uses one number. The draft also stores `ai_caption_sha256` for that transcript. A broken AI draft, or an AI draft older than the caption, is marked in the tree, and Generate Captions offers to write the draft again from the existing transcript. `tv describe --apply` also redrafts a broken entry, or a draft whose caption hash changed, without `--force`. It writes `media.yaml` and says so in the status bar.
- Preview opens the selected video in the browser. A localhost server plays the file on disk with the same watch-page layout Tsugi Video uses. Before playback the page inventories production captions and the `caption-sources/` files for Whisper, Ollama, Rev, and Kaltura. A caption is current when its last cue is within 20 seconds of the video length. Current sources appear as radio buttons so you can switch tracks while watching. A source whose duration no longer matches is listed as out of date, such as `Captions out of date` or `Raw whisper out of date`. If none are current, the page plays the video alone. Generate Captions still writes raw Whisper captions.
- Play Video and Open Caption use the default system application.
- Reveal in Finder shows the file. The video details pane also has a magnifying glass next to the filename for the same action.
- Copy Logical Key and Copy Filename put the value on the clipboard.

Archive and Unarchive move files: retired videos go to the archive folder with a date in the name, or come back to the live names. Delete File and Delete Folder remove media only after the `I am sure` prompt.

## YAML

`media.yaml` is read and written with `tvutil.yamlio`, the same subset `tv` uses. Leading comments, key order produced by that writer, unknown fields, and nested descriptions are kept. Lists, tabs, and folded scalars are still rejected, because Tsugi Video's parser rejects them too.

Before a write the app checks logical keys and the document shape. The file is replaced atomically. If `media.yaml` changed on disk after it was opened, Save asks before overwriting. Archive, Unarchive, Replace, and Generate Captions write the catalog without a separate Save. Refresh Metadata leaves the catalog unsaved so Save can write it.

## Tests

```bash
.venv/bin/python -m unittest tests.test_collection
```

The tests use temporary folders. They do not open a real course collection.

## Package a macOS app

The window uses the `tvapp.qt_bootstrap` theme. See [qt-bootstrap.md](qt-bootstrap.md).

The packaged `.app` should run without a separate Python or Qt install.

```bash
.venv/bin/pyside6-deploy main.py --name "Tsugi Media" --extra-ignore-dirs=.venv,qa-results,tests,docs,tvapp/examples
```

In `pysidedeploy.spec`, set the application icon to the Tsugi mark:

```
icon = tvapp/icons/tsugi-media.icns
```

Include the theme stylesheets and the icon files in the Nuitka build:

```
--include-package=tvapp.qt_bootstrap --include-package-data=tvapp.qt_bootstrap --include-package-data=tvapp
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
