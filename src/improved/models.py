"""What the improved workflow adds to the baseline's state."""

import operator
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from src.mac_sql_langgraph.models import (
    ExecutionResult,
    QuestionInput,
    Record,
    SchemaInfo,
    State,
)


class Review(Record):
    """The Reviewer's decision, after A/B labels are mapped back."""

    reasoning: str
    verdict: Literal["sql_wrong", "python_wrong", "unclear"]


class PythonAttempt(Record):
    """One version of the Tester's code. The last one gives the answer."""

    code: str
    error: str | None


class ReviewerReply(BaseModel):
    """What the LLM returns. The reasoning comes first so it thinks before deciding."""

    reasoning: str = Field(description="Check each solution against the question, in at most 150 words.")
    wrong_solution: Literal["A", "B", "both", "unclear"]
    error: str = Field(description="The specific mistake and how to correct it. Empty if unclear.")


class TesterInput(QuestionInput, SchemaInfo):
    """All the Tester receives. It must not see the SQL or its result."""


class ImprovedState(State, total=False):
    # The Tester's independent answer: written once, reused after every fix
    python_code: str
    python_result: ExecutionResult
    python_attempts: list[PythonAttempt]

    # Checks on the current SQL
    warnings: list[str]
    results_match: bool | None  # None if the Python gave no usable result
    reviews: Annotated[list[Review], operator.add]
    review_fixes: Annotated[int, operator.add]
