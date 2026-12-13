"""User accounts, stored in the database.

- Passwords are stored as salted PBKDF2-SHA256 hashes, never in plain text.
- Admins add users by email; each new user gets a random one-time password
  and must choose their own password the first time they sign in.
- After MAX_FAILED_LOGINS wrong passwords in a row an account is locked for LOCKOUT_MINUTES.
- Users are disabled rather than deleted, so the audit log keeps its meaning.
- On first start, if there is no admin yet, ADMIN_EMAIL / ADMIN_PASSWORD create one.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

import audit
from config import get_secret
from db import User, session_scope, utcnow

log = logging.getLogger(__name__)

ROLES = ("user", "admin")
# How each role is shown: "user" is stored, "Not admin" is what people see.
ROLE_LABELS = {"admin": "Admin", "user": "Not admin"}
MIN_PASSWORD_LENGTH = 10
MAX_FAILED_LOGINS = 5
LOCKOUT_MINUTES = 15
PBKDF2_ITERATIONS = 600_000  # OWASP recommendation for PBKDF2-HMAC-SHA256
# No look-alike characters (0/O, 1/l/I) so one-time passwords are easy to type.
_ALPHABET = "abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class AuthError(Exception):
    """A problem to show to the person using the app."""


# ---------------------------------------------------------------- Passwords

def hash_password(password: str, iterations: int = PBKDF2_ITERATIONS) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), iterations).hex()
    return f"pbkdf2_sha256${iterations}${salt}${digest}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algorithm, iterations, salt, digest = stored.split("$")
        if algorithm != "pbkdf2_sha256":
            return False
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), int(iterations)).hex()
    except (ValueError, AttributeError):
        return False
    return hmac.compare_digest(actual, digest)


# Compared against when the email is unknown, so a wrong email takes as long as a wrong password.
_DUMMY_HASH = hash_password(secrets.token_hex(8))


def generate_password(length: int = 12) -> str:
    return "".join(secrets.choice(_ALPHABET) for _ in range(length))


def check_password_policy(password: str, email: str = ""):
    if len(password) < MIN_PASSWORD_LENGTH:
        raise AuthError(f"Password must be at least {MIN_PASSWORD_LENGTH} characters.")
    if email and password.lower() == email.lower():
        raise AuthError("Password must not be your email address.")
    if password.isdigit() or password.isalpha():
        raise AuthError("Use a mix of letters and numbers or symbols.")


# ---------------------------------------------------------------- Helpers

def normalize_email(email: str) -> str:
    return (email or "").strip().lower()


def _as_utc(value: Optional[datetime]) -> Optional[datetime]:
    # SQLite returns naive datetimes; they are stored in UTC.
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _session_user(user: User) -> dict:
    """What the app keeps in the browser session: no password data."""
    return {
        "id": user.id,
        "email": user.email,
        "name": user.full_name or user.email.split("@")[0],
        "role": user.role,
        "must_change": user.must_change_password,
    }


def _get(s: Session, user_id: int) -> User:
    user = s.get(User, user_id)
    if not user:
        raise AuthError("User not found.")
    return user


def _active_admin_count(s: Session) -> int:
    return s.scalar(select(func.count()).select_from(User).where(User.role == "admin", User.is_active.is_(True)))


# ---------------------------------------------------------------- Bootstrap

def ensure_bootstrap_admin():
    """Create the first admin from ADMIN_EMAIL / ADMIN_PASSWORD if the database has no admin yet.

    That admin must choose a new password at first sign-in. After that the two
    settings are no longer used and can be removed.
    """
    email = normalize_email(get_secret("ADMIN_EMAIL", ""))
    password = str(get_secret("ADMIN_PASSWORD", "") or "")
    reset = str(get_secret("ADMIN_RESET", "") or "").strip().lower() in ("1", "true", "yes")
    with session_scope() as s:
        if reset and email and password:
            # Recovery switch for hosts without a shell (e.g. Streamlit Community Cloud).
            user = s.scalar(select(User).where(User.email == email))
            if user is None:
                user = User(email=email, full_name="Administrator", created_by="system")
                s.add(user)
            user.password_hash = hash_password(password)
            user.role = "admin"
            user.is_active = True
            user.must_change_password = True
            user.failed_logins = 0
            user.locked_until = None
            audit.record(s, "system", "admin_reset", email, "ADMIN_RESET")
            log.warning("ADMIN_RESET: password for %s set from ADMIN_PASSWORD. Remove ADMIN_RESET now.", email)
            return
        if _active_admin_count(s):
            return
        if not email or not password:
            log.warning("No admin account exists. Set ADMIN_EMAIL and ADMIN_PASSWORD, or run: python manage.py create-admin")
            return
        if s.scalar(select(User).where(User.email == email)):
            log.warning("No active admin, and %s already exists. Run: python manage.py create-admin", email)
            return
        s.add(User(email=email, full_name="Administrator", password_hash=hash_password(password),
                   role="admin", must_change_password=True, created_by="system"))
        audit.record(s, "system", "admin_bootstrapped", email)
        log.info("Created first admin %s", email)


# ---------------------------------------------------------------- Sign-in

def authenticate(email: str, password: str) -> dict:
    """Return the session user, or raise AuthError with a message to show."""
    email = normalize_email(email)
    if not email or not password:
        raise AuthError("Enter your email and password.")

    with session_scope() as s:
        user = s.scalar(select(User).where(User.email == email))
        if not user:
            verify_password(password, _DUMMY_HASH)
            audit.record(s, email, "login_failed", email, "unknown email")
            s.commit()
            raise AuthError("Incorrect email or password.")

        now = utcnow()
        locked_until = _as_utc(user.locked_until)
        if locked_until and locked_until > now:
            minutes = max(1, int((locked_until - now).total_seconds() // 60) + 1)
            raise AuthError(f"Too many failed attempts. Try again in {minutes} minute(s), or ask an admin to reset your password.")

        if not verify_password(password, user.password_hash):
            user.failed_logins += 1
            audit.record(s, email, "login_failed", email, f"attempt {user.failed_logins}")
            if user.failed_logins >= MAX_FAILED_LOGINS:
                user.locked_until = now + timedelta(minutes=LOCKOUT_MINUTES)
                user.failed_logins = 0
                audit.record(s, "system", "account_locked", email, f"{LOCKOUT_MINUTES} minutes")
            # Commit the counter before raising.
            s.commit()
            raise AuthError("Incorrect email or password.")

        if not user.is_active:
            raise AuthError("This account has been disabled. Contact the department administrator.")

        user.failed_logins = 0
        user.locked_until = None
        user.last_login_at = now
        audit.record(s, email, "login", email)
        return _session_user(user)


def refresh_session_user(user_id: int) -> Optional[dict]:
    """The current state of a signed-in user, or None if they were disabled or removed.

    Called on every page load so that role changes and disabling take effect at once.
    """
    with session_scope() as s:
        user = s.get(User, user_id)
        if not user or not user.is_active:
            return None
        return _session_user(user)


def change_password(user_id: int, new_password: str, current_password: Optional[str] = None):
    """Set a user's own password. current_password is required except straight after a one-time password."""
    with session_scope() as s:
        user = _get(s, user_id)
        if current_password is not None and not verify_password(current_password, user.password_hash):
            raise AuthError("Your current password is incorrect.")
        check_password_policy(new_password, user.email)
        if verify_password(new_password, user.password_hash):
            raise AuthError("Choose a password different from the current one.")
        user.password_hash = hash_password(new_password)
        user.must_change_password = False
        user.password_changed_at = utcnow()
        audit.record(s, user.email, "password_changed", user.email)


# ---------------------------------------------------------------- Administration

def list_users() -> list[dict]:
    with session_scope() as s:
        users = s.scalars(select(User).order_by(User.is_active.desc(), User.email))
        now = utcnow()
        return [
            {
                "id": u.id,
                "email": u.email,
                "name": u.full_name,
                "role": u.role,
                "is_active": u.is_active,
                "must_change": u.must_change_password,
                "locked": bool(_as_utc(u.locked_until) and _as_utc(u.locked_until) > now),
                "created_at": _as_utc(u.created_at),
                "last_login_at": _as_utc(u.last_login_at),
            }
            for u in users
        ]


def add_user(email: str, full_name: str, role: str, actor: str) -> str:
    """Create a user and return their one-time password."""
    email = normalize_email(email)
    full_name = (full_name or "").strip()
    if not _EMAIL_RE.match(email):
        raise AuthError("Enter a valid email address.")
    if role not in ROLES:
        raise AuthError("Invalid role.")
    temp_password = generate_password()
    with session_scope() as s:
        if s.scalar(select(User).where(User.email == email)):
            raise AuthError(f"{email} already has an account.")
        s.add(User(email=email, full_name=full_name, password_hash=hash_password(temp_password),
                   role=role, must_change_password=True, created_by=actor))
        audit.record(s, actor, "user_added", email, f"role: {role}")
    return temp_password


def reset_password(user_id: int, actor: str) -> str:
    """Give a user a new one-time password (and unlock them). Returns the password."""
    temp_password = generate_password()
    with session_scope() as s:
        user = _get(s, user_id)
        user.password_hash = hash_password(temp_password)
        user.must_change_password = True
        user.failed_logins = 0
        user.locked_until = None
        audit.record(s, actor, "password_reset", user.email)
    return temp_password


def set_active(user_id: int, active: bool, actor_id: int, actor: str):
    with session_scope() as s:
        user = _get(s, user_id)
        if user.id == actor_id:
            raise AuthError("You cannot disable your own account.")
        if not active and user.role == "admin" and user.is_active and _active_admin_count(s) <= 1:
            raise AuthError("This is the only active admin. Make someone else an admin first.")
        user.is_active = active
        audit.record(s, actor, "user_enabled" if active else "user_disabled", user.email)


def set_role(user_id: int, role: str, actor_id: int, actor: str):
    if role not in ROLES:
        raise AuthError("Invalid role.")
    with session_scope() as s:
        user = _get(s, user_id)
        if user.role == role:
            return
        if user.id == actor_id:
            raise AuthError("You cannot change your own role.")
        if user.role == "admin" and user.is_active and _active_admin_count(s) <= 1:
            raise AuthError("This is the only active admin.")
        audit.record(s, actor, "role_changed", user.email, f"{user.role} -> {role}")
        user.role = role
