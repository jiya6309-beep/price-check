"""Run with:  python -m pytest tests"""
from datetime import date
from pathlib import Path

import pytest

from pearly import folders, promo
from pearly.parsers import asahi
from pearly.parsers.base import Line

SAMPLE = Path(__file__).resolve().parent.parent / "demo" / "samples" / "Asahi sample.pdf"


def test_buy_period():
    assert promo.parse_buy_period("19th October - 24th November 2026") == (date(2026, 10, 19), date(2026, 11, 24))
    assert promo.parse_buy_period("26th December - 22nd January 2027") == (date(2026, 12, 26), date(2027, 1, 22))


def test_names_follow_the_sop():
    assert folders.invoice_name("PRICE OK", "814560240", "21.10.2026") == "A PC INV 814560240 21102026.pdf"
    assert folders.invoice_name("PRICE OK", "1", "01.01.2027", docket_matched=True) == "A DM PC INV 1 01012027.pdf"
    assert folders.invoice_name("PRICE ERROR", "1", "01.01.2026") == "A PRICE ERROR INV 1 01012026.pdf"
    assert folders.invoice_name("NO PC", "7", "02.12.2026", kind="Credit Note") == "A NO PC CR 7 02122026.pdf"
    assert folders.docket_name("PO_237559", "17.12.2026", True) == "A DM DOC PO_237559 17122026.pdf"


def test_skip_handled_files():
    assert not folders.is_done_name("scan 0912.pdf")
    assert not folders.is_done_name("PO_237559_171226 17122026.pdf")
    assert folders.is_done_name("X A DM DOC PO_237559_011226 01122026.pdf")
    assert folders.is_done_name("A DM DOC PO_237559_171226 17122026.pdf")
    assert folders.is_done_name("A PC INV 1 01012026.pdf")


def test_repair_handwritten_total():
    ln = Line(idx=1, values={"unit": 8.35, "t1": 16.70, "cdl": 3.36, "t2": 20.06, "gst": 0.0})
    asahi._repair(ln)
    assert ln.values["pay"] == 20.06 and ln.qty == 2 and not ln.problems


def test_repair_misread_total():
    ln = Line(idx=1, values={"unit": 20.67, "t1": 20.67, "cdl": 1.68, "t2": 22.35, "gst": 2.24, "pay": 21.59})
    asahi._repair(ln)
    assert abs(ln.values["pay"] - 24.59) < 0.001 and ln.repaired == ["pay"] and not ln.problems


def test_bad_line_goes_to_staff():
    ln = Line(idx=1, values={"unit": 20.67, "t1": 99.0, "cdl": 1.68, "t2": 50.0, "gst": 2.24, "pay": 70.0})
    asahi._repair(ln)
    assert ln.problems


@pytest.mark.skipif(not SAMPLE.exists(), reason="sample scan not present (company file, not in the repo)")
def test_sample_invoice_reads_fully_at_150dpi():
    import fitz
    from pearly import ocr
    pr = ocr.read_page_local(fitz.open(SAMPLE)[0], 150)
    doc = asahi.parse(pr.words)
    assert doc.doc_no == "814560240" and doc.sales_order_date == "19.10.2026"
    assert len(doc.lines) == 11 and not doc.problems
    assert abs(doc.amount - 694.65) < 0.01
