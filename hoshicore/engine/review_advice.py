"""Compatibility import for hoshicore.agent.review_advice."""
import sys

from hoshicore.agent import review_advice as _implementation

sys.modules[__name__] = _implementation
