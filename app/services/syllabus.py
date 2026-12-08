import io
from datetime import UTC, datetime, timedelta

from pypdf import PdfReader
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.tables import ExtractionJob, Subject, Topic, TopicPrerequisite
from app.schemas.syllabus import SyllabusSchema
from app.services import ai_client

MAX_FILE_BYTES = 10 * 1024 * 1024  # 10 MB
MAX_PDF_PAGES = 30
MAX_DAILY_EXTRACTIONS = 5


class SyllabusValidationError(Exception):
    """Raised when an uploaded file or pasted text fails validation."""


def detect_mime_type(file_bytes: bytes) -> str | None:
    if file_bytes.startswith(b"%PDF-"):
        return "application/pdf"
    if file_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if file_bytes.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    return None


def validate_upload(file_bytes: bytes | None, pasted_text: str | None) -> tuple[str | None, bytes | None, str | None]:
    clean_text = pasted_text.strip() if pasted_text else None
    if file_bytes:
        if len(file_bytes) > MAX_FILE_BYTES:
            raise SyllabusValidationError("File is too large. Maximum size is 10 MB.")
        mime = detect_mime_type(file_bytes)
        if mime is None:
            raise SyllabusValidationError("Unsupported file type. Please upload a PDF, PNG, or JPEG.")
        if mime == "application/pdf":
            try:
                reader = PdfReader(io.BytesIO(file_bytes))
                if len(reader.pages) > MAX_PDF_PAGES:
                    raise SyllabusValidationError("PDF has too many pages. Maximum is 30 pages.")
            except SyllabusValidationError:
                raise
            except Exception as exc:
                raise SyllabusValidationError("Could not read PDF file. It may be corrupted.") from exc
        return clean_text, file_bytes, mime

    if not clean_text:
        raise SyllabusValidationError("Please upload a syllabus file or paste syllabus text.")
    if len(clean_text) > 100_000:
        raise SyllabusValidationError("Pasted text is too long.")
    return clean_text, None, None


def count_todays_extractions(db: Session, user_id: int) -> int:
    since = datetime.now(UTC).replace(tzinfo=None) - timedelta(days=1)
    stmt = (
        select(func.count(ExtractionJob.id))
        .join(Subject, ExtractionJob.subject_id == Subject.id)
        .where(Subject.user_id == user_id, ExtractionJob.created_at >= since)
    )
    return int(db.scalar(stmt) or 0)


def _has_cycle(node: int, adj: dict[int, list[int]], visited: set[int], stack: set[int]) -> bool:
    visited.add(node)
    stack.add(node)
    for nxt in adj.get(node, []):
        if nxt not in visited:
            if _has_cycle(nxt, adj, visited, stack):
                return True
        elif nxt in stack:
            return True
    stack.remove(node)
    return False


def save_extracted_syllabus(
    db: Session, subject: Subject, extracted: SyllabusSchema
) -> None:
    subject.name = extracted.subject_name[:200]
    title_to_topic: dict[str, Topic] = {}
    created_topics: list[Topic] = []

    for idx, item in enumerate(extracted.topics):
        topic = Topic(
            subject_id=subject.id,
            unit=item.unit[:200],
            title=item.title[:255],
            position=idx,
            estimated_minutes=item.estimated_minutes,
            difficulty=item.difficulty,
            priority=item.priority,
            known=False,
        )
        db.add(topic)
        created_topics.append(topic)
        title_to_topic[item.title.strip().lower()] = topic

    db.flush()

    # Add prerequisites while removing unknown titles, self-links, and cycles
    adj: dict[int, list[int]] = {t.id: [] for t in created_topics}
    for item, topic in zip(extracted.topics, created_topics, strict=True):
        for req_title in item.prerequisite_titles:
            req_topic = title_to_topic.get(req_title.strip().lower())
            if req_topic is None or req_topic.id == topic.id:
                continue
            if req_topic.id in adj[topic.id]:
                continue
            adj[topic.id].append(req_topic.id)
            if _has_cycle(topic.id, adj, set(), set()):
                adj[topic.id].pop()
            else:
                db.add(TopicPrerequisite(topic_id=topic.id, requires_topic_id=req_topic.id))


def run_extraction_job(
    db: Session,
    job_id: int,
    text: str | None,
    file_bytes: bytes | None,
    mime_type: str | None,
) -> None:
    job = db.get(ExtractionJob, job_id)
    if job is None:
        return
    subject = db.get(Subject, job.subject_id)
    if subject is None:
        return

    job.status = "running"
    db.commit()

    try:
        extracted = ai_client.extract_syllabus(
            text=text, file_bytes=file_bytes, mime_type=mime_type
        )
        if not extracted.topics:
            job.status = "failed"
            job.error = "This doesn't look like a syllabus. Please upload a valid syllabus or enter topics manually."
            db.commit()
            return

        save_extracted_syllabus(db, subject, extracted)
        job.status = "done"
        job.error = None
        db.commit()
    except ai_client.AIExtractionError as exc:
        job.status = "failed"
        job.error = str(exc)
        db.commit()
    except Exception:  # noqa: BLE001
        job.status = "failed"
        job.error = "An unexpected error occurred during extraction. Please retry or enter topics manually."
        db.commit()
