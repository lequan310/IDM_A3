"""Run versions of the workflow on BIRD questions and score them.

    uv run python scripts/evaluate.py run2 baseline tester_only full

Each finished question is saved to results/<run>/<version>.jsonl straight away. Running
the command again continues where it stopped, so use a new run name after changing the code.

LLM replies are saved in results/llm_cache.sqlite. Versions that send the same prompt get
the same reply, so they start from the same SQL and Python. The seconds are therefore only
meaningful for new replies. Use another --cache to measure random variation.
"""

import argparse
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from langchain_core.globals import set_llm_cache  # noqa: E402

from scripts.llm_cache import ReplyCache  # noqa: E402
from src.improved.checks import results_match  # noqa: E402
from src.improved.graph import build_full, build_tester_only  # noqa: E402
from src.mac_sql_langgraph.database import execute_sql  # noqa: E402
from src.mac_sql_langgraph.graph import build_baseline  # noqa: E402
from src.mac_sql_langgraph.models import ExecutionResult  # noqa: E402

BIRD = ROOT / "data/bird_mini_dev"
VERSIONS = {"baseline": build_baseline, "tester_only": build_tester_only, "full": build_full}
ATTEMPTS = 3


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("run", help="name of the results folder")
    parser.add_argument("versions", nargs="+", choices=VERSIONS)
    parser.add_argument("--questions", type=Path, default=ROOT / "splits/bird_tuning.json")
    parser.add_argument("--cache", type=Path, default=ROOT / "results/llm_cache.sqlite")
    parser.add_argument("--concurrency", type=int, default=8)
    args = parser.parse_args()

    folder = ROOT / "results" / args.run
    folder.mkdir(parents=True, exist_ok=True)
    set_llm_cache(ReplyCache(args.cache))
    wanted = set(json.loads(args.questions.read_text(encoding="utf-8")))
    rows = map(json.loads, (BIRD / "annotations/mini_dev_sqlite.jsonl").open(encoding="utf-8"))
    questions = [row for row in rows if row["question_id"] in wanted]
    graphs = {version: VERSIONS[version]() for version in args.versions}
    files = {version: folder / f"{version}.jsonl" for version in args.versions}
    done = {(version, row["question_id"]) for version, path in files.items() if path.exists()
            for row in map(json.loads, path.open(encoding="utf-8"))}
    failed, lock = [], threading.Lock()

    def run_all_versions(question: dict) -> str:
        # One after the other, so later versions can reuse the earlier replies.
        outcomes = []
        for version in args.versions:
            if (version, question["question_id"]) in done:
                continue
            try:
                record = run_question(graphs[version], version, question)
            except Exception as error:  # not saved, so the next run tries it again
                failed.append((version, question["question_id"]))
                outcomes.append(f"{version} FAILED {type(error).__name__}: {str(error)[:200]}")
                continue
            with lock, files[version].open("a", encoding="utf-8") as file:
                file.write(json.dumps(record, ensure_ascii=False) + "\n")
            outcomes.append(f"{version} {'correct' if record['exact'] else 'wrong'}")
        return f"{question['question_id']}: {', '.join(outcomes) or 'already done'}"

    with ThreadPoolExecutor(args.concurrency) as pool:
        jobs = [pool.submit(run_all_versions, question) for question in questions]
        for count, job in enumerate(as_completed(jobs), 1):
            print(f"[{count}/{len(jobs)}] {job.result()}", flush=True)
    if failed:
        raise SystemExit(f"{len(failed)} results are missing: {sorted(failed)}. Run the command again.")


def run_question(graph, version: str, question: dict) -> dict:
    db_path = str(BIRD / f"MINIDEV/dev_databases/{question['db_id']}/{question['db_id']}.sqlite")
    # The gold SQL is not passed in. It is only used below, for scoring.
    inputs = {
        "question_id": f"bird{question['question_id']}",
        "db_path": db_path,
        "question": question["question"],
        "evidence": question["evidence"],
    }
    config = {"run_name": inputs["question_id"], "tags": [version, "tuning"]}
    for attempt in range(1, ATTEMPTS + 1):
        try:
            started = time.time()
            state = graph.invoke(inputs, config)
            break
        except Exception:
            if attempt == ATTEMPTS:
                raise
            time.sleep(5 * attempt)

    seconds = time.time() - started
    gold = execute_sql(db_path, question["SQL"], timeout=300)
    if gold.error:
        raise RuntimeError(f"The gold SQL failed: {gold.error}")
    attempts = [attempt.model_dump() for attempt in state["sql_attempts"]]
    record = {
        "question_id": question["question_id"],
        "db_id": question["db_id"],
        "difficulty": question["difficulty"],
        "question": question["question"],
        "evidence": question["evidence"],
        "gold_sql": question["SQL"],
        "gold_result": shorten(gold),
        "sql": state["sql"],
        "sql_result": shorten(state["sql_result"]),
        "exact": is_exact(state["sql_result"], gold),
        "rounded": is_exact(state["sql_result"], gold, rounded=True),
        "sql_attempts": attempts,
        "llm_calls": [call.model_dump() for call in state["llm_calls"]],
        "seconds": round(seconds, 1),
    }
    if version != "baseline":
        # The last SQL before the first review is what MAC-SQL alone would have answered.
        reviewed = next((i for i, attempt in enumerate(attempts) if attempt["source"] == "review_fix"), len(attempts))
        before = execute_sql(db_path, attempts[reviewed - 1]["sql"])
        record |= {
            "exact_before_review": is_exact(before, gold),
            "rounded_before_review": is_exact(before, gold, rounded=True),
            "python_code": state["python_code"],
            "python_attempts": [attempt.model_dump() for attempt in state["python_attempts"]],
            "python_result": shorten(state["python_result"]),
            "python_correct": results_match(gold, state["python_result"], question["question"]),
            "results_match": state["results_match"],  # after the last fix
            "warnings": state["warnings"],
            "reviews": [review.model_dump() for review in state["reviews"]],
        }
    return record


def is_exact(result: ExecutionResult, gold: ExecutionResult, rounded: bool = False) -> bool:
    """BIRD's rule: the same set of rows, with the columns in the same order.

    rounded also accepts differences after the 9th digit of a decimal number.
    """
    if result.error:
        return False
    if not rounded:
        return set(result.rows) == set(gold.rows)
    clean = lambda rows: {tuple(float(f"{v:.9g}") if isinstance(v, float) else v for v in row) for row in rows}
    return clean(result.rows) == clean(gold.rows)


def shorten(result: ExecutionResult) -> dict:
    rows = [[v if isinstance(v, (int, float, type(None))) else str(v)[:200] for v in row] for row in result.rows[:20]]
    return {"columns": result.columns, "rows": rows, "row_count": len(result.rows), "error": result.error}


if __name__ == "__main__":
    main()
