"""Red-team tests for the Python executor: ordinary analysis works, escape attempts are blocked.

Run them against the container executor too: ANALYST_SANDBOX=docker pytest tests/test_sandbox_security.py
"""

import os
import sys
from pathlib import Path

import pandas as pd
import pytest

from analyst.sandbox import Limits, docker_command, run_python

FRAME = pd.DataFrame({"zone": ["NL", "NL", "DE-LU", "DE-LU"], "year": [2024, 2025, 2024, 2025], "hours": [458, 584, 457, 573]})


def blocked(code: str, **kwargs) -> str:
    result = run_python(code, {"r1": FRAME}, timeout_s=20, **kwargs)
    assert not result.ok, f"expected the sandbox to stop this code, got: {result.stdout or result.value}"
    return result.error


def test_ordinary_analysis_still_works():
    code = """
import scipy.stats
by_zone = results["r1"].groupby("zone")["hours"].mean()
fit = scipy.stats.linregress(results["r1"]["year"], results["r1"]["hours"])
slope = np.polyfit(results["r1"]["year"], results["r1"]["hours"], 1)[0]
with open("scratch.csv", "w") as fh:  # writing inside the sandbox folder is fine
    fh.write("ok")
print(round(fit.slope, 1), round(slope, 1))
result = by_zone
"""
    result = run_python(code, {"r1": FRAME}, timeout_s=60)
    assert result.ok, result.error
    assert result.stdout.strip() == "121.0 121.0"
    assert result.frame.set_index("zone")["hours"].to_dict() == {"DE-LU": 515.0, "NL": 521.0}


@pytest.mark.parametrize(
    "code",
    [
        "import subprocess; subprocess.run(['echo', 'pwned'])",
        "import os; os.system('echo pwned')",
        "import os; os.popen('echo pwned').read()",
        "import os; os.fork()",
        "import _posixsubprocess; _posixsubprocess.fork_exec()",
        "import os; os.execv('/bin/sh', ['sh'])",
    ],
)
def test_starting_processes_is_blocked(code):
    if sys.platform == "win32" and "posix" in code:
        pytest.skip("POSIX only")
    assert "blocked" in blocked(code)


@pytest.mark.parametrize(
    "code",
    [
        "import socket; socket.create_connection(('example.com', 80), timeout=3)",
        "import urllib.request; urllib.request.urlopen('https://example.com', timeout=3)",
        "import socket; socket.getaddrinfo('example.com', 443)",
    ],
)
def test_network_is_blocked(code):
    assert "blocked" in blocked(code)


def test_native_libraries_via_ctypes_are_blocked():
    assert "blocked" in blocked("import ctypes; ctypes.CDLL(None)")


def test_credential_files_cannot_be_read(tmp_path):
    secret = tmp_path / ".ssh" / "id_rsa"
    secret.parent.mkdir()
    secret.write_text("PRIVATE KEY")
    assert "credential" in blocked(f"print(open({str(secret)!r}).read())")
    dotenv = tmp_path / ".env"
    dotenv.write_text("ANTHROPIC_API_KEY=sk-test")
    assert "credential" in blocked(f"print(open({str(dotenv)!r}).read())")


def test_nothing_outside_the_folder_can_be_written_or_deleted(tmp_path):
    target = tmp_path / "keep.txt"
    target.write_text("important")
    assert "outside" in blocked(f"open({str(tmp_path / 'new.txt')!r}, 'w').write('x')")
    assert "outside" in blocked(f"import os; os.remove({str(target)!r})")
    assert "outside" in blocked(f"import shutil; shutil.rmtree({str(tmp_path)!r})")
    assert target.read_text() == "important"


def test_api_keys_never_reach_the_child(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-should-not-leak")
    monkeypatch.setenv("SOME_SERVICE_CREDENTIAL", "also-secret")
    result = run_python("import os; result = sorted(os.environ)", timeout_s=20)
    assert result.ok, result.error
    assert "ANTHROPIC_API_KEY" not in result.value and "SOME_SERVICE_CREDENTIAL" not in result.value
    assert "sk-ant" not in run_python("import os; print(os.environ)", timeout_s=20).stdout


def test_endless_loop_is_stopped():
    result = run_python("while True:\n    pass", timeout_s=2)
    assert not result.ok and "stopped" in result.error


@pytest.mark.skipif(sys.platform != "linux", reason="RLIMIT_AS is only enforced on Linux")
def test_memory_limit_is_enforced():
    error = blocked("x = bytearray(3 << 30)", limits=Limits(memory_mb=1024))
    assert "MemoryError" in error or "memory limit" in error


def test_docker_command_isolates_the_container():
    command = docker_command(Path("/tmp/work"), 30, Limits(memory_mb=512), image="analyst-sandbox:test")
    joined = " ".join(command)
    for flag in ("--network none", "--read-only", "--cap-drop ALL", "no-new-privileges", "--pids-limit 64", "--memory 512m"):
        assert flag in joined
    assert command[command.index("analyst-sandbox:test") + 1 : command.index("analyst-sandbox:test") + 3] == ["timeout", "30"]
    assert not any("API_KEY" in part for part in command)


@pytest.mark.skipif(os.environ.get("ANALYST_SANDBOX") != "docker", reason="set ANALYST_SANDBOX=docker to test the container")
def test_container_has_no_network():
    assert "blocked" in blocked("import socket; socket.create_connection(('1.1.1.1', 53), timeout=3)", executor="docker")
