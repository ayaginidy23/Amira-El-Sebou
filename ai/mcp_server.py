"""
MCP server: exposes the read-only analytics tools to any MCP client
(Claude Desktop, VS Code, MCP Inspector, or our own agents).

Run (stdio transport, started by the client):
    python mcp_server.py
Inspect in the browser:
    mcp dev mcp_server.py
"""
from mcp.server.fastmcp import FastMCP

import tools

mcp = FastMCP("project4-analytics")


@mcp.tool()
def list_metrics() -> list:
    """List the whitelisted business metrics (from the semantic layer)."""
    return tools.list_metrics()


@mcp.tool()
def get_metric(metrics: list[str], group_by: list[str] | None = None,
               start: str | None = None, end: str | None = None) -> dict:
    """Compute whitelisted metrics, e.g. metrics=["revenue"], group_by=["month"],
    start/end as YYYY-MM-DD (empty = whole history)."""
    return tools.get_metric(metrics, group_by, start, end)


@mcp.tool()
def get_kpis() -> dict:
    """Main KPIs: this week vs last week."""
    return tools.get_kpis()


@mcp.tool()
def get_executive_brief() -> dict:
    """Latest AI executive summary and recommended actions."""
    return tools.get_executive_brief()


@mcp.tool()
def get_customer(customer_key: int) -> dict:
    """One customer's profile, RFM scores and segment persona (no names or contact data)."""
    return tools.get_customer(customer_key)


@mcp.tool()
def get_segments() -> list:
    """Customer segments with sizes and revenue shares."""
    return tools.get_segments()


@mcp.tool()
def search_products(query: str, limit: int = 5) -> list:
    """Find products by part of their name."""
    return tools.search_products(query, limit)


@mcp.tool()
def get_top_products(by: str = "revenue", limit: int = 5) -> list:
    """Top products by revenue, units, gross_profit, or lowest margin_pct."""
    return tools.get_top_products(by, limit)


@mcp.tool()
def get_forecast() -> dict:
    """Next 7 days forecast, winning model, error, and unusual days."""
    return tools.get_forecast()


@mcp.tool()
def get_treasury_status() -> dict:
    """Receivables, aging buckets and business-rule violations."""
    return tools.get_treasury_status()


@mcp.tool()
def get_alerts(source: str | None = None, limit: int = 10) -> list:
    """Latest alerts, high severity first. Optional source filter."""
    return tools.get_alerts(source, limit)


@mcp.tool()
def run_readonly_sql(sql: str) -> dict:
    """Run ONE validated read-only SELECT on gold.* tables (max 20 rows)."""
    return tools.run_readonly_sql(sql)


if __name__ == "__main__":
    mcp.run()  # stdio
