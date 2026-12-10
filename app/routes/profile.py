from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import require_user
from app.models.tables import User
from app.services.gamification import calculate_level, effective_streak, get_total_xp
from app.services.security import get_csrf_token, verify_csrf
from app.templating import templates

router = APIRouter()


@router.get("/profile", response_class=HTMLResponse)
def profile_page(
    request: Request,
    saved: int = 0,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> HTMLResponse:
    total_xp = get_total_xp(db, user.id)
    level, in_level, span, level_pct = calculate_level(total_xp)
    current_streak, best_streak = effective_streak(db, user)

    return templates.TemplateResponse(
        request,
        "pages/profile.html",
        {
            "current_user": user,
            "csrf_token": get_csrf_token(request),
            "level": level,
            "total_xp": total_xp,
            "in_level": in_level,
            "level_span": span,
            "level_pct": level_pct,
            "current_streak": current_streak,
            "best_streak": best_streak,
            "saved": bool(saved),
        },
    )


@router.post("/profile", response_model=None)
def profile_update(
    request: Request,
    display_name: str = Form(...),
    timezone: str = Form(...),
    show_on_leaderboard: str | None = Form(default=None),
    csrf_token: str | None = Form(default=None),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> HTMLResponse | RedirectResponse:
    verify_csrf(request, csrf_token)

    clean_name = display_name.strip()
    clean_tz = timezone.strip()
    error: str | None = None

    if len(clean_name) < 2 or len(clean_name) > 64:
        error = "Display name must be between 2 and 64 characters."
    else:
        dup = db.scalar(
            select(User).where(User.display_name == clean_name, User.id != user.id)
        )
        if dup is not None:
            error = "That display name is already taken."
        else:
            try:
                ZoneInfo(clean_tz)
            except ZoneInfoNotFoundError:
                error = "Please enter a valid IANA time zone."

    if error:
        total_xp = get_total_xp(db, user.id)
        level, in_level, span, level_pct = calculate_level(total_xp)
        current_streak, best_streak = effective_streak(db, user)
        return templates.TemplateResponse(
            request,
            "pages/profile.html",
            {
                "current_user": user,
                "csrf_token": get_csrf_token(request),
                "level": level,
                "total_xp": total_xp,
                "in_level": in_level,
                "level_span": span,
                "level_pct": level_pct,
                "current_streak": current_streak,
                "best_streak": best_streak,
                "error": error,
            },
            status_code=400,
        )

    user.display_name = clean_name
    user.timezone = clean_tz
    user.show_on_leaderboard = show_on_leaderboard == "on"
    db.commit()
    return RedirectResponse(url="/profile?saved=1", status_code=302)


@router.post("/account/delete")
def account_delete(
    request: Request,
    csrf_token: str | None = Form(default=None),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> RedirectResponse:
    verify_csrf(request, csrf_token)
    db.delete(user)
    db.commit()
    request.session.clear()
    return RedirectResponse(url="/signup", status_code=302)
