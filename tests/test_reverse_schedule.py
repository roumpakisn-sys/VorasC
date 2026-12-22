from copy import deepcopy
from dataclasses import replace
from datetime import date, time
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from reverse_schedule import Search, draft, find_slots, receive, snapshot, validate_draft

try:
    from streamlit.testing.v1 import AppTest
except ImportError:
    AppTest = None

DAY = date(2027, 1, 11)
QUERY = Search("p1", (DAY,), 2, 240, 480, 1080, 30, 480)
ROOT = Path(__file__).resolve().parents[1]


def shift(worker="e1", start="08:00", end="12:00", day=DAY, **kwargs):
    return dict(employeeId=worker, startTime=start, endTime=end, date=day, projectId="p1", **kwargs)


def data():
    return dict(employees=[dict(id=f"e{i}", name=f"Άτομο {i}") for i in range(1, 4)],
                assignments=[], leaves=[], rules=[])


def reader(context):
    client = Mock()

    def rpc(name, params):
        if name != "assignment_validation_context":
            raise AssertionError(name)
        return SimpleNamespace(execute=lambda: SimpleNamespace(data=dict(
            **context, employee_ids=params["p_employee_ids"], first=params["p_first"], last=params["p_last"])))

    client.rpc.side_effect = rpc
    table = client.table.return_value
    table.select.return_value.eq.return_value.gte.return_value.lte.return_value.order.return_value = table
    table.execute.return_value = SimpleNamespace(data=[], count=0)
    return client


class FinderTests(unittest.TestCase):
    def setUp(self):
        self.data = data()

    def test_external_first_without_excluding_a_manual_internal_choice(self):
        self.data["employees"][2]["is_external_crew"] = True
        self.data["assignments"] = [shift("e3", "06:00", "08:00")]
        slots = find_slots(QUERY, self.data, [])
        self.assertEqual(slots[0].hours, "08:30–12:30")
        self.assertEqual([p.id for p in slots[0].people], ["e3", "e1", "e2"])
        self.assertTrue(slots[0].people[0].external)
        self.assertEqual(draft(QUERY, slots[0], ["e1", "e2"], "test")["employee_ids"], ["e1", "e2"])

    def test_strict_gap_cancelled_shift_daily_hours_and_ranking(self):
        self.data["assignments"] = [shift(), shift("e2", "07:00", "12:00"),
                                    shift("e3", is_cancelled=True)]
        original = deepcopy(self.data)
        matches = find_slots(QUERY, self.data, [])
        self.assertEqual(matches[0].hours, "12:30–16:30")
        self.assertEqual([p.id for p in matches[0].people], ["e3", "e1"])
        self.assertEqual(len(matches), 25)
        self.assertEqual(self.data, original)
        self.assertEqual(len(next(s for s in matches if s.start == 735).people), 1)

    def test_overnight_boundaries_and_daily_cap(self):
        self.data["assignments"] = [shift("e1", "23:00", "05:00", date(2027, 1, 10)),
                                    shift("e2", "00:05", "02:00", date(2027, 1, 12))]
        q = replace(QUERY, start=1185, end=1425)
        self.assertEqual([p.id for p in find_slots(q, self.data, [])[0].people], ["e3"])

    def test_leave_inactive_windows_and_vacancy(self):
        self.data["employees"][1]["status"] = "Ανενεργός"
        self.data["leaves"] = [dict(employeeId="e1", startDate="2027-01-10", endDate=DAY)]
        self.data["rules"] = [dict(employee_id="e3", scope="weekday", weekday=0, kind="only_available",
                                   start_time="10:00", end_time="15:00")]
        slots = find_slots(QUERY, self.data, [shift("", "08:00", "10:30")])
        self.assertEqual(slots[0].hours, "10:30–14:30")
        self.assertEqual([p.id for p in slots[0].people], ["e3"])
        self.assertEqual(sum(bool(s.people) for s in slots), 3)
        self.assertEqual(find_slots(QUERY, self.data, [shift("", "07:00", "20:00")]), [])

    def test_invalid_queries_and_incomplete_reads_cannot_generate_proposals(self):
        for changes in (dict(days=()), dict(start=1090), dict(duration=700), dict(limit=120)):
            with self.assertRaises(ValueError):
                replace(QUERY, **changes)
        client = reader(self.data)
        client.table.return_value.execute.return_value.count = 1
        with self.assertRaises(ValueError):
            snapshot(client, QUERY, ["e1"])
        with self.assertRaises(ValueError):
            snapshot(reader(dict(self.data, rules=None)), QUERY, ["e1"])

    def test_handoff_and_recheck_reject_stale_shifts(self):
        slot = find_slots(QUERY, self.data, [])[0]
        payload = draft(QUERY, slot, ["e1", "e2"], "test")
        with self.assertRaises(ValueError):
            draft(QUERY, slot, ["e1", "e1"], "test")
        state = dict(current_user="other", projects=[dict(id="p1")], employees=self.data["employees"])
        self.assertFalse(receive(state, payload, "continuous"))
        state["current_user"] = "test"
        self.assertTrue(receive(state, payload, "continuous"))
        self.assertEqual(state["qa_rc"], 1)
        self.assertEqual(state["qa_form_prefill"]["start_time"], "08:00")
        client = reader(self.data)
        proposed = [shift(), shift("e2")]
        self.assertEqual(validate_draft(client, payload, proposed, self.data), [])
        self.assertTrue(validate_draft(client, payload, proposed[:1], self.data))
        fresh = dict(self.data, assignments=[shift("e1", "11:00", "13:00")])
        self.assertTrue(validate_draft(client, payload, proposed, fresh))
        self.assertTrue(validate_draft(reader(fresh), payload, proposed, self.data))
        client.table.return_value.execute.return_value = SimpleNamespace(data=[shift("")], count=1)
        self.assertTrue(validate_draft(client, payload, proposed, self.data))
        client.rpc.side_effect = RuntimeError
        self.assertTrue(validate_draft(client, payload, proposed, self.data))


@unittest.skipIf(AppTest is None, "Install the UI test dependencies")
class FinderAssetsTests(unittest.TestCase):
    def test_running_server_picks_up_frontend_changes_without_python_reload(self):
        import reverse_schedule_ui as ui

        with TemporaryDirectory() as folder:
            source = Path(folder) / "finder.py"
            for suffix in (".html", ".css", ".js"):
                source.with_suffix(suffix).write_text("old", encoding="utf-8")
            with patch.object(ui, "__file__", str(source)), patch.object(
                ui.st.components.v2, "component", side_effect=lambda name, **assets: (name, assets)
            ) as register:
                previous = ui._component()
                self.assertIs(ui._component(), previous)
                for suffix, content in [(".html", "<button>24ωρο</button>"),
                                        (".css", ".chart {display:grid}"), (".js", "showDay()")]:
                    source.with_suffix(suffix).write_text(content, encoding="utf-8")
                    current = ui._component()
                    self.assertEqual(current[1][suffix[1:]], content)
                    self.assertNotEqual(current[0], previous[0])
                    self.assertIs(ui._component(), current)
                    previous = current
                self.assertEqual(register.call_count, 4)


@unittest.skipIf(AppTest is None, "Install the UI test dependencies")
class FinderPageTests(unittest.TestCase):
    def setUp(self):
        import utils
        self.context = data()
        self.client = reader(self.context)
        self.menu = []
        component = patch("reverse_schedule_ui._component")
        self.component = component.start().return_value
        self.addCleanup(component.stop)

        def menu(**kwargs):
            self.menu[:] = kwargs["menu_options"]
            return "Αντίστροφος Προγραμματισμός" if "Αντίστροφος Προγραμματισμός" in self.menu else self.menu[0]

        mocks = patch.multiple(utils, supabase=self.client, init_data_and_sync=utils.init_undo_stack,
                               setup_shared_ui=menu, save_assignment_batch=Mock())
        mocks.start()
        self.addCleanup(mocks.stop)
        self.app = AppTest.from_file(str(ROOT / "pages/2_Management.py"), default_timeout=15)
        for key, value in dict(authenticated=True, current_user="test", employees=self.context["employees"],
                               projects=[dict(id="p1", name="Έργο")], assignments=[],
                               recurring_patterns=[], leaves=[]).items():
            self.app.session_state[key] = value

    def search(self, count=3, custom=None):
        fields = dict(first=DAY.isoformat(), project="p1", days=[0, 1, 2, 3, 4], count=count,
                      duration=240, until="18:00", gap=30, limit=480)
        fields["from"] = "08:00"
        if custom is not None:
            fields.update(project=None, custom_project=custom)
        self.app.session_state["rf_event"] = dict(action="search", fields=fields, request_id="q")
        self.app.run()
        self.assertFalse(self.app.exception)
        return self.component.call_args.kwargs["data"]["result"]

    def send(self, **details):
        token = self.app.session_state["rf_result"]["payload"]["token"]
        self.app.session_state["rf_event"] = dict(action="transfer", day=DAY.isoformat(), start=480,
                                                  chosen=["e1", "e2", "e3"], token=token, details=details)
        self.app.run()
        self.assertFalse(self.app.exception)

    def test_day_summary_includes_partial_days_and_preserves_previous_results_on_failure(self):
        self.context["employees"][2]["is_external_crew"] = True
        self.context["leaves"].append(dict(employeeId="e2", startDate=DAY, endDate=DAY))
        result = self.search()
        self.assertEqual(len(result["days"]), 5)
        self.assertEqual(result["best"], "2027-01-12")
        first = result["days"][0]["slots"][0]
        self.assertEqual(first["external"], 1)
        self.assertEqual(len(first["team"]), 2)
        self.assertEqual(result["people"][first["team"][0]]["id"], "e3")
        self.client.rpc.side_effect = RuntimeError
        self.assertEqual(self.search(), result)
        self.assertTrue(self.component.call_args.kwargs["data"]["error"])

    def test_daily_schedule_includes_other_crews_vacancies_and_overnight_work(self):
        next_day = date(2027, 1, 12)
        overnight = shift("e1", "23:00", "03:00", id="a", notes="private")
        self.context["assignments"] = [
            overnight, shift("e2", "23:00", "03:00"),
            shift("e3", "08:00", "20:00"), shift("e1", is_cancelled=True)]
        self.app.session_state["assignments_by_date"] = {
            DAY: [overnight, shift("", id="a"), shift("", "08:00", "20:00"),
                  shift("e2", "05:00", "06:00"), shift("", "15:00", "16:00", is_cancelled=True)],
            next_day: [shift("", "06:00", "08:00", next_day)]}
        result = self.search(custom="Άλλο έργο")
        self.assertEqual(result["days"][0]["schedule"], [
            dict(title="Έργο", start=480, end=1200, names=["Άτομο 3"], vacant=1),
            dict(title="Έργο", start=1380, end=1440, names=["Άτομο 1", "Άτομο 2"], vacant=0)])
        self.assertEqual(result["days"][1]["schedule"], [
            dict(title="Έργο", start=0, end=180, names=["Άτομο 1", "Άτομο 2"], vacant=0),
            dict(title="Έργο", start=360, end=480, names=[], vacant=1)])
        self.assertEqual(result["days"][2]["schedule"], [])
        self.client.table.assert_not_called()
        self.assertEqual(self.client.rpc.call_count, 1)

    def test_menu_flag(self):
        with patch("config.REVERSE_SCHEDULE_ENABLED", False):
            self.app.run()
            self.assertNotIn("Αντίστροφος Προγραμματισμός", self.menu)
        self.app.session_state["current_user"] = "TAN"
        self.app.run()
        self.assertNotIn("Αντίστροφος Προγραμματισμός", self.menu)
        self.client.rpc.assert_not_called()

    def test_stale_transfer_and_incomplete_results_never_save(self):
        import utils
        self.search()
        self.context["leaves"].append(dict(employeeId="e1", startDate=DAY, endDate=DAY))
        with patch("streamlit.switch_page") as switch:
            self.send()
            switch.assert_not_called()
        self.assertTrue(self.component.call_args.kwargs["data"]["error"])
        self.assertNotIn("reverse_placement", self.app.session_state)
        self.search(4)
        with patch("streamlit.switch_page") as switch:
            self.send()
            switch.assert_not_called()
        utils.save_assignment_batch.assert_not_called()

    def test_existing_name_reuses_project_and_checks_its_occupied_slots(self):
        self.client.table.return_value.execute.return_value = SimpleNamespace(data=[shift("")], count=1)
        result = self.search(custom="  ΈΡΓΟ ")
        self.assertFalse(result["new_project"])
        self.assertEqual(self.app.session_state["rf_result"]["query"].project, "p1")
        self.assertTrue(all(slot["start"] >= 720 for slot in result["days"][0]["slots"]))
        with patch("streamlit.switch_page") as switch:
            self.send()
            switch.assert_not_called()

    def test_blank_or_ambiguous_names_do_not_start_search(self):
        self.assertIsNone(self.search(custom="  "))
        self.app.session_state["projects"] = [dict(id="p1", name="Έργο"), dict(id="p2", name="Έργο")]
        self.assertIsNone(self.search(custom="Έργο"))
        self.assertIn("λίστα", self.component.call_args.kwargs["data"]["error"])
        self.client.rpc.assert_not_called()

    def test_new_name_and_contact_reach_the_manual_atomic_save(self):
        import placement_details
        import utils
        self.app.session_state["projects"] = []
        result = self.search(custom=" Νέο σημείο ")
        self.assertTrue(result["new_project"])
        self.assertEqual(result["title"], "Νέο σημείο")
        with patch("streamlit.switch_page") as switch:
            self.send(address="Οδός Δοκιμής [Α] 2", contact_phone="001 234", contact_name="Δοκιμή", notes="Πίσω είσοδος")
            switch.assert_called_once_with("pages/1_Gantt_Dashboard.py")
        self.client.table.assert_not_called()
        utils.save_assignment_batch.assert_not_called()
        payload = self.app.session_state["reverse_placement"]
        form = self.add_form(payload)
        self.assertIsNone(form.selectbox(key="qa_proj_1").value)
        self.assertEqual(form.text_input(key="qa_cproj_1").value, "Νέο σημείο")
        self.assertEqual(form.text_input(key="qa_details_1_address").value, "Οδός Δοκιμής [Α] 2")
        self.assertEqual(form.text_input(key="qa_details_1_contact_phone").value, "001 234")
        form.time_input(key="qa_start_1").set_value(time(9))
        next(b for b in form.button if b.label == "✅ Καταχώρηση").click().run()
        self.assertFalse(form.exception)
        call, = form.session_state["save_calls"]
        self.assertEqual(call["project"]["name"], "Νέο σημείο")
        self.assertEqual({row["projectId"] for row in call["new"]}, {call["project"]["id"]})
        for row in call["new"]:
            notes, details = placement_details.split_notes(row["notes"])
            self.assertEqual(details, payload["project_details"])
            self.assertIn("Δοκιμή", notes)
            self.assertIn("Πίσω είσοδος", notes)
        self.assertEqual(validate_draft(self.client, payload, call["new"], self.context), [])
        self.context["assignments"].append(shift())
        self.assertTrue(validate_draft(self.client, payload, call["new"], self.context))

    def test_real_management_to_real_add_form_requires_manual_save(self):
        import utils
        self.search()
        with patch("streamlit.switch_page") as switch:
            self.send()
            switch.assert_called_once_with("pages/1_Gantt_Dashboard.py")
        utils.save_assignment_batch.assert_not_called()
        payload = self.app.session_state["reverse_placement"]
        form = self.add_form(payload)
        self.assertEqual(form.selectbox(key="qa_proj_1").value, "p1")
        next(b for b in form.button if b.label == "✅ Καταχώρηση").click().run()
        self.assertFalse(form.exception)
        self.assertEqual(len(form.session_state["save_calls"]), 1)
        self.assertIn("extra_validation", form.session_state["save_calls"][0])

    def add_form(self, payload):
        form = AppTest.from_file(str(ROOT / "tests/fixtures/gantt_forms_app.py"), default_timeout=15)
        form.session_state["fixture_headless"] = True
        form.session_state["fixture_show_add"] = True
        form.session_state["current_user"] = "test"
        form.run()
        state = {k: form.session_state[k] for k in ("current_user", "projects", "employees", "qa_rc")}
        self.assertTrue(receive(state, payload, "Συνεχόμενες ημέρες"))
        for key in ("qa_rc", "qa_form_prefill", "qa_date_mode"):
            form.session_state[key] = state[key]
        form.run()
        self.assertFalse(form.exception)
        self.assertEqual(form.session_state["save_calls"], [])
        self.assertEqual(form.date_input(key="qa_date_1").value, DAY)
        self.assertEqual(form.multiselect(key="qa_emps_1").value, ["e1", "e2", "e3"])
        self.assertEqual(form.time_input(key="qa_start_1").value, time(8))
        return form
