"""Finds every tool folder and registers what it offers. Adding a folder under tools/ is all it takes.

A tool folder tools/<name>/ may contain:
  client.py       raw I/O with one external system (the only place that system's HTTP API is called)
  tools.py        MCP tools, decorated with @mcp_tool; they run in the MCP server process (tools/server.py)
  agent_tools.py  what the orchestrator sees: TOOLS (schemas) + one async handler per tool, same name
  prompts/*.md    prompts for the Haiku workers in agent_tools.py / workers.py
  SKILL.md        makes it a *team skill*: frontmatter (name, owner, description) + a playbook the orchestrator
                  loads with load_team_skill. Its tools.py lists plain functions in TOOLS, served as `<skill>_<fn>`.
"""
import functools
import importlib
import re
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from core import store
from core.http import SourceUnavailable

DIR = Path(__file__).resolve().parent
# Order of the tool list the orchestrator sees (it nudges which tools the model reaches for first).
# Folders not named here come after, alphabetically.
ORDER = ["knowledge", "features", "gitea", "analysis", "redmine", "mattermost", "bookstack", "approvals"]

mcp = MCPServer("mission-control")
EXPECTED_ERRORS = (ValueError, KeyError, RuntimeError, SourceUnavailable, store.VersionConflict)
BUILTIN = set()        # MCP tool names from built-in tool folders
SKILL_TOOLS = {}       # MCP tool name -> team skill name


def mcp_tool(fn=None, *, name=None, description=None, skill=None):
    """Register an MCP tool; expected failures reach the caller with their message."""
    if fn is None:
        return lambda f: mcp_tool(f, name=name, description=description, skill=skill)

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except EXPECTED_ERRORS as e:
            raise ToolError(str(e)) from e
    name = name or fn.__name__
    mcp.tool(name=name, description=description)(wrapper)
    if skill:
        SKILL_TOOLS[name] = skill
    else:
        BUILTIN.add(name)
    return fn


def folders():
    names = sorted(p.name for p in DIR.iterdir() if p.is_dir() and (p / "__init__.py").exists())
    return [n for n in ORDER if n in names] + [n for n in names if n not in ORDER]


def _has(folder, module):
    return (DIR / folder / f"{module}.py").exists()


# ── team skills ─────────────────────────────────────────────────────────────

def _frontmatter(text):
    m = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.S)
    if not m:
        raise ValueError("SKILL.md needs a --- frontmatter block")
    meta = dict(line.split(":", 1) for line in m.group(1).splitlines() if ":" in line)
    return {k.strip(): v.strip() for k, v in meta.items()}, m.group(2).strip()


def team_skills():
    out = []
    for folder in folders():
        f = DIR / folder / "SKILL.md"
        if not f.exists():
            continue
        meta, body = _frontmatter(f.read_text())
        name = meta.get("name") or folder.replace("_", "-")
        if not re.fullmatch(r"[a-z0-9-]+", name):
            raise ValueError(f"skill name {name!r} must be lowercase letters, digits and dashes")
        out.append({"name": name, "owner": meta.get("owner", ""), "description": meta.get("description", ""),
                    "playbook": body, "folder": folder})
    return out


def skill_prefix(skill_name):
    return skill_name.replace("-", "_") + "_"


# ── loading ─────────────────────────────────────────────────────────────────

def load_mcp_tools():
    """Import every tools.py (its @mcp_tool functions register); serve team-skill functions with their prefix."""
    if BUILTIN:
        return
    skills = {s["folder"]: s for s in team_skills()}
    for folder in folders():
        if not _has(folder, "tools"):
            continue
        mod = importlib.import_module(f"tools.{folder}.tools")
        sk = skills.get(folder)
        for fn in getattr(mod, "TOOLS", []) if sk else []:
            mcp_tool(fn, name=skill_prefix(sk["name"]) + fn.__name__, skill=sk["name"],
                     description=f"{(fn.__doc__ or '').strip()} (skill {sk['name']}, owned by {sk['owner'] or 'unknown'})")


def agent_tool_modules():
    """The agent_tools.py module of every folder that has one, in ORDER."""
    return [importlib.import_module(f"tools.{f}.agent_tools") for f in folders() if _has(f, "agent_tools")]
