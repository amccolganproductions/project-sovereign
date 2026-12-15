"""THE RANK RULE: rooms go to spaces BY RANK (user, 2026-11-30, on the A/B
floors: "Why was the wardrobe space not picked for the council hall? No
reason for that to be the biggest room!"; a steward's chamber bigger than the
solar, bigger than the chapel; corner-tower rooms "MASSIVE in comparison to
the council hall. Why wasn't the council hall placed in one of them?").

Each archetype sizes a storey's SPACES with its own geometry and rolls (its
strips, its drums), so no two castles share a template. The ROLES are then
dealt to those spaces by rank: each top role, in order, takes the largest
space on its storey that can hold it; the roles it displaces take the spaces
the tops left, in rank order, largest first. Nothing is resized, no rng is
drawn, doors stay where they were cut (a door's key follows the role now in
its space), so adjacency follows the spaces: a council and a solar sit side
by side only where the sizes put them there, and a council and its war room
may stand apart (user 11-30: "it's fine for them to be separate sometimes").

THE ORDER (lower first): the council hall, the grandest state room on its
storey where its board fits; the solar (the lord's own chamber), which never
moves into a space larger than the council's on its storey (user 11-30: "I
didn't mean for a solar to be bigger than a council hall") - though a solar
already in a greater tower the council cannot take keeps it rather than
shrinking (the multi-ward's keep, the H-plan's hinge tower: the council's long
room beside the war room has no other taker); the chapel; the great and state
chambers and the war room; the named chambers (guest, lodging, family); the
officers' (the steward's); then the study, wardrobe and closet. Dormitories,
barracks, service rooms and lofts are not dealt: their cots and stores are
counted to their own room, not to a council's.

THE SOLAR IS FREE (user 11-30: "you have these huge tower rooms, why aren't
these used as something like a solar? ... Why does the solar have to be in a
wing?"). Its seat over the hall, in a wing, was an archetype's first
placement (the 09-21 enclosure build), not a law: it takes the largest space
on its storey that holds it after the council, a corner drum or a tower room
as readily as a range cell.

A role FITS a space when it has no role minimum, when the space meets it
(strips.role_min: the council's board run and short side, a bed's group), or
when the space is at least as big both ways as the one it has now. A top
takes its next best space only when nothing can take what its best would
leave; a displaced role no space left can hold may trade with a state room
standing elsewhere (the war room takes the council's long room, the chamber
the war room's: council and war room may then stand apart).

AN ANNEX STAYS WITH ITS SPACE: a garderobe, closet, wardrobe, vestry or
nursery doored to a ranked room is never dealt and serves whichever role is
dealt the room it opens off. A "Lord's" closet left off another role takes
its plain name, and a withdrawing chamber left with no bedchamber beside it
(double court T3 s12: the solar's withdrawing chamber left to the war room)
becomes a study, never a state room's annex.

THE ROUND BOARD (user 11-30: "Drum towers, let the council have a round
table"): a drum 7.6-8.2 m across cannot run the long board, so the council
could never take one larger than its room, and the solar was held down to
the council's size. A shaped space square enough (strips.round_council)
takes the council when its round board fits (role_min "council_round").

THE WATCHING CHAMBER (user 11-30, of the H-plan's and the multi-ward's long
council room beside the war room: "a long corridor sounds fine"): the council
may take the hinge tower or the keep the solar stood in only if something can
take the long room it leaves, and under the proportion law no chamber can.
An antechamber can (a waiting room may be long: Hampton Court's Great
Watching Chamber). So when the council leaves its own room, the solar may take
an antechamber's space, or a chamber it displaced may, and the antechamber
moves into the council's long room as the Watching Chamber (its doors are
the long room's: beside the war room). A storey with no Long Gallery gets
that instead; every H-plan and multi-ward has one on the council's storey,
and two never share one. A waiting room is dealt for nothing else.
"""
from __future__ import annotations

from .geometry import shape_of
from .strips import ASPECT_EXEMPT, ASPECT_MIN, role_min, round_council

RANK = {"council": 0, "solar": 1, "chapel": 2, "great_chamber": 3, "state_chamber": 3, "war_room": 3,
        "guest_chamber": 4, "lodging": 4, "family_chamber": 4,
        "officer_chamber": 5, "steward_room": 5, "study": 6, "wardrobe": 6, "closet": 6}
ANNEX = frozenset({"garderobe", "closet", "wardrobe", "vestry", "nursery"})
# THE WATCHING CHAMBER (see the docstring): the rooms that wait on a state room
WAITING = frozenset({"antechamber"})
# the roles a withdrawing chamber or a closet serves (the solar is a family_chamber)
BEDCHAMBER = frozenset({"family_chamber", "guest_chamber", "lodging", "officer_chamber", "steward_room"})
# a displaced chamber named for the place it stood ("Keep Chamber", "Gate
# Tower Chamber") takes its kind's plain name in the room it is dealt
PLACE_WORDS = ("Tower", "Keep", "Turret", "Gate")
GENERIC = {"state_chamber": "The State Chamber", "guest_chamber": "The Guest Chamber",
           "lodging": "Lodging", "family_chamber": "Bedchamber"}
# what a role carries with it; the rest (rect, poly, yaw, outer, windows...) is the space's
PAYLOAD = ("key", "name", "kind", "beds", "cradles", "owner_cids", "reserved", "privacy",
           "fancy", "role", "was_guest_chamber")


def _role(r: dict) -> str:
    return "solar" if r["key"] == "solar" else r["kind"]


def _dims(r: dict) -> tuple[float, float]:
    x1, y1, x2, y2 = r["rect"]
    return tuple(sorted((x2 - x1, y2 - y1)))


def _fits(role_room: dict, space: dict) -> bool:
    s, l_ = _dims(space)
    if (role_room["kind"] not in ASPECT_EXEMPT and not space.get("poly")
            and s < ASPECT_MIN * l_ - 1e-6):
        return False     # THE PROPORTION LAW (assemble.audit): a chamber in a council's long room
    m = role_min(role_room["kind"])
    if role_room["kind"] == "council" and round_council(space):
        # THE ROUND BOARD (user 11-30: "Drum towers, let the council have a
        # round table"): a drum 7.6-8.2 m across cannot run the long board's
        # 8.4 m but seats the council round one board (castle_plan)
        m = role_min("council_round")
    if m is None or s + 1e-6 >= m[0] and l_ + 1e-6 >= m[1]:
        return True
    s0, l0 = _dims(role_room)
    return s + 1e-6 >= s0 and l_ + 1e-6 >= l0


def _both_ends_doored(space: dict, nbrs: list) -> bool:
    """A rect space the council's board can run along neither way: each axis
    is too short for it, or is doored through both its end walls and too
    short to keep a second grand doorway's clear zone (strips.role_min keeps
    one end's doorway clear; the enfilade great chamber of T4 s21 seated ten).
    A drum's doors stand on its ring, off its furnishing rect: never refused."""
    import math
    from .doors import CLEAR_R
    from .geometry import shared_segment_point
    if space.get("poly"):
        return False
    x1, y1, x2, y2 = space["rect"]
    yaw = math.radians(float(space.get("yaw") or 0.0))
    px, py = space.get("pivot") or ((x1 + x2) / 2, (y1 + y2) / 2)
    ends = set()
    for n in nbrs:
        p = shared_segment_point(space, n)
        if p is None:
            continue
        dx, dy = p[0] - px, p[1] - py          # back into the room's own frame
        x, y = px + dx * math.cos(-yaw) - dy * math.sin(-yaw), py + dx * math.sin(-yaw) + dy * math.cos(-yaw)
        ends |= {e for e, hit in (("x0", x <= x1 + 0.3), ("x1", x >= x2 - 0.3),
                                  ("y0", y <= y1 + 0.3), ("y1", y >= y2 - 0.3)) if hit}
    long_ = role_min("council")[1]
    return all(run < long_ or (run < long_ + CLEAR_R["grand"] and {ax + "0", ax + "1"} <= ends)
               for ax, run in (("x", x2 - x1), ("y", y2 - y1)))


def _tidy_annexes(rooms: list, near) -> None:
    """The annexes left off another role (see AN ANNEX STAYS WITH ITS SPACE)."""
    for r in rooms:
        served = [n for n in near(r) if _role(n) in RANK and n["kind"] not in ANNEX]
        if not served:
            continue
        if "Lord's" in (r.get("name") or "") and not any(n["key"] == "solar" for n in served):
            r["name"] = r["kind"].capitalize()
        if ((r["kind"] == "withdrawing_chamber" or r["key"].startswith("withdrawing"))
                and not any(n["kind"] in BEDCHAMBER for n in served)):
            r["kind"], r["name"] = "study", "The Study"


def deal(rooms: list, doors: list, tops=("council", "solar")) -> int:
    """Deal the ``tops`` roles (and what they displace) to their storey's
    spaces by rank, in place. Returns how many roles changed space."""
    by_key: dict = {}
    nbrs: dict = {}

    def near(r):
        return [by_key[k] for k in nbrs.get(r["key"], ()) if k in by_key]

    def fixed(r):
        return r["kind"] in ANNEX and any(_role(n) in RANK for n in near(r))   # see AN ANNEX

    def link():                               # (keys move with roles: re-read after a deal)
        by_key.clear()
        by_key.update((r["key"], r) for r in rooms)
        nbrs.clear()
        for dd in doors:
            nbrs.setdefault(dd["a"], set()).add(dd["b"])
            nbrs.setdefault(dd["b"], set()).add(dd["a"])

    moved = 0
    for z in sorted({r["z"] for r in rooms}):
        link()
        # the chapel trades only where the archetype deals it (its apse is drawn from it)
        pool = [r for r in rooms if r["z"] == z and _role(r) in RANK and not fixed(r)
                and (_role(r) != "chapel" or "chapel" in tops)]
        top = sorted((r for r in pool if _role(r) in tops), key=lambda r: RANK[_role(r)])
        if not top:
            continue
        # (see THE WATCHING CHAMBER) the waiting rooms, dealt only to fill
        # the council's own room when it has left it
        waits = [r for r in rooms if r["z"] == z and r["kind"] in WAITING and not fixed(r)]
        spaces = pool + waits
        area = {id(r): shape_of(r).area for r in spaces}
        roles = {id(r): {f: r[f] for f in PAYLOAD if f in r} for r in spaces}
        council = next((r for r in rooms if r["z"] == z and r["kind"] == "council"), None)
        by_rank = sorted(pool, key=lambda p: (RANK[_role(p)], -area[id(p)]))

        def picks(i, got):
            """The tops' choices, best first: each takes the largest space it
            fits, the next best only when nothing can take what it leaves."""
            if i == len(top):
                yield dict(got)
                return
            t = top[i]
            left_own = any(v is council and k != id(council) for k, v in got.items())
            free = [s for s in (spaces if _role(t) == "solar" and left_own else pool)
                    if id(s) not in got and _fits(t, s)
                    and (t is not council or s is t or round_council(s)
                         or not _both_ends_doored(s, near(s)))]
            if _role(t) == "solar" and council is not None:
                # a solar never moves into a space larger than the council's; one
                # already in a greater tower the council cannot take (its long
                # room beside the war room has no other taker: the multi-ward's
                # keep, the H-plan's hinge tower) keeps it rather than shrinking
                cap = next((area[s] for s, v in got.items() if v is council), shape_of(council).area)
                free = [s for s in free if area[id(s)] <= cap + 0.05 or s is t] or free
            for s in sorted(free, key=lambda s: (-round(area[id(s)], 1), s is not t)):
                got[id(s)] = t
                yield from picks(i + 1, got)
                del got[id(s)]

        def complete(got):
            """What the tops displaced takes what they left, in rank order; a
            displaced role no space left can hold (a guest chamber in a
            council's long room breaks the proportion law) trades with a state
            room standing elsewhere (the war room takes the long room, the
            chamber the war room's), or the deal is refused."""
            dealt = {id(t) for t in got.values()}
            left = sorted((s for s in spaces if id(s) in dealt and id(s) not in got),
                          key=lambda s: -area[id(s)])
            out = sorted((s for s in spaces if id(s) in got and id(s) not in dealt),
                         key=lambda s: (RANK.get(_role(s), 9), -area[id(s)]))
            more = {}
            for o, s in zip(out, left):
                if o["kind"] in WAITING and s is not council:
                    return None          # a waiting room fills only the council's room
                if _fits(o, s):
                    more[id(s)] = o
                    continue
                free = [p for p in by_rank if RANK[_role(p)] <= 3]
                if s is council:
                    free += sorted(waits, key=lambda p: -area[id(p)])
                p = next((p for p in free if id(p) not in got and id(p) not in dealt
                          and id(p) not in more and _fits(p, s) and _fits(o, p)), None)
                if p is None:
                    return None
                more[id(s)], more[id(p)] = p, o
            return {**got, **more}

        got = next((g for g in map(complete, picks(0, {})) if g is not None), None)
        if got is None:
            continue
        ren = {s["key"]: roles[id(got[id(s)])]["key"] for s in spaces if id(s) in got}
        n0 = moved
        gallery = any(r["z"] == z and r["kind"] == "long_gallery" for r in rooms)
        for s in spaces:
            if id(s) in got and got[id(s)] is not s:
                moved += 1
                for f in PAYLOAD:
                    s.pop(f, None)
                s.update(roles[id(got[id(s)])])
                if (_role(s) not in tops and s["kind"] in GENERIC
                        and any(w in (s.get("name") or "") for w in PLACE_WORDS)):
                    s["name"] = GENERIC[s["kind"]]   # "Keep Chamber" left the keep
                if s["kind"] in WAITING:             # (only ever into the council's room)
                    s["kind"], s["name"] = (("antechamber", "The Watching Chamber") if gallery
                                            else ("long_gallery", "Long Gallery"))
        for dd in doors:
            dd["a"], dd["b"] = ren.get(dd["a"], dd["a"]), ren.get(dd["b"], dd["b"])
        if moved > n0:
            link()
            _tidy_annexes([r for r in rooms if r["z"] == z], near)
    return moved
