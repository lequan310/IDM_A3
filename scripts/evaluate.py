"""Run versions of the workflow on BIRD or Spider 2 questions and score them.

    uv run python scripts/evaluate.py run2 baseline tester_only full
    uv run python scripts/evaluate.py pilot baseline full --dataset spider2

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

from langchain_core.globals import set_llm_cache

from scripts.benchmarks import BENCHMARKS, Question
from scripts.llm_cache import ReplyCache
from src.improved import context
from src.improved.checks import results_match
from src.improved.graph import build_full, build_tester_only
from src.mac_sql_langgraph import database
from src.mac_sql_langgraph.database import execute_sql
from src.mac_sql_langgraph.graph import build_baseline
from src.mac_sql_langgraph.models import ExecutionResult

VERSIONS = {
    "baseline": build_baseline,
    "tester_only": build_tester_only,
    "full": build_full,
}
ATTEMPTS = 3


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("run", help="name of the results folder")
    parser.add_argument("versions", nargs="+", choices=VERSIONS)
    parser.add_argument(
        "--describe-data",
        action="store_true",
        help="add our data description (MAC-SQL has none)",
    )
    parser.add_argument("--dataset", choices=BENCHMARKS, default="bird")
    parser.add_argument(
        "--questions",
        type=Path,
        help="JSON list of question IDs (default: BIRD tuning set or Spider 2 pilot set)",
    )
    parser.add_argument("--cache", type=Path, default=ROOT / "results/llm_cache.sqlite")
    parser.add_argument("--concurrency", type=int, default=8)
    args = parser.parse_args()

    folder = ROOT / "results" / args.run
    folder.mkdir(parents=True, exist_ok=True)
    set_llm_cache(ReplyCache(args.cache))
    benchmark = BENCHMARKS[args.dataset]()
    database.TIME_LIMIT = benchmark.time_limit
    path = args.questions or benchmark.default_questions
    wanted = set(json.loads(path.read_text(encoding="utf-8")))
    questions = [question for question in benchmark.questions() if question.id in wanted]
    if missing := wanted - {question.id for question in questions}:
        raise SystemExit(f"Not in {args.dataset}: {sorted(missing)}")
    options = {"selector": context.selector} if args.describe_data else {}
    graphs = {version: VERSIONS[version](**options) for version in args.versions}
    files = {version: folder / f"{version}.jsonl" for version in args.versions}
    done = {
        (version, row["question_id"])
        for version, path in files.items()
        if path.exists()
        for row in map(json.loads, path.open(encoding="utf-8"))
    }
    failed, lock = [], threading.Lock()

    def run_all_versions(question: Question) -> str:
        # One after the other, so later versions can reuse the earlier replies.
        outcomes = []
        for version in args.versions:
            if (version, question.id) in done:
                continue
            try:
                record = run_question(
                    graphs[version], version, benchmark, question, args.run
                )
            except Exception as error:  # not saved, so the next run tries it again
                failed.append((version, question.id))
                outcomes.append(
                    f"{version} FAILED {type(error).__name__}: {str(error)[:200]}"
                )
                continue
            with lock, files[version].open("a", encoding="utf-8") as file:
                file.write(json.dumps(record, ensure_ascii=False) + "\n")
            outcomes.append(f"{version} {'correct' if record['exact'] else 'wrong'}")
        return f"{question.id}: {', '.join(outcomes) or 'already done'}"

    with ThreadPoolExecutor(args.concurrency) as pool:
        jobs = [pool.submit(run_all_versions, question) for question in questions]
        for count, job in enumerate(as_completed(jobs), 1):
            print(f"[{count}/{len(jobs)}] {job.result()}", flush=True)
    if failed:
        raise SystemExit(
            f"{len(failed)} results are missing: {sorted(failed)}. Run the command again."
        )


def run_question(
    graph, version: str, benchmark, question: Question, run: str
) -> dict:
    # The gold answer is not passed in. It is only used below, for scoring.
    prefix = "bird" if isinstance(question.id, int) else ""
    inputs = {
        "question_id": f"{prefix}{question.id}",
        "db_path": question.db_path,
        "question": question.question,
        "evidence": question.evidence,
    }
    config = {"run_name": inputs["question_id"], "tags": [version, run]}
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
    gold = benchmark.gold(question)
    attempts = [attempt.model_dump() for attempt in state["sql_attempts"]]
    record = {
        "question_id": question.id,
        "db_id": question.db_id,
        "difficulty": question.difficulty,
        "question": question.question,
        "evidence": question.evidence,
        "gold_sql": question.gold_sql,
        "gold_result": shorten(gold) if isinstance(gold, ExecutionResult) else None,
        "sql": state["sql"],
        "sql_result": shorten(state["sql_result"]),
        "exact": benchmark.is_correct(state["sql_result"], gold),
        "rounded": benchmark.is_correct(state["sql_result"], gold, rounded=True),
        "sql_attempts": attempts,
        "llm_calls": [call.model_dump() for call in state["llm_calls"]],
        "seconds": round(seconds, 1),
    }
    if version != "baseline":
        # The last SQL before the first review is what MAC-SQL alone would have answered.
        reviewed = next(
            (
                i
                for i, attempt in enumerate(attempts)
                if attempt["source"] == "review_fix"
            ),
            len(attempts),
        )
        before = execute_sql(question.db_path, attempts[reviewed - 1]["sql"])
        record |= {
            "exact_before_review": benchmark.is_correct(before, gold),
            "rounded_before_review": benchmark.is_correct(before, gold, rounded=True),
            "python_code": state["python_code"],
            "python_attempts": [
                attempt.model_dump() for attempt in state["python_attempts"]
            ],
            "python_result": shorten(state["python_result"]),
            "python_correct": python_is_correct(benchmark, state["python_result"], gold, question),
            "results_match": state["results_match"],  # after the last fix
            "warnings": state["warnings"],
            "reviews": [review.model_dump() for review in state["reviews"]],
        }
    return record


def python_is_correct(benchmark, result: ExecutionResult, gold, question: Question) -> bool:
    if isinstance(gold, ExecutionResult):  # BIRD: compare the values, as the checks do
        return results_match(gold, result, question.question)
    return benchmark.is_correct(result, gold)


def shorten(result: ExecutionResult) -> dict:
    rows = [
        [v if isinstance(v, (int, float, type(None))) else str(v)[:200] for v in row]
        for row in result.rows[:20]
    ]
    return {
        "columns": result.columns,
        "rows": rows,
        "row_count": len(result.rows),
        "error": result.error,
    }


if __name__ == "__main__":
    main()
