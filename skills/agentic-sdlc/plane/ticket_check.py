#!/usr/bin/env python3
"""Reads the `Ticket:` line of a pull request and checks it against the branch.

Runs on the runner's own Python, which may be 3.9, and uses only the standard library. The project key comes from `.agents/plane.json`. It judges the form of the line and
the branch only; it never contacts the ticket system.

    ticket_check.py check   # in CI: reads the environment, exits 1 on a bad or missing line
"""

import os
import re
import sys

import plane_config
from pr_text import failure_message, quote, report, visible_lines

BRANCHES_THAT_NEED_IT = ("feat/", "fix/")
TITLE = "Ticket"

# Up to three spaces: four or more make the line an indented code block.
TICKET_LINE = re.compile(r"^ {0,3}Ticket:(.*)$")
KEY = EXAMPLE = FORM = BRANCH_FORM = TICKET_ID = BRANCH_TICKET = None  # Set by configure().


def configure(key):
    global KEY, EXAMPLE, FORM, BRANCH_FORM, TICKET_ID, BRANCH_TICKET
    KEY = key
    EXAMPLE = "Ticket: %s-12" % key
    FORM = "Ticket: %s-<number>   or   Ticket: none" % key
    BRANCH_FORM = "feat/%s-<number>-<slug>   or   fix/%s-<number>-<slug>" % (key, key)
    TICKET_ID = re.compile(r"%s-([1-9][0-9]*)" % key)
    BRANCH_TICKET = re.compile(r"^(?:feat|fix)/%s-([1-9][0-9]*)-" % key)


class TicketError(Exception):
    def __init__(self, wrong, why, fix, example=None):
        super().__init__(wrong)
        self.message = failure_message(wrong, why, fix, example or EXAMPLE)


def check(description, branch):
    """Raises TicketError when the description and the branch do not agree. Returns a notice otherwise."""
    lines = [match.group(1).strip() for match in map(TICKET_LINE.match, visible_lines(description)) if match]
    needs_it = branch.startswith(BRANCHES_THAT_NEED_IT)
    if len(lines) > 1:
        raise TicketError(
            "The description has %d `Ticket:` lines: %s." % (len(lines), ", ".join(quote(line) for line in lines)),
            "CI reads one line, and would have to guess which one you mean.",
            "Keep one line.",
        )
    if not lines:
        if needs_it:
            raise TicketError(
                "The pull request description has no `Ticket:` line, and the branch is %s." % quote(branch),
                "A branch that starts with feat/ or fix/ changes what the project does, and every such change answers a "
                "ticket. A line inside an HTML comment or a code block does not count.",
                "Add a line that names the ticket, for example `%s`. Editing the description starts a new run." % EXAMPLE,
            )
        return "No `Ticket:` line, and the branch does not need one."
    value = lines[0]
    if value.lower() == "none":
        if needs_it:
            raise TicketError(
                "The line says `Ticket: none`, and the branch is %s." % quote(branch),
                "Only branches that do not start with feat/ or fix/ may go without a ticket.",
                "File the ticket (`/plane-ticket`), rename the branch to %s and write the ticket's number on the line." % BRANCH_FORM,
            )
        return "The description says no ticket."
    found = TICKET_ID.fullmatch(value)
    if not found:
        raise TicketError("%s is not a ticket." % quote(value), "CI reads the ticket as %s- and a number." % KEY, "Write the line as: " + FORM)
    if needs_it:
        on_branch = BRANCH_TICKET.match(branch)
        if not on_branch:
            raise TicketError(
                "The branch %s does not name its ticket." % quote(branch),
                "The branch and the line must name the same ticket, so a change cannot be linked to the wrong one.",
                "Rename the branch to the form %s." % BRANCH_FORM,
                "feat/%s-12-landscape-preview" % KEY,
            )
        if on_branch.group(1) != found.group(1):
            raise TicketError(
                "The line names %s-%s and the branch %s names %s-%s."
                % (KEY, found.group(1), quote(branch), KEY, on_branch.group(1)),
                "The branch and the line must name the same ticket, so a change cannot be linked to the wrong one.",
                "Make both name the ticket this change answers.",
            )
    return "Ticket %s-%s." % (KEY, found.group(1))


def run(env):
    if KEY is None:
        try:
            configure(plane_config.load(env.get("PLANE_CONFIG"))["project"])
        except plane_config.ConfigError as error:
            print("::error title=%s::%s" % (TITLE, error))
            return 1
    try:
        notice = check(env.get("PR_BODY", ""), env.get("BRANCH", ""))
    except TicketError as error:
        report(error.message, title=TITLE, env=env)
        return 1
    print("::notice title=%s::%s" % (TITLE, notice))
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv != ["check"]:
        print(__doc__)
        return 2
    return run(os.environ)


if __name__ == "__main__":
    sys.exit(main())
