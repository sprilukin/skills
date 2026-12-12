#!/usr/bin/env python3
"""Wires a repository up for the `plane` skills. Safe to run again, for example after `npx skills update`.

    install.py [--root <dir>] [--project <KEY>] [--source <name>] [--module <name>]...

`--project` is needed only while there is no `.agents/plane.json`. The agents are the skills' own and are replaced; every
other file is the project's: it is created when missing, and hooks and the MCP server are added beside what is there.
"""

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

TEMPLATES = Path(__file__).resolve().parent / "templates"
RULES = "docs/agents/plane-rules.md"
KEY = re.compile(r"[A-Z][A-Z0-9]*")
TICKET_PY = "$CLAUDE_PROJECT_DIR/.agents/skills/plane/ticket.py"
HOOKS = {"SessionStart": "session-start", "Stop": "stop"}
SERVER = {"command": "zsh", "args": ["-lc", "exec uvx plane-mcp-server stdio"]}
# What a workflow that already does the job mentions.
WORKFLOWS = {"ticket-check.yml": "ticket_check.py", "ticket-close.yml": "ticket.py closed"}
OLD_PATH = ".github/scripts/ticket_check.py"


class SetupError(Exception):
    pass


def read_json(path, empty):
    if not path.exists():
        return empty
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        raise SetupError("%s is not valid JSON; nothing was written" % path) from None
    if not isinstance(found, dict):
        raise SetupError("%s does not hold an object; nothing was written" % path)
    return found


def as_json(value):
    return json.dumps(value, indent=2) + "\n"


def template(name):
    return (TEMPLATES / name).read_text(encoding="utf-8")


def plan(root, project=None, source=None, modules=()):
    """(files to write as {path: text}, things the user still has to do). Reads only, so a refusal changes nothing."""
    files, notes = {}, []
    config_path = root / ".agents" / "plane.json"
    config = read_json(config_path, None)
    if config is None:
        if not project or not KEY.fullmatch(project):
            raise SetupError("give --project, the Plane project key, such as APP")
        config = {"project": project, "source": source or root.name, "modules": list(modules), "rules": RULES}
        files[config_path] = as_json(config)
    key = config.get("project") or ""

    rules = root / (config.get("rules") or RULES)
    if not rules.exists():
        files[rules] = template("plane-rules.md")
        notes.append("fill in %s" % rules.relative_to(root))

    for name in ("ticket-worker.md", "ticket-reviewer.md"):
        files[root / ".claude" / "agents" / name] = template(name)

    settings_path = root / ".claude" / "settings.json"
    settings = read_json(settings_path, {})
    added = False
    for event, argument in HOOKS.items():
        entries = settings.setdefault("hooks", {}).setdefault(event, [])
        if "plane/ticket.py" not in json.dumps(entries):
            command = 'test -f "%s" && python3 "%s" hook %s || true' % (TICKET_PY, TICKET_PY, argument)
            entries.append({"hooks": [{"type": "command", "command": command, "timeout": 30}]})
            added = True
    if added:
        files[settings_path] = as_json(settings)

    mcp_path = root / ".mcp.json"
    mcp = read_json(mcp_path, {})
    if "plane" not in mcp.setdefault("mcpServers", {}):
        mcp["mcpServers"]["plane"] = SERVER
        files[mcp_path] = as_json(mcp)

    folder = root / ".github" / "workflows"
    existing = {path: path.read_text(encoding="utf-8") for path in sorted(folder.glob("*.y*ml"))}
    for name, mark in WORKFLOWS.items():
        if not (folder / name).exists() and not any(mark in text for text in existing.values()):
            files[folder / name] = template(name)
    for path, text in existing.items():
        if OLD_PATH in text:
            notes.append("%s still runs %s: use .agents/skills/plane/ticket_check.py" % (path.relative_to(root), OLD_PATH))

    pull = root / ".github" / "pull_request_template.md"
    if not pull.exists():
        files[pull] = template("pull_request_template.md").replace("<KEY>", key)
    elif "Ticket:" not in pull.read_text(encoding="utf-8"):
        notes.append("add a Ticket: section to .github/pull_request_template.md")

    if not (root / ".claude" / "skills" / "plane" / "SKILL.md").exists():
        notes.append("Claude Code does not see the skills: .claude/skills/plane is missing")
    return files, notes


def apply(root, files):
    for path, text in files.items():
        old = path.read_text(encoding="utf-8") if path.exists() else None
        if old == text:
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        print("%s %s" % ("created" if old is None else "updated", path.relative_to(root)))


def main(argv=None):
    top = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    top.add_argument("--root")
    top.add_argument("--project")
    top.add_argument("--source")
    top.add_argument("--module", action="append", default=[])
    args = top.parse_args(argv)
    try:
        root = args.root or subprocess.check_output(["git", "rev-parse", "--show-toplevel"], universal_newlines=True)
        root = Path(root.strip()).resolve()
        files, notes = plan(root, args.project, args.source, args.module)
        apply(root, files)
    except SetupError as error:
        print("Failed: %s." % error)
        return 1
    for note in notes:
        print("to do: %s" % note)
    return 0


if __name__ == "__main__":
    sys.exit(main())
