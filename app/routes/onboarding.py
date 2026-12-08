from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import require_user
from app.models.tables import Availability, User
from app.services.security import get_csrf_token, verify_csrf
from app.templating import templates

router = APIRouter()

WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def _get_minutes_map(db: Session, user_id: int) -> dict[int, int]:
    rows = db.scalars(select(Availability).where(Availability.user_id == user_id)).all()
    minutes_map = {d: 0 for d in range(7)}
    for row in rows:
        minutes_map[row.weekday] = row.minutes
    return minutes_map


@router.get("/onboarding", response_class=HTMLResponse)
def onboarding_page(
    request: Request,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> HTMLResponse:
    return templates.TemplateResponse(
        request,
        "pages/onboarding.html",
        {
            "current_user": user,
            "csrf_token": get_csrf_token(request),
            "weekdays": WEEKDAYS,
            "minutes_map": _get_minutes_map(db, user.id),
            "timezone": user.timezone,
        },
    )


@router.post("/onboarding", response_model=None)
def onboarding_submit(
    request: Request,
    minutes_0: int = Form(0),
    minutes_1: int = Form(0),
    minutes_2: int = Form(0),
    minutes_3: int = Form(0),
    minutes_4: int = Form(0),
    minutes_5: int = Form(0),
    minutes_6: int = Form(0),
    timezone: str = Form("Asia/Kolkata"),
    csrf_token: str | None = Form(default=None),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> HTMLResponse | RedirectResponse:
    verify_csrf(request, csrf_token)

    day_values = [minutes_0, minutes_1, minutes_2, minutes_3, minutes_4, minutes_5, minutes_6]
    clean_tz = timezone.strip()

    error: str | None = None
    if any(m < 0 or m > 720 for m in day_values):
        error = "Daily study minutes must be between 0 and 720."
    else:
        try:
            ZoneInfo(clean_tz)
        except ZoneInfoNotFoundError:
            error = "Please enter a valid IANA time zone (e.g., Asia/Kolkata or America/New_York)."

    if error:
        return templates.TemplateResponse(
            request,
            "pages/onboarding.html",
            {
                "current_user": user,
                "csrf_token": get_csrf_token(request),
                "weekdays": WEEKDAYS,
                "minutes_map": dict(enumerate(day_values)),
                "timezone": clean_tz,
                "error": error,
            },
            status_code=400,
        )

    existing = {
        row.weekday: row
        for row in db.scalars(select(Availability).where(Availability.user_id == user.id)).all()
    }
    for weekday, mins in enumerate(day_values):
        if weekday in existing:
            existing[weekday].minutes = mins
        else:
            db.add(Availability(user_id=user.id, weekday=weekday, minutes=mins))

    user.timezone = clean_tz
    db.commit()

    return RedirectResponse(url="/subjects/new", status_code=302)
