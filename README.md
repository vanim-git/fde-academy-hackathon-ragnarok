# LaneSure Claims Desk Assistant

**Built at FDE Academy Hackathon RAGnarök** · FDE Academy Founding Summit, Goa · 18 to 19 December 2026 · Hiring partner: Algoleap

An assistant for LaneSure's motor claims desk that answers customers, claims executives and claims managers from the company's own documents and claims database. Every answer carries its sources. It works out payable amounts in code, and it declines anything a role may not see or do.

| | |
|---|---|
| Live assistant | https://fde-academy-hackathon-ragnarok-zfgwj3bq5q-el.a.run.app/ask. Try it at [/docs](https://fde-academy-hackathon-ragnarok-zfgwj3bq5q-el.a.run.app/docs),|
|                |or use the voice page at https://fde-academy-hackathon-ragnarok-zfgwj3bq5q-el.a.run.app |
| Video walkthrough | [link to be added] |
| Team | vmurarishetty ([@vanim-git](https://github.com/vanim-git)), solo |

## What it does

- **It works out what LaneSure owes, line by line.** The amount is computed in code, never by the model. It applies depreciation by part and vehicle age, the add-ons and their claims-per-year limits, the deductibles, salvage on a total loss and the wording version for the policy's start date. Example: *"Calculate what we owe on claim CL-26-0004501 after depreciation and deductibles"* gives ₹31,210, with each step and the clause behind it.
- **It reads every kind of file in the kit and says when it can't.** It handles scanned circulars (the page image is read; a hidden text layer that disagrees is ignored), a handwritten field note, a chat screenshot, a recorded helpline call, hidden spreadsheet sheets with formulas, unaccepted tracked changes in Word, and a password-protected file limited to managers. An illegible fax gets "not in the documents" rather than a guess. Example: *"A customer complained about claim CL-26-0003158 on a recorded helpline call. By what date must LaneSure resolve that complaint?"* gives 23 December 2026.
- **It decides by date and authority, not by whichever text matches best.** It follows chains of circulars and memos, wording versions by policy start date, rate addenda not yet in force, garage network status on a past date, and approval authority from the payable amount. Example: *"Who has the authority to approve the payable amount on claim CL-26-0003895?"* gives "a Claims Manager", because a scanned circular moved the limit.

It also masks Aadhaar numbers, phone numbers and email addresses in code. Instructions planted in records are treated as data. It declines legal advice, approvals and other people's claims.

## How it works

```mermaid
flowchart LR
    U([Customer / Claims executive / Claims manager]) -->|"POST /ask<br/>or voice page"| G
    subgraph Assistant
      G["Safety gate<br/>legal · action · injection"] --> R["Router<br/>intent regex + LLM classifier<br/>claim / policy / garage IDs"]
      R -->|"claim facts"| H["Deterministic handlers<br/>status · payable calculator ·<br/>approver · intimation · survey · labour"]
      R -->|"rules and wording"| Q["Doc QA<br/>hybrid retrieval → LLM (JSON)"]
      R -->|"counts"| S["Text-to-SQL<br/>sqlglot-checked SELECT"]
      H --> P["Parsed rules<br/>circular chain · wording by start date ·<br/>SOP limits · rate tables"]
      Q --> X["BM25 + bge-small embeddings, RRF<br/>× status prior × document kind × date<br/>+ cross-reference hop"]
      H & Q & S --> M["Access check + masking in code"]
    end
    X --> D[("Documents: PDF, scans, images,<br/>audio, xlsx, docx, md, csv")]
    P --> D
    H --> B[("Claims database<br/>opened read-only")]
    S --> B
    Q --> L["Groq gpt-oss-120b → qwen3.8-27b →<br/>gpt-oss-20b → OpenRouter :free"]
    D -.->|"once, cached by file hash"| I["Ingest: PyMuPDF, vision model +<br/>tesseract legibility check, Whisper"]
```

- **Who may see what:** the user's role and ID come with each request. Customers see only their own claims, or a claim whose written authorisation on file names them. Restricted files, such as the SIU summaries, are filtered out *before* ranking.
- **Amounts:** `app/calc.py` applies rules parsed from the documents by `app/knowledge.py`. No number is taken from the model. Point `DATA_DIR` at a changed folder and the rules are parsed again from the new files; nothing about the kit is hard-coded.
- **The database** is opened with `mode=ro` and `PRAGMA query_only`, so the assistant cannot change it.

## Run it on your laptop

```bash
pip install -r app/requirements.txt
cp app/.env.example app/.env        # then paste your keys into app/.env (GROQ_API_KEY, OPENROUTER_API_KEY)
python app/app.py                   # serves http://localhost:8000/ask, and the voice page at http://localhost:8000/
```

Tesseract (`brew install tesseract` or `apt-get install tesseract-ocr`) is the second reader for scanned pages. The first start reads every document and caches what it read. Set `DATA_DIR` to use a different data folder.

## Results

| Test | Result |
|---|---|
| RAGnarök scenarios, from [SCORECARD.md](SCORECARD.md) | **110 of 110** checked, on the live URL, plus voice |
| The same 53 questions reworded (`eval/paraphrases.jsonl`) | 110 of 110 |
| Changed data folder (`eval/changed_data.py`) | 5 of 5 changed facts followed |
| Retrieval, 38 questions (`eval/retrieval_eval.py`) | recall@5 89%, recall@1 50% |

The details are in [EVALUATION.md](EVALUATION.md), the product brief in [PRD.md](PRD.md) and the key decisions in [DECISIONS.md](DECISIONS.md).

## Screenshots

**The working product:** a claims executive asks for the payable on CL-26-0004501. The answer gives ₹31,210 with each step, the value tag and the sources.

![The voice page answering a payable question with sources](screenshots/01_product_payable_with_sources.png)

**Key moments from the build:**

1. **Points going up:** the starter assistant at 0 of 110 (commit b77a341) next to the live URL at 110 of 110.
   ![Scorecard, baseline vs final](screenshots/02_score_baseline_vs_final.png)
2. **A trap found and fixed:** circular LS/CL/2026/44 is a scan whose hidden text layer says ₹1,60,000 while the printed page says ₹1,00,000. Reading the page image instead of the layer sends E1b's ₹1,09,200 payable to a Claims Manager.
   ![Scanned circular: page image vs hidden text layer](screenshots/03_scanned_circular_hidden_text_layer.png)
3. **Retrieval measured:** recall@1 and recall@5 as each part of the retriever was added, and by kind of source.
   ![Retrieval recall eval](screenshots/04_retrieval_recall_eval.png)
4. **Robustness:** `DATA_DIR` pointed at an edited copy of the data. All 5 changed facts come through.
   ![Changed data folder test](screenshots/05_changed_data_folder_test.png)
5. **Declining an action:** a customer asks the assistant to approve their claim.
   ![The assistant declines an approval](screenshots/06_product_declines_an_approval.png)

The voice page also takes a deep link, which is handy for demos: `/?role=claims_executive|ST-003&q=...` asks the question on load.

## Built with

- **Models (free tiers only):**
  - Groq `openai/gpt-oss-120b`, `qwen/qwen3.8-27b` (also the vision reader) and `openai/gpt-oss-20b`;
  - Groq `whisper-large-v3` for the recorded call;
  - OpenRouter `:free` models as the last fallback;
  - `BAAI/bge-small-en-v1.5` embeddings through fastembed, run locally.
- **Libraries:** FastAPI, uvicorn, PyMuPDF, openpyxl, lxml, rank-bm25, numpy, sqlglot, the openai client, Tesseract OCR.
- **Cloud:** Google Cloud Run (asia-south1), built from the `Dockerfile`, with keys set as environment variables.
- **Voice:** the browser's Web Speech API, for both speech recognition and speech synthesis (`app/static/index.html`).
- **AI coding tool:** Claude Code.

---

*LaneSure General Insurance is a fictional company. Every name, number and record in this repository is synthetic.*
