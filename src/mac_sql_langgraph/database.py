"""Read-only access to the SQLite databases."""

import sqlite3
import time
from pathlib import Path

from src.mac_sql_langgraph.models import ExecutionResult

TIME_LIMIT = 30  # seconds, as in BIRD's own scoring. MAC-SQL used 120. evaluate.py raises it for Spider 2.


def connect(db_path: str) -> sqlite3.Connection:
    connection = sqlite3.connect(f"{Path(db_path).resolve().as_uri()}?mode=ro", uri=True)
    # Generated SQL must not be able to create files through ATTACH.
    connection.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)
    connection.text_factory = lambda raw: raw.decode("utf-8", "ignore")
    return connection


def execute_sql(db_path: str, sql: str, timeout: float | None = None) -> ExecutionResult:
    timeout = timeout or TIME_LIMIT
    connection = connect(db_path)
    deadline = time.monotonic() + timeout
    connection.set_progress_handler(lambda: time.monotonic() > deadline, 100_000)
    try:
        cursor = connection.execute(sql)
        rows = cursor.fetchall()
        columns = [column[0] for column in cursor.description or []]
        return ExecutionResult(columns=columns, rows=rows)
    except (sqlite3.Error, sqlite3.Warning) as error:
        if time.monotonic() > deadline:
            return ExecutionResult(error=f"The query took longer than {timeout:g} seconds.", timed_out=True)
        return ExecutionResult(error=f"{type(error).__name__}: {error}")
    finally:
        connection.close()
