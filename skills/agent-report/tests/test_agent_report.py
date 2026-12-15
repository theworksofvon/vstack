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


class AgentReportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.env = {
            "PATH": os.environ["PATH"],
            "HOME": str(self.root),
            "AGENT_REPORT_DB": str(self.root / "reports.db"),
        }

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args, env=None, check=True):
        result = subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            cwd=self.root,
            text=True,
            capture_output=True,
            env=self.env | (env or {}),
        )
        if check and result.returncode != 0:
            self.fail(result.stderr)
        return result

    def add(self, title, *extra, env=None):
        return self.run_cli(
            "add",
            "--title",
            title,
            "--detail",
            "it broke",
            "--repo",
            "dotfiles",
            *extra,
            env=env,
        )

    def listed(self, *args):
        return json.loads(self.run_cli("list", "--json", *args).stdout)

    def test_same_problem_twice_is_one_report_with_two_sightings(self):
        self.add("mise shim missing for uv", "--tag", "mise", env={"CLAUDECODE": "1"})
        out = self.add(
            "Mise shim missing for UV!",
            "--severity",
            "high",
            "--workaround",
            "used uv from brew",
            env={"CODEX_THREAD_ID": "t1"},
        ).stdout

        self.assertIn("sighting 2", out)
        [report] = self.listed()
        self.assertEqual(report["severity"], "high")
        self.assertEqual(report["workaround"], "used uv from brew")
        shown = json.loads(self.run_cli("show", str(report["id"]), "--json").stdout)
        self.assertEqual(
            [s["agent"] for s in shown["sightings_list"]], ["claude-code", "codex"]
        )

    def test_same_title_in_another_repo_is_a_separate_report(self):
        self.add("vitest config clash")
        self.run_cli(
            "add", "--title", "vitest config clash", "--detail", "x", "--repo", "web"
        )
        self.assertEqual(len(self.listed()), 2)
        self.assertEqual(len(self.listed("--repo", "web")), 1)

    def test_closed_report_leaves_the_open_list_and_a_new_sighting_files_fresh(self):
        self.add("hit cannot send multipart")
        self.run_cli("close", "1", "--note", "added --form to hit")
        self.assertEqual(self.listed(), [])
        self.assertEqual(
            self.listed("--closed")[0]["close_note"], "added --form to hit"
        )

        self.assertIn("filed report #2", self.add("hit cannot send multipart").stdout)

    def test_reopen_refuses_when_the_same_problem_is_already_open(self):
        self.add("broken completion")
        self.run_cli("close", "1")
        self.add("broken completion")
        result = self.run_cli("reopen", "1", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("#2 is already open", result.stderr)

    def test_secrets_are_redacted_before_storage(self):
        self.run_cli(
            "add",
            "--title",
            "auth fails",
            "--repo",
            "x",
            "--detail",
            "sent Authorization: Bearer abc.def and api_key=sk-123",
        )
        stored = self.run_cli("show", "1", "--json").stdout
        self.assertIn("[REDACTED]", stored)
        self.assertNotIn("abc.def", stored)
        self.assertNotIn("sk-123", stored)

    def test_unknown_id_fails_cleanly(self):
        result = self.run_cli("show", "99", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no report #99", result.stderr)


FAKE_T3 = """#!/bin/sh
printf '%s\\n' "$@" > "$T3_FAKE_DIR/args"
cat > "$T3_FAKE_DIR/stdin"
echo '{"thread":{"threadId":"th-1","link":"https://app.t3.codes/threads/env/th-1"}}'
"""


class DashboardServerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        fake = self.root / "t3"
        fake.write_text(FAKE_T3)
        fake.chmod(0o755)
        self.env = {
            "PATH": os.environ["PATH"],
            "HOME": str(self.root),
            "AGENT_REPORT_DB": str(self.root / "reports.db"),
            "T3CODE_CLI_PATH": str(fake),
            "T3_FAKE_DIR": str(self.root),
        }
        subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                "add",
                "--title",
                "uv missing",
                "--detail",
                "uv: command not found",
                "--repo",
                "dotfiles",
            ],
            cwd=self.root,
            env=self.env,
            check=True,
            capture_output=True,
        )
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        self.server = subprocess.Popen(
            [sys.executable, str(SCRIPT), "serve", "--port", str(self.port)],
            cwd=self.root,
            env=self.env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            try:
                socket.create_connection(("127.0.0.1", self.port), timeout=0.2).close()
                break
            except OSError:
                time.sleep(0.05)

    def tearDown(self):
        self.server.terminate()
        self.server.wait(timeout=5)
        self.server.stderr.close()
        self.tmp.cleanup()

    def call(self, method, path, body=None, headers=None):
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=data,
            method=method,
            headers={"Content-Type": "application/json"} | (headers or {}),
        )
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as err:
            with err:
                return err.code, json.loads(err.read())

    def test_list_returns_reports_and_summary(self):
        status, data = self.call("GET", "/api/reports")
        self.assertEqual(status, 200)
        self.assertEqual(data["reports"][0]["title"], "uv missing")
        self.assertEqual(data["summary"]["open"], 1)

    def test_close_then_reopen_round_trips(self):
        status, report = self.call(
            "POST", "/api/reports/1/close", {"note": "fixed in mise"}
        )
        self.assertEqual((status, report["status"]), (200, "closed"))
        self.assertEqual(self.call("GET", "/api/reports")[1]["reports"], [])
        status, report = self.call("POST", "/api/reports/1/reopen")
        self.assertEqual((status, report["status"]), (200, "open"))

    def test_writes_from_another_site_are_refused(self):
        status, _ = self.call(
            "POST", "/api/reports/1/close", {}, {"Origin": "https://evil.example"}
        )
        self.assertEqual(status, 403)
        status, _ = self.call(
            "POST", "/api/reports/1/close", {}, {"Content-Type": "text/plain"}
        )
        self.assertEqual(status, 415)
        self.assertEqual(self.call("GET", "/api/reports/1")[1]["status"], "open")

    def test_launch_sends_the_prompt_to_t3_and_records_the_thread(self):
        status, thread = self.call(
            "POST",
            "/api/reports/1/launch",
            {"mode": "investigate", "provider": "codex", "model": "gpt-6.3-astra"},
        )
        self.assertEqual(status, 200, thread)
        self.assertEqual(thread["link"], "https://app.t3.codes/threads/env/th-1")
        args = (self.root / "args").read_text().split("\n")
        self.assertIn("gpt-6.3-astra", args)
        sent = (self.root / "stdin").read_text()
        self.assertIn("uv: command not found", sent)
        self.assertIn("Do not change any files", sent)
        [recorded] = self.call("GET", "/api/reports/1")[1]["threads"]
        self.assertEqual(recorded["thread_id"], "th-1")

    def test_unknown_report_is_a_json_404(self):
        status, data = self.call("GET", "/api/reports/42")
        self.assertEqual(status, 404)
        self.assertIn("no report #42", data["error"])


if __name__ == "__main__":
    unittest.main()
