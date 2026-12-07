"""Power-loss-safe snapshot cache."""

from __future__ import annotations

import json
import os
import tempfile
from datetime import UTC, datetime, time, timedelta, tzinfo
from pathlib import Path

from sop.models import SnapshotFormatError, StatsSnapshot, snapshot_from_public_json


class CacheError(RuntimeError):
    """The snapshot cache could not be read or written."""


class SnapshotCache:
    """One snapshot file per source, so two sources never share an answer."""

    def __init__(self, directory: Path, *, key: str) -> None:
        self.directory = directory
        self.path = directory / f"snapshot-{key}.json"

    def load(self) -> StatsSnapshot | None:
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise CacheError(
                f"Could not read snapshot cache {self.path}: {error}"
            ) from error
        try:
            return snapshot_from_public_json(payload)
        except SnapshotFormatError as error:
            raise CacheError(
                f"Snapshot cache {self.path} is not a valid snapshot: {error}"
            ) from error

    def save(self, snapshot: StatsSnapshot) -> None:
        temporary_name: str | None = None
        try:
            self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self.directory,
                prefix=".snapshot-",
                suffix=".json",
                delete=False,
            ) as temporary:
                temporary_name = temporary.name
                json.dump(snapshot.to_public_json(), temporary, indent=2)
                temporary.write("\n")
                temporary.flush()
                os.fsync(temporary.fileno())
            os.replace(temporary_name, self.path)
        except OSError as error:
            raise CacheError(
                f"Could not write snapshot cache {self.path}: {error}"
            ) from error
        finally:
            if temporary_name and os.path.exists(temporary_name):
                os.unlink(temporary_name)

    @staticmethod
    def is_fresh(
        snapshot: StatsSnapshot,
        *,
        max_age: float,
        timezone: tzinfo,
        now: datetime | None = None,
    ) -> bool:
        """Whether a cached snapshot may still be shown as today's numbers.

        It must be young enough and fetched on the site's current day. A
        snapshot fetched at 23:50 holds the day that just ended; ten minutes
        later it would be drawn under TODAY.
        """

        current = (now or datetime.now(UTC)).astimezone(UTC)
        fetched = snapshot.fetched_at.astimezone(UTC)
        age = (current - fetched).total_seconds()
        same_day = (
            current.astimezone(timezone).date() == fetched.astimezone(timezone).date()
        )
        return 0 <= age <= max_age and same_day

    @staticmethod
    def seconds_fresh(
        snapshot: StatsSnapshot,
        *,
        max_age: float,
        timezone: tzinfo,
        now: datetime | None = None,
    ) -> float:
        """How much longer a snapshot may be shown as today's numbers.

        Zero once `is_fresh` says no; otherwise whichever comes first, the end
        of `max_age` or the site's midnight.
        """

        current = (now or datetime.now(UTC)).astimezone(UTC)
        if not SnapshotCache.is_fresh(
            snapshot, max_age=max_age, timezone=timezone, now=current
        ):
            return 0
        age = (current - snapshot.fetched_at.astimezone(UTC)).total_seconds()
        tomorrow = current.astimezone(timezone).date() + timedelta(days=1)
        midnight = datetime.combine(tomorrow, time(), tzinfo=timezone)
        return min(max_age - age, (midnight - current).total_seconds())
