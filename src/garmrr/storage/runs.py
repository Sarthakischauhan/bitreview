import json
import time
import uuid
from contextlib import contextmanager


@contextmanager
def run_record(db, path, sha):
    key = uuid.uuid4().hex
    data = {"id": key, "batches": [], "suppressed": [], "status": "interrupted", "published": 0}
    db.execute("""CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, path TEXT, sha TEXT,
                status TEXT,created REAL,report TEXT,published INTEGER DEFAULT 0)""")
    with db:
        db.execute("INSERT INTO runs VALUES(?,?,?,?,?,?,0)", (key, path, sha, "running", time.time(), "{}"))
    try:
        yield data
    except BaseException as exc:
        data.update(status="failed", error=type(exc).__name__)
        raise
    finally:
        with db:
            db.execute(
                "UPDATE runs SET report=?,status=?,published=? WHERE id=?",
                (json.dumps(data), data["status"], data["published"], key),
            )
        print(json.dumps({"run": key, "status": data["status"], "published": data["published"]}), flush=True)
