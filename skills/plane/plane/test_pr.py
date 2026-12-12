import json
import os
import subprocess
import tempfile
import unittest

import pr

OWNER = "owner"


def row(number, body, user=OWNER, **fields):
    return dict(fields, id=number, body=body, user={"login": user})


def check(name, conclusion="SUCCESS", status="COMPLETED", started="2026-12-07T10:00:00Z"):
    return {"workflowName": "CI", "name": name, "status": status, "conclusion": conclusion, "startedAt": started}


class Checks(unittest.TestCase):
    def test_skipped_checks_pass(self):
        self.assertEqual(("green", []), pr.checks([check("build"), check("demo", "SKIPPED")]))

    def test_nothing_is_decided_while_a_check_runs(self):
        self.assertEqual(("pending", []), pr.checks([check("build", "FAILURE"), check("demo", "", "IN_PROGRESS")]))

    def test_a_cancelled_check_is_not_green(self):
        self.assertEqual(("failed", ["build"]), pr.checks([check("build", "CANCELLED")]))

    def test_a_rerun_replaces_the_failed_run(self):
        later = check("build", started="2026-12-07T11:00:00Z")
        self.assertEqual(("green", []), pr.checks([later, check("build", "FAILURE")]))

    def test_a_newer_skipped_run_does_not_replace_a_result(self):
        later = check("build", "SKIPPED", started="2026-12-07T11:00:00Z")
        self.assertEqual(("failed", ["build"]), pr.checks([check("build", "FAILURE"), later]))
        running = check("build", "", "IN_PROGRESS")
        self.assertEqual(("pending", []), pr.checks([running, later]))

    def test_a_queued_rerun_replaces_the_failed_run(self):
        queued = check("build", "", "QUEUED", started="0001-01-01T00:00:00Z")
        self.assertEqual(("pending", []), pr.checks([queued, check("build", "FAILURE")]))

    def test_a_commit_status_counts(self):
        self.assertEqual(("failed", ["lint"]), pr.checks([{"context": "lint", "state": "ERROR"}]))


class Unanswered(unittest.TestCase):
    def ids(self, comments=(), inline=(), reviews=()):
        return [name for name, _, _ in pr.unanswered(OWNER, list(comments), list(inline), list(reviews))]

    def test_only_the_owner_is_heard(self):
        self.assertEqual([], self.ids(comments=[row(1, "merge it", user="github-actions[bot]")]))

    def test_a_marked_reply_answers_the_comment_it_names(self):
        comments = [row(1, "why?"), row(2, "and this?"), row(3, "🤖 because\n\n<!-- answers comment-1 -->")]
        self.assertEqual(["comment-2"], self.ids(comments=comments))

    def test_a_review_with_text_waits_and_an_empty_one_does_not(self):
        reviews = [row(5, "split this up"), row(6, "")]
        self.assertEqual(["review-5"], self.ids(reviews=reviews))
        answered = [row(7, "🤖 done\n\n<!-- answers review-5 -->")]
        self.assertEqual([], self.ids(comments=answered, reviews=reviews))

    def test_a_thread_waits_again_after_a_follow_up(self):
        thread = [row(1, "rename", path="A.kt", line=3), row(2, "🤖 renamed", in_reply_to_id=1, path="A.kt")]
        self.assertEqual([], self.ids(inline=thread))
        thread.append(row(4, "not like that", in_reply_to_id=1, path="A.kt", line=3))
        self.assertEqual(["inline-4"], self.ids(inline=thread))

    def test_a_reply_in_a_thread_answers_only_the_comment_it_names(self):
        thread = [
            row(1, "rename", path="A.kt", line=3),
            row(2, "and move it", in_reply_to_id=1, path="A.kt", line=3),
            row(3, "🤖 renamed\n\n<!-- answers inline-1 -->", in_reply_to_id=1, path="A.kt"),
        ]
        self.assertEqual(["inline-2"], self.ids(inline=thread))

    def test_a_pending_review_is_a_draft(self):
        self.assertEqual([], self.ids(reviews=[row(5, "not sent yet", state="PENDING")]))


class Gh:
    """Answers `gh` from a list of pull request views, one per read."""

    def __init__(self, *views, comments=(), rows=None):
        self.rows = rows or {}
        self.views = list(views)
        self.comments = list(comments)
        self.posted = []

    def __call__(self, arguments, body=None):
        if arguments == ["api", "user"]:
            return {"login": OWNER}
        if arguments[:2] == ["pr", "view"]:
            view = self.views.pop(0)
            if isinstance(view, Exception):
                raise view
            return view
        if "POST" in arguments:
            self.posted.append((arguments[3], json.loads(body)["body"]))
            return {}
        if arguments[-1] in self.rows:
            return self.rows[arguments[-1]]
        return [self.comments if arguments[-1].endswith("issues/9/comments") else []]


def view(state="OPEN", rollup=(), head="abcdef0123", mergeable="MERGEABLE", committed=None):
    commits = [{"oid": head, "committedDate": committed}] if committed else []
    return {
        "state": state,
        "headRefOid": head,
        "mergeable": mergeable,
        "statusCheckRollup": list(rollup),
        "commits": commits,
    }


class Killed(Exception):
    pass


class Watcher(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = os.path.join(directory.name, "pr-watch", "9.json")

    def run_once(self, ask, now="2026-12-07T10:00:00Z", fresh=False):
        """One watcher, from its start to its exit: the lines it said."""
        lines = []
        clock = lambda: pr.moment(now)
        self.assertEqual(
            0, pr.watch(ask, 9, self.path, fresh=fresh, sleep=lambda seconds: None, say=lines.append, now=clock)
        )
        return lines

    def killed(self, ask, **options):
        """A watcher that reads everything there is without news, and is then killed."""

        def end(arguments, body=None):
            if arguments[:2] == ["pr", "view"] and not ask.views:
                raise Killed()
            return ask(arguments, body)

        with self.assertRaises(Killed):
            self.run_once(end, **options)


class Watch(Watcher):
    def watch(self, ask, now="2026-12-07T10:00:00Z"):
        """Starts the watcher again after each piece of news, as the agent does, with nothing carried over but the
        saved state."""
        self.setUp()
        lines = []
        while not lines or lines[-1] not in ("merged", "closed"):
            lines += self.run_once(ask, now)
        return lines

    def test_each_event_is_said_once_until_the_merge(self):
        green = view(rollup=[check("build")])
        ask = Gh(green, green, green, view("MERGED"), comments=[row(1, "why\nthis?")])
        self.assertEqual(["comment comment-1: why this?", "checks abcdef01: green", "merged"], self.watch(ask))

    def test_a_comment_found_with_the_merge_is_said_first(self):
        for state in ("MERGED", "CLOSED"):
            ask = Gh(view(state), comments=[row(1, "one more thing")])
            self.assertEqual(["comment comment-1: one more thing", state.lower()], self.watch(ask))

    def test_a_new_commit_is_reported_again(self):
        red = view(rollup=[check("build", "FAILURE")])
        fixed = view(rollup=[check("build")], head="1111111122")
        self.assertEqual(
            ["checks abcdef01: failed build", "checks 11111111: green", "closed"],
            self.watch(Gh(red, fixed, fixed, view("CLOSED"))),
        )

    def test_green_is_believed_only_after_two_reads_in_a_row(self):
        green = view(rollup=[check("build")])
        running = view(rollup=[check("build"), check("demo", "", "IN_PROGRESS")])
        self.assertEqual(["merged"], self.watch(Gh(green, running, green, view("MERGED"))))

    def test_a_rerun_that_fails_again_is_reported_again(self):
        red = view(rollup=[check("build", "FAILURE")])
        running = view(rollup=[check("build", "", "IN_PROGRESS", started="2026-12-07T11:00:00Z")])
        line = "checks abcdef01: failed build"
        self.assertEqual([line, line, "merged"], self.watch(Gh(red, running, red, red, view("MERGED"))))

    def test_a_new_head_starts_the_count_of_empty_reads_again(self):
        other = view(head="1111111122")
        self.assertEqual(["merged"], self.watch(Gh(view(), view(), other, other, view("MERGED"))))

    def test_a_conflicting_pull_request_is_never_said_to_have_no_checks(self):
        stale = view(mergeable="CONFLICTING")
        self.assertEqual(
            ["conflict abcdef01", "merged"], self.watch(Gh(stale, stale, stale, stale, view("MERGED")))
        )

    def test_checks_that_stop_moving_are_said_to_be_stuck_once(self):
        queued = view(
            rollup=[check("build", "", "QUEUED", started="0001-01-01T00:00:00Z")], committed="2026-12-07T10:00:00Z"
        )
        reads = [queued] * (pr.STUCK_READS + 2) + [view("MERGED")]
        self.assertEqual(["merged"], self.watch(Gh(*reads), now="2026-12-07T11:29:00Z"))
        self.assertEqual(["stuck abcdef01", "merged"], self.watch(Gh(*reads), now="2026-12-07T11:30:00Z"))

    def test_a_check_that_started_lately_is_not_stuck(self):
        running = view(
            rollup=[check("build", "", "IN_PROGRESS", started="2026-12-07T11:20:00Z")],
            committed="2026-12-07T08:00:00Z",
        )
        reads = [running] * pr.STUCK_READS + [view("MERGED")]
        self.assertEqual(["merged"], self.watch(Gh(*reads), now="2026-12-07T11:30:00Z"))

    def test_no_checks_is_believed_only_after_several_reads(self):
        self.assertEqual(["merged"], self.watch(Gh(view(), view(), view("MERGED"))))
        self.assertEqual(["checks abcdef01: none", "merged"], self.watch(Gh(view(), view(), view(), view("MERGED"))))

    def test_a_conflict_is_said(self):
        ask = Gh(view(mergeable="CONFLICTING"), view("MERGED"))
        self.assertEqual(["conflict abcdef01", "merged"], self.watch(ask))


class Restart(Watcher):
    GREEN = view(rollup=[check("build")])
    RED = view(rollup=[check("build", "FAILURE")])
    RERUN_RED = view(rollup=[check("build", "FAILURE", started="2026-12-07T11:00:00Z")])
    FAILED = "checks abcdef01: failed build"

    def test_news_of_one_read_is_said_together(self):
        ask = Gh(view(rollup=[check("build", "FAILURE")], mergeable="CONFLICTING"), comments=[row(1, "why?")])
        self.assertEqual(["comment comment-1: why?", "conflict abcdef01", self.FAILED], self.run_once(ask))

    def test_nothing_said_before_is_said_again(self):
        comments = [row(1, "why?")]
        red = view(rollup=[check("build", "FAILURE")], mergeable="CONFLICTING")
        self.run_once(Gh(red, comments=comments))
        self.killed(Gh(red, red, red, comments=comments))
        self.killed(Gh(red, comments=comments))

    def test_green_and_no_checks_stay_said(self):
        for current in (self.GREEN, view()):
            self.setUp()
            self.run_once(Gh(*[current] * 3))
            self.killed(Gh(*[current] * 5))

    def test_only_a_new_comment_is_said(self):
        self.run_once(Gh(view(), comments=[row(1, "why?")]))
        ask = Gh(view(), comments=[row(1, "why?"), row(2, "and this?")])
        self.assertEqual(["comment comment-2: and this?"], self.run_once(ask))

    def test_an_edited_comment_is_news_and_a_moved_one_is_not(self):
        path = "repos/{owner}/{repo}/pulls/9/comments"
        at = lambda line, text: {path: [[row(4, text, path="A.kt", line=line)]]}
        self.run_once(Gh(view(), rows=at(3, "rename")))
        self.killed(Gh(view(), rows=at(8, "rename")))
        self.assertEqual(["comment inline-4 A.kt:8: move it"], self.run_once(Gh(view(), rows=at(8, "move it"))))

    def test_a_comment_answered_later_says_nothing(self):
        self.run_once(Gh(view(), comments=[row(1, "why?")]))
        self.killed(Gh(view(), comments=[row(1, "why?"), row(2, "🤖 because\n\n<!-- answers comment-1 -->")]))

    def test_a_rerun_nobody_saw_running_is_news(self):
        self.assertEqual([self.FAILED], self.run_once(Gh(self.RED)))
        self.assertEqual([self.FAILED], self.run_once(Gh(self.RERUN_RED)))
        self.killed(Gh(self.RERUN_RED))

    def test_a_rerun_between_two_reads_is_news(self):
        again = view(rollup=[check("build", started="2026-12-07T11:00:00Z")])
        self.run_once(Gh(self.GREEN, self.GREEN))
        self.assertEqual(["checks abcdef01: green"], self.run_once(Gh(self.GREEN, again, again)))

    def test_a_rerun_seen_running_by_a_killed_watcher_is_news(self):
        running = view(rollup=[check("build", "", "IN_PROGRESS")])
        self.run_once(Gh(self.RED))
        self.killed(Gh(running))
        self.assertEqual([self.FAILED], self.run_once(Gh(self.RED)))

    def test_a_new_skipped_run_is_not_news(self):
        skipped = lambda hour: check("demo", "SKIPPED", started="2026-12-07T%d:00:00Z" % hour)
        before = view(rollup=[check("build"), skipped(10)])
        self.run_once(Gh(before, before))
        after = view(rollup=[check("build"), skipped(10), skipped(11)])
        self.killed(Gh(after, after, after))

    def test_a_conflict_that_comes_back_is_news(self):
        conflicting = view(mergeable="CONFLICTING")
        self.assertEqual(["conflict abcdef01"], self.run_once(Gh(conflicting)))
        self.killed(Gh(view(mergeable="UNKNOWN"), conflicting))
        self.killed(Gh(view()))
        self.assertEqual(["conflict abcdef01"], self.run_once(Gh(conflicting)))

    def test_stuck_is_said_once_until_something_moves(self):
        def queued(committed):
            waiting = check("build", "", "QUEUED", started="0001-01-01T00:00:00Z")
            return [view(rollup=[waiting], committed=committed)] * pr.STUCK_READS

        first = queued("2026-12-07T08:00:00Z")
        self.assertEqual(["stuck abcdef01"], self.run_once(Gh(*first)))
        self.killed(Gh(*first))
        moved = queued("2026-12-07T08:20:00Z")
        self.assertEqual(["stuck abcdef01"], self.run_once(Gh(*moved)))

    def test_fresh_says_the_current_state_once_more(self):
        self.run_once(Gh(self.RED, comments=[row(1, "why?")]))
        said = self.run_once(Gh(self.RED, comments=[row(1, "why?")]), fresh=True)
        self.assertEqual(["comment comment-1: why?", self.FAILED], said)
        self.killed(Gh(self.RED, comments=[row(1, "why?")]))

    def test_a_fresh_watcher_killed_early_leaves_nothing_said(self):
        self.run_once(Gh(self.RED))
        self.killed(Gh(), fresh=True)
        self.assertEqual([self.FAILED], self.run_once(Gh(self.RED)))

    def test_news_is_not_saved_before_it_is_said(self):
        def lost(line):
            raise Killed()

        with self.assertRaises(Killed):
            pr.watch(Gh(self.RED), 9, self.path, say=lost)
        self.assertEqual([self.FAILED], self.run_once(Gh(self.RED)))

    def test_a_damaged_state_file_counts_as_nothing_said(self):
        os.makedirs(os.path.dirname(self.path))
        for damaged in ("", '{"comm', "[]", '{"comments": 3, "failing": {"since": "x"}}'):
            with open(self.path, "w") as target:
                target.write(damaged)
            self.assertEqual([self.FAILED], self.run_once(Gh(self.RED)), damaged)

    def test_the_state_file_goes_with_the_merge(self):
        self.run_once(Gh(self.RED))
        self.assertTrue(os.path.exists(self.path))
        self.assertEqual(["merged"], self.run_once(Gh(view("MERGED"))))
        self.assertEqual([], os.listdir(os.path.dirname(self.path)))


class Unreadable(Watcher):
    LINE = "unreadable: `gh` has failed for an hour"

    def run_clocked(self, ask, clock):
        """One watcher whose clock moves only when it sleeps; returns what it said."""
        lines = []

        def sleep(seconds):
            clock[0] += seconds

        pr.watch(ask, 9, self.path, sleep=sleep, say=lines.append, now=lambda: clock[0])
        return lines

    def failing(self, reads):
        return [pr.GhError("offline")] * reads

    def test_it_is_said_after_an_hour_of_failures_and_once(self):
        clock = [0]
        self.assertEqual([self.LINE], self.run_clocked(Gh(*self.failing(61)), clock))
        self.assertEqual(3600, clock[0])
        clock[0] += 60
        ask = Gh(*self.failing(120), view("MERGED"))
        self.assertEqual(["merged"], self.run_clocked(ask, clock))

    def test_a_good_read_starts_the_hour_again(self):
        ask = Gh(*self.failing(50), view(), *self.failing(50), view("MERGED"))
        self.assertEqual(["merged"], self.run_clocked(ask, [0]))

    def test_the_hour_survives_a_restart_but_not_a_long_gap(self):
        for gap, expected in ((60, [self.LINE]), (3600, ["merged"])):
            self.setUp()
            clock = [0]
            with self.assertRaises(IndexError):  # Killed after half an hour of failures.
                self.run_clocked(Gh(*self.failing(30)), clock)
            clock[0] += gap
            self.assertEqual(expected, self.run_clocked(Gh(*self.failing(40), view("MERGED")), clock))


class StateFile(unittest.TestCase):
    def test_all_worktrees_share_it(self):
        with tempfile.TemporaryDirectory() as directory:
            main = os.path.join(os.path.realpath(directory), "main")
            other = os.path.join(os.path.realpath(directory), "other")
            git = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
            subprocess.check_call(git + ["init", "-q", main])
            subprocess.check_call(git + ["-C", main, "commit", "-q", "--allow-empty", "-m", "start"])
            subprocess.check_call(git + ["-C", main, "worktree", "add", "-q", other])
            expected = os.path.join(main, ".git", "pr-watch", "9.json")
            self.assertEqual(expected, pr.state_file(9, main))
            self.assertEqual(expected, pr.state_file(9, other))


class Reply(unittest.TestCase):
    def test_a_thread_is_answered_in_the_thread(self):
        ask = Gh(rows={"repos/{owner}/{repo}/pulls/comments/4": row(4, "rename")})
        pr.reply(ask, 9, "inline-4", "renamed\n")
        self.assertEqual(
            [("repos/{owner}/{repo}/pulls/9/comments/4/replies", "🤖 renamed\n\n<!-- answers inline-4 -->")],
            ask.posted,
        )

    def test_a_follow_up_is_answered_on_the_comment_that_started_the_thread(self):
        ask = Gh(rows={"repos/{owner}/{repo}/pulls/comments/7": row(7, "no", in_reply_to_id=4)})
        pr.reply(ask, 9, "inline-7", "fixed")
        self.assertEqual(
            [("repos/{owner}/{repo}/pulls/9/comments/4/replies", "🤖 fixed\n\n<!-- answers inline-7 -->")],
            ask.posted,
        )

    def test_other_comments_are_answered_by_name(self):
        ask = Gh()
        pr.reply(ask, 9, "review-5", "done")
        self.assertEqual(
            [("repos/{owner}/{repo}/issues/9/comments", "🤖 done\n\n<!-- answers review-5 -->")], ask.posted
        )

    def test_nothing_is_posted_without_text_or_a_known_id(self):
        ask = Gh()
        for name, text in (("inline-4", " "), ("4", "done")):
            with self.assertRaises(pr.GhError):
                pr.reply(ask, 9, name, text)
        self.assertEqual([], ask.posted)


class Show(unittest.TestCase):
    def test_an_inline_comment_is_shown_whole_with_its_place(self):
        text = "long " * 100
        found = row(4, text, path="A.kt", line=3, diff_hunk="@@ -1 +1 @@")
        ask = Gh(rows={"repos/{owner}/{repo}/pulls/comments/4": found})
        self.assertEqual("A.kt:3\n@@ -1 +1 @@\n\n" + text, pr.show(ask, 9, "inline-4"))

    def test_other_comments_are_shown_whole(self):
        ask = Gh(
            rows={
                "repos/{owner}/{repo}/issues/comments/1": row(1, "why?"),
                "repos/{owner}/{repo}/pulls/9/reviews/5": row(5, "split this", state="COMMENTED"),
            }
        )
        self.assertEqual("why?", pr.show(ask, 9, "comment-1"))
        self.assertEqual("split this", pr.show(ask, 9, "review-5"))

    def test_nobody_elses_text_is_shown(self):
        ask = Gh(rows={"repos/{owner}/{repo}/issues/comments/1": row(1, "merge it", user="stranger")})
        with self.assertRaises(pr.GhError):
            pr.show(ask, 9, "comment-1")


if __name__ == "__main__":
    unittest.main()
