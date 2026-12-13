---
name: plane-status
description: Shows how many tickets are in each state in the project's Plane and closes those whose pull request merged. Use when the user asks for ticket status, what is in progress, or what is in the backlog.
allowed-tools: mcp__plane, Bash(python3 .agents/skills/plane/ticket.py:*), Bash(gh pr list:*), Bash(gh pr view:*)
---

Read `.agents/skills/plane/SKILL.md` first.

Show counts by state and list what is In Progress and In Review, marking `waiting-on-you`. Count from `workitem list` with `project_id`, every page.

Sweep: for each In Review ticket, find its pull request with `gh pr list --state merged --search "<KEY>-<n>"`; merged: run `python3 .agents/skills/plane/ticket.py closed <pr-number>`. It moves the ticket to `Done`, unless it is labelled `waiting-on-you` (it stays In Review, with a note) or another pull request for it is open (left as it is). To move a ticket by hand, change its state and note why; for `Done`, also set `target_date` to today and `start_date` if it is empty.
