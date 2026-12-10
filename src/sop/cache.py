"""Power-loss-safe snapshot cache."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from sop.files import write_private_json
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
        try:
            self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            write_private_json(self.path, snapshot.to_public_json())
        except OSError as error:
            raise CacheError(
                f"Could not write snapshot cache {self.path}: {error}"
            ) from error

    @staticmethod
    def is_fresh(
        snapshot: StatsSnapshot, *, max_age: float, now: datetime | None = None
    ) -> bool:
        """Whether a snapshot is young enough and its site's day has not
        ended: at 00:10, one fetched at 23:50 holds the day before."""

        current = now or datetime.now(UTC)
        age = (current - snapshot.fetched_at).total_seconds()
        return 0 <= age <= max_age and current < snapshot.day_ends_at

    @staticmethod
    def seconds_fresh(
        snapshot: StatsSnapshot, *, max_age: float, now: datetime | None = None
    ) -> float:
        """Seconds until `is_fresh` turns false, or zero once it has."""

        current = now or datetime.now(UTC)
        if not SnapshotCache.is_fresh(snapshot, max_age=max_age, now=current):
            return 0
        age = (current - snapshot.fetched_at).total_seconds()
        return min(max_age - age, (snapshot.day_ends_at - current).total_seconds())
