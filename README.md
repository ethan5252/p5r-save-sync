# P5R Save Sync

Two-way automatic synchronisation of **Persona 5 Royal** saves between a
Steam/Proton PC and a homebrew Nintendo Switch over your local network.

P5R uses identical save files on both platforms, so there is no conversion
step: the app moves the same `DATA.DAT` files back and forth.

* `switch/` — NRO that mounts the game's save data, compares it with the PC and
  uploads/downloads what changed.
* `pc/` — dependency-free Python daemon that stores an immutable snapshot
  history, serves a small HTTP API on the LAN, writes into the Proton save
  folder and shows a local status page.

## What exactly is synced

The sync root is the folder that contains `DATAxx/` and `SYSTEM/`. Every regular
file below it is mirrored.

| Side | Location |
| --- | --- |
| PC (Steam/Proton) | `…/steamapps/compatdata/1687950/pfx/drive_c/users/steamuser/AppData/Roaming/SEGA/P5R/Steam/<id>/savedata/` |
| Switch | save data of title `01005CA01580E000` (US/EU) |

Both sides contain `DATA01/DATA.DAT` … `DATA16/DATA.DAT` and
`SYSTEM/SYSTEM.DAT`. The JP (`0100B880154FC000`) and HK (`01004B10157F2000`)
releases are supported through the `title_id` setting; they are separate saves.

## Quick start

### 1. PC companion

```bash
cd pc
./p5r-sync init          # finds the Proton save folder and creates a token
./p5r-sync daemon        # run it now …
# or: ./p5r-sync install-service --now     (systemd user service)
```

`init` looks in every Steam library for the P5R Proton prefix. If it finds more
than one save folder it lists them; pass `--save-dir <path>` to pick one.

Write the pairing file straight onto a mounted SD card:

```bash
./p5r-sync pair --out /run/media/$USER/SDCARD/switch/p5r-sync/config.ini
```

### 2. Switch

1. Copy `switch/p5r-sync.nro` to `sdmc:/switch/p5r-sync.nro`.
2. Copy the generated `config.ini` to `sdmc:/switch/p5r-sync/config.ini`.
3. Launch it from the homebrew menu **in full-memory mode** (hold `R` while
   opening the album/a game to get the full-memory hbmenu). Save-data mounting
   needs the extra memory and permissions of a title override.
4. With `auto = 1` it syncs as soon as it starts. The menu is:
   `A` sync · `X` upload to PC · `Y` download to Switch · `B` exit.

The game must have been saved at least once on the Switch, otherwise there is
no save data to mount.

## Daily use

* Play on the PC, quit the game. The daemon notices the changed files and
  stores a snapshot within a few seconds (`p5r-sync status` to check).
* Launch the app on the Switch after that and it downloads the PC save.
* Play on the Switch, launch the app again; it uploads, and the PC daemon
  applies it automatically (unless the game is running, in which case it waits).

When **both** sides changed since the last sync, nothing is overwritten
silently. The Switch shows a prompt (`A` = keep this Switch save, `B` = keep the
PC save, `+` = cancel, 30 s timeout defaulting to the PC). On the PC the local
version is kept and the other one is recorded; resolve with:

```bash
./p5r-sync resolve --keep switch   # adopt the snapshot the Switch uploaded
./p5r-sync resolve --keep pc       # keep the PC version (clears the warning)
```

The very first sync of two unrelated saves asks the same question.

## Safety model

* Every accepted state becomes an immutable, content-addressed snapshot.
  `p5r-sync snapshots` lists them; `p5r-sync restore <id>` rolls the PC back.
* Before the PC folder is modified it is copied to
  `~/.local/share/p5r-sync/backups/`.
* Before the Switch save data is modified it is copied to
  `sdmc:/switch/p5r-sync/backups/` (the last 10 are kept).
* The daemon refuses to write while `P5R.exe` is running.
* Uploads are verified by SHA-256 on both sides; a corrupted download is
  discarded before anything is written.

**Disable Steam Cloud for P5R** (library → Properties → General → Steam Cloud).
Otherwise Steam can restore an older save over the one the daemon just wrote.

The API is plain HTTP with a shared token, intended for a trusted home network.
Do not expose the port to the internet.

Only one device should play between syncs. Do not launch the app on the Switch
while the PC is mid-save, and let the PC daemon apply the Switch save before
starting the game.

## Commands

```bash
./p5r-sync init [--save-dir PATH] [--port N] [--title-id ID]
./p5r-sync daemon
./p5r-sync status
./p5r-sync snapshots
./p5r-sync push                 # store the PC folder now
./p5r-sync pull [snapshot-id]   # apply latest (or a given) snapshot to the PC
./p5r-sync restore <id>
./p5r-sync resolve --keep pc|switch
./p5r-sync pair [--out PATH] [--host IP]
./p5r-sync install-service [--now]
./p5r-sync gc
```

While the daemon is running these commands talk to it over localhost. A status
page is available at `http://127.0.0.1:8787/` (localhost only).

## Build

### PC

Python 3.10+ and no third-party packages. Run it from the checkout with
`pc/p5r-sync`, or install it:

```bash
python3 -m pip install --user ./pc
```

### Switch

Requires devkitPro (`switch-dev` group) plus `switch-curl` and `switch-zlib`:

```bash
export DEVKITPRO=/opt/devkitpro
export PATH=$DEVKITPRO/tools/bin:$DEVKITPRO/devkitA64/bin:$PATH
cd switch
make
```

The result is `switch/p5r-sync.nro`.

## Tests

```bash
python3 -m unittest discover -s pc/tests
# 34 tests: manifest validation, snapshot store, sync decisions, HTTP API

cd switch/hosttest
make check                 # SHA-256 vectors + C/Python manifest cross-check
make netcheck
python3 integration.py     # the C HTTP client against a real daemon
```

The last test compiles the NRO's `net.c` and `manifest.c` for the host, starts
the real daemon and performs a push, a no-op push and a pull, checking the
resulting files and hashes.

## Troubleshooting

**`init` cannot find the save folder** — start P5R once through Steam so Proton
creates the prefix, or pass `--save-dir` with the folder containing `DATA01/`.

**Switch says "No Persona 5 Royal save data was found"** — the game has never
saved on that console, or a different region's title ID is needed. Add it to
`title_id` (comma-separated).

**Switch says "Cannot mount the save data"** — launch the app in full-memory
mode (hold `R` to open hbmenu), not applet mode.

**"The PC rejected the pairing token"** — rerun `p5r-sync pair` and replace
`config.ini`; the token is stored in `~/.config/p5r-sync/config.json`.

**The PC never notices a new save** — check `p5r-sync status` and the daemon log
(`journalctl --user -u p5r-sync -f` if installed as a service). Steam Cloud can
also put files back; disable it.

## Layout

```
pc/                 Python companion (daemon, CLI, tests)
  p5r-sync          launcher, no installation needed
  p5r_sync/         config, manifest, store, service, server, daemon, cli
switch/             NRO sources and Makefile
  source/           manifest, sha256, savefs, localsave, net, sync, ui, main
  hosttest/         host tests + C/Python cross-check + integration test
docs/PROTOCOL.md    wire format and decision rules
```

## Limitations

* Built and tested against libnx 4.12 and devkitA64; the NRO compiles cleanly
  but has not been run on physical hardware by the author of this repository.
* The Switch save-data filesystem exposes no file mtimes, so the client tracks
  the last synced snapshot id instead of comparing timestamps.
* Multi-user consoles use the first profile with a P5R save unless `uid` is set
  in `config.ini`.
* One PC save folder (one Steam account) per configuration.
* LAN only: no TLS, no cloud relay.
