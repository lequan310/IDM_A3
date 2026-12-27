"""Load the BIRD Mini-Dev dump into a PostgreSQL server (14 or newer).

Connection settings come from the standard PG* environment variables
(PGHOST, PGPORT, PGUSER, PGPASSWORD). Only the psql client is needed.

    python scripts/load_bird_postgres.py
    python scripts/load_bird_postgres.py --dbname bird --psql "C:/Program Files/PostgreSQL/17/bin/psql.exe"

All 11 BIRD databases share one PostgreSQL database and the `public` schema.
Use MINIDEV/dev_tables.json to find which tables belong to each db_id.
"""

import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DUMP = Path("bird_mini_dev/MINIDEV_postgresql/BIRD_dev.sql")
# The dump assigns everything to its author's role, which other servers lack.
OWNER_LINE = re.compile(rb"^ALTER (TABLE|SEQUENCE) public\.\S+ OWNER TO \w+;\s*$")


def find_psql(explicit):
    if explicit:
        return explicit
    found = shutil.which("psql")
    if found:
        return found
    installed = Path("C:/Program Files/PostgreSQL").glob("*/bin/psql.exe")
    versions = sorted(installed, key=lambda p: float(p.parts[-3]), reverse=True)
    if versions:
        return str(versions[0])
    sys.exit("psql not found. Install the PostgreSQL client or pass --psql.")


def query(psql, dbname, sql):
    result = subprocess.run(
        [psql, "-XAtw", "-v", "ON_ERROR_STOP=1", "-d", dbname, "-c", sql],
        capture_output=True, text=True, encoding="utf-8", check=False,
    )
    if result.returncode:
        sys.exit(f"psql failed: {result.stderr.strip()}")
    return result.stdout.strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    parser.add_argument("--dbname", default="bird")
    parser.add_argument("--psql", help="path to psql")
    args = parser.parse_args()

    if not re.fullmatch(r"[a-z_][a-z0-9_]*", args.dbname):
        sys.exit("--dbname must be lowercase letters, digits and underscores.")
    dump = args.data_dir / DUMP
    if not dump.exists():
        sys.exit(f"{dump} is missing. Run scripts/setup_datasets.py first.")
    psql = find_psql(args.psql)

    if query(psql, "postgres", f"SELECT 1 FROM pg_database WHERE datname = '{args.dbname}'"):
        tables = query(psql, args.dbname, "SELECT count(*) FROM pg_tables WHERE schemaname = 'public'")
        if tables != "0":
            sys.exit(f"Database '{args.dbname}' already has {tables} tables; not touching it. "
                     "Drop it yourself or choose another --dbname.")
    else:
        query(psql, "postgres", f"CREATE DATABASE {args.dbname} ENCODING 'UTF8' TEMPLATE template0")

    print(f"Loading {dump.name} into '{args.dbname}' ...", flush=True)
    # One transaction, so a failed load leaves the database empty.
    process = subprocess.Popen(
        [psql, "-Xqw", "-1", "-v", "ON_ERROR_STOP=1", "-d", args.dbname, "-f", "-"],
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
    )
    try:
        with dump.open("rb") as source:
            for line in source:
                if not OWNER_LINE.match(line):
                    process.stdin.write(line)
        process.stdin.close()
    except OSError:
        pass  # psql exited early; its error is on stderr and the code is checked below
    if process.wait():
        sys.exit("Load failed and was rolled back; see the psql error above.")
    query(psql, args.dbname, "ANALYZE")
    tables = query(psql, args.dbname, "SELECT count(*) FROM pg_tables WHERE schemaname = 'public'")
    print(f"Done: {tables} tables in '{args.dbname}'.")


if __name__ == "__main__":
    main()
