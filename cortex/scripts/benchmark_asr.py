"""Run on consented audio only. Manifest JSONL: {audio,reference,category}. Reports normalized WER and wall time; no remote calls."""

import json
import re
import sys
import time
import unicodedata

from cortex import speech


def words(s):
    return re.sub(r"[^\w\s\u0980-\u09ff]", " ", unicodedata.normalize("NFC", s).casefold()).split()


def distance(a, b):
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(cur[-1] + 1, prev[j] + 1, prev[j - 1] + (x != y)))
        prev = cur
    return prev[-1]


def main():
    aggregate = {}
    with open(sys.argv[1], encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            t = time.perf_counter()
            s = speech.transcribe(r["audio"])
            seconds = time.perf_counter() - t
            a = words(r["reference"])
            b = words(" ".join(x["text"] for x in s))
            errors = distance(a, b)
            cat = r.get("category", "unknown")
            n = aggregate.setdefault(cat, [0, 0, 0.0])
            n[0] += errors
            n[1] += len(a)
            n[2] += seconds
            print(json.dumps({"category": cat, "wer": errors / max(1, len(a)), "seconds": round(seconds, 2)}))
    print(
        json.dumps(
            {k: {"wer": v[0] / max(1, v[1]), "reference_words": v[1], "seconds": v[2]} for k, v in aggregate.items()},
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
