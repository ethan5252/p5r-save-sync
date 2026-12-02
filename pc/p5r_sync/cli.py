"""Command line entry point for the PC companion."""

from __future__ import annotations

import argparse
import logging
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import PROTOCOL_VERSION, __version__
from .client import (
    ClientError,
    is_running,
    post,
    snapshots as api_snapshots,
    status as api_status,
)
from .config import Config, ConfigError, config_path, new_token
from .discover import find_save_dirs, local_ip
from .manifest import ManifestError
from .service import SyncError, SyncService
from .store import StoreError

log = logging.getLogger("p5r_sync")

SAVE_HINT = (
    "Open Persona 5 Royal once through Steam/Proton, or pass --save-dir with the "
    "folder that contains DATA01/, DATA02/, ... (usually "
    ".../steamapps/compatdata/1687950/pfx/drive_c/users/steamuser/AppData/"
    "Roaming/SEGA/P5R/Steam/<id>/savedata)."
)


# --------------------------------------------------------------------- helpers
def _load(args: argparse.Namespace) -> Config:
    return Config.load(Path(args.config) if args.config else None)


def _short(value: str | None) -> str:
    return (value or "")[:16]


def _bytes(count: int) -> str:
    value = float(count)
    for unit in ("B", "KiB", "MiB", "GiB"):
        if value < 1024 or unit == "GiB":
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{count} B"


def _when(timestamp: int | None) -> str:
    if not timestamp:
        return "-"
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(timestamp))


def _service(cfg: Config) -> SyncService:
    return SyncService(cfg)


# -------------------------------------------------------------------- commands
def cmd_init(args: argparse.Namespace) -> int:
    path = Path(args.config) if args.config else config_path()
    if path.exists() and not args.force:
        raise ConfigError(f"{path} already exists (use --force to overwrite)")

    candidates = find_save_dirs()
    if args.save_dir:
        save_dir = Path(args.save_dir).expanduser()
    elif len(candidates) == 1:
        save_dir = candidates[0]
    elif not candidates:
        raise ConfigError("could not find the P5R save folder.\n" + SAVE_HINT)
    else:
        listing = "\n".join(f"  {candidate}" for candidate in candidates)
        raise ConfigError(
            "several P5R save folders found - choose one with --save-dir:\n" + listing
        )

    if not save_dir.is_dir():
        raise ConfigError(f"not a folder: {save_dir}")
    if not any(save_dir.glob("DATA*")):
        print(
            f"warning: {save_dir} has no DATAxx folders yet - "
            "save the game once and it will appear",
            file=sys.stderr,
        )

    cfg = Config(
        save_dir=str(save_dir),
        token=new_token(),
        port=args.port,
        bind=args.bind,
    )
    if args.title_id:
        cfg.title_ids = [value.strip().lower() for value in args.title_id]
    cfg.save(path)

    print(f"wrote {path}")
    print(f"save folder: {save_dir}")
    print()
    print("next steps:")
    print("  p5r-sync daemon            run the companion in the foreground")
    print("  p5r-sync install-service   run it automatically at login")
    print("  p5r-sync pair              print the Switch config.ini")
    return 0


def cmd_daemon(args: argparse.Namespace) -> int:
    from .daemon import Daemon

    cfg = _load(args)
    cfg.validate()
    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(message)s",
        datefmt="%H:%M:%S",
    )
    daemon = Daemon(cfg)

    def stop(*_args) -> None:
        daemon.shutdown()

    import signal

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    daemon.serve_forever()
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    cfg = _load(args)
    online = is_running(cfg)
    status = api_status(cfg) if online else _service(cfg).status()

    print(f"p5r-sync {__version__}  (protocol {PROTOCOL_VERSION})")
    print(
        "daemon      "
        + ("running" if online else "not running - start with 'p5r-sync daemon'")
    )
    print(f"listening   {cfg.bind}:{cfg.port}")
    print(f"save folder {status['save_dir']}")
    print(f"data folder {status['data_dir']}")
    print(
        "game        "
        + ("running - sync deferred" if status["game_running"] else "not running")
    )
    local = status["local"]
    print(
        f"local       {_short(local['id']) or '(empty)':16}  "
        f"{local['files']:2} files  {_bytes(local['bytes']):>9}  "
        f"newest {_when(local['created'])}"
    )
    latest = status["latest"]
    if latest:
        print(
            f"latest      {_short(latest['id']):16}  {latest['files']:2} files  "
            f"{_bytes(latest['bytes']):>9}  {latest['origin']}, {_when(latest['created'])}"
        )
    else:
        print("latest      none yet")
    print("state       " + ("in sync" if status["in_sync"] else "out of sync"))
    print(f"snapshots   {status['snapshots']} kept")
    conflict = status.get("conflict")
    if conflict:
        print()
        print(
            "conflict    both sides changed since the last sync; the PC kept its\n"
            f"            version and the other is stored as {_short(conflict['remote'])}.\n"
            "            'p5r-sync resolve --keep switch' adopts the stored version,\n"
            "            'p5r-sync resolve --keep pc' keeps the PC version."
        )
    return 0


def cmd_snapshots(args: argparse.Namespace) -> int:
    cfg = _load(args)
    online = is_running(cfg)
    service = None
    if online:
        items = api_snapshots(cfg)
        latest = (api_status(cfg)["latest"] or {}).get("id")
    else:
        service = _service(cfg)
        items = service.store.list_snapshots()
        latest = service.store.meta()["latest"]
    if not items:
        print("no snapshots yet")
        return 0
    print(f"{'':2}{'snapshot':18}{'created':18}{'origin':8}{'files':>6}{'size':>11}")
    for item in items:
        marker = "*" if item["id"] == latest else " "
        print(
            f"{marker:2}{_short(item['id']):18}{_when(item['created']):18}"
            f"{item['origin']:8}{item['files']:6}{_bytes(item['bytes']):>11}"
        )
    print("\n* = latest; restore any of these with 'p5r-sync restore <id>'")
    return 0


def cmd_push(args: argparse.Namespace) -> int:
    cfg = _load(args)
    if is_running(cfg):
        snapshot = post(cfg, "/api/v1/push")["snapshot"]
    else:
        snapshot = _service(cfg).push_local()
    print(f"stored snapshot {snapshot}")
    return 0


def cmd_pull(args: argparse.Namespace) -> int:
    cfg = _load(args)
    if is_running(cfg):
        query = f"?snapshot={args.snapshot}" if args.snapshot else ""
        result = post(cfg, "/api/v1/pull" + query)["result"]
    else:
        result = _service(cfg).pull(args.snapshot)
    print(f"pull: {result}")
    return 0


def cmd_restore(args: argparse.Namespace) -> int:
    cfg = _load(args)
    if is_running(cfg):
        result = post(cfg, f"/api/v1/pull?snapshot={args.snapshot}")["result"]
    else:
        result = _service(cfg).restore(args.snapshot)
    print(f"restore: {result}")
    return 0


def cmd_resolve(args: argparse.Namespace) -> int:
    cfg = _load(args)
    if is_running(cfg):
        snapshot = post(cfg, f"/api/v1/resolve?keep={args.keep}")["snapshot"]
    else:
        snapshot = _service(cfg).resolve(args.keep)
    print(f"kept {args.keep}; snapshot is now {snapshot}")
    return 0


def cmd_gc(args: argparse.Namespace) -> int:
    cfg = _load(args)
    freed = _service(cfg).store.gc()
    print(f"reclaimed {_bytes(freed)} from unreferenced blobs")
    return 0


def _pairing_text(cfg: Config, host: str) -> str:
    title_ids = ",".join(cfg.title_ids) or "01005CA01580E000"
    return (
        "# P5R save sync - copy this file to sdmc:/switch/p5r-sync/config.ini\n"
        f"server = {host}\n"
        f"port = {cfg.port}\n"
        f"token = {cfg.token}\n"
        f"title_id = {title_ids}\n"
        "auto = 1\n"
        "device = switch\n"
    )


def cmd_pair(args: argparse.Namespace) -> int:
    cfg = _load(args)
    host = args.host or local_ip()
    text = _pairing_text(cfg, host)
    if args.out:
        target = Path(args.out).expanduser()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, "utf-8")
        try:
            target.chmod(0o600)
        except OSError:
            # FAT/exFAT SD cards do not support Unix permissions.
            pass
        print(f"wrote {target}")
        print("copy it to sdmc:/switch/p5r-sync/config.ini on the SD card")
    else:
        print(text, end="")
    return 0


def cmd_install_service(args: argparse.Namespace) -> int:
    cfg = _load(args)
    pc_dir = Path(__file__).resolve().parents[1]
    launcher = pc_dir / "p5r-sync"
    unit_dir = Path.home() / ".config" / "systemd" / "user"
    unit_dir.mkdir(parents=True, exist_ok=True)
    unit_path = unit_dir / "p5r-sync.service"
    unit_path.write_text(
        "[Unit]\n"
        "Description=Persona 5 Royal save sync companion\n"
        "After=network-online.target\n"
        "Wants=network-online.target\n"
        "\n"
        "[Service]\n"
        "Type=simple\n"
        f"ExecStart={sys.executable} {launcher} daemon\n"
        f"WorkingDirectory={pc_dir}\n"
        f"Environment=PYTHONPATH={pc_dir}\n"
        "Restart=on-failure\n"
        "RestartSec=5\n"
        "\n"
        "[Install]\n"
        "WantedBy=default.target\n",
        "utf-8",
    )
    print(f"wrote {unit_path}")
    print(f"save folder: {cfg.save_dir}")
    if args.now:
        if shutil.which("systemctl") is None:
            print("systemctl not found; enable the unit manually", file=sys.stderr)
            return 1
        subprocess.run(["systemctl", "--user", "daemon-reload"], check=False)
        subprocess.run(
            ["systemctl", "--user", "enable", "--now", "p5r-sync.service"], check=False
        )
        print("service enabled and started")
    else:
        print("enable it with: systemctl --user enable --now p5r-sync.service")
    return 0


def cmd_version(_args: argparse.Namespace) -> int:
    print(f"p5r-sync {__version__} (protocol {PROTOCOL_VERSION})")
    return 0


# ---------------------------------------------------------------------- parser
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="p5r-sync",
        description="Sync Persona 5 Royal saves between this PC and a Switch.",
    )
    parser.add_argument("--config", help="path to config.json")
    parser.add_argument("--debug", action="store_true", help="verbose logging")
    sub = parser.add_subparsers(dest="command")

    init = sub.add_parser("init", help="create the configuration")
    init.add_argument("--save-dir", help="the folder containing DATA01/, DATA02/, ...")
    init.add_argument("--port", type=int, default=8787)
    init.add_argument("--bind", default="0.0.0.0")
    init.add_argument(
        "--title-id",
        action="append",
        help="Switch title id (default 01005CA01580E000; repeat for more regions)",
    )
    init.add_argument("--force", action="store_true", help="overwrite an existing config")
    init.set_defaults(func=cmd_init)

    daemon = sub.add_parser("daemon", help="run the sync daemon in the foreground")
    daemon.set_defaults(func=cmd_daemon)

    status = sub.add_parser("status", help="show sync state")
    status.set_defaults(func=cmd_status)

    snapshots = sub.add_parser("snapshots", help="list stored snapshots")
    snapshots.set_defaults(func=cmd_snapshots)

    push = sub.add_parser("push", help="store the current PC saves as a snapshot")
    push.set_defaults(func=cmd_push)

    pull = sub.add_parser("pull", help="apply the latest snapshot to the PC")
    pull.add_argument("snapshot", nargs="?", help="snapshot id (default: latest)")
    pull.set_defaults(func=cmd_pull)

    restore = sub.add_parser("restore", help="apply a specific snapshot to the PC")
    restore.add_argument("snapshot")
    restore.set_defaults(func=cmd_restore)

    resolve = sub.add_parser("resolve", help="resolve a conflict")
    resolve.add_argument("--keep", choices=("pc", "switch"), required=True)
    resolve.set_defaults(func=cmd_resolve)

    gc = sub.add_parser("gc", help="delete blobs that no snapshot references")
    gc.set_defaults(func=cmd_gc)

    pair = sub.add_parser("pair", help="print or write the Switch config.ini")
    pair.add_argument("--out", help="write the file here")
    pair.add_argument("--host", help="LAN address to advertise (default: auto)")
    pair.set_defaults(func=cmd_pair)

    service = sub.add_parser("install-service", help="install a systemd user service")
    service.add_argument("--now", action="store_true", help="enable and start it")
    service.set_defaults(func=cmd_install_service)

    version = sub.add_parser("version", help="print the version")
    version.set_defaults(func=cmd_version)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help()
        return 2
    if args.debug and args.command != "daemon":
        logging.basicConfig(level=logging.DEBUG, format="%(levelname)s %(message)s")
    try:
        return int(args.func(args))
    except (ConfigError, SyncError, StoreError, ManifestError, ClientError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
