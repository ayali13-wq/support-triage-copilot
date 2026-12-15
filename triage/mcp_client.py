"""MCP client for the account lookup.

Starts mcp_server.py over stdio, calls its read-only `lookup_account` tool, and turns
the answer into one of four outcomes the app understands:

  found      the account exists; `context` describes its plan for the model prompt
  not_found  the ID is unknown; the model should ask the customer to confirm it
  timeout    the tool did not answer within LOOKUP_TIMEOUT_SECONDS
  error      the server could not be started or the call failed

Used by app.py (CLI and evaluation) and by the Temporal activity in workflows.py,
so both paths give the model the same account context.
"""
import asyncio
import json
import os
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

SERVER_PATH = Path(__file__).resolve().parent / "mcp_server.py"
LOOKUP_TIMEOUT_SECONDS = 5


def _context(outcome, account_id, account=None):
    if outcome == "found":
        return (f"Account {account['account_id']} ({account['workspace']}): "
                f"plan={account['plan']}, "
                f"scheduled_exports_enabled={account['scheduled_exports_enabled']}")
    if outcome == "not_found":
        return f"Account lookup: {account_id} was NOT FOUND. Ask the customer to confirm the account ID."
    if outcome == "timeout":
        return f"Account lookup: service timed out for {account_id}. Proceed without account details."
    return f"Account lookup for {account_id} failed. Proceed without account details."


def _parse(result):
    """Read the tool's dict from a CallToolResult (structured content, else JSON text)."""
    if getattr(result, "structuredContent", None):
        data = result.structuredContent
        return data.get("result", data) if "outcome" not in data else data
    for block in result.content:
        if getattr(block, "type", None) == "text":
            return json.loads(block.text)
    raise ValueError("lookup_account returned no content")


async def lookup_account_mcp(account_id, timeout=LOOKUP_TIMEOUT_SECONDS):
    """Call the MCP lookup tool. Always returns a dict with outcome and context; never raises."""
    params = StdioServerParameters(
        command=sys.executable,
        args=[str(SERVER_PATH)],
        env=dict(os.environ),  # passes SIMULATE_TIMEOUT through to the server
    )
    try:
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                try:
                    result = await asyncio.wait_for(
                        session.call_tool("lookup_account", {"account_id": account_id}),
                        timeout=timeout,
                    )
                except asyncio.TimeoutError:
                    return {"outcome": "timeout", "account_id": account_id,
                            "context": _context("timeout", account_id)}
                if result.isError:
                    raise RuntimeError(result.content[0].text if result.content else "tool error")
                data = _parse(result)
    except Exception as e:
        return {"outcome": "error", "account_id": account_id,
                "error": f"{type(e).__name__}: {str(e)[:200]}",
                "context": _context("error", account_id)}

    outcome = data.get("outcome")
    account = data.get("account")
    return {"outcome": outcome, "account_id": account_id, "account": account,
            "context": _context(outcome, account_id, account)}


def lookup_account_sync(account_id, timeout=LOOKUP_TIMEOUT_SECONDS):
    """Blocking wrapper for code that is not async (the CLI and the evaluation runner)."""
    return asyncio.run(lookup_account_mcp(account_id, timeout))


if __name__ == "__main__":
    print(json.dumps(lookup_account_sync(sys.argv[1] if len(sys.argv) > 1 else "A104"), indent=2))
