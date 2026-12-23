"""Build a signed update:  python tools/make_update.py 0.3.0 "Faster Coke reader" "New Melitta layout"
Writes dist/PEARLY-update-0.3.0.zip and .sig. Copy both into the updates folder (SharePoint)."""
import sys
import zipfile
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parent.parent
if len(sys.argv) < 3:
    raise SystemExit('Usage: python tools/make_update.py 0.3.0 "what changed" ["more"...]')
ver, notes = sys.argv[1], sys.argv[2:]
key = Ed25519PrivateKey.from_private_bytes(bytes.fromhex((ROOT / "keys" / "pearly_update_private.key").read_text()))
if not (ROOT / "pearly" / "update_key.pub").exists():
    raise SystemExit("pearly/update_key.pub missing - run tools/make_keys.py first")
(ROOT / "VERSION").write_text(ver)
out = ROOT / "dist" / f"PEARLY-update-{ver}.zip"
out.parent.mkdir(exist_ok=True)
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
    for f in sorted((ROOT / "pearly").rglob("*")):
        if f.is_file() and "__pycache__" not in f.parts:
            z.write(f, f.relative_to(ROOT))
    for name in ("VERSION", "requirements.txt"):
        z.write(ROOT / name, name)
    z.writestr("WHATSNEW.txt", f"PEARLY {ver}\n" + "\n".join(f"- {n}" for n in notes))
out.with_name(out.name + ".sig").write_text(key.sign(out.read_bytes()).hex())
print(f"Made {out} and {out.name}.sig - copy both into the updates folder.")
