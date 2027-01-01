# Folders

One folder is one collection. It holds the videos, `media.yaml` beside them, and optional captions. Upload that folder to Tsugi Video. There is no course site in this repo.

Install the tools once, from this repo, with `bin/install-macos.sh`. That links `tv` and `whisper-one` into `~/bin`. Each collection then has its own `media.env`.

## Layout

```
SX64-2026-Fall-Media/
  media.env
  media.yaml
  2026-11-16-Week12.m4v
  12-HTTP/12-HTTP-A.m4v
  captions/2026-11-16-Week12.vtt
  captions/2026-11-16-Week12.srt
  captions/2026-11-16-Week12.txt
  captions/12-HTTP/12-HTTP-A.vtt
  caption-sources/whisper/12-HTTP/12-HTTP-A.vtt
  caption-sources/kaltura/12-HTTP/12-HTTP-A.srt
  whisper/dj4e-whisper-vocabulary.txt
  whisper/dj4e-captions-replacements.txt
```

Videos can sit in the collection or in subfolders. The extensions `tv` reads are `.mp4`, `.m4v`, `.mov`, `.webm`, `.mkv`, `.avi`, `.mpg`, and `.mpeg`. Names that start with `.` are skipped.

`captions/` mirrors the video path. `12-HTTP/12-HTTP-A.m4v` is captioned at `captions/12-HTTP/12-HTTP-A.vtt`. The `.srt` and `.txt` sit next to the WebVTT. Tsugi Video publishes the `.vtt` and does not transcribe a video that already has one.

`caption-sources/` holds generated or imported captions before they are published. `whisper/`, `ollama/`, `kaltura/`, and `rev/` each mirror the video path. `tv kaltura --apply` writes raw Kaltura files to `caption-sources/kaltura/`. Each source file is tracked in `media.yaml` with a sha256: `whisper_caption_sha256`, `ollama_caption_sha256`, `kaltura_caption_sha256`, and `rev_caption_sha256`. `ollama_whisper_sha256` is the Whisper hash that produced the Ollama file. A failed Ollama cleanup stores `ollama_status: failed`, `ollama_failed_reason`, and `ollama_failed_whisper_sha256`. Without `--force`, Whisper, Ollama, and Kaltura skip a source whose hash is unchanged, and Ollama also skips a failed video until `--force` or a new Whisper hash. Tsugi Video does not read `caption-sources/`. `tv captions adopt --apply` copies the chosen source into `captions/` after replacements, then stores `caption_by` and `caption_source_sha256`. A later adopt skips that video when the same source file still has that hash. `media.yaml` is written after each lecture, so an abort leaves the stored hashes matching the files on disk.

Kaltura upload clones live next to the collection, not inside it. `tv kaltura-upload --apply` APFS-clones every video that still has no `kaltura_id` into `../SX64-2026-Fall-Media-kaltura-upload/`. Each name starts with `collection` from `media.yaml`, then the nested path flattened with the same rules as `logical_key`, so `12-HTTP/12-HTTP-A.m4v` in collection `SX64` becomes `SX64_12_HTTP_12_HTTP_A.m4v`. The clones do not take a second copy of the video bytes. The sibling folder stays out of a Tsugi Video upload of the collection. Delete it after the Kaltura upload.

`whisper/` holds the prompt extras for this collection. Vocabulary is one term per line. Caption replacements are `incorrect => correct`. A phrase can match across a line break inside one caption, and across two adjacent cues. If the match uses the whole next cue, that cue is removed and the first cue keeps the combined time range. A tab in a replacement file is an error. `tv replace --apply` runs the current replacement rules again on the captions already in `captions/`. `tv segment --apply` repairs caption segmentation on those same files. `course_hint` in `media.yaml` is the first line of the Whisper prompt. `caption_cleanup` in `media.yaml` names the Ollama caption-cleanup prompt for this collection.

`captions/`, `caption-sources/`, `kaltura/`, and `whisper/` are never scanned for videos. A folder named `archive` at the top of the collection is also ignored, but retired videos now live outside the collection.

The archive folder is named by `MEDIA_ARCHIVE` in `media.env`. Several collections can share one parent folder, with a subdirectory for each collection. For `py4e-media` that folder is `media-archive/py4e-archive`, next to the collection folders:

```
py4e-media/
media-archive/
  py4e-archive/
```

Archive moves the live video and its captions there, adds `YYYY-MM-DD` to the file names, and leaves the `media.yaml` entry marked `archived`. Unarchive puts those dated files back under the live names. A new video dropped into the emptied slot is picked up by Refresh, including a replacement whose extension changed. The existing `media.yaml` entry stays. Refresh then scans the new file and updates `size`, `sha256`, duration, `container_creation`, and `added_at`. Key and description stay. A title or AI title that already ends with a duration gets that clock from the new file.

Leave `collection` out of `media.yaml`. Tsugi Video uses the collection you selected on the Upload page.

## media.env

Each collection has a `media.env`. Source it from that folder. It puts `tv` and `tv-media` on `PATH` and sets `MEDIA_ROOT`, so the commands use this folder and you can leave the path off:

```bash
# SX64-2026-Fall-Media/media.env
export MEDIA_ROOT="/Users/csev/Desktop/teach/sx64-dj/SX64-2026-Fall-Media"
export TSUGI_MEDIA="$HOME/htdocs/tsugi-media"
export PATH="$TSUGI_MEDIA/bin:$PATH"
```

```bash
source /Users/csev/Desktop/teach/sx64-dj/SX64-2026-Fall-Media/media.env
tv check
tv-media
```

`tv check` is the pre-upload look at the folder. It compares `media.yaml` with the files, probes each video with `ffprobe`, and reads the first lines of every `.vtt` and `.srt`. A JPEG renamed to `.mov` is a failure. A caption file that does not look like WebVTT or SRT is a failure. The summary counts how many files passed those probes. Check in `tv-media` runs the same checks. Run Check right before upload.

`tv kaltura` uses `kaltura_partner_id`, `kaltura_service_url`, and `kaltura_playlist_id` in `media.yaml`. A stored `kaltura_id` on an entry is the first match. When that field is blank, the Kaltura title or file name is compared with the local title and file name, and the durations have to be close. `--apply` writes that id when it is blank, downloads the raw caption, and stores `kaltura_caption_sha256` and `kaltura_caption_by`. `captions/` stays put. Each pull can run again after a new upload. `kaltura_caption_by` is `automatic` or `edited`. Publish a downloaded track with `tv captions adopt --apply`. A published caption from the same unchanged source stays. If that Kaltura file changed, adopt republishes it. A different source still needs `--force`.

`tv new` writes that file for a new collection. `course_hint` stays in `media.yaml`. A new shell needs `source` again. A path on the command line overrides `MEDIA_ROOT`.

`LLAMA_CPP_MODEL` in the same file points `tv describe` at a GGUF for the AI draft. When it is unset, a single `.gguf` in `~/models` is used.

`OLLAMA_URL`, `OLLAMA_MODEL`, and `OLLAMA_PROMPT` are optional. After Whisper writes sources, `tv captions ollama --apply` asks that Ollama model to clean the SRT when `OLLAMA_MODEL` is set, the server is running, and the model is already installed. An unset `OLLAMA_MODEL` makes `tv captions ollama` fail. When a model is named, `OLLAMA_URL` defaults to `http://localhost:11434`. If `OLLAMA_PROMPT` names a prompt file, that collection prompt is used. Otherwise `caption_cleanup` in `media.yaml` names a prompt file in `whisper/` or next to `media.yaml`. If neither is set, cleanup uses the generic prompt in the tsugi-media checkout. When cleanup starts it prints the prompt file. The Whisper vocabulary and caption replacement lists are appended to that prompt when those files exist. Cleaned files go to `caption-sources/ollama/`. Replacement rules wait until `tv captions adopt`. A relative `OLLAMA_PROMPT` path is resolved from `MEDIA_ROOT`. A successful cleanup is kept even when the model changed no caption lines, and the stored hashes let a later run skip that video. A missing server, a missing model, a named prompt file that is missing, a lecture of 25 minutes or longer, or a reply that fails validation prints that reason and writes no new Ollama source. That failure is stored as `ollama_status: failed`. A later run skips the video until `--force`, unless the Whisper source changed. A successful cleanup clears the failed fields. A failed `--force` regeneration leaves an existing valid Ollama source in place. Replacement rules and segmentation wait until adopt.

`WHISPER_MAX_LEN`, `WHISPER_SPLIT_ON_WORD`, and `CAPTION_LINE_WIDTH` are optional overrides. The defaults are `72`, `true`, and `36`. Whisper is started with `--max-len` and `--split-on-word` from those values. After replacements and optional cleanup, captions shorter than one second merge when that stays within the length limit and does not bridge a gap longer than one second. Zero-duration cues fold into a neighbor. Lines wrap to the configured width, and a caption longer than two lines is split. `WHISPER_MAX_LEN=0` turns the merge length limit off. `CAPTION_LINE_WIDTH=0` turns wrapping and the two-line split off. `tv segment --apply` repairs captions already in `captions/` without rerunning Whisper or Ollama. [media.env.example](../media.env.example) shows the variables.

`MEDIA_ARCHIVE` is the folder that receives a video the desktop app archives. A relative path is resolved from the collection folder. For `py4e-media`, that relative path is `../media-archive/py4e-archive`.

## A new collection

Create the collection with `tv new`, or with File → New Collection in `tv-media`. That makes the folder, writes `media.env`, and writes a starter `media.yaml`. Videos can sit in that folder or in subfolders. `captions/`, `caption-sources/`, and `whisper/` can wait: `tv captions whisper` creates the Whisper sources, `tv captions adopt` creates `captions/`, and `whisper/` is only needed when this collection has its own vocabulary or replacements.

```bash
tv new /path/to/pyfree-media
cd /path/to/pyfree-media
source ./media.env
```

`tv new` refuses a folder that already has `media.env`. An existing folder of videos with no `media.env` can be adopted: the videos stay put, and an existing `media.yaml` is left alone. File → New Collection asks for the collection name and the parent folder, then opens the new collection.

If the desktop app will archive retired videos, also make that collection's archive folder and set `MEDIA_ARCHIVE`. Several collections can share one `media-archive` folder, with a subdirectory for each collection:

```bash
mkdir -p /path/to/media-archive/pyfree-archive
```

`tv new` writes `media.env` like this. `MEDIA_ROOT` is this folder. `TSUGI_MEDIA` is the tsugi-media checkout. `MEDIA_ARCHIVE` stays unset until you want Archive in `tv-media`.

```bash
# Source from this folder before running tv or tv-media:
#   source ./media.env

export MEDIA_ROOT="/path/to/pyfree-media"
export TSUGI_MEDIA="/path/to/tsugi-media"
export LLAMA_CPP_MODEL="$HOME/models/Qwen3-4B-Q4_K_M.gguf"
# export OLLAMA_URL=http://localhost:11434
# export OLLAMA_MODEL=qwen3-coder:30b
# export OLLAMA_PROMPT="$MEDIA_ROOT/whisper/caption-cleanup.txt"
# export WHISPER_MAX_LEN=72
# export WHISPER_SPLIT_ON_WORD=true
# export CAPTION_LINE_WIDTH=36

PWD_NOW="$(pwd -P)"

case "$PWD_NOW" in
  "$MEDIA_ROOT"|"$MEDIA_ROOT"/*) ;;
  *)
    echo "ERROR: media.env is for this folder; pwd is $PWD_NOW" >&2
    echo "       expected under $MEDIA_ROOT" >&2
    return 1 2>/dev/null || exit 1
    ;;
esac

case ":$PATH:" in
  *":$TSUGI_MEDIA/bin:"*) ;;
  *) export PATH="$TSUGI_MEDIA/bin:$PATH" ;;
esac

echo "media.env: ready (pwd=$PWD_NOW); run tv help for commands"
```

Drop the videos in, source `media.env`, then build the catalog and the captions.

```bash
source ./media.env
tv check
tv init
tv init --apply --hint 'Python, pyfree'
tv-media
```

`tv init` is a dry run until `--apply`. Each new file gets an entry: `logical_key`, a title taken from the file name plus the length, `size`, `sha256`, `added_at` for that day, and duration and `container_creation` when `ffprobe` can read them. `container_creation` is the `creation_time` stored in the MOV or MP4 container. A file already named in `media.yaml` is left as it is, including its title and key. When `media.yaml` is saved, entries are written in folder/file order.

`logical_key` is the public id. `12-HTTP/12-HTTP-A.m4v` becomes `12_HTTP_12_HTTP_A`. Edit the key in `media.yaml` when you want a shorter id such as `DJF26_12`. The key has to be unique inside the file, and it can use only letters, numbers, and `._-`.

Then captions. `tv captions whisper --apply` transcribes into `caption-sources/whisper/`. `tv captions ollama --apply` can clean those sources when Ollama is configured. `tv captions adopt --apply` publishes `captions/` after replacements and segmentation. `tv describe --apply` then drafts the AI title, description, and tags from whatever is currently in `captions/`. Each file prints how long Whisper, Ollama, and llama.cpp took. The draft can take a long lecture transcript. If the transcript still does not fit the model context, the draft uses the start and end of the lecture. Whisper will still transcribe a longer recording. Omit `--apply` first when you want the list of what would run.

```bash
tv captions whisper
tv captions whisper --apply
tv captions ollama --apply
tv captions adopt --apply
tv describe --apply
```

`tv describe` reads `captions/<same-path>.txt`. A missing draft, a broken draft, or a caption whose hash no longer matches `ai_caption_sha256` is new work. A finished draft with a matching hash stays unless `--force`. `tv all` is those steps in order: init, meta, caption generation, adopt, drafts. `tv all --apply` writes the catalog, generates sources when published captions are missing, adopts missing captions, adopts a caption hash for a finished draft, and drafts titles that are still blank or whose caption hash changed. `tv all --apply --force` rebuilds Whisper and Ollama sources, republishes captions from `caption_precedence`, and drafts again.

## A video you re-recorded

Replace the file in place and keep the same path. The entry, the `logical_key`, and the caption path all stay tied to that name. A new filename is a new video: `tv init` adds it, and the old name shows up as missing.

`tv check` is the pre-upload look at the folder. After a re-record it reports two catalog things. The byte size in `media.yaml` no longer matches the file, and that is a failure. When `caption_media_size` is set and no longer matches, the caption is reported too, and that line is a warning. When `ai_caption_sha256` no longer matches `captions/<same-path>.txt`, the AI draft is reported the same way. The catalog can match the files while the caption or the AI draft is still stale. It also probes each video with `ffprobe`. A JPEG or other still renamed to `.mov` is a failure. A `.vtt` that does not start with `WEBVTT`, or an `.srt` that does not start with a cue number and a comma timestamp, is a failure too.

Refresh the file's metadata, including the new length. When the size changed, `tv meta --apply` updates `size`, `sha256`, duration, `container_creation`, and `added_at`. A missing `container_creation` is filled even when the size matches. `--all` re-reads every file even when the size matches, and it leaves `added_at` as it is. `--only` keeps that to the file you replaced:

```bash
tv meta --apply --only 2026-11-16-Week12.m4v
```

Tags, descriptions, and a `logical_key` that is already set stay put. A title or AI title that already ends with a duration, as in `Owned rows (7:54)`, gets that clock from the new file. A title with no clock is left alone. Replace Video in the desktop app does this scan as soon as the new file is copied in.

Generate the new captions. When `caption_media_size` is set and the file's size differs, `tv captions whisper` lists the video as `transcribe` and shows the old size and the new one. `--force` is unnecessary in that case. `--apply` replaces the Whisper source. Then `tv captions adopt --apply` republishes `captions/<same-path>.vtt`, `.srt`, and `.txt` when the adopted source hash changed, and sets `caption_media_size` to the new size, `caption_at` to today, `caption_by` to the adopted source, and `caption_source_sha256` to that source file. A caption that came from a different source still needs `--force`. `tv describe --apply` drafts the AI title, description, and tags from the new transcript.

```bash
tv captions whisper --only 2026-11-16-Week12.m4v
tv captions whisper --apply --only 2026-11-16-Week12.m4v
tv captions adopt --apply --force --only 2026-11-16-Week12.m4v
```

A published caption from a different source stays unless adopt is given `--force`, so a Rev caption is not replaced just because a Whisper source exists. To have Whisper replace it:

```bash
tv captions whisper --apply --force --only 2026-11-16-Week12.m4v
tv captions adopt --apply --force --source whisper --only 2026-11-16-Week12.m4v
```

To keep a caption you made elsewhere and start tracking it, set `caption_media_size` to the file's current size, `caption_at` to the date, and `caption_by` to `rev`. A later size change will then show up in `tv check`.

The first draft fills `title`, `description`, and `tags` when those fields are empty. A filename title from `tv init` counts as empty. After that, your title words, description, and tags stay. A duration already on the title or AI title was updated by `tv meta --apply`. A new draft is written to `title_ai`, `description_ai`, and `tags_ai`. The drafted title starts with a prefix such as `PY 04 12`. The letters are the first two letters of the collection folder, or `title_prefix` when that is set. A folder or file name that starts with two or three digits keeps those digits. A file that only repeats its folder's digits uses its 1-based place in the folder. Names without a number use their 1-based place. A collection with no subfolders uses one number: a two- or three-digit prefix on the file, or the file's place in the collection. `ai_caption_sha256` records the caption transcript that produced the draft. If that transcript later changes, `tv describe --apply` drafts the AI fields again. A finished draft with no stored hash is adopted on the next `--apply`: the current hash is written, and a blank title or description is filled from that draft. A broken draft, such as `Loading model...` or the llama-cli banner, is drafted again. Run captions after `tv meta --apply`, so a newly drafted AI title uses the new length, as in `Owned rows (7:54)`.

```bash
tv captions adopt --apply --force --only 2026-11-16-Week12.m4v
tv describe --apply --only 2026-11-16-Week12.m4v
```

Copy a later draft into `title`, `description`, or `tags` when you want that text to be the one Tsugi Video shows. The first draft already fills those fields when they are empty.

`tv all --apply` does the safe half of this on its own: when the size changed it updates `size`, `sha256`, duration, `container_creation`, and `added_at`, and it transcribes again when published captions are missing or `caption_media_size` is stale. After a new caption, `tv describe --apply` drafts again when `ai_caption_sha256` no longer matches the transcript. `tv all --apply` still runs that same draft step.

Upload the folder again when `media.yaml` and `captions/` match the new file. Tsugi Video reads the `.vtt` that is already there.
