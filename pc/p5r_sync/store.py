"""Snapshot history, blob storage and safe writes into the PC save folder.

Every accepted state of the save folder becomes an immutable snapshot:

    <data_dir>/blobs/<sha256>                 raw file contents (deduplicated)
    <data_dir>/snapshots/<snapshot id>/manifest.txt
    <data_dir>/backups/<timestamp>-<reason>/  copy of the save folder pre-write
    <data_dir>/meta.json                      latest / applied / conflict state

Nothing is ever deleted from the snapshot history, so a wrong-direction sync can
always be undone with ``p5r-sync restore <id>``.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
from pathlib import Path

from .manifest import (
    Entry,
    Manifest,
    ManifestError,
    parse_wire,
    scan_directory,
    validate_sha,
)

_SNAPSHOT_ID_RE = re.compile(r"^[0-9a-f]{64}$")


class StoreError(RuntimeError):
    pass


class StaleBase(StoreError):
    """The client tried to commit on top of a snapshot that is no longer latest."""

    def __init__(self, latest: str | None) -> None:
        super().__init__("stale base snapshot")
        self.latest = latest


class MissingBlobs(StoreError):
    def __init__(self, missing: list[str]) -> None:
        super().__init__("missing blobs: " + ", ".join(missing[:5]))
        self.missing = missing


class Store:
    def __init__(
        self,
        data_dir: str | os.PathLike[str],
        save_dir: str | os.PathLike[str],
        exclude: tuple[str, ...] = (),
        keep_backups: int = 20,
        delete_extras: bool = True,
    ) -> None:
        self.data_dir = Path(data_dir).expanduser()
        self.save_dir = Path(save_dir).expanduser()
        self.exclude = tuple(exclude)
        self.keep_backups = keep_backups
        self.delete_extras = delete_extras
        self.blobs_dir = self.data_dir / "blobs"
        self.snapshots_dir = self.data_dir / "snapshots"
        self.backups_dir = self.data_dir / "backups"
        self.meta_path = self.data_dir / "meta.json"
        self.lock = threading.RLock()
        for directory in (self.blobs_dir, self.snapshots_dir, self.backups_dir):
            directory.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------ meta
    def _empty_meta(self) -> dict:
        return {
            "latest": None,
            "applied": None,
            "created": 0,
            "origin": None,
            "conflict": None,
        }

    def meta(self) -> dict:
        with self.lock:
            if not self.meta_path.exists():
                return self._empty_meta()
            try:
                raw = json.loads(self.meta_path.read_text("utf-8"))
            except (OSError, ValueError) as exc:
                raise StoreError(f"cannot read {self.meta_path}: {exc}") from exc
            if not isinstance(raw, dict):
                raise StoreError(f"{self.meta_path} is not a JSON object")
            meta = self._empty_meta()
            meta.update({k: v for k, v in raw.items() if k in meta})
            return meta

    def _write_meta(self, meta: dict) -> None:
        tmp = self.meta_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(meta, indent=2) + "\n", "utf-8")
        os.replace(tmp, self.meta_path)

    def set_applied(self, snapshot_id: str | None) -> None:
        with self.lock:
            meta = self.meta()
            meta["applied"] = snapshot_id
            self._write_meta(meta)

    def set_latest(self, snapshot_id: str) -> None:
        with self.lock:
            manifest = self.load_snapshot(snapshot_id)
            meta = self.meta()
            meta.update(
                latest=snapshot_id,
                created=manifest.created,
                origin=manifest.origin,
            )
            self._write_meta(meta)

    def set_conflict(self, remote: str, local_id: str) -> None:
        with self.lock:
            meta = self.meta()
            meta["conflict"] = {
                "remote": remote,
                "local_id": local_id,
                "detected": int(time.time()),
            }
            self._write_meta(meta)

    def clear_conflict(self) -> None:
        with self.lock:
            meta = self.meta()
            meta["conflict"] = None
            self._write_meta(meta)

    # ----------------------------------------------------------------- blobs
    def blob_path(self, sha: str) -> Path:
        return self.blobs_dir / validate_sha(sha)

    def has_blob(self, sha: str) -> bool:
        return self.blob_path(sha).is_file()

    def put_blob_bytes(self, sha: str, data: bytes) -> bool:
        import hashlib

        validate_sha(sha)
        if hashlib.sha256(data).hexdigest() != sha:
            raise StoreError("blob hash mismatch")
        with self.lock:
            dest = self.blob_path(sha)
            if dest.is_file():
                return False
            tmp = self.blobs_dir / f".tmp-{os.getpid()}-{time.time_ns()}"
            tmp.write_bytes(data)
            os.replace(tmp, dest)
            return True

    def commit_blob_file(self, sha: str, tmp_path: str | os.PathLike[str]) -> bool:
        """Verify a streamed upload and move it into the blob store."""
        import hashlib

        validate_sha(sha)
        tmp_path = Path(tmp_path)
        digest = hashlib.sha256()
        size = 0
        with tmp_path.open("rb") as fh:
            while True:
                chunk = fh.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                digest.update(chunk)
        if digest.hexdigest() != sha:
            tmp_path.unlink(missing_ok=True)
            raise StoreError("blob hash mismatch")
        with self.lock:
            dest = self.blob_path(sha)
            if dest.is_file():
                tmp_path.unlink(missing_ok=True)
                return False
            os.replace(tmp_path, dest)
            return True

    def blob_size(self, sha: str) -> int:
        return self.blob_path(sha).stat().st_size

    # ------------------------------------------------------------- snapshots
    def snapshot_dir(self, snapshot_id: str) -> Path:
        if not _SNAPSHOT_ID_RE.match(snapshot_id or ""):
            raise StoreError(f"invalid snapshot id: {snapshot_id!r}")
        return self.snapshots_dir / snapshot_id

    def load_snapshot(self, snapshot_id: str) -> Manifest:
        path = self.snapshot_dir(snapshot_id) / "manifest.txt"
        try:
            manifest = parse_wire(path.read_bytes())
        except (OSError, ManifestError) as exc:
            raise StoreError(f"cannot load snapshot {snapshot_id}: {exc}") from exc
        if manifest.id != snapshot_id:
            raise StoreError(f"snapshot {snapshot_id} is corrupt (id mismatch)")
        return manifest

    def latest(self) -> Manifest | None:
        with self.lock:
            snapshot_id = self.meta()["latest"]
            if not snapshot_id:
                return None
            return self.load_snapshot(snapshot_id)

    def add_snapshot(
        self,
        manifest: Manifest,
        base: str | None = None,
        local_matches: bool = False,
        capture: bool = False,
    ) -> Manifest:
        """Store *manifest* if it applies on top of *base*.

        Raises :class:`StaleBase` when another device moved the history on, and
        :class:`MissingBlobs` when files referenced by the manifest were never
        uploaded.
        """
        with self.lock:
            meta = self.meta()
            latest = meta["latest"]
            base = base or None
            if latest != base:
                raise StaleBase(latest)

            if capture:
                self._capture_local_blobs(manifest)

            missing = sorted(
                {e.sha256 for e in manifest.entries if not self.has_blob(e.sha256)}
            )
            if missing:
                raise MissingBlobs(missing)

            snapshot_id = manifest.id
            directory = self.snapshot_dir(snapshot_id)
            directory.mkdir(parents=True, exist_ok=True)
            target = directory / "manifest.txt"
            if not target.exists():
                tmp = directory / "manifest.txt.tmp"
                tmp.write_bytes(manifest.to_wire())
                os.replace(tmp, target)

            meta.update(
                latest=snapshot_id,
                created=manifest.created,
                origin=manifest.origin,
            )
            if local_matches:
                meta["applied"] = snapshot_id
            self._write_meta(meta)
            return manifest

    def _capture_local_blobs(self, manifest: Manifest) -> None:
        """Copy files referenced by a manifest taken from the save folder."""
        import hashlib

        for entry in manifest.entries:
            if self.has_blob(entry.sha256):
                continue
            source = self.save_dir / entry.path
            try:
                data = source.read_bytes()
            except OSError as exc:
                raise StoreError(f"cannot read {entry.path}: {exc}") from exc
            if hashlib.sha256(data).hexdigest() != entry.sha256:
                raise StoreError(f"{entry.path} changed while snapshotting")
            self.put_blob_bytes(entry.sha256, data)

    def list_snapshots(self) -> list[dict]:
        result: list[dict] = []
        if not self.snapshots_dir.is_dir():
            return result
        for directory in self.snapshots_dir.iterdir():
            if not directory.is_dir() or not _SNAPSHOT_ID_RE.match(directory.name):
                continue
            try:
                manifest = self.load_snapshot(directory.name)
            except StoreError:
                continue
            result.append(
                {
                    "id": manifest.id,
                    "created": manifest.created,
                    "origin": manifest.origin,
                    "files": len(manifest.entries),
                    "bytes": manifest.total_size,
                }
            )
        result.sort(key=lambda item: item["created"], reverse=True)
        return result

    # ----------------------------------------------------------- local saves
    def scan_local(self) -> tuple[list[Entry], int]:
        return scan_directory(self.save_dir, self.exclude)

    def backup(self, reason: str = "sync") -> Path | None:
        """Copy the current save folder aside before it is modified."""
        with self.lock:
            if not self.save_dir.is_dir():
                return None
            files = [p for p in self.save_dir.rglob("*") if p.is_file()]
            if not files:
                return None
            stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime())
            dest = self.backups_dir / f"{stamp}-{reason}"
            suffix = 1
            while dest.exists():
                dest = self.backups_dir / f"{stamp}-{reason}-{suffix}"
                suffix += 1
            for source in files:
                target = dest / source.relative_to(self.save_dir)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
            self._prune_backups()
            return dest

    def _prune_backups(self) -> None:
        backups = sorted(
            (p for p in self.backups_dir.iterdir() if p.is_dir()),
            key=lambda p: p.stat().st_mtime,
        )
        for old in backups[: max(0, len(backups) - self.keep_backups)]:
            shutil.rmtree(old, ignore_errors=True)

    def apply(self, manifest: Manifest, keep_latest: bool = True) -> None:
        """Make the PC save folder exactly match *manifest*."""
        with self.lock:
            missing = [e.sha256 for e in manifest.entries if not self.has_blob(e.sha256)]
            if missing:
                raise MissingBlobs(sorted(set(missing)))

            self.save_dir.mkdir(parents=True, exist_ok=True)
            self.backup("apply")

            for entry in manifest.entries:
                target = self.save_dir / entry.path
                target.parent.mkdir(parents=True, exist_ok=True)
                tmp = target.with_name(target.name + ".p5rsync-tmp")
                shutil.copyfile(self.blob_path(entry.sha256), tmp)
                os.replace(tmp, target)

            if self.delete_extras:
                self._delete_extras({e.path for e in manifest.entries})

            meta = self.meta()
            meta["applied"] = manifest.id
            if keep_latest:
                meta["latest"] = manifest.id
                meta["created"] = manifest.created
                meta["origin"] = manifest.origin
            self._write_meta(meta)

    def _delete_extras(self, keep: set[str]) -> None:
        for path in sorted(self.save_dir.rglob("*"), reverse=True):
            if path.is_dir() and not path.is_symlink():
                try:
                    path.rmdir()
                except OSError:
                    pass
                continue
            if path.is_symlink():
                path.unlink(missing_ok=True)
                continue
            if path.is_file():
                rel = path.relative_to(self.save_dir).as_posix()
                if rel not in keep:
                    path.unlink(missing_ok=True)

    # ------------------------------------------------------------ maintenance
    def gc(self) -> int:
        """Delete blobs that no snapshot references. Returns bytes reclaimed."""
        with self.lock:
            referenced: set[str] = set()
            for info in self.list_snapshots():
                referenced.update(e.sha256 for e in self.load_snapshot(info["id"]).entries)
            freed = 0
            for blob in self.blobs_dir.iterdir():
                if blob.is_file() and blob.name not in referenced:
                    freed += blob.stat().st_size
                    blob.unlink(missing_ok=True)
            for directory in self.snapshots_dir.iterdir():
                if directory.is_dir() and directory.name not in {
                    info["id"] for info in self.list_snapshots()
                }:
                    shutil.rmtree(directory, ignore_errors=True)
            return freed
