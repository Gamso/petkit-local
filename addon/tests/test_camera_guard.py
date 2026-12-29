"""The camera patch's restart loop, run for real (`patchers/common.py::camera_guard`)."""
import os
import shutil
import signal
import subprocess
import sys
import time

import pytest

from petkit_local.patchers.common import camera_guard


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="needs /proc and sh")
@pytest.mark.parametrize("shell", ["sh", "busybox"])
def test_the_camera_loop_replaces_a_bloated_tserver_and_leaves_the_new_one(tmp_path, shell):
    """Run the real script against a stand-in `agora`: the first is over the
    limit, and the second fails to start once, as when port 80 is still held."""
    argv = [shell, "sh"] if shell == "busybox" else [shell]
    if not shutil.which(shell):
        pytest.skip(f"no {shell}")
    starts = tmp_path / "starts"
    # exec'd through a shebang the process is named after the script: `agora`.
    agora = tmp_path / "agora"
    agora.write_text(
        f"#!{sys.executable}\n"
        "import mmap, os, time\n"
        f"n = len(open({str(starts)!r}).readlines()) if os.path.exists({str(starts)!r}) else 0\n"
        f"print(os.getpid(), file=open({str(starts)!r}, 'a'), flush=True)\n"
        "if n == 1: raise SystemExit(1)\n"
        "big = mmap.mmap(-1, 3 << 30, flags=mmap.MAP_PRIVATE | mmap.MAP_ANONYMOUS, prot=mmap.PROT_READ) if n == 0 else None\n"
        "time.sleep(60)\n")
    agora.chmod(0o755)
    first = subprocess.Popen([str(agora)])
    script = camera_guard(every=1, bin_dir=str(tmp_path)).rstrip().removesuffix("&")
    guard = subprocess.Popen([*argv, "-c", script], start_new_session=True)
    try:
        assert first.wait(timeout=15) == -signal.SIGKILL
        deadline = time.time() + 15
        while time.time() < deadline and len(starts.read_text().split()) < 3:
            time.sleep(0.2)
        time.sleep(4)       # several more looks: the new one must be left alone
        pids = starts.read_text().split()
        assert len(pids) == 3
        os.kill(int(pids[-1]), 0)
    finally:
        os.killpg(guard.pid, signal.SIGKILL)
        guard.wait()
        first.kill()
        first.wait()
