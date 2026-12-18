"""Exercise the Linux-only companion in isolated interpreters outside the API test process."""

from pathlib import Path
import subprocess
import sys

import pytest


@pytest.mark.unit
@pytest.mark.skipif(sys.platform != "linux", reason="Requires the Linux DGX companion runtime")
def test_dgx_orb_offline():
    app = Path(__file__).resolve().parents[2] / "apps" / "dgx_orb"
    subprocess.run(["bash", "tests/run.sh"], cwd=app, check=True, timeout=240)
