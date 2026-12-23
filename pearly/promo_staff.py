"""The staff promotion Excel (e.g. PROMOTION_1_FINAL_EXCEL.xlsx) - the prices PEARLY checks against.

MAIN sheet: SR NO | DEAL | PRODUCT DESCRIPTION | CTN QTY | PRICE NSW | PRICE QLD | PRICE VIC | PRICE SA | SUPPLIER
Prices are ex GST, per carton. Dates come from the MAIN sheet's title lines.
Skipped: COMBO rows and volume deals ("SPECIAL 12 CASE BUY"); other sheets from an older period are ignored.

Each staff row is a group name ("Pepsi or Schweppes Varieties 600mL"). It is linked to the NSG Excel block
with the same title, which lists the barcodes (APNs) the group covers.
"""
import re
from datetime import date

from openpyxl import load_workbook
from rapidfuzz import fuzz

from . import db

MONTHS = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august",
                                      "september", "october", "november", "december"], 1)}
RANGE = re.compile(r"(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]+)\s*(\d{4})?\s*[-–]\s*(\d{1,2})(?:st|nd|rd|th)?\s+"
                   r"([A-Za-z]+)\s*(\d{4})?")
PERIOD = re.compile(r"\bP\s*(\d{1,2})\b", re.I)
STATES = ["NSW", "QLD", "VIC", "SA"]
VOLUME = re.compile(r"\d+\s*CASE\s*BUY", re.I)

SCHEMA = """
CREATE TABLE IF NOT EXISTS staff_promo (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  period TEXT, source_file TEXT, sr_no TEXT, deal TEXT, description TEXT, ctn_qty TEXT,
  price_nsw REAL, price_qld REAL, price_vic REAL, price_sa REAL, supplier TEXT,
  buy_start TEXT, buy_end TEXT, skip TEXT, nsg_title TEXT, link_score INTEGER
);
CREATE TABLE IF NOT EXISTS staff_promo_files (
  period TEXT PRIMARY KEY, source_file TEXT, loaded_at TEXT, promo_start TEXT, promo_end TEXT,
  buy_start TEXT, buy_end TEXT, bl_start TEXT, bl_end TEXT, items INTEGER, skipped INTEGER,
  stale_sheets TEXT, unlinked INTEGER
);
"""


def init():
    con = db.connect()
    con.executescript(SCHEMA)
    con.close()


def parse_range(text):
    m = RANGE.search(text or "")
    if not m:
        return None, None
    d1, m1, y1, d2, m2, y2 = m.groups()
    try:
        y2 = int(y2) if y2 else (int(y1) if y1 else date.today().year)
        mo1, mo2 = MONTHS[m1.lower()], MONTHS[m2.lower()]
        y1 = int(y1) if y1 else (y2 - 1 if mo1 > mo2 else y2)
        return date(y1, mo1, int(d1)), date(y2, mo2, int(d2))
    except (KeyError, ValueError):
        return None, None


def _num(v):
    if isinstance(v, (int, float)):
        return round(float(v), 4)
    try:
        return round(float(str(v).strip()), 4)
    except ValueError:
        return None


def norm_title(t):
    t = str(t or "").lower()
    t = re.split(r"\s+[-–]\s+(?=\$|any\b|\d|buy\b|save\b|was\b|now\b|only\b)", t)[0]
    t = re.sub(r"\((national|nsw|qld|vic|sa|wa|nt|tas|[a-z /&]+only)\)", " ", t)
    t = t.replace("&", " and ").replace("millilitre", "ml")
    t = re.sub(r"\*[^*]*\*", " ", t)
    t = re.sub(r"\b(varieties|variety|range|selected)\b", " ", t)
    t = re.sub(r"(\d)\s+(ml|l|g|kg|pk|pack)\b", r"\1\2", t)
    return re.sub(r"[^a-z0-9.]+", " ", t).strip()


def sizes(t):
    return set(re.findall(r"\d+(?:\.\d+)?(?:ml|l|g|kg)", norm_title(t)))


def load(path):
    """Reads the MAIN sheet. Returns (info, items)."""
    wb = load_workbook(path, data_only=True, read_only=True)
    if "MAIN" not in wb.sheetnames:
        raise ValueError("This file has no MAIN sheet. Is it the staff promotion Excel?")
    ws = wb["MAIN"]
    rows = list(ws.iter_rows(values_only=True))
    titles = [str(r[0]) for r in rows[:6] if r and r[0] and isinstance(r[0], str)]
    info = {"period": "", "promo": (None, None), "buy": (None, None), "bl": (None, None), "stale": []}
    for t in titles:
        low = t.lower()
        if "promotion" in low and not info["period"]:
            m = PERIOD.search(t)
            info["period"] = f"P{m.group(1)}" if m else ""
            info["promo"] = parse_range(t)
        elif "bega" in low or "lactalis" in low:
            info["bl"] = parse_range(t)
        elif "buy period" in low:
            info["buy"] = parse_range(t)
    if not info["promo"][0]:
        raise ValueError("Could not read the promotion dates from the MAIN sheet's first lines.")
    yr = info["promo"][1].year
    info["period"] = f"{info['period'] or 'P?'} {yr}"
    head_i = next(i for i, r in enumerate(rows) if r and any(str(v or "").strip().upper() == "PRODUCT DESCRIPTION"
                                                             for v in r))
    head = [str(v or "").strip().upper() for v in rows[head_i]]
    col = {h: i for i, h in enumerate(head) if h}
    items = []
    for r in rows[head_i + 1:]:
        if not r or not r[col["PRODUCT DESCRIPTION"]]:
            continue
        desc = str(r[col["PRODUCT DESCRIPTION"]]).strip()
        deal = str(r[col.get("DEAL", 1)] or "").strip().upper()
        sup = str(r[col.get("SUPPLIER", 8)] or "").strip().upper()
        skip = "combo" if deal.startswith("COMBO") else ("volume deal" if VOLUME.search(desc) else "")
        it = {"sr_no": str(r[col.get("SR NO", 0)] or ""), "deal": deal, "description": desc,
              "ctn_qty": str(r[col.get("CTN QTY", 3)] or ""), "supplier": sup, "skip": skip}
        for st in STATES:
            it[f"price_{st.lower()}"] = _num(r[col[f"PRICE {st}"]]) if f"PRICE {st}" in col else None
        s, e = info["bl"] if sup in ("BEGA", "LACTALIS") and info["bl"][0] else (info["buy"] if info["buy"][0]
                                                                                 else info["promo"])
        it["buy_start"], it["buy_end"] = s.isoformat(), e.isoformat()
        items.append(it)
    # other sheets whose title says another period are stale (left over from an older file)
    for name in wb.sheetnames:
        if name == "MAIN":
            continue
        first = next((str(v) for r in wb[name].iter_rows(max_row=3, values_only=True) for v in r
                      if isinstance(v, str) and "promotion" in v.lower()), "")
        m = PERIOD.search(first)
        if not first:
            continue
        same_period = bool(m) and f"P{m.group(1)}" == info["period"].split()[0]
        same_year = str(yr) in first or str(yr - 1) in first
        if not (same_period and same_year):
            info["stale"].append(f"{name} ({first.strip()[:45]})")
    wb.close()
    return info, items


def link(items, period=None):
    """Link each staff row to an NSG block title (same words, same sizes). Returns how many stayed unlinked."""
    blocks = db.query("SELECT DISTINCT block_title, supplier FROM promo_rows WHERE is_combo=0" +
                      (" AND period=?" if period else ""), (period,) if period else ())
    normed = [(b["block_title"], norm_title(b["block_title"]), sizes(b["block_title"])) for b in blocks]
    unlinked = 0
    for it in items:
        it["nsg_title"], it["link_score"] = "", 0
        if it["skip"]:
            continue
        q, qs = norm_title(it["description"]), sizes(it["description"])
        best, score = None, 0
        for title, n, s in normed:
            if qs and s and not (qs & s):
                continue
            sc = fuzz.token_sort_ratio(q, n)
            if sc > score:
                best, score = title, sc
        if best and score >= 88:
            it["nsg_title"], it["link_score"] = best, int(score)
        else:
            unlinked += 1
    return unlinked


def save(path, info, items, unlinked):
    init()
    p = info["period"]
    db.execute("DELETE FROM staff_promo WHERE period=?", (p,))
    cols = ["period", "source_file", "sr_no", "deal", "description", "ctn_qty", "price_nsw", "price_qld",
            "price_vic", "price_sa", "supplier", "buy_start", "buy_end", "skip", "nsg_title", "link_score"]
    con = db.connect()
    with con:
        con.executemany(f"INSERT INTO staff_promo({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                        [tuple({**it, "period": p, "source_file": str(path)}.get(c) for c in cols) for it in items])
        con.execute("INSERT OR REPLACE INTO staff_promo_files VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (p, str(path), db.now(), *(d.isoformat() if d else "" for d in info["promo"]),
                     *(d.isoformat() if d else "" for d in info["buy"]),
                     *(d.isoformat() if d else "" for d in info["bl"]),
                     sum(1 for i in items if not i["skip"]), sum(1 for i in items if i["skip"]),
                     "; ".join(info["stale"]), unlinked))
    con.close()


def import_file(path):
    info, items = load(path)
    unlinked = link(items)
    save(path, info, items, unlinked)
    return info, items, unlinked


def files():
    init()
    return db.query("SELECT * FROM staff_promo_files ORDER BY promo_start DESC")


def covers(on_date):
    """Is there a staff Excel whose buy period includes this date?"""
    init()
    if not on_date:
        return False
    return bool(db.query("SELECT 1 FROM staff_promo WHERE buy_start<=? AND buy_end>=? LIMIT 1", (on_date, on_date)))


def prices_for(nsg_title, on_date, state):
    """Staff prices (ex GST, per carton) for an NSG block on a date in a state. [] = not in the staff Excel."""
    init()
    rows = db.query("SELECT * FROM staff_promo WHERE nsg_title=? AND skip='' AND buy_start<=? AND buy_end>=?",
                    (nsg_title, on_date, on_date))
    key = f"price_{(state or '').lower()}"
    out = []
    for r in rows:
        v = r.get(key) if key in r else None
        if v is not None:
            out.append((float(v), r))
    return out
