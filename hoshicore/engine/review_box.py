"""Compatibility import for hoshicore.agent.review_box."""
import sys

from hoshicore.agent import review_box as _implementation

sys.modules[__name__] = _implementation
