from datetime import date, time
import unittest

import placement_details
import placement_hours
import stadium_tracking as tracking


class StadiumTrackingTests(unittest.TestCase):
    def test_staff_added_in_attendance_stays_in_the_same_gantt_bar(self):
        from gantt_bar_identity import bar_fields

        day = date(2026, 11, 29)
        project = {"id": "p", "name": "ΑΡΗΣ ΓΗΠΕΔΟ", "color": "#f1c232"}
        notes = placement_details.with_match_link("Κερκίδες", "ΑΣΤΕΡΑΣ")
        current = dict(id="original", employeeId="e1", projectId="p", date=day, startTime="20:00",
                       endTime="00:00", arrivalTime="19:45", notes=placement_hours.combine_notes(notes, 2))
        bar = {**bar_fields(current, day, project), "AssignmentIds": [current["id"]]}

        before, after = tracking.plan_attendance_staff([current], bar, "e2")

        self.assertEqual(before, [current])
        self.assertEqual(after[0], current)
        new_row = after[1]
        self.assertNotEqual(new_row["id"], current["id"])
        self.assertEqual(new_row["employeeId"], "e2")
        self.assertEqual(placement_hours.split_notes(new_row["notes"]), (notes, None))
        self.assertEqual(bar_fields(new_row, day, project)["Key"], bar["Key"])
        self.assertEqual(tracking.attendance_time_defaults(new_row, {}), (time(20), time(0)))

    def test_staff_added_in_attendance_fills_a_vacancy_and_rejects_duplicate_or_stale_bar(self):
        vacancy = dict(id="match-shift", employeeId="", notes="Κερκίδες")
        bar = {"AssignmentIds": [vacancy["id"]]}

        before, after = tracking.plan_attendance_staff([vacancy], bar, "e1")

        self.assertEqual(before, [vacancy])
        self.assertEqual(after, [{**vacancy, "employeeId": "e1"}])
        with self.assertRaisesRegex(ValueError, "βρίσκεται ήδη"):
            tracking.plan_attendance_staff(after, bar, "e1")
        with self.assertRaisesRegex(ValueError, "μπάρα έχει αλλάξει"):
            tracking.plan_attendance_staff([], bar, "e1")

    def test_only_yellow_bars_with_stadium_words_match_on_selected_day(self):
        day = date(2026, 11, 29)
        base = dict(Date=day, Project="ΑΡΗΣ ΓΗΠΕΔΟ", StartTime="08:00", EndTime="12:00",
                    is_cancelled=False, HasAssignedEmployee=True, AssignmentIds=["a", "b"],
                    ColorHex=" #F1C232 ", ColorName="Προεπιλογή")
        groups = {
            "named": base,
            "stadium": dict(base, Project="Γήπεδο_Κερκίδες", StartTime="07:00", AssignmentIds=["g"]),
            "aris": dict(base, Project="Άρης · Καθαρισμός", StartTime="14:00", AssignmentIds=["r"]),
            "match": dict(base, Project="Καθαρισμός κερκίδων", ProjectDisplay="Καθαρισμός κερκίδων (Αγώνας)",
                          StartTime="19:00", AssignmentIds=["m"]),
            "unrelated_yellow": dict(base, Project="Καθαρισμός γραφείων"),
            "partial_word": dict(base, Project="ΧΑΡΗΣ"),
            "empty_yellow": dict(base, HasAssignedEmployee=False),
            "cancelled_yellow": dict(base, is_cancelled=True),
            "stadium_blue": dict(base, ColorHex="#4a86e8"),
            "earlier_yellow": dict(base, Date=date(2026, 11, 28)),
        }
        bars = tracking.stadium_bars(groups, day)
        self.assertEqual([b["AssignmentIds"] for b in bars], [["a", "b"], ["g"], ["r"], ["m"]])
        self.assertIn(groups["empty_yellow"], tracking.stadium_bars(groups, day, include_unstaffed=True))
        self.assertNotIn(groups["cancelled_yellow"], tracking.stadium_bars(groups, day, include_unstaffed=True))

    def test_readiness_checks_all_bars_against_the_current_roster(self):
        day = date(2026, 11, 29)
        morning = dict(HasAssignedEmployee=True, AssignmentIds=["a"])
        evening = dict(HasAssignedEmployee=True, AssignmentIds=["b"])
        unstaffed = dict(HasAssignedEmployee=False, AssignmentIds=["c"])
        roster = [
            dict(id="a", projectId="p", employeeId="e1", date=day),
            dict(id="b", projectId="p", employeeId="e2", date=day),
        ]
        recorded = {
            tracking.attendance_key(dict(assignment_id="a", project_id="p", employee_id="e1",
                                         work_date=str(day), did_work=False)),
            ("b", "p", "old_employee", str(day)),
        }
        self.assertEqual(tracking.match_readiness([], roster, recorded), (tracking.MATCH_NO_SHIFT, None))
        self.assertEqual(tracking.match_readiness([morning, unstaffed], roster, recorded),
                         (tracking.MATCH_NO_STAFF, unstaffed))
        self.assertEqual(tracking.match_readiness([morning, evening], roster, recorded),
                         (tracking.MATCH_PENDING, evening))
        recorded.add(("b", "p", "e2", str(day)))
        self.assertEqual(tracking.match_readiness([morning, evening], roster, recorded),
                         (tracking.MATCH_COMPLETE, morning))


    def test_match_creates_two_yellow_unstaffed_shifts_and_reuses_the_day_project(self):
        day = date(2026, 11, 29)
        pre_match = {"id": "before", "name": "ΠΡΙΝ ΤΟΝ ΑΓΩΝΑ"}
        shifts, (match_project, pre_match_project) = tracking.build_match_shifts(
            day, "19:30", "  Αστέρας  ", [pre_match],
        )
        self.assertEqual(match_project["name"], "ΑΡΗΣ – Αστέρας")
        self.assertEqual(placement_details.split_match_link(shifts[0]["notes"]), ("", "ΑΣΤΕΡΑΣ"))
        self.assertEqual(shifts[1]["notes"], "")
        self.assertIsNone(pre_match_project)
        self.assertEqual(shifts[1]["projectId"], "before")
        self.assertEqual([(r["startTime"], r["endTime"]) for r in shifts], [
            ("17:30", "21:30"), ("08:00", "13:00"),
        ])
        self.assertTrue(all(r["date"] == day and r["colorName"] == "Κίτρινο" and not r["employeeId"]
                            for r in shifts))
        group = dict(Date=day, Project=pre_match["name"], StartTime="08:00", EndTime="13:00",
                     is_cancelled=False, HasAssignedEmployee=False, ColorHex=shifts[1]["colorHex"])
        self.assertEqual(tracking.stadium_bars({"before": group}, day, include_unstaffed=True), [group])

    def test_match_shift_keeps_its_start_date_when_the_end_is_after_midnight(self):
        day = date(2026, 11, 29)
        shifts, _ = tracking.build_match_shifts(day, "22:30", "Αστέρας", [])
        self.assertEqual((shifts[0]["date"], shifts[0]["startTime"], shifts[0]["endTime"]),
                         (day, "20:30", "00:30"))
        with self.assertRaises(ValueError):
            tracking.build_match_shifts(day, "", "Αστέρας", [])
        self.assertNotEqual(tracking.match_shift_ids(day, 0), tracking.match_shift_ids(day, 1))

    def test_published_shift_hours_follow_kickoff_and_ignore_ambiguous_or_missing_times(self):
        day = date(2026, 11, 29)
        match = dict(match_date=day.isoformat(), opponent="Αστέρας", kickoff="22:30")
        windows = tracking.published_shift_hours([match, dict(match)])
        self.assertEqual(list(windows.values()), [("20:30", "00:30")])
        self.assertEqual(tracking.published_shift_hours([match, dict(match, kickoff="20:00")]), {})
        self.assertEqual(tracking.published_shift_hours([dict(match, kickoff="")]), {})

    def test_find_match_bar_uses_generated_slot_after_an_earlier_pair_was_deleted(self):
        day = date(2026, 11, 29)
        first = tracking.match_shift_ids(day, 0)
        match_id, pre_id = tracking.match_shift_ids(day, 1)
        title = "ΑΡΗΣ – ΑΣΤΕΡΑΣ"
        match = dict(Project=title, AssignmentIds=[match_id, "extra-worker"], StartTime="17:30", EndTime="21:30")
        manual = dict(match, Project="ΑΡΗΣ ΓΗΠΕΔΟ", AssignmentIds=["manual"], StartTime="12:00", EndTime="16:00")
        pre_match = dict(match, Project="Πριν τον αγώνα", AssignmentIds=[pre_id])
        bars = [pre_match, manual, match]
        occupied = {row_id for bar in bars for row_id in bar["AssignmentIds"]}
        deleted_ids = lambda ids: set(ids).intersection(first)

        result = tracking.find_match_bar(day, title, bars, occupied, deleted_ids)
        self.assertIs(result, match)
        self.assertIsNone(tracking.find_match_bar(
            day, title, [manual], {"manual"}, deleted_ids,
        ))

    def test_find_match_bar_can_follow_remaining_workers_after_transfer(self):
        day = date(2026, 11, 29)
        match_id, pre_id = tracking.match_shift_ids(day, 0)
        title = "ΑΡΗΣ – ΑΣΤΕΡΑΣ"
        match = dict(Project=title, AssignmentIds=["worker"], StartTime="17:30", EndTime="21:30")
        pre_match = dict(match, Project="Πριν τον αγώνα", AssignmentIds=[pre_id])
        bars = [pre_match, match]
        deleted_ids = lambda ids: set(ids).intersection({match_id})
        self.assertIs(tracking.find_match_bar(
            day, title, bars, {"worker", pre_id}, deleted_ids,
        ), match)
        self.assertEqual(tracking.reschedule_match_bar(match, [], ("17:30", "21:30")), ([], []))

    def test_reschedules_the_same_day_generated_bar_after_the_title_changes(self):
        day = date(2026, 12, 2)
        match_id, pre_id = tracking.match_shift_ids(day, 0)
        old_match = dict(id=match_id, employeeId="e1", date=day, startTime="17:30", endTime="21:30",
                         notes="[Πραγματικές ώρες: 3]")
        other_worker = dict(old_match, id="second", employeeId="e2", notes="[Πραγματικές ώρες: 3.5]")
        scheduled = [dict(old_match, id=pre_id, startTime="08:00", endTime="13:00"), old_match, other_worker]
        game_bar = dict(Project="ΑΡΗΣ ΓΗΠΕΔΟ · Αγώνας", AssignmentIds=[match_id, "second"],
                        StartTime="17:30", EndTime="21:30")
        pre_match = dict(game_bar, Project="Πριν τον αγώνα", AssignmentIds=[pre_id])
        manual = dict(game_bar, Project="Άρης - Αστέρας", AssignmentIds=["manual"])
        bars = [pre_match, manual, game_bar]
        published = [dict(match_date=day.isoformat(), opponent="Αστέρας", kickoff="20:00")]
        (match_day, title), hours = next(iter(tracking.published_shift_hours(published).items()))
        occupied = {row["id"] for row in scheduled} | {"manual"}

        found = tracking.find_match_bar(
            match_day, title, bars, occupied, lambda ids: set(), single_fixture=True,
        )
        self.assertIs(found, game_bar)
        before, after = tracking.reschedule_match_bar(found, scheduled, hours)
        self.assertEqual(before, [old_match, other_worker])
        self.assertEqual(after, [dict(row, startTime="18:00", endTime="22:00") for row in before])
        self.assertIs(tracking.find_match_bar(
            match_day, title, bars, occupied, lambda ids: set(),
        ), manual)

    def test_match_title_separator_change_keeps_the_link_after_a_staff_transfer(self):
        day = date(2026, 12, 2)
        match_id, pre_id = tracking.match_shift_ids(day, 0)
        bar = dict(Project="Άρης - Αστέρας", AssignmentIds=["worker"], StartTime="17:30", EndTime="21:30")
        pre_match = dict(bar, Project="Πριν τον αγώνα", AssignmentIds=[pre_id])
        found = tracking.find_match_bar(
            day, "ΑΡΗΣ – ΑΣΤΕΡΑΣ", [pre_match, bar],
            {pre_id, "worker"}, lambda ids: set(ids) & {match_id},
        )
        self.assertIs(found, bar)

    def test_legacy_match_fallback_requires_one_active_same_day_match_bar(self):
        day = date(2026, 12, 2)
        title = "ΑΡΗΣ ΠΑΝΣΕΡΡΑΙΚΟΣ"
        bar = dict(Date=day, Project="Αγώνας ΑΡΗΣ - ΠΑΝΣΕΡΡΑΪΚΟΣ", StartTime="16:00", EndTime="20:00",
                   AssignmentIds=["match"])
        cancelled = dict(bar, is_cancelled=True, AssignmentIds=["cancelled"])
        earlier = dict(bar, Date=date(2026, 12, 1), AssignmentIds=["earlier"])
        pre_match = dict(bar, Project="Πριν τον αγώνα ΑΡΗΣ – ΠΑΝΣΕΡΡΑΪΚΟΣ", AssignmentIds=["pre"])
        other = dict(bar, Project="ΑΡΗΣ ΓΗΠΕΔΟ", AssignmentIds=["other"])
        bars = [cancelled, earlier, pre_match, other, bar]
        occupied = {row_id for candidate in bars for row_id in candidate["AssignmentIds"]}
        self.assertIs(tracking.find_match_bar(day, title, bars, occupied, lambda _: set()), bar)
        duplicate = dict(bar, AssignmentIds=["second"], StartTime="17:00", EndTime="21:00")
        self.assertIsNone(tracking.find_match_bar(
            day, title, [*bars, duplicate], occupied | {"second"}, lambda _: set(),
        ))

    def test_match_display_updates_kickoff_in_the_title_and_explicit_notes(self):
        title = "ΑΡΗΣ – ΠΑΝΣΕΡΡΑΪΚΟΣ (02.12.2026, 18.00)"
        notes = "Έναρξη αγώνα:18:00 | Συνάντηση 16:30"
        self.assertEqual(tracking.match_bar_text(title, notes, "17:00", "21:00"), (
            "ΑΡΗΣ – ΠΑΝΣΕΡΡΑΪΚΟΣ (02.12.2026, 19.00)", "Έναρξη αγώνα:19:00 | Συνάντηση 16:30",
        ))
        self.assertEqual(tracking.match_bar_text("ΑΡΗΣ – ΑΕΚ 22:30", "", "21:00", "01:00"),
                         ("ΑΡΗΣ – ΑΕΚ 23:00", ""))

    def test_match_display_updates_the_panserraikos_cup_title_without_a_dash(self):
        title = "ΑΡΗΣ ΠΑΝΣΕΡΡΑΙΚΟΣ ΣΤΙΣ 18:00 (ΚΥΠΕΛΛΟ)"
        notes = "Συνάντηση στις 16:30"
        self.assertEqual(tracking.match_bar_text(title, notes, "17:00", "21:00"), (
            "ΑΡΗΣ ΠΑΝΣΕΡΡΑΙΚΟΣ ΣΤΙΣ 19:00 (ΚΥΠΕΛΛΟ)", notes,
        ))
        title = "ΑΡΗΣ ΓΗΠΕΔΟ ΣΤΙΣ 18:00"
        self.assertEqual(tracking.match_bar_text(title, notes, "17:00", "21:00"), (title, notes))

    def test_linked_match_title_gets_its_kickoff_with_or_without_existing_time(self):
        for title, expected in (
            ("ΑΡΗΣ – Π.Α.Ο.Κ.", "ΑΡΗΣ – Π.Α.Ο.Κ. · Έναρξη αγώνα 20:15"),
            ("ΑΡΗΣ ΠΑΟΚ ΣΤΙΣ 19.30", "ΑΡΗΣ ΠΑΟΚ ΣΤΙΣ 20.15"),
            ("ΑΡΗΣ ΑΕΚ ΣΤΙΣ 19:30 (SUPER LEAGUE)", "ΑΡΗΣ ΑΕΚ ΣΤΙΣ 20:15 (SUPER LEAGUE)"),
        ):
            with self.subTest(title=title):
                self.assertEqual(tracking.match_bar_text(title, "", "18:15", "22:15", linked=True), (expected, ""))

    def test_matches_with_current_hours_are_linked_once_and_keep_notes(self):
        day = date(2026, 12, 20)
        row = dict(id="worker", notes="Παρατήρηση", startTime="17:30:00", endTime="21:30:00")
        bar = dict(Date=day, Project="ΑΡΗΣ ΑΕΚ", AssignmentIds=["worker"], StartTime="17:30", EndTime="21:30")
        hours = ("17:30", "21:30")
        before, after = tracking.reschedule_match_bar(bar, [row], hours, match_title="ΑΡΗΣ Α.Ε.Κ.")
        self.assertEqual(before, [row])
        self.assertEqual(after, [dict(row, notes=placement_details.with_match_link(row["notes"], "ΑΕΚ"))])
        updated_notes = placement_details.combine_notes(after[0]["notes"], {"address": "Δοκιμή"})
        self.assertEqual(placement_details.split_match_link(updated_notes)[1], "ΑΕΚ")
        self.assertEqual(placement_details.split_notes(updated_notes)[0], row["notes"])
        self.assertEqual(tracking.reschedule_match_bar(bar, after, hours, match_title="ΑΡΗΣ ΑΕΚ"), ([], []))

    def test_match_display_keeps_other_stadium_times(self):
        self.assertEqual(tracking.match_bar_text("ΑΡΗΣ ΓΗΠΕΔΟ 18.00", "Παράδοση 18.00", "17:00", "21:00"),
                         ("ΑΡΗΣ ΓΗΠΕΔΟ 18.00", "Παράδοση 18.00"))
        title = "Πριν τον αγώνα ΑΡΗΣ – ΠΑΝΣΕΡΡΑΪΚΟΣ 18.00"
        self.assertEqual(tracking.match_bar_text(title, "Αγώνας στις 18.00", "08:00", "13:00"),
                         (title, "Αγώνας στις 18.00"))

    def test_attendance_defaults_to_bar_unless_actual_times_were_saved(self):
        assignment = dict(startTime="23:30", endTime="02:00")
        self.assertEqual(tracking.attendance_time_defaults(assignment, {}), (time(23, 30), time(2)))
        self.assertEqual(tracking.attendance_time_defaults(
            assignment, dict(did_work=False, arrival=None, departure=None),
        ), (time(23, 30), time(2)))
        self.assertEqual(tracking.attendance_time_defaults(
            assignment, dict(arrival="23:45:00", departure="01:30:00"),
        ), (time(23, 45), time(1, 30)))

    def test_night_shift_and_actual_hours_keep_the_assignment_id(self):
        assignment = dict(id="a", date=date(2026, 11, 29), notes="Σημείωση [Πραγματικές ώρες: 2]")
        entry = tracking.attendance_payload(
            assignment, "Εργαζόμενος", time(23, 30), time(2, 0), 30, "Χώρος", "", {},
        )
        self.assertEqual(entry["expected"]["id"], "a")
        self.assertEqual(entry["assignment_notes"], "Σημείωση [Πραγματικές ώρες: 2]")
        with self.assertRaises(ValueError):
            tracking.worked_minutes(time(23, 30), time(2, 0), 151)

    def test_day_summary_counts_worker_once_and_marks_match_date(self):
        day = date(2026, 11, 29)
        attendance = [
            dict(work_date=str(day), employee_id="e", employee_name="Εργαζόμενος", worked_minutes=90),
            dict(work_date=str(day), employee_id="e", employee_name="Εργαζόμενος", worked_minutes=120),
        ]
        tasks = [dict(work_date=str(day), status=status) for status in tracking.STATUSES]
        summary = tracking.summary(attendance, tasks, [{"match_date": str(day)}], day)
        self.assertEqual(summary["selected"], [("Εργαζόμενος", 210)])
        self.assertEqual(summary["workers"], [("Εργαζόμενος", 1, 210)])
        self.assertIn((day, True, 1, 210, 1), summary["daily"])
