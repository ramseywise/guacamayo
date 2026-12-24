"""Run the cron script's shell tests under pytest, so CI covers them."""

import shutil
import subprocess
from pathlib import Path

import pytest

_HERE = Path(__file__).parent


@pytest.mark.skipif(shutil.which("jq") is None, reason="telemetry-cron.sh needs jq")
@pytest.mark.parametrize(
    "script",
    [
        "test_insights_spawn.sh",
        "test_feedback_spawn.sh",
        "test_retro_spawn.sh",
        "test_spawn_failures.sh",
    ],
)
def test_cron_spawn_script(script: str) -> None:
    result = subprocess.run(
        ["bash", str(_HERE / script)], capture_output=True, text=True, timeout=120, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr
