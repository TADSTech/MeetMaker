"""Session event logging helpers."""

from sqlalchemy.orm import Session

from app.database.models import SessionEvent


def record_event(
    db: Session,
    session_id: str,
    event_type: str,
    message: str,
    severity: str = "info",
    context: str | None = None,
    notified: bool = False,
) -> SessionEvent:
    """Persist a SessionEvent to the database."""
    event = SessionEvent(
        session_id=session_id,
        event_type=event_type,
        severity=severity,
        message=message,
        context=context,
        notified=notified,
    )
    db.add(event)
    db.commit()
    db.refresh(event)
    return event
