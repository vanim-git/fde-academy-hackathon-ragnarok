# Own tests

| File | What it checks |
|---|---|
| `paraphrases.jsonl` | All 53 scenario questions reworded, with the same IDs, so `tools/score.py` checks them against `scenarios/key.jsonl` |
| `changed_data.py` | Copies `data/`, changes facts (database, spreadsheet formula, Word SOP limit, a deleted file), points `DATA_DIR` at the copy, and checks that the answers follow |
| `retrieval_set.jsonl` and `retrieval_eval.py` | 38 questions with the file and clause that decide them; recall@1 and recall@5 by retriever configuration and by source type |
| `local_run.py` | Runs a question file in-process and writes answers in the runner's format |

Run everything with `bash eval/run_all.sh`. The results are in `EVALUATION.md`.
