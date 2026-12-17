"""Server instructions, sent to a client before it lists the tools.

They point at the tool for each topic, so `test_references.py` follows every
backticked name and fails if one stops resolving.
"""

from __future__ import annotations

SERVER_INSTRUCTIONS = """
## Epics

Use the `epic` tool. An epic's children are work items with parent set to the epic.
"""

KNOWLEDGE_INSTRUCTIONS = """
## Knowledge

Before working an item, call `knowledge context` with its identifier (KEY-12) as workitem_identifier.
"""


def server_instructions() -> str:
    """The instructions, with the knowledge and skills lines only when this server serves those tools."""
    from plane_mcp.skills import INSTRUCTIONS, skills_dir
    from plane_mcp.tools import disabled_from_env

    knowledge = "" if "knowledge" in disabled_from_env() else KNOWLEDGE_INSTRUCTIONS
    return SERVER_INSTRUCTIONS + knowledge + (INSTRUCTIONS if skills_dir() is not None else "")
