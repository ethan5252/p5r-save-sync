# Sync protocol (v1)

The Switch client and the PC daemon share one tiny, line-oriented format so the
C side needs no JSON library. Keep the two implementations in step: the host
cross-check (`switch/hosttest/crosscheck.py`) fails if they drift.

## Manifest

A manifest describes one complete state of the save folder:

```
p5rsync 1
created 1764678000
origin pc
count 2
4a44dc15364204a80fe80e9039455cc1fddbb0f1c2d1c8f4e0f6f4f0f0d8f7f4 524288 DATA01/DATA.DAT
9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08 4096 SYSTEM/SYSTEM.DAT
```

* `created` is a POSIX timestamp (max file mtime on the PC; upload time from the
  Switch, whose save-data filesystem exposes no mtimes).
* `origin` is `pc`, `switch` or `manual`.
* Entry paths are relative, `/`-separated, ASCII, at most 240 characters, with
  no `.`/`..` segments, no backslashes, no leading/trailing slash.
* Entries are sorted by path. Limits: 256 files, 32 MiB per file, 256 MiB total.

**Snapshot id** = SHA-256 over the entry lines (`"<sha> <size> <path>\n"`) in
sorted order. It does not include `created` or `origin`, so two devices holding
the same files compute the same id.

## Endpoints

All require `X-P5R-Token: <token>` (or `Authorization: Bearer <token>`).

| Method | Path | Meaning |
| --- | --- | --- |
| GET | `/api/v1/ping` | `p5rsync 1` |
| GET | `/api/v1/manifest?have=<id>` | latest manifest; `204` if `have` is already latest; `404` when history is empty |
| GET | `/api/v1/blob/<sha256>` | raw file bytes |
| PUT | `/api/v1/blob/<sha256>` | upload; server verifies the hash; `201` stored, `200` already present |
| POST | `/api/v1/manifest?base=<id>` | commit a snapshot on top of `base` |
| GET | `/api/v1/status` | JSON summary |
| GET | `/api/v1/snapshots` | JSON list of history |
| POST | `/api/v1/push` | snapshot the PC folder now |
| POST | `/api/v1/pull?snapshot=<id>` | apply a snapshot to the PC |
| POST | `/api/v1/resolve?keep=pc\|switch` | resolve a conflict |

Metadata rides on response headers: `X-P5R-Snapshot`, `X-P5R-Origin`,
`X-P5R-Created`, `X-P5R-Reason`, `X-P5R-Missing`, `X-P5R-Applied`,
`X-P5R-Apply`.

## Commit rules

`POST /manifest?base=B` succeeds only if `B` is the current latest snapshot
(`base` may be empty only when no snapshot exists yet). This is optimistic
concurrency: a device that slept while the other one synced uploads nothing and
receives `409` with the newest manifest, then reconciles.

Other failures:

* `412` + `X-P5R-Missing` — the manifest references blobs the server never got.
* `409` + `X-P5R-Reason: stale-base` — somebody else committed since `base`.

Blobs are content addressed and immutable, so uploading a file the server
already has is a no-op.

## Client decision table

The client keeps the id it last synced (`state.txt` / `meta.json`). Comparing
the local id `L`, the server id `R` and the last synced id `S`:

| Condition | Action |
| --- | --- |
| `L == R` | in sync |
| `L == S`, `R != S` | download |
| `R == S`, `L != S` | upload |
| `S` unset (first sync) with `R` present | ask the user |
| everything else | ask the user (conflict) |

Conflicts are never resolved silently when both sides changed. Every accepted
state is kept as a snapshot, and the PC copies its folder to
`backups/<timestamp>-<reason>/` before writing, so either choice is reversible
(`p5r-sync restore <id>` on the PC).
