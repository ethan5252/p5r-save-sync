"""Configuration handling for the PC companion."""

from __future__ import annotations

import json
import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path

APP_NAME = "p5r-sync"

#: US/EU Persona 5 Royal. The JP and HK builds use different title IDs and can
#: be added to ``title_ids`` in the config; the NRO accepts the same list.
DEFAULT_TITLE_IDS: tuple[str, ...] = ("01005CA01580E000",)

#: Files that are noise rather than save data.
DEFAULT_EXCLUDE: tuple[str, ...] = (".DS_Store", "desktop.ini", "*.tmp", "._*")

DEFAULT_PORT = 8787


def config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME")
    return (Path(base) if base else Path.home() / ".config") / APP_NAME


def config_path() -> Path:
    return config_dir() / "config.json"


def default_data_dir() -> Path:
    base = os.environ.get("XDG_DATA_HOME")
    return (Path(base) if base else Path.home() / ".local" / "share") / APP_NAME


def new_token() -> str:
    return secrets.token_hex(16)


class ConfigError(RuntimeError):
    pass


@dataclass
class Config:
    save_dir: str = ""
    data_dir: str = field(default_factory=lambda: str(default_data_dir()))
    bind: str = "0.0.0.0"
    port: int = DEFAULT_PORT
    token: str = ""
    poll_seconds: float = 3.0
    exclude: list[str] = field(default_factory=lambda: list(DEFAULT_EXCLUDE))
    delete_extras: bool = True
    title_ids: list[str] = field(default_factory=lambda: list(DEFAULT_TITLE_IDS))

    # ------------------------------------------------------------------ paths
    @property
    def save_path(self) -> Path:
        return Path(self.save_dir).expanduser()

    @property
    def data_path(self) -> Path:
        return Path(self.data_dir).expanduser()

    # ------------------------------------------------------------------ io
    @classmethod
    def load(cls, path: Path | None = None) -> "Config":
        path = Path(path) if path else config_path()
        if not path.exists():
            raise ConfigError(
                f"no configuration at {path} - run 'p5r-sync init' first"
            )
        try:
            raw = json.loads(path.read_text("utf-8"))
        except (OSError, ValueError) as exc:
            raise ConfigError(f"cannot read {path}: {exc}") from exc
        if not isinstance(raw, dict):
            raise ConfigError(f"{path} does not contain a JSON object")

        known = {f.name for f in cls.__dataclass_fields__.values()}  # type: ignore[attr-defined]
        cfg = cls(**{k: v for k, v in raw.items() if k in known})

        cfg.poll_seconds = float(cfg.poll_seconds)
        if cfg.poll_seconds < 0.5:
            cfg.poll_seconds = 0.5
        try:
            cfg.port = int(cfg.port)
        except (TypeError, ValueError) as exc:
            raise ConfigError("port must be a number") from exc
        if not 1 <= cfg.port <= 65535:
            raise ConfigError("port must be between 1 and 65535")
        if not cfg.token:
            raise ConfigError("token is empty - run 'p5r-sync init' again")
        if not cfg.save_dir:
            raise ConfigError("save_dir is empty - run 'p5r-sync init'")
        if not cfg.exclude:
            cfg.exclude = []
        cfg.title_ids = [str(t).lower() for t in cfg.title_ids if str(t).strip()]
        return cfg

    def save(self, path: Path | None = None) -> Path:
        path = Path(path) if path else config_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "save_dir": self.save_dir,
            "data_dir": self.data_dir,
            "bind": self.bind,
            "port": self.port,
            "token": self.token,
            "poll_seconds": self.poll_seconds,
            "exclude": self.exclude,
            "delete_extras": self.delete_extras,
            "title_ids": self.title_ids,
        }
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2) + "\n", "utf-8")
        os.replace(tmp, path)
        return path

    def validate(self) -> None:
        if not self.save_path.is_dir():
            raise ConfigError(f"save folder does not exist: {self.save_path}")
