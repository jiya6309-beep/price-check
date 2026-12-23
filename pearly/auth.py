"""Staff logins. Each person has a name and a PIN, so the log and Approvals show who did what.
PINs are stored hashed (PBKDF2). The session is a signed cookie."""
import hashlib
import hmac
import os
import secrets

from itsdangerous import BadSignature, URLSafeTimedSerializer

from . import db
from .config import DATA

COOKIE = "pearly_session"
MAX_AGE = 12 * 3600


def _secret():
    f = DATA / "secret.key"
    if not f.exists():
        DATA.mkdir(parents=True, exist_ok=True)
        f.write_text(secrets.token_hex(32))
    return f.read_text().strip()


def _ser():
    return URLSafeTimedSerializer(_secret(), salt="pearly-login")


def hash_pin(pin):
    salt = os.urandom(16)
    h = hashlib.pbkdf2_hmac("sha256", pin.encode(), salt, 200_000)
    return salt.hex() + ":" + h.hex()


def check_pin(pin, stored):
    try:
        salt, h = stored.split(":")
        got = hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(salt), 200_000)
        return hmac.compare_digest(got.hex(), h)
    except Exception:
        return False


def any_users():
    return bool(db.query("SELECT 1 FROM users LIMIT 1"))


def create_user(name, pin, role="staff"):
    name = name.strip()
    if not name or not pin.isdigit() or not 4 <= len(pin) <= 8:
        raise ValueError("Name needed, and a PIN of 4 to 8 digits")
    db.execute("INSERT INTO users(name,pin_hash,role,active,created_at) VALUES (?,?,?,1,?)",
               (name, hash_pin(pin), role, db.now()))


def login(name, pin):
    u = db.query("SELECT * FROM users WHERE name=? AND active=1", (name.strip(),))
    if u and check_pin(pin, u[0]["pin_hash"]):
        return _ser().dumps({"id": u[0]["id"], "name": u[0]["name"], "role": u[0]["role"]})
    return None


def current(request):
    tok = request.cookies.get(COOKIE)
    if not tok:
        return None
    try:
        return _ser().loads(tok, max_age=MAX_AGE)
    except BadSignature:
        return None
