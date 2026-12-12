"""MCP servers to offer the agent.

The agent gets its weather tools from the project's own MCP server (``../mcp_server``), which runs
as a separate Databricks App. ``agent.py`` passes these servers to ``mcp_tools``, which joins them
with any servers declared in ``agent.toml`` and fetches their tools on each request.

Configure the server with one of these environment variables (set in ``app.yaml`` for a deploy, or
in ``.env`` for ``agentbricks dev``):

- ``WEATHER_MCP_URL``: the full MCP endpoint, e.g. ``https://weather-mcp-server-<id>.aws.databricksapps.com/mcp``.
- ``WEATHER_MCP_APP``: the Databricks App name to look the URL up from (default ``weather-mcp-server``).

The deployed agent calls the MCP app as its own service principal, which needs **CAN USE** on the
MCP app. ``agentbricks deploy`` does not grant that for servers declared here.
"""

import os
from functools import lru_cache

from databricks_langchain import DatabricksMCPServer

from databricks_agentkit import workspace_client

DEFAULT_MCP_APP = "weather-mcp-server"


@lru_cache(maxsize=1)
def weather_mcp_url() -> str:
    """The weather MCP endpoint: ``WEATHER_MCP_URL`` if set, else looked up from the app name."""
    if url := os.getenv("WEATHER_MCP_URL"):
        return url.rstrip("/")
    app_name = os.getenv("WEATHER_MCP_APP", DEFAULT_MCP_APP)
    app_url = workspace_client().apps.get(app_name).url
    if not app_url:
        raise RuntimeError(
            f"Databricks App {app_name!r} has no URL yet; deploy it first or set WEATHER_MCP_URL."
        )
    return f"{app_url.rstrip('/')}/mcp"


def build_mcp_servers() -> list[DatabricksMCPServer]:
    """Return the MCP servers to offer the agent: the weather-forecast server."""
    return [
        DatabricksMCPServer(
            name="weather-forecast",
            url=weather_mcp_url(),
            workspace_client=workspace_client(),
            timeout=120.0,
        ),
    ]
