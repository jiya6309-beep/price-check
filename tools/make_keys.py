"""Run ONCE on the developer PC:  python tools/make_keys.py
Makes the update signing keys.
  keys/pearly_update_private.key  - keep secret, never commit, never send (it signs updates)
  pearly/update_key.pub          - public key, goes inside PEARLY so it can check updates
If the private key is lost, make new keys and reinstall PEARLY once with the new public key."""
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parent.parent
priv_file = ROOT / "keys" / "pearly_update_private.key"
if priv_file.exists():
    raise SystemExit(f"Keys already exist: {priv_file}. Delete it first if you really want new keys.")
key = Ed25519PrivateKey.generate()
priv_file.parent.mkdir(exist_ok=True)
priv_file.write_text(key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                                       serialization.NoEncryption()).hex())
(ROOT / "pearly" / "update_key.pub").write_text(
    key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex())
print("Done. Back up keys/pearly_update_private.key somewhere safe (not GitHub, not SharePoint).")
