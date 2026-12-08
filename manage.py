"""Server administration from the command line.

    python manage.py init-db                  Create the database tables
    python manage.py create-admin EMAIL       Create an admin, or make an existing user an active admin,
                                              and print a one-time password
    python manage.py reset-password EMAIL     Print a new one-time password for a user (also unlocks them)
    python manage.py list-users               List all accounts
    python manage.py import-sheet-users       Copy accounts from the old "_users" tab of the Google Sheet

Uses the same settings as the app (DATABASE_URL, etc. from .env or .streamlit/secrets.toml).
"""
from __future__ import annotations

import argparse
import sys

from sqlalchemy import select

import audit
import auth
from config import configure_logging
from db import User, describe_database, get_engine, session_scope


def cmd_init_db(_args):
    get_engine()
    print(f"Database ready: {describe_database()}")


def cmd_create_admin(args):
    email = auth.normalize_email(args.email)
    password = auth.generate_password()
    with session_scope() as s:
        user = s.scalar(select(User).where(User.email == email))
        if user:
            user.role = "admin"
            user.is_active = True
            action = "Updated"
        else:
            user = User(email=email, full_name=args.name or "", created_by="manage.py")
            s.add(user)
            action = "Created"
        user.password_hash = auth.hash_password(password)
        user.must_change_password = True
        user.failed_logins = 0
        user.locked_until = None
        audit.record(s, "manage.py", "role_changed" if action == "Updated" else "user_added", email, "admin via command line")
    print(f"{action} admin {email}")
    print(f"One-time password: {password}")
    print("They will choose their own password at first sign-in.")


def cmd_reset_password(args):
    email = auth.normalize_email(args.email)
    with session_scope() as s:
        user = s.scalar(select(User).where(User.email == email))
        if not user:
            sys.exit(f"No user {email}")
        user_id = user.id
    password = auth.reset_password(user_id, "manage.py")
    print(f"One-time password for {email}: {password}")


def cmd_list_users(_args):
    for u in auth.list_users():
        status = "disabled" if not u["is_active"] else ("locked" if u["locked"] else "active")
        print(f"{u['email']:<40} {u['role']:<6} {status:<9} {u['name']}")


def cmd_import_sheet_users(_args):
    """Accounts from the "_users" tab used by earlier versions. Existing passwords keep working."""
    from sheets_helper import get_spreadsheet

    rows = get_spreadsheet().worksheet("_users").get_all_records()
    added = skipped = 0
    with session_scope() as s:
        for row in rows:
            email = auth.normalize_email(row.get("email", ""))
            if not email or not row.get("salt") or not row.get("password_hash"):
                continue
            if s.scalar(select(User).where(User.email == email)):
                skipped += 1
                continue
            # The old tab used PBKDF2-SHA256 with 200,000 iterations: same algorithm, stored in the new format.
            s.add(User(
                email=email,
                password_hash=f"pbkdf2_sha256$200000${row['salt']}${row['password_hash']}",
                role=row.get("role") if row.get("role") in auth.ROLES else "user",
                must_change_password=str(row.get("must_change", "")).lower() == "yes",
                created_by="import from Google Sheet",
            ))
            audit.record(s, "manage.py", "user_added", email, "imported from _users tab")
            added += 1
    print(f"Imported {added} user(s); {skipped} already existed.")
    print("Once everyone can sign in, delete the _users tab from the Google Sheet.")


def main():
    configure_logging()
    parser = argparse.ArgumentParser(description="DCS Attendance Scanner administration")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init-db").set_defaults(func=cmd_init_db)
    p = sub.add_parser("create-admin")
    p.add_argument("email")
    p.add_argument("--name", default="")
    p.set_defaults(func=cmd_create_admin)
    p = sub.add_parser("reset-password")
    p.add_argument("email")
    p.set_defaults(func=cmd_reset_password)
    sub.add_parser("list-users").set_defaults(func=cmd_list_users)
    sub.add_parser("import-sheet-users").set_defaults(func=cmd_import_sheet_users)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
