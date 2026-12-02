import hashlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from p5r_sync.config import Config  # noqa: E402
from p5r_sync.manifest import Entry, Manifest  # noqa: E402
from p5r_sync.service import SyncError, SyncService  # noqa: E402


class ServiceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.save = self.root / "savedata"
        (self.save / "DATA01").mkdir(parents=True)
        (self.save / "DATA01" / "DATA.DAT").write_bytes(b"pc-one")
        self.cfg = Config(
            save_dir=str(self.save),
            data_dir=str(self.root / "data"),
            token="secret",
        )
        self.game = patch("p5r_sync.service.game_running", return_value=False)
        self.game.start()
        self.service = SyncService(self.cfg)

    def tearDown(self):
        self.game.stop()
        self.tmp.cleanup()

    def write(self, data: bytes) -> None:
        (self.save / "DATA01" / "DATA.DAT").write_bytes(data)

    def remote_manifest(self, files: dict[str, bytes], created: int = 999) -> Manifest:
        entries = []
        for rel, data in files.items():
            sha = hashlib.sha256(data).hexdigest()
            self.service.store.put_blob_bytes(sha, data)
            entries.append(Entry(rel, len(data), sha))
        return Manifest("switch", created, tuple(entries))

    def test_baseline_then_pc_change_is_stored(self):
        self.assertEqual(self.service.tick(), "baseline")
        first = self.service.store.meta()["latest"]
        self.assertIsNotNone(first)

        self.write(b"pc-two")
        self.assertEqual(self.service.tick(), "pushed")
        meta = self.service.store.meta()
        self.assertNotEqual(meta["latest"], first)
        self.assertEqual(meta["latest"], meta["applied"])
        status = self.service.status()
        self.assertTrue(status["in_sync"])
        self.assertEqual(status["latest"]["files"], 1)

    def test_remote_snapshot_is_applied(self):
        self.service.tick()
        base = self.service.store.meta()["latest"]
        remote = self.remote_manifest({"DATA01/DATA.DAT": b"from-switch"})
        self.service.store.add_snapshot(remote, base=base)

        self.assertEqual(self.service.tick(), "applied")
        self.assertEqual((self.save / "DATA01" / "DATA.DAT").read_bytes(), b"from-switch")
        self.assertEqual(self.service.store.meta()["applied"], remote.id)

    def test_pc_change_wins_and_records_conflict(self):
        self.service.tick()
        base = self.service.store.meta()["latest"]
        remote = self.remote_manifest({"DATA01/DATA.DAT": b"from-switch"})
        self.service.store.add_snapshot(remote, base=base)
        self.write(b"pc-edited-offline")

        self.assertEqual(self.service.tick(), "pushed")
        status = self.service.status()
        self.assertEqual((self.save / "DATA01" / "DATA.DAT").read_bytes(), b"pc-edited-offline")
        self.assertIsNotNone(status["conflict"])
        self.assertEqual(status["conflict"]["remote"], remote.id)
        self.assertFalse(status["in_sync"])

        self.service.resolve("switch")
        self.assertEqual((self.save / "DATA01" / "DATA.DAT").read_bytes(), b"from-switch")
        self.assertIsNone(self.service.store.meta()["conflict"])
        self.assertTrue(self.service.status()["in_sync"])

    def test_apply_refuses_to_clobber_local_edits(self):
        self.service.tick()
        base = self.service.store.meta()["latest"]
        remote = self.remote_manifest({"DATA01/DATA.DAT": b"from-switch"})
        self.service.store.add_snapshot(remote, base=base)
        self.write(b"pc-edited")

        self.assertEqual(self.service.apply_snapshot(remote.id), "conflict")
        self.assertEqual((self.save / "DATA01" / "DATA.DAT").read_bytes(), b"pc-edited")

    def test_actions_refused_while_game_runs(self):
        self.service.tick()
        with patch("p5r_sync.service.game_running", return_value=True):
            with self.assertRaises(SyncError):
                self.service.push_local()
            with self.assertRaises(SyncError):
                self.service.pull()

    def test_push_creates_new_snapshot(self):
        self.service.tick()
        self.write(b"after-playing")
        snapshot = self.service.push_local()
        self.assertEqual(self.service.store.meta()["latest"], snapshot)
        self.assertTrue(self.service.status()["in_sync"])

    def test_empty_save_folder_does_not_wipe_history(self):
        self.service.tick()
        latest = self.service.store.meta()["latest"]
        for path in sorted(self.save.rglob("*"), reverse=True):
            path.unlink() if path.is_file() else path.rmdir()

        self.assertEqual(self.service.tick(), "no-saves")
        self.assertEqual(self.service.store.meta()["latest"], latest)
        self.assertFalse((self.save / "DATA01" / "DATA.DAT").exists())


if __name__ == "__main__":
    unittest.main()
