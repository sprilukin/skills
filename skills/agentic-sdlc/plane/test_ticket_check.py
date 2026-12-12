import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import ticket_check

ticket_check.configure("APP")


class TicketLine(unittest.TestCase):
    def fails(self, description, branch):
        with self.assertRaises(ticket_check.TicketError) as raised:
            ticket_check.check(description, branch)
        return raised.exception.message

    def test_named_ticket_matching_the_branch_passes(self):
        self.assertIn("APP-12", ticket_check.check("## What\n\nTicket: APP-12\n", "feat/APP-12-landscape-preview"))

    def test_fix_branch_with_matching_ticket_passes(self):
        ticket_check.check("Ticket: APP-7", "fix/APP-7-crash-on-rotate")

    def test_line_in_a_comment_is_missing(self):
        message = self.fails("<!--\nTicket: APP-12\n-->\n", "feat/APP-12-thing")
        self.assertIn("no `Ticket:` line", message)

    def test_line_in_a_code_block_is_missing(self):
        message = self.fails("```\nTicket: APP-12\n```\n", "fix/APP-12-thing")
        self.assertIn("no `Ticket:` line", message)

    def test_edited_description_uses_the_new_line(self):
        self.fails("Ticket: APP-1", "feat/APP-2-thing")
        ticket_check.check("Ticket: APP-2", "feat/APP-2-thing")

    def test_two_lines_fail_and_name_both(self):
        message = self.fails("Ticket: APP-1\nTicket: APP-2\n", "feat/APP-1-thing")
        self.assertIn("2 `Ticket:` lines", message)
        self.assertIn("APP-1", message)
        self.assertIn("APP-2", message)

    def test_missing_line_on_a_feature_branch_fails_with_an_example(self):
        message = self.fails("Nothing here", "feat/APP-1-thing")
        self.assertIn("feat/ or fix/", message)
        self.assertIn("Ticket: APP-12", message)

    def test_missing_line_on_a_chore_branch_passes(self):
        self.assertIn("does not need one", ticket_check.check("Nothing here", "chore/tidy-up"))

    def test_none_on_a_fix_branch_fails(self):
        message = self.fails("Ticket: none", "fix/APP-3-thing")
        self.assertIn("Ticket: none", message)
        self.assertIn("File the ticket", message)

    def test_none_on_a_chore_branch_passes(self):
        ticket_check.check("Ticket: none", "chore/plane-ticket-workflow")

    def test_ticket_that_differs_from_the_branch_fails_and_shows_both(self):
        message = self.fails("Ticket: APP-9", "fix/APP-7-crash-on-rotate")
        self.assertIn("APP-9", message)
        self.assertIn("APP-7", message)

    def test_branch_without_a_number_fails_with_the_branch_form(self):
        message = self.fails("Ticket: APP-9", "feat/landscape-preview")
        self.assertIn("feat/APP-<number>-<slug>", message)

    def test_ticket_on_another_branch_is_not_compared(self):
        ticket_check.check("Ticket: APP-9", "chore/tidy-up")

    def test_malformed_value_fails_quoted_with_the_form(self):
        for value in ("12", "APP-0", "app-12", "APP-12 and APP-13", "TBD"):
            message = self.fails("Ticket: " + value, "chore/x")
            self.assertIn(repr(value), message)
            self.assertIn("Ticket: APP-<number>", message)

    def test_indented_line_is_not_a_line(self):
        self.assertIn("no `Ticket:` line", self.fails("    Ticket: APP-1", "fix/APP-1-x"))


class AsCiRunsIt(unittest.TestCase):
    """A fresh process, which nothing has configured."""

    def run_script(self, config):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = Path(temp.name) / "plane.json"
        if config:
            path.write_text(json.dumps(config))
        env = dict(os.environ, PLANE_CONFIG=str(path), PR_BODY="Ticket: WEB-3", BRANCH="fix/WEB-3-x")
        env.pop("GITHUB_STEP_SUMMARY", None)
        script = Path(ticket_check.__file__)
        return subprocess.run(
            [sys.executable, "-B", str(script), "check"], env=env, stdout=subprocess.PIPE, universal_newlines=True
        )

    def test_the_key_comes_from_the_config(self):
        done = self.run_script({"project": "WEB", "source": "web"})
        self.assertEqual((0, True), (done.returncode, "Ticket WEB-3." in done.stdout))

    def test_a_missing_config_fails_and_says_so(self):
        done = self.run_script(None)
        self.assertEqual((1, True), (done.returncode, "plane-setup" in done.stdout))


class EntryPoint(unittest.TestCase):
    def run_check(self, **env):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        summary = Path(temp.name) / "summary.md"
        env = dict(env, GITHUB_STEP_SUMMARY=str(summary))
        log = io.StringIO()
        with contextlib.redirect_stdout(log):
            code = ticket_check.run(env)
        return code, log.getvalue(), summary.read_text() if summary.exists() else ""

    def test_failure_goes_to_log_annotation_and_summary(self):
        code, log, summary = self.run_check(PR_BODY="", BRANCH="feat/APP-1-x")
        self.assertEqual(code, 1)
        self.assertIn("What is wrong:", log)
        self.assertIn("::error title=Ticket::", log)
        self.assertIn("What to change:", summary)

    def test_pass_exits_zero(self):
        code, log, _ = self.run_check(PR_BODY="Ticket: APP-1", BRANCH="feat/APP-1-x")
        self.assertEqual(code, 0)
        self.assertIn("APP-1", log)

    def test_unknown_command_is_refused(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(ticket_check.main(["plan"]), 2)


if __name__ == "__main__":
    unittest.main()
