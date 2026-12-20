"""Compatibility import for hoshicore.agent.review_metrics."""
import sys

from hoshicore.agent import review_metrics as _implementation

sys.modules[__name__] = _implementation
