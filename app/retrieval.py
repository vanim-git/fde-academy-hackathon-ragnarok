"""Hybrid retrieval: BM25 + dense embeddings, fused by reciprocal rank, with status priors and
one-hop expansion along cross-references ("see Annexure C", "clause C4A", "section 4.6")."""
import os
import re

import numpy as np
from rank_bm25 import BM25Okapi

from config import CACHE_DIR

STOP = set("a an the of to in on for and or is are was were be by with at as it its this that what which who how "
           "do does did can could should would will shall may must i my me we our you your their there from "
           "under after before about into than then any all "
           # Hinglish function words
           "mere mera meri mein pe par hai hain agar kya kaise kab ka ki ke ko se toh bhi".split())

# Domain synonyms: everyday words a customer uses for terms the documents use.
SYN = {
    "tow": "towing", "towed": "towing", "flatbed": "towing", "hauled": "towing", "crane": "towing",
    "report": "intimate intimation", "reported": "intimate intimation", "inform": "intimate intimation",
    "zero": "nil depreciation", "dep": "depreciation", "zd": "nil depreciation add-on", "nil": "nil depreciation add-on",
    "rc": "registration certificate", "book": "certificate", "katega": "deducted depreciation",
    "kitna": "how much", "mere": "my", "tyre": "tyres tyre", "tyres": "tyres tyre",
    "bonus": "ncb no claim bonus", "ncb": "no claim bonus", "slab": "ncb",
    "deductible": "deductible excess", "excess": "deductible", "ev": "electric", "photos": "photographs",
    "photo": "photographs", "consumables": "consumables consumable", "hospitalisation": "hospitalisation",
    "spoiler": "spoiler fibreglass", "update": "update updates", "metro": "metro city",
}


def tok(text):
    words = re.findall(r"[a-z0-9₹][a-z0-9.,₹-]*[a-z0-9]|[a-z0-9]", text.lower())
    out = []
    for w in words:
        w = w.strip(".,")
        if w in STOP:
            continue
        out.append(w)
        if w.endswith("s") and len(w) > 3:
            out.append(w[:-1])
        if w in SYN:
            out += SYN[w].split()
    return out


PRIOR = {"in_force": 1.0, "under_review": 0.55, "draft": 0.45, "archived": 0.4, "other_insurer": 0.5,
         "unreadable": 0.8}

# Binding documents first: wordings decide, bulletins and FAQs only repeat.
KIND = {"wording": 1.15, "addon_wording": 1.15, "manual": 1.05, "sop": 1.05, "circular": 1.05, "bulletin": 0.85,
        "faq": 0.85, "brochure": 0.8, "csv": 0.7}

XREF = re.compile(r"(Annexure [A-E])|clause ([A-Z]{1,2}\d{1,2}[A-Z]?)|section (\d{1,2}\.\d{1,2})|"
                  r"(?:Manual|manual) (\d{1,2}\.\d{1,2})|paragraph (\d) of circular ([A-Z/0-9]+)")


class Retriever:
    def __init__(self, chunks):
        self.chunks = chunks
        self.bm25 = BM25Okapi([tok(c["text"] + " " + c["source"]) for c in chunks])
        self.emb = None
        try:
            if os.environ.get("NO_EMBED") != "1":
                from fastembed import TextEmbedding
                self.model = TextEmbedding("BAAI/bge-small-en-v1.5",
                                           cache_dir=os.environ.get("FASTEMBED_CACHE", str(CACHE_DIR / "fastembed")))
                self.emb = np.array(list(self.model.embed([c["text"][:1500] for c in chunks])))
        except Exception:
            self.emb = None

    def search(self, query, k=8, allow=None, expand=True, prefer=None):
        """allow(chunk) -> bool filters restricted chunks before ranking; prefer(chunk) -> weight re-ranks them."""
        n = len(self.chunks)
        ok = [allow(c) if allow else True for c in self.chunks]
        bm = self.bm25.get_scores(tok(query))
        ranks = {}
        order = [i for i in np.argsort(-bm) if ok[i] and bm[i] > 0][:50]
        for r, i in enumerate(order):
            ranks[i] = ranks.get(i, 0) + 1 / (60 + r)
        if self.emb is not None:
            qv = np.array(list(self.model.embed(["Represent this sentence for searching relevant passages: " + query])))[0]
            sim = self.emb @ qv
            order = [i for i in np.argsort(-sim) if ok[i]][:50]
            for r, i in enumerate(order):
                ranks[i] = ranks.get(i, 0) + 1 / (60 + r)
        scored = sorted(ranks, key=lambda i: -ranks[i] * PRIOR.get(self.chunks[i]["status"], 1.0)
                        * KIND.get(self.chunks[i]["kind"], 1.0) * (prefer(self.chunks[i]) if prefer else 1.0))
        top = scored[:k]
        if expand:
            top = self._expand(top, ok, k)
        return [self.chunks[i] for i in top]

    def _expand(self, top, ok, k):
        """Follow references in the top chunks to the chunk they point to (same document first)."""
        out = list(top)
        for i in top[:5]:
            c = self.chunks[i]
            for m in XREF.finditer(c["text"]):
                if m.group(1):
                    want = [j for j, x in enumerate(self.chunks) if x["name"] == c["name"] and x["label"].startswith(m.group(1))]
                elif m.group(2):
                    want = [j for j, x in enumerate(self.chunks) if x["name"] == c["name"] and x["label"] == f"clause {m.group(2)}"]
                elif m.group(3) or m.group(4):
                    sec = m.group(3) or m.group(4)
                    want = [j for j, x in enumerate(self.chunks) if x["kind"] == "manual" and x["label"] == f"section {sec}"]
                elif m.group(6):
                    want = [j for j, x in enumerate(self.chunks) if m.group(6).strip("/") in x["text"][:300] and x["kind"] == "circular"]
                else:
                    want = []
                for j in want[:4]:
                    if ok[j] and j not in out:
                        out.append(j)
        return out[: k + 6]
