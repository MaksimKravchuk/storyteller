"""Give an account the admin role and print its personal login link: ``python -m interfaces.admin.make_admin EMAIL``."""

from __future__ import annotations

import asyncio
import os
import sys

from db.engine import get_db
from db.repository import GameRepository
from interfaces.web.deps import get_session_factory


async def make_admin(email: str) -> str:
    """Create the account if needed, make it an admin, and return its new login link."""
    async with get_db(get_session_factory()) as session:
        accounts = GameRepository(session).accounts
        account_id = await accounts.get_or_create(email)
        await accounts.grant_admin(account_id)
        login_key = await accounts.issue_login_key(account_id)
    fly_app = os.getenv("FLY_APP_NAME")
    origin = f"https://{fly_app}.fly.dev" if fly_app else "http://localhost:8070"
    return f"{origin}/#login={login_key}"


if __name__ == "__main__":
    if len(sys.argv) != 2 or "@" not in sys.argv[1]:
        sys.exit("Usage: python -m interfaces.admin.make_admin EMAIL")
    print(asyncio.run(make_admin(sys.argv[1])))
