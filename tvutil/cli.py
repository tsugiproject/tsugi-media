"""Command line for one Tsugi Video folder."""

from __future__ import annotations

import argparse
import os
import re
import sys
import time
from pathlib import Path

from tvutil.cleanup import ollama_settings
from tvutil.describe import describe as run_describe, plan as describe_plan
from tvutil.ready import describe_unavailable, ollama_unavailable, ollama_unconfigured, whisper_unavailable
from tvutil.sources import (
    SOURCE_NAMES,
    adopt_captions,
    adopt_plan,
    caption_status,
    adopt_whisper_hashes,
    generate_ollama,
    generate_whisper,
    ollama_plan,
    whisper_plan,
)
from tvutil.catalog import (
    add_missing,
    apply_meta,
    check_folder,
    check_summary_lines,
    format_elapsed,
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

    kaltura = sub.add_parser(
        "kaltura",
        help="Download Kaltura captions into caption-sources/kaltura/",
    )
    _folder_arg(kaltura)
    kaltura.add_argument("--apply", action="store_true", help="Write kaltura_id, download captions, and store the raw hash. The default lists the matches.")
    kaltura.add_argument("--force", action="store_true", help="Download again even when the raw Kaltura hash is unchanged.")
    kaltura.add_argument("--only", action="append", default=[], metavar="PATH", help="Only this video. Repeatable.")

    upload = sub.add_parser(
        "kaltura-upload",
        help="Clone videos with no kaltura_id into ../{collection}-kaltura-upload/ for one Kaltura upload",
    )
    _folder_arg(upload)
    upload.add_argument("--apply", action="store_true", help="Write the APFS clones. The default lists the files.")

    replace = sub.add_parser(
        "replace",
        help="Re-apply caption replacements to the current captions/",
    )
    _folder_arg(replace)
    replace.add_argument("--apply", action="store_true", help="Rewrite captions/. The default lists the files that would change.")
    replace.add_argument("--only", action="append", default=[], metavar="PATH", help="Only this video. Repeatable.")

    segment = sub.add_parser(
        "segment",
        help="Repair caption segmentation in the current captions/",
    )
    _folder_arg(segment)
    segment.add_argument("--apply", action="store_true", help="Rewrite captions/. The default lists the files that would change.")
    segment.add_argument("--only", action="append", default=[], metavar="PATH", help="Only this video. Repeatable.")

    captions = sub.add_parser(
        "captions",
        help="Generate caption sources, adopt published captions, or show caption status",
    )
    caption_sub = captions.add_subparsers(dest="caption_op", required=False)

    whisper = caption_sub.add_parser("whisper", help="Transcribe into caption-sources/whisper/")
    _folder_arg(whisper)
    whisper.add_argument("--apply", action="store_true", help="Run Whisper. The default lists what it would do.")
    whisper.add_argument("--force", action="store_true", help="Replace Whisper sources that already exist.")
    whisper.add_argument("--only", action="append", default=[], metavar="PATH", help="Only this video. Repeatable.")

    ollama = caption_sub.add_parser("ollama", help="Clean Whisper sources into caption-sources/ollama/")
    _folder_arg(ollama)
    ollama.add_argument("--apply", action="store_true", help="Run Ollama cleanup. The default lists what it would do.")
    ollama.add_argument("--force", action="store_true", help="Replace Ollama sources that already exist.")
    ollama.add_argument("--only", action="append", default=[], metavar="PATH", help="Only this video. Repeatable.")

    adopt = caption_sub.add_parser("adopt", help="Publish captions/ from the chosen caption source")
    _folder_arg(adopt)
    adopt.add_argument("--apply", action="store_true", help="Write captions/ and caption metadata. The default lists what it would do.")
    adopt.add_argument("--force", action="store_true", help="Replace published captions even when the adopted source hash still matches.")
    adopt.add_argument("--source", choices=SOURCE_NAMES, default=None, help="Use only this source. The default follows caption_precedence.")
    adopt.add_argument("--only", action="append", default=[], metavar="PATH", help="Only this video. Repeatable.")

    status = caption_sub.add_parser("status", help="Count caption sources and published captions")
    _folder_arg(status)

    describe_cmd = sub.add_parser(
        "describe",
        help="Draft AI title, description, and tags from captions/",
    )
    _folder_arg(describe_cmd)
    describe_cmd.add_argument("--apply", action="store_true", help="Write the drafts. The default lists what it would do.")
    describe_cmd.add_argument(
        "--force",
        action="store_true",
        help="Draft again even when the AI fields already match the caption transcript.",
    )
    describe_cmd.add_argument("--only", action="append", default=[], metavar="PATH", help="Only this video. Repeatable.")

    every = sub.add_parser("all", help="Run init, meta, caption generation, adopt, and drafts")
    _folder_arg(every)
    every.add_argument(
        "--apply",
        action="store_true",
        help="Write media.yaml, generate sources, adopt missing captions, and draft titles. The default is a dry run.",
    )
    every.add_argument(
        "--force",
        action="store_true",
        help="Rebuild Whisper and Ollama sources, republish captions, and draft again.",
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
    if args.cmd == "captions" and not args.caption_op:
        try:
            parser.parse_args(["captions", "--help"])
        except SystemExit as exc:
            return int(exc.code or 0)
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
    if args.cmd == "kaltura":
        return _kaltura(folder, apply=args.apply, force=args.force, only=args.only)
    if args.cmd == "kaltura-upload":
        return _kaltura_upload(folder, apply=args.apply)
    if args.cmd == "replace":
        return _replace(folder, apply=args.apply, only=args.only)
    if args.cmd == "segment":
        return _segment(folder, apply=args.apply, only=args.only)
    if args.cmd == "captions":
        return _captions(folder, args)
    if args.cmd == "describe":
        return _describe(folder, apply=args.apply, force=args.force, only=args.only)
    if args.cmd == "all":
        return _all(folder, apply=args.apply, force=args.force)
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


def _need_drafts(rows: list[tuple[str, str]]) -> bool:
    return any(state.startswith(("draft ", "adopt ")) for _rel, state in rows)


def _all_need_whisper(folder, whisper_rows: list[tuple[str, str]]) -> bool:
    """tv all generates Whisper sources only when published captions are missing or stale."""
    from tvutil.captions import stored_caption_size
    from tvutil.sources import published_exists

    planned = {rel: state for rel, state in whisper_rows}
    for rel, state in planned.items():
        if not state.startswith("transcribe"):
            continue
        path = folder.path / rel
        if not path.is_file():
            return True
        if not published_exists(folder.path, rel):
            return True
        stored = stored_caption_size(folder, rel)
        if stored is not None and stored != path.stat().st_size:
            return True
    return False


def _print_caption_plan(caption_rows: list[tuple[str, str]], draft_rows: list[tuple[str, str]]) -> None:
    for rel, state in caption_rows:
        print(f"{state}  {rel}")
    for rel, state in draft_rows:
        if state.startswith(("draft ", "adopt ", "have ")):
            print(f"{state}  {rel}")


def _draft_ready(folder, *, only: list[str], force: bool, model: str | None) -> tuple[int, int]:
    """Draft AI text for transcripts that are ready. Returns (failures, written)."""
    rows = describe_plan(folder, only=only, force=force)
    if not force and not _need_drafts(rows):
        return 0, 0
    try:
        return run_describe(
            folder,
            only=only,
            force=force,
            model=model,
            timeout=int(os.environ.get("LLAMA_TIMEOUT", "600")),
        )
    except SystemExit as exc:
        print(str(exc).strip() or "describe stopped", file=sys.stderr)
        return 1, 0


def _replace(folder, *, apply: bool, only: list[str]) -> int:
    from tvutil.captions import reapply_replacements

    if not folder.exists:
        print("No media.yaml here. Run tv init --apply first.", file=sys.stderr)
        return 1
    try:
        return reapply_replacements(folder, apply=apply, only=only)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1


def _segment(folder, *, apply: bool, only: list[str]) -> int:
    from tvutil.segment import resegment_captions

    if not folder.exists:
        print("No media.yaml here. Run tv init --apply first.", file=sys.stderr)
        return 1
    try:
        return resegment_captions(folder, apply=apply, only=only)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1


def _kaltura_upload(folder, *, apply: bool) -> int:
    from tvutil.kaltura_upload import UploadError, stage_uploads

    if not folder.exists:
        print("No media.yaml here. Run tv init --apply first.", file=sys.stderr)
        return 1
    try:
        return stage_uploads(folder, apply=apply)
    except (UploadError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


def _kaltura(folder, *, apply: bool, force: bool, only: list[str]) -> int:
    from tvutil.kaltura import KalturaClient, KalturaError, collection_kaltura, pull

    if not folder.exists:
        print("No media.yaml here. Run tv init --apply first.", file=sys.stderr)
        return 1
    try:
        partner, service, _playlist = collection_kaltura(folder)
        client = KalturaClient(partner, service)
        code, wrote = pull(folder, client, apply=apply, force=force, only=only)
        if apply and wrote:
            save(folder)
            print(f"Wrote {folder.yaml_path}")
        return code
    except KalturaError as exc:
        print(str(exc), file=sys.stderr)
        return 1


def _captions(folder, args) -> int:
    if args.caption_op == "status":
        return caption_status(folder)
    if args.caption_op == "whisper":
        return _caption_whisper(folder, apply=args.apply, force=args.force, only=args.only)
    if args.caption_op == "ollama":
        return _caption_ollama(folder, apply=args.apply, force=args.force, only=args.only)
    if args.caption_op == "adopt":
        return _caption_adopt(
            folder,
            apply=args.apply,
            force=args.force,
            only=args.only,
            source=args.source,
        )
    print(f"unknown captions command {args.caption_op}", file=sys.stderr)
    return 2


def _blocked(reason: str | None) -> int | None:
    if not reason:
        return None
    print(reason, file=sys.stderr)
    return 1


def _caption_whisper(folder, *, apply: bool, force: bool, only: list[str]) -> int:
    rows = whisper_plan(folder, only=only, force=force)
    if any(state.startswith("transcribe") for _rel, state in rows):
        blocked = _blocked(whisper_unavailable())
        if blocked:
            return blocked
    if not apply:
        if not rows:
            print("No videos.")
            return 0
        for rel, state in rows:
            print(f"{state}  {rel}")
        print("\nDry run. Pass --apply to write caption-sources/whisper/.")
        return 0
    started = time.monotonic()
    try:
        failures, wrote = generate_whisper(folder, only=only, force=force)
    except SystemExit as exc:
        print(str(exc), file=sys.stderr)
        return 1
    if wrote:
        save(folder)
        print(f"Wrote {folder.yaml_path}")
    print(f"time  total {format_elapsed(time.monotonic() - started)}")
    return 1 if failures else 0


def _caption_ollama(folder, *, apply: bool, force: bool, only: list[str]) -> int:
    rows = ollama_plan(folder, only=only, force=force)
    blocked = _blocked(ollama_unconfigured())
    if blocked:
        return blocked
    if any(state.startswith("clean ") for _rel, state in rows):
        blocked = _blocked(ollama_unavailable(folder.path))
        if blocked:
            return blocked
    if not apply:
        if not rows:
            print("No videos.")
            return 0
        for rel, state in rows:
            print(f"{state}  {rel}")
        print("\nDry run. Pass --apply to write caption-sources/ollama/.")
        return 0
    started = time.monotonic()
    try:
        failures, wrote = generate_ollama(folder, only=only, force=force)
    except SystemExit as exc:
        print(str(exc), file=sys.stderr)
        return 1
    if wrote:
        save(folder)
        print(f"Wrote {folder.yaml_path}")
    print(f"time  total {format_elapsed(time.monotonic() - started)}")
    return 1 if failures else 0


def _caption_adopt(folder, *, apply: bool, force: bool, only: list[str], source: str | None) -> int:
    try:
        code, wrote = adopt_captions(folder, apply=apply, only=only, force=force, source=source)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    if apply and wrote:
        save(folder)
        print(f"Wrote {folder.yaml_path}")
    return code


def _describe(folder, *, apply: bool, force: bool, only: list[str]) -> int:
    """Draft AI text from the published captions. Dry run unless --apply."""
    if not folder.exists:
        print("No media.yaml here. Run tv init --apply first.", file=sys.stderr)
        return 1
    rows = describe_plan(folder, only=only, force=force)
    if any(state.startswith("draft ") for _rel, state in rows):
        blocked = _blocked(describe_unavailable())
        if blocked:
            return blocked
    if not apply:
        if not rows:
            print("No videos.")
            return 0
        for rel, state in rows:
            print(f"{state}  {rel}")
        if not _need_drafts(rows):
            print("\nNothing to draft.")
            return 0
        print("\nDry run. Pass --apply to draft AI title, description, and tags from captions/.")
        return 0
    started = time.monotonic()
    try:
        failures, wrote = run_describe(
            folder,
            only=only,
            force=force,
            model=None,
            timeout=int(os.environ.get("LLAMA_TIMEOUT", "600")),
        )
    except SystemExit as exc:
        print(str(exc), file=sys.stderr)
        return 1
    if wrote:
        save(folder)
        print(f"Wrote {folder.yaml_path}")
    print(f"time  total {format_elapsed(time.monotonic() - started)}")
    return 1 if failures else 0


def _all(folder, *, apply: bool, force: bool = False) -> int:
    """Init, then meta, then caption sources, adopt, and drafts.

    A dry run lists every step. --apply writes the catalog, generates missing
    Whisper and optional Ollama sources, adopts missing published captions,
    and drafts titles from transcripts that are ready. --force rebuilds those
    sources, republishes captions, and drafts again.
    """
    init_notes = add_missing(folder, hint=None)
    meta_notes = apply_meta(folder, only=[], everything=False)
    whisper_rows = whisper_plan(folder, only=[], force=force)
    planned_ollama = ollama_plan(folder, only=[], force=force)
    ollama_configured = ollama_settings() is not None
    ollama_rows = planned_ollama if ollama_configured else []
    ollama_skip = ""
    whisper_will_run = force and any(state.startswith("transcribe") for _rel, state in whisper_rows)
    if not ollama_configured and (
        whisper_will_run
        or any(state.startswith(("clean ", "adopt hash")) for _rel, state in planned_ollama)
    ):
        ollama_skip = "OLLAMA_MODEL is unset. Set it in media.env to run tv captions ollama."
    adopt_rows = adopt_plan(folder, only=[], force=force, source=None)
    draft_rows = describe_plan(folder, only=[], force=force)
    if (
        not init_notes
        and not meta_notes
        and not whisper_rows
        and not ollama_rows
        and not adopt_rows
        and not draft_rows
    ):
        print("No videos.")
        return 0

    yaml_changing = [
        line for line in init_notes + meta_notes if line.startswith(("add ", "meta ", "course_hint"))
    ]
    need_whisper = (
        force and any(state.startswith("transcribe") for _rel, state in whisper_rows)
    ) or _all_need_whisper(folder, whisper_rows)
    need_whisper_hash = any(state.startswith("adopt hash") for _rel, state in whisper_rows)
    need_ollama = any(state.startswith(("clean ", "adopt hash")) for _rel, state in ollama_rows)
    if ollama_configured and need_whisper:
        need_ollama = True
    need_adopt = any(state.startswith(("adopt ", "replace ")) for _rel, state in adopt_rows)
    need_drafts = _need_drafts(draft_rows)
    if need_whisper:
        blocked = _blocked(whisper_unavailable())
        if blocked:
            return blocked
    if need_ollama and (
        force or any(state.startswith("clean ") for _rel, state in ollama_rows)
    ):
        blocked = _blocked(ollama_unavailable(folder.path))
        if blocked:
            return blocked
    if any(state.startswith("draft ") for _rel, state in draft_rows):
        blocked = _blocked(describe_unavailable())
        if blocked:
            return blocked

    if not apply:
        print("init")
        for line in init_notes:
            print(line)
        print("\nmeta")
        for line in meta_notes:
            print(line)
        print("\nwhisper")
        for rel, state in whisper_rows:
            if need_whisper or not state.startswith("transcribe"):
                print(f"{state}  {rel}")
            else:
                print(f"keep published captions  {rel}")
        if ollama_rows or ollama_skip:
            print("\nollama")
            if ollama_skip:
                print(f"skipped  {ollama_skip}")
            for rel, state in ollama_rows:
                if force and state.startswith("missing caption-sources/whisper"):
                    print(f"clean after whisper -> caption-sources/ollama/  {rel}")
                else:
                    print(f"{state}  {rel}")
        print("\nadopt")
        for rel, state in adopt_rows:
            print(f"{state}  {rel}")
        print("\ndrafts")
        for rel, state in draft_rows:
            if state.startswith(("draft ", "adopt ", "have ")):
                print(f"{state}  {rel}")
        if (
            not yaml_changing
            and not need_whisper
            and not need_whisper_hash
            and not need_ollama
            and not need_adopt
            and not need_drafts
        ):
            print("\nNothing to change.")
            return 0
        print("\nDry run. Pass --apply to write media.yaml, generate captions, adopt, and draft titles.")
        return 0

    print("init")
    for line in init_notes:
        print(line)
    print("\nmeta")
    for line in meta_notes:
        print(line)
    if (
        not yaml_changing
        and not need_whisper
        and not need_whisper_hash
        and not need_ollama
        and not need_adopt
        and not need_drafts
    ):
        print("\nNothing to change.")
        return 0
    if yaml_changing:
        save(folder)
        print(f"\nWrote {folder.yaml_path}")
    failures = 0
    yaml_wrote = False
    if need_whisper:
        print("\nwhisper")
        try:
            caption_failures, whisper_wrote = generate_whisper(folder, only=[], force=force)
        except SystemExit as exc:
            print(str(exc).strip() or "whisper stopped", file=sys.stderr)
            return 1
        failures += caption_failures
        yaml_wrote = yaml_wrote or whisper_wrote
    elif need_whisper_hash:
        print("\nwhisper")
        yaml_wrote = adopt_whisper_hashes(folder, only=[]) or yaml_wrote
    if ollama_skip:
        print("\nollama")
        print(f"skipped  {ollama_skip}")
    if ollama_configured:
        planned_ollama = ollama_plan(folder, only=[], force=force)
        need_ollama = any(
            state.startswith(("clean ", "adopt hash")) for _rel, state in planned_ollama
        )
    if need_ollama:
        print("\nollama")
        try:
            ollama_failures, ollama_wrote = generate_ollama(folder, only=[], force=force)
        except SystemExit as exc:
            print(str(exc).strip() or "ollama stopped", file=sys.stderr)
            return 1
        failures += ollama_failures
        yaml_wrote = yaml_wrote or ollama_wrote
    if yaml_wrote:
        save(folder)
        print(f"Wrote {folder.yaml_path}")
    if need_adopt or need_whisper or need_ollama or force:
        print("\nadopt")
        adopt_code, wrote_captions = adopt_captions(
            folder, apply=True, only=[], force=force, source=None
        )
        failures += adopt_code
        if wrote_captions:
            save(folder)
            print(f"Wrote {folder.yaml_path}")
    if need_drafts or need_adopt or force:
        draft_failures, wrote = _draft_ready(folder, only=[], force=force, model=None)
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
