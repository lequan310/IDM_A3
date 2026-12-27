"""What the improved workflow adds to the baseline's state."""

import operator
from typing import Annotated, Literal

from src.mac_sql_langgraph.models import (
    ExecutionResult,
    QuestionInput,
    Record,
    SchemaInfo,
    State,
)


class Review(Record):
    """The Reviewer's decision, after A/B labels are mapped back."""

    verdict: Literal["sql_wrong", "python_wrong", "unclear"]
    explanation: str


class TesterInput(QuestionInput, SchemaInfo):
    """All the Tester receives. It must not see the SQL or its result."""


class ImprovedState(State, total=False):
    # The Tester's independent answer: written once, reused after every fix
    python_code: str
    python_result: ExecutionResult

    # Checks on the current SQL
    warnings: list[str]
    results_match: bool | None  # None if the Python gave no usable result
    review: Review | None
    review_fixes: Annotated[int, operator.add]
