"""The data that moves between nodes in the graph.

Gold SQL, expected results and difficulty are left out on purpose: agents must
never see them. The evaluation code looks them up by question_id.
"""

import operator
from typing import Annotated, Literal, TypedDict

from pydantic import BaseModel, ConfigDict


class Record(BaseModel):
    """Base for values stored in the state. Frozen: nodes replace, never edit."""

    model_config = ConfigDict(frozen=True)


class ExecutionResult(Record):
    """What came back from running a query."""

    columns: list[str] = []
    rows: list[tuple] = []
    error: str | None = None
    timed_out: bool = False


class FixRequest(Record):
    """Why the Refiner is being called, and what it should fix.

    The baseline only uses "execution". The improved workflow adds "review".
    """

    source: Literal["execution", "review"]
    problem: str


class SqlAttempt(Record):
    """One version of the SQL and which step wrote it."""

    sql: str
    source: Literal["decomposer", "execution_fix", "review_fix"]


class LLMCall(Record):
    agent: str
    input_tokens: int
    output_tokens: int


class QuestionInput(TypedDict):
    """Set once at the start and never changed."""

    question_id: str
    db_path: str
    question: str
    evidence: str


class SchemaInfo(TypedDict):
    """Written by the Selector."""

    schema_text: str
    foreign_keys: str
    selected_columns: dict[str, list[str]]  # table -> columns, for loading into pandas


class State(QuestionInput, SchemaInfo, total=False):
    # Written by the Decomposer, replaced by the Refiner
    sql: str
    sql_result: ExecutionResult
    fix_request: FixRequest | None  # None means there is nothing to fix

    # Nodes return only what is new and LangGraph adds it to the total
    execution_fixes: Annotated[int, operator.add]
    sql_attempts: Annotated[list[SqlAttempt], operator.add]
    llm_calls: Annotated[list[LLMCall], operator.add]
