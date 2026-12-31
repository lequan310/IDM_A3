# Our approach

**Status:** the baseline (`src/mac_sql_langgraph/`), tester-only and full versions (`src/improved/`) are built and tested on the 100 tuning questions. Spider 2 scoring is built and tried on 15 pilot questions. Reviewer-only is not built yet. See [progress.md](progress.md), [Results so far](#results-so-far) and [Open decisions](#open-decisions). Related work is in [alternatives.md](alternatives.md).

## Goal

MAC-SQL stops checking once its SQL runs and returns rows, even if the answer is wrong. We want to catch those wrong answers **without breaking SQL that was already right**.

We add two agents to MAC-SQL:

- A **Tester** that answers the question separately in Python.
- A **Reviewer** that decides which answer is wrong when the two disagree.

We also give every agent a **better description of the data**. This is a separate, optional change, so we can measure it on its own.

**Research question:** does letting a Reviewer judge each disagreement keep most of the fixes that Python testing gives, while breaking fewer correct queries?

## Design

```mermaid
flowchart TD
    START([Question]) --> S["Selector<br/>picks tables and columns"]
    S --> X["Data description (optional)<br/>plain code, no LLM"]
    X --> D["Decomposer<br/>writes the SQL"]
    X --> T["Tester<br/>writes and runs Python, max 2 retries"]
    D --> E[Run SQL]
    E -->|"error or empty, fixes left (max 3)"| R[Refiner]
    R -->|fixed SQL| E
    E -->|otherwise| C["Checks (wait for both sides)<br/>plain code, no LLM"]
    T -->|Python answer| C
    C -->|match, no warnings| A([Accept SQL])
    C -->|"mismatch or warning, review fixes left (max 2)"| V[Reviewer]
    C -->|no review fixes left| A
    V -->|Python wrong or unclear| A
    V -->|SQL wrong| R
```

In the code, the data description is part of the Selector node.

The Tester and Decomposer start at the same time, because both only need the Selector's output. The checks wait until the Tester is done **and** the SQL side has finished its fixes. The Tester runs once per question.

There is one Refiner, called for two reasons:

| Called by | Problem it gets | Limit |
|---|---|---|
| Run SQL | A database error or empty result, as in MAC-SQL | 3 fixes |
| Reviewer | The specific mistake the Reviewer named | 2 fixes |

Each reason has its own limit, and fixed SQL is always run again. The Tester's Python answer is reused, so it isn't written again after a fix.

The Selector, Decomposer and Refiner use MAC-SQL's original prompts and rules, with these changes:

- A timed-out query no longer crashes the Refiner. The SQL is kept, as MAC-SQL intended.
- The SQL from the last fix is run too.
- Queries are stopped after 30 seconds, the limit in BIRD's own scoring. MAC-SQL used 120. For Spider 2 the limit is 120 seconds, because its queries are heavier and its official scoring sets none for SQLite.
- Empty and NULL results trigger a fix on both datasets.
- If a reply contains no SQL, the Refiner keeps the previous SQL.

### Tester-only graph

Version C is the same graph with the Reviewer replaced by a fixed rule: if the Python gives a different result, the SQL is wrong. No LLM judges the disagreement, and warnings alone don't trigger a fix.

```mermaid
flowchart TD
    START([Question]) --> S[Selector]
    S --> X["Data description (optional)"]
    X --> D[Decomposer]
    X --> T[Tester]
    D --> E[Run SQL]
    E -->|"error or empty, fixes left (max 3)"| R[Refiner]
    R -->|fixed SQL| E
    E -->|otherwise| C["Checks (wait for both sides)"]
    T -->|Python answer| C
    C -->|"mismatch, fixes left (max 2)"| R
    C -->|otherwise| A([Accept SQL])
```

### Baseline graph

Version A is MAC-SQL: the same graph without the data description, Tester, checks and Reviewer. It is built in `src/mac_sql_langgraph/`:

```mermaid
flowchart TD
    START([Question]) --> S[Selector]
    S --> D[Decomposer]
    D --> E[Run SQL]
    E -->|"error or empty, fixes left (max 3)"| R[Refiner]
    R -->|fixed SQL| E
    E -->|otherwise| END([Final SQL])
```

### State

The baseline fields are defined in `src/mac_sql_langgraph/models.py`. The Tester, checks and Reviewer fields are added in `src/improved/models.py`.

| Node | Reads | Writes |
|---|---|---|
| Start | – | `question_id`, `db_path`, `question`, `evidence` |
| Selector | question | `schema_text`, `foreign_keys`, `selected_columns` |
| Decomposer | question, schema | `sql` |
| Run SQL | `sql`, `db_path` | `sql_result`, `fix_request` |
| Refiner | question, schema, `sql`, `fix_request` | `sql`, `execution_fixes` or `review_fixes` |
| Tester | question and schema **only** | `python_code`, `python_result`, `python_attempts` |
| Checks | `sql`, both results | `warnings`, `results_match` |
| Reviewer | question, schema, both solutions and results, `warnings` | `reviews`, `fix_request` |

`fix_request` tells the Refiner who called it and what to fix. LangGraph passes the Tester only the fields it is allowed to see. Two logs, `sql_attempts` and `llm_calls`, record every SQL version and the tokens used.

### Data description

MAC-SQL shows about six example values per column, which often miss the important ones. For example, the writer never saw that unknown eye colours are stored as `No Colour`. `src/improved/context.py` replaces those examples. It reads only the database. The Selector still gets MAC-SQL's short version.

| Column | What the agents see |
|---|---|
| Every column | How values are stored, and how many are NULL, empty or 0 |
| Numbers | All values if there are 10 or fewer, otherwise the lowest and highest |
| Text, up to 50 different values | All of them |
| Text, more than 50 | The 5 most common, up to 5 unusual ones, and how many there are |
| Long text | No values |

We also tried looking up stored values that match words in the question. It did not improve the results, so we removed it.

### Cheap checks

These use plain code, no LLM. They raise warnings and never change the SQL themselves:

- The result is empty or all NULL.
- The result contains duplicate rows.
- A filter value doesn't exist in its column.

### Tester

- Sees the question, evidence and schema, but **never the SQL**. If it saw the SQL, it would tend to repeat the same mistake.
- Writes pandas code that runs on the real database, read-only.
- Can use tables by name (`cards`) or as `tables["cards"]`.
- Gets up to 2 retries if the code crashes, and sees which columns existed when it did.
- Runs in a separate process with a 120-second limit. Network calls, starting programs and opening files are blocked. This stops mistakes, not a determined attacker.

### Comparing results

Column names are ignored, small rounding differences are allowed, and row order only counts when the question asks for sorting. A comparison that is too strict would send many correct queries to the Reviewer.

### Reviewer

Runs only on a mismatch or a warning. It sees the question, the schema, both solutions, both results and any warnings. The solutions are labelled A and B in random order, so it isn't told which one came from the main pipeline.

| Verdict | Action |
|---|---|
| SQL is wrong, with a specific error named | Send that error to the Refiner, with the Python code and result unless the Python is wrong too. Then check again |
| Python is wrong | Keep the SQL |
| Unclear, or no specific error named | Keep the SQL |

If both answers are wrong, the SQL is fixed from the error named in it. After 2 review fixes, the SQL is accepted without another review.

The Reviewer has a 150-word limit for its reasoning and a cap of 2,048 tokens per reply. Without these, it could go in circles when it couldn't explain a difference. A reply that is cut off counts as unclear.

**Keeping the SQL is always the default.** Changing it requires a stated reason, such as "missing filter on year = 1998".

## How we differ

| | MAC-SQL | TS-SQL | DPC | SQLFixAgent | **Ours** |
|---|---|---|---|---|---|
| **Goal** | Fix errors | Fix wrong SQL | Pick a candidate | Fix wrong SQL | **Fix wrong SQL** |
| **Independent Python answer** | No | Yes | Yes | No | **Yes** |
| **Test data** | – | Generated | Generated | – | **Real database** |
| **If Python disagrees** | – | Revise the SQL | Trust Python | – | **Reviewer decides** |
| **Keeps the SQL if unsure** | – | No | – | If no error is found | **Yes** |
| **Tested on Spider 2** | No | No | No | No | **Yes** |

### What we can claim

> Earlier methods act on a Python check directly, although the check is often wrong. We extend MAC-SQL with a Reviewer that weighs the SQL against an independent Python answer before changing anything, and we measure both the queries it fixes and the queries it breaks.

### What we should not claim

- That checking SQL with Python is new. TS-SQL and DPC do it.
- That working without gold SQL is new. DPC does it.
- That a reviewer agent is new. SQLFixAgent has one.
- That we beat TS-SQL. Its code isn't available, so we can only compare against our own version of the idea.

## Experiments

### Setup

- **Model:** DeepSeek V4 Flash (`deepseek-ai/DeepSeek-V4-Flash-0731`) on DeepInfra.
- **Reasoning:** off, set explicitly with `reasoning_effort: "none"`. This is closest to the papers, which mostly use non-reasoning models.
- **Framework:** LangGraph.
- **Data:**
  - BIRD Mini-Dev, 2026 questions: 500 questions on 11 databases.
  - Spider 2.0-Lite, SQLite subset: 135 questions on 30 databases.

BIRD Mini-Dev was drawn from the BIRD dev set that MAC-SQL was evaluated on, so Spider 2 is the newer test for this architecture.

### Limits on LLM calls

Each call gets 90 seconds, 2 retries and at most 8,192 output tokens. If it still fails, the question stops with an error. The scoring script must run it again, not count it as wrong.

### Versions to compare

| Version | Name in the code | Tester | Reviewer | Built | What it shows |
|---|---|---|---|---|---|
| **A.** MAC-SQL | `baseline` | No | No | Yes | Baseline |
| **B.** Reviewer only | – | No | Yes | No | Whether review works without a second answer |
| **C.** Tester only | `tester_only` | Yes | No, every mismatch triggers a fix | Yes | The idea behind TS-SQL |
| **D.** Full design | `full` | Yes | Yes | Yes | Our approach |

**C against D is the key comparison**, because the Reviewer is the only difference. In both, the Refiner sees the Python code and its result, except when the Reviewer says the Python is wrong too.

**The MAC-SQL baseline has no data description**, only MAC-SQL's own example values. That is the baseline we report. We also run "baseline + description" as a separate test version, to separate what better information adds from what our agents add. The other versions can run with or without it too.

```
uv run python scripts/evaluate.py <run name> baseline tester_only full --describe-data
uv run python scripts/compare.py <run name>/baseline <run name>/full
```

### What we measure

- **EX**, using each dataset's own scoring rules. For BIRD we also report a score that ignores float rounding.
- **Fixed:** questions A got wrong and the new version got right.
- **Broken:** questions A got right and the new version got wrong.
- **Matched but wrong:** SQL and Python agree on a wrong answer. This is the limit of what our design can catch.
- **Cost:** tokens and LLM calls per question.

To make "fixed" and "broken" meaningful, all versions start from the same SQL. The evaluation script saves LLM replies and reuses them when a prompt is identical.

### Rules

- Agents never see gold SQL or expected results. Those are used for scoring only.
- Tune prompts on 100 BIRD questions (`splits/bird_tuning.json`) and report on the other 400. Don't tune on Spider 2 at all.
- Use a paired test (McNemar's) when comparing versions. One question is worth 0.25 points on 400 BIRD questions and 0.74 points on Spider 2, so small gains may be noise.

### What success looks like

1. D breaks fewer correct queries than C.
2. D keeps most of the queries that C fixes.
3. D scores higher than A on both datasets, at a token cost we can justify.

DPC gained only about 1 to 2 points, so we should expect modest gains. If D is no better than C, that is still a finding: it would mean the Reviewer isn't worth its cost.

## Results so far

These are from the 100 **tuning** questions, one run each. They guide our decisions and are not final results. The score ignores float rounding; BIRD's exact rule gives one point less in every case.

| Correct out of 100 | No description | With description |
|---|---|---|
| **Baseline** | 40 (MAC-SQL) | 54 |
| **Tester only** | 59 | 62 |
| **Full** | 60 | 65 |

| Tokens per question | No description | With description |
|---|---|---|
| **Baseline** | 6,433 | 8,049 |
| **Tester only** | 10,377 | 14,128 |
| **Full** | 11,212 | 14,940 |

- **Our whole improvement over MAC-SQL is 40 to 65**: 14 points from the data description, then 11 from the agents.
- **Our agents still help on top of it:** with the description, full fixes 13 of the baseline's wrong answers and loses 2 (p = 0.007).
- **The Reviewer breaks fewer correct queries:** 2 against 9 for tester-only, with the description. The difference in total score is still too small to be sure (p = 0.58).
- **Seeing a value is not enough:** the writer is now shown `No Colour` and still doesn't filter it out.

## Risks

| Risk | What we do about it |
|---|---|
| SQL and Python misread the question the same way | Hide the SQL from the Tester, measure how often it happens, and consider a different model |
| The Python answer is wrong more often than the SQL | The Reviewer can reject it, and we report Tester accuracy |
| The Reviewer always sides with one answer | Random A/B labels, and we check how its verdicts are spread |
| Pandas is slow or runs out of memory on large tables | Load only the selected tables and columns, with a time limit |
| Few mistakes left for us to catch | Analyse the baseline's failures before building the agents |

## Plan

1. **Done:** baseline, Tester, checks, Reviewer, data description, scoring on BIRD and Spider 2.
2. **Next:** add a short note that tells the agents how to use the data description, and test it.
3. Decide whether to build reviewer-only (version B).
4. Freeze the design, then run the final test on the unseen BIRD and Spider 2 questions.
5. Analysis and report.

## Out of scope

- Training or fine-tuning models.
- The BigQuery and Snowflake parts of Spider 2.
- Generating many SQL candidates and choosing between them.
- Runs with reasoning on. This would be a good follow-up, to see whether built-in reasoning makes the extra agents unnecessary.

## Open decisions

1. **Tester model:** the same DeepSeek model is simpler, while a different one is less likely to repeat the same mistakes.
2. **Token budget:** decides whether we can repeat runs to measure variation.
