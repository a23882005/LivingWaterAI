"""Resolve forward SPY closes by exchange session, not by the next available quote."""
from datetime import date, timedelta
import math

from scripts.monthly_research.refresh_v70_quarterly import first_session


def session_calendar(days):
    import exchange_calendars as xc
    return xc.get_calendar("XNYS", start=min(days) - timedelta(days=10),
                           end=max(days) + timedelta(days=15))


def forward_closes(quarterly, closes, as_of):
    """Date-only snapshots are dated in New York; only earlier sessions are due.

    An official close for a session is due the following New York calendar day.
    A report stamped on the session date cannot distinguish pre- from post-close.
    Once due, only that exact session's close is permitted.
    """
    targets = [date.fromisoformat(r["三個月目標日"]) for r in quarterly]
    calendar = session_calendar(targets)
    values = []
    for row, target in zip(quarterly, targets):
        session = first_session(calendar, target)
        legacy = row.get("後三個月取價交易日")
        if legacy and date.fromisoformat(legacy) != session:
            raise ValueError(f"Published target calendar disagrees for {target}: expected {session}")
        if session >= as_of:
            values.append(math.nan)
        elif session not in closes:
            raise ValueError(f"Missing licensed SPY close for required trading session {session}")
        else:
            values.append(closes[session])
    return values
