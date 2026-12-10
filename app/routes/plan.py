from datetime import date

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import require_user
from app.models.tables import Subject, Task, Topic, User
from app.services.gamification import effective_streak, user_today
from app.services.planner import rebuild_plan_for_user
from app.services.security import get_csrf_token, verify_csrf
from app.templating import templates

router = APIRouter()


@router.get("/plan", response_class=HTMLResponse)
def plan_page(
    request: Request,
    shortfall: int = 0,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> HTMLResponse:
    today = user_today(user)
    effective_streak(db, user)

    subjects = db.scalars(
        select(Subject).where(Subject.user_id == user.id, Subject.status == "active").order_by(Subject.id)
    ).all()

    all_tasks = db.execute(
        select(Task, Topic.title, Subject.name)
        .join(Subject, Task.subject_id == Subject.id)
        .outerjoin(Topic, Task.topic_id == Topic.id)
        .where(
            Task.user_id == user.id,
            Task.status != "replaced",
            Task.date >= today,
        )
        .order_by(Task.date, Task.id)
    ).all()

    subject_cards = []
    for subj in subjects:
        subj_tasks = db.scalars(
            select(Task).where(Task.subject_id == subj.id, Task.status != "replaced")
        ).all()
        total_cnt = len(subj_tasks)
        done_cnt = sum(1 for t in subj_tasks if t.status == "done")
        pct_done = round(done_cnt * 100 / total_cnt) if total_cnt else 0
        days_left = (subj.exam_date - today).days if subj.exam_date else None
        subject_cards.append(
            {
                "id": subj.id,
                "name": subj.name,
                "exam_date": subj.exam_date,
                "days_left": days_left,
                "pct_done": pct_done,
            }
        )

    days_grouped: dict[date, list[dict[str, object]]] = {}
    for t, topic_title, subject_name in all_tasks:
        days_grouped.setdefault(t.date, []).append(
            {
                "id": t.id,
                "title": topic_title or "Study session",
                "subject_name": subject_name,
                "kind": t.kind,
                "minutes": t.minutes,
                "xp_value": t.xp_value,
                "status": t.status,
            }
        )

    return templates.TemplateResponse(
        request,
        "pages/plan.html",
        {
            "current_user": user,
            "csrf_token": get_csrf_token(request),
            "today": today,
            "subjects": subject_cards,
            "days_grouped": list(days_grouped.items()),
            "shortfall_minutes": shortfall,
        },
    )


@router.post("/plan/rebuild")
def rebuild_plan_action(
    request: Request,
    csrf_token: str | None = Form(default=None),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> RedirectResponse:
    verify_csrf(request, csrf_token)
    result = rebuild_plan_for_user(db, user)
    if result.shortfall_minutes > 0:
        return RedirectResponse(url=f"/plan?shortfall={result.shortfall_minutes}", status_code=302)
    return RedirectResponse(url="/plan", status_code=302)
