import ast
from collections import Counter
from datetime import date, timedelta
from html import escape
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch

import placement_details
import stadium_cup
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

    def test_league_only_aris_home_at_the_stadium_and_conflicting_times_one_card(self):
        day = date(2026, 12, 20)
        stadium = "Κλεάνθης Βικελίδης"
        html = (card("20 Δεκεμβρίου 2026 19:00", stadium, away="Α.Ε.Κ.")
                + card("20 Δεκεμβρίου 2026 20:15", stadium, away="ΠΑΕ ΑΕΚ")
                + card("20 Δεκεμβρίου 2026 19:00", stadium, away="Α.Ε.Κ.")
                + card("22 Δεκεμβρίου 2026 18:00", stadium, home="Άλλη ομάδα", away="ΑΡΗΣ")
                + card("23 Δεκεμβρίου 2026 18:00", "Άλλο γήπεδο", away="ΠΑΟΚ"))
        schedule = fixtures.parse_schedule(html)
        self.assertEqual(len(schedule.fixtures), 1)
        rows = fixtures.match_rows([], {"Πρωτάθλημα": schedule}, day, date.max)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["kickoff"], "")
        self.assertEqual(rows[0]["conflicting_times"], ("19:00", "20:15"))
        self.assertEqual(tracking.published_shift_hours(rows), {})
        self.assertEqual(tracking.published_shift_hours(fixtures.match_rows([], {
            "Πρωτάθλημα": fixtures.parse_schedule(card("20 Δεκεμβρίου 2026 20:15", stadium, away="Α.Ε.Κ."))
        }, day, date.max)), {(day, "ΑΡΗΣ ΑΕΚ"): ("18:15", "22:15")})

        page = Path(__file__).resolve().parents[1] / "pages" / "11_ΑΡΗΣ_ΓΗΠΕΔΟ.py"
        render = next(node for node in ast.parse(page.read_text(encoding="utf-8")).body
                      if isinstance(node, ast.FunctionDef) and node.name == "render_match_list")
        ui = MagicMock()
        ui.columns.return_value = (ui, ui)
        ui.button.return_value = False
        env = dict(date=date, escape=escape, st=ui, tracking=tracking)
        exec(compile(ast.Module(body=[render], type_ignores=[]), str(page), "exec"), env)
        env["render_match_list"](rows, {day: (tracking.MATCH_NO_SHIFT, None)}, {}, "upcoming")
        self.assertEqual(len(ui.html.call_args_list), 1)
        self.assertIn("Ώρα προς επιβεβαίωση (19:00 / 20:15)", ui.html.call_args.args[0])
        self.assertEqual([call.args[0] for call in ui.button.call_args_list], [tracking.MATCH_NO_SHIFT])
        self.assertIn("η βάρδια δεν αλλάζει", ui.caption.call_args.args[0])

    def test_same_round_different_dates_pending_not_duplicate(self):
        stadium = "Κλεάνθης Βικελίδης"
        schedule = fixtures.parse_schedule(
            card("20 Δεκεμβρίου 2026 19:00", stadium, away="ΑΕΚ")
            + card("21 Δεκεμβρίου 2026 20:15", stadium, away="ΑΕΚ")
        )
        self.assertEqual(len(schedule.fixtures), 1)
        self.assertEqual(fixtures.match_rows([], {"Πρωτάθλημα": schedule}, date(2026, 12, 1), date.max), [])
        pending = fixtures.pending_match_rows({"Πρωτάθλημα": schedule})
        self.assertEqual(pending[0]["conflicting_dates"], ("2026-12-20", "2026-12-21"))

    def test_contradictory_home_status_fails_closed(self):
        stadium = "Κλεάνθης Βικελίδης"
        html = (card("20 Δεκεμβρίου 2026 19:00", stadium, away="ΑΕΚ")
                + card("20 Δεκεμβρίου 2026 19:00", stadium, home="ΑΕΚ", away="ΑΡΗΣ"))
        self.assertEqual(fixtures.parse_schedule(html).fixtures, ())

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

    def test_published_changes_reschedule_league_bars_but_leave_cup_staffing_intact(self):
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
            if day != date(2026, 12, 2):
                expected.append(([match], [dict(match, startTime=start, endTime=end,
                                                notes=placement_details.with_match_link(match["notes"], opponent))]))

        save = Mock(side_effect=lambda before, after: after)
        env = dict(Counter=Counter, date=date, today=date(2026, 12, 1), fixtures=fixtures, tracking=tracking,
                   state=SimpleNamespace(assignments=[row for rows in scheduled.values() for row in rows]),
                   deleted_match_shift_ids=lambda _: set(), utils=SimpleNamespace(save_assignment_batch=save),
                   st=SimpleNamespace(success=Mock()))
        exec(compile(ast.Module(body=[sync], type_ignores=[]), str(page), "exec"), env)
        conflicting = fixtures.parse_schedule(
            card("20 Δεκεμβρίου 2026 19:00", "Κλεάνθης Βικελίδης", away="Α.Ε.Κ.")
            + card("20 Δεκεμβρίου 2026 20:15", "Κλεάνθης Βικελίδης", away="Α.Ε.Κ.")
        )
        self.assertEqual(env["sync_match_shift_hours"](scheduled, groups, {"Πρωτάθλημα": conflicting}, ()), set())
        save.assert_not_called()
        self.assertEqual(env["sync_match_shift_hours"](scheduled, groups, {"Κύπελλο": cup, "Πρωτάθλημα": league}, ()), set(scheduled) - {date(2026, 12, 2)})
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


    def test_epo_discovers_phase_notices_and_prefers_them_to_the_cup_table(self):
        league_phase = "/el/competition/5/stage/1436/group/2102/matches"
        playoff_notice = "/el/arthra/superbet-kypello-elladas-programma-ton-play-offs"
        future_notice = "/el/arthra/kypello-elladas-programma-proimitelikon"

        def epub(when, home, away, venue, phase):
            return f"""
            <div class="match-informations">
                <p class="subtitle-2">{phase}</p>
                <p class="field--name-field-match-date">{when}</p>
                <p class="field--name-field-stadium">{venue}</p>
                <div class="field--name-field-home-country"><h3>{home}</h3></div>
                <div class="field--name-field-away-country"><h3>{away}</h3></div>
            </div>
            """

        def article(phase, content):
            return f"""
            <h1>Κύπελλο Ελλάδας: Το πρόγραμμα {phase}</h1>
            <div class="field--name-field-paragraph-text">{content}</div>
            """

        pages = {
            stadium_cup.TABLE_URL: epub(
                "23/12/2026, 14:00", "ΠΑΕ ΑΡΗΣ", "ΠΑΕ ΝΙΚΗ ΒΟΛΟΥ 1924",
                "NOVIBET STADIUM ΚΛΕΑΝΘΗΣ ΒΙΚΕΛΙΔΗΣ", "Play offs",
            ) + f'<select><option value="{league_phase}">League Phase</option></select>',
            "https://www.epo.gr" + league_phase: epub(
                "16/09/2026, 16:45", "ΠΑΕ ΑΡΗΣ", "Μαρκό",
                "Κλεάνθης Βικελίδης", "League Phase",
            ),
            stadium_cup.NEWS_URL: f'<a href="{playoff_notice}" class="absolute-cover"></a>',
            stadium_cup.NEWS_URL + "?page=1": f'<a href="{future_notice}">Πρόγραμμα</a>',
            "https://www.epo.gr" + playoff_notice: article("των play-offs", """
                <p><strong>Τετάρτη 23 Δεκεμβρίου 2026</strong></p>
                <p><span>15:00: Άρης – Νίκη Βόλου (Novibet Stadium «Κλεάνθης Βικελίδης»).</span></p>
                <p>17:00: ΟΦΗ – Άρης (Κλεάνθης Βικελίδης).</p>
            """),
            "https://www.epo.gr" + future_notice: article("των προημιτελικών", """
                <p>20/01/2027</p>
                <ul>
                    <li>18:30: Άρης - Αστέρας, «Κλεάνθης Βικελίδης» (τηλεοπτική μετάδοση)</li>
                    <li>20:00: Άρης - ΟΦΗ (Ολυμπιακό Στάδιο).</li>
                </ul>
            """),
        }

        def fetch(url):
            return url, pages.get(url, "")

        schedule = stadium_cup.fetch_cup_schedule(fetch)
        self.assertEqual(schedule.season, 2026)
        self.assertEqual([(match.date, match.kickoff, match.opponent) for match in schedule.fixtures], [
            (date(2026, 9, 16), "16:45", "Μαρκό"),
            (date(2026, 12, 23), "15:00", "Νίκη Βόλου"),
            (date(2027, 1, 20), "18:30", "Αστέρας"),
        ])
        saved = [{"match_date": "2026-12-23", "competition": "Κύπελλο"}]
        rows = fixtures.match_rows(saved, {"Κύπελλο": schedule}, date(2026, 12, 23), date(2026, 12, 24))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["kickoff"], "15:00")

    def test_cup_fallback_rejects_away_fixtures_at_the_same_ground(self):
        html = (card("23 Δεκεμβρίου 2026 15:00", "Κλεάνθης Βικελίδης", away="Νίκη Βόλου")
                + card("10 Ιανουαρίου 2027 18:00", "Κλεάνθης Βικελίδης", home="Άλλη ομάδα", away="ΑΡΗΣ"))
        with patch.object(stadium_cup, "fetch_cup_schedule", side_effect=ValueError), \
                patch.object(fixtures, "_read_document", return_value=("", html)):
            schedule = fixtures.fetch_schedule(fixtures.SOURCES["Κύπελλο"])
        self.assertEqual([match.opponent for match in schedule.fixtures], ["Νίκη Βόλου"])
        self.assertTrue(schedule.from_backup)

    def test_temporary_cup_fallback_keeps_the_last_successful_epo_schedule(self):
        official = fixtures.Schedule(2026, (
            fixtures.Fixture(date(2026, 12, 23), "15:00", "Νίκη Βόλου", "Play offs"),
        ))
        backup = fixtures.Schedule(2026, (), from_backup=True)
        cache = fixtures.ScheduleCache()
        with patch.object(fixtures, "fetch_schedule", return_value=official) as fetch:
            cache.get()
            fetch.side_effect = lambda url: backup if url == fixtures.SOURCES["Κύπελλο"] else official
            schedules, failed = cache.get(refresh=True)
        self.assertEqual(schedules["Κύπελλο"], official)
        self.assertEqual(failed, ("Κύπελλο",))

    def test_confirmed_december_cup_match_survives_partial_and_total_source_failures(self):
        league = fixtures.parse_schedule(card("20 Δεκεμβρίου 2026 20:15", "Κλεάνθης Βικελίδης"))
        first_phase_only = """
        <div class="match-informations">
          <p class="subtitle-2">League Phase</p>
          <p class="field--name-field-match-date">16/09/2026, 16:45</p>
          <p class="field--name-field-stadium">Κλεάνθης Βικελίδης</p>
          <div class="field--name-field-home-country">ΠΑΕ ΑΡΗΣ</div>
          <div class="field--name-field-away-country">Μαρκό</div>
        </div>
        """

        def read_document(url):
            if url == fixtures.SOURCES["Πρωτάθλημα"]:
                return url, card("20 Δεκεμβρίου 2026 20:15", "Κλεάνθης Βικελίδης")
            if partial and url == stadium_cup.TABLE_URL:
                return url, first_phase_only
            raise TimeoutError

        for partial in (True, False):
            with self.subTest(partial=partial), patch.object(fixtures, "_read_document", side_effect=read_document):
                schedules, failed = fixtures.ScheduleCache().get()
                self.assertEqual(schedules["Πρωτάθλημα"], league)
                self.assertEqual(failed, () if partial else ("Κύπελλο",))
                day = date(2026, 12, 23)
                saved = [{"match_date": day.isoformat(), "competition": "Κύπελλο"}]
                rows = fixtures.match_rows(saved, schedules, day, date(2026, 12, 24))
                self.assertEqual(rows, [{
                    "match_date": day.isoformat(), "competition": "Κύπελλο",
                    "kickoff": "15:00", "opponent": "Νίκη Βόλου",
                }])

    def test_verified_cup_snapshot_yields_to_an_official_change_of_stadium(self):
        current = stadium_cup.CupMatch(
            date(2026, 12, 24), "16:00", "ΠΑΕ ΑΡΗΣ", "ΠΑΕ ΝΙΚΗ ΒΟΛΟΥ 1924", "Άλλο γήπεδο", "Play offs",
        )
        self.assertEqual(stadium_cup.merge_cup_schedule([current]).fixtures, ())

    def test_cup_tables_disagree_without_confirmation_and_notice_resolves(self):
        stadium = stadium_cup.VENUE
        day = date(2027, 1, 20)
        first = stadium_cup.CupMatch(day, "19:00", "ΠΑΕ ΑΡΗΣ", "ΠΑΕ ΑΕΚ", stadium, "Προημιτελικά")
        second = stadium_cup.CupMatch(day, "20:15", "ΑΡΗΣ", "Α.Ε.Κ.", stadium, "Προημιτελικά")
        result = stadium_cup.merge_cup_schedule([first, second])
        rows = fixtures.match_rows([], {"Κύπελλο": result}, day, day + timedelta(days=1))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["conflicting_times"], ("19:00", "20:15"))
        result = stadium_cup.merge_cup_schedule([first, second], notices=([second],))
        rows = fixtures.match_rows([], {"Κύπελλο": result}, day, day + timedelta(days=1))
        self.assertEqual(rows[0]["kickoff"], "20:15")
        self.assertEqual(rows[0]["other_reported_times"], ("19:00",))
        result = stadium_cup.merge_cup_schedule([second], notices=([second], [first]))
        rows = fixtures.match_rows([], {"Κύπελλο": result}, day, day + timedelta(days=1))
        self.assertEqual(rows[0]["kickoff"], "20:15")
        self.assertNotIn("other_reported_times", rows[0])

    def test_club_cup_data_supplements_epo_and_excludes_away_even_when_epo_down(self):
        stadium = stadium_cup.VENUE
        day = date(2027, 1, 20)
        first = stadium_cup.CupMatch(date(2026, 12, 23), "15:00", "ΑΡΗΣ", "Νίκη Βόλου", stadium, "Play offs")
        club_html = (card("20 Ιανουαρίου 2027 20:15", stadium, away="ΑΕΚ", stage="Προημιτελικά")
                     + card("21 Ιανουαρίου 2027 19:00", stadium, home="ΠΑΟΚ", away="ΑΡΗΣ", stage="Προημιτελικά"))
        club = fixtures.parse_schedule(club_html)
        official = stadium_cup.merge_cup_schedule([first], club_schedule=club)
        self.assertEqual([(f.date, f.opponent) for f in official.fixtures], [
            (first.day, first.away), (day, "ΑΕΚ")])
        previous = stadium_cup.merge_cup_schedule([first])
        def fetch(url):
            if url == stadium_cup.CLUB_URL:
                return url, club_html
            raise TimeoutError
        fallback = stadium_cup.fetch_cup_schedule(fetch)
        self.assertTrue(fallback.club_only)
        self.assertTrue(fallback.from_backup)
        combined = fixtures.retain_verified(previous, fallback)
        self.assertEqual([(f.date, f.opponent) for f in combined.fixtures], [
            (first.day, first.away), (day, "ΑΕΚ")])

    def test_official_away_evidence_cannot_reintroduce_static_cup_match(self):
        away = stadium_cup.CupMatch(date(2026, 12, 23), "15:00", "Νίκη Βόλου", "ΑΡΗΣ",
                                    stadium_cup.VENUE, "Play offs")
        self.assertEqual(stadium_cup.merge_cup_schedule([away]).fixtures, ())
        club = fixtures.parse_schedule(card("23 Δεκεμβρίου 2026 15:00", stadium_cup.VENUE,
                                            home="Νίκη Βόλου", away="ΑΡΗΣ", stage="Play offs"))
        self.assertEqual(stadium_cup.cup_backup(club).fixtures, ())
