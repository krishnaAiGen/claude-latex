"""One-shot admin bootstrap.

Replaces the old `ensure_admin_exists` startup call (audit C5), which silently
auto-provisioned `admin@example.com` / `admin123` if the env defaults weren't
overridden.

Usage:
    cd backend
    python -m scripts.bootstrap_admin --email you@example.com

The script:
  - Prompts for a password interactively (never read from argv → no shell history).
  - Refuses to run if a user with that email already exists.
  - Marks the new user verified + admin so they can log in immediately.
"""
from __future__ import annotations

import argparse
import asyncio
import getpass
import sys

from sqlalchemy import select

from app.db import AsyncSessionLocal
from app.models.user import User
from app.services.auth import create_user

MIN_PASSWORD_LEN = 12


async def _run(email: str) -> int:
    async with AsyncSessionLocal() as db:
        existing = await db.execute(select(User).where(User.email == email))
        if existing.scalar_one_or_none() is not None:
            print(f"ERROR: a user with email {email!r} already exists. Refusing to overwrite.")
            return 1

        # Prompt twice; stop if they don't match. getpass keeps the password
        # off the terminal display and out of shell history.
        password = getpass.getpass("New admin password: ")
        confirm = getpass.getpass("Confirm password:    ")
        if password != confirm:
            print("ERROR: passwords do not match.")
            return 2
        if len(password) < MIN_PASSWORD_LEN:
            print(f"ERROR: password must be at least {MIN_PASSWORD_LEN} characters.")
            return 3

        user = await create_user(db, email=email, password=password, name="Admin", is_admin=True)
        # create_user() doesn't set is_verified — flip it here so the admin can
        # log in without going through the OTP flow.
        user.is_verified = True
        user.onboarding_completed = True
        await db.commit()
        print(f"OK: admin user {email} created (id={user.id}).")
        return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Create an admin user.")
    parser.add_argument("--email", required=True, help="Admin email address.")
    args = parser.parse_args()
    sys.exit(asyncio.run(_run(args.email)))


if __name__ == "__main__":
    main()
