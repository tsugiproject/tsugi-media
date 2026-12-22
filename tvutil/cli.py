"""Command line for one Tsugi Video folder."""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

from tvutil.captions import plan, transcribe
from tvutil.describe import describe, plan as describe_plan
from tvutil.catalog import (
    add_missing,
    apply_meta,
    check_folder,
    check_summary_lines,
    open_folder,
    problems,
    save,
    videos_in,
)
from tvutil.collection import CollectionError, bootstrap_collection
from tvutil.yamlio import YamlError

ANSI_COLOR = re.compile(r"\x1b\[[0-9;]*m")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tv",
        description=(
            "tv with no parameters starts the media management tool.\n"
            "\n"
            "You can also run batch processes with the tv command as follows:"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    new = sub.add_parser("new", help="Create a collection folder with media.env and media.yaml")
    new.add_argument("path", help="Folder to create, or an existing folder that has no media.env yet")

    check = sub.add_parser("check", help="Look for catalog and media problems before upload")
    _folder_arg(check)
    check.add_argument("--hashes", action="store_true", help="Also recompute sha256. Slow on long lectures.")

    init = sub.add_parser("init", help="Add media.yaml entries for videos the file does not name")
    _folder_arg(init)
    init.add_argument("--apply", action="store_true", help="Write media.yaml. The default is a dry run.")
    init.add_argument("--hint", default=None, help="Set course_hint, passed to Whisper as prompt context.")

    meta = sub.add_parser(
        "meta",
        help="Refresh size, sha256, duration, container_creation, added_at, and a blank logical_key",
    )
    _folder_arg(meta)
    meta.add_argument("--apply", action="store_true", help="Write media.yaml. The default is a dry run.")
    meta.add_argument("--all", action="store_true", help="Re-hash every file, even when the size matches.")
    meta.add_argument("--only", action="append", default=[], metavar="PATH", help="Only this video. Repeatable.")

    captions = sub.add_parser(
        "captions",
        help="Transcribe into captions/. Again when the media file size has changed",
    )
    _folder_arg(captions)
    captions.add_argument("--apply", action="store_true", help="Run Whisper and record caption_media_size, caption_at, and caption_by. The default lists what it would do.")
    captions.add_argument("--force", action="store_true", help="Replace a captions file that already exists.")
    captions.add_argument("--only", action="append", default=[], metavar="PATH", help="Only this video. Repeatable.")

    draft = sub.add_parser("describe", help="Draft a title, description, and tags from the caption transcript")
    _folder_arg(draft)
    draft.add_argument("--apply", action="store_true", help="Write media.yaml. Adopts a caption hash for a finished draft, or runs llama-cli. The default only lists transcripts.")
    draft.add_argument("--force", action="store_true", help="Replace title_ai, description_ai, and tags_ai when they are already set.")
    draft.add_argument("--only", action="append", default=[], metavar="PATH", help="Only this video. Repeatable.")
    draft.add_argument("--model", default=None, help="GGUF model file (default: $LLAMA_MODEL, or the only .gguf in ~/models).")

    every = sub.add_parser("all", help="Run init, meta, captions, and describe")
    _folder_arg(every)
    every.add_argument(
        "--apply",
        action="store_true",
        help="Write media.yaml, transcribe, and draft titles. The default is a dry run.",
    )

    qa = sub.add_parser("qa", help="Play a published catalog in a browser")
    qa.add_argument("catalog", help="URL of a public catalog.json")
    qa.add_argument("--verbose", action="store_true", help="Print timings as each video plays")
    qa.add_argument("--debug", action="store_true", help="Also print network, console, and media events")
    qa.add_argument("--headed", action="store_true", help="Show the browser window")
    pace = qa.add_mutually_exclusive_group()
    pace.add_argument("--quick", action="store_true", help="Play about three seconds from the start")
    pace.add_argument("--full", action="store_true", help="Play each video from start to end")
    qa.add_argument("--limit", type=_positive_int, default=None, help="Stop after this many videos")
    qa.add_argument("--match", default=None, help="Only videos whose URL or title contains this text")
    qa.add_argument(
        "--require-captions",
        action="store_true",
        help="Fail a video that has no captions. The default is a warning",
    )
    qa.add_argument("--report", metavar="FILE", default=None, help="Write a JSON report, updating it as videos finish")
    qa.add_argument(
        "--timeout",
        type=_positive_float,
        default=15,
        help="Seconds to wait for one operation (default 15). A full video is not limited to this",
    )
    qa.add_argument(
        "--artifacts",
        default="qa-results",
        help="Directory for screenshots and logs after a failure (default: qa-results)",
    )

    sub.add_parser("help", help="Show this help")
    return parser


def help_text() -> str:
    """The same text printed by tv help, without terminal color codes."""
    return ANSI_COLOR.sub("", help_text_colored())


def help_text_colored() -> str:
    """tv help with the same ANSI colors a terminal would show."""
    previous = os.environ.get("PYTHON_COLORS")
    os.environ["PYTHON_COLORS"] = "1"
    try:
        return build_parser().format_help()
    finally:
        if previous is None:
            os.environ.pop("PYTHON_COLORS", None)
        else:
            os.environ["PYTHON_COLORS"] = previous


def command_help() -> str:
    """The command list from tv help, starting at the positional arguments."""
    return _from_commands(help_text())


def command_help_colored() -> str:
    """The colored command list from tv help, starting at the positional arguments."""
    return _from_commands(help_text_colored())


def _from_commands(text: str) -> str:
    plain = ANSI_COLOR.sub("", text)
    marker = "positional arguments:"
    index = plain.find(marker)
    if index < 0:
        return text
    # Color codes can sit in front of the heading, so find the marker in the
    # plain text and then walk the original until that same heading starts.
    colored_at = text.find(marker)
    if colored_at >= 0:
        return text[colored_at:]
    return text[index:]


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if not argv:
        return _start_media_tool()
    parser = build_parser()
    if argv[0] in ("-h", "--help", "help"):
        parser.print_help()
        return 0

    args = parser.parse_args(argv)
    if args.cmd == "help":
        parser.print_help()
        return 0
    if args.cmd == "qa":
        from tvutil.qa import main as qa_main

        return qa_main(args)
    if args.cmd == "new":
        return _new_collection(args.path)
    try:
        folder = open_folder(_collection(args.folder))
    except YamlError as exc:
        print(f"media.yaml: {exc}", file=sys.stderr)
        return 1

    if args.cmd == "check":
        return _check(folder, hashes=args.hashes)
    if args.cmd == "init":
        return _write(folder, add_missing(folder, hint=args.hint), apply=args.apply)
    if args.cmd == "meta":
        if not folder.exists:
            print("No media.yaml here. Run tv init --apply first.", file=sys.stderr)
            return 1
        return _write(folder, apply_meta(folder, only=args.only, everything=args.all), apply=args.apply)
    if args.cmd == "captions":
        rows = plan(folder, only=args.only, force=args.force)
        if not args.apply:
            if not rows:
                print("No videos.")
                return 0
            for rel, state in rows:
                print(f"{state}  {rel}")
            print("\nDry run. Pass --apply to transcribe.")
            return 0
        failures, wrote = transcribe(folder, only=args.only, force=args.force)
        if wrote:
            save(folder)
            print(f"Wrote {folder.yaml_path}")
        return 1 if failures else 0
    if args.cmd == "describe":
        if not folder.exists:
            print("No media.yaml here. Run tv init --apply first.", file=sys.stderr)
            return 1
        rows = describe_plan(folder, only=args.only, force=args.force)
        if not args.apply:
            if not rows:
                print("No videos.")
                return 0
            for rel, state in rows:
                print(f"{state}  {rel}")
            print("\nDry run. Pass --apply to draft titles and descriptions.")
            return 0
        failures, wrote = describe(
            folder,
            only=args.only,
            force=args.force,
            model=args.model,
            timeout=int(os.environ.get("LLAMA_TIMEOUT", "600")),
        )
        if wrote:
            save(folder)
            print(f"Wrote {folder.yaml_path}")
        return 1 if failures else 0
    if args.cmd == "all":
        return _all(folder, apply=args.apply)
    parser.error(f"unknown command {args.cmd}")
    return 2


def _positive_int(value: str) -> int:
    try:
        number = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be a positive integer") from exc
    if number < 1:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return number


def _positive_float(value: str) -> float:
    try:
        number = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be greater than 0") from exc
    if number <= 0:
        raise argparse.ArgumentTypeError("must be greater than 0")
    return number


def _new_collection(path: str) -> int:
    target = Path(path).expanduser()
    yaml_existed = (target / "media.yaml").is_file()
    try:
        root = bootstrap_collection(target)
    except CollectionError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(root)
    print("Wrote media.env")
    if yaml_existed:
        print("Kept existing media.yaml")
    else:
        print("Wrote media.yaml")
    print("Next: source ./media.env")
    print("Then: tv-media")
    print("Or drop videos in and run tv init --apply")
    return 0


def _folder_arg(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "folder",
        nargs="?",
        default=None,
        help="Folder that holds the videos and media.yaml (default: $MEDIA_ROOT, or the current directory)",
    )


def _collection(folder: str | None) -> Path:
    """A path on the command line wins. Otherwise use the folder from media.env."""
    if folder:
        return Path(folder)
    root = os.environ.get("MEDIA_ROOT", "").strip()
    if root:
        return Path(root)
    return Path(".")


def _check(folder, *, hashes: bool) -> int:
    print(folder.path)
    disk = len(videos_in(folder.path))
    named = len(folder.entries)
    label = "media.yaml" if folder.exists else "no media.yaml yet"
    print(f"{label}: {named} entries, {disk} videos in the folder")
    findings = check_folder(folder, hashes=hashes)
    for item in findings:
        print(f"{item.kind:10} {item.rel}")
        print(f"           {item.detail}")
    for line in check_summary_lines(folder, findings):
        print(line)
    if not findings:
        print("In step.")
        return 0
    bad = problems(findings)
    if not bad:
        print("Catalog matches the files. Captions and AI drafts are warnings.")
        return 0
    print(f"{len(bad)} problem{'s' if len(bad) != 1 else ''}.")
    for line in _advice(bad):
        print(line)
    return 1


def _advice(bad: list) -> list[str]:
    """The command or edit that clears each kind of check failure."""
    kinds = {item.kind for item in bad}
    lines: list[str] = []
    if "new" in kinds:
        lines.append("Run tv init, then tv init --apply.")
    hash_mismatch = any(item.kind == "sha256" and not item.detail.endswith("is blank") for item in bad)
    needs_meta = "size" in kinds or any(item.kind == "sha256" for item in bad)
    if hash_mismatch:
        lines.append("Run tv meta --all, then tv meta --all --apply.")
    elif needs_meta:
        lines.append("Run tv meta, then tv meta --apply.")
    if "missing" in kinds:
        lines.append("Put the missing file back, or delete its entry from media.yaml.")
    if "key" in kinds:
        lines.append("Fix logical_key. It must be unique and use only letters, numbers, and ._-.")
    if "collection" in kinds:
        lines.append("Remove collection from the entry. Tsugi Video uses the collection selected on Upload.")
    if "unsafe" in kinds:
        lines.append("Fix the path in media.yaml so it stays inside this folder.")
    if "bad" in kinds:
        lines.append("Fix the entry in media.yaml. It has to be a mapping.")
    if "media" in kinds:
        lines.append("Replace a file that is not a video. A JPEG or other still renamed to .mov will fail on Tsugi Video.")
    if "caption" in kinds:
        lines.append("Fix the caption file. A .vtt must start with WEBVTT. A .srt must start with a cue number and a comma timestamp.")
    return lines


def _all(folder, *, apply: bool) -> int:
    """Init, then meta, then captions, then describe.

    A dry run lists every step. --apply writes the catalog, transcribes videos
    that have no captions or whose media file changed size since the caption
    was made, and drafts titles from transcripts that are ready.
    """
    init_notes = add_missing(folder, hint=None)
    meta_notes = apply_meta(folder, only=[], everything=False)
    caption_rows = plan(folder, only=[], force=False)
    draft_rows = describe_plan(folder, only=[], force=False)
    if not init_notes and not meta_notes and not caption_rows and not draft_rows:
        print("No videos.")
        return 0

    yaml_changing = [
        line for line in init_notes + meta_notes if line.startswith(("add ", "meta ", "course_hint"))
    ]
    need_captions = any(state.startswith("transcribe") for _rel, state in caption_rows)
    need_drafts = any(state.startswith(("draft ", "adopt ")) for _rel, state in draft_rows)

    if not apply:
        print("init")
        for line in init_notes:
            print(line)
        print("\nmeta")
        for line in meta_notes:
            print(line)
        print("\ncaptions")
        for rel, state in caption_rows:
            print(f"{state}  {rel}")
        print("\ndescribe")
        for rel, state in draft_rows:
            print(f"{state}  {rel}")
        if not yaml_changing and not need_captions and not need_drafts:
            print("\nNothing to change.")
            return 0
        print("\nDry run. Pass --apply to write media.yaml, transcribe, and draft titles.")
        return 0

    print("init")
    for line in init_notes:
        print(line)
    print("\nmeta")
    for line in meta_notes:
        print(line)
    if not yaml_changing and not need_captions and not need_drafts:
        print("\nNothing to change.")
        return 0
    if yaml_changing:
        save(folder)
        print(f"\nWrote {folder.yaml_path}")
    failures = 0
    if need_captions:
        print("\ncaptions")
        caption_failures, wrote_captions = transcribe(folder, only=[], force=False)
        failures += caption_failures
        if wrote_captions:
            save(folder)
            print(f"Wrote {folder.yaml_path}")
        draft_rows = describe_plan(folder, only=[], force=False)
        need_drafts = any(state.startswith(("draft ", "adopt ")) for _rel, state in draft_rows)
    if need_drafts:
        print("\ndescribe")
        draft_failures, wrote = describe(
            folder,
            only=[],
            force=False,
            model=None,
            timeout=int(os.environ.get("LLAMA_TIMEOUT", "600")),
        )
        failures += draft_failures
        if wrote:
            save(folder)
            print(f"Wrote {folder.yaml_path}")
    return 1 if failures else 0


def _start_media_tool() -> int:
    """Open the desktop window. Re-exec the GUI launcher so PySide6 and tvapp are found."""
    root = Path(__file__).resolve().parent.parent
    launcher = root / "bin" / "tv-media"
    if launcher.is_file():
        os.execv(str(launcher), [str(launcher)])
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    try:
        from tvapp.app import main as app_main
    except ImportError as exc:
        print("PySide6 is not installed. From this repo:", file=sys.stderr)
        print("  bin/install-app.sh", file=sys.stderr)
        print("  .venv/bin/python -m tvapp", file=sys.stderr)
        print(str(exc), file=sys.stderr)
        return 1
    return app_main([])


def _write(folder, notes: list[str], *, apply: bool) -> int:
    for line in notes:
        print(line)
    changing = [line for line in notes if line.startswith(("add ", "meta ", "course_hint"))]
    if not changing:
        print("Nothing to change.")
        return 0
    if not apply:
        print("Dry run. Pass --apply to write media.yaml.")
        return 0
    save(folder)
    print(f"Wrote {folder.yaml_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
