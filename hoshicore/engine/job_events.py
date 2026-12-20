"""Compatibility import for hoshicore.agent.job_events."""
import sys

from hoshicore.agent import job_events as _implementation

sys.modules[__name__] = _implementation
