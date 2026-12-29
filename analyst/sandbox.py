"""Run model-written Python away from the app, with layered limits.

LLM-generated code is untrusted output: a prompt injection hidden in a question or in the data can
turn it into an attack (PandasAI's CVE-2024-12366 was remote code execution exactly this way). So
code never runs in the app process. Two executors:

``process`` (default): a separate ``python -I`` process in a temporary folder, with
  - a minimal environment (allowlist, so API keys and tokens never reach it) and HOME set to the folder;
  - CPU, memory and file-size limits (POSIX ``setrlimit``) and a wall-clock timeout;
  - a PEP 578 audit hook that blocks starting processes, opening sockets, loading native libraries
    with ctypes, and reading, listing, writing or deleting anything outside the folder. The only
    files it may read elsewhere are Python itself, its packages and the time zone database.
  Audit hooks are a tripwire, not a security boundary: native code can bypass them, for example
  ``pyarrow.OSFile(path)``. On macOS the child therefore also runs under ``sandbox-exec``, where the
  kernel denies network access and file access outside the folder, the Python installation and system
  folders. On Linux and Windows there is no such second layer: this executor is then meant for a single
  user on their own machine.

``docker``: the same runner inside a container with no network, a read-only root filesystem, no
  capabilities, and memory, CPU and process limits. Use it whenever other people can send questions.
  Build the image once with ``docker build -t analyst-sandbox -f sandbox.Dockerfile .`` and set
  ``ANALYST_SANDBOX=docker``.

The code gets the DataFrames it asks for as ``results["r1"]`` etc., plus pandas (pd) and numpy (np),
and returns output by printing or by assigning ``result``.
"""
from __future__ import annotations

import json
import logging
import math
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import pandas as pd

_RUNNER = r'''
import contextlib, io, json, os, sys, traceback

workdir = os.path.realpath(sys.argv[1])
limits = json.loads(sys.argv[2])

import numpy as np
import pandas as pd
import pyarrow.parquet  # noqa: F401  (loaded before the guard: it reads native libraries)

with open(os.path.join(workdir, "inputs.json")) as fh:
    names = json.load(fh)
results = {name: pd.read_parquet(os.path.join(workdir, f"{name}.parquet")) for name in names}
with open(os.path.join(workdir, "code.py")) as fh:
    code = fh.read()

try:  # resource limits (POSIX only; macOS ignores the memory limit)
    import resource
    for res, value in ((resource.RLIMIT_CPU, limits["cpu_s"]), (resource.RLIMIT_FSIZE, limits["file_mb"] << 20),
                       (resource.RLIMIT_AS, limits["memory_mb"] << 20)):
        try:
            resource.setrlimit(res, (value, value))
        except (ValueError, OSError):
            pass
except ImportError:
    pass

def _install_guard():
    import subprocess
    def _no_processes(*args, **kwargs):
        raise PermissionError("starting processes is blocked in the analysis sandbox")
    try:
        import _posixsubprocess
        _posixsubprocess.fork_exec = _no_processes  # not audited itself, only via subprocess.Popen
    except ImportError:  # Windows
        pass
    subprocess._fork_exec = _no_processes
    blocked = frozenset({
        "subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "os.spawn", "os.fork", "os.forkpty",
        "os.kill", "os.killpg", "pty.spawn", "socket.__new__", "socket.connect", "socket.bind",
        "socket.getaddrinfo", "socket.gethostbyname", "socket.sendto", "ctypes.dlopen", "ctypes.dlsym",
        "ctypes.call_function", "ctypes.cdata", "ctypes.addressof", "ctypes.string_at", "webbrowser.open",
    })
    path_events = frozenset({"os.remove", "os.rmdir", "os.rename", "os.replace", "shutil.rmtree", "os.truncate",
                             "os.chmod", "os.chown", "os.symlink", "os.link", "os.mkdir", "os.utime"})
    # Reading is allowed in the folder, in the Python installation and in a few system files.
    readable = [os.path.realpath(p) for p in (sys.prefix, sys.exec_prefix, sys.base_prefix, sys.base_exec_prefix,
                os.path.dirname(os.__file__), os.path.dirname(os.path.dirname(pd.__file__)),
                "/usr/share/zoneinfo", "/var/db/timezone", "/etc/localtime", "/dev/null", "/dev/urandom")]
    readable = tuple(p for p in readable if p != os.sep)
    listing = frozenset({"os.listdir", "os.scandir", "os.walk", "os.fwalk", "glob.glob", "glob.glob/2", "pathlib.Path.glob",
                         "pathlib.Path.rglob"})
    write_flags = os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC

    def real(path):
        return os.path.realpath(os.fsdecode(path))

    def inside(path):
        p = real(path)
        return p == workdir or p.startswith(workdir + os.sep)

    def may_read(path):
        p = real(path)
        if os.path.basename(p).lower().startswith(".env"):  # a .env next to the virtual environment
            return False
        return inside(path) or any(p == root or p.startswith(root + os.sep) for root in readable)

    def guard(event, args):
        if event in blocked:
            raise PermissionError(f"{event} is blocked in the analysis sandbox")
        if event == "open" and args and isinstance(args[0], (str, bytes, os.PathLike)):
            mode = args[1] if len(args) > 1 else None
            flags = args[2] if len(args) > 2 and isinstance(args[2], int) else 0
            writing = (isinstance(mode, str) and any(c in mode for c in "wax+")) or bool(flags & write_flags)
            if writing and not inside(args[0]):
                raise PermissionError("writing outside the sandbox folder is blocked")
            if not may_read(args[0]):
                raise PermissionError("reading outside the sandbox folder is blocked; use `results` for the data")
        elif event in listing:
            target = args[0] if args and args[0] is not None else "."
            if event.startswith(("glob", "pathlib")):  # patterns: the folder they start in is checked by os.scandir
                return
            if isinstance(target, (str, bytes, os.PathLike)) and not may_read(target):
                raise PermissionError("listing folders outside the sandbox folder is blocked")
        elif event in path_events:
            for arg in args[:2]:
                if isinstance(arg, (str, bytes, os.PathLike)) and not inside(arg):
                    raise PermissionError(f"{event} outside the sandbox folder is blocked")

    sys.addaudithook(guard)

if limits.get("guard", True):
    _install_guard()

namespace = {"pd": pd, "np": np, "results": results, "__name__": "__analysis__"}
buffer = io.StringIO()
status = {"ok": True}
try:
    with contextlib.redirect_stdout(buffer):
        exec(compile(code, "<analysis>", "exec"), namespace)
except BaseException:  # includes SystemExit from the code
    status = {"ok": False, "error": traceback.format_exc(limit=4)}
status["stdout"] = buffer.getvalue()[-6000:]
result = namespace.get("result")
try:
    if isinstance(result, pd.Series):
        result = result.to_frame()
    if isinstance(result, pd.DataFrame):
        if isinstance(result.columns, pd.MultiIndex):
            result.columns = ["_".join(str(p) for p in col if str(p)) for col in result.columns]
        if not isinstance(result.index, pd.RangeIndex):
            result = result.reset_index()
        result.columns = [str(c) for c in result.columns]
        result.to_parquet(os.path.join(workdir, "result.parquet"), index=False)
        status["result_kind"] = "dataframe"
    elif result is not None:
        if getattr(result, "ndim", None) == 0 and hasattr(result, "item"):
            result = result.item()  # numpy scalar -> plain Python number
        status["result_kind"] = "value"
        status["result_repr"] = repr(result)[:4000]
except Exception:
    status.update(ok=False, error=traceback.format_exc(limit=3))
with open(os.path.join(workdir, "status.json"), "w") as fh:
    json.dump(status, fh)
'''

# Only these variables reach the child: default-deny, so no key or token can leak by accident.
_ENV_ALLOWLIST = ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "TZ", "SYSTEMROOT", "TEMP", "TMP")


@dataclass
class PythonResult:
    ok: bool
    stdout: str = ""
    error: str = ""
    frame: pd.DataFrame | None = None
    value: str | None = None


@dataclass(frozen=True)
class Limits:
    memory_mb: int = int(os.environ.get("ANALYST_SANDBOX_MEMORY_MB", "2048"))
    file_mb: int = 200
    guard: bool = True


def _child_env(workdir: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k in _ENV_ALLOWLIST}
    env.update(
        HOME=str(workdir),
        TMPDIR=str(workdir),
        MPLBACKEND="Agg",  # never open plot windows
        MPLCONFIGDIR=str(workdir / ".matplotlib"),
        OPENBLAS_NUM_THREADS="1",
        OMP_NUM_THREADS="1",
        MKL_NUM_THREADS="1",
    )
    return env


log = logging.getLogger("analyst")
SANDBOX_EXEC = "/usr/bin/sandbox-exec"
# Where people keep their files, other programs their temporary files, and external disks are mounted.
_MAC_USER_DATA = ("/Users", "/Volumes", "/private/var/folders", "/private/tmp", "/private/var/tmp")


def _python_roots() -> list[str]:
    """Where this interpreter and its packages live: the only other folders the child has to read."""
    roots = {os.path.realpath(p) for p in (sys.prefix, sys.exec_prefix, sys.base_prefix, sys.base_exec_prefix,
                                           os.path.dirname(os.__file__), os.path.dirname(os.path.dirname(pd.__file__)))}
    return sorted(root for root in roots if root != os.sep)


def seatbelt_profile(workdir: Path) -> str:
    """A macOS sandbox profile for the child: no network, and none of the user's files.

    The kernel enforces it, so it also holds for native code (pyarrow, DuckDB) that the audit hook
    cannot see. Later rules win. Reading file contents and listing folders is denied in home folders,
    external disks and temporary folders, and then allowed again in the sandbox folder and the Python
    installation. System folders stay readable: the interpreter does not start without them (a profile
    that allowed only a list of system folders made Python abort at launch, on macOS 26).
    """
    quote = json.dumps  # a double-quoted string with backslash escapes, as the profile language reads it
    work = os.path.realpath(workdir)
    denied = " ".join(f"(subpath {quote(path)})" for path in _MAC_USER_DATA)
    allowed = " ".join(f"(subpath {quote(path)})" for path in [work, *_python_roots()])
    return "\n".join([
        "(version 1)",
        "(allow default)",
        "(deny network*)",
        "(deny file-write*)",
        f'(allow file-write* (subpath {quote(work)}) (literal "/dev/null"))',
        f"(deny file-read-data {denied})",
        f"(allow file-read-data {allowed})",
        r'(deny file-read-data (regex #"/\.env[^/]*$"))',  # a .env next to the virtual environment
    ])


@lru_cache(maxsize=1)
def os_sandbox_problem() -> str:
    """Why the child cannot run under macOS's sandbox-exec, or "" when it can. Tried once, with the real imports.

    Apple marks sandbox-exec as deprecated but ships it, and its own tools use it. If it is missing, or
    this Python cannot start under the profile (an unusual installation), the child runs as before with
    the audit hook only, and a warning says so. ANALYST_OS_SANDBOX=0 switches it off.
    """
    if sys.platform != "darwin":
        return "not macOS"
    if os.environ.get("ANALYST_OS_SANDBOX", "1") == "0":
        return "switched off with ANALYST_OS_SANDBOX=0"
    if not os.path.exists(SANDBOX_EXEC):
        return f"{SANDBOX_EXEC} is missing"
    with tempfile.TemporaryDirectory(prefix="analyst_probe_") as tmp:
        workdir = Path(tmp).resolve()
        command = [SANDBOX_EXEC, "-p", seatbelt_profile(workdir), sys.executable, "-I", "-c",
                   "import numpy, pandas, pyarrow.parquet, scipy.stats; open('probe.txt', 'w').write('ok')"]
        try:
            proc = subprocess.run(command, cwd=workdir, env=_child_env(workdir), capture_output=True, text=True, timeout=120)
        except (OSError, subprocess.SubprocessError) as exc:
            return f"sandbox-exec did not run: {exc}"
        if proc.returncode != 0 or not (workdir / "probe.txt").exists():
            return f"Python does not start under it (exit {proc.returncode}): {(proc.stderr or '').strip()[-1500:]}"
    return ""


def os_sandbox() -> bool:
    problem = os_sandbox_problem()
    if problem and sys.platform == "darwin" and "ANALYST_OS_SANDBOX" not in problem:
        log.warning("macOS sandbox not used: %s", problem)
    return not problem


def docker_command(workdir: Path, timeout_s: float, limits: Limits, image: str | None = None) -> list[str]:
    """`docker run` for the runner: no network, read-only root, no capabilities, resource caps."""
    image = image or os.environ.get("ANALYST_SANDBOX_IMAGE", "analyst-sandbox:latest")
    command = [
        "docker", "run", "--rm", "--network", "none", "--read-only",
        "--tmpfs", "/tmp:rw,noexec,nosuid,size=256m",
        "--memory", f"{limits.memory_mb}m", "--memory-swap", f"{limits.memory_mb}m",
        "--cpus", "1", "--pids-limit", "64", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
        "-v", f"{workdir}:/work:rw", "-w", "/work",
        "-e", "HOME=/work", "-e", "MPLBACKEND=Agg", "-e", "MPLCONFIGDIR=/work/.matplotlib",
    ]
    if hasattr(os, "getuid"):
        command += ["--user", f"{os.getuid()}:{os.getgid()}"]
    payload = json.dumps({"cpu_s": math.ceil(timeout_s) + 5, "file_mb": limits.file_mb, "memory_mb": limits.memory_mb, "guard": limits.guard})
    return command + [image, "timeout", str(math.ceil(timeout_s)), "python", "-I", "/work/runner.py", "/work", payload]


def run_python(
    code: str,
    inputs: dict[str, pd.DataFrame] | None = None,
    timeout_s: float = 30.0,
    executor: str | None = None,
    limits: Limits | None = None,
) -> PythonResult:
    inputs = inputs or {}
    limits = limits or Limits()
    executor = (executor or os.environ.get("ANALYST_SANDBOX", "process")).lower()
    with tempfile.TemporaryDirectory(prefix="analyst_") as tmp:
        workdir = Path(tmp).resolve()
        for name, frame in inputs.items():
            frame.to_parquet(workdir / f"{name}.parquet", index=False)
        (workdir / "inputs.json").write_text(json.dumps(list(inputs)))
        (workdir / "code.py").write_text(code)
        (workdir / "runner.py").write_text(_RUNNER)
        if executor == "docker":
            command = docker_command(workdir, timeout_s, limits)
            env = None
        else:
            payload = json.dumps({"cpu_s": math.ceil(timeout_s) + 5, "file_mb": limits.file_mb, "memory_mb": limits.memory_mb, "guard": limits.guard})
            command = [sys.executable, "-I", str(workdir / "runner.py"), str(workdir), payload]
            if os_sandbox():  # macOS: the kernel keeps the child in its folder and off the network
                command = [SANDBOX_EXEC, "-p", seatbelt_profile(workdir), *command]
            env = _child_env(workdir)
        try:
            proc = subprocess.run(command, cwd=workdir, env=env, capture_output=True, text=True, timeout=timeout_s + (30 if executor == "docker" else 0))
        except subprocess.TimeoutExpired:
            return PythonResult(ok=False, error=f"The code ran longer than {timeout_s:.0f} seconds and was stopped.")
        except FileNotFoundError as exc:
            return PythonResult(ok=False, error=f"Could not start the {executor} sandbox: {exc}")
        status_file = workdir / "status.json"
        if not status_file.exists():
            if proc.returncode in (-9, 137, 124):  # killed by a limit or by `timeout`
                return PythonResult(ok=False, error="The code was stopped: it hit the time or memory limit of the sandbox.")
            return PythonResult(ok=False, error=(proc.stderr or "The Python process failed without output.")[-3000:])
        return _read_result(workdir, status_file)


_UNREADABLE = "The sandbox did not return a readable result; the code may have ended the process itself."


def _read_result(workdir: Path, status_file: Path) -> PythonResult:
    """Read what the run left behind, without trusting it.

    The code runs in the folder the result is written to: it can write a status file of its own and
    end the process before the runner does. So every field is checked for its type and cut to the
    runner's own limits here, in the app.
    """
    try:
        if status_file.stat().st_size > 1_000_000:
            return PythonResult(ok=False, error=_UNREADABLE)
        status = json.loads(status_file.read_text())
    except (OSError, ValueError):
        return PythonResult(ok=False, error=_UNREADABLE)
    if not isinstance(status, dict):
        return PythonResult(ok=False, error=_UNREADABLE)

    def text(key: str) -> str:
        value = status.get(key)
        return value if isinstance(value, str) else ""

    ok = status.get("ok") is True
    stdout, error, value = text("stdout")[-6000:], text("error")[-6000:], text("result_repr")[:4000] or None
    frame = None
    if status.get("result_kind") == "dataframe":
        try:
            frame = pd.read_parquet(workdir / "result.parquet")
        except Exception:  # not a table the app can read
            return PythonResult(ok=False, stdout=stdout, error=error or "The result table could not be read.")
    if not ok and not error:
        error = "The code failed without a message."
    return PythonResult(ok=ok, stdout=stdout, error=error, frame=frame, value=value)
