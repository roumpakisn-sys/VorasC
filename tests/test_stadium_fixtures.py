import ast
from collections import Counter
from datetime import date
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import stadium_fixtures as fixtures
import stadium_tracking as tracking


def card(when, venue, home="ΑΡΗΣ", away="Ομάδα δοκιμής", stage="1η Αγωνιστική"):
    return f"""
<div class="game_fixture row" id="fixture">
  <div class="info">
    <div class="game_fixture_org">{stage}</div>
    <div class="game_fixture_date">{when}</div>
    <div class="game_fixture_loc">{venue}</div>
  </div>
  <div><h4 class="teamname">{home}</h4></div>
  <div class="scores"><div>–</div></div>
  <div><h4 class="teamname">{away}</h4></div>
</div>
"""


class StadiumFixturesTests(unittest.TestCase):
    def test_parser_checks_club_stadium_and_publication_date(self):
        html = (
            card("29 Νοεμβρίου 2026 <br>19:00", "Κλεάνθης Βικελίδης")
            + card("5 Δεκεμβρίου 2026 <br>19:00", "Ολυμπιακό Στάδιο", home="Άλλη ομάδα", away="ΑΡΗΣ")
            + card("6 Δεκεμβρίου 2026 <br>19:00", "Κλεάνθης Βικελίδης", home="Άλλη ομάδα")
            + card("<br>", "Γήπεδο ΚΛΕΑΝΘΗΣ ΒΙΚΕΛΙΔΗΣ", stage="18η Αγωνιστική")
        )
        schedule = fixtures.parse_schedule(html)
        self.assertEqual(schedule.season, 2026)
        self.assertEqual(
            [(f.date, f.kickoff) for f in schedule.fixtures],
            [(date(2026, 11, 29), "19:00"), (None, "")],
        )
        with self.assertRaises(ValueError):
            fixtures.parse_schedule("<html><p>Προσωρινά μη διαθέσιμο</p></html>")

    def test_published_rescheduling_replaces_seeded_date_but_keeps_other_seasons(self):
        official = fixtures.parse_schedule(card("30 Νοεμβρίου 2026 <br>19:00", "Κλεάνθης Βικελίδης"))
        saved = [
            {"match_date": "2025-11-29", "competition": "Πρωτάθλημα"},
            {"match_date": "2026-11-29", "competition": "Πρωτάθλημα"},
            {"match_date": "2026-12-02", "competition": "Κύπελλο"},
        ]
        rows = fixtures.match_rows(saved, {"Πρωτάθλημα": official}, date(2025, 11, 1), date(2027, 1, 1))
        self.assertEqual([r["match_date"] for r in rows], ["2025-11-29", "2026-11-30", "2026-12-02"])

    def test_cup_kickoff_reschedules_the_existing_panserraikos_gantt_bar(self):
        day = date(2026, 12, 2)
        root = Path(__file__).resolve().parents[1]
        page = root / "pages" / "11_ΑΡΗΣ_ΓΗΠΕΔΟ.py"
        sync = next(node for node in ast.parse(page.read_text(encoding="utf-8")).body
                    if isinstance(node, ast.FunctionDef) and node.name == "sync_match_shift_hours")
        schedule = fixtures.parse_schedule(card(
            "2 Δεκεμβρίου 2026 19:00", "Κλεάνθης Βικελίδης", away="ΠΑΝΣΕΡΡΑΪΚΟΣ", stage="Κύπελλο",
        ))
        match = dict(id="worker-after-transfer", date=day, employeeId="e", projectId="p",
                     startTime="16:00", endTime="20:00", notes="[Πραγματικές ώρες: 3]")
        morning = dict(match, id="pre-match", projectId="pre", startTime="08:00", endTime="13:00")
        game_bar = dict(Date=day, Project="ΑΡΗΣ - ΠΑΝΣΕΡΡΑΪΚΟΣ", AssignmentIds=[match["id"]],
                        StartTime=match["startTime"], EndTime=match["endTime"])
        morning_bar = dict(game_bar, Project="Πριν τον αγώνα", AssignmentIds=[morning["id"]],
                           StartTime=morning["startTime"], EndTime=morning["endTime"])
        save = Mock(side_effect=lambda before, after: after)
        env = dict(Counter=Counter, date=date, today=day, fixtures=fixtures, tracking=tracking,
                   schedules={"Κύπελλο": schedule}, sources_failed=(),
                   state=SimpleNamespace(assignments=[match, morning]), deleted_match_shift_ids=lambda _: set(),
                   utils=SimpleNamespace(save_assignment_batch=save), st=SimpleNamespace(success=Mock()))
        exec(compile(ast.Module(body=[sync], type_ignores=[]), str(page), "exec"), env)
        updated, status = env["sync_match_shift_hours"](
            {day: [match, morning]}, {day: {"game": game_bar, "morning": morning_bar}},
        )
        self.assertEqual(updated, {day})
        save.assert_called_once_with([match], [dict(match, startTime="17:00", endTime="21:00")])
        linked, expected = next(iter(status.values()))
        self.assertEqual((linked["StartTime"], linked["EndTime"]), expected)
        self.assertEqual(expected, ("17:00", "21:00"))

    def test_network_failure_keeps_last_successful_schedules(self):
        schedule = fixtures.parse_schedule(card("29 Νοεμβρίου 2026", "Κλεάνθης Βικελίδης"))
        cache = fixtures.ScheduleCache()
        with patch.object(fixtures, "fetch_schedule", return_value=schedule) as fetch:
            self.assertEqual(cache.get(), (dict.fromkeys(fixtures.SOURCES, schedule), ()))
            cache.get()
            self.assertEqual(fetch.call_count, len(fixtures.SOURCES))
            fetch.side_effect = TimeoutError
            previous, failed = cache.get(refresh=True)
        self.assertEqual(previous, dict.fromkeys(fixtures.SOURCES, schedule))
        self.assertEqual(failed, tuple(fixtures.SOURCES))
