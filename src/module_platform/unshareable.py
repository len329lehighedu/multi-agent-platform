"""Files that must not be put into a shared repository: keys, unresolved merges, and what GitHub will not take.

A key that was pushed once has to be replaced even when the commit is removed again, so it is stopped before the commit.
"""

from __future__ import annotations

import re
from fnmatch import fnmatch
from pathlib import Path

SECRET = "looks like a secret"
MARKERS = "has unresolved conflict markers"
TOO_LARGE = "is larger than the 100 MB GitHub accepts"

NAMES = (".env", ".env.*", "*.env", "*.pem", "*.key", "*.p12", "*.pfx", "*.keystore", "id_rsa*", "id_dsa*", "id_ecdsa*", "id_ed25519*", ".netrc", "_netrc",
         ".pgpass", ".git-credentials", "credentials.json", "service-account*.json", "secrets.json", "secrets.toml", "secrets.y*ml")
HARMLESS = ("*.example", "*.sample", "*.template", "*.pub")
CONTENT = re.compile(rb"sk-ant-[\w-]|sk-proj-[\w-]{20}|\bsk-[A-Za-z0-9]{40}|\bgh[pousr]_[A-Za-z0-9]{30}|github_pat_\w{30}|\bAKIA[0-9A-Z]{16}\b"
                     rb"|\bAIza[\w-]{35}|\bxox[abprs]-[\w-]{10}|-----BEGIN [A-Z ]*PRIVATE KEY")
MARKER = re.compile(rb"^<{7} .*?^={7}\r?$.*?^>{7} ", re.M | re.S)
MAX_BYTES = 100 * 1024 * 1024
CHUNK, OVERLAP = 8 * 1024 * 1024, 256


def reason(module: Path, path: str) -> str | None:
    """Why this file of the module cannot be shared, or None."""
    name, file = Path(path).name.lower(), Path(module) / path
    if any(fnmatch(name, pattern) for pattern in NAMES) and not any(fnmatch(name, pattern) for pattern in HARMLESS) and file.exists():
        return SECRET
    if file.is_symlink() or not file.is_file():
        return None  # a deleted file, or a link (git stores where it points, not what is there)
    if file.stat().st_size > MAX_BYTES:
        return TOO_LARGE
    tail = b""
    with file.open("rb") as handle:
        while chunk := handle.read(CHUNK):
            if CONTENT.search(tail + chunk):
                return SECRET
            if MARKER.search(tail + chunk):
                return MARKERS
            tail = chunk[-OVERLAP:]
    return None
