"""Check the datasets by running their gold SQL. Read-only.

    python scripts/verify_datasets.py                      # SQLite: BIRD and Spider2
    python scripts/verify_datasets.py --postgres bird      # also BIRD on PostgreSQL

The PostgreSQL check uses psql and the PG* environment variables, like
load_bird_postgres.py. Exits with status 1 if any query fails or times out.
"""

import argparse
import json
import os
import sqlite3
import subprocess
import sys
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from load_bird_postgres import find_psql

ROOT = Path(__file__).resolve().parent.parent


def read_jsonl(path):
    with path.open(encoding="utf-8") as file:
        return [json.loads(line) for line in file if line.strip()]


def run_sqlite(job):
    name, database, sql, timeout = job
    start = time.monotonic()
    connection = None
    try:
        connection = sqlite3.connect(f"{Path(database).resolve().as_uri()}?mode=ro", uri=True)
        connection.text_factory = lambda raw: raw.decode("utf-8", "replace")
        connection.set_progress_handler(lambda: time.monotonic() - start > timeout, 100_000)
        rows = connection.execute(sql).fetchall()
        return name, "ok" if rows else "empty", ""
    except sqlite3.Error as error:
        timed_out = "interrupted" in str(error)
        return name, "timeout" if timed_out else "error", str(error)
    finally:
        if connection:
            connection.close()


def run_postgres(job):
    name, (psql, dbname), sql, timeout = job
    options = f"-c default_transaction_read_only=on -c statement_timeout={timeout}s"
    result = subprocess.run(
        [psql, "-XAtqw", "-P", "null=NULL", "-v", "ON_ERROR_STOP=1", "-d", dbname, "-f", "-"],
        input=sql.rstrip().rstrip(";") + "\n;\n", capture_output=True, text=True, encoding="utf-8",
        env={**os.environ, "PGOPTIONS": options, "PGCLIENTENCODING": "UTF8"},
    )
    if result.returncode:
        timed_out = "statement timeout" in result.stderr
        return name, "timeout" if timed_out else "error", result.stderr.strip()
    return name, "ok" if result.stdout.strip() else "empty", ""


def report(title, results):
    results = list(results)
    print(f"{title}: {len(results)} queries, {dict(Counter(status for _, status, _ in results))}")
    for name, status, detail in results:
        if status != "ok":
            print(f"  {name}: {status} {detail}")
    return bool(results) and all(status in ("ok", "empty") for _, status, _ in results)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    parser.add_argument("--postgres", metavar="DBNAME", help="also check BIRD in this PostgreSQL database")
    parser.add_argument("--psql", help="path to psql")
    parser.add_argument("--timeout", type=int, default=60, help="seconds per query (default 60)")
    parser.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) // 2))
    args = parser.parse_args()

    bird = args.data_dir / "bird_mini_dev"
    spider2 = args.data_dir / "spider2_lite"
    good = True
    with ProcessPoolExecutor(args.workers) as pool:
        jobs = [
            (f"bird {row['question_id']}", bird / "MINIDEV/dev_databases" / row["db_id"] / f"{row['db_id']}.sqlite",
             row["SQL"], args.timeout)
            for row in read_jsonl(bird / "annotations/mini_dev_sqlite.jsonl")
        ]
        # pool.map queues work immediately, so the checks overlap; reports come at the end.
        checks = [("BIRD Mini-Dev on SQLite", pool.map(run_sqlite, jobs))]

        questions = [row for row in read_jsonl(spider2 / "spider2-lite.jsonl") if row["instance_id"].startswith("local")]
        missing = {row["db"] for row in questions if not (spider2 / "databases" / f"{row['db']}.sqlite").exists()}
        print(f"Spider 2.0-Lite: {len(questions)} local questions, missing databases: {sorted(missing) or 'none'}")
        good &= bool(questions) and not missing
        jobs = []
        for row in questions:
            gold = spider2 / "evaluation_suite/gold/sql" / f"{row['instance_id']}.sql"
            if gold.exists():  # upstream publishes gold SQL for only some questions
                jobs.append((row["instance_id"], spider2 / "databases" / f"{row['db']}.sqlite",
                             gold.read_text(encoding="utf-8"), args.timeout))
        checks.append(("Spider 2.0-Lite released gold SQL", pool.map(run_sqlite, jobs)))

        if args.postgres:
            target = (find_psql(args.psql), args.postgres)
            jobs = [(f"bird {row['question_id']}", target, row["SQL"], args.timeout)
                    for row in read_jsonl(bird / "annotations/mini_dev_postgresql.jsonl")]
            checks.append(("BIRD Mini-Dev on PostgreSQL", pool.map(run_postgres, jobs)))
        for title, results in checks:
            good &= report(title, results)
    sys.exit(0 if good else 1)


if __name__ == "__main__":
    main()
