"""App settings, stored in <data>/config.json and edited from the Settings page.

Where things live:
  program  = the folder this code is in (replaced by every update)
  data     = PEARLY_DATA environment variable, set by the installer to C:\\ProgramData\\PEARLY\\data.
             Holds config, database, staff settings Excels, backups, logs. Updates never touch it.
"""
import copy
import json
import os
import shutil
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("PEARLY_DATA") or (BASE / "data"))
SETTINGS_DIR = DATA / "settings"
TEMPLATES_XLSX = DATA / "templates"
CONFIG_FILE = DATA / "config.json"
VERSION = (BASE / "VERSION").read_text().strip() if (BASE / "VERSION").exists() else "0.2.0"

DEFAULTS = {
    "checker_name": "PEARLY",
    # --- SharePoint (synced by OneDrive) ---
    "stores_root": str(BASE / "demo" / "stores"),
    "scan_folder": "RECENTLY SCANNED INVOICES",
    "invoices_folder": "INVOICES",
    "to_check_folder": "PEARLY TO CHECK",
    "older_months_days": 6,          # first N days of a month: also look in older month folders
    "older_months_back": 2,          # how many older month folders to look in
    "stable_minutes": 2,             # a scan must be unchanged this long before PEARLY touches it
    "free_space_after": True,        # Windows: make the file online-only again after checking
    "docket_wait_days": 7,
    # --- outputs ---
    "reports_dir": str(DATA / "reports"),
    "backup_dir": str(DATA / "backup"),
    "backup_days": 30,
    "updates_dir": "",
    # --- running ---
    "allow_network": False,          # let other office PCs open PEARLY (each person logs in)
    "auto_run": False,
    "auto_run_minutes": 15,
    "reading": {"dpi": 150, "workers": 0, "use_text_layer": True},
    # --- free plan: local AI on this PC ---
    "local_ai": {
        "enabled": False,
        "ollama_url": "http://localhost:11434",
        "vision_model": "qwen2.5vl:3b",
        "text_model": "qwen2.5:1.5b",
        "daily_limit": 300,          # crops per day
        "timeout_s": 180,
    },
    # --- optional paid OCR, off by default ---
    "azure": {
        "enabled": False,
        "endpoint": "",
        "key": "",
        "monthly_cap_inr": 2000,
        "price_usd_per_1000_pages": 1.50,
        "usd_to_inr": 96.0,
    },
}


def _merge(base, extra):
    out = copy.deepcopy(base)
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        elif k in out or k.startswith("_"):
            out[k] = v
    return out


def _first_run_copy():
    """First start after install/upgrade from v0.1: bring the staff's settings Excels into the data folder."""
    for src_dir, dst_dir in ((BASE / "settings", SETTINGS_DIR), (BASE / "templates_xlsx", TEMPLATES_XLSX)):
        if src_dir.exists():
            dst_dir.mkdir(parents=True, exist_ok=True)
            for f in src_dir.glob("*.xlsx"):
                if not (dst_dir / f.name).exists():
                    shutil.copyfile(f, dst_dir / f.name)


def load():
    DATA.mkdir(parents=True, exist_ok=True)
    _first_run_copy()
    if CONFIG_FILE.exists():
        try:
            old = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            # v0.1 -> v0.2: keep folders, drop cloud AI settings
            if "ocr" in old and "azure" not in old:
                o = old["ocr"]
                old["azure"] = {"endpoint": o.get("azure_endpoint", ""), "key": o.get("azure_key", ""),
                                "enabled": False}
            return _merge(DEFAULTS, old)
        except Exception:
            pass
    return copy.deepcopy(DEFAULTS)


def save(cfg):
    DATA.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(json.dumps(cfg, indent=2), encoding="utf-8")


def read_workers(cfg):
    n = int(cfg["reading"].get("workers") or 0)
    if n > 0:
        return n
    cores = os.cpu_count() or 2
    return max(1, cores - 2) if cores > 3 else 1
