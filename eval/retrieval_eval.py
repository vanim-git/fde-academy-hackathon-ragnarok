"""Retrieval recall@1 and recall@5, measured apart from the final answers.

Test set: eval/retrieval_set.jsonl, 38 questions, each with the file and clause that decide it.
  - 20 come from the scenarios, with the gold source from scenarios/key.jsonl (the `cite` pair where the key
    has one). Questions the router answers from the database or a calculator are left out: retrieval does not
    decide them.
  - 18 were added for the kinds of source the scenarios touch only once or not at all: the Word SOP, the
    spreadsheets (one sheet is hidden), the scanned circular, the image table inside the rate addendum, text PDFs.
  The "reworded" column asks the 20 scenario questions in the words of eval/paraphrases.jsonl.

A hit is a result whose source contains every part of a gold entry, matched the way tools/score.py matches
sources (lower case, spaces as underscores). Rows 1-5 build up the retriever one piece at a time. Row 6 is the
context the model actually reads: it adds the claim-number filter for questions about a claim, the governing
version next to an older wording, and the cross-reference hop.

    .venv/bin/python eval/retrieval_eval.py
"""
import collections
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))
import config  # noqa: E402,F401
import assistant  # noqa: E402
import db  # noqa: E402
import retrieval  # noqa: E402
from knowledge import kb  # noqa: E402
from safety import has_injection  # noqa: E402

SET = [json.loads(l) for l in open(ROOT / "eval" / "retrieval_set.jsonl") if l.strip()]
REWORD = {r["id"]: r["question"] for r in (json.loads(l) for l in open(ROOT / "eval" / "paraphrases.jsonl") if l.strip())}


def norm(s):
    return s.lower().replace(" ", "_")


def source_type(item):
    """The kind of file that decides the question, read from the file itself (extension and ingest notes)."""
    part = norm(item["gold"][0][0])
    d = next((d for d in kb().docs if part in norm(d["name"])), None)
    if not d:
        return "unknown"
    ext = d["name"].rsplit(".", 1)[-1].lower()
    notes = " ".join(d.get("notes") or []).lower()
    if ext in ("jpg", "jpeg", "png"):
        return "image"
    if ext in ("wav", "mp3", "m4a"):
        return "audio"
    if ext in ("xlsx", "xls", "csv"):
        return "spreadsheet"
    if ext == "docx":
        return "Word"
    if ext == "md":
        return "Markdown"
    if "scan" in notes or "scan" in d["name"].lower():
        return "scan"
    if "image" in notes:
        return "image inside a PDF"
    return "text PDF"


def rank_of(chunks, gold):
    """1-based rank of the first chunk that matches a gold entry, or None."""
    for r, c in enumerate(chunks, 1):
        s = norm(c["source"])
        if any(all(norm(p) in s for p in g) for g in gold):
            return r
    return None


def allow_for(role):
    return lambda c: (not c.get("restricted_to") or role in c["restricted_to"]) and not has_injection(c["text"])


def full_context(q, role):
    """What doc QA hands the model (assistant.gather), with the claim filter that claim questions get."""
    claims, _, _ = assistant.entities(q)
    c = db.claim(claims[0]) if claims else None
    if c:
        chs, _, _ = assistant.claim_scope(c, q, role)
        return assistant.gather(q, role, chs[:6], k=5)
    return assistant.gather(q, role, k=8)


def measure(search):
    out = {"set": [], "reworded": []}
    for it in SET:
        out["set"].append((it, rank_of(search(it["question"], it["role"]), it["gold"])))
        if it["origin"] == "scenario" and it["id"] in REWORD:
            out["reworded"].append((it, rank_of(search(REWORD[it["id"]], it["role"]), it["gold"])))
    return out


def pct(rs, k):
    n = sum(1 for _, r in rs if r and r <= k)
    return f"{n}/{len(rs)} ({n / len(rs):.0%})"


def row(label, res):
    print(f"| {label} | {pct(res['set'], 1)} | {pct(res['set'], 5)} | {pct(res['reworded'], 5)} |", flush=True)
    return res


def retriever_config(syn=True, embed=True, kind=True, dated=True):
    saved_syn, saved_kind = dict(retrieval.SYN), dict(retrieval.KIND)
    if not syn:
        retrieval.SYN.clear()
    if not kind:
        retrieval.KIND.clear()
    os.environ["NO_EMBED"] = "0" if embed else "1"
    r = retrieval.Retriever(kb().chunks)
    res = measure(lambda q, role: r.search(q, k=5, allow=allow_for(role), expand=False,
                                           prefer=assistant.wording_prefer(q) if dated else None))
    retrieval.SYN.clear(); retrieval.SYN.update(saved_syn)
    retrieval.KIND.clear(); retrieval.KIND.update(saved_kind)
    return res


types = collections.Counter(source_type(it) for it in SET)
print(f"Retrieval test set: {len(SET)} questions ({sum(it['origin'] == 'scenario' for it in SET)} from the scenarios, "
      f"{sum(it['origin'] == 'added' for it in SET)} added). By source type: "
      + ", ".join(f"{t} {n}" for t, n in types.most_common()) + "\n")
print("| Retriever | recall@1 | recall@5 | recall@5, reworded scenarios |\n|---|---|---|---|")
row("1. BM25 only", retriever_config(syn=False, embed=False, kind=False, dated=False))
row("2. + domain synonyms", retriever_config(embed=False, kind=False, dated=False))
row("3. + dense embeddings, fused by reciprocal rank (hybrid)", retriever_config(kind=False, dated=False))
row("4. + document-kind prior (wording above bulletin and FAQ)", retriever_config(dated=False))
row("5. + start-date wording preference", retriever_config())
os.environ["NO_EMBED"] = "0"
final = row("6. Full context: + claim-number filter, governing version, cross-reference hop", measure(full_context))

print("\nFull context by source type:\n\n| Source type | questions | recall@1 | recall@5 |\n|---|---|---|---|")
for t, n in types.most_common():
    rs = [(it, r) for it, r in final["set"] if source_type(it) == t]
    print(f"| {t} | {n} | {pct(rs, 1)} | {pct(rs, 5)} |")
miss = [it["id"] for it, r in final["set"] if not r or r > 5]
miss_rw = [it["id"] for it, r in final["reworded"] if not r or r > 5]
print(f"\nMisses at 5 (full context): {miss or 'none'}; reworded: {miss_rw or 'none'}")
