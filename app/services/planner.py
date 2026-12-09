from datetime import date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.tables import (
    Availability,
    AvailabilityOverride,
    Subject,
    Task,
    Topic,
    TopicPrerequisite,
    User,
)
from app.services.scheduler import PlanResult, TopicInput, build_schedule


def user_today(user: User) -> date:
    return datetime.now(ZoneInfo(user.timezone)).date()


def rebuild_plan_for_user(
    db: Session, user: User, start_date: date | None = None
) -> PlanResult:
    today = start_date or user_today(user)

    # Mark future/today pending tasks as replaced
    pending_tasks = db.scalars(
        select(Task).where(
            Task.user_id == user.id,
            Task.status == "pending",
            Task.date >= today,
        )
    ).all()
    for t in pending_tasks:
        t.status = "replaced"

    # Gather completed learn minutes per topic and total done today
    done_tasks = db.scalars(
        select(Task).where(Task.user_id == user.id, Task.status == "done")
    ).all()
    done_learn_by_topic: dict[int, int] = {}
    minutes_done_today = 0
    for dt in done_tasks:
        if dt.kind == "learn" and dt.topic_id is not None:
            done_learn_by_topic[dt.topic_id] = done_learn_by_topic.get(dt.topic_id, 0) + dt.minutes
        if dt.date == today:
            minutes_done_today += dt.minutes

    # Active subjects and their non-known topics
    subjects = db.scalars(
        select(Subject).where(Subject.user_id == user.id, Subject.status == "active")
    ).all()
    subject_map = {s.id: s for s in subjects}

    if not subjects:
        db.commit()
        return PlanResult()

    topics = db.scalars(
        select(Topic)
        .where(Topic.subject_id.in_(subject_map.keys()), Topic.known.is_(False))
        .order_by(Topic.position)
    ).all()

    topic_ids = [t.id for t in topics]
    prereqs_by_topic: dict[int, list[int]] = {tid: [] for tid in topic_ids}
    if topic_ids:
        prereq_rows = db.scalars(
            select(TopicPrerequisite).where(TopicPrerequisite.topic_id.in_(topic_ids))
        ).all()
        for pr in prereq_rows:
            if pr.topic_id in prereqs_by_topic:
                prereqs_by_topic[pr.topic_id].append(pr.requires_topic_id)

    topic_inputs = [
        TopicInput(
            id=t.id,
            subject_id=t.subject_id,
            title=t.title,
            position=t.position,
            estimated_minutes=t.estimated_minutes,
            difficulty=t.difficulty,
            priority=t.priority,
            prerequisite_ids=tuple(prereqs_by_topic.get(t.id, [])),
            exam_date=subject_map[t.subject_id].exam_date,
            completed_learn_minutes=done_learn_by_topic.get(t.id, 0),
        )
        for t in topics
    ]

    avail_rows = db.scalars(select(Availability).where(Availability.user_id == user.id)).all()
    weekday_minutes = {row.weekday: row.minutes for row in avail_rows}

    override_rows = db.scalars(
        select(AvailabilityOverride).where(
            AvailabilityOverride.user_id == user.id,
            AvailabilityOverride.date >= today,
        )
    ).all()
    overrides = {row.date: row.minutes for row in override_rows}

    result = build_schedule(
        topics=topic_inputs,
        weekday_minutes=weekday_minutes,
        overrides=overrides,
        start_date=today,
        minutes_done_today=minutes_done_today,
    )

    for pt in result.tasks:
        db.add(
            Task(
                user_id=user.id,
                subject_id=pt.subject_id,
                topic_id=pt.topic_id,
                date=pt.date,
                kind=pt.kind,
                minutes=pt.minutes,
                xp_value=pt.xp_value,
                status="pending",
            )
        )

    db.commit()
    return result
