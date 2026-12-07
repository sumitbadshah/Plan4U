from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.db import get_db
from app.models.tables import User


class LoginRequiredException(Exception):
    """Raised when an unauthenticated user accesses a protected route."""


def get_current_user_optional(request: Request, db: Session = Depends(get_db)) -> User | None:
    user_id = request.session.get("user_id")
    if not user_id:
        return None
    return db.get(User, user_id)


def require_user(user: User | None = Depends(get_current_user_optional)) -> User:
    if user is None:
        raise LoginRequiredException()
    return user
