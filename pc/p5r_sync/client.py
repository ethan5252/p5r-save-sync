"""Tiny client used by the CLI to talk to a running daemon."""

from __future__ import annotations

import json
import urllib.error
import urllib.request

from .config import Config


class ClientError(RuntimeError):
    pass


def request(
    cfg: Config,
    method: str,
    path: str,
    body: bytes | None = None,
    timeout: float = 10.0,
) -> tuple[int, bytes, dict[str, str]]:
    url = f"http://127.0.0.1:{cfg.port}{path}"
    req = urllib.request.Request(url, data=body, method=method)
    req.add_header("X-P5R-Token", cfg.token)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return response.status, response.read(), dict(response.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(), dict(exc.headers)
    except (urllib.error.URLError, OSError) as exc:
        raise ClientError(f"cannot reach the daemon on port {cfg.port}: {exc}") from exc


def is_running(cfg: Config) -> bool:
    try:
        status, _, _ = request(cfg, "GET", "/api/v1/ping", timeout=1.5)
    except ClientError:
        return False
    return status == 200


def status(cfg: Config) -> dict:
    code, body, _ = request(cfg, "GET", "/api/v1/status")
    if code != 200:
        raise ClientError(f"daemon returned HTTP {code}: {body.decode(errors='replace')}")
    return json.loads(body)


def snapshots(cfg: Config) -> list[dict]:
    code, body, _ = request(cfg, "GET", "/api/v1/snapshots")
    if code != 200:
        raise ClientError(f"daemon returned HTTP {code}")
    return json.loads(body)["snapshots"]


def post(cfg: Config, path: str) -> dict:
    code, body, _ = request(cfg, "POST", path, body=b"")
    payload = json.loads(body) if body else {}
    if code != 200:
        raise ClientError(payload.get("error", f"daemon returned HTTP {code}"))
    return payload
