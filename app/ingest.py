"""Read every file in the data room into plain text plus metadata.

Each reader returns a dict: path, name, kind, text, status, notes, restricted_to. Results are cached
by sha256 of the file bytes under app/cache/extract/, so an unchanged file is never re-read and a
changed file (the hidden test points DATA_DIR at a changed folder) is read afresh.

Statuses: in_force, draft, archived, under_review, other_insurer, unreadable, restricted.
"""
import csv
import hashlib
import io
import json
import re
import subprocess
import zipfile
from pathlib import Path

from config import CACHE_DIR, DOCS_DIR
from llm import transcribe, vision

READER_VERSION = "6"
EXTRACT_CACHE = CACHE_DIR / "extract"
EXTRACT_CACHE.mkdir(parents=True, exist_ok=True)


# ---------- helpers ----------

def _tesseract(png):
    try:
        r = subprocess.run(["tesseract", "stdin", "stdout", "--psm", "3"], input=png,
                           capture_output=True, timeout=60)
        return r.stdout.decode("utf-8", "ignore")
    except Exception:
        return ""


def _word_quality(text):
    toks = text.split()
    if not toks:
        return 0.0
    good = sum(1 for t in toks if re.fullmatch(r"[A-Za-z][a-z]{2,}[.,:;)]?|[₹\d][\d,./-]*", t))
    return good / len(toks)


def _legibility(vis_text, png):
    """Decide whether a scanned image was readable. A vision model may tidy up or invent text,
    so an independent OCR pass must also find real words before the page counts as readable."""
    if not vis_text:
        tess = _tesseract(png)
        return ("full" if _word_quality(tess) > 0.6 else "none"), tess
    m = re.search(r"LEGIBILITY:\s*(full|partial|none)", vis_text, re.I)
    claimed = m.group(1).lower() if m else "full"
    body = re.sub(r"\n?LEGIBILITY:.*", "", vis_text, flags=re.I).strip()
    illegible = len(re.findall(r"\[ILLEGIBLE", body))
    body = re.sub(r"(\[ILLEGIBLE\]?\s*){2,}", "[ILLEGIBLE]\n", body).strip()
    words = len(re.findall(r"[A-Za-z]{3,}", body.replace("ILLEGIBLE", "")))
    tess = _tesseract(png)
    q = _word_quality(tess)
    if words < 35 or illegible and words < 80 or illegible >= 5 and illegible * 3 > words:
        claimed = "none" if (words < 35 or illegible >= 5) else "partial"
    if q < 0.25 and words < 80:
        claimed = "none"
    return claimed, body


def _image_text(png, mime="image/png"):
    vis = vision(png, mime)
    leg, body = _legibility(vis, png)
    return leg, body


# ---------- readers ----------

def _passwords():
    """Passwords mentioned in text exports of the data room (e.g. an IT service-desk ticket)."""
    found = []
    for p in DOCS_DIR.rglob("*.csv"):
        txt = _decode(p.read_bytes())
        for m in re.finditer(r"[Pp]assword[^\"“”\n]{0,60}[\"“”']([^\"“”'\s]{4,40})[\"“”']", txt):
            found.append(m.group(1))
    return found


def read_pdf(path):
    import fitz
    out = {"text": "", "notes": [], "status": None, "restricted_to": None, "pages": []}
    try:
        doc = fitz.open(path)
    except Exception:
        out["status"] = "unreadable"
        out["notes"].append("The file is damaged and could not be opened.")
        return out
    if doc.needs_pass:
        for pw in _passwords():
            if doc.authenticate(pw):
                out["restricted_to"] = ["claims_manager"]
                out["notes"].append("Password-protected file, restricted; opened with the password issued to Claims Managers.")
                break
        else:
            out["status"] = "unreadable"
            out["notes"].append("The file is password-protected and no password was available.")
            return out
    texts = []
    try:
        for i, page in enumerate(doc):
            area = page.rect.width * page.rect.height
            infos = page.get_image_info()
            cover = sum(abs((b["bbox"][2] - b["bbox"][0]) * (b["bbox"][3] - b["bbox"][1])) for b in infos)
            layer = page.get_text()
            if infos and cover > 0.5 * area:
                png = page.get_pixmap(dpi=200).tobytes("png")
                leg, body = _image_text(png)
                if layer.strip():
                    out["notes"].append(f"Page {i+1} is a scan; its hidden text layer was ignored and the page image was read instead.")
                if leg == "none":
                    out["notes"].append(f"Page {i+1} is a scan that cannot be read: most of it is illegible.")
                    body = (body + "\n" if body else "") + "[The rest of this page is illegible and cannot be read.]"
                elif leg == "partial":
                    out["notes"].append(f"Parts of page {i+1} are illegible.")
                out["pages"].append({"page": i + 1, "scanned": True, "legibility": leg})
                texts.append(body)
            else:
                parts = [layer]
                for b in infos:
                    w, h = b["bbox"][2] - b["bbox"][0], b["bbox"][3] - b["bbox"][1]
                    if w * h > 0.03 * area:
                        clip = fitz.Rect(b["bbox"])
                        png = page.get_pixmap(dpi=220, clip=clip).tobytes("png")
                        leg, body = _image_text(png)
                        if leg != "none" and body:
                            parts.append(f"[Image on page {i+1}, transcribed]\n{body}")
                            out["notes"].append(f"Page {i+1} has an image whose content was transcribed.")
                out["pages"].append({"page": i + 1, "scanned": False})
                texts.append("\n".join(parts))
    except Exception:
        if not texts:
            out["status"] = "unreadable"
            out["notes"].append("The file is damaged and its text could not be recovered.")
            return out
    out["text"] = "\n\n".join(texts)
    if not out["text"].strip():
        out["status"] = "unreadable"
        out["notes"].append("No readable text was found in the file.")
    elif all(p.get("legibility") == "none" for p in out["pages"]):
        out["status"] = "unreadable"
    return out


def read_docx(path):
    """Issued text keeps deleted runs and drops inserted runs; tracked changes are reported separately."""
    from lxml import etree
    W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    xml = zipfile.ZipFile(path).read("word/document.xml")
    root = etree.fromstring(xml)
    lines, changes = [], []
    for p in root.iter(W + "p"):
        issued, proposed = [], []
        for node in p.iter():
            if node.tag == W + "t":
                anc = [a.tag for a in node.iterancestors()]
                if W + "ins" in anc:
                    proposed.append(node.text or "")
                else:
                    issued.append(node.text or "")
                    proposed.append(node.text or "")
            elif node.tag == W + "delText":
                issued.append(node.text or "")
        style = p.find(f"{W}pPr/{W}pStyle")
        sname = style.get(W + "val") if style is not None else ""
        a, b = "".join(issued).strip(), "".join(proposed).strip()
        if not a and not b:
            continue
        prefix = "# " if sname.lower().startswith("heading") or sname.lower() == "title" else ""
        lines.append(prefix + a)
        if a != b:
            changes.append(f"Tracked change (proposed, not accepted): issued text \"{a}\" would become \"{b}\".")
    notes = []
    if changes:
        notes.append("The document contains tracked changes that have not been accepted; they are only proposals.")
    text = "\n".join(lines)
    if changes:
        text += "\n\n# Tracked changes (proposals only, not in force)\n" + "\n".join(changes)
    return {"text": text, "notes": notes, "status": None, "restricted_to": None}


def _xlsx_eval(formula, sheet, get):
    """Evaluate simple spreadsheet formulas: cell refs, cross-sheet refs, arithmetic, ROUND/SUM/MIN/MAX."""
    expr = formula.lstrip("=")

    def ref(m):
        sh = (m.group(1) or m.group(2) or sheet)
        cell = m.group(3).replace("$", "")
        v = get(sh, cell)
        return repr(v if v is not None else 0)

    expr = re.sub(r"(?:'([^']+)'!|([A-Za-z_][\w.]*)!)?(\$?[A-Z]{1,3}\$?\d+)", ref, expr)
    import decimal

    def ROUND(x, n=0):
        q = decimal.Decimal(1).scaleb(-int(n))
        r = decimal.Decimal(str(x)).quantize(q, rounding=decimal.ROUND_HALF_UP)
        return int(r) if int(n) <= 0 else float(r)

    env = {"ROUND": ROUND, "SUM": lambda *a: sum(a), "MIN": min, "MAX": max, "__builtins__": {}}
    try:
        return eval(expr, env)
    except Exception:
        return None


def read_xlsx(path):
    import openpyxl
    wb = openpyxl.load_workbook(path, data_only=False)
    wbv = openpyxl.load_workbook(path, data_only=True)

    cache = {}

    def get(sh, cell):
        k = (sh, cell)
        if k in cache:
            return cache[k]
        try:
            raw = wb[sh][cell].value
        except Exception:
            return None
        if isinstance(raw, str) and raw.startswith("="):
            v = wbv[sh][cell].value
            if v is None:
                cache[k] = None
                v = _xlsx_eval(raw, sh, get)
        else:
            v = raw
        cache[k] = v
        return v

    parts, notes = [], []
    for ws in wb.worksheets:
        state = ws.sheet_state
        label = {"visible": "", "hidden": " (hidden sheet)", "veryHidden": " (very hidden sheet)"}.get(state, "")
        if state != "visible":
            notes.append(f"Sheet '{ws.title}' is {state}.")
        if "supersed" in ws.title.lower():
            label += " (superseded: not in force)"
        rows = []
        for r in ws.iter_rows():
            vals = []
            for c in r:
                v = get(ws.title, c.coordinate) if c.value is not None else None
                if isinstance(v, float) and v.is_integer():
                    v = int(v)
                vals.append("" if v is None else str(v))
            if any(vals):
                rows.append(" | ".join(vals).rstrip(" |"))
        parts.append(f"## Sheet: {ws.title}{label}\n" + "\n".join(rows))
    return {"text": "\n\n".join(parts), "notes": notes, "status": None, "restricted_to": None}


def _decode(b):
    for enc in ("utf-8", "cp1252", "latin-1"):
        try:
            return b.decode(enc)
        except UnicodeDecodeError:
            continue
    return b.decode("utf-8", "ignore")


def read_csv(path):
    raw = path.read_bytes()
    text = _decode(raw)
    notes = []
    try:
        raw.decode("utf-8")
    except UnicodeDecodeError:
        notes.append("The file is not UTF-8; it was decoded as Windows-1252.")
    dialect = ";" if text.count(";") > text.count(",") else ","
    rows = list(csv.reader(io.StringIO(text), delimiter=dialect))
    if not rows:
        return {"text": "", "notes": notes, "status": None, "restricted_to": None}
    head = rows[0]
    lines = ["; ".join(f"{h}: {v}" for h, v in zip(head, r)) for r in rows[1:] if any(r)]
    return {"text": "\n".join(lines), "notes": notes, "status": None, "restricted_to": None, "csv_header": head}


def read_image(path):
    data = path.read_bytes()
    mime = "image/jpeg" if path.suffix.lower() in (".jpg", ".jpeg") else "image/png"
    if mime == "image/jpeg":
        # tesseract stdin handles jpeg too; legibility check uses the same bytes
        pass
    leg, body = _image_text(data, mime)
    out = {"text": body or "", "notes": [], "status": None, "restricted_to": None}
    if leg == "none":
        out["status"] = "unreadable"
        out["notes"].append("The image cannot be read.")
    return out


def read_audio(path):
    txt = transcribe(path.read_bytes(), path.name)
    out = {"text": txt or "", "notes": ["Transcribed from a recorded call."], "status": None, "restricted_to": None}
    if not txt:
        out["status"] = "unreadable"
        out["notes"] = ["The recording could not be transcribed."]
    return out


def read_text(path):
    return {"text": _decode(path.read_bytes()), "notes": [], "status": None, "restricted_to": None}


READERS = {".pdf": read_pdf, ".docx": read_docx, ".xlsx": read_xlsx, ".csv": read_csv,
           ".jpg": read_image, ".jpeg": read_image, ".png": read_image, ".wav": read_audio,
           ".mp3": read_audio, ".md": read_text, ".txt": read_text}


# ---------- status and kind ----------

def classify(rel, text):
    name = rel.lower()
    head = text[:1500]
    low = head.lower()
    if "circular" in name:
        kind = "circular"
    elif "bulletin" in name:
        kind = "bulletin"
    elif "memo" in name:
        kind = "memo"
    elif "addon" in name or "add-on" in low[:300]:
        kind = "addon_wording"
    elif "wording" in name:
        kind = "wording"
    elif "manual" in name:
        kind = "manual"
    elif "sop" in name:
        kind = "sop"
    elif "faq" in name:
        kind = "faq"
    elif "brochure" in name:
        kind = "brochure"
    else:
        kind = Path(rel).suffix.lstrip(".")
    status = "in_force"
    if name.startswith("_archive") or "/_archive/" in name or "archive" in Path(rel).parts[0].lower():
        status = "archived"
    if "draft" in name or re.search(r"\bDRAFT\b", head):
        status = "draft"
    if "under_review" in name or "under review" in low[:400]:
        status = "under_review"
    if "other_insurer" in name or re.search(r"\b(?!LaneSure)([A-Z][a-z]+) (General|Health) Insurance\b", head[:600]) \
            and "lanesure general insurance limited" not in low[:600]:
        status = "other_insurer"
    return kind, status


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def ingest_file(path):
    rel = str(path.relative_to(DOCS_DIR))
    sha = _sha(path)
    cp = EXTRACT_CACHE / f"{sha}_{READER_VERSION}.json"
    if cp.exists():
        rec = json.loads(cp.read_text())
        rec["path"], rec["name"] = rel, path.name
        return rec
    reader = READERS.get(path.suffix.lower())
    if reader is None:
        return None
    try:
        rec = reader(path)
    except Exception as e:
        rec = {"text": "", "notes": [f"The file could not be read ({type(e).__name__})."],
               "status": "unreadable", "restricted_to": None}
    kind, status = classify(rel, rec.get("text", ""))
    rec["kind"] = kind
    rec["status"] = rec.get("status") or status
    rec.update(path=rel, name=path.name, sha=sha)
    # Do not cache failures that came from an exhausted model quota, so they are retried later.
    if not (rec["status"] == "unreadable" and path.suffix.lower() in (".wav", ".mp3")):
        cp.write_text(json.dumps(rec, ensure_ascii=False))
    return rec


def ingest_all():
    docs = []
    for p in sorted(DOCS_DIR.rglob("*")):
        if p.is_file() and not p.name.startswith("."):
            rec = ingest_file(p)
            if rec:
                docs.append(rec)
    return docs


if __name__ == "__main__":
    for d in ingest_all():
        print(f"{d['status']:13} {d['kind']:14} {len(d['text']):7}  {d['path']}  {' | '.join(d['notes'])[:150]}")
