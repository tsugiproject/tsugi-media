# tsugi-media

Tools for one folder that you upload into [Tsugi Video](https://github.com/csev/tsugi-video): the videos, `media.yaml` beside them, and optional captions. There is no course site, no `lessons.json`, no YouTube, and no Kaltura.

`media-util` (`~/htdocs/media-util`) stays the toolchain for a full course: lessons, playlists, and hosting ids. Use this repo when the folder itself is the collection.

`tv qa` is separate from that folder. It opens a published catalog in Google Chrome and reports which videos actually play. It does not read `MEDIA_ROOT`, `media.env`, or `media.yaml`.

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

Browser QA is optional and stays out of that install:

```bash
bin/install-qa.sh
```

Re-run it whenever you like. It creates `~/.tsugi-media/qa-venv`, installs the Python Playwright package from `requirements-qa.txt`, and leaves that environment in place when it is already there. It does not download Playwright's browsers. `tv qa` uses the Google Chrome already installed on the machine, which is what exercises H.264 and AAC the way a student browser does. `tv qa` switches to that virtual environment on its own. The other commands do not import Playwright and keep working if this step was skipped.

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
| `tv qa URL` | Play each video in a published JSON catalog. No local folder. |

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
[1/8] DJ_01_01  2026-12-15 21:43:12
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

On a failure the browser stays on that video long enough to save a screenshot, a log, the page HTML, and a JSON diagnostic file under `qa-results/`. The JSON is written from a snapshot taken before the page is closed, so the cancellations from tearing the browser down are not what the file describes. One video failing does not stop the rest. Ctrl-C closes the browser and prints the summary of whatever finished. Exit status is 130.

A failed video looks like this. A pass stays on one line.

```
[15/97] DJ_03_04  2026-12-15 21:43:12
  FAIL 15.12s  Timed out opening embed page
  HTTP errors: 0
  Network failures: 0
  Outstanding requests: 1
    15.01s GET /embed/DJ4E/DJ_03_04 (awaiting headers)
  Browser errors: 0
  Cloudflare challenge: not detected
  qa-results/DJ_03_04.png
  qa-results/DJ_03_04.json
  qa-results/DJ_03_04.html
```

`awaiting headers` means the request was sent and nothing came back. `downloading` means the response headers arrived and the body was still in flight. A request that reached `complete` finished downloading. HTTP status, `CF-Ray`, `CF-Cache-Status`, `cf-mitigated`, `Age`, `Server`, and `Retry-After` are recorded when the response sent them. Aborts from a seek, or from closing the page, are counted as expected cancellations and are not listed as network failures. A Cloudflare challenge is reported when a response carries `cf-mitigated`, or when the page title or HTML is a challenge interstitial. The page script policy blocks Cloudflare's analytics beacon, `static.cloudflareinsights.com/beacon.min.js`. That block is expected, and it is left out of the network-failure and console-error counts.

The JSON file has the failure, the phase it happened in, the browser and video state, console errors, uncaught exceptions, hls.js errors when the page exposes them, and the request history for that video. The HTML file is the document at the time of the failure. Cookies, authorization headers, the QA header, and query parameters that look like tokens are left out. Collecting this is best-effort and bounded. It does not change a pass into a fail, and it does not replace the original failure message.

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
DIAGNOSTICS
============================================================

Failures by phase:        open 1
HTTP errors:              404 1
Network failures:         none
Cloudflare challenges:    0
Outstanding at failure:   0
JavaScript exceptions:    0
Browser console errors:   0
Requests:                 820 (3.25/s, peak 12 in 1s, 40 in 10s)
Cloudflare data centers:  EWR 800
Slowest requests:
  4.20s 404 GET /media/segment.ts cf-ray=abcd-EWR (DJ_07_03)
Summary:                  qa-results/summary.json

============================================================
```

`qa-results/summary.json` is rewritten as the run goes, including after Ctrl-C. It has the same counts, the cache totals, and one row per video that finished, pass or fail. The per-video JSON files are only written for failures. The summary's request rate is requests per second over the whole run, and the peaks are the busiest one-second and ten-second stretches. The data-center codes are the suffix of `CF-Ray`.

Exit status is 0 when every tested video passed or only warned, 1 when a video or a catalog entry failed, 2 when the catalog, the virtual environment, or Chrome could not be used.

`--report qa.json` rewrites that file after each video, so an interrupted run keeps the rows that finished. `finished_at` is empty until the run ends.

The catalog document is fetched with Python. That request sends `User-Agent: tsugi-media qa` because Cloudflare rejects urllib's default agent. The browser window is not given a different user agent.

Every request `tv qa` sends to the catalog's origin, including the catalog fetch, the embed page, HLS playlists, media segments, captions, and the view-count POST, includes:

```
X-Tsugi-Media-QA: 1
```

Requests to any other origin do not. The Tsugi Video server can use the header to keep automated QA out of view counts. The browser's user agent is left alone, and the page's own player is the thing that plays the video.

If `tv qa` says Playwright is missing, run `bin/install-qa.sh`. If it says Chrome did not launch, install Google Chrome. Do not run `playwright install`. That downloads browser engines this command is not using. A video that reaches metadata and then reports a decode error or `0x0` dimensions is a codec problem in that browser. A `HTTP 404 on media segment` is a missing file. A stall at `0.0 seconds` with no media response is the player never starting. The log next to the screenshot is the timeline. The JSON file next to it is the request history.

## This folder

```bash
source /Users/csev/Desktop/teach/sx64-dj/SX64-2026-Fall-Media/media.env
tv check
tv meta
```

The three week lectures already have titles, keys, sizes, and hashes. `tv meta` will offer to add `duration` and `duration_text`. Those fields are for you; Tsugi Video ignores them. Pass `--apply` when you want them written.
