"""Reading pages.

1. Text layer: PDFs that already contain text are read directly (no OCR, ~0.003 s a page).
2. Local OCR  = RapidOCR (PaddleOCR's models, free, runs on the office PC). One engine per worker thread.
3. Azure Read = optional, off by default, capped in rupees per month and per day.
"""
import threading
import time
from dataclasses import dataclass, field

import fitz  # PyMuPDF
import numpy as np

from . import usage

_local_engines = threading.local()
_threads = {"n": 0}


def set_threads(n):
    """CPU threads per OCR engine. With several read workers, each gets its share of the cores,
    so they don't fight over the CPU."""
    _threads["n"] = max(0, int(n))


def _patch_threads():
    import rapidocr_onnxruntime.utils as u
    if getattr(u, "_pearly_patched", False):
        return
    base = u.SessionOptions

    def options():
        o = base()
        if _threads["n"]:
            o.intra_op_num_threads = _threads["n"]
            o.inter_op_num_threads = 1
        return o
    u.SessionOptions = options
    u._pearly_patched = True


def _engine():
    eng = getattr(_local_engines, "eng", None)
    if eng is None:
        _patch_threads()
        from rapidocr_onnxruntime import RapidOCR
        eng = _local_engines.eng = RapidOCR()
    return eng


@dataclass
class Word:
    text: str
    conf: float
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def cx(self):
        return (self.x0 + self.x1) / 2

    @property
    def cy(self):
        return (self.y0 + self.y1) / 2

    @property
    def h(self):
        return self.y1 - self.y0


@dataclass
class PageRead:
    page_no: int
    k: int                  # how many times the image was turned 90 degrees anti-clockwise to read it
    scale: float            # pixels per PDF point
    orig_w: int
    orig_h: int
    words: list = field(default_factory=list)
    engine: str = "local"
    image: object = None    # the upright image (numpy, grayscale) - used for crops
    seconds: float = 0.0

    @property
    def width(self):
        return self.orig_h if self.k % 2 else self.orig_w

    @property
    def height(self):
        return self.orig_w if self.k % 2 else self.orig_h

    def to_pixel(self, x, y):
        """Point in the upright image -> point in the image as rendered from the PDF."""
        W, H, k = self.orig_w, self.orig_h, self.k % 4
        if k == 0:
            return x, y
        if k == 1:
            return W - y, x
        if k == 2:
            return W - x, H - y
        return y, H - x

    def to_page(self, page, x, y):
        px, py = self.to_pixel(x, y)
        return fitz.Point(px / self.scale, py / self.scale) * page.derotation_matrix

    def text_rotation(self, page):
        """Angle to pass to PyMuPDF so new text reads the same way as the scan's own text."""
        return (-(self.k % 4) * 90) % 360


def render(page, dpi):
    pix = page.get_pixmap(dpi=dpi, colorspace=fitz.csGRAY)
    return np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.h, pix.w).copy()


def _to_bgr(gray):
    return np.repeat(gray[:, :, None], 3, axis=2)


def _local(gray):
    res, _ = _engine()(_to_bgr(gray))
    words = []
    for box, txt, conf in res or []:
        xs = [p[0] for p in box]; ys = [p[1] for p in box]
        words.append(Word(str(txt), float(conf), min(xs), min(ys), max(xs), max(ys)))
    return words


def detect_turn(gray):
    """Which way up is the scan? Fast: text detection only (no reading).
    Text boxes wider than tall = upright or upside down; taller than wide = sideways.
    Then the angle classifier on the biggest text lines decides between the two remaining ways."""
    eng = _engine()
    step = max(1, int(round(max(gray.shape) / 960)))
    small = np.ascontiguousarray(gray[::step, ::step])

    def boxes_of(img):
        b, _ = eng.text_detector(_to_bgr(img))
        return [] if b is None else list(b)

    boxes = boxes_of(small)
    if not boxes:
        return 0
    ratios = sorted((b[:, 0].max() - b[:, 0].min()) / max(1.0, b[:, 1].max() - b[:, 1].min()) for b in boxes)
    k = 1 if ratios[len(ratios) // 2] < 1.0 else 0
    img = np.ascontiguousarray(np.rot90(small, k)) if k else small
    if k:
        boxes = boxes_of(img)
        if not boxes:
            return k
    boxes.sort(key=lambda b: -(b[:, 0].max() - b[:, 0].min()))
    crops = eng.get_crop_img_list(_to_bgr(img), np.array(boxes[:15], dtype=np.float32))
    _, res, _ = eng.text_cls(crops)
    flipped = sum(1 for lab, score in res if str(lab) == "180" and float(score) > 0.6)
    if flipped > len(res) / 2:
        k += 2
    return k % 4


def read_page_local(page, dpi=150):
    t = time.time()
    gray = render(page, dpi)
    k = detect_turn(gray)
    up = np.ascontiguousarray(np.rot90(gray, k))
    pr = PageRead(page.number, k, dpi / 72.0, gray.shape[1], gray.shape[0], engine="local", image=up)
    pr.words = _local(up)
    pr.seconds = time.time() - t
    return pr


def read_page_text(page, dpi=150, min_words=20):
    """Words straight from the PDF's text layer, scaled like a rendered image. None if there is no usable text."""
    if page.rotation:
        return None
    raw = page.get_text("words")
    if len(raw) < min_words or not any(any(ch.isdigit() for ch in w[4]) for w in raw):
        return None
    sc = dpi / 72.0
    r = page.rect
    pr = PageRead(page.number, 0, sc, int(r.width * sc), int(r.height * sc), engine="text")
    pr.words = [Word(w[4], 1.0, w[0] * sc, w[1] * sc, w[2] * sc, w[3] * sc) for w in raw]
    pr._page = page.parent.name, page.number
    return pr


def read_page(page, cfg):
    """Text layer first, then local OCR."""
    dpi = int(cfg["reading"].get("dpi") or 150)
    if cfg["reading"].get("use_text_layer", True):
        t = time.time()
        pr = read_page_text(page, dpi)
        if pr:
            pr.seconds = time.time() - t
            return pr
    return read_page_local(page, dpi)


def ensure_image(pr, page):
    """Text-layer reads have no picture yet: render one when a crop is needed."""
    if pr.image is None:
        pr.image = render(page, int(round(pr.scale * 72)))
    return pr.image


def read_page_azure(page, cfg, dpi=150, k=None):
    """Azure Read on the upright image (company's own Microsoft account). None if off, not set up or over the cap."""
    import httpx
    az = cfg["azure"]
    if not az.get("enabled") or not az.get("endpoint") or not az.get("key"):
        return None
    if usage.over_budget(cfg, "azure"):
        return None
    ocfg = {"azure_endpoint": az["endpoint"], "azure_key": az["key"]}
    gray = render(page, dpi)
    if k is None:
        k = detect_turn(gray)
    up = np.ascontiguousarray(np.rot90(gray, k))
    import cv2
    ok, png = cv2.imencode(".png", up)
    url = ocfg["azure_endpoint"].rstrip("/") + "/documentintelligence/documentModels/prebuilt-read:analyze?api-version=2024-11-30"
    headers = {"Ocp-Apim-Subscription-Key": ocfg["azure_key"], "Content-Type": "application/octet-stream"}
    r = httpx.post(url, headers=headers, content=png.tobytes(), timeout=60)
    r.raise_for_status()
    op = r.headers["operation-location"]
    for _ in range(60):
        time.sleep(1)
        rr = httpx.get(op, headers={"Ocp-Apim-Subscription-Key": ocfg["azure_key"]}, timeout=30).json()
        if rr.get("status") in ("succeeded", "failed"):
            break
    usage.log(cfg, "azure", "read page", pages=1)
    if rr.get("status") != "succeeded":
        return None
    pr = PageRead(page.number, k, dpi / 72.0, gray.shape[1], gray.shape[0], engine="azure", image=up)
    for pg in rr["analyzeResult"].get("pages", []):
        for w in pg.get("words", []):
            poly = w["polygon"]
            xs, ys = poly[0::2], poly[1::2]
            pr.words.append(Word(w["content"], float(w.get("confidence", 0.9)), min(xs), min(ys), max(xs), max(ys)))
    return pr


def test_azure(cfg):
    """Send a tiny generated page to Azure to prove the key works."""
    doc = fitz.open()
    p = doc.new_page(width=300, height=120)
    p.insert_text((20, 60), "PEARLY TEST 123", fontsize=20)
    tmp = dict(cfg); tmp["azure"] = dict(cfg["azure"], enabled=True)
    pr = read_page_azure(p, tmp, dpi=150, k=0)
    if pr is None:
        return False, "Not set up, or the monthly budget is used up."
    text = " ".join(w.text for w in pr.words)
    return ("PEARLY" in text.upper()), f"Azure read: '{text}'"


def crop(pr, x0, y0, x1, y1, pad=6, page=None):
    img = pr.image if pr.image is not None else ensure_image(pr, page)
    h, w = img.shape
    a, b = max(0, int(x0 - pad)), max(0, int(y0 - pad))
    c, d = min(w, int(x1 + pad)), min(h, int(y1 + pad))
    import cv2
    ok, png = cv2.imencode(".png", img[b:d, a:c])
    return png.tobytes()


def reread_number(pr, box, page=None):
    """Second, independent read of one cell: enlarged, black-and-white, read again by local OCR."""
    import cv2
    if not box:
        return None
    img = pr.image if pr.image is not None else ensure_image(pr, page)
    x0, y0, x1, y1 = box
    h, w = img.shape
    pad = max(4, int((y1 - y0) * 0.3))
    a, b, c, d = max(0, int(x0 - pad)), max(0, int(y0 - pad)), min(w, int(x1 + pad)), min(h, int(y1 + pad))
    cut = img[b:d, a:c]
    if cut.size == 0:
        return None
    big = cv2.resize(cut, None, fx=2.5, fy=2.5, interpolation=cv2.INTER_CUBIC)
    _, bw = cv2.threshold(big, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    words = _local(bw)
    txt = "".join(w.text for w in sorted(words, key=lambda w: w.x0)).replace(",", "").replace(" ", "")
    import re
    m = re.search(r"-?\d+\.\d{2}|-?\d+", txt)
    return float(m.group()) if m else None
