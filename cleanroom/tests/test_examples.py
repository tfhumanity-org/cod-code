"""The runnable examples stay runnable (they double as documentation)."""

from __future__ import annotations

import io
import os
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
EXAMPLE_TIMEOUT_S = 120  # generous: a heavily loaded machine can stall a run for tens of seconds


def _run_example(path: Path) -> tuple[int, str, str]:
    """Run an example in its own process group with output in files, never pipes.

    ``subprocess.run(capture_output=True, timeout=...)`` kills only the direct child on
    timeout and then waits for pipe EOF, which never comes while any grandchild still
    holds the pipe - that is how a stuck example once blocked the suite for ~29 min.
    Here output goes to temp files (nothing to wait on) and a timeout kills the whole
    group, so a hang fails the test instead of blocking it.
    """
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(
            [sys.executable, str(path)], stdout=out, stderr=err, stdin=subprocess.DEVNULL, start_new_session=True
        )
        try:
            code = proc.wait(timeout=EXAMPLE_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            code = None
        finally:
            try:
                os.killpg(proc.pid, signal.SIGKILL)  # also reaps leftovers of a finished run
            except (ProcessLookupError, PermissionError):
                pass
            proc.wait()
        out.seek(0)
        err.seek(0)
        stdout, stderr = out.read().decode(errors="replace"), err.read().decode(errors="replace")
    if code is None:
        pytest.fail(f"{path.name} did not exit within {EXAMPLE_TIMEOUT_S}s\n{stdout[-2000:]}\n{stderr[-2000:]}")
    return code, stdout, stderr


@pytest.mark.skipif(sys.platform == "win32", reason="examples use a POSIX shell")
@pytest.mark.parametrize("script", sorted(p.name for p in EXAMPLES.glob("*.py")))
def test_example_runs(script):
    code, stdout, stderr = _run_example(EXAMPLES / script)
    assert code == 0, stderr
    assert stdout.strip()


def test_cli_demo_round_trip(tmp_path):
    from harnesslab.cli import main

    out = io.StringIO()
    code = main(["--no-persist", "--cwd", str(tmp_path), "--config-dir", str(tmp_path / "cfg")],
                stdin=io.StringIO("hello\nlist *.txt\nexit\n"), stdout=out)
    text = out.getvalue()
    assert code == 0 and "You said: hello" in text and "-> Glob" in text and text.count("[turn ended: completed]") == 2
