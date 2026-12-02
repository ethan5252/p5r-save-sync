"""Line-oriented save manifest, shared with the Switch client.

The format is deliberately plain ASCII so the C client can produce and consume
it without a JSON parser. A manifest describes one complete state of the save
folder (every file, its size and SHA-256):

    p5rsync 1
    created 1764678000
    origin pc
    count 2
    <sha256> <size> DATA01/DATA.DAT
    <sha256> <size> SYSTEM/SYSTEM.DAT

``created`` is the newest mtime of the files (for a snapshot taken from a real
save folder) or the commit time (for a snapshot created by the server).  The
snapshot id is the SHA-256 of the entry lines only, so two devices that hold
the same files compute the same id regardless of timestamps.
"""

from __future__ import annotations

import fnmatch
import hashlib
import os
import re
from dataclasses import dataclass
from pathlib import Path

PROTOCOL_VERSION = 1
HEADER = f"p5rsync {PROTOCOL_VERSION}"

MAX_FILES = 256
MAX_FILE_SIZE = 32 * 1024 * 1024
MAX_TOTAL_SIZE = 256 * 1024 * 1024
MAX_PATH_LEN = 240
MAX_MANIFEST_BYTES = 1024 * 1024

_SHA_RE = re.compile(r"^[0-9a-f]{64}$")
_PATH_RE = re.compile(r"^[^\\\x00-\x1f\x7f]{1,%d}$" % MAX_PATH_LEN)


class ManifestError(ValueError):
    """Raised when a manifest is malformed or unsafe."""


@dataclass(frozen=True)
class Entry:
    path: str  # relative, '/'-separated, e.g. "DATA01/DATA.DAT"
    size: int
    sha256: str
    mtime: int = 0

    def line(self) -> str:
        return f"{self.sha256} {self.size} {self.path}"


@dataclass(frozen=True)
class Manifest:
    origin: str
    created: int
    entries: tuple[Entry, ...]

    @property
    def id(self) -> str:
        return manifest_id(self.entries)

    @property
    def total_size(self) -> int:
        return sum(e.size for e in self.entries)

    def entry_map(self) -> dict[str, Entry]:
        return {e.path: e for e in self.entries}

    def to_wire(self) -> bytes:
        lines = [
            HEADER,
            f"created {int(self.created)}",
            f"origin {self.origin}",
            f"count {len(self.entries)}",
        ]
        lines.extend(e.line() for e in self.entries)
        return ("\n".join(lines) + "\n").encode("utf-8")


def validate_relpath(path: str) -> str:
    """Reject anything that could escape the save folder or confuse parsers."""
    if not isinstance(path, str) or not _PATH_RE.match(path):
        raise ManifestError(f"invalid path: {path!r}")
    if path.startswith("/") or path.endswith("/") or "//" in path:
        raise ManifestError(f"invalid path: {path!r}")
    for part in path.split("/"):
        if part in ("", ".", ".."):
            raise ManifestError(f"invalid path: {path!r}")
    return path


def validate_sha(sha: str) -> str:
    if not isinstance(sha, str) or not _SHA_RE.match(sha):
        raise ManifestError(f"invalid sha256: {sha!r}")
    return sha


def is_excluded(relpath: str, patterns: tuple[str, ...] | list[str]) -> bool:
    name = relpath.rsplit("/", 1)[-1]
    for pattern in patterns:
        if fnmatch.fnmatch(name, pattern) or fnmatch.fnmatch(relpath, pattern):
            return True
    return False


def _hash_file_stable(path: Path) -> tuple[str, int]:
    """Hash a file, retrying once if it changes while being read."""
    for attempt in range(3):
        before = path.stat()
        digest = hashlib.sha256()
        with path.open("rb") as fh:
            while True:
                chunk = fh.read(1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
        try:
            after = path.stat()
        except OSError:
            break
        if (
            before.st_size == after.st_size
            and before.st_mtime_ns == after.st_mtime_ns
            and before.st_ino == after.st_ino
        ):
            return digest.hexdigest(), after.st_size
    raise ManifestError(f"{path} keeps changing while being read")


def scan_directory(
    root: str | os.PathLike[str], exclude: tuple[str, ...] | list[str] = ()
) -> tuple[list[Entry], int]:
    """Return (entries, newest_mtime) for every regular file under *root*."""
    root = Path(root)
    if not root.is_dir():
        raise ManifestError(f"not a folder: {root}")

    entries: list[Entry] = []
    total = 0
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames.sort()
        filenames.sort()
        # Never descend into symlinked directories.
        dirnames[:] = [
            d for d in dirnames if not (Path(dirpath) / d).is_symlink()
        ]
        for name in filenames:
            full = Path(dirpath) / name
            if full.is_symlink() or not full.is_file():
                continue
            rel = full.relative_to(root).as_posix()
            if is_excluded(rel, exclude):
                continue
            size = full.stat().st_size
            if size > MAX_FILE_SIZE:
                raise ManifestError(f"{rel} is larger than {MAX_FILE_SIZE} bytes")
            total += size
            if total > MAX_TOTAL_SIZE:
                raise ManifestError(f"save folder is larger than {MAX_TOTAL_SIZE} bytes")
            sha, size = _hash_file_stable(full)
            entries.append(
                Entry(rel, size, sha, int(full.stat().st_mtime))
            )
            if len(entries) > MAX_FILES:
                raise ManifestError(f"more than {MAX_FILES} files in save folder")

    entries.sort(key=lambda e: e.path)
    newest = max((e.mtime for e in entries), default=0)
    return entries, newest


def manifest_id(entries: tuple[Entry, ...] | list[Entry]) -> str:
    digest = hashlib.sha256()
    for entry in sorted(entries, key=lambda e: e.path):
        digest.update((entry.line() + "\n").encode("utf-8"))
    return digest.hexdigest()


def parse_wire(data: bytes) -> Manifest:
    """Parse and validate a manifest received over the wire."""
    if len(data) > MAX_MANIFEST_BYTES:
        raise ManifestError("manifest too large")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ManifestError("manifest is not valid UTF-8") from exc
    if not text.endswith("\n"):
        raise ManifestError("manifest must end with a newline")
    lines = text[:-1].split("\n")
    if not lines or lines[0] != HEADER:
        raise ManifestError("unsupported manifest header")

    created = 0
    origin = ""
    count: int | None = None
    index = 1
    while index < len(lines):
        key, _, value = lines[index].partition(" ")
        if key == "created":
            try:
                created = int(value)
            except ValueError as exc:
                raise ManifestError("invalid created timestamp") from exc
        elif key == "origin":
            origin = value.strip()
        elif key == "count":
            try:
                count = int(value)
            except ValueError as exc:
                raise ManifestError("invalid count") from exc
        else:
            break
        index += 1

    if not origin or len(origin) > 16:
        raise ManifestError("invalid origin")

    entries: list[Entry] = []
    seen: set[str] = set()
    for line in lines[index:]:
        parts = line.split(" ", 2)
        if len(parts) != 3:
            raise ManifestError(f"malformed entry: {line!r}")
        sha, size_text, path = parts
        validate_sha(sha)
        validate_relpath(path)
        try:
            size = int(size_text)
        except ValueError as exc:
            raise ManifestError(f"invalid size for {path}") from exc
        if not 0 <= size <= MAX_FILE_SIZE:
            raise ManifestError(f"invalid size for {path}")
        if path in seen:
            raise ManifestError(f"duplicate path: {path}")
        seen.add(path)
        entries.append(Entry(path, size, sha))

    if count is not None and count != len(entries):
        raise ManifestError(f"count says {count}, found {len(entries)} entries")
    if len(entries) > MAX_FILES:
        raise ManifestError("too many entries")
    if sum(e.size for e in entries) > MAX_TOTAL_SIZE:
        raise ManifestError("manifest describes too much data")

    entries.sort(key=lambda e: e.path)
    return Manifest(origin=origin, created=created, entries=tuple(entries))
