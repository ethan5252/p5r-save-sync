"""Sync decisions: when to pull, when to push, and what counts as a conflict.

The rule is deliberately conservative. A side only overwrites the other when it
knows the other side has no unsynced edits; anything ambiguous becomes a
conflict that is reported instead of silently resolved. Because every snapshot
is kept, no choice is destructive.
"""

from __future__ import annotations

import threading
import time

from .config import Config
from .discover import game_running
from .manifest import Entry, Manifest, manifest_id, scan_directory
from .store import MissingBlobs, StaleBase, Store

ORIGIN_PC = "pc"


class SyncError(RuntimeError):
    pass


class SyncService:
    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self.store = Store(
            cfg.data_path,
            cfg.save_path,
            tuple(cfg.exclude),
            delete_extras=cfg.delete_extras,
        )
        self.lock = threading.RLock()

    # ------------------------------------------------------------- local state
    def _scan(self) -> tuple[list[Entry], int, str | None]:
        entries, created = scan_directory(self.cfg.save_path, self.cfg.exclude)
        return entries, created, (manifest_id(entries) if entries else None)

    def local_manifest(self) -> Manifest:
        entries, created, _ = self._scan()
        if not entries:
            raise SyncError("the PC save folder is empty")
        return Manifest(ORIGIN_PC, created, tuple(entries))

    def ensure_baseline(self) -> str | None:
        """Adopt the current PC saves as the first snapshot if none exists."""
        with self.store.lock:
            if self.store.meta()["latest"]:
                return None
            entries, created, _ = self._scan()
            if not entries:
                return None
            manifest = Manifest(ORIGIN_PC, created, tuple(entries))
            self.store.add_snapshot(
                manifest, base=None, local_matches=True, capture=True
            )
            return manifest.id

    # -------------------------------------------------------------- decisions
    def tick(self) -> str:
        """One reconcile pass. Safe to call repeatedly; returns an event name."""
        if game_running():
            return "game-running"
        with self.store.lock:
            if self.store.meta()["latest"] is None:
                return "baseline" if self.ensure_baseline() else "no-saves"

            entries, created, local_id = self._scan()
            if not entries:
                return "no-saves"

            meta = self.store.meta()
            if local_id == meta["applied"]:
                if meta["latest"] != meta["applied"]:
                    return self.apply_snapshot(meta["latest"])
                return "in-sync"

            if local_id == meta["latest"]:
                self.store.set_applied(local_id)
                return "in-sync"

            # The PC save folder changed since the last apply: the PC wins
            # locally, and the local state becomes a new snapshot.
            pending_remote = meta["latest"] if meta["latest"] != meta["applied"] else None
            if pending_remote:
                self.store.set_conflict(remote=pending_remote, local_id=local_id)

            manifest = Manifest(ORIGIN_PC, created, tuple(entries))
            self.store.add_snapshot(
                manifest, base=meta["latest"], local_matches=True, capture=True
            )
            return "pushed"

    def apply_snapshot(self, snapshot_id: str, force: bool = False) -> str:
        with self.store.lock:
            manifest = self.store.load_snapshot(snapshot_id)
            meta = self.store.meta()
            entries, _, local_id = self._scan()

            if local_id == manifest.id:
                self.store.set_applied(manifest.id)
                if meta["latest"] != manifest.id:
                    self.store.set_latest(manifest.id)
                return "in-sync"

            if not force and local_id and local_id != meta["applied"]:
                self.store.set_conflict(remote=manifest.id, local_id=local_id)
                return "conflict"

            self.store.apply(manifest)
            return "applied"

    def notify_remote(self, snapshot_id: str) -> str:
        if game_running():
            return "deferred"
        return self.apply_snapshot(snapshot_id)

    # ---------------------------------------------------------------- actions
    def _guard_game(self) -> None:
        if game_running():
            raise SyncError(
                "Persona 5 Royal is running - close it before changing save files"
            )

    def push_local(self) -> str:
        self._guard_game()
        with self.store.lock:
            manifest = self.local_manifest()
            self.store.add_snapshot(
                manifest,
                base=self.store.meta()["latest"],
                local_matches=True,
                capture=True,
            )
            return manifest.id

    def pull(self, snapshot_id: str | None = None, force: bool = True) -> str:
        self._guard_game()
        with self.store.lock:
            if snapshot_id:
                target = snapshot_id
            else:
                target = self.store.meta()["latest"]
            if not target:
                raise SyncError("the server has no snapshot yet")
            return self.apply_snapshot(target, force=force)

    def restore(self, snapshot_id: str) -> str:
        return self.pull(snapshot_id, force=True)

    def resolve(self, keep: str) -> str:
        if keep not in ("pc", "switch"):
            raise SyncError("keep must be 'pc' or 'switch'")
        with self.store.lock:
            meta = self.store.meta()
            conflict = meta["conflict"]
            if keep == "pc":
                self.store.clear_conflict()
                return self.push_local()
            if not conflict:
                raise SyncError("there is no conflict to resolve")
            self._guard_game()
            snapshot_id = conflict["remote"]
            self.store.apply(self.store.load_snapshot(snapshot_id))
            self.store.clear_conflict()
            return snapshot_id

    # ----------------------------------------------------------------- status
    def status(self) -> dict:
        with self.store.lock:
            meta = self.store.meta()
            latest = self.store.load_snapshot(meta["latest"]) if meta["latest"] else None

            local_files = 0
            local_bytes = 0
            local_created = 0
            local_id = None
            if self.cfg.save_path.is_dir():
                entries, local_created, local_id = self._scan()
                local_files = len(entries)
                local_bytes = sum(e.size for e in entries)

            return {
                "save_dir": str(self.cfg.save_path),
                "data_dir": str(self.cfg.data_path),
                "bind": self.cfg.bind,
                "port": self.cfg.port,
                "game_running": game_running(),
                "local": {
                    "id": local_id,
                    "files": local_files,
                    "bytes": local_bytes,
                    "created": local_created,
                },
                "latest": (
                    {
                        "id": latest.id,
                        "origin": latest.origin,
                        "created": latest.created,
                        "files": len(latest.entries),
                        "bytes": latest.total_size,
                    }
                    if latest
                    else None
                ),
                "applied": meta["applied"],
                "in_sync": bool(
                    local_id and meta["latest"] == local_id and not meta["conflict"]
                ),
                "conflict": meta["conflict"],
                "snapshots": len(self.store.list_snapshots()),
                "checked_at": int(time.time()),
            }
