"""Run the optional example in isolation so its worker cannot change the main test process."""

import os
import subprocess
import sys
from pathlib import Path


def test_windows_voice_example():
    root = Path(__file__).resolve().parents[1]
    example = root / "examples" / "windows_voice"
    env = os.environ.copy()
    for key in ("CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_API_TOKEN"):
        env.pop(key, None)
    env["PYTHONPATH"] = str(root / "src")
    subprocess.run(
        [sys.executable, "-B", "-m", "unittest", "discover", "-s", str(example)],
        env=env,
        check=True,
        timeout=60,
    )
