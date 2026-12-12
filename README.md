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

`collection` is left out of `media.yaml`. Tsugi Video uses the collection you selected on the Upload page.

## Setup

On macOS, from this repo:

```bash
bin/install-macos.sh
```

Re-run it whenever you like. It installs `ffmpeg`, `whisper-cpp`, and `llama.cpp` with Homebrew when those commands are missing, downloads `~/models/ggml-medium.bin` and `~/models/Qwen3-4B-Q4_K_M.gguf` when those files are missing, and links `tv` into `~/bin`. Python 3.9+ has to already be on `PATH`. `check`, `init`, and `meta` use only the standard library. `ffprobe` fills in duration.

`WHISPER_MODEL` or `MODEL` overrides the Whisper model. `WHISPER` overrides `whisper-cli`. `LLAMA_MODEL` overrides the Qwen file. A single `.gguf` in `~/models` is used when `LLAMA_MODEL` is unset.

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
| `tv meta` | Show size, sha256, and duration that differ from the files, and a blank logical_key. A matching size is not re-hashed. |
| `tv meta --apply` | Write that metadata. Titles, tags, descriptions, and every other field stay put. A logical_key that is already set is not replaced. |
| `tv meta --all --apply` | Re-hash every file. |
| `tv captions` | List videos that still need `captions/<same-path>.vtt`. |
| `tv captions --apply` | Transcribe those with whisper-cli. |
| `tv captions --apply --only 2026-11-16-Week12.m4v` | One file. |
| `tv captions --apply --force` | Replace captions that already exist. |
| `tv describe` | List videos whose caption transcript can draft a title and description. |
| `tv describe --apply` | Run `llama-cli`. Fill a blank title and description, or store a draft in `title_ai` and `description_ai`. |
| `tv describe --apply --only 2026-11-16-Week12.m4v` | One file. |
| `tv describe --apply --force` | Replace `title_ai`, `description_ai`, and `tags_ai` when they are already set. |
| `tv all` | Run init, meta, captions, and describe. Dry run. |
| `tv all --apply` | Write the catalog, transcribe videos that have no captions, and draft titles. |

`init` builds `logical_key` the same way Tsugi Video does when the key is blank: drop the suffix, turn every other non-letter and non-number into `_`. `lesson-01/hello.mp4` becomes `lesson_01_hello`. Change the key in `media.yaml` when you want a shorter public id such as `DJF26_12`.

## Captions and cleanup

Finished WebVTT goes to `captions/` with the same folders and file name as the video. Tsugi Video reads that file and does not transcribe again. `.srt` and `.txt` are written next to it.

Vocabulary is one term per line. Replacement rules are `incorrect => correct`. Tabs are an error. The files live in `whisper/` (or next to `media.yaml`) and their names contain `whisper-vocabulary` or `whisper-replacements`. `course_hint` is first in the Whisper prompt. Terms that would overflow the prompt are dropped from the end.

## Titles and descriptions

Keep a lecture to about **30 minutes or less** when you want `tv describe` to draft a title and description. The context window is 8,192 tokens and has to hold the transcript plus the reply. Around 35 minutes of talking, at the pace of these lectures, the JSON starts getting cut off. Whisper itself will still transcribe a longer recording.

`tv describe --apply` reads `captions/<same-path>.txt` and runs `llama-cli` from llama.cpp on a GGUF file. The model is asked for JSON with a short title, a one-paragraph description, and comma-separated tags. Each tag has to be at least 3 characters. The title keeps the duration already stored on the entry, as in `Owned rows (7:54)`. Course `extra_tags` from `media.yaml` are appended, without duplicates.

When `title` and `description` are both empty, those two fields are filled. When either one already has text, both are left alone and the draft is written to `title_ai` and `description_ai`. A blank `tags` field is filled. Tags that are already set stay put, and the draft is written to `tags_ai`. A later run skips an entry that already has its AI fields and its tags unless you pass `--force`.

`bin/install-macos.sh` downloads that GGUF straight into `~/models`. `llama-cli -hf ggml-org/Qwen3-4B-GGUF:Q4_K_M` stores the same file in the Hugging Face cache at `~/.cache/huggingface` and does not copy it. A link works too:

```bash
ln -sfn ~/.cache/huggingface/hub/models--ggml-org--Qwen3-4B-GGUF/snapshots/*/Qwen3-4B-Q4_K_M.gguf \
  ~/models/Qwen3-4B-Q4_K_M.gguf
export LLAMA_MODEL="$HOME/models/Qwen3-4B-Q4_K_M.gguf"
```

The Fall 2026 `media.env` sets `LLAMA_MODEL` to that link. A single `.gguf` in `~/models` is used when the variable is unset.

The same call by hand, with the transcript in the prompt:

```bash
llama-cli \
    -m model.gguf \
    --single-turn \
    -c 8192 \
    -n 512 \
    -p "Generate a short title, a one-paragraph
    description, and tags for this educational video.
    Return JSON only.

    Transcript:
    $(cat transcript.txt)"
```

`tv describe` uses those flags. It passes the prompt with `-f` instead of `-p`, and adds `--no-display-prompt`, `--simple-io`, and `--reasoning off`. Qwen3 otherwise spends the `-n` token budget thinking, the JSON is cut off, and the chat UI never comes back to the tool. `LLAMA` overrides the `llama-cli` binary. `LLAMA_CTX` and `LLAMA_PREDICT` override `-c` and `-n`. A single `.gguf` in `~/models` is used when `LLAMA_MODEL` is unset.

## This folder

```bash
source /Users/csev/Desktop/teach/sx64-dj/SX64-2026-Fall-Media/media.env
tv check
tv meta
```

The three week lectures already have titles, keys, sizes, and hashes. `tv meta` will offer to add `duration` and `duration_text`. Those fields are for you; Tsugi Video ignores them. Pass `--apply` when you want them written.
