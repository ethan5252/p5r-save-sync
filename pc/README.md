# PC companion

Python 3.10+, standard library only.

## Install

```bash
./p5r-sync init                 # detect the Proton save folder, create a token
./p5r-sync daemon               # foreground
./p5r-sync install-service --now # systemd user service
```

Or `python3 -m pip install --user .` to get `p5r-sync` on `PATH`.

## Configuration

`~/.config/p5r-sync/config.json` (or `$XDG_CONFIG_HOME/p5r-sync/config.json`):

```json
{
  "save_dir": "/home/me/.local/share/Steam/steamapps/compatdata/1687950/pfx/drive_c/users/steamuser/AppData/Roaming/SEGA/P5R/Steam/12345678/savedata",
  "data_dir": "/home/me/.local/share/p5r-sync",
  "bind": "0.0.0.0",
  "port": 8787,
  "token": "…",
  "poll_seconds": 3.0,
  "exclude": [".DS_Store", "desktop.ini", "*.tmp", "._*"],
  "delete_extras": true,
  "title_ids": ["01005ca01580e000"]
}
```

`save_dir` is the folder containing `DATA01/`, `DATA02/`, … . Everything below
it is mirrored, including `SYSTEM/SYSTEM.DAT`.

## Data directory

```
~/.local/share/p5r-sync/
  blobs/<sha256>              file contents, deduplicated
  snapshots/<id>/manifest.txt immutable history
  backups/<stamp>-<reason>/   the PC folder before each write
  meta.json                   latest / applied / conflict state
```

`p5r-sync gc` removes blobs no snapshot references. Snapshots are never deleted.

## Behaviour

The watcher polls the save folder every `poll_seconds`. It refuses to work while
`P5R.exe` is running. There are three cases:

* local folder matches the last applied snapshot, remote is newer → apply remote
  (with a backup);
* local folder changed, remote unchanged → store it as a new snapshot;
* both changed → keep the PC version locally, record a conflict and let the user
  decide with `resolve`.

The HTTP API and the exact commit rules are documented in
[`../docs/PROTOCOL.md`](../docs/PROTOCOL.md).

## Modules

| File | Responsibility |
| --- | --- |
| `manifest.py` | wire format, validation, folder scanning/hashing |
| `store.py` | blobs, snapshots, meta, backups, applying to the save folder |
| `service.py` | the sync decision table and actions |
| `server.py` | HTTP API + localhost dashboard |
| `daemon.py` | HTTP server plus watcher thread |
| `cli.py` | command line |
| `discover.py` | Proton save folder discovery, game-running check |
