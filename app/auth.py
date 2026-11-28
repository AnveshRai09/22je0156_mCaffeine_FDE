"""Authentication (who are you?) and role checks (what may you do?).

- No valid session            -> 401  (current_user)
- Logged in but wrong role    -> 403  (require_creator / require_approver)
Ownership and status rules live in app/services/workflow.py.
"""
import bcrypt
from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import User


def hash_password(plain: str) -> str:
    return bcrypt.hashpw(plain.encode(), bcrypt.gensalt(rounds=12)).decode()


def verify_password(plain: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(plain.encode(), hashed.encode())
    except ValueError:
        return False


_DUMMY_HASH = bcrypt.hashpw(b"dummy", bcrypt.gensalt(rounds=12))


def authenticate(db: Session, username: str, password: str) -> User | None:
    user = db.query(User).filter(User.username == (username or "").strip().lower()).first()
    if user is None:
        # Run a hash anyway so a missing user takes as long as a wrong password.
        bcrypt.checkpw(b"x", _DUMMY_HASH)
        return None
    return user if verify_password(password, user.password_hash) else None


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    uid = request.session.get("uid")
    user = db.get(User, uid) if uid else None
    if user is None:
        raise HTTPException(status_code=401, detail="Please log in.")
    return user


def require_creator(user: User = Depends(current_user)) -> User:
    if not user.is_creator:
        raise HTTPException(status_code=403, detail="Only Creators can do this.")
    return user


def require_approver(user: User = Depends(current_user)) -> User:
    if not user.is_approver:
        raise HTTPException(status_code=403, detail="Only Approvers can approve or reject.")
    return user
