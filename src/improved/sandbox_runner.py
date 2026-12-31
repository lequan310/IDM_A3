"""Runs the Tester's code. Started by sandbox.py in its own process.

Reads {"db_path", "columns", "code"} as JSON from stdin and prints
{"columns", "rows"} or {"error"} as JSON.

The limits below stop mistakes, such as writing files or calling the network.
They are not strong enough for code written by an attacker.
"""

import ast
import contextlib
import json
import math
import os
import sqlite3
import sys
import traceback
from pathlib import Path

import numpy as np
import pandas as pd

BLOCKED = ("socket.", "subprocess.", "shutil.", "ctypes.", "winreg.", "sqlite3.", "urllib.", "http.")
BLOCKED_OS = {
    "os.system", "os.exec", "os.spawn", "os.posix_spawn", "os.startfile", "os.fork", "os.kill",
    "os.remove", "os.rename", "os.mkdir", "os.rmdir", "os.link", "os.symlink", "os.truncate", "os.chmod",
}
LIBRARIES = tuple(os.path.normcase(os.path.realpath(path)) + os.sep for path in {sys.prefix, sys.base_prefix})


class Tables(dict):
    """Loads a table the first time the code uses it."""

    def __init__(self, connection, columns):
        super().__init__()
        self._connection = connection
        self._columns = columns

    def available(self):
        return list(self._columns)

    def __missing__(self, name):
        if name not in self._columns:
            raise KeyError(f"No table named {name!r}. Available tables: {list(self._columns)}")
        columns = self._columns[name]
        selected = ", ".join(_quote(column) for column in columns)
        rows = self._connection.execute(f"SELECT {selected} FROM {_quote(name)}").fetchall()
        self[name] = pd.DataFrame(rows, columns=columns)
        return self[name]


def _quote(name):
    return '"' + name.replace('"', '""') + '"'


def guard(event, args):
    if event.startswith(BLOCKED) or event in BLOCKED_OS:
        raise PermissionError(f"{event} is not allowed")
    if event == "open":
        path, mode, flags = args
        writing = (mode and set(mode) & set("wax+")) or (flags or 0) & (os.O_WRONLY | os.O_RDWR | os.O_CREAT)
        # pandas opens its own files when it imports a module late
        in_libraries = isinstance(path, str) and os.path.normcase(os.path.realpath(path)).startswith(LIBRARIES)
        if writing or not in_libraries:
            raise PermissionError(f"Opening {path!r} is not allowed. Use the tables provided.")


def add_table_names(code, scope):
    """Let the code write cards as well as tables["cards"]. The model often forgets."""
    used = {node.id for node in ast.walk(ast.parse(code, "<solution>")) if isinstance(node, ast.Name)}
    for name in scope["tables"].available():
        if name in used and name not in scope:
            scope[name] = scope["tables"][name]


def describe_frames(scope):
    """The columns that exist at the time of a crash, so a retry can use the right names."""
    frames = [(name, value) for name, value in scope.items() if isinstance(value, pd.DataFrame)]
    if not frames:
        return ""
    lines = [f"- {name}: {[str(column) for column in frame.columns[:40]]}" for name, frame in frames[-15:]]
    return "\nDataFrames at that point and their columns:\n" + "\n".join(lines)


def to_frame(result):
    if isinstance(result, pd.DataFrame):
        return result
    if isinstance(result, pd.Series):
        return result.to_frame()
    if isinstance(result, (list, tuple, set, np.ndarray)):
        return pd.DataFrame(list(result))
    return pd.DataFrame([[result]], columns=["result"])


def to_json(value):
    if isinstance(value, np.generic):
        value = value.item()
    if value is None or value is pd.NaT or value is pd.NA:
        return None
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    return value if isinstance(value, (bool, int, str)) else str(value)


def run(request):
    connection = sqlite3.connect(f"{Path(request['db_path']).as_uri()}?mode=ro", uri=True)
    connection.text_factory = lambda raw: raw.decode("utf-8", "ignore")
    scope = {"tables": Tables(connection, request["columns"]), "pd": pd, "np": np}
    sys.addaudithook(guard)
    try:
        add_table_names(request["code"], scope)
        exec(compile(request["code"], "<solution>", "exec"), scope)
        if "result" not in scope:
            return {"error": "The code did not set a variable called `result`."}
        frame = to_frame(scope["result"])
        rows = [[to_json(value) for value in row] for row in frame.itertuples(index=False, name=None)]
        return {"columns": [str(column) for column in frame.columns], "rows": rows}
    except (Exception, SystemExit) as error:
        lines = [entry.lineno for entry in traceback.extract_tb(error.__traceback__) if entry.filename == "<solution>"]
        where = f" (line {lines[-1]})" if lines else ""
        return {"error": f"{type(error).__name__}: {error}{where}{describe_frames(scope)}"}


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    request = json.loads(sys.stdin.buffer.read())
    with contextlib.redirect_stdout(sys.stderr):  # keep the code's own prints out of the answer
        answer = run(request)
    sys.stdout.buffer.write(json.dumps(answer).encode())
