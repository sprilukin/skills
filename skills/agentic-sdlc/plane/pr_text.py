"""Reading a pull request description, and reporting what is wrong with it. Standard library only; Python 3.9."""

import os
import re

FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
CODE_SPAN = re.compile(r"(`+)(?:(?!\1).)+\1")
QUOTE_LIMIT = 200


def failure_message(wrong, why, fix, example):
    return "\n".join(
        [
            "What is wrong: " + wrong,
            "Why the check requires it: " + why,
            "What to change: " + fix,
            "Example: " + example,
        ]
    )


def report(message, title, env=None):
    """Puts a failure in the job log, as an annotation too, and in the job summary."""
    env = os.environ if env is None else env
    first = message.split("\n", 1)[0].replace("%", "%25").replace("\r", " ")
    print(message, flush=True)
    print("::error title=%s::%s" % (title, first), flush=True)
    summary = env.get("GITHUB_STEP_SUMMARY")
    if summary:
        # No line of a message starts with text a user wrote, so nothing in it can close the block.
        with open(summary, "a", encoding="utf-8") as out:
            out.write("### %s failed\n\n~~~text\n%s\n~~~\n" % (title, message))


def quote(value):
    """A value from the description, safe to print: one line, no control characters, bounded."""
    if len(value) > QUOTE_LIMIT:
        value = value[:QUOTE_LIMIT] + "..."
    return repr(value)


def visible_lines(description):
    """The lines of a Markdown text that are outside HTML comments and fenced code blocks."""
    fence = None
    in_comment = False
    for line in description.splitlines():
        if fence:
            closing = FENCE.match(line)
            if closing and closing.group(1).startswith(fence) and not closing.group(2).strip():
                fence = None
            continue
        if not in_comment:
            opening = FENCE.match(line)
            # A backtick fence cannot have a backtick in its info string: that is an inline code span.
            if opening and not (opening.group(1)[0] == "`" and "`" in opening.group(2)):
                fence = opening.group(1)
                continue
        # What a comment hides is blanked rather than cut, so text after `-->` does not move to the line's start.
        shown = []
        position = 0
        # An opener quoted in a code span is text, not the start of a comment.
        masked = CODE_SPAN.sub(lambda span: "x" * len(span.group(0)), line)
        while position < len(line):
            if in_comment:
                end = line.find("-->", position)
                if end < 0:
                    shown.append(" " * (len(line) - position))
                    break
                shown.append(" " * (end + 3 - position))
                position = end + 3
                in_comment = False
            else:
                start = masked.find("<!--", position)
                if start < 0:
                    shown.append(line[position:])
                    break
                shown.append(line[position:start])
                position = start
                in_comment = True
        yield "".join(shown).rstrip()
