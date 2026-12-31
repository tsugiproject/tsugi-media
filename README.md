# tsugi-media

Tools for one folder that you upload into [Tsugi Video](https://github.com/csev/tsugi-video): the videos, `media.yaml` beside them, and optional captions. There is no course site, no `lessons.json`, and no YouTube upload. Kaltura is only used to download captions for comparison.

`media-util` (`~/htdocs/media-util`) stays the toolchain for a full course: lessons, playlists, and hosting ids. Use this repo when the folder itself is the collection.

`tv qa` is separate from that folder. It opens a published catalog in Google Chrome and reports which videos actually play. It does not read `MEDIA_ROOT`, `media.env`, or `media.yaml`.

A desktop window for the same folder is in [docs/desktop.md](docs/desktop.md). Install it with `bin/install-app.sh` and launch `bin/tv-media`. The window uses the [qt_bootstrap](docs/qt-bootstrap.md) theme in `tvapp`. Preview in that window opens a local browser page for the video and any current caption sources.

```
SX64-2026-Fall-Media/
  media.env          # source this; puts tv on PATH and sets MEDIA_ROOT
  media.yaml
  2026-11-16-Week12.m4v
  captions/2026-11-16-Week12.vtt    # published captions; Tsugi Video reads this file
  caption-sources/whisper/2026-11-16-Week12.vtt
  caption-sources/kaltura/2026-11-16-Week12.srt
  whisper/dj4e-whisper-vocabulary.txt
  whisper/dj4e-captions-replacements.txt
```

`collection` is left out of `media.yaml`. Tsugi Video uses the collection you selected on the Upload page.

[docs/folders.md](docs/folders.md) is the walkthrough: a new collection, and a video you re-recorded.

## Setup

On macOS, from this repo:

```bash
bin/install-macos.sh
```

Re-run it whenever you like. It installs `ffmpeg`, `whisper-cpp`, and `llama.cpp` with Homebrew when those commands are missing, downloads `~/models/ggml-medium.bin` and `~/models/Qwen3-4B-Q4_K_M.gguf` when those files are missing, and links `tv` and `whisper-one` into `~/bin`. Python 3.9+ has to already be on `PATH`. `init` uses only the standard library. `check` probes each video with `ffprobe`. `ffprobe` also fills in duration.

`WHISPER_MODEL` or `MODEL` overrides the Whisper model. `WHISPER` overrides `whisper-cli`. `LLAMA_CPP_MODEL` overrides the Qwen file. A single `.gguf` in `~/models` is used when `LLAMA_CPP_MODEL` is unset. `OLLAMA_MODEL` enables `tv captions ollama`. `WHISPER_MAX_LEN`, `WHISPER_SPLIT_ON_WORD`, and `CAPTION_LINE_WIDTH` control caption segmentation. Defaults are 72, true, and 36. A pass stops when a needed `media.env` value is missing or a needed command is not installed, and it prints why.

Browser QA is optional and stays out of that install:

```bash
bin/install-qa.sh
```

Re-run it whenever you like. It creates `~/.tsugi-media/qa-venv`, installs the Python Playwright package from `requirements-qa.txt`, and leaves that environment in place when it is already there. It does not download Playwright's browsers. `tv qa` uses the Google Chrome already installed on the machine, which is what exercises H.264 and AAC the way a student browser does. `tv qa` switches to that virtual environment on its own. The other commands do not import Playwright and keep working if this step was skipped.

Each collection has a `media.env`. Source it from that folder (or a folder inside it). It puts `tv` and `tv-media` on `PATH` and sets `MEDIA_ROOT` to the collection, so the commands use that folder:

```bash
source /Users/csev/Desktop/teach/sx64-dj/SX64-2026-Fall-Media/media.env
tv check
tv meta
tv-media
```

`tv new /path/to/pyfree-media` writes that file for a new collection, along with a starter `media.yaml`. File → New Collection in `tv-media` does the same. `course_hint` stays in `media.yaml`. [docs/folders.md](docs/folders.md) is the walkthrough.

## Commands

With `media.env` sourced, the folder argument can be left off. Pass a path when you want a different folder.

| Command | What it does |
| --- | --- |
| `tv new PATH` | Create a collection folder, write `media.env` and a starter `media.yaml`. Refuses a folder that already has `media.env`. |
| `tv check` | Pre-upload look at the folder: videos missing from `media.yaml`, entries with no file, size mismatches, duplicate keys, files whose suffix says video but whose bytes are a JPEG or other non-video, and `.vtt` or `.srt` files whose first lines are not that caption format. A missing caption, a caption made for a different file size, or an AI draft older than the caption transcript, is reported and is not a failure. |
| `tv check --hashes` | Also recompute sha256. Slow on a full lecture. |
| `tv init` | Add an entry for every video the file does not already name. Dry run. |
| `tv init --apply` | Write those entries, including `added_at` for that day and `container_creation` from the MOV or MP4 file. Existing titles and keys are left as they are. |
| `tv init --apply --hint 'SI 357, Django'` | Also set `course_hint`, which Whisper uses as its prompt. |
| `tv meta` | Show a size or sha256 that differs from the file, a missing duration or `container_creation`, and a blank logical_key. A matching size is not re-hashed. A duration or `container_creation` that is already stored is left as it is, unless the size changed. |
| `tv meta --apply` | Write that metadata. Tags, descriptions, and every other field stay put. A title or AI title that already ends with a duration, as in `Owned rows (7:54)`, gets that clock from the file. A title with no clock is left alone. A logical_key that is already set is not replaced. A size change also refreshes duration and `container_creation`, and sets `added_at` to today. |
| `tv meta --all --apply` | Re-hash every file and refresh duration and `container_creation`. A title or AI title that already ends with a duration gets that clock from the file. `--only` limits that to one video. `added_at` stays unless the size changed. |
| `tv kaltura` | Match this collection to its Kaltura playlist and list the caption files that would land in `caption-sources/kaltura/`. Run it again after a new upload. |
| `tv kaltura --apply` | Write a blank `kaltura_id`, download the raw Kaltura caption, and store `kaltura_caption_sha256` and `kaltura_caption_by`. `captions/` stays put. A stored `kaltura_id` is used when it is set. Otherwise the Kaltura title or file name is matched with the local title or file name, and the durations have to be within two seconds. Publish later with `tv captions adopt`. |
| `tv kaltura-upload` | List videos that still have no `kaltura_id`. Dry run. |
| `tv kaltura-upload --apply` | APFS-clone those videos into `../{collection-folder}-kaltura-upload/`, next to the collection. Each file name is the collection plus the path flattened like a logical key, so they can be uploaded in one batch. The folder can be deleted after upload. |
| `tv replace` | List captions that the current replacement rules would change. Dry run. |
| `tv replace --apply` | Re-apply those rules to `captions/`, then repair caption segmentation. Does not transcribe, and does not change `caption_by`. `--only` limits it to one video. |
| `tv segment` | List captions whose segmentation would be repaired. Dry run. |
| `tv segment --apply` | Repair captions already in `captions/` without rerunning Whisper or Ollama. Does not change `caption_by`. `--only` limits it to one video. |
| `tv captions whisper` | List videos that still need `caption-sources/whisper/<same-path>.vtt`, or whose file size no longer matches `caption_media_size`. Dry run. A matching `whisper_caption_sha256` is left alone unless `--force`. |
| `tv captions whisper --apply` | Transcribe those with whisper-cli into `caption-sources/whisper/` and store `whisper_caption_sha256`. Does not apply replacements, run Ollama, or write `captions/`. |
| `tv captions ollama --apply` | Clean Whisper sources into `caption-sources/ollama/` when the Whisper hash is new, and store `ollama_caption_sha256` and `ollama_whisper_sha256`. Needs `OLLAMA_MODEL` to clean. Skips a missing Whisper source. A failed cleanup stores `ollama_status: failed` and is skipped until `--force`, unless the Whisper hash changed. `--force` cleans again even when the Whisper hash matches. |
| `tv captions adopt` | List which source would publish each missing `captions/` file, or republish when the adopted source hash changed. Dry run. The same unchanged source stays unless `--force`. |
| `tv captions adopt --apply` | Publish `captions/` from the first valid source in `caption_precedence`. Apply replacements and segmentation. Record `caption_media_size`, `caption_at`, `caption_by`, and `caption_source_sha256`. |
| `tv captions adopt --source whisper --apply --force` | Republish from one source only. `--source` does not fall back. |
| `tv captions status` | Count media files, sources, adopted captions, and missing published captions. |
| `tv describe` | List videos whose AI title, description, and tags would be drafted from the current `captions/` transcript. Dry run. A matching `ai_caption_sha256` is left alone unless `--force`. |
| `tv describe --apply` | Draft those AI fields from `captions/<same-path>.txt`. A new or changed caption is drafted. A finished draft with a matching hash stays unless `--force`. |
| `whisper-one clip.mp4` | Transcribe one file in any folder. Writes `.txt`, `.srt`, and `.vtt` next to the file. |
| `tv all` | Run init, meta, caption generation, adopt, and drafts. Dry run. |
| `tv all --apply` | Write the catalog, generate missing sources when published captions are missing, adopt missing captions, and draft titles. |
| `tv all --apply --force` | Rebuild Whisper and Ollama sources, republish captions, and draft again. |
| `tv qa URL` | Play each video in a published JSON catalog. No local folder. |
| `tv-media` | Media folder management app. After `source media.env`, it opens that collection. |

`init` builds `logical_key` the same way Tsugi Video does when the key is blank: drop the suffix, turn every other non-letter and non-number into `_`. `lesson-01/hello.mp4` becomes `lesson_01_hello`. Change the key in `media.yaml` when you want a shorter public id such as `DJF26_12`.

## Captions and cleanup

Caption generation writes `caption-sources/`. Adoption publishes `captions/`. Finished WebVTT goes to `captions/` with the same folders and file name as the video. Tsugi Video reads that file and does not transcribe again. `.srt` and `.txt` are written next to it.

`tv captions whisper --apply` writes raw Whisper captions under `caption-sources/whisper/`. It does not apply replacement rules. `tv captions ollama --apply` reads those Whisper files and writes `caption-sources/ollama/` only when the Whisper source is new or `--force` is set. A failed cleanup is recorded as `ollama_status: failed` and is not retried until `--force`, unless the Whisper source changed. Kaltura downloads go to `caption-sources/kaltura/`. Rev files can be placed in `caption-sources/rev/`. Each source file is tracked in `media.yaml` with `whisper_caption_sha256`, `ollama_caption_sha256`, `kaltura_caption_sha256`, or `rev_caption_sha256`. Those hashes, and an Ollama fail mark, are written after each lecture so an abort leaves `media.yaml` matching the files on disk.

`tv captions adopt --apply` chooses a source and writes `captions/`. The default precedence is `rev, kaltura, ollama, whisper`. Set `caption_precedence` in `media.yaml` to change that order. `--source` uses one source and does not fall back. Adopt applies the shared replacement rules, repairs segmentation, and stores the published caption's provenance. `caption_media_size` is the media file's size in bytes when the caption was published. `caption_at` is that day's date. `caption_by` is the adopted source: `whisper`, `ollama`, `kaltura`, or `rev`. `caption_source_sha256` is the hash of that source file. A later adopt leaves the published caption alone when `caption_by` and `caption_source_sha256` still match that source. If that same source file changed, adopt republishes it. A different source still needs `--force`. A published caption with `caption_by` and no stored source hash keeps the files and records the current source hash. After the caption files are in place, `tv describe --apply` drafts the AI title, description, and tags from `captions/<same-path>.txt`.

Vocabulary is one term per line. Replacement rules are `incorrect => correct`. A phrase can match across a line break inside one caption, and across two adjacent cues when the gap is at most one second. The replacement stays in the cue where the match begins. If the match uses the whole next cue, that cue is removed and the first cue keeps the combined time range. Tabs are an error. The files live in `whisper/` (or next to `media.yaml`) and their names contain `whisper-vocabulary` or `captions-replacements`. After you edit a replacements file, `tv replace --apply` runs those rules again on the captions already in `captions/`. `course_hint` is first in the Whisper prompt. Terms that would overflow the prompt are dropped from the end.

Whisper is asked for shorter segments by default: `--max-len 72` and `--split-on-word`. Override those with `WHISPER_MAX_LEN` and `WHISPER_SPLIT_ON_WORD` in `media.env`. `WHISPER_MAX_LEN=0` leaves Whisper's own segment length. After vocabulary replacements and optional LLM cleanup, a deterministic pass repairs the captions. Cues shorter than one second merge with a neighbor when the combined text stays within `WHISPER_MAX_LEN` and the gap is at most one second. Zero-duration cues fold into a neighbor so no words are lost. Lines wrap to `CAPTION_LINE_WIDTH` characters, default 36, at word boundaries. A caption that needs more than two lines is split, and its existing time range is divided in proportion to the text. SRT cues are renumbered, and the matching `.vtt` and `.txt` are rewritten. `CAPTION_LINE_WIDTH=0` turns wrapping and the two-line split off. `tv segment --apply` runs the same repair on captions already in `captions/`. [media.env.example](media.env.example) lists these variables.

`tv captions ollama --apply` can clean Whisper captions with a local Ollama model. This step is optional and needs `OLLAMA_MODEL`. `OLLAMA_URL` defaults to `http://localhost:11434` when a model is named. An unset or empty `OLLAMA_MODEL` makes the command fail. If `OLLAMA_PROMPT` names a collection prompt file, that file is used. Otherwise `caption_cleanup` in `media.yaml` names a prompt in the collection. If neither is set, cleanup uses the generic prompt in `tvutil/caption_cleanup.txt`. When cleanup starts it prints the prompt file. The tool checks that Ollama is running and that the model is already installed. It does not start Ollama or download a model. The SRT is sent with the prompt and no source code. The same Whisper vocabulary and replacement files are appended as reference lists, including vocabulary terms Whisper skipped for length. On success the cleaned files go to `caption-sources/ollama/`, even when the model changed no caption lines. Each lecture prints how long Ollama cleanup took. Replacement rules and segmentation wait until adopt. A later run skips that video when `ollama_whisper_sha256` still matches the Whisper source. If Ollama is missing, a named prompt file is missing, the lecture is 25 minutes or longer, the captions do not fit the context window, inference fails, or the reply does not list every caption ID once in order, the command prints that reason and writes no new Ollama source. That failure is stored as `ollama_status: failed`, with `ollama_failed_reason` and `ollama_failed_whisper_sha256`. A later run skips the video until `--force`, unless the Whisper source changed. A successful cleanup clears those fields. A failed `--force` regeneration leaves an existing valid Ollama source in place.

`tv kaltura` reads `kaltura_partner_id`, `kaltura_service_url`, and `kaltura_playlist_id` from `media.yaml`. It starts an anonymous Kaltura widget session. It does not need a partner secret. Run it after upload, and run it again when a new video is added to the playlist or when Kaltura finishes captions. A blank `kaltura_id` is filled from the playlist match. The downloaded files go in `caption-sources/kaltura/` with the same folders and file names as `captions/`. `kaltura_caption_sha256` is the hash of that raw Kaltura file, before replacements. `kaltura_caption_by` is `automatic` or `edited`. `--apply` leaves `captions/` alone. Edited English captions are preferred over automatic ones. `--force` downloads again even when the hash is unchanged. Publish with `tv captions adopt --apply`. `tv check` does not treat `caption-sources/` as collection captions. The `.vtt` change is what Tsugi Video publishes on the next upload.

`whisper-one` is the same Whisper pass for a file that is not in a collection. Run it from any directory:

```bash
whisper-one lecture.mp4
```

That writes `lecture.txt`, `lecture.srt`, and `lecture.vtt` beside the input, and prints each transcript segment as Whisper decodes it. It does not read or write `media.yaml`, and it does not put files in `captions/`. Vocabulary and replacements are taken from a nearby collection when `media.yaml` is above the file. Otherwise it walks up from the file, then `$MEDIA_ROOT`, the current directory, and `~/whisper-vocabulary*` / `~/captions-replacements*`. `COURSE_HINT` overrides `course_hint` when it is set. The same Whisper segmentation, optional Ollama cleanup, replacement rules, and caption repair run after Whisper writes those files.

## Titles and descriptions

After published captions exist, `tv describe --apply` drafts the AI text from whatever is currently in `captions/`. The model gets a 32,768-token context, enough for a long lecture transcript plus the reply. If a transcript still does not fit, the draft uses the start and end of the lecture. Whisper itself will still transcribe a longer recording.

The draft step reads `captions/<same-path>.txt` and runs `llama-cli` from llama.cpp on a GGUF file. The model is asked for JSON with a short title, a one-paragraph description, and comma-separated tags. Each tag has to be at least 3 characters. The title keeps the duration already stored on the entry, as in `Owned rows (7:54)`. A drafted title also gets a prefix such as `PY 04 12`. The letters are the first two letters of the collection folder, or `title_prefix` when that is set. A folder or file name that starts with two or three digits keeps those digits. A file that only repeats its folder's digits uses its 1-based place in the folder. Names without a number use their 1-based place. A collection with no subfolders uses one number: a two- or three-digit prefix on the file, or the file's place in the collection. Course `extra_tags` from `media.yaml` are appended, without duplicates.

When `title` and `description` are both empty, those two fields are filled. The filename title written by `tv init`, such as `01-Intro-01 (8:01)`, counts as an empty title. The first AI title is copied into `title` once. After `title` has real words, later drafts leave it alone and write `title_ai`. When `description` already has text, it stays put and the draft is written to `description_ai`. A blank `tags` field is filled. Tags that are already set stay put, and the draft is written to `tags_ai`. After a successful draft, `ai_caption_sha256` stores the hash of `captions/<same-path>.txt`. A later run skips an entry that already has its AI fields, its tags, and a matching hash unless you pass `--force`. If the transcript hash changed, the AI fields are drafted again without `--force`. A finished draft with no stored hash is adopted: `--apply` writes the current hash and leaves the text alone. A draft that is llama-cli wreckage, such as `Loading model...` or the chat banner, is treated as unfinished and is drafted again without `--force`. `--force` is still the way to replace a draft after a hint, model, or prompt change.

`bin/install-macos.sh` downloads that GGUF straight into `~/models`. `llama-cli -hf ggml-org/Qwen3-4B-GGUF:Q4_K_M` stores the same file in the Hugging Face cache at `~/.cache/huggingface` and does not copy it. A link works too:

```bash
ln -sfn ~/.cache/huggingface/hub/models--ggml-org--Qwen3-4B-GGUF/snapshots/*/Qwen3-4B-Q4_K_M.gguf \
  ~/models/Qwen3-4B-Q4_K_M.gguf
export LLAMA_CPP_MODEL="$HOME/models/Qwen3-4B-Q4_K_M.gguf"
```

The Fall 2026 `media.env` sets `LLAMA_CPP_MODEL` to that link. A single `.gguf` in `~/models` is used when the variable is unset.

The same call by hand, with the transcript in the prompt:

```bash
llama-cli \
    -m model.gguf \
    --single-turn \
    -c 32768 \
    -n 512 \
    -p "Generate a short title, a one-paragraph
    description, and tags for this educational video.
    Return JSON only.

    Transcript:
    $(cat transcript.txt)"
```

`tv describe` uses those flags for the draft. It passes the prompt with `-f` instead of `-p`, and adds `--no-display-prompt`, `--simple-io`, and `--reasoning off`. Qwen3 otherwise spends the `-n` token budget thinking, the JSON is cut off, and the chat UI never comes back to the tool. `LLAMA` overrides the `llama-cli` binary. `LLAMA_CTX` and `LLAMA_PREDICT` override `-c` and `-n`. A single `.gguf` in `~/models` is used when `LLAMA_CPP_MODEL` is unset.

## QA

`tv qa` fetches a public JSON Feed catalog and plays each item's `url` in Chrome. The URL is used as published. The command does not build an embed link from a collection name or a logical key.

```bash
tv qa https://video.tsugi.org/watch/DJ4E/catalog.json
tv qa https://video.tsugi.org/watch/DJ4E/catalog.json --limit 1 --headed --debug
tv qa https://video.tsugi.org/watch/DJ4E/catalog.json --match DJ_01 --quick
tv qa https://video.tsugi.org/watch/DJ4E/catalog.json --report qa.json
```

Run it from any directory. A catalog `next_url` is followed until it repeats. Duplicate item URLs are reported and not played twice. An empty catalog, a catalog that does not match `--match`, or an entry with no playable URL is a failure. It is not a silent success.

The default plays about three seconds at the beginning, 25%, 50%, 75%, and five seconds before the end, then lets the last position run to the ended event. Positions that would overlap on a short video are dropped. `--quick` stops after the opening three seconds. `--full` plays each video straight through at normal speed. The per-operation `--timeout` (default 15 seconds) is how long playback may sit still before it counts as a stall. It is not a cap on the length of a `--full` video. `--quick` and `--full` cannot be combined. `--debug` turns `--verbose` on.

A missing caption is a warning, the same way `tv check` treats it. `--require-captions` makes that a failure. A caption track that the page advertises, and that then fails to load or has no cues, is a failure either way. The check does not require a cue to be on screen during a sample.

Verbose output is a timeline for the video being played:

```
[1/8] DJ_01_01
  DJ 01.01 Django for Everybody
  https://video.tsugi.org/embed/DJ4E/DJ_01_01

     0.000  Opening embed page
     0.218  HTTP 200
     0.312  Found video#video
     0.681  Metadata loaded
            Duration 453.2 seconds
            Dimensions 1280x720
            Captions en, 117 cues (0.000-452.100)
     0.714  Starting playback
     1.231  First frame presented
     4.242  Playback advanced 3.01s, 90 frames

  Cache  playlist 2 hit (age 43m) · segment 18 hit, 1 miss (95% hit, age 0s-12s, 880KB missed) · caption 1 hit (age 43m)
  PASS 19.98s
```

`--debug` adds each request, the response status, the Cloudflare cache status when the response has one, console messages, media events, and the player state when an operation times out. Query parameters that look like tokens are redacted. Cookies are not printed.

Cloudflare sends `CF-Cache-Status` on responses from the video origin. A verbose run prints each video's cache line before its result. Every run, verbose or not, prints the combined totals in the summary. `tv qa` totals playlists, segments, initialization segments, and captions, and also scripts or stylesheets when those were actually cached. `HIT`, `STALE`, `REVALIDATED`, and `UPDATING` were served from the edge. `MISS` and `EXPIRED` were fetched from the origin. `Age` is how long Cloudflare has held a hit. Byte totals come from `Content-Length` and only cover responses that sent one, so an HTTP/2 response with no length is counted in the hit or miss total and left out of the bytes. A miss is not a playback failure. The embed page is usually `DYNAMIC`, and responses that are only `DYNAMIC` or `BYPASS` are left off the line. If the header is missing, the line says so instead of calling it a miss. The same counts are stored on each video as `cache`, and totaled in `summary.cache`, when `--report` is set.

On a failure the browser stays on that video long enough to save a screenshot and a log under `qa-results/`. One video failing does not stop the rest. Ctrl-C closes the browser and prints the summary of whatever finished. Exit status is 130.

The summary is printed when the run finishes:

```
============================================================
QA SUMMARY
============================================================

Collection:       DJ4E
Videos tested:    8
Passed:           6
Warnings:         1
Failed:           1
Elapsed:          4m12s
Cache:            playlist 16 hit (age 40m-44m)
                  segment 640 hit, 12 miss (98% hit, age 0s-2h, 9.4MB missed)
                  caption 8 hit (age 40m)

WARN  DJ_03_02  Missing captions

FAIL  DJ_07_03  HTTP 404 on media segment at 75%
      https://video.tsugi.org/embed/DJ4E/DJ_07_03

============================================================
```

Exit status is 0 when every tested video passed or only warned, 1 when a video or a catalog entry failed, 2 when the catalog, the virtual environment, or Chrome could not be used.

`--report qa.json` rewrites that file after each video, so an interrupted run keeps the rows that finished. `finished_at` is empty until the run ends.

The catalog document is fetched with Python. That request sends `User-Agent: tsugi-media qa` because Cloudflare rejects urllib's default agent. The browser window is not given a different user agent.

Every request `tv qa` sends to the catalog's origin, including the catalog fetch, the embed page, HLS playlists, media segments, captions, and the view-count POST, includes:

```
X-Tsugi-Media-QA: 1
```

Requests to any other origin do not. The Tsugi Video server can use the header to keep automated QA out of view counts. The browser's user agent is left alone, and the page's own player is the thing that plays the video.

If `tv qa` says Playwright is missing, run `bin/install-qa.sh`. If it says Chrome did not launch, install Google Chrome. Do not run `playwright install`. That downloads browser engines this command is not using. A video that reaches metadata and then reports a decode error or `0x0` dimensions is a codec problem in that browser. A `HTTP 404 on media segment` is a missing file. A stall at `0.0 seconds` with no media response is the player never starting. The log next to the screenshot has the request list.

## This folder

```bash
source /Users/csev/Desktop/teach/sx64-dj/SX64-2026-Fall-Media/media.env
tv check
tv meta
```

The three week lectures already have titles, keys, sizes, and hashes. `tv meta` will offer to add `duration` and `duration_text`. Those fields are for you; Tsugi Video ignores them. Pass `--apply` when you want them written.
