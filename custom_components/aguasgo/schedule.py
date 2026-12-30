"""When to ask for new readings (no Home Assistant imports).

Each company publishes the hours in batches, usually one a day and always at a
similar time, which differs between towns. The integration learns that time and
only asks around it, instead of asking all day long.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from aguasgo.const import LOCAL_TZ

LEARNING_INTERVAL: Final = timedelta(hours=2)
"""Time between checks until the publication time is known."""
RETRY_INTERVAL: Final = timedelta(minutes=30)
"""Time between checks while the batch of the day is expected."""
RETRY_FOR: Final = timedelta(hours=3)
"""How long the batch is expected before checking less often."""
LATE_INTERVAL: Final = timedelta(hours=2)
OUTAGE_AFTER: Final = timedelta(days=2)
OUTAGE_INTERVAL: Final = timedelta(hours=6)

_DAYS_TO_LEARN = 3
_KEPT = 5
_ON_TIME = timedelta(minutes=10)
_DAY_MINUTES = 24 * 60


def _minute(moment: datetime) -> int:
    local = moment.astimezone(LOCAL_TZ)
    return local.hour * 60 + local.minute


@dataclass(slots=True)
class PublicationSchedule:
    """Learned publication time and the next check."""

    seen: list[datetime] = field(default_factory=list)
    """Latest checks that found new hours soon after they were published."""
    last_new: datetime | None = None
    last_check: datetime | None = None
    due: datetime | None = None
    """When the next check was planned."""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PublicationSchedule:
        """Build a schedule from ``to_dict`` output."""

        def moment(key: str) -> datetime | None:
            return datetime.fromisoformat(value) if (value := data.get(key)) else None

        return cls(
            seen=[datetime.fromisoformat(value) for value in data.get("seen", [])],
            last_new=moment("last_new"),
            last_check=moment("last_check"),
            due=moment("due"),
        )

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable representation."""

        def text(value: datetime | None) -> str | None:
            return value.isoformat() if value else None

        return {
            "seen": [value.isoformat() for value in self.seen],
            "last_new": text(self.last_new),
            "last_check": text(self.last_check),
            "due": text(self.due),
        }

    @property
    def first_check_minute(self) -> int | None:
        """Minute of the local day of the first check, once learned.

        It is a bit before the earliest of the latest batches. So the first check
        of the day usually finds nothing and the second one does, and the time
        moves on its own if the company changes it.
        """
        days = Counter(value.astimezone(LOCAL_TZ).date() for value in self.seen)
        if len(days) < _DAYS_TO_LEARN or max(days.values()) > 1:
            return None  # still learning, or several batches a day
        reference = _minute(self.seen[-1])
        half = _DAY_MINUTES // 2
        earliest = min(
            (_minute(value) - reference + half) % _DAY_MINUTES - half for value in self.seen
        )
        margin = int(RETRY_INTERVAL.total_seconds()) // 60
        return (reference + earliest - margin) % _DAY_MINUTES

    def record(self, now: datetime, *, found_new: bool) -> None:
        """Take note of the result of a check."""
        if found_new:
            # After a long time without checks (Home Assistant was off), the hours may
            # have been published long ago: that says nothing about the usual time.
            soon = self.last_check is not None and now - self.last_check <= (
                LEARNING_INTERVAL + _ON_TIME
            )
            planned = self.due is not None and abs(now - self.due) <= _ON_TIME
            if soon or planned:
                self.seen = [*self.seen, now][-_KEPT:]
            self.last_new = now
        self.last_check = now
        self.due = self._next_check(now)

    def _next_check(self, now: datetime) -> datetime:
        if (minute := self.first_check_minute) is None:
            return now + LEARNING_INTERVAL
        local = now.astimezone(LOCAL_TZ)

        def expected(days: int) -> datetime:
            day = local.date() + timedelta(days=days)
            return datetime(
                day.year, day.month, day.day, minute // 60, minute % 60, tzinfo=LOCAL_TZ
            ).astimezone(UTC)

        current, following = expected(0), expected(1)
        if current > now:
            current, following = expected(-1), current
        if self.last_new is not None and self.last_new >= current:
            return following
        if now - current < RETRY_FOR:
            return now + RETRY_INTERVAL
        outage = self.last_new is None or now - self.last_new > OUTAGE_AFTER
        return min(now + (OUTAGE_INTERVAL if outage else LATE_INTERVAL), following)
