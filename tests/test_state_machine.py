"""Tests for the meeting session state machine."""

import pytest

from app.core.state_machine import InvalidTransitionError, transition_session
from app.database.models import MeetingSession, SessionStatus


def test_valid_lifecycle_transitions():
    session = MeetingSession(
        title="Test",
        meeting_url="https://meet.google.com/abc-defg-hij",
        status=SessionStatus.CREATED.value,
    )
    transition_session(session, SessionStatus.JOINING)
    assert session.status == SessionStatus.JOINING.value

    transition_session(session, SessionStatus.WAITING)
    transition_session(session, SessionStatus.RECORDING)
    assert session.started_at is not None

    transition_session(session, SessionStatus.FINALIZING)
    assert session.ended_at is not None

    transition_session(session, SessionStatus.QUEUED)
    transition_session(session, SessionStatus.PROCESSING)
    transition_session(session, SessionStatus.COMPLETED)
    assert session.status == SessionStatus.COMPLETED.value


def test_invalid_transition_raises():
    session = MeetingSession(
        title="Test",
        meeting_url="https://meet.google.com/abc-defg-hij",
        status=SessionStatus.CREATED.value,
    )
    with pytest.raises(InvalidTransitionError):
        transition_session(session, SessionStatus.COMPLETED)
