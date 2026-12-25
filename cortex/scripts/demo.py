"""Synthetic example, no real candidate data. Run from the cortex/ folder: python -m scripts.demo"""

from pathlib import Path

from cortex import store, worker

store.init()
store.put_candidate(
    {
        "id": "DEMO-001",
        "name": "Demo Candidate",
        "email": "candidate@example.invalid",
        "aliases": ["Demo"],
        "owner": "Demo AM",
    }
)
cid, _ = store.ingest(
    source="demo",
    external_id="demo-v2",
    title="Synthetic candidate follow-up",
    kind="meeting",
    consent="confirmed",
    participants=["candidate@example.invalid"],
    original=Path("fixtures/banglish.vtt").read_text(encoding="utf-8"),
)
if cid is None:
    raise SystemExit("The demo record was deleted earlier and is not imported again.")
worker.process_one()
store.review_link(cid, "DEMO-001", True)
print("Synthetic record:", cid, "status:", store.get(cid)["status"])
