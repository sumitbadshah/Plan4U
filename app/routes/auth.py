from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models.tables import Availability, Streak, User
from app.services.security import (
    get_csrf_token,
    hash_password,
    login_rate_limiter,
    rotate_csrf_token,
    verify_csrf,
    verify_password,
)
from app.templating import templates

router = APIRouter()


@router.get("/signup", response_class=HTMLResponse)
def signup_page(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request,
        "pages/signup.html",
        {"csrf_token": get_csrf_token(request)},
    )


@router.post("/signup", response_model=None)
def signup_submit(
    request: Request,
    email: str = Form(...),
    display_name: str = Form(...),
    password: str = Form(...),
    csrf_token: str | None = Form(default=None),
    db: Session = Depends(get_db),
) -> HTMLResponse | RedirectResponse:
    verify_csrf(request, csrf_token)

    clean_email = email.strip().lower()
    clean_name = display_name.strip()

    error: str | None = None
    if len(clean_name) < 2 or len(clean_name) > 64:
        error = "Display name must be between 2 and 64 characters."
    elif len(password) < 8:
        error = "Password must be at least 8 characters."
    elif db.scalar(select(User).where(User.email == clean_email)) is not None:
        error = "An account with that email already exists."
    elif db.scalar(select(User).where(User.display_name == clean_name)) is not None:
        error = "That display name is already taken."

    if error:
        return templates.TemplateResponse(
            request,
            "pages/signup.html",
            {
                "csrf_token": get_csrf_token(request),
                "error": error,
                "email": clean_email,
                "display_name": clean_name,
            },
            status_code=400,
        )

    user = User(
        email=clean_email,
        display_name=clean_name,
        password_hash=hash_password(password),
    )
    db.add(user)
    db.flush()

    db.add(Streak(user_id=user.id, current=0, best=0, freezes=0))
    for weekday in range(7):
        db.add(Availability(user_id=user.id, weekday=weekday, minutes=0))
    db.commit()

    request.session["user_id"] = user.id
    rotate_csrf_token(request)
    return RedirectResponse(url="/onboarding", status_code=302)


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request,
        "pages/login.html",
        {"csrf_token": get_csrf_token(request)},
    )


@router.post("/login", response_model=None)
def login_submit(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    csrf_token: str | None = Form(default=None),
    db: Session = Depends(get_db),
) -> HTMLResponse | RedirectResponse:
    verify_csrf(request, csrf_token)

    clean_email = email.strip().lower()
    client_host = request.client.host if request.client else "unknown"
    rate_key = f"{client_host}:{clean_email}"

    if login_rate_limiter.is_limited(rate_key):
        return templates.TemplateResponse(
            request,
            "pages/login.html",
            {
                "csrf_token": get_csrf_token(request),
                "error": "Too many login attempts. Please wait a minute and try again.",
                "email": clean_email,
            },
            status_code=429,
        )

    user = db.scalar(select(User).where(User.email == clean_email))
    if user is None or not verify_password(password, user.password_hash):
        login_rate_limiter.record_failure(rate_key)
        return templates.TemplateResponse(
            request,
            "pages/login.html",
            {
                "csrf_token": get_csrf_token(request),
                "error": "Invalid email or password.",
                "email": clean_email,
            },
            status_code=401,
        )

    login_rate_limiter.reset(rate_key)
    request.session["user_id"] = user.id
    rotate_csrf_token(request)
    return RedirectResponse(url="/today", status_code=302)


@router.post("/logout")
def logout(
    request: Request,
    csrf_token: str | None = Form(default=None),
) -> RedirectResponse:
    verify_csrf(request, csrf_token)
    request.session.clear()
    return RedirectResponse(url="/login", status_code=302)
