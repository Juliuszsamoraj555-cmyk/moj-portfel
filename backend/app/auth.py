import hashlib
import hmac
import os
import time

from fastapi import HTTPException, Request
from sqlalchemy.orm import Session

from .services.settings import get_setting, set_setting

_fails: dict[str, list[float]] = {}


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or os.urandom(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, salt, digest = stored.split("$")
    except ValueError:
        return False
    return hmac.compare_digest(hash_password(password, bytes.fromhex(salt)).split("$")[2], digest)


def is_configured(db: Session) -> bool:
    return bool(get_setting(db, "password_hash"))


def setup_password(db: Session, password: str):
    if is_configured(db):
        raise HTTPException(400, "Hasło jest już ustawione")
    if len(password) < 8:
        raise HTTPException(400, "Hasło musi mieć co najmniej 8 znaków")
    set_setting(db, "password_hash", hash_password(password))
    db.commit()


def change_password(db: Session, old: str, new: str):
    if not verify_password(old, get_setting(db, "password_hash") or ""):
        raise HTTPException(400, "Nieprawidłowe obecne hasło")
    if len(new) < 8:
        raise HTTPException(400, "Hasło musi mieć co najmniej 8 znaków")
    set_setting(db, "password_hash", hash_password(new))
    db.commit()


def login(db: Session, request: Request, password: str):
    ip = request.client.host if request.client else "?"
    now = time.time()
    recent = [t for t in _fails.get(ip, []) if now - t < 300]
    if len(recent) >= 5:
        raise HTTPException(429, "Zbyt wiele nieudanych prób – spróbuj za kilka minut")
    if not verify_password(password, get_setting(db, "password_hash") or ""):
        recent.append(now)
        _fails[ip] = recent
        raise HTTPException(401, "Nieprawidłowe hasło")
    _fails.pop(ip, None)
    request.session["auth"] = True
    request.session["t"] = int(now)


def require_auth(request: Request):
    if not request.session.get("auth"):
        raise HTTPException(401, "Wymagane logowanie")
