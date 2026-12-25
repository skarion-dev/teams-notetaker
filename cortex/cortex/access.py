"""Who can see what, as SQL conditions so that every read is scoped by the database itself.

The role and the grants are those in the database at the time of the request. Aliases used inside the conditions
start with "v", so a caller's alias must not.
"""

from dataclasses import dataclass

ROLES = ("none", "member", "manager", "admin")


@dataclass(frozen=True)
class Person:
    id: str
    name: str
    role: str


SYSTEM = Person("system", "system", "admin")
ADMIN_TOKEN = Person("admin-token", "Administrator token", "admin")


def granted(who, candidate):
    """A member's grant on the candidate whose id is the SQL expression `candidate`, directly or by department."""
    sql = (
        f"EXISTS(SELECT 1 FROM grants vg WHERE vg.user_id=? AND ((vg.kind='candidate' AND vg.value={candidate}) OR "
        f"(vg.kind='department' AND EXISTS(SELECT 1 FROM candidates vc WHERE vc.id={candidate} "
        "AND vc.department=vg.value AND vc.department!=''))))"
    )
    return sql, [who.id]


def visible(who, m="m"):
    """The condition on a communications alias."""
    if who.role == "admin":
        return "(1)", []
    record = (
        f"EXISTS(SELECT 1 FROM grants vg WHERE vg.user_id=? AND vg.kind='communication' AND vg.value={m}.id)",
        [who.id],
    )
    if who.role == "manager":
        return f"({m}.restricted=0 OR {record[0]})", record[1]
    if who.role == "member":
        confirmed = f"SELECT 1 FROM links vl WHERE vl.communication_id={m}.id AND vl.reviewed=1"
        candidate, args = granted(who, "vl.candidate_id")
        sql = f"({record[0]} OR ({m}.restricted=0 AND EXISTS({confirmed}) AND NOT EXISTS({confirmed} AND NOT {candidate})))"
        return sql, record[1] + args
    return "(0)", []


def candidate_visible(who, c="c"):
    """The condition on a candidates alias."""
    if who.role in ("admin", "manager"):
        return "(1)", []
    if who.role == "member":
        sql, args = granted(who, f"{c}.id")
        return f"({sql})", args
    return "(0)", []


def analysis_visible(who, m="m"):
    """An analysis draws on other records (see worker.process). It is shown only to someone who can see them all."""
    if who.role == "admin":
        return "(1)", []
    seen, args = visible(who, "vm")
    sql = (
        f"(NOT EXISTS(SELECT 1 FROM analysis_sources va WHERE va.communication_id={m}.id AND NOT EXISTS("
        f"SELECT 1 FROM communications vm WHERE vm.id=va.source_id AND {seen})))"
    )
    return sql, args


def commitment_visible(who, k="k"):
    """A commitment kept through a later analysis still depends on what the earlier one drew on.

    This is in addition to the conditions on its record: visible() and analysis_visible().
    """
    if who.role == "admin":
        return "(1)", []
    seen, args = visible(who, "vm")
    sql = (
        f"(NOT EXISTS(SELECT 1 FROM json_each(coalesce({k}.sources,'[]')) vs WHERE NOT EXISTS("
        f"SELECT 1 FROM communications vm WHERE vm.id=vs.value AND {seen})))"
    )
    return sql, args


def history_source(cid, m="m"):
    """Whether a record's summary may be used to analyse record `cid`.

    It must not be restricted, and its confirmed candidates must all be confirmed for `cid`. The same holds for
    whatever its own analysis drew on, which must also still have a confirmed candidate.
    """

    def allowed(a):
        return (
            f"{a}.restricted=0 AND NOT EXISTS(SELECT 1 FROM links vl WHERE vl.communication_id={a}.id AND vl.reviewed=1 "
            "AND vl.candidate_id NOT IN (SELECT candidate_id FROM links WHERE communication_id=? AND reviewed=1))"
        )

    sql = (
        f"({allowed(m)} AND NOT EXISTS(SELECT 1 FROM analysis_sources va WHERE va.communication_id={m}.id "
        f"AND va.source_id!=? AND NOT EXISTS(SELECT 1 FROM communications vm WHERE vm.id=va.source_id AND {allowed('vm')} "
        "AND EXISTS(SELECT 1 FROM links vl WHERE vl.communication_id=vm.id AND vl.reviewed=1))))"
    )
    return sql, [cid, cid, cid]
