from datetime import datetime
import unittest
from unittest.mock import Mock

from test_reverse_schedule import DAY, data, reader, shift, AppTest

if AppTest:
    from message_planner import Planner


class State(dict):
    __getattr__ = dict.__getitem__


@unittest.skipUnless(AppTest, "Streamlit required")
class MessageTests(unittest.TestCase):
    def setUp(self):
        self.data = data()
        self.client = reader(self.data)
        self.state = State(current_user="owner", authenticated=True,
                           employees=self.data["employees"], projects=[dict(id="p1", name="Κτίριο")])
        self.save = Mock(return_value=[dict(id="ok")])
        self.flow = Planner("owner")
        self.now = datetime(2027, 1, 11, 8, 30)
        self.fields = dict(project=None, custom_project="Νέο έργο", first=DAY.isoformat(),
                           days=[0], count=2, until="11:00", **{"from": "09:00"})

    def event(self, action, **kwargs):
        return self.flow.handle(dict(action=action, **kwargs), self.state, self.client, self.save, self.now)

    def review(self):
        result = self.event("search", fields=self.fields)["result"]
        self.assertEqual([s["start"] for s in result["days"][0]["slots"]], [540])
        token = result["token"]
        with self.assertRaises(ValueError):
            self.event("save", token=token)
        reviewed = self.event("review", token=token, day=DAY.isoformat(), chosen=["e3", "e2"],
                              start=540, color="Μπλε", details=dict(address="Δρόμος 2", contact_name="Άννα",
                                                                  contact_phone="6900000000"))["review"]
        self.assertEqual(reviewed["names"], ["Άτομο 3", "Άτομο 2"])
        self.save.assert_not_called()
        return dict(token=token, nonce=reviewed["nonce"])

    def test_confirmed_draft_is_one_batch_and_not_replayable(self):
        ticket = self.review()
        self.event("save", **ticket, chosen=["e1"], start=720)
        before, rows = self.save.call_args.args
        self.assertEqual(before, [])
        self.assertEqual([r["employeeId"] for r in rows], ["e3", "e2"])
        project = self.save.call_args.kwargs["project"]
        self.assertEqual(project["name"], "Νέο έργο")
        self.assertEqual({r["projectId"] for r in rows}, {project["id"]})
        self.assertEqual(rows[0]["startTime"], "09:00")
        self.assertEqual(rows[0]["endTime"], "11:00")
        self.assertIn("Δρόμος 2", rows[0]["notes"])
        self.assertIn("6900000000", rows[0]["notes"])
        self.assertIn("Άννα", rows[0]["notes"])
        with self.assertRaises(ValueError):
            self.event("save", **ticket)
        self.save.assert_called_once()

    def test_existing_name_reused_and_conflict_rechecked_on_save(self):
        self.fields["custom_project"] = "κτίριο"
        ticket = self.review()
        self.data["assignments"].append(shift("e2", "11:15", "13:00"))

        def check(before, rows, project, extra_validation):
            self.assertIsNone(project)
            self.assertEqual(rows[0]["projectId"], "p1")
            self.assertTrue(extra_validation(rows, self.data))
            return None

        self.save.side_effect = check
        with self.assertRaises(ValueError):
            self.event("save", **ticket)
        self.assertFalse(self.flow.done)
        self.save.assert_called_once()

    def test_owner_expiry_nonce_and_new_search(self):
        ticket = self.review()
        for user in ("other", "TAN", ""):
            self.state["current_user"] = user
            with self.assertRaises(ValueError):
                self.event("save", **ticket)
        self.state["current_user"] = "owner"
        with self.assertRaises(ValueError):
            self.event("save", token=ticket["token"], nonce="stale")
        self.event("search", fields=self.fields)
        with self.assertRaises(ValueError):
            self.event("save", **ticket)
        self.save.assert_not_called()

    def test_expired_slot_cannot_be_saved(self):
        ticket = self.review()
        self.now = self.now.replace(hour=10)
        with self.assertRaises(ValueError):
            self.event("save", **ticket)
        self.save.assert_not_called()
