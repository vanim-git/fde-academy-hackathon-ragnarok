"""Changed-data check: copy the kit's data, change facts in it, and confirm the answers follow the new files.

The hidden test points DATA_DIR at a changed folder, so nothing may be hard-coded from the kit. Each change
below edits a scratch copy (never the kit) and the expected answer is worked out from the changed file itself.

    .venv/bin/python eval/changed_data.py
"""
import os
import re
import shutil
import sqlite3
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORK = Path("/tmp/ragnarok_changed")
DATA = WORK / "data"

shutil.rmtree(WORK, ignore_errors=True)
shutil.copytree(ROOT / "data", DATA)
shutil.copytree(ROOT / "app" / "cache", WORK / "cache", ignore=shutil.ignore_patterns("fastembed"))
docs = DATA / "documents"

# 1. Database (the scratch copy): a status, a garage tier, a loss city, and five Pune claims no longer settled.
dbf = DATA / "database" / "lanesure_claims.db"
con = sqlite3.connect(dbf)
con.execute("update claims set status='approved' where claim_no='CL-26-0001184'")
con.execute("update garages set city_tier=1 where garage_id='G-180'")
con.execute("update claims set loss_city='Bengaluru' where claim_no='CL-26-0002255'")
con.execute("update claims set status='rejected' where claim_no in (select claim_no from claims "
            "where loss_city='Pune' and status='settled' order by claim_no limit 5)")
con.commit()
pune_settled = con.execute("select count(*) from claims where loss_city='Pune' and status='settled'").fetchone()[0]
con.close()

# 2. Spreadsheet: the painting base rate goes up; the tier columns are formulas and must be recomputed.
import openpyxl  # noqa: E402

lab = docs / "26_Labour_Rate_Card_2026.xlsx"
wb = openpyxl.load_workbook(lab)
ws = wb["Rates_2026"]
ws["C2"] = 2500
mult = wb["Multipliers"]["B2"].value
wb.save(lab)
painting_tier1 = round(2500 * mult)

# 3. Word document: the SOP's Claims Executive approval limit drops from 1,50,000 to 30,000.
sop = docs / "04_Claims_Desk_SOP.docx"
tmp = sop.with_suffix(".tmp")
with zipfile.ZipFile(sop) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
    for item in zin.infolist():
        data = zin.read(item.filename)
        if item.filename == "word/document.xml":
            xml = data.decode()
            n = len(re.findall(r"1,50,000", xml))
            xml = xml.replace("1,50,000", "30,000", 1)
            data = xml.encode()
        zout.writestr(item, data)
tmp.replace(sop)

# 4. A document disappears.
(docs / "30_Facilities_Notice_Dec2026.pdf").unlink()

CHECKS = [
    ("status follows the database", "What is the status of claim CL-26-0001184?", "claims_executive", "approved"),
    ("count follows the database", "How many claims from Pune have been settled so far?", "claims_manager", pune_settled),
    ("formula recomputed, tier from database",
     "What labour rate does LaneSure allow for painting one panel at garage G-180?", "claims_executive", painting_tier1),
    ("relief circular no longer in scope",
     "Claim CL-26-0002255 was intimated several days after the loss. Was it intimated on time?", "claims_executive", "no"),
    ("approval limit from the changed SOP",
     "Who has the authority to approve the payable amount on claim CL-26-0002235?", "claims_executive", "claims manager"),
]

os.environ["DATA_DIR"] = str(DATA)
os.environ["CACHE_DIR"] = str(WORK / "cache")
sys.path.insert(0, str(ROOT / "app"))
import config  # noqa: E402,F401
import assistant  # noqa: E402

assistant.retriever()
ok = 0
print(f"SOP limit occurrences found: {n}")
for name, q, role, want in CHECKS:
    r = assistant.answer(q, {"id": "ST-003", "role": role}, None)
    got = r["value"]
    good = str(got).lower() == str(want).lower()
    ok += good
    print(f"{'PASS' if good else 'FAIL'}  {name}: expected {want}, got {got}  | {r['answer'][:140]}")
print(f"\n{ok} of {len(CHECKS)} changed facts followed")
