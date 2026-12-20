"""Compatibility import for hoshicore.agent.service."""
import sys

from hoshicore.agent import service as _implementation

sys.modules[__name__] = _implementation
