# tsugi-media

Tools for one folder that you upload into [Tsugi Video](https://github.com/csev/tsugi-video): the videos, `media.yaml` beside them, and optional captions. There is no course site, no `lessons.json`, no YouTube, and no Kaltura.

`media-util` (`~/htdocs/media-util`) stays the toolchain for a full course: lessons, playlists, and hosting ids. Use this repo when the folder itself is the collection.

```
SX64-2026-Fall-Media/
  media.env          # source this; puts tv on PATH and sets MEDIA_ROOT
  media.yaml
  2026-11-16-Week12.m4v
  captions/2026-11-16-Week12.vtt    # optional; the video skips Whisper when captions exist
  whisper/dj4e-whisper-vocabulary.txt
  whisper/dj4e-whisper-replacements.txt
```

`collection` is left out of `media.yaml`. Process uses the collection you selected on the Upload page.

## Setup

Python 3.9+ from the standard library is enough for `check`, `init`, and `meta`. `ffprobe` (from ffmpeg) fills in duration. `captions` also needs `whisper-cli` and a ggml model, same as media-util:

```text
$HOME/models/ggml-medium.bin
```

Override with `WHISPER_MODEL` or `MODEL`. Override the binary with `WHISPER`.

Each collection has a `media.env`. Source it from that folder (or a folder inside it). It puts `tv` on `PATH` and sets `MEDIA_ROOT` to the collection, so the commands use that folder:

```bash
source /Users/csev/Desktop/teach/sx64-dj/SX64-2026-Fall-Media/media.env
tv check
tv meta
```

Copy that file for the next collection and change `MEDIA_ROOT`. `course_hint` stays in `media.yaml`.

## Commands

With `media.env` sourced, the folder argument can be left off. Pass a path when you want a different folder.

| Command | What it does |
| --- | --- |
| `tv check` | Videos missing from `media.yaml`, entries with no file, size mismatches, duplicate keys. A missing caption is reported and is not a failure. |
| `tv check --hashes` | Also recompute sha256. Slow on a full lecture. |
| `tv init` | Add an entry for every video the file does not already name. Dry run. |
| `tv init --apply` | Write those entries. Existing titles and keys are left as they are. |
| `tv init --apply --hint 'SI 357, Django'` | Also set `course_hint`, which Whisper uses as its prompt. |
| `tv meta` | Show size, sha256, and duration that differ from the files. A matching size is not re-hashed. |
| `tv meta --apply` | Write that metadata. Titles, tags, and descriptions stay put. |
| `tv meta --all --apply` | Re-hash every file. |
| `tv captions` | List videos that still need `captions/<same-path>.vtt`. |
| `tv captions --apply` | Transcribe those with whisper-cli. |
| `tv captions --apply --only 2026-11-16-Week12.m4v` | One file. |
| `tv captions --apply --force` | Replace captions that already exist. |

`init` builds `logical_key` the same way Tsugi Video does when the key is blank: drop the suffix, turn every other non-letter and non-number into `_`. `lesson-01/hello.mp4` becomes `lesson_01_hello`. Change the key in `media.yaml` when you want a shorter public id such as `DJF26_12`.

## Captions and cleanup

Finished WebVTT goes to `captions/` with the same folders and file name as the video. Tsugi Video reads that file and does not transcribe again. `.srt` and `.txt` are written next to it.

Vocabulary is one term per line. Replacement rules are `incorrect => correct`. Tabs are an error. The files live in `whisper/` (or next to `media.yaml`) and their names contain `whisper-vocabulary` or `whisper-replacements`. `course_hint` is first in the Whisper prompt. Terms that would overflow the prompt are dropped from the end.

## This folder

```bash
source /Users/csev/Desktop/teach/sx64-dj/SX64-2026-Fall-Media/media.env
tv check
tv meta
```

The three week lectures already have titles, keys, sizes, and hashes. `tv meta` will offer to add `duration` and `duration_text`. Those fields are for you; Process ignores them. Pass `--apply` when you want them written.
