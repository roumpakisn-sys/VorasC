import ast
from collections import Counter
from datetime import date
from html import escape
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch

import placement_details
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

    def test_announced_home_matches_without_dates_get_list_rows_without_shift_actions(self):
        stadium = "Κλεάνθης Βικελίδης"
        dated = card("29 Νοεμβρίου 2026 19:00", stadium)
        pending = (
            card("", stadium, away="Ομάδα Α", stage="2η Αγωνιστική")
            + card("", stadium, away="Ομάδα Β", stage="10η Αγωνιστική")
        )
        away = card("", "Άλλο γήπεδο", home="Ομάδα Γ", away="ΑΡΗΣ")
        schedules = {"Πρωτάθλημα": fixtures.parse_schedule(dated + pending + away + pending)}
        match_day = date(2026, 11, 29)
        dated_rows = fixtures.match_rows([], schedules, match_day, date.max)
        pending_rows = fixtures.pending_match_rows(schedules)
        self.assertEqual([row["opponent"] for row in pending_rows], ["Ομάδα Α", "Ομάδα Β"])

        page = Path(__file__).resolve().parents[1] / "pages" / "11_ΑΡΗΣ_ΓΗΠΕΔΟ.py"
        render = next(node for node in ast.parse(page.read_text(encoding="utf-8")).body
                      if isinstance(node, ast.FunctionDef) and node.name == "render_match_list")
        ui = MagicMock()
        ui.columns.return_value = (ui, ui)
        ui.button.return_value = False
        env = dict(date=date, escape=escape, st=ui, tracking=tracking)
        exec(compile(ast.Module(body=[render], type_ignores=[]), str(page), "exec"), env)
        env["render_match_list"](dated_rows + pending_rows, {match_day: (tracking.MATCH_NO_SHIFT, None)},
                                  {}, "upcoming")
        markup = [call.args[0] for call in ui.html.call_args_list]
        self.assertEqual(len(markup), 3)
        self.assertEqual([call.kwargs["key"] for call in ui.container.call_args_list], [
            "stadium_match_list_upcoming",
            "stadium_match_row_upcoming_0",
            "stadium_match_row_upcoming_1",
            "stadium_match_row_upcoming_2",
        ])
        self.assertIn('datetime="2026-11-29"', markup[0])
        for row in markup[1:]:
            self.assertIn('class="stadium-match-details"', row)
            self.assertIn("Ημερομηνία και ώρα προς ανακοίνωση", row)
        self.assertEqual([call.args[0] for call in ui.button.call_args_list],
                         [tracking.MATCH_NO_SHIFT, "Δημιούργησε βάρδια"])

    def test_published_changes_reschedule_cup_and_league_bars_across_months(self):
        root = Path(__file__).resolve().parents[1]
        page = root / "pages" / "11_ΑΡΗΣ_ΓΗΠΕΔΟ.py"
        sync = next(node for node in ast.parse(page.read_text(encoding="utf-8")).body
                    if isinstance(node, ast.FunctionDef) and node.name == "sync_match_shift_hours")
        cup = fixtures.parse_schedule(card(
            "2 Δεκεμβρίου 2026 19:00", "Κλεάνθης Βικελίδης", away="ΠΑΝΣΕΡΡΑΪΚΟΣ", stage="Κύπελλο",
        ))
        league = fixtures.parse_schedule(
            card("20 Δεκεμβρίου 2026 20:15", "Κλεάνθης Βικελίδης", away="Α.Ε.Κ.")
            + card("10 Ιανουαρίου 2027 22:30", "Κλεάνθης Βικελίδης", away="ΠΑΟΚ")
        )
        cases = (
            (date(2026, 12, 2), "ΑΡΗΣ ΠΑΝΣΕΡΡΑΙΚΟΣ ΣΤΙΣ 18:00 (ΚΥΠΕΛΛΟ)", "", "ΠΑΝΣΕΡΡΑΙΚΟΣ", "17:00", "21:00"),
            (date(2026, 12, 20), "ΑΡΗΣ ΑΕΚ", "", "ΑΕΚ", "18:15", "22:15"),
            (date(2027, 1, 10), "Βάρδια γηπέδου", "ΠΑΟΚ", "ΠΑΟΚ", "20:30", "00:30"),
        )
        scheduled, groups, expected = {}, {}, []
        for day, project, link, opponent, start, end in cases:
            match = dict(id=f"worker-{day}", date=day, employeeId="e", projectId="p",
                         startTime="16:00", endTime="20:00",
                         notes=placement_details.with_match_link("[Πραγματικές ώρες: 3]", link))
            morning = dict(match, id=f"morning-{day}", projectId="pre", startTime="08:00", endTime="13:00", notes="")
            game_bar = dict(Date=day, Project=project, MatchOpponent=link, AssignmentIds=[match["id"]],
                            StartTime=match["startTime"], EndTime=match["endTime"])
            morning_bar = dict(game_bar, Project="Πριν τον αγώνα", MatchOpponent="", AssignmentIds=[morning["id"]],
                               StartTime=morning["startTime"], EndTime=morning["endTime"])
            scheduled[day], groups[day] = [match, morning], {"game": game_bar, "morning": morning_bar}
            expected.append(([match], [dict(match, startTime=start, endTime=end,
                                            notes=placement_details.with_match_link(match["notes"], opponent))]))

        save = Mock(side_effect=lambda before, after: after)
        env = dict(Counter=Counter, date=date, today=date(2026, 12, 1), fixtures=fixtures, tracking=tracking,
                   schedules={"Κύπελλο": cup, "Πρωτάθλημα": league}, sources_failed=(),
                   state=SimpleNamespace(assignments=[row for rows in scheduled.values() for row in rows]),
                   deleted_match_shift_ids=lambda _: set(), utils=SimpleNamespace(save_assignment_batch=save),
                   st=SimpleNamespace(success=Mock()))
        exec(compile(ast.Module(body=[sync], type_ignores=[]), str(page), "exec"), env)
        self.assertEqual(env["sync_match_shift_hours"](scheduled, groups), set(scheduled))
        self.assertEqual([call.args for call in save.call_args_list], expected)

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
