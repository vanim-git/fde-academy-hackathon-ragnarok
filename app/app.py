"""LaneSure claims-desk assistant: POST /ask, following the contract in hackathon/API.md.

Run (from the repository folder):
       pip install -r app/requirements.txt
       cp app/.env.example app/.env        then paste a free key into app/.env
       python app/app.py
Test:  python tools/runner.py --url http://127.0.0.1:8000/ask --questions scenarios/questions.jsonl --out answers.jsonl
       python tools/score.py --scorecard SCORECARD.md
"""
import concurrent.futures as cf
import os
import sys
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import config  # noqa: E402  loads app/.env without overriding the environment (the hidden test's DATA_DIR wins)
from fastapi import FastAPI  # noqa: E402
from fastapi.responses import FileResponse  # noqa: E402
from pydantic import BaseModel  # noqa: E402

import assistant  # noqa: E402
from knowledge import kb  # noqa: E402

app = FastAPI(title="LaneSure claims desk assistant")
POOL = cf.ThreadPoolExecutor(max_workers=8)
DEADLINE = float(os.environ.get("ANSWER_DEADLINE", "55"))


class User(BaseModel):
    id: str | None = None
    role: str | None = None


class Ask(BaseModel):
    question: str
    user: User | None = None
    conversation_id: str | None = None


@app.on_event("startup")
def warm():
    t = time.time()
    k = kb()
    assistant.retriever()
    print(f"ready: {len(k.docs)} documents, {len(k.chunks)} chunks, data from {config.DATA_DIR}, "
          f"{time.time() - t:.1f}s", flush=True)


@app.get("/")
def home():
    page = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "index.html")
    if os.path.exists(page):
        return FileResponse(page)
    return {"service": "LaneSure claims desk assistant", "ask": "POST /ask"}


@app.get("/health")
def health():
    return {"ok": True}


@app.post("/ask")
def ask(req: Ask):
    user = (req.user.model_dump() if req.user else {}) or {}
    fut = POOL.submit(assistant.answer, req.question, user, req.conversation_id)
    try:
        return fut.result(timeout=DEADLINE)
    except cf.TimeoutError:
        return {"answer": "That took too long to work out reliably. Please try again in a moment.", "value": None,
                "sources": [], "refused": False}
    except Exception:
        traceback.print_exc()
        return {"answer": "Something went wrong while answering. Please rephrase or try again.", "value": None,
                "sources": [], "refused": False}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", 8000)))
