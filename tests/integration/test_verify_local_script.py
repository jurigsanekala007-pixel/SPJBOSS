import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_verify_local_script_passes():
    result = subprocess.run(
        [sys.executable, str(ROOT / "verify_local.py")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=240,
    )
    if result.returncode != 0:
        raise AssertionError(
            "verify_local.py gagal\n"
            f"STDOUT:\n{result.stdout}\n"
            f"STDERR:\n{result.stderr}"
        )
    assert "verify_local: B7 baseline checks OK" in result.stdout
