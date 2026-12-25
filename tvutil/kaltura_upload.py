"""Stage videos that still have no kaltura_id for one Kaltura upload.

The folder is disposable. Names are the collection plus the path
flattened with the same rules as logical_key, so a nested path can sit
in one upload batch. Files are APFS clones, not copies.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from tvutil.catalog import Folder, entry_map, logical_key_from_path, text_of, videos_in
from tvutil.yamlio import YamlError

UPLOAD_DIR = "kaltura-upload"


class UploadError(RuntimeError):
    pass


def collection_label(folder: Folder) -> str:
    """Flatten media.yaml collection the same way logical_key flattens a path."""
    name = text_of(folder.doc.get("collection"))
    if not name:
        raise UploadError("media.yaml has no collection name")
    label = re.sub(r"[^A-Za-z0-9]", "_", name).strip("_")
    if not label:
        raise UploadError(f"collection {name} cannot be a file name prefix")
    return label


def upload_name(rel: str, collection: str) -> str:
    """Prefix the collection, then flatten the path like logical_key, keeping the suffix."""
    suffix = Path(rel).suffix
    return f"{collection}_{logical_key_from_path(rel)}{suffix}"


def pending_uploads(folder: Folder) -> list[tuple[str, str]]:
    """Return (collection path, upload file name) for videos with no kaltura_id."""
    pending: list[tuple[str, str]] = []
    seen: dict[str, str] = {}
    collection = collection_label(folder)
    for rel in videos_in(folder.path):
        if _has_kaltura_id(folder, rel):
            continue
        name = upload_name(rel, collection)
        previous = seen.get(name)
        if previous is not None:
            raise UploadError(f"{rel} and {previous} both flatten to {name}")
        seen[name] = rel
        pending.append((rel, name))
    return pending


def stage_uploads(folder: Folder, *, apply: bool) -> int:
    pending = pending_uploads(folder)
    dest_dir = folder.path / UPLOAD_DIR
    print(folder.path)
    if not pending:
        print("No videos without a kaltura_id.")
        if apply and dest_dir.is_dir():
            _clear_upload_dir(dest_dir)
            print(f"Cleared {UPLOAD_DIR}/")
        return 0

    for rel, name in pending:
        print(f"{'clone' if apply else 'would clone'}  {rel}")
        print(f"       {UPLOAD_DIR}/{name}")

    if not apply:
        print(f"{len(pending)} video{'s' if len(pending) != 1 else ''} ready for Kaltura upload.")
        print("Dry run. Pass --apply to clone them into kaltura-upload/.")
        return 0

    dest_dir.mkdir(parents=True, exist_ok=True)
    wanted = {name for _rel, name in pending}
    for rel, name in pending:
        dest = dest_dir / name
        if dest.exists():
            dest.unlink()
        clone_file(folder.path / rel, dest)
        print(f"wrote  {UPLOAD_DIR}/{name}")
    for leftover in sorted(dest_dir.iterdir()):
        if leftover.name not in wanted:
            if leftover.is_file() or leftover.is_symlink():
                leftover.unlink()
            print(f"removed  {UPLOAD_DIR}/{leftover.name}")
    print(f"{len(pending)} cloned into {UPLOAD_DIR}/. The folder can be deleted after upload.")
    return 0


def clone_file(source: Path, dest: Path) -> None:
    """APFS clone. Refuse a full copy if the volume cannot clone."""
    result = subprocess.run(
        ["cp", "-c", str(source), str(dest)],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip() or "cp -c failed"
        raise UploadError(f"APFS clone failed for {source.name}: {detail}")


def _has_kaltura_id(folder: Folder, rel: str) -> bool:
    raw = folder.entries.get(rel)
    if raw is None:
        return False
    try:
        entry = entry_map(raw, rel)
    except YamlError:
        return False
    return bool(text_of(entry.get("kaltura_id")))


def _clear_upload_dir(dest_dir: Path) -> None:
    for leftover in dest_dir.iterdir():
        if leftover.is_file() or leftover.is_symlink():
            leftover.unlink()
