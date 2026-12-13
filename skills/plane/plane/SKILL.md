---
name: plane
description: Shared rules for the project's Plane tickets, covering names, ticket text and keeping a started ticket's status current. Use when you work on a Plane ticket (<KEY>-<n>) or need to read or note something on one. To file, triage, pick or sweep tickets use plane-ticket, plane-triage, plane-pick or plane-status.
allowed-tools: mcp__plane, Bash(python3 .agents/skills/plane/ticket.py:*), Bash(python3 .agents/skills/plane/attach.py:*), Bash(gh pr list:*), Bash(gh pr view:*)
---

## The project

Read `.agents/plane.json` first: `project` is the key, written `<KEY>` below and in the other `plane` skills, and `modules` lists the project's modules. Then read the file it names in `rules` (`docs/agents/plane-rules.md` by default): the project's own rules. Where they differ from these skills, they win. If `plane.json` is missing, stop and offer the `plane-setup` skill.

Plane is where work is listed for people; OpenSpec holds the technical plan. A ticket holds the plain what and why and the status, never a spec. How it works for the owner, running Plane and troubleshooting: [references/runbook.md](references/runbook.md).

Tools: read, search and create with the `plane` MCP server (`.mcp.json`). Read one ticket with `ticket.py show <KEY>-<n>`: fields, ids and comments, in any state. Write comments, status, questions, triage decisions and the state of started work with `ticket.py`, which makes addresses clickable. `attach.py` is for files. List the tickets waiting in Intake with `ticket.py intake`, not with the MCP's `intake list`, which returns every one in full. List a ticket's open subtickets with `ticket.py children <KEY>-<n>`, not with the MCP, which returns every ticket of the project.

Calling the MCP on this Plane:

- Pass `project_id` to every call that takes it; without it some answer "Page not found".
- Set labels with `workitem update`, `labels` being the whole list of ids. Not `manage_label`, which does not find a ticket in Intake.
- Link "B is built after A" with `ticket.py follows <KEY>-B <KEY>-A`, not `workitem_relation`, which answers "Page not found". Plane links no ticket that waits in Intake, so there the command only notes it.
- There is no `workitem count` and no `pql` or `filters`: list, with `per_page` at most 100, follow `next_cursor`, and filter yourself.
- `module manage_workitems` takes `add_ids` as a string, not a list.
- A result may be a JSON string with the data under `result`: parse it before you use it.

| Verb | Skill |
| --- | --- |
| File a finding or idea | `plane-ticket` |
| Walk Intake | `plane-triage` |
| Work on a ticket | `plane-pick` |
| Counts and closing merged tickets | `plane-status` |

## Names

- Project `<KEY>`, tickets `<KEY>-<n>`. States: `Intake` (or `Triage` if the instance has no Intake, see the runbook), `Backlog`, `Todo` (the owner's queue of what to do next; only the owner fills it), `In Progress`, `In Review`, `Done`, `Declined`, `Duplicate`.
- Labels: one of `type:feature` `type:bug` `type:idea` `type:chore`; one of `source:agent` `source:human`; flags `needs-images` `needs-info` `waiting-on-you` (waits for the owner's answer or manual check).
- Priority Urgent, High, Medium, Low: only triage sets it. Modules: those in `.agents/plane.json`.

## Before any verb

List the project's states with the MCP. If it fails or a state above is missing (`Intake` is never listed: Plane hides it), say what is wrong and stop. When filing, first save the findings to `~/plane-inbox/pending-<timestamp>.md` so nothing is lost, and file them when Plane answers again.

## Recording work

Run from the ticket's worktree: branch, commit, uncommitted and unpushed work, task count and pull request are read from there. On a branch older than `ticket.py`, run the main checkout's copy by its full path.

```bash
python3 .agents/skills/plane/ticket.py status <KEY>-12 --state progress <<'EOF'
## Done
- ...
## Next
- ...
EOF
```

Sections: `## Done`, `## Next`, `## Blockers`, `## Waiting on you`. Plain lines and `- ` items. It rewrites the ticket's one "Work status" comment and its links, so write the whole current picture each time.

Record when:

- you start producing something for the ticket, a proposal, a reproducing test or code (`--state progress`; discussion alone moves nothing);
- you learn something, hit a blocker or have a question;
- you are about to end a turn with changes;
- the pull request opens (`--state review`).

Waiting on the owner: name it under `## Waiting on you` (add `--waiting`) and the ticket gets `waiting-on-you`. Once nothing is waited for, pass `--not-waiting` and leave the section out; otherwise the label stays. A ticket nothing was produced for gets no status: use `ticket.py ask` and `ticket.py answered` (see `plane-pick`).

What you learn goes in one place: design, a decision or a task in the OpenSpec change (the ticket gets at most a one-line pointer); anything else, or with no change, on the ticket with `ticket.py note <KEY>-12` (text on stdin), for example a cause you ruled out and why.

`ticket.py` keeps the dates and the assignee; don't set them yourself. A `status` on an open ticket outside Intake assigns the `claude` member (others stay) and sets the start date if there is none. A move to `Done`, by `status` or `closed`, sets the end date (Plane's due date). So record the first status as soon as work starts, or the start date is late.

Never commit or push only to record a status. If `ticket.py` fails, say that nothing was recorded.

## Ticket text

Above a `---` line, plain words that name no file, class or function:
`## What is happening or wanted`, `## Why it matters`, `## Done when` (checkable, as the user would see it).
Below it, `## Agent notes`: where it came from (branch, commit, session topic), files and symbols, what was tried or ruled out, the OpenSpec change if any. From a grilling or explore session add `### Decisions already made` (settled answers) and `### Still open`.

## Never

- Never put the key or the Plane address in the repository, a ticket or a pull request.
- Never move a ticket out of `Intake` outside triage, or set a priority.
- Never start work on a finding instead of filing it.
