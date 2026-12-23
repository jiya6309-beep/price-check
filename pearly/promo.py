"""Loads the NSG promotion Excel into the database.

The NSG sheet is made of many small tables. Each one has: a title row (the deal), 'Buy Period',
'Supplier', 'Category', a header row starting with 'Rank', then product rows.
"""
import re
from datetime import date

from openpyxl import load_workbook

from . import db

MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august",
     "september", "october", "november", "december"], 1)}


def parse_buy_period(text):
    """'19th October - 24th November 2026' -> (date, date)"""
    t = str(text or "").lower()
    parts = re.findall(r"(\d{1,2})(?:st|nd|rd|th)?\s+([a-z]+)\s*(\d{4})?", t)
    if len(parts) < 2:
        return None, None
    (d1, m1, y1), (d2, m2, y2) = parts[0], parts[-1]
    if m1[:3] not in [k[:3] for k in MONTHS] or m2[:3] not in [k[:3] for k in MONTHS]:
        return None, None
    mm1 = next(v for k, v in MONTHS.items() if k.startswith(m1[:3]))
    mm2 = next(v for k, v in MONTHS.items() if k.startswith(m2[:3]))
    year2 = int(y2 or y1 or date.today().year)
    year1 = int(y1) if y1 else (year2 - 1 if mm1 > mm2 else year2)
    return date(year1, mm1, int(d1)), date(year2, mm2, int(d2))


def _is_title(r):
    a = r[0]
    return (isinstance(a, str) and a != "Rank" and len(a) > 12 and all(v in (None, "") for v in r[1:])
            and not a.startswith(("*", "See page")))


def load_nsg_excel(path, period=None):
    wb = load_workbook(path, data_only=True, read_only=True)
    ws = wb.worksheets[0]
    if not period:
        m = re.search(r"(\d{4}).*?(P\d{1,2})", ws.title, re.I)
        period = f"{m.group(2).upper()} {m.group(1)}" if m else ws.title
    rows = list(ws.iter_rows(values_only=True))
    wb.close()

    out, block = [], None
    head = {}
    for r in rows:
        r = list(r) + [None] * (21 - len(r))
        if _is_title(r):
            block = {"title": r[0].strip(), "supplier": "", "start": None, "end": None, "via": ""}
            head = {}
            continue
        if block is None:
            continue
        b = str(r[1] or "")
        if b.startswith("Buy Period"):
            s, e = parse_buy_period(r[2])
            if s:
                block["start"], block["end"] = s, e
            continue
        if b == "Supplier":
            block["supplier"] = str(r[2] or "").strip()
            continue
        if b == "Category":
            continue
        if isinstance(r[0], str) and r[0].startswith("*") and "distributor" in r[0].lower():
            block["via"] = "The Distributors"
            for row in out:
                if row["_block"] is block:
                    row["via"] = "The Distributors"
            continue
        if r[0] == "Rank":
            head = {str(v).strip(): i for i, v in enumerate(r) if v}
            continue
        if not head:
            continue
        ci = head.get("Cost Per Outer")
        di = head.get("Product Description")
        if ci is None or di is None or not isinstance(r[ci], (int, float)) or not r[di]:
            continue
        code_i = head.get("APN", head.get("Code", head.get("PFD Code", 1)))
        raw = r[code_i]
        apn = code = ""
        if isinstance(raw, (int, float)):
            apn = str(int(raw))
        elif raw and str(raw).strip().isdigit():
            s = str(raw).strip()
            if len(s) >= 8:
                apn = s
            else:
                code = s
        raw_s = str(raw or "")
        desc = str(r[di]).strip()
        state = "WA" if "(WA)" in desc.upper() else ""
        for tag in ("NSW & ACT", "NT", "WA", "QLD", "VIC", "SA"):
            if raw_s.upper().endswith(tag) and raw_s.upper().startswith("COMBO"):
                state = tag
        combo = "combo" in block["title"].lower() or raw_s.upper().startswith("COMBO")
        qi, li = head.get("Qty ex GST"), head.get("Levy")
        out.append({
            "_block": block, "period": period, "source_file": str(path), "block_title": block["title"],
            "supplier": block["supplier"], "buy_start": block["start"].isoformat() if block["start"] else "",
            "buy_end": block["end"].isoformat() if block["end"] else "", "is_combo": int(combo),
            "apn": apn, "code": code, "description": desc, "size": str(r[head.get("Product Size", 3)] or ""),
            "qty": float(r[qi]) if qi is not None and isinstance(r[qi], (int, float)) else None,
            "levy": float(r[li]) if li is not None and isinstance(r[li], (int, float)) else 0.0,
            "cost_per_outer": round(float(r[ci]), 4), "state_tag": state, "via": block["via"],
        })
    return period, out


def save(period, rows, replace=True):
    if replace:
        db.execute("DELETE FROM promo_rows WHERE period=?", (period,))
    cols = ["period", "source_file", "block_title", "supplier", "buy_start", "buy_end", "is_combo", "apn",
            "code", "description", "size", "qty", "levy", "cost_per_outer", "state_tag", "via"]
    con = db.connect()
    with con:
        con.executemany(f"INSERT INTO promo_rows({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                        [tuple(r[c] for c in cols) for r in rows])
    con.close()
    return len(rows)


def periods():
    return db.query("SELECT period, COUNT(*) n, MIN(buy_start) s, MAX(buy_end) e, MAX(source_file) f "
                    "FROM promo_rows GROUP BY period ORDER BY e DESC")


def find(apn=None, code=None, on_date=None, supplier_names=None, state=""):
    """Promo rows for a product valid on a date (ISO string). Combos are excluded."""
    sql = "SELECT * FROM promo_rows WHERE is_combo=0"
    args = []
    if apn:
        sql += " AND apn=?"; args.append(apn)
    elif code:
        sql += " AND code=?"; args.append(code)
    else:
        return []
    if on_date:
        sql += " AND buy_start<=? AND buy_end>=?"; args += [on_date, on_date]
    rows = db.query(sql, args)
    if supplier_names:
        names = [n.lower() for n in supplier_names]
        rows = [r for r in rows if any(n in r["supplier"].lower() for n in names)] or rows
    st = (state or "").upper()
    if st == "WA":
        rows = [r for r in rows if r["state_tag"] in ("WA", "")]
    else:
        rows = [r for r in rows if r["state_tag"] != "WA" and (not r["state_tag"] or st in r["state_tag"])]
    return rows


def candidates_for_supplier(supplier_names, on_date=None, limit=400):
    names = [n.lower() for n in supplier_names or []]
    sql = "SELECT DISTINCT apn, description, size, supplier FROM promo_rows WHERE is_combo=0 AND apn!=''"
    args = []
    if on_date:
        sql += " AND buy_start<=? AND buy_end>=?"; args += [on_date, on_date]
    rows = db.query(sql, args)
    if names:
        rows = [r for r in rows if any(n in r["supplier"].lower() for n in names)]
    return rows[:limit]
