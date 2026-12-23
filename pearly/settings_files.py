"""The Excel settings files staff can edit: suppliers, sites, product mapping, special lists."""
import re
import threading
from datetime import datetime

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation

from .config import SETTINGS_DIR

SUPPLIERS_FILE = SETTINGS_DIR / "Supplier Rules.xlsx"
SITES_FILE = SETTINGS_DIR / "Sites.xlsx"
MAPPING_FILE = SETTINGS_DIR / "Product Mapping.xlsx"
SPECIAL_FILE = SETTINGS_DIR / "Special Lists.xlsx"

_lock = threading.Lock()

SUPPLIER_COLS = ["Supplier", "Name in account Excel", "Words on invoice", "Reader", "Price column",
                 "GST basis", "Date used", "Tolerance", "Tolerance per", "Error Excel unit",
                 "Docket required", "Claim within hours", "Names in NSG Excel", "Special rule", "Active", "Folder name", "Name in staff promo Excel"]

SUPPLIER_ROWS = [
    ["Coke", "Coke", "coca-cola europacific; ccep; coca cola", "", "Price Net", "Ex GST", "Invoice", 0.21, "CTN", "CTN", "No", "", "CCEP", "", "Yes", "COCA COLA", "COKE"],
    ["Frucor (Suntory)", "Suntory", "frucor; suntory oceania", "", "Net Price", "Incl GST", "Invoice", 0.21, "CTN", "CTN", "No", "", "Suntory Oceania", "", "Yes", "FRUCOR", "FRUCOR"],
    ["Schweppes (Asahi)", "Asahi", "asahi beverages; asahi lifestyle; priced delivery note", "asahi", "Total Payable", "Incl GST", "Sales order", 0.21, "CTN", "CTN", "No", "", "Asahi Lifestyle Beverages", "", "Yes", "ASAHI", "ASAHI"],
    ["The Distributors", "The Dist", "the distributors", "", "Price incl Levy", "Ex GST", "Invoice", 0.21, "CTN", "", "No", 24, "", "Rows marked 'pricing through The Distributors'", "Yes", "THE DISTRIBUTORS", "THE DIST"],
    ["PFD", "PFD", "pfd food services", "", "Price", "Ex GST", "Invoice", 1.00, "CTN", "CTN", "No", "", "PFD Food Services", "", "Yes", "PFD", "PFD"],
    ["Bega", "Bega", "bega", "", "Total incl. Taxes", "Incl GST", "Delivery", 0.10, "UNIT", "UNIT", "Yes", "", "Bega Dairy and Drinks", "Own buy period", "Yes", "BEGA DAIRY", "BEGA"],
    ["Lactalis", "Lactalis", "lactalis", "", "Price per Item", "Incl GST", "Delivery", 0.10, "UNIT", "UNIT", "Yes", 24, "Lactalis Australia Pty Ltd", "Tier-1 codes only; own buy period", "Yes", "LACTALIS", "LACTALIS"],
    ["Streets (Unilever)", "Unilever", "unilever; streets", "", "Total Net Value", "Ex GST", "Invoice", 0.21, "CTN", "CTN", "Yes", "", "Streets Unilever", "", "Yes", "STREETS", "STREETS"],
    ["Peters", "Peters", "peters ice cream", "", "Price", "Ex GST", "Invoice", 0.21, "CTN", "CTN", "No", "", "Peters Ice Cream", "", "Yes", "PETERS", "PETERS"],
    ["IPL", "IPL", "ipl", "", "Total Ex GST", "Ex GST", "Invoice", 0.21, "CTN", "", "Yes", "", "", "Colour dot discounts (Special Lists)", "Yes", "IPL", ""],
    ["Bonfect", "Bonfect", "bonfect", "", "Net Price ex GST", "Ex GST", "Invoice", 5, "INVOICE", "CTN", "No", "", "", "Tolerance is for the whole invoice", "Yes", "BONFECT", ""],
    ["MobiGo", "Mobigo", "mobigo", "", "Unit Price", "Ex GST", "Invoice", 1, "ITEM", "ITEM", "No", "", "", "", "Yes", "MOBIGO", ""],
    ["Statewide Oil", "Statewide Oil", "statewide oil", "", "Unit Price", "Ex GST", "Invoice", 1.00, "ITEM", "ITEM", "Yes", "", "", "", "Yes", "STATEWIDE OIL", ""],
    ["Melitta", "Melitta", "melitta", "", "Unit Price", "Ex GST", "Invoice", 0, "ITEM", "ITEM", "Yes", "", "", "Any difference is an error", "Yes", "MELITTA", ""],
    ["Supagas", "SupaGas", "supagas; supa gas", "", "Item Price", "Ex GST", "Invoice", 1.00, "ITEM", "ITEM", "Yes", "", "", "", "Yes", "SUPAGAS", ""],
    ["C-Store (Metcash)", "C-Store", "metcash; campbells", "", "Cost ex GST", "Ex GST", "Invoice", 0.21, "CTN", "CTN", "No", 24, "", "Raise errors within 24 h", "Yes", "C-STORE", "METCASH"],
    ["YouFoodz", "YouFoodz", "youfoodz", "", "Unit Price", "Ex GST", "Invoice", 0.21, "CTN", "CTN", "No", "", "Youfoodz", "Own buy period", "Yes", "YOUFOODZ", ""],
]

SITE_COLS = ["Folder name", "Site name", "Company", "State", "Names on invoices", "Active"]
MAPPING_COLS = ["Supplier", "Supplier product code", "Barcode (APN)", "Description", "Status", "Confirmed by", "Date",
                "Staff promo item"]

HEADER_FILL = PatternFill("solid", fgColor="1F4E78")
HEADER_FONT = Font(bold=True, color="FFFFFF")
NOTE_FONT = Font(italic=True, color="666666")


def _norm(s):
    return re.sub(r"\s+", " ", str(s or "")).strip()


def _header(ws, cols, widths=None):
    ws.append(cols)
    for i, c in enumerate(ws[1], 1):
        c.fill, c.font = HEADER_FILL, HEADER_FONT
        c.alignment = Alignment(wrap_text=True, vertical="center")
        ws.column_dimensions[c.column_letter].width = (widths or {}).get(i, 18)
    ws.freeze_panes = "A2"


def _how_to(wb, lines):
    ws = wb.create_sheet("How to use")
    ws.column_dimensions["A"].width = 110
    for ln in lines:
        ws.append([ln])
    ws["A1"].font = Font(bold=True, size=13)


# ---------- create defaults ----------

def create_defaults(site_names=None, site_company=None, site_state=None, mapping_seed=None, force=False):
    from .config import _first_run_copy
    _first_run_copy()
    SETTINGS_DIR.mkdir(parents=True, exist_ok=True)
    if force or not SUPPLIERS_FILE.exists():
        wb = Workbook(); ws = wb.active; ws.title = "Suppliers"
        _header(ws, SUPPLIER_COLS, {1: 22, 2: 18, 3: 42, 4: 10, 5: 20, 13: 28, 14: 36})
        for r in SUPPLIER_ROWS:
            ws.append(r)
        for col, opts in (("F", '"Ex GST,Incl GST"'), ("G", '"Invoice,Sales order,Delivery"'),
                          ("I", '"CTN,UNIT,ITEM,INVOICE"'), ("K", '"Yes,No"'), ("O", '"Yes,No"')):
            dv = DataValidation(type="list", formula1=opts, allow_blank=True)
            ws.add_data_validation(dv); dv.add(f"{col}2:{col}200")
        _how_to(wb, [
            "Supplier Rules: one row per supplier, taken from the Price Checking SOP 2025.",
            "Words on invoice: words PEARLY looks for to recognise the supplier (separate with ;).",
            "Reader: the built-in reader for this supplier's layout. Blank = not built yet (documents go to the review list).",
            "Price column / GST basis / Date used / Tolerance: the SOP rule for that supplier.",
            "Tolerance per: CTN = per carton, UNIT = per unit, ITEM = per item, INVOICE = whole invoice.",
            "Names in NSG Excel: how the supplier is written in the NSG promotion Excel (separate with ;).",
            "Change a value, save the file, and PEARLY uses it on the next run. Do not rename the columns.",
        ])
        wb.save(SUPPLIERS_FILE)

    if force or not SITES_FILE.exists():
        wb = Workbook(); ws = wb.active; ws.title = "Sites"
        _header(ws, SITE_COLS, {1: 30, 2: 30, 3: 26, 4: 8, 5: 40, 6: 8})
        for name in (site_names or []):
            n = _norm(name)
            ws.append([n, n, (site_company or {}).get(n, ""), (site_state or {}).get(n, ""),
                       n.upper(), "Yes"])
        dv = DataValidation(type="list", formula1='"NSW,QLD,VIC,SA,WA,TAS,NT,ACT"', allow_blank=True)
        ws.add_data_validation(dv); dv.add("D2:D1000")
        _how_to(wb, [
            "Sites: one row per store.",
            "Folder name: the store's folder name inside the stores folder (exactly as on SharePoint).",
            "Site name / Company: as written in the account Excel.",
            "State: NSW, QLD, VIC, SA, WA... needed to pick the right promo price.",
            "Names on invoices: how suppliers print the site in 'Deliver To' (separate with ;).",
            "Rows with a blank State or Company are flagged on the dashboard.",
        ])
        wb.save(SITES_FILE)

    if force or not MAPPING_FILE.exists():
        wb = Workbook(); ws = wb.active; ws.title = "Mapping"
        _header(ws, MAPPING_COLS, {1: 20, 2: 22, 3: 18, 4: 44, 5: 16, 6: 16, 7: 12})
        for r in (mapping_seed or []):
            ws.append(r)
        dv = DataValidation(type="list", formula1='"Confirmed,Not on promo list"', allow_blank=True)
        ws.add_data_validation(dv); dv.add("E2:E20000")
        _how_to(wb, [
            "Product Mapping: links a supplier's own product code to the barcode (APN) used in the promotion Excel.",
            "PEARLY adds rows here when staff confirm a product on the Review page.",
            "Status 'Confirmed' + a barcode: the line is checked against the promotion.",
            "Status 'Not on promo list': PEARLY treats the product as not on promotion.",
        ])
        wb.save(MAPPING_FILE)

    if force or not SPECIAL_FILE.exists():
        wb = Workbook()
        ws = wb.active; ws.title = "Lactalis Tier 1"
        _header(ws, ["State", "Product code"])
        for c in ["42112", "47933", "73893", "73894", "73896", "16110", "41339", "41275", "16010"]:
            ws.append(["NSW", c])
        ws2 = wb.create_sheet("IPL Discounts")
        _header(ws2, ["Dot colour", "Discount %", "Checked by PEARLY"])
        for r in [["Green", 15, "Yes"], ["Purple", 17.5, "No"], ["Yellow", 10, "No"], ["Colourless", 0, "Yes"]]:
            ws2.append(r)
        ws3 = wb.create_sheet("GST free words")
        _header(ws3, ["Word in description"])
        for w in ["milk", "water", "yoghurt", "bread", "eggs"]:
            ws3.append([w])
        wb.save(SPECIAL_FILE)


# ---------- loaders ----------

def _rows(path, sheet=None):
    wb = load_workbook(path, data_only=True, read_only=True)
    ws = wb[sheet] if sheet else wb.worksheets[0]
    it = ws.iter_rows(values_only=True)
    head = [_norm(h) for h in next(it)]
    out = []
    for r in it:
        if not any(v not in (None, "") for v in r):
            continue
        out.append({head[i]: r[i] for i in range(min(len(head), len(r)))})
    wb.close()
    return out


def load_suppliers():
    rows = []
    for r in _rows(SUPPLIERS_FILE):
        if _norm(r.get("Active")).lower() == "no":
            continue
        r["keywords"] = [k.strip().lower() for k in str(r.get("Words on invoice") or "").split(";") if k.strip()]
        r["nsg_names"] = [k.strip().lower() for k in str(r.get("Names in NSG Excel") or "").split(";") if k.strip()]
        r["staff_name"] = _norm(r.get("Name in staff promo Excel")).upper()
        r["folder"] = _norm(r.get("Folder name")) or _norm(r.get("Name in account Excel") or r.get("Supplier")).upper()
        try:
            r["tolerance"] = float(r.get("Tolerance") or 0)
        except ValueError:
            r["tolerance"] = 0.0
        rows.append(r)
    return rows


def load_sites():
    out = []
    for r in _rows(SITES_FILE):
        if _norm(r.get("Active")).lower() == "no":
            continue
        r["Folder name"] = _norm(r.get("Folder name"))
        r["aliases"] = [_norm(a).upper() for a in str(r.get("Names on invoices") or "").split(";") if _norm(a)]
        out.append(r)
    return out


def load_mapping():
    m = {}
    for r in _rows(MAPPING_FILE):
        key = (_norm(r.get("Supplier")).lower(), _norm(r.get("Supplier product code")))
        m[key] = {"apn": _norm(r.get("Barcode (APN)")), "status": _norm(r.get("Status")),
                  "description": _norm(r.get("Description")), "promo_item": _norm(r.get("Staff promo item"))}
    return m


def add_mapping(supplier, code, apn, description, status, by, promo_item=""):
    with _lock:
        wb = load_workbook(MAPPING_FILE)
        ws = wb["Mapping"]
        if ws.cell(row=1, column=8).value != "Staff promo item":
            ws.cell(row=1, column=8, value="Staff promo item")
        for row in ws.iter_rows(min_row=2):
            if _norm(row[0].value).lower() == supplier.lower() and _norm(row[1].value) == code:
                row[2].value, row[3].value, row[4].value = apn, description, status
                row[5].value, row[6].value = by, datetime.now().strftime("%d.%m.%Y")
                ws.cell(row=row[0].row, column=8, value=promo_item)
                break
        else:
            ws.append([supplier, code, apn, description, status, by, datetime.now().strftime("%d.%m.%Y"), promo_item])
        wb.save(MAPPING_FILE)


RULE_UPDATES_V02 = {  # supplier -> {column: (old value, new value)}; only changed if staff left the old value
    "PFD": {"Tolerance": (0.21, 1.0)},
    "Statewide Oil": {"Tolerance": (0.21, 1.0), "Tolerance per": ("CTN", "ITEM"), "Error Excel unit": ("CTN", "ITEM")},
    "Supagas": {"Tolerance": (0, 1.0), "Special rule": ("Any difference is an error", "")},
    "The Distributors": {"Error Excel unit": ("CTN", "")},
    "IPL": {"Error Excel unit": ("CTN", "")},
}


def upgrade_files():
    """v0.1 -> v0.2: add new columns and apply the agreed rule changes, keeping every staff edit."""
    if SUPPLIERS_FILE.exists():
        with _lock:
            wb = load_workbook(SUPPLIERS_FILE)
            ws = wb.worksheets[0]
            head = [_norm(c.value) for c in ws[1]]
            defaults = {r[0]: dict(zip(SUPPLIER_COLS, r)) for r in SUPPLIER_ROWS}
            for new_col in ("Folder name", "Name in staff promo Excel"):
                if new_col in head:
                    continue
                c = ws.cell(row=1, column=len(head) + 1, value=new_col)
                c.fill, c.font = HEADER_FILL, HEADER_FONT
                ws.column_dimensions[c.column_letter].width = 22
                head.append(new_col)
                for row in ws.iter_rows(min_row=2):
                    name = _norm(row[0].value)
                    if name:
                        d = defaults.get(name, {}).get(new_col)
                        if d is None:
                            d = name.upper() if new_col == "Folder name" else ""
                        ws.cell(row=row[0].row, column=len(head), value=d)
            col = {h: i for i, h in enumerate(head)}
            for row in ws.iter_rows(min_row=2):
                upd = RULE_UPDATES_V02.get(_norm(row[0].value))
                for k, (old, new) in (upd or {}).items():
                    cell = row[col[k]]
                    if _norm(cell.value) == _norm(old) or (isinstance(old, float) and cell.value == old):
                        cell.value = new
            wb.save(SUPPLIERS_FILE)


def load_special():
    tier1 = {}
    for r in _rows(SPECIAL_FILE, "Lactalis Tier 1"):
        tier1.setdefault(_norm(r.get("State")).upper(), set()).add(_norm(r.get("Product code")))
    gst_free = [_norm(r.get("Word in description")).lower() for r in _rows(SPECIAL_FILE, "GST free words")]
    return {"lactalis_tier1": tier1, "gst_free_words": gst_free}


def add_supplier(name, account_name, words, folder, gst_basis="Ex GST", date_used="Invoice", tolerance=0.21,
                 per="CTN", by=""):
    """Approved from the Approvals page. The new supplier has no reader yet, so its documents still go to staff."""
    with _lock:
        wb = load_workbook(SUPPLIERS_FILE)
        ws = wb.worksheets[0]
        head = [_norm(c.value) for c in ws[1]]
        row = {h: "" for h in head}
        row.update({"Supplier": name, "Name in account Excel": account_name or name, "Words on invoice": words,
                    "Reader": "", "Price column": "", "GST basis": gst_basis, "Date used": date_used,
                    "Tolerance": tolerance, "Tolerance per": per, "Error Excel unit": per, "Docket required": "No",
                    "Names in NSG Excel": "", "Special rule": f"Added by {by} via Approvals", "Active": "Yes",
                    "Folder name": folder or name.upper()})
        ws.append([row.get(h, "") for h in head])
        wb.save(SUPPLIERS_FILE)


def add_site_alias(folder, alias):
    with _lock:
        wb = load_workbook(SITES_FILE)
        ws = wb.worksheets[0]
        head = [_norm(c.value) for c in ws[1]]
        fi, ai_ = head.index("Folder name"), head.index("Names on invoices")
        for row in ws.iter_rows(min_row=2):
            if _norm(row[fi].value).lower() == folder.strip().lower():
                cur = [a.strip() for a in str(row[ai_].value or "").split(";") if a.strip()]
                if alias.upper() not in (c.upper() for c in cur):
                    cur.append(alias)
                row[ai_].value = "; ".join(cur)
                break
        wb.save(SITES_FILE)
