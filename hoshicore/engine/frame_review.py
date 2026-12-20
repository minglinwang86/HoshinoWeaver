"""Compatibility import for hoshicore.agent.frame_review."""
import sys

from hoshicore.agent import frame_review as _implementation

sys.modules[__name__] = _implementation
