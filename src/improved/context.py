"""Describes what the columns really contain, so the agents don't have to guess.

For each column: how values are stored, missing values, ranges, and common and unusual
values. The rules are general and use only the database, never the question or gold SQL.
"""

import re
from collections import defaultdict
from functools import cache
from threading import Lock

from pydantic import BaseModel

from src.mac_sql_langgraph import nodes as baseline
from src.mac_sql_langgraph.database import connect
from src.mac_sql_langgraph.models import State
from src.mac_sql_langgraph.schema import load_tables

LIST_ALL = 50  # list every value of a text column with at most this many
LIST_ALL_CHARACTERS = 1000
COMMON_VALUES = 5
ODD_VALUES = 5
LONG_TEXT = 100  # average length from which a column is treated as free text
SHORT_VALUES = 40  # average length up to which several common values are shown

NUMBER = re.compile(r"[-+]?\d+(\.\d+)?")
DATE = re.compile(r"\d{4}-\d{2}(-\d{2})?([ T].*)?")


class ColumnProfile(BaseModel):
    rows: int
    nulls: int = 0
    empty: int = 0
    zeros: int = 0
    is_text: bool = False
    is_long_text: bool = False
    values: list = []  # different values without NULL and empty text, most common first

    @property
    def average_length(self) -> float:
        return sum(len(str(value)) for value in self.values) / max(len(self.values), 1)


def selector(state: State) -> dict:
    """MAC-SQL's Selector, followed by a better description of the columns it kept."""
    update = baseline.selector(state)
    update["schema_text"] = describe(state["db_path"], update["selected_columns"])
    return update


def describe(db_path: str, selected: dict[str, list[str]]) -> str:
    descriptions = {(table.name, column.name): column.description.strip()
                    for table in load_tables(db_path) for column in table.columns}
    profiles = {(table, column): profile_column(db_path, table, column)
                for table, columns in selected.items() for column in columns}

    blocks = []
    for table, columns in selected.items():
        lines = []
        for column in columns:
            profile = profiles[table, column]
            parts = [descriptions[table, column], summarise(profile)]
            lines.append(f"  ({column}, {'. '.join(part for part in parts if part)}.)")
        rows = max((profiles[table, column].rows for column in columns), default=0)
        blocks.append(f"# Table: {table} ({rows} rows)\n[\n" + ",\n".join(lines) + "\n]")
    return "\n".join(blocks)


def summarise(profile: ColumnProfile) -> str:
    values = profile.values
    if profile.is_long_text:
        return _join("Long text", _missing(profile))
    if not values:
        return _join("No values", _missing(profile))
    if not profile.is_text:
        shown = f"values: {_show(sorted(values))}" if len(values) <= 10 else f"from {min(values)} to {max(values)}"
        return _join("Number", shown, _different(profile), _missing(profile))

    numbers = [value for value in values if NUMBER.fullmatch(str(value))]
    dates = [value for value in values if DATE.fullmatch(str(value))]
    kind = "Text"
    if len(numbers) >= 0.5 * len(values):
        kind = "Numbers stored as text, so convert them before comparing"
    elif len(dates) >= 0.9 * len(values):
        kind = f"Dates stored as text, from {_show([min(dates)])} to {_show([max(dates)])}"
    elif sum("," in str(value) for value in values) >= 0.2 * len(values):
        kind = "Text, often several items separated by commas"

    if len(values) <= LIST_ALL and sum(len(str(value)) for value in values) <= LIST_ALL_CHARACTERS:
        return _join(kind, f"all values: {_show(values)}", _missing(profile))
    common = COMMON_VALUES if profile.average_length <= SHORT_VALUES else 1
    odd = [value for value in _odd_values(values, numbers) if value not in values[:COMMON_VALUES]]
    return _join(
        kind,
        f"{'examples' if len(values) == profile.rows else 'common values'}: {_show(values[:common])}",
        f"unusual values: {_show(odd[:ODD_VALUES])}" if odd else "",
        _different(profile),
        _missing(profile),
    )


def _odd_values(values: list, numbers: list) -> list:
    """Values that don't look like the rest of the column."""
    if len(numbers) >= 0.5 * len(values):
        odd = [value for value in values if not NUMBER.fullmatch(str(value))]
        decimals = [value for value in numbers if "." in str(value)]
        return odd + (decimals if len(decimals) < 0.2 * len(numbers) else [])
    return [value for value in values if not re.search(r"\w", str(value))]


def _different(profile: ColumnProfile) -> str:
    if len(profile.values) == profile.rows:
        return "every row different"
    return f"{len(profile.values)} different values"


def _missing(profile: ColumnProfile) -> str:
    counts = ((profile.nulls, "NULL"), (profile.empty, "empty text"), (profile.zeros, "0"))
    found = [f"{count} rows are {name}" for count, name in counts if count]
    return ", ".join(found)


def _show(values: list) -> str:
    return ", ".join(repr(value if len(str(value)) <= 60 else str(value)[:60] + "…") for value in values)


def _join(*parts: str) -> str:
    return "; ".join(part for part in parts if part)


_locks = defaultdict(Lock)


def profile_column(db_path: str, table: str, column: str) -> ColumnProfile:
    # Questions run in threads. The lock stops them all reading the same column at once.
    with _locks[db_path, table, column]:
        return _profile_column(db_path, table, column)


@cache
def _profile_column(db_path: str, table: str, column: str) -> ColumnProfile:
    name, source = _quote(column), _quote(table)
    connection = connect(db_path)
    try:
        rows, nulls = connection.execute(f"SELECT COUNT(*), COUNT(*) - COUNT({name}) FROM {source}").fetchone()
        sample = connection.execute(
            f"SELECT AVG(LENGTH({name})) FROM (SELECT {name} FROM {source} WHERE {name} IS NOT NULL LIMIT 200)").fetchone()
        if (sample[0] or 0) > LONG_TEXT:
            empty = connection.execute(f"SELECT COUNT(*) FROM {source} WHERE TRIM({name}) = ''").fetchone()[0]
            return ColumnProfile(rows=rows, nulls=nulls, empty=empty, is_text=True, is_long_text=True)
        groups = connection.execute(
            f"SELECT {name}, COUNT(*) FROM {source} WHERE {name} IS NOT NULL GROUP BY {name} ORDER BY 2 DESC, 1").fetchall()
    finally:
        connection.close()
    groups = [(value.decode("utf-8", "ignore") if isinstance(value, bytes) else value, count) for value, count in groups]
    filled = [(value, count) for value, count in groups if str(value).strip()]
    is_text = any(isinstance(value, str) for value, _ in filled)
    return ColumnProfile(
        rows=rows,
        nulls=nulls,
        empty=sum(count for value, count in groups if not str(value).strip()),
        zeros=0 if is_text else sum(count for value, count in filled if value == 0),
        is_text=is_text,
        values=[value for value, _ in filled],
    )


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'
