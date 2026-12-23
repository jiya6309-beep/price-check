"""Shared tools for supplier readers: find the table header, group words into rows, read numbers."""
import re
from dataclasses import dataclass, field
from statistics import median

NUM = re.compile(r"-?\d{1,3}(?:,\d{3})*\.\d{2}|-?\d+\.\d{2}")
DATE = re.compile(r"(\d{2})[./](\d{2})[./](\d{4})")


@dataclass
class Line:
    idx: int
    code: str = ""
    description: str = ""
    qty: float = None
    values: dict = field(default_factory=dict)      # column key -> number
    boxes: dict = field(default_factory=dict)       # column key -> (x0,y0,x1,y1) in upright image
    y: float = 0
    row_box: tuple = None
    repaired: list = field(default_factory=list)
    problems: list = field(default_factory=list)


@dataclass
class ParsedDoc:
    supplier: str = ""
    doc_type: str = "Tax Invoice"
    doc_no: str = ""
    doc_date: str = ""              # dd.mm.yyyy
    sales_order_date: str = ""
    delivery_date: str = ""
    deliver_to: str = ""
    invoiced_to: str = ""
    amount: float = None
    lines: list = field(default_factory=list)
    totals: dict = field(default_factory=dict)
    problems: list = field(default_factory=list)
    header_box: tuple = None        # area of the table header (upright image)
    right_edge: float = 0


def to_num(text):
    t = str(text).replace(" ", "")
    m = NUM.search(t)
    if not m:
        return None
    return float(m.group().replace(",", ""))


def to_date(text):
    m = DATE.search(str(text))
    return f"{m.group(1)}.{m.group(2)}.{m.group(3)}" if m else ""


def iso(ddmmyyyy):
    m = DATE.search(ddmmyyyy or "")
    return f"{m.group(3)}-{m.group(2)}-{m.group(1)}" if m else ""


def line_height(words):
    hs = [w.h for w in words if w.h > 0]
    return median(hs) if hs else 20


def find_header(words, specs, anchor_regex, band=None):
    """specs: ordered list of (key, regex). Returns {key: word} for the header row near the anchor word."""
    anchor = next((w for w in words if re.search(anchor_regex, w.text, re.I)), None)
    if not anchor:
        return None, None
    band = band or line_height(words) * 1.4
    near = sorted([w for w in words if abs(w.cy - anchor.cy) <= band], key=lambda w: w.x0)
    out, last_x = {}, -1
    for key, rx in specs:
        hit = next((w for w in near if w.x0 > last_x - 5 and w not in out.values() and re.search(rx, w.text, re.I)), None)
        if hit:
            out[key] = hit
            last_x = hit.x0
    bottom = max(w.y1 for w in near)
    return out, bottom


def group_rows(words, tol):
    rows = []
    for w in sorted(words, key=lambda w: w.cy):
        if rows and abs(rows[-1][-1].cy - w.cy) <= tol:
            rows[-1].append(w)
        else:
            rows.append([w])
    return [sorted(r, key=lambda w: w.x0) for r in rows]


def label_value(words, label_regex, max_dx=900, tol=None):
    """Text to the right of a label on the same line, e.g. 'Sales Order No:' -> '1571157056/19.10.2026'."""
    lab = next((w for w in words if re.search(label_regex, w.text, re.I)), None)
    if not lab:
        return ""
    t = tol or max(12, lab.h * 0.7)
    right = sorted([w for w in words if w.x0 > lab.x1 - 2 and abs(w.cy - lab.cy) <= t and w.x0 - lab.x1 < max_dx],
                   key=lambda w: w.x0)
    if not right:
        return ""
    out = [right[0]]
    for w in right[1:]:
        if w.x0 - out[-1].x1 > 120:
            break
        out.append(w)
    return " ".join(w.text for w in out).strip()


def close(a, b, tol=0.02):
    return a is not None and b is not None and abs(a - b) <= tol
