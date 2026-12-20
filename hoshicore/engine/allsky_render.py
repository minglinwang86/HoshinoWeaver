"""Compatibility import for hoshicore.agent.allsky_render."""
import sys

from hoshicore.agent import allsky_render as _implementation

sys.modules[__name__] = _implementation
