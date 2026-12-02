"""
One-time setup for login and the chat log:
  1. runs db/app_schema.sql as postgres (schema app, tables, roles, grants)
  2. creates or updates users (passwords are hashed, never stored as text)

Run:
    cd D:\\project4\\backend
    python setup_app.py                  # creates the 3 demo users, asks for their passwords
    python setup_app.py --user sara --role manager      # add / reset one user

Passwords are typed (hidden) and never written to any file.
"""
import argparse
import getpass
from pathlib import Path

from sqlalchemy import create_engine, text

from auth import hash_password

ADMIN_URL = "postgresql+psycopg2://postgres:postgres@localhost:4357/project4"
SQL_FILE = Path(__file__).resolve().parent.parent / "db" / "app_schema.sql"

DEMO_USERS = [
    ("admin", "Admin", "admin"),
    ("manager", "Manager", "manager"),
    ("viewer", "Viewer", "viewer"),
]


def run_schema(engine):
    sql = SQL_FILE.read_text(encoding="utf-8")
    with engine.begin() as conn:
        conn.exec_driver_sql(sql)
    print(f"Schema ready: {SQL_FILE.name}")


def ask_password(username: str) -> str:
    while True:
        first = getpass.getpass(f"Password for '{username}' (min 8 characters): ")
        if len(first) < 8:
            print("  too short")
            continue
        if first != getpass.getpass("Repeat: "):
            print("  passwords do not match")
            continue
        return first


def upsert_user(engine, username: str, display: str, role: str):
    password = ask_password(username)
    with engine.begin() as conn:
        conn.execute(
            text("""
                insert into app.users (username, display_name, password_hash, role)
                values (:u, :d, :h, :r)
                on conflict (username) do update
                set display_name = excluded.display_name, password_hash = excluded.password_hash,
                    role = excluded.role, is_active = true
            """),
            {"u": username.lower(), "d": display, "h": hash_password(password), "r": role},
        )
    print(f"  user '{username}' saved with role '{role}'")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--user", help="username to create or reset")
    parser.add_argument("--role", choices=["viewer", "manager", "admin"], default="viewer")
    parser.add_argument("--name", help="display name")
    args = parser.parse_args()

    engine = create_engine(ADMIN_URL)
    run_schema(engine)
    if args.user:
        upsert_user(engine, args.user, args.name or args.user.title(), args.role)
    else:
        for username, display, role in DEMO_USERS:
            upsert_user(engine, username, display, role)
    print("Done.")


if __name__ == "__main__":
    main()
