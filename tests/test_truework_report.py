from datetime import date
import unittest
from uuid import UUID

import config
import periodic_visits
import placement_company
import placement_hours
import truework_report as report
from gantt_helpers import record_assignment_absence


class TrueworkReportTests(unittest.TestCase):
    def setUp(self):
        self.day = date(2026, 11, 28)
        self.slot = dict(date=self.day, projectId="p", startTime="09:00", endTime="12:00")

    def test_month_and_effective_color(self):
        yellow = dict(self.slot, id="yellow", colorHex="#F1C232")
        inherited = dict(self.slot, id="inherited")
        blue_override = dict(self.slot, id="blue", colorHex="#4a86e8")
        outside_month = dict(yellow, id="outside", date=date(2026, 12, 1))
        assignments = {self.day: [yellow, inherited, blue_override], outside_month["date"]: [outside_month]}
        projects = {"p": {"color": "#f1c232"}}
        self.assertEqual(report.month_assignments(assignments, projects, date(2026, 11, 1), date(2026, 12, 1)),
                         [yellow, inherited])

    def test_proforma_includes_truework_badges_and_keeps_blue_work_on_its_own_line(self):
        blue = config.BLUE_STACK_HEX
        yellow = config.BASIC_COLORS["Κίτρινο"]
        plain = dict(self.slot, id="yellow", colorHex=yellow, employeeId="e")
        branded = dict(plain, id="branded", colorHex=blue, employeeId="e2",
                       notes=placement_company.combine_notes("", "truework"))
        other_companies = [
            dict(branded, id=name, notes=placement_company.combine_notes("", name))
            for name in ("next_step", "globe_williams", "manifest", "")
        ]
        rows = [plain, branded, *other_companies]
        selected = report.month_assignments({self.day: rows}, {}, date(2026, 11, 1), date(2026, 12, 1))
        self.assertEqual(selected, [plain, branded])
        shifts = report.month_shifts(selected, {"e": "Άννα", "e2": "Ελένη"}, [])
        groups = report.proforma_groups(shifts)
        self.assertEqual({key[2] for key in groups}, {"Μεμονωμένο", "Υαλοπίνακες · Μεμονωμένο"})
        self.assertEqual(sum(shift.estimated_minutes for shift in shifts), 360)

    def test_a_staffed_shift_keeps_an_open_position_until_it_is_filled(self):
        note = record_assignment_absence("Σημείωση", "Μαρία")
        self.assertEqual(note, record_assignment_absence(note, "Μαρία"))
        staffed = dict(self.slot, id="a", employeeId="e1")
        vacancy = dict(self.slot, id="b", employeeId="", notes=note)
        people = {"e1": "Ελένη", "e2": "Νίκος"}
        [shift] = report.month_shifts([staffed, vacancy], people, [])
        self.assertEqual((shift.status, shift.vacancies, shift.absences), (report.PARTIAL, 1, {"Μαρία"}))
        [filled] = report.month_shifts([staffed, dict(vacancy, employeeId="e2")], people, [])
        self.assertEqual((filled.status, filled.absences, filled.replacements), (report.COVERED, {"Μαρία"}, {"Νίκος"}))

    def test_attendance_and_leave_are_linked_to_the_original_slot(self):
        assignment = dict(self.slot, id="a", employeeId="e")
        record = dict(assignment_id="a", project_id="p", employee_id="e", employee_name="Μαρία",
                      work_date=str(self.day), did_work=False)
        people = {"e": "Μαρία", "cover": "Ελένη"}
        leave = dict(employeeId="e", startDate=self.day, endDate=self.day)
        [absent] = report.month_shifts([assignment], people, [], [record])
        self.assertEqual((absent.status, absent.absences), (report.UNSTAFFED, {"Μαρία"}))
        [scheduled_on_leave] = report.month_shifts([assignment], people, [leave])
        self.assertEqual(scheduled_on_leave.status, report.UNSTAFFED)
        [present] = report.month_shifts([assignment], people, [leave], [dict(record, did_work=True)])
        self.assertEqual((present.status, present.absences), (report.COVERED, set()))
        replacement = dict(assignment, employeeId="cover")
        [pending] = report.month_shifts([replacement], people, [], [record])
        self.assertEqual((pending.status, pending.workers), (report.ATTENDANCE_PENDING, set()))
        replacement_record = dict(record, employee_id="cover", employee_name="Ελένη", did_work=True, worked_minutes=91)
        [covered] = report.month_shifts([replacement], people, [], [record, replacement_record])
        self.assertEqual((covered.status, covered.absences, covered.replacements),
                         (report.COVERED, {"Μαρία"}, {"Ελένη"}))
        unrelated, unmatched = report.month_shifts([dict(assignment, projectId="other")], people, [], [record])
        self.assertEqual((unrelated.status, unrelated.absences), (report.COVERED, set()))
        self.assertEqual((unmatched.status, unmatched.absences), (report.UNLINKED_ATTENDANCE, {"Μαρία"}))

    def test_cancelled_and_pending_shifts_are_separate_from_vacancies(self):
        rows = [
            dict(self.slot, id="a", employeeId="", is_cancelled=True, cancel_reason="Κλειστό"),
            dict(self.slot, id="b", employeeId="", notes="[Επιβεβαίωση πελάτη: αναμονή]"),
        ]
        self.assertCountEqual([shift.status for shift in report.month_shifts(rows, {}, [])],
                              [report.CANCELLED, report.PENDING])

    def test_proforma_uses_exact_stadium_attendance_for_hours_and_people(self):
        rows = [
            dict(self.slot, id="a", employeeId="e1", recurring_id="r", notes=placement_hours.combine_notes("", 2)),
            dict(self.slot, id="b", employeeId="e2"),
            dict(self.slot, id="c", employeeId=""),
            dict(self.slot, id="d", employeeId="e3"),
            dict(self.slot, id="e", employeeId="e4", notes=placement_hours.combine_notes("", 0)),
        ]
        recorded = [
            dict(assignment_id="a", project_id="p", employee_id="e1", work_date=self.day, worked_minutes=91),
            dict(assignment_id="d", project_id="p", employee_id="e3", work_date=self.day, did_work=False),
        ]
        [shift] = report.month_shifts(rows, {"e1": "Μαρία", "e2": "Ελένη", "e3": "Νίκος", "e4": "Άννα"}, [], recorded)
        self.assertEqual((shift.kind, shift.status), ("Τακτικό", report.ATTENDANCE_PENDING))
        self.assertEqual((shift.scheduled_minutes, shift.actual_minutes, shift.estimated_minutes), (900, 91, 0))
        self.assertEqual((shift.workers, shift.absences, shift.unrecorded_slots), ({"Μαρία"}, {"Νίκος"}, 2))

    def test_proforma_groups_regular_and_periodic_work_and_excludes_cancelled_or_pending(self):
        link = {"task_id": str(UUID(int=1)), "visit_id": str(UUID(int=2)), "name": "Υαλοπίνακες"}
        rows = [
            dict(self.slot, id="a", employeeId="e", recurring_id="r"),
            dict(self.slot, id="b", employeeId="e", notes=periodic_visits.combine_notes("", link)),
            dict(self.slot, id="c", employeeId="e", date=date(2026, 11, 29), recurring_id="r"),
            dict(self.slot, id="d", employeeId="e", startTime="13:00", endTime="17:00", is_cancelled=True),
            dict(self.slot, id="e", employeeId="e", notes="[Επιβεβαίωση πελάτη: αναμονή]"),
            dict(self.slot, id="f", employeeId="e", startTime="23:00", endTime="03:00", is_general=True),
        ]
        shifts = report.month_shifts(rows, {"e": "Ελένη"}, [])
        grouped = report.proforma_groups(shifts)
        self.assertEqual(len(shifts), 6)
        self.assertEqual({key[2] for key in grouped}, {"Τακτικό", "Περιοδική επίσκεψη · Υαλοπίνακες", "Γενικός καθαρισμός"})
        self.assertEqual(len(grouped[("p", "", "Τακτικό")]), 2)
        self.assertEqual(grouped[("p", "", "Γενικός καθαρισμός")][0].scheduled_minutes, 240)

    def test_stadium_shift_awaits_attendance_while_other_projects_keep_estimates(self):
        projects = {"p": {"name": "Πριν τον αγώνα", "color": "#f1c232"}, "other": {"name": "Γραφεία", "color": "#f1c232"}}
        stadium = dict(self.slot, id="a", employeeId="e", notes=placement_hours.combine_notes("", 2))
        other = dict(self.slot, id="b", employeeId="e", projectId="other")
        other_shift, stadium_shift = report.month_shifts([stadium, other], {"e": "Ελένη"}, [], projects=projects)
        self.assertEqual((stadium_shift.status, stadium_shift.actual_minutes, stadium_shift.estimated_minutes),
                         (report.ATTENDANCE_PENDING, 0, 0))
        self.assertEqual((other_shift.status, other_shift.estimated_minutes), (report.COVERED, 180))

    def test_historical_attendance_with_no_matching_assignment_keeps_actual_hours(self):
        rows = [
            dict(assignment_id="a", project_id="p", employee_id="e1", employee_name="Μαρία",
                 work_date=self.day, worked_minutes=120, arrival="09:00:00", departure="11:00:00"),
            dict(assignment_id="b", project_id="p", employee_id="e2", employee_name="Ελένη",
                 work_date=self.day, worked_minutes=75, arrival="09:15:00", departure="10:30:00"),
        ]
        [shift] = report.month_shifts([], {}, [], rows)
        self.assertEqual((shift.workers, shift.actual_minutes), ({"Μαρία", "Ελένη"}, 195))
        self.assertEqual((shift.schedule, shift.status), ("—", report.UNLINKED_ATTENDANCE))
        self.assertFalse(shift.has_schedule)
        self.assertEqual(shift.attendance, rows)
        self.assertEqual(list(report.proforma_groups([shift]).values()), [[shift]])
