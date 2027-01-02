"""Choose which questions we may look at while building. All others are kept for the final test.

- splits/bird_tuning.json: 100 of 500 BIRD questions, used to improve the workflow
- splits/spider2_pilot.json: 15 of 135 Spider 2 questions, used only to check that everything runs

Already run. The files must not change, or tuning and test questions would mix.
"""

import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scripts.benchmarks import Bird, Spider2  # noqa: E402

# Looked at while building, so no longer a fair test
BIRD_SEEN = [0, 240, 295, 332, 382, 468]
SPIDER2_SEEN = ["local002", "local003", "local004", "local007", "local008"]


def bird_tuning(size: int = 100) -> list[int]:
    group = {q.id: (q.db_id, q.difficulty) for q in Bird().questions()}
    # Shuffle, group by database and difficulty, then take every 5th question.
    ids = sorted(group)
    random.Random(2026).shuffle(ids)
    ids.sort(key=group.get)
    chosen = ids[::len(ids) // size]
    for seen in BIRD_SEEN:
        if seen not in chosen:
            free = [i for i in chosen if i not in BIRD_SEEN]
            same_database = [i for i in free if group[i][0] == group[seen][0]]
            same_group = [i for i in same_database if group[i] == group[seen]]
            chosen[chosen.index((same_group or same_database)[0])] = seen
    return sorted(chosen)


def spider2_pilot(size: int = 15) -> list[str]:
    database = {q.id: q.db_id for q in Spider2().questions()}
    chosen = list(SPIDER2_SEEN)
    ids = sorted(database)
    random.Random(2026).shuffle(ids)
    for question_id in ids:  # one question per new database
        if len(chosen) < size and database[question_id] not in {database[i] for i in chosen}:
            chosen.append(question_id)
    return sorted(chosen)


def main():
    for name, choose in (("bird_tuning", bird_tuning), ("spider2_pilot", spider2_pilot)):
        path = ROOT / f"splits/{name}.json"
        if path.exists():
            print(f"{path.name} already exists, not changed")
            continue
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(choose()) + "\n", encoding="utf-8")
        print(f"Saved {path.name}")


if __name__ == "__main__":
    main()
