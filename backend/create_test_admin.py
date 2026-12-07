"""
Local-only helper to create a test admin user in a test database.
Do NOT commit this file to Git. Stops BEFORE importing app or connecting to
MongoDB unless the configured database name contains 'test'.
"""

import argparse
import os
import sys

import bcrypt
from dotenv import load_dotenv

_BACKEND_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(_BACKEND_DIR, ".env"))

from config import get_config


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Create a local test admin user in the configured test MongoDB database."
    )
    parser.add_argument("--email", default="admin.test@klnce.edu", help="Test admin email")
    parser.add_argument("--password", default="TestAdmin@123", help="Test admin password")
    parser.add_argument("--name", default="Test Transport Admin", help="Display name")
    args = parser.parse_args()

    cfg = get_config()
    configured_db = str(getattr(cfg, "MONGODB_DATABASE", "") or os.environ.get("MONGODB_DATABASE", ""))
    print(f"Database: {configured_db}")

    if "test" not in configured_db.lower():
        print(
            "STOPPING: Database name does not contain 'test'. "
            "Update backend/.env (MONGODB_URI and MONGODB_DATABASE=klnce_transport_test) "
            "and run again.",
            file=sys.stderr,
        )
        return 1

    from app import create_app
    from models.database import get_db
    from models.user import User

    app = create_app(cfg)
    with app.app_context():
        db = get_db()
        active_db = str(getattr(db, "name", "") or configured_db)
        if "test" not in active_db.lower():
            print(f"STOPPING: Active database '{active_db}' does not contain 'test'.", file=sys.stderr)
            return 1

        email = args.email.strip().lower()
        pw_hash = bcrypt.hashpw(args.password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")

        existing = User.find_by_email(email)
        if existing:
            existing._doc["role"] = "admin"
            existing._doc["college"] = "both"
            existing.password_hash = pw_hash
            existing.is_active = True
            existing.save()
            print(f"Updated existing test admin: {email}")
        else:
            user = User(
                name=args.name,
                email=email,
                role="admin",
                college="both",
                password_hash=pw_hash,
                is_active=True,
            )
            user.save()
            print(f"Created test admin: {email}")

        print(f"Login Email   : {email}")
        print(f"Login Password: {args.password}")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
