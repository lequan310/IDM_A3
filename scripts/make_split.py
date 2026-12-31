"""Choose the 100 BIRD questions used for tuning. The other 400 are kept for the final test.

Already run. The result is saved in splits/ and must not change.
"""

import json
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
QUESTIONS = ROOT / "data/bird_mini_dev/annotations/mini_dev_sqlite.jsonl"
OUTPUT = ROOT / "splits/bird_tuning.json"
SIZE = 100
ALREADY_SEEN = [0, 240, 295, 332, 382, 468]  # looked at while building, so no longer a fair test


def main():
    if OUTPUT.exists():
        raise SystemExit(f"{OUTPUT} already exists. Changing it would mix tuning and test questions.")
    questions = [json.loads(line) for line in QUESTIONS.open(encoding="utf-8")]
    group = {q["question_id"]: (q["db_id"], q["difficulty"]) for q in questions}

    # Shuffle, group by database and difficulty, then take every 5th question.
    ids = sorted(group)
    random.Random(2026).shuffle(ids)
    ids.sort(key=group.get)
    chosen = ids[::len(ids) // SIZE]

    for seen in ALREADY_SEEN:
        if seen not in chosen:
            free = [i for i in chosen if i not in ALREADY_SEEN]
            same_database = [i for i in free if group[i][0] == group[seen][0]]
            same_group = [i for i in same_database if group[i] == group[seen]]
            chosen[chosen.index((same_group or same_database)[0])] = seen

    OUTPUT.parent.mkdir(exist_ok=True)
    OUTPUT.write_text(json.dumps(sorted(chosen)) + "\n", encoding="utf-8")
    print(f"Saved {len(chosen)} question IDs to {OUTPUT}")


if __name__ == "__main__":
    main()
