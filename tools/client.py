"""Host side of MCP: starts tools/server.py over stdio and calls its tools by name."""
import json
import os
import sys
import time
from contextlib import AsyncExitStack

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from core import config, observe
from tools import registry


class ToolError(Exception):
    pass


class MCPTools:
    def __init__(self):
        self._stack = AsyncExitStack()
        self.session = None
        self.calls = []
        self.extra = []

    async def __aenter__(self):
        params = StdioServerParameters(command=sys.executable, args=["-m", "tools.server"],
                                       cwd=str(config.ROOT), env=dict(os.environ))
        read, write = await self._stack.enter_async_context(stdio_client(params))
        self.session = await self._stack.enter_async_context(ClientSession(read, write))
        await self.session.initialize()
        listed = (await self.session.list_tools()).tools
        names = {t.name for t in listed}
        registry.load_mcp_tools()
        self.extra = [{"name": t.name, "description": t.description or "", "input_schema": t.input_schema}
                      for t in listed if t.name not in registry.BUILTIN]   # team skill tools
        missing = registry.BUILTIN - names
        if missing:
            raise ToolError(f"MCP server is missing tools: {sorted(missing)}")
        return self

    async def __aexit__(self, *exc):
        await self._stack.aclose()

    async def call(self, tool_name, /, **args):
        self.calls.append(tool_name)
        t0 = time.time()
        try:
            res = await self.session.call_tool(tool_name, args)
            text = "".join(getattr(c, "text", "") for c in res.content)
            if res.is_error:
                raise ToolError(text or f"{tool_name} failed")
        except Exception:
            observe.tool(tool_name, int((time.time() - t0) * 1000), False)
            raise
        observe.tool(tool_name, int((time.time() - t0) * 1000), True)
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return {"text": text}
