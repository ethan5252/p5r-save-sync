import hashlib
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from p5r_sync.manifest import Entry, Manifest  # noqa: E402
from p5r_sync.store import MissingBlobs, StaleBase, Store, StoreError  # noqa: E402


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.save = self.root / "savedata"
        self.save.mkdir()
        (self.save / "DATA01").mkdir()
        (self.save / "DATA01" / "DATA.DAT").write_bytes(b"old-save")
        self.store = Store(self.root / "data", self.save, delete_extras=True)

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, data: bytes) -> Entry:
        sha = digest(data)
        self.store.put_blob_bytes(sha, data)
        return Entry("DATA01/DATA.DAT", len(data), sha)

    def local_manifest(self, origin="pc") -> Manifest:
        entries, created = self.store.scan_local()
        return Manifest(origin, created, tuple(entries))

    def test_blob_hash_is_checked(self):
        with self.assertRaises(StoreError):
            self.store.put_blob_bytes(digest(b"a"), b"b")

    def test_missing_blobs_are_reported(self):
        # A manifest referencing an upload that never happened must be refused.
        ghost = Entry("DATA01/DATA.DAT", 1, digest(b"ghost"))
        with self.assertRaises(MissingBlobs):
            self.store.add_snapshot(
                Manifest("switch", 10, (ghost,)), base=None
            )
        self.assertEqual(self.store.meta()["latest"], None)

    def test_snapshot_apply_and_backup(self):
        first = self.local_manifest()
        self.store.add_snapshot(first, base=None, local_matches=True, capture=True)
        self.assertEqual(self.store.meta()["latest"], first.id)
        self.assertEqual(self.store.meta()["applied"], first.id)

        new_data = b"new-save"
        entry = self.put(new_data)
        manifest = Manifest("switch", 100, (entry,))
        self.store.add_snapshot(manifest, base=first.id)
        self.store.apply(manifest)

        self.assertEqual((self.save / "DATA01" / "DATA.DAT").read_bytes(), new_data)
        self.assertEqual(self.store.meta()["applied"], manifest.id)
        backups = list((self.root / "data" / "backups").iterdir())
        self.assertEqual(len(backups), 1)
        self.assertEqual(
            (backups[0] / "DATA01" / "DATA.DAT").read_bytes(), b"old-save"
        )

    def test_apply_removes_deleted_slots(self):
        first = self.local_manifest()
        self.store.add_snapshot(first, base=None, local_matches=True, capture=True)
        (self.save / "DATA02").mkdir()
        (self.save / "DATA02" / "DATA.DAT").write_bytes(b"slot-two")

        data = b"only-one-slot"
        manifest = Manifest("switch", 5, (self.put(data),))
        self.store.add_snapshot(manifest, base=first.id)
        self.store.apply(manifest)

        self.assertFalse((self.save / "DATA02").exists())
        self.assertEqual((self.save / "DATA01" / "DATA.DAT").read_bytes(), data)

    def test_stale_base_is_refused(self):
        first = self.local_manifest()
        self.store.add_snapshot(first, base=None, local_matches=True, capture=True)

        second = Manifest("switch", 20, (self.put(b"second"),))
        self.store.add_snapshot(second, base=first.id)

        third = Manifest("pc", 30, (self.put(b"third"),))
        with self.assertRaises(StaleBase):
            self.store.add_snapshot(third, base=first.id)

    def test_snapshot_ids_survive_reload(self):
        first = self.local_manifest()
        self.store.add_snapshot(first, base=None, local_matches=True, capture=True)
        reloaded = self.store.latest()
        self.assertEqual(reloaded.id, first.id)
        # mtimes are not part of the wire format, so compare the real identity.
        self.assertEqual(
            [(e.path, e.size, e.sha256) for e in reloaded.entries],
            [(e.path, e.size, e.sha256) for e in first.entries],
        )

    def test_gc_keeps_referenced_blobs(self):
        first = self.local_manifest()
        self.store.add_snapshot(first, base=None, local_matches=True, capture=True)
        self.store.put_blob_bytes(digest(b"orphan"), b"orphan")
        self.store.gc()
        self.assertFalse(self.store.has_blob(digest(b"orphan")))
        for entry in first.entries:
            self.assertTrue(self.store.has_blob(entry.sha256))


if __name__ == "__main__":
    unittest.main()
