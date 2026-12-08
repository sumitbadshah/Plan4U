from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse
from starlette.middleware.sessions import SessionMiddleware

from app.config import settings
from app.deps import LoginRequiredException
from app.routes import auth, leaderboard, onboarding, plan, profile, subjects, today

app = FastAPI(title="Plan4U")
app.add_middleware(
    SessionMiddleware,
    secret_key=settings.secret_key,
    same_site="lax",
    https_only=settings.app_env == "production",
)


@app.exception_handler(LoginRequiredException)
def login_required_handler(request: Request, exc: LoginRequiredException) -> RedirectResponse:
    return RedirectResponse(url="/login", status_code=302)


app.include_router(auth.router)
app.include_router(onboarding.router)
app.include_router(subjects.router)
app.include_router(today.router)
app.include_router(plan.router)
app.include_router(leaderboard.router)
app.include_router(profile.router)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/")
def root() -> RedirectResponse:
    return RedirectResponse(url="/today", status_code=302)
