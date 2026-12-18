"""Publish public match schedules and keep the last verified copy available."""
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from http.client import HTTPException
import json
from pathlib import Path
from threading import Lock
from time import monotonic
from urllib.request import urlopen

from stadium_fixtures import (
    Fixture, Schedule, ScheduleCache, SOURCES, retain_verified, deduplicate_fixtures,
    is_current_schedule,
)


PUBLISHED_URL = "https://raw.githubusercontent.com/roumpakisn-sys/VorasC/stadium-calendar/stadium-calendar.json"
READ_INTERVAL = 5 * 60
PUBLISH_HEARTBEAT = timedelta(minutes=30)
STALE_AFTER = timedelta(minutes=45)
CALENDAR_VERSION = 2
# Cache-resource key, independent of the public JSON format. Bump when the
# in-memory schedule model or its verification rules change.
CALENDAR_CACHE_VERSION = 2


@dataclass(frozen=True)
class CalendarEntry:
    schedule: Schedule
    updated_at: datetime


def _decode_fixture(item):
    return Fixture(date.fromisoformat(item["date"]) if item["date"] else None,
                   item["kickoff"], item["opponent"], item["round"],
                   tuple(item.get("conflicting_times", ())),
                   tuple(date.fromisoformat(day) for day in item.get("conflicting_dates", ())),
                   item.get("snapshot", False),
                   tuple(item.get("other_reported_times", ())),
                   tuple(date.fromisoformat(day) for day in item.get("other_reported_dates", ())))


def decode_calendar(body):
    payload = json.loads(body)
    if payload["version"] not in (1, CALENDAR_VERSION):
        raise ValueError("Unsupported stadium calendar format.")
    entries = {}
    for kind, entry in payload["competitions"].items():
        if kind not in SOURCES:
            continue
        # The old league format did not prove Aris was the home team. Do not
        # resurrect those rows on an outage or before the first strict refresh.
        if payload["version"] == 1 and kind == "Πρωτάθλημα":
            continue
        fixtures = deduplicate_fixtures(_decode_fixture(item) for item in entry["fixtures"])
        schedule = Schedule(entry["season"], fixtures, entry["from_backup"],
                            entry.get("club_only", False),
                            tuple(_decode_fixture(item) for item in entry.get("excluded", ())))
        updated_at = datetime.fromisoformat(entry["updated_at"])
        if updated_at.tzinfo is None:
            raise ValueError("The stadium calendar timestamp lacks a timezone.")
        entries[kind] = CalendarEntry(schedule, updated_at)
    return entries


def encode_calendar(entries):
    payload = {
        "version": CALENDAR_VERSION,
        "competitions": {
            kind: {**asdict(entry.schedule), "updated_at": entry.updated_at}
            for kind, entry in entries.items()
        },
    }
    return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True,
                      default=lambda value: value.isoformat()) + "\n"




def publish_calendar(path):
    """Update each competition independently when the official data has changed."""
    old_body = path.read_bytes() if path.exists() else None
    previous = decode_calendar(old_body) if old_body else {}
    needs_upgrade = old_body is not None and json.loads(old_body)["version"] != CALENDAR_VERSION
    schedules, failed = ScheduleCache().get()
    for kind in failed:
        print(f"Source temporarily incomplete: {kind}")
    entries = dict(previous)
    for kind, schedule in schedules.items():
        existing = previous.get(kind)
        now = datetime.now(timezone.utc)
        merged = retain_verified(existing.schedule if existing else None, schedule)
        if existing and merged == existing.schedule and (kind in failed or
                now - existing.updated_at < PUBLISH_HEARTBEAT):
            continue
        entries[kind] = CalendarEntry(merged, now)
    if entries != previous or needs_upgrade:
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
            # Never merge old in-memory cards under newer verification rules.
            # Incompatible entries are temporary cache only, not saved matches.
            for cache in (self._published, self._manual):
                outdated = [kind for kind, entry in cache.items()
                            if not is_current_schedule(entry.schedule)]
                for kind in outdated:
                    del cache[kind]
                if outdated:
                    self._next_read = 0
            if monotonic() >= self._next_read:
                try:
                    self._published.update({
                        kind: entry for kind, entry in _read_published().items()
                        if is_current_schedule(entry.schedule)
                    })
                except (OSError, HTTPException, ValueError, LookupError, TypeError):
                    pass
                self._next_read = monotonic() + READ_INTERVAL

            entries = dict(self._published)
            for kind, manual in self._manual.items():
                current = entries.get(kind)
                if current is None:
                    entries[kind] = manual
                elif manual.updated_at > current.updated_at:
                    entries[kind] = CalendarEntry(retain_verified(current.schedule, manual.schedule),
                                                  manual.updated_at)
                elif current.schedule.from_backup:
                    entries[kind] = CalendarEntry(retain_verified(manual.schedule, current.schedule),
                                                  current.updated_at)

            schedules = {kind: entry.schedule for kind, entry in entries.items()}
            now = datetime.now(timezone.utc)
            needs_live = {kind for kind in SOURCES if kind not in entries
                          or now - entries[kind].updated_at >= STALE_AFTER}
            failed = ()
            if refresh or needs_live:
                live, failed = self._live.get(refresh=refresh)
                failed = set(failed)
                for kind, schedule in live.items():
                    if not is_current_schedule(schedule):
                        failed.add(kind)
                        continue
                    existing = schedules.get(kind)
                    if existing is None or (refresh or kind in needs_live):
                        # A failed live read may return an older in-process cache.
                        # Never let that overwrite a newer published schedule.
                        if existing is not None and kind in failed and not schedule.club_only:
                            continue
                        merged = retain_verified(existing, schedule)
                        schedules[kind] = merged
                        if kind not in failed or (schedule.club_only and merged != existing):
                            self._manual[kind] = CalendarEntry(merged, datetime.now(timezone.utc))
            unavailable = tuple(kind for kind in SOURCES
                                if ((refresh or kind in needs_live) and kind in failed)
                                or kind not in schedules or schedules[kind].from_backup)
            return schedules, unavailable


if __name__ == "__main__":
    import sys

    publish_calendar(Path(sys.argv[1]))
