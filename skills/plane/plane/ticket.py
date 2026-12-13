#!/usr/bin/env python3
"""Writes to a Plane ticket what the work on it looks like.

    ticket.py status <KEY>-<n> [--state progress|review|done] [--waiting | --not-waiting] < text
    ticket.py note <KEY>-<n> < text
    ticket.py show <KEY>-<n>                        # the ticket in full with its comments, in any state
    ticket.py next                               # the ticket to pick when none was named
    ticket.py children <KEY>-<n>                    # its open subtickets, those in Intake included
    ticket.py intake                             # the tickets waiting in Intake, oldest first
    ticket.py intake <KEY>-<n>                      # one of them in full, with the ids the Plane MCP asks for
    ticket.py ask <KEY>-<n> < questions             # before work starts: post them and label the ticket
    ticket.py answered <KEY>-<n> < decisions        # post what was decided and remove the label
    ticket.py accept <KEY>-<n>                      # triage: from Intake to Backlog
    ticket.py decline <KEY>-<n> < reason
    ticket.py duplicate <KEY>-<n> <KEY>-<m> < reason   # <n> repeats <m>
    ticket.py build <file.json>       # CI: the links of a finished run, from a JSON file the CI run wrote
    ticket.py closed [<pr-number>]    # CI reads the environment; with a number it asks `gh` (the status sweep)
    ticket.py hook session-start|stop # Claude Code hooks; they call neither Plane nor `gh`

The text of `status` goes under `## Done`, `## Next`, `## Blockers` and `## Waiting on you`. Branch, worktree, commit,
uncommitted and unpushed work, OpenSpec task count and pull request are collected here.

`status` on an open ticket also gives it a start date and assigns the key's member to it; a move to Done sets the end
date. Both are the day on this machine.

<KEY> is the project key in `.agents/plane.json`.

Settings are PLANE_BASE_URL, PLANE_API_KEY and PLANE_WORKSPACE_SLUG, from the environment or the login shell. No output
holds the key or the address. Standard library only; the runner's Python may be 3.9.
"""

import argparse
import datetime
import html
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import plane_config
from pr_text import visible_lines
import ticket_check

SETTINGS = ("PLANE_BASE_URL", "PLANE_API_KEY", "PLANE_WORKSPACE_SLUG")
STATUS_ID = "work-status"
STATUS_TITLE = "Work status"
WAITING_LABEL = "waiting-on-you"
WAITING_HEADING = "waiting on you"
# The states a ticket is picked from, in order, and the labels that keep it from being picked without being named.
QUEUES = ("Todo", "Backlog")
PRIORITIES = ("urgent", "high", "medium", "low", "none")
BLOCKING_LABELS = (WAITING_LABEL, "needs-info")
STATES = {"progress": "In Progress", "review": "In Review", "done": "Done"}
# What a triage decision is in Plane's Intake, the state the ticket then has, and the word for it.
DECISIONS = {
    "accept": (1, "Backlog", "accepted"),
    "decline": (-1, "Declined", "declined"),
    "duplicate": (2, "Duplicate", "marked as duplicate"),
}
CLOSED_GROUPS = ("completed", "cancelled")
# The Intake records still waiting for triage: pending and snoozed.
WAITING_IN_INTAKE = (-2, 0)
PULL_REQUEST = re.compile(r"^Pull request #\d+$")
OPENSPEC = "OpenSpec: "
BRANCH = "Branch: "
BUILD = re.compile(r"^Build (\d+)(?:\.(\d+))?: (Gallery|Preview APK|CI run)\b")
ADDRESS = re.compile(r"(https?://[^\s<>\"'`]+)")
TRAILING = ".,;:)"
HEADING = re.compile(r"^#{1,6}\s+(.*?)\s*$")
CHECKBOX = re.compile(r"^\s*- \[([ xX])\]", re.MULTILINE)
STATE_FILE = "plane-ticket.json"


# The project's own values, set by configure().
PROJECT = SOURCE = TICKET = BRANCH_TICKET = None


def configure(config):
    global PROJECT, SOURCE, TICKET, BRANCH_TICKET
    PROJECT, SOURCE = config["project"], config["source"]
    TICKET = re.compile(r"%s-([1-9][0-9]*)" % PROJECT, re.IGNORECASE)
    BRANCH_TICKET = re.compile(r"(?:^|/)%s-([1-9][0-9]*)(?=-|$)" % PROJECT)
    ticket_check.configure(PROJECT)


class PlaneError(Exception):
    """A message safe to print: it never holds the key or the address."""

    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


# --- Settings and the Plane API


def login_shell_env():
    """The three settings as the login shell has them: the desktop app and the CI runner do not read ~/.zprofile."""
    try:
        done = subprocess.run(
            ["zsh", "-lc", "env"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=30
        )
    except (OSError, subprocess.SubprocessError):
        return {}
    found = {}
    for line in done.stdout.decode("utf-8", "replace").splitlines():
        name, equals, value = line.partition("=")
        if equals and name in SETTINGS:
            found[name] = value
    return found


def settings(env, shell=login_shell_env):
    found = {name: env.get(name) for name in SETTINGS}
    if not all(found.values()):
        other = shell()
        found = {name: value or other.get(name) for name, value in found.items()}
    missing = [name for name in SETTINGS if not found[name]]
    if missing:
        raise PlaneError("the Plane settings are missing: %s" % ", ".join(missing))
    return found


class Plane:
    def __init__(self, found, sleep=time.sleep):
        self.key = found["PLANE_API_KEY"]
        self.api = "%s/api/v1/" % found["PLANE_BASE_URL"].rstrip("/")
        self.root = "%sworkspaces/%s/" % (self.api, found["PLANE_WORKSPACE_SLUG"])
        self.sleep = sleep

    def call(self, method, path, body=None, retry=True, root=None):
        """`path` is relative to the workspace, or to `root`; only it and the status code appear in an error."""
        what = "%s %s" % (method, path.split("?")[0])
        try:
            request = urllib.request.Request(
                (root or self.root) + path,
                data=None if body is None else json.dumps(body).encode("utf-8"),
                method=method,
                headers={"X-API-Key": self.key, "Content-Type": "application/json"},
            )
            with urllib.request.urlopen(request, timeout=30) as response:
                raw = response.read()
            return json.loads(raw) if raw.strip() else None
        except urllib.error.HTTPError as error:
            error.close()
            if error.code == 429 and retry:
                self.sleep(60)
                return self.call(method, path, body, retry=False, root=root)
            raise PlaneError("%s answered %d" % (what, error.code), error.code) from None
        except Exception as error:
            # The messages of these name the host or the whole address, so only the kind is kept.
            reason = getattr(error, "reason", error)
            raise PlaneError("Plane did not answer %s (%s)" % (what, type(reason).__name__)) from None

    def me(self):
        """The member the key belongs to: the agent's own."""
        return self.call("GET", "users/me/", root=self.api)["id"]

    def list(self, path):
        results, cursor = [], ""
        while True:
            more = "%scursor=%s" % ("&" if "?" in path else "?", cursor) if cursor else ""
            answer = self.call("GET", path + more)
            results += answer["results"]
            if not answer.get("next_page_results"):
                return results
            cursor = answer["next_cursor"]


class Ticket:
    """One work item. Comments, links and fields are written by id, which also works for a ticket in Intake."""

    def __init__(self, plane, number, item_id, project, state, group, labels, assignees=(), start=None, end=None):
        self.plane = plane
        self.name = "%s-%d" % (PROJECT, number)
        self.number = number
        self.id = item_id
        self.project = "projects/%s/" % project
        self.path = "%swork-items/%s/" % (self.project, item_id)
        self.state = state
        self.group = group
        self.labels = list(labels)
        self.assignees = list(assignees)
        self.start = start
        self.end = end

    @classmethod
    def find(cls, plane, number):
        try:
            item = plane.call("GET", "work-items/%s-%d/?expand=state" % (PROJECT, number))
        except PlaneError as error:
            if error.status != 404:
                raise
            return cls._in_intake(plane, number)
        state = item["state"]
        return cls(
            plane,
            number,
            item["id"],
            item["project"],
            state["name"],
            state["group"],
            item["labels"],
            item.get("assignees") or [],
            item.get("start_date"),
            item.get("target_date"),
        )

    @classmethod
    def _in_intake(cls, plane, number):
        """Plane does not find a ticket that waits in Intake by its identifier."""
        for project in plane.list("projects/"):
            if project.get("identifier") != PROJECT:
                continue
            for entry in plane.list("projects/%s/intake-issues/" % project["id"]):
                detail = entry.get("issue_detail") or {}
                if detail.get("sequence_id") == number:
                    labels = detail.get("labels") or []
                    return cls(plane, number, entry["issue"], project["id"], "Intake", "triage", labels)
        raise PlaneError("there is no ticket %s-%d" % (PROJECT, number), 404)

    def waiting_label(self):
        for label in self.plane.list(self.project + "labels/"):
            if label["name"] == WAITING_LABEL:
                return label["id"]
        raise PlaneError("the project has no label %s" % WAITING_LABEL)

    def set_waiting(self, label, waiting):
        if (label in self.labels) == waiting:
            return
        self.labels = self.labels + [label] if waiting else [other for other in self.labels if other != label]
        self.plane.call("PATCH", self.path, {"labels": self.labels})

    def state_id(self, name):
        for state in self.plane.list(self.project + "states/"):
            if state["name"] == name:
                return state["id"]
        raise PlaneError("the project has no state %s" % name)

    def claim(self, today):
        """Work started: the agent joins the assignees, and the ticket gets a start date unless it has one."""
        member = self.plane.me()
        fields, said = {}, []
        if member not in self.assignees:
            fields["assignees"] = self.assignees + [member]
            said.append("assigned to the agent")
        # Plane refuses a start after the end, and an end date that is already there may be the owner's due date.
        if not self.start and not (self.end and self.end < today):
            fields["start_date"] = today
            said.append("start date %s" % today)
        if fields:
            self.plane.call("PATCH", self.path, fields)
            self.assignees = fields.get("assignees", self.assignees)
            self.start = fields.get("start_date", self.start)
            print("%s: %s" % (self.name, ", ".join(said)))

    def move(self, name, today=None):
        """`today` is needed for Done, which dates the end of the work."""
        fields = {"state": self.state_id(name)}
        if name == STATES["done"]:
            fields["target_date"] = today
            if not self.start or self.start > today:
                fields["start_date"] = today
        self.plane.call("PATCH", self.path, fields)
        self.state = name

    def decide(self, fields):
        """The Intake decision. Not through the MCP: it calls a `status/` address that this Plane does not have."""
        answer = self.plane.call("PATCH", "%sintake-issues/%s/" % (self.project, self.id), fields)
        if answer.get("status") != fields["status"]:
            raise PlaneError("Plane ignored the decision: the key's member needs the Admin role in the project")

    def comments(self):
        return self.plane.list(self.path + "comments/")

    def comment(self, body, **fields):
        self.plane.call("POST", self.path + "comments/", dict(fields, comment_html=body))

    def links(self):
        return self.plane.list(self.path + "links/")

    def put_link(self, links, ours, title, url):
        """Creates or updates one link of ours. `ours` tells which existing link it replaces; others stay as they are."""
        old = next((link for link in links if ours(link.get("title") or "")), None)
        holder = next((link for link in links if link["url"] == url), None)
        if holder is not None and holder is not old:
            return  # Plane refuses an address twice, and the link that holds it may be somebody else's.
        if old is None:
            self.plane.call("POST", self.path + "links/", {"title": title, "url": url})
        elif old["url"] != url or old.get("title") != title:
            self.plane.call("PATCH", "%slinks/%s/" % (self.path, old["id"]), {"title": title, "url": url})


def state_change(ticket, target, open_pulls, waiting):
    """(whether to move, why not). `open_pulls` is None when `gh` could not tell."""
    if ticket.group == "triage":
        return False, "it is in Intake"
    if ticket.group in CLOSED_GROUPS:
        return False, "it is %s" % ticket.state
    if ticket.state == STATES[target]:
        return False, "it is there already"
    if target == "progress":
        if ticket.state in QUEUES:
            return True, ""
        if ticket.state != "In Review":
            return False, "it is %s" % ticket.state
        if open_pulls is None:
            return False, "the open pull requests could not be checked"
        return (False, "a pull request is open") if open_pulls else (True, "")
    if target == "review":
        return (True, "") if ticket.state in QUEUES + ("In Progress",) else (False, "it is %s" % ticket.state)
    if waiting:
        return False, "it is labelled %s" % WAITING_LABEL
    if open_pulls is None:
        return False, "the open pull requests could not be checked"
    return (False, "a pull request is open") if open_pulls else (True, "")


# --- Text


def linkify(text):
    """The text as HTML, shown as written, with each web address clickable."""
    parts = []
    for index, part in enumerate(ADDRESS.split(text)):
        if not index % 2:
            parts.append(html.escape(part, quote=False))
            continue
        address = part.rstrip(TRAILING)
        parts.append('<a href="%s">%s</a>' % (html.escape(address), html.escape(address, quote=False)))
        parts.append(html.escape(part[len(address) :], quote=False))
    return "".join(parts)


def render_text(text):
    """Headings, `- ` list items and paragraphs. No other Markdown."""
    blocks, items, lines = [], [], []

    def flush():
        if items:
            blocks.append("<ul>%s</ul>" % "".join("<li><p>%s</p></li>" % item for item in items))
            del items[:]
        if lines:
            blocks.append("<p>%s</p>" % "<br>".join(lines))
            del lines[:]

    for line in text.splitlines():
        heading = HEADING.match(line)
        if heading:
            flush()
            blocks.append("<h4>%s</h4>" % linkify(heading.group(1)))
        elif line.startswith("- "):
            if lines:
                flush()
            items.append(linkify(line[2:].strip()))
        elif not line.strip():
            flush()
        elif items and line.startswith("  "):
            items[-1] += "<br>" + linkify(line.strip())
        else:
            if items:
                flush()
            lines.append(linkify(line.strip()))
    flush()
    return "".join(blocks)


def sections(text):
    """{lower-case heading: what is under it}."""
    found, current = {}, None
    for line in text.splitlines():
        heading = HEADING.match(line)
        if heading:
            current = heading.group(1).lower().rstrip(":")
            found.setdefault(current, "")
        elif current is not None:
            found[current] = (found[current] + "\n" + line).strip()
    return found


def old_waiting(body):
    """The "Waiting on you" section of an earlier status, as HTML, or nothing."""
    found = re.search(
        r"<h[1-6][^>]*>\s*Waiting on you:?\s*</h[1-6]>(.*?)(?=<h[1-6][\s>]|\Z)", body or "", re.DOTALL | re.IGNORECASE
    )
    return "<h4>Waiting on you</h4>" + found.group(1) if found else ""


def count(number, word):
    return "%d %s%s" % (number, word, "" if number == 1 else "s")


def render(facts, text, carried, now):
    rows = [linkify("Branch: %s" % (facts["branch"] or "none (detached HEAD)"))]
    rows.append(linkify("Worktree: %s" % facts["worktree"]))
    rows.append(linkify("Last commit: %s" % facts["commit"]))
    work = []
    if facts["dirty"]:
        work.append("%s not committed" % count(facts["dirty"], "file"))
    if facts["branch"] and not facts["pushed"]:
        work.append("branch not pushed")
    if facts["unpushed"]:
        work.append("%s not pushed" % count(facts["unpushed"], "commit"))
    rows.append("Work: %s" % (", ".join(work) or "everything committed and pushed"))
    for change in facts["changes"]:
        name = html.escape(change["name"])
        if change["url"]:
            name = '<a href="%s">%s</a>' % (html.escape(change["url"]), name)
        progress = ", %d of %d tasks done" % change["tasks"] if change["tasks"] else ""
        rows.append("OpenSpec change: %s%s%s" % (name, progress, "" if change["url"] else " (not pushed)"))
    if facts["pull"]:
        rows.append(linkify("Pull request: %s (%s)" % (facts["pull"]["url"], facts["pull"]["state"].lower())))
    elif facts["pull"] is None:
        rows.append("Pull request: could not be checked")
    return "".join(
        [
            "<p><strong>%s</strong> (%s)</p>" % (STATUS_TITLE, now.strftime("%Y-%m-%d %H:%M UTC")),
            "<ul>%s</ul>" % "".join("<li><p>%s</p></li>" % row for row in rows),
            render_text(text),
            carried,
        ]
    )


# --- git and gh


def git(cwd, *arguments):
    """The output, or None when git refuses."""
    try:
        done = subprocess.run(
            ["git"] + list(arguments), cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=60
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.decode("utf-8", "replace").rstrip("\n") if done.returncode == 0 else None


def gh(arguments, cwd):
    """The decoded JSON, or None when `gh` is missing or fails."""
    try:
        done = subprocess.run(
            ["gh"] + arguments, cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=60
        )
        return json.loads(done.stdout) if done.returncode == 0 else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def branch_ticket(branch):
    found = BRANCH_TICKET.search(branch or "")
    return int(found.group(1)) if found else None


def which_ticket(description, branch):
    """The `Ticket:` line of the description, else the branch name; None for `Ticket: none` or no ticket."""
    lines = [match.group(1).strip() for match in map(ticket_check.TICKET_LINE.match, visible_lines(description or "")) if match]
    if not lines:
        return branch_ticket(branch)
    found = TICKET.fullmatch(lines[0]) if len(lines) == 1 else None
    return int(found.group(1)) if found else None


def open_pulls(number, cwd, ask=gh):
    """The open pull requests of the ticket, or None when `gh` could not tell."""
    found = ask(["pr", "list", "--state", "open", "--limit", "200", "--json", "number,body,headRefName,url"], cwd)
    if found is None:
        return None
    return [pull for pull in found if which_ticket(pull.get("body"), pull.get("headRefName")) == number]


def ssh_host(name):
    """The real host behind a name in the SSH config, such as `github.com-work`. Reads the config only."""
    try:
        done = subprocess.run(["ssh", "-G", name], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return name
    for line in done.stdout.decode("utf-8", "replace").splitlines():
        if line.startswith("hostname "):
            host = line.split()[1]
            return "github.com" if host == "ssh.github.com" else host
    return name


def web_address(remote, resolve=ssh_host):
    """The repository's page, for a GitHub-like remote; "" otherwise."""
    found = re.match(r"^https?://(?:[^@/]*@)?([^/]+)/(.+?)(?:\.git)?/?$", remote or "")
    if found:
        return "https://%s/%s" % found.groups()
    found = re.match(r"^(?:ssh://git@([\w.-]+)(?::\d+)?/|git@([\w.-]+):)(.+?)(?:\.git)?/?$", remote or "")
    if not found or (found.group(1) or found.group(2)).startswith("-"):
        return ""
    return "https://%s/%s" % (resolve(found.group(1) or found.group(2)), found.group(3))


def openspec_changes(root, repository, pushed):
    """The changes this branch touches, with their task progress and, once pushed, their address."""
    base = git(root, "merge-base", "HEAD", "origin/main") or git(root, "merge-base", "HEAD", "main")
    touched = (git(root, "diff", "--name-only", base, "--", "openspec/changes") if base else "") or ""
    untracked = git(root, "ls-files", "--others", "--exclude-standard", "--", "openspec/changes") or ""
    folders = []
    for path in (touched + "\n" + untracked).splitlines():
        parts = path.split("/")
        depth = 4 if len(parts) > 4 and parts[2] == "archive" else 3
        if len(parts) > depth:
            folders.append("/".join(parts[:depth]))
    changes = []
    for folder in sorted(set(folders)):
        if not (Path(root) / folder).is_dir():
            continue
        tasks = Path(root) / folder / "tasks.md"
        boxes = CHECKBOX.findall(tasks.read_text(encoding="utf-8")) if tasks.is_file() else []
        shared = repository and pushed and git(root, "cat-file", "-e", "%s:%s" % (pushed, folder)) is not None
        changes.append(
            {
                "name": re.sub(r"^\d{4}-\d{2}-\d{2}-", "", folder.rsplit("/", 1)[1]),
                "tasks": (len([box for box in boxes if box != " "]), len(boxes)) if boxes else None,
                "url": "%s/tree/%s/%s" % (repository, pushed, folder) if shared else "",
            }
        )
    return changes


def fingerprint(cwd):
    """What a status covers: the commit and which files differ from it."""
    head = git(cwd, "rev-parse", "HEAD") or ""
    return "\n".join([head, git(cwd, "status", "--porcelain", "--untracked-files=all") or ""])


def collect(cwd, ask=gh):
    root = git(cwd, "rev-parse", "--show-toplevel")
    if not root:
        raise PlaneError("%s is not a git checkout" % cwd)
    branch = git(root, "branch", "--show-current") or ""
    pushed = (git(root, "rev-parse", "--verify", "--quiet", "refs/remotes/origin/" + branch) or "") if branch else ""
    repository = web_address(git(root, "remote", "get-url", "origin"))
    pull = {}
    if branch and branch != "main":
        found = ask(["pr", "list", "--head", branch, "--state", "all", "--json", "number,url,state"], root)
        if found is None:
            pull = None
        elif found:
            pull = next((item for item in found if item["state"] == "OPEN"), found[0])
    return {
        "branch": branch,
        "worktree": root,
        "commit": git(root, "log", "-1", "--format=%h %s") or "none",
        "dirty": len((git(root, "status", "--porcelain", "--untracked-files=all") or "").splitlines()),
        "unpushed": int(git(root, "rev-list", "--count", "HEAD", "--not", "--remotes") or 0),
        "pushed": pushed,
        "repository": repository,
        "changes": openspec_changes(root, repository, pushed),
        "pull": pull,
        "fingerprint": fingerprint(root),
    }


def state_path(cwd):
    """Per worktree, inside the git directory, so it is never committed."""
    folder = git(cwd, "rev-parse", "--absolute-git-dir")
    return Path(folder) / STATE_FILE if folder else None


def read_state(cwd):
    try:
        return json.loads(state_path(cwd).read_text(encoding="utf-8"))
    except (AttributeError, OSError, ValueError):
        return {}


def write_state(cwd, state):
    path = state_path(cwd)
    if path:
        path.write_text(json.dumps(state), encoding="utf-8")


# --- Subcommands


class Context:
    def __init__(self, env=None, cwd=None, ask=gh, stdin=None, shell=login_shell_env, sleep=time.sleep, now=None):
        self.env = os.environ if env is None else env
        self.cwd = Path(cwd or os.getcwd())
        self.ask = ask
        self.stdin = stdin or sys.stdin
        self.shell = shell
        self.sleep = sleep
        self.now = now or datetime.datetime.now(datetime.timezone.utc)

    def plane(self):
        return Plane(settings(self.env, self.shell), self.sleep)

    def today(self):
        return self.now.astimezone().date().isoformat()


def status(context, number, target=None, waiting=None):
    """`waiting` is True for --waiting, False for --not-waiting and None when neither was given."""
    text = context.stdin.read().strip()
    if not text:
        raise PlaneError("give the status text on stdin, under ## Done and ## Next")
    named = bool(sections(text).get(WAITING_HEADING))
    if waiting and not named:
        raise PlaneError("--waiting needs a `## Waiting on you` section that says what is waited for")
    if waiting is False and named:
        raise PlaneError("--not-waiting contradicts the `## Waiting on you` section: leave one of them out")
    facts = collect(context.cwd, context.ask)
    other = branch_ticket(facts["branch"])
    if other not in (None, number):
        raise PlaneError(
            "this branch is %s's, so its facts do not describe %s-%d: run this in that ticket's worktree, or use `note`"
            % ("%s-%d" % (PROJECT, other), PROJECT, number)
        )

    ticket = Ticket.find(context.plane(), number)
    label = ticket.waiting_label()
    own = "%s:%s" % (STATUS_ID, ticket.name)
    comments = ticket.comments()
    ours = [c for c in comments if c.get("external_source") == SOURCE and c.get("external_id") in (own, STATUS_ID)]
    if not ours and not any("external_source" in c for c in comments):
        start = "<p><strong>%s</strong>" % STATUS_TITLE
        ours = [c for c in comments if c.get("comment_html", "").startswith(start)]
    previous = next((c for c in ours if c.get("external_id") == own), ours[0] if ours else None)

    wanted = True if named else waiting
    unsaid = wanted is None and label in ticket.labels
    carried = ""
    if unsaid:
        carried = old_waiting(previous and previous.get("comment_html")) or (
            "<h4>Waiting on you</h4><p>Not restated; the ticket is still labelled %s.</p>" % WAITING_LABEL
        )
    if wanted is not None:
        ticket.set_waiting(label, wanted)

    fields = {"external_source": SOURCE, "external_id": own}
    body = render(facts, text, carried, context.now)
    if previous:
        ticket.plane.call("PATCH", "%scomments/%s/" % (ticket.path, previous["id"]), dict(fields, comment_html=body))
    else:
        ticket.comment(body, **fields)
    print("%s: work status %s" % (ticket.name, "rewritten" if previous else "added"))
    if unsaid:
        print(
            "%s is labelled %s and this status says nothing about it, so the label stays. Say which it is: add a "
            "`## Waiting on you` section, or pass --not-waiting." % (ticket.name, WAITING_LABEL)
        )

    record_links(ticket, facts)
    if ticket.group not in ("triage",) + CLOSED_GROUPS:
        ticket.claim(context.today())
    if target:
        pulls = open_pulls(number, context.cwd, context.ask) if target != "review" else None
        move, why = state_change(ticket, target, pulls, label in ticket.labels)
        if move:
            ticket.move(STATES[target], context.today())
            print("%s: moved to %s" % (ticket.name, ticket.state))
        else:
            print("%s: not moved to %s, %s" % (ticket.name, STATES[target], why))
    write_state(context.cwd, {"ticket": number, "recorded": facts["fingerprint"]})
    return 0


def record_links(ticket, facts):
    wanted = []
    if facts["pull"]:
        title = "Pull request #%d" % facts["pull"]["number"]
        wanted.append((PULL_REQUEST.match, title, facts["pull"]["url"]))
    for change in facts["changes"]:
        if change["url"]:
            title = OPENSPEC + change["name"]
            wanted.append((lambda t, title=title: t == title, title, change["url"]))
    if facts["pushed"] and facts["repository"] and facts["branch"] != "main":
        address = "%s/tree/%s" % (facts["repository"], facts["pushed"])
        wanted.append((lambda t: t.startswith(BRANCH), BRANCH + facts["branch"], address))
    if not wanted:
        return
    links = ticket.links()
    for ours, title, address in wanted:
        ticket.put_link(links, ours, title, address)
    print("%s: links recorded: %s" % (ticket.name, ", ".join(title for _, title, _ in wanted)))


def note(context, number):
    text = context.stdin.read().strip()
    if not text:
        raise PlaneError("give the note on stdin")
    ticket = Ticket.find(context.plane(), number)
    ticket.comment(render_text(text))
    print("%s: note added" % ticket.name)
    return 0


def follows(context, number, earlier):
    """Links a ticket as starting after another. Plane links none that waits in Intake, so there it is only noted."""
    if number == earlier:
        raise PlaneError("a ticket cannot follow itself")
    plane = context.plane()
    ticket = Ticket.find(plane, number)
    other = Ticket.find(plane, earlier)
    if "triage" in (ticket.group, other.group):
        ticket.comment(render_text("Build this after %s." % other.name))
        print("%s: not linked, Intake tickets cannot be; noted: build after %s" % (ticket.name, other.name))
        return 0
    # Not through the MCP: it calls a `dependencies/` address that this Plane does not have.
    body = {"relation_type": "start_after", "issues": [other.id]}
    if not plane.call("POST", ticket.path + "relations/", body):
        raise PlaneError("Plane added no link: %s and %s may be linked another way already" % (ticket.name, other.name))
    print("%s: linked to start after %s" % (ticket.name, other.name))
    return 0


def show(context, number):
    """Prints a ticket and its comments, also one that waits in Intake, which the MCP does not find."""
    plane = context.plane()
    try:
        item = plane.call("GET", "work-items/%s-%d/?expand=state" % (PROJECT, number))
        project, item_id, state = item["project"], item["id"], item["state"]["name"]
    except PlaneError as error:
        if error.status != 404:
            raise
        project, state = project_id(plane), "Intake"
        entries = plane.list("projects/%s/intake-issues/" % project)
        entry = next((e for e in entries if (e.get("issue_detail") or {}).get("sequence_id") == number), None)
        if not entry:
            raise PlaneError("there is no ticket %s-%d" % (PROJECT, number), 404)
        item, item_id = entry["issue_detail"], entry["issue"]
    path = "projects/%s/" % project
    names = {label["id"]: label["name"] for label in plane.list(path + "labels/")}
    print("%s-%d: %s" % (PROJECT, number, item["name"]))
    print("state: %s" % state)
    print("priority: %s" % (item.get("priority") or "none"))
    print("project_id: %s" % project)
    print("workitem_id: %s" % item_id)
    print("labels: %s" % (", ".join(names.get(label, label) for label in item.get("labels") or []) or "none"))
    print()
    print(item.get("description_html") or "No description.")
    comments = plane.list("%swork-items/%s/comments/" % (path, item_id))
    for comment in sorted(comments, key=lambda c: c.get("created_at") or ""):
        print()
        print("--- comment %s" % (comment.get("created_at") or "")[:10])
        print(comment.get("comment_html") or "")
    return 0


def project_id(plane):
    found = next((p["id"] for p in plane.list("projects/") if p.get("identifier") == PROJECT), None)
    if not found:
        raise PlaneError("there is no project %s" % PROJECT)
    return found


def waiting_in_intake(plane, project):
    """The records of the tickets still waiting in Intake. `project` is its path."""
    return [e for e in plane.list(project + "intake-issues/") if e.get("status") in WAITING_IN_INTAKE]


def pick_next(context):
    """Names the ticket to work on: Todo before Backlog, then by priority, then the oldest."""
    plane = context.plane()
    path = "projects/%s/" % project_id(plane)
    blocking = {label["id"] for label in plane.list(path + "labels/") if label["name"] in BLOCKING_LABELS}
    queued = [item for item in plane.list(path + "work-items/?expand=state") if item["state"]["name"] in QUEUES]
    ready = [item for item in queued if not blocking.intersection(item["labels"])]
    if ready:
        first = min(
            ready,
            key=lambda item: (
                QUEUES.index(item["state"]["name"]),
                PRIORITIES.index(item.get("priority") or "none"),
                item["sequence_id"],
            ),
        )
        print(
            "%s-%d: %s (%s, priority %s)"
            % (PROJECT, first["sequence_id"], first["name"], first["state"]["name"], first.get("priority") or "none")
        )
    elif queued:
        names = ", ".join("%s-%d" % (PROJECT, number) for number in sorted(item["sequence_id"] for item in queued))
        print("None to pick: every ticket in Todo and Backlog is labelled %s: %s" % (" or ".join(BLOCKING_LABELS), names))
    else:
        print("None to pick: Todo and Backlog are empty. Triage Intake first.")
    return 0


def children(context, number):
    """Names the open subtickets of a ticket. Plane ignores a filter by parent, so it is done here."""
    plane = context.plane()
    parent = Ticket.find(plane, number)
    found = {
        item["sequence_id"]: (item["name"], item["state"]["name"], item.get("priority"))
        for item in plane.list(parent.project + "work-items/?expand=state")
        if item.get("parent") == parent.id and item["state"]["group"] not in CLOSED_GROUPS
    }
    # The work item list leaves out what waits in Intake.
    for entry in waiting_in_intake(plane, parent.project):
        detail = entry.get("issue_detail") or {}
        if detail.get("parent") == parent.id:
            found[detail["sequence_id"]] = (detail["name"], "Intake", detail.get("priority"))
    for child, (name, state, priority) in sorted(found.items()):
        print("%s-%d: %s (%s, priority %s)" % (PROJECT, child, name, state, priority or "none"))
    if not found:
        print("%s has no open subtickets." % parent.name)
    return 0


def intake(context, number=None):
    """Names the tickets waiting in Intake, or shows one. Ticket search leaves them out, and the MCP lists all in full."""
    plane = context.plane()
    project = project_id(plane)
    path = "projects/%s/" % project
    found = {e["issue_detail"]["sequence_id"]: e for e in waiting_in_intake(plane, path)}
    if number is None:
        # Numbers are given in order, so the lowest is the oldest.
        for sequence, entry in sorted(found.items()):
            print("%s-%d: %s" % (PROJECT, sequence, entry["issue_detail"]["name"]))
        if not found:
            print("No tickets are waiting in Intake.")
        return 0
    if number not in found:
        raise PlaneError("%s-%d is not waiting in Intake" % (PROJECT, number))
    detail = found[number]["issue_detail"]
    names = {label["id"]: label["name"] for label in plane.list(path + "labels/")}
    print("%s-%d: %s" % (PROJECT, number, detail["name"]))
    print("project_id: %s" % project)
    print("workitem_id: %s" % found[number]["issue"])
    print("labels: %s" % (", ".join(names.get(label, label) for label in detail.get("labels") or []) or "none"))
    print()
    print(detail.get("description_html") or "No description.")
    return 0


def question(context, number, answered):
    """Posts the questions a ticket waits on, or the decisions that end the wait. No work status: nothing started."""
    text = context.stdin.read().strip()
    if not text:
        raise PlaneError("give the %s on stdin" % ("decisions" if answered else "questions"))
    ticket = Ticket.find(context.plane(), number)
    label = ticket.waiting_label()
    heading = "Decisions already made" if answered else "Waiting on you"
    ticket.comment(render_text("## %s\n%s" % (heading, text)))
    # Said at once: if the label change fails, the failure must not read as if the comment were missing.
    print("%s: %s recorded" % (ticket.name, heading.lower()))
    ticket.set_waiting(label, not answered)
    print("%s: %s %s" % (ticket.name, WAITING_LABEL, "removed" if answered else "set"))
    return 0


def triage(context, decision, number, original=None):
    """Takes a ticket out of Intake. Only triage runs this."""
    status, state, done = DECISIONS[decision]
    reason = "" if decision == "accept" else context.stdin.read().strip()
    if decision != "accept" and not reason:
        raise PlaneError("give the reason on stdin")
    if original == number:
        raise PlaneError("a ticket cannot be a duplicate of itself")
    plane = context.plane()
    ticket = Ticket.find(plane, number)
    if ticket.group != "triage":
        raise PlaneError("%s is not in Intake, it is %s" % (ticket.name, ticket.state))
    ticket.state_id(state)  # A missing state must show before the decision is made.
    fields = {"status": status}
    if original:
        other = Ticket.find(plane, original)
        fields["duplicate_to"] = other.id
        reason = "Duplicate of %s.\n\n%s" % (other.name, reason)
    ticket.decide(fields)
    print("%s: Intake decision recorded" % ticket.name)
    if reason:
        ticket.comment(render_text(reason))
    ticket.move(state)
    print("%s: %s; moved to %s" % (ticket.name, done, state))
    return 0


def build(context, path):
    """Puts the links of a finished run on its ticket, unless a newer run's are there."""
    try:
        run = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return skipped("this run left nothing to put on a ticket")
    number = which_ticket(run.get("body"), run.get("branch"))
    if not number:
        print("The pull request names no ticket: nothing to update.")
        return 0
    ticket = Ticket.find(context.plane(), number)
    this = (int(run["run"]), int(run.get("attempt") or 1))
    links = ticket.links()
    builds = [(BUILD.match(link.get("title") or ""), link) for link in links]
    builds = [(found, link) for found, link in builds if found]
    if any((int(found.group(1)), int(found.group(2) or 1)) > this for found, _ in builds):
        print("%s: the links of a newer run are there; left as they are" % ticket.name)
        return 0
    name = "Build %d%s" % (this[0], ".%d" % this[1] if this[1] > 1 else "")
    expires = " (expires %s)" % run["expires"] if run.get("expires") else ""
    written = []
    for kind, address, dated in (
        ("Gallery", run.get("gallery"), expires),
        ("Preview APK", run.get("apk"), expires),
        ("CI run", run.get("run_url"), ""),
    ):
        old = [link for found, link in builds if found.group(3) == kind]
        if address:
            same_kind = lambda title, kind=kind: bool(BUILD.match(title)) and BUILD.match(title).group(3) == kind
            ticket.put_link(links, same_kind, "%s: %s%s" % (name, kind, dated), address)
            written.append(kind)
            old = old[1:]
        for link in old:
            ticket.plane.call("DELETE", "%slinks/%s/" % (ticket.path, link["id"]))
    print("%s: links of %s recorded: %s" % (ticket.name, name.lower(), ", ".join(written) or "none"))
    return 0


def closed(context, pull_number=None):
    """What a closed pull request does to its ticket."""
    if pull_number:
        pull = context.ask(["pr", "view", str(pull_number), "--json", "body,headRefName,url,state"], context.cwd)
        if pull is None:
            return skipped("`gh` could not read pull request %d" % pull_number)
        if pull["state"] == "OPEN":
            print("Pull request #%d is open: nothing to do." % pull_number)
            return 0
        body, branch, url, merged = pull["body"], pull["headRefName"], pull["url"], pull["state"] == "MERGED"
    else:
        env = context.env
        body, branch, url = env.get("PR_BODY", ""), env.get("BRANCH", ""), env.get("PR_URL", "")
        merged = env.get("MERGED") == "true"
    number = which_ticket(body, branch)
    if not number:
        print("The pull request names no ticket: nothing to update.")
        return 0
    ticket = Ticket.find(context.plane(), number)
    if not merged:
        ticket.comment(render_text("The pull request was closed without merging: %s" % url))
        print("%s: noted that the pull request was closed unmerged; still %s" % (ticket.name, ticket.state))
        return 0
    pulls = open_pulls(number, context.cwd, context.ask)
    if pulls is None:
        return skipped("%s was not moved: the open pull requests could not be checked" % ticket.name)
    if pulls:
        print("%s: another pull request is open; still %s" % (ticket.name, ticket.state))
        return 0
    if ticket.waiting_label() in ticket.labels:
        if ticket.state == "Done":
            print("%s: already Done" % ticket.name)
            return 0
        move, _ = state_change(ticket, "review", pulls, True)
        if move:
            ticket.move(STATES["review"])
        # The status sweep meets this merge again each time it runs: one note per pull request.
        marker = "merged-owed:%s:%s" % (ticket.name, url)
        if not any(c.get("external_id") == marker for c in ticket.comments()):
            ticket.comment(
                render_text("Merged with the check still owed (%s), so the ticket stays open: %s" % (WAITING_LABEL, url)),
                external_source=SOURCE,
                external_id=marker,
            )
        print("%s: merged, waiting on the owner; %s" % (ticket.name, ticket.state))
        return 0
    move, why = state_change(ticket, "done", pulls, False)
    if move:
        ticket.move(STATES["done"], context.today())
        print("%s: merged; moved to Done" % ticket.name)
    else:
        print("%s: merged; not moved, %s" % (ticket.name, why))
    return 0


def skipped(why):
    """For CI: said in the log, never a failure."""
    print("::notice title=Ticket not updated::%s" % why.replace("%", "%25").replace("\r", " ").replace("\n", " "))
    return 0


def hook(context, event):
    """Claude Code's SessionStart and Stop. Local git only, and silent about its own failures."""
    try:
        given = json.loads(context.stdin.read() or "{}")
        cwd = Path(given.get("cwd") or context.cwd)
        branch = git(cwd, "branch", "--show-current")
        number = branch_ticket(branch)
        if not number:
            return 0
        name = "%s-%d" % (PROJECT, number)
        if event == "session-start":
            print(
                "This branch belongs to ticket %s: read it and its Work status comment (plane skill) before you work on "
                "it, and record its status with ticket.py when the work changes." % name
            )
            return 0
        if given.get("stop_hook_active"):
            return 0
        state = read_state(cwd)
        if state.get("ticket") != number:
            state = {"ticket": number}
        now = fingerprint(cwd)
        if now in (state.get("recorded"), state.get("reminded")):
            return 0
        if not state.get("recorded"):
            ahead = git(cwd, "rev-list", "--count", "origin/main..HEAD") or git(cwd, "rev-list", "--count", "main..HEAD")
            if ahead == "0" and not git(cwd, "status", "--porcelain"):
                return 0
        write_state(cwd, dict(state, reminded=now))
        reason = (
            "Work changed since the last status of %s. Record it with `python3 .agents/skills/plane/ticket.py status %s` "
            "(plane skill, text on stdin), then finish. This reminder does not repeat for the same work." % (name, name)
        )
        print(json.dumps({"decision": "block", "reason": reason}))
    except Exception:
        pass
    return 0


def ticket_number(value):
    found = TICKET.fullmatch(value)
    if not found:
        raise argparse.ArgumentTypeError("write the ticket as %s-<number>" % PROJECT)
    return int(found.group(1))


def parser():
    top = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    commands = top.add_subparsers(dest="command", required=True)
    record = commands.add_parser("status")
    record.add_argument("ticket", type=ticket_number)
    record.add_argument("--state", choices=sorted(STATES))
    waiting = record.add_mutually_exclusive_group()
    waiting.add_argument("--waiting", dest="waiting", action="store_const", const=True)
    waiting.add_argument("--not-waiting", dest="waiting", action="store_const", const=False)
    commands.add_parser("note").add_argument("ticket", type=ticket_number)
    after = commands.add_parser("follows")
    after.add_argument("ticket", type=ticket_number)
    after.add_argument("earlier", type=ticket_number)
    commands.add_parser("show").add_argument("ticket", type=ticket_number)
    commands.add_parser("next")
    commands.add_parser("children").add_argument("ticket", type=ticket_number)
    commands.add_parser("intake").add_argument("ticket", type=ticket_number, nargs="?")
    commands.add_parser("ask").add_argument("ticket", type=ticket_number)
    commands.add_parser("answered").add_argument("ticket", type=ticket_number)
    commands.add_parser("accept").add_argument("ticket", type=ticket_number)
    commands.add_parser("decline").add_argument("ticket", type=ticket_number)
    repeats = commands.add_parser("duplicate")
    repeats.add_argument("ticket", type=ticket_number)
    repeats.add_argument("original", type=ticket_number)
    commands.add_parser("build").add_argument("file")
    commands.add_parser("closed").add_argument("pull", type=int, nargs="?")
    commands.add_parser("hook").add_argument("event", choices=("session-start", "stop"))
    return top


def main(argv=None, context=None):
    argv = sys.argv[1:] if argv is None else argv
    if PROJECT is None:
        try:
            configure(plane_config.load())
        except plane_config.ConfigError as error:
            if argv[:1] == ["hook"]:
                return 0
            if argv[:1] in (["build"], ["closed"]):
                return skipped(str(error))
            print("Failed: %s." % error)
            return 1
    args = parser().parse_args(argv)
    context = context or Context()
    if args.command == "hook":
        return hook(context, args.event)
    in_ci = args.command in ("build", "closed")
    try:
        if args.command == "status":
            return status(context, args.ticket, args.state, args.waiting)
        if args.command == "note":
            return note(context, args.ticket)
        if args.command == "follows":
            return follows(context, args.ticket, args.earlier)
        if args.command == "show":
            return show(context, args.ticket)
        if args.command == "next":
            return pick_next(context)
        if args.command == "children":
            return children(context, args.ticket)
        if args.command == "intake":
            return intake(context, args.ticket)
        if args.command in ("ask", "answered"):
            return question(context, args.ticket, args.command == "answered")
        if args.command in DECISIONS:
            return triage(context, args.command, args.ticket, getattr(args, "original", None))
        if args.command == "build":
            return build(context, args.file)
        return closed(context, args.pull)
    except PlaneError as error:
        why = str(error)
    except Exception as error:
        # An unexpected message could quote anything, so only its kind is printed.
        why = "unexpected %s" % type(error).__name__
    if in_ci:
        return skipped(why)
    print("Failed: %s. Nothing beyond what is listed above was recorded." % why)
    return 1


if __name__ == "__main__":
    sys.exit(main())
