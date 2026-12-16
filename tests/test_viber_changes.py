from copy import deepcopy
from datetime import date
import unittest
from unittest.mock import Mock

import viber_changes


class ViberChangesTests(unittest.TestCase):
    def setUp(self):
        self.shift = {"project_id": "p1", "ids": ["a"], "label": "Έργο",
                      "fields": {"Ωράριο": "*09:00 - 12:00*", "Προσωπικό": "*Άννα*"}}
        self.previous = {"shifts": {"09": self.shift}, "leaves": {}}

    def test_ambiguous_moved_shifts_are_listed_without_guessing_a_replacement(self):
        after = {"shifts": {"10": self.shift, "12": self.shift}, "leaves": {}}
        blocks = viber_changes.message_blocks(self.previous, after)
        self.assertEqual(len(blocks), 3)
        self.assertIn("Αφαιρέθηκε", blocks[0])
        self.assertTrue(all("Νέα βάρδια" in block for block in blocks[1:]))

    def test_leave_changes_are_included_and_id_only_changes_are_ignored(self):
        after = deepcopy(self.previous)
        after["shifts"]["09"]["ids"] = ["new-id"]
        after["leaves"] = {"e1": ["Άννα (Αντικαταστάτης: Ελένη)"]}
        block, = viber_changes.message_blocks(self.previous, after)
        self.assertIn("Άννα (Αντικαταστάτης: Ελένη)", block)

    def test_stale_publication_revision_is_not_confirmed(self):
        client = Mock()
        query = client.table.return_value.update.return_value
        query.eq.return_value = query
        query.execute.return_value.data = []
        day = date(2026, 12, 16)
        self.assertFalse(viber_changes.save_publication(client, "Admin", day, self.previous, {"revision": "old"}))
        self.assertEqual([call.args for call in query.eq.call_args_list],
                         [("owner", "Admin"), ("work_date", "2026-12-16"), ("revision", "old")])
