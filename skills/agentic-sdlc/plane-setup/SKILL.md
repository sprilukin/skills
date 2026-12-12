---
name: plane-setup
description: Wires a repository up for the Plane ticket skills (plane, plane-ticket, plane-triage, plane-pick, plane-status), or refreshes it after they are updated. Use when the user wants to set up Plane tickets in a project, or a plane skill reports that .agents/plane.json is missing.
allowed-tools: Bash(python3 .agents/skills/plane-setup/install.py:*), Bash(git status:*), Bash(git diff:*)
---

The other `plane` skills must be installed in the repository already, in `.agents/skills/` with `.claude/skills/` linking to them (`npx skills add sprilukin/skills`). Claude Code only.

1. If there is no `.agents/plane.json`, ask for the Plane project key and its modules, in one question.
2. Run `python3 .agents/skills/plane-setup/install.py`, the first time with `--project <KEY>`, `--source <name>` (default: the folder's name; give the repository's name in a worktree) and one `--module <name>` each.
3. Do what it lists under "to do". For the rules file, fill in what the repository already says (`AGENTS.md`, CI, runbooks) and delete empty sections.
4. Commands that `plane-pick` should run without asking and that are this project's own (its build tool, say) go in `permissions.allow` in `.claude/settings.json`: propose them, and add them once the user agrees.
5. Show `git diff`. Don't commit unless asked.

It replaces `.claude/agents/ticket-worker.md` and `ticket-reviewer.md`; project wording belongs in the rules file. It never replaces `plane.json`, the rules file, a workflow or the pull request template.

Creating the project in Plane itself is in `.agents/skills/plane/references/runbook.md`.
