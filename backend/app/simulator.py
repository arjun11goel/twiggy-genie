"""Order lifecycle simulator.

Status is a function of the time since placement, not a background job. A restart or an
idle host cannot lose or stall an order, and every reader sees the same status.
"""

from datetime import datetime, timedelta

from .config import get_settings
from .db import as_utc, utcnow

STAGES = ("PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED")
CANCELLABLE = {"PLACED", "ACCEPTED"}


def _offsets() -> dict[str, int]:
    s = get_settings()
    return {
        "PLACED": 0,
        "ACCEPTED": s.sim_accepted_after,
        "PREPARING": s.sim_preparing_after,
        "OUT_FOR_DELIVERY": s.sim_out_for_delivery_after,
        "DELIVERED": s.sim_delivered_after,
    }


def timeline(placed_at: datetime, cancelled_at: datetime | None = None, now: datetime | None = None):
    """States reached so far, as (status, reached_at) pairs."""
    now = now or utcnow()
    placed = as_utc(placed_at)
    end = min(now, as_utc(cancelled_at)) if cancelled_at else now
    reached = [(s, placed + timedelta(seconds=o)) for s, o in _offsets().items()]
    history = [(s, at) for s, at in reached if s == "PLACED" or at <= end]
    if cancelled_at:
        history.append(("CANCELLED", as_utc(cancelled_at)))
    return history


def current_status(placed_at: datetime, cancelled_at: datetime | None = None, now: datetime | None = None) -> str:
    return timeline(placed_at, cancelled_at, now)[-1][0]
