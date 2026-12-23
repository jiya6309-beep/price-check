"""Updates from a shared folder (e.g. SharePoint OFFICE INDIA\\PEARLY UPDATES, synced by OneDrive).

An update is two files:   PEARLY-update-0.3.0.zip   and   PEARLY-update-0.3.0.zip.sig
The .sig is our digital signature (Ed25519). PEARLY installs only updates whose signature matches the
public key it shipped with, so a random file dropped in the folder is refused.

Installed layout (made by the installer):
  C:\\ProgramData\\PEARLY\\app\\0.2.0\\      program, one folder per version
  C:\\ProgramData\\PEARLY\\app\\current.txt  version in use      previous.txt  version to go back to
  C:\\ProgramData\\PEARLY\\data\\            settings, database, backups (never touched by updates)
Installing = unpack next to the old version, back up the data, switch current.txt, restart.
"""
import json
import re
import shutil
import zipfile
from datetime import datetime
from pathlib import Path

from .config import BASE, DATA, VERSION

APP_DIR = BASE.parent                      # ...\app when installed
CURRENT, PREVIOUS = APP_DIR / "current.txt", APP_DIR / "previous.txt"
KEY_FILE = BASE / "pearly" / "update_key.pub"
NAME = re.compile(r"^PEARLY-update-(\d+)\.(\d+)\.(\d+)\.zip$")
RESTART_CODE = 3


def vtuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", v)[:3])


def installed():
    return CURRENT.exists()


def public_key():
    if not KEY_FILE.exists():
        return None
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    return Ed25519PublicKey.from_public_bytes(bytes.fromhex(KEY_FILE.read_text().strip()))


def verify(zip_path: Path):
    key = public_key()
    sig = zip_path.with_name(zip_path.name + ".sig")
    if key is None:
        return False, "Updates are not set up on this PC (no update key)."
    if not sig.exists():
        return False, "Signature file missing."
    try:
        key.verify(bytes.fromhex(sig.read_text().strip()), zip_path.read_bytes())
        return True, "Signature OK"
    except Exception:
        return False, "Signature does not match - this file did not come from us. Not installed."


def available(cfg):
    """Newest update in the updates folder that is newer than this version."""
    folder = Path(cfg.get("updates_dir") or "")
    if not cfg.get("updates_dir") or not folder.exists():
        return None
    best = None
    for f in folder.glob("PEARLY-update-*.zip"):
        m = NAME.match(f.name)
        if not m:
            continue
        v = ".".join(m.groups())
        if vtuple(v) > vtuple(VERSION) and (best is None or vtuple(v) > vtuple(best[0])):
            best = (v, f)
    if not best:
        return None
    v, f = best
    ok, why = verify(f)
    notes = ""
    try:
        with zipfile.ZipFile(f) as z:
            if "WHATSNEW.txt" in z.namelist():
                notes = z.read("WHATSNEW.txt").decode("utf-8", "replace")
    except zipfile.BadZipFile:
        ok, why = False, "The update file is damaged."
    return {"version": v, "file": str(f), "ok": ok, "why": why, "notes": notes}


def backup_data(tag):
    dest = DATA / "backups" / f"{tag}-{datetime.now():%Y%m%d-%H%M}"
    dest.mkdir(parents=True, exist_ok=True)
    for name in ("settings", "templates"):
        if (DATA / name).exists():
            shutil.copytree(DATA / name, dest / name)
    for f in ("pearly.db", "config.json"):
        if (DATA / f).exists():
            shutil.copyfile(DATA / f, dest / f)
    return dest


def install(cfg):
    """Unpack the update next to the current version and switch to it. Caller restarts PEARLY."""
    if not installed():
        return False, "This copy of PEARLY was not installed with the installer, so it cannot update itself."
    up = available(cfg)
    if not up:
        return False, "No newer update in the updates folder."
    if not up["ok"]:
        return False, up["why"]
    target = APP_DIR / up["version"]
    tmp = APP_DIR / (up["version"] + ".unpacking")
    shutil.rmtree(tmp, ignore_errors=True)
    with zipfile.ZipFile(up["file"]) as z:
        for n in z.namelist():                     # refuse paths that try to leave the folder
            if n.startswith("/") or ".." in Path(n).parts:
                return False, "The update contains unsafe paths. Not installed."
        z.extractall(tmp)
    if not (tmp / "pearly" / "__main__.py").exists():
        shutil.rmtree(tmp, ignore_errors=True)
        return False, "The update is incomplete. Not installed."
    backup_data(f"before-{up['version']}")
    shutil.rmtree(target, ignore_errors=True)
    tmp.rename(target)
    PREVIOUS.write_text(CURRENT.read_text().strip())
    CURRENT.write_text(up["version"])
    _log({"action": "install", "from": VERSION, "to": up["version"]})
    return True, f"Updated to {up['version']}. PEARLY is restarting."


def rollback():
    if not installed() or not PREVIOUS.exists():
        return False, "There is no previous version to go back to."
    prev = PREVIOUS.read_text().strip()
    if not (APP_DIR / prev / "pearly").exists():
        return False, f"Version {prev} is no longer on this PC."
    PREVIOUS.write_text(CURRENT.read_text().strip())
    CURRENT.write_text(prev)
    _log({"action": "rollback", "from": VERSION, "to": prev})
    return True, f"Going back to {prev}. PEARLY is restarting."


def previous_version():
    return PREVIOUS.read_text().strip() if installed() and PREVIOUS.exists() else ""


def _log(entry):
    entry["ts"] = datetime.now().isoformat(timespec="seconds")
    with open(DATA / "updates.log", "a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")
