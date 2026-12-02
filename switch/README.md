# P5R Save Sync — Switch client

## Build

```bash
export DEVKITPRO=/opt/devkitpro
export PATH=$DEVKITPRO/tools/bin:$DEVKITPRO/devkitA64/bin:$PATH
make
```

Needs the devkitPro `switch-dev` group plus `switch-curl` and `switch-zlib`
(`dkp-pacman -S switch-curl switch-zlib`). Output: `p5r-sync.nro`.

Install on the SD card:

```
sdmc:/switch/p5r-sync.nro
sdmc:/switch/p5r-sync/config.ini
```

Launch it in **full-memory mode**. In applet mode libnx may not be allowed to
open another title's save data; the app will say so and exit.

## config.ini

| Key | Meaning |
| --- | --- |
| `server` | LAN address of the PC running `p5r-sync daemon` |
| `port` | daemon port, default `8787` |
| `token` | pairing token printed by `p5r-sync pair` |
| `title_id` | one or more comma-separated title ids; default US/EU `01005CA01580E000` |
| `auto` | `1` sync on launch, `0` wait for `A` |
| `device` | label sent to the PC (informational) |
| `uid` | optional 32-hex Switch user id, for multi-user consoles |

`p5r-sync pair --out <path>` writes this file with the right values.

## Buttons

| Button | Action |
| --- | --- |
| A | sync (automatic direction) |
| X | force upload to the PC |
| Y | force download to the Switch |
| B | exit |
| + | cancel a conflict prompt |

## What it touches

* Mounts the P5R save data with `fsdevMountSaveData` and reads/writes it with
  normal stdio, committing with `fsdevCommitDevice` after each written file.
* Local state: `sdmc:/switch/p5r-sync/state.txt` (last synced snapshot id).
* Backups before a download: `sdmc:/switch/p5r-sync/backups/` (10 newest).
* Scratch downloads: `sdmc:/switch/p5r-sync/tmp/` (cleared after each sync).
* Nothing else on the SD card is modified.

## Tests without a Switch

`hosttest/` builds the platform-independent pieces with the host compiler:

```bash
cd hosttest
make check                 # SHA-256 + manifest compatibility with Python
make netcheck
python3 integration.py     # C HTTP layer against the real daemon
```
