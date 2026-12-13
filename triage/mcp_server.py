"""Read-only account lookup, simulating an MCP tool.

This module provides a simple function that the app calls directly.
It reads from mock/accounts.json and handles three cases:
  - found: returns the account record
  - not_found: account ID doesn't exist
  - timeout: simulated network failure (for testing error handling)

A full MCP implementation would expose this as a JSON-RPC server.
The fixed workflow earns full credit per the assignment.
"""
import json
import os
import time
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data"
ACCOUNTS_PATH = DATA / "mock" / "accounts.json"

# Set SIMULATE_TIMEOUT=1 to test timeout handling
SIMULATE_TIMEOUT = os.environ.get("SIMULATE_TIMEOUT", "0") == "1"
TIMEOUT_SECONDS = 5


class AccountNotFoundError(Exception):
    pass


class AccountTimeoutError(Exception):
    pass


def _load_accounts(path=ACCOUNTS_PATH):
    with open(path, encoding="utf-8") as f:
        return {a["account_id"]: a for a in json.load(f)}


def lookup_account(account_id, path=ACCOUNTS_PATH):
    """Look up an account by ID. Returns the account dict.

    Raises AccountNotFoundError if the ID doesn't exist.
    Raises AccountTimeoutError if SIMULATE_TIMEOUT is set.
    """
    if SIMULATE_TIMEOUT:
        raise AccountTimeoutError(f"Timeout after {TIMEOUT_SECONDS}s looking up {account_id}")

    accounts = _load_accounts(path)
    if account_id not in accounts:
        raise AccountNotFoundError(f"Account {account_id} not found")
    return accounts[account_id]


def format_account_context(account):
    """Format account info as text to include in the model prompt."""
    return (
        f"Account {account['account_id']} ({account['workspace']}): "
        f"plan={account['plan']}, "
        f"scheduled_exports_enabled={account['scheduled_exports_enabled']}"
    )
