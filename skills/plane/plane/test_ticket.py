import contextlib
import datetime
import io
import json
import re
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import ticket

ticket.configure({"project": "APP", "source": "my-app"})

NOW = datetime.datetime(2026, 12, 6, 21, 0, 0)
KEY = "plane_api_very_secret"
BRANCH = "feat/APP-7-landscape-preview"
REPOSITORY = "https://github.com/owner/repo"
STATES = [
    ("Backlog", "backlog"),
    ("Todo", "unstarted"),
    ("In Progress", "started"),
    ("In Review", "started"),
    ("Done", "completed"),
    ("Declined", "cancelled"),
    ("Duplicate", "cancelled"),
]
WAITING = "label-waiting"


class FakePlane:
    """The parts of Plane's API the script uses, behaving as the live instance did."""

    def __init__(self):
        self.items = {}
        self.comments = {}
        self.links = {}
        self.requests = []
        self.failures = []
        self.next_id = 0
        self.admin = True
        self.decisions = {}
        self.relations = {}
        self.intake_status = {}
        self.add(7)

    ME = "member-claude"

    def add(self, number, state="In Progress", labels=(), priority="none", parent=None):
        item = "item-%d" % number
        self.items[item] = {"number": number, "state": state, "labels": list(labels), "priority": priority}
        self.items[item]["parent"] = "item-%d" % parent if parent else None
        self.items[item].update(assignees=[], start_date=None, target_date=None)
        self.comments[item] = []
        self.links[item] = []
        return item

    def new_id(self):
        self.next_id += 1
        return "id-%d" % self.next_id

    def state(self, name):
        group = dict(STATES).get(name, "triage")
        return {"id": "state-" + name, "name": name, "group": group}

    def page(self, results):
        return 200, {"results": results, "next_page_results": False}

    def handle(self, method, path, body):
        self.requests.append((method, path))
        if self.failures:
            return self.failures.pop(0), {"error": "no"}
        path = path.split("?")[0]
        found = re.match(r"^work-items/APP-(\d+)/$", path)
        if found:
            item = "item-" + found.group(1)
            data = self.items.get(item)
            if not data or data["state"] == "Intake":
                return 404, {}
            return 200, {
                "id": item,
                "name": "Ticket %d" % data["number"],
                "priority": data["priority"],
                "description_html": "<p>About %d</p>" % data["number"],
                "project": "proj",
                "state": self.state(data["state"]),
                "labels": data["labels"],
                "assignees": data["assignees"],
                "start_date": data["start_date"],
                "target_date": data["target_date"],
            }
        if path == "projects/proj/work-items/" and method == "GET":
            return self.page(
                [
                    {
                        "sequence_id": data["number"],
                        "name": "Ticket %d" % data["number"],
                        "priority": data["priority"],
                        "state": self.state(data["state"]),
                        "labels": data["labels"],
                        "parent": data["parent"],
                    }
                    for data in self.items.values()
                    if data["state"] != "Intake"
                ]
            )
        if path == "projects/":
            return self.page([{"id": "proj", "identifier": "APP"}])
        if path == "projects/proj/states/":
            return self.page([self.state(name) for name, _ in STATES])
        if path == "projects/proj/labels/":
            return self.page(
                [
                    {"id": WAITING, "name": "waiting-on-you"},
                    {"id": "label-info", "name": "needs-info"},
                    {"id": "label-bug", "name": "type:bug"},
                ]
            )
        if path == "projects/proj/intake-issues/":
            return self.page(
                [
                    {
                        "issue": item,
                        "status": self.intake_status.get(item, -2),
                        "issue_detail": {
                            "sequence_id": data["number"],
                            "name": "Ticket %d" % data["number"],
                            "priority": data["priority"],
                            "labels": data["labels"],
                            "parent": data["parent"],
                            "description_html": "<p>About %d</p>" % data["number"],
                        },
                    }
                    for item, data in self.items.items()
                    if data["state"] == "Intake"
                ]
            )
        found = re.match(r"^projects/proj/intake-issues/(item-\d+)/$", path)
        if found and method == "PATCH":
            item = found.group(1)
            # Plane answers 200 to a member who is no admin, and changes nothing.
            if self.admin:
                self.decisions[item] = body
                if body["status"] == 1:
                    self.items[item]["state"] = "Backlog"
            return 200, {"status": self.decisions.get(item, {}).get("status", -2)}
        found = re.match(r"^projects/proj/work-items/(item-\d+)/relations/$", path)
        if found and method == "POST":
            item = found.group(1)
            # Plane leaves out a ticket in Intake, and a pair that is linked already.
            added = [
                other
                for other in body["issues"]
                if self.items[other]["state"] != "Intake" and (item, other) not in self.relations
            ]
            self.relations.update({(item, other): body["relation_type"] for other in added})
            return 201, [{"id": other} for other in added]
        found = re.match(r"^projects/proj/work-items/(item-\d+)/(?:(comments|links)/(?:([^/]+)/)?)?$", path)
        if not found:
            return 404, {}
        item, kind, entry = found.groups()
        if kind is None and method == "PATCH":
            dates = dict(self.items[item], **body)
            if dates["start_date"] and dates["target_date"] and dates["start_date"] > dates["target_date"]:
                return 400, {}
            for field in ("assignees", "start_date", "target_date"):
                if field in body:
                    self.items[item][field] = body[field]
            if "state" in body:
                self.items[item]["state"] = body["state"][len("state-") :]
            if "labels" in body:
                self.items[item]["labels"] = body["labels"]
            return 200, {}
        rows = (self.comments if kind == "comments" else self.links)[item]
        if method == "GET":
            return self.page([dict(row) for row in rows])
        if method == "POST":
            if kind == "comments" and body.get("external_id"):
                pair = (body["external_source"], body["external_id"])
                if any((c.get("external_source"), c.get("external_id")) == pair for all_ in self.comments.values() for c in all_):
                    return 409, {}
            if kind == "links" and any(row["url"] == body["url"] for row in rows):
                return 400, {}
            rows.append(dict(body, id=self.new_id()))
            return 201, rows[-1]
        row = next(row for row in rows if row["id"] == entry)
        if method == "DELETE":
            rows.remove(row)
            return 204, None
        if kind == "links" and any(other["url"] == body.get("url") for other in rows if other is not row):
            return 400, {}
        row.update(body)
        return 200, row


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def serve(self):
        prefix = "/api/v1/workspaces/space/"
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length)) if length else None
        if self.headers.get("X-API-Key") == KEY and self.path == "/api/v1/users/me/":
            status, answer = 200, {"id": FakePlane.ME}
        elif self.headers.get("X-API-Key") != KEY or not self.path.startswith(prefix):
            status, answer = 401, {}
        else:
            status, answer = self.server.fake.handle(self.command, self.path[len(prefix) :], body)
        raw = json.dumps(answer).encode() if answer is not None else b""
        self.send_response(status)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    do_GET = do_POST = do_PATCH = do_DELETE = serve


def run(*arguments, cwd):
    subprocess.run(["git"] + list(arguments), cwd=str(cwd), check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


class Case(unittest.TestCase):
    """A fake Plane and a checkout of a ticket branch with a pushed `main`."""

    def setUp(self):
        self.fake = FakePlane()
        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.server.fake = self.fake
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.address = "127.0.0.1:%d" % self.server.server_port
        self.env = {
            "PLANE_BASE_URL": "http://" + self.address,
            "PLANE_API_KEY": KEY,
            "PLANE_WORKSPACE_SLUG": "space",
        }
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.repo = root / "work"
        run("init", "--bare", "-q", str(root / "origin.git"), cwd=root)
        run("init", "-q", str(self.repo), cwd=root)
        for name, value in (
            ("user.name", "t"),
            ("user.email", "t@example.com"),
            ("commit.gpgsign", "false"),
            ("core.hooksPath", str(root / "no-hooks")),
        ):
            run("config", name, value, cwd=self.repo)
        run("checkout", "-q", "-b", "main", cwd=self.repo)
        self.commit("README", "start")
        run("remote", "add", "origin", str(root / "origin.git"), cwd=self.repo)
        run("push", "-q", "origin", "main", cwd=self.repo)
        run("checkout", "-q", "-b", BRANCH, cwd=self.repo)
        self.pulls = []
        self.gh_works = True

    def write(self, path, text="x"):
        target = self.repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    def commit(self, path, message, text="x"):
        self.write(path, text)
        run("add", path, cwd=self.repo)
        run("commit", "-q", "-m", message, cwd=self.repo)

    def push(self):
        """Push to the local remote, then give it a web address."""
        local = ticket.git(self.repo, "remote", "get-url", "origin")
        if local.startswith("https://"):
            local = str(self.repo.parent / "origin.git")
        run("remote", "set-url", "origin", local, cwd=self.repo)
        run("push", "-q", "origin", BRANCH, cwd=self.repo)
        run("remote", "set-url", "origin", REPOSITORY + ".git", cwd=self.repo)

    def pull(self, number=12, state="OPEN", body="Ticket: APP-7", branch=BRANCH):
        entry = {
            "number": number,
            "state": state,
            "body": body,
            "headRefName": branch,
            "url": "%s/pull/%d" % (REPOSITORY, number),
        }
        self.pulls.append(entry)
        return entry

    def gh(self, arguments, cwd):
        if not self.gh_works:
            return None
        if arguments[1] == "view":
            return next(pull for pull in self.pulls if str(pull["number"]) == arguments[2])
        found = self.pulls
        if "--head" in arguments:
            found = [p for p in found if p["headRefName"] == arguments[arguments.index("--head") + 1]]
        if arguments[arguments.index("--state") + 1] == "open":
            found = [p for p in found if p["state"] == "OPEN"]
        return found

    def ticket_py(self, *argv, stdin="", env=None):
        context = ticket.Context(
            env=self.env if env is None else env,
            cwd=self.repo,
            ask=self.gh,
            stdin=io.StringIO(stdin),
            shell=lambda: {},
            sleep=lambda seconds: None,
            now=NOW,
        )
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = ticket.main(list(argv), context)
        self.assertNotIn(KEY, out.getvalue())
        self.assertNotIn(self.address, out.getvalue())
        return code, out.getvalue()

    def record(self, *options, text="## Done\n- the preview\n## Next\n- the tests", number=7):
        code, out = self.ticket_py("status", "APP-%d" % number, *options, stdin=text)
        self.assertEqual(0, code, out)
        return out

    def comments(self, number=7):
        return [c["comment_html"] for c in self.fake.comments["item-%d" % number]]

    def links(self, number=7):
        return {link["title"]: link["url"] for link in self.fake.links["item-%d" % number]}

    def state(self, number=7):
        return self.fake.items["item-%d" % number]["state"]

    def labels(self, number=7):
        return self.fake.items["item-%d" % number]["labels"]


class WorkStatus(Case):
    def test_first_status_names_the_branch_worktree_commit_and_change(self):
        self.commit("openspec/changes/preview/tasks.md", "plan", "- [x] one\n- [ ] two\n- not a task\n")
        self.record()
        (body,) = self.comments()
        self.assertTrue(body.startswith("<p><strong>Work status</strong> (2026-12-06 21:00 UTC)</p>"))
        for fact in (
            "Branch: " + BRANCH,
            "Worktree: %s" % self.repo,
            "plan",
            "OpenSpec change: preview, 1 of 2 tasks done (not pushed)",
            "<h4>Done</h4><ul><li><p>the preview</p></li></ul><h4>Next</h4>",
        ):
            self.assertIn(fact, body)
        marker = self.fake.comments["item-7"][0]
        self.assertEqual(("my-app", "work-status:APP-7"), (marker["external_source"], marker["external_id"]))

    def test_later_status_rewrites_the_same_comment(self):
        self.record()
        out = self.record(text="## Done\n- everything")
        (body,) = self.comments()
        self.assertIn("everything", body)
        self.assertNotIn("the preview", body)
        self.assertIn("rewritten", out)

    def test_the_hand_written_comment_is_adopted_and_renamed(self):
        self.fake.comments["item-7"].append(
            {"id": "old", "comment_html": "<p>by hand</p>", "external_source": "my-app", "external_id": "work-status"}
        )
        self.record()
        (comment,) = self.fake.comments["item-7"]
        self.assertEqual(("old", "work-status:APP-7"), (comment["id"], comment["external_id"]))

    def test_a_second_ticket_gets_a_status_of_its_own(self):
        self.fake.add(8)
        run("checkout", "-q", "main", cwd=self.repo)
        self.record()
        self.record(number=8)
        self.assertEqual((1, 1), (len(self.comments(7)), len(self.comments(8))))

    def test_other_comments_are_left_alone(self):
        other = {"id": "mine", "comment_html": "<p>Work status of my own</p>", "external_source": None, "external_id": None}
        self.fake.comments["item-7"].append(dict(other))
        self.record()
        self.assertEqual(other, self.fake.comments["item-7"][0])
        self.assertEqual(2, len(self.comments()))

    def test_uncommitted_and_unpushed_work_is_said_and_nothing_is_committed(self):
        self.commit("a.txt", "work")
        self.write("b.txt")
        head = ticket.git(self.repo, "rev-parse", "HEAD")
        self.record()
        self.assertIn("Work: 1 file not committed, branch not pushed, 1 commit not pushed", self.comments()[0])
        self.assertEqual(head, ticket.git(self.repo, "rev-parse", "HEAD"))
        self.assertEqual("?? b.txt", ticket.git(self.repo, "status", "--porcelain"))
        self.assertEqual({}, self.links())

    def test_a_commit_after_the_push_is_unpushed(self):
        self.push()
        self.commit("a.txt", "work")
        self.record()
        self.assertIn("Work: 1 commit not pushed", self.comments()[0])

    def test_empty_text_records_nothing(self):
        code, out = self.ticket_py("status", "APP-7", stdin=" \n")
        self.assertEqual((1, []), (code, self.fake.requests))
        self.assertIn("stdin", out)

    def test_another_tickets_branch_records_nothing(self):
        self.fake.add(8)
        code, out = self.ticket_py("status", "APP-8", stdin="## Done\n- x")
        self.assertEqual(1, code)
        self.assertIn("APP-7", out)
        self.assertEqual([], self.fake.requests)


class Clickable(Case):
    def test_address_is_a_link_without_the_punctuation_after_it(self):
        self.assertEqual(
            '(see <a href="https://x.test/a?b=1&amp;c=2">https://x.test/a?b=1&amp;c=2</a>).',
            ticket.linkify("(see https://x.test/a?b=1&c=2)."),
        )
        self.assertEqual('"<a href="http://x.test/">http://x.test/</a>"', ticket.linkify('"http://x.test/"'))

    def test_markup_is_shown_as_written(self):
        self.assertEqual("a &lt;b&gt; &amp; c", ticket.linkify("a <b> & c"))
        self.ticket_py("note", "APP-7", stdin="if a < b & c\n- see https://x.test/1.")
        self.assertEqual(
            '<p>if a &lt; b &amp; c</p><ul><li><p>see <a href="https://x.test/1">https://x.test/1</a>.</p></li></ul>',
            self.comments()[0],
        )

    def test_a_change_only_on_this_machine_is_plain_text(self):
        self.push()
        self.write("openspec/changes/preview/proposal.md")
        self.record()
        self.assertIn("OpenSpec change: preview (not pushed)", self.comments()[0])
        self.assertNotIn("OpenSpec: preview", self.links())

    def test_a_pushed_change_and_branch_link_to_the_pushed_commit(self):
        self.commit("openspec/changes/preview/proposal.md", "plan")
        self.push()
        sha = ticket.git(self.repo, "rev-parse", "HEAD")
        self.record()
        change = "%s/tree/%s/openspec/changes/preview" % (REPOSITORY, sha)
        self.assertEqual(
            {"OpenSpec: preview": change, "Branch: " + BRANCH: "%s/tree/%s" % (REPOSITORY, sha)}, self.links()
        )
        self.assertIn('<a href="%s">preview</a>' % change, self.comments()[0])

    def test_remote_forms(self):
        hosts = {"github.com": "github.com", "github.com-work": "github.com"}
        for remote in (
            "git@github.com:owner/repo.git",
            "git@github.com-work:owner/repo.git",
            "https://github.com/owner/repo",
            "https://user:token@github.com/owner/repo.git",
            "ssh://git@github.com/owner/repo.git",
            "ssh://git@github.com-work:22/owner/repo.git",
        ):
            self.assertEqual(REPOSITORY, ticket.web_address(remote, hosts.get), remote)
        self.assertEqual("", ticket.web_address("/some/folder.git"))


class Links(Case):
    def test_the_pull_request_is_linked_once(self):
        pull = self.pull()
        self.record()
        self.record()
        self.assertEqual({"Pull request #12": pull["url"]}, self.links())
        self.assertIn('<a href="%s">' % pull["url"], self.comments()[0])

    def test_pushing_again_replaces_the_branch_link(self):
        self.commit("a.txt", "one")
        self.push()
        self.record()
        self.commit("b.txt", "two")
        self.push()
        self.record()
        sha = ticket.git(self.repo, "rev-parse", "HEAD")
        self.assertEqual({"Branch: " + BRANCH: "%s/tree/%s" % (REPOSITORY, sha)}, self.links())

    def test_the_owners_links_stay(self):
        pull = self.pull()
        mine = [
            {"id": "1", "title": "Printer manual", "url": "https://x.test/manual"},
            {"id": "2", "title": "look here", "url": pull["url"]},
            {"id": "3", "title": "Pull request guidelines", "url": "https://x.test/guide"},
        ]
        self.fake.links["item-7"] = [dict(link) for link in mine]
        self.record()
        self.assertEqual(mine, self.fake.links["item-7"])


class State(Case):
    def move(self, start, target, *options):
        self.fake.items["item-7"]["state"] = start
        self.record("--state", target, *options)
        return self.state()

    def test_work_starts(self):
        self.assertEqual("In Progress", self.move("Backlog", "progress"))

    def test_work_starts_from_todo(self):
        self.assertEqual("In Progress", self.move("Todo", "progress"))
        self.pull()
        self.assertEqual("In Review", self.move("Todo", "review"))

    def test_a_pull_request_opens(self):
        self.pull()
        self.assertEqual("In Review", self.move("In Progress", "review"))

    def test_fixing_a_failed_check_stays_in_review(self):
        self.pull()
        self.assertEqual("In Review", self.move("In Review", "progress"))

    def test_without_an_open_pull_request_review_goes_back_to_progress(self):
        self.pull(state="CLOSED")
        self.assertEqual("In Progress", self.move("In Review", "progress"))

    def test_unknown_pull_requests_move_nothing(self):
        self.gh_works = False
        self.assertEqual("In Review", self.move("In Review", "progress"))
        self.assertEqual("In Progress", self.move("In Progress", "done"))

    def test_done_waits_for_open_pull_requests_and_the_owner(self):
        self.assertEqual("Done", self.move("In Review", "done"))
        self.fake.items["item-7"]["labels"] = [WAITING]
        self.assertEqual("In Review", self.move("In Review", "done"))
        self.fake.items["item-7"]["labels"] = []
        self.pull()
        self.assertEqual("In Review", self.move("In Review", "done"))

    def test_closed_tickets_stay(self):
        for state in ("Done", "Declined"):
            self.assertEqual(state, self.move(state, "progress"))

    def test_an_intake_ticket_gets_the_status_and_stays(self):
        out_state = self.move("Intake", "progress")
        self.assertEqual("Intake", out_state)
        self.assertEqual(1, len(self.comments()))


class DatesAndAssignee(Case):
    TODAY = NOW.date().isoformat()

    def fields(self):
        item = self.fake.items["item-7"]
        return item["assignees"], item["start_date"], item["target_date"]

    def start(self, *options, state="Backlog", **item):
        self.fake.items["item-7"].update(item, state=state)
        return self.record(*options)

    def test_work_starting_assigns_the_agent_and_dates_the_start(self):
        self.start("--state", "progress")
        self.assertEqual(([FakePlane.ME], self.TODAY, None), self.fields())

    def test_a_later_status_keeps_the_first_start_and_other_assignees(self):
        self.start(assignees=["owner"], start_date="2026-12-01", state="In Progress")
        self.assertEqual((["owner", FakePlane.ME], "2026-12-01", None), self.fields())

    def test_intake_and_closed_tickets_are_not_claimed(self):
        for state in ("Intake", "Done", "Declined"):
            self.start(state=state)
            self.assertEqual(([], None, None), self.fields(), state)

    def test_an_overdue_ticket_keeps_its_date_and_gets_no_start(self):
        self.start(target_date="2026-12-01")
        self.assertEqual(([FakePlane.ME], None, "2026-12-01"), self.fields())

    def test_done_by_a_status_dates_the_end(self):
        self.start("--state", "done", start_date="2026-12-01", state="In Progress")
        self.assertEqual(("2026-12-01", self.TODAY), self.fields()[1:])


class Triage(Case):
    def setUp(self):
        super().setUp()
        self.fake.items["item-7"]["state"] = "Intake"

    def decide(self, *argv, stdin=""):
        code, out = self.ticket_py(*argv, stdin=stdin)
        self.assertEqual(0, code, out)
        return out

    def refused(self, *argv, stdin=""):
        code, out = self.ticket_py(*argv, stdin=stdin)
        self.assertEqual(1, code, out)
        return out

    def test_accept_goes_to_the_backlog(self):
        out = self.decide("accept", "APP-7")
        self.assertEqual({"status": 1}, self.fake.decisions["item-7"])
        self.assertEqual(("Backlog", []), (self.state(), self.comments()))
        self.assertIn("APP-7: accepted; moved to Backlog", out)

    def test_decline_notes_the_reason(self):
        self.decide("decline", "APP-7", stdin="not wanted")
        self.assertEqual({"status": -1}, self.fake.decisions["item-7"])
        self.assertEqual(("Declined", ["<p>not wanted</p>"]), (self.state(), self.comments()))

    def test_duplicate_names_the_ticket_it_repeats(self):
        self.fake.add(8, state="Backlog")
        self.decide("duplicate", "APP-7", "APP-8", stdin="same finding")
        self.assertEqual({"status": 2, "duplicate_to": "item-8"}, self.fake.decisions["item-7"])
        self.assertEqual("Duplicate", self.state())
        self.assertEqual(["<p>Duplicate of APP-8.</p><p>same finding</p>"], self.comments())

    def test_a_ticket_cannot_repeat_itself(self):
        self.refused("duplicate", "APP-7", "APP-7", stdin="x")
        self.assertEqual({}, self.fake.decisions)

    def test_a_reason_is_needed(self):
        for argv in (("decline", "APP-7"), ("duplicate", "APP-7", "APP-8")):
            self.assertIn("stdin", self.refused(*argv))
        self.assertEqual([], self.fake.requests)

    def test_only_a_ticket_in_intake_is_decided(self):
        self.fake.items["item-7"]["state"] = "In Progress"
        self.assertIn("not in Intake", self.refused("accept", "APP-7"))
        self.assertEqual(({}, "In Progress"), (self.fake.decisions, self.state()))

    def test_a_decision_plane_ignores_is_a_failure(self):
        self.fake.admin = False
        self.assertIn("Admin", self.refused("decline", "APP-7", stdin="x"))
        self.assertEqual(("Intake", []), (self.state(), self.comments()))


class Waiting(Case):
    OWED = "## Done\n- code\n## Waiting on you\n- print one sheet on the real printer"

    def test_an_owed_check_adds_the_label_and_says_what(self):
        self.fake.items["item-7"]["labels"] = ["label-bug"]
        self.record("--waiting", text=self.OWED)
        self.assertEqual(["label-bug", WAITING], self.labels())
        self.assertIn("print one sheet", self.comments()[0])

    def test_the_section_alone_adds_the_label(self):
        self.record(text=self.OWED)
        self.assertEqual([WAITING], self.labels())

    def test_a_silent_later_status_keeps_label_and_text_and_asks(self):
        self.record(text=self.OWED)
        for _ in range(2):
            out = self.record(text="## Done\n- more")
        self.assertEqual([WAITING], self.labels())
        self.assertIn("--not-waiting", out)
        self.assertEqual(1, self.comments()[0].count("print one sheet"))

    def test_a_label_without_an_earlier_status_is_still_said(self):
        self.fake.items["item-7"]["labels"] = [WAITING]
        self.record()
        self.assertIn("Not restated", self.comments()[0])

    def test_not_waiting_removes_the_label(self):
        self.fake.items["item-7"]["labels"] = ["label-bug", WAITING]
        out = self.record("--not-waiting")
        self.assertEqual(["label-bug"], self.labels())
        self.assertNotIn("stays", out)
        self.assertNotIn("Waiting on you", self.comments()[0])

    def test_flags_that_contradict_the_text_record_nothing(self):
        for option, text in (("--waiting", "## Done\n- x"), ("--not-waiting", self.OWED)):
            code, _ = self.ticket_py("status", "APP-7", option, stdin=text)
            self.assertEqual(1, code)
        self.assertEqual([], self.fake.requests)


class Next(Case):
    def next(self):
        code, out = self.ticket_py("next")
        self.assertEqual(0, code, out)
        return out

    def test_todo_comes_before_a_more_urgent_backlog_ticket(self):
        self.fake.add(8, state="Backlog", priority="urgent")
        self.fake.add(9, state="Todo", priority="low")
        self.assertEqual("APP-9: Ticket 9 (Todo, priority low)\n", self.next())

    def test_priority_then_age_decides_within_a_state(self):
        for number, priority in ((8, "none"), (9, "low"), (11, "high"), (10, "high"), (12, "medium")):
            self.fake.add(number, state="Backlog", priority=priority)
        self.assertIn("APP-10:", self.next())

    def test_labelled_tickets_are_passed_over(self):
        self.fake.add(8, state="Todo", labels=[WAITING], priority="urgent")
        self.fake.add(9, state="Todo", labels=["label-info"], priority="high")
        self.fake.add(10, state="Backlog", labels=["label-bug"])
        self.assertIn("APP-10:", self.next())

    def test_only_labelled_tickets_are_named(self):
        self.fake.add(9, state="Backlog", labels=["label-info"])
        self.fake.add(8, state="Todo", labels=[WAITING])
        self.assertIn("every ticket in Todo and Backlog is labelled", self.next())
        self.assertIn("APP-8, APP-9", self.next())

    def test_started_closed_and_intake_tickets_are_not_a_queue(self):
        self.fake.add(8, state="Done")
        self.fake.add(9, state="Intake")
        self.assertIn("Todo and Backlog are empty", self.next())


class Children(Case):
    def children(self, number=7):
        code, out = self.ticket_py("children", "APP-%d" % number)
        self.assertEqual(0, code, out)
        return out

    def test_only_the_open_subtickets_are_named(self):
        self.fake.add(11, state="Intake", parent=7)
        self.fake.add(8, state="Backlog", priority="low", parent=7)
        self.fake.add(9, state="Done", parent=7)
        self.fake.add(10, state="Declined", parent=7)
        self.fake.add(12, state="Todo")
        self.fake.add(13, state="Todo", parent=12)
        self.assertEqual(
            "APP-8: Ticket 8 (Backlog, priority low)\nAPP-11: Ticket 11 (Intake, priority none)\n", self.children()
        )

    def test_of_intake_only_pending_and_snoozed_subtickets_are_open(self):
        for number, status in ((8, -2), (9, 0), (10, -1), (11, 1), (12, 2)):
            item = self.fake.add(number, state="Intake", parent=7)
            self.fake.intake_status[item] = status
        self.assertEqual(
            "APP-8: Ticket 8 (Intake, priority none)\nAPP-9: Ticket 9 (Intake, priority none)\n", self.children()
        )

    def test_a_ticket_without_open_subtickets_is_said(self):
        self.fake.add(8, state="Done", parent=7)
        self.assertEqual("APP-7 has no open subtickets.\n", self.children())


class Intake(Case):
    def intake(self, *arguments):
        code, out = self.ticket_py("intake", *arguments)
        self.assertEqual(0, code, out)
        return out

    def test_each_waiting_ticket_is_one_line_oldest_first(self):
        self.fake.add(12, "Intake")
        self.fake.add(9, "Intake")
        self.fake.add(8, "Backlog")
        self.assertEqual("APP-9: Ticket 9\nAPP-12: Ticket 12\n", self.intake())

    def test_decided_tickets_are_not_listed(self):
        for number, status in ((8, -2), (9, 0), (10, -1), (11, 1), (12, 2)):
            item = self.fake.add(number, "Intake")
            self.fake.intake_status[item] = status
        self.assertEqual("APP-8: Ticket 8\nAPP-9: Ticket 9\n", self.intake())

    def test_an_empty_intake_is_said(self):
        self.assertEqual("No tickets are waiting in Intake.\n", self.intake())

    def test_one_ticket_is_shown_in_full(self):
        self.fake.add(8, "Intake", labels=["label-bug", "label-info"])
        self.fake.add(9, "Intake")
        self.assertEqual(
            "APP-8: Ticket 8\nproject_id: proj\nworkitem_id: item-8\nlabels: type:bug, needs-info\n\n<p>About 8</p>\n",
            self.intake("APP-8"),
        )

    def test_a_ticket_that_is_not_waiting_is_not_shown(self):
        code, out = self.ticket_py("intake", "APP-7")
        self.assertEqual(1, code)
        self.assertIn("APP-7 is not waiting in Intake", out)


class Follows(Case):
    def test_a_ticket_is_linked_to_start_after_another(self):
        self.fake.add(6, state="Backlog")
        code, out = self.ticket_py("follows", "APP-7", "APP-6")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.fake.relations, {("item-7", "item-6"): "start_after"})

    def test_a_ticket_in_intake_gets_a_note_instead(self):
        self.fake.add(8, state="Intake")
        for pair in (("APP-8", "APP-7"), ("APP-7", "APP-8")):
            code, out = self.ticket_py("follows", *pair)
            self.assertEqual(code, 0, out)
            self.assertIn("not linked", out)
        self.assertEqual(self.fake.relations, {})
        self.assertIn("Build this after APP-7.", self.fake.comments["item-8"][0]["comment_html"])

    def test_a_link_plane_did_not_add_fails(self):
        self.fake.add(6, state="Backlog")
        self.ticket_py("follows", "APP-7", "APP-6")
        code, out = self.ticket_py("follows", "APP-7", "APP-6")
        self.assertEqual(code, 1, out)
        self.assertIn("added no link", out)


class Show(Case):
    def show(self, name):
        code, out = self.ticket_py("show", name)
        self.assertEqual(0, code, out)
        return out

    def test_a_ticket_is_shown_with_its_comments_oldest_first(self):
        self.fake.items["item-7"].update(labels=["label-bug"], priority="high")
        self.fake.comments["item-7"] += [
            {"id": "b", "created_at": "2026-03-02T10:00:00Z", "comment_html": "<p>Second</p>"},
            {"id": "a", "created_at": "2026-03-01T10:00:00Z", "comment_html": "<p>First</p>"},
        ]
        self.assertEqual(
            "APP-7: Ticket 7\nstate: In Progress\npriority: high\nproject_id: proj\nworkitem_id: item-7\n"
            "labels: type:bug\n\n<p>About 7</p>\n\n--- comment 2026-03-01\n<p>First</p>\n\n"
            "--- comment 2026-03-02\n<p>Second</p>\n",
            self.show("APP-7"),
        )

    def test_a_ticket_in_intake_is_shown(self):
        self.fake.add(8, "Intake")
        self.assertIn("APP-8: Ticket 8\nstate: Intake\n", self.show("APP-8"))

    def test_a_ticket_that_does_not_exist_is_said(self):
        code, out = self.ticket_py("show", "APP-99")
        self.assertEqual(1, code)
        self.assertIn("there is no ticket APP-99", out)


class Questions(Case):
    def test_questions_label_the_ticket_without_starting_it(self):
        self.fake.items["item-7"].update(state="Todo", labels=["label-bug"])
        code, out = self.ticket_py("ask", "APP-7", stdin="- Which wording?")
        self.assertEqual(0, code, out)
        self.assertEqual(("Todo", ["label-bug", WAITING]), (self.state(), self.labels()))
        self.assertEqual(["<h4>Waiting on you</h4><ul><li><p>Which wording?</p></li></ul>"], self.comments())

    def test_decisions_remove_the_label(self):
        self.fake.items["item-7"]["labels"] = [WAITING]
        code, out = self.ticket_py("answered", "APP-7", stdin="- The short one")
        self.assertEqual(0, code, out)
        self.assertEqual([], self.labels())
        self.assertIn("Decisions already made", self.comments()[0])

    def test_a_failed_label_change_still_says_the_comment_was_posted(self):
        handle = self.fake.handle
        self.fake.handle = lambda method, path, body: (
            (500, {"error": "no"}) if method == "PATCH" else handle(method, path, body)
        )
        code, out = self.ticket_py("ask", "APP-7", stdin="- Which wording?")
        self.assertEqual(1, code)
        self.assertIn("waiting on you recorded", out)
        self.assertNotIn("waiting-on-you set", out)
        self.assertEqual(1, len(self.comments()))

    def test_empty_text_records_nothing(self):
        for command in ("ask", "answered"):
            code, _ = self.ticket_py(command, "APP-7")
            self.assertEqual(1, code)
        self.assertEqual([], self.fake.requests)


class Secrets(Case):
    """`ticket_py` checks every output for the key and the address."""

    def test_refused_by_plane(self):
        self.fake.failures = [500]
        code, out = self.ticket_py("note", "APP-7", stdin="x")
        self.assertEqual(1, code)
        self.assertIn("500", out)

    def test_nothing_listens(self):
        env = dict(self.env, PLANE_BASE_URL="http://127.0.0.1:1")
        code, out = self.ticket_py("note", "APP-7", stdin="x", env=env)
        self.assertEqual(1, code)
        self.assertNotIn("127.0.0.1", out)

    def test_a_bad_address(self):
        for bad in ("secret-host.example", "http://secret-host.example:port"):
            code, out = self.ticket_py("note", "APP-7", stdin="x", env=dict(self.env, PLANE_BASE_URL=bad))
            self.assertEqual(1, code)
            self.assertNotIn("secret-host", out)

    def test_missing_settings(self):
        code, out = self.ticket_py("note", "APP-7", stdin="x", env={})
        self.assertEqual(1, code)
        self.assertIn("PLANE_API_KEY", out)

    def test_settings_come_from_the_login_shell_when_missing(self):
        asked = []

        def shell():
            asked.append(1)
            return {name: "shell " + name for name in ticket.SETTINGS}

        found = ticket.settings({"PLANE_API_KEY": "mine"}, shell)
        self.assertEqual(("mine", "shell PLANE_BASE_URL"), (found["PLANE_API_KEY"], found["PLANE_BASE_URL"]))
        ticket.settings(self.env, shell)
        self.assertEqual([1], asked)

    def test_too_many_requests_is_retried_once(self):
        self.fake.failures = [429]
        self.assertEqual(0, self.ticket_py("note", "APP-7", stdin="x")[0])
        self.fake.failures = [429, 429]
        self.assertEqual(1, self.ticket_py("note", "APP-7", stdin="x")[0])


class Hooks(Case):
    def hook(self, event, **given):
        given.setdefault("cwd", str(self.repo))
        # No Plane settings and no `gh`: a hook needs neither.
        self.gh_works = False
        code, out = self.ticket_py("hook", event, stdin=json.dumps(given), env={})
        self.assertEqual(0, code)
        return out

    def blocked(self, **given):
        out = self.hook("stop", **given)
        if not out:
            return False
        answer = json.loads(out)
        self.assertEqual("block", answer["decision"])
        self.assertIn("APP-7", answer["reason"])
        return True

    def test_session_on_a_ticket_branch_is_told(self):
        out = self.hook("session-start")
        self.assertIn("APP-7", out)
        self.assertEqual(1, len(out.strip().splitlines()))

    def test_main_says_nothing(self):
        run("checkout", "-q", "main", cwd=self.repo)
        self.write("a.txt")
        self.assertEqual("", self.hook("session-start"))
        self.assertFalse(self.blocked())
        self.assertEqual([], self.fake.requests)

    def test_a_fresh_branch_passes(self):
        self.assertFalse(self.blocked())

    def test_an_unrecorded_commit_is_reminded_once(self):
        self.commit("a.txt", "work")
        self.assertTrue(self.blocked())
        self.assertFalse(self.blocked())

    def test_changed_files_count(self):
        self.write("new/a.txt")
        self.assertTrue(self.blocked())
        self.assertFalse(self.blocked())
        self.write("new/b.txt")
        self.assertTrue(self.blocked())

    def test_a_recorded_status_covers_the_work_until_it_changes(self):
        self.write("a.txt")
        self.record()
        self.assertFalse(self.blocked())
        run("add", "a.txt", cwd=self.repo)
        run("commit", "-q", "-m", "work", cwd=self.repo)
        self.assertTrue(self.blocked())
        self.assertFalse(self.blocked())

    def test_the_state_file_is_not_part_of_the_work_tree(self):
        self.record()
        self.assertEqual("", ticket.git(self.repo, "status", "--porcelain"))
        self.assertTrue((self.repo / ".git" / "plane-ticket.json").is_file())

    def test_already_continuing_from_a_stop_hook_passes(self):
        self.write("a.txt")
        self.assertFalse(self.blocked(stop_hook_active=True))

    def test_trouble_is_silent(self):
        self.assertEqual((0, ""), self.ticket_py("hook", "stop", stdin="not json"))
        self.assertEqual("", self.hook("stop", cwd="/nonexistent"))


class Build(Case):
    def finished(self, run_number=5, attempt=1, body="Ticket: APP-7", env=None, **over):
        values = {
            "body": body,
            "branch": BRANCH,
            "run": run_number,
            "attempt": attempt,
            "run_url": "%s/actions/runs/%d/attempts/%d" % (REPOSITORY, run_number, attempt),
            "gallery": "https://signed.test/%d.%d/gallery.html?sig=a&b=1" % (run_number, attempt),
            "apk": "https://signed.test/%d.%d/app.apk?sig=b" % (run_number, attempt),
            "expires": "2026-12-13",
        }
        values.update(over)
        path = self.repo.parent / "ticket.json"
        path.write_text(json.dumps(values), encoding="utf-8")
        code, out = self.ticket_py("build", str(path), env=env)
        self.assertEqual(0, code, out)
        self.assertNotIn("signed.test", out)
        return out

    def test_a_finished_run_links_gallery_apk_and_run(self):
        self.finished()
        self.assertEqual(
            [
                "Build 5: Gallery (expires 2026-12-13)",
                "Build 5: Preview APK (expires 2026-12-13)",
                "Build 5: CI run",
            ],
            list(self.links()),
        )
        self.assertEqual("In Progress", self.state())

    def test_a_newer_run_replaces_the_links_and_drops_what_it_lacks(self):
        self.fake.links["item-7"] = [{"id": "mine", "title": "Notes", "url": "https://x.test/notes"}]
        self.finished(5)
        self.finished(5, attempt=2, apk="")
        self.assertEqual(
            ["Notes", "Build 5.2: Gallery (expires 2026-12-13)", "Build 5.2: CI run"], list(self.links())
        )

    def test_an_older_run_that_finishes_last_changes_nothing(self):
        self.finished(6)
        before = self.links()
        out = self.finished(5)
        self.assertEqual(before, self.links())
        self.assertIn("newer", out)

    def test_ticket_none_writes_nothing(self):
        self.finished(body="Ticket: none")
        self.assertEqual([], self.fake.requests)

    def test_the_branch_names_the_ticket_when_the_line_is_missing(self):
        self.finished(body="<!-- Ticket: APP-99 -->")
        self.assertEqual(3, len(self.links()))

    def test_plane_unavailable_is_a_notice(self):
        for env in (dict(self.env, PLANE_BASE_URL="http://127.0.0.1:1"), {}):
            out = self.finished(env=env)
            self.assertTrue(out.startswith("::notice title=Ticket not updated::"), out)

    def test_no_file_is_a_notice(self):
        code, out = self.ticket_py("build", str(self.repo / "missing.json"))
        self.assertEqual(0, code)
        self.assertIn("::notice", out)


class Closed(Case):
    def setUp(self):
        super().setUp()
        self.fake.items["item-7"]["state"] = "In Review"

    def close(self, merged=True, body="Ticket: APP-7", env=None):
        env = dict(
            self.env if env is None else env,
            PR_BODY=body,
            BRANCH=BRANCH,
            PR_URL=REPOSITORY + "/pull/12",
            MERGED="true" if merged else "false",
        )
        code, out = self.ticket_py("closed", env=env)
        self.assertEqual(0, code, out)
        return out

    def test_merged_is_done(self):
        out = self.close()
        self.assertEqual("Done", self.state())
        self.assertIn("APP-7: merged; moved to Done", out)

    def test_merged_dates_the_end_and_a_missing_start(self):
        self.close()
        item = self.fake.items["item-7"]
        today = NOW.date().isoformat()
        self.assertEqual((today, today), (item["start_date"], item["target_date"]))

    def test_merged_with_an_owed_check_stays_in_review_with_a_note(self):
        self.fake.items["item-7"]["labels"] = [WAITING]
        self.close()
        self.assertEqual("In Review", self.state())
        self.assertIn("still owed", self.comments()[0])
        self.assertIn('<a href="%s/pull/12">' % REPOSITORY, self.comments()[0])

    def test_a_later_sweep_does_not_repeat_the_note(self):
        self.fake.items["item-7"]["labels"] = [WAITING]
        self.close()
        self.close()
        self.assertEqual(1, len(self.comments()))

    def test_another_open_pull_request_leaves_it(self):
        self.pull(number=13)
        self.close()
        self.assertEqual(("In Review", []), (self.state(), self.comments()))

    def test_closed_without_merging_gets_a_note(self):
        self.close(merged=False)
        self.assertEqual("In Review", self.state())
        self.assertIn("without merging", self.comments()[0])

    def test_ticket_none_writes_nothing(self):
        self.close(body="Ticket: none")
        self.assertEqual([], self.fake.requests)

    def test_intake_is_never_moved(self):
        self.fake.items["item-7"]["state"] = "Intake"
        self.close()
        self.assertEqual("Intake", self.state())

    def test_unknown_pull_requests_leave_it(self):
        self.gh_works = False
        self.assertIn("::notice", self.close())
        self.assertEqual("In Review", self.state())

    def test_plane_unavailable_is_a_notice(self):
        out = self.close(env=dict(self.env, PLANE_BASE_URL="http://127.0.0.1:1"))
        self.assertIn("::notice title=Ticket not updated::", out)

    def test_the_sweep_asks_gh_and_follows_the_same_rule(self):
        self.pull(state="MERGED")
        self.fake.items["item-7"]["labels"] = [WAITING]
        self.assertEqual(0, self.ticket_py("closed", "12")[0])
        self.assertEqual("In Review", self.state())
        self.fake.items["item-7"]["labels"] = []
        self.assertEqual(0, self.ticket_py("closed", "12")[0])
        self.assertEqual("Done", self.state())


if __name__ == "__main__":
    unittest.main()
