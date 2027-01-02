# Progress

Last updated: 31 December 2026. The design is explained in [approach.md](approach.md), and the commands are in the [README](../README.md).

**Where we are:** everything needed for the main comparison is built and tested. We are still improving the workflow on the tuning questions. The final evaluation has not started.

## Done

### 1. Datasets
- [x] Download BIRD Mini-Dev (500 questions) and the SQLite part of Spider 2.0-Lite (135 questions)
- [x] Check that the databases and the supplied correct SQL work

### 2. Building
- [x] Rebuild MAC-SQL in LangGraph as the baseline
- [x] Add the Tester, which answers in Python without seeing the SQL
- [x] Add the checks and the Reviewer (full version)
- [x] Build the tester-only version, for comparison
- [x] Add the data description

### 3. Evaluation tools
- [x] Choose 100 BIRD questions for tuning and keep the other 400 for the final test
- [x] Score BIRD questions and compare versions question by question
- [x] Score Spider 2 questions with the official rules
- [x] Try Spider 2 on 15 pilot questions

### 4. Improving on the tuning questions

Correct out of 100 BIRD tuning questions, ignoring float rounding:

| Step | Baseline | Tester only | Full | Kept? |
|---|---|---|---|---|
| First version | 39 | – | 48 | |
| Tester gets 2 retries and simpler table names | 40 | 60 | 60 | Yes |
| Refiner also sees the Python | 40 | 59 | 60 | Yes. No gain, but it makes full and tester-only comparable. |
| **Data description** | 54 | 62 | **65** | Yes |
| Looking up values that match the question | 53 | 61 | 66 | No, it added almost nothing |

MAC-SQL as published is the baseline **without** the data description: 40.

### 5. Spider 2 pilot

This only checks that everything runs. With 15 questions, the scores say little about which version is better.

| Version | Correct out of 15 |
|---|---|
| MAC-SQL | 4 |
| Baseline + data description | 6 |
| Tester only + data description | 6 |
| Full + data description | 6 |

- Our scoring gave the same result as the official code in all 810 cases we compared.
- 8 of the 24 supplied SQL queries don't match the benchmark's own saved answers. The official code marks them wrong too. We score against the saved answers, as the official code does.

## Next steps

1. [ ] **Check for overfitting.** Run 100 BIRD questions we haven't looked at and read only the total scores.
2. [ ] **Try a short note** that tells the agents how to use the data description, for example to leave out values such as `No Colour`. Keep it only if it helps.
3. [ ] **Decide whether to build reviewer-only.** It would show what the Reviewer adds without a second answer.
4. [ ] **Freeze the design.** No more changes to prompts or code after this.
5. [ ] **Final evaluation** on the unseen BIRD questions and the 120 Spider 2 questions outside the pilot.
6. [ ] **Analysis and report.**

## Known problems

- **Both answers can be wrong in the same way.** If the SQL and Python agree, nothing gets fixed. This is our largest group of remaining mistakes: 21 of 100 tuning questions.
- **The Reviewer's benefit is not proven yet.** Full scores 65 and tester-only 62, which could be chance (p = 0.58).
- **Slow SQL.** Some Spider 2 queries run until the 120-second limit, so a question can seem stuck for a few minutes.

## Keeping the test fair

| Questions | Used for |
|---|---|
| 100 BIRD (`splits/bird_tuning.json`) | Improving the workflow |
| 100 BIRD, not chosen yet | Checking for overfitting, total scores only |
| 300 BIRD | Final test |
| 15 Spider 2 (`splits/spider2_pilot.json`) | Checking that everything runs |
| 120 Spider 2 | Final test |

We looked at 5 of the pilot questions while building, and the Reviewer's word limit came from one of them (local002). The report should mention this.
