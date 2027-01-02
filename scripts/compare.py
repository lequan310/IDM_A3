"""Compare two result files, question by question.

    uv run python scripts/compare.py run2/baseline run2/full
"""

import json
import sys
from collections import Counter
from math import comb
from pathlib import Path

RESULTS = Path(__file__).resolve().parent.parent / "results"


def load(name: str) -> dict[int, dict]:
    return {row["question_id"]: row for row in map(json.loads, (RESULTS / f"{name}.jsonl").open(encoding="utf-8"))}


def main():
    first_name, second_name = sys.argv[1:3]
    first, second = load(first_name), load(second_name)
    if first.keys() != second.keys():
        raise SystemExit(f"The files cover different questions: {sorted(first.keys() ^ second.keys())}")
    print(f"{len(first)} questions\n")
    print(f"{'':20}{'exact':>7}{'rounded':>9}{'tokens/q':>10}{'calls/q':>9}{'seconds/q':>11}")
    for name, rows in ((first_name, first), (second_name, second)):
        rows = rows.values()
        tokens = mean(sum(c["input_tokens"] + c["output_tokens"] for c in row["llm_calls"]) for row in rows)
        print(f"{name:20}{sum(r['exact'] for r in rows):>7}{sum(r['rounded'] for r in rows):>9}{tokens:>10.0f}"
              f"{mean(len(r['llm_calls']) for r in rows):>9.1f}{mean(r['seconds'] for r in rows):>11.1f}")

    show_changes("Separate runs", {i: (first[i]["rounded"], second[i]["rounded"]) for i in first})
    if all("reviews" in row for row in second.values()):
        show_changes(f"Before and after our fixes, inside {second_name}",
                     {i: (r["rounded_before_review"], r["rounded"]) for i, r in second.items()})
        show_agents(second)


def show_changes(title: str, pairs: dict[int, tuple[bool, bool]]):
    fixed = [i for i, (before, after) in pairs.items() if after and not before]
    broken = [i for i, (before, after) in pairs.items() if before and not after]
    print(f"\n{title} (rounded score)\n  fixed  {len(fixed)} {fixed}\n  broken {len(broken)} {broken}")
    print(f"  McNemar p = {mcnemar(len(fixed), len(broken)):.3f}")


def show_agents(rows: dict[int, dict]):
    rows = rows.values()
    print("\nAgents")
    print(f"  Python correct: {sum(r['python_correct'] for r in rows)}, crashed: {sum(bool(r['python_result']['error']) for r in rows)}")
    print(f"  Final SQL and Python agree but are wrong: {[r['question_id'] for r in rows if r['results_match'] and not r['rounded']]}")
    table = Counter()
    for row in rows:
        if row["reviews"]:
            right = "right" if row["rounded_before_review"] else "wrong"
            table[f"SQL was {right}, first verdict {row['reviews'][0]['verdict']}"] += 1
    print(f"  Questions reviewed: {sum(table.values())}")
    for line, count in sorted(table.items()):
        print(f"    {count:>3}  {line}")


def mcnemar(fixed: int, broken: int) -> float:
    """Exact two-sided test on the questions that changed."""
    total = fixed + broken
    return min(1.0, 2 * sum(comb(total, k) for k in range(min(fixed, broken) + 1)) / 2**total)


def mean(values) -> float:
    values = list(values)
    return sum(values) / len(values)


if __name__ == "__main__":
    main()
