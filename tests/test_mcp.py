"""MCP account lookup tests: each check starts the real MCP server over stdio.

1. The server lists exactly one read-only tool: lookup_account
2. D1's account A104 is found and is on Starter (scheduled exports off)
3. D8's account A999 is unknown -> not_found, and the context asks to confirm the ID
4. With SIMULATE_TIMEOUT=1 the client gives up after its timeout -> timeout
"""
import asyncio
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "triage"))

from mcp import ClientSession, StdioServerParameters  # noqa: E402
from mcp.client.stdio import stdio_client  # noqa: E402
from mcp_client import SERVER_PATH, lookup_account_sync  # noqa: E402


async def list_tools():
    params = StdioServerParameters(command=sys.executable, args=[str(SERVER_PATH)])
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            return [t.name for t in (await session.list_tools()).tools]


def run_tests():
    passed = failed = 0

    def check(name, actual, expected):
        nonlocal passed, failed
        ok = actual == expected
        print(f"  {'PASS' if ok else 'FAIL'}: {name} (expected {expected!r}, got {actual!r})")
        passed, failed = (passed + 1, failed) if ok else (passed, failed + 1)

    print("\nTest 1: Tools exposed by the MCP server")
    check("tool names", asyncio.run(list_tools()), ["lookup_account"])

    print("\nTest 2: Known account (D1, A104)")
    r = lookup_account_sync("A104")
    check("outcome", r["outcome"], "found")
    check("plan", (r.get("account") or {}).get("plan"), "starter")
    check("scheduled exports", (r.get("account") or {}).get("scheduled_exports_enabled"), False)

    print("\nTest 3: Unknown account (D8, A999)")
    r = lookup_account_sync("A999")
    check("outcome", r["outcome"], "not_found")
    check("context asks to confirm the ID", "confirm the account ID" in r["context"], True)

    print("\nTest 4: Simulated timeout")
    os.environ["SIMULATE_TIMEOUT"] = "1"
    try:
        t0 = time.time()
        r = lookup_account_sync("A104", timeout=2)
        elapsed = time.time() - t0
    finally:
        os.environ.pop("SIMULATE_TIMEOUT", None)
    check("outcome", r["outcome"], "timeout")
    check("gave up well before the server's 30 s hang", elapsed < 15, True)

    print(f"\n{'=' * 40}\n  {passed} passed, {failed} failed")
    return failed == 0


if __name__ == "__main__":
    sys.exit(0 if run_tests() else 1)
