"""Builds the starter settings files from the company's MASTER.xlsx and example account Excel.
Run once:  python tools/make_settings.py MASTER.xlsx [EXAMPLE.xlsx]"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from openpyxl import load_workbook  # noqa: E402

from pearly import settings_files  # noqa: E402

MAPPING_SEED = [
    # Supplier, supplier code, barcode, description, status, confirmed by, date
    ["Schweppes (Asahi)", "2687", "9313820016504", "1.25L X 12 PET PEPSI MAX", "Confirmed", "seed - please check", ""],
    ["Schweppes (Asahi)", "10009057", "9310640001406", "1L X 12 PET GATORADE STRAWBERRY", "Confirmed", "seed - please check", ""],
    ["Schweppes (Asahi)", "10002391", "9313820001319", "440ML X 24 CAN PEPSI MAX", "Confirmed", "seed - please check", ""],
    ["Schweppes (Asahi)", "10007275", "9358155000118", "500ML X 12 PET LPTN ICET PEACH NO SUGAR", "Confirmed", "seed - please check", ""],
    ["Schweppes (Asahi)", "10006523", "9315596007410", "600ML X 12PK COOL RIDGE WATER", "Confirmed", "seed - please check", ""],
    ["Schweppes (Asahi)", "3226", "9313820000862", "600ML X 24 PET PEPSI MAX", "Confirmed", "seed - please check", ""],
    ["Schweppes (Asahi)", "10005919", "9313820000985", "600ML X 24 PET PEPSI MAX VANILLA", "Confirmed", "seed - please check", ""],
    ["Schweppes (Asahi)", "2927", "9315596200675", "600ML X 24 PET SCH BROWN CREAM SODA", "Confirmed", "seed - please check", ""],
    ["Schweppes (Asahi)", "10005213", "9315596004976", "750ML X 20 PET COOL RIDGE SPRING WATER", "Confirmed", "seed - please check", ""],
]


def norm(s):
    return re.sub(r"\s+", " ", str(s or "")).strip()


def main(master, example=None, force=True):
    wb = load_workbook(master, data_only=True)
    sites = [norm(c.value) for c in wb["MAIN"]["B"][1:] if c.value]
    company, state = {}, {"Mobil Taree South": "NSW"}
    if example:
        ws = load_workbook(example, data_only=True)["Sheet1"]
        for r in ws.iter_rows(min_row=2, values_only=True):
            if r[0] and r[1]:
                company[norm(r[1])] = norm(r[0])
    settings_files.create_defaults(sites, company, state, MAPPING_SEED, force=force)
    print(f"Settings written: {len(sites)} sites, {len(company)} with company, {len(MAPPING_SEED)} mapped products")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None)
