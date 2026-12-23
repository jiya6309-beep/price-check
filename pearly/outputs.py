"""Monthly Excel outputs: the account Excel (company MASTER format) and the Price Error Excel."""
import shutil
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation

from . import db
from .config import BASE, TEMPLATES_XLSX


def template():
    for t in (TEMPLATES_XLSX / "MASTER.xlsx", BASE / "templates_xlsx" / "MASTER.xlsx"):
        if t.exists():
            return t
    raise FileNotFoundError("MASTER.xlsx (account Excel format) is missing. Add it on the Settings page.")
WIDTHS = {"A": 21.4, "B": 23, "C": 26.3, "D": 17.1, "E": 20.4, "F": 16.1, "G": 21, "H": 14.6, "I": 20.7, "J": 29.1, "K": 36.3}
GREEN, RED = "00B050", "C00000"


def month_label(d):
    return d.strftime("%b-%y").upper()


def doc_month(doc_date):
    try:
        return datetime.strptime(doc_date, "%d.%m.%Y")
    except Exception:
        return datetime.now()


def _ddmmyyyy(ts):
    try:
        return datetime.strptime((ts or "")[:10], "%Y-%m-%d").strftime("%d.%m.%Y")
    except ValueError:
        return ""


def remarks(status):
    """Agreed: GOOD TO PAY when fine; left blank on a price error (staff decide)."""
    return {"PRICE OK": "GOOD TO PAY", "NO PC": "GOOD TO PAY"}.get(status, "")


def write_account_excel(reports_dir, month_dt):
    """Rebuilds the month's account Excel from everything PEARLY has processed for that month."""
    reports_dir = Path(reports_dir); reports_dir.mkdir(parents=True, exist_ok=True)
    out = reports_dir / f"PEARLY Account {month_label(month_dt)}.xlsx"
    mm = month_dt.strftime(".%m.%Y")
    docs = [d for d in db.query("SELECT * FROM documents WHERE status IN ('PRICE OK','PRICE ERROR','NO PC') "
                                "AND doc_type!='Docket' ORDER BY site, supplier, doc_date")
            if (d["doc_date"] or "").endswith(mm)]
    tmp = out.with_suffix(".tmp.xlsx")
    shutil.copyfile(template(), tmp)
    out_final, out = out, tmp
    wb = load_workbook(out)
    ws = wb["Sheet1"]
    if ws.max_row > 1:
        ws.delete_rows(2, ws.max_row)
    head_font = Font(name="Calibri", size=12, bold=True)
    for c in ws[1]:
        c.font, c.alignment = head_font, Alignment(horizontal="center")
    ws["K1"] = "NOTE (PEARLY)"; ws["K1"].font = head_font
    for col, w in WIDTHS.items():
        ws.column_dimensions[col].width = w
    ws.freeze_panes = "A2"

    row = 2
    last_site = None
    center = Alignment(horizontal="center")
    for d in docs:
        if last_site is not None and d["site"] != last_site:
            row += 2
        last_site = d["site"]
        amount = d["amount"]
        if d["doc_type"] == "Credit Note" and amount:
            amount = -abs(amount)
        vals = [d["company"] or "", d["site"] or "", d["supplier"] or "", d.get("docket_date") or "",
                d.get("docket_no") or "", d["doc_date"] or "",
                d["doc_no"] or "", amount, d["doc_type"] or "Tax Invoice", remarks(d["status"]),
                (d["reason"] or "")[:200]]
        for i, v in enumerate(vals, 1):
            c = ws.cell(row=row, column=i, value=v)
            c.font = Font(name="Calibri", size=11)
            if i <= 10:
                c.alignment = center
        ws.cell(row=row, column=8).number_format = "0.00"
        rem = ws.cell(row=row, column=10)
        rem.font = Font(name="Calibri", size=11, color=GREEN if rem.value == "GOOD TO PAY" else RED)
        row += 1

    main = wb["MAIN"]
    def last(col):
        return max((c.row for c in main[col] if c.value), default=2)
    for col, src in (("A", "A"), ("B", "B"), ("C", "C"), ("I", "D")):
        dv = DataValidation(type="list", formula1=f"=MAIN!${src}$2:${src}${last(src)}", allow_blank=True)
        ws.add_data_validation(dv); dv.add(f"{col}2:{col}2000")
    wb.save(out)
    return _publish(out, out_final)


def _publish(tmp, final):
    """Replace the shared file in one step; if staff have it open, save next to it instead."""
    import os
    try:
        os.replace(tmp, final)
        return final
    except PermissionError:
        alt = final.with_name(final.stem + " (new).xlsx")
        os.replace(tmp, alt)
        return alt


ERR_COLS = ["Sr No", "Inv/Doc Date", "Inv No", "Site Name", "State", "Supplier", "Supplier A/C No",
            "Product Code", "Product Description", "Promo Type", "Qty Received", "Unit (CTN/UNIT)",
            "Promotion Price", "Invoice Charged", "Actual Price", "Credit Claim Amt", "Price Check Date",
            "Remarks (EX.GST/INCL.GST)", "Price Check Name"]


def write_price_errors(reports_dir, month_dt, checker):
    reports_dir = Path(reports_dir); reports_dir.mkdir(parents=True, exist_ok=True)
    out = reports_dir / f"PEARLY Price Errors {month_label(month_dt)}.xlsx"
    mm = month_dt.strftime(".%m.%Y")
    rows = db.query("SELECT l.*, d.doc_date, d.doc_no, d.site, d.state, d.supplier, d.processed_at, d.reason dreason, "
                    "d.error_unit "
                    "FROM lines l JOIN documents d ON d.id=l.doc_id WHERE l.result='PRICE ERROR' "
                    "ORDER BY d.doc_date, d.doc_no, l.idx")
    rows = [r for r in rows if (r["doc_date"] or "").endswith(mm)]
    wb = Workbook(); ws = wb.active; ws.title = "Price Errors"
    ws["A1"] = "TOTAL CLAIM"; ws["A1"].font = Font(bold=True, size=12)
    ws["P1"] = f"=SUM(P4:P{max(4, 3 + len(rows))})"
    ws["P1"].font = Font(bold=True, size=12, color=RED); ws["P1"].number_format = "$#,##0.00"
    ws["A2"] = ("Actual Price = price on the invoice. Invoice Charged = line total on the invoice (to be confirmed "
                "with a staff example). Credit Claim = (Actual Price - Promotion Price) x Qty.")
    ws["A2"].font = Font(italic=True, color="666666")
    ws.append(ERR_COLS)
    fill = PatternFill("solid", fgColor="1F4E78")
    for c in ws[3]:
        c.font, c.fill = Font(bold=True, color="FFFFFF"), fill
        c.alignment = Alignment(horizontal="center", wrap_text=True)
    for i, r in enumerate(rows, 1):
        n = 3 + i
        ws.append([i, r["doc_date"], r["doc_no"], r["site"], r["state"], r["supplier"], "", r["code"],
                   r["description"], r["promo_type"], r["qty"], r["error_unit"] if r["error_unit"] is not None else "CTN",
                   r["promo_value"], f"=O{n}*K{n}", r["invoice_value"], f"=(O{n}-M{n})*K{n}",
                   _ddmmyyyy(r["processed_at"]), r["basis"] or "", checker])
        for col in "MNOP":
            ws[f"{col}{n}"].number_format = "0.00"
    for i, w in enumerate([6, 12, 14, 22, 7, 16, 14, 13, 38, 10, 10, 10, 12, 12, 11, 13, 14, 16, 14], 1):
        ws.column_dimensions[ws.cell(row=3, column=i).column_letter].width = w
    ws.freeze_panes = "A4"
    tmp = out.with_suffix(".tmp.xlsx")
    wb.save(tmp)
    return _publish(tmp, out)
