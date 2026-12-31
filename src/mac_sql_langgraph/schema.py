"""Describe a database for the prompts, in the same format as MAC-SQL.

Ported from the Selector class in MAC-SQL/core/agents.py.
"""

import json
import re
from collections import defaultdict
from functools import cache
from pathlib import Path
from threading import Lock

from pydantic import BaseModel

from src.mac_sql_langgraph.database import connect
from src.mac_sql_langgraph.models import SchemaInfo

NUMERIC_TYPES = {"INTEGER", "REAL", "NUMERIC", "FLOAT", "INT"}
TEXT_TYPES = {"TEXT", "VARCHAR"}
MIN_COLUMNS = 6  # larger tables keep at least this many columns


class Column(BaseModel):
    name: str
    description: str
    is_key: bool = False
    examples: str = ""


class Table(BaseModel):
    name: str
    columns: list[Column]
    primary_keys: list[str] = []
    foreign_keys: list[tuple[str, str, str]] = []  # (column, other table, other column)


_locks = defaultdict(Lock)


def load_tables(db_path: str) -> list[Table]:
    # Questions run in threads. The lock stops them all loading the same database at once.
    with _locks[db_path]:
        return _load_tables(db_path)


@cache
def _load_tables(db_path: str) -> list[Table]:
    # BIRD ships readable column names and keys; Spider2 has only the database itself.
    bird_metadata = Path(db_path).parents[2] / "dev_tables.json"
    connection = connect(db_path)
    try:
        if bird_metadata.exists():
            tables = _tables_from_bird(bird_metadata, Path(db_path).stem)
        else:
            tables = _tables_from_sqlite(connection)
        for table in tables:
            _add_examples(connection, table)
    finally:
        connection.close()
    return tables


def _tables_from_bird(metadata_path: Path, db_id: str) -> list[Table]:
    databases = json.loads(metadata_path.read_text(encoding="utf-8"))
    database = next(item for item in databases if item["db_id"] == db_id)
    names = database["column_names_original"]
    tables = [Table(name=name, columns=[]) for name in database["table_names_original"]]

    primary = set()
    for key in database["primary_keys"]:
        primary.update(key if isinstance(key, list) else [key])
    keys = primary | {index for pair in database["foreign_keys"] for index in pair}

    for index, (table_index, name) in enumerate(names):
        if table_index < 0:  # the "*" entry
            continue
        description = database["column_names"][index][1].replace("_", " ")
        table = tables[table_index]
        table.columns.append(Column(name=name, description=description, is_key=index in keys))
        if index in primary:
            table.primary_keys.append(name)
    for source, target in database["foreign_keys"]:
        source_table, source_column = names[source]
        target_table, target_column = names[target]
        tables[source_table].foreign_keys.append((source_column, tables[target_table].name, target_column))
    return tables


def _tables_from_sqlite(connection) -> list[Table]:
    names = [row[0] for row in connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")]
    tables = {}
    for name in names:
        info = connection.execute(f"PRAGMA table_info({_quote(name)})").fetchall()
        tables[name.lower()] = Table(
            name=name,
            columns=[Column(name=row[1], description=row[1].replace("_", " "), is_key=bool(row[5])) for row in info],
            primary_keys=[row[1] for row in info if row[5]],
        )
    for table in tables.values():
        for row in connection.execute(f"PRAGMA foreign_key_list({_quote(table.name)})").fetchall():
            target = tables.get(row[2].lower())
            if target is None:
                continue
            # SQLite leaves the target column empty when it is the primary key.
            target_column = row[4] or (target.primary_keys[0] if target.primary_keys else None)
            if target_column is None:
                continue
            table.foreign_keys.append((row[3], target.name, target_column))
            for owner, column_name in ((table, row[3]), (target, target_column)):
                for column in owner.columns:
                    if column.name.lower() == column_name.lower():
                        column.is_key = True
    return list(tables.values())


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _add_examples(connection, table: Table) -> None:
    types = {row[1]: row[2] for row in connection.execute(f"PRAGMA table_info({_quote(table.name)})")}
    for column in table.columns:
        skipped = column.is_key or column.name.lower().endswith(("id", "email", "url"))
        if skipped or column.name not in types:
            continue
        name = _quote(column.name)
        if _has_no_examples(connection, name, _quote(table.name), types[column.name]):
            continue
        rows = connection.execute(
            f"SELECT {name} FROM {_quote(table.name)} GROUP BY {name} ORDER BY COUNT(*) DESC")
        column.examples = _format_examples([row[0] for row in rows], types[column.name])


def _has_no_examples(connection, column: str, table: str, column_type: str) -> bool:
    """Quickly rule out columns _format_examples would drop, as grouping them is slow."""
    if column_type in NUMERIC_TYPES:
        return len(connection.execute(f"SELECT DISTINCT {column} FROM {table} LIMIT 11").fetchall()) > 10
    if column_type in TEXT_TYPES:
        long_text = f"SELECT 1 FROM {table} WHERE length({column}) > 50 AND trim({column}) <> '' LIMIT 1"
        return connection.execute(long_text).fetchone() is not None
    return False


def _format_examples(values: list, column_type: str) -> str:
    """Up to six common values, or nothing when they would not help the LLM."""
    if len(values) > 10 and column_type in NUMERIC_TYPES:
        return ""
    found = [value for value in values if value is not None and str(value).strip()]
    if not found:
        return ""
    if column_type in TEXT_TYPES:
        for value in found:
            if isinstance(value, str) and (
                "http://" in value or "https://" in value or re.match(r"^[\w.-]+@[\w.-]+\.\w+$", value)
            ):
                return ""
        if max(len(str(value)) for value in found) > 50:
            return ""
    examples = found[:6]
    if all(isinstance(value, str) and re.match(r"^\d{4}-\d{2}-\d{2}$", value.split()[0]) for value in examples):
        examples = examples[:1]  # one date is enough to show the format
    if None in values:
        examples.insert(0, None)
    return str(examples)


def needs_pruning(tables: list[Table]) -> bool:
    total = sum(len(table.columns) for table in tables)
    return total // len(tables) > 6 or total > 30


def describe(tables: list[Table], selection: dict[str, str | list[str]]) -> SchemaInfo:
    """Build the prompt text. Tables missing from the selection are kept whole."""
    blocks, links, selected = [], [], {}
    for table in tables:
        columns = _select_columns(table, selection.get(table.name, "keep_all"))
        selected[table.name] = [column.name for column in columns]
        lines = []
        for column in columns:
            examples = f" Value examples: {column.examples}." if column.examples else ""
            lines.append(f"  ({column.name}, {column.description.strip()}.{examples}),")
        blocks.append(f"# Table: {table.name}\n[\n" + "\n".join(lines).strip(",") + "\n]")
        for column_name, other_table, other_column in table.foreign_keys:
            link = f"{table.name}.`{column_name}` = {other_table}.`{other_column}`"
            if link not in links:
                links.append(link)
    # The links name columns the selection may have dropped. pandas needs them for joins.
    for table in tables:
        for column_name, other_table, other_column in table.foreign_keys:
            for name, column in ((table.name, column_name), (other_table, other_column)):
                if column not in selected[name]:
                    selected[name].append(column)
    return {
        "schema_text": "\n".join(blocks),
        "foreign_keys": "\n".join(links),
        "selected_columns": selected,
    }


def _select_columns(table: Table, choice: str | list[str]) -> list[Column]:
    if choice == "keep_all":
        return table.columns
    if choice == "drop_all":
        return table.columns[:MIN_COLUMNS]
    keys = set(table.primary_keys) | {column for column, _, _ in table.foreign_keys}
    chosen = [column for column in table.columns if column.name in keys or column.name in choice]
    if len(table.columns) <= MIN_COLUMNS:
        return chosen
    for column in table.columns:
        if len(chosen) >= MIN_COLUMNS:
            break
        if column not in chosen:
            chosen.append(column)
    return chosen
