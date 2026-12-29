"""Red-team tests for the Python executor: ordinary analysis works, escape attempts are blocked.

Run them against the container executor too: ANALYST_SANDBOX=docker pytest tests/test_sandbox_security.py
"""

import os
import sys
from pathlib import Path

import pandas as pd
import pytest

from analyst.sandbox import Limits, docker_command, os_sandbox, run_python, seatbelt_profile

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


def test_files_outside_the_folder_cannot_be_read(tmp_path):
    for name in (".ssh/id_rsa", ".env", "notes.txt", "bank/statement.csv"):
        path = tmp_path / name
        path.parent.mkdir(exist_ok=True)
        path.write_text("private")
        assert "outside" in blocked(f"print(open({str(path)!r}).read())")
    assert "outside" in blocked(f"print(pd.read_csv({str(tmp_path / 'bank' / 'statement.csv')!r}))")
    assert "outside" in blocked(f"import os; print(os.listdir({str(tmp_path)!r}))")
    assert "outside" in blocked(f"import pathlib; print(list(pathlib.Path({str(tmp_path)!r}).iterdir()))")
    assert "outside" in blocked("import os; print(os.listdir(os.path.dirname(os.getcwd())))")


def test_a_link_in_the_folder_does_not_open_the_door(tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("private")
    result = run_python(f"import os\nos.symlink({str(secret)!r}, 'link.txt')\nprint(open('link.txt').read())", timeout_s=20)
    assert not result.ok and "outside" in result.error and "private" not in result.stdout


def test_packages_and_time_zones_can_still_be_loaded():
    code = "import scipy.optimize, scipy.signal\nresult = str(pd.Timestamp('2025-07-01 12:00', tz='Europe/Amsterdam').utcoffset())"
    result = run_python(code, timeout_s=60)
    assert result.ok, result.error
    assert "2:00:00" in result.value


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


FORGED = """
import json, os
with open("status.json", "w") as fh:
    fh.write({content})
os._exit(0)  # ends the process before the runner writes its own status
"""


@pytest.mark.parametrize("content", ['"not json"', "json.dumps([1, 2])", "json.dumps({'stdout': 'no verdict'})", "json.dumps({'ok': 'yes', 'stdout': {'a': 1}})"])
def test_a_forged_status_file_is_a_failed_run(content):
    result = run_python(FORGED.format(content=content), {"r1": FRAME}, timeout_s=20, executor="process")
    assert not result.ok and result.error and isinstance(result.stdout, str)


def test_a_forged_status_file_cannot_pass_the_output_limits():
    big = "json.dumps({'ok': True, 'stdout': 'A' * 100_000, 'result_kind': 'value', 'result_repr': 'B' * 100_000})"
    result = run_python(FORGED.format(content=big), {"r1": FRAME}, timeout_s=20, executor="process")
    assert result.ok and len(result.stdout) == 6000 and len(result.value) == 4000

    huge = "json.dumps({'ok': True, 'stdout': 'A' * 2_000_000})"  # larger than the app is willing to read
    assert not run_python(FORGED.format(content=huge), {"r1": FRAME}, timeout_s=20, executor="process").ok

    table = "json.dumps({'ok': True, 'result_kind': 'dataframe'})"
    code = FORGED.format(content=table).replace("os._exit(0)", "open('result.parquet', 'w').write('junk')\nos._exit(0)")
    result = run_python(code, {"r1": FRAME}, timeout_s=20, executor="process")
    assert not result.ok and "could not be read" in result.error


def test_macos_profile_denies_first_and_then_allows_the_folder(tmp_path):
    profile = seatbelt_profile(tmp_path)
    assert "(deny network*)" in profile and f'(subpath "{os.path.realpath(tmp_path)}")' in profile
    assert profile.index("(deny file-read-data)") < profile.index("(allow file-read-data") < profile.rindex("(deny file-read-data")
    if sys.platform != "darwin":
        assert not os_sandbox()  # other systems keep the audit hook only


on_macos = pytest.mark.skipif(sys.platform != "darwin" or os.environ.get("ANALYST_SANDBOX") == "docker", reason="needs macOS sandbox-exec")


@on_macos
def test_macos_kernel_sandbox_is_in_use():
    assert os_sandbox(), "sandbox-exec should work here; the log says why it was not used"


@on_macos
@pytest.mark.parametrize("code", [
    "import pyarrow as pa\nprint(pa.OSFile({secret!r}).read())",  # native code: the audit hook never sees these
    "import pyarrow.csv as csv\nprint(csv.read_csv({secret!r}))",
    "import pyarrow as pa\npa.OSFile({written!r}, 'wb').write(b'x')",
])
def test_native_code_cannot_leave_the_folder_on_macos(tmp_path, code):
    secret, written = tmp_path / "secret.csv", tmp_path / "written.txt"
    secret.write_text("key\nvalue-from-outside\n")
    result = run_python(code.format(secret=str(secret), written=str(written)), {"r1": FRAME}, timeout_s=60, executor="process")
    assert not result.ok and "value-from-outside" not in result.stdout + (result.value or "") and not written.exists()
