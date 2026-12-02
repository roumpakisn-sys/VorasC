from importlib.util import find_spec
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import employee_directory as directory


NEW_ID = "c488c0d3-cf3f-4d53-ab84-8a00db1b4f33"
PERSON = dict(id="existing", name="Άννα Δοκιμή", position="ΕΠΟΠΤΗΣ",
              phone="6900000001", id_number="ΤΕΣΤ 001", status="Ενεργός",
              is_external_crew=False, updated_at="2026-12-01T10:00:00+00:00")


def request(operation, employee_id, row=PERSON, **changes):
    first, last = row["name"].split(" ", 1)
    fields = {key: row.get(key) for key in ("position", "phone", "id_number", "status", "is_external_crew")}
    fields.update(first_name=first, last_name=last)
    fields.update(changes)
    return dict(operation=operation, employee_id=employee_id, fields=fields,
                request_id="attempt-1", version=directory._version(row))


class DirectoryTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.table = self.client.table.return_value
        self.read = self.table.select.return_value.eq.return_value.limit.return_value.execute
        self.duplicates = self.table.select.return_value.order.return_value.range.return_value.execute
        self.duplicates.return_value.data = []

    def test_selects_only_directory_fields(self):
        row, = directory.directory_rows([dict(PERSON, private_field="hidden")])
        self.assertEqual(row["id"], PERSON["id"])
        self.assertNotIn("private_field", row)
        self.assertEqual(directory.directory_rows([{"id": "blank", "name": " "}]), [])

    def test_add_and_retry_use_the_same_employee_id(self):
        self.read.return_value.data = []
        saved = dict(PERSON, id=NEW_ID)
        self.table.insert.return_value.execute.return_value.data = [saved]
        payload = request("add", NEW_ID)
        self.assertEqual(directory.save_employee(self.client, payload), (saved, None))
        self.read.return_value.data = [saved]
        self.assertEqual(directory.save_employee(self.client, payload), (saved, saved))
        self.table.insert.assert_called_once()

    def test_edit_compares_current_values_and_saves_only_editable_fields(self):
        self.read.return_value.data = [PERSON]
        self.duplicates.return_value.data = [PERSON]
        patched = dict(PERSON, phone="6900000002")
        query = self.table.update.return_value
        query.eq.return_value = query
        query.execute.return_value.data = [patched]
        self.assertEqual(directory.save_employee(
            self.client, request("edit", PERSON["id"], phone=patched["phone"]),
        ), (patched, PERSON))
        self.assertNotIn("id", self.table.update.call_args.args[0])
        query.eq.assert_any_call("id", PERSON["id"])
        query.eq.assert_any_call("updated_at", PERSON["updated_at"])

    def test_stale_edit_checks_the_database_before_writing(self):
        self.read.return_value.data = [dict(PERSON, phone="other-user")]
        with self.assertRaisesRegex(directory.EmployeeSaveError, "έχουν αλλάξει"):
            directory.save_employee(self.client, request("edit", PERSON["id"], phone="6900000003"))
        self.table.update.assert_not_called()

    def test_duplicate_identity_and_unconfirmed_add_report_errors(self):
        self.read.return_value.data = []
        self.duplicates.return_value.data = [PERSON]
        payload = request("add", NEW_ID, first_name="Νέα")
        with self.assertRaisesRegex(directory.EmployeeSaveError, "αριθμός ταυτότητας"):
            directory.save_employee(self.client, payload)
        self.table.insert.assert_not_called()
        self.duplicates.return_value.data = []
        self.table.insert.return_value.execute.side_effect = TimeoutError
        with self.assertRaisesRegex(directory.EmployeeSaveError, "δεν επιβεβαιώθηκε"):
            directory.save_employee(self.client, payload)
        payload["fields"]["last_name"] = ""
        with self.assertRaisesRegex(directory.EmployeeSaveError, "όνομα και επώνυμο"):
            directory.save_employee(self.client, payload)

    def test_unauthenticated_callback_does_not_save(self):
        st = SimpleNamespace(session_state={directory._COMPONENT_KEY: {"save": request("add", NEW_ID)}})
        with patch.dict("sys.modules", {"streamlit": st, "utils": Mock()}), patch.object(directory, "save_employee") as save:
            directory._on_save()
        save.assert_not_called()

    @unittest.skipUnless(find_spec("streamlit"), "Install Streamlit UI test dependencies")
    def test_directory_mounts_on_supported_streamlit(self):
        from streamlit.testing.v1 import AppTest

        # Streamlit 1.52's AppTest runtime leaves the v2 registry as a mock.
        app = AppTest.from_string("""
from streamlit.components.v2.component_manager import BidiComponentManager
from streamlit.runtime import Runtime
from employee_directory import render

Runtime.instance().bidi_component_registry = BidiComponentManager()
render([])
""").run()
        self.assertEqual(len(app.exception), 0)


if __name__ == "__main__":
    unittest.main()
