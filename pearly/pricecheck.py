"""Price check: compares each invoice line with the promotion price, using the supplier's SOP rule.
Only lines on promotion are checked; only overcharges count as errors."""
import re
from dataclasses import dataclass, field

from rapidfuzz import fuzz

from . import db, promo, promo_staff
from .parsers.base import iso

OK, ERROR, NOT_ON_PROMO, PENDING = "OK", "PRICE ERROR", "NOT ON PROMO", "PENDING"


@dataclass
class LineResult:
    idx: int
    code: str
    description: str
    qty: float
    result: str
    invoice_value: float = None
    promo_value: float = None
    diff: float = None
    note: str = ""
    promo_desc: str = ""
    promo_type: str = ""
    suggestions: list = field(default_factory=list)
    box: tuple = None
    ai_read: bool = False


def check_date(doc, rule):
    used = str(rule.get("Date used") or "Invoice").lower()
    if used.startswith("sales"):
        return doc.sales_order_date or doc.doc_date
    if used.startswith("deliv"):
        return doc.delivery_date or doc.doc_date
    return doc.doc_date


ABBREV = {"LPTN": "LIPTON", "ICET": "ICETEA", "SCHW": "SCHWEPPES", "SCH": "SCHWEPPES", "GRN": "GREEN",
          "STRAWB": "STRAWBERRY", "MTDEW": "MOUNTAINDEW", "SUG": "SUGAR", "ZRO": "ZERO", "NS": "NOSUGAR"}
SIZE = re.compile(r"(\d+(?:\.\d+)?)\s*(ML|L|G|KG)\b|(\d+)\s*PK", re.I)


def _flat(desc):
    d = desc.upper()
    for a, b in sorted(ABBREV.items(), key=lambda x: -len(x[0])):
        d = d.replace(a, b)
    return re.sub(r"[^A-Z0-9.]", "", d)


def _size(text):
    m = SIZE.search(str(text).upper().replace("X", " X "))
    if not m:
        return ""
    return (m.group(1) + m.group(2)) if m.group(1) else (m.group(3) + "PK")


def suggest(desc, candidates, n=5):
    scored = []
    q, qsize = _flat(desc), _size(desc)
    for c in candidates:
        name = _flat(c["description"])
        s = (fuzz.partial_ratio(name, q) + fuzz.ratio(name, q) / 10) if len(name) >= 3 else 0
        if qsize and _size(c["size"] or c["description"]) == qsize:
            s += 25
        scored.append((s, c))
    scored.sort(key=lambda x: -x[0])
    return [{"apn": c["apn"], "description": c["description"], "size": c["size"], "score": min(100, round(s * 0.75))}
            for s, c in scored[:n]]


def _promo_prices(m, date_iso, names, state, staff_name=""):
    """Promo prices (ex GST, per carton) for a mapped product.
    The staff promotion Excel is the authority when it covers the date; the NSG Excel is only a fallback."""
    if promo_staff.covers(date_iso):
        found = []
        if m.get("promo_item"):
            rows = db.query(
                "SELECT * FROM staff_promo WHERE description=? AND skip='' AND buy_start<=? AND buy_end>=?",
                (m["promo_item"], date_iso, date_iso))
            key = f"price_{(state or '').lower()}"
            found = [(float(r[key]), r["description"]) for r in rows if r.get(key) is not None
                     and (not staff_name or r["supplier"] == staff_name)]
        elif m.get("apn"):
            titles = {r["block_title"] for r in promo.find(apn=m["apn"], on_date=None, supplier_names=names,
                                                           state=state)}
            for t in titles:
                found += [(p, r["description"]) for p, r in promo_staff.prices_for(t, date_iso, state)
                          if not staff_name or r["supplier"] == staff_name]
        return found, "staff promo Excel"
    rows = promo.find(apn=m["apn"], on_date=date_iso, supplier_names=names, state=state) if m.get("apn") else []
    return [(row["cost_per_outer"], row["description"]) for row in rows], "NSG Excel"


def run(doc, rule, reader, site, mapping, cfg):
    date_s = check_date(doc, rule)
    date_iso = iso(date_s)
    supplier = rule["Supplier"]
    names = rule.get("nsg_names") or []
    state = (site or {}).get("State") or ""
    tol = float(rule.get("tolerance") or 0)
    gst_basis = str(rule.get("GST basis") or "").lower().startswith("incl")
    results = []
    cands = None

    for ln in doc.lines:
        r = LineResult(ln.idx, ln.code, ln.description, ln.qty, PENDING, box=reader.cell_box(ln))
        r.ai_read = "ai" in (ln.repaired or [])
        results.append(r)
        if ln.problems:
            r.note = "; ".join(ln.problems)
            continue
        m = mapping.get((supplier.lower(), ln.code))
        if not m:
            if cands is None:
                cands = promo.candidates_for_supplier(names, date_iso)
            r.suggestions = suggest(ln.description, cands)
            r.note = "Product not linked: pick which promotion item it is (or 'not on promotion')"
            continue
        if m["status"].lower().startswith("not on promo") or not (m.get("apn") or m.get("promo_item")):
            r.result = NOT_ON_PROMO
            continue
        found, source = _promo_prices(m, date_iso, names, state, rule.get("staff_name", ""))
        if not found:
            r.result = NOT_ON_PROMO
            r.note = f"not in the {source} for {date_s or '?'} ({state or 'no state'})"
            continue
        inv = reader.invoice_value(ln, rule)
        factor = reader.gst_factor(ln) if gst_basis else 1.0
        prices = sorted({round(p * factor, 2) for p, _ in found})
        lo, hi = prices[0], prices[-1]
        r.invoice_value = round(inv, 2)
        r.promo_desc = min(found)[1]
        r.promo_type = source
        if inv <= lo + tol + 1e-9:
            r.result, r.promo_value, r.diff = OK, lo, round(inv - lo, 2)
        elif lo == hi:
            r.result, r.promo_value, r.diff = ERROR, lo, round(inv - lo, 2)
        else:
            r.result, r.promo_value, r.diff = PENDING, lo, round(inv - lo, 2)
            r.note = f"Two promo prices ({', '.join(map(str, prices))}): check which applies"
    return date_s, results


def overall(results):
    kinds = {r.result for r in results}
    if ERROR in kinds:
        return "PRICE ERROR"
    if PENDING in kinds:
        return "PC PEND"
    if OK in kinds:
        return "PRICE OK"
    return "NO PC"
