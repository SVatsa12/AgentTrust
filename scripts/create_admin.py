"""Explicit CLI to provision or promote an initial administrator account in SQLite."""
import argparse
import getpass

from sqlalchemy import select

from server.app import models as m, schemas as s
from server.app.config import Settings
from server.app.db import Database
from server.app.operator_session import hash_password, normalize_email, validate_password_strength


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--email", required=True, help="Administrator email address")
    parser.add_argument("--name", default="Administrator", help="Full name")
    args = parser.parse_args()

    email = normalize_email(args.email)
    password = getpass.getpass("Administrator password: ")
    confirm = getpass.getpass("Confirm password: ")
    if password != confirm:
        raise SystemExit("Passwords do not match.")
    validate_password_strength(password)

    config = Settings.from_env()
    db = Database(config)
    db.initialize()
    try:
        with db.transaction(write=True) as session:
            existing = session.scalar(select(m.User).where(m.User.email == email))
            pw_hash = hash_password(password)
            if existing is None:
                session.add(m.User(
                    email=email, full_name=args.name.strip(), password_hash=pw_hash, role=s.UserRole.ADMIN,
                ))
                print(f"Created administrator account: {email}")
            else:
                existing.full_name = args.name.strip()
                existing.password_hash = pw_hash
                existing.role = s.UserRole.ADMIN
                existing.status = s.AgentStatus.ACTIVE
                print(f"Updated administrator account: {email}")
    finally:
        db.engine.dispose()


if __name__ == "__main__":
    main()
