"""A job owns a PR lease. Later deliveries collapse into one pending follow-up."""

import time
import uuid
from dataclasses import dataclass
from garmrr.storage.database import connect

LEASE = 90
ATTEMPTS = 3


@dataclass(frozen=True)
class Job:
    id: int
    installation: int
    repo: str
    number: int
    kind: str
    attempts: int
    lease: str

    @property
    def payload(self):
        return self.installation, self.repo, self.number, self.kind


def enqueue(job, delivery=None):
    with connect() as db, db:
        db.execute("BEGIN IMMEDIATE")
        if (
            delivery
            and not db.execute(
                "INSERT OR IGNORE INTO deliveries VALUES (?,?)", (delivery, time.time())
            ).rowcount
        ):
            return False
        attach(db, job)
        return True


def claim(db):
    now = time.time()
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            """UPDATE jobs SET state=CASE WHEN attempts>=? THEN 'failed' ELSE 'pending' END,
                error='lease expired',lease=NULL WHERE state='running' AND expires<=?""",
            (ATTEMPTS, now),
        )
        row = db.execute(
            """SELECT j.id,j.installation,j.repo,j.number,j.kind,j.attempts FROM jobs j
            WHERE j.state='pending' AND due<=? AND NOT EXISTS
            (SELECT 1 FROM jobs r WHERE r.state='running' AND r.installation=j.installation
            AND r.repo=j.repo AND r.number=j.number) ORDER BY j.id LIMIT 1""",
            (now,),
        ).fetchone()
        if not row:
            return None
        token = uuid.uuid4().hex
        db.execute(
            "UPDATE jobs SET state='running', attempts=attempts+1,lease=?,expires=? WHERE id=?",
            (token, now + LEASE, row[0]),
        )
        return Job(*row[:-1], row[-1] + 1, token)


def renew(db, job):
    with db:
        return (
            db.execute(
                "UPDATE jobs SET expires=? WHERE id=? AND lease=? AND state='running'",
                (time.time() + LEASE, job.id, job.lease),
            ).rowcount
            == 1
        )


def finish(db, job, error=None):
    state = "done" if error is None else ("failed" if job.attempts >= ATTEMPTS else "pending")
    with db:
        db.execute(
            "UPDATE jobs SET state=?,error=?,lease=NULL,due=? WHERE id=? AND lease=?",
            (state, error, time.time() + 2**job.attempts, job.id, job.lease),
        )


def attach(db, job):
    pending = db.execute(
        "SELECT id FROM jobs WHERE installation=? AND repo=? AND number=? AND kind=? AND state='pending'",
        job,
    ).fetchone()
    if pending:
        return pending[0]
    return db.execute("INSERT INTO jobs(installation,repo,number,kind) VALUES (?,?,?,?)", job).lastrowid


def track_delivery(job, delivery):
    # One atomic mapping lets Cloudflare poll without scheduling the same job twice.
    with connect() as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS receipts(delivery TEXT PRIMARY KEY, job INTEGER NOT NULL)")
        row = db.execute(
            "SELECT state, jobs.id FROM receipts JOIN jobs ON receipts.job=jobs.id WHERE delivery=?", (delivery,)
        ).fetchone()
        if row:
            state, previous = row
            if state == "failed":
                # Recover all coalesced receipts together. Cap recovery so a permanent
                # failure still reaches the dead-letter queue instead of looping.
                db.execute("CREATE TABLE IF NOT EXISTS recovered_jobs(job INTEGER PRIMARY KEY)")
                if not db.execute("SELECT 1 FROM recovered_jobs WHERE job=?", (previous,)).fetchone():
                    replacement = attach(db, job)
                    db.execute("INSERT OR IGNORE INTO recovered_jobs VALUES (?)", (replacement,))
                    db.execute("UPDATE receipts SET job=? WHERE job=?", (replacement, previous))
                    return "pending"
            return state
        db.execute("INSERT INTO receipts VALUES (?,?)", (delivery, attach(db, job)))
        return "pending"
