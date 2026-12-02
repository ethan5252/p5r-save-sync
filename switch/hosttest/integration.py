#!/usr/bin/env python3
"""Drive the real PC daemon with the C client's network code.

`netcheck` is compiled from the same source as the Switch NRO's HTTP and
manifest layers, so this checks the wire format, header handling, blob upload
and snapshot commit against the actual daemon.
"""

from __future__ import annotations

import json
import os
import pathlib
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PC = ROOT / "pc"


def free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def wait_for_ping(port: int, token: str, timeout: float = 15.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/v1/ping",
            headers={"X-P5R-Token": token},
        )
        try:
            with urllib.request.urlopen(request, timeout=1) as response:
                if response.status == 200:
                    return True
        except Exception:  # noqa: BLE001 - the daemon is still starting
            time.sleep(0.1)
    return False


def api_status(port: int, token: str) -> dict:
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/v1/status",
        headers={"X-P5R-Token": token},
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        return json.loads(response.read())


def run_netcheck(port: int, token: str, folder: pathlib.Path, mode: str) -> str:
    result = subprocess.run(
        [str(HERE / "netcheck"), "127.0.0.1", str(port), token, str(folder), mode],
        capture_output=True,
        text=True,
        timeout=60,
    )
    if result.returncode != 0:
        raise AssertionError(
            f"netcheck {mode} failed\nstdout: {result.stdout}\nstderr: {result.stderr}"
        )
    print(f"netcheck {mode}: {result.stdout.strip()}")
    return result.stdout


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        pc_save = root / "pc-savedata"
        (pc_save / "DATA01").mkdir(parents=True)
        (pc_save / "DATA01" / "DATA.DAT").write_bytes(b"pc-original")
        (pc_save / "SYSTEM").mkdir()
        (pc_save / "SYSTEM" / "SYSTEM.DAT").write_bytes(b"shared-system")

        switch_save = root / "switch-save"
        (switch_save / "DATA01").mkdir(parents=True)
        (switch_save / "DATA01" / "DATA.DAT").write_bytes(b"switch-original")
        (switch_save / "SYSTEM").mkdir()
        (switch_save / "SYSTEM" / "SYSTEM.DAT").write_bytes(b"shared-system")

        env = dict(
            os.environ,
            XDG_CONFIG_HOME=str(root / "config"),
            XDG_DATA_HOME=str(root / "data"),
        )
        port = free_port()
        subprocess.run(
            [
                sys.executable,
                str(PC / "p5r-sync"),
                "init",
                "--save-dir",
                str(pc_save),
                "--port",
                str(port),
            ],
            env=env,
            check=True,
            capture_output=True,
        )
        config = json.loads((root / "config" / "p5r-sync" / "config.json").read_text())
        token = config["token"]

        daemon = subprocess.Popen(
            [sys.executable, str(PC / "p5r-sync"), "daemon"],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        try:
            assert wait_for_ping(port, token), "daemon never answered /ping"

            output = run_netcheck(port, token, switch_save, "push")
            assert "http=200" in output, output
            assert (pc_save / "DATA01" / "DATA.DAT").read_bytes() == b"switch-original"
            assert (pc_save / "SYSTEM" / "SYSTEM.DAT").read_bytes() == b"shared-system"

            output = run_netcheck(port, token, switch_save, "push")
            assert "in-sync" in output, output

            (pc_save / "DATA01" / "DATA.DAT").write_bytes(b"pc-after-playing")

            deadline = time.time() + 20
            while time.time() < deadline:
                status = api_status(port, token)
                if status["in_sync"] and status["latest"]["origin"] == "pc":
                    break
                time.sleep(0.25)
            else:
                raise AssertionError("the daemon never stored the PC change")

            output = run_netcheck(port, token, switch_save, "pull")
            assert "pull http=200" in output, output
            assert (switch_save / "DATA01" / "DATA.DAT").read_bytes() == b"pc-after-playing"
            print("integration: ok")
        finally:
            daemon.terminate()
            try:
                daemon.wait(timeout=5)
            except subprocess.TimeoutExpired:
                daemon.kill()
            log = daemon.stdout.read() if daemon.stdout else ""
            print("daemon log:")
            print("\n".join(log.strip().splitlines()[-8:]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
