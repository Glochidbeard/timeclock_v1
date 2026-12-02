"""Who is calling.

Three kinds of caller:

* **A person on the field app** (a lead's tablet, or someone without a lead
  clocking themselves): employee # + PIN once, then a bearer token kept on the
  device for ``TOKEN_DAYS`` so it keeps working without signal.
* **Viridian, server to server**: the shared ``TIMECLOCK_API_KEY`` plus the
  logged-in Viridian user in ``X-Viridian-User`` / ``-Name`` / ``-Role``.
  Viridian has already checked that person's password; the key proves the
  request came from Viridian.
* **Dudleya (PoppyClock), server to server**: the shared ``DUDLEYA_API_KEY``.
  Dudleya has already checked the employee's password, and every request
  names one employee.

PINs are bcrypt-hashed; five wrong PINs lock the account for 15 minutes.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from datetime import timedelta

import bcrypt
from flask import abort, g, request
from sqlalchemy import select, update

from . import db

TOKEN_DAYS = int(os.environ.get("TIMECLOCK_TOKEN_DAYS", "30"))
MAX_FAILS = 5
LOCK_MINUTES = 15


def hash_pin(pin: str) -> str:
    return bcrypt.hashpw(pin.encode(), bcrypt.gensalt()).decode()


def valid_pin_format(pin: str) -> bool:
    return pin.isdigit() and 4 <= len(pin) <= 8


def check_pin(conn, emp, pin: str) -> str | None:
    """None if the PIN is right, else why not. Counts failures and locks."""
    now = db.utcnow()
    if emp["locked_until"] and emp["locked_until"] > now:
        return "Too many wrong PINs — try again in a few minutes."
    if not emp["pin_hash"]:
        return "No PIN set yet — ask Payroll for a starting PIN."
    if bcrypt.checkpw(pin.encode(), emp["pin_hash"].encode()):
        if emp["failed_logins"]:
            conn.execute(update(db.employees).where(db.employees.c.id == emp["id"])
                         .values(failed_logins=0, locked_until=None))
        return None
    fails = emp["failed_logins"] + 1
    values = {"failed_logins": fails}
    if fails >= MAX_FAILS:
        values.update(failed_logins=0, locked_until=now + timedelta(minutes=LOCK_MINUTES))
    conn.execute(update(db.employees).where(db.employees.c.id == emp["id"]).values(**values))
    return "Wrong employee # or PIN."


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def issue_token(conn, employee_id: int, device_label: str) -> str:
    token = secrets.token_urlsafe(32)
    conn.execute(db.tokens.insert().values(
        token_hash=_digest(token), employee_id=employee_id, device_label=device_label[:80],
        expires_at=db.utcnow() + timedelta(days=TOKEN_DAYS)))
    return token


def revoke_token(conn, token: str):
    conn.execute(update(db.tokens).where(db.tokens.c.token_hash == _digest(token))
                 .values(revoked=True))


def _bearer():
    h = request.headers.get("Authorization", "")
    return h[7:].strip() if h.lower().startswith("bearer ") else ""


def person(conn):
    """The employee behind the bearer token, or 401."""
    token = _bearer()
    if not token:
        abort(401, "Sign in first.")
    row = conn.execute(
        select(db.employees).join(db.tokens, db.tokens.c.employee_id == db.employees.c.id)
        .where(db.tokens.c.token_hash == _digest(token), db.tokens.c.revoked.is_(False),
               db.tokens.c.expires_at > db.utcnow(), db.employees.c.active.is_(True))
    ).mappings().first()
    if not row:
        abort(401, "Your sign-in has expired — sign in again.")
    g.device_label = conn.execute(select(db.tokens.c.device_label)
                                  .where(db.tokens.c.token_hash == _digest(token))).scalar() or ""
    return dict(row)


def viridian():
    """{username, name, role} for a request from Viridian, or 401/403."""
    key = os.environ.get("TIMECLOCK_API_KEY", "")
    sent = request.headers.get("X-Api-Key", "")
    if not key:
        abort(503, "TIMECLOCK_API_KEY isn't set on the timeclock server.")
    if not hmac.compare_digest(sent, key):
        abort(401, "Bad API key.")
    user = (request.headers.get("X-Viridian-User") or "").strip().lower()
    if not user:
        abort(400, "X-Viridian-User missing.")
    return {"username": user,
            "name": (request.headers.get("X-Viridian-Name") or user).strip(),
            "role": (request.headers.get("X-Viridian-Role") or "").strip()}


def dudleya():
    """Check a request from Dudleya (the employee portal), or 401/503."""
    key = os.environ.get("DUDLEYA_API_KEY", "")
    if not key:
        abort(503, "DUDLEYA_API_KEY isn't set on the timeclock server.")
    if not hmac.compare_digest(request.headers.get("X-Api-Key", ""), key):
        abort(401, "Bad API key.")


def payroll_users() -> set[str]:
    return {u.strip().lower() for u in os.environ.get("TIMECLOCK_PAYROLL_USERS", "").split(",")
            if u.strip()}


def is_payroll(v: dict) -> bool:
    return v["role"] in ("payroll", "developer") or v["username"] in payroll_users()


# Viridian roles that may download the iSolved payroll file, besides Payroll
# and developers (Viridian's role names, viridian/modules/auth.py).
EXPORT_ROLES = {"general_manager", "production_manager"}


def may_export(v: dict) -> bool:
    """The iSolved payroll file: Payroll, developers, and Viridian's managers."""
    return is_payroll(v) or v["role"] in EXPORT_ROLES
