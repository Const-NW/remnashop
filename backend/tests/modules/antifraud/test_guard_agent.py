import subprocess
import sys
from pathlib import Path


def test_isolated_guard_agent() -> None:
    directory = Path(__file__).resolve().parents[4] / "tools" / "subscription_guard"
    subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-s", str(directory)],
        check=True,
        timeout=30,
    )
