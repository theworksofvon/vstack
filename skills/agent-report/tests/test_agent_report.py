import json
import os
import subprocess
import sys
import tempfile
import unittest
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
            [s["agent"] for s in shown["sightings"]], ["claude-code", "codex"]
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


if __name__ == "__main__":
    unittest.main()
