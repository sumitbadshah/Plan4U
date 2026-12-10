from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import require_user
from app.models.tables import User
from app.services.leaderboard import get_leaderboard
from app.services.security import get_csrf_token
from app.templating import templates

router = APIRouter()


@router.get("/leaderboard", response_class=HTMLResponse)
def leaderboard_page(
    request: Request,
    period: str = "week",
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> HTMLResponse:
    clean_period = "all" if period == "all" else "week"
    entries, own_entry = get_leaderboard(db, user.id, period=clean_period)
    return templates.TemplateResponse(
        request,
        "pages/leaderboard.html",
        {
            "current_user": user,
            "csrf_token": get_csrf_token(request),
            "period": clean_period,
            "entries": entries,
            "own_entry": own_entry,
        },
    )
