import math
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.tables import Streak, Task, User, XPEvent

DAILY_TASK_XP_CAP = 100
ALL_DONE_BONUS_XP = 20
STREAK_MILESTONES = {7: 50, 30: 200, 100: 500}


def user_today(user: User) -> date:
    return datetime.now(ZoneInfo(user.timezone)).date()


def calculate_level(total_xp: int) -> tuple[int, int, int, int]:
    """Return (level, xp_in_level, xp_needed_for_next, progress_pct)."""
    safe_xp = max(0, total_xp)
    level = math.floor(math.sqrt(safe_xp / 100)) + 1
    curr_floor = ((level - 1) ** 2) * 100
    next_floor = (level ** 2) * 100
    span = max(1, next_floor - curr_floor)
    in_level = safe_xp - curr_floor
    pct = min(100, round(in_level * 100 / span))
    return level, in_level, span, pct


def get_total_xp(db: Session, user_id: int) -> int:
    total = db.scalar(select(func.coalesce(func.sum(XPEvent.amount), 0)).where(XPEvent.user_id == user_id))
    return max(0, int(total or 0))


def _task_xp_earned_today(db: Session, user_id: int, today: date, tz_name: str) -> int:
    tz = ZoneInfo(tz_name)
    events = db.scalars(
        select(XPEvent).where(
            XPEvent.user_id == user_id,
            XPEvent.reason.in_(("task_complete", "task_undo")),
        )
    ).all()
    total = 0
    for ev in events:
        ev_date = ev.created_at.replace(tzinfo=UTC).astimezone(tz).date()
        if ev_date == today:
            total += ev.amount
    return max(0, total)


def _is_study_day_successful(tasks_on_day: list[Task]) -> tuple[bool, bool]:
    """Return (has_planned_tasks, met_50_percent)."""
    planned = [t for t in tasks_on_day if t.status != "replaced"]
    if not planned:
        return False, False
    total_minutes = sum(t.minutes for t in planned)
    done_minutes = sum(t.minutes for t in planned if t.status == "done")
    if total_minutes <= 0:
        return False, False
    return True, (done_minutes * 2 >= total_minutes)


def evaluate_streak_up_to_yesterday(db: Session, user: User) -> Streak:
    streak = db.get(Streak, user.id)
    if streak is None:
        streak = Streak(user_id=user.id, current=0, best=0, freezes=0)
        db.add(streak)
        db.flush()

    today = user_today(user)
    yesterday = today - timedelta(days=1)

    if streak.last_evaluated_date is not None and streak.last_evaluated_date >= yesterday:
        return streak

    if streak.last_evaluated_date is None:
        first_date = db.scalar(
            select(func.min(Task.date)).where(Task.user_id == user.id, Task.status != "replaced")
        )
        if first_date is None or first_date > yesterday:
            streak.last_evaluated_date = yesterday
            db.flush()
            return streak
        cursor = first_date
    else:
        cursor = streak.last_evaluated_date + timedelta(days=1)

    all_tasks = db.scalars(
        select(Task).where(
            Task.user_id == user.id,
            Task.date >= cursor,
            Task.date <= yesterday,
            Task.status != "replaced",
        )
    ).all()
    by_day: dict[date, list[Task]] = {}
    for t in all_tasks:
        by_day.setdefault(t.date, []).append(t)

    while cursor <= yesterday:
        has_planned, success = _is_study_day_successful(by_day.get(cursor, []))
        if has_planned:
            if success:
                streak.current += 1
                streak.best = max(streak.best, streak.current)
            else:
                streak.current = 0
        cursor += timedelta(days=1)

    streak.last_evaluated_date = yesterday
    db.flush()
    return streak


def effective_streak(db: Session, user: User) -> tuple[int, int]:
    """Return (current_streak_including_today, best_streak)."""
    streak = evaluate_streak_up_to_yesterday(db, user)
    today = user_today(user)
    today_tasks = db.scalars(
        select(Task).where(Task.user_id == user.id, Task.date == today, Task.status != "replaced")
    ).all()
    has_planned, success = _is_study_day_successful(list(today_tasks))
    current = streak.current + 1 if (has_planned and success) else streak.current
    best = max(streak.best, current)
    return current, best


def complete_task(db: Session, user: User, task: Task) -> int:
    """Mark task done, award XP (respecting daily cap), all-done bonus, and streak milestones. Returns XP awarded."""
    if task.status == "done":
        return 0

    today = user_today(user)
    task.status = "done"
    task.completed_at = datetime.now(UTC).replace(tzinfo=None)

    earned_today = _task_xp_earned_today(db, user.id, today, user.timezone)
    headroom = max(0, DAILY_TASK_XP_CAP - earned_today)
    awarded = min(task.xp_value, headroom)

    rev = (
        db.scalar(
            select(func.count(XPEvent.id)).where(
                XPEvent.user_id == user.id, XPEvent.task_id == task.id
            )
        )
        or 0
    ) + 1

    if awarded > 0:
        db.add(
            XPEvent(
                user_id=user.id,
                amount=awarded,
                reason="task_complete",
                task_id=task.id,
                dedupe_key=f"task:{task.id}:rev{rev}",
            )
        )

    # Check all-done bonus for today
    if task.date == today:
        today_tasks = db.scalars(
            select(Task).where(
                Task.user_id == user.id, Task.date == today, Task.status != "replaced"
            )
        ).all()
        if today_tasks and all(t.status == "done" for t in today_tasks):
            existing_bonus = db.scalar(
                select(func.coalesce(func.sum(XPEvent.amount), 0)).where(
                    XPEvent.user_id == user.id,
                    XPEvent.reason.in_(("all_done_bonus", "all_done_undo")),
                    XPEvent.dedupe_key.like(f"all_done:{user.id}:{today.isoformat()}%"),
                )
            )
            if int(existing_bonus or 0) <= 0:
                bonus_rev = (
                    db.scalar(
                        select(func.count(XPEvent.id)).where(
                            XPEvent.user_id == user.id,
                            XPEvent.dedupe_key.like(f"all_done:{user.id}:{today.isoformat()}%"),
                        )
                    )
                    or 0
                ) + 1
                db.add(
                    XPEvent(
                        user_id=user.id,
                        amount=ALL_DONE_BONUS_XP,
                        reason="all_done_bonus",
                        task_id=task.id,
                        dedupe_key=f"all_done:{user.id}:{today.isoformat()}:rev{bonus_rev}",
                    )
                )
                awarded += ALL_DONE_BONUS_XP

    # Check streak milestones
    current_streak, best_streak = effective_streak(db, user)
    streak_row = db.get(Streak, user.id)
    if streak_row:
        streak_row.best = max(streak_row.best, best_streak)

    for milestone_days, bonus_xp in STREAK_MILESTONES.items():
        if current_streak >= milestone_days:
            key = f"streak_milestone:{user.id}:{milestone_days}"
            exists = db.scalar(select(XPEvent.id).where(XPEvent.dedupe_key == key))
            if exists is None:
                db.add(
                    XPEvent(
                        user_id=user.id,
                        amount=bonus_xp,
                        reason="streak_milestone",
                        task_id=task.id,
                        dedupe_key=key,
                    )
                )
                awarded += bonus_xp

    db.commit()
    return awarded


def skip_task(db: Session, task: Task) -> None:
    if task.status == "pending":
        task.status = "skipped"
        db.commit()


def undo_task(db: Session, user: User, task: Task) -> bool:
    """Undo a task completed or skipped today. Returns True if undone."""
    today = user_today(user)
    if task.status not in ("done", "skipped"):
        return False

    if task.status == "done":
        if task.completed_at is not None:
            comp_date = task.completed_at.replace(tzinfo=UTC).astimezone(ZoneInfo(user.timezone)).date()
            if comp_date != today:
                return False
        elif task.date != today:
            return False

        # Reverse the most recent positive task_complete XP event for this task
        last_ev = db.scalar(
            select(XPEvent)
            .where(
                XPEvent.user_id == user.id,
                XPEvent.task_id == task.id,
                XPEvent.reason == "task_complete",
            )
            .order_by(XPEvent.id.desc())
        )
        if last_ev is not None:
            undo_rev = (
                db.scalar(
                    select(func.count(XPEvent.id)).where(
                        XPEvent.user_id == user.id, XPEvent.task_id == task.id
                    )
                )
                or 0
            ) + 1
            db.add(
                XPEvent(
                    user_id=user.id,
                    amount=-last_ev.amount,
                    reason="task_undo",
                    task_id=task.id,
                    dedupe_key=f"task_undo:{task.id}:rev{undo_rev}",
                )
            )

        # Reverse today's all-done bonus if it was active
        if task.date == today:
            bonus_net = db.scalar(
                select(func.coalesce(func.sum(XPEvent.amount), 0)).where(
                    XPEvent.user_id == user.id,
                    XPEvent.reason.in_(("all_done_bonus", "all_done_undo")),
                    XPEvent.dedupe_key.like(f"all_done:{user.id}:{today.isoformat()}%"),
                )
            )
            if int(bonus_net or 0) > 0:
                b_rev = (
                    db.scalar(
                        select(func.count(XPEvent.id)).where(
                            XPEvent.user_id == user.id,
                            XPEvent.dedupe_key.like(f"all_done:{user.id}:{today.isoformat()}%"),
                        )
                    )
                    or 0
                ) + 1
                db.add(
                    XPEvent(
                        user_id=user.id,
                        amount=-ALL_DONE_BONUS_XP,
                        reason="all_done_undo",
                        task_id=task.id,
                        dedupe_key=f"all_done:{user.id}:{today.isoformat()}:undo{b_rev}",
                    )
                )

    task.status = "pending"
    task.completed_at = None
    db.commit()
    return True
