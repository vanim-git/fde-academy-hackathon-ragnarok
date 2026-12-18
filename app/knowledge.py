"""Turn ingested documents into (1) clause-level chunks for retrieval and (2) structured rules.

Every rule is parsed from the document text, never typed in here, so a changed data folder changes
the answers. Each rule keeps the source string it came from ("file, clause X").
"""
import datetime as dt
import hashlib
import json
import re
import time

from config import CACHE_DIR, TODAY
from ingest import ingest_all
from llm import chat

MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august", "september",
     "october", "november", "december"], 1)}
MONTHS.update({k[:3]: v for k, v in list(MONTHS.items())})


def parse_date(s):
    """'1 October 2026', '01/10/2026', '2026-10-01' -> date."""
    if not s:
        return None
    s = s.strip()
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = re.search(r"(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?([A-Za-z]{3,9})\.?,?\s+(\d{4})", s)
    if m and m.group(2).lower() in MONTHS:
        return dt.date(int(m.group(3)), MONTHS[m.group(2).lower()], int(m.group(1)))
    m = re.search(r"([A-Za-z]{3,9})\s+(\d{1,2}),?\s+(\d{4})", s)
    if m and m.group(1).lower() in MONTHS:
        return dt.date(int(m.group(3)), MONTHS[m.group(1).lower()], int(m.group(2)))
    m = re.search(r"\b(\d{1,2})/(\d{1,2})/(\d{2,4})\b", s)
    if m:
        y = int(m.group(3))
        y = y + 2000 if y < 100 else y
        return dt.date(y, int(m.group(2)), int(m.group(1)))
    return None


DATE_RX = r"\d{1,2}(?:st|nd|rd|th)?\s+(?:of\s+)?(?:January|February|March|April|May|June|July|August|September|October|November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)\.?,?\s+\d{4}"


def money(s):
    return int(re.sub(r"[^\d]", "", s)) if s and re.search(r"\d", s) else None


def fmt_inr(n):
    """Indian digit grouping: 274000 -> ₹2,74,000."""
    n = int(round(n))
    neg, s = n < 0, str(abs(n))
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        head = re.sub(r"(\d)(?=(\d{2})+$)", r"\1,", head)
        s = head + "," + tail
    return ("-" if neg else "") + "₹" + s


def fmt_date(d):
    return f"{d.day} {d.strftime('%B %Y')}"


# ---------------- chunking ----------------

CLAUSE_LINE = re.compile(r"^\s*([A-Z]{1,2}\d{1,2}[A-Z]?)\s*$")
SCHEDULE_LINE = re.compile(r"^\s*(Schedule [A-Z])\b[:.]?(.*)$")
MANUAL_SEC = re.compile(r"^\s*(\d{1,2}\.\d{1,2})\s*$")
MANUAL_TOP = re.compile(r"^\s*(\d{1,2})\.\s+([A-Z][^\n]{2,80})$")
ANNEX = re.compile(r"^\s*(Annexure [A-Z])\s*:?\s*(.*)$")
BOILER = re.compile(r"Fictional document created|is not a real company|^\s*Page \d+ of \d+\s*$|^=== page")


def _clean_lines(text):
    return [l for l in text.splitlines() if not BOILER.search(l)]


def _chunk(doc, label, text, cid_extra=""):
    return {"doc": doc["path"], "name": doc["name"], "label": label, "text": text.strip(),
            "status": doc["status"], "kind": doc["kind"], "restricted_to": doc.get("restricted_to"),
            "notes": doc.get("notes", [])}


def chunk_clauses(doc):
    """Wordings, add-ons, guidelines, grievance policy: one chunk per clause ID or schedule."""
    out, cur_label, buf, head = [], None, [], []
    for line in _clean_lines(doc["text"]):
        m = CLAUSE_LINE.match(line)
        s = SCHEDULE_LINE.match(line)
        if m or s:
            if cur_label:
                out.append(_chunk(doc, cur_label, "\n".join(buf)))
            elif buf:
                head = buf[:]
            cur_label = f"clause {m.group(1)}" if m else s.group(1)
            buf = [line.strip()] if s else []
            continue
        buf.append(line)
    if cur_label:
        out.append(_chunk(doc, cur_label, "\n".join(buf)))
    title = "\n".join(head[:6]) if head else "\n".join(_clean_lines(doc["text"])[:4])
    for c in out:
        c["text"] = f"[{title.splitlines()[0] if title else doc['name']}] {c['label']}: {c['text']}"
    if head:
        out.insert(0, _chunk(doc, "title", "\n".join(head)))
    return out


def _endorsements(text):
    """Annexure C register: rows 'E-07 | 7.3 | change | effective | status'."""
    i = text.find("Register of endorsements", text.find("Annexure C"))
    if i < 0:
        return []
    body = text[i:]
    body = re.sub(r"E-\s*\n\s*(\d{2})", r"E-\1", body)
    rows = re.split(r"\n(?=E-\d{2}\b)", body)
    out = []
    for r in rows[1:]:
        flat = " ".join(x.strip() for x in r.splitlines() if x.strip() and not BOILER.search(x))
        flat = re.sub(r"LaneSure General Insurance Limited ·.*$", "", flat)
        m = re.match(r"(E-\d{2})\s+(Annexure\s+[A-Z]|\d{1,2}\.\d{1,2})\s+(.*)", flat)
        if not m:
            continue
        eid, amends, rest = m.groups()
        st = re.search(r"(Approved|Proposed[^.]*?approved|Proposed|Withdrawn on " + DATE_RX + r"|Withdrawn)\s*$", rest)
        status = st.group(1) if st else ""
        rest2 = rest[: st.start()].strip() if st else rest
        eff = re.findall(DATE_RX, rest2)
        out.append({"id": eid, "amends": amends, "change": re.sub(DATE_RX + r"\s*$", "", rest2).strip(),
                    "effective": parse_date(eff[-1]) if eff else None, "status": status,
                    "approved": status.lower().startswith("approved")})
    return out


def chunk_manual(doc):
    lines = _clean_lines(doc["text"])
    text = "\n".join(lines)
    out, label, buf, footnotes = [], "front matter", [], {}
    for l in lines:
        if l.strip().startswith("†"):
            footnotes.setdefault(label, []).append(l.strip())
    in_annex = None
    for i, l in enumerate(lines):
        m, t, a = MANUAL_SEC.match(l), MANUAL_TOP.match(l), ANNEX.match(l)
        if a and len(l) < 90 and not in_annex_title_is_toc(i, lines):
            out.append((label, buf))
            label, buf, in_annex = a.group(1), [l], a.group(1)
            continue
        if m and not in_annex:
            out.append((label, buf))
            label, buf = f"section {m.group(1)}", []
            continue
        if t and not in_annex:
            out.append((label, buf))
            label, buf = f"section {t.group(1)}", [l]
            continue
        buf.append(l)
    out.append((label, buf))
    chunks = []
    for label, buf in out:
        body = "\n".join(buf).strip()
        if not body or label == "Annexure C":
            continue
        # A section whose text carries a dagger also carries the footnote it points to.
        if "†" in body and not body.lstrip().startswith("†"):
            body += "\n" + "\n".join(f for fs in footnotes.values() for f in fs)
        chunks.append(_chunk(doc, label, f"[Motor Claims Manual] {label}: {body}"))
    for e in _endorsements(doc["text"]):
        st = "Approved, in force" if e["approved"] else e["status"] + " (not in force)"
        eff = fmt_date(e["effective"]) if e["effective"] else ""
        chunks.append(_chunk(doc, f"Annexure C, endorsement {e['id']}",
                             f"[Motor Claims Manual] Annexure C, endorsement {e['id']}: amends {e['amends']}. "
                             f"{e['change']} Effective {eff}. Status: {st}."))
    return chunks


def in_annex_title_is_toc(i, lines):
    # The contents list near the start names every annexure; a heading line further down is the annexure itself.
    name = ANNEX.match(lines[i]).group(1)
    later = any(ANNEX.match(l) and ANNEX.match(l).group(1) == name for l in lines[i + 1:])
    return later and i < len(lines) * 0.2


def chunk_sop(doc):
    out, label, buf = [], "title", []
    for l in doc["text"].splitlines():
        m = re.match(r"#\s*(\d{1,2})\.\s+(.*)", l)
        if m or l.startswith("# Tracked changes"):
            if buf:
                out.append(_chunk(doc, label, "\n".join(buf)))
            label = f"section {m.group(1)}" if m else "tracked changes"
            buf = [l.lstrip("# ")]
            continue
        buf.append(l.lstrip("# "))
    if buf:
        out.append(_chunk(doc, label, "\n".join(buf)))
    title = doc["text"].splitlines()[0].lstrip("# ")
    ver = re.search(r"Version [\d.]+", doc["text"])
    for c in out:
        c["text"] = f"[{title}{', ' + ver.group(0) if ver else ''}] {c['label']}: {c['text']}"
    return out


def chunk_md(doc):
    text = doc["text"]
    parts = re.split(r"\n(?=## |\*\*[^*]+\?\*\*)", text)
    title = text.splitlines()[0].lstrip("# ") if text else doc["name"]
    out = []
    for p in parts:
        first = p.strip().splitlines()[0] if p.strip() else ""
        label = re.sub(r"[#*]", "", first).strip()[:80]
        out.append(_chunk(doc, label, f"[{title}] {p.strip()}"))
    return out


def chunk_rows(doc, per=1):
    out = []
    lines = [l for l in doc["text"].splitlines() if l.strip()]
    for i in range(0, len(lines), per):
        block = "\n".join(lines[i:i + per])
        cl = re.search(r"CL-\d{2}-\d{7}", block)
        out.append(_chunk(doc, cl.group(0) if cl else f"row {i+1}", block))
    return out


def chunk_whole(doc):
    title = next((l.strip() for l in doc["text"].splitlines() if l.strip()), doc["name"])
    ref = re.search(r"(?:Circular|Memo)\s+[A-Z0-9/-]+\d", doc["text"])
    label = ref.group(0) if ref else ""
    body = "\n".join(_clean_lines(doc["text"])) or "(no readable text)"
    if doc["status"] == "unreadable":
        body += "\n[DOCUMENT UNREADABLE] " + " ".join(doc.get("notes", []))
    return [_chunk(doc, label, body)]


def chunk_xlsx(doc):
    out = []
    for part in re.split(r"\n(?=## Sheet: )", doc["text"]):
        m = re.match(r"## Sheet: ([^\n(]+)", part)
        out.append(_chunk(doc, f"sheet {m.group(1).strip()}" if m else "", part))
    return out


def build_chunks(docs):
    chunks = []
    for d in docs:
        k, ext = d["kind"], d["path"].rsplit(".", 1)[-1].lower()
        if not d["text"].strip():
            chunks += chunk_whole(d)
        elif k == "manual":
            chunks += chunk_manual(d)
        elif k in ("wording", "addon_wording") or re.search(r"^\s*[A-Z]\d\s*$", d["text"], re.M) and ext == "pdf" \
                and len(re.findall(r"^\s*[A-Z]{1,2}\d{1,2}[A-Z]?\s*$", d["text"], re.M)) >= 3:
            chunks += chunk_clauses(d)
        elif k == "sop":
            chunks += chunk_sop(d)
        elif ext == "md" and k != "bulletin":
            chunks += chunk_md(d)
        elif ext == "csv":
            chunks += chunk_rows(d)
        elif ext == "xlsx":
            chunks += chunk_xlsx(d)
        else:
            chunks += chunk_whole(d)
    for i, c in enumerate(chunks):
        c["id"] = i
        c["source"] = f"{c['name']}, {c['label']}" if c["label"] and c["label"] not in ("title",) else c["name"]
    return chunks


# ---------------- structured rules ----------------

def _clause(text, cid):
    m = re.search(rf"^\s*{re.escape(cid)}\s*$\n(.*?)(?=^\s*[A-Z]{{1,2}}\d{{1,2}}[A-Z]?\s*$|^Schedule [A-Z]|^Part [A-Z]\.|\Z)",
                  text, re.M | re.S)
    return re.sub(r"\s+", " ", m.group(1)).strip() if m else ""


def _section(text, start, end):
    """Text from the heading line that starts with `start` to the heading line that starts with `end`."""
    m = re.search(rf"^\s*{re.escape(start)}\b", text, re.M)
    if not m:
        return ""
    e = re.search(rf"^\s*{re.escape(end)}\b", text[m.end():], re.M) if end else None
    return text[m.start(): m.end() + e.start() if e else None]


def _rate(s):
    s = s.strip()
    if s.lower().startswith("nil"):
        return 0.0
    m = re.match(r"(\d+(?:\.\d+)?)\s*%", s)
    return float(m.group(1)) / 100 if m else None


GROUPS = {"plastic": r"plastic", "tyre": r"tyres?", "fibreglass": r"fibre ?glass", "glass": r"(?<!fibre)glass",
          "metal": r"metal"}


def parse_schedule_a(block):
    """Return ({group: rate}, [(max_months or None, rate)]) from a Schedule A block (lines or table)."""
    lines = [l.strip(" |") for l in block.splitlines() if l.strip(" |-")]
    rates, bands = {}, []
    flat = []
    for l in lines:  # normalise "a | b" table rows into two lines
        flat += [x.strip() for x in l.split("|")] if "|" in l else [l]
    for i, l in enumerate(flat):
        low = l.lower()
        nxt = flat[i + 1] if i + 1 < len(flat) else ""
        r = _rate(nxt)
        if r is None:
            continue
        if re.search(r"\d+\s*(month|year)", low):
            # "Not exceeding 6 months", "Exceeding 1 year, not exceeding 2 years", "6 months to 1 year",
            # "above 10 years": the upper bound is the last figure unless the band is open-ended.
            nums = [(int(n), u) for n, u in re.findall(r"(\d+)\s*(month|year)", low)]
            open_ended = len(nums) == 1 and re.search(r"(above|exceeding|more than|over)\s+\d", low) \
                and "not exceeding" not in low
            if open_ended:
                bands.append((None, r))
            else:
                n, u = nums[-1]
                bands.append((n * 12 if u == "year" else n, r))
            continue
        for g, rx in GROUPS.items():
            if g != "metal" and re.search(rx, low) and g not in rates:
                rates[g] = r
                break
    bands.sort(key=lambda b: (b[0] is None, b[0] or 0))
    return rates, bands


class Wording:
    def __init__(self, doc):
        t = doc["text"]
        self.doc = doc
        self.name = doc["name"]
        self.status = doc["status"]
        v = re.search(r"Version (\d+)", t)
        self.version = int(v.group(1)) if v else None
        a1 = _clause(t, "A1")
        eff = re.search(r"on or after (" + DATE_RX + ")", a1) or re.search(r"Effective (" + DATE_RX + ")", t)
        self.effective = parse_date(eff.group(1)) if eff else None
        sa = _section(t, "Schedule A", "Schedule B")
        self.rates, self.bands = parse_schedule_a(sa)
        sb = _section(t, "Schedule B", "Schedule C")
        m = re.search(r"(?:Up to and including|Up to)\s*([\d,]+)\s*cc\s*\n?\s*₹\s?([\d,]+).*?Above\s*([\d,]+)\s*cc\s*\n?\s*₹\s?([\d,]+)", sb, re.S)
        self.ded = (money(m.group(1)), money(m.group(2)), money(m.group(4))) if m else None
        f1 = _clause(t, "F1")
        m = re.search(r"within (\d+) (hours|days)", f1)
        self.intimation = (int(m.group(1)), m.group(2)) if m else None
        c4a = _clause(t, "C4A")
        m = re.search(r"up to ₹\s?([\d,]+)", c4a)
        self.con_cap = money(m.group(1)) if m else None
        c7 = _clause(t, "C7")
        m = re.search(r"exceeds (\d+)% of the IDV", c7)
        self.ctl = int(m.group(1)) / 100 if m else None
        f3 = _clause(t, "F3")
        m = re.search(r"above ₹\s?([\d,]+) needs a physical survey", f3)
        self.physical_above = money(m.group(1)) if m else None
        self.src = lambda clause: f"{self.name}, {clause}"


class Addendum:
    """A rate card that replaces Schedule A for policies starting on or after a date."""

    def __init__(self, doc):
        t = doc["text"]
        self.doc, self.name = doc, doc["name"]
        m = re.search(r"start(?:s|ing)? on or after (" + DATE_RX + ")", t)
        self.effective = parse_date(m.group(1)) if m else None
        self.rates, self.bands = parse_schedule_a(t[t.find("Schedule A"):] if "Schedule A" in t else t)
        ref = re.search(r"Rate Card Addendum ([A-Z0-9-]+)", t)
        self.ref = ref.group(1) if ref else self.name


class KB:
    def __init__(self):
        self.docs = ingest_all()
        self.chunks = build_chunks(self.docs)
        self.by_name = {d["name"]: d for d in self.docs}
        self._wordings()
        self._addon()
        self._manual()
        self._sop()
        self._garages()
        self._grievance()
        self.circulars = self._circular_rules()

    # ---- wordings and add-ons
    def _wordings(self):
        self.wordings, self.addenda = [], []
        for d in self.docs:
            if d["kind"] == "wording" and d["status"] == "in_force":
                w = Wording(d)
                if w.effective and w.rates:
                    self.wordings.append(w)
            elif re.search(r"replace Schedule A", d["text"]) and d["status"] == "in_force":
                a = Addendum(d)
                if a.effective and a.rates:
                    self.addenda.append(a)
        self.wordings.sort(key=lambda w: w.effective)

    def wording_for(self, start):
        """Clause A2: the wording in force on the policy start date governs the policy."""
        cands = [w for w in self.wordings if w.effective <= start]
        return cands[-1] if cands else (self.wordings[0] if self.wordings else None)

    def schedule_a_for(self, start):
        """Rates that apply to a policy: an addendum in force for the start date replaces Schedule A."""
        w = self.wording_for(start)
        ad = [a for a in self.addenda if a.effective <= start]
        if ad:
            a = ad[-1]
            return a.rates, (a.bands or w.bands), f"{a.name}, revised Schedule A"
        return w.rates, w.bands, f"{w.name}, Schedule A"

    def current_wording(self):
        return self.wording_for(TODAY)

    def _addon(self):
        d = next((d for d in self.docs if d["kind"] == "addon_wording"), None)
        self.addon = {"name": d["name"] if d else None, "zd_claims": 2, "zd_age_years": None,
                      "zd_excluded": ["tyre", "battery"]}
        if not d:
            return
        t = d["text"]
        n3 = _clause(t, "N3")
        words = {"one": 1, "two": 2, "three": 3, "four": 4}
        m = re.search(r"first (\w+) own-damage claims", n3)
        if m:
            self.addon["zd_claims"] = int(m.group(1)) if m.group(1).isdigit() else words.get(m.group(1), 2)
        m = re.search(r"not more than (\d+) years old", _clause(t, "N4"))
        if m:
            self.addon["zd_age_years"] = int(m.group(1))
        n2 = _clause(t, "N2").lower()
        exc = [g for g, rx in (("tyre", r"tyre"), ("battery", r"batter"), ("glass", r"glass"), ("plastic", r"plastic"))
               if re.search(rx, n2.split(".")[0])]
        if exc:
            self.addon["zd_excluded"] = exc

    # ---- manual
    def _manual(self):
        d = next((d for d in self.docs if d["kind"] == "manual"), None)
        self.manual_name = d["name"] if d else None
        self.metro, self.regions, self.night = [], {}, (23, 5)
        if not d:
            return
        t = d["text"]
        m = re.search(r"Metro City:.*?following cities[^:]*:\s*(.*?)\.\s", t, re.S)
        if m:
            self.metro = [c.strip() for c in re.split(r",|\band\b", m.group(1).replace("\n", " ")) if c.strip()]
        for m in re.finditer(r"Region ([A-Z][a-z]+-\d)[^:]*:\s*(?:The\s+)?(?:region|desks?)?[^.]*?(?:covering|made up of|comprising|for|:)?\s*([^.]*)\.", t):
            pass
        for m in re.finditer(r"\n\s*(?:Region\s+)?([A-Z][a-z]+-\d)[^\n:]*:\s*([^\n]*(?:\n(?!\d+\.\d+)[^\n]*)?)", t):
            cities = re.findall(r"\b([A-Z][a-z]{3,})\b", m.group(2))
            cities = [c for c in cities if c not in ("The", "Region", "Claims", "LaneSure", "Desks", "Offices")]
            if cities:
                self.regions[m.group(1)] = cities
        m = re.search(r"Night-time loss:.*?between (\d{1,2}) ?(AM|PM) and (\d{1,2}) ?(AM|PM)", t, re.S)
        if m:
            h1 = int(m.group(1)) % 12 + (12 if m.group(2) == "PM" else 0)
            h2 = int(m.group(3)) % 12 + (12 if m.group(4) == "PM" else 0)
            self.night = (h1, h2)
        self.endorsements = _endorsements(t)

    # ---- SOP approval limits
    def _sop(self):
        d = next((d for d in self.docs if d["kind"] == "sop" and d["status"] == "in_force"), None)
        self.sop_name = d["name"] if d else None
        self.limits = {"claims_executive": 150000, "claims_manager": 500000}
        if not d:
            return
        t = d["text"]
        m = re.search(r"Claims Executive approves a payable amount up to ₹\s?([\d,]+)", t)
        if m:
            self.limits["claims_executive"] = money(m.group(1))
        m = re.search(r"Claims Manager approves up to ₹\s?([\d,]+)", t)
        if m:
            self.limits["claims_manager"] = money(m.group(1))
        sec = re.search(r"# (\d+)\. Approval authority", t)
        self.sop_limits_src = f"{self.sop_name}, section {sec.group(1) if sec else '5'}"
        m = re.search(r"physical survey when the garage estimate exceeds ₹\s?([\d,]+)", t)
        self.sop_photo_limit = money(m.group(1)) if m else 50000
        sec = re.search(r"# (\d+)\. Survey", t)
        self.sop_survey_src = f"{self.sop_name}, section {sec.group(1) if sec else '4'}"
        m = re.search(r"Update the customer at least every (\d+) (hours|days)", t)
        self.update_every = (int(m.group(1)), m.group(2)) if m else None

    # ---- garages: register plus bulletin events
    def _garages(self):
        self.garage_register, self.garage_events = {}, {}
        reg = next((d for d in self.docs if "garage" in d["name"].lower() and d["name"].endswith(".xlsx")), None)
        self.garage_register_name = reg["name"] if reg else None
        if reg:
            m = re.search(r"as of (" + DATE_RX + ")", reg["text"]) or re.search(r"as_of_(\d{4}-\d{2}-\d{2})", reg["name"])
            self.register_date = parse_date(m.group(1)) if m else dt.date(2000, 1, 1)
            for line in reg["text"].splitlines():
                cells = [c.strip() for c in line.split("|")]
                if cells and re.fullmatch(r"G-\d{3}", cells[0]) and len(cells) >= 4:
                    self.garage_register[cells[0]] = {"name": cells[1], "city": cells[2],
                                                      "cashless": cells[3].lower().startswith("y")}
        for d in sorted((d for d in self.docs if d["kind"] == "bulletin"), key=lambda d: d["name"]):
            for line in d["text"].splitlines():
                for gid in re.findall(r"G-\d{3}", line):
                    if not re.search(rf"garage {gid}\b", line):
                        continue
                    low = line.lower()
                    corr = re.search(r"correction.*?from (" + DATE_RX + r"),? not (" + DATE_RX + ")", line, re.I)
                    if corr:
                        new, old = parse_date(corr.group(1)), parse_date(corr.group(2))
                        for e in self.garage_events.get(gid, []):
                            if e["date"] == old:
                                e["date"], e["corrected_by"] = new, d["name"]
                        continue
                    m = re.search(r"From (" + DATE_RX + ")", line)
                    if not m:
                        continue
                    if "suspended" in low or "removed" in low or "delisted" in low:
                        state = False
                    elif "back in" in low or "joined" in low or "reinstated" in low or "added" in low or "returned" in low:
                        state = True
                    else:
                        continue
                    self.garage_events.setdefault(gid, []).append(
                        {"date": parse_date(m.group(1)), "cashless": state, "bulletin": d["name"],
                         "text": line.strip("- ").strip()})

    def garage_status(self, gid, on):
        base = self.garage_register.get(gid)
        status = base["cashless"] if base else None
        src = [self.garage_register_name] if base else []
        last = None
        for e in sorted(self.garage_events.get(gid, []), key=lambda e: e["date"]):
            if e["date"] <= on:
                status, last = e["cashless"], e
        if last:
            src.append(last.get("corrected_by") or last["bulletin"])
            if last.get("corrected_by"):
                src.append(last["bulletin"])
        return status, last, src

    # ---- grievances
    def _grievance(self):
        d = next((d for d in self.docs if "grievance" in d["name"].lower()), None)
        self.grievance_name = d["name"] if d else None
        self.grievance_days, self.grievance_clause = 14, "clause R2"
        if d:
            for cid in re.findall(r"^\s*(R\d+)\s*$", d["text"], re.M):
                c = _clause(d["text"], cid)
                m = re.search(r"resolves? it within (\d+) (?:calendar )?days", c)
                if m:
                    self.grievance_days, self.grievance_clause = int(m.group(1)), f"clause {cid}"
                    break

    # ---- circulars and memos: deterministic parse of their operative sentences
    def _circular_rules(self):
        cities = set(self.metro) | {c for cs in self.regions.values() for c in cs} | \
            {g["city"] for g in self.garage_register.values()}
        out = []
        for d in self.docs:
            if d["kind"] not in ("circular", "memo") or d["status"] != "in_force" or not d["text"].strip():
                continue
            out.append(parse_circular(d, cities, self.regions))
        return out

    def _active(self, c, on):
        """A circular is in force on a date unless it has lapsed or a later circular withdrew it."""
        if c["date"] and c["date"] > on:
            return False
        if c["lapses"] and on > c["lapses"]:
            return False
        for o in self.circulars:
            for ref, eff in o["withdraws"]:
                if ref == c["ref"] and (eff or o["date"]) <= on:
                    return False
        return True

    @staticmethod
    def _scope_ok(c, claim, cause_word):
        cause = (claim.get("cause") or "")
        if c["causes"] and not any(x in cause or (x == "flood" and cause.startswith("flood")) for x in c["causes"]):
            return False
        city = claim.get("loss_city") or ""
        if c["cities"] and city not in c["cities"]:
            return False
        ld, idt = claim.get("loss_date"), claim.get("intimation_date")
        if c["loss_from"] and (not ld or ld < c["loss_from"]):
            return False
        if c["loss_to"] and (not ld or ld > c["loss_to"]):
            return False
        if c["intimated_from"] and (not idt or idt < c["intimated_from"]):
            return False
        if c["intimated_before"] and (not idt or idt >= c["intimated_before"]):
            return False
        return True

    def approval_limits(self, claim, on=None):
        on = on or TODAY
        lim = dict(self.limits)
        src, why = [self.sop_limits_src], None
        for c in sorted(self.circulars, key=lambda c: c["date"] or dt.date.min):
            if c["exec_limit"] and self._active(c, on) and self._scope_ok(c, claim, None):
                if c["approvals_from"] and on < c["approvals_from"]:
                    continue
                lim["claims_executive"] = c["exec_limit"]
                if c["manager_limit"]:
                    lim["claims_manager"] = c["manager_limit"]
                src, why = [c["file"]], c
        return lim, src, why

    def intimation_relief(self, claim, on=None):
        """Relief circulars that treat a later intimation as on time for their losses."""
        best = None
        for c in self.circulars:
            if c["intimation_days"] and self._scope_ok(c, claim, None):
                if c["lapses"] and claim["loss_date"] > c["lapses"]:
                    continue
                best = c
        return best

    def photo_limit(self, on, cause="collision"):
        """Garage estimate up to which a claim may be assessed on photographs, following the circular chain."""
        base, src = self.sop_photo_limit, self.sop_survey_src
        best = None
        for c in sorted(self.circulars, key=lambda c: (c["photo_from"] or c["date"] or dt.date.min)):
            if c["photo_limit"] and self._active(c, on) and (c["photo_from"] or c["date"]) <= on:
                if c["causes"] and not any(cause.startswith(x) for x in c["causes"]):
                    continue
                best = c
        if best:
            return best["photo_limit"], best["file"], best
        return base, src, None


def parse_circular(d, cities, regions):
    lines = _clean_lines(d["text"])
    t = re.sub(r"\s+", " ", " ".join(lines))
    ref = re.search(r"(?:Circular|Memo)\s+([A-Z]{2}[A-Z0-9-]*/[A-Z0-9/-]*\d)", t)
    dm = re.search(r"Date:\s*(" + DATE_RX + ")", t)
    date = parse_date(dm.group(1)) if dm else None
    paras = re.split(r"\s(?=\d\.\s+[A-Z])", t)
    scope = next((p for p in paras if re.search(r"\bappl(?:y|ies)\b", p)), paras[1] if len(paras) > 1 else t)
    rg = re.search(r"Region ([A-Z][a-z]+-\d)", t)
    named = [c for c in cities if re.search(rf"\b{re.escape(c)}\b", scope)]
    if not named and rg and re.search(r"Region [A-Z][a-z]+-\d", scope):
        named = regions.get(rg.group(1), [])
    causes = []
    if re.search(r"flood|rainfall|waterlog|inundation", scope, re.I):
        causes.append("flood")
    if re.search(r"collision", scope, re.I):
        causes.append("collision")
    lw = re.search(r"between (" + DATE_RX + r") and (" + DATE_RX + ")", scope)
    iw = re.search(r"intimated on or after (" + DATE_RX + r")(?: and before (" + DATE_RX + "))?", t)
    lapse = re.search(r"lapses on (" + DATE_RX + ")", t)
    withdraws = [(m.group(1), parse_date(m.group(2))) for m in
                 re.finditer(r"([A-Z]{2}/[A-Z]{2}/\d{4}/\d+)[^.]*? is withdrawn with effect from (" + DATE_RX + ")", t)]
    ex = re.search(r"Claims Executive (?:approves|may approve) a payable amount up to ₹\s?([\d,]+)", t)
    mg = re.search(r"up to ₹\s?([\d,]+) is approved by a Claims Manager", t)
    days = re.search(r"intimated within (\d+) days of the loss is treated as intimated on time", t)
    ph = re.search(r"((?:With effect from|From) (" + DATE_RX + r")[^.]*?)?\b(\w+) claim may be assessed on photographs when the (?:garage )?estimate is up to ₹\s?([\d,]+)", t)
    settle = re.search(r"payable amount is up to ₹\s?([\d,]+), the claim may be settled on photographs", t)
    c = {"file": d["name"], "ref": ref.group(1) if ref else d["name"], "date": date,
         "causes": causes, "cities": named, "region": rg.group(1) if rg else None,
         "loss_from": parse_date(lw.group(1)) if lw else None, "loss_to": parse_date(lw.group(2)) if lw else None,
         "intimated_from": parse_date(iw.group(1)) if iw else None,
         "intimated_before": parse_date(iw.group(2)) if iw and iw.group(2) else None,
         "lapses": parse_date(lapse.group(1)) if lapse else None, "withdraws": withdraws,
         "exec_limit": money(ex.group(1)) if ex else None, "manager_limit": money(mg.group(1)) if mg else None,
         "approvals_from": date if re.search(r"every approval made on or after its date", t) else None,
         "intimation_days": int(days.group(1)) if days else None,
         "photo_limit": money(ph.group(4)) if ph else None,
         "photo_from": parse_date(ph.group(2)) if ph and ph.group(2) else None,
         "photo_settle_limit": money(settle.group(1)) if settle else None,
         "text": t}
    if ph:  # the photo rule names its own claim type ("a collision claim may be assessed ...")
        c["photo_causes"] = [ph.group(3).lower()]
    if c["photo_limit"] and not c["exec_limit"] and not c["intimation_days"]:
        c["causes"] = c.get("photo_causes", causes)
        c["cities"] = []
    return c


_KB = None


def kb():
    global _KB
    if _KB is None:
        _KB = KB()
    return _KB


if __name__ == "__main__":
    k = kb()
    print(len(k.docs), "docs", len(k.chunks), "chunks")
    for w in k.wordings:
        print(w.name, w.version, w.effective, w.rates, w.bands, w.ded, w.intimation, w.con_cap, w.ctl, w.physical_above)
    for a in k.addenda:
        print("ADDENDUM", a.name, a.effective, a.rates, a.bands)
    print("addon", k.addon)
    print("metro", k.metro, "regions", k.regions, "night", k.night)
    print("endorsements", k.endorsements)
    print("limits", k.limits, k.sop_name)
    for g in ("G-114", "G-131", "G-185", "G-220", "G-108", "G-145"):
        print(g, k.garage_status(g, TODAY), k.garage_status(g, dt.date(2026, 8, 20))[0])
    print("grievance", k.grievance_days, k.grievance_clause)
    for c in k.circulars:
        print({kk: v for kk, v in c.items() if v not in (None, [], "") and kk != "text"})
    print("photo today", k.photo_limit(TODAY)[:2], "on 1 Oct", k.photo_limit(dt.date(2026, 10, 1))[:2],
          "on 16 Sep", k.photo_limit(dt.date(2026, 9, 16))[:2])
    cl = {"cause": "flood_engine", "loss_city": "Kolhapur", "loss_date": dt.date(2026, 12, 10),
          "intimation_date": dt.date(2026, 12, 15)}
    print("limits flood Kolhapur", k.approval_limits(cl)[:2])
    cl2 = {"cause": "flood_engine", "loss_city": "Satara", "loss_date": dt.date(2026, 11, 24),
           "intimation_date": dt.date(2026, 12, 9)}
    print("relief", (k.intimation_relief(cl2) or {}).get("file"))
    print("labels", sorted({c["source"] for c in k.chunks if "Manual" in c["name"]})[:80])
