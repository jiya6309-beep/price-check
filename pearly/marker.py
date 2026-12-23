"""Draws PEARLY's marks onto the scan, in the same style staff use today:
red stamp (name, date, result), red ticks on checked lines, a cross + promo price on wrong lines,
an orange '?' on lines a person must look at."""
import fitz

from .pricecheck import ERROR, OK, PENDING

RED = (0.85, 0.0, 0.0)
ORANGE = (0.95, 0.5, 0.0)


class Pen:
    """Draws in 'upright image' pixels, converted onto the PDF page."""

    def __init__(self, page, pr):
        self.page, self.pr = page, pr
        self.rot = pr.text_rotation(page)
        self.pt_per_px = 1.0 / pr.scale

    def P(self, x, y):
        return self.pr.to_page(self.page, x, y)

    def line(self, pts, color, width_px=4):
        shape = self.page.new_shape()
        shape.draw_polyline([self.P(x, y) for x, y in pts])
        shape.finish(color=color, width=width_px * self.pt_per_px, closePath=False, lineCap=1, lineJoin=1)
        shape.commit()

    def rect(self, x0, y0, x1, y1, color, width_px=3, fill=None):
        shape = self.page.new_shape()
        shape.draw_polyline([self.P(x0, y0), self.P(x1, y0), self.P(x1, y1), self.P(x0, y1), self.P(x0, y0)])
        shape.finish(color=color, fill=fill, width=width_px * self.pt_per_px, closePath=True)
        shape.commit()

    def text(self, x, y_base, s, size_px, color, bold=True):
        self.page.insert_text(self.P(x, y_base), s, fontsize=size_px * self.pt_per_px,
                              fontname="hebo" if bold else "helv", color=color, rotate=self.rot)

    def tick(self, x, cy, size, color=RED):
        self.line([(x, cy), (x + size * 0.35, cy + size * 0.45), (x + size, cy - size * 0.55)], color, size * 0.14)

    def cross(self, x, cy, size, color=RED):
        h = size / 2
        self.line([(x, cy - h), (x + size, cy + h)], color, size * 0.13)
        self.line([(x, cy + h), (x + size, cy - h)], color, size * 0.13)


def _free_spot(pr, w, h):
    """Find an empty area near the top-right of the page for the stamp."""
    boxes = [(wd.x0, wd.y0, wd.x1, wd.y1) for wd in pr.words]
    W, H = pr.width, pr.height
    step = max(20, int(h / 3))
    for y in range(int(H * 0.03), int(H * 0.5), step):
        for x in range(int(W - w - W * 0.03), int(W * 0.35), -step):
            r = (x - 10, y - 10, x + w + 10, y + h + 10)
            if not any(not (b[2] < r[0] or b[0] > r[2] or b[3] < r[1] or b[1] > r[3]) for b in boxes):
                return x, y
    return W - w - 20, 20


def mark(src_pdf, out_pdf, page_reads, results, status, checker, check_date, promo_label="PROMO"):
    """page_reads[i] is the reading of page i of src_pdf. Each result has .page (index into page_reads).
    Stamp (agreed format):  Name: PEARLY / PRICE OK / 21.12.2026"""
    doc = fitz.open(src_pdf)
    first = page_reads[0]
    page = doc[0]
    pen = Pen(page, first)
    lh = sorted(w.h for w in first.words)[len(first.words) // 2] if first.words else 24

    s_line = lh * 0.9
    overflow = []
    for r in results:
        if r.result == ERROR and r.box and getattr(r, "page", 0) == 0:
            label = f"{promo_label} ${r.promo_value:.2f}".strip()
            mx = r.box[2] + lh * 0.4
            if mx + s_line * 1.3 + len(label) * s_line * 0.6 > first.width - 8:
                overflow.append(f"Line {r.idx} ({r.code}): {label}")

    # stamp
    big = lh * 1.5
    w = big * max(9.5, 0.62 * max([len(t) for t in overflow] + [0]) * 0.75)
    h = big * 4.2 + len(overflow) * big * 0.9
    x, y = _free_spot(first, w, h)
    pen.rect(x, y, x + w, y + h, RED, width_px=max(3, lh * 0.15), fill=(1, 1, 1))
    pen.text(x + big * 0.5, y + big * 1.25, f"Name: {checker}", big * 0.95, RED)
    pen.text(x + big * 0.5, y + big * 2.5, status, big * 1.05, RED)
    pen.text(x + big * 0.5, y + big * 3.7, check_date, big * 0.85, RED, bold=False)
    for i, t in enumerate(overflow):
        pen.text(x + big * 0.5, y + big * (4.6 + i * 0.9), t, big * 0.7, RED, bold=False)

    # line marks next to the checked value, on the page the line is on
    pens = {0: pen}
    for r in results:
        if not r.box:
            continue
        pi = getattr(r, "page", 0) or 0
        if pi >= len(page_reads):
            continue
        if pi not in pens:
            pens[pi] = Pen(doc[pi], page_reads[pi])
        pen = pens[pi]
        x0, y0, x1, y1 = r.box
        cy, s = (y0 + y1) / 2, s_line
        mx = x1 + lh * 0.4
        if r.result == OK:
            pen.tick(mx, cy, s)
        elif r.result == ERROR:
            pen.cross(mx, cy, s)
            label = f"{promo_label} ${r.promo_value:.2f}".strip()
            if not any(t.startswith(f"Line {r.idx} ") for t in overflow):
                pen.text(mx + s * 1.3, cy + s * 0.4, label, s * 0.95, RED)
        elif r.result == PENDING:
            pen.text(mx, cy + s * 0.45, "?", s * 1.3, ORANGE)

    doc.save(out_pdf, garbage=3, deflate=True)
    doc.close()
