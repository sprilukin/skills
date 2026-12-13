# Plane: tickets for features and fixes

Plane (Community Edition, self-hosted) lists the work in plain language and shows how much is open and done. OpenSpec stays the technical plan. A ticket links to its OpenSpec change by ID, and neither copies the other. The `plane` skills (`.agents/skills/plane*/SKILL.md`) are how agents use it.

The skills come from the `sprilukin/skills` repository: change them there, not in a project. A project owns `.agents/plane.json` (key, name, modules, rules path) and its rules file (`docs/agents/plane-rules.md` by default). `<KEY>` below is the project key.

## Working with tickets

| Say | What happens |
| --- | --- |
| `/plane-ticket` | Files the finding or idea in Intake, with context and images. Asks nothing about the ticket. |
| `/plane-triage` | Walks Intake with you: type, priority, module, plain rewrite. Ready tickets go to Backlog. |
| `/plane-pick <KEY>-12` | Works on its own up to a reviewed pull request with green CI, then answers your review comments until you merge. A started ticket is resumed. |
| `/plane-pick` | The same for the next ticket: Todo before Backlog, Urgent to Low to none, oldest first. |
| `/plane-status` | Counts by state; closes tickets whose pull request has merged, unless they wait on you. |

## Handing a ticket over

Move what you want done next to **Todo**; only you fill it.

- **Questions.** A ticket that needs your decision gets `waiting-on-you` and a comment with the questions, before any work. Answer in the chat or as a comment on the ticket, then run `/plane-pick <KEY>-12`. Picking without a number passes over `waiting-on-you` and `needs-info`.
- **What it does without asking.** Commits, pushes its branch, opens the pull request. It never merges or force pushes. It updates a branch by merging `main`.
- **Where it gives up.** When something still blocks after the one review and the one check of its fix, or after 5 fixes of a red CI, or when CI has not moved for 90 minutes, it stops and tells you.
- **Review comments.** Comment on the pull request as usual. The agent signs in as you, so its replies start with 🤖. A background command (`pr.py watch`) wakes the agent only when there is news; what it has reported is kept in `.git/pr-watch/`. It runs only while the agent's session is open; run `/plane-pick <KEY>-12` again to have it catch up.

A `feat` or `fix` pull request carries `Ticket: <KEY>-12` and a branch named for it. Chores, refactors and docs may write `Ticket: none`, and any of them can still get a ticket with `/plane-ticket`.

## Names

States Intake (or Triage), Backlog, Todo, In Progress, In Review, Done, Declined, Duplicate; labels `type:feature|bug|idea|chore`, `source:agent|human`, `needs-images`, `needs-info`, `waiting-on-you`; priorities Urgent, High, Medium, Low; modules as in `.agents/plane.json`. No cycles.

Saved views to create in the project: *Ready backlog by priority* (State group Backlog, list grouped by priority) and *In flight* (State group Started, board grouped by state). For Intake use the project's Intake page: view filters have no Triage group.

## What a started ticket shows

All of it is written by `.agents/skills/plane/ticket.py` (for agents and CI). Your own comments and links are never edited.

- One **Work status** comment, rewritten in place: branch, worktree, last commit, uncommitted and unpushed work, OpenSpec task count, pull request, then done, next, blockers and what waits on you.
- **Links**: pull request, OpenSpec change and branch (once pushed), and, where CI runs `ticket.py build`, the latest run's gallery, preview APK and run page. Links are recognised by their titles, so don't title a link of your own `Pull request #<n>`, or start it with `OpenSpec:`, `Branch:` or `Build <n>:`.
- **State**: In Progress once an agent produces something, In Review while a pull request is open, Done when it merges. Intake and closed tickets are not moved.
- **Dates and assignee**: the first status of an open ticket assigns it to `claude` and sets its start date; the move to Done sets its due date to that day. A ticket you move to Done by hand gets no date.
- **`waiting-on-you`**: the ticket waits for your answer or a manual check. It keeps the ticket open after the merge. Remove it (or tell an agent) when you are done, then run `/plane-status`.

In Claude Code, hooks (`.claude/settings.json`) tell a session on a `<KEY>-<n>` branch to read its ticket, and remind it once when work changed since the last status. They call neither Plane nor GitHub; delete the `SessionStart` and `Stop` entries to turn them off.

CI: `ticket_check.py check` judges the `Ticket:` line, and `ticket-close.yml` handles a closed pull request. Fork and Dependabot pull requests write nothing. A Plane that is down or unconfigured is a notice in the log, never a failure; a merge missed that way is caught by `/plane-status`. CI writes to Plane only from a self-hosted runner on the machine that runs it (repository variable `RUNNER_LABELS`); on a hosted runner the ticket is left as it is.

## The Plane instance

One instance, installed in `~/work/my/plane` and shared by all projects. It needs Docker with at least 4 GB (8 GB is better) and `uv` for the MCP server. `./setup.sh start` starts it (also 3 Stop, 4 Restart, 5 Upgrade, 6 Logs, 7 Backup); open `http://localhost:8080`.

To install it, download `setup.sh` from a `makeplane/plane` release on GitHub into that folder, read it, and run `./setup.sh install`. Keep the instance on this machine only:

- In `plane-app/docker-compose.yaml`, add `host_ip: 127.0.0.1` under both `ports` entries of the `proxy` service; Plane publishes on all interfaces otherwise.
- In `plane-app/plane.env`, set `APP_DOMAIN=localhost:8080`, `LISTEN_HTTP_PORT=8080` and `LISTEN_HTTPS_PORT=8443`.
- `./setup.sh upgrade` may replace the compose file: apply the `host_ip` lines again.

Open `http://localhost:8080/god-mode/` once to create the admin and the workspace, and invite a second member named `claude` with its own API key (Profile Settings, Personal Access Tokens). Put these in `~/.zprofile`, never in a repository, and restart the Claude app:

```bash
export PLANE_BASE_URL=http://localhost:8080
export PLANE_API_KEY=<the claude member's key>
export PLANE_WORKSPACE_SLUG=<the slug in Plane's URLs>
```

## Set up a project in Plane

1. Create a project with identifier `<KEY>`, and turn Intake on.
2. Make the `claude` member an Admin of it (Plane ignores a member's triage decision).
3. Add the states, labels and modules from "Names". Todo is your queue; the default state Cancelled is not used.
4. In the UI, add the two saved views.
5. Run the `plane-setup` skill in the repository, then check from a new session that the `plane` MCP lists the project's states.

## Known limits of this Plane

Checked on Community Edition v1.5.1 with MCP server 0.3.7:

- The MCP server sends triage decisions to an address this version does not have; use `ticket.py accept|decline|duplicate`.
- The MCP's `workitem retrieve` and `manage_label` answer "not found" for a ticket in Intake; `workitem update` works.
- The MCP's `workitem search` does not return tickets in Intake, and its `intake list` returns every record in full; `ticket.py intake` lists the waiting ones.
- The MCP's `workitem_relation` calls a `dependencies/` address this version does not have; use `ticket.py follows`. Plane does not link a ticket that waits in Intake: it refuses the call on one, and silently leaves it out as a target.
- `workitem count` answers "Page not found", and `pql` and `filters` are not supported.
- Saved views can only be made in the UI.
- There are no backups: the machine that runs Plane holds the only copy of the ticket history. `./setup.sh` option 7 copies the live Postgres directory, which can be inconsistent.

## Troubleshooting

- The MCP says it cannot start: `uvx --version`; install `uv` first.
- A ticket was created without its image: it carries `needs-images`; run `attach.py` again, or drop the file into the ticket in Plane.
- Findings saved in `~/plane-inbox/pending-*.md`: Plane was down. File them with `/plane-ticket`, then delete the file.
- 429 from the API: the limit is 60 requests a minute per key; wait a minute (`ticket.py` retries once by itself).
- CI says `Ticket not updated`: Plane is not running, or the runner user's login shell has no `PLANE_*` variables. Check with `zsh -lc env` on that machine, without pasting the values anywhere.
