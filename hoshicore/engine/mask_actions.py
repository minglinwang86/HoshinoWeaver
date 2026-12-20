"""Compatibility import for hoshicore.agent.mask_actions."""
import sys

from hoshicore.agent import mask_actions as _implementation

sys.modules[__name__] = _implementation
