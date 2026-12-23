"""The SharePoint folder layout (synced to the PEARLY PC by OneDrive) and the file names PEARLY gives.

<root>\\<STORE>\\RECENTLY SCANNED INVOICES\\...            managers scan here
<root>\\<STORE>\\INVOICES\\(12) DEC 2026\\<SUPPLIER>\\       dockets
<root>\\<STORE>\\INVOICES\\(12) DEC 2026\\<SUPPLIER>\\INV\\  invoices
<root>\\<STORE>\\INVOICES\\(12) DEC 2026\\PEARLY TO CHECK\\  files PEARLY could not finish
"""
import os
import re
import subprocess
import sys
import time
from datetime import date, datetime
from pathlib import Path

DONE_TOKENS = {"X", "A", "DM", "PC", "I", "F"}
MONTH_RE = re.compile(r"^\((\d{1,2})\)\s+([A-Z]{3})\s+(\d{4})$")


def month_folder_name(d):
    return f"({d.month}) {d.strftime('%b').upper()} {d.year}"


def parse_ddmmyyyy(s):
    try:
        return datetime.strptime(s, "%d.%m.%Y").date()
    except Exception:
        return None


def is_done_name(name):
    """Names staff or PEARLY already handled start with step letters: X, A, DM, PC, I, F."""
    first = Path(name).stem.strip().split(" ")[0].upper() if name.strip() else ""
    return first in DONE_TOKENS


def safe(name):
    return re.sub(r"\s+", " ", re.sub(r'[\\/:*?"<>|]', "-", str(name))).strip()


def file_date(d):
    """Date in file names: no dots, e.g. 17122026."""
    return d.replace(".", "") if d else ""


def invoice_name(status, doc_no, doc_date, docket_matched=False, kind="INV"):
    letters = ["A"] + (["DM"] if docket_matched else [])
    letters.append({"PRICE OK": "PC", "PRICE ERROR": "PRICE ERROR", "NO PC": "NO PC"}[status])
    label = {"Credit Note": "CR", "Tax Invoice": "INV"}.get(kind, "INV")
    return safe(f"{' '.join(letters)} {label} {doc_no} {file_date(doc_date)}") + ".pdf"


def docket_name(doc_no, doc_date, matched):
    return safe(f"{'A DM ' if matched else ''}DOC {doc_no} {file_date(doc_date)}") + ".pdf"


def unique(path: Path):
    if not path.exists():
        return path
    i = 2
    while True:
        p = path.with_name(f"{path.stem} ({i}){path.suffix}")
        if not p.exists():
            return p
        i += 1


# ---------- where to look ----------

def store_dirs(cfg, sites):
    """Only folders listed in Sites.xlsx are stores (the root also has OFFICE INDIA, MILK INVOICES, ...)."""
    root = Path(cfg["stores_root"])
    if not root.exists():
        return []
    by_name = {p.name.strip().lower(): p for p in root.iterdir() if p.is_dir()}
    out = []
    for s in sites:
        p = by_name.get(str(s["Folder name"]).strip().lower())
        if p:
            out.append((s, p))
    return out


def months_to_watch(cfg, today=None):
    today = today or date.today()
    out = [date(today.year, today.month, 1)]
    if today.day <= int(cfg.get("older_months_days", 6)):
        y, m = today.year, today.month
        for _ in range(int(cfg.get("older_months_back", 2))):
            m -= 1
            if m == 0:
                y, m = y - 1, 12
            out.append(date(y, m, 1))
    return out


def candidate_files(cfg, store_dir: Path, today=None):
    """New scans: everything in the scan folder, plus unhandled PDFs in the watched month folders."""
    out = []
    scan = store_dir / cfg["scan_folder"]
    if scan.exists():
        out += [f for f in scan.rglob("*.pdf") if not is_done_name(f.name)]
    inv = store_dir / cfg["invoices_folder"]
    for m in months_to_watch(cfg, today):
        mf = inv / month_folder_name(m)
        if not mf.exists():
            continue
        for f in mf.rglob("*.pdf"):
            if cfg["to_check_folder"].lower() in (p.lower() for p in f.relative_to(mf).parts[:-1]):
                continue      # PEARLY TO CHECK files are re-checked when staff fix them, not on every run
            if not is_done_name(f.name):
                out.append(f)
    return sorted(set(out))


def is_settled(path: Path, minutes):
    """Skip a file still uploading or open: unchanged for a while, non-empty, and not locked."""
    try:
        st = path.stat()
        if st.st_size == 0 or time.time() - st.st_mtime < float(minutes) * 60:
            return False
        if sys.platform == "win32":
            os.rename(path, path)      # fails if someone has the file open
        return True
    except OSError:
        return False


def read_bytes(path: Path):
    """Reading the file makes OneDrive download an online-only file first."""
    with open(path, "rb") as f:
        return f.read()


def free_space(path: Path):
    """Windows + OneDrive: mark the file online-only again so 5,000 invoices a day don't fill the disk."""
    if sys.platform != "win32":
        return
    try:
        subprocess.run(["attrib", "+U", "-P", str(path)], capture_output=True, timeout=10)
    except Exception:
        pass


# ---------- where to put ----------

def month_dir(cfg, store_dir: Path, d):
    return store_dir / cfg["invoices_folder"] / month_folder_name(d)


def to_check_dir(cfg, store_dir: Path, d=None):
    return month_dir(cfg, store_dir, d or date.today()) / cfg["to_check_folder"]


def destination(cfg, store_dir: Path, doc_date, supplier_folder, kind):
    """Invoices and credit notes go in the supplier's INV folder, dockets in the supplier folder."""
    d = parse_ddmmyyyy(doc_date) or date.today()
    base = month_dir(cfg, store_dir, d) / safe(supplier_folder.upper())
    return base / "INV" if kind in ("Tax Invoice", "Credit Note") else base


def move(src: Path, dest_dir: Path, name):
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / name
    if target.exists() and target.resolve() != src.resolve():
        target = unique(target)
    if src.resolve() != target.resolve():
        os.replace(src, target)
    return target
