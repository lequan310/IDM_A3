"""Graph nodes. Each reads the state and returns only the fields it changes."""

import json
import re
from pathlib import Path

from src.mac_sql_langgraph import prompts
from src.mac_sql_langgraph.database import execute_sql
from src.mac_sql_langgraph.llm import ask
from src.mac_sql_langgraph.models import ExecutionResult, FixRequest, SqlAttempt, State
from src.mac_sql_langgraph.schema import describe, load_tables, needs_pruning

MAX_EXECUTION_FIXES = 3


def selector(state: State) -> dict:
    """Cut the schema down to what the question needs. Small schemas are kept whole."""
    tables = load_tables(state["db_path"])
    full_schema = describe(tables, {})
    if not needs_pruning(tables):
        return dict(full_schema)
    reply, call = ask("selector", prompts.SELECTOR.format(
        db_id=Path(state["db_path"]).stem,
        query=state["question"],
        evidence=state["evidence"],
        desc_str=full_schema["schema_text"],
        fk_str=full_schema["foreign_keys"],
    ))
    return {**describe(tables, parse_selection(reply)), "llm_calls": [call]}


def decomposer(state: State) -> dict:
    """Split the question into sub-questions and write the SQL."""
    reply, call = ask("decomposer", prompts.DECOMPOSER.format(
        query=state["question"],
        evidence=state["evidence"],
        desc_str=state["schema_text"],
        fk_str=state["foreign_keys"],
    ))
    sql = parse_sql(reply) or ""
    return {
        "sql": sql,
        "sql_attempts": [SqlAttempt(sql=sql, source="decomposer")],
        "llm_calls": [call],
    }


def run_sql(state: State) -> dict:
    """Run the current SQL and ask for a fix if it failed and fixes remain."""
    result = execute_sql(state["db_path"], state["sql"])
    problem = find_problem(result)
    can_fix = state["execution_fixes"] < MAX_EXECUTION_FIXES
    return {
        "sql_result": result,
        "fix_request": FixRequest(source="execution", problem=problem) if problem and can_fix else None,
    }


def refiner(state: State) -> dict:
    """Rewrite the SQL to solve the problem in the fix request."""
    request = state["fix_request"]
    reply, call = ask("refiner", prompts.REFINER.format(
        query=state["question"],
        evidence=state["evidence"],
        desc_str=state["schema_text"],
        fk_str=state["foreign_keys"],
        sql=state["sql"],
        sqlite_error=request.problem,
        exception_class="",  # already part of the problem text
    ))
    sql = parse_sql(reply) or state["sql"]
    return {
        "sql": sql,
        "fix_request": None,
        f"{request.source}_fixes": 1,  # added to the running count
        "sql_attempts": [SqlAttempt(sql=sql, source=f"{request.source}_fix")],
        "llm_calls": [call],
    }


def find_problem(result: ExecutionResult) -> str | None:
    """MAC-SQL's rules for when SQL needs fixing."""
    if result.timed_out:  # MAC-SQL keeps SQL that times out
        return None
    if result.error:
        return result.error
    if not result.rows:
        return "no data selected"
    if any(value is None for row in result.rows[:5] for value in row):
        return "exist None value, you can add `NOT NULL` in SQL"
    return None


def parse_sql(reply: str) -> str | None:
    """The last SQL block, because the Decomposer answers sub-questions first."""
    blocks = re.findall(r"```sql(?:ite)?\s(.*?)```", reply, re.DOTALL | re.IGNORECASE)
    return blocks[-1].strip() if blocks else None


def parse_selection(reply: str) -> dict:
    """The Selector's choice per table. An unusable reply keeps the whole schema."""
    block = re.search(r"```json(.*?)```", reply, re.DOTALL)
    try:
        selection = json.loads(block.group(1)) if block else {}
    except json.JSONDecodeError:
        return {}
    if not isinstance(selection, dict):
        return {}
    valid = all(isinstance(choice, list) or choice in ("keep_all", "drop_all") for choice in selection.values())
    return selection if valid else {}
