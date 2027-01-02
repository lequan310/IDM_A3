"""The nodes we add to MAC-SQL. The Selector, Decomposer and Run SQL are reused."""

import random
import re

from src.improved import prompts
from src.improved.checks import find_warnings, results_match
from src.improved.models import ImprovedState, PythonAttempt, Review, ReviewerReply, TesterInput
from src.improved.sandbox import run_python
from src.mac_sql_langgraph import nodes as baseline
from src.mac_sql_langgraph.llm import ask, ask_structured
from src.mac_sql_langgraph.models import ExecutionResult, FixRequest, SqlAttempt

PREVIEW_ROWS = 10
TESTER_RETRIES = 2


def tester(state: TesterInput) -> dict:
    """Answer the question in Python, without seeing the SQL. Retries if the code crashes."""
    first_prompt = prompts.TESTER.format(**_question_fields(state))
    prompt, calls, attempts = first_prompt, [], []
    for _ in range(1 + TESTER_RETRIES):
        reply, call = ask("tester", prompt, max_tokens=4096)
        calls.append(call)
        code = parse_python(reply)
        if code:
            result = run_python(code, state["db_path"], state["selected_columns"])
        else:
            result = ExecutionResult(error="The reply had no ```python block.")
        attempts.append(PythonAttempt(code=code, error=result.error))
        if not result.error:
            break
        prompt = prompts.TESTER_RETRY.format(first_prompt=first_prompt, code=code, error=result.error)
    return {"python_code": code, "python_result": result, "python_attempts": attempts, "llm_calls": calls}


def checks(state: ImprovedState) -> dict:
    """Compare the two answers and look for warning signs in the SQL."""
    python_result = state["python_result"]
    match = None if python_result.error else results_match(state["sql_result"], python_result, state["question"])
    return {
        "results_match": match,
        "warnings": find_warnings(state["sql_result"], state["sql"], state["db_path"]),
    }


def reviewer(state: ImprovedState) -> dict:
    """Decide which answer is wrong. The SQL is kept unless a specific error is named."""
    sql_result = preview(state["sql_result"])
    if state["warnings"]:
        sql_result += "\nWarnings:\n" + "\n".join(f"- {warning}" for warning in state["warnings"])
    solutions = [
        ("sql", state["sql"], sql_result),
        ("python", state["python_code"], preview(state["python_result"])),
    ]
    # Shuffled so the order says nothing, but the same on every run of a question.
    random.Random(f"{state['question_id']}-{state['review_fixes']}").shuffle(solutions)
    labels = {language: label for label, (language, _, _) in zip("AB", solutions)}

    reply, call = ask_structured("reviewer", prompts.REVIEWER.format(
        **_question_fields(state),
        solutions="\n".join(
            prompts.SOLUTION.format(label=labels[language], language=language, code=code, result=result)
            for language, code, result in solutions
        ),
    ), ReviewerReply)

    verdict, request = "unclear", None
    if reply and reply.wrong_solution in (labels["sql"], "both") and reply.error.strip():
        verdict = "sql_wrong"
        problem = reply.error.strip()
        if reply.wrong_solution != "both" and not state["python_result"].error:
            problem += "\n\n" + prompts.CORRECT_PYTHON.format(
                code=state["python_code"], result=preview(state["python_result"]))
        request = FixRequest(source="review", problem=problem)
    elif reply and reply.wrong_solution == labels["python"]:
        verdict = "python_wrong"
    reasoning = reply.reasoning if reply else "The reply could not be read."
    return {
        "reviews": [Review(reasoning=reasoning, verdict=verdict)],
        "fix_request": request,
        "llm_calls": [call],
    }


def trust_python(state: ImprovedState) -> dict:
    """Takes the Reviewer's place in the tester-only version. No LLM call."""
    return {"fix_request": FixRequest(source="review", problem=prompts.PYTHON_DISAGREES.format(
        code=state["python_code"],
        result=preview(state["python_result"]),
    ))}


def refiner(state: ImprovedState) -> dict:
    """Fix failed SQL the way MAC-SQL does, and wrong SQL from the Reviewer's feedback."""
    request = state["fix_request"]
    if request.source == "execution":
        return baseline.refiner(state)
    reply, call = ask("refiner", prompts.REVIEW_FIX.format(
        **_question_fields(state),
        sql=state["sql"],
        result=preview(state["sql_result"]),
        problem=request.problem,
    ))
    sql = baseline.parse_sql(reply) or state["sql"]
    return {
        "sql": sql,
        "fix_request": None,
        "review_fixes": 1,  # added to the running count
        "sql_attempts": [SqlAttempt(sql=sql, source="review_fix")],
        "llm_calls": [call],
    }


def _question_fields(state) -> dict:
    return {
        "schema": state["schema_text"],
        "foreign_keys": state["foreign_keys"],
        "question": state["question"],
        "evidence": state["evidence"],
    }


def parse_python(reply: str) -> str:
    blocks = re.findall(r"```python\s(.*?)```", reply, re.DOTALL | re.IGNORECASE)
    return blocks[-1].strip() if blocks else ""


def preview(result: ExecutionResult) -> str:
    """The first rows of a result, short enough for a prompt."""
    if result.error:
        return f"Failed: {result.error}"
    lines = [" | ".join(result.columns)]
    for row in result.rows[:PREVIEW_ROWS]:
        lines.append(" | ".join("NULL" if value is None else str(value)[:100] for value in row))
    shown = min(len(result.rows), PREVIEW_ROWS)
    lines.append(f"({len(result.rows)} rows in total, {shown} shown)")
    return "\n".join(lines)
