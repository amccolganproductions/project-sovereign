"""
burglary - hoards draw thieves (scarcity v2.19 item 8; plan "The lords' coin comes back").

A rich soul's purse is a standing temptation. Once a month, after the month's commit, every soul
whose purse stands over HOARD_LINE_D has a keyed chance of being burgled, and the chance grows
with what he holds and with how well his hoard is known: a SHOWN Greedy trait (visible_traits)
and a known USURY deed (finance_loans.record_usury) each weigh it up. A hit is a thief of the
miser's own county - an existing soul (a commoner of age, a hidden Thief weighed heavier) - who
takes a keyed share of the purse. The take is REAL coin: purse.transfer (CHAR miser -> CHAR
thief), partial, nothing minted and nothing burned. The deed is the existing `housebreak`
(roles: the thief the actor, the miser the victim, who knows THAT it happened and not by whom:
via 'saw_unknown'). No court case is opened (the existing unrest theft opens one; a burglar of
a hoard is a private matter of the neighbourhood, and the thief answers only to the souls who
learn the deed).

REPLAY: a CHAR -> CHAR transfer writes no ledger line to key, so the month has its own monotonic
cursor in finance_state["burglary"]["month"] (the same pattern as feasts' sinks month), and each hit's
deed id is keyed on (victim, month): a hit whose deed already stands is skipped, and the deed is
recorded BEFORE the coin moves so a crash between the two can only lose a theft, never repeat one.
No `random`: every choice is a keyed hash.

The reads are batched, whatever the number of hits: ONE read of the rich, one for who is a
known usurer, then (only when someone is hit) one for the counties, one for the places in them,
one for their commoners and one for the deeds already struck.

Constants are starting values for the s12 balance sim.
"""
import datetime
import zlib

STATE_KEY = "burglary"
HOARD_LINE_D = 2400          # a purse over this (£10) is a hoard worth the trouble
READ_CAP = 400               # the richest souls read (ORDER BY gold DESC, id)
P_MONTH = 0.004              # the monthly chance at the line; it rises in proportion to the purse
P_GREEDY = 2.0               # x when a Greedy trait is SHOWN (visible_traits)
P_USURY = 2.5                # x when he has made a usury loan (a known usury deed)
P_MAX = 0.9                  # (a probability, not an outcome cap: a purse a hundred times the line)
SHARE_LO, SHARE_HI = 0.05, 0.25      # of the purse, keyed
THIEF_WEIGHT = 5             # a soul with the hidden Thief trait is this many times likelier the thief
THIEF_MIN_AGE = 16
LOG_KEEP = 20


def h01(key):
    return (zlib.crc32(str(key).encode()) % 100_000) / 100_000.0


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def mkey_of(d):
    return int(d.year) * 12 + int(d.month)


def chance(gold, greedy, usurer):
    """The month's chance a purse of `gold` pence is burgled: P_MONTH at the line, in proportion above
    it, weighed up for a shown Greedy trait and a known usury deed."""
    p = P_MONTH * (float(gold) / float(HOARD_LINE_D))
    if greedy:
        p *= P_GREEDY
    if usurer:
        p *= P_USURY
    return max(0.0, min(P_MAX, p))


def hit_id(victim, mkey):
    return f"deed_burglary_{zlib.crc32(f'{victim}|{int(mkey)}'.encode()) & 0xffffffff:08x}"


def _counties_of(conn, homes):
    """{place id: county id} for the given places (a county maps to itself): two reads."""
    county_of = {}
    homes = sorted({h for h in homes if h})
    if not homes:
        return county_of
    for loc, co in _rows(conn, "MATCH (co:LocationNode {type: 'County'})-[:CONTAINS*1..6]->"
                               "(l:LocationNode) WHERE l.id IN $l RETURN l.id, co.id "
                               "ORDER BY l.id, co.id", {"l": homes}):
        county_of.setdefault(loc, co)
    for (loc,) in _rows(conn, "MATCH (l:LocationNode {type: 'County'}) WHERE l.id IN $l "
                              "RETURN l.id ORDER BY l.id", {"l": homes}):
        county_of[loc] = loc
    return county_of


def _thieves(conn, counties, d_ord, skip):
    """{county id: [(cid, weight)]} - the adult commoners whose HOME lies in each county, sorted by id.
    A hidden Thief weighs THIEF_WEIGHT. Two reads for all the counties together."""
    from db.schedule_model import CLERGY_ROLES
    place_county = {}
    for co, loc in _rows(conn, "MATCH (co:LocationNode {type: 'County'}) WHERE co.id IN $c "
                               "MATCH (co)-[:CONTAINS*1..6]->(l:LocationNode) RETURN co.id, l.id "
                               "ORDER BY co.id, l.id", {"c": sorted(counties)}):
        place_county.setdefault(loc, co)
    for co in counties:
        place_county[co] = co
    today = datetime.date.fromordinal(int(d_ord))
    out = {co: [] for co in counties}
    if not place_county:
        return out
    for cid, dob, roles, hidden, home in _rows(
            conn, "MATCH (c:Character) WHERE c.home_id IN $p AND coalesce(c.is_dead, false) = false "
                  "AND coalesce(c.is_noble, false) = false AND NOT 'Player' IN c.roles "
                  "RETURN c.id, c.dob, c.roles, c.hidden_traits, c.home_id ORDER BY c.id",
            {"p": sorted(place_county)}):
        if cid in skip or {str(r) for r in (roles or [])} & CLERGY_ROLES:
            continue
        if dob:
            age = today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))
            if age < THIEF_MIN_AGE:
                continue
        w = THIEF_WEIGHT if "Thief" in (hidden or []) else 1
        out[place_county[home]].append((cid, w))
    return out


def _pick(cands, key):
    """A keyed weighted pick from [(cid, weight)] (sorted by id), or None."""
    total = sum(w for _c, w in cands)
    if total <= 0:
        return None
    x = h01(key) * total
    for cid, w in cands:
        x -= w
        if x < 0:
            return cid
    return cands[-1][0]


def _box_coin(conn, cid):
    try:
        from db import strongbox
        return int((strongbox.read_box(conn, cid) or {}).get("coin") or 0)
    except Exception:
        return 0


def _lay_trail(conn, did, victim, thief, home, minute, box_hit, witnesses=None):
    """cases C3: the break-in's trail - the room forced, and the sleepers (the bed room and its
    siblings only, never the keep) who may have woken: always unseen, it was dark.
    `witnesses` (crime-flow H, the forge's opening crime): the souls the caller has already chosen
    to have glimpsed a figure (saw_unknown), instead of the sleepers' roll."""
    try:
        from db import case_trail, strongbox
        bed = strongbox.sleeping_room(conn, victim)
        sleepers = []
        alive = "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
        if bed:
            # an ordinary house (Structure not inside a Fortification): the bed room and its
            # siblings. In a keep only the souls who sleep in the bed room itself - a burglar in
            # a castle does not wake the whole castle (Neon/Carbon C3 diff review).
            par = conn.execute("MATCH (p:LocationNode)-[:CONTAINS]->(b:LocationNode {id: $b}) "
                               "RETURN p.id, p.type", {"b": bed})
            pid, ptype = (par.get_next() if par.has_next() else (None, None))
            house = False
            if pid and ptype == "Structure":
                fr = conn.execute("MATCH (f:LocationNode)-[:CONTAINS]->(p:LocationNode {id: $p}) "
                                  "WHERE f.type = 'Fortification' RETURN f.id LIMIT 1", {"p": pid})
                house = not fr.has_next()
            if house:
                res = conn.execute(
                    "MATCH (p:LocationNode {id: $p})-[:CONTAINS]->(r:LocationNode)"
                    "<-[:SLEEPS_AT]-(c:Character) WHERE true " + alive +
                    "RETURN DISTINCT c.id ORDER BY c.id", {"p": pid})
                while res.has_next():
                    sleepers.append(res.get_next()[0])
            res = conn.execute("MATCH (c:Character)-[:SLEEPS_AT]->(b:LocationNode {id: $b}) "
                               "WHERE true " + alive + "RETURN c.id ORDER BY c.id", {"b": bed})
            while res.has_next():
                sleepers.append(res.get_next()[0])
        sleepers = sorted({c for c in sleepers if c not in (thief, victim)})
        if witnesses is None:
            if not sleepers and home:
                # Town merchant / burgess houses without SLEEPS_AT co-sleepers:
                # check co-residents of the same home as possible saw_unknown witnesses.
                nb = [r[0] for r in _rows(
                    conn, "MATCH (c:Character) WHERE c.home_id = $h " + alive +
                          "RETURN c.id ORDER BY c.id", {"h": home})
                      if r[0] and r[0] not in (thief, victim)]
                wit = [(c, "saw_unknown") for c in case_trail.pick(did, nb, 0.28, cap=1)]
            else:
                wit = [(c, "saw_unknown") for c in case_trail.pick(did, sleepers, 0.12, cap=1)]
        else:
            wit = [(c, "saw_unknown") for c in witnesses if c and c not in (thief, victim)]
        case_trail.lay(conn, did, "housebreak", place=home, room=bed, minute=minute,
                       means={"kind": "forced", "id": strongbox.box_id(victim) if box_hit else home},
                       witnesses=wit)   # no live roster at a past minute: no `present`
    except Exception as exc:
        print(f"[burglary] trail skipped ({did}): {exc}")


def force_strongbox(conn, victim, thief, minute, take, *, did, county="", home="", fort="",
                    place="", origin="overnight", box_only=False, victim_via="saw_unknown",
                    learn_minute=None, victim_belief=None, witnesses=None):
    """ONE break-in: record the `housebreak` deed (`did`, its facts the sum), take up to `take` pence
    to the thief's purse (purse first, then the strongbox; `box_only` the strongbox alone - the box
    forced), lay its trail (_lay_trail; `witnesses` chosen by the caller, else the sleepers' roll)
    and teach the victim THAT it happened, not by whom (`victim_via`). The deed is recorded BEFORE
    the coin moves (a crash between the two can only lose a theft, never repeat one). month_pass's
    own step, and the forge's opening crime (db/opening_crimes.py: one chosen victim and thief).
    -> pence moved; 0 when the house was broken and nothing found (the deed and its trail stand,
    the victim is not told); None when no deed was recorded (nothing changed)."""
    from db import deeds, purse
    rec = deeds.record(conn, "housebreak", thief, victim_id=victim, county_id=county,
                       minute=minute, origin=origin, deed_id=did, place_id=place or home,
                       fort_id=fort, facts=[f"pence:{take}"])
    if not rec:
        return None                        # no deed, no theft: the coin stays where it is
    box_before = _box_coin(conn, victim)
    if box_only:
        moved = purse.transfer(conn, (purse.BOX, victim), (purse.CHAR, thief), take, "burglary",
                               partial=True)
    else:
        moved = purse.draw_from_soul(conn, victim, take, (purse.CHAR, thief), "burglary",
                                     partial=True)
    if moved <= 0:
        # the deed stands (a house broken, nothing found): it still leaves
        # its trail, or an inquiry into it has nothing to walk
        _lay_trail(conn, did, victim, thief, home, minute, False, witnesses=witnesses)
        return 0
    _lay_trail(conn, did, victim, thief, home, minute, box_before > _box_coin(conn, victim),
               witnesses=witnesses)
    try:
        # he finds the purse light and knows a house was broken, not by whom (no regard moves)
        deeds.learn(conn, victim, did, victim_via,
                    minute if learn_minute is None else learn_minute, feel=False, queue=False,
                    belief=victim_belief)
    except Exception as exc:
        print(f"[burglary] victim {victim} not told: {exc}")
    return int(moved)


def _open_player_burglary_inquiry(conn, did, victim, county, home, fort_id, minute, take):
    """Open an inquiry on a player-county burglary and notify the lord without leaking the thief
    (zero-oracle: case_ids only -> word._learn_reported_deed teaches told_unknown)."""
    try:
        from db import finance_model as fm, justice_engine as je, word
        res = je.open_inquiry(conn, did, investigator_cid="", opened_by="", minute=int(minute))
        cid = (res or {}).get("case_id") or ""
        if res and res.get("ok") and cid and not res.get("existing"):
            word.send_word(
                conn, subjects=[victim], origin_id=home or fort_id, scope="auto",
                kind="burglary_report", sender=victim, at_minute=int(minute), case_ids=[cid],
                facts=[f"{word.tok(victim)}'s strongbox was forced in the night and "
                       f"{fm.fmt_lsd(int(take or 0))} taken; no one has named who did it."])
        return cid
    except Exception as exc:
        print(f"[burglary] player inquiry skipped ({did}): {exc}"); return ""


def month_pass(conn, state, econ, d, d_ord):
    """The month's burglaries. Call ONCE after the month's commit with the simulated date `d` and
    its ordinal; mutates `state` (the caller saves it). `econ` is accepted for the post-commit
    signature and not used: a burglary moves CHAR purses only, never a folk or church purse. A
    replayed month (the cursor stands) returns {} and changes nothing.
    -> {"hits": n, "taken_d": pence, "events": [{victim, thief, county, take, deed}]}."""
    mk = mkey_of(d)
    st = state.setdefault(STATE_KEY, {})
    if int(st.get("month") or 0) >= mk:
        return {}
    st["month"] = mk
    out = {"hits": 0, "taken_d": 0, "events": []}
    from db import deeds, purse
    rich = _rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                       "AND NOT 'Player' IN c.roles AND coalesce(c.gold, 0) >= $f "
                       "RETURN c.id, c.gold, c.visible_traits, coalesce(c.home_id, '') "
                       f"ORDER BY c.gold DESC, c.id LIMIT {int(READ_CAP)}", {"f": int(HOARD_LINE_D)})
    # a soul's strongbox is his hoard too (cases C2b-2): wealth = purse + box, and the box is robbed
    # through purse.draw_from_soul below (purse first, then the box)
    try:
        from db import strongbox
        boxes = strongbox.box_owners(conn)
    except Exception:
        boxes = {}
    if boxes:
        have = {r[0] for r in rich}
        rich = [(r[0], int(r[1] or 0) + boxes.get(r[0], 0), r[2], r[3]) for r in rich]
        for cid, vis, home, g in _rows(
                conn, "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false "
                      "AND NOT 'Player' IN c.roles RETURN c.id, c.visible_traits, "
                      "coalesce(c.home_id, ''), coalesce(c.gold, 0) ORDER BY c.id",
                {"ids": sorted(set(boxes) - have)}):
            if int(g or 0) + boxes[cid] >= HOARD_LINE_D:
                rich.append((cid, int(g or 0) + boxes[cid], vis, home))
    if not rich:
        return out
    ids = [r[0] for r in rich]
    usurers = {r[0] for r in _rows(
        conn, "MATCH (c:Character)-[e:INVOLVED_IN]->(x:Deed) WHERE c.id IN $ids AND x.kind = 'usury' "
              "AND e.role = 'actor' RETURN DISTINCT c.id ORDER BY c.id", {"ids": ids})}
    hits = []
    for cid, gold, vis, home in sorted(rich, key=lambda r: r[0]):
        p = chance(gold, "Greedy" in (vis or []), cid in usurers)
        if h01(f"burglary|{cid}|{mk}") < p:
            hits.append((cid, int(gold), home))
    if not hits:
        return out
    homes = _counties_of(conn, [h[2] for h in hits])
    hits = [h for h in hits if homes.get(h[2])]
    # THE QUIET WEEK: in the game's first week no natural housebreak at the player's own seat
    # county - the opening crime is the only one there (user, 11-24: "bombarded with
    # accusations"). Other counties still roll; the month marker above has already advanced.
    try:
        from db import finance_audit
        _q_county = finance_audit.quiet_seat(conn, d_ord)[1]
    except Exception:
        _q_county = None
    if _q_county:
        hits = [h for h in hits if homes.get(h[2]) != _q_county]
    if not hits:
        return out
    counties = {homes[h[2]] for h in hits}
    thieves = _thieves(conn, counties, d_ord, skip={h[0] for h in hits})
    struck = {r[0] for r in _rows(conn, "MATCH (x:Deed) WHERE x.id IN $ids RETURN x.id ORDER BY x.id",
                                  {"ids": [hit_id(h[0], mk) for h in hits]})}
    try:
        from db import rumours
        player_counties = set(rumours._player_counties(conn))
    except Exception:
        player_counties = set()
    for victim, gold, home in hits:
        did = hit_id(victim, mk)
        county = homes[home]
        if did in struck:
            continue                       # this month's burglary of him already happened
        thief = _pick(thieves.get(county) or [], f"burglary|thief|{victim}|{mk}")
        if not thief:
            continue                       # a county with no one to do it
        share = SHARE_LO + (SHARE_HI - SHARE_LO) * h01(f"burglary|share|{victim}|{mk}")
        take = int(gold * share)
        if take <= 0:
            continue
        minute = (int(d_ord) - 1) * 1440 + 120 + int(h01(f"burglary|min|{victim}|{mk}") * 180)
        in_player = county in player_counties
        fort_id = ""
        if in_player:
            try:
                from db import market_crimes as _mc
                fort_id = _mc._county_soke(conn, county)[1]
            except Exception: fort_id = ""
        moved = force_strongbox(conn, victim, thief, minute, take, did=did, county=county,
                                home=home, fort=fort_id)
        if not moved:
            continue                       # no deed (the coin stays), or nothing found to take
        case_id = (_open_player_burglary_inquiry(conn, did, victim, county, home, fort_id, minute, moved)
                   if in_player else "")
        out["hits"] += 1
        out["taken_d"] += int(moved)
        ev = {"victim": victim, "thief": thief, "county": county,
              "take": int(moved), "deed": did}
        if case_id:
            ev["case_id"] = case_id
        out["events"].append(ev)
    if out["events"]:
        log = st.setdefault("log", [])
        for ev in out["events"]:
            log.append([int(d_ord), ev["victim"], ev["thief"], ev["take"]])
        del log[:-LOG_KEEP]
    return out
