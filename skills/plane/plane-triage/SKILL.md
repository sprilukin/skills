---
name: plane-triage
description: Walks the Plane Intake with the owner and moves ready tickets to Backlog. Use when the user says triage, or asks what is waiting in Intake.
allowed-tools: mcp__plane, Bash(python3 .agents/skills/plane/ticket.py:*), Bash(gh pr list:*), Bash(gh pr view:*)
---

Read `.agents/skills/plane/SKILL.md` first: names and ticket text.

Read `Intake` oldest first: `python3 .agents/skills/plane/ticket.py intake` lists the waiting tickets in that order, and `ticket.py intake <KEY>-<n>` shows one in full, with its `project_id` and `workitem_id` for the MCP. Don't use the MCP's `intake list`. For each ticket propose, in one short block: type, priority, module, a plain rewrite if the top is unclear, and any split or duplicate. Apply what the user approves. Backlog only when it has a type, a priority and a complete `Done when`; otherwise it stays in Intake with `needs-info`. Never move a ticket to `Todo`: the owner does. Finish with the sweep in `.agents/skills/plane-status/SKILL.md`.

A ticket noted "Build this after <KEY>-n" (or the same in other words): once both have left Intake, run `ticket.py follows <KEY>-<later> <KEY>-<earlier>`. Plane links none before that.

On a ticket in Intake, set fields with the MCP's `workitem update` (`labels` replaces the whole list; `retrieve` and `manage_label` answer "not found"). Then decide with `ticket.py`, not the MCP's `intake update`, which fails on this Plane:

```bash
python3 .agents/skills/plane/ticket.py accept <KEY>-12                  # to Backlog
python3 .agents/skills/plane/ticket.py decline <KEY>-12 <<'EOF'         # reason on stdin
...
EOF
python3 .agents/skills/plane/ticket.py duplicate <KEY>-12 <KEY>-7 <<'EOF'  # <KEY>-12 repeats <KEY>-7
...
EOF
```
