"""
Checks the MCP server end to end, the way any MCP client would use it:
starts mcp_server.py over stdio, lists the tools, calls a few of them,
and confirms the SQL guard rejects a write. Prints sizes only, no data values.

Run:
    cd D:\\project4\\ai
    python mcp_client_test.py
"""
import asyncio
import json
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

SERVER = Path(__file__).with_name("mcp_server.py")

CALLS = [
    ("get_kpis", {}),
    ("get_metric", {"metrics": ["revenue", "orders"], "group_by": ["month"]}),
    ("get_segments", {}),
    ("get_forecast", {}),
    ("run_readonly_sql", {"sql": "select count(*) as n from gold.fct_sales"}),
    ("run_readonly_sql", {"sql": "delete from gold.alerts"}),            # must be rejected
    ("run_readonly_sql", {"sql": "select * from silver.customer_profile"}),  # must be rejected
]


async def main():
    params = StdioServerParameters(command=sys.executable, args=[str(SERVER)], cwd=str(SERVER.parent))
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            listed = await session.list_tools()
            print(f"Tools exposed: {len(listed.tools)}")
            for tool in listed.tools:
                print(f"  - {tool.name}")

            print("\nCalls:")
            for name, args in CALLS:
                result = await session.call_tool(name, args)
                body = result.content[0].text if result.content else ""
                try:
                    parsed = json.loads(body)
                except ValueError:
                    parsed = body
                if isinstance(parsed, dict) and "error" in parsed:
                    status = f"REJECTED/ERROR -> {parsed['error'][:90]}"
                elif result.isError:
                    status = f"ERROR -> {body[:90]}"
                else:
                    status = f"OK ({len(body)} chars)"
                print(f"  {name:<18} {json.dumps(args)[:55]:<57} {status}")


if __name__ == "__main__":
    asyncio.run(main())
