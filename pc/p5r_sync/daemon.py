"""The background daemon: HTTP server plus a save-folder watcher."""

from __future__ import annotations

import logging
import threading

from .config import Config
from .service import SyncService
from .server import SyncHTTPServer

log = logging.getLogger("p5r_sync")

_QUIET_EVENTS = {"in-sync", "game-running", "no-saves"}


class Daemon:
    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self.service = SyncService(cfg)
        self.httpd = SyncHTTPServer((cfg.bind, cfg.port), self.service, cfg.token)
        self.stop_event = threading.Event()
        self._last_event: str | None = None

    # ------------------------------------------------------------------ run
    def serve_forever(self) -> None:
        cfg = self.cfg
        log.info("save folder: %s", cfg.save_path)
        log.info("data folder: %s", cfg.data_path)
        log.info("listening on http://%s:%d", cfg.bind, cfg.port)
        log.info("switch config: run 'p5r-sync pair' for the config.ini")

        watcher = threading.Thread(target=self._watch, name="p5r-watch", daemon=True)
        watcher.start()
        try:
            self.httpd.serve_forever(poll_interval=0.5)
        finally:
            self.stop_event.set()
            self.httpd.server_close()

    def shutdown(self) -> None:
        self.stop_event.set()
        # BaseServer.shutdown() blocks until serve_forever() returns, so it must
        # not run on the thread that called it (signal handlers run there).
        threading.Thread(target=self.httpd.shutdown, daemon=True).start()

    # -------------------------------------------------------------- watcher
    def _watch(self) -> None:
        while not self.stop_event.is_set():
            event = "error"
            try:
                event = self.service.tick()
            except Exception:  # keep the daemon alive; log with traceback
                log.exception("sync pass failed")
            self._log_event(event)
            self.stop_event.wait(self.cfg.poll_seconds)

    def _log_event(self, event: str) -> None:
        if event == self._last_event:
            return
        self._last_event = event
        meta = self.service.store.meta()
        if event == "applied":
            log.info("applied snapshot %s", (meta["applied"] or "")[:16])
        elif event == "pushed":
            log.info("PC saves changed, stored snapshot %s", (meta["latest"] or "")[:16])
        elif event == "baseline":
            log.info("adopted existing PC saves as snapshot %s", (meta["latest"] or "")[:16])
        elif event == "conflict":
            log.warning(
                "conflict: both sides changed; PC version kept. "
                "Use 'p5r-sync resolve --keep switch' to adopt the other version"
            )
        elif event == "error":
            log.error("sync pass failed")
        elif event not in _QUIET_EVENTS:
            log.info("sync: %s", event)
