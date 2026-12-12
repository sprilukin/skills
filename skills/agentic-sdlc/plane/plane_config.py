"""The project's settings: `.agents/plane.json` at the root of the repository the skills are installed in."""

import json
import os
import re
from pathlib import Path

# This file is at <root>/.agents/skills/plane/.
CONFIG = Path(__file__).resolve().parents[3] / ".agents" / "plane.json"
RULES = "docs/agents/plane-rules.md"
KEY = re.compile(r"[A-Z][A-Z0-9]*")


class ConfigError(Exception):
    """A message safe to print."""


def load(path=None):
    """`project` (the key in ticket names), `source` (marks the comments the scripts write), `modules` and `rules`."""
    path = Path(path or os.environ.get("PLANE_CONFIG") or CONFIG)
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except OSError:
        raise ConfigError("there is no %s: run the plane-setup skill" % path) from None
    except ValueError:
        raise ConfigError("%s is not valid JSON" % path) from None
    if not isinstance(found, dict):
        raise ConfigError("%s must hold an object" % path)
    project, source = found.get("project"), found.get("source")
    if not isinstance(project, str) or not KEY.fullmatch(project):
        raise ConfigError('%s needs "project", the Plane project key, such as "APP"' % path)
    if not isinstance(source, str) or not source:
        raise ConfigError('%s needs "source", a name for this repository' % path)
    return dict({"modules": [], "rules": RULES}, **found)
