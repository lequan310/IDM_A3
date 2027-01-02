"""Checks that need no LLM: comparing two results and spotting suspicious SQL."""

import math
import re

import sqlglot
from sqlglot import exp

from src.mac_sql_langgraph.database import connect
from src.mac_sql_langgraph.models import ExecutionResult

SORT_WORDS = re.compile(
    r"\b(sort|order(ed|ing)? by|in (\w+ )?order|rank|ascending|descending|alphabetical|chronological"
    r"|(highest|largest|most|lowest|smallest|least|oldest|newest|latest|earliest)( \w+)? (to|first))",
    re.IGNORECASE,
)


def results_match(first: ExecutionResult, second: ExecutionResult, question: str) -> bool:
    """Compare by value. Column names and column order don't matter.

    Row order only counts when the question asks for sorting.
    """
    if first.error or second.error or len(first.rows) != len(second.rows):
        return False
    if not first.rows:
        return True
    if len(first.rows[0]) != len(second.rows[0]):
        return False
    rows = [[_normalise(value) for value in row] for row in first.rows]
    others = [[_normalise(value) for value in row] for row in second.rows]

    order = _pair_columns(rows, others)
    if order is None:
        return False
    others = [[row[index] for index in order] for row in others]
    if not SORT_WORDS.search(question):
        rows, others = sorted(rows, key=_row_key), sorted(others, key=_row_key)
    return all(_same(a, b) for row, other in zip(rows, others) for a, b in zip(row, other))


def _pair_columns(rows: list, others: list) -> list[int] | None:
    """For each column in rows, the column in others that holds the same values."""
    unused = {index: sorted(column, key=_key) for index, column in enumerate(zip(*others))}
    order = []
    for column in zip(*rows):
        values = sorted(column, key=_key)
        match = next((i for i, other in unused.items() if all(map(_same, values, other))), None)
        if match is None:
            return None
        order.append(match)
        del unused[match]
    return order


def _normalise(value):
    if isinstance(value, (bool, int, float)):
        return float(value)
    if isinstance(value, bytes):
        value = value.decode("utf-8", "ignore")
    if isinstance(value, str):
        value = value.strip().removesuffix(" 00:00:00")
        # SQLite often stores numbers as text. Keep codes such as "007" as text.
        if re.fullmatch(r"-?(0|[1-9]\d{0,14})(\.\d+)?", value):
            return float(value)
    return value


def _same(a, b) -> bool:
    if isinstance(a, float) and isinstance(b, float):
        if math.isclose(a, b, rel_tol=1e-6, abs_tol=1e-9):
            return True
        # One side may be rounded: 12.35 matches 12.3456
        decimals = min(_decimals(a), _decimals(b))
        return decimals >= 2 and abs(a - b) <= 0.5 * 10**-decimals + 1e-9
    return a == b


def _decimals(number: float) -> int:
    return len(f"{number:.10f}".rstrip("0").split(".")[1])


def _key(value):
    if value is None:
        return (0, 0.0, "")
    return (1, value, "") if isinstance(value, float) else (2, 0.0, value)


def _row_key(row):
    # Text first, so tiny differences between numbers don't change the order.
    text = [_key(value) for value in row if not isinstance(value, float)]
    return text, [value for value in row if isinstance(value, float)]


def find_warnings(result: ExecutionResult, sql: str, db_path: str) -> list[str]:
    if result.error:
        return [f"The query failed: {result.error}"]
    warnings = []
    if not result.rows:
        warnings.append("The result is empty.")
    elif all(value is None for row in result.rows for value in row):
        warnings.append("The result contains only NULL.")
    elif len(set(result.rows)) < len(result.rows):
        warnings.append(f"{len(result.rows) - len(set(result.rows))} of {len(result.rows)} rows are duplicates.")
    return warnings + _missing_values(sql, db_path)


def _missing_values(sql: str, db_path: str) -> list[str]:
    """Filters such as country = 'Sweeden' whose value never occurs in the column."""
    try:
        query = sqlglot.parse_one(sql, read="sqlite")
    except sqlglot.errors.SqlglotError:
        return []
    warnings = []
    connection = connect(db_path)
    try:
        real = {row[0].lower(): row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        columns = {name: {row[1].lower() for row in connection.execute(f"PRAGMA table_info({_quote(name)})")}
                   for name in real.values()}
        for column, value in _text_filters(query):
            sources = _tables_in_scope(column, real)
            owners = [name for alias, name in sources
                      if (not column.table or alias == column.table.lower()) and column.name.lower() in columns.get(name, ())]
            if len(owners) != 1:
                continue  # a subquery's column, or unclear which table it belongs to
            found = connection.execute(
                f"SELECT 1 FROM {_quote(owners[0])} WHERE {_quote(column.name)} = ? LIMIT 1", (value,)).fetchone()
            warning = f"The filter value {value!r} does not occur in {owners[0]}.{column.name}."
            if not found and warning not in warnings:
                warnings.append(warning)
    finally:
        connection.close()
    return warnings


def _text_filters(query):
    for node in query.find_all(exp.EQ, exp.In):
        if isinstance(node, exp.In):
            pairs = [(node.this, item) for item in node.expressions]
        else:
            pairs = [(node.left, node.right), (node.right, node.left)]
        for column, literal in pairs:
            if isinstance(column, exp.Column) and isinstance(literal, exp.Literal) and literal.is_string:
                yield column, literal.this


def _tables_in_scope(column, real) -> list[tuple[str, str | None]]:
    """(alias, table) for the nearest SELECT around the column. None for a subquery."""
    select = column.find_ancestor(exp.Select)
    if select is None:
        return []
    ctes = {cte.alias.lower() for cte in select.root().find_all(exp.CTE)}
    joined = [select.args.get("from_") or select.args.get("from"), *(select.args.get("joins") or [])]
    sources = []
    for source in joined:
        table = source.this if source else None
        if isinstance(table, exp.Table):
            name = table.name.lower()
            sources.append((table.alias_or_name.lower(), None if name in ctes else real.get(name)))
    return sources


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'
