"""Create tables and the four test users (idempotent; runs on every start).

The test password comes from SEED_PASSWORD (env var), never from the code.
"""
import logging
import os

from app.auth import hash_password
from app.db import Base, SessionLocal, engine
from app.models import User

log = logging.getLogger("po-tool.seed")

USERS = [
    # username,  display name,          creator, approver
    ("creator1", "Creator One (Ops)", True, False),
    ("creator2", "Creator Two (Ops)", True, False),
    ("approver1", "Approver One (Finance)", False, True),
    ("lead1", "Lead One (Ops + Finance)", True, True),
]


def init_db() -> None:
    if engine is None:
        log.warning("DATABASE_URL not set: skipping table creation and seeding")
        return
    Base.metadata.create_all(engine)
    password = os.getenv("SEED_PASSWORD")
    if not password:
        log.warning("SEED_PASSWORD not set: test users not created")
        return
    with SessionLocal() as db:
        existing = {u.username for u in db.query(User).all()}
        for username, name, c, a in USERS:
            if username not in existing:
                db.add(User(username=username, display_name=name, password_hash=hash_password(password),
                            is_creator=c, is_approver=a))
                log.info("Seeded user %s", username)
        db.commit()


if __name__ == "__main__":
    from dotenv import load_dotenv

    load_dotenv()
    init_db()
