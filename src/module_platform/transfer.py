"""Moving modules in and out of the platform: upload a folder or a .zip, download a .zip.

Uploads are untrusted: every path is checked (no absolute paths, no `..`, no hidden or cache
folders), sizes are capped, and nothing is executed while importing. Downloads unpack as one
`<Name>/` folder that runs with `python3 flask_app.py` (see its command.txt).
"""

from __future__ import annotations

import io
import re
import unicodedata
import zipfile
from pathlib import Path, PurePosixPath
from urllib.parse import quote

from .workspaces import SKIPPED_DIRS, module_files

MAX_UPLOAD_BYTES = 50 * 1024 * 1024
MAX_UPLOAD_FILES = 3000
SKIPPED_FILES = {".DS_Store", "Thumbs.db"}
SKIPPED_TOP = {"logs", "__MACOSX"}


def _clean(path: str) -> str | None:
    """A safe relative POSIX path inside the module, or None to skip the entry."""
    path = path.replace("\\", "/").lstrip("/")
    parts = PurePosixPath(path).parts
    if not parts or any(p in ("", ".", "..") for p in parts) or ":" in parts[0]:
        raise ValueError(f"unsafe path in upload: {path}")
    if any(p.startswith(".") or p in SKIPPED_DIRS for p in parts) or parts[-1] in SKIPPED_FILES:
        return None
    return "/".join(parts)


def _strip_top(entries: dict[str, bytes]) -> tuple[dict[str, bytes], str | None]:
    """A folder upload or a zip usually wraps everything in one top folder: drop it and report its name."""
    tops = {path.split("/", 1)[0] for path in entries}
    if len(tops) == 1 and all("/" in path for path in entries):
        top = tops.pop()
        return {path.split("/", 1)[1]: data for path, data in entries.items()}, top
    return entries, None


def read_upload(files: list[tuple[str, bytes]]) -> tuple[dict[str, bytes], str | None]:
    """Uploaded files (relative path, content) or a single .zip -> ({path: bytes}, suggested name)."""
    if len(files) == 1 and files[0][0].lower().endswith(".zip"):
        name, data = files[0]
        entries = _read_zip(data)
        suggested = Path(name).stem
    else:
        entries, suggested = {}, None
        for path, data in files:
            clean = _clean(path)
            if clean is not None:
                entries[clean] = data
    entries, top = _strip_top(entries)
    entries = {path: data for path, data in entries.items() if path.split("/", 1)[0] not in SKIPPED_TOP}
    if not entries:
        raise ValueError("the upload has no module files")
    if len(entries) > MAX_UPLOAD_FILES:
        raise ValueError(f"the upload has more than {MAX_UPLOAD_FILES} files")
    if sum(len(data) for data in entries.values()) > MAX_UPLOAD_BYTES:
        raise ValueError("the upload is larger than 50 MB")
    return entries, top or suggested


def _read_zip(data: bytes) -> dict[str, bytes]:
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as error:
        raise ValueError("the file is not a valid .zip") from error
    entries, total = {}, 0
    for info in archive.infolist():
        if info.is_dir():
            continue
        total += info.file_size
        if total > MAX_UPLOAD_BYTES:  # checked before reading, so a zip bomb never inflates
            raise ValueError("the upload is larger than 50 MB")
        clean = _clean(info.filename)
        if clean is not None:
            entries[clean] = archive.read(info)
    return entries


def write_module(module: Path, entries: dict[str, bytes]) -> int:
    module = Path(module)
    for path, data in entries.items():
        target = module / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    return len(entries)


def zip_module(module: Path, name: str, extra: dict[str, str] | None = None) -> bytes:
    """The module as `<name>/...` in a zip, without hidden folders, environments or caches.

    `extra` adds generated files (such as command.txt) without writing them into the module."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for item in module_files(module):
            archive.write(Path(module) / item["path"], f"{name}/{item['path']}")
        for path, text in (extra or {}).items():
            archive.writestr(f"{name}/{path}", text)
    return buffer.getvalue()


def attachment(project_name: str, stem: str) -> str:
    """The Content-Disposition of a download: a plain ASCII name for old clients and the project's own name for the rest.

    A header is Latin-1 at most, so a raw name with other letters in it made every download of such a project fail."""
    own = re.sub(r"\W+", "_", unicodedata.normalize("NFC", project_name)).strip("_")
    extra = "" if own.isascii() else f"; filename*=UTF-8''{quote(own)}.zip"
    return f'attachment; filename="{stem}.zip"{extra}'
