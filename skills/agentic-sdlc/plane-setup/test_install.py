import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import install


class Install(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()

    def write(self, path, text):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    def read(self, path):
        return (self.root / path).read_text(encoding="utf-8")

    def run_install(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = install.main(["--root", str(self.root)] + list(argv))
        return code, out.getvalue()

    def test_a_bare_repository_gets_everything(self):
        code, _ = self.run_install("--project", "APP", "--source", "my-app", "--module", "UI")
        self.assertEqual(0, code)
        self.assertEqual(
            {"project": "APP", "source": "my-app", "modules": ["UI"], "rules": "docs/agents/plane-rules.md"},
            json.loads(self.read(".agents/plane.json")),
        )
        for path in (
            "docs/agents/plane-rules.md",
            ".claude/agents/ticket-worker.md",
            ".claude/agents/ticket-reviewer.md",
            ".github/workflows/ticket-check.yml",
            ".github/workflows/ticket-close.yml",
        ):
            self.assertTrue((self.root / path).is_file(), path)
        self.assertIn("Ticket: APP-12", self.read(".github/pull_request_template.md"))
        self.assertEqual({"SessionStart", "Stop"}, set(json.loads(self.read(".claude/settings.json"))["hooks"]))
        self.assertIn("plane", json.loads(self.read(".mcp.json"))["mcpServers"])

    def test_a_second_run_changes_nothing(self):
        self.run_install("--project", "APP")
        _, out = self.run_install()
        self.assertNotIn("created", out)
        self.assertNotIn("updated", out)

    def test_project_files_are_kept_and_agents_are_refreshed(self):
        self.run_install("--project", "APP")
        self.write("docs/agents/plane-rules.md", "mine")
        self.write(".github/workflows/ticket-close.yml", "mine")
        self.write(".claude/agents/ticket-worker.md", "old")
        self.run_install("--project", "OTHER")
        self.assertEqual("mine", self.read("docs/agents/plane-rules.md"))
        self.assertEqual("mine", self.read(".github/workflows/ticket-close.yml"))
        self.assertNotEqual("old", self.read(".claude/agents/ticket-worker.md"))
        self.assertIn('"APP"', self.read(".agents/plane.json"))

    def test_hooks_and_servers_are_added_beside_the_others(self):
        self.write(".claude/settings.json", json.dumps({"hooks": {"Stop": [{"hooks": []}]}, "keep": 1}))
        self.write(".mcp.json", json.dumps({"mcpServers": {"other": {}}}))
        self.run_install("--project", "APP")
        settings = json.loads(self.read(".claude/settings.json"))
        self.assertEqual((1, 2), (settings["keep"], len(settings["hooks"]["Stop"])))
        self.assertEqual({"other", "plane"}, set(json.loads(self.read(".mcp.json"))["mcpServers"]))

    def test_a_job_that_is_done_elsewhere_is_not_added_and_an_old_path_is_told(self):
        self.write(".github/workflows/ci.yml", "run: python3 .github/scripts/ticket_check.py check")
        _, out = self.run_install("--project", "APP")
        self.assertFalse((self.root / ".github/workflows/ticket-check.yml").exists())
        self.assertIn("ci.yml still runs", out)

    def test_broken_json_stops_before_anything_is_written(self):
        self.write(".mcp.json", "{")
        code, out = self.run_install("--project", "APP")
        self.assertEqual(1, code)
        self.assertIn("not valid JSON", out)
        self.assertFalse((self.root / ".agents").exists())

    def test_a_key_is_needed_the_first_time(self):
        self.assertEqual(1, self.run_install()[0])


if __name__ == "__main__":
    unittest.main()
