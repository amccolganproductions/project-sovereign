"""OPENING CRIMES - the forge-time makers of the whodunnit opening hooks (crime-flow Phase H; the
user, 12-01 D2: "one opening crime in week 1, mostly whodunnits", the known-culprit steward skim one
option). db/opening_hook.py deals the kind (plan) at the forge and, at the dawn of Day 2 (the keep is built
by then), its make_pending calls `make` here, which makes the crime TRUE in the graph:

  chest_short       coin gone from the seat's treasury chest in the night of Day 1-2, opened with a
                    SECRET smith-cut key (treasury_chest.secret_copy) by a soul of the household with
                    a motive - never the chancellor, never a public key holder: the steward and the
                    chancellor, who carry the office keys, stay the open suspects. Found by the
                    chancellor at his count on Day 2.
  strongbox_forced  the strongbox of a notable of the keep forced the same night
                    (burglary.force_strongbox); one servant up in the night glimpsed a figure
                    (saw_unknown: the descriptor is the thief's own look, read on demand). Found by
                    the victim himself.
  chamber_theft     a thing of value taken from the lord's own chamber on Day 2 (minted for him when he
                    owns none), kept by the thief in his own keeping, where a search of his chamber
                    finds it (search.search_room; tied to the case through the trail's `items`).
                    Found by the lord's page (else his chamberlain, else a chambermaid).

THE KNOWLEDGE RULES (the whole point of a whodunnit; showH's EVIDENCE LEAK):
  - the doer holds the deed 'did'; the discoverer 'pieced_unknown' - NEVER 'evidence' / 'told' / 'saw',
    each of which names the doer to every reader (render_known, known_lines, react, word_spread,
    deeds_api, the suspects lists); a witness 'saw_unknown'. Nobody else knows at the forge.
  - the discoverer BRINGS it (word.send_word, his own strict word, Day 3 09:00, the deed id): the lord
    hears it from a teller who holds it *_unknown, so deeds.heard_via makes it 'told_unknown' - he
    learns THAT it happened, never WHO. Its delivery surfaces the hook (word._surface_opening_crime).
  - the ledger names no one: the chest's draw is written with no `by` and the trail has no record.
  - every fact (the word's, the hook's) is DATA - what was found, where, when, the sum or the thing -
    never the doer; the hook's meta and cast name the discoverer and the wronged, never the thief.
  - every pick is keyed on the lord (random.Random(f"opening-hook:{pid}:...")): no global stream.
  - auto-commit only (after the forge's commit), fail-soft: a maker that cannot find its pieces
    returns None BEFORE it writes anything, and `make` tries the next kind.
"""
import datetime
import json
import random
import zlib

WORD_KIND = "opening_crime"          # = word.OPENING_CRIME_KIND (strict bearer; surfaces the hook)
ORDER = ("chest_short", "strongbox_forced", "chamber_theft")     # the fallback order (by weight)
BRING_DAY = 2                        # the word is brought on Day 3 (start + 2) ...
BRING_MIN = 9 * 60                   # ... at 09:00 (opening_pace: Day 3 = the crime)
ADULT_AGE = 16
PRESENT_MIN = 2                      # a roster names at least this many besides the doer, or none
BOX_MIN_D = 48                       # a strongbox worth the forcing
_NOT_THIEF_ROLES = ("chaplain",)     # a man of the church answers to another court
_NIGHT_WATCH = ("guard", "guard_sergeant", "porter")
# bare names: deeds.item_words gives the article ("a silver cup")
_VALUABLES = (("Silver cup", 180), ("Gold ring set with a garnet", 300),
              ("Seal box of carved ivory", 240))
_TRACES = {
    "chest_short": (
        ("Stamped treasury coin-bag", 6, "One of the stamped treasury coin-bags is missing alongside the silver."),
        ("Wax key-impression", 0, "Fresh wax clings to the keyhole of the chest, as though a key was cast from it."),
        ("Filed iron key-blank", 4, "Bright iron filings lie in the dust beside the chest's lockplate.")),
    "strongbox_forced": (
        ("Bent iron pry-bar", 4, "Deep iron gouges mark the oak lid where the lock-hasp was wrenched."),
        ("Chased silver signet-pouch", 36, "A chased silver signet-pouch kept beside the coin is gone as well."),
        ("Scratched brass lock-token", 12, "The lock-hasp was pried clean off, and a brass token kept within is missing.")),
}


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    rows = _rows(conn, q, p)
    return rows[0] if rows else None


def _h(s):
    return f"{zlib.crc32(str(s).encode('utf-8')) & 0xffffffff:08x}"


def _rng(pid, what):
    return random.Random(f"opening-hook:{pid}:{what}")


def _date_words(day_ord):
    d = datetime.date.fromordinal(max(1, int(day_ord)))
    return f"{d.day} {d.strftime('%B')} {d.year}"


def _lsd(pence):
    from db import finance_model as fm
    return fm.fmt_lsd(max(0, int(pence or 0)))


def _name(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": cid}) if cid else None
    return (row[0] if row and row[0] else "") or "someone"


def _room_name(conn, rid):
    row = _one(conn, "MATCH (l:LocationNode {id: $l}) RETURN l.name", {"l": rid}) if rid else None
    name = (row[0] if row and row[0] else "") or "the chamber"
    if name.lower().startswith("the "):
        return "the " + name[4:]                    # mid-sentence: "in the Chancellor's Chamber"
    if "'s " in name:
        return name                                 # "Godiva's Solar" takes no article
    return f"the {name}"


def _seat_fort(conn, c):
    try:
        from db import knights
        fort = knights.seat_fort_of(conn, c["title_id"], holder_cid=c["pid"]) if c["title_id"] else ""
    except Exception:
        fort = ""
    return fort or c.get("fort_id") or ""


def _council(conn, pid):
    return {r[0] for r in _rows(conn, "MATCH (c:Character) WHERE coalesce(c.council_of, '') = $p "
                                      "RETURN c.id ORDER BY c.id", {"p": pid})}


def _household(conn, fort):
    """The seat keep's household (drama_engine._load_roster: role_key, rank, traits, age, bed,
    is_placeholder), the lord left out. [] when the keep cannot be read."""
    if not fort:
        return []
    try:
        from db import drama_engine
        return drama_engine._load_roster(conn, fort)
    except Exception as exc:
        print(f"[opening-crime] household of {fort} unread: {exc}")
        return []


def _motives(conn, pid, members):
    """{cid: score}: what might bring a soul of the house to steal from his lord - a thief's or
    greedy or false nature, a grudge against the lord, an empty purse (written souls only: thin
    placeholders mint with zero coin)."""
    ids = sorted(m["cid"] for m in members)
    if not ids:
        return {}
    ops = {r[0]: int(r[1] or 0) for r in _rows(
        conn, "MATCH (a:Character)-[r:OPINION_OF]->(b:Character {id: $p}) WHERE a.id IN $ids "
              "RETURN a.id, r.score ORDER BY a.id", {"p": pid, "ids": ids})}
    gold = {r[0]: int(r[1] or 0) for r in _rows(
        conn, "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, coalesce(c.gold, 0) ORDER BY c.id",
        {"ids": ids})}
    out = {}
    for m in members:
        t = set(m.get("traits") or ())
        s = 4 * ("Thief" in t) + 2 * ("Greedy" in t) + 2 * ("Deceitful" in t) \
            + 2 * ("Embezzler" in t) + ("Schemer" in t)
        op = ops.get(m["cid"], 0)
        s += 2 if op <= -20 else (1 if op < 0 else 0)
        s += 1 if not m.get("is_placeholder") and gold.get(m["cid"], 0) < 24 else 0
        out[m["cid"]] = s
    return out


def _pick_thief(conn, pid, members, kind, exclude):
    """An ADULT of the household with a motive: never the lord's kin, never a seated councillor,
    never `exclude` (the discoverer, the wronged, the public key holders), never a priest. Any
    bedded adult competes fairly (nobles and common staff, written and thin alike; a thin thief
    stays `is_placeholder=True` until contact so no oracle leak marks him), a bed in the keep
    first (a search of his chamber can find what he took), motive weighing the pick. -> cid or ''."""
    council = _council(conn, pid)
    cands = [m for m in members
             if m["cid"] not in exclude and m["cid"] != pid and m["cid"] not in council
             and m.get("role_key") and m.get("rank") != "family"
             and m.get("role_key") not in _NOT_THIEF_ROLES
             and int(m.get("age") or 30) >= ADULT_AGE]
    if not cands:
        return ""
    mot = _motives(conn, pid, cands)
    pools = (
        [m for m in cands if m.get("bed") and mot.get(m["cid"], 0) > 0],
        [m for m in cands if m.get("bed")],
        # FR8c O2: the chamber theft's road is a search of the thief's chamber - no bed, no
        # road, so that kind never falls to a bedless soul (make() tries the next kind instead)
        [] if kind == "chamber_theft" else cands)
    pool = next((p for p in pools if p), None)
    if not pool:
        return ""
    pool = sorted(pool, key=lambda m: m["cid"])
    total = sum(1 + mot.get(m["cid"], 0) for m in pool)
    x = _rng(pid, f"{kind}:thief").random() * total
    for m in pool:
        x -= 1 + mot.get(m["cid"], 0)
        if x < 0:
            return m["cid"]
    return pool[-1]["cid"]


def _near(conn, room, hops):
    """The room and the rooms within `hops` doors of it."""
    seen, frontier = {room}, {room}
    for _ in range(hops):
        nxt = set()
        for rid in sorted(frontier):
            for (o,) in _rows(conn, "MATCH (r:LocationNode {id: $r})-[:CONNECTS_TO]-(o:LocationNode) "
                                    "WHERE o.type = 'Room' RETURN DISTINCT o.id ORDER BY o.id",
                              {"r": rid}):
                if o and o not in seen:
                    nxt.add(o)
        seen |= nxt
        frontier = nxt
    return seen


def _where(conn, fort, members, minute, skip):
    """{cid: room} at `minute`, from the schedule (schedule_model.castle_room_target, the same oracle
    the live castle pass and the drama engine's past-hour reconstruction read); `skip` left out."""
    from db import schedule_model as sm
    from db.memory_gen import _age_on
    by_role, chambers = sm.build_castle_pools(conn, fort)
    day = datetime.date.fromordinal(int(minute) // 1440)
    hour = (int(minute) % 1440) // 60
    where = {}
    for m in members:
        if m["cid"] in skip:
            continue
        try:
            r = sm.castle_room_target(m["cid"], m.get("role_key"), hour, day.isoformat(),
                                      by_role, chambers, m.get("bed"),
                                      age=_age_on(m.get("dob"), day))
        except Exception:
            r = None
        if r:
            where[m["cid"]] = r
    return where


def _present(conn, fort, members, room, minute, thief, skip=()):
    """WHO WAS NEAR (_where): the souls in `room` or a room a door away at `minute` (two doors when
    one finds too few), plus the thief, who was there. Only when at least PRESENT_MIN others were (a
    roster of the thief alone names him); else []."""
    try:
        where = _where(conn, fort, members, minute, set(skip) | {thief})
        for hops in (1, 2):
            rooms = _near(conn, room, hops)
            others = sorted(c for c, r in where.items() if r in rooms)
            if len(others) >= PRESENT_MIN:
                return others + [thief]
    except Exception as exc:
        print(f"[opening-crime] roster near {room} skipped: {exc}")
    return []


def _glimpse(conn, pid, kind, fort, members, room, minute, exclude):
    """FR6b - THE ROAD TO THE DOER: a soul who glimpsed a figure (taught 'saw_unknown' through
    case_trail.lay's witnesses, as strongbox_forced's is; NEVER saw/evidence/told, which name the
    doer to every reader). Picked as _pick_witness picks (a grown servant, never `exclude`: the doer,
    the finder, the lord), preferring the souls the schedule put a door, then two, from `room` at
    `minute`; keyed on the lord. An officer's inquiry questions her and his wits may unmask the
    doer (officer_missions._inq_clues). -> cid or ''."""
    cands = sorted((m for m in members if m["cid"] not in exclude and m["cid"] != pid
                    and m.get("role_key") and m.get("rank") in ("low", "garrison", "skilled")
                    and int(m.get("age") or 30) >= ADULT_AGE), key=lambda m: m["cid"])
    try:
        where = _where(conn, fort, cands, minute, ())
        near = [_near(conn, room, 1), _near(conn, room, 2)]
    except Exception as exc:
        print(f"[opening-crime] glimpse near {room} unread: {exc}")
        where, near = {}, []
    council = _council(conn, pid)          # never an officer the lord may send (see _strongbox_forced)
    cands = [m for m in cands if m["cid"] not in council]
    pools = [[m for m in cands if where.get(m["cid"]) in rs] for rs in near]
    pools += [[m for m in cands if not m.get("is_placeholder")], cands]
    for pool in pools:
        if pool:
            return pool[int(_rng(pid, f"{kind}:glimpse").random() * len(pool)) % len(pool)]["cid"]
    return ""


def _mint_trace(conn, thief, did, kind, pid):
    """Physical trace/stolen-token ItemNode in `thief`'s keeping (Kuzu Law #10: non-null STRINGs; no placeholder flip)."""
    pool = _TRACES.get(kind) or ()
    if not pool or not thief or not did:
        return "", "", ""
    name, val, scene = pool[int(_rng(pid, f"{kind}:trace").random() * len(pool)) % len(pool)]
    iid, blob = f"trace_{kind}_{_h(pid)}", json.dumps({"kind": "trace", "stolen_deed": did})
    if _one(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.id", {"i": iid}):
        conn.execute("MATCH (i:ItemNode {id: $i}) SET i.name = $n, i.value = $v, i.blob = $b", {"i": iid, "n": name, "v": int(val), "b": blob})
    else:
        conn.execute("CREATE (i:ItemNode {id: $id, name: $n, value: $v, bonus: '', blob: $b})", {"id": iid, "n": name, "v": int(val), "b": blob})
    _into_keeping(conn, iid, thief)
    return iid, name, scene


def _stash_coin(conn, thief, members):
    m = next((x for x in (members or ()) if x.get("cid") == thief and x.get("bed")), None)
    try:
        return _fill_box(conn, m) if m else 0
    except Exception as exc:
        print(f"[opening-crime] stash coin skipped ({thief}): {exc}")
        return 0


def _patch_trail(conn, did, *, present=(), keep=(), items=()):
    """Enrich an existing trail with schedule `present` and `items` (bounded by TRAIL_MAX_BYTES)."""
    try:
        from db import case_trail as ct
        tr = ct.trail_of(conn, did) if (did and (present or items)) else {}
        if not tr:
            return
        if present and not tr.get("present"):
            tr["present"] = ct._present(present, keep)
        cur = list(tr.get("items") or ())
        for iid in items:
            if iid and iid not in cur and _one(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.id", {"i": iid}):
                cur.append(str(iid))
        if cur:
            tr["items"] = cur[:ct.ITEMS_CAP]
        s = ct._fit(tr, list(keep or ()))
        if s is not None:
            conn.execute("MATCH (d:Deed {id: $d}) SET d.trail_data = $t", {"d": did, "t": s})
    except Exception as exc:
        print(f"[opening-crime] trail enrich skipped ({did}): {exc}")


def _roads(notes, kind, present, witness, extra=()):
    """One note naming the made crime's road(s) to its doer (never the doer's name)."""
    roads = (["roster"] if present else []) + (["glimpse witness"] if witness else []) + list(extra)
    notes.append(f"{kind}: road(s) to the doer: {', '.join(roads) or 'NONE'}")


def _learn_found(conn, cid, did, minute):
    """The discoverer pieced together THAT it happened (never who): 'pieced_unknown', believed."""
    from db import deeds
    try:
        deeds.learn(conn, cid, did, "pieced_unknown", minute=minute, feel=False, queue=False,
                    sctx={"backfill": True}, belief="believed")
    except Exception as exc:
        print(f"[opening-crime] {did}: the discoverer was not taught ({exc})")


def _bring(conn, c, did, bearer, facts, subjects, fort):
    """The discoverer's word, his own (strict), on Day 3 at 09:00, carrying the deed: -> event id."""
    try:
        from db import drama_engine, word
        drama_engine.ensure_schema(conn)       # a headless forge has not made the word's columns yet
        at = (int(c["start_ord"]) + BRING_DAY) * 1440 + BRING_MIN
        try:
            from db.opening_hook import ONBOARD_FACT        # the lord's options, data for the turn
            facts = list(facts) + [ONBOARD_FACT]
        except Exception:
            pass
        return word.send_word(conn, facts=facts, subjects=subjects, origin_id=fort,
                              scope="household", kind=WORD_KIND, bearer=bearer, at_minute=at,
                              urgent=True, deed_id=did) or ""
    except Exception as exc:
        print(f"[opening-crime] {did}: the word was not sent ({exc})")
        return ""


# ------------------------------------------------------------------ 1. the chest is short

def _chest_short(conn, c):
    from db import case_trail, deeds, purse, word
    from db import finance_audit as fa, officer_missions as om, treasury_chest as tc
    pid, tid, notes = c["pid"], c["title_id"], c["notes"]
    if not tid:
        return None
    try:
        tc.reconcile(conn, tid)             # the chest and its office keys, as the day pass makes them
    except Exception as exc:
        notes.append(f"chest_short: chest keys not reconciled ({exc})")
    chest = tc.ensure_chest(conn, tid)
    ch = om.seat_holder(conn, pid, "chancellor")
    if not chest or not chest.get("room_id") or not ch:
        notes.append("chest_short: no chest, or no chancellor to count it")
        return None
    room = chest["room_id"]
    fort = chest.get("fort_id") or _seat_fort(conn, c)
    st = om.seat_holder(conn, pid, "steward")
    public = set(tc.chest_key_holders(conn, tid))
    members = _household(conn, fort)
    thief = _pick_thief(conn, pid, members, "chest_short", {ch, st} | public)
    if not thief:
        notes.append("chest_short: no soul of the household to take it")
        return None
    s = int(c["start_ord"])
    rng = _rng(pid, "chest_short:when")
    theft_min = (s + 1) * 1440 + 60 + int(rng.random() * 150)       # Day 2, 01:00-03:30
    find_min = (s + 1) * 1440 + 16 * 60                               # the count, Day 2 afternoon
    want = int((c.get("meta") or {}).get("pence") or 360)
    # The coin leaves the chest for the thief's purse (purse.transfer: conserved, keyed, never
    # minted). NO `by`: nobody booked it - a named ledger line would hand the thief over.
    moved = purse.transfer(conn, (purse.TITLE, tid), (purse.CHAR, thief), want,
                           "Unaccounted for at the count", partial=True,
                           key=f"opening_chest_{_h(pid)}", day_ord=theft_min // 1440)
    if int(moved or 0) <= 0:
        notes.append("chest_short: the chest holds nothing to take")
        return None
    moved = int(moved)
    tc.secret_copy(conn, tid, thief, now_min=theft_min - 1440)
    date_n = _date_words(theft_min // 1440 - 1)
    did = deeds.record(conn, "theft", thief, victim_id=pid, place_id=room, fort_id=fort,
                       county_id=c["county_id"], minute=theft_min, origin="opening",
                       ref_id=f"treasury_{tid}", facts=[f"pence:{moved}"],
                       text=f"Coin was taken from the treasury chest in the night of {date_n}",
                       deed_id=f"deed_opening_chest_{_h(pid)}", teach_doers=True)
    if not did:
        notes.append("chest_short: the deed was not recorded")
        return None
    present = _present(conn, fort, members, room, theft_min, thief)
    # FR6b + diversified clues: physical trace in thief's keeping + strongbox coin stash + roster + glimpse
    trace_id, _tnm, trace_scene = _mint_trace(conn, thief, did, "chest_short", pid)
    stashed = _stash_coin(conn, thief, members)
    wit = _glimpse(conn, pid, "chest_short", fort, members, room, theft_min, {thief, ch})
    case_trail.lay(conn, did, "chest_short", place=fort, room=room, minute=theft_min,
                   present=present, keep=[thief], means=fa.chest_means(conn, tid, pid),
                   items=[trace_id] if trace_id else (),
                   witnesses=[(wit, "saw_unknown")] if wit else [])
    _roads(notes, "chest_short", present, wit,
           extra=(["physical trace"] if trace_id else []) + (["strongbox coin"] if stashed else []))
    _learn_found(conn, ch, did, find_min)
    office = sorted(public)
    amt, date_f = _lsd(moved), _date_words(find_min // 1440)
    ch_nm = _name(conn, ch)
    wfacts = [f"{word.tok(ch)} counted the treasury chest on {date_f} and found {amt} gone from it.",
              "The chest was not forced: whoever took the coin opened it with a key.", *([trace_scene] if trace_scene else ())]
    if office:
        wfacts.append("The keys to the chest are carried by " + " and ".join(word.tok(h) for h in office) + ".")
    wfacts.append("No one is known to have seen who took it.")
    ev = _bring(conn, c, did, ch, wfacts, [], fort)
    facts = [f"On {date_f}, {ch_nm}, the chancellor, counted the treasury chest and found {amt} gone; it was opened with a key, not forced.",
             *([trace_scene] if trace_scene else ())]
    if office:
        facts.append("The chest's keys are carried by "
                     + " and ".join(_name(conn, h) for h in office) + ".")
    facts.append(f"No one has named who took it; {ch_nm} brought word of it to the lord.")
    notes.append(f"chest_short: {moved}d taken from {tid}; {ch_nm} found it; word {ev or 'unsent'}")
    return {"kind": "chest_short", "deed_id": did, "facts": facts,
            "cast": [{"id": ch, "role": "discoverer"}],
            "meta": {"pence": moved, "discoverer_id": ch, "discoverer_name": ch_nm,
                     "room_id": room, "deed_id": did, "word_id": ev, "trace_item_id": trace_id}}


# -------------------------------------------------------- 2. a strongbox forced in the night

def _victims(conn, c, members):
    """The notables of the keep whose strongbox may be forced: the plan's pick first, then the seated
    councillors, then the lord's adult kin - each living, of age, with a bed in the keep, sorted."""
    pid = c["pid"]
    council = _council(conn, pid)
    first = str((c.get("meta") or {}).get("victim_id") or "")
    # never one who sleeps in the lord's own room (his wife): a box forced at his bedside is no
    # crime he could have slept through
    his = {r[0] for r in _rows(conn, "MATCH (p:Character {id: $p})-[:SLEEPS_AT]->(r:LocationNode) "
                                     "RETURN r.id", {"p": pid})}
    ok = [m for m in members if m.get("bed") and m.get("bed") not in his
          and int(m.get("age") or 30) >= ADULT_AGE
          and (m["cid"] in council or m.get("rank") == "family")]
    ok.sort(key=lambda m: (m["cid"] != first, m["cid"] not in council,
                           bool(m.get("is_placeholder")), m["cid"]))
    return ok


def _fill_box(conn, m):
    """His box made (strongbox.ensure) and his purse above his carry allowance put in it, as the day
    pass's deposit_all would at the first dawn. -> the box's coin (0: no box)."""
    from db import purse, strongbox
    if not strongbox.ensure(conn, m["cid"]):
        return 0
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.gold, 0), "
                     "coalesce(c.is_noble, false), coalesce(c.council_of, '')", {"c": m["cid"]})
    if row:
        extra = int(row[0] or 0) - strongbox.carry_allowance(m.get("roles"), bool(row[1]), row[2] or "")
        if extra > 0:
            purse.transfer(conn, (purse.CHAR, m["cid"]), (purse.BOX, m["cid"]), extra,
                           "kept in his strongbox")
    return max(0, int((strongbox.read_box(conn, m["cid"]) or {}).get("coin") or 0))


def _pick_witness(pid, members, exclude):
    """A servant up in the night: the watch first (a guard, the porter), else any grown servant
    (all watch/servants compete fairly, matching _glimpse; no is_placeholder preference)."""
    cands = [m for m in members if m["cid"] not in exclude and m.get("role_key")
             and m.get("rank") in ("low", "garrison", "skilled") and int(m.get("age") or 30) >= ADULT_AGE]
    for pool in ([m for m in cands if m.get("role_key") in _NIGHT_WATCH], cands):
        if pool:
            pool = sorted(pool, key=lambda m: m["cid"])
            return pool[int(_rng(pid, "strongbox_forced:witness").random() * len(pool)) % len(pool)]["cid"]
    return ""


def _strongbox_forced(conn, c):
    from db import burglary, strongbox, word
    pid, notes = c["pid"], c["notes"]
    fort = _seat_fort(conn, c)
    members = _household(conn, fort)
    victim, box = None, 0
    for m in _victims(conn, c, members):
        box = _fill_box(conn, m)
        if box >= BOX_MIN_D:
            victim = m
            break
    if victim is None:
        notes.append("strongbox_forced: no notable of the keep keeps a strongbox worth the forcing")
        return None
    v = victim["cid"]
    thief = _pick_thief(conn, pid, members, "strongbox_forced", {v})
    if not thief:
        notes.append("strongbox_forced: no soul of the household to force it")
        return None
    # FR6b (count run): never a seated councillor - the lord sends his officers to inquire, and an
    # officer's own glimpse is no clue of his inquiry (officer_missions._inq_clues skips the officer)
    witness = _pick_witness(pid, members, {v, thief} | _council(conn, pid))
    s = int(c["start_ord"])
    rng = _rng(pid, "strongbox_forced:when")
    theft_min = (s + 1) * 1440 + 120 + int(rng.random() * 180)      # Day 2, 02:00-05:00
    find_min = (s + 1) * 1440 + 7 * 60                                # he finds it at first light
    take = max(12, min(box, int(box * (0.3 + 0.25 * rng.random()))))
    bed = strongbox.sleeping_room(conn, v)
    did = f"deed_opening_strongbox_{_h(pid)}"
    moved = burglary.force_strongbox(
        conn, v, thief, theft_min, take, did=did, county=c["county_id"], home=fort, fort=fort,
        place=bed, origin="opening", box_only=True, victim_via="pieced_unknown",
        learn_minute=find_min, victim_belief="believed", witnesses=[witness] if witness else [])
    if not moved:
        notes.append("strongbox_forced: nothing was taken")
        return None
    present = _present(conn, fort, members, bed, theft_min, thief, skip={v})
    trace_id, _tnm, trace_scene = _mint_trace(conn, thief, did, "strongbox_forced", pid)
    stashed = _stash_coin(conn, thief, members)
    _patch_trail(conn, did, present=present, keep=[thief], items=[trace_id] if trace_id else ())
    _roads(notes, "strongbox_forced", present, witness,
           extra=(["physical trace"] if trace_id else []) + (["strongbox coin"] if stashed else []))
    v_nm, room = _name(conn, v), _room_name(conn, bed)
    amt, date_n = _lsd(moved), _date_words(theft_min // 1440 - 1)
    wfacts = [f"{word.tok(v)}'s strongbox in {room} was forced open in the night of {date_n} and {amt} taken from it.",
              *([trace_scene] if trace_scene else ()), "No one has named who did it."]
    ev = _bring(conn, c, did, v, wfacts, [v], fort)
    facts = [f"In the night of {date_n}, the strongbox of {v_nm} in {room} was forced open and {amt} taken.",
             *([trace_scene] if trace_scene else ()), f"No one has named who did it; {v_nm} brought word of it to the lord."]
    seat = next((r for r in (victim.get("roles") or ()) if r in _seat_titles()), "")
    notes.append(f"strongbox_forced: {moved}d from {v_nm}'s box; word {ev or 'unsent'}")
    return {"kind": "strongbox_forced", "deed_id": did, "facts": facts,
            "cast": [{"id": v, "role": "victim"}],
            "meta": {"pence": moved, "victim_id": v, "victim_name": v_nm, "seat": seat,
                     "room_id": bed, "room_name": room, "deed_id": did, "word_id": ev,
                     "trace_item_id": trace_id}}


def _seat_titles():
    try:
        from db import opening_hook
        return opening_hook.seat_titles()
    except Exception:
        return set()


# ------------------------------------------------------- 3. a thing taken from his chamber

def _lord_chamber(conn, pid, fort):
    """The room the lord sleeps in, when it lies in his seat keep; else the keep's solar; else ''."""
    inside = {r[0] for r in _rows(conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS*1..4]->"
                                        "(r:LocationNode) WHERE r.type = 'Room' RETURN DISTINCT r.id",
                                  {"f": fort})} if fort else set()
    for (rid,) in _rows(conn, "MATCH (p:Character {id: $p})-[:SLEEPS_AT]->(r:LocationNode) "
                              "RETURN r.id ORDER BY r.id", {"p": pid}):
        if rid in inside:
            return rid
    try:
        from db import schedule_model as sm
        by_role, _ch = sm.build_castle_pools(conn, fort)
        solar = by_role.get("solar") or []
        return solar[0] if solar else ""
    except Exception:
        return ""


def _finder(conn, pid, members):
    """Who tends his chamber: his page, else the chamberlain, else a chambermaid (written first)."""
    here = {m["cid"]: m for m in members}
    try:
        from db.household_generator import page_of
        pg = page_of(conn, pid) or ""
    except Exception:
        pg = ""
    if pg in here:
        return pg
    for key in ("chamberlain", "handmaid", "chambermaid"):
        ms = sorted((m for m in members if m.get("role_key") == key),
                    key=lambda m: (bool(m.get("is_placeholder")), m["cid"]))
        if ms:
            return ms[0]["cid"]
    return ""


def _valuable(conn, pid):
    """A thing of value he owns (blob kind 'valuable'), else one minted for him now (every STRING
    column written, Kuzu law #10). -> (item id, name) or ('', '')."""
    for iid, name, raw in _rows(conn, "MATCH (p:Character {id: $p})-[:OWNS_ITEM]->(i:ItemNode) "
                                      "RETURN i.id, i.name, i.blob ORDER BY i.id", {"p": pid}):
        try:
            b = json.loads(raw or "{}")
        except (TypeError, ValueError):
            b = {}
        if isinstance(b, dict) and b.get("kind") == "valuable":
            return iid, name or "a thing of value"
    name, value = _VALUABLES[int(_rng(pid, "chamber_theft:thing").random() * len(_VALUABLES))
                             % len(_VALUABLES)]
    iid = f"valuable_{_h(pid)}"
    if not _one(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.id", {"i": iid}):
        conn.execute("CREATE (i:ItemNode {id: $id, name: $n, value: $v, bonus: '', blob: $b})",
                     {"id": iid, "n": name, "v": int(value), "b": json.dumps({"kind": "valuable"})})
        conn.execute("MATCH (p:Character {id: $p}), (i:ItemNode {id: $i}) CREATE (p)-[:OWNS_ITEM]->(i)",
                     {"p": pid, "i": iid})
    return iid, name


def _into_keeping(conn, iid, cid):
    """The thing moves into `cid`'s keeping: his alone (one OWNS_ITEM edge), lying in no room (a
    search of his chamber lists what its sleepers keep; a culprit may hide it later, cover_up)."""
    conn.execute("MATCH (:Character)-[r:OWNS_ITEM]->(i:ItemNode {id: $i}) DELETE r", {"i": iid})
    conn.execute("MATCH (i:ItemNode {id: $i})-[r:ITEM_AT]->(:LocationNode) DELETE r", {"i": iid})
    conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) CREATE (c)-[:OWNS_ITEM]->(i)",
                 {"c": cid, "i": iid})


def _chamber_theft(conn, c):
    from db import case_trail, deeds, word
    pid, notes = c["pid"], c["notes"]
    fort = _seat_fort(conn, c)
    members = _household(conn, fort)
    chamber = _lord_chamber(conn, pid, fort)
    finder = _finder(conn, pid, members)
    if not chamber or not finder:
        notes.append("chamber_theft: no chamber of the lord's in the keep, or no one who tends it")
        return None
    thief = _pick_thief(conn, pid, members, "chamber_theft", {finder})
    if not thief:
        notes.append("chamber_theft: no soul of the household to take it")
        return None
    s = int(c["start_ord"])
    # FR8c O9: the small hours of Day 1-2, before the Day-2 dawn make moves the thing (as the
    # chest's and the strongbox's are); found when the chamber is tended that morning
    theft_min = (s + 1) * 1440 + 60 + int(_rng(pid, "chamber_theft:when").random() * 180)
    find_min = (s + 1) * 1440 + 7 * 60                                # tending it that morning
    iid, _nm = _valuable(conn, pid)
    if not iid:
        return None
    low = deeds.item_words(conn, {"ref_id": iid})          # "a silver cup", as every reader says it
    thing = low[:1].upper() + low[1:]
    _into_keeping(conn, iid, thief)
    did = deeds.record(conn, "theft", thief, victim_id=pid, place_id=chamber, fort_id=fort,
                       county_id=c["county_id"], minute=theft_min, origin="opening", ref_id=iid,
                       text=f"{thing} was taken from the lord's chamber in the night of "
                            f"{_date_words(theft_min // 1440 - 1)}",
                       deed_id=f"deed_opening_chamber_{_h(pid)}", teach_doers=True)
    if not did:
        notes.append("chamber_theft: the deed was not recorded")
        return None
    present = _present(conn, fort, members, chamber, theft_min, thief)
    # FR8c O2: a roster alone is no sure road (the inquiry reads four of it, on a roll, and never
    # names a suspect from it): a glimpse witness always - she saw a figure near the lord's chamber
    # in the night - as chest_short has (the search of the thief's chamber finds the thing)
    wit = _glimpse(conn, pid, "chamber_theft", fort, members, chamber, theft_min, {thief, finder})
    case_trail.lay(conn, did, "chamber_theft", place=fort, room=chamber, minute=theft_min,
                   present=present, keep=[thief], items=[iid],
                   witnesses=[(wit, "saw_unknown")] if wit else [])
    _roads(notes, "chamber_theft", present, wit)
    _learn_found(conn, finder, did, find_min)
    f_nm, room = _name(conn, finder), _room_name(conn, chamber)
    date_t, date_f = _date_words(theft_min // 1440 - 1), _date_words(find_min // 1440)
    wfacts = [f"{thing} was taken from {room} in the night of {date_t}; {word.tok(finder)} found "
              f"it gone when tending the chamber on the morning of {date_f}.",
              "The door latch showed no mark of forcing; whoever entered moved through the keep in the small hours.",
              "No one is known to have seen who took it."]
    ev = _bring(conn, c, did, finder, wfacts, [], fort)
    facts = [f"In the night of {date_t}, {low} was taken from {room}, the lord's own chamber; "
             f"{f_nm} found it gone that morning. No lock was forced.",
             f"No one has named who took it; {f_nm} brought word of it to the lord."]
    notes.append(f"chamber_theft: {thing} taken from {room}; {f_nm} found it; word {ev or 'unsent'}")
    return {"kind": "chamber_theft", "deed_id": did, "facts": facts,
            "cast": [{"id": finder, "role": "discoverer"}],
            "meta": {"item_id": iid, "item_name": low, "room_id": chamber, "room_name": room,
                     "discoverer_id": finder, "discoverer_name": f_nm, "deed_id": did,
                     "word_id": ev}}


_MAKERS = {"chest_short": _chest_short, "strongbox_forced": _strongbox_forced,
           "chamber_theft": _chamber_theft}


def make(conn, kind, c):
    """Make the opening whodunnit `kind` true in the graph; when its pieces are missing, the next
    kind in ORDER. `c`: {pid, title_id, county_id, county_name, fort_id, start_ord, meta, notes}.
    -> {kind, deed_id, facts, cast, meta} or None (no whodunnit could be made: the caller clears
    the hook). Never raises."""
    for k in [kind] + [x for x in ORDER if x != kind]:
        if k not in _MAKERS:
            continue
        try:
            made = _MAKERS[k](conn, dict(c, meta=(c.get("meta") or {}) if k == kind else {}))
        except Exception as exc:
            c["notes"].append(f"{k}: skipped ({exc})")
            made = None
        if made:
            return made
    return None
