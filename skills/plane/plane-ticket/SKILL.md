---
name: plane-ticket
description: Files a finding or idea as a ticket in the project's Plane. Use when the user says "file this", "make a ticket", "park this for later", or agrees to file out-of-scope work you noticed.
allowed-tools: mcp__plane, Bash(python3 .agents/skills/plane/ticket.py:*), Bash(python3 .agents/skills/plane/attach.py:*)
---

Read `.agents/skills/plane/SKILL.md` first: names, ticket text and what to do when Plane does not answer.

Never ask about the ticket itself. One finding: create it. Several: list them in one line each, ask "File these N?" once, then create each.

1. Search open tickets for the title words, and read the titles in `ticket.py intake`: search leaves Intake out. `ticket.py intake <KEY>-<n>` shows one in full. A match: add the new context with `ticket.py note` and say so; create nothing.
2. Create with the MCP's `intake create` (`name`, `description_html`); the ticket's id is the `issue` field of the result, not the record's `id`. Then set the labels with `workitem update` (`labels` is the whole list of ids; `manage_label` and `retrieve` answer "not found" in Intake). It goes to `Intake` with `source:agent` (or `source:human` if the user dictated it), a suggested `type:*`, no priority. Type is `type:idea` when unsure.
3. Images: attach each file you can read with `python3 .agents/skills/plane/attach.py <project-id> <work-item-id> <file>` and show it in the plain part. An image that exists only in the chat cannot be attached: describe it, add `needs-images`, say so. Files the user left in `~/plane-inbox/` can be attached. A failed upload never blocks the ticket.
4. One that has to be built after another: `python3 .agents/skills/plane/ticket.py follows <KEY>-<later> <KEY>-<earlier>`. It notes this on the later ticket; triage makes the link.
5. Say the ticket numbers. Do not start the work.

Chores, refactors and docs get a ticket on request, as `type:chore`.
