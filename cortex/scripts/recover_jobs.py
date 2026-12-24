"""Run ONLY after stopping every worker. Recover interrupted jobs explicitly."""

from cortex import store

store.init()
with store.db() as c:
    rows = c.execute("SELECT communication_id FROM jobs WHERE state='running'").fetchall()
    for r in rows:
        c.execute("UPDATE jobs SET state='queued',updated=? WHERE communication_id=?", (store.now(), r[0]))
        c.execute("UPDATE communications SET status='queued',updated=? WHERE id=?", (store.now(), r[0]))
        store.audit(c, "admin", "recover_job", r[0])
print("Recovered", len(rows), "jobs")
