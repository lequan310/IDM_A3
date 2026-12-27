# Alternatives

Existing ways to catch SQL that runs but gives the wrong answer, and what each one means for our project. Our own design is in [approach.md](approach.md).

Scores come from the papers. They use different models and question sets, so **don't compare numbers between papers**. EX is execution accuracy: the share of questions where the predicted SQL returns the same result as the gold SQL.

## Summary

| Method | How it checks the SQL | What it does next | Main weakness |
|---|---|---|---|
| [MAC-SQL](#mac-sql-our-baseline) | Runs it | Fixes errors and empty results | Accepts any non-empty result |
| [TS-SQL](#ts-sql) | Python test on generated data | Revises SQL on a mismatch | Trusts tests that are often wrong |
| [DPC](#dpc) | Pandas answer on generated data | Picks one of two SQL candidates | Can't fix the SQL if every candidate is wrong |
| [SQLFixAgent](#sqlfixagent) | Reviewer agent reads the SQL | Generates and picks a repair | No independent answer to check against |
| [ErrorLLM](#errorllm) | Rules and a trained error detector | Repairs the detected errors | Needs a trained model |
| [SQLCritic](#sqlcritic) | Trained model critiques each clause | Revises SQL from the critique | Needs a trained model |
| [CHESS](#chess) | Plain-language unit tests, judged by an LLM | Picks the best candidate | Many LLM calls (20 candidates in its main setup) |

## Our baseline

### MAC-SQL

[Paper](https://arxiv.org/abs/2312.11242) · code in `MAC-SQL/`

Three agents work in sequence:

1. **Selector** cuts the schema down to the relevant tables and columns.
2. **Decomposer** splits the question into sub-questions and writes the SQL.
3. **Refiner** runs the SQL and fixes it when there is an error, up to three times.

With GPT-4 it scored 59.39% on BIRD dev. Without the Refiner it scored 54.76%, so execution feedback clearly helps.

**The gap:** the paper says that if the SQL runs and returns rows, the Refiner makes no further corrections, even when the SQL doesn't answer the question. It leaves this to future work.

**In the code** (`MAC-SQL/core/agents.py`):

- Empty and NULL results trigger a retry for BIRD, but not when the dataset is `spider`.
- A query timeout crashes the Refiner, because `error_info` is never set.
- The SQL from the third and last fix is never executed.

## Python-based checking

### TS-SQL

[Paper](https://aclanthology.org/2025.findings-emnlp.156.pdf) (EMNLP Findings 2025) · code not released

One agent generates small test tables and others write Python that answers the question on them. If the SQL and the Python disagree, the LLM revises the SQL, up to three times.

- **Result:** raised MAC-SQL from 61.67% to 70.66% on BIRD dev.
- **Test quality:** only 62% to 71% of its generated tests were correct.
- **Side effects:** it fixed 275 queries and broke 79.
- **Gold SQL:** the method section says test data is checked by running the gold SQL on it. The paper also says there is no information leakage, and without the code we can't tell how much this step matters. We should describe it neutrally.

**For us:** the closest method to our tester. It shows that Python checks can help a lot, and that a mismatch shouldn't be trusted blindly.

### DPC

[Paper](https://arxiv.org/abs/2604.15163) (arXiv 2026) · [code](https://github.com/HKUSTDial/DPC)

DPC starts from several SQL candidates and takes the two most common answers. It generates a small database on which those two disagree, solves the question there in pandas, and picks the SQL closest to the pandas answer. It uses no gold SQL and no training.

- **Result on BIRD Mini-Dev:** 53.4% with DeepSeek-V3.2 and 51.2% with GPT-5, which is 2.2 and 0.8 points above the next-best selection method.
- **Hard cases:** it recovered 21.4% of questions where the majority answer was wrong, and lost 3.0% where the majority was right.
- **Value of the Python agent:** removing it cost only 0.6 points with Qwen2.5-Coder-7B.
- **Future work it names:** running the check only when uncertainty is high.

**For us:** the paper we most need to position against. It already covers "Python check without gold SQL", and it suggests gains may be small.

## Review-based checking

### SQLFixAgent

[Paper](https://arxiv.org/abs/2406.13408) (arXiv 2024)

A Reviewer agent goes through the SQL clause by clause and compares it with the question. If it finds no error, the original SQL is kept. Otherwise one agent generates candidate repairs and another picks the best.

- **Result:** improved its two base models by 3.0 and 3.65 points on BIRD dev, using GPT-3.5 Turbo agents.
- **Repair is the hard part:** only 15.6% to 17.5% of detected errors were repaired successfully.

**For us:** the closest method to our Reviewer. Its Reviewer reasons from the SQL text and has no second answer to compare with.

### ErrorLLM

[Paper](https://arxiv.org/abs/2603.03742) (KDD 2026) · [code](https://github.com/DEEP-PolyU/ErrorLLM)

A fine-tuned model predicts which type of error the SQL has, and only flagged SQL is repaired.

- **Execution errors are rare:** they made up only 3% of wrong SQL in its pilot.
- **Plain self-correction is risky:** it raised GPT-4o from 55.87% to 58.21% on BIRD, but lowered a stronger system from 71.38% to 61.28%.

**For us:** the best evidence that deciding *whether* to change the SQL matters as much as how to fix it.

### SQLCritic

[Paper](https://arxiv.org/abs/2503.07996) (arXiv 2025)

A fine-tuned Qwen2.5-14B model critiques each clause of the SQL, and an LLM revises the SQL from that critique.

**For us:** clause-level feedback is a useful format for our Reviewer. The training is out of scope.

## Choosing between candidates

### CHESS

[Paper](https://arxiv.org/abs/2405.16755)

Its Unit Tester writes checks in plain language, such as "the query should filter by year". An LLM scores each candidate SQL on them and the best one wins. It reached 71.10% on the BIRD test set.

**For us:** the tests describe the SQL's logic and aren't executed, so they depend on the LLM's judgement.

### Test-case re-ranking (Li & Xie)

[Paper](https://arxiv.org/abs/2401.02115) (arXiv 2024)

An early version of the idea: the LLM predicts the expected result on a small database, and candidates are ranked by how many predictions they match. The LLM works out the answer directly instead of writing code.

## What we take from this

1. **An independent answer is useful.** TS-SQL and DPC both gain from a Python solution.
2. **That answer is often wrong.** It should be treated as evidence, not as the truth.
3. **Changing correct SQL is a real cost.** TS-SQL and ErrorLLM both show it.
4. **Finding an error is not the same as fixing it.** SQLFixAgent repaired fewer than one in five.
5. **None of these papers report results on Spider 2.**

This isn't an exhaustive survey. Search again for newer work before finalising the report.
