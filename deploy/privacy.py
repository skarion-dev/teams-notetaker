"""Which meetings the notetaker never joins by itself: words in their titles, and people or departments.

The lists are edited on the page and kept in one file beside the state. If that file is there but cannot be
read, everything counts as private until the lists are saved again: joining a meeting that should have been
left alone cannot be taken back, missing one can. Standard library only.
"""
import json
import os
import re
import threading

DEFAULT_WORDS = ["hr", "human resources", "legal", "private", "confidential", "disciplinary", "grievance",
                 "performance review", "termination", "payroll"]
MOST, LONGEST = 500, 200  # entries in a list, characters in an entry
UNREADABLE = "The lists of meetings it never joins cannot be read, so it joins none by itself. Save them again."


def _clean(entries):
    """The entries without blanks, extra spaces or repeats, or None if this is not a list of texts."""
    if not isinstance(entries, list) or not all(isinstance(e, str) for e in entries):
        return None
    return list({e.casefold(): e for e in (" ".join(e.split()) for e in entries) if e}.values())


class Privacy:
    def __init__(self, path):
        self.path, self.lock = path, threading.Lock()
        self.error = None
        words, people = DEFAULT_WORDS, []
        try:
            with open(path, encoding="utf-8") as f:
                saved = json.load(f)
            read = (_clean(saved["words"]), _clean(saved["people"]))
            if None in read:
                raise ValueError("not two lists of texts")
            words, people = read
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError):
            self.error = UNREADABLE
        self._use(words, people)

    def _use(self, words, people):
        self.words, self.people = list(words), list(people)
        # Letters and digits around a match mean it is part of another word; "_" and punctuation do not.
        self._titles = [re.compile(r"(?<![^\W_])" + r"\s+".join(map(re.escape, w.casefold().split())) + r"(?![^\W_])")
                        for w in self.words]
        self._people = {p.casefold() for p in self.people}

    def status(self):
        with self.lock:
            return {"words": list(self.words), "people": list(self.people), "error": self.error}

    def save(self, words, people):
        """Keep new lists. Returns what is wrong, or None."""
        words, people = _clean(words), _clean(people)
        if words is None or people is None:
            return "Each list must be lines of text."
        if any(len(x) > MOST or any(len(e) > LONGEST for e in x) for x in (words, people)):
            return f"A list holds at most {MOST} lines of at most {LONGEST} characters."
        with self.lock:
            temp = self.path + ".tmp"
            try:
                with os.fdopen(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w",
                               encoding="utf-8") as f:
                    os.fchmod(f.fileno(), 0o600)  # also when an older temporary file was left behind
                    json.dump({"words": words, "people": people}, f)
                os.replace(temp, self.path)
            except OSError as e:
                return f"Could not save the lists ({type(e).__name__})."
            self._use(words, people)
            self.error = None
        return None

    def title(self, text):
        """Whether a meeting's title marks it private."""
        with self.lock:
            if self.error:
                return True
            text = (text or "").casefold()
            return any(p.search(text) for p in self._titles)

    def person(self, email=None, department=None):
        """Whether this person's meetings are private. An entry with "@" is an email, any other a department."""
        with self.lock:
            if self.error:
                return True
            email, department = (" ".join((x or "").split()).casefold() for x in (email, department))
            return bool((email and "@" in email and email in self._people)
                        or (department and "@" not in department and department in self._people))
