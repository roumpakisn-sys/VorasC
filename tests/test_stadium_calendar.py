from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import json
from unittest.mock import patch

from stadium_calendar import CalendarEntry, CalendarFeed, decode_calendar, encode_calendar, publish_calendar
from stadium_fixtures import Fixture, Schedule


CUP = "Κύπελλο"
LEAGUE = "Πρωτάθλημα"


class StadiumCalendarTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc)
        self.cup = Schedule(2026, (Fixture(date(2026, 12, 23), "15:00", "Νίκη Βόλου", "Play offs"),))
        self.league = Schedule(2026, (Fixture(date(2027, 1, 10), "20:00", "Αντίπαλος", ""),))
        self.entries = {CUP: CalendarEntry(self.cup, self.now), LEAGUE: CalendarEntry(self.league, self.now)}

    def test_publisher_retains_verified_cup_when_only_league_is_available(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "stadium-calendar.json"
            path.write_text(encode_calendar(self.entries), encoding="utf-8")
            backup = Schedule(2026, (), from_backup=True)
            league_update = Schedule(2026, (Fixture(date(2027, 1, 10), "21:00", "Αντίπαλος", ""),))
            with patch("stadium_calendar.ScheduleCache.get", return_value=({CUP: backup, LEAGUE: league_update}, (CUP,))):
                publish_calendar(path)
                updated = path.read_bytes()
                entries = decode_calendar(updated)
                self.assertEqual(entries[CUP], self.entries[CUP])
                self.assertEqual(entries[LEAGUE].schedule, league_update)
                publish_calendar(path)
                self.assertEqual(path.read_bytes(), updated)

    def test_open_app_reads_new_public_schedule_and_keeps_it_during_outage(self):
        feed = CalendarFeed()
        with patch("stadium_calendar._read_published", return_value=self.entries) as read, \
                patch("stadium_calendar.monotonic", return_value=1000) as clock, \
                patch("stadium_calendar.ScheduleCache.get") as live:
            self.assertEqual(feed.get(), ({CUP: self.cup, LEAGUE: self.league}, ()))
            feed.get()
            self.assertEqual(read.call_count, 1)

            cup_update = Schedule(2026, (Fixture(date(2026, 12, 23), "16:00", "Νίκη Βόλου", "Play offs"),))
            read.return_value = {**self.entries, CUP: CalendarEntry(cup_update, self.now)}
            clock.return_value += 301
            self.assertEqual(feed.get(), ({CUP: cup_update, LEAGUE: self.league}, ()))

            read.side_effect = TimeoutError
            clock.return_value += 301
            self.assertEqual(feed.get(), ({CUP: cup_update, LEAGUE: self.league}, ()))
            live.assert_not_called()

    def test_app_checks_sources_directly_when_public_schedule_is_old(self):
        old = self.now - timedelta(days=1)
        entries = {CUP: CalendarEntry(self.cup, old), LEAGUE: CalendarEntry(self.league, old)}
        league_update = Schedule(2026, (Fixture(date(2027, 1, 11), "21:00", "Αντίπαλος", ""),))
        backup = Schedule(2026, (), from_backup=True)
        with patch("stadium_calendar._read_published", return_value=entries), \
                patch("stadium_calendar.ScheduleCache.get", return_value=({CUP: backup, LEAGUE: league_update}, (CUP,))):
            self.assertEqual(CalendarFeed().get(), ({CUP: self.cup, LEAGUE: league_update}, (CUP,)))


    def test_legacy_calendar_does_not_restore_unverified_league_and_roundtrip_conflicts(self):
        old = json.loads(encode_calendar(self.entries))
        old["version"] = 1
        self.assertEqual(decode_calendar(json.dumps(old)), {CUP: self.entries[CUP]})
        conflicting = Schedule(2026, (Fixture(date(2027, 1, 10), "", "Αντίπαλος", "",
                                               conflicting_times=("19:00", "20:15")),))
        current = {LEAGUE: CalendarEntry(conflicting, self.now)}
        self.assertEqual(decode_calendar(encode_calendar(current)), current)

    def test_fresh_club_only_cup_update_not_discarded_when_epo_unavailable(self):
        fresh = Fixture(date(2027, 1, 20), "20:15", "ΑΕΚ", "Προημιτελικά")
        club = Schedule(2026, (fresh,), from_backup=True, club_only=True)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "stadium-calendar.json"
            path.write_text(encode_calendar(self.entries), encoding="utf-8")
            with patch("stadium_calendar.ScheduleCache.get", return_value=({CUP: club}, (CUP,))):
                publish_calendar(path)
                updated = decode_calendar(path.read_bytes())
        self.assertEqual(updated[CUP].schedule.fixtures, (*self.cup.fixtures, fresh))
        self.assertTrue(updated[CUP].schedule.from_backup)
        self.assertEqual(updated[LEAGUE], self.entries[LEAGUE])
        with patch("stadium_calendar._read_published", return_value=self.entries), \
                patch("stadium_calendar.ScheduleCache.get", return_value=({CUP: club}, (CUP,))):
            schedules, failed = CalendarFeed().get(refresh=True)
        self.assertEqual(schedules[CUP].fixtures, (*self.cup.fixtures, fresh))
        self.assertIn(CUP, failed)

    def test_failed_live_cache_does_not_override_newer_published_card(self):
        current = Schedule(2026, (Fixture(date(2027, 1, 10), "21:00", "Αντίπαλος", ""),))
        entries = {CUP: self.entries[CUP], LEAGUE: CalendarEntry(current, self.now)}
        with patch("stadium_calendar._read_published", return_value=entries), \
                patch("stadium_calendar.ScheduleCache.get", return_value=({LEAGUE: self.league}, (LEAGUE,))):
            schedules, failed = CalendarFeed().get(refresh=True)
        self.assertEqual(schedules[LEAGUE], current)
        self.assertIn(LEAGUE, failed)
