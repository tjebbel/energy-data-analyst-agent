"""Temporary: which clause of the macOS profile stops Python from starting? Removed before merging."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from analyst.sandbox import SANDBOX_EXEC, _child_env, _python_roots, seatbelt_profile


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS only")
def test_report():
    with tempfile.TemporaryDirectory(prefix="analyst_diag_") as tmp:
        work = Path(tmp).resolve()
        q = json.dumps
        roots = " ".join(f"(subpath {q(p)})" for p in [str(work), *_python_roots()])
        user_data = '(subpath "/Users") (subpath "/Volumes") (subpath "/private/var/folders") (subpath "/private/tmp") (subpath "/private/var/tmp")'
        variants = {
            "A allow default": ["(version 1)", "(allow default)"],
            "B deny network": ["(version 1)", "(allow default)", "(deny network*)"],
            "C writes": ["(version 1)", "(allow default)", "(deny file-write*)", f'(allow file-write* (subpath {q(str(work))}) (literal "/dev/null"))'],
            "D deny user data": ["(version 1)", "(allow default)", f"(deny file-read-data {user_data})", f"(allow file-read-data {roots})"],
            "E deny user data + writes + network": ["(version 1)", "(allow default)", "(deny network*)", "(deny file-write*)",
                                                    f'(allow file-write* (subpath {q(str(work))}) (literal "/dev/null"))',
                                                    f"(deny file-read-data {user_data})", f"(allow file-read-data {roots})",
                                                    r'(deny file-read-data (regex #"/\.env[^/]*$"))'],
            "F allow-list (current)": seatbelt_profile(work).split("\n"),
            "G allow-list without regex": seatbelt_profile(work).split("\n")[:-1],
            "H allow-list + /private + /usr + /Library": [*seatbelt_profile(work).split("\n")[:-1], '(allow file-read-data (subpath "/private") (subpath "/usr") (subpath "/Library") (subpath "/bin") (subpath "/sbin") (literal "/"))'],
        }
        report = [f"executable={sys.executable} real={os.path.realpath(sys.executable)}", f"roots={_python_roots()}", f"work={work}"]
        for name, lines in variants.items():
            for label, code in (("hello", "print('ok')"), ("imports", "import numpy, pandas, pyarrow.parquet, scipy.stats; open('probe.txt', 'w').write('ok'); print('ok')")):
                proc = subprocess.run([SANDBOX_EXEC, "-p", "\n".join(lines), sys.executable, "-I", "-c", code], cwd=work, env=_child_env(work), capture_output=True, text=True, timeout=120)
                report.append(f"{name} | {label}: exit {proc.returncode} out={proc.stdout.strip()!r} err={proc.stderr.strip()[-400:]!r}")
        pytest.fail("\n" + "\n".join(report))
