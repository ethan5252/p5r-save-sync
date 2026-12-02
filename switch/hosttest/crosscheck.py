#!/usr/bin/env python3
"""Check that the C and Python manifest implementations agree exactly.

Run after `make` in this folder. Any drift between the two encoders would make
the Switch and the daemon disagree about whether they are in sync.
"""

from __future__ import annotations

import pathlib
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "pc"))

from p5r_sync.manifest import Manifest, scan_directory, parse_wire  # noqa: E402

HOSTTEST = HERE / "p5r-hosttest"


def run(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(
        [str(HOSTTEST), *args],
        capture_output=True,
        check=check,
        cwd=HERE,
    )


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp) / "savedata"
        (root / "DATA01").mkdir(parents=True)
        (root / "DATA16").mkdir()
        (root / "SYSTEM").mkdir()
        (root / "DATA01" / "DATA.DAT").write_bytes(b"slot one\x00\x01\x02")
        (root / "DATA16" / "DATA.DAT").write_bytes(b"slot sixteen")
        (root / "SYSTEM" / "SYSTEM.DAT").write_bytes(b"settings")
        (root / "empty.dat").write_bytes(b"")
        (root / ".DS_Store").write_bytes(b"noise")
        (root / "DATA01" / "DATA.DAT.tmp").write_bytes(b"partial")

        # C scan -> Python parse
        scan = run("scan", str(root))
        c_wire = scan.stdout
        c_id = scan.stderr.decode().strip().removeprefix("id: ")
        py_manifest = parse_wire(c_wire)
        py_entries, py_newest = scan_directory(root, (".DS_Store", "*.tmp", "desktop.ini", "._*"))
        py_id = Manifest("pc", py_newest, tuple(py_entries)).id

        assert py_manifest.id == py_id, (py_manifest.id, py_id)
        assert c_id == py_id, (c_id, py_id)
        assert [e.path for e in py_manifest.entries] == [
            "DATA01/DATA.DAT",
            "DATA16/DATA.DAT",
            "SYSTEM/SYSTEM.DAT",
            "empty.dat",
        ], [e.path for e in py_manifest.entries]

        # Python build -> C parse
        python_wire = Manifest("switch", 1764678000, tuple(py_entries)).to_wire()
        manifest_file = pathlib.Path(tmp) / "manifest.txt"
        manifest_file.write_bytes(python_wire)
        parsed = run("parse", str(manifest_file))
        lines = parsed.stdout.decode().splitlines()
        assert lines[0] == f"id {py_id}", lines[0]
        assert lines[1] == "origin switch", lines[1]
        assert lines[2] == "created 1764678000", lines[2]
        assert lines[3] == f"count {len(py_entries)}", lines[3]

        # Both sides must reject traversal.
        bad = (
            "p5rsync 1\ncreated 0\norigin pc\ncount 1\n"
            + "a" * 64
            + " 1 ../escape.dat\n"
        )
        (pathlib.Path(tmp) / "bad.txt").write_text(bad)
        rejected = run("parse", str(pathlib.Path(tmp) / "bad.txt"), check=False)
        assert rejected.returncode != 0, "C parser accepted a traversal path"

        print(f"crosscheck: ok (id {py_id[:16]}...)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
