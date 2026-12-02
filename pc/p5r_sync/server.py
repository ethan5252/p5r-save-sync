"""HTTP API and status dashboard.

Endpoints (all except the dashboard require ``X-P5R-Token`` or a bearer token):

    GET  /api/v1/ping
    GET  /api/v1/manifest?have=<id>     -> manifest, or 204 when already current
    GET  /api/v1/blob/<sha256>          -> raw file
    PUT  /api/v1/blob/<sha256>          -> raw file upload (verified)
    POST /api/v1/manifest?base=<id>     -> commit a snapshot
    GET  /api/v1/status
    GET  /api/v1/snapshots
    POST /api/v1/push
    POST /api/v1/pull?snapshot=<id>
    POST /api/v1/resolve?keep=pc|switch
"""

from __future__ import annotations

import hashlib
import hmac
import html
import json
import os
import re
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from . import __version__
from .manifest import MAX_FILE_SIZE, MAX_MANIFEST_BYTES, ManifestError, parse_wire
from .service import SyncError, SyncService
from .store import MissingBlobs, StaleBase, StoreError

_SHA_IN_PATH_RE = re.compile(r"^/api/v1/blob/([0-9a-f]{64})$")
_MAX_UPLOAD = MAX_FILE_SIZE + 1024


class SyncHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 16

    def __init__(self, address, service: SyncService, token: str) -> None:
        self.service = service
        self.token = token
        super().__init__(address, Handler)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = f"p5r-sync/{__version__}"
    sys_version = ""
    timeout = 60

    # ------------------------------------------------------------- plumbing
    def log_message(self, fmt: str, *args) -> None:  # noqa: A003
        if getattr(self.server.service.cfg, "debug_http", False):
            print(f"[http] {self.address_string()} {fmt % args}")

    def _send(
        self,
        status: int,
        body: bytes = b"",
        headers: dict[str, str] | None = None,
        content_type: str = "text/plain; charset=utf-8",
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-P5R-Protocol", "1")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if body:
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def _json(self, status: int, payload: dict, headers: dict[str, str] | None = None) -> None:
        self._send(
            status,
            (json.dumps(payload) + "\n").encode(),
            headers,
            "application/json",
        )

    def _authorized(self) -> bool:
        token = self.server.token  # type: ignore[attr-defined]
        if not token:
            return True
        supplied = self.headers.get("X-P5R-Token", "")
        if not supplied:
            auth = self.headers.get("Authorization", "")
            if auth.lower().startswith("bearer "):
                supplied = auth[7:].strip()
        if not hmac.compare_digest(supplied, token):
            self._send(401, b"bad token\n")
            return False
        return True

    def _body(self, limit: int) -> bytes | None:
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            self._send(411, b"Content-Length required\n")
            return None
        try:
            length = int(raw_length)
        except ValueError:
            self._send(400, b"bad Content-Length\n")
            return None
        if length < 0 or length > limit:
            self._send(413, b"body too large\n")
            return None
        chunks: list[bytes] = []
        remaining = length
        while remaining > 0:
            chunk = self.rfile.read(min(65536, remaining))
            if not chunk:
                return None
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks)

    # --------------------------------------------------------------- routes
    def do_GET(self) -> None:  # noqa: N802
        url = urlsplit(self.path)
        path = url.path
        query = parse_qs(url.query)

        if path == "/":
            return self._dashboard()
        if path == "/api/v1/ping":
            if not self._authorized():
                return
            return self._send(200, b"p5rsync 1\n")

        if not path.startswith("/api/v1/"):
            return self._send(404, b"not found\n")
        if not self._authorized():
            return

        match = _SHA_IN_PATH_RE.match(path)
        if match:
            return self._blob(match.group(1))
        if path == "/api/v1/manifest":
            return self._manifest(query.get("have", [""])[0])
        if path == "/api/v1/status":
            return self._json(200, self._status_payload())
        if path == "/api/v1/snapshots":
            return self._json(200, {"snapshots": self.server.service.store.list_snapshots()})
        return self._send(404, b"not found\n")

    def do_PUT(self) -> None:  # noqa: N802
        path = urlsplit(self.path).path
        if not self._authorized():
            return
        match = _SHA_IN_PATH_RE.match(path)
        if not match:
            return self._send(404, b"not found\n")
        return self._put_blob(match.group(1))

    def do_POST(self) -> None:  # noqa: N802
        url = urlsplit(self.path)
        query = parse_qs(url.query)
        if not self._authorized():
            return

        if url.path == "/api/v1/manifest":
            return self._commit_manifest(query.get("base", [""])[0])
        if url.path == "/api/v1/push":
            try:
                snapshot = self.server.service.push_local()
            except SyncError as exc:
                return self._json(400, {"error": str(exc)})
            return self._json(200, {"snapshot": snapshot})
        if url.path == "/api/v1/pull":
            try:
                result = self.server.service.pull(query.get("snapshot", [None])[0], force=True)
            except (SyncError, StoreError) as exc:
                return self._json(400, {"error": str(exc)})
            return self._json(200, {"result": result})
        if url.path == "/api/v1/resolve":
            try:
                snapshot = self.server.service.resolve(query.get("keep", [""])[0])
            except SyncError as exc:
                return self._json(400, {"error": str(exc)})
            return self._json(200, {"snapshot": snapshot})
        return self._send(404, b"not found\n")

    # -------------------------------------------------------------- handlers
    def _manifest(self, have: str) -> None:
        store = self.server.service.store
        latest = store.latest()
        if latest is None:
            return self._send(404, b"no snapshot yet\n", {"X-P5R-Latest": ""})
        if have and have == latest.id:
            return self._send(204, b"", {"X-P5R-Snapshot": latest.id})
        self._send(
            200,
            latest.to_wire(),
            {
                "X-P5R-Snapshot": latest.id,
                "X-P5R-Origin": latest.origin,
                "X-P5R-Created": str(latest.created),
            },
        )

    def _blob(self, sha: str) -> None:
        store = self.server.service.store
        path = store.blob_path(sha)
        if not path.is_file():
            return self._send(404, b"no such blob\n")
        size = path.stat().st_size
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(size))
        self.send_header("X-P5R-Sha256", sha)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            with path.open("rb") as fh:
                while True:
                    chunk = fh.read(65536)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _put_blob(self, sha: str) -> None:
        store = self.server.service.store
        if store.has_blob(sha):
            # Drain the request body so keep-alive stays usable.
            raw_length = self.headers.get("Content-Length", "0")
            try:
                remaining = int(raw_length)
            except ValueError:
                remaining = 0
            while remaining > 0:
                chunk = self.rfile.read(min(65536, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
            return self._send(200, b"", {"X-P5R-Sha256": sha})

        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            return self._send(411, b"Content-Length required\n")
        try:
            length = int(raw_length)
        except ValueError:
            return self._send(400, b"bad Content-Length\n")
        if length < 0 or length > _MAX_UPLOAD:
            return self._send(413, b"body too large\n")

        tmp = store.blobs_dir / f".upload-{os.getpid()}-{time.time_ns()}"
        digest = hashlib.sha256()
        remaining = length
        try:
            with tmp.open("wb") as fh:
                while remaining > 0:
                    chunk = self.rfile.read(min(65536, remaining))
                    if not chunk:
                        raise ConnectionError("client closed the upload early")
                    fh.write(chunk)
                    digest.update(chunk)
                    remaining -= len(chunk)
            if digest.hexdigest() != sha:
                tmp.unlink(missing_ok=True)
                return self._send(400, b"hash mismatch\n")
            created = store.commit_blob_file(sha, tmp)
        except (OSError, ConnectionError, StoreError) as exc:
            tmp.unlink(missing_ok=True)
            return self._send(400, f"upload failed: {exc}\n".encode())
        self._send(201 if created else 200, b"", {"X-P5R-Sha256": sha})

    def _commit_manifest(self, base: str) -> None:
        body = self._body(MAX_MANIFEST_BYTES)
        if body is None:
            return
        try:
            manifest = parse_wire(body)
        except ManifestError as exc:
            return self._send(400, f"invalid manifest: {exc}\n".encode())

        store = self.server.service.store
        try:
            stored = store.add_snapshot(manifest, base=base or None)
        except StaleBase as exc:
            latest = store.load_snapshot(exc.latest) if exc.latest else None
            headers = {"X-P5R-Reason": "stale-base"}
            if latest:
                headers["X-P5R-Snapshot"] = latest.id
                headers["X-P5R-Origin"] = latest.origin
            return self._send(
                409,
                latest.to_wire() if latest else b"",
                headers,
            )
        except MissingBlobs as exc:
            return self._send(
                412,
                b"missing blobs\n",
                {
                    "X-P5R-Reason": "missing-blobs",
                    "X-P5R-Missing": ",".join(exc.missing[:64]),
                },
            )
        except StoreError as exc:
            return self._send(500, f"{exc}\n".encode())

        try:
            result = self.server.service.notify_remote(stored.id)
        except StoreError as exc:
            result = f"error:{exc}"

        self._send(
            200,
            b"",
            {
                "X-P5R-Snapshot": stored.id,
                "X-P5R-Applied": "yes" if result == "applied" else "no",
                "X-P5R-Apply": result,
            },
        )

    # ------------------------------------------------------------- dashboard
    def _status_payload(self) -> dict:
        payload = self.server.service.status()
        payload.update(
            {
                "version": __version__,
                "protocol": 1,
                "daemon": True,
            }
        )
        return payload

    def _dashboard(self) -> None:
        client = self.client_address[0]
        if client not in ("127.0.0.1", "::1", "localhost"):
            return self._send(
                403, b"the dashboard is only available on this machine\n"
            )
        status = self._status_payload()
        body = _render_dashboard(status).encode()
        self._send(200, body, content_type="text/html; charset=utf-8")


def _fmt_time(ts: int | None) -> str:
    if not ts:
        return "-"
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))


def _fmt_bytes(count: int) -> str:
    value = float(count)
    for unit in ("B", "KiB", "MiB", "GiB"):
        if value < 1024 or unit == "GiB":
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{count} B"


def _render_dashboard(status: dict) -> str:
    latest = status.get("latest") or {}
    conflict = status.get("conflict")
    in_sync = status.get("in_sync")
    state = "In sync" if in_sync else "Out of sync"
    colour = "#2f9e44" if in_sync else "#e8590c"
    if conflict:
        state = "Conflict"
        colour = "#c92a2a"

    conflict_html = ""
    if conflict:
        conflict_html = (
            '<div class="warn"><strong>Conflict:</strong> both sides changed since '
            f"the last sync. The PC kept its version; the other side is stored as "
            f"<code>{html.escape(str(conflict.get('remote', ''))[:16])}&hellip;</code>. "
            "Resolve with <code>p5r-sync resolve --keep switch</code> to adopt it.</div>"
        )

    rows = [
        ("Save folder", f"<code>{html.escape(status.get('save_dir', ''))}</code>"),
        ("Data folder", f"<code>{html.escape(status.get('data_dir', ''))}</code>"),
        ("Listening on", html.escape(f"{status.get('bind')}:{status.get('port')}")),
        (
            "Local saves",
            f"{status['local']['files']} files, {_fmt_bytes(status['local']['bytes'])}, "
            f"newest {_fmt_time(status['local']['created'])}",
        ),
        (
            "Latest snapshot",
            (
                f"<code>{html.escape(latest.get('id', '')[:16])}&hellip;</code> from "
                f"{html.escape(str(latest.get('origin')))} at {_fmt_time(latest.get('created'))} "
                f"({latest.get('files', 0)} files, {_fmt_bytes(latest.get('bytes', 0))})"
            )
            if latest
            else "none yet",
        ),
        ("Game running", "yes (sync deferred)" if status.get("game_running") else "no"),
        ("Snapshots kept", str(status.get("snapshots", 0))),
    ]
    table = "\n".join(
        f"<tr><th>{key}</th><td>{value}</td></tr>" for key, value in rows
    )

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta http-equiv="refresh" content="5">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>P5R Save Sync</title>
<style>
  :root {{ color-scheme: light dark; }}
  body {{ font: 15px/1.5 system-ui, sans-serif; margin: 0; padding: 2rem;
         background: #f6f5f3; color: #1c1b1a; }}
  @media (prefers-color-scheme: dark) {{
    body {{ background: #17181a; color: #e9e7e3; }}
    .card {{ background: #202225 !important; }}
    th {{ color: #a8a49c !important; }}
    code {{ background: #2c2f33 !important; }}
  }}
  main {{ max-width: 860px; margin: 0 auto; }}
  h1 {{ font-size: 1.5rem; margin: 0 0 .25rem; }}
  .sub {{ color: #7a756c; margin-bottom: 1.5rem; }}
  .card {{ background: #fff; border-radius: 12px; padding: 1.25rem 1.5rem;
           box-shadow: 0 1px 3px rgba(0,0,0,.12); }}
  table {{ width: 100%; border-collapse: collapse; }}
  th {{ text-align: left; font-weight: 600; color: #6b665e; width: 13rem;
        padding: .35rem 0; vertical-align: top; }}
  td {{ padding: .35rem 0; overflow-wrap: anywhere; }}
  code {{ background: #f0eeea; padding: .1rem .3rem; border-radius: 4px;
          font-size: .9em; }}
  .badge {{ display: inline-block; padding: .2rem .7rem; border-radius: 99px;
            color: #fff; background: {colour}; font-weight: 600; font-size: .85rem; }}
  .warn {{ margin-top: 1.25rem; padding: .9rem 1rem; border-radius: 8px;
           background: #fff4e6; color: #7a2e0e; }}
  .hint {{ margin-top: 1.25rem; color: #7a756c; font-size: .9rem; }}
</style>
</head>
<body><main>
  <h1>P5R Save Sync <span class="badge">{html.escape(state)}</span></h1>
  <div class="sub">Companion daemon {html.escape(status.get('version', ''))} &middot; protocol {status.get('protocol')}</div>
  <div class="card"><table>
  {table}
  </table></div>
  {conflict_html}
  <p class="hint">This page refreshes every 5 seconds and is only served to
  localhost. The Switch talks to the same daemon over your LAN.</p>
</main></body></html>
"""
