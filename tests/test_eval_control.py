import unittest

from evals.control import measure


class ControlTest(unittest.TestCase):
    def test_generic_comments_probe_location_credit(self):
        case = {
            "id": "change",
            "base": {"a": "keep\nold", "deleted": "removed"},
            "head": {"b": "new", "a": "keep\nreplacement\nextra"},
            "defects": [{"id": "bug", "path": "a", "lines": [2]}],
        }
        first = measure([case], 1)
        self.assertEqual((first["findings"], first["found"]), (1, 1))
        all_lines = measure([case], None)
        self.assertEqual(all_lines["findings"], 3)
        self.assertEqual(all_lines["duplicates"], 1)
        self.assertEqual(all_lines["unadjudicated"], 1)

    def test_no_added_lines(self):
        case = {"id": "delete", "base": {"a": "old"}, "head": {}, "defects": []}
        self.assertEqual(measure([case], None)["findings"], 0)
