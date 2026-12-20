"""Compatibility import for hoshicore.agent.mcp_server."""
import sys

from hoshicore.agent import mcp_server as _implementation

sys.modules[__name__] = _implementation
