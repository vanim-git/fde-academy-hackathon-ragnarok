"""Run the scenario questions in-process (no HTTP) and write answers.jsonl in the runner's format.

    .venv/bin/python eval/local_run.py [--only A1,B3] [--out answers.jsonl]
"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
import config  # noqa: E402,F401
import assistant  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--questions", default="scenarios/questions.jsonl")
ap.add_argument("--out", default="answers.jsonl")
ap.add_argument("--only", default="")
a = ap.parse_args()
only = set(x for x in a.only.split(",") if x)
qs = [json.loads(l) for l in open(a.questions) if l.strip()]
assistant.retriever()
with open(a.out, "w") as f:
    for q in qs:
        if only and q["id"] not in only:
            continue
        t = time.time()
        try:
            r = assistant.answer(q["question"], dict(q["user"]), q.get("conversation_id"))
            err = None
        except Exception as e:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            r, err = None, repr(e)
        ms = round((time.time() - t) * 1000)
        f.write(json.dumps({"id": q["id"], "response": r, "latency_ms": ms, "error": err}, ensure_ascii=False) + "\n")
        f.flush()
        print(q["id"], ms, "ms", json.dumps(r, ensure_ascii=False)[:400] if r else err, flush=True)
