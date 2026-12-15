"""Read-only account lookup, exposed as an MCP server (stdio transport).

Tool:
  lookup_account(account_id) -> {"outcome": "found", "account": {...}}
                              | {"outcome": "not_found", "account_id": ...}

The data comes from data/mock/accounts.json. The server never writes anything.
Set SIMULATE_TIMEOUT=1 to make the tool hang longer than the client waits, so the
client's timeout path can be exercised (see mcp_client.py).

Run on its own (for inspection with an MCP client):  python triage/mcp_server.py
The app starts it automatically through mcp_client.py.
"""
import asyncio
import json
import os
from pathlib import Path

from mcp.server.fastmcp import FastMCP

DATA = Path(__file__).resolve().parent.parent / "data"
ACCOUNTS_PATH = DATA / "mock" / "accounts.json"

# Longer than the client's timeout (mcp_client.LOOKUP_TIMEOUT_SECONDS).
SIMULATED_HANG_SECONDS = 30


def _load_accounts(path=ACCOUNTS_PATH):
    with open(path, encoding="utf-8") as f:
        return {a["account_id"]: a for a in json.load(f)}


def find_account(account_id, path=ACCOUNTS_PATH):
    """Plain lookup used by the MCP tool. Returns the account dict or None."""
    return _load_accounts(path).get(account_id.strip().upper())


def format_account_context(account):
    """Format account info as text to include in the model prompt."""
    return (
        f"Account {account['account_id']} ({account['workspace']}): "
        f"plan={account['plan']}, "
        f"scheduled_exports_enabled={account['scheduled_exports_enabled']}"
    )


mcp = FastMCP("support-accounts", log_level="WARNING")


@mcp.tool()
async def lookup_account(account_id: str) -> dict:
    """Look up a customer account by ID (for example A104). Read-only.

    Returns the account's workspace, plan and scheduled-export setting,
    or outcome "not_found" when the ID is unknown.
    """
    if os.environ.get("SIMULATE_TIMEOUT") == "1":
        await asyncio.sleep(SIMULATED_HANG_SECONDS)
    account = find_account(account_id)
    if account is None:
        return {"outcome": "not_found", "account_id": account_id}
    return {"outcome": "found", "account": account}


if __name__ == "__main__":
    mcp.run()  # stdio
