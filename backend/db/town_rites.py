"""town_rites.py - THE TOWN'S RITES (Living Towns, 2026-11-12).

Plan section 9 ("a notable's wedding, a baptism (stand godfather), a funeral. Attend and it is
remembered.") and 13b ("when told: a notable's wedding or baptism, by an invitation by letter").

WHAT HAPPENS. For every NOTABLE of a town of the lord's SEAT county (reeves.town_notables: the head,
the keepers, the heads of the first families) a WEDDING (a betrothal with a day, in the weeks before
it), a BIRTH (the child is baptised a week after) or a DEATH (buried the third day after) is a rite
of the town. The family writes to the lord, through the existing NPC-to-lord letter path
(bearer._letter_to_lord; the model writes the words from the facts `letter_facts` deals;
word.LETTER_PURPOSES['town_rite']): who, where, when. Reading it puts the rite on his calendar
(calendar_view: the 'rite' kind): until he has opened the letter it is nothing he knows.

THE RITE HAPPENS at its hour in the town's house of worship of the principal's faith
(holy_day.house_of): the family and a few of the town are there, placed the way the holy office's
congregation is placed - the schedule says so (`schedule_for`, a narrow hook in
schedule_model.resolve_schedule), the town tick walks them in (`town_tick`, the pattern of
outings.town_tick: only while the lord stands in that town) and out again, and a church entered
mid-rite finds them already there (`seed_church`, beside presence_seed's other seats).

IF THE LORD ATTENDS - he is in the church at the hour - the public deed `rite_attended` is recorded
with the family as its hosts and everyone standing in the church as witnesses: the hosts' regard for
him rises through the existing deed reaction (deed_kinds_new regard rule, virtues.DEED_VIRTUES for
what the rest make of it). At a baptism he may ask to STAND GODFATHER (a chip in the talk with a
parent; the parent's own answer through reply_to_offer, never a roll): the public deed `godparent`
binds him to the child (no relationship kind exists for a godparent and none is invented: the deed
is the record, `godparents_of` reads it).

IF HE WAS INVITED AND DOES NOT COME - he had opened the letter before the rite ended - the hosts
note it: a small fall of opinion and trust (`SNUB_*`), once. A letter he never opened, or opened too
late, is no snub: he was not told.

STORE: matters_state['town_rites'] (the matters whitelist, one store, no new column):
  {"rites": {rite id: entry}, "notables": {"day", "map": {cid: place}, "prev": {cid: place}}}
An entry: {id, kind: wedding|baptism|funeral, town, town_name, church, church_name, faith, day (ordinal),
hour, principals, hosts, cast, writer, letter_id, letter_tries, state: planned|done|missed|past|
cancelled|none, attended, snubbed, deed_id, godfather, godfather_declined, child, deceased}.
Nothing here speaks for anyone: the letter's words are the model's; the calendar's and the
schedule's lines are fixed narration of the facts.
"""
import datetime

STATE_KEY = "town_rites"
HOURS = {"wedding": 11, "baptism": 10, "funeral": 10}
RITE_MIN = 60               # the ceremony itself
ARRIVE_MIN = 20             # the cast stands at the church this long before the hour
LEAVE_MIN = 15              # and lingers this long after
BAPTISM_DAYS = 7            # a child is baptised a week after the birth (religion_ceremonies)
FUNERAL_DAYS = 3            # the dead are buried the third day after the death
WEDDING_AHEAD = 35          # a betrothal this far from its day is announced
NOTABLES_EVERY = 7          # the notables' list is re-read this often (days)
NOTABLES_LIMIT = 12
FAMILY_MAX = 5              # the family beside the principals
GUESTS_MAX = 3              # the town beside the family
HOSTS_MAX = 4
KEEP_DAYS = 30              # a closed rite stays in the store this long
LETTER_TRIES = 3
SNUB_OPINION = -6           # the family's note of a lord invited and absent
SNUB_TRUST = -3
EXCLUDE_CAUSES = frozenset({"execution", "slain_outlaw", "heresy", "sacrifice", "sacrificed"})
OPENED = ("read", "replied", "ignored")
_BAPTISM_FAITHS = frozenset({"rel_catholic", "rel_orthodox", "rel_cathar"})

# The schedule labels (schedule_model returns them through `schedule_for`).
ACT_WEDDING = "At the wedding rite"
ACT_BAPTISM = "At the baptism"
ACT_NAMING = "At the child's naming rite"
ACT_FUNERAL = "At the funeral rite"


# --------------------------------------------------------------------------- small reads

def _mt():
    from db import matters
    return matters


def _rch():
    from db import reeve_choosing
    return reeve_choosing


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _name(conn, cid):
    if not cid:
        return ""
    rows = _rows(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": cid})
    return (rows[0][0] if rows and rows[0][0] else "") or ""


def _as_date(d):
    if isinstance(d, datetime.datetime):
        return d.date()
    if isinstance(d, datetime.date):
        return d
    if isinstance(d, int) and d >= 1:
        return datetime.date.fromordinal(d)
    if isinstance(d, str) and len(d) >= 10:
        try:
            return datetime.date.fromisoformat(d[:10])
        except ValueError:
            return None
    return None


def _now_abs(conn):
    from db import drama_engine
    return int(drama_engine.now_abs(conn))


def rite_noun(kind, faith=""):
    """The word for the rite in the faith's own tongue: a baptism for the faiths that baptise,
    else a naming rite."""
    if kind == "wedding":
        return "wedding"
    if kind == "funeral":
        return "funeral"
    try:
        from db import religion_catalog
        fid = religion_catalog.resolve_id(faith) if faith else ""
    except Exception:
        fid = faith or ""
    return "baptism" if fid in _BAPTISM_FAITHS else "naming rite"


def _label(e):
    if e["kind"] == "wedding":
        return ACT_WEDDING
    if e["kind"] == "funeral":
        return ACT_FUNERAL
    return ACT_BAPTISM if rite_noun("baptism", e.get("faith") or "") == "baptism" else ACT_NAMING


# --------------------------------------------------------------------------- the store

_VER = [0]
_MEMO = {"ver": -1, "st": None, "cast": {}, "homes": {}}
_PLACED = {}        # cid -> {"rite", "town", "until"}: who this process stood in a church


def reset_memo():
    """One world's memo: tick_engine.configure calls this on a world switch (the schedule is asked
    from several threads, each with its own connection, so the memo is not keyed by one)."""
    _MEMO.update(ver=-1, st=None, cast={}, homes={})
    _PLACED.clear()
    _ROOMS.clear()


def load(conn):
    """The store (one shared dict until the next `save`)."""
    if _MEMO["ver"] == _VER[0] and _MEMO["st"] is not None:
        return _MEMO["st"]
    raw = _mt().load_matters_state(conn).get(STATE_KEY)
    st = raw if isinstance(raw, dict) else {}
    if not isinstance(st.get("rites"), dict):
        st["rites"] = {}
    if not isinstance(st.get("notables"), dict):
        st["notables"] = {"day": 0, "map": {}, "prev": {}}
    _MEMO.update(ver=_VER[0], st=st, cast={}, homes={})
    return st


def save(conn, st):
    """ONE short write of the matters state, never inside a transaction."""
    mt = _mt()
    ms = mt.load_matters_state(conn)
    ms[STATE_KEY] = st
    mt.save_matters_state(conn, ms)
    _VER[0] += 1
    _MEMO.update(ver=_VER[0], st=st, cast={}, homes={})


def _live(e):
    return isinstance(e, dict) and e.get("state") == "planned"


# --------------------------------------------------------------------------- the places and notables

def _places(conn, pid):
    return _rch().places(conn, pid)


def _refresh_notables(conn, pid, day_ord, st, force=False):
    """{cid: place id} of the seat county's notables, re-read every NOTABLES_EVERY days (the one
    read that costs queries). The list before is kept as `prev`: a notable who died since the last
    read is still known for what he was."""
    nb = st["notables"]
    if (not force and nb.get("map") and day_ord - int(nb.get("day") or 0) < NOTABLES_EVERY):
        return nb["map"], False
    from db import reeves
    new = {}
    for sid, _name_, _t in _places(conn, pid):
        try:
            for cid, _what, _pl in reeves.town_notables(conn, sid, NOTABLES_LIMIT):
                if cid:
                    new.setdefault(cid, sid)
        except Exception as exc:
            print(f"[town-rites] notables of {sid} skipped: {exc}")
    nb["prev"] = dict(nb.get("map") or {})
    nb["map"] = new
    nb["day"] = int(day_ord)
    return new, True


def _known_notables(st):
    nb = st["notables"]
    out = dict(nb.get("prev") or {})
    out.update(nb.get("map") or {})
    return out


def _faith_of(conn, cid, sid):
    try:
        from db import religion
        rid = religion.religion_of(conn, cid)[0]
        if rid:
            return rid
    except Exception:
        pass
    from db import holy_day
    return holy_day.place_faith(conn, sid) or "rel_catholic"


def _church(conn, sid, faith):
    from db import holy_day
    return holy_day.house_of(conn, sid, faith)


def _rooms(conn, struct_id):
    return [r[0] for r in _rows(
        conn, "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
              "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id", {"s": struct_id})]


_ROOMS = {}


def church_rooms(conn, struct_id):
    got = _ROOMS.get(struct_id)
    if got is None:
        got = _ROOMS[struct_id] = _rooms(conn, struct_id)
    return got


def _entrance(struct_id):
    import move_engine
    return move_engine.entrance_room_of(struct_id)


def _rite_room(conn, struct_id):
    try:
        from db import wedding_ceremony as wc
        if (r := wc.nave_room_of(conn, struct_id)): return r
    except Exception: pass
    return _entrance(struct_id)

def _player_companions(conn, pid):
    out = set()
    if not pid: return out
    try:
        from db import idle_engine as ie
        out |= set(ie.player_company_cids(pid) or ()) | set(ie.player_tails(parked=True) or ())
    except Exception: pass
    try:
        import tick_engine
        for j in (tick_engine._load_journeys() or ()):
            p = j.get("party") or {}
            if j.get("char_id") == pid or p.get("leader") == pid:
                for k in ("companions", "knights", "guards"): out.update(p.get(k) or ())
    except Exception: pass
    out.discard(pid); return out

def active_funeral_for(conn, cid):
    rites = (load(conn).get("rites") or {}) if cid else {}
    e = rites.get(f"rite:funeral:{cid}")
    return dict(e) if _live(e) else next((dict(x) for x in rites.values() if _live(x) and x.get("kind") == "funeral" and x.get("deceased") == cid), None)


# --------------------------------------------------------------------------- the cast

def _age_years(dob, on_day):
    d = _as_date(dob)
    if d is None:
        return None
    return (datetime.date.fromordinal(int(on_day)) - d).days // 365


def _adults(conn, ids, on_day, child_ok=()):
    """The living of `ids` fit to stand in a church as grown folk (a babe in arms is carried: the
    child of a baptism is let in by `child_ok`), in id order."""
    from db import ages
    ids = sorted({i for i in ids if i})
    if not ids:
        return []
    out = []
    for cid, dob in _rows(
            conn, "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false "
                  "RETURN c.id, c.dob ORDER BY c.id", {"ids": ids}):
        if cid in child_ok:
            out.append(cid)
            continue
        age = _age_years(dob, on_day)
        if age is None or age >= ages.ADULT_AGE:
            out.append(cid)
    return out


def _widows_of(conn, dead):
    """The living spouses a death left (MARRIED_TO is severed at death; WIDOW_OF keeps them)."""
    try:
        return [r[0] for r in _rows(
            conn, "MATCH (s:Character)-[:WIDOW_OF]->(c:Character {id: $c}) "
                  "WHERE coalesce(s.is_dead, false) = false RETURN DISTINCT s.id ORDER BY s.id",
            {"c": dead})]
    except Exception:
        return []


_RITE_HOME_TYPES = ("Fortification", "Hamlet", "Village", "Settlement")


def _home_places_of(conn, cids):
    """{cid: place_id} walking CONTAINS up from each soul's LOCATED_IN to Fortification/Hamlet/Village/Settlement."""
    ids = sorted({c for c in (cids or ()) if c})
    if not ids:
        return {}
    cur = {}
    for cid, lid, ltype in _rows(
            conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) WHERE c.id IN $ids "
                  "RETURN c.id, l.id, l.type ORDER BY c.id, l.id", {"ids": ids}):
        cur.setdefault(cid, (lid, ltype))
    out = {}
    pending = {}
    for cid, (lid, ltype) in cur.items():
        if ltype in _RITE_HOME_TYPES:
            out[cid] = lid
        elif lid:
            pending[cid] = lid
    for _ in range(4):
        if not pending:
            break
        nids = sorted(set(pending.values()))
        parents = {}
        for child_id, pid, ptype in _rows(
                conn, "MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode) WHERE l.id IN $ids "
                      "RETURN l.id, p.id, p.type ORDER BY l.id, p.id", {"ids": nids}):
            parents.setdefault(child_id, (pid, ptype))
        nxt = {}
        for cid, lid in pending.items():
            par = parents.get(lid)
            if not par:
                continue
            if par[1] in _RITE_HOME_TYPES:
                out[cid] = par[0]
            else:
                nxt[cid] = par[0]
        pending = nxt
    return out


def _place_meta(conn, place_ids):
    """{pid: (type, x, y, county_id)} for place nodes."""
    ids = sorted({p for p in (place_ids or ()) if p})
    if not ids:
        return {}
    meta = {}
    for pid, ptype, px, py in _rows(
            conn, "MATCH (l:LocationNode) WHERE l.id IN $ids RETURN l.id, l.type, l.x, l.y ORDER BY l.id",
            {"ids": ids}):
        meta[pid] = [ptype, px, py, None]
    for pid, cid in _rows(
            conn, "MATCH (co:LocationNode {type: 'County'})-[:CONTAINS]->(l:LocationNode) "
                  "WHERE l.id IN $ids RETURN l.id, co.id ORDER BY l.id, co.id", {"ids": ids}):
        if pid in meta and meta[pid][3] is None:
            meta[pid][3] = cid
    return {k: tuple(v) for k, v in meta.items()}


def _family(conn, anchors, town_souls, sid=None):
    """Spouses first, then close kin (parents, children, siblings, grandchildren), id order within
    each, of the anchors: same-town kin first, plus close living kin in the same county's keep,
    Hamlet, or nearby Village/Settlement within outings.OUTING_WALK_BOUND_UNITS."""
    import math
    from db import kin, outings
    spouses, relatives = [], []
    for a in anchors:
        both = [r[0] for r in _rows(conn, "MATCH (a:Character {id: $a})-[:MARRIED_TO]-(s:Character) "
                                          "RETURN DISTINCT s.id ORDER BY s.id", {"a": a})]
        for s in both + _widows_of(conn, a):
            if s not in spouses:
                spouses.append(s)
        for k in sorted(kin.close_kin(conn, a, include_self=False)):
            if k not in relatives:
                relatives.append(k)
    ordered = []
    for c in spouses + relatives:
        if c not in ordered and c not in anchors:
            ordered.append(c)
    out = [c for c in ordered if c in town_souls]
    ext = [c for c in ordered if c not in town_souls]
    if sid and ext:
        skip_roles = set()
        for cid, roles in _rows(
                conn, "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.roles ORDER BY c.id",
                {"ids": sorted(ext)}):
            if set(roles or ()) & {"Visiting", "Shadow", "Contact"}:
                skip_roles.add(cid)
        homes = _home_places_of(conn, [c for c in ext if c not in skip_roles])
        meta = _place_meta(conn, [sid] + list(homes.values()))
        smeta = meta.get(sid)
        if smeta:
            _st, sx, sy, s_co = smeta
            bound = outings.OUTING_WALK_BOUND_UNITS
            for c in ext:
                hp = homes.get(c)
                pm = meta.get(hp) if hp else None
                if not pm:
                    continue
                pt, px, py, p_co = pm
                if pt not in _RITE_HOME_TYPES:
                    continue
                has_xy = sx is not None and sy is not None and px is not None and py is not None
                dist = math.hypot(float(px) - float(sx), float(py) - float(sy)) if has_xy else None
                same_co = bool(s_co and p_co == s_co)
                if pt in ("Fortification", "Hamlet"):
                    ok = same_co and (dist is None or dist <= bound)
                else:
                    ok = (dist is not None and dist <= bound) or (dist is None and same_co)
                if ok:
                    out.append(c)
    return out


def _head_of(conn, sid):
    rows = _rows(conn, "MATCH (c:Character)-[:HEADS]->(l:LocationNode {id: $l}) "
                       "WHERE coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id",
                 {"l": sid})
    return rows[0][0] if rows else ""


def _build_cast(conn, pid, sid, kind, principals, day, child="", deceased="", church_id=""):
    """(hosts, cast, writer) for a rite. The principals who live; the family; a few of the town; church officiant."""
    rch = _rch()
    from db import reeves
    comps = _player_companions(conn, pid)
    town_souls = rch._souls_of(conn, sid)
    alive_pr = _adults(conn, principals, day, child_ok=(child,) if child else ())
    anchors = [p for p in principals if p != child and p != deceased] or list(principals)
    anchors = [a for a in anchors if a]
    fam = _adults(conn, _family(conn, [deceased] if deceased else anchors, town_souls, sid=sid), day)
    fam = [c for c in fam if c != pid and c != deceased and c not in comps]
    fam_dead_check = [c for c in fam if c not in alive_pr]
    if kind == "funeral":
        hosts = fam_dead_check[:HOSTS_MAX]
    else:
        hosts = [c for c in alive_pr if c != child][:HOSTS_MAX]
        for c in fam_dead_check:
            if len(hosts) >= HOSTS_MAX:
                break
            if kind == "wedding" or c in _parents_of(conn, child):
                hosts.append(c)
    cast = []
    for c in list(alive_pr) + fam_dead_check[:FAMILY_MAX]:
        if c and c != pid and c != deceased and c not in comps and c not in cast:
            cast.append(c)
    try:
        guests = [c for c, _w, _p in reeves.town_notables(conn, sid, 6)]
    except Exception:
        guests = []
    added = 0
    for c in _adults(conn, guests, day):
        if added >= GUESTS_MAX:
            break
        if c != pid and c != deceased and c not in comps and c not in cast:
            cast.append(c)
            added += 1
    try:
        off = __import__("db.wedding_ceremony", fromlist=["officiant_for_church"]).officiant_for_church(conn, church_id, town_id=sid)
        if off and off not in (pid, deceased) and off not in comps and off not in cast: cast.append(off)
    except Exception: pass
    writer = ""
    for c in hosts:
        if c != child:
            writer = c
            break
    if not writer:
        head = _head_of(conn, sid)
        if head and head != deceased and head != pid:
            writer = head
    if not writer:
        for c in cast:
            if c != child:
                writer = c
                break
    return hosts, cast, writer


def _parents_of(conn, child):
    if not child:
        return set()
    from db import kin, pass_memo
    if pass_memo.is_active():
        return set(kin.graph(conn).pp.get(child, ()))
    return {r[0] for r in _rows(conn, "MATCH (p:Character)-[:IS_PARENT_OF]->(k:Character {id: $k}) "
                                      "RETURN p.id", {"k": child})}


# --------------------------------------------------------------------------- the letter

def _when_words(day_ord, hour):
    from db import calendar_view as cv
    d = datetime.date.fromordinal(int(day_ord))
    return f"{cv.long_date(d)}, at {cv._hour_words(int(hour) * 60)}"


def letter_facts(conn, e):
    """The facts the family's letter must carry (the model writes the letter from them,
    word.LETTER_PURPOSES['town_rite']): who, what, where, when. PROMPT TEXT - orchestrator owns
    wording: the lines below are FACTS only, no example of a voice."""
    town = e.get("town_name") or "the town"
    church = e.get("church_name") or "the church"
    when = _when_words(e["day"], e["hour"])
    writer = _name(conn, e.get("writer"))
    pr = [_name(conn, c) for c in e.get("principals") or []]
    facts = [f"The writer is {writer}, of {town}."]
    if e["kind"] == "wedding":
        a, b = (pr + ["", ""])[:2]
        facts.append(f"{a} and {b} are to be married.")
        if e.get("writer") in (e.get("principals") or []):
            facts.append("The writer is one of the two to be married.")
        facts.append(f"The wedding will be kept at {church} in {town}, on {when}.")
        facts.append("The writer asks the lord to come and be there.")
    elif e["kind"] == "baptism":
        noun = rite_noun("baptism", e.get("faith") or "")
        child = _name(conn, e.get("child"))
        parents = [_name(conn, c) for c in sorted(_parents_of(conn, e.get("child")))]
        facts.append(f"A child, {child}, has been born"
                     + (f" to {' and '.join(p for p in parents if p)}" if parents else "")
                     + " in the writer's family.")
        facts.append(f"The child's {noun} will be at {church} in {town}, on {when}.")
        facts.append("The writer asks the lord to come and be there.")
    else:
        dead = _name(conn, e.get("deceased"))
        facts.append(f"{dead} of {town} has died.")
        facts.append(f"{dead} is to be laid to rest from {church} in {town}, on {when}.")
        facts.append("The writer asks the lord to come and stand with the family.")
    return facts


def send_letter(conn, pid, e):
    """Mint the family's letter (held, soul-voiced, through the existing NPC-to-lord path).
    -> letter id or ''."""
    if not e.get("writer"):
        return ""
    try:
        from db import bearer
        lid = bearer._letter_to_lord(conn, e["writer"], pid, "town_rite", letter_facts(conn, e))
        return lid or ""
    except Exception as exc:
        print(f"[town-rites] letter not sent ({e.get('id')}): {exc}")
        return ""


def letter_opened(conn, e):
    """(opened, read_minute) - has the lord opened this rite's letter?"""
    lid = e.get("letter_id") or ""
    if not lid:
        return False, 0
    try:
        from db import post_engine as pe
        letter = pe.load_letter(conn, lid)
    except Exception:
        return False, 0
    if not letter or letter.get("state") not in OPENED:
        return False, 0
    return True, int(letter.get("read_minute") or 0)


# --------------------------------------------------------------------------- registering a rite

def _stage_bier(conn, deceased, church_id, now_abs):
    if deceased and church_id:
        try: __import__("db.graves", fromlist=["stage_funeral_bier"]).stage_funeral_bier(conn, deceased, church_id, now_abs)
        except Exception: pass


def _register(conn, st, pid, kind, key, sid, principals, day, *, child="", deceased="", cause=""):
    """Make the rite's entry (once: the id is the thing's own) and send its letter. -> entry or None."""
    rid = f"rite:{kind}:{key}"
    if rid in st["rites"]:
        return None
    lead = deceased if kind == "funeral" else principals[0]
    faith = _faith_of(conn, lead, sid)
    church = _church(conn, sid, faith)
    place_row = _rows(conn, "MATCH (s:LocationNode {id: $s}) RETURN s.name", {"s": sid})
    e = {"id": rid, "kind": kind, "town": sid,
         "town_name": (place_row[0][0] if place_row else "") or "",
         "church": (church or {}).get("id") or "", "church_name": (church or {}).get("name") or "",
         "faith": faith, "day": int(day), "hour": HOURS[kind],
         "principals": [c for c in principals if c], "hosts": [], "cast": [], "writer": "",
         "letter_id": "", "letter_tries": 0, "state": "planned", "attended": False,
         "snubbed": False, "deed_id": "", "godfather": "", "godfather_declined": False,
         "child": child or "", "deceased": deceased or "", "cause": cause or ""}
    st["rites"][rid] = e
    if not church:
        e["state"] = "none"           # the town has no house of this faith: no rite is kept
        return e
    hosts, cast, writer = _build_cast(conn, pid, sid, kind, e["principals"], int(day),
                                      child=child, deceased=deceased, church_id=e["church"])
    e["hosts"], e["cast"], e["writer"] = hosts, cast, writer
    if kind == "funeral":
        _stage_bier(conn, deceased, e["church"], _now_abs(conn))
    if writer:
        e["letter_tries"] = 1
        e["letter_id"] = send_letter(conn, pid, e)
    return e


def _notable_of(nmap, cids):
    for c in cids:
        if c in nmap:
            return nmap[c]
    return ""


def scan_weddings(conn, st, pid, nmap, today):
    """Betrothals with a day within WEDDING_AHEAD whose pair, or whose parents, include a notable."""
    d0 = datetime.date.fromordinal(today)
    d1 = datetime.date.fromordinal(today + WEDDING_AHEAD)
    pairs = {}
    for a, b, wd in _rows(
            conn, "MATCH (a:Character)-[r:BETROTHED_TO]->(b:Character) "
                  "WHERE r.wed_day > $d0 AND r.wed_day <= $d1 "
                  "AND coalesce(a.is_dead, false) = false AND coalesce(b.is_dead, false) = false "
                  "RETURN a.id, b.id, r.wed_day ORDER BY a.id, b.id", {"d0": d0, "d1": d1}):
        key = tuple(sorted((a, b)))
        if key not in pairs and _as_date(wd):
            pairs[key] = _as_date(wd).toordinal()
    made = 0
    for (a, b), wday in sorted(pairs.items()):
        rid = f"rite:wedding:{a}:{b}"
        if rid in st["rites"] or pid in (a, b):
            continue
        kin_of = set(_parents_of(conn, a)) | set(_parents_of(conn, b))
        sid = _notable_of(nmap, [a, b] + sorted(kin_of))
        if not sid:
            continue
        if _register(conn, st, pid, "wedding", f"{a}:{b}", sid, [a, b], wday):
            made += 1
    return made


def scan_births(conn, st, pid, nmap, today):
    """Children born within the last few days to a notable: the baptism is a week after the birth."""
    d0 = datetime.date.fromordinal(today - (BAPTISM_DAYS - 3))
    d1 = datetime.date.fromordinal(today)
    kids = {}
    for kid, dob, par in _rows(
            conn, "MATCH (p:Character)-[:IS_PARENT_OF]->(k:Character) "
                  "WHERE k.dob >= $d0 AND k.dob <= $d1 AND coalesce(k.is_dead, false) = false "
                  "RETURN k.id, k.dob, p.id ORDER BY k.id, p.id", {"d0": d0, "d1": d1}):
        if _as_date(dob):
            kids.setdefault(kid, [_as_date(dob).toordinal(), []])[1].append(par)
    made = 0
    for kid, (dob_ord, parents) in sorted(kids.items()):
        rid = f"rite:baptism:{kid}"
        if rid in st["rites"] or pid in parents:
            continue
        sid = _notable_of(nmap, parents)
        if not sid:
            continue
        day = dob_ord + BAPTISM_DAYS
        if day <= today:
            continue
        if _register(conn, st, pid, "baptism", kid, sid, sorted(parents) + [kid], day, child=kid):
            made += 1
    return made


def scan_deaths(conn, st, pid, today):
    """A notable (as the lists last had him) who has died within the last days: the funeral is the
    third day after. The dead leave the lists once looked at."""
    known = _known_notables(st)
    if not known:
        return 0
    made = 0
    ids = sorted(known)
    dead = _rows(conn, "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = true "
                       "RETURN c.id, coalesce(c.died_minute, 0), coalesce(c.death_cause, '') "
                       "ORDER BY c.id", {"ids": ids})
    nb = st["notables"]
    for cid, died_min, cause in dead:
        sid = known.get(cid)
        died_day = int(died_min) // 1440
        rid = f"rite:funeral:{cid}"
        for lst in (nb.get("map"), nb.get("prev")):
            if isinstance(lst, dict):
                lst.pop(cid, None)
        if rid in st["rites"] or cause in EXCLUDE_CAUSES or not sid:
            continue
        day = died_day + FUNERAL_DAYS
        if day <= today:
            continue
        if pid in _widows_of(conn, cid):
            continue                # his own wife's burying is no town's rite
        if _register(conn, st, pid, "funeral", cid, sid, [cid], day, deceased=cid, cause=cause):
            made += 1
    return made


# --------------------------------------------------------------------------- the day pass

def _married(conn, a, b):
    return bool(_rows(conn, "MATCH (a:Character {id: $a})-[:MARRIED_TO]->(b:Character {id: $b}) "
                            "RETURN 1 AS x ORDER BY x LIMIT 1", {"a": a, "b": b}))


def _betrothed(conn, a, b):
    return bool(_rows(conn, "MATCH (a:Character {id: $a})-[:BETROTHED_TO]->(b:Character {id: $b}) "
                            "RETURN 1 AS x ORDER BY x LIMIT 1", {"a": a, "b": b}))


def _alive(conn, cid):
    rows = _rows(conn, "MATCH (c:Character {id: $c}) "
                       "RETURN coalesce(c.is_dead, false)", {"c": cid})
    return bool(rows) and not rows[0][0]


def _snub(conn, e, lord):
    """The family notes that the lord, invited, did not come: a small fall of opinion and trust."""
    from db.drama_engine import _bump_edge
    n = 0
    for h in e.get("hosts") or []:
        if not h or h == lord or not _alive(conn, h):
            continue
        try:
            _bump_edge(conn, h, lord, "OPINION_OF", SNUB_OPINION)
            _bump_edge(conn, h, lord, "TRUST_OF", SNUB_TRUST)
            n += 1
        except Exception as exc:
            print(f"[town-rites] snub {h} skipped: {exc}")
    return n


def close_out(conn, st, pid, today):
    """The day's housekeeping: a wedding whose couple did not marry, or a child who died, is
    cancelled; a rite past is closed (done / missed / past); old entries are dropped; a letter that
    failed to mint is tried again. -> True when anything changed."""
    changed = False
    for rid, e in sorted(st["rites"].items()):
        if not isinstance(e, dict):
            continue
        if _live(e):
            # CANCELLATIONS hold on ANY day the pass runs (review 2026-11-12): the pass runs once
            # with the final day after a multi-day Wait / journey / Span, so `day == today` alone
            # skipped a wedding whose couple never married (and a dead infant's baptism) straight
            # into the snub below, and left a broken wedding on the calendar until its day.
            if not e.get("attended"):
                if e["kind"] == "wedding":
                    a, b = (e["principals"] + ["", ""])[:2]
                    wed = _married(conn, a, b) or _married(conn, b, a)
                    still_b = ((_betrothed(conn, a, b) or _betrothed(conn, b, a))
                               and _alive(conn, a) and _alive(conn, b))
                    if e["day"] < today:
                        gone = not wed
                    elif e["day"] == today:
                        gone = (not wed) and not (still_b and (_now_abs(conn) % 1440) < 12 * 60 + 15)
                    else:       # before the day: the betrothal must still stand and both be alive
                        gone = not wed and not still_b
                    if gone:
                        e["state"], changed = "cancelled", True
                        continue
                if e["kind"] == "baptism" and e.get("child") and not _alive(conn, e["child"]):
                    e["state"], changed = "cancelled", True
                    continue
            if e["day"] < today:
                changed = True
                if e.get("attended"):
                    e["state"] = "done"
                else:
                    opened, read_min = letter_opened(conn, e)
                    end = e["day"] * 1440 + e["hour"] * 60 + RITE_MIN
                    if opened and 0 < read_min < end and not e.get("snubbed"):
                        _snub(conn, e, pid)
                        e["snubbed"], e["state"] = True, "missed"
                    else:
                        e["state"] = "past"
            elif not e.get("letter_id") and e.get("writer") and int(e.get("letter_tries") or 0) < LETTER_TRIES:
                e["letter_tries"] = int(e.get("letter_tries") or 0) + 1
                e["letter_id"] = send_letter(conn, pid, e)
                changed = changed or bool(e["letter_id"])
        if e["day"] < today - KEEP_DAYS:
            st["rites"].pop(rid, None)
            changed = True
    return changed


def daily_pass(conn, day_ord, events=None):
    """The day pass (tick_engine._run_day_passes_impl; the Span runs the same one). Idempotent: every
    rite has an id of its own and is made once. -> rites made today."""
    day_ord = int(day_ord)
    pid = _mt().player_id(conn)
    if not pid:
        return 0
    st = load(conn)
    changed = False
    made = 0
    if _places(conn, pid):
        nmap, fresh = _refresh_notables(conn, pid, day_ord, st)
        changed = changed or fresh
        if _known_notables(st):
            for fn in (scan_weddings, scan_births):
                try:
                    made += fn(conn, st, pid, nmap, day_ord)
                except Exception as exc:
                    print(f"[town-rites] {fn.__name__} skipped: {exc}")
            try:
                made += scan_deaths(conn, st, pid, day_ord)
            except Exception as exc:
                print(f"[town-rites] scan_deaths skipped: {exc}")
    if close_out(conn, st, pid, day_ord):
        changed = True
    if made or changed:
        save(conn, st)
    return made


# --------------------------------------------------------------------------- the calendar

def calendar_lines(conn, pid, today_ord):
    """[{ord, title, minute, until, place, place_id, who}] for the rites the lord has been TOLD of
    (he has opened the family's letter) and that are still ahead. Reads only."""
    out = []
    try:
        st = load(conn)
    except Exception:
        return out
    for rid, e in sorted(st["rites"].items()):
        if not _live(e) or e["day"] < int(today_ord):
            continue
        opened, _m = letter_opened(conn, e)
        if not opened:
            continue
        names = [_name(conn, c) for c in e["principals"] if c != e.get("child")]
        town = e.get("town_name") or ""
        if e["kind"] == "wedding":
            title = f"The wedding of {' and '.join(n for n in names if n)}" + (f" in {town}" if town else "")
        elif e["kind"] == "baptism":
            noun = rite_noun("baptism", e.get("faith") or "")
            title = f"The {noun} of {_name(conn, e.get('child'))}" + (f" in {town}" if town else "")
        else:
            title = f"The funeral of {_name(conn, e.get('deceased'))}" + (f" in {town}" if town else "")
        who = [{"cid": c, "name": _name(conn, c)} for c in e["principals"][:2]]
        out.append({"ord": int(e["day"]), "title": title, "minute": e["hour"] * 60,
                    "until": e["hour"] * 60 + RITE_MIN, "place": e.get("church_name") or None,
                    "place_id": e.get("church") or None, "who": who, "ref": rid})
    return out


# --------------------------------------------------------------------------- the schedule

def _today_rites(conn, day):
    """{rite id: entry} of the live rites on `day` (memoised until the store is next written)."""
    st = load(conn)
    got = _MEMO["cast"].get(day)
    if got is None:
        got = _MEMO["cast"][day] = {rid: e for rid, e in st["rites"].items()
                                    if _live(e) and e["day"] == day and e.get("church")}
    return got


def _window(e):
    start = e["hour"] * 60
    return start - ARRIVE_MIN, start + RITE_MIN + LEAVE_MIN


def _eligible_cast(conn, cids, day):
    """Subset of `cids` who are living, not travelling, not confined/gaoled/outlawed, and not Visiting."""
    ids = sorted({c for c in cids if c})
    if not ids:
        return set()
    trav = _travellers()
    if conn is not None:
        try:
            import json as _json
            from db.journey_runtime import travelling_cids
            jr = _rows(conn, "MATCH (g:GameState) RETURN g.journeys ORDER BY g.id LIMIT 1")
            if jr and jr[0][0]:
                trav |= set(travelling_cids(_json.loads(jr[0][0])))
        except Exception:
            pass
    ids = [c for c in ids if c not in trav]
    if not ids:
        return set()
    ok = set()
    for cid, dead, roles, gaol, outl in _rows(
            conn, "MATCH (c:Character) WHERE c.id IN $ids "
                  "RETURN c.id, coalesce(c.is_dead, false), c.roles, "
                  "coalesce(c.gaoled_until_day, 0), coalesce(c.outlawed, false)",
            {"ids": ids}):
        if not dead and "Visiting" not in (roles or ()) and int(gaol or 0) <= int(day) and not bool(outl):
            ok.add(cid)
    comps = _player_companions(conn, _mt().player_id(conn)) if conn is not None else set()
    return (ok - _confined(conn, ok) - comps) if ok else set()


def schedule_for(conn, cid, g_date, minutes):
    """-> {"activity", "node"} when `cid` stands in a rite's cast in its window (the church, the
    rite's label), else None. The hook in schedule_model.resolve_schedule: a dict lookup on every
    day with no rite."""
    try:
        if not g_date:
            return None
        d_ord = g_date.toordinal()
        rites = _today_rites(conn, d_ord)
        if not rites:
            return None
        m = int(minutes or 0) % 1440
        import world_clock
        dk = str(g_date)
        for rid in sorted(rites):
            e = rites[rid]
            if cid not in e["cast"]:
                continue
            lo, hi = _window(e)
            if cid not in (e.get("principals") or ()):
                lo += world_clock.phase_jitter(cid, dk, f"tr_in|{rid}", -5, 10)
                hi += world_clock.phase_jitter(cid, dk, f"tr_out|{rid}", -10, 8)
            if lo <= m < hi:
                if cid not in _eligible_cast(conn, [cid], d_ord):
                    return None
                from db import holy_day
                node = holy_day.house_of(conn, e["town"], e["faith"])
                if node:
                    return {"activity": _label(e), "node": node}
            if e.get("kind") == "funeral" and e.get("church"):
                cs, ce = int(e.get("hour") or 10) * 60, int(e.get("hour") or 10) * 60 + RITE_MIN
                if (cs - 30 <= m < lo) or (hi <= m < ce + 30):
                    if cid not in _eligible_cast(conn, [cid], d_ord):
                        return None
                    trow = _rows(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.id, l.name, l.type", {"id": e["town"]})
                    if trow:
                        return {"activity": "In the funeral procession",
                                "node": {"id": trow[0][0], "name": trow[0][1] or "", "type": trow[0][2] or "Settlement"},
                                "door_of": e["church"]}
        return None
    except Exception as exc:
        print(f"[town-rites] schedule skipped for {cid}: {exc}")
        return None


def active_cast(conn, d, minute):
    """All cids standing in any live rite's 95-min window at `(d, minute)` (0 queries when none)."""
    d = _as_date(d)
    if not d:
        return set()
    out, m = set(), int(minute or 0) % 1440
    for e in _today_rites(conn, d.toordinal()).values():
        lo, hi = _window(e)
        if lo <= m < hi:
            out.update(e["cast"])
    return out


def away_cids(conn, place_id, d, hour_f):
    """Cross-home kin whose durable home is `place_id` currently away attending a rite in another
    town during its 95-min window (character_locations-only; never mutates LOCATED_IN)."""
    d = _as_date(d)
    if not d or not place_id:
        return set()
    d_ord = d.toordinal()
    rites = _today_rites(conn, d_ord)
    if not rites:
        return set()
    m = int(round(float(hour_f) * 60.0)) % 1440
    cands = set()
    for e in rites.values():
        if e["town"] == place_id:
            continue
        lo, hi = _window(e)
        if lo <= m < hi:
            cands.update(e["cast"])
    if not cands:
        return set()
    cands = _eligible_cast(conn, cands, d_ord)
    if not cands:
        return set()
    if _MEMO.get("homes_day") != d_ord:
        _MEMO["homes"] = {}
        _MEMO["homes_day"] = d_ord
    hcache = _MEMO.setdefault("homes", {})
    missing = [c for c in sorted(cands) if c not in hcache]
    if missing:
        found = _home_places_of(conn, missing)
        for c in missing:
            hcache[c] = found.get(c, "")
    return {c for c in cands if hcache.get(c) == place_id}


def away_tick(conn, place_id, now_abs, locations):
    """Walk cross-home rite attendees out of their home keep/hamlet/village during the rite window
    (character_locations only; respects parley/talk/walking)."""
    out = []
    try:
        if locations is None or not place_id or int(now_abs) < 1440:
            return out
        day, minute = divmod(int(now_abs), 1440)
        gone = away_cids(conn, place_id, day, minute / 60.0)
        if not gone:
            return out
        held = _held_set()
        from db import idle_engine as ie
        from db import outings as _out_tr
        is_fort = bool(_rows(conn, "MATCH (l:LocationNode {id: $p}) WHERE l.type = 'Fortification' RETURN l.id", {"p": place_id}))
        for cid in sorted(gone):
            cur = locations.get(cid)
            if not cur or cid in _PLACED or cid in held or _held(cid):
                continue
            if is_fort and not _out_tr._under_fort(conn, cur, place_id):
                continue
            res = ie.send_to(conn, place_id, cid, _name(conn, cid), None, "", locations, int(now_abs),
                             why="town_rite_away")
            if res in ("walk", "placed"):
                out.append(cid)
    except Exception as exc:
        print(f"[town-rites] away tick skipped for {place_id}: {exc}")
    return out


def cast_in_window(conn, settlement_id, now_abs):
    """The cids a rite of this town holds this minute (the town tick's resident loop leaves them to
    the rite)."""
    out = set()
    try:
        day, m = divmod(int(now_abs), 1440)
        for e in _today_rites(conn, day).values():
            if e["town"] != settlement_id:
                continue
            lo, hi = _window(e)
            if lo <= m < hi:
                out.update(e["cast"])
    except Exception as exc:
        print(f"[town-rites] cast read skipped: {exc}")
    return out


# --------------------------------------------------------------------------- the church, minute by minute

def _held(cid):
    try:
        from db import outings
        return cid in outings._feet_held() or outings._in_lords_talk(cid)
    except Exception:
        return False


def _place(conn, cid, e, room, until, locations, now_abs, held, name=""):
    """Stand one soul of the cast in the church (the walk-in is idle_engine.send_to's)."""
    if locations.get(cid) in church_rooms(conn, e["church"]):
        _PLACED[cid] = {"rite": e["id"], "town": e["town"], "church": e["church"], "until": until}
        return True
    if cid in held or _held(cid):
        return False
    from db import idle_engine as ie
    res = ie.send_to(conn, e["town"], cid, name or _name(conn, cid), room, e.get("church_name") or "",
                     locations, now_abs, why="town_rite")
    if res in ("placed", "walk", "already"):
        _PLACED[cid] = {"rite": e["id"], "town": e["town"], "church": e["church"], "until": until}
        return True
    return False


def _sendoff(conn, settlement_id, now_abs, locations, held):
    """The cast whose rite is over go off the map again (the town's own loop takes a written soul
    home). Held while the lord is talking with them; never evicts someone who already left the church."""
    out = []
    for cid, rec in sorted(_PLACED.items()):
        if rec["town"] != settlement_id or now_abs < rec["until"]:
            continue
        ch_id = rec.get("church") or ""
        rooms = church_rooms(conn, ch_id) if ch_id else ()
        cur = locations.get(cid)
        if not cur or (rooms and cur not in rooms):
            _PLACED.pop(cid, None)
            continue
        if cid in held or _held(cid):
            continue
        try:
            from db import idle_engine as ie
            ie.send_to(conn, settlement_id, cid, _name(conn, cid), None, "", locations, now_abs,
                       why="town_rite_over")
        except Exception as exc:
            print(f"[town-rites] sendoff {cid} skipped: {exc}")
        if not locations.get(cid):
            _PLACED.pop(cid, None)
        out.append(cid)
    return out


def town_tick(conn, settlement_id, now_abs, locations, minutes=0):
    """The town side, while the lord stands in `settlement_id` (tick_engine's town pass, beside
    outings.town_tick): stand each rite's cast in its church from ARRIVE_MIN before the hour, send
    them off again after, and when the lord himself is in the church at the hour - he attends.
    `minutes` is the stride the pass covers: a lord who Waits an hour inside the church has been there
    for the ceremony though no tick fell inside it. Never raises.
    -> {'in': [...], 'out': [...], 'attended': [rite ids]}."""
    done = {"in": [], "out": [], "attended": []}
    try:
        if locations is None or not settlement_id or int(now_abs) < 1440:
            return done
        now_abs = int(now_abs)
        day, minute = divmod(now_abs, 1440)
        held = _held_set()
        done["out"] = _sendoff(conn, settlement_id, now_abs, locations, held)
        pid = _mt().player_id(conn)
        for rid, e in sorted(_today_rites(conn, day).items()):
            if e["town"] != settlement_id:
                continue
            lo, hi = _window(e)
            if not (lo <= minute < hi):
                continue
            room = _rite_room(conn, e["church"])
            if not room:
                continue
            if e["kind"] == "funeral":
                _stage_bier(conn, e.get("deceased"), e["church"], now_abs)
            until = day * 1440 + hi
            confined = _confined(conn, e["cast"])
            living = _living(conn, e["cast"])
            comps = _player_companions(conn, pid)
            for cid in e["cast"]:
                if cid == pid or cid in confined or cid in comps or cid not in living:
                    continue
                if _place(conn, cid, e, room, until, locations, now_abs, held):
                    done["in"].append(cid)
            cs, ce = e["hour"] * 60, e["hour"] * 60 + RITE_MIN
            prev = minute - max(0, int(minutes or 0))
            if pid and not e.get("attended") and minute >= cs and prev < ce \
                    and locations.get(pid) in church_rooms(conn, e["church"]):
                if attend(conn, pid, e, now_abs, locations):
                    done["attended"].append(rid)
    except Exception as exc:
        print(f"[town-rites] town tick skipped: {exc}")
    return done


def _travellers():
    """Who is away on a road."""
    try:
        import tick_engine
        from db.journey_runtime import travelling_cids
        return set(travelling_cids(tick_engine._load_journeys()))
    except Exception:
        return set()


def _held_set():
    """Whose feet another engine owns this minute, and who is away on a road."""
    out = _travellers()
    try:
        from db import outings
        out |= set(outings._feet_held())
    except Exception:
        pass
    return out


def _living(conn, cids):
    ids = sorted({c for c in cids if c})
    if not ids:
        return set()
    return {r[0] for r in _rows(
        conn, "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false "
              "RETURN c.id", {"ids": ids})}


def _confined(conn, cids):
    try:
        from db import holy_day
        return set(holy_day.confined_among(conn, list(cids)))
    except Exception:
        return set()


def seed_church(conn, struct_id, locations, parley_members=()):
    """A church entered (or loaded into) mid-rite finds its cast already there: stand them in the
    entrance room at once (door law respected). -> how many were placed."""
    moved = 0
    try:
        if locations is None or not struct_id:
            return 0
        row = _rows(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time")
        if not row or not _as_date(row[0][0]):
            return 0
        day = _as_date(row[0][0]).toordinal()
        minute = int(row[0][1] if row[0][1] is not None else 480)
        now_abs = day * 1440 + minute
        pid = _mt().player_id(conn)
        for rid, e in sorted(_today_rites(conn, day).items()):
            if e["church"] != struct_id:
                continue
            lo, hi = _window(e)
            if not (lo <= minute < hi):
                continue
            room = _rite_room(conn, struct_id)
            if not room:
                continue
            if e["kind"] == "funeral":
                _stage_bier(conn, e.get("deceased"), struct_id, now_abs)
            from db import door_locks
            confined = _confined(conn, e["cast"])
            living = _living(conn, e["cast"])
            away = _travellers()
            comps = _player_companions(conn, pid)
            for cid in e["cast"]:
                if cid == pid or cid in confined or cid in comps or cid in (parley_members or ()) \
                        or cid not in living or cid in away:
                    continue
                if locations.get(cid) in church_rooms(conn, struct_id):
                    _PLACED[cid] = {"rite": rid, "town": e["town"], "until": day * 1440 + hi}
                    continue
                if _held(cid):
                    continue
                try:
                    if door_locks.sealed_against(conn, cid, room, now_abs, locations):
                        continue
                except Exception as exc:
                    print(f"[town-rites] sealed check skipped for {cid}: {exc}")
                locations[cid] = room
                _PLACED[cid] = {"rite": rid, "town": e["town"], "until": day * 1440 + hi}
                moved += 1
            # THE LORD WALKED IN on the ceremony: he was THERE. Mark it now (the cast is standing
            # round him, the witnesses), not at the next 5-minute tick - he may talk to the family
            # and leave before one runs, and the day pass must not snub him for a rite he attended.
            cs, ce = e["hour"] * 60, e["hour"] * 60 + RITE_MIN
            if pid and not e.get("attended") and cs <= minute < ce \
                    and locations.get(pid) in church_rooms(conn, struct_id):
                try:
                    attend(conn, pid, e, now_abs, locations)
                except Exception as exc:
                    print(f"[town-rites] attend on entry skipped: {exc}")
    except Exception as exc:
        print(f"[town-rites] church not seeded: {exc}")
    return moved


# --------------------------------------------------------------------------- the lord attends

def attend(conn, pid, e, now_abs, locations):
    """The lord is in the church at the hour: the public deed `rite_attended`, the family its hosts,
    everyone standing in the church its witnesses. Once per rite. -> the deed id or ''."""
    if e.get("attended"):
        return e.get("deed_id") or ""
    from db import deeds
    rooms = set(church_rooms(conn, e["church"]))
    present = sorted(c for c, r in list((locations or {}).items()) if r in rooms and c != pid)
    kind = e["kind"]
    subjects = [c for c in e["principals"] if c != e.get("child")] or list(e["principals"])
    if kind == "baptism" and e.get("child"):
        subjects = [e["child"]]
    did = deeds.record(
        conn, "rite_attended", pid, subject_ids=subjects,
        also=[(h, "host") for h in e["hosts"] if h],
        place_id=locations.get(pid) or e["church"], minute=int(now_abs),
        facts=[f"rite:{kind}"], origin="play",
        deed_id="deed_" + e["id"].replace(":", "_"), witnesses=())
    e["attended"], e["attended_min"] = True, int(now_abs)
    e["deed_id"] = did or ""
    if did:
        taught = set()
        for h in e["hosts"]:
            if h and h not in taught and _alive(conn, h):
                deeds.learn(conn, h, did, "saw", int(now_abs), queue=False)
                taught.add(h)
        for w in written_among(conn, present):
            if w not in taught:
                deeds.learn(conn, w, did, "saw", int(now_abs), queue=False)
                taught.add(w)
    save(conn, load(conn))
    return did or ""


def written_among(conn, cids):
    """The written (not thin) living of `cids`: only these hold a deed."""
    if not cids:
        return []
    return [r[0] for r in _rows(
        conn, "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false "
              "AND coalesce(c.is_placeholder, false) = false AND NOT ('Player' IN c.roles) "
              "RETURN c.id ORDER BY c.id", {"ids": sorted(cids)})]


# --------------------------------------------------------------------------- standing godfather

def _rite_now(conn, e, now_abs):
    day, minute = divmod(int(now_abs), 1440)
    lo, hi = _window(e)
    return e["day"] == day and lo <= minute < hi


def godfather_gate(conn, pid, parent_cid, locations, now_abs=None):
    """May the lord ask THIS soul to let him stand godfather? -> (entry, reason): the baptism's
    entry when he may, else (None, why). Gated on the world, on the server: the baptism is today and
    in its window, the lord and the parent both stand in the church, the parent is the child's own,
    no godfather yet, none refused."""
    try:
        now_abs = _now_abs(conn) if now_abs is None else int(now_abs)
        day = now_abs // 1440
        for rid, e in sorted(_today_rites(conn, day).items()):
            if e["kind"] != "baptism" or not e.get("child"):
                continue
            if parent_cid not in _parents_of(conn, e["child"]):
                continue
            if not _rite_now(conn, e, now_abs):
                return None, "The child is not being brought to the font just now."
            rooms = church_rooms(conn, e["church"])
            if (locations or {}).get(pid) not in rooms or (locations or {}).get(parent_cid) not in rooms:
                return None, "It is something to ask in the church, at the font."
            if e.get("godfather"):
                return None, "The child has a godfather already."
            if e.get("godfather_declined"):
                return None, "They have answered you already."
            if not _alive(conn, e["child"]):
                return None, "There is no child to stand for."
            return e, ""
    except Exception as exc:
        print(f"[town-rites] godfather gate skipped: {exc}")
    return None, "There is no baptism to stand at."


def godfather_asks(conn, pid, members, locations):
    """{cid: {rite_id, child_name, rite}} for the souls of the talk the lord may ask (the chip)."""
    out = {}
    try:
        now_abs = _now_abs(conn)
        if not _today_rites(conn, now_abs // 1440):
            return out
        for cid in sorted(members or ()):
            e, _why = godfather_gate(conn, pid, cid, locations, now_abs)
            if e:
                out[cid] = {"rite_id": e["id"], "child_name": _name(conn, e["child"]),
                            "rite": rite_noun("baptism", e.get("faith") or "")}
    except Exception as exc:
        print(f"[town-rites] godfather asks skipped: {exc}")
    return out


def settle_godfather(conn, pid, parent_cid, rite_id, verdict, now_abs, locations):
    """The parent's own answer to the lord's offer (reply_to_offer). Accept: the public deed
    `godparent` (the lord the actor, the child and its parents in it), recorded once; the parents
    take him warmly by the deed's regard rule. Decline: no second asking. -> 'accepted' | 'declined'
    | 'refused'."""
    e = load(conn)["rites"].get(rite_id)
    if not _live(e):
        return "refused"
    e2, _why = godfather_gate(conn, pid, parent_cid, locations, now_abs)
    if not e2 or e2["id"] != rite_id:
        return "refused"
    if verdict != "accept":
        e["godfather_declined"] = True
        save(conn, load(conn))
        return "declined"
    from db import deeds
    if not e.get("attended"):
        attend(conn, pid, e, now_abs, locations)
    parents = sorted(_parents_of(conn, e["child"]))
    rooms = set(church_rooms(conn, e["church"]))
    present = sorted(c for c, r in list((locations or {}).items()) if r in rooms and c != pid)
    did = deeds.record(
        conn, "godparent", pid, subject_ids=[e["child"]],
        also=[(p, "parent") for p in parents],
        place_id=(locations or {}).get(pid) or e["church"], minute=int(now_abs),
        facts=[f"rite:{e['kind']}"], origin="play",
        deed_id="deed_godparent_" + e["child"], witnesses=())
    e["godfather"] = pid
    if did:
        taught = set()
        for p in parents:
            if _alive(conn, p):
                deeds.learn(conn, p, did, "saw", int(now_abs), queue=False)
                taught.add(p)
        for w in written_among(conn, present):
            if w not in taught:
                deeds.learn(conn, w, did, "saw", int(now_abs), queue=False)
    save(conn, load(conn))
    return "accepted"


def godparents_of(conn, child):
    """The godfather(s) the world has recorded for `child` (the `godparent` deeds' actors)."""
    return [r[0] for r in _rows(
        conn, "MATCH (a:Character)-[ra:INVOLVED_IN]->(d:Deed)<-[rc:INVOLVED_IN]-(k:Character {id: $k}) "
              "WHERE d.kind = 'godparent' AND ra.role = 'actor' AND rc.role = 'subject' "
              "RETURN DISTINCT a.id ORDER BY a.id", {"k": child})]


def godchildren_of(conn, actor_id):
    """The godchildren recorded for `actor_id` via `godparent` deeds (OI-1096):
    [{"id", "name", "deed_id"}]."""
    if not actor_id:
        return []
    return [
        {"id": r[0], "name": r[1] or "", "deed_id": r[2] or ""}
        for r in _rows(
            conn,
            "MATCH (a:Character {id: $a})-[ra:INVOLVED_IN]->(d:Deed)"
            "<-[rc:INVOLVED_IN]-(k:Character) "
            "WHERE d.kind = 'godparent' AND ra.role = 'actor' "
            "AND rc.role = 'subject' "
            "RETURN DISTINCT k.id, k.name, d.id ORDER BY k.id, d.id",
            {"a": actor_id},
        )
    ]
