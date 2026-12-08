from datetime import UTC, date, datetime, timedelta

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    Request,
    UploadFile,
)
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import require_user
from app.models.tables import ExtractionJob, Subject, Topic, User
from app.services.planner import rebuild_plan_for_user
from app.services.security import get_csrf_token, verify_csrf
from app.services.syllabus import (
    MAX_DAILY_EXTRACTIONS,
    SyllabusValidationError,
    count_todays_extractions,
    run_extraction_job,
    validate_upload,
)
from app.templating import templates

router = APIRouter()


def _get_user_subject(db: Session, subject_id: int, user_id: int) -> Subject:
    subject = db.scalar(
        select(Subject).where(Subject.id == subject_id, Subject.user_id == user_id)
    )
    if subject is None:
        raise HTTPException(status_code=404, detail="Subject not found")
    return subject


def _run_job_with_override(
    app: object,
    job_id: int,
    text: str | None,
    file_bytes: bytes | None,
    mime_type: str | None,
) -> None:
    db_gen_fn = getattr(app, "dependency_overrides", {}).get(get_db, get_db)
    db_gen = db_gen_fn()
    db = next(db_gen)
    try:
        run_extraction_job(db, job_id, text, file_bytes, mime_type)
    finally:
        try:
            next(db_gen)
        except StopIteration:
            pass


@router.get("/subjects/new", response_class=HTMLResponse)
def subjects_new_page(
    request: Request,
    user: User = Depends(require_user),
) -> HTMLResponse:
    return templates.TemplateResponse(
        request,
        "pages/subjects_new.html",
        {
            "current_user": user,
            "csrf_token": get_csrf_token(request),
        },
    )


@router.post("/subjects/new", response_model=None)
async def subjects_new_submit(
    request: Request,
    background_tasks: BackgroundTasks,
    syllabus_file: UploadFile | None = File(default=None),
    syllabus_text: str | None = Form(default=None),
    exam_date: str | None = Form(default=None),
    subject_name: str | None = Form(default=None),
    csrf_token: str | None = Form(default=None),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> HTMLResponse | RedirectResponse:
    verify_csrf(request, csrf_token)

    if count_todays_extractions(db, user.id) >= MAX_DAILY_EXTRACTIONS:
        return templates.TemplateResponse(
            request,
            "pages/subjects_new.html",
            {
                "current_user": user,
                "csrf_token": get_csrf_token(request),
                "error": "Daily extraction limit reached (5 per day). Please try again tomorrow.",
                "syllabus_text": syllabus_text or "",
                "exam_date": exam_date or "",
            },
            status_code=429,
        )

    file_bytes: bytes | None = None
    if syllabus_file and syllabus_file.filename:
        file_bytes = await syllabus_file.read()

    parsed_exam_date: date | None = None
    if exam_date and exam_date.strip():
        try:
            parsed_exam_date = date.fromisoformat(exam_date.strip())
        except ValueError:
            return templates.TemplateResponse(
                request,
                "pages/subjects_new.html",
                {
                    "current_user": user,
                    "csrf_token": get_csrf_token(request),
                    "error": "Invalid exam date.",
                    "syllabus_text": syllabus_text or "",
                },
                status_code=400,
            )

    try:
        clean_text, valid_bytes, mime_type = validate_upload(file_bytes, syllabus_text)
    except SyllabusValidationError as exc:
        return templates.TemplateResponse(
            request,
            "pages/subjects_new.html",
            {
                "current_user": user,
                "csrf_token": get_csrf_token(request),
                "error": str(exc),
                "syllabus_text": syllabus_text or "",
                "exam_date": exam_date or "",
            },
            status_code=400,
        )

    name = (subject_name or "").strip() or "New Subject"
    subject = Subject(
        user_id=user.id,
        name=name[:200],
        exam_date=parsed_exam_date,
        status="draft",
    )
    db.add(subject)
    db.flush()

    job = ExtractionJob(subject_id=subject.id, status="queued")
    db.add(job)
    db.commit()

    background_tasks.add_task(
        _run_job_with_override,
        request.app,
        job.id,
        clean_text,
        valid_bytes,
        mime_type,
    )

    return RedirectResponse(url=f"/subjects/{subject.id}/status", status_code=302)


@router.get("/subjects/{subject_id}/status", response_model=None)
def subject_status_page(
    request: Request,
    subject_id: int,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> HTMLResponse | RedirectResponse:
    subject = _get_user_subject(db, subject_id, user.id)
    job = db.scalar(
        select(ExtractionJob)
        .where(ExtractionJob.subject_id == subject.id)
        .order_by(ExtractionJob.id.desc())
    )

    if (
        job
        and job.status in ("queued", "running")
        and datetime.now(UTC).replace(tzinfo=None) - job.created_at > timedelta(minutes=5)
    ):
        job.status = "failed"
        job.error = "Extraction timed out after 5 minutes. Please retry or enter topics manually."
        db.commit()

    if job and job.status == "done":
        target = f"/subjects/{subject.id}/review"
        if request.headers.get("HX-Request"):
            return HTMLResponse("", headers={"HX-Redirect": target})
        return RedirectResponse(url=target, status_code=302)

    return templates.TemplateResponse(
        request,
        "pages/processing.html",
        {
            "current_user": user,
            "csrf_token": get_csrf_token(request),
            "subject": subject,
            "subject_id": subject.id,
            "job": job,
        },
    )


@router.get("/subjects/{subject_id}/review", response_class=HTMLResponse)
def subject_review_page(
    request: Request,
    subject_id: int,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> HTMLResponse:
    subject = _get_user_subject(db, subject_id, user.id)
    topics = db.scalars(
        select(Topic).where(Topic.subject_id == subject.id).order_by(Topic.position)
    ).all()

    return templates.TemplateResponse(
        request,
        "pages/review.html",
        {
            "current_user": user,
            "csrf_token": get_csrf_token(request),
            "subject": subject,
            "subject_id": subject.id,
            "topics": topics,
        },
    )


@router.post("/subjects/{subject_id}/review", response_model=None)
def subject_review_submit(
    request: Request,
    subject_id: int,
    subject_name: str = Form(...),
    exam_date: str | None = Form(default=None),
    unit: list[str] = Form(default=[]),
    title: list[str] = Form(default=[]),
    estimated_minutes: list[int] = Form(default=[]),
    difficulty: list[int] = Form(default=[]),
    priority: list[int] = Form(default=[]),
    known_indices: list[str] = Form(default=[]),
    csrf_token: str | None = Form(default=None),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> HTMLResponse | RedirectResponse:
    verify_csrf(request, csrf_token)
    subject = _get_user_subject(db, subject_id, user.id)

    clean_name = subject_name.strip()
    if not clean_name:
        clean_name = subject.name

    parsed_exam_date: date | None = None
    if exam_date and exam_date.strip():
        parsed_exam_date = date.fromisoformat(exam_date.strip())

    known_set = set(known_indices)
    existing_topics = db.scalars(select(Topic).where(Topic.subject_id == subject.id)).all()
    for t in existing_topics:
        db.delete(t)
    db.flush()

    pos = 0
    for idx, t_title in enumerate(title):
        clean_title = t_title.strip()
        if not clean_title:
            continue
        t_unit = (unit[idx] if idx < len(unit) else "General").strip() or "General"
        t_mins = estimated_minutes[idx] if idx < len(estimated_minutes) else 30
        t_mins = max(10, min(600, t_mins))
        t_diff = difficulty[idx] if idx < len(difficulty) else 3
        t_diff = max(1, min(5, t_diff))
        t_prio = priority[idx] if idx < len(priority) else 2
        t_prio = max(1, min(3, t_prio))

        db.add(
            Topic(
                subject_id=subject.id,
                unit=t_unit[:200],
                title=clean_title[:255],
                position=pos,
                estimated_minutes=t_mins,
                difficulty=t_diff,
                priority=t_prio,
                known=str(idx) in known_set,
            )
        )
        pos += 1

    subject.name = clean_name[:200]
    subject.exam_date = parsed_exam_date
    subject.status = "active"
    db.commit()

    result = rebuild_plan_for_user(db, user)
    if result.shortfall_minutes > 0:
        return RedirectResponse(url=f"/plan?shortfall={result.shortfall_minutes}", status_code=302)
    return RedirectResponse(url="/today", status_code=302)
