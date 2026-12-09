from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.models.tables import User, XPEvent
from app.services.gamification import calculate_level


@dataclass(frozen=True)
class LeaderboardEntry:
    rank: int
    user_id: int
    display_name: str
    level: int
    xp: int
    is_current_user: bool


def _week_bounds_utc() -> tuple[datetime, datetime]:
    tz = ZoneInfo(settings.app_timezone)
    now_local = datetime.now(tz)
    monday_date = now_local.date() - timedelta(days=now_local.date().weekday())
    start_local = datetime.combine(monday_date, time.min, tzinfo=tz)
    end_local = start_local + timedelta(days=7)
    return (
        start_local.astimezone(UTC).replace(tzinfo=None),
        end_local.astimezone(UTC).replace(tzinfo=None),
    )


def get_leaderboard(
    db: Session, current_user_id: int, period: str = "week"
) -> tuple[list[LeaderboardEntry], LeaderboardEntry | None]:
    users = db.scalars(select(User).where(User.show_on_leaderboard.is_(True))).all()
    if not users:
        return [], None

    stmt = select(XPEvent)
    if period == "week":
        start_utc, end_utc = _week_bounds_utc()
        stmt = stmt.where(XPEvent.created_at >= start_utc, XPEvent.created_at < end_utc)

    events = db.scalars(stmt).all()

    xp_by_user: dict[int, int] = {u.id: 0 for u in users}
    last_gain_by_user: dict[int, datetime] = {u.id: u.created_at for u in users}
    all_xp_by_user: dict[int, int] = {u.id: 0 for u in users}

    # For level calculation, always use all-time XP
    all_events = events if period == "all" else db.scalars(select(XPEvent)).all()
    for ev in all_events:
        if ev.user_id in all_xp_by_user:
            all_xp_by_user[ev.user_id] += ev.amount

    for ev in events:
        if ev.user_id in xp_by_user:
            xp_by_user[ev.user_id] += ev.amount
            if ev.amount > 0 and ev.created_at > last_gain_by_user[ev.user_id]:
                last_gain_by_user[ev.user_id] = ev.created_at

    # Sort by XP descending, then earliest timestamp to reach it (ascending)
    sorted_users = sorted(
        users,
        key=lambda u: (-max(0, xp_by_user[u.id]), last_gain_by_user[u.id], u.id),
    )

    entries: list[LeaderboardEntry] = []
    own_entry: LeaderboardEntry | None = None
    for idx, u in enumerate(sorted_users, start=1):
        lvl, _, _, _ = calculate_level(max(0, all_xp_by_user[u.id]))
        entry = LeaderboardEntry(
            rank=idx,
            user_id=u.id,
            display_name=u.display_name,
            level=lvl,
            xp=max(0, xp_by_user[u.id]),
            is_current_user=(u.id == current_user_id),
        )
        entries.append(entry)
        if u.id == current_user_id:
            own_entry = entry

    return entries, own_entry
