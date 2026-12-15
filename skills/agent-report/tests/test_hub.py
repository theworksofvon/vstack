import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "bin" / "agent-report"

FAKE_T3 = """#!/bin/sh
printf '%s\\n' "$@" > "$T3_FAKE_DIR/args"
cat > "$T3_FAKE_DIR/stdin"
echo '{"thread":{"threadId":"th-9","link":"https://app.t3.codes/threads/env/th-9"}}'
"""


class Machine:
    """One machine: its own home, database, config, name, and fake t3."""

    def __init__(self, root: Path, name: str):
        self.home = root / name
        self.home.mkdir()
        fake = self.home / "t3"
        fake.write_text(FAKE_T3)
        fake.chmod(0o755)
        self.env = {
            "PATH": os.environ["PATH"],
            "HOME": str(self.home),
            "AGENT_REPORT_DB": str(self.home / "reports.db"),
            "AGENT_REPORT_CONFIG": str(self.home / "config.json"),
            "AGENT_REPORT_MACHINE": name,
            "T3CODE_CLI_PATH": str(fake),
            "T3_FAKE_DIR": str(self.home),
        }

    def run(self, *args, stdin=None, check=True):
        result = subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            cwd=self.home,
            env=self.env,
            input=stdin,
            text=True,
            capture_output=True,
        )
        if check and result.returncode != 0:
            raise AssertionError(result.stderr or result.stdout)
        return result

    def spawn(self, *args):
        return subprocess.Popen(
            [sys.executable, str(SCRIPT), *args],
            cwd=self.home,
            env=self.env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait_for(port):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
            return
        except OSError:
            time.sleep(0.05)
    raise AssertionError(f"nothing listens on {port}")


class HubTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.hub = Machine(root, "hub-box")
        self.laptop = Machine(root, "laptop")
        self.hub.run("hub", "init", "--host", "hub-box.tailnet.ts.net")
        self.token = self.hub.run("hub", "token").stdout.strip()
        self.port = free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        self.processes = []

    def tearDown(self):
        for process in self.processes:
            process.terminate()
            process.wait(timeout=5)
        self.tmp.cleanup()

    def start_hub(self):
        self.processes.append(self.hub.spawn("serve", "--port", str(self.port)))
        wait_for(self.port)

    def join(self):
        self.laptop.run("hub", "join", self.url, stdin=self.token + "\n")

    def call(self, method, path, body=None, headers=None):
        request = urllib.request.Request(
            self.url + path,
            data=None if body is None else json.dumps(body).encode(),
            method=method,
            headers={"Content-Type": "application/json"} | (headers or {}),
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as err:
            with err:
                return err.code, json.loads(err.read())

    def add_on_laptop(self, title="uv missing"):
        return self.laptop.run(
            "add",
            "--title",
            title,
            "--detail",
            "uv: command not found",
            "--repo",
            "dotfiles",
        ).stdout

    def test_a_report_from_a_client_lands_on_the_hub(self):
        self.start_hub()
        self.join()
        self.assertIn("filed report #1", self.add_on_laptop())

        _, report = self.call("GET", "/api/reports/1")
        self.assertEqual(report["machines"], ["laptop"])
        self.assertTrue(report["machine_platforms"]["laptop"])
        self.assertIn("uv missing", self.laptop.run("list").stdout)

    def test_reports_wait_on_the_client_while_the_hub_is_down(self):
        self.start_hub()
        self.join()
        down = self.processes.pop()
        down.terminate()
        down.wait(timeout=5)

        self.assertIn("queued for the hub", self.add_on_laptop())
        self.start_hub()
        self.assertIn("sent 1", self.laptop.run("sync").stdout)
        self.assertIn("sent 0", self.laptop.run("sync").stdout)
        _, data = self.call("GET", "/api/reports")
        self.assertEqual(data["summary"]["open"], 1)

    def test_joining_sends_the_reports_already_on_the_client(self):
        self.add_on_laptop("old local problem")
        self.start_hub()
        self.join()
        _, data = self.call("GET", "/api/reports")
        self.assertEqual([r["title"] for r in data["reports"]], ["old local problem"])

    def test_the_dashboard_starts_the_thread_on_the_machine_that_reported(self):
        self.start_hub()
        self.join()
        self.add_on_laptop()
        self.processes.append(self.laptop.spawn("worker"))
        time.sleep(1)  # the worker's first poll is now held open on the hub

        started = time.monotonic()
        status, thread = self.call(
            "POST",
            "/api/reports/1/launch",
            {"mode": "investigate", "provider": "codex", "model": "gpt-6.3-astra"},
        )
        self.assertEqual(status, 200, thread)
        self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(thread["machine"], "laptop")
        self.assertIn("You run on laptop", (self.laptop.home / "stdin").read_text())
        self.assertFalse((self.hub.home / "stdin").exists())
        _, report = self.call("GET", "/api/reports/1")
        self.assertEqual(report["threads"][0]["machine"], "laptop")
        _, machines = self.call("GET", "/api/machines")
        laptop = [m for m in machines["machines"] if m["machine"] == "laptop"][0]
        self.assertTrue(laptop["online"])

    def test_an_idle_poll_waits_then_returns_nothing(self):
        self.start_hub()
        started = time.monotonic()
        status, answer = self.call(
            "GET",
            "/api/worker/launches?machine=laptop&platform=macos&wait=1",
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual((status, answer["launches"]), (200, []))
        self.assertGreaterEqual(time.monotonic() - started, 1)
        _, machines = self.call("GET", "/api/machines")
        self.assertIn(
            "laptop", [m["machine"] for m in machines["machines"] if m["online"]]
        )

    def test_close_on_a_client_closes_the_hub_report(self):
        self.start_hub()
        self.join()
        self.add_on_laptop()
        self.laptop.run("close", "1", "--note", "fixed")
        _, report = self.call("GET", "/api/reports/1")
        self.assertEqual((report["status"], report["close_note"]), ("closed", "fixed"))

    def test_worker_routes_need_the_token(self):
        self.start_hub()
        status, _ = self.call("POST", "/api/ingest", {"sightings": []})
        self.assertEqual(status, 401)
        status, _ = self.call(
            "POST",
            "/api/ingest",
            {"sightings": []},
            {"Authorization": "Bearer wrong"},
        )
        self.assertEqual(status, 401)

    def test_the_hub_serves_its_tailnet_name_and_refuses_others(self):
        self.start_hub()
        ok, _ = self.call(
            "GET", "/api/reports", headers={"Host": "hub-box.tailnet.ts.net:8443"}
        )
        bad, _ = self.call("GET", "/api/reports", headers={"Host": "evil.example"})
        self.assertEqual((ok, bad), (200, 403))

    def test_a_client_does_not_serve_its_own_dashboard(self):
        self.start_hub()
        self.join()
        result = self.laptop.run("serve", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("open that dashboard", result.stderr)


if __name__ == "__main__":
    unittest.main()
