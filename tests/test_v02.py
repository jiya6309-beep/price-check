"""v0.2: folders, splitting, staff promo Excel, AI safety rule, signed updates, the assembly line."""
import json
import shutil
import zipfile
from datetime import date
from pathlib import Path

import pytest

from pearly import ai, folders, promo_staff, split

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "demo" / "samples" / "Asahi sample.pdf"
NSG_P12 = ROOT / "demo" / "samples" / "P12 New Sunrise Promotions 2026.xlsx"


def test_month_folder_names():
    assert folders.month_folder_name(date(2026, 12, 3)) == "(12) DEC 2026"
    assert folders.month_folder_name(date(2027, 1, 20)) == "(1) JAN 2027"


def test_older_months_only_in_first_days():
    cfg = {"older_months_days": 6, "older_months_back": 2}
    assert folders.months_to_watch(cfg, date(2027, 1, 4)) == [date(2027, 1, 1), date(2026, 12, 1), date(2026, 11, 1)]
    assert folders.months_to_watch(cfg, date(2027, 1, 7)) == [date(2027, 1, 1)]


def test_destination_invoice_vs_docket(tmp_path):
    cfg = {"invoices_folder": "INVOICES"}
    inv = folders.destination(cfg, tmp_path, "17.12.2026", "Bega Dairy", "Tax Invoice")
    doc = folders.destination(cfg, tmp_path, "17.12.2026", "Bega Dairy", "Docket")
    assert inv == tmp_path / "INVOICES" / "(12) DEC 2026" / "BEGA DAIRY" / "INV"
    assert doc == tmp_path / "INVOICES" / "(12) DEC 2026" / "BEGA DAIRY"


def test_split_invoice_and_docket():
    pages = ["TAX INVOICE Invoice No: 1234567 Bega Dairy lines...",
             "page 2 of 2 more lines",
             "DELIVERY DOCKET Docket No: 7654321 received by",
             "TAX INVOICE Invoice No: 2223334 second invoice"]
    parts = split.split(pages)
    assert [(p.kind, p.number, p.pages) for p in parts] == [
        ("Tax Invoice", "1234567", [0, 1]), ("Docket", "7654321", [2]), ("Tax Invoice", "2223334", [3])]


def test_staff_dates_and_volume_deals():
    s, e = promo_staff.parse_range("NS P1 Promotions: 21 December 2026 – 19 January 2027")
    assert (s, e) == (date(2026, 12, 21), date(2027, 1, 19))
    s, e = promo_staff.parse_range("Buy Period: 7 December - 19 January 2027")
    assert (s, e) == (date(2026, 12, 7), date(2027, 1, 19))
    assert promo_staff.VOLUME.search("Pepsi or Schweppes Varieties 1.25L SPECIAL 12 CASE BUY")
    assert promo_staff.norm_title("Pepsi or Schweppes Varieties 1.25L - Any 2 for $8.00 (National)") == \
        promo_staff.norm_title("Pepsi or Schweppes Varieties 1.25L")


def test_ai_safety_rule():
    ocr_v = {"t1": 16.70, "cdl": 3.36, "t2": 20.06, "pay": 21.00}
    # one value changed and the maths pins it down -> accepted
    assert ai.accept_row(ocr_v, dict(ocr_v, pay=20.06), True, lambda k: None)[0]
    # maths fails -> refused
    assert not ai.accept_row(ocr_v, dict(ocr_v, pay=20.06), False, lambda k: 20.06)[0]
    # two values changed: needs a second read that agrees on both
    two = dict(ocr_v, t1=17.70, t2=21.06)
    assert not ai.accept_row(ocr_v, two, True, lambda k: None)[0]
    assert ai.accept_row(ocr_v, two, True, lambda k: two[k])[0]


def test_signed_updates(tmp_path, monkeypatch):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives import serialization
    from pearly import updates
    key = Ed25519PrivateKey.generate()
    pub = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()
    kf = tmp_path / "k.pub"; kf.write_text(pub)
    monkeypatch.setattr(updates, "KEY_FILE", kf)
    z = tmp_path / "PEARLY-update-9.9.9.zip"
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("pearly/__main__.py", "")
        f.writestr("WHATSNEW.txt", "test")
    (tmp_path / (z.name + ".sig")).write_text(key.sign(z.read_bytes()).hex())
    up = updates.available({"updates_dir": str(tmp_path)})
    assert up["version"] == "9.9.9" and up["ok"]
    z.write_bytes(z.read_bytes() + b"tampered")
    assert not updates.available({"updates_dir": str(tmp_path)})["ok"]


@pytest.mark.skipif(not (SAMPLE.exists() and NSG_P12.exists()), reason="company sample files not present")
def test_assembly_line_files_the_scan(tmp_path):
    from pearly import config, db, pipeline, promo, settings_files
    store = tmp_path / "stores" / "Mobil Taree South"
    (store / "RECENTLY SCANNED INVOICES").mkdir(parents=True)
    (tmp_path / "stores" / "OFFICE INDIA").mkdir()
    shutil.copyfile(SAMPLE, store / "RECENTLY SCANNED INVOICES" / "scan 0912.pdf")
    db.init(); settings_files.create_defaults()
    sites = settings_files.load_sites()
    if not any(s["Folder name"] == "Mobil Taree South" for s in sites):
        pytest.skip("Sites.xlsx without the sample store (company file, not in the repo)")
    cfg = config.load(); cfg.update(stores_root=str(tmp_path / "stores"), stable_minutes=0,
                                    reports_dir=str(tmp_path / "reports")); config.save(cfg)
    p, rows = promo.load_nsg_excel(NSG_P12); promo.save(p, rows)
    for code in ("10008987", "10008545"):
        settings_files.add_mapping("Schweppes (Asahi)", code, "", "test", "Not on promo list", "test")
    out = pipeline.run_once()
    assert out["found"] == 1 and out["ok"] == 1, out
    filed = store / "INVOICES" / "(10) OCT 2026" / "ASAHI" / "INV" / "A PC INV 814560240 21102026.pdf"
    assert filed.exists()
    assert not (store / "RECENTLY SCANNED INVOICES" / "scan 0912.pdf").exists()
    assert (tmp_path / "reports" / "PEARLY Account OCT-26.xlsx").exists()
