from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import ast
import unittest
import json
from unittest.mock import patch

from stadium_calendar import CalendarEntry, CalendarFeed, decode_calendar, encode_calendar, publish_calendar
from stadium_fixtures import Fixture, Schedule, ScheduleCache, SOURCES, match_rows, pending_match_rows
from stadium_tracking import published_shift_hours


CUP = "Κύπελλο"
LEAGUE = "Πρωτάθλημα"


# Same data models as before the strict-home and conflicting-time upgrade.
@dataclass(frozen=True)
class LegacyFixture:
    date: date | None
    kickoff: str
    opponent: str
    round: str


@dataclass(frozen=True)
class LegacySchedule:
    season: int
    fixtures: tuple[LegacyFixture, ...]
    from_backup: bool = False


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

    def legacy_schedule(self):
        return LegacySchedule(2026, (
            LegacyFixture(date(2027, 1, 10), "19:00", "Παλιά κάρτα", "1η Αγωνιστική"),
            LegacyFixture(None, "", "Παλιά εκκρεμότητα", "2η Αγωνιστική"),
        ))

    def test_hot_upgrade_does_not_render_old_league_or_enable_shift_changes(self):
        legacy = self.legacy_schedule()
        # This is the exact failing call path from the production traceback.
        # Old venue-only rows cannot be treated as strictly verified home games.
        schedules = {LEAGUE: legacy, CUP: self.cup}
        rows = match_rows([], schedules, date(2026, 12, 1), date.max)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["competition"], CUP)
        self.assertEqual(published_shift_hours(
            row for row in rows if row["competition"] == LEAGUE), {})
        self.assertEqual(pending_match_rows(schedules), [])
        manual = {"match_date": "2027-01-11", "competition": LEAGUE}
        rows = match_rows([manual], schedules, date(2027, 1, 1), date.max)
        self.assertEqual(rows, [{**manual, "manual_home_date": True}])
        # Also reproduce the mixed-class case: current Schedule, old Fixture.
        mixed = Schedule(2026, legacy.fixtures)
        self.assertEqual(match_rows([], {LEAGUE: mixed}, date(2027, 1, 1), date.max), [])

    def test_hot_upgrade_discards_legacy_cache_and_reads_verified_calendar_immediately(self):
        feed = CalendarFeed()
        feed._published = {LEAGUE: CalendarEntry(self.legacy_schedule(), self.now),
                           CUP: self.entries[CUP]}
        feed._manual = {LEAGUE: CalendarEntry(self.legacy_schedule(), self.now)}
        feed._next_read = 99999
        with patch("stadium_calendar.monotonic", return_value=1000), \
                patch("stadium_calendar._read_published", return_value=self.entries) as read, \
                patch("stadium_calendar.ScheduleCache.get") as live:
            self.assertEqual(feed.get(), ({CUP: self.cup, LEAGUE: self.league}, ()))
            read.assert_called_once()
            live.assert_not_called()
        self.assertNotIn(LEAGUE, feed._manual)

    def test_hot_upgrade_during_outage_keeps_current_competition_and_flags_old_one(self):
        feed = CalendarFeed()
        legacy = self.legacy_schedule()
        feed._published = {LEAGUE: CalendarEntry(legacy, self.now), CUP: self.entries[CUP]}
        feed._manual = {LEAGUE: CalendarEntry(legacy, self.now)}
        with patch("stadium_calendar._read_published", side_effect=TimeoutError), \
                patch("stadium_calendar.ScheduleCache.get",
                      return_value=({LEAGUE: legacy}, ())):
            self.assertEqual(feed.get(), ({CUP: self.cup}, (LEAGUE,)))
        self.assertNotIn(LEAGUE, feed._manual)

    def test_live_cache_with_legacy_cards_refetches_even_during_validity_period(self):
        cache = ScheduleCache()
        cache._schedules = {LEAGUE: self.legacy_schedule(), CUP: self.cup}
        cache._valid_until = 99999
        def fetch(url):
            if url == SOURCES[LEAGUE]:
                return self.league
            raise TimeoutError
        with patch("stadium_fixtures.monotonic", return_value=1000), \
                patch("stadium_fixtures.fetch_schedule", side_effect=fetch) as live:
            result = cache.get()
            self.assertEqual(result, ({CUP: self.cup, LEAGUE: self.league}, (CUP,)))
            self.assertEqual(live.call_count, 2)

    def test_page_versions_resource_key_for_both_panels(self):
        path = Path(__file__).resolve().parents[1] / "pages" / "11_ΑΡΗΣ_ΓΗΠΕΔΟ.py"
        tree = ast.parse(path.read_text(encoding="utf-8"))
        factory = next(node for node in tree.body if isinstance(node, ast.FunctionDef)
                       and node.name == "stadium_calendar_cache")
        self.assertEqual([arg.arg for arg in factory.args.args], ["schema_version"])
        self.assertTrue(any(ast.unparse(d).startswith("st.cache_resource(")
                            for d in factory.decorator_list))
        calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)
                 and isinstance(node.func, ast.Name) and node.func.id == "stadium_calendar_cache"]
        self.assertEqual(len(calls), 2)
        self.assertTrue(all([ast.unparse(arg) for arg in call.args] ==
                            ["CALENDAR_CACHE_VERSION"] for call in calls))
