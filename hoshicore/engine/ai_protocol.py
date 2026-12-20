"""Compatibility import for hoshicore.agent.ai_protocol."""
import sys

from hoshicore.agent import ai_protocol as _implementation

sys.modules[__name__] = _implementation
