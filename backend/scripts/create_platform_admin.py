"""Create a Tablyx platform staff account (the first one has to come from here; later ones can be added in the
platform portal by a platform owner).

    python scripts/create_platform_admin.py --email you@example.com --name "Your Name" [--role owner]

The password is read from the terminal (or from PLATFORM_ADMIN_PASSWORD, for scripted setups). At the first sign-in
at /platform the account sets up an authenticator app; two-step sign-in cannot be skipped. The server needs
POS_DATA_ENCRYPTION_KEY to store the authenticator secret.
"""
import argparse
import getpass
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy import func, select  # noqa: E402

from app.core.db import SessionLocal  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.models import PlatformUser  # noqa: E402
from app.modules.platform.auth import ROLES, record  # noqa: E402


def create(email: str, name: str, role: str, password: str) -> PlatformUser:
    if role not in ROLES:
        raise SystemExit(f"role must be one of: {', '.join(ROLES)}")
    if len(password) < 12:
        raise SystemExit("The password must be at least 12 characters")
    with SessionLocal() as db:
        if db.scalar(select(PlatformUser).where(func.lower(PlatformUser.email) == email.lower())):
            raise SystemExit(f"A platform user with the email {email} already exists")
        u = PlatformUser(email=email.lower(), name=name, role=role, password_hash=hash_password(password),
                         recovery_codes=[])
        db.add(u)
        db.flush()
        record(db, "platform.staff_created", data={"user_id": str(u.id), "email": u.email, "role": role,
                                                   "via": "command line"})
        db.commit()
        return u


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--email", required=True)
    ap.add_argument("--name", required=True)
    ap.add_argument("--role", default="owner", choices=ROLES)
    args = ap.parse_args()
    password = os.environ.get("PLATFORM_ADMIN_PASSWORD") or getpass.getpass("Password (12+ characters): ")
    u = create(args.email, args.name, args.role, password)
    print(f"Created platform {u.role} {u.email}. Sign in at /platform to set up the authenticator app.")


if __name__ == "__main__":
    main()
