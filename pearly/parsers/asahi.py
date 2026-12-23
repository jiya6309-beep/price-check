"""Reader for Asahi Beverages (Schweppes / Pepsi) 'Priced Delivery Note' scans.

Columns: Material No | Qty | UoM | Description | Net Unit Ex CDL | Net Total ex CDL | Cont.Dep.Levy (CDL)
         | Net Total ex GST | Total GST | Total Payable
Every line is proven with its own maths:  unit x qty = total ex CDL,  + CDL = total ex GST,  + GST = payable.
"""
import re

from .base import (Line, ParsedDoc, close, find_header, group_rows, label_value, line_height,
                   to_date, to_num)

SPECS = [("code", r"material"), ("qty", r"^qty"), ("uom", r"uom"), ("desc", r"description"),
         ("unit", r"net\s*unit"), ("t1", r"net\s*total"), ("cdl", r"cont"), ("t2", r"net\s*total"),
         ("gst", r"total\s*gst"), ("pay", r"payable")]
NUM_KEYS = ["unit", "t1", "cdl", "t2", "gst", "pay"]


def matches(text):
    t = text.lower()
    return "asahi" in t and ("priced delivery note" in t or "tax invoice" in t or "asahi beverages" in t)


def _repair(ln):
    v = ln.values
    u, t1, c, t2, g, p = (v.get(k) for k in NUM_KEYS)
    # fill blanks from the other values
    if p is None and t2 is not None and g is not None:
        p = round(t2 + g, 2); ln.repaired.append("pay")
    if t2 is None and t1 is not None and c is not None:
        t2 = round(t1 + c, 2); ln.repaired.append("t2")
    if g is None and p is not None and t2 is not None:
        g = round(p - t2, 2); ln.repaired.append("gst")
    if t1 is None and t2 is not None and c is not None:
        t1 = round(t2 - c, 2); ln.repaired.append("t1")
    if c is None and t2 is not None and t1 is not None:
        c = round(t2 - t1, 2); ln.repaired.append("cdl")
    if None in (u, t1, c, t2, g, p):
        ln.problems.append("some prices could not be read")
        v.update(dict(zip(NUM_KEYS, (u, t1, c, t2, g, p))))
        return
    e1, e2 = close(t1 + c, t2), close(t2 + g, p)
    if e1 and not e2:
        rate = g / t2 if t2 else 0
        if close(rate, 0.1, 0.006) or g == 0:
            p = round(t2 + g, 2); ln.repaired.append("pay")
        else:
            g = round(p - t2, 2); ln.repaired.append("gst")
    elif e2 and not e1:
        q = t1 / u if u else 0
        if u and close(q, round(q), 0.01):
            c = round(t2 - t1, 2); ln.repaired.append("cdl")
        else:
            t1 = round(t2 - c, 2); ln.repaired.append("t1")
    elif not e1 and not e2:
        ln.problems.append("line totals do not add up")
    v.update(dict(zip(NUM_KEYS, (u, t1, c, t2, g, p))))
    if u:
        q = t1 / u
        if close(q, round(q), 0.01) and round(q) > 0:
            ln.qty = float(round(q))
        else:
            ln.problems.append("quantity does not match unit price x total")
    if len(ln.repaired) > 1:
        ln.problems.append("more than one value had to be corrected")


def parse(words):
    doc = ParsedDoc(supplier="Asahi")
    text = " ".join(w.text for w in words)
    m = re.search(r"(\d{9})\s*/\s*(\d{2}\.\d{2}\.\d{4})", text)
    if m:
        doc.doc_no, doc.doc_date = m.group(1), m.group(2)
    else:
        doc.problems.append("document number/date not found")
    doc.doc_type = "Tax Invoice"
    doc.sales_order_date = to_date(label_value(words, r"sales\s*order"))
    doc.delivery_date = to_date(label_value(words, r"^delivery\s*no"))
    doc.deliver_to = label_value(words, r"deliver\s*to", max_dx=700)
    doc.invoiced_to = label_value(words, r"invoiced\s*to", max_dx=700)

    head, bottom = find_header(words, SPECS, r"description")
    if not head or not all(k in head for k in ["desc"] + NUM_KEYS):
        doc.problems.append("line table header not found")
        return doc
    lh = line_height(words)
    doc.header_box = (min(w.x0 for w in head.values()), min(w.y0 for w in head.values()),
                      max(w.x1 for w in head.values()), bottom)
    doc.right_edge = head["pay"].x1
    end_w = next((w for w in sorted(words, key=lambda w: w.cy)
                  if w.cy > bottom and re.search(r"no\.?\s*of\s*cartons|^total$", w.text, re.I)), None)
    end_y = end_w.cy - lh * 0.5 if end_w else max(w.y1 for w in words)
    body = [w for w in words if bottom + 2 < w.cy < end_y]
    centers = {k: head[k].cx for k in head}
    # numbers are right aligned: use the right edge of each header for number columns
    rights = {k: head[k].x1 for k in NUM_KEYS}
    desc_left = head["desc"].x0 - (head["desc"].x0 - head.get("uom", head["desc"]).x1) * 0.5
    desc_right = head["unit"].x0 - 10

    for i, row in enumerate(group_rows(body, lh * 0.6)):
        ln = Line(idx=i + 1, y=sum(w.cy for w in row) / len(row),
                  row_box=(min(w.x0 for w in row), min(w.y0 for w in row), max(w.x1 for w in row), max(w.y1 for w in row)))
        desc_words = []
        for w in row:
            if desc_left <= w.cx <= desc_right and not re.fullmatch(r"(?i)c\s*s", w.text):
                desc_words.append(w)
                continue
            if w.x1 < desc_left:
                if re.fullmatch(r"\d{3,10}", w.text):
                    ln.code = w.text
                continue
            key = min(NUM_KEYS, key=lambda k: abs(rights[k] - w.x1))
            n = to_num(w.text)
            if n is not None and key not in ln.values:
                ln.values[key] = n
                ln.boxes[key] = (w.x0, w.y0, w.x1, w.y1)
        ln.description = " ".join(w.text for w in desc_words)
        if not ln.description and not ln.values:
            continue
        if not ln.code:
            ln.problems.append("product code not read")
        _repair(ln)
        if "pay" not in ln.boxes and ln.row_box:
            ln.boxes["pay"] = (head["pay"].x0, ln.row_box[1], rights["pay"], ln.row_box[3])
        doc.lines.append(ln)

    # totals row: proves no line was missed
    last_y = max((ln.y for ln in doc.lines), default=0)
    tot_words = [w for w in words if end_w and w.cy > last_y + lh * 0.5
                 and abs(w.cy - end_w.cy) <= lh * 0.9 and w.x0 > desc_right]
    for w in tot_words:
        n = to_num(w.text)
        if n is None:
            continue
        key = min(["t1", "cdl", "t2", "gst", "pay"], key=lambda k: abs(rights[k] - w.x1))
        doc.totals.setdefault(key, n)
    for k in ["t1", "cdl", "t2", "gst", "pay"]:
        s = round(sum((ln.values.get(k) or 0) for ln in doc.lines), 2)
        if k in doc.totals and not close(s, doc.totals[k], 0.05):
            doc.problems.append(f"lines do not add up to the invoice total ({k}: {s} vs {doc.totals[k]})")
    doc.amount = doc.totals.get("pay") or round(sum((ln.values.get("pay") or 0) for ln in doc.lines), 2)
    if not doc.lines:
        doc.problems.append("no lines found")
    return doc


def invoice_value(ln, rule):
    """SOP: Asahi is checked on 'Total Payable' incl GST, per carton."""
    if not ln.qty:
        return None
    return round(ln.values["pay"] / ln.qty, 4)


def gst_factor(ln):
    t2, g = ln.values.get("t2"), ln.values.get("gst")
    if not t2:
        return 1.1
    return 1.0 if abs(g) < 0.005 else round(1 + g / t2, 3)


def cell_box(ln):
    return ln.boxes.get("pay") or next(iter(ln.boxes.values()), None)


COLUMNS_FOR_AI = ("Material No, Qty, UoM, Description, Net Unit Ex CDL (unit), Net Total ex CDL (t1), "
                  "Cont.Dep.Levy CDL (cdl), Net Total ex GST (t2), Total GST (gst), Total Payable (pay)")


def ai_fix(ln, pr, cfg, page=None):
    """Ask the local AI to read a whole row (e.g. handwriting over a printed value).
    Kept only if the row maths passes and a second read agrees (ai.accept_row)."""
    from .. import ai, ocr
    if not ln.row_box:
        return False, "no row position"
    x0, y0, x1, y1 = ln.row_box
    png = ocr.crop(pr, 0, y0, pr.width, y1, pad=int((y1 - y0) * 0.6), page=page)
    vals = ai.read_json(cfg, png, "This image is one row of a supplier invoice table. Columns: " + COLUMNS_FOR_AI +
                        ". If a printed number is crossed out and another is written by hand, use the handwritten "
                        "one. Give numeric keys unit,t1,cdl,t2,gst,pay.")
    if not vals:
        return False, "AI gave no answer"
    try:
        vals = {k: float(v) for k, v in vals.items() if k in NUM_KEYS and v is not None}
    except Exception:
        return False, "AI answer not numbers"
    before_vals, before_prob, before_rep = dict(ln.values), list(ln.problems), list(ln.repaired)
    ln.values.update(vals); ln.problems, ln.repaired = [], []
    _repair(ln)
    maths_ok = not ln.problems
    ok, why = ai.accept_row(before_vals, {k: ln.values.get(k) for k in NUM_KEYS}, maths_ok,
                            lambda k: ocr.reread_number(pr, ln.boxes.get(k), page))
    if not ok:
        ln.values, ln.problems, ln.repaired = before_vals, before_prob, before_rep
        return False, why
    ln.repaired.append("ai")
    return True, why
