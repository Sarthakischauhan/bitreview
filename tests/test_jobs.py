import os
import tempfile
import unittest
from unittest.mock import patch

from garmrr.repositories.jobs import claim, enqueue, renew, finish
from garmrr.repositories.database import connect


class Jobs(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.enterContext(patch.dict(os.environ, STATE_DB=folder.name + "/state.db"))
        self.pr = (3, "owner/repo", 8, "review")

    def test_restart_and_delivery_replay(self):
        self.assertTrue(enqueue(self.pr, "one"))
        with connect() as db:
            first = claim(db)
        self.assertFalse(enqueue(self.pr, "one"))
        with connect() as db:
            self.assertIsNone(claim(db))
            db.execute("update jobs set expires=0")
            db.commit()
            retry = claim(db)
            self.assertEqual(retry.attempts, 2)
            self.assertFalse(renew(db, first))
            finish(db, first)
            self.assertTrue(renew(db, retry))

    def test_parallel_different_pr_serial_same_pr(self):
        enqueue(self.pr)
        with connect() as db:
            first = claim(db)
            enqueue(self.pr)
            enqueue((3, "owner/repo", 9, "review"))
            self.assertEqual(claim(db).number, 9)
            self.assertIsNone(claim(db))
            finish(db, first)
            self.assertEqual(claim(db).number, 8)

    def test_failure_budget(self):
        enqueue(self.pr)
        with connect() as db:
            for i in range(3):
                finish(db, claim(db), "TimeoutError")
                db.execute("update jobs set due=0")
                db.commit()
            self.assertIsNone(claim(db))
            self.assertEqual(db.execute("select state from jobs").fetchone()[0], "failed")

    def test_failed_delivery_recovers_once_for_all_receipts(self):
        from garmrr.repositories.jobs import track_delivery

        for key in ("one", "two"):
            self.assertEqual(track_delivery(self.pr, key), "pending")
        with connect() as db:
            def fail():
                with db:
                    db.execute("update jobs set state='failed' where state='pending'")
            fail()
            self.assertEqual(track_delivery(self.pr, "one"), "pending")
            self.assertEqual(track_delivery(self.pr, "two"), "pending")
            self.assertEqual(db.execute("select count(*) from jobs").fetchone()[0], 2)
            fail()
            self.assertEqual(track_delivery(self.pr, "one"), "failed")
            self.assertIsNone(claim(db))
