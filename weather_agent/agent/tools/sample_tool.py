"""Current date and time, so the agent can resolve relative dates such as "tomorrow".

Decorate a function with ``@tool`` (LangChain) and it becomes an agent tool; the package
auto-collects it via ``all_tools()``, which ``create_agent_graph`` uses.
"""

from datetime import UTC, datetime

from langchain_core.tools import tool


@tool
def get_current_time() -> str:
    """Get the current date, time and weekday in UTC.

    Use this to resolve relative dates such as "tomorrow" or "this weekend" before
    calling a forecast tool. Never work out the weekday yourself.
    """
    now = datetime.now(UTC)
    return f"{now.strftime('%Y-%m-%dT%H:%M:%S')} UTC ({now.strftime('%A')})"
