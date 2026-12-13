---
name: plane-pick
description: Takes a Plane ticket (<KEY>-<n>, or the next one in Todo and Backlog) all the way on its own to a reviewed pull request with green CI, then answers the owner's review comments until the merge. Use when the user says pick, /plane-pick with a ticket, "take the next ticket", "work on" a ticket, or resumes such work.
allowed-tools: mcp__plane, Agent, PushNotification, Bash(python3 .agents/skills/plane/ticket.py:*), Bash(python3 .agents/skills/plane/pr.py:*), Bash(python3 .agents/skills/plane/attach.py:*), Bash(openspec:*), Bash(git status:*), Bash(git diff:*), Bash(git log:*), Bash(git fetch:*), Bash(git branch:*), Bash(git switch:*), Bash(git worktree list:*), Bash(git add:*), Bash(git commit:*), Bash(git merge:*), Bash(git push), Bash(git push -u origin feat/*), Bash(git push -u origin fix/*), Bash(git push -u origin refactor/*), Bash(git push -u origin perf/*), Bash(git push -u origin test/*), Bash(git push -u origin docs/*), Bash(git push -u origin build/*), Bash(git push -u origin ci/*), Bash(git push -u origin chore/*), Bash(gh pr list:*), Bash(gh pr view:*), Bash(gh pr checks:*), Bash(gh pr create:*), Bash(gh pr edit:*), Bash(gh run list:*), Bash(gh run view:*), Bash(gh run rerun:*)
---

Read `.agents/skills/plane/SKILL.md` first: the project's settings and rules, names, ticket text and recording work.

"The project's checks" are the ones the project's rules file names; if it names none, those in `AGENTS.md`.

The owner does not want to babysit. Run every step below without asking between them. Stop only where this page says to; if the user asked to stop earlier ("only the proposal"), stop there.

Picking a ticket is the request to commit, push the ticket's branch and open its pull request. It is not permission to merge the pull request, force push or rewrite pushed commits, or to do anything the project's rules forbid. Bring `main` into the branch with `git merge origin/main`, never with a rebase.

**Stopping for the owner** always means: record why on the ticket, send a push notification, say it in chat, end the turn. Notify only for that and for a green pull request.

The pre-approved commands can lapse once the owner sends another message: when they answer a question or come back, invoke the `plane-pick` skill again before going on.

Every `ticket-worker` and `ticket-reviewer` brief carries the ticket's text and decisions. A question for the owner from a worker:

- Before the pull request: commit locally, record the status with `--waiting` and the questions under `## Waiting on you`, stop. Push nothing and open no pull request.
- With the pull request open: record it the same way, notify and say it in chat; if it came from a comment, reply to that comment with it. Push nothing for it, never commit unresolved files (`git merge --abort` a merge left unresolved), and keep watching.

## 1. Choose

Named ticket: take it. None named: `python3 .agents/skills/plane/ticket.py next`, say the choice in one line and go on. When it finds none, repeat what it says and stop (offer triage only when Todo and Backlog are empty).

Read the ticket and all its comments (`ticket.py show <KEY>-<n>`). First, a ticket in Intake or closed (Done, Declined, Duplicate, Cancelled): say so and stop. Otherwise, with a "Work status" comment, or In Progress or In Review: go to **Resume**.

## 2. Is it enough to work alone?

Before any branch, read the ticket against the code, specs and decisions it touches. A question is for the owner only if it is:

- user-visible behaviour or wording with several reasonable answers;
- what is in or out of scope;
- a conflict with a spec, a recorded decision, or a rule in `AGENTS.md` or the project's rules;
- a bug you cannot tell is a bug.

Technical choices are yours: make them and list them in the pull request. Never ask what the ticket or a comment already decided. A manual check (a physical device, say) is not a question: build everything, and record the check as owed (step 7).

Questions left: ask all at once, each with your recommended answer. Record them with `ticket.py ask <KEY>-<n>` (questions on stdin) and stop. The ticket keeps its state.

Answers, in chat or in a ticket comment: record them with `ticket.py answered <KEY>-<n>` (decisions on stdin) and go on.

## 3. Claim and build

1. Read the ticket again: if it has been started meanwhile, another session has it; say so, and choose again if none was named.
2. The worktree must be clean; otherwise stop. `git fetch origin`, then `git switch -c <type>/<KEY>-<n>-<slug> origin/main` (`feat` for a feature, `fix` for a bug, `chore` otherwise; slug 3-6 words). A branch the tool already made for this ticket's work, with nothing on it, may be renamed instead.
3. Record the status with `--state progress`.
4. Start a `ticket-worker` subagent to build, whatever the size of the work. Give it the ticket type and the branch name, and wait for it. Don't build, or read through what it changed, yourself.

## 4. Review, before the pull request

Run the project's checks until they pass (skip them when nothing they check changed); a new `ticket-worker` fixes what fails. Then commit, staging files by path.

1. Start a `ticket-reviewer` subagent, however small the diff. Give it the branch name. This is the only full review.
2. No blockers: done.
3. Blockers: start a new `ticket-worker` with the findings. It may not weaken a test or a guard, and says of each blocker whether it fixed it; one it did not fix: stop for the owner. Check `git status` and `git diff --stat`, run the checks, commit.
4. If that fix changed code or tests, start one more `ticket-reviewer` on the fix commits alone, with the findings they were to fix, and those you rejected and why. A fix to documents only gets no second check. A blocker in this check that you don't reject: stop for the owner, with the list.

Nits are listed in the pull request and not fixed. Once reviewed, put that, the nits and the rejected findings in the work status, so a resumed session does not review again.

You orchestrate: you neither build, review nor fix. You may reject a finding you can show is wrong; say so in the pull request.

## 5. Pull request

Push with `git push -u origin <branch>` (later pushes: `git push`) and `gh pr create`, body from `.github/pull_request_template.md` with `Ticket: <KEY>-<n>` and any other line the project's rules ask for. Add what you decided yourself, the nits and findings you rejected. Record the status with `--state review`.

## 6. Get it green, then watch

Run `python3 .agents/skills/plane/pr.py watch <pr-number>` as a background shell command (Bash with `run_in_background` and `timeout` 7200000; in the REPL, which has no `run_in_background`, run it through `$` with `.nothrow().timeout(3000)`, which moves it to the background after 3 seconds), then end your turn. It prints nothing until there is news, then prints it and exits, which wakes you. Handle every line, then start it again the same way, also after stopping for the owner, until it says `merged` or `closed`. It remembers what it has said; `--fresh` makes it say the current state again, so pass that only on **Resume**. Never run two for one pull request.

If it ends without printing a line below (killed, timed out, crashed), start it again without a word to the owner. The third such end in a row within a few minutes: stop for the owner, and don't restart it.

| Line | Do |
| --- | --- |
| `checks <sha>: green` or `none` | `none` means CI skips these files. First time for this pull request or after your changes: notify, say it is ready to merge. Keep watching. |
| `checks <sha>: failed ...` | Start a `ticket-worker` with the branch name and the run id from `gh run list --branch <branch>`. It reads the log and fixes the cause, or says it is a flake or outside the ticket. A flake gets one `gh run rerun <run-id> --failed`; if that run fails again, tell the new worker it was already rerun once: it fixes the cause, or you stop for the owner. A fix: run the checks, commit, push. At most **5** fixes until it is green again; keep the count in the work status. Stop for the owner after the fifth, or when the cause is outside the ticket (the runner is down, `main` is broken). |
| `stuck <sha>` | Checks are pending and nothing has moved for 90 minutes (a runner may be down): stop for the owner. |
| `conflict <sha>` | `git fetch origin`, `git merge origin/main`, have a `ticket-worker` resolve the conflicts, run the checks, commit, push. |
| `comment <id> ...` | Read it in full with `python3 .agents/skills/plane/pr.py show <pr-number> <id>`. A change: a `ticket-worker` makes it; run the checks, commit, have a `ticket-reviewer` review that commit alone, given the comment and the findings you rejected, handle blockers as in step 4, add its nits to the pull request, push only once no blockers are left (otherwise stop for the owner), wait for green, then reply. A question: answer it, change nothing. Reply to each id with `python3 .agents/skills/plane/pr.py reply <pr-number> <id>` (text on stdin); never post comments another way, or they read as the owner's. A comment that needs a decision you cannot make: reply with the question and notify. |
| `merged` | First answer the `comment` lines still unanswered (a change they ask for no longer fits this pull request: offer it as a ticket). Then run `python3 .agents/skills/plane/ticket.py closed <pr-number>`, say what happened, stop. |
| `closed` | Say so and stop. |
| `unreadable` | `gh` has failed for an hour. Say so; keep watching. |

Never fix a failure by weakening a test, or loosening a guard.

## 7. Owed checks

Anything only the owner can check goes under `## Waiting on you` (with `--waiting`) and in the pull request. It does not hold the pull request back, and keeps the ticket open after the merge.

## Resume

Create no second branch.

1. Find the branch or worktree the status names (`git worktree list`, `git branch -a --list '*<KEY>-<n>-*'`). If it is gone, say so and ask.
2. Compare the status with what is there: last commit, uncommitted files, task count, pull request. Say where they differ.
3. If the branch has commits the status does not mention, record a new status before going on.
4. Continue there at the step the work has reached, with the OpenSpec change if there is one. Unfinished building goes to a `ticket-worker`, told what is already done. With an open pull request, go to step 6 and start the watcher with `--fresh`: it reports what is unanswered, failed or in conflict. Commits that were never reviewed go through step 4 first.
5. Waiting on an answer that is there now: record it with `ticket.py answered`. That removes `waiting-on-you`: if a manual check is still owed, pass `--waiting` and the `## Waiting on you` section on the next status, or the merge closes the ticket. Otherwise pass `--not-waiting`.
6. Stopped on a blocker in the check of a fix: a `ticket-worker` does what the owner decided and that fix gets one check (step 4), with no second full review.
