import hashlib
import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from p5r_sync.config import Config  # noqa: E402
from p5r_sync.manifest import Entry, Manifest, parse_wire  # noqa: E402
from p5r_sync.server import SyncHTTPServer  # noqa: E402
from p5r_sync.service import SyncService  # noqa: E402

TOKEN = "test-token"


class ServerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.save = self.root / "savedata"
        (self.save / "DATA01").mkdir(parents=True)
        (self.save / "DATA01" / "DATA.DAT").write_bytes(b"pc-save")
        self.cfg = Config(
            save_dir=str(self.save), data_dir=str(self.root / "data"), token=TOKEN
        )
        self.game = patch("p5r_sync.service.game_running", return_value=False)
        self.game.start()
        self.service = SyncService(self.cfg)
        self.httpd = SyncHTTPServer(("127.0.0.1", 0), self.service, TOKEN)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)
        self.game.stop()
        self.tmp.cleanup()

    def request(self, method, path, body=None, token=TOKEN, headers=None):
        req = urllib.request.Request(self.base + path, data=body, method=method)
        if token:
            req.add_header("X-P5R-Token", token)
        for key, value in (headers or {}).items():
            req.add_header(key, value)
        try:
            with urllib.request.urlopen(req, timeout=10) as response:
                return response.status, response.read(), dict(response.headers)
        except urllib.error.HTTPError as exc:
            with exc:
                return exc.code, exc.read(), dict(exc.headers)

    # ------------------------------------------------------------------ tests
    def test_ping_requires_token(self):
        code, _, _ = self.request("GET", "/api/v1/ping")
        self.assertEqual(code, 200)
        code, _, _ = self.request("GET", "/api/v1/ping", token=None)
        self.assertEqual(code, 401)
        code, _, _ = self.request("GET", "/api/v1/ping", token="wrong")
        self.assertEqual(code, 401)

    def test_empty_server_has_no_manifest(self):
        code, _, headers = self.request("GET", "/api/v1/manifest")
        self.assertEqual(code, 404)
        self.assertEqual(headers.get("X-P5R-Latest"), "")

    def test_manifest_and_blob_download(self):
        snapshot = self.service.push_local()
        code, body, headers = self.request("GET", "/api/v1/manifest")
        self.assertEqual(code, 200)
        self.assertEqual(headers["X-P5R-Snapshot"], snapshot)
        manifest = parse_wire(body)
        self.assertEqual(manifest.id, snapshot)

        entry = manifest.entries[0]
        code, blob, headers = self.request("GET", f"/api/v1/blob/{entry.sha256}")
        self.assertEqual(code, 200)
        self.assertEqual(blob, b"pc-save")
        self.assertEqual(int(headers["Content-Length"]), len(blob))

        code, body, _ = self.request("GET", f"/api/v1/manifest?have={snapshot}")
        self.assertEqual(code, 204)
        self.assertEqual(body, b"")

    def test_switch_upload_updates_pc_saves(self):
        base = self.service.push_local()
        new_data = b"from-the-switch"
        sha = hashlib.sha256(new_data).hexdigest()

        code, _, _ = self.request("PUT", f"/api/v1/blob/{sha}", body=new_data)
        self.assertEqual(code, 201)
        manifest = Manifest(
            "switch", 1764678000, (Entry("DATA01/DATA.DAT", len(new_data), sha),)
        )
        code, body, headers = self.request(
            "POST", f"/api/v1/manifest?base={base}", body=manifest.to_wire()
        )
        self.assertEqual(code, 200, body)
        self.assertEqual(headers["X-P5R-Snapshot"], manifest.id)
        self.assertEqual(headers["X-P5R-Applied"], "yes")
        self.assertEqual((self.save / "DATA01" / "DATA.DAT").read_bytes(), new_data)
        self.assertEqual(self.service.status()["latest"]["origin"], "switch")

    def test_stale_base_returns_current_manifest(self):
        base = self.service.push_local()
        newer = b"newer"
        sha = hashlib.sha256(newer).hexdigest()
        self.request("PUT", f"/api/v1/blob/{sha}", body=newer)
        first = Manifest("switch", 10, (Entry("DATA01/DATA.DAT", len(newer), sha),))
        code, _, _ = self.request(
            "POST", f"/api/v1/manifest?base={base}", body=first.to_wire()
        )
        self.assertEqual(code, 200)

        stale = Manifest("pc", 20, (Entry("DATA01/DATA.DAT", len(newer), sha),))
        code, body, headers = self.request(
            "POST", f"/api/v1/manifest?base={base}", body=stale.to_wire()
        )
        self.assertEqual(code, 409)
        self.assertEqual(headers["X-P5R-Reason"], "stale-base")
        self.assertEqual(headers["X-P5R-Snapshot"], first.id)
        self.assertEqual(parse_wire(body).id, first.id)

    def test_missing_blob_is_rejected(self):
        base = self.service.push_local()
        ghost = hashlib.sha256(b"never-uploaded").hexdigest()
        manifest = Manifest("switch", 1, (Entry("DATA01/DATA.DAT", 5, ghost),))
        code, _, headers = self.request(
            "POST", f"/api/v1/manifest?base={base}", body=manifest.to_wire()
        )
        self.assertEqual(code, 412)
        self.assertEqual(headers["X-P5R-Reason"], "missing-blobs")
        self.assertEqual(headers["X-P5R-Missing"], ghost)
        self.assertEqual(self.service.store.meta()["latest"], base)

    def test_blob_hash_mismatch_is_rejected(self):
        claimed = hashlib.sha256(b"expected").hexdigest()
        code, _, _ = self.request("PUT", f"/api/v1/blob/{claimed}", body=b"actual")
        self.assertEqual(code, 400)
        self.assertFalse(self.service.store.has_blob(claimed))

    def test_push_pull_resolve_endpoints(self):
        code, body, _ = self.request("POST", "/api/v1/push")
        self.assertEqual(code, 200)
        snapshot = json.loads(body)["snapshot"]

        (self.save / "DATA01" / "DATA.DAT").write_bytes(b"local-edit")
        code, body, _ = self.request("POST", f"/api/v1/pull?snapshot={snapshot}")
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body)["result"], "applied")
        self.assertEqual((self.save / "DATA01" / "DATA.DAT").read_bytes(), b"pc-save")

    def test_status_and_snapshots(self):
        self.service.push_local()
        code, body, _ = self.request("GET", "/api/v1/status")
        self.assertEqual(code, 200)
        payload = json.loads(body)
        for key in ("save_dir", "local", "latest", "in_sync", "conflict", "snapshots"):
            self.assertIn(key, payload)
        self.assertTrue(payload["in_sync"])

        code, body, _ = self.request("GET", "/api/v1/snapshots")
        self.assertEqual(code, 200)
        self.assertEqual(len(json.loads(body)["snapshots"]), 1)

    def test_dashboard_is_local_only_html(self):
        code, body, headers = self.request("GET", "/", token=None)
        self.assertEqual(code, 200)
        self.assertIn("text/html", headers["Content-Type"])
        self.assertIn(b"P5R Save Sync", body)
        self.assertIn(b"none yet", body)

    def test_unknown_route(self):
        code, _, _ = self.request("GET", "/api/v1/nope")
        self.assertEqual(code, 404)


if __name__ == "__main__":
    unittest.main()
