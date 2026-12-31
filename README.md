# Improving MAC-SQL

An improved version of the [MAC-SQL](https://arxiv.org/abs/2312.11242) text-to-SQL workflow, built with LangGraph. We add:

- a **data description**, which tells the agents what each column really contains
- a **Tester**, which answers the question separately in Python
- a **Reviewer**, which decides which answer is wrong when the SQL and the Python disagree

The design, diagrams and results so far are in [docs/approach.md](docs/approach.md). What is done and what comes next is in [docs/progress.md](docs/progress.md). Related work is in [docs/alternatives.md](docs/alternatives.md).

## Setup

You need [uv](https://docs.astral.sh/uv/), git, about 4.5 GB of disk space and a [DeepInfra](https://deepinfra.com) API key.

1. Install the dependencies:

   ```
   uv sync
   ```

2. Create a file called `.env` in the root folder:

   ```
   DEEPINFRA_API_KEY=<your key>
   DEEPINFRA_API_BASE=https://api.deepinfra.com/v1/openai
   MODEL_NAME=deepseek-ai/DeepSeek-V4-Flash-0731
   ```

   To see traces in LangSmith, also add the lines below. The agent ID may only contain lowercase letters, digits and hyphens.

   ```
   LANGSMITH_TRACING=true
   LANGSMITH_API_KEY=<your key>
   LANGSMITH_AGENT_ID=idm-a3
   LANGSMITH_AGENT_ENVIRONMENT=local
   ```

3. Download the datasets into `data/` and check them:

   ```
   uv run python scripts/setup_datasets.py
   uv run python scripts/verify_datasets.py
   ```

## Replicating the experiment

By default the evaluation runs on the 100 BIRD tuning questions in `splits/bird_tuning.json`. Add `--dataset spider2` for Spider 2.

### 1. Try it on a few questions

Save some question IDs to a file, for example `few.json` containing `[240, 332, 468]`, then run:

```
uv run python scripts/evaluate.py try baseline full --questions few.json
```

### 2. Run every version

First without the data description. `baseline` is then MAC-SQL:

```
uv run python scripts/evaluate.py plain baseline tester_only full
```

Then with it. `full` is then our complete workflow:

```
uv run python scripts/evaluate.py described baseline tester_only full --describe-data
```

Each command takes about 5 minutes. If one stops or some questions fail, run the same command again to continue.

| Version | What it is |
|---|---|
| `baseline` | MAC-SQL's Selector, Decomposer and Refiner |
| `tester_only` | Baseline + Tester. The SQL is fixed whenever the Python disagrees. |
| `full` | Baseline + Tester + Reviewer |

### 3. Compare the results

Our complete workflow against MAC-SQL:

```
uv run python scripts/compare.py plain/baseline described/full
```

Other useful comparisons:

| Question | Compare |
|---|---|
| What does the data description add? | `plain/baseline described/baseline` |
| What do the agents add on top of it? | `described/baseline described/full` |
| What does the Reviewer add? | `described/tester_only described/full` |

- **exact** is BIRD's own rule: both queries return the same set of rows.
- **rounded** also accepts tiny differences in decimal numbers.
- **fixed** and **broken** count the questions that changed between the two versions.

### 4. Run it on Spider 2

Add `--dataset spider2` to run the 15 pilot questions in `splits/spider2_pilot.json`:

```
uv run python scripts/evaluate.py spider2_plain baseline --dataset spider2
uv run python scripts/evaluate.py spider2_described baseline tester_only full --dataset spider2 --describe-data
uv run python scripts/compare.py spider2_plain/baseline spider2_described/full
```

An answer is right if it contains the required columns of one of the saved correct answers. This follows the official scoring, so **exact** and **rounded** are always the same here. A question can take a few minutes, because SQL may run for up to 120 seconds.

### Good to know

- **Use a new run name after changing the code.** Otherwise finished questions are skipped and you mix old and new results.
- **Scores vary a little.** The LLM can give different replies, so expect small differences from our numbers.
- **LLM replies are saved** in `results/llm_cache.sqlite` and reused for identical prompts. This lets versions start from the same SQL. To measure how much scores vary, start fresh with `--cache results/second.sqlite`.
- **Don't tune on the other 400 BIRD questions or on Spider 2.** They are kept for testing.
- `results/` is ignored by Git, so back it up yourself.

## Scripts

| Script | What it does |
|---|---|
| `setup_datasets.py` | Downloads BIRD Mini-Dev and the SQLite part of Spider 2.0-Lite into `data/` |
| `verify_datasets.py` | Runs the correct SQL that comes with the datasets, to check that they work |
| `load_bird_postgres.py` | Optional. Loads BIRD into PostgreSQL. The experiments use SQLite. |
| `make_split.py` | Chose the BIRD tuning and Spider 2 pilot questions. Already run, so you don't need it. |
| `evaluate.py` | Runs versions of the workflow on BIRD or Spider 2 questions and scores them |
| `benchmarks.py` | Used by `evaluate.py` to load and score each dataset. Not run directly. |
| `compare.py` | Compares two result files, question by question |
| `llm_cache.py` | Used by `evaluate.py` to save LLM replies. Not run directly. |

Add `--help` to `setup_datasets.py`, `verify_datasets.py`, `load_bird_postgres.py` or `evaluate.py` to see all options.

## Folders

| Folder | Contents |
|---|---|
| `src/mac_sql_langgraph/` | The baseline: MAC-SQL rebuilt in LangGraph |
| `src/improved/` | The data description, Tester, checks and Reviewer |
| `splits/` | Which questions are used for tuning and for the Spider 2 pilot |
| `docs/` | Design, progress, results and related work |
