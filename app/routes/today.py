from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import require_user
from app.models.tables import Subject, Task, Topic, User
from app.services.gamification import (
    calculate_level,
    complete_task,
    effective_streak,
    get_total_xp,
    skip_task,
    undo_task,
    user_today,
)
from app.services.security import get_csrf_token, verify_csrf
from app.templating import templates

router = APIRouter()


def _get_user_task(db: Session, task_id: int, user_id: int) -> Task:
    task = db.scalar(select(Task).where(Task.id == task_id, Task.user_id == user_id))
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")
    return task


@router.get("/today", response_class=HTMLResponse)
def today_page(
    request: Request,
    celebrate: int | None = None,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> HTMLResponse:
    today = user_today(user)
    current_streak, _ = effective_streak(db, user)
    total_xp = get_total_xp(db, user.id)
    level, in_level, span, level_pct = calculate_level(total_xp)

    rows = db.execute(
        select(Task, Topic.title, Subject.name)
        .join(Subject, Task.subject_id == Subject.id)
        .outerjoin(Topic, Task.topic_id == Topic.id)
        .where(
            Task.user_id == user.id,
            Task.date == today,
            Task.status != "replaced",
        )
        .order_by(Task.id)
    ).all()

    tasks = [
        {
            "id": t.id,
            "title": topic_title or "Study session",
            "subject_name": subject_name,
            "kind": t.kind,
            "minutes": t.minutes,
            "xp_value": t.xp_value,
            "status": t.status,
        }
        for t, topic_title, subject_name in rows
    ]

    minutes_left = sum(t["minutes"] for t in tasks if t["status"] == "pending")
    missed_count = (
        db.scalar(
            select(Task.id).where(
                Task.user_id == user.id,
                Task.date < today,
                Task.status == "pending",
            )
        )
        is not None
    )

    return templates.TemplateResponse(
        request,
        "pages/today.html",
        {
            "current_user": user,
            "csrf_token": get_csrf_token(request),
            "today": today,
            "tasks": tasks,
            "minutes_left": minutes_left,
            "current_streak": current_streak,
            "total_xp": total_xp,
            "level": level,
            "in_level": in_level,
            "level_span": span,
            "level_pct": level_pct,
            "missed_tasks": missed_count,
            "celebrate_xp": celebrate,
        },
    )


@router.post("/tasks/{task_id}/complete")
def task_complete_action(
    request: Request,
    task_id: int,
    csrf_token: str | None = Form(default=None),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> RedirectResponse:
    verify_csrf(request, csrf_token)
    task = _get_user_task(db, task_id, user.id)
    awarded = complete_task(db, user, task)
    if awarded > 0:
        return RedirectResponse(url=f"/today?celebrate={awarded}", status_code=302)
    return RedirectResponse(url="/today", status_code=302)


@router.post("/tasks/{task_id}/skip")
def task_skip_action(
    request: Request,
    task_id: int,
    csrf_token: str | None = Form(default=None),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> RedirectResponse:
    verify_csrf(request, csrf_token)
    task = _get_user_task(db, task_id, user.id)
    skip_task(db, task)
    return RedirectResponse(url="/today", status_code=302)


@router.post("/tasks/{task_id}/undo")
def task_undo_action(
    request: Request,
    task_id: int,
    csrf_token: str | None = Form(default=None),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> RedirectResponse:
    verify_csrf(request, csrf_token)
    task = _get_user_task(db, task_id, user.id)
    undo_task(db, user, task)
    return RedirectResponse(url="/today", status_code=302)
