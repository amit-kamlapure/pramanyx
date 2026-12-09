"""Our MCP server, as a client meets it (PENDING: Spotlight — "tools exposed over MCP do not
describe their arguments properly, and clients must reconnect to see new ones"; Automations —
"an automation newly exposed as an MCP tool only appears after the client reconnects").

Driven through a REAL client session (the SDK's in-memory transport), not by inspecting the
server's dicts: the client sees each Spotlight tool's declared JSON Schema and sends native
arguments; the server declares `tools.listChanged`; and when an agent appears and another is
disabled, the client is TOLD on its next call and re-lists them — without reconnecting.
"""
from __future__ import annotations

import asyncio
import time

from mcp import types
from mcp.shared.memory import create_connected_server_and_client_session

from pramanyx.mcp import server as srv

PREFERENCE = {"name": "set_preference", "description": "Set one appearance preference.",
              "parameters": {"type": "object", "properties": {
                  "key": {"type": "string", "description": "theme or density"},
                  "value": {"type": "string", "enum": ["dark", "light", "system"]}},
                  "required": ["key", "value"]}}


class _Api:
    def __init__(self):
        self.agents = [{"id": "ag1", "name": "Ops", "enabled": True, "purpose": "ops"}]
        self.spotlight_calls: list[tuple[str, str, dict]] = []

    async def list_spotlight_tools(self):
        return [PREFERENCE]

    async def list_user_agents(self):
        return list(self.agents)

    async def list_automation_tools(self):
        return []

    async def call_spotlight_tool(self, name, *, connection="", args=None):
        self.spotlight_calls.append((name, connection, dict(args or {})))
        return {"ok": True}

    async def agent_policy(self):
        return {"effective": {"level": "act"}}

    async def ask_as_agent(self, agent_id, question, connection="", *, asker=""):
        return {"headline": f"{agent_id}: {question}"}


def test_a_client_sees_declared_arguments_and_a_list_that_changes_without_reconnecting(monkeypatch):
    api = _Api()
    monkeypatch.setattr(srv, "mcp", srv.PolicedFastMCP("t"))
    monkeypatch.setattr(srv, "_client", api)
    monkeypatch.setattr(srv, "_DYNAMIC", {})
    monkeypatch.setattr(srv, "_LIVE_SOURCES", set())
    monkeypatch.setattr(srv, "_live_checked", [])
    # the groups these tools are held back in, open: this is about the live list (`test_the_coworker_is_sent_lean…`)
    monkeypatch.setattr(srv, "_opened", {"platform": time.monotonic(), "agents": time.monotonic()})
    srv.forget_policy()

    async def run():
        assert await srv.register_spotlight_tools(api) == ["set_preference"]
        assert await srv.register_agent_tools(api) == ["ask_ops"]
        assert srv._LIVE_SOURCES == set()             # registering never turns the refresh on
        srv.enable_live_tools("spotlight", "agents")  # the entry point does
        told: list = []

        async def on_message(message):
            if isinstance(message, types.ServerNotification):
                told.append(type(message.root).__name__)

        async with create_connected_server_and_client_session(srv.mcp, message_handler=on_message) as client:
            assert client.get_server_capabilities().tools.listChanged is True
            listed = {t.name: t for t in (await client.list_tools()).tools}
            schema = listed["set_preference"].inputSchema
            assert schema["required"] == ["key", "value"]
            assert schema["properties"]["value"]["enum"] == ["dark", "light", "system"]
            assert "args" not in schema["properties"] and "connection" in schema["properties"]

            await client.call_tool("set_preference", {"key": "theme", "value": "dark"})
            assert api.spotlight_calls == [("set_preference", "", {"key": "theme", "value": "dark"})]

            api.agents = [{"id": "ag1", "name": "Ops", "enabled": False},
                          {"id": "ag2", "name": "Finance", "enabled": True, "purpose": "money"}]
            srv._live_checked.clear()                  # the TTL has passed
            await client.call_tool("set_preference", {"key": "theme", "value": "light"})
            for _ in range(50):                        # the notice arrives on the stream
                if "ToolListChangedNotification" in told:
                    break
                await asyncio.sleep(0.01)
            assert "ToolListChangedNotification" in told
            names = {t.name for t in (await client.list_tools()).tools}
            assert "ask_finance" in names and "ask_ops" not in names

    asyncio.run(run())


def test_the_coworker_is_sent_lean_and_a_group_is_listed_when_a_conversation_asks_for_it(monkeypatch):
    """Measured at the model door 2026-12-02: every coworker call carried 88 tool definitions, 91,734 characters, ten
    times its system prompt. The groups the Ask panel holds back (`agent/tool_groups.py`) are held back here too, behind
    `more_tools`; asking for one lists it from the next step, and a group nothing was called in for half an hour is
    held back again — each change said to the client, which re-lists without reconnecting."""
    api = _Api()
    monkeypatch.setattr(srv, "mcp", srv.PolicedFastMCP("t"))
    srv.mcp.add_tool(srv.more_tools, name=srv.MORE_TOOLS)
    monkeypatch.setattr(srv, "_client", api)
    monkeypatch.setattr(srv, "_DYNAMIC", {})
    monkeypatch.setattr(srv, "_LIVE_SOURCES", set())
    monkeypatch.setattr(srv, "_live_checked", [])
    monkeypatch.setattr(srv, "_opened", {})
    srv.forget_policy()

    async def run():
        await srv.register_spotlight_tools(api)
        await srv.register_agent_tools(api)
        told: list = []

        async def on_message(message):
            if isinstance(message, types.ServerNotification):
                told.append(type(message.root).__name__)

        async with create_connected_server_and_client_session(srv.mcp, message_handler=on_message) as client:
            listed = {t.name: t for t in (await client.list_tools()).tools}
            assert "set_preference" not in listed and "ask_ops" not in listed
            more = listed["more_tools"]
            assert more.inputSchema["properties"]["group"]["enum"] == ["agents", "platform"]
            assert "set_preference" in more.description and "ask_ops" in more.description

            got = await client.call_tool("more_tools", {"group": "platform"})
            assert "set_preference" in got.content[0].text
            for _ in range(50):
                if "ToolListChangedNotification" in told:
                    break
                await asyncio.sleep(0.01)
            assert "ToolListChangedNotification" in told
            listed = {t.name: t for t in (await client.list_tools()).tools}
            assert "set_preference" in listed and "ask_ops" not in listed
            assert listed["more_tools"].inputSchema["properties"]["group"]["enum"] == ["agents"]

            # a tool a conversation remembers is never refused for being held back: it runs, and its group is listed
            await client.call_tool("ask_ops", {"question": "how are we doing?"})
            assert "ask_ops" in {t.name for t in (await client.list_tools()).tools}
            assert "more_tools" not in {t.name for t in (await client.list_tools()).tools}   # nothing left to add

            # half an hour with nothing called in a group: held back again, and the client is told
            told.clear()
            srv._opened["platform"] = time.monotonic() - srv._OPEN_FOR - 1
            await client.call_tool("ask_ops", {"question": "and now?"})
            for _ in range(50):
                if "ToolListChangedNotification" in told:
                    break
                await asyncio.sleep(0.01)
            assert "ToolListChangedNotification" in told
            names = {t.name for t in (await client.list_tools()).tools}
            assert "set_preference" not in names and "ask_ops" in names and "more_tools" in names

    asyncio.run(run())


def test_the_governed_ask_stays_listed_through_more_tools_and_agents_are_no_stand_in_for_it(monkeypatch):
    """The 2026-12-08 audit: after `more_tools{"group": "agents"}` the coworker's next call read
    `Error: unknown tool "mcp__pramanyx__ask"`, and it answered through a custom agent whose purpose was something else.
    This server never unlists `ask`: it is in no group, before and after a group is added — and what it tells the
    model says to call the same tool again, and that an agent's tool is not a second way to ask."""
    api = _Api()
    monkeypatch.setattr(srv, "mcp", srv.PolicedFastMCP("t"))
    srv.mcp.add_tool(srv.more_tools, name=srv.MORE_TOOLS)
    srv.mcp.add_tool(srv.ask, name="ask")
    monkeypatch.setattr(srv, "_client", api)
    monkeypatch.setattr(srv, "_DYNAMIC", {})
    monkeypatch.setattr(srv, "_LIVE_SOURCES", set())
    monkeypatch.setattr(srv, "_live_checked", [])
    monkeypatch.setattr(srv, "_opened", {})
    srv.forget_policy()
    for core in ("ask", "list_connections", "get_metric", "deep_analysis", srv.MORE_TOOLS):
        assert srv.group_of(core) == "", f"{core} is held in a group: a conversation could lose it"

    async def run():
        await srv.register_agent_tools(api)
        async with create_connected_server_and_client_session(srv.mcp) as client:
            assert "ask" in {t.name for t in (await client.list_tools()).tools}
            got = await client.call_tool("more_tools", {"group": "agents"})
            assert "call the same tool once more" in got.content[0].text
            after = {t.name: t for t in (await client.list_tools()).tools}
            assert "ask" in after and "ask_ops" in after
            assert "never as a stand-in for `ask`" in after["ask_ops"].description
            # half an hour idle closes the group again; `ask` is still there
            srv._opened["agents"] = time.monotonic() - srv._OPEN_FOR - 1
            names = {t.name for t in (await client.list_tools()).tools}
            assert "ask" in names and "ask_ops" not in names

    asyncio.run(run())
    assert "never answer a general question through an agent whose purpose is something else" in srv._INSTRUCTIONS
    assert "call the SAME tool again" in srv._INSTRUCTIONS
