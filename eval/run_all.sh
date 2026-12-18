#!/usr/bin/env bash
# Runs every test in eval/: the reworded scenarios, the changed-data check and the retrieval measurement.
#     bash eval/run_all.sh
set -euo pipefail
cd "$(dirname "$0")/.."
PY=${PYTHON:-$([ -x .venv/bin/python ] && echo .venv/bin/python || echo python)}

echo "== Reworded scenarios (eval/paraphrases.jsonl, scored against scenarios/key.jsonl)"
$PY eval/local_run.py --questions eval/paraphrases.jsonl --out /tmp/paraphrase_answers.jsonl > /dev/null
$PY tools/score.py --answers /tmp/paraphrase_answers.jsonl --scorecard /tmp/paraphrase_scorecard.md | tail -2

echo; echo "== Changed data folder (eval/changed_data.py)"
$PY eval/changed_data.py 2>/dev/null | tail -7

echo; echo "== Retrieval (eval/retrieval_set.jsonl)"
$PY eval/retrieval_eval.py 2>/dev/null
