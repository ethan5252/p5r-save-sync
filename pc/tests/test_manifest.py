import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from p5r_sync.manifest import (  # noqa: E402
    Entry,
    Manifest,
    ManifestError,
    parse_wire,
    manifest_id,
    scan_directory,
)


def sha(text: str) -> str:
    import hashlib

    return hashlib.sha256(text.encode()).hexdigest()


class ManifestWireTest(unittest.TestCase):
    def make(self) -> Manifest:
        return Manifest(
            origin="pc",
            created=1764678000,
            entries=(
                Entry("DATA01/DATA.DAT", 3, sha("abc")),
                Entry("SYSTEM/SYSTEM.DAT", 3, sha("sys")),
            ),
        )

    def test_round_trip(self):
        manifest = self.make()
        parsed = parse_wire(manifest.to_wire())
        self.assertEqual(parsed, manifest)
        self.assertEqual(parsed.id, manifest.id)

    def test_id_ignores_metadata_and_order(self):
        manifest = self.make()
        shuffled = Manifest(
            origin="switch",
            created=1,
            entries=tuple(reversed(manifest.entries)),
        )
        self.assertEqual(shuffled.id, manifest.id)

    def test_id_changes_with_content(self):
        manifest = self.make()
        changed = Manifest(
            "pc",
            manifest.created,
            (Entry("DATA01/DATA.DAT", 3, sha("xyz")),) + manifest.entries[1:],
        )
        self.assertNotEqual(changed.id, manifest.id)

    def test_rejects_traversal(self):
        body = (
            "p5rsync 1\ncreated 0\norigin pc\ncount 1\n"
            f"{sha('x')} 1 ../../etc/passwd\n"
        ).encode()
        with self.assertRaises(ManifestError):
            parse_wire(body)

    def test_rejects_absolute_and_backslash_paths(self):
        for path in ("/etc/passwd", "DATA01\\DATA.DAT", "DATA01/../x", "DATA01//X"):
            body = (
                f"p5rsync 1\ncreated 0\norigin pc\ncount 1\n{sha('x')} 1 {path}\n"
            ).encode()
            with self.assertRaises(ManifestError, msg=path):
                parse_wire(body)

    def test_rejects_bad_count_and_duplicates(self):
        entry = f"{sha('x')} 1 DATA01/DATA.DAT\n"
        for body in (
            f"p5rsync 1\ncreated 0\norigin pc\ncount 2\n{entry}",
            f"p5rsync 1\ncreated 0\norigin pc\ncount 1\n{entry}{entry}",
            f"p5rsync 2\ncreated 0\norigin pc\ncount 0\n",
            f"p5rsync 1\ncreated 0\norigin pc\ncount 1\nzz 1 DATA01/DATA.DAT\n",
        ):
            with self.assertRaises(ManifestError, msg=body):
                parse_wire(body.encode())

    def test_empty_manifest(self):
        manifest = parse_wire(b"p5rsync 1\ncreated 0\norigin pc\ncount 0\n")
        self.assertEqual(manifest.entries, ())
        self.assertEqual(manifest_id(manifest.entries), manifest.id)


class ScanTest(unittest.TestCase):
    def test_scan_hashes_and_excludes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "savedata"
            (root / "DATA01").mkdir(parents=True)
            (root / "SYSTEM").mkdir()
            (root / "DATA01" / "DATA.DAT").write_bytes(b"save-one")
            (root / "SYSTEM" / "SYSTEM.DAT").write_bytes(b"settings")
            (root / ".DS_Store").write_bytes(b"noise")
            (root / "DATA02").mkdir()
            (root / "DATA02" / "DATA.DAT.tmp").write_bytes(b"partial")

            entries, created = scan_directory(root, (".DS_Store", "*.tmp"))
            self.assertEqual(
                [e.path for e in entries],
                ["DATA01/DATA.DAT", "SYSTEM/SYSTEM.DAT"],
            )
            self.assertEqual(entries[0].sha256, sha("save-one"))
            self.assertEqual(entries[0].size, 8)
            self.assertGreater(created, 0)

    def test_missing_folder(self):
        with self.assertRaises(ManifestError):
            scan_directory("/nonexistent/p5r/savedata")


if __name__ == "__main__":
    unittest.main()
