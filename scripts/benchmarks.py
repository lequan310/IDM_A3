"""The two datasets: how to load the questions and how to score an answer."""

import io
import json
import math
from pathlib import Path

import pandas as pd
from pydantic import BaseModel

from src.mac_sql_langgraph.database import execute_sql
from src.mac_sql_langgraph.models import ExecutionResult

ROOT = Path(__file__).resolve().parent.parent


class Question(BaseModel):
    id: int | str
    db_id: str
    db_path: str
    question: str
    evidence: str
    gold_sql: str | None = None
    difficulty: str | None = None


class Bird:
    """BIRD Mini-Dev. An answer is right if it returns the same set of rows as the gold SQL."""

    folder = ROOT / "data/bird_mini_dev"
    default_questions = ROOT / "splits/bird_tuning.json"
    time_limit = 30  # as in BIRD's own scoring

    def questions(self) -> list[Question]:
        lines = (self.folder / "annotations/mini_dev_sqlite.jsonl").open(encoding="utf-8")
        return [
            Question(
                id=row["question_id"],
                db_id=row["db_id"],
                db_path=str(self.folder / f"MINIDEV/dev_databases/{row['db_id']}/{row['db_id']}.sqlite"),
                question=row["question"],
                evidence=row["evidence"],
                gold_sql=row["SQL"],
                difficulty=row["difficulty"],
            )
            for row in map(json.loads, lines)
        ]

    def gold(self, question: Question) -> ExecutionResult:
        gold = execute_sql(question.db_path, question.gold_sql, timeout=300)
        if gold.error:
            raise RuntimeError(f"The gold SQL failed: {gold.error}")
        return gold

    def is_correct(self, result: ExecutionResult, gold: ExecutionResult, rounded: bool = False) -> bool:
        """rounded also accepts differences after the 9th digit of a decimal number."""
        if result.error:
            return False
        if not rounded:
            return set(result.rows) == set(gold.rows)
        return _rounded_rows(result) == _rounded_rows(gold)


class Spider2Gold(BaseModel):
    answers: list[Path]  # matching any one of them is enough
    condition_cols: list
    ignore_order: bool


class Spider2:
    """The SQLite questions of Spider 2.0-Lite, scored with the official rules."""

    folder = ROOT / "data/spider2_lite"
    default_questions = ROOT / "splits/spider2_pilot.json"
    time_limit = 120  # the official scoring has none for SQLite

    def questions(self) -> list[Question]:
        lines = (self.folder / "spider2-lite.jsonl").open(encoding="utf-8")
        rows = [row for row in map(json.loads, lines) if row["instance_id"].startswith("local")]
        return [
            Question(
                id=row["instance_id"],
                db_id=row["db"],
                db_path=str(self.folder / f"databases/{row['db']}.sqlite"),
                question=row["question"],
                evidence=self._document(row["external_knowledge"]),
            )
            for row in rows
        ]

    def _document(self, name: str | None) -> str:
        """Some questions come with a document that defines terms or formulas."""
        return (self.folder / "resource/documents" / name).read_text(encoding="utf-8") if name else ""

    def gold(self, question: Question) -> Spider2Gold:
        folder = self.folder / "evaluation_suite/gold"
        single = folder / f"exec_result/{question.id}.csv"
        answers = [single] if single.exists() else sorted((folder / "exec_result").glob(f"{question.id}_[a-z].csv"))
        if not answers:
            raise RuntimeError(f"No gold result for {question.id}")
        rules = next(row for row in map(json.loads, (folder / "spider2lite_eval.jsonl").open(encoding="utf-8"))
                     if row["instance_id"] == question.id)
        return Spider2Gold(answers=answers, condition_cols=rules["condition_cols"], ignore_order=rules["ignore_order"])

    def is_correct(self, result: ExecutionResult, gold: Spider2Gold, rounded: bool = False) -> bool:
        """rounded makes no difference, because the official rules already allow 0.01."""
        if result.error:
            return False
        # The official script saves the result as CSV first, which changes some types.
        text = pd.DataFrame(result.rows, columns=result.columns).to_csv(index=False)
        predicted = pd.read_csv(io.StringIO(text))
        answers = [pd.read_csv(path) for path in gold.answers]
        if "_" not in gold.answers[0].stem:  # a single answer, without _a
            return _matches(predicted, answers[0], gold.condition_cols, gold.ignore_order)
        columns = gold.condition_cols
        if columns in ([], [[]], [None]):
            columns = [[]] * len(answers)
        elif len(answers) > 1 and not all(isinstance(item, list) for item in columns):
            columns = [columns] * len(answers)
        # With one answer named _a and a plain list such as [1, 2], the official script uses only
        # the first number, and 0 means all columns. We copy this to get the same scores.
        columns = [[item] if isinstance(item, int) and item else item or [] for item in columns]
        return any(_matches(predicted, answer, columns[i], gold.ignore_order) for i, answer in enumerate(answers))


BENCHMARKS = {"bird": Bird, "spider2": Spider2}


def _rounded_rows(result: ExecutionResult) -> set[tuple]:
    return {tuple(float(f"{v:.9g}") if isinstance(v, float) else v for v in row) for row in result.rows}


def _matches(predicted: pd.DataFrame, gold: pd.DataFrame, condition_cols: list, ignore_order: bool) -> bool:
    """Every required gold column must appear in the prediction. Extra columns are fine.

    Same behaviour as compare_pandas_table in Spider2's evaluation_suite/evaluate.py, including
    that each column is checked on its own and that NULL equals 0.
    """
    if condition_cols:
        gold = gold.iloc[:, condition_cols]
    predicted_columns = predicted.transpose().values.tolist()
    return all(
        any(_same_column(column, other, ignore_order) for other in predicted_columns)
        for column in gold.transpose().values.tolist()
    )


def _same_column(first: list, second: list, ignore_order: bool) -> bool:
    if len(first) != len(second):
        return False
    first = [0 if pd.isna(value) else value for value in first]
    second = [0 if pd.isna(value) else value for value in second]
    if ignore_order:
        first, second = sorted(first, key=_sort_key), sorted(second, key=_sort_key)
    for a, b in zip(first, second):
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            if not math.isclose(float(a), float(b), abs_tol=0.01):
                return False
        elif a != b:
            return False
    return True


def _sort_key(value) -> tuple:
    return str(value), isinstance(value, (int, float))
