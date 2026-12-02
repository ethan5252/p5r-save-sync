"""Locate the Persona 5 Royal save folder inside Proton prefixes."""

from __future__ import annotations

import os
import re
import socket
from pathlib import Path

P5R_APPID = "1687950"

_VDF_PATH_RE = re.compile(r'"path"\s+"([^"]+)"')


def _steam_roots() -> list[Path]:
    home = Path.home()
    roots = [
        home / ".steam" / "steam",
        home / ".steam" / "root",
        home / ".local" / "share" / "Steam",
        home / ".var" / "app" / "com.valvesoftware.Steam" / ".local" / "share" / "Steam",
    ]
    return [r for r in roots if r.is_dir()]


def _library_folders() -> list[Path]:
    """All Steam libraries, including extra drives from libraryfolders.vdf."""
    libraries: list[Path] = []
    for root in _steam_roots():
        if root not in libraries:
            libraries.append(root)
        vdf = root / "steamapps" / "libraryfolders.vdf"
        try:
            text = vdf.read_text("utf-8", errors="replace")
        except OSError:
            continue
        for match in _VDF_PATH_RE.finditer(text):
            candidate = Path(match.group(1))
            if candidate.is_dir() and candidate not in libraries:
                libraries.append(candidate)
    return libraries


def find_save_dirs() -> list[Path]:
    """Return every ``.../SEGA/P5R/Steam/<user>/savedata`` folder found."""
    found: list[Path] = []
    for library in _library_folders():
        users = library / "steamapps" / "compatdata" / P5R_APPID / "pfx" / "drive_c" / "users"
        if not users.is_dir():
            continue
        for user_dir in users.iterdir():
            pattern = user_dir / "AppData" / "Roaming" / "SEGA" / "P5R" / "Steam"
            if not pattern.is_dir():
                continue
            for account in pattern.iterdir():
                savedata = account / "savedata"
                if savedata.is_dir() and savedata not in found:
                    found.append(savedata)
    return found


def game_running() -> bool:
    """True while P5R.exe is alive under Proton (we must not touch saves then)."""
    proc = Path("/proc")
    if not proc.is_dir():
        return False
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        for name in ("comm", "cmdline"):
            try:
                raw = (entry / name).read_bytes()
            except OSError:
                continue
            if b"p5r.exe" in raw.lower():
                return True
    return False


def local_ip() -> str:
    """Best-effort LAN address, used when printing the pairing file."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        sock.close()


def describe_save_dir(path: Path) -> str:
    slots = 0
    if path.is_dir():
        slots = sum(1 for p in path.glob("DATA*") if p.is_dir())
    return f"{path} ({slots} save slot(s))"
