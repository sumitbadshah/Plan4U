from dataclasses import dataclass, field
from datetime import date, timedelta


@dataclass(frozen=True)
class TopicInput:
    id: int
    subject_id: int
    title: str
    position: int
    estimated_minutes: int
    difficulty: int
    priority: int
    prerequisite_ids: tuple[int, ...] = ()
    exam_date: date | None = None
    completed_learn_minutes: int = 0


@dataclass
class PlannedTask:
    subject_id: int
    topic_id: int
    date: date
    kind: str  # "learn" | "review"
    minutes: int
    xp_value: int = 0


@dataclass
class PlanResult:
    tasks: list[PlannedTask] = field(default_factory=list)
    shortfall_minutes: int = 0
    unscheduled_topics: list[TopicInput] = field(default_factory=list)


def _topological_order(topics: list[TopicInput]) -> list[TopicInput]:
    by_id = {t.id: t for t in topics}
    in_degree: dict[int, int] = {t.id: 0 for t in topics}
    dependents: dict[int, list[int]] = {t.id: [] for t in topics}

    for t in topics:
        for req_id in t.prerequisite_ids:
            if req_id in by_id and req_id != t.id:
                in_degree[t.id] += 1
                dependents[req_id].append(t.id)

    def sort_key(t: TopicInput) -> tuple[date, int, int]:
        return (t.exam_date or date.max, t.position, t.id)

    ready = sorted([t for t in topics if in_degree[t.id] == 0], key=sort_key)
    ordered: list[TopicInput] = []
    while ready:
        current = ready.pop(0)
        ordered.append(current)
        for dep_id in dependents[current.id]:
            in_degree[dep_id] -= 1
            if in_degree[dep_id] == 0:
                ready.append(by_id[dep_id])
        ready.sort(key=sort_key)

    # Fallback in case of any cycle
    if len(ordered) < len(topics):
        seen = {t.id for t in ordered}
        for t in sorted(topics, key=sort_key):
            if t.id not in seen:
                ordered.append(t)
    return ordered


def _split_learn_chunks(remaining_minutes: int) -> list[int]:
    if remaining_minutes <= 0:
        return []
    chunks: list[int] = []
    rem = remaining_minutes
    while rem > 0:
        if rem <= 45:
            chunks.append(rem)
            break
        if rem <= 60:
            # Split evenly into two valid 15-45 min chunks
            first = rem // 2
            chunks.append(first)
            chunks.append(rem - first)
            break
        chunks.append(30)
        rem -= 30
    return chunks


def _assign_day_xp(tasks: list[PlannedTask]) -> None:
    by_day: dict[date, list[PlannedTask]] = {}
    for t in tasks:
        by_day.setdefault(t.date, []).append(t)

    for day_tasks in by_day.values():
        total_min = sum(t.minutes for t in day_tasks)
        if total_min <= 0:
            continue
        pool = min(100, round(total_min * 100 / 30))
        assigned = 0
        for idx, t in enumerate(day_tasks):
            if idx == len(day_tasks) - 1:
                t.xp_value = max(0, pool - assigned)
            else:
                share = round(pool * t.minutes / total_min)
                t.xp_value = share
                assigned += share


def build_schedule(
    topics: list[TopicInput],
    weekday_minutes: dict[int, int],
    overrides: dict[date, int] | None = None,
    start_date: date | None = None,
    minutes_done_today: int = 0,
    max_days: int = 365,
) -> PlanResult:
    if not topics:
        return PlanResult()

    start = start_date or date.today()
    ovr = overrides or {}
    ordered_topics = _topological_order(topics)

    exam_dates = [t.exam_date for t in ordered_topics if t.exam_date is not None]
    latest_exam = max(exam_dates) if exam_dates else None
    horizon_days = (latest_exam - start).days + 1 if latest_exam else max_days
    horizon_days = max(0, min(horizon_days, max_days))

    # Build queue of learn chunks per topic
    topic_chunks: dict[int, list[int]] = {}
    for t in ordered_topics:
        rem = max(0, t.estimated_minutes - t.completed_learn_minutes)
        topic_chunks[t.id] = _split_learn_chunks(rem)

    # Pending reviews: list of (due_date, subject_id, topic_id, minutes, exam_date)
    pending_reviews: list[tuple[date, int, int, int, date | None]] = []
    # Track topics whose prerequisites are not yet finished
    topic_finished_day: dict[int, date] = {}
    for t in ordered_topics:
        if not topic_chunks[t.id]:
            topic_finished_day[t.id] = start - timedelta(days=1)

    scheduled: list[PlannedTask] = []

    for offset in range(horizon_days):
        day = start + timedelta(days=offset)
        day_cap = ovr.get(day, weekday_minutes.get(day.weekday(), 0))
        if offset == 0:
            day_cap = max(0, day_cap - minutes_done_today)
        if day_cap <= 0:
            continue

        remaining_cap = day_cap

        # 1. Due reviews first (if not past exam date)
        still_pending_reviews: list[tuple[date, int, int, int, date | None]] = []
        for due_d, subj_id, top_id, rev_min, ex_date in pending_reviews:
            if ex_date is not None and day > ex_date:
                continue
            if due_d <= day and remaining_cap >= rev_min:
                scheduled.append(
                    PlannedTask(
                        subject_id=subj_id,
                        topic_id=top_id,
                        date=day,
                        kind="review",
                        minutes=rev_min,
                    )
                )
                remaining_cap -= rev_min
            else:
                still_pending_reviews.append((due_d, subj_id, top_id, rev_min, ex_date))
        pending_reviews = still_pending_reviews

        # 2. New learn work
        while remaining_cap >= 10:
            picked: TopicInput | None = None
            for t in ordered_topics:
                if not topic_chunks[t.id]:
                    continue
                if t.exam_date is not None and day > t.exam_date:
                    continue
                # Prerequisites must be finished before this topic starts (or on an earlier chunk)
                if any(req_id not in topic_finished_day for req_id in t.prerequisite_ids):
                    continue
                picked = t
                break

            if picked is None:
                break

            next_chunk = topic_chunks[picked.id][0]
            if next_chunk <= remaining_cap:
                topic_chunks[picked.id].pop(0)
                alloc = next_chunk
            elif remaining_cap >= 15:
                # Split chunk to fit remaining_cap (at least 15m)
                alloc = remaining_cap
                topic_chunks[picked.id][0] = next_chunk - alloc
            else:
                break

            scheduled.append(
                PlannedTask(
                    subject_id=picked.subject_id,
                    topic_id=picked.id,
                    date=day,
                    kind="learn",
                    minutes=alloc,
                )
            )
            remaining_cap -= alloc

            if not topic_chunks[picked.id]:
                topic_finished_day[picked.id] = day
                for gap, pct in ((1, 0.25), (4, 0.15), (10, 0.10)):
                    rev_min = max(10, round(picked.estimated_minutes * pct))
                    pending_reviews.append(
                        (day + timedelta(days=gap), picked.subject_id, picked.id, rev_min, picked.exam_date)
                    )

        # Stop early if no exam date and all learn + reviews are done
        if latest_exam is None and not any(topic_chunks.values()) and not pending_reviews:
            break

    _assign_day_xp(scheduled)

    unscheduled: list[TopicInput] = []
    shortfall = 0
    for t in ordered_topics:
        rem_chunks = topic_chunks[t.id]
        if rem_chunks:
            unscheduled.append(t)
            shortfall += sum(rem_chunks)

    return PlanResult(
        tasks=scheduled,
        shortfall_minutes=shortfall,
        unscheduled_topics=unscheduled,
    )
