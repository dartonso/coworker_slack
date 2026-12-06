"""Mission Control MCP server (stdio): every tool folder's tools.py, served as typed MCP tools.

Run standalone for inspection:  .venv/bin/python -m tools.server
Protocol traffic is on stdout; logs go to stderr.
"""
import logging
import os
import sys

from core import store
from tools import registry

log = logging.getLogger("mcp")

if __name__ == "__main__":
    if os.environ.get("MCK_FAKE_SOURCES"):
        from evals.tests.fakes import install
        install()
    logging.basicConfig(stream=sys.stderr, level=logging.INFO, format="%(asctime)s mcp-server %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    registry.load_mcp_tools()
    store.init()
    log.info("starting stdio server with %d tools", len(registry.BUILTIN) + len(registry.SKILL_TOOLS))
    registry.mcp.run("stdio")
