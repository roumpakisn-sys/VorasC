from datetime import date
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.parse import quote

import gantt_time_drag as drag


DAY = date(2026, 12, 2)


class GanttTimeDragTests(unittest.TestCase):
    def setUp(self):
        self.row = dict(id="one", employeeId="e", projectId="p", date=DAY,
                        startTime="08:00:00", endTime="12:00:00", arrivalTime="07:45:00", notes="δοκιμή")
        self.roster = [self.row, dict(self.row, id="two", employeeId="e2", notes="άλλη σημείωση")]
        self.group = dict(Project="Έργο", Date=DAY, StartTime="08:00", EndTime="12:00",
                          ArrivalTime="07:45", AssignmentIds=["one", "two"])
        self.groups = {"group": self.group}

    def event(self, mode, delta):
        revision = drag.drag_metadata(self.groups, self.roster)["group"]["revision"]
        return drag.DROP_PREFIX + quote(json.dumps({
            "token": "token", "mode": mode, "delta": delta, "bar": "bar", "revision": revision,
        }))

    def plan(self, event, roster=None):
        return drag.plan_change(event, "token", {"bar": "group"}, self.groups, roster or self.roster)

    def test_move_retains_crew_and_shifts_arrival_with_the_bar(self):
        _, before, after = self.plan(self.event("move", 60))
        self.assertEqual(before, self.roster)
        self.assertEqual(after, [dict(row, startTime="09:00", endTime="13:00", arrivalTime="08:45")
                                 for row in self.roster])

    def test_resize_changes_only_end_including_an_overnight_end(self):
        _, _, after = self.plan(self.event("resize", 13 * 60))
        self.assertEqual(after, [dict(row, endTime="01:00") for row in self.roster])
        with self.assertRaisesRegex(ValueError, "εκτός των ορίων"):
            self.plan(self.event("resize", -4 * 60))
        with self.assertRaises(ValueError):
            self.plan(self.event("move", 3))

    def test_stale_roster_and_cancelled_bar_cannot_be_moved(self):
        event = self.event("move", 60)
        with self.assertRaisesRegex(ValueError, "Η μπάρα άλλαξε"):
            self.plan(event, [dict(self.row, notes="edited"), self.roster[1]])
        self.group["is_cancelled"] = True
        self.assertEqual(drag.drag_metadata(self.groups, self.roster), {})
        with self.assertRaises(ValueError):
            self.plan(event)

    def test_warnings_include_allowed_overlaps_but_not_adjacent_or_original_rows(self):
        _, before, after = self.plan(self.event("move", 60))
        overlap = dict(self.row, id="overlap", projectId="other", startTime="12:00", endTime="14:00")
        adjacent = dict(overlap, id="adjacent", startTime="13:00", endTime="14:00")
        context = dict(assignments=[self.row, overlap, adjacent],
                       employees=[{"id": "e", "name": "Δοκιμή"}])
        self.assertEqual(drag.staff_overlaps(before, after, context, {"other": {"name": "Άλλο"}}),
                         ["Δοκιμή · Άλλο · 02/12 12:00–14:00"])

    def test_preview_requires_confirmation_before_persisting(self):
        cancel, confirm = Mock(), Mock()
        cancel.button.return_value = False
        confirm.button.return_value = False
        ui = SimpleNamespace(session_state={}, dialog=lambda _: lambda f: f,
                             write=Mock(), caption=Mock(), warning=Mock(), error=Mock(),
                             columns=lambda _: (cancel, confirm), toast=Mock(), rerun=Mock())
        context = dict(assignments=[], employees=[], rules=[], leaves=[])
        save = Mock(return_value=[self.row])
        first = self.event("move", 60)
        with (patch.dict("sys.modules", {"streamlit": ui}),
              patch.object(drag, "load_context", return_value=context),
              patch.object(drag, "validate_changes", return_value=[])):
            action = lambda event: drag.open_preview(
                event, "token", {"bar": "group"}, self.groups, self.roster, object(), {}, save, Mock(),
            )
            action(first)
            save.assert_not_called()
            confirm.button.return_value = True
            action(first)
            save.assert_not_called()
            action(self.event("resize", 60))
        save.assert_called_once()

    def test_export_removes_drag_controls_and_bar_attributes(self):
        original = "<a id='bar'>Βάρδια</a>"
        live = original.replace(" id=", " data-gantt-time='revision' id=") + drag.controls("token")
        self.assertEqual(drag.without_controls(live), original)
