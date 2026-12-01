"""Reset an existing account after an administrator verifies its owner."""

import argparse
from getpass import GetPassWarning, getpass
import os
from pathlib import Path
import warnings

from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError

from backend.security import hash_password


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("student_id")
    parser.add_argument("--apply", action="store_true", required=True)
    args = parser.parse_args()
    if not (4 <= len(args.student_id) <= 20 and args.student_id.isdigit()):
        parser.error("Invalid student ID")

    load_dotenv(Path(__file__).resolve().parents[1] / "backend" / ".env")
    url = os.getenv("DATABASE_URL")
    if not url:
        parser.error("DATABASE_URL is required")
    if url.startswith("postgres://"):
        url = url.replace("postgres://", "postgresql://", 1)

    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        try:
            password = getpass("New password: ")
            confirmation = getpass("Confirm new password: ")
        except (EOFError, GetPassWarning):
            parser.error("A terminal with hidden input is required")
    if not 1 <= len(password) <= 200 or password != confirmation:
        parser.error("Passwords must match and contain 1 to 200 characters")

    engine = None
    try:
        engine = create_engine(url, hide_parameters=True)
        with engine.begin() as db:
            result = db.execute(text("UPDATE users SET password=:password WHERE student_id=:student_id"),
                                {"password": hash_password(password), "student_id": args.student_id})
            if result.rowcount != 1:
                raise SystemExit("Exactly one existing account must match. No changes applied.")
    except (SQLAlchemyError, ValueError):
        raise SystemExit("Password reset failed. Check the database configuration.") from None
    finally:
        if engine is not None:
            engine.dispose()
    print("Password reset completed.")


if __name__ == "__main__":
    main()
