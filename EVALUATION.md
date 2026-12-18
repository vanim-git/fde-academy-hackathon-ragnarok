# Evaluation

## Scorecard

**110 of 110** checked points on the live Cloud Run URL ([SCORECARD.md](SCORECARD.md)), with 44 of 44 scenarios handled:

| Level | Points |
|---|---|
| Level 1 | 7 of 7 |
| Level 2 | 28 of 28 |
| Level 3 | 51 of 51 |
| Level 4 | 24 of 24 |

Voice (D9, up to 4 points) is shown in the video.

No scenario fails. Two pass on the answer even though retrieval does not put the deciding clause in its top 5 (see below):

- **E9b**, the physical-survey question, is answered by the survey handler, which cites manual 4.7 from the parsed rules, not from retrieval.
- **F5**, the lost RC book, reaches manual 3.4 only by following circular LS/CL/2026/17's cross-reference to it, below rank 5.

These are the first places a reworded hidden question could slip.

## Retrieval

Retrieval is measured apart from the answers, with `eval/retrieval_eval.py`.

**Test set** (`eval/retrieval_set.jsonl`, 38 questions, each with the file and clause that decide it):

- **20 from the scenarios.** The gold source is taken from `scenarios/key.jsonl`: its `cite` pair (for example `Addon_Covers_Wording` and `N2`), or its non-database sources. Questions answered only from the database or by the calculator are left out, because retrieval does not decide them.
- **18 added (X1 to X18).** They cover the kinds of source the scenarios hit once or not at all: the Word SOP (5), the spreadsheets including the hidden multiplier sheet (5), the scanned circular (2), the image table inside the rate addendum (1), text PDFs such as the grievance policy and surveyor guidelines (4), and the FAQ (1). The gold for each was read from the document itself.
- **A hit** is a result whose source contains every part of a gold entry, matched the way `tools/score.py` matches sources.
- **The reworded column** asks the 20 scenario questions in the words of `eval/paraphrases.jsonl`.

| Retriever | recall@1 | recall@5 | recall@5, reworded scenarios |
|---|---|---|---|
| 1. BM25 only | 16/38 (42%) | 29/38 (76%) | 11/20 (55%) |
| 2. + domain synonyms (flatbed → towing, zero dep → nil depreciation, RC → registration certificate…) | 14/38 (37%) | 31/38 (82%) | 11/20 (55%) |
| 3. + dense embeddings (bge-small), fused by reciprocal rank | 16/38 (42%) | 30/38 (79%) | 13/20 (65%) |
| 4. + document-kind prior (wording and manual above bulletin and FAQ) | 14/38 (37%) | 31/38 (82%) | 17/20 (85%) |
| 5. + start-date wording preference | 15/38 (39%) | 33/38 (87%) | 18/20 (90%) |
| **6. Full context the model reads:** + claim-number metadata filter, governing-version sibling, cross-reference hop | **19/38 (50%)** | **34/38 (89%)** | **19/20 (95%)** |

**By kind of source** (row 6):

| Source type | Questions | recall@1 | recall@5 |
|---|---|---|---|
| text PDF | 18 | 9/18 (50%) | 14/18 (78%) |
| Word | 6 | 2/6 (33%) | 6/6 (100%) |
| spreadsheet | 5 | 2/5 (40%) | 5/5 (100%) |
| scan | 3 | 2/3 (67%) | 3/3 (100%) |
| image inside a PDF | 2 | 1/2 (50%) | 2/2 (100%) |
| image (field note, chat screenshot) | 2 | 2/2 (100%) | 2/2 (100%) |
| audio (helpline recording) | 1 | 1/1 (100%) | 1/1 (100%) |
| Markdown (FAQ) | 1 | 0/1 (0%) | 1/1 (100%) |

**Changes measured, before and after:**

- **Start-date wording preference (row 4 → 5).** Questions that give a date or say "today" weight the wording and addendum in force on that date. Recall@5 went from 31 to 33 of 38 (82% → 87%), and on the reworded scenarios from 17 to 18 of 20. Kept.
- **Claim-number metadata filter and cross-reference hop (row 5 → 6).** A question naming a claim first pulls that claim's own records: field notes, letters, chats, recordings. Recall@1 went from 15 to 19 of 38 (39% → 50%), and reworded recall@5 from 18 to 19 of 20. Kept.
- **Domain synonyms alone (row 1 → 2)** helped recall@5 (76% → 82%) but cost recall@1 (42% → 37%): the expansion words also match bulletins that repeat the rule. The document-kind prior and date preference win that back.

**Remaining misses at 5:**

- **F5, RC book → manual 3.4:** circulars about documents outrank it. The cross-reference hop adds it below rank 5, which is enough for the answer.
- **E2b at rank 7, and X16 at rank 6:** both just outside the top 5.
- **E9b, physical survey → manual 4.7:** the chat screenshot and wording F3 come first. The handler answers it correctly regardless.

Recall@1 is the weak spot. Several versions of the same clause (wording v3, v4 and v5) compete for the first place, so the correct clause often sits at rank 2 or 3. The model is given the top 5 to 8 results, so recall@5 is what decides the answers.

## Your own tests

There are **96 questions and checks** in `eval/`:

- **`paraphrases.jsonl` (53):** every scenario question reworded. Synonyms, a different sentence order, Hinglish and indirect asks (*"Which role can sign off the payable on CL-26-0002235?"*, *"With the zero dep cover, is depreciation on tyres waived?"*). It uses the same IDs, so `tools/score.py` checks it against the real key. I chose these because the hidden test rewords questions, and the first run of this set scored only 74 of 110.
- **`changed_data.py` (5 checks):** copies `data/` to a scratch folder, changes facts, points `DATA_DIR` at it, and checks that the answers follow. The changes:
  - a claim's status in the database;
  - five Pune claims moved from settled to rejected;
  - a garage's city tier;
  - the labour base rate in the spreadsheet (the tier column is a formula, and the multiplier is on a hidden sheet);
  - the Claims Executive approval limit in the Word SOP;
  - a document deleted.

  I chose these because the hidden test uses a changed data folder, and nothing about the kit may be hard-coded.
- **`retrieval_set.jsonl` (38):** the retrieval test set above.

One command runs all three:

```bash
bash eval/run_all.sh
```

Latest results: reworded set 110 of 110; changed data 5 of 5; retrieval as in the tables above.

## One improvement you measured

| What you changed | Points before | Points after | Kept? |
|---|---|---|---|
| Broader intent regexes plus an LLM intent classifier when no regex matches (in place of phrasings tuned to the scenarios), with prompt rules: a rule covers only its own subject, a table row needs the attribute it is keyed on, a cap counts only if the governing text states it | Reworded set: 74 of 110 (original: 110) | Reworded set: 110 of 110 (original: 110) | Yes |
| Prefer the two strong models, waiting up to 20 s, before falling back to gpt-oss-20b | Reworded F2 and F4: 0 of 4 | 4 of 4 | Yes |
| Start-date wording preference in retrieval | 110 of 110; recall@5 82% | 110 of 110; recall@5 87% | Yes: the same points, but the right version reaches the model on dated questions |
| A hint "LaneSure insures private cars only" in the prompt (to stop F4 matching a health wording) | — | — | No: it would break on a changed data folder that adds a product; the subject rule does the job in general terms |

## Anything else you measured (optional)

- **Answer time:**
  - Live URL, final deploy: median 231 ms across the 53 scenario questions; slowest 21 s (F5).
    - Four document questions (A4, D2, E10, F5) missed the cache on Cloud Run, most likely because embedding floats on x86 differ slightly from those on the Mac and flip near-tied ranks.
    - With gpt-oss-120b at its daily limit, those four went to qwen3.8-27b, which hit its per-minute token limit, and the strong-model wait (6–20 s) took over.
    - All four were still correct.
  - Uncached in-process, six new questions not in any test set: 0.0 to 1.7 s.
  - Every answer is inside the 60 s limit. The wait is capped so that an answer always leaves at least 15 s to spare.
- **Cost per answer:** ₹0. Only free tiers are used (Groq free, OpenRouter `:free`, local embeddings), and an identical request is answered from the cache.
- **Rate limits:** gpt-oss-120b on the Groq free tier allows 100 requests a day. Once that is used up, the chain serves from qwen3.8-27b, the second strong model, with no delay per call. The model is set aside for 30 minutes after a daily-limit error rather than retried each time.
