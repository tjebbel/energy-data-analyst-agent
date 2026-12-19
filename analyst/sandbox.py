"""Run model-written Python in a separate process with a time limit.

The code gets the DataFrames it asks for as ``results["r1"]`` etc., plus pandas (pd),
numpy (np) and anything installed (scipy, statsmodels...). It returns output by printing
or by assigning ``result``. A crash or an endless loop stays out of the app, and API keys
are removed from the child's environment.

This is isolation, not a security boundary: the code runs as your user. For a
multi-user deployment, run it in a container or microVM instead.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

_RUNNER = r'''
import contextlib, io, json, sys, traceback
import numpy as np
import pandas as pd

workdir = sys.argv[1]
with open(f"{workdir}/inputs.json") as fh:
    names = json.load(fh)
results = {name: pd.read_parquet(f"{workdir}/{name}.parquet") for name in names}
namespace = {"pd": pd, "np": np, "results": results, "__name__": "__analysis__"}
buffer = io.StringIO()
status = {"ok": True}
try:
    with open(f"{workdir}/code.py") as fh:
        code = fh.read()
    with contextlib.redirect_stdout(buffer):
        exec(compile(code, "<analysis>", "exec"), namespace)
except Exception:
    status = {"ok": False, "error": traceback.format_exc(limit=4)}
status["stdout"] = buffer.getvalue()[-6000:]
result = namespace.get("result")
if isinstance(result, pd.Series):
    result = result.to_frame()
if isinstance(result, pd.DataFrame):
    if isinstance(result.columns, pd.MultiIndex):
        result.columns = ["_".join(str(p) for p in col if str(p)) for col in result.columns]
    if not isinstance(result.index, pd.RangeIndex):
        result = result.reset_index()
    result.columns = [str(c) for c in result.columns]
    result.to_parquet(f"{workdir}/result.parquet", index=False)
    status["result_kind"] = "dataframe"
elif result is not None:
    if getattr(result, "ndim", None) == 0 and hasattr(result, "item"):
        result = result.item()  # numpy scalar -> plain Python number
    status["result_kind"] = "value"
    status["result_repr"] = repr(result)[:4000]
with open(f"{workdir}/status.json", "w") as fh:
    json.dump(status, fh)
'''

_SECRET_MARKERS = ("API_KEY", "TOKEN", "SECRET", "PASSWORD")


@dataclass
class PythonResult:
    ok: bool
    stdout: str = ""
    error: str = ""
    frame: pd.DataFrame | None = None
    value: str | None = None


def _child_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not any(marker in k.upper() for marker in _SECRET_MARKERS)}
    env["MPLBACKEND"] = "Agg"  # never open plot windows
    return env


def run_python(code: str, inputs: dict[str, pd.DataFrame] | None = None, timeout_s: float = 30.0) -> PythonResult:
    inputs = inputs or {}
    with tempfile.TemporaryDirectory(prefix="analyst_") as tmp:
        workdir = Path(tmp)
        for name, frame in inputs.items():
            frame.to_parquet(workdir / f"{name}.parquet", index=False)
        (workdir / "inputs.json").write_text(json.dumps(list(inputs)))
        (workdir / "code.py").write_text(code)
        (workdir / "runner.py").write_text(_RUNNER)
        try:
            proc = subprocess.run(
                [sys.executable, "-I", str(workdir / "runner.py"), str(workdir)],
                cwd=workdir,
                env=_child_env(),
                capture_output=True,
                text=True,
                timeout=timeout_s,
            )
        except subprocess.TimeoutExpired:
            return PythonResult(ok=False, error=f"The code ran longer than {timeout_s:.0f} seconds and was stopped.")
        status_file = workdir / "status.json"
        if not status_file.exists():
            return PythonResult(ok=False, error=(proc.stderr or "The Python process failed without output.")[-3000:])
        status = json.loads(status_file.read_text())
        frame = None
        if status.get("result_kind") == "dataframe":
            frame = pd.read_parquet(workdir / "result.parquet")
        return PythonResult(
            ok=status["ok"],
            stdout=status.get("stdout", ""),
            error=status.get("error", ""),
            frame=frame,
            value=status.get("result_repr"),
        )
