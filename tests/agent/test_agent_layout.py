"""Import contracts for the dedicated agent package and legacy Python clients."""
from importlib import import_module
from pathlib import Path
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("old, new", [
    ("hoshicore.engine.ai_protocol", "hoshicore.agent.ai_protocol"),
    ("hoshicore.engine.cli_catalog", "hoshicore.agent.cli_catalog"),
    ("hoshicore.engine.frame_review", "hoshicore.agent.frame_review"),
    ("hoshicore.engine.job_events", "hoshicore.agent.job_events"),
    ("hoshicore.engine.mask_actions", "hoshicore.agent.mask_actions"),
    ("hoshicore.engine.review_advice", "hoshicore.agent.review_advice"),
    ("hoshicore.engine.review_box", "hoshicore.agent.review_box"),
    ("hoshicore.engine.review_metrics", "hoshicore.agent.review_metrics"),
    ("hoshicore.engine.service", "hoshicore.agent.service"),
    ("hoshicore.engine.allsky_render", "hoshicore.agent.allsky_render"),
    ("hoshicore.mcp_server", "hoshicore.agent.mcp_server"),
])
def test_legacy_import_keeps_module_identity(old, new):
    # Old clients must share exceptions, registries and active job context.
    assert import_module(old) is import_module(new)


def test_cli_discovery_does_not_import_mcp():
    code = """
import sys, runpy
class Block:
    def find_spec(self, name, *args):
        if name in {'mcp', 'hoshicore.agent.mcp_server'}:
            raise AssertionError(name)
sys.meta_path.insert(0, Block())
sys.argv = ['launcher.py', 'commands']
runpy.run_path('launcher.py', run_name='__main__')
"""
    result = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, timeout=60)
    assert result.returncode == 0, result.stderr[-2048:]


def test_shared_helpers_do_not_import_agent():
    code = """
import sys
import hoshicore.engine.launcher_inputs
assert not any(k == 'hoshicore.agent' or k.startswith('hoshicore.agent.') for k in sys.modules)
"""
    result = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, timeout=60)
    assert result.returncode == 0, result.stderr[-2048:]
