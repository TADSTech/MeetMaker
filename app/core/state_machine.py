"""Session lifecycle state machine and transition validation."""

from app.database.models import MeetingSession, SessionStatus, utcnow


class InvalidTransitionError(ValueError):
    """Raised when an invalid session state transition is attempted."""


VALID_TRANSITIONS: dict[SessionStatus, set[SessionStatus]] = {
    SessionStatus.CREATED: {
        SessionStatus.JOINING,
        SessionStatus.QUEUED,  # Allowed when uploading a pre-recorded file directly
        SessionStatus.JOIN_FAILED,
        SessionStatus.CANCELLED,
    },
    SessionStatus.JOINING: {
        SessionStatus.WAITING,
        SessionStatus.RECORDING,
        SessionStatus.JOIN_FAILED,
        SessionStatus.CANCELLED,
    },
    SessionStatus.WAITING: {
        SessionStatus.RECORDING,
        SessionStatus.JOIN_FAILED,
        SessionStatus.CANCELLED,
    },
    SessionStatus.RECORDING: {
        SessionStatus.FINALIZING,
        SessionStatus.RECORDING_FAILED,
        SessionStatus.CANCELLED,
    },
    SessionStatus.FINALIZING: {
        SessionStatus.QUEUED,
        SessionStatus.RECORDING_FAILED,
        SessionStatus.CANCELLED,
    },
    SessionStatus.QUEUED: {
        SessionStatus.PROCESSING,
        SessionStatus.PROCESSING_FAILED,
        SessionStatus.CANCELLED,
    },
    SessionStatus.PROCESSING: {
        SessionStatus.COMPLETED,
        SessionStatus.PROCESSING_FAILED,
    },
    SessionStatus.PROCESSING_FAILED: {
        SessionStatus.QUEUED,  # Manual/automatic retry
    },
    SessionStatus.JOIN_FAILED: set(),
    SessionStatus.RECORDING_FAILED: set(),
    SessionStatus.COMPLETED: set(),
    SessionStatus.CANCELLED: set(),
}

ACTIVE_MEETING_STATUSES: set[str] = {
    SessionStatus.CREATED.value,
    SessionStatus.JOINING.value,
    SessionStatus.WAITING.value,
    SessionStatus.RECORDING.value,
    SessionStatus.FINALIZING.value,
}


def transition_session(
    session: MeetingSession,
    target_status: SessionStatus,
    error_message: str | None = None,
) -> MeetingSession:
    """Validate and apply a state transition on a MeetingSession."""
    current = SessionStatus(session.status)
    allowed = VALID_TRANSITIONS.get(current, set())
    if target_status not in allowed:
        raise InvalidTransitionError(
            f"Cannot transition session {session.id} from {current.value} to {target_status.value}"
        )

    session.status = target_status.value
    session.updated_at = utcnow()
    if error_message is not None:
        session.error_message = error_message

    if target_status == SessionStatus.RECORDING and session.started_at is None:
        session.started_at = utcnow()
    if target_status in {
        SessionStatus.FINALIZING,
        SessionStatus.COMPLETED,
        SessionStatus.JOIN_FAILED,
        SessionStatus.RECORDING_FAILED,
        SessionStatus.CANCELLED,
    } and session.ended_at is None:
        session.ended_at = utcnow()

    return session
