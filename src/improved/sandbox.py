"""Runs the Tester's Python in a separate process with a time limit."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from src.mac_sql_langgraph.models import ExecutionResult

RUNNER = Path(__file__).with_name("sandbox_runner.py")


def run_python(code: str, db_path: str, columns: dict[str, list[str]], timeout: float = 120) -> ExecutionResult:
    request = json.dumps({"db_path": str(Path(db_path).resolve()), "columns": columns, "code": code})
    # Only what Python needs to start, so the code can't read our API keys.
    environment = {name: os.environ[name] for name in ("SYSTEMROOT", "PATH", "TEMP", "TMP") if name in os.environ}
    environment |= {"OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1"}
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        try:
            process = subprocess.run(
                [sys.executable, "-I", "-W", "ignore", str(RUNNER)],
                input=request.encode(), capture_output=True, timeout=timeout,
                cwd=folder, env=environment, check=False,
            )
        except subprocess.TimeoutExpired:
            return ExecutionResult(error=f"The code took longer than {timeout:g} seconds.", timed_out=True)
    if process.returncode or not process.stdout:
        details = process.stderr.decode("utf-8", "replace").strip()[-500:]
        return ExecutionResult(error=f"The code crashed (exit code {process.returncode}). {details}".strip())
    return ExecutionResult(**json.loads(process.stdout))
