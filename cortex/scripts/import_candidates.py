"""Import authorized CSV: id,name,email,aliases (pipe separated),owner."""

import csv
import sys

from cortex import store

store.init()
with open(sys.argv[1], encoding="utf-8-sig", newline="") as f:
    for row in csv.DictReader(f):
        store.put_candidate(
            {
                "id": row["id"],
                "name": row["name"],
                "email": row.get("email"),
                "owner": row.get("owner"),
                "aliases": [x.strip() for x in row.get("aliases", "").split("|") if x.strip()],
            }
        )
