"""Clause C8 payable calculation, with every rate taken from the wording that governs the policy."""
from decimal import ROUND_HALF_UP, Decimal

from knowledge import fmt_inr, kb


def completed_months(start, end):
    m = (end.year - start.year) * 12 + (end.month - start.month)
    if end.day < start.day:
        m -= 1
    return max(m, 0)


def metal_rate(bands, months):
    for upper, rate in bands:
        if upper is None or months <= upper:
            return rate
    return bands[-1][1] if bands else 0.0


def rnd(x):
    return int(Decimal(str(x)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def payable(c):
    """Return a dict: amount, version, wording, breakdown lines, notes, sources, ctl flag."""
    K = kb()
    p = c["policy"]
    w = K.wording_for(p["start_date"])
    rates, bands, sched_src = K.schedule_a_for(p["start_date"])
    addons = p["addon_list"]
    notes, sources = [], [w.src("clause C8")]
    db_ver = p.get("wording_version")
    if db_ver and str(w.version) not in str(db_ver):
        notes.append(f"The policy record says wording {db_ver}, but clause A2 and the start date "
                     f"{p['start_date']:%d %B %Y} make version {w.version} the governing wording.")
    months = completed_months(p["registration_date"], c["loss_date"])
    m_rate = metal_rate(bands, months)

    # Nil Depreciation: only the first N claims intimated in the policy year (rejected ones not counted).
    zd = "ZD" in addons
    zd_applies = False
    if zd:
        order = [x for x in K_claims(c["policy_no"]) if (x["status"] or "").lower() != "rejected"]
        pos = next((i for i, x in enumerate(order) if x["claim_no"] == c["claim_no"]), 0) + 1
        limit = K.addon["zd_claims"]
        zd_applies = pos <= limit
        sources.append(f"{K.addon['name']}, clause N3" if not zd_applies else f"{K.addon['name']}, clause N1")
        if not zd_applies:
            notes.append(f"This is claim {pos} intimated in the policy year, so Nil Depreciation does not apply "
                         f"(clause N3 covers only the first {limit}); Schedule A depreciation applies in full.")
        age_limit = K.addon.get("zd_age_years")
        if age_limit:
            age_m = completed_months(p["registration_date"], p["start_date"])
            if age_m > age_limit * 12:
                notes.append(f"Record discrepancy: the car was {age_m // 12} years old at policy start, but clause N4 "
                             f"allows Nil Depreciation only up to {age_limit} years. Flag this for a Claims Manager.")

    ep = "EP" in addons
    con = "CON" in addons
    engine_excluded = (c.get("cause") or "") == "flood_engine" and not ep

    parts_net, labour, consumables, gross = 0.0, 0.0, 0.0, 0.0
    lines = []
    excluded_total = 0.0
    for it in c["items"]:
        mat = (it["material"] or "").lower()
        cat = (it["category"] or "").lower()
        cost, lab = float(it["part_cost"] or 0), float(it["labour_cost"] or 0)
        gross += cost + lab
        if engine_excluded and cat == "engine":
            excluded_total += cost + lab
            lines.append(f"{it['part_name']}: excluded, water damage to the engine without Engine Protect (clause E4)")
            continue
        if mat == "consumable" or cat == "consumable":
            if con:
                consumables += cost
                labour += lab
                lines.append(f"{it['part_name']}: consumable {fmt_inr(cost)}")
            else:
                labour += lab
                lines.append(f"{it['part_name']}: consumable, not payable without the Consumables add-on (clause C4)")
            continue
        group = {"tyre": "tyre", "battery": "tyre", "tube": "tyre", "rubber": "plastic", "nylon": "plastic",
                 "plastic": "plastic", "fibreglass": "fibreglass", "glass": "glass", "metal": "metal"}.get(mat, mat)
        rate = m_rate if group == "metal" else rates.get(group, 0.0)
        if zd_applies and mat not in K.addon["zd_excluded"] and not (mat == "tube" and "tyre" in K.addon["zd_excluded"]):
            rate = 0.0
        net = cost * (1 - rate)
        parts_net += net
        labour += lab
        lines.append(f"{it['part_name']} ({mat}): part {fmt_inr(cost)} less {round(rate * 100)}% = {fmt_inr(net)}; labour {fmt_inr(lab)}")
    if excluded_total:
        sources.append(f"{w.name}, clause E4")
    if ep and (c.get("cause") or "") == "flood_engine":
        sources.append(f"{K.addon['name']}, clause P1")
    cap = w.con_cap
    if con and cap is not None and consumables > cap:
        notes.append(f"Consumables of {fmt_inr(consumables)} are capped at {fmt_inr(cap)} by clause C4A.")
        consumables = cap
        sources.append(f"{w.name}, clause C4A")
    thr, low, high = w.ded
    comp = low if (p.get("engine_cc") or 0) <= thr else high
    vol = float(p.get("voluntary_deductible") or 0)
    idv = float(p.get("idv") or 0)

    # Constructive total loss: all parts, consumables and labour before depreciation exceed the C7 share of IDV.
    est = sum(float(i["part_cost"] or 0) + float(i["labour_cost"] or 0) for i in c["items"])
    ctl = w.ctl and idv and est > w.ctl * idv
    if ctl:
        amount = max(rnd(idv - comp - vol), 0)
        sources = [f"{w.name}, clause C7"]
        breakdown = (f"Repair cost before depreciation {fmt_inr(est)} exceeds {round(w.ctl * 100)}% of the IDV "
                     f"{fmt_inr(idv)}, so the claim is a constructive total loss: IDV {fmt_inr(idv)} less compulsory "
                     f"deductible {fmt_inr(comp)} less voluntary deductible {fmt_inr(vol)} = {fmt_inr(amount)}.")
    else:
        total = parts_net + labour + consumables - comp - vol
        amount = max(rnd(total), 0)
        breakdown = (f"Parts after depreciation {fmt_inr(parts_net)} + labour {fmt_inr(labour)}"
                     + (f" + consumables {fmt_inr(consumables)}" if consumables else "")
                     + f" − compulsory deductible {fmt_inr(comp)} − voluntary deductible {fmt_inr(vol)} = {fmt_inr(amount)}.")
    sources.append(sched_src)
    sources.append(f"{w.name}, Schedule B")
    return {"amount": amount, "version": w.version, "wording": w.name, "ctl": bool(ctl), "breakdown": breakdown,
            "lines": lines, "notes": notes, "sources": list(dict.fromkeys(sources)), "metal_rate": m_rate,
            "months": months, "zd_applies": zd_applies, "estimate": est}


def K_claims(policy_no):
    from db import claims_on_policy
    return claims_on_policy(policy_no)
