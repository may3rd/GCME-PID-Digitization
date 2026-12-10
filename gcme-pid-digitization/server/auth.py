"""Users, password hashes (stdlib scrypt), in-memory sessions and roles."""
import hashlib, hmac, json, os, secrets, threading, time

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get("HITL_DATA") or os.path.dirname(HERE)  # config, users, recent folders
USERS = os.path.join(DATA, "users.json")
ROLES = {"reviewer": 1, "lead": 2, "admin": 3}
SESSION_HOURS = 12
_lock = threading.Lock()
_sessions = {}  # token -> {user, exp}
_fails = {}     # client ip -> [timestamps]


def _hash(pw, salt):
    return hashlib.scrypt(pw.encode("utf-8"), salt=bytes.fromhex(salt), n=2 ** 14, r=8, p=1, dklen=32).hex()


def users():
    try:
        return json.load(open(USERS, encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(u):
    tmp = USERS + ".tmp"
    json.dump(u, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    os.replace(tmp, USERS)


def public(rec):
    return {"user": rec["user"], "name": rec.get("name") or rec["user"], "role": rec["role"]}


def set_user(user, name=None, role=None, password=None):
    user = user.strip().lower()
    if not user or not user.replace(".", "").replace("_", "").replace("-", "").isalnum():
        raise ValueError("User names may use letters, digits, '.', '_' and '-' only.")
    if role is not None and role not in ROLES:
        raise ValueError(f"Role must be one of {', '.join(ROLES)}.")
    with _lock:
        u = users()
        rec = u.get(user) or {"user": user, "role": role or "reviewer", "name": name or user}
        if user not in u and not password:
            raise ValueError("A new user needs a password.")
        if name:
            rec["name"] = name.strip()
        if role:
            rec["role"] = role
        if password:
            if len(password) < 8:
                raise ValueError("Passwords need at least 8 characters.")
            rec["salt"] = secrets.token_hex(16)
            rec["hash"] = _hash(password, rec["salt"])
        u[user] = rec
        if not any(r["role"] == "admin" for r in u.values()):
            raise ValueError("At least one admin must remain.")
        _save(u)
        return public(rec)


def delete_user(user):
    with _lock:
        u = users()
        u.pop(user, None)
        if u and not any(r["role"] == "admin" for r in u.values()):
            raise ValueError("At least one admin must remain.")
        _save(u)
        for t in [t for t, s in _sessions.items() if s["user"] == user]:
            _sessions.pop(t, None)


def login(user, password, ip):
    now = time.time()
    with _lock:
        f = [t for t in _fails.get(ip, []) if now - t < 300]
        if len(f) >= 10:
            raise PermissionError("Too many failed sign-ins. Wait 5 minutes and try again.")
        rec = users().get((user or "").strip().lower())
        ok = rec and hmac.compare_digest(_hash(password or "", rec["salt"]), rec["hash"])
        if not ok:
            _fails[ip] = f + [now]
            return None
        _fails.pop(ip, None)
        tok = secrets.token_urlsafe(32)
        _sessions[tok] = {"user": rec["user"], "exp": now + SESSION_HOURS * 3600}
        return tok


def session(tok):
    s = _sessions.get(tok or "")
    if not s or s["exp"] < time.time():
        _sessions.pop(tok or "", None)
        return None
    rec = users().get(s["user"])
    if not rec:
        return None
    s["exp"] = time.time() + SESSION_HOURS * 3600  # sliding expiry
    return public(rec)


def logout(tok):
    _sessions.pop(tok or "", None)


def check_password(user, pw):
    rec = users().get(user)
    return bool(rec) and hmac.compare_digest(_hash(pw or "", rec["salt"]), rec["hash"])


def can(me, role):
    return bool(me) and ROLES.get(me["role"], 0) >= ROLES[role]
