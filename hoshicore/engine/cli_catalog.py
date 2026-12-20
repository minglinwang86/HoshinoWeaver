"""Compatibility import for hoshicore.agent.cli_catalog."""
import sys

from hoshicore.agent import cli_catalog as _implementation

sys.modules[__name__] = _implementation
