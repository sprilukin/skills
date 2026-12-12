#!/usr/bin/env python3
"""Follows a ticket's pull request until it is merged or closed.

    pr.py watch <pr-number> [--fresh]     # silent until there is news; prints it and exits
    pr.py show <pr-number> <id>           # the full text of the comment `watch` named
    pr.py reply <pr-number> <id> < text   # answers it

Events: `checks <sha>: green|failed ...|none`, `stuck <sha>` (checks pending and none has started or finished for 90
minutes), `conflict <sha>`, `comment <id> [<path>:<line>]: <text>`, `merged`, `closed`, `unreadable` (`gh` has failed
for an hour).

It runs as a background command, so its exit is what wakes the agent. What it has said is saved per pull request in
the shared `.git` directory, and a watcher started again stays quiet about it; `--fresh` forgets that first.

`gh` is signed in as the owner, so an agent's answers are told from the owner's comments by the mark they start with.
Only the owner's comments are reported: anyone else's text is not an instruction. Standard library only.
"""

import argparse
import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time

MARK = "🤖"
ANSWERS = re.compile(r"<!-- answers (\S+) -->")
PASSED = ("SUCCESS", "NEUTRAL", "SKIPPED")
# Reads in a row without any check before it is believed that none will come.
QUIET_READS = 3
# Reads in a row before green is believed: a job that `needs:` another can be missing from the list for a moment.
GREEN_READS = 2
# How long nothing may start or finish before pending checks are stuck. The age comes from GitHub's own times, so that a
# restarted watcher still knows it; the reads give a late rerun time to start.
STUCK_SECONDS = 90 * 60
STUCK_READS = 10
EVERY_SECONDS = 60
# How long every read must fail before it is said. After a longer gap between two failures (the machine slept, or no
# watcher ran) the hour starts again.
UNREADABLE_SECONDS = 60 * 60
UNREADABLE_GAP_SECONDS = 10 * 60
# A read that hangs would leave the watcher silent for good.
READ_TIMEOUT_SECONDS = 120


class GhError(Exception):
    pass


def gh(arguments, body=None):
    try:
        done = subprocess.run(
            ["gh"] + arguments,
            input=body,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            # Not for a post: one that is cut off may still arrive.
            timeout=READ_TIMEOUT_SECONDS if body is None else None,
        )
    except subprocess.TimeoutExpired:
        raise GhError("`gh` did not answer")
    if done.returncode:
        raise GhError(done.stderr.strip()[:200])
    return json.loads(done.stdout) if done.stdout.strip() else None


def api(ask, path):
    return [row for page in ask(["api", "--paginate", "--slurp", path]) for row in page]


def moment(text):
    """GitHub's time in seconds, or None: it writes the year 1 for what has not happened."""
    if not text or text.startswith("0001"):
        return None
    return datetime.datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()


def run_order(check):
    started = moment(check.get("startedAt"))
    if started is None and check.get("status") not in (None, "COMPLETED"):
        return float("inf")  # Queued: newer than every run that has started.
    return started or 0


def latest_runs(rollup):
    """The run that counts for each check. A rerun replaces the earlier run, but a skipped run (an edit of the title
    makes them) never replaces a result."""
    latest = {}
    for check in sorted(rollup, key=run_order):
        key = (check.get("workflowName"), check.get("name") or check.get("context"))
        if check.get("conclusion") == "SKIPPED" and latest.get(key, check).get("conclusion") != "SKIPPED":
            continue
        latest[key] = check
    return latest


def checks(rollup):
    """(`green`, `failed`, `pending` or `none`, the failed names)."""
    latest = latest_runs(rollup)
    if not latest:
        return "none", []
    failed, pending = [], False
    for (_, name), check in latest.items():
        if "status" in check and check["status"] != "COMPLETED":
            pending = True
            continue
        result = check.get("conclusion") if "status" in check else check.get("state")
        if result in ("PENDING", "EXPECTED"):
            pending = True
        elif result not in PASSED:
            failed.append(name)
    if pending:
        return "pending", []
    return ("failed", sorted(failed)) if failed else ("green", [])


def last_activity(pull):
    """When the head was committed or a check of it last started or finished, whichever is latest; None if unknown."""
    times = [c.get("committedDate") for c in pull.get("commits") or [] if c.get("oid") == pull["headRefOid"]]
    for check in pull["statusCheckRollup"] or []:
        times += [check.get("startedAt"), check.get("completedAt")]
    return max(filter(None, map(moment, times)), default=None)


def mine(owner, row):
    """Whether the owner's account wrote this and it says something. A pending review is a draft."""
    by_owner = (row.get("user") or {}).get("login") == owner
    return by_owner and row.get("state") != "PENDING" and bool((row.get("body") or "").strip())


def place(row):
    return "%s:%s" % (row.get("path"), row.get("line") or row.get("original_line") or "?")


def unanswered(owner, comments, inline, reviews):
    """The owner's comments that no marked reply answers, as (id, where, text)."""
    marked = lambda row: row["body"].lstrip().startswith(MARK)
    answered = {
        found
        for row in comments + inline
        if mine(owner, row) and marked(row)
        for found in ANSWERS.findall(row["body"])
    }
    waiting = []
    threads = {}
    for row in sorted(inline, key=lambda r: r["id"]):
        if mine(owner, row):
            threads.setdefault(row.get("in_reply_to_id") or row["id"], []).append(row)
    for thread in threads.values():
        # A marked reply answers the comment it names; one that names none answers all that came before it.
        covered = max((r["id"] for r in thread if marked(r) and not ANSWERS.search(r["body"])), default=0)
        for row in thread:
            name = "inline-%d" % row["id"]
            if row["id"] > covered and not marked(row) and name not in answered:
                waiting.append((name, place(row), row["body"]))
    for kind, rows in (("comment", comments), ("review", reviews)):
        for row in rows:
            name = "%s-%d" % (kind, row["id"])
            if mine(owner, row) and not marked(row) and name not in answered:
                waiting.append((name, "", row["body"]))
    return waiting


def read(ask, number, owner):
    pull = ask(["pr", "view", str(number), "--json", "state,headRefOid,mergeable,statusCheckRollup,commits"])
    found = unanswered(
        owner,
        api(ask, "repos/{owner}/{repo}/issues/%d/comments" % number),
        api(ask, "repos/{owner}/{repo}/pulls/%d/comments" % number),
        api(ask, "repos/{owner}/{repo}/pulls/%d/reviews" % number),
    )
    return pull, found


def runs(rollup):
    """What tells one result from the next: a rerun has new times and links, even when it ends the same way and nobody
    saw it running. Skipped runs are left out, as a new one changes no result."""
    fields = ("workflowName", "name", "context", "startedAt", "detailsUrl", "targetUrl")
    return sorted(
        [str(check.get(field) or "") for field in fields]
        for check in latest_runs(rollup).values()
        if check.get("conclusion") != "SKIPPED"
    )


def state_file(number, directory=os.path.dirname(os.path.abspath(__file__))):
    """In the `.git` directory that all worktrees share."""
    found = subprocess.check_output(["git", "rev-parse", "--git-common-dir"], cwd=directory, universal_newlines=True)
    return os.path.normpath(os.path.join(directory, found.strip(), "pr-watch", "%d.json" % number))


def load(path):
    """What was said before. Anything unreadable counts as never said: saying it twice is better than losing it."""
    try:
        with open(path, encoding="utf-8") as source:
            found = json.load(source)
    except (OSError, ValueError):
        return {}
    if not isinstance(found, dict):
        return {}
    kinds = {"comments": list, "checks": str, "conflict": str, "stuck": str, "failing": dict}
    state = {key: found[key] for key, kind in kinds.items() if isinstance(found.get(key), kind)}
    if not all(isinstance(state.get("failing", {}).get(key, 0), (int, float)) for key in ("since", "last")):
        del state["failing"]
    return state


def save(path, state):
    """Whole or not at all, also when the watcher is killed halfway."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")
    with os.fdopen(handle, "w", encoding="utf-8") as target:
        json.dump(state, target)
    os.replace(temporary, path)


def forget(path):
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


def failed_read(state, at):
    """Notes a failed read in `state`; returns the line to say once reads have failed for an hour."""
    failing = state.get("failing") or {}
    if "since" not in failing or at - failing.get("last", 0) > UNREADABLE_GAP_SECONDS:
        failing = {"since": at}
    say = not failing.get("said") and at - failing["since"] >= UNREADABLE_SECONDS
    state["failing"] = dict(failing, last=at, said=bool(say or failing.get("said")))
    return ["unreadable: `gh` has failed for an hour"] if say else []


def watch(ask, number, path, fresh=False, sleep=time.sleep, say=print, now=time.time):
    """Reads until there is news, says all of it and returns. `path` holds what has been said."""
    if fresh:
        forget(path)
    state = load(path)
    owner = last_head = None
    quiet = green = pending = 0

    while True:
        before = dict(state)  # Values are replaced, never changed in place.
        news = []
        try:
            owner = owner or ask(["api", "user"])["login"]
            pull, found = read(ask, number, owner)
        except (GhError, ValueError, KeyError, OSError):
            news = failed_read(state, now())
        else:
            state.pop("failing", None)
            # Before the state: a comment written just before the merge is still reported.
            said = set(state.get("comments", []))
            for name, where, text in found:
                # By id and text, not place: a push moves the line an inline comment is on.
                key = "%s %s" % (name, hashlib.sha1(text.encode()).hexdigest()[:12])
                if key not in said:
                    said.add(key)
                    first = " ".join(text.split())[:200]
                    news.append("comment %s: %s" % ("%s %s" % (name, where) if where else name, first))
            state["comments"] = sorted(said)
            if pull["state"] != "OPEN":
                for line in news + [pull["state"].lower()]:
                    say(line)
                forget(path)
                return 0
            head = pull["headRefOid"][:8]
            if head != last_head:
                last_head = head
                quiet = green = pending = 0
            if pull["mergeable"] == "CONFLICTING":
                if state.get("conflict") != head:
                    state["conflict"] = head
                    news.append("conflict %s" % head)
            elif pull["mergeable"] == "MERGEABLE":
                # Gone, so the next one is news. Not on UNKNOWN, which GitHub says while it works it out again.
                state.pop("conflict", None)
            rollup = pull["statusCheckRollup"] or []
            result, failed = checks(rollup)
            # A conflicting pull request gets no run, so having none says nothing then.
            quiet = quiet + 1 if result == "none" and pull["mergeable"] != "CONFLICTING" else 0
            green = green + 1 if result == "green" else 0
            pending = pending + 1 if result == "pending" else 0
            line = None
            if green >= GREEN_READS or quiet >= QUIET_READS:
                line = "checks %s: %s" % (head, result)
            elif result == "failed":
                line = "checks %s: failed %s" % (head, ", ".join(failed))
            elif result == "pending":
                # A rerun: whatever it ends with is news again.
                state.pop("checks", None)
                since = last_activity(pull)
                if pending >= STUCK_READS and since is not None and now() - since >= STUCK_SECONDS:
                    # Once for each time things stop moving.
                    episode = "%s %d" % (head, since)
                    if state.get("stuck") != episode:
                        state["stuck"] = episode
                        news.append("stuck %s" % head)
            if line:
                key = json.dumps([line, runs(rollup)])
                if state.get("checks") != key:
                    state["checks"] = key
                    news.append(line)
        # Said before it is saved: a watcher killed in between says it again rather than never.
        for line in news:
            say(line)
        if state != before:
            save(path, state)
        if news:
            return 0
        sleep(EVERY_SECONDS)


def parse(name):
    kind, _, identifier = name.partition("-")
    if kind not in ("inline", "comment", "review") or not identifier.isdigit():
        raise GhError("write the id as `watch` printed it")
    return kind, identifier


def show(ask, number, name):
    """The whole comment, if it is the owner's."""
    kind, identifier = parse(name)
    path = {
        "inline": "pulls/comments/%s" % identifier,
        "comment": "issues/comments/%s" % identifier,
        "review": "pulls/%d/reviews/%s" % (number, identifier),
    }[kind]
    row = ask(["api", "repos/{owner}/{repo}/" + path])
    if not mine(ask(["api", "user"])["login"], row):
        raise GhError("%s is not a comment of the owner's" % name)
    if kind != "inline":
        return row["body"]
    return "%s\n%s\n\n%s" % (place(row), row.get("diff_hunk") or "", row["body"])


def reply(ask, number, name, text):
    kind, identifier = parse(name)
    if not text.strip():
        raise GhError("give the reply on stdin")
    body = "%s %s\n\n<!-- answers %s -->" % (MARK, text.strip(), name)
    if kind == "inline":
        # GitHub takes replies on the comment that started the thread only.
        row = ask(["api", "repos/{owner}/{repo}/pulls/comments/%s" % identifier])
        root = row.get("in_reply_to_id") or row["id"]
        path = "repos/{owner}/{repo}/pulls/%d/comments/%d/replies" % (number, root)
    else:
        path = "repos/{owner}/{repo}/issues/%d/comments" % number
    ask(["api", "--method", "POST", path, "--input", "-"], json.dumps({"body": body}))
    return 0


def main(argv=None, ask=gh):
    top = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    commands = top.add_subparsers(dest="command", required=True)
    watching = commands.add_parser("watch")
    watching.add_argument("pull", type=int)
    watching.add_argument("--fresh", action="store_true", help="report the current state again")
    for command in ("show", "reply"):
        named = commands.add_parser(command)
        named.add_argument("pull", type=int)
        named.add_argument("id")
    args = top.parse_args(argv)
    if args.command == "watch":
        say = lambda line: print(line, flush=True)
        return watch(ask, args.pull, state_file(args.pull), fresh=args.fresh, say=say)
    if args.command == "show":
        try:
            print(show(ask, args.pull, args.id))
        except GhError as error:
            print("Failed: %s." % error)
            return 1
        return 0
    try:
        reply(ask, args.pull, args.id, sys.stdin.read())
    except GhError as error:
        print("Failed: %s. No reply was posted." % error)
        return 1
    print("Replied to %s" % args.id)
    return 0


if __name__ == "__main__":
    sys.exit(main())
