"""Publish public match schedules and keep the last verified copy available."""
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from http.client import HTTPException
import json
from pathlib import Path
from threading import Lock
from time import monotonic
from urllib.request import urlopen

from stadium_fixtures import Fixture, Schedule, ScheduleCache, SOURCES


PUBLISHED_URL = "https://raw.githubusercontent.com/roumpakisn-sys/VorasC/stadium-calendar/stadium-calendar.json"
READ_INTERVAL = 5 * 60
PUBLISH_HEARTBEAT = timedelta(hours=6)
STALE_AFTER = timedelta(hours=8)


@dataclass(frozen=True)
class CalendarEntry:
    schedule: Schedule
    updated_at: datetime


def decode_calendar(body):
    payload = json.loads(body)
    if payload["version"] != 1:
        raise ValueError("Unsupported stadium calendar format.")
    entries = {}
    for kind, entry in payload["competitions"].items():
        if kind not in SOURCES:
            continue
        fixtures = tuple(
            Fixture(date.fromisoformat(item["date"]) if item["date"] else None,
                    item["kickoff"], item["opponent"], item["round"])
            for item in entry["fixtures"]
        )
        schedule = Schedule(entry["season"], fixtures, entry["from_backup"])
        updated_at = datetime.fromisoformat(entry["updated_at"])
        if updated_at.tzinfo is None:
            raise ValueError("The stadium calendar timestamp lacks a timezone.")
        entries[kind] = CalendarEntry(schedule, updated_at)
    return entries


def encode_calendar(entries):
    payload = {
        "version": 1,
        "competitions": {
            kind: {**asdict(entry.schedule), "updated_at": entry.updated_at}
            for kind, entry in entries.items()
        },
    }
    return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True,
                      default=lambda value: value.isoformat()) + "\n"


def _keep_verified(previous, new):
    return previous and not previous.from_backup and new.from_backup and previous.season >= new.season


def publish_calendar(path):
    """Update each competition independently when the official data has changed."""
    previous = decode_calendar(path.read_bytes()) if path.exists() else {}
    schedules, failed = ScheduleCache().get()
    for kind in failed:
        print(f"Source temporarily incomplete: {kind}")
    entries = dict(previous)
    for kind, schedule in schedules.items():
        existing = previous.get(kind)
        now = datetime.now(timezone.utc)
        if existing and (_keep_verified(existing.schedule, schedule)
                         or (schedule == existing.schedule and now - existing.updated_at < PUBLISH_HEARTBEAT)):
            continue
        entries[kind] = CalendarEntry(schedule, now)
    if entries != previous:
        path.write_text(encode_calendar(entries), encoding="utf-8")
    print(f"Competitions in published calendar: {len(entries)}")


def _read_published():
    with urlopen(PUBLISHED_URL, timeout=4) as response:
        body = response.read(256_001)
    if len(body) > 256_000:
        raise ValueError("The published stadium calendar exceeds its size limit.")
    return decode_calendar(body)


class CalendarFeed:
    """Share published schedules across sessions, with live refresh on request."""

    def __init__(self):
        self._lock = Lock()
        self._live = ScheduleCache()
        self._published = {}
        self._manual = {}
        self._next_read = 0

    def get(self, *, refresh=False):
        with self._lock:
            if monotonic() >= self._next_read:
                try:
                    self._published.update(_read_published())
                except (OSError, HTTPException, ValueError, LookupError, TypeError):
                    pass
                self._next_read = monotonic() + READ_INTERVAL

            entries = dict(self._published)
            for kind, manual in self._manual.items():
                current = entries.get(kind)
                if current is None or manual.updated_at > current.updated_at or _keep_verified(
                    manual.schedule, current.schedule,
                ):
                    entries[kind] = manual

            schedules = {kind: entry.schedule for kind, entry in entries.items()}
            now = datetime.now(timezone.utc)
            needs_live = {kind for kind in SOURCES if kind not in entries
                          or now - entries[kind].updated_at >= STALE_AFTER}
            failed = ()
            if refresh or needs_live:
                live, failed = self._live.get(refresh=refresh)
                for kind, schedule in live.items():
                    existing = schedules.get(kind)
                    if _keep_verified(existing, schedule):
                        continue
                    if existing is None or ((refresh or kind in needs_live) and kind not in failed):
                        schedules[kind] = schedule
                    if refresh and kind not in failed:
                        self._manual[kind] = CalendarEntry(schedule, datetime.now(timezone.utc))
            unavailable = tuple(kind for kind in SOURCES
                                if ((refresh or kind in needs_live) and kind in failed)
                                or kind not in schedules or schedules[kind].from_backup)
            return schedules, unavailable


if __name__ == "__main__":
    import sys

    publish_calendar(Path(sys.argv[1]))
