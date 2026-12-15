"""VISITS - one record per stay (visits epic, phase 1).

A visit is ONE EventNode, type 'visit', whose small `detail` JSON holds the
facts of the stay (guest, host, host_fort, guest_home, proposer, purpose,
arrive_day, stay_days, depart_day, state, answers, word_at, unbidden). The
EventNode.state COLUMN mirrors detail['state'] so a query (and the per-tick
hook) can find the live ones without parsing every node.

    proposed -> agreed -> riding -> staying -> leaving -> done
                  | declined | lapsed | cancelled | broken   (terminal)

The road is noble_travel's: `start_visit` builds a real party (retinue, tier
from the guest's titles, public=True) and keeps the visit's id in its OWN key
`visit_id` - never `mission_id`, which would make daily_pass keep the guest
forever and arrivals call him an envoy (visits plan R1).

LEAVING IS A STATE, NOT A MIDNIGHT (R4). On depart_day the visit goes
'leaving' and the guest stays in the keep; the return trip starts when a
farewell is marked done (`mark_farewell_done`) or at the first world tick at or
after 18:00 of that day (`tick`). `set_departure` is the ONLY writer of a
visit's depart_day: it keeps the node, the noble_visits row, arrivals'
court_arrivals record and the steward's word (`until`) in step.

The stay's facts ledger lives in its OWN GameState column `visit_state`, NOT in
guests_state: guests.save_state preserves only three keys from a fresh read
and would clobber anything else kept there (R2).

Kuzu law 10: every EventNode CREATE writes every string column ('' when empty).
"""
import datetime
import json
import math
import threading
import uuid
import zlib

TYPE = "visit"
LIVE = ("proposed", "agreed", "riding", "staying", "leaving")
TERMINAL = ("done", "declined", "lapsed", "cancelled", "broken")
PURPOSES = ("kin", "friendship", "courtship", "betrothal", "homage",
            "alliance", "counsel", "feast", "condolence", "summons")
# What a COMMONER (no title, not of a noble house) may be bidden to, or ask for
# (follow-up A, user 11-05): kin and friendship, and the lord's summons of his own
# man. Courtship, alliance, homage, feast, counsel are for nobles.
COMMONER_PURPOSES = ("kin", "friendship", "summons")
UNANNOUNCED_STAYS = (1, 3)   # days an unannounced guest stays

MAX_RIDING = 12              # realm-wide visits on the road at once (performance, not a rule of the world)
MAX_COMMONER_KIN_TRIPS = 4   # concurrent commoner cross-town/cross-county kin round-trips (player + adjacent counties)
MAX_AWAY_SLIPS = 7           # days an agreed visit waits for a guest who is busy elsewhere, then it is cancelled
LEAVE_HOUR_MIN = 18 * 60     # the evening bell: a 'leaving' guest rides home from here if no farewell came sooner
ARRIVE_GRACE_DAYS = 2        # days past the planned arrival before the day pass places a late party itself
PRUNE_AFTER_DAYS = 60
DEFAULT_STAY_DAYS = 3

# Reasons that mean the guest himself cannot ride home (dead, held, put out):
# his party is sent home without him instead of riding behind a leader who is
# not there. Every other reason turns the WHOLE party for home.
_SCATTER_WHY = ("guest_dead", "guest_captive", "banished")

_IDX = {"conn": None, "leaving": {}, "fort": {}}     # leaving visit id -> its depart_day
_FAILS = {}                               # visit id -> failed release attempts


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------

def _one(conn, q, params=None):
    r = conn.execute(q, params or {})
    return r.get_next() if r.has_next() else None


def _rows(conn, q, params=None):
    r = conn.execute(q, params or {})
    out = []
    while r.has_next():
        out.append(r.get_next())
    return out


def _guests():
    from db import guests
    return guests


def _today(conn):
    return int(_guests()._today_ord(conn))


def _now_abs(conn):
    g = _guests()
    return _today(conn) * 1440 + int(g._time_min(conn))


def ensure_schema(conn):
    """GameState.visit_state (the facts ledger) and the EventNode columns the
    drama engine adds lazily. Idempotent, flagged per connection."""
    if conn is None or conn.__dict__.get("_sov_ddl_visits"):
        return
    try:
        from db import drama_engine
        drama_engine.ensure_schema(conn)
    except Exception:
        pass
    try:
        conn.execute("ALTER TABLE GameState ADD visit_state STRING DEFAULT ''")
    except Exception:
        pass   # already there
    conn.__dict__["_sov_ddl_visits"] = True


def _leaving_ids(conn):
    """The ids of 'leaving' visits, in memory. Rebuilt from the graph once per
    connection (a restart, a world switch), then maintained by _write - the
    per-tick hook must not scan the EventNode table on every tick."""
    if _IDX["conn"] is not conn:
        ids = {}
        forts = {}
        try:
            for eid, det in _rows(
                    conn, "MATCH (e:EventNode) WHERE e.type = 'visit' "
                          "AND e.state = 'leaving' RETURN e.id, e.detail"):
                d = _jload(det)
                ids[eid] = int(d.get("depart_day") or 0)
                forts[eid] = d.get("host_fort") or ""
        except Exception as exc:
            print(f"[visits] leaving index rebuild failed: {exc}")
        _IDX["conn"] = conn
        _IDX["leaving"] = ids
        _IDX["fort"] = forts
    return _IDX["leaving"]


def _jload(raw):
    try:
        d = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        d = {}
    return d if isinstance(d, dict) else {}


def _as_visit(row):
    """(id, state, detail, abs_minute) -> the visit dict."""
    det = _jload(row[2])
    det["id"] = row[0]
    det["state"] = row[1] or det.get("state") or "proposed"
    return det


_SEL = "e.id, e.state, e.detail, e.abs_minute"


def get(conn, visit_id):
    if conn is None or not visit_id:
        return None
    row = _one(conn, f"MATCH (e:EventNode {{id: $id}}) WHERE e.type = 'visit' "
                     f"RETURN {_SEL}", {"id": visit_id})
    return _as_visit(row) if row else None


def _all_live(conn):
    rows = _rows(conn, f"MATCH (e:EventNode) WHERE e.type = 'visit' "
                       f"AND e.state IN $live RETURN {_SEL} ORDER BY e.id",
                 {"live": list(LIVE)})
    return [_as_visit(r) for r in rows]


def live_for(conn, cid):
    """Non-terminal visits where `cid` is the guest or the host."""
    if conn is None or not cid:
        return []
    rows = _rows(conn, f"MATCH (e:EventNode) WHERE e.type = 'visit' "
                       f"AND e.state IN $live "
                       f"AND (e.subject_id = $c OR e.target_id = $c) "
                       f"RETURN {_SEL} ORDER BY e.id",
                 {"live": list(LIVE), "c": cid})
    return [_as_visit(r) for r in rows]


def live_cids(conn):
    """Every soul with a live visit of their own, as guest or host - the souls a
    travelling retinue must never take along."""
    out = set()
    if conn is None:
        return out
    try:
        for g, h in _rows(conn, "MATCH (e:EventNode) WHERE e.type = 'visit' "
                                "AND e.state IN $live RETURN e.subject_id, "
                                "e.target_id", {"live": list(LIVE)}):
            if g:
                out.add(g)
            if h:
                out.add(h)
    except Exception as exc:
        print(f"[visits] live_cids skipped: {exc}")
    return out


_DETAIL_KEYS = ("guest", "host", "host_fort", "guest_home", "proposer",
                "purpose", "arrive_day", "stay_days", "depart_day", "state",
                "answers", "word_at", "unbidden", "road",
                # phase 3a: the answer in play (last), the rounds of "another
                # time", the letter that told the lord of it, and the state the
                # lord had read of it when he opened the answer (seen)
                "last", "round", "letter", "seen",
                # phase 4: how the stay went (small: the ledger itself is dropped)
                "verdict",
                # follow-up A: the lord of the castle the host lives in (not the
                # host's own roof), and a guest who rode in with no word sent ahead
                # (unannounced) with the plain reason he came (passing|news|kin)
                "lord", "unannounced", "why_came")


def _write(conn, v, state=None):
    """Persist a visit dict: detail (small), the state column, abs_minute (the
    calendar reads the arrival) and duration. Detail keeps only the known keys
    plus the few bookkeeping ones, so it can never grow past ~1 KB."""
    if state:
        v["state"] = state
    det = {k: v[k] for k in _DETAIL_KEYS if k in v}
    for k in ("slips", "why", "left_day", "departed_day", "banished",
              "invited", "gate"):
        if k in v and v[k] not in (None, "", 0, False):
            det[k] = v[k]
    arrive = int(v.get("arrive_day") or 0)
    stay = int(v.get("stay_days") or 0)
    conn_state = v.get("state") or "proposed"
    conn.execute(
        "MATCH (e:EventNode {id: $id}) SET e.detail = $d, e.state = $s, "
        "e.abs_minute = $a, e.duration_min = $dur",
        {"id": v["id"], "d": json.dumps(det, separators=(",", ":")),
         "s": conn_state, "a": arrive * 1440, "dur": max(0, stay) * 1440})
    ids = _leaving_ids(conn)
    if conn_state == "leaving":
        ids[v["id"]] = int(v.get("depart_day") or 0)
        _IDX["fort"][v["id"]] = v.get("host_fort") or ""
    else:
        ids.pop(v["id"], None)
        _IDX["fort"].pop(v["id"], None)


def _load(conn, visit_id):
    return get(conn, visit_id)


# ---------------------------------------------------------------------------
# where people are (seats, roads)
# ---------------------------------------------------------------------------

def _places_of(conn, cid):
    """Every fort `cid` can honestly be said to hold or sit in: the seat of each
    title he holds, the roof of his bed, and the fort around where he stands.
    A host may be out riding, so no single one of these is reliable alone."""
    g = _guests()
    out = set()
    try:
        from db import knights
        for (tid,) in _rows(conn, "MATCH (:Character {id: $c})-[:HOLDS_TITLE]->"
                                  "(t:TitleNode) RETURN t.id ORDER BY t.id",
                            {"c": cid}):
            f = knights.seat_fort_of(conn, tid, cid)
            if f:
                out.add(g._normalize_fort(conn, f))
    except Exception:
        pass
    try:
        from db import post_engine
        p = post_engine.place_of_char(conn, cid)
        if p:
            out.add(g._normalize_fort(conn, p))
    except Exception:
        pass
    try:
        f = g._fort_of_char(conn, cid)
        if f:
            out.add(g._normalize_fort(conn, f))
    except Exception:
        pass
    out.discard(None)
    out.discard("")
    return out


def _bed_fort(conn, cid):
    """The fortification over the room this soul's BED stands in ('' = he has
    none we can find): where he lives, however far he now stands from it."""
    try:
        row = _one(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(:LocationNode)"
                         "-[:CONTAINS]->(r:LocationNode)<-[:SLEEPS_AT]-(c:Character {id: $c}) "
                         "WHERE p.type = 'Fortification' RETURN p.id ORDER BY p.id LIMIT 1",
                   {"c": cid})
        if row and row[0]:
            return _guests()._normalize_fort(conn, row[0]) or row[0]
    except Exception as exc:
        print(f"[visits] bed of {cid} unread: {exc}")
    return ""


def _title_seat(conn, cid):
    """The seat fort of the first title (by id) this soul holds, or ''."""
    try:
        from db import knights
        for (tid,) in _rows(conn, "MATCH (:Character {id: $c})-[:HOLDS_TITLE]->"
                                  "(t:TitleNode) RETURN t.id ORDER BY t.id", {"c": cid}):
            seat = knights.seat_fort_of(conn, tid, cid)
            if seat:
                return _guests()._normalize_fort(conn, seat) or seat
    except Exception as exc:
        print(f"[visits] seat of {cid} unread: {exc}")
    return ""


def host_fort_of(conn, host):
    """The fort a host receives at: the roof his bed is under - the same place
    arrivals calls his seat (a host out riding, or the lord lodged abroad, must
    not make the guests ride to wherever he happens to be standing) - else the
    seat of his title, else the fort he stands in."""
    g = _guests()
    f = _bed_fort(conn, host) or _title_seat(conn, host)
    if f:
        return f
    try:
        from db import post_engine
        p = post_engine.place_of_char(conn, host)
        if p:
            f = g._normalize_fort(conn, p)
            if f:
                return f
    except Exception:
        pass
    seats = sorted(_places_of(conn, host))
    if seats:
        return seats[0]
    f = g._fort_of_char(conn, host)
    return g._normalize_fort(conn, f) if f else ""


def _name(conn, cid):
    return _guests()._char_name(conn, cid)


def _road(conn, guest, host_fort):
    try:
        g = _guests()
        src = home_place(conn, guest)
        fort = g._fort_of_char(conn, guest)
        fort = (g._normalize_fort(conn, fort) or fort) if fort else ""
        if src and src != fort:
            return _road_from(conn, src, host_fort)     # a village or town home
        return int(g.road_days(conn, guest, host_fort))
    except Exception:
        return 1


def _road_from(conn, src, host_fort):
    """guests.road_days for a road that starts at a place that is not a castle."""
    g = _guests()
    dest = g._normalize_fort(conn, host_fort) if host_fort else ""
    if not src or not dest or src == dest:
        return 0
    eng = g._ensure_noble_travel(conn)
    if eng is not None:
        try:
            from db import travel_model
            route = eng.get_route_between(src, dest, mode="mounted")
            if route and (route.get("total_time_minutes") or 0) > 0:
                itin = travel_model.build_itinerary(eng, route, "horse",
                                                    travel_model.WAKE_MINUTE)
                legs = (itin or {}).get("legs") or []
                if legs:
                    return max(1, len(legs))
                return max(1, int(math.ceil(float(route["total_time_minutes"]) / 480.0)))
        except Exception as exc:
            print(f"[visits] road from {src} skipped: {exc}")
    return 1


# ---------------------------------------------------------------------------
# station: who is a commoner, whose castle it is (follow-up A)
# ---------------------------------------------------------------------------

# Roles that put a soul in a noble house even when his own is_noble flag is off
# (a concubine, a household knight, a squire, an heir's consort...).
_HOUSE_ROLES = frozenset({"Player", "Ruler", "Count", "Duke", "King", "Emperor",
                          "Consort", "Heir", "Kin", "Household Knight", "Courtier",
                          "Squire", "Concubine"})


def is_commoner(conn, cid):
    """True for a soul who holds no title and is not of a noble house: his
    is_noble flag is off, no title is his, and none of the roles that make a
    house's own people is on him. (The reeve's widow, the miller, a villager.)"""
    if not cid:
        return False
    row = _one(conn, "MATCH (c:Character {id: $c}) "
                     "RETURN coalesce(c.is_noble, false), c.roles", {"c": cid})
    if not row or row[0]:
        return False
    if any(str(r) in _HOUSE_ROLES for r in (row[1] or [])):
        return False
    if _one(conn, "MATCH (:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
                  "RETURN t.id ORDER BY t.id", {"c": cid}) is not None:
        return False
    return True


def lives_in_keep(conn, cid):
    """The roof over this soul's bed (or where he stands) is a castle - not a
    village or a town. A commoner of a village has no hall to receive a lord."""
    try:
        from db import post_engine
        p = post_engine.place_of_char(conn, cid)
        if not p:
            return False
        row = _one(conn, "MATCH (l:LocationNode {id: $l}) RETURN l.type", {"l": p})
        return bool(row) and row[0] == "Fortification"
    except Exception:
        return False


def home_place(conn, cid):
    """Where a soul sets out from and rides home to: the castle he lives in -
    or, for a commoner of a village or a town (no keep of his own), that place
    itself. (The county's castle is not his roof: a villager of the lord's own
    county still has a road to the lord's hall.) '' when none is found."""
    g = _guests()
    # the roof over his BED, else the seat of a title he holds: a soul standing at
    # the lord's feast (a face-to-face invitation is made to such a soul) lives
    # where he sleeps, not where he stands (guests._fort_of_char is where he stands)
    f = _bed_fort(conn, cid) or _title_seat(conn, cid)
    if not f:
        f = g._fort_of_char(conn, cid) or ""
        f = (g._normalize_fort(conn, f) or f) if f else ""
    try:
        if is_commoner(conn, cid) and not lives_in_keep(conn, cid):
            from db import post_engine
            p = post_engine.place_of_char(conn, cid)
            if p and p != f:
                return p
    except Exception as exc:
        print(f"[visits] home place of {cid} unread: {exc}")
    return f


def own_lord_of(conn, cid):
    """The lord a soul lives under: the ruler whose word binds him
    (lieges.ruler_of_subject - his master, his council, his house) else the
    holder of the castle of the county he lives in. '' when none is found."""
    try:
        from db import household_roles, lieges
        lord = lieges.ruler_of_subject(conn, cid)
        if lord and lord != cid:
            return lord
        f = _guests()._fort_of_char(conn, cid)
        if f:
            lord = household_roles.lord_of_keep(conn, _guests()._normalize_fort(conn, f))
            if lord and lord != cid:
                return lord
    except Exception as exc:
        print(f"[visits] lord of {cid} unread: {exc}")
    return ""


def castle_lord(conn, host, host_fort=None):
    """The ruler of the castle a host is visited AT, when that is not the host
    himself (kin or a commoner living in another lord's castle): it is HIS roof,
    his regard and his table. '' when the host rules his own seat, when the fort
    has no ruler, or when the ruler is the player (an NPC's roof under the
    player's seat is not a thing the world answers for him)."""
    try:
        hf = host_fort or host_fort_of(conn, host)
        if not hf:
            return ""
        from db import household_roles, lieges
        if lieges.is_ruler(conn, host):
            return ""
        lord = household_roles.lord_of_keep(conn, hf)
        if not lord or lord == host or lord == player_id(conn):
            return ""
        if _guests()._is_dead_or_missing(conn, lord):
            return ""
        return lord
    except Exception as exc:
        print(f"[visits] castle lord of {host} unread: {exc}")
        return ""


# ---------------------------------------------------------------------------
# the record
# ---------------------------------------------------------------------------

def create(conn, guest, host, purpose, arrive_day, stay_days, proposer,
           unbidden=False, unannounced=False, why_came=""):
    """Mint a visit in state 'proposed'. Returns its id.

    EVERY string column is written ('' when empty): a node CREATE that leaves
    one NULL corrupts the column at the next checkpoint (Kuzu law 10)."""
    ensure_schema(conn)
    today = _today(conn)
    arrive_day = int(arrive_day)
    stay_days = max(0, int(stay_days))
    host_fort = host_fort_of(conn, host)
    guest_home = home_place(conn, guest)
    # A DETERMINISTIC id (2026-11-10, span_probe a.3/b.2): every later roll on the
    # visit is keyed on its id (visit_ans|<id>, visit_ask_days|<id>, visit_lord|<id>),
    # so a uuid4 here made the same world replay to different answers, stays and
    # hosting ledgers. Same inputs on the same day give the same id; a clash (the
    # same visit minted twice in one day) takes the next free suffix.
    _seed = (f"{guest}|{host}|{purpose}|{arrive_day}|{stay_days}|{proposer}|"
             f"{today}|{int(bool(unbidden))}|{int(bool(unannounced))}")
    vid = "visit_%08x%04x" % (zlib.crc32(_seed.encode("utf-8")),
                              zlib.crc32(("v2|" + _seed).encode("utf-8")) & 0xFFFF)
    _base, _n = vid, 0
    while _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.id", {"id": vid}):
        _n += 1
        vid = f"{_base}_{_n}"
    det = {"guest": guest, "host": host, "host_fort": host_fort,
           "guest_home": guest_home,
           "proposer": "host" if str(proposer) == "host" else "guest",
           "purpose": purpose if purpose in PURPOSES else "friendship",
           "arrive_day": arrive_day, "stay_days": stay_days,
           "depart_day": arrive_day + stay_days, "state": "proposed",
           "answers": {}, "word_at": 0, "unbidden": bool(unbidden),
           "road": _road(conn, guest, host_fort)}
    lord = castle_lord(conn, host, host_fort)
    if lord and lord != guest:
        det["lord"] = lord           # the castle's ruler: his regard, his table
    if unannounced:
        det["unannounced"] = True
        if why_came:
            det["why_came"] = str(why_came)[:12]
    conn.execute(
        "CREATE (e:EventNode {id: $id, description: $descr, type: 'visit', "
        "fort_id: $fort, room_id: '', room_name: '', subject_id: $guest, "
        "target_id: $host, thread_id: '', template_key: 'visit', "
        "state: 'proposed', juiciness: 0, is_public: false, "
        "abs_minute: $at, duration_min: $dur, created_date: $today, "
        "rumor_t0: -1, detail: $detail})",
        {"id": vid, "descr": f"A {det['purpose']} visit.",
         "fort": host_fort or "", "guest": guest or "", "host": host or "",
         "at": arrive_day * 1440, "dur": stay_days * 1440,
         "today": datetime.date.fromordinal(max(1, today)),
         "detail": json.dumps(det, separators=(",", ":"))})
    return vid


def _facts_load(conn):
    ensure_schema(conn)
    row = _one(conn, "MATCH (g:GameState) RETURN g.visit_state")
    try:
        d = json.loads(row[0]) if row and row[0] else {}
    except (TypeError, ValueError):
        d = {}
    return d if isinstance(d, dict) else {}


def _facts_save(conn, d):
    conn.execute("MATCH (g:GameState) SET g.visit_state = $v",
                 {"v": json.dumps(d, separators=(",", ":"))})


def facts_add(conn, visit_id, key, value):
    """One fact in the stay's ledger (small JSON per visit, own column)."""
    d = _facts_load(conn)
    d.setdefault(visit_id, {})[str(key)] = value
    _facts_save(conn, d)


def facts_of(conn, visit_id):
    return dict(_facts_load(conn).get(visit_id) or {})


def _facts_drop(conn, visit_id):
    d = _facts_load(conn)
    if visit_id in d:
        d.pop(visit_id, None)
        _facts_save(conn, d)


def _terminal(conn, v, state, why=""):
    if why:
        v["why"] = why
    _write(conn, v, state)
    # The ledger goes with the stay. (A later phase keeps it until the verdict
    # is recorded; until one exists, terminal state drops it.)
    try:
        _facts_drop(conn, v["id"])
    except Exception as exc:
        print(f"[visits] facts not dropped for {v['id']}: {exc}")


def agree(conn, visit_id):
    """The answerer says yes. The guest is queued for a written soul now so he
    is a full person when he walks through the gate."""
    v = _load(conn, visit_id)
    if not v or v["state"] != "proposed":
        return False
    answerer = v["guest"] if v.get("proposer") == "host" else v["host"]
    v.setdefault("answers", {})[answerer] = "yes"
    v["word_at"] = _now_abs(conn)
    _write(conn, v, "agreed")
    try:
        from db import idle_engine
        idle_engine.enqueue_enrichment(conn, v["guest"], why="visit agreed")
    except Exception as exc:
        print(f"[visits] enrichment not queued for {v['guest']}: {exc}")
    return True


def decline(conn, visit_id):
    v = _load(conn, visit_id)
    if not v or v["state"] != "proposed":
        return False
    answerer = v["guest"] if v.get("proposer") == "host" else v["host"]
    v.setdefault("answers", {})[answerer] = "no"
    v["word_at"] = _now_abs(conn)
    try:
        # D1/R10: a guest the lord REFUSED may come anyway - his model's
        # choice (a rare, trait-gated roll without one). The visit then stands
        # as agreed-and-unbidden; the gate is the lord's to open.
        if decline_comes_anyway(conn, v):
            try:
                from db import idle_engine
                idle_engine.enqueue_enrichment(conn, v["guest"], why="visit unbidden")
            except Exception as exc:
                print(f"[visits] enrichment not queued for {v['guest']}: {exc}")
            return True
    except Exception as exc:
        print(f"[visits] come-anyway skipped for {visit_id}: {exc}")
    # come_anyway may have asked the guest's model (seconds): the visit may have
    # been settled meanwhile, and 'declined' written over it would undo that.
    cur = _load(conn, visit_id)
    if not cur or cur["state"] != "proposed":
        return False
    _terminal(conn, v, "declined")
    return True


def cancel(conn, visit_id, why="cancelled"):
    """Called off by either party before he is on the road. (A visit already
    riding or staying is ended by `break_`, which sends the party home.)"""
    v = _load(conn, visit_id)
    if not v or v["state"] not in ("proposed", "agreed"):
        return False
    _terminal(conn, v, "cancelled", why)
    return True


# ---------------------------------------------------------------------------
# the one writer of depart_day
# ---------------------------------------------------------------------------

def set_departure(conn, visit_id, new_depart_day):
    """THE ONLY WRITER of a visit's depart_day. Four copies of the date exist
    (the node, noble_visits, arrivals' court_arrivals, the steward's word) and
    a stay changed in one place only used to leave the guest riding off on the
    old day or the steward telling the lord of a guest who had already gone.
    Returns the day written, or None when the visit is gone/terminal."""
    v = _load(conn, visit_id)
    if not v or v["state"] in TERMINAL:
        return None
    new = int(new_depart_day)
    today = _today(conn)
    arrive = int(v.get("arrive_day") or 0)
    v["depart_day"] = new
    v["stay_days"] = max(0, new - arrive)
    state = None
    if v["state"] == "leaving" and new > today:
        state = "staying"      # he was asked to stay on: the farewell is not today
    _write(conn, v, state)

    # noble_visits: the lodging ledger row of the stay (absent while riding).
    try:
        g = _guests()
        g._ensure_noble_travel(conn)
        from db import noble_travel
        rows = noble_travel._load_visits()
        hit = False
        for r in rows:
            if r.get("visit_id") == visit_id and r.get("depart_day") != new:
                r["depart_day"] = new
                hit = True
        if hit:
            noble_travel._save_visits(rows)
    except Exception as exc:
        print(f"[visits] noble_visits depart_day not moved: {exc}")

    # arrivals' record of this guest at this keep, and the steward's word.
    word_ids = []
    try:
        from db import arrivals

        def _mut(s):
            for rec in (s.get("court_arrivals") or {}).values():
                if (isinstance(rec, dict)
                        and str(rec.get("visitor_cid") or "") == v["guest"]
                        and str(rec.get("fort_id") or "") == v.get("host_fort")
                        and rec.get("state") != "departed"):
                    rec["depart_day"] = new
                    if rec.get("word_ev_id"):
                        word_ids.append(str(rec["word_ev_id"]))
        arrivals.save_arrivals_state(conn, _mut)
    except Exception as exc:
        print(f"[visits] court_arrivals depart_day not moved: {exc}")
    for ev_id in word_ids:
        try:
            from db import word
            det = word._load(conn, ev_id)
            w = (det or {}).get("word")
            if not isinstance(w, dict) or w.get("state") not in word._OPEN_STATES:
                continue
            if new <= today:
                word._set_state(conn, ev_id, "lapsed", by="shortened")
            else:
                w["until"] = new * 1440
                word._save(conn, ev_id, det)
        except Exception as exc:
            print(f"[visits] steward word `until` not moved for {ev_id}: {exc}")
    return new


# ---------------------------------------------------------------------------
# the verdict (visit-shaped; NOT guests._rules_verdict)
# ---------------------------------------------------------------------------

def _window_overlaps(a_lo, a_hi, b_lo, b_hi):
    return a_lo <= b_hi and b_lo <= a_hi


def _ceremony_windows(conn, cid, state=None):
    """Day windows in which `cid` is spoken for by a ceremony (guests.py): as an
    invited/riding/lodged guest, or as the host of the event."""
    out = []
    try:
        st = state if state is not None else _guests().load_state(conn)
        for g in (st.get("guests") or {}).values():
            if not isinstance(g, dict):
                continue
            if g.get("status") not in ("invited", "accepted", "riding", "arrived"):
                continue
            ev = int(g.get("event_day_ord") or 0)
            if not ev:
                continue
            if g.get("cid") == cid:
                lo = int(g.get("depart_day") or (ev - 1))
                out.append((min(lo, ev - 1), ev + 1 + int(g.get("road_days") or 0)))
            elif g.get("host_id") == cid:
                out.append((ev - 1, ev + 1))
    except Exception as exc:
        print(f"[visits] ceremony windows skipped: {exc}")
    return out


def _crosses_siege(conn, src, dst, day_ord=None):
    try:
        from db import conditions as _c
        return _c.crosses_siege(conn, src, dst, day_ord)
    except Exception: return False

def _exit_besieged(conn, v, day_ord):
    hf = (v or {}).get("host_fort") or ""
    if not hf: return False
    gh = (v or {}).get("guest_home") or (home_place(conn, v.get("guest")) if v.get("guest") else "")
    try:
        from db import conditions as _c
        return _c.besieged_at_safe(conn, hf, day_ord) is not None and _c.crosses_siege(conn, hf, gh, day_ord)
    except Exception: return False


def verdict_many(conn, traveler, host, arrive_days, purpose, stay_days=None,
                 ignore_id=""):
    """Batched `verdict` for one `(traveler, host)` pair over multiple candidate
    `arrive_days`: runs all date-invariant checks, road distance, live visits,
    and ceremony windows once instead of per candidate day."""
    days = tuple(arrive_days)
    if not days:
        return []
    g = _guests()
    why = ""
    host_fort = ""
    if g._is_dead_or_missing(conn, traveler) or g._is_dead_or_missing(conn, host):
        why = "dead"
    elif g._is_captive(conn, traveler) or g._is_captive(conn, host):
        why = "captive"
    elif g._in_field(conn, traveler):
        why = "in_field"
    elif g._at_war_with(conn, host, traveler):
        why = "at_war"
    elif is_commoner(conn, host) and not lives_in_keep(conn, host):
        why = "no_keep"      # a village home is no hall to receive a visit
    else:
        host_fort = host_fort_of(conn, host)
        if host_fort and banished_from(conn, traveler, host_fort):
            why = "banished"     # put out of that county: no NEW visit there
        else:
            lord = castle_lord(conn, host, host_fort) if host_fort else ""
            if lord and lord != traveler and lord != host and g._at_war_with(conn, lord, traveler):
                why = "at_war"       # the castle's lord is at war with the traveller
            else:
                g_home = home_place(conn, traveler)
                if (host_fort or g_home) and _crosses_siege(conn, g_home, host_fort, _today(conn)):
                    why = "besieged"
    if why:
        return [(False, why)] * len(days)

    rd = _road(conn, traveler, host_fort) if host_fort else 0
    today = _today(conn)
    int_days = [int(d) for d in days]
    if all(d < today + rd for d in int_days):
        return [(False, "too_far")] * len(int_days)
    stay = DEFAULT_STAY_DAYS if stay_days is None else max(0, int(stay_days))

    t_wins = [
        (int(v["arrive_day"]) - int(v.get("road") or 0),
         int(v.get("depart_day") or v["arrive_day"]) + int(v.get("road") or 0))
        for v in live_for(conn, traveler) if v["id"] != ignore_id
    ]
    h_wins = [
        (int(v["arrive_day"]) - int(v.get("road") or 0),
         int(v.get("depart_day") or v["arrive_day"]) + int(v.get("road") or 0))
        for v in live_for(conn, host)
        if v["id"] != ignore_id and v.get("guest") == host
    ]
    try:
        g_st = g.load_state(conn)
    except Exception as exc:
        print(f"[visits] ceremony windows skipped: {exc}")
        g_st = {}
    t_wins.extend(_ceremony_windows(conn, traveler, state=g_st))
    h_wins.extend(_ceremony_windows(conn, host, state=g_st))

    out = []
    for arrive_day in int_days:
        if arrive_day < today + rd:
            out.append((False, "too_far"))
            continue
        lo, hi = arrive_day - rd, arrive_day + stay + rd
        if (any(_window_overlaps(lo, hi, a, b) for a, b in t_wins)
                or any(_window_overlaps(arrive_day, arrive_day + stay, a, b) for a, b in h_wins)):
            out.append((False, "overlap"))
        else:
            out.append((True, ""))
    return out


def verdict(conn, traveler, host, arrive_day, purpose, stay_days=None,
            ignore_id=""):
    """(ok, why) for `traveler` riding to `host`'s keep to arrive on
    `arrive_day`.

    Reuses guests.py's predicates (dead, captive, in the field, at war,
    road_days) but NOT `_rules_verdict`: that is shaped for a ceremony at the
    host's own fort and refuses `c_rank > p_rank and opinion < 25` (rank_gap),
    which would turn away a vassal ASKING to visit his liege.

    Overlap: the TRAVELER is spoken for by any live visit he is in (guest or
    host) and by any ceremony; the HOST is busy only when HE is away (a guest
    elsewhere) or in a ceremony - he may host several guests at once (the cost
    of feeding them is the brake, not a rule)."""
    return verdict_many(conn, traveler, host, (arrive_day,), purpose,
                        stay_days=stay_days, ignore_id=ignore_id)[0]


# ---------------------------------------------------------------------------
# breaking, ending
# ---------------------------------------------------------------------------

def _holds(conn, host, fort):
    """False only when we can positively say the host no longer holds `fort`:
    his places resolve and `fort` is none of them."""
    if not fort:
        return True
    places = _places_of(conn, host)
    if not places:
        return True
    return fort in places


def break_(conn, visit_id, why):
    """End a live visit that cannot go on. While riding or staying the WHOLE
    party goes home (a dead or held leader's companions are sent home without
    him - never stranded at a stranger's keep). Returns True if it was live."""
    v = _load(conn, visit_id)
    if not v or v["state"] in TERMINAL:
        return False
    prev = v["state"]
    today = _today(conn)
    _terminal(conn, v, "broken", why)
    if prev in ("riding", "staying", "leaving"):
        try:
            g = _guests()
            g._ensure_noble_travel(conn)
            from db import noble_travel
            scatter = why in _SCATTER_WHY
            if prev == "riding":
                noble_travel.turn_back_visit(visit_id, today, scatter=scatter)
            else:
                noble_travel.release_visit(visit_id, today, scatter=scatter,
                                           why=why)
        except Exception as exc:
            print(f"[visits] party of {visit_id} not sent home: {exc}")
    return True


def release(conn, visit_id, why=""):
    """The guest rides home: the return trip is built (npc_return, the same trip
    daily_pass used to build at midnight) and the visit is done. Called by
    `mark_farewell_done`, by `tick` at the evening bell of the leaving day, and
    by the day pass as the backstop."""
    v = _load(conn, visit_id)
    if not v or v["state"] not in ("leaving", "staying"):
        return 0
    today = _today(conn)
    if why != "lord_left_early" and _exit_besieged(conn, v, today):
        set_departure(conn, visit_id, today + 1)
        return 0
    days = 0
    # How the stay went, if no farewell has said so yet: the server's verdict
    # from the ledger (the lord away, asleep all day, in a Span; every visit
    # between two souls of the realm). Before the node goes terminal, which
    # drops the ledger.
    host_snap = None
    try:
        if _host_judges_lord(conn, v) and not facts_of(conn, visit_id).get("verdict_done"):
            # the lord a guest: the HOST's model judges the stay, off this
            # writer (settle_host_verdict), once the node is settled below
            # (no latch here: a return trip that fails below retries this
            # whole release, and the verdict must still be asked then)
            host_snap = host_verdict_snapshot(conn, v)
        else:
            _settle(conn, visit_id, model=False)
            v = _load(conn, visit_id) or v
    except Exception as exc:
        print(f"[visits] verdict for {visit_id} skipped: {exc}")
    try:
        _guests()._ensure_noble_travel(conn)
        from db import noble_travel
        days = int(noble_travel.release_visit(visit_id, today, why=why) or 0)
    except Exception as exc:
        # NOT 'done' on a failure: done with his lodging row still standing
        # would leave a guest nothing ever sends home (daily_pass skips rows
        # that carry a visit_id). Try again; after three, put him home by hand.
        _FAILS[visit_id] = _FAILS.get(visit_id, 0) + 1
        print(f"[visits] return trip for {visit_id} not built "
              f"({_FAILS[visit_id]}): {exc}")
        if _FAILS[visit_id] < 3:
            return 0
        try:
            noble_travel.drop_visit_home(visit_id)
        except Exception as exc2:
            print(f"[visits] {visit_id} not put home: {exc2}")
    _FAILS.pop(visit_id, None)
    v["left_day"] = today
    _terminal(conn, v, "done")
    if host_snap is not None:
        _defer_host_verdict(conn, host_snap)
    return days


def mark_farewell_done(conn, visit_id):
    """Hook for the farewell (a later phase): the guest has said his goodbyes,
    so he rides now rather than at the evening bell."""
    v = get(conn, visit_id)
    if v and v["state"] == "leaving":
        return release(conn, visit_id, why="farewell")
    return 0


def on_arrived(conn, visit_id, today_ord, party_v=None):
    """The party stepped off the road (noble_travel.on_arrival): riding ->
    staying, and the stay counted from the day he actually arrived, from the
    node's stay_days (the lord may have changed it while he rode). Returns the
    depart_day for noble_travel's lodging row."""
    v = _load(conn, visit_id)
    today = int(today_ord)
    if not v or v["state"] in TERMINAL:
        # The visit ended (broken, cancelled) while its train was still riding
        # in: nothing owns this stay. None tells noble_travel to treat him as
        # an ordinary guest, whom daily_pass sends home - never one that only a
        # dead record could release.
        return None
    stay = int(v.get("stay_days") or 0)
    depart = today + stay
    if v["state"] in ("agreed", "riding", "proposed"):
        v["arrive_day"] = today
        _write(conn, v, "staying")
        set_departure(conn, visit_id, depart)
        try:
            facts_add(conn, visit_id, "arrived_day", today)
            v = _load(conn, visit_id) or v
            if v.get("unbidden") and v.get("host") == player_id(conn):
                # an unbidden party waits at the GATE for the lord's word: no
                # table is laid for him until the gate is opened (let_in)
                v["gate"] = True
                _write(conn, v)
            else:
                charge_due(conn, v, today, party_v=party_v)   # the first day, ON ARRIVAL
        except Exception as exc:
            print(f"[visits] arrival fact skipped: {exc}")
    else:
        depart = int(v.get("depart_day") or depart)
    return depart


BANISHED_KEY = "_banished"       # in the visit_state JSON: {cid: [county, ...]}; no visit has this id


def _note_banished(conn, cid, county):
    """Remember, for good, that `cid` was banished from `county` (crime_actions.banish
    records it nowhere else: it only moves his hearth). verdict() reads it, so a banished
    man is never admitted as a NEW guest of a host in that county. Never raises."""
    try:
        d = _facts_load(conn)
        rec = d.get(BANISHED_KEY)
        if not isinstance(rec, dict):
            rec = {}
        counties = [str(c) for c in (rec.get(cid) or [])]
        if county not in counties:
            counties.append(str(county))
            rec[cid] = counties
            d[BANISHED_KEY] = rec
            _facts_save(conn, d)
    except Exception as exc:
        print(f"[visits] banishment of {cid} not recorded: {exc}")


def banished_from(conn, cid, host_fort):
    """True when `cid` was banished from the county `host_fort` lies in."""
    if conn is None or not cid or not host_fort:
        return False
    try:
        counties = (_facts_load(conn).get(BANISHED_KEY) or {}).get(cid) or []
        if not counties:
            return False
        from db import crime_actions
        return crime_actions._county_up(conn, host_fort) in counties
    except Exception as exc:
        print(f"[visits] banishment check skipped for {cid}: {exc}")
        return False


def on_banished(conn, cid, county):
    """crime_actions.banish calls this: a banished guest may not stay in the
    realm that put him out. Only FLAGS the live visits (the day pass breaks
    them) - banish may run inside a court's transaction and must stay light."""
    if conn is None or not cid or not county:
        return
    _note_banished(conn, cid, county)
    try:
        from db import crime_actions
        for v in live_for(conn, cid):
            if v.get("guest") != cid or v["state"] not in ("riding", "staying", "leaving"):
                continue
            if crime_actions._county_up(conn, v.get("host_fort") or "") != county:
                continue
            v["banished"] = True
            _write(conn, v)
    except Exception as exc:
        print(f"[visits] banishment not noted for {cid}: {exc}")


# ---------------------------------------------------------------------------
# the day pass and the tick
# ---------------------------------------------------------------------------

def _breaker(conn, v, today, wars_on, *, living=None, captive=None):
    """The reason this live visit must end today, or ''."""
    g = _guests()
    guest, host = v.get("guest"), v.get("host")
    if (not guest or guest not in living) if living is not None else g._is_dead_or_missing(conn, guest):
        return "guest_dead"
    if (not host or host not in living) if living is not None else g._is_dead_or_missing(conn, host):
        return "host_dead"
    if (bool(guest) and guest in captive) if captive is not None else g._is_captive(conn, guest):
        return "guest_captive"
    if (bool(host) and host in captive) if captive is not None else g._is_captive(conn, host):
        return "host_captive"
    if v.get("banished") and v["state"] in ("riding", "staying", "leaving"):
        return "banished"
    if wars_on and g._at_war_with(conn, host, guest):
        return "at_war"
    if not _holds(conn, host, v.get("host_fort")):
        return "seat_lost"
    return ""


def _journey_of(visit_id):
    try:
        import tick_engine
        for j in tick_engine._load_journeys(hydrate=False):
            if j.get("visit_id") == visit_id:
                return j
    except Exception:
        pass
    return None


def _slip(conn, v, why_cancel_after=MAX_AWAY_SLIPS):
    """One day later: the guest is busy or the road is full. Never vanishes;
    a guest who stays unavailable for a week cancels instead."""
    v["slips"] = int(v.get("slips") or 0) + 1
    if v["slips"] > why_cancel_after:
        _terminal(conn, v, "cancelled", "unavailable")
        return
    v["arrive_day"] = int(v["arrive_day"]) + 1
    _write(conn, v)
    set_departure(conn, v["id"], int(v["arrive_day"]) + int(v.get("stay_days") or 0))


def _start(conn, v, today):
    """agreed -> riding (or, with no road to build, straight to staying)."""
    from db import noble_travel
    g = _guests()
    guest, host = v["guest"], v["host"]
    home = home_place(conn, guest)
    if not home:
        home = noble_travel._fort_of(guest) or v.get("guest_home") or ""
        if home:
            home = g._normalize_fort(conn, home) or home
    dest = v.get("host_fort") or ""
    if not home or not dest:
        _terminal(conn, v, "cancelled", "no_place")
        return
    name = _name(conn, guest)
    stay = int(v.get("stay_days") or DEFAULT_STAY_DAYS)
    if home == dest:
        # He already lives under that roof: nothing to ride.
        v["arrive_day"] = today
        _write(conn, v, "staying")
        set_departure(conn, v["id"], today + stay)
        return
    if _crosses_siege(conn, home, dest, today):
        return
    rd = noble_travel.start_visit(v["id"], guest, name, home, dest, host,
                                  stay, v.get("purpose") or "", today)
    if rd is None:
        # No road could be built (guests.py's open_errand_stay idea): he is
        # simply at their court now, and the stay starts today.
        noble_travel.open_visit_stay(v["id"], guest, name, home, dest, host,
                                     stay, v.get("purpose") or "", today)
        v = _load(conn, v["id"]) or v
        return
    v["departed_day"] = today
    v["guest_home"] = home
    v["road"] = int(rd)
    _write(conn, v, "riding")


UNANNOUNCED_PLAYER_GAP_DAYS = 30     # at most one unannounced visit to the player's seat in this span
_UNANN_PURPOSE = {"kin": "kin", "news": "counsel", "passing": "friendship"}


def unannounced_to_player_recent(conn, today, hf=None):
    """Has a guest already ridden in on the player's seat unannounced within
    UNANNOUNCED_PLAYER_GAP_DAYS? (Any state but cancelled: a refused gate
    still counted as the one.)"""
    pid = player_id(conn)
    lo = (int(today) - UNANNOUNCED_PLAYER_GAP_DAYS) * 1440
    hf = hf if hf is not None else host_fort_of(conn, pid)
    for (det,) in _rows(conn, "MATCH (e:EventNode) WHERE e.type = 'visit' "
                              "AND (e.target_id = $p OR e.fort_id = $hf) "
                              "AND e.abs_minute >= $lo AND e.state <> 'cancelled' "
                              "RETURN e.detail ORDER BY e.id",
                        {"p": pid, "hf": hf or "-", "lo": lo}):
        if _jload(det).get("unannounced"):
            return True
    return False


def ride_unannounced(conn, guest, host, reason, today_ord):
    """A ruler's trip to another soul's seat that rides AT ONCE, with no letter
    first (follow-up A, 'a variation of the old system'): a visit record
    (unannounced, agreed, started today) with a short stay and the plain reason
    he came - passing through, news that would not wait, or kin dropping by.
    Received, hosted, charged and judged like any visit; the host had no warning,
    so a thin table is forgiven more. Toward the PLAYER's seat it is rare (one in
    UNANNOUNCED_PLAYER_GAP_DAYS) and never shown before it arrives. -> the visit
    id, or None (nothing created)."""
    try:
        today = int(today_ord)
        g = _guests()
        pid = player_id(conn)
        hf = host_fort_of(conn, host)
        if not hf or not guest or guest == host or guest == pid:
            return None
        from db import noble_travel
        home = g._fort_of_char(conn, guest)
        home = (g._normalize_fort(conn, home) if home else "") or ""
        if not home or home == hf or g._in_field(conn, host):
            return None
        if guest in noble_travel.away_cids(conn) or g._in_field(conn, guest):
            return None
        if _recent_between(conn, guest, host, today):
            return None
        mine_hf = host_fort_of(conn, pid) if pid else ""
        to_player = bool(pid) and (host == pid or hf == mine_hf)
        if to_player and unannounced_to_player_recent(conn, today, mine_hf):
            return None
        if sum(1 for x in _all_live(conn) if x["state"] == "riding") >= MAX_RIDING:
            return None
        road = max(1, _road(conn, guest, hf))
        if reason in ("visit_kin", "kin"):
            why_came = "kin"
        else:
            why_came = "news" if _h01(f"unann_why|{guest}|{host}|{today}") < 0.5 else "passing"
        purpose = _UNANN_PURPOSE[why_came]
        lo, hi = UNANNOUNCED_STAYS
        stay = lo + int(_h01(f"unann_stay|{guest}|{host}|{today}") * (hi - lo + 1))
        stay = max(lo, min(hi, stay))
        arrive = today + road
        ok, _why = verdict(conn, guest, host, arrive, purpose, stay)
        if not ok:
            return None
        vid = create(conn, guest, host, purpose, arrive, stay, "guest",
                     unannounced=True, why_came=why_came)
        facts_add(conn, vid, "unannounced", True)
        if not agree(conn, vid):
            _terminal(conn, get(conn, vid), "cancelled", "not_agreed")
            return None
        _start(conn, _load(conn, vid), today)
        cur = _load(conn, vid)
        if not cur or cur["state"] in TERMINAL:
            return None
        return vid
    except Exception as exc:
        print(f"[visits] unannounced ride skipped for {guest}: {exc}")
        return None


def daily_step(conn, today_ord):
    """The visits' day pass (tick_engine.run_day_passes, right after
    noble_travel.daily_pass). State-based, so it replays safely; the one thing
    that is not (a slip moves dates) is guarded by a per-day cursor."""
    if conn is None:
        return
    ensure_schema(conn)
    g = _guests()
    g._ensure_noble_travel(conn)
    from db import noble_travel
    today = int(today_ord)
    st = noble_travel._load_state()
    if int(st.get("visits_day") or 0) >= today:
        return
    st["visits_day"] = today
    noble_travel._save_state(st)

    # The realm may write to the lord (at most one proposal a week): before the
    # `live` early-out, because an empty book is exactly when one is wanted.
    try:
        npc_propose_to_lord(conn, today)
    except Exception as exc:
        print(f"[visits] weekly proposals skipped: {exc}")

    live = _all_live(conn)
    _orphan_sweep(conn, {v["id"] for v in live})
    if not live:
        return
    cids = sorted({c for v in live for c in (v.get("guest"), v.get("host")) if c})
    living = {r[0] for r in _rows(
        conn,
        "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false RETURN c.id",
        {"ids": cids})} if cids else set()
    captive = set()
    if cids:
        try:
            captive = {r[0] for r in _rows(
                conn,
                "MATCH (c:Character)-[:PRISONER_OF]->() WHERE c.id IN $ids RETURN DISTINCT c.id",
                {"ids": cids})}
        except Exception:
            captive = set()
    try:
        from db import war_engine
        wars_on = bool(war_engine.active_wars(conn))
    except Exception:
        wars_on = False
    pid = None
    try:
        from db import word as _word_v
        pid = _word_v.player_id(conn)
    except Exception:
        pass
    riding = sum(1 for v in live if v["state"] == "riding")
    away = None
    # ONE econ load for the whole day's tables, shared by every charge reached in
    # this pass (a guest who steps off the road or whom the lord joins during the
    # loop is charged through it too): a second _Hosting built from the stale
    # econ_state would have its coin/food moves overwritten by this one's save.
    _PASS.update(on=True, hosting=None, thread=threading.get_ident())
    live.sort(key=lambda x: (int(x.get("arrive_day") or 0), x["id"]))

    try:
        _daily_loop(conn, g, live, today, pid, wars_on, riding, away,
                    living=living, captive=captive)
    finally:
        hosting = _PASS.get("hosting")
        _PASS.update(on=False, hosting=None, thread=None)
        if hosting is not None:
            try:
                hosting.save()
            except Exception as exc:
                print(f"[visits] tables not saved: {exc}")


def _daily_loop(conn, g, live, today, pid, wars_on, riding, away,
                *, living=None, captive=None):
    from db import noble_travel
    for v in live:
        try:
            why = _breaker(conn, v, today, wars_on, living=living, captive=captive)
            if why:
                break_(conn, v["id"], why)
                continue
            st_ = v["state"]
            road = int(v.get("road") or 0)
            arrive = int(v.get("arrive_day") or 0)
            if st_ == "proposed":
                if today > arrive - road:
                    _lapse_proposed(conn, v, pid)
            elif st_ == "agreed":
                if v.get("guest") == pid:
                    # The lord rides himself: no train is built for him. The
                    # day pass only watches whether he came (phase 3a).
                    _lord_arrival_step(conn, v, today, pid)
                    continue
                if today >= arrive - road:
                    if away is None:
                        away = noble_travel.away_cids(conn)
                    busy = v["guest"] in away or g._in_field(conn, v["guest"])
                    _g_home = home_place(conn, v["guest"]) or v.get("guest_home") or ""
                    if _crosses_siege(conn, _g_home, v.get("host_fort") or "", today):
                        _slip(conn, v, why_cancel_after=10 ** 6)
                    elif busy:
                        _slip(conn, v)
                    elif riding >= MAX_RIDING:
                        _slip(conn, v, why_cancel_after=10 ** 6)
                    else:
                        _start(conn, v, today)
                        if (_load(conn, v["id"]) or {}).get("state") == "riding":
                            riding += 1
            elif st_ == "riding":
                _check_arrival(conn, v, today)
            elif st_ == "staying":
                if v.get("gate"):
                    _gate_step(conn, v, today)
                    continue
                if v.get("guest") == pid and _lord_stay_step(conn, v, today, pid):
                    continue            # he left the host's fort: the stay is over
                _hall_receives_if_lord_absent(conn, v, pid)
                charge_due(conn, v, today, hosting=_pass_hosting(conn))
                if today >= int(v.get("depart_day") or 0):
                    if _exit_besieged(conn, v, today):
                        set_departure(conn, v["id"], today + 1)
                    else:
                        _begin_leaving(conn, v, today)
            elif st_ == "leaving":
                if today > int(v.get("depart_day") or 0):
                    if _exit_besieged(conn, v, today):
                        set_departure(conn, v["id"], today + 1)
                    else:
                        release(conn, v["id"], why="evening_bell")
        except Exception as exc:
            print(f"[visits] step skipped for {v.get('id')}: {exc}")


def _orphan_sweep(conn, live_ids):
    """A lodging row tagged with a visit_id whose visit is no longer live (the
    node was pruned, or ended without its row going) would be kept forever:
    daily_pass skips tagged rows. Untag it, so the ordinary midnight pass
    sends the guest home at his depart_day like any other."""
    from db import noble_travel
    rows = noble_travel._load_visits()
    changed = False
    for r in rows:
        if r.get("visit_id") and r["visit_id"] not in live_ids:
            r.pop("visit_id", None)
            changed = True
    if changed:
        noble_travel._save_visits(rows)
        print("[visits] untagged lodging rows whose visit had ended")


def _check_arrival(conn, v, today):
    """A riding party whose road should be done by now but whose journey row is
    still there (an offline day-stepping run, or a row the clock never
    advanced) is placed by the day pass, as guests.tick does; one whose journey
    and lodging are both gone is a lost party and the visit ends."""
    from db import noble_travel
    j = _journey_of(v["id"])
    if j is None:
        has_row = any(r.get("visit_id") == v["id"] for r in noble_travel._load_visits())
        if has_row:
            refreshed = _load(conn, v["id"])
            if refreshed and refreshed["state"] == "riding":
                v2 = refreshed
                v2["arrive_day"] = today
                _write(conn, v2, "staying")
            return
        _terminal(conn, v, "broken", "lost_on_road")
        return
    legs = max(1, len(j.get("itinerary") or []))
    departed = int(v.get("departed_day") or today)
    if today >= departed + legs + ARRIVE_GRACE_DAYS:
        noble_travel.finish_visit_journey(v["id"], today)


def _begin_leaving(conn, v, today):
    """depart_day has come: the guest is leaving (still in the keep). The
    farewell (phase 4) is the lord's to take: the guest seeks him on this day
    (farewell_tick), and the ride home he may offer is a chip there (ride_with).
    A guest whose goodbye was said the day before (he waited a night to ride
    with the lord) goes at once."""
    _write(conn, v, "leaving")
    if facts_of(conn, v["id"]).get("verdict_done"):
        release(conn, v["id"], why="ride_home")


def tick(conn, abs_minute):
    """Per-tick hook (knights_make.ceremony_tick): a 'leaving' guest with no
    farewell rides at the first tick at or after 18:00 of his leaving day.
    Reads an in-memory index, never the EventNode table."""
    if conn is None:
        return
    ids = _leaving_ids(conn)
    if not ids:
        return
    now = int(abs_minute)
    today, minute = now // 1440, now % 1440
    for vid, depart in sorted(ids.items()):
        if today > depart or (today == depart and minute >= LEAVE_HOUR_MIN):
            try:
                v = get(conn, vid)
                if not v or v["state"] != "leaving":
                    ids.pop(vid, None)      # the index outlived the node
                    continue
                release(conn, vid, why="evening_bell")
            except Exception as exc:
                print(f"[visits] release skipped for {vid}: {exc}")


# ===========================================================================
# PHASE 3a - the lord and the visit: matters, letters, the NPC's answer
# ===========================================================================
#
# A visit the lord must answer is a MATTER (matters._adapt_visits, id
# 'visit:<visit id>'); the lord starts one through visits_api (a letter from
# him, carrying `visit_id`); the NPC answers SERVER-SIDE when that letter is
# delivered (`on_letter` -> `apply_npc_answer`) and the model writes the reply
# letter, told the decision as DATA lines (`answer_lines`). Nothing here writes
# a soul's words.

# The one instruction the NPC-to-lord proposal letter needs, written by the
# orchestrator. Empty = omitted. It rides as the FIRST fact of the draft (the
# drafter's only channel that word.py does not own); the better home is a
# word.LETTER_PURPOSES['visit_proposal'] entry, which the draft already names.
VISIT_PROPOSAL_BRIEF = ""  # ORCHESTRATOR WRITES THIS

MAX_ROUNDS = 3               # "another time" volleys before the answerer settles it
LAPSE_REGARD = -2            # a READ proposal the lord let lapse unanswered
NOSHOW_REGARD = -3           # the host's regard when the lord never came (appointment_engine.NOSHOW_OPINION)
NOSHOW_GRACE_DAYS = 2        # days past arrive_day the lord may still come
LORD_EARLY_DAYS = 1          # ... and the day before, when he is early
MIN_STAY_DAYS = 1
MAX_STAY_DAYS = 30
PROPOSE_P_WEEK = 0.55        # the chance a given week brings the lord a proposal at all
PROPOSE_RECENT_DAYS = 60     # nobody proposes again within this of a visit between the pair
NEXT_FREE_SCAN_DAYS = 45

PURPOSE_LABELS = {
    "kin": "Kin", "friendship": "Friendship", "courtship": "Courtship",
    "betrothal": "A betrothal", "homage": "Homage", "alliance": "An alliance",
    "counsel": "Counsel", "feast": "A feast", "condolence": "Condolence",
    "summons": "A summons",
}
# The same purposes as a DATA phrase for the letter writers (a raw id like "purpose kin"
# was parroted into a reply in the 11-05 live smoke).
PURPOSE_WHY = {
    "kin": "to see kin", "friendship": "for friendship's sake", "courtship": "for a courtship",
    "betrothal": "to speak of a betrothal", "homage": "to do homage",
    "alliance": "to speak of an alliance", "counsel": "to take counsel",
    "feast": "for a feast", "condolence": "to share a grief",
    "summons": "because his lord has bidden him come",
}

# Why a proposal cannot be made, in words the composer shows (UI narration).
REASON_TEXT = {
    "dead": "That soul is dead.",
    "captive": "One of you is held captive.",
    "in_field": "He is away in the field.",
    "at_war": "You are at war.",
    "too_far": "The road does not allow it by then.",
    "too_soon": "That is sooner than a letter and the road allow.",
    "overlap": "One of you is already promised elsewhere on those days.",
    "host_away": "The host is away from his keep.",
    "same_roof": "You already live under one roof.",
    "no_place": "There is no keep to ride to.",
    "bad_purpose": "That is not a purpose for this visit.",
    "bad_stay": "That is not a stay a household can keep.",
    "purpose_not_fitting": "That purpose does not fit these two.",
    "self": "You cannot visit yourself.",
    "no_keep": "That soul lives in a village, not a keep, and has no hall to receive you.",
    "banished": "He was banished from that county and may not come back to it.",
    "not_here": "They are not here to be asked.",
    "bad_mode": "That is not a way to ask for a visit.",
    "no_answer": "They gave no answer.",
    "besieged": "A siege bars the gates.",
}


def _h01(key):
    """Deterministic 0..1 (crc32, the noble_travel/swearing convention)."""
    return (zlib.crc32(str(key).encode("utf-8")) % 100_000) / 100_000.0


def date_words(day):
    try:
        d = datetime.date.fromordinal(int(day))
        return f"{d.day} {d.strftime('%B')}"
    except Exception:
        return ""


def player_id(conn):
    row = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                     "RETURN c.id ORDER BY c.id LIMIT 1")
    return row[0] if row else ""


def _opinion(conn, a, b):
    """a's OPINION_OF b (-100..100), 0 when there is no edge."""
    row = _one(conn, "MATCH (x:Character {id: $a})-[r:OPINION_OF]->"
                     "(y:Character {id: $b}) RETURN r.score", {"a": a, "b": b})
    return int(row[0]) if row and row[0] is not None else 0


def _bump_opinion(conn, frm, to, delta):
    from db import drama_engine as de
    de._bump_edge(conn, frm, to, "OPINION_OF", delta)


def side_of(v, cid):
    """'host' | 'guest' | '' - which end of the visit `cid` stands at."""
    if cid and cid == v.get("host"):
        return "host"
    if cid and cid == v.get("guest"):
        return "guest"
    return ""


def proposer_cid(v):
    return v.get("host") if v.get("proposer") == "host" else v.get("guest")


def answerer_cid(v):
    return v.get("guest") if v.get("proposer") == "host" else v.get("host")


def matter_id(visit_id):
    return f"visit:{visit_id}"


def letter_visit_ids(letter):
    """The visits a letter speaks of: its own `visit_id`, and the visit
    matters it answers or carries (matter ids 'visit:<id>')."""
    out = []
    vid = (letter or {}).get("visit_id")
    if vid:
        out.append(str(vid))
    for a in (letter or {}).get("matter_answers") or []:
        mid = str((a or {}).get("matter_id") or "") if isinstance(a, dict) else ""
        if mid.startswith("visit:"):
            out.append(mid[6:])
    for mid in (letter or {}).get("matter_ids") or []:
        mid = str(mid or "")
        if mid.startswith("visit:"):
            out.append(mid[6:])
    return list(dict.fromkeys(out))


# ---------------------------------------------------------------------------
# who may propose what, and when it can be
# ---------------------------------------------------------------------------

def _kin(conn, cid, betrothed=False):
    try:
        from db import word
        return set(word._kin(conn, cid, betrothed=betrothed))
    except Exception:
        return set()


def _age(conn, cid):
    try:
        from db import swearing
        return swearing._age_of(conn, cid)
    except Exception:
        return None


def _unwed_adult(conn, cid):
    """Alive, grown (ROMANCE_MIN, 18+), with no wife or husband."""
    from db import ages
    g = _guests()
    if g._is_dead_or_missing(conn, cid):
        return False
    age = _age(conn, cid)
    if age is None or ages.is_romance_minor(age):
        return False
    return _one(conn, "MATCH (a:Character {id: $c})-[:MARRIED_TO]-(b:Character) "
                      "RETURN b.id", {"c": cid}) is None


def _has_unwed_kin(conn, cid):
    return any(_unwed_adult(conn, k) for k in sorted(_kin(conn, cid)))


def purpose_allowed(conn, guest, host, writer, purpose):
    """May `writer` (the lord) put this purpose to this pair?
    courtship: only toward an unwed adult or a kin of one; homage: only to his
    liege (as a guest) or from his own vassal (as a host); kin: only to kin;
    alliance/counsel/feast: only to a ruler; condolence: only where a close
    kin has died; betrothal: only where a betrothal binds their houses."""
    if purpose not in PURPOSES:
        return False
    other = host if writer == guest else guest
    try:
        from db import lieges
    except Exception:
        lieges = None
    if purpose == "summons":
        # the lord bids his own man (one who lives under him) come to his hall
        return writer == host and is_commoner(conn, guest) \
            and own_lord_of(conn, guest) == host
    if is_commoner(conn, guest) or is_commoner(conn, host):
        # a commoner at either end: kin and friendship only (courtship,
        # alliance, homage, counsel, feast, condolence are for nobles)
        if purpose not in COMMONER_PURPOSES:
            return False
        return purpose == "friendship" or other in _kin(conn, writer)
    if purpose == "friendship":
        return True
    if purpose == "kin":
        return other in _kin(conn, writer)
    if purpose == "courtship":
        return _unwed_adult(conn, other) or _has_unwed_kin(conn, other)
    if purpose == "betrothal":
        mine_ = _kin(conn, writer, True) | {writer}
        theirs = _kin(conn, other, True) | {other}
        for a in sorted(mine_):
            for (y,) in _rows(conn, "MATCH (x:Character {id: $a})-[:BETROTHED_TO]-"
                                    "(y:Character) RETURN y.id ORDER BY y.id",
                              {"a": a}):
                if y in theirs:
                    return True
        return False
    if purpose == "homage":
        if lieges is None:
            return False
        if writer == guest:
            return lieges.liege_of(conn, writer) == other
        return lieges.liege_of(conn, other) == writer
    if purpose in ("alliance", "counsel", "feast"):
        return bool(lieges and lieges.is_ruler(conn, other))
    if purpose == "condolence":
        for k in sorted(_kin(conn, other)):
            if _guests()._is_dead_or_missing(conn, k):
                return True
        return False
    return False


def letter_days(conn, a, b):
    """Days a letter between these two souls takes (post_engine.estimate_days),
    0 under one roof; the horse road is the fallback."""
    try:
        from db import post_engine as pe
        fa, fb = pe.place_of_char(conn, a), pe.place_of_char(conn, b)
        if fa and fb:
            if fa == fb:
                return 0
            d = pe.estimate_days(conn, fa, fb, pe._now_abs(conn))
            if d is not None:
                return max(1, int(d))
    except Exception as exc:
        print(f"[visits] letter days skipped: {exc}")
    return max(1, _road(conn, a, host_fort_of(conn, b)))


def earliest_arrive(conn, guest, host, writer, in_person=False):
    """The first day the writer's proposal can honestly be met: his letter must
    arrive, and the one who rides must have the road in front of him. A lord
    asking to come must also wait for the host's answer to reach him. Said
    face to face (`in_person`) no letter rides either way: only the road."""
    today = _today(conn)
    other = host if writer == guest else guest
    host_fort = host_fort_of(conn, host)
    rd = _road(conn, guest, host_fort) if host_fort else 0
    eta = 0 if in_person else letter_days(conn, writer, other)
    lead = 2 * eta if writer == guest else eta
    return today + lead + rd + 1


def check_proposal(conn, guest, host, writer, arrive_day, stay_days, purpose,
                   in_person=False):
    """(ok, code) for the lord's own proposal, judged from the TRAVELLER's side
    (visits.verdict) plus the rules only a writer has: the purpose must fit,
    the stay must be sane, a letter and the road must have time."""
    g = _guests()
    if guest == host:
        return False, "self"
    if purpose not in PURPOSES:
        return False, "bad_purpose"
    stay = int(stay_days)
    if stay < MIN_STAY_DAYS or stay > MAX_STAY_DAYS:
        return False, "bad_stay"
    if is_commoner(conn, host) and not lives_in_keep(conn, host):
        return False, "no_keep"
    if not purpose_allowed(conn, guest, host, writer, purpose):
        return False, "purpose_not_fitting"
    host_fort = host_fort_of(conn, host)
    if not host_fort:
        return False, "no_place"
    if banished_from(conn, guest, host_fort):
        return False, "banished"
    home = home_place(conn, guest)
    if home and home == host_fort:
        return False, "same_roof"
    ok, why = verdict(conn, guest, host, arrive_day, purpose, stay)
    if not ok:
        return False, why
    if int(arrive_day) < earliest_arrive(conn, guest, host, writer, in_person):
        return False, "too_soon"
    if guest == writer and g._in_field(conn, host):
        return False, "host_away"
    return True, ""


def reason_text(code):
    return REASON_TEXT.get(code, "That cannot be arranged.")


def options(conn, pid, cid, in_person=False):
    """What the composer needs to offer a visit with `cid`: for each of the two
    ways (the lord invites him / the lord asks to come) the earliest day, the
    purposes that fit, and why not when it cannot be. Reads only. `in_person`:
    the offer is spoken face to face, so no letter's days are counted (the
    parley's chip asks with `here=1`); `here` says whether `cid` stands with
    the lord now."""
    g = _guests()
    today = _today(conn)
    out = {"cid": cid, "name": _name(conn, cid), "today": today,
           "in_person": bool(in_person), "here": standing_with(conn, pid, cid),
           "stay": {"min": MIN_STAY_DAYS, "max": MAX_STAY_DAYS,
                    "default": DEFAULT_STAY_DAYS},
           "modes": {}}
    for mode in ("invite", "ask"):
        guest, host = (cid, pid) if mode == "invite" else (pid, cid)
        m = {"ok": True, "reason": "", "code": "", "earliest_arrive_day": 0,
             "purposes": [], "road_days": 0, "letter_days": 0}
        if not cid or cid == pid:
            m.update(ok=False, code="self")
        elif g._is_dead_or_missing(conn, cid):
            m.update(ok=False, code="dead")
        elif g._is_captive(conn, cid):
            m.update(ok=False, code="captive")
        elif is_commoner(conn, host) and not lives_in_keep(conn, host):
            m.update(ok=False, code="no_keep")      # a village home: no hall to ride to
        else:
            hf = host_fort_of(conn, host)
            home = home_place(conn, guest)
            if not hf:
                m.update(ok=False, code="no_place")
            elif banished_from(conn, guest, hf):
                m.update(ok=False, code="banished")
            elif home and home == hf:
                m.update(ok=False, code="same_roof")
            else:
                m["road_days"] = _road(conn, guest, hf)
                m["letter_days"] = letter_days(conn, pid, cid)
                m["earliest_arrive_day"] = earliest_arrive(conn, guest, host, pid,
                                                           in_person)
                m["purposes"] = [{"id": p, "label": PURPOSE_LABELS.get(p, p)}
                                 for p in PURPOSES
                                 if purpose_allowed(conn, guest, host, pid, p)]
        if m["code"]:
            m["ok"] = False
            m["reason"] = reason_text(m["code"])
        out["modes"][mode] = m
    return out


# ---------------------------------------------------------------------------
# the lord's own proposal, and the answer to it
# ---------------------------------------------------------------------------

def create_proposal(conn, guest, host, writer, purpose, arrive_day, stay_days,
                    in_person=False):
    """The lord proposes: a visit 'proposed' by his side. -> (vid | None, code)."""
    ok, code = check_proposal(conn, guest, host, writer, arrive_day, stay_days,
                              purpose, in_person)
    if not ok:
        return None, code
    vid = create(conn, guest, host, purpose, int(arrive_day), int(stay_days),
                 "host" if writer == host else "guest")
    return vid, ""


def _room_now(conn, cid):
    """The room a soul stands in: the live map, else his LOCATED_IN row ('' =
    unknown)."""
    try:
        import move_engine
        live = move_engine._get_locations()
        if isinstance(live, dict) and live.get(cid):
            return str(live[cid])
    except Exception:
        pass
    row = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
                     "RETURN l.id ORDER BY l.id LIMIT 1", {"c": cid})
    return str(row[0]) if row and row[0] else ""


def standing_with(conn, a, b):
    """Do these two stand in one room now (a talk face to face is possible)?
    An unknown room is not 'with'."""
    if not a or not b or a == b:
        return False
    ra = _room_now(conn, a)
    return bool(ra) and ra == _room_now(conn, b)


def propose_in_person(conn, pid, cid, mode, purpose, arrive_day, stay_days):
    """The lord PROPOSES a visit to a soul standing with him, in so many
    words and no letter: the soul answers AT ONCE by the one willingness rule
    (apply_npc_answer: yes / no / another time with a day). The lord hears the
    answer where he stands, so the visit is 'seen' by him, and an "another
    time" he now owes an answer to is not held back for a letter that is never
    coming (it stands on his docket / the parley's matter chip).

    DATA only: the guest's spoken answer is the parley's, model-written there.
    -> {ok, code, reason} on a refusal to propose, else {ok, visit_id, mode,
    answer, why, state, arrive_day, depart_day, stay_days, purpose, who,
    lines}. `lines` are plain facts for whoever voices the answer."""
    def _fail(code, reason=""):
        return {"ok": False, "code": code, "reason": reason or reason_text(code)}
    if mode not in ("invite", "ask"):
        return _fail("bad_mode", "That is not a way to ask for a visit.")
    if not cid or cid == pid:
        return _fail("self")
    if not standing_with(conn, pid, cid):
        return _fail("not_here", "They are not here to be asked.")
    guest, host = (cid, pid) if mode == "invite" else (pid, cid)
    vid, code = create_proposal(conn, guest, host, pid, purpose, arrive_day,
                                stay_days, in_person=True)
    if not vid:
        return _fail(code)
    r = apply_npc_answer(conn, vid, sync=True)      # the lord is in the room, waiting
    if r is None:
        cancel(conn, vid, "not_asked")
        return _fail("no_answer", "They gave no answer.")
    v = get(conn, vid) or {}
    try:
        if v and v.get("state") in LIVE:
            # he heard it in the room: nothing is "awaiting" a letter
            v["seen"] = v["state"]
            _write(conn, v)
        from db import bearer
        bearer.release(conn, matter_id(vid))       # a counter is owed an answer NOW
    except Exception as exc:
        print(f"[visits] face-to-face answer not marked heard: {exc}")
    try:
        from db import matters
        matters.bump_epoch()
    except Exception:
        pass
    last = v.get("last") if isinstance(v.get("last"), dict) else {}
    out = {"ok": True, "visit_id": vid, "mode": mode, "answer": r["answer"],
           "why": str(r.get("why") or ""), "state": v.get("state") or "",
           "arrive_day": int(v.get("arrive_day") or 0),
           "depart_day": int(v.get("depart_day") or 0),
           "stay_days": int(v.get("stay_days") or 0),
           "purpose": v.get("purpose") or purpose,
           "who": {"cid": cid, "name": _name(conn, cid)}}
    if r["answer"] == "another_time":
        out["counter_day"] = int(r.get("arrive_day") or v.get("arrive_day") or 0)
        out["asked_day"] = int(last.get("from_day") or arrive_day)
        out["owes_answer"] = True
    elif r["answer"] == "yes":
        out["arrive_day"] = int(arrive_day)
    out["lines"] = answer_lines(conn, {"recipient_cid": pid, "visit_id": vid})
    return out


def can_carry(conn, visit_id, sender, recipient):
    """May a letter from `sender` to `recipient` carry this visit as its
    proposal? (post_api.send_letter asks.)"""
    v = get(conn, visit_id)
    if not v or v["state"] != "proposed":
        return False
    return proposer_cid(v) == sender and answerer_cid(v) == recipient


def _next_free_day(conn, v, start):
    """The first day from `start` on that the visit's own verdict allows
    (the answerer's "another time"), None when the next weeks hold none."""
    today = _today(conn)
    rd = int(v.get("road") or 0)
    d0 = max(int(start), today + rd + 1)
    # the horizon runs past the road both ways: a lord a month's ride off is
    # promised for his whole round trip, so a fixed 45 days could never reach
    # his first free day and every clash with him was a flat "no" (11-29)
    for d in range(d0, d0 + NEXT_FREE_SCAN_DAYS + 2 * rd):
        ok, _why = verdict(conn, v["guest"], v["host"], d, v.get("purpose") or "",
                           int(v.get("stay_days") or DEFAULT_STAY_DAYS),
                           ignore_id=v["id"])
        if ok:
            return d
    return None


def _willingness(conn, v, answerer, decider=None):
    """How likely this NPC is to say yes, 0.02..0.97, from his regard for the
    asker, the duty of rank, the season against the road, and whether the
    purpose speaks to his own situation. Returns (p, notes).

    `decider`: another soul who decides in the answerer's stead (a child lord's
    regent). The regard read is the DECIDER's for the other party; the answerer's
    station still sets what is owed (a vassal's duty to his liege, homage, a
    commoner bidden by his lord) and whether a courtship fits his situation."""
    guest, host = v["guest"], v["host"]
    other = host if answerer == guest else guest
    purpose = v.get("purpose") or ""
    notes = []
    op = _opinion(conn, decider or answerer, other)
    p = 0.5 + op / 100.0 * 0.4
    try:
        from db import lieges
        guest_liege = lieges.liege_of(conn, guest)
    except Exception:
        guest_liege = None
    if answerer == guest and guest_liege == host:
        # a vassal bidden by his liege nearly always comes, unless he hates him
        p = 0.93 if op > -40 else p - 0.3
        notes.append("duty")
    elif answerer == guest and is_commoner(conn, guest) and own_lord_of(conn, guest) == host:
        # a commoner bidden by the lord he lives under: he comes (dead, held and
        # ill are refused by the verdict and by npc_answer before this is asked)
        p = 0.97 if op > -60 else 0.6
        notes.append("bidden by his lord")
    elif answerer == host and guest_liege == host and purpose == "homage":
        # a liege asked to receive a vassal's homage nearly always does
        p = 0.94 if op > -60 else p - 0.3
        notes.append("homage")
    elif answerer == host and guest_liege == host:
        p += 0.1
    road = int(v.get("road") or 0)
    try:
        month = datetime.date.fromordinal(int(v["arrive_day"])).month
    except Exception:
        month = 6
    bidden = "bidden by his lord" in notes     # his lord's call outweighs the road
    if bidden:
        pass
    elif road >= 3 and month in (12, 1, 2):
        p -= min(0.25, 0.05 * road)
        notes.append("winter road")
    elif road >= 6:
        p -= 0.05
    if purpose == "courtship":
        if _unwed_adult(conn, answerer) or _has_unwed_kin(conn, answerer):
            p += 0.2
            notes.append("courtship fits")
        else:
            p -= 0.25
    elif purpose in ("kin", "condolence", "betrothal"):
        p += 0.15
    elif purpose == "homage" and answerer == host:
        p += 0.2
    return max(0.02, min(0.97, p)), notes


LORD_REFUSE_AT = -60         # the castle lord's regard at or below which he shuts his gate to the guest


def _lord_refuses(conn, v, rnd=0):
    """Does the lord of the castle (visit['lord']) refuse the guest his roof? By
    HIS regard for the guest, from a keyed die: neutral almost never, cold
    sometimes, hateful always. His own liege is never turned away. The player
    is never a lord here (castle_lord leaves him out)."""
    lord, guest = v.get("lord"), v.get("guest")
    if not lord or not guest or lord == guest:
        return False
    try:
        from db import lieges
        if lieges.liege_of(conn, lord) == guest:
            return False
    except Exception:
        pass
    lop = _opinion(conn, lord, guest)
    if lop <= LORD_REFUSE_AT:
        return True
    p_ok = max(0.0, min(0.99, 0.95 + lop / 100.0 * 0.9))
    return _h01(f"visit_lord|{v['id']}|{lord}|{int(rnd)}") >= p_ok


def npc_answer(conn, visit_id, decider=None, sync=False):
    """The NPC's answer to a proposal that stands before him - yes / no /
    another time - decided WITHOUT a model: visits.verdict first (a day he
    cannot meet is another time or no), then regard, rank, season and purpose
    against a keyed die. {answer, arrive_day?, why, answerer} or None when the
    visit is not a proposal awaiting an NPC.

    `decider`: another soul answers in the answerer's stead (a child lord's
    regent): the answerer may then be the player's own seat, the regard and the
    keyed die are the decider's (see _willingness), and the result names him
    under `decider`. Without it the player is never an NPC answerer.

    `sync`: a request thread with a person waiting on the answer (a face-to-face proposal).
    Any other caller, when the answerer is in view and his model is to choose, gets
    {"held": True, "answerer"} and must NOT enact an answer this pass (ruler_mind: the model is
    asked off the tick, the ruling is found next pass)."""
    v = get(conn, visit_id)
    if not v or v["state"] != "proposed":
        return None
    answerer = answerer_cid(v)
    if not answerer or (answerer == player_id(conn) and not decider):
        return None
    rnd = int(v.get("round") or 0)
    arrive = int(v["arrive_day"])
    stay = int(v.get("stay_days") or DEFAULT_STAY_DAYS)
    out = {"answerer": answerer}
    if decider:
        out["decider"] = decider
    ok, why = verdict(conn, v["guest"], v["host"], arrive, v.get("purpose") or "",
                      stay, ignore_id=visit_id)
    if not ok:
        if why in ("dead", "captive", "at_war", "no_keep") or rnd >= MAX_ROUNDS:
            return dict(out, answer="no", why=why)
        start = arrive + 1 if why == "overlap" else arrive
        nxt = _next_free_day(conn, v, start)
        if nxt is None:
            return dict(out, answer="no", why=why)
        return dict(out, answer="another_time", arrive_day=nxt, why=why)
    guest = v["guest"]
    if answerer == guest and is_commoner(conn, guest) \
            and own_lord_of(conn, guest) == v["host"]:
        ill, _old = _guests()._char_health_and_age(conn, guest)
        if ill:
            return dict(out, answer="no", why="ill_health")   # too sick to ride when bidden
    if v.get("lord") and _lord_refuses(conn, v, rnd):
        # the host does not rule the roof: the castle's lord is asked too, and a
        # lord who hates the guest will not have him under it
        return dict(out, answer="no", why="lord_refused", lord=v["lord"])
    # (the argument is passed only when set: probes stub _willingness with three parameters)
    p, notes = (_willingness(conn, v, answerer, decider) if decider
                else _willingness(conn, v, answerer))
    h = _h01(f"visit_ans|{visit_id}|{decider or answerer}|{rnd}")
    nxt = None
    if h < p:
        srv = "yes"
    else:
        if rnd < MAX_ROUNDS and p > 0.15 and h < p + 0.25:
            nxt = _next_free_day(conn, v, arrive + 3 + int(h * 10))
        srv = "another_time" if nxt is not None else "no"
    # UNDER THE LORD'S EYES (the answerer's castle is where he stands, or the regent answers for
    # the child) the answerer's MODEL chooses among the legal answers; the server's keyed die
    # stands everywhere else (ruler_mind, user 11-05). Another time is legal only if the visit's
    # own verdict finds a free day.
    m = _mind_visit_answer(conn, v, decider or answerer, srv, p, rnd, h, arrive, nxt, notes,
                           sync=sync)
    if m is not None and m.get("held"):
        return dict(out, held=True)
    if m is not None:
        srv, nxt = m["choice"], m["nxt"]
        out["mind"] = m["reason"]
    if srv == "yes":
        return dict(out, answer="yes", why=", ".join(notes), p=p)
    if srv == "another_time":
        return dict(out, answer="another_time", arrive_day=nxt, why="not then", p=p)
    return dict(out, answer="no", why="declined", p=p)


def _mind_visit_answer(conn, v, who, srv, p, rnd, h, arrive, nxt, notes, sync=False):
    """The in-view model choice of a visit's answer (ruler_mind.choose): -> {choice, nxt,
    reason} when a model chose, {"held": True} while its ruling is being asked off the tick,
    else None (nothing changes). Never raises."""
    try:
        from db import ruler_mind
        if not ruler_mind.in_view(conn, who):
            return None
        alt = nxt
        if alt is None and rnd < MAX_ROUNDS:
            alt = _next_free_day(conn, v, arrive + 3 + int(h * 10))
        opts = [{"id": "yes", "label": "agree to the visit", "server_p": round(float(p), 3)},
                {"id": "no", "label": "decline it", "server_p": round(1.0 - float(p), 3)}]
        if alt is not None:
            opts.append({"id": "another_time", "label": f"ask for another day (day {alt})",
                         "server_p": 0.0})
        other = v["host"] if who == v["guest"] else v["guest"]
        r = ruler_mind.choose(
            conn, who, "visit_answer", opts,
            {"purpose": v.get("purpose") or "", "stay_days": int(v.get("stay_days") or 0),
             "proposed_arrival_day": arrive, "round": rnd,
             "other": ruler_mind.regard_facts(conn, who, other),
             "reasons_for": [str(x) for x in notes][:6], "odds_of_agreeing": round(float(p), 3)},
            ref=f"{v['id']}|{rnd}", server_pick=srv, sync=sync)
        if r.get("held"):
            return {"held": True}
        if r["source"] != "model":
            return None
        return {"choice": r["choice"], "nxt": alt if r["choice"] == "another_time" else None,
                "reason": r["reason"]}
    except Exception as exc:
        print(f"[visits] model answer skipped: {exc}")
        return None


def counter(conn, visit_id, new_day, by_cid):
    """`by_cid` answers "another time": the visit's day moves and the OTHER
    side now owes the answer (the proposer flips to `by_cid`'s end). When the
    counter is the NPC's and the lord owes the answer, the card is held out of
    his docket until the letter that tells him is read."""
    v = _load(conn, visit_id)
    if not v or v["state"] != "proposed":
        return False
    side = side_of(v, by_cid)
    if not side:
        return False
    new_day = int(new_day)
    v["arrive_day"] = new_day
    v["depart_day"] = new_day + int(v.get("stay_days") or 0)
    v["proposer"] = side
    v["round"] = int(v.get("round") or 0) + 1
    _write(conn, v)
    pid = player_id(conn)
    if by_cid != pid and pid in (v.get("guest"), v.get("host")):
        try:
            from db import bearer
            bearer.hold(conn, matter_id(visit_id), "letter", by_cid, "")
        except Exception as exc:
            print(f"[visits] counter not held for the lord: {exc}")
    return True


def record_last(conn, visit_id, by_cid, answer, arrive_day=0, why=""):
    """Note the answer in play on the visit (the reply letter is told it)."""
    v = _load(conn, visit_id)
    if not v:
        return False
    last = {"by": by_cid, "answer": answer, "day": _today(conn),
            "from_day": int(v.get("arrive_day") or 0)}
    if arrive_day:
        last["arrive_day"] = int(arrive_day)
    if why:
        last["why"] = str(why)[:40]
        if why == "lord_refused" and v.get("lord"):
            last["lord"] = v["lord"]
    prev = v.get("last")
    if isinstance(prev, dict) and prev.get("by") and prev.get("by") != by_cid:
        last["prev_by"] = prev.get("by")
        last["prev_day"] = int(prev.get("arrive_day") or prev.get("from_day") or 0)
    v["last"] = last
    _write(conn, v)
    return True


def apply_npc_answer(conn, visit_id, decider=None, sync=False):
    """Decide and ENACT the NPC's answer: agreed, declined, or the visit moved
    to the day he names and the lord owes the next word. Returns the answer
    dict, or None (also while the answerer's model is being asked off the tick: the visit
    stays proposed and is answered again once the ruling is in). `decider`, `sync`: see
    npc_answer."""
    r = npc_answer(conn, visit_id, decider, sync=sync)
    if r is None:
        return None
    if r.get("held"):
        try:
            from db import ruler_mind
            import world_manager
            rnd = int((_load(conn, visit_id) or {}).get("round") or 0)
            ruler_mind.retry_when_ready(
                "visit_answer", f"{visit_id}|{rnd}",
                lambda: apply_npc_answer(world_manager.live_conn(conn), visit_id, decider),
                conn=conn, handler="visits.apply_npc_answer",
                args={"visit_id": visit_id, "decider": decider or ""})
        except Exception as exc:
            print(f"[visits] held answer not queued: {exc}")
        return None
    who = r["answerer"]
    rnd0 = int((_load(conn, visit_id) or {}).get("round") or 0)   # the round it was answered in
    record_last(conn, visit_id, who, r["answer"], r.get("arrive_day") or 0,
                r.get("why") or "")
    if r["answer"] == "yes":
        agree(conn, visit_id)
    elif r["answer"] == "no":
        decline(conn, visit_id)
    else:
        counter(conn, visit_id, r["arrive_day"], who)
    if not decider:
        note_answer(conn, visit_id, who, r["answer"], rnd0)
    return r


def note_answer(conn, visit_id, who, answer, rnd=0):
    """The soul who answered a visit's proposal keeps it in his decision ledger (ruler_mind: only
    when it touches the lord or a soul the lord knows). A regent's answer is kept by
    regency_rule.sweep_visits. Never raises."""
    try:
        from db import ruler_mind
        v = _load(conn, visit_id)
        if not v or not who:
            return
        other = v["host"] if who == v["guest"] else v["guest"]
        word = {"yes": "agreed to", "no": "declined", "another_time": "asked for another day for"}.get(
            answer, answer)
        ruler_mind.note(
            conn, who, "visit_answer",
            {"what": f"{word} a {v.get('purpose') or 'friendly'} visit", "with": _name(conn, other),
             "outcome": answer}, others=[other], ref=f"{visit_id}|{int(rnd)}")
    except Exception as exc:
        print(f"[visits] answer not kept: {exc}")


def on_letter(conn, letter, cid, now_min):
    """post_engine._made_known_to: the lord's letter carrying a visit proposal
    reached the NPC it was written to - he answers now (the reply letter is
    written later by the model, told the decision). Never raises."""
    try:
        vid = (letter or {}).get("visit_id")
        v = get(conn, vid) if vid else None
        if not v or v["state"] != "proposed":
            return None
        pid = player_id(conn)
        if proposer_cid(v) != pid or answerer_cid(v) != cid:
            return None          # an answer rides the matter's own door, not this one
        return apply_npc_answer(conn, vid)
    except Exception as exc:
        print(f"[visits] letter answer skipped: {exc}")
        return None


def on_reply(conn, orig, reply_lid):
    """post_engine.create_reply: a reply to a letter that spoke of a visit
    carries that visit (so reading it teaches the lord the answer), and an
    "another time" counter the lord now owes is held on THIS letter until he
    reads it."""
    try:
        vids = letter_visit_ids(orig)
        if not vids or not reply_lid:
            return
        from db import post_engine as pe
        reply = pe.load_letter(conn, reply_lid)
        if reply is None:
            return
        reply["visit_id"] = vids[0]
        pe.save_letter(conn, reply)
        pid = player_id(conn)
        v = get(conn, vids[0])
        if not v or v["state"] != "proposed" or answerer_cid(v) != pid:
            return
        mid = matter_id(v["id"])
        from db import bearer
        from db import matter_post
        bearer.hold(conn, mid, "letter", reply.get("sender_cid") or "", reply_lid)
        matter_post.stamp_letter(conn, reply_lid, [mid])
        v["letter"] = reply_lid
        _write(conn, v)
    except Exception as exc:
        print(f"[visits] reply not linked: {exc}")


def on_letter_read(conn, letter, pid, now_min):
    """The lord opened a letter from the other end of a visit: he knows the
    state it tells of (what mine() may show)."""
    try:
        if (letter or {}).get("sender_cid") == pid:
            return
        for vid in letter_visit_ids(letter):
            v = get(conn, vid)
            if not v or side_of(v, pid) == "":
                continue
            v["seen"] = v["state"]
            _write(conn, v)
    except Exception as exc:
        print(f"[visits] letter read not noted: {exc}")


def _name_for(conn, reader, cid):
    if cid == reader:
        return "you"
    pid = player_id(conn)
    return "the lord" if cid == pid else _name(conn, cid)


def answer_lines(conn, letter):
    """DATA lines for the reply (post_engine._reply_snapshot): the visit under
    discussion and what has been decided, from the reader's end. Facts only -
    the model writes the words."""
    out = []
    try:
        reader = (letter or {}).get("recipient_cid") or ""
        for vid in letter_visit_ids(letter):
            v = get(conn, vid)
            if not v:
                continue
            g, h = v.get("guest"), v.get("host")
            last = v.get("last") if isinstance(v.get("last"), dict) else {}
            shown = int(last.get("from_day") or v.get("arrive_day") or 0)
            out.append(f"Visit: {_name_for(conn, reader, g)} to ride to "
                       f"{_name_for(conn, reader, h)}'s keep, arriving {date_words(shown)}, "
                       f"staying {int(v.get('stay_days') or 0)} days, "
                       f"{PURPOSE_WHY.get(v.get('purpose'), 'to visit')}.")
            ans = last.get("answer")
            by = _name_for(conn, reader, last.get("by")) if last.get("by") else ""
            if ans == "yes":
                out.append(f"Decision: {by} agreed to the visit on {date_words(shown)}.")
            elif ans == "no":
                out.append(f"Decision: {by} declined the visit.")
                if last.get("why") == "lord_refused" and (last.get("lord") or v.get("lord")):
                    lord_name = _name_for(conn, reader, last.get("lord") or v.get("lord"))
                    out.append(f"The lord of the castle, {lord_name}, would not have "
                               f"{_name_for(conn, reader, g)} under his roof.")
            elif ans == "another_time":
                out.append(f"Decision: {by} could not do {date_words(shown)} "
                           f"and proposes {date_words(last.get('arrive_day'))} instead.")
            if last.get("prev_by"):
                out.append(f"Before that, {_name_for(conn, reader, last['prev_by'])} had "
                           f"asked for {date_words(last.get('prev_day'))}.")
            if v["state"] in ("lapsed", "cancelled", "broken"):
                out.append("The visit can no longer be arranged.")
    except Exception as exc:
        print(f"[visits] answer lines skipped: {exc}")
    return out


# ---------------------------------------------------------------------------
# what the lord may know (the calendar and the composer read this)
# ---------------------------------------------------------------------------

def mine(conn, pid):
    """The lord's live visits, FOGGED: a visit he proposed shows 'awaiting'
    until he has read the answer; a proposal made to him shows only once its
    letter is read (the bearer's hold released). [{id, role, cid, name, purpose,
    arrive_day, depart_day, stay_days, state, awaiting, proposer, round}]."""
    out = []
    try:
        from db import bearer
        held = bearer.held_ids(conn)
    except Exception:
        held = set()
    for v in live_for(conn, pid):
        role = side_of(v, pid)
        if not role:
            continue
        if v.get("unbidden") and role == "host":
            continue            # nobody told the lord: he sees him at his gate
        if v.get("unannounced") and role == "host" \
                and v["state"] in ("proposed", "agreed", "riding"):
            continue            # no word came ahead: the lord learns of him when he rides in
        other = v["host"] if role == "guest" else v["guest"]
        mine_ = proposer_cid(v) == pid
        state = v["state"]
        awaiting = ""
        if state == "proposed":
            if mine_:
                awaiting = "their_answer"
            elif matter_id(v["id"]) in held:
                continue                 # its letter is unread: he cannot know
            else:
                awaiting = "my_answer"
        elif mine_ and state == "agreed" and not v.get("seen"):
            state, awaiting = "proposed", "their_answer"   # the answer is not yet in his hands
        out.append({"id": v["id"], "role": role, "cid": other,
                    "name": _name(conn, other), "purpose": v.get("purpose"),
                    "arrive_day": int(v.get("arrive_day") or 0),
                    "depart_day": int(v.get("depart_day") or 0),
                    "stay_days": int(v.get("stay_days") or 0),
                    "state": state, "awaiting": awaiting,
                    "proposer": "me" if mine_ else "them",
                    "round": int(v.get("round") or 0)})
    return out


# ---------------------------------------------------------------------------
# the lord as a guest, and a proposal left to lapse
# ---------------------------------------------------------------------------

def _lord_in_host_fort(conn, v, pid):
    try:
        from db import word
        here = word.lord_place(conn, pid)
        if not here:
            return False
        return _guests()._normalize_fort(conn, here) == (v.get("host_fort") or "")
    except Exception as exc:
        print(f"[visits] lord place unread: {exc}")
        return False


def _lord_arrival_step(conn, v, today, pid):
    """An agreed visit with the LORD as guest: no train is built (he rides
    himself). He is 'staying' from the day pass that finds him in the host's
    fort within [arrive-1, arrive+2]; the host's reception is
    arrivals.on_player_arrival's, not ours. Past that he never came: lapsed,
    the host's regard falls and he remembers it."""
    arrive = int(v.get("arrive_day") or 0)
    stay = int(v.get("stay_days") or DEFAULT_STAY_DAYS)
    if today >= arrive - LORD_EARLY_DAYS and _lord_in_host_fort(conn, v, pid):
        actual = max(today, arrive)
        v["arrive_day"] = actual
        _write(conn, v, "staying")
        set_departure(conn, v["id"], actual + stay)
        try:
            facts_add(conn, v["id"], "arrived_day", today)
            # what the host's verdict reads of the lord's keeping of his word:
            # how far past (or before) the day he gave he came, and how the
            # host stood toward him when he came
            facts_add(conn, v["id"], "arrival_slip_days", today - arrive)
            facts_add(conn, v["id"], "host_regard_start", _opinion(conn, v["host"], pid))
            charge_due(conn, _load(conn, v["id"]) or v, today)
        except Exception as exc:
            print(f"[visits] arrival fact skipped: {exc}")
        return
    if today >= arrive + NOSHOW_GRACE_DAYS + 1:
        host = v["host"]
        _terminal(conn, v, "lapsed", "no_show")
        try:
            _bump_opinion(conn, host, pid, NOSHOW_REGARD)
            from db import idle_engine as ie
            ie._write_event_memory(
                conn, host,
                f"{_name(conn, host)} made ready{_at_place(conn, v)} to receive "
                f"{_name(conn, pid)} on {date_words(arrive)}. {_name(conn, pid)} did not come.",
                _now_abs(conn))
        except Exception as exc:
            print(f"[visits] no-show not recorded for {host}: {exc}")


def _hall_receives_if_lord_absent(conn, v, pid):
    """A guest of the lord's keep arrived while the lord was away from it or in
    a Span and so was never received (on_received is called only by
    arrivals.receive_visitor / delegate_visitor): the hall receiver receives
    him now, so the verdict does not charge the lord -2 for 'no one' and the
    ignored timer does not run against a lord who could not be there. A lord
    at home who simply ignores a guest is left to the existing snub."""
    try:
        if v.get("host") != pid or v.get("guest") == pid:
            return
        if "receiver" in facts_of(conn, v["id"]):
            return
        from db import arrivals
        if _lord_in_host_fort(conn, v, pid) and not arrivals.lord_span_open(conn):
            return
        arrivals.hall_receives_for_absent_lord(conn, pid, v["guest"], _now_abs(conn))
    except Exception as exc:
        print(f"[visits] hall reception for the absent lord skipped: {exc}")


def _lord_stay_step(conn, v, today, pid):
    """The lord is staying as a guest: leaving the host's fort before the
    day before his departure is 'left early', noted in the ledger and the stay
    ENDED there: the host's verdict of him is the server's (left_early counts
    against him), the visit is done, and the host's table stops being laid for
    a guest who is gone (otherwise the node stays 'staying': the NPC host keeps
    paying, the calendar still names him a guest, and the overlap window blocks
    every other visit). -> True when the visit ended (the day pass then leaves
    it alone)."""
    if today >= int(v.get("depart_day") or 0) - 1:
        return False
    if _lord_in_host_fort(conn, v, pid):
        return False
    if "left_early" not in facts_of(conn, v["id"]):
        facts_add(conn, v["id"], "left_early", today)
    # release settles the server verdict BEFORE the node goes terminal (which
    # drops the ledger); a lord has no lodging row, so no ride home is built.
    release(conn, v["id"], why="lord_left_early")
    return (_load(conn, v["id"]) or {}).get("state") not in ("staying", "leaving")


def _notice_read(conn, v):
    """Has the lord read the letter that told him of this proposal?"""
    lid = v.get("letter") or ""
    if not lid:
        return False
    try:
        from db import post_engine as pe
        l = pe.load_letter(conn, lid)
        return bool(l) and l.get("state") in ("read", "replied")
    except Exception:
        return False


def _lapse_proposed(conn, v, pid):
    """A proposal nobody answered by the day the road needed: lapsed. If the
    LORD owed the answer, read the letter and let it lie, the proposer thinks
    the less of him (-2). A letter he never opened - or one whose answer is
    riding - costs him nothing."""
    owed_by_lord = answerer_cid(v) == pid
    penalise = False
    if owed_by_lord and _notice_read(conn, v):
        try:
            from db import matter_post
            penalise = matter_id(v["id"]) not in matter_post.riding_ids(conn)
        except Exception:
            penalise = True
    _terminal(conn, v, "lapsed", "unanswered")
    if penalise:
        try:
            _bump_opinion(conn, proposer_cid(v), pid, LAPSE_REGARD)
        except Exception as exc:
            print(f"[visits] lapse regard skipped: {exc}")
    # a proposal letter the drafter has not yet written is no longer worth writing
    try:
        from db import post_engine as pe
        lid = v.get("letter") or ""
        l = pe.load_letter(conn, lid) if lid else None
        if l is not None and pe.unwritten(conn, l):
            pe.set_state(conn, l, "lost")
    except Exception as exc:
        print(f"[visits] unwritten proposal not withdrawn: {exc}")


# ---------------------------------------------------------------------------
# the realm writes to the lord
# ---------------------------------------------------------------------------

def _recent_between(conn, a, b, now_day, days=None):
    """Any visit (live or settled) between these two within the window
    (`days`, default PROPOSE_RECENT_DAYS)."""
    lo = (int(now_day) - (PROPOSE_RECENT_DAYS if days is None else int(days))) * 1440
    hi = (int(now_day) + 365) * 1440
    row = _one(conn, "MATCH (e:EventNode) WHERE e.type = 'visit' "
                     "AND ((e.subject_id = $a AND e.target_id = $b) "
                     "OR (e.subject_id = $b AND e.target_id = $a)) "
                     "AND e.abs_minute >= $lo AND e.abs_minute <= $hi "
                     "AND e.state <> 'cancelled' RETURN e.id ORDER BY e.id",
               {"a": a, "b": b, "lo": lo, "hi": hi})
    return row is not None


def _homage_due(conn, pid, vassal, now_day):
    """A vassal owes homage to a lord who succeeded or was crowned within the
    last 150 days and has not yet sworn fealty or proposed a homage visit."""
    try:
        since = (int(now_day) - 150) * 1440
        row = _one(conn, "MATCH (c:Character {id: $p})-[:INVOLVED_IN]->(d:Deed) "
                         "WHERE d.kind IN ['crowned', 'succession'] AND d.minute >= $s "
                         "RETURN d.minute ORDER BY d.minute DESC LIMIT 1", {"p": pid, "s": since})
        ev_row = _one(conn, "MATCH (e:EventNode) WHERE e.type IN ['swearing', 'coronation'] "
                            "AND e.subject_id = $p AND e.abs_minute >= $s "
                            "AND e.state <> 'cancelled' RETURN e.abs_minute ORDER BY e.abs_minute DESC LIMIT 1",
                      {"p": pid, "s": since})
        succ_min = max(int(row[0] or 0) if row else 0, int(ev_row[0] or 0) if ev_row else 0)
        if succ_min <= 0:
            return False
        sworn = _one(conn, "MATCH (v:Character {id: $v})-[r1:INVOLVED_IN]->(d:Deed {kind: 'oath_of_fealty'})"
                           "<-[r2:INVOLVED_IN]-(p:Character {id: $p}) "
                           "WHERE r1.role = 'actor' AND r2.role = 'lord' AND d.minute >= $s "
                           "RETURN d.id ORDER BY d.id LIMIT 1",
                     {"v": vassal, "p": pid, "s": max(since, succ_min - 1440)})
        if sworn is not None:
            return False
        row2 = _one(conn, "MATCH (e:EventNode) WHERE e.type = 'visit' "
                          "AND e.subject_id = $v AND e.target_id = $p "
                          "AND e.abs_minute >= $s AND e.state <> 'cancelled' "
                          "AND e.state <> 'declined' RETURN e.id ORDER BY e.id",
                    {"v": vassal, "p": pid, "s": since})
        return row2 is None
    except Exception:
        return False


def _vassals_of(conn, cid):
    rows = _rows(conn,
                 "MATCH (vt:TitleNode)-[:DE_FACTO_VASSAL_OF]->(mt:TitleNode)"
                 "<-[:HOLDS_TITLE]-(me:Character {id: $id}), "
                 "(vc:Character)-[:HOLDS_TITLE]->(vt) "
                 "WHERE coalesce(vc.is_dead, false) = false "
                 "RETURN DISTINCT vc.id ORDER BY vc.id", {"id": cid})
    return [r[0] for r in rows]


def _candidates(conn, pid, day):
    """[(weight, soul, purpose, proposer_side, reason_key, extra)] - the souls
    who might write to the lord this week, each for a reason the world holds.
    proposer_side 'guest' = the writer asks to come, 'host' = the writer asks
    the lord to come."""
    g = _guests()
    out = []
    home = host_fort_of(conn, pid)

    def lives_elsewhere(c):
        f = g._fort_of_char(conn, c)
        return bool(f) and g._normalize_fort(conn, f) != home

    def fit(c, minage=14):
        if c == pid or g._is_dead_or_missing(conn, c) or g._is_captive(conn, c):
            return False
        age = _age(conn, c)
        return age is not None and age >= minage and lives_elsewhere(c)

    my_kin = _kin(conn, pid)
    for k in sorted(k for k in my_kin if fit(k)):
        out.append((1.0, k, "kin", "guest", "kin_home", {}))
        out.append((0.3, k, "kin", "host", "kin_invite", {}))
    try:
        from db import lieges
        liege = lieges.liege_of(conn, pid)
    except Exception:
        liege = None
    if liege and fit(liege, 16):
        out.append((0.3, liege, "counsel", "guest", "liege_visits", {}))
    for vs in _vassals_of(conn, pid):
        if fit(vs, 16) and _homage_due(conn, pid, vs, day):
            out.append((1.5, vs, "homage", "guest", "homage", {}))
    for (f,) in _rows(conn, "MATCH (a:Character {id: $p})-[:IS_FRIEND]-(b:Character) "
                            "RETURN DISTINCT b.id ORDER BY b.id", {"p": pid}):
        if fit(f, 16) and _opinion(conn, f, pid) >= 40:
            out.append((0.5, f, "friendship", "guest", "friend", {}))
    mine_unwed = [k for k in sorted(my_kin) if _unwed_adult(conn, k)
                  and not g._is_captive(conn, k)]
    if mine_unwed:
        # A keyed sample of the world's nobles (not the first by id: a LIMIT
        # would always ask the same houses), tried in that order.
        nobles = _rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                             "AND coalesce(c.is_noble, false) = true AND c.id <> $p "
                             "RETURN c.id, c.gender ORDER BY c.id", {"p": pid})
        nobles.sort(key=lambda r: (_h01(f"visit_suit|{day // 7}|{r[0]}"), r[0]))
        for (c, gender) in nobles[:40]:
            if c in my_kin or not fit(c, 16) or not _unwed_adult(conn, c):
                continue
            if _opinion(conn, c, pid) < 5:
                continue
            for k in mine_unwed:
                kg = _one(conn, "MATCH (x:Character {id: $k}) RETURN x.gender", {"k": k})
                if kg and str(kg[0] or "")[:1].upper() != str(gender or "")[:1].upper():
                    out.append((0.4, c, "courtship", "guest", "suitor", {"kin": k}))
                    break
    return out


def _reason_fact(conn, reason, purpose, extra):
    """The reason the writer has, as a plain fact for the drafter (data only)."""
    return {
        "kin_home": "The writer is kin of the lord and wishes to come home for a time.",
        "kin_invite": "The writer is kin of the lord and asks him to come and stay under their roof.",
        "liege_visits": "The writer is the lord's liege and wishes to see his vassal's hall and take counsel.",
        "homage": "The writer is the lord's vassal and wishes to come and do homage to him.",
        "friend": "The writer is a friend of the lord and wishes to see him.",
        "suitor": ("The writer's house wishes to court "
                   f"{_name(conn, extra.get('kin'))}, the lord's unwed kin."),
    }.get(reason, f"The writer proposes a visit for {purpose}.")


def npc_propose_to_lord(conn, day_ord, force=False, only=None):
    """At most ONE proposal a week reaches the lord, for a reason the world
    holds (kin living elsewhere, a liege, a vassal's homage after a crowning, a
    friend, a suitor's house). It is a visit 'proposed' by the writer's end and
    a REAL letter to the lord whose words the model writes (a draft: with no
    model it waits, with SOVEREIGN_NO_LLM the plain marker stands). The matter
    it carries is HELD out of his docket until he reads the letter. Returns the
    visit id or None. `force`/`only` are the probe's: skip the week's die,
    restrict the cast."""
    from db import noble_travel
    g = _guests()
    g._ensure_noble_travel(conn)
    day = int(day_ord)
    week = day // 7
    st = noble_travel._load_state()
    if int(st.get("propose_week") or 0) >= week:
        return None
    st["propose_week"] = week
    noble_travel._save_state(st)
    pid = player_id(conn)
    if not pid:
        return None
    if not force and _h01(f"visit_week|{week}") >= PROPOSE_P_WEEK:
        return None
    cands = _candidates(conn, pid, day)
    if only is not None:
        keep = set(only)
        cands = [c for c in cands if c[1] in keep]
    scored = sorted(
        ((w * (0.2 + _h01(f"visit_who|{week}|{c}|{purpose}|{side}")), c, purpose, side,
          reason, extra)
         for (w, c, purpose, side, reason, extra) in cands),
        key=lambda t: (-t[0], t[1], t[2], t[3]))
    for _score, c, purpose, side, reason, extra in scored:
        if _recent_between(conn, c, pid, day):
            continue
        guest, host = (c, pid) if side == "guest" else (pid, c)
        h = _h01(f"visit_when|{week}|{c}")
        stay = 3 + int(h * 5)
        hf = host_fort_of(conn, host)
        rd = _road(conn, guest, hf) if hf else 0
        arrive = day + letter_days(conn, c, pid) + rd + 4 + int(h * 10)
        ok, _why = verdict(conn, guest, host, arrive, purpose, stay)
        if not ok:
            continue
        vid = create(conn, guest, host, purpose, arrive, stay, side)
        facts = []
        if VISIT_PROPOSAL_BRIEF:
            facts.append(VISIT_PROPOSAL_BRIEF)
        if side == "guest":
            facts.append(f"The writer proposes to come to the lord's keep, arriving "
                         f"on {date_words(arrive)} and staying {stay} days.")
        else:
            facts.append(f"The writer asks the lord to come to their keep, arriving "
                         f"on {date_words(arrive)} and staying {stay} days.")
        facts.append(_reason_fact(conn, reason, purpose, extra))
        try:
            from db import bearer
            from db import matter_post
            lid = bearer._letter_to_lord(conn, c, pid, "visit_proposal", facts)
            if not lid:
                _terminal(conn, get(conn, vid), "cancelled", "no_letter")
                continue
            bearer.hold(conn, matter_id(vid), "letter", c, lid)
            matter_post.stamp_letter(conn, lid, [matter_id(vid)])
            v = get(conn, vid)
            v["letter"] = lid
            _write(conn, v)
        except Exception as exc:
            print(f"[visits] proposal letter not sent: {exc}")
            try:
                _terminal(conn, get(conn, vid), "cancelled", "no_letter")
            except Exception:
                pass
            continue
        print(f"[visits] {_name(conn, c)} proposes a {purpose} visit ({side}): {vid}")
        _keep(conn, c, "visit_proposed",
              {"to": "the lord", "purpose": purpose, "to_come_as": side,
               "arriving": date_words(arrive), "because": str(reason or "")},
              others=[pid])
        return vid
    return None


# ===========================================================================
# PHASE 4 - the stay: reception, the table, the asks, the farewell, the gate
# ===========================================================================
#
# Everything a soul SAYS in this section comes from a model call whose system
# prompt is one of the constants below, written by the orchestrator. EMPTY (or
# no model, or SOVEREIGN_NO_LLM) means the SERVER decides, by rule and keyed
# dice, and no line is spoken: the UI shows only the outcome. Nothing here
# writes a sentence a soul says.

# PROMPTS (Opus, 11-05). No example lines (law: the model parrots them).
STAY_ANSWER_SYS = (
    "You are a guest staying at a lord's keep in the year 1066, and the lord has just asked "
    "you to change the length of your stay. The user message is JSON: the ask (kind 'extend' "
    "to stay longer, 'shorten' to leave sooner, by how many days, and any reason he gave), who "
    "you are (name, traits, rank), who your host is, why you came, the days of your stay so "
    "far, how you and he regard each other, your duties at home, the true state of the world "
    "around this keep, whether the reason he gave is true ('reason_is_true': true, false, or "
    "null when it cannot be known), and the ledger of how you have been kept here.\n"
    "Decide as this guest would. It is your host who asks; answer as a guest answers a host's "
    "wish. To be asked to stay longer may be an honour or a burden: weigh your duties at home, "
    "how you have been treated, and your regard for him. A guest whose own lands are at war, or "
    "whose wife is near her time, is needed at home and does not linger unless something here "
    "outweighs it, and says so. To be "
    "asked to leave sooner may be a kindness, a necessity or an insult: a true and grave "
    "reason is understood; a false one, if you can see through it, wounds more than plain "
    "words would have. You may accept or refuse an extension; a host's wish that you leave "
    "sooner you may accept with grace or with resentment, but 'accept' says whether you go "
    "along with it.\n"
    "Reply STRICT JSON: {\"accept\": true|false, \"regard_delta\": <whole number from -10 to "
    "10, how his ASKING moves your regard for him: a courteous wish you must decline need not "
    "lower it>, \"line\": \"<what you say to him in answer, in "
    "your own voice, first person, one to three sentences, period speech, no stage "
    "directions>\"}. Name no day, event or person that the message does not hold."
)
FAREWELL_VERDICT_SYS = (
    "You are a guest at the end of a stay at a lord's keep in the year 1066, about to ride "
    "home. The user message is JSON: why you came, who you are (name, traits, rank), who your "
    "host is, how you regarded each other, how many days you were kept, the stay you were "
    "promised, and the ledger of the stay: who received you and when, how often and how long "
    "the lord gave you his company, feasts held while you were there, gifts, slights, days "
    "his table or larder ran short, changes to the length of your stay and how they went, "
    "and your earlier verdicts on visits here.\n"
    "Judge the visit as this guest would, by your own nature and by what you came for: a "
    "proud guest weighs honour and precedence, a warm one company, a grasping one gifts and "
    "table, and a guest who came for a purpose weighs whether it was served. Judge only from "
    "what the ledger holds; what it does not record did not happen. When the ledger says you "
    "came unannounced, your host had no warning of you: a thin table or a late welcome is "
    "forgiven more readily than it would be from a host who knew you were coming.\n"
    "Reply STRICT JSON: {\"verdict\": \"delighted\"|\"content\"|\"indifferent\"|"
    "\"disappointed\"|\"insulted\", \"gist\": \"<one sentence in your own first person: what "
    "you will remember of this visit and how you feel about it>\"}."
)
# The HOST judges the LORD'S visit (the lord a guest at an NPC's keep): the
# instruction for the host's model, written by the orchestrator. The user
# message is DATA (host_verdict_snapshot): the visit's purpose, who the lord
# and the host are (the host's traits and rank), how each regards the other,
# and the ledger of the stay (days kept against days promised, the lord's
# audiences with the host and their minutes, gifts he gave and their sum,
# feasts held in the keep meanwhile, whether and how early he left, days late
# or early to arrive, slights by him, the host's regard of him when he came
# and now). Reply STRICT JSON {verdict: one of VERDICTS, gist: one sentence,
# the host's own first person}. Empty = the server verdict (verdict_server).
HOST_VERDICT_SYS = (
    "You are a lord or lady in the year 1066 whose guest, another lord, has just left your keep. "
    "The user message is JSON: why he came, who he is, who you are (name, traits, rank), how you "
    "and he regarded each other, and the ledger of his stay: the days he stayed against the days "
    "agreed, how often and how long he sat with you, gifts he gave you and their worth, feasts "
    "you held while he was here, whether he arrived late or early, whether he left before his "
    "time, any slight he gave, and your regard of him when he came and now.\n"
    "Judge the visit as this host would, by your own nature: a proud host weighs the honour he "
    "was paid and the respect shown his house, a warm one the company, a grasping one the "
    "gifts against what his table cost, and a host who received him for a purpose weighs "
    "whether it was served. A guest who rode in late, left early, kept to himself or gave a "
    "slight has been less of a guest; one who honoured the table and the agreed days has done "
    "what a guest should. Judge only from what the ledger holds; what it does not record did "
    "not happen.\n"
    "Reply STRICT JSON: {\"verdict\": \"delighted\"|\"content\"|\"indifferent\"|"
    "\"disappointed\"|\"insulted\", \"gist\": \"<one sentence in your own first person: what "
    "you will remember of his visit and how you feel about it>\"}."
)
COME_ANYWAY_SYS = (
    "You asked leave to visit a lord's keep in the year 1066, and he has refused you. The user "
    "message is JSON: your traits, how you and he regard each other, why you wished to come, "
    "his words of refusal if any reached you, your rank and his, and how many days' ride it is.\n"
    "Decide whether you ride to his gate anyway. Almost everyone accepts a lord's refusal of "
    "his own roof: to come unbidden is a presumption that may be taken as an insult, and he "
    "may bar his gate to you before his people. Only a soul whose nature, need or standing "
    "drives them past that would come: great pride, a grievance that will not wait, a purpose "
    "that cannot bear delay, or a rank so far above his that his refusal hardly binds.\n"
    "Reply STRICT JSON: {\"come\": true|false, \"reasoning\": \"<one sentence, in your own "
    "first person>\"}."
)
# The two menu lines the idle model is shown when a guest of the lord's keep
# may ask him something (idle_render). Empty = the intents are never shown,
# so no model ever chooses them (the faith_spread.PROSELYTISE_CHOICE_TEXT
# pattern). Format keys: listener_name, days_left, hosted_days.
ASK_STAY_CHOICE_TEXT = (
    "- ask_to_stay_longer: seek out {listener_name} and ask leave to stay on at his keep beyond "
    "the {days_left} days left of your visit. Name {listener_name} as your target. The answer is "
    "his; asking too much of a host's table can wear his welcome thin. Answers a guest who is "
    "glad of this house, or who has not yet got what they came for.")
ASK_LEAVE_CHOICE_TEXT = (
    "- ask_leave_early: seek out {listener_name} and ask leave to go home before your visit's "
    "{days_left} remaining days are out. Name {listener_name} as your target. The answer is his; "
    "a guest who leaves early may be understood or may give offence. Answers a guest called home "
    "by duty, or one who is ill at ease or ill used in this house.")

# --- the table (D3, R11): per head per day, scaled by the guest's tier -------
HEAD_COIN = {0: 1, 1: 3, 2: 5, 3: 9, 4: 15, 5: 24}        # pence a head a day (0 = a commoner's board)
HEAD_PD = {0: 0.8, 1: 1.0, 2: 1.2, 3: 1.6, 4: 2.2, 5: 3.0}  # food person-days a head a day
GUARD_SHARE = 0.5            # a guard eats at the lower table
MAX_CATCHUP_DAYS = 30        # days of table charged in one catch-up (a Span's fortnight)
GATE_WAIT_DAYS = 2           # days an unbidden party waits at the gate unanswered

# --- the regard a verdict moves (guest toward host; the host feels half) -----
VERDICT_REGARD = {"delighted": 6, "content": 3, "indifferent": 0,
                  "disappointed": -4, "insulted": -8}
VERDICTS = tuple(VERDICT_REGARD)
MIN_DAYS_FOR_GOOD = 2        # positive regard needs this many full days hosted
REPEAT_WINDOW_DAYS = 30      # a repeat guest inside this gives half the good
FAREWELL_FROM_MIN = 9 * 60   # the guest seeks the lord from this hour of his leaving day
FAREWELL_RETRY_MIN = 30
RIDE_INVITE_CHANCE = 45      # per 100: a departing guest offers the lord his company home (noble_travel.INVITE_CHANCE)
UNBIDDEN_BAR_REGARD = -10
GATE_UNANSWERED_REGARD = -3
ASK_STAY_DAYS = (1, 3)       # how many days longer a guest asks for
STAY_REASONS = ("war", "plague", "famine", "death", "duty", "none")
_REASON_FACT = {"war": "war", "plague": "plague", "famine": "famine", "death": "household_death"}

_TRY = {}                    # visit id -> the minute of its next farewell approach
_STAY_IDX = {"conn": None, "at": -10**9, "by_guest": {}}


# ---------------------------------------------------------------------------
# the ledger, a few more verbs
# ---------------------------------------------------------------------------

def facts_push(conn, visit_id, key, item, cap=12):
    """Append one item to a list in the stay's ledger (capped: the ledger is
    one small JSON per visit, in its own column)."""
    d = _facts_load(conn)
    rec = d.setdefault(visit_id, {})
    lst = rec.get(str(key))
    if not isinstance(lst, list):
        lst = []
    lst.append(item)
    rec[str(key)] = lst[-cap:]
    _facts_save(conn, d)


def facts_inc(conn, visit_id, key, by=1):
    d = _facts_load(conn)
    rec = d.setdefault(visit_id, {})
    rec[str(key)] = int(rec.get(str(key)) or 0) + int(by)
    _facts_save(conn, d)
    return rec[str(key)]


def _model_ok():
    """A live model to ask, or None (no client, SOVEREIGN_NO_LLM)."""
    try:
        from db import post_engine
        return post_engine.model_client()
    except Exception:
        return None


def _call_model(system, payload, max_tokens=300, timeout=30.0):
    """One short JSON decision from the guest's model: the parsed dict, or None
    (an empty prompt constant, no model, any failure) - the caller then keeps
    its SERVER fallback. The probe replaces this function; never a live model
    in a probe."""
    if not (system or "").strip():
        return None
    client = _model_ok()
    if client is None:
        return None
    try:
        from llm_util import chat_json
        return chat_json(client, system, json.dumps(payload, ensure_ascii=False),
                         temperature=0.4, max_tokens=max_tokens, timeout=timeout)
    except Exception as exc:
        print(f"[visits] model call failed: {exc}")
        return None


def _clamp(n, lo, hi):
    return max(lo, min(hi, int(n)))


def _live_visit_at(conn, guest, host, states=("staying", "leaving")):
    """The live visit where `guest` stays with `host`, or None."""
    for v in live_for(conn, guest):
        if v.get("guest") == guest and v.get("host") == host and v["state"] in states:
            return v
    return None


# ---------------------------------------------------------------------------
# reception -> idle turns, and the slights already counted elsewhere
# ---------------------------------------------------------------------------

def on_received(conn, pid, guest, receiver, now_min):
    """arrivals.receive_visitor / delegate_visitor: the guest has been
    received - by the lord in person (`receiver` 'lord') or left to the steward
    ('steward'). Received by the lord, the pair has SPOKEN: the conversation
    edge a short parley writes (familiarity.note_talk), which is the only door
    idle_engine.priority_queue admits (HAS_MET alone never takes a turn). A
    guest left to the steward gets no edge with the lord. Never raises."""
    try:
        v = _live_visit_at(conn, guest, pid)
        if v is None:
            return None
        if receiver == "lord":
            from db import familiarity
            familiarity.note_talk(conn, guest, pid, 1, 1, int(now_min))
        facts_add(conn, v["id"], "received_at", int(now_min))
        facts_add(conn, v["id"], "receiver", "lord" if receiver == "lord" else "steward")
        return v["id"]
    except Exception as exc:
        print(f"[visits] reception not recorded for {guest}: {exc}")
        return None


def on_slight(conn, guest, host, kind, delta, now_min):
    """A slight arrivals already costs (ignored in the hall -5, left to the
    steward -2, left unreceived -5): recorded in the stay's ledger as well, so
    the verdict sees it. Never raises."""
    try:
        v = _live_visit_at(conn, guest, host)
        if v is None:
            return
        facts_push(conn, v["id"], "slights", [int(now_min) // 1440, str(kind), int(delta)])
    except Exception as exc:
        print(f"[visits] slight not recorded: {exc}")


def on_parley_closed(conn, pid, part_ids, talk_min, now_min):
    """main.fire_reckoning: a parley the lord held has closed. Each live guest
    of his in it gets an audience in the ledger. Returns the ids of visits whose
    guest is 'leaving' and was in the talk (the farewell: the caller settles
    them). Never raises."""
    out = []
    try:
        live = live_cids(conn)       # one scan, not one per soul: every parley close asks
        for cid in sorted(part_ids or ()):
            if not cid or cid == pid or cid not in live:
                continue
            v = _live_visit_at(conn, cid, pid)
            if v is None:
                # the lord a GUEST at this soul's keep: his talk with the host
                # is an audience in the ledger the host's verdict reads
                hv = _live_visit_at(conn, pid, cid, states=("staying",))
                if hv is not None:
                    d = _facts_load(conn)
                    rec = d.setdefault(hv["id"], {})
                    rec["audiences"] = int(rec.get("audiences") or 0) + 1
                    rec["audience_min"] = int(rec.get("audience_min") or 0) + max(0, int(talk_min or 0))
                    _facts_save(conn, d)
                continue
            f = facts_of(conn, v["id"])
            d = _facts_load(conn)
            rec = d.setdefault(v["id"], {})
            rec["audiences"] = int(rec.get("audiences") or 0) + 1
            rec["audience_min"] = int(rec.get("audience_min") or 0) + max(0, int(talk_min or 0))
            _facts_save(conn, d)
            if v["state"] == "leaving" and not f.get("verdict_done"):
                out.append(v["id"])
    except Exception as exc:
        print(f"[visits] audience not recorded: {exc}")
    return out


def on_feast(conn, host, fort_id, day, tier, occasion):
    """feasts.hold: a feast was held. Every visit staying at that fort has it
    in its ledger. Never raises."""
    try:
        fort = _guests()._normalize_fort(conn, fort_id) if fort_id else ""
        for v in _all_live(conn):
            if v["state"] not in ("staying", "leaving") or v.get("gate"):
                continue
            if v.get("host") != host and not (fort and v.get("host_fort") == fort):
                continue
            facts_push(conn, v["id"], "feasts", [int(day), str(tier), str(occasion)])
    except Exception as exc:
        print(f"[visits] feast not recorded: {exc}")


def on_gift(conn, giver, receiver, pence, item_name=""):
    """supports.note_gift: a gift passed. If the receiver is a live guest of the
    giver's, it is in the ledger. Never raises."""
    try:
        v = _live_visit_at(conn, receiver, giver)
        if v is None:
            # the lord a GUEST who gave to his host: the host's verdict reads it
            hv = _live_visit_at(conn, giver, receiver, states=("staying",))
            if hv is not None and hv.get("guest") == player_id(conn):
                facts_push(conn, hv["id"], "gifts_by_guest",
                           [_today(conn), int(pence or 0), str(item_name or "")[:40]])
            return
        facts_push(conn, v["id"], "gifts", [_today(conn), int(pence or 0),
                                            str(item_name or "")[:40]])
    except Exception as exc:
        print(f"[visits] gift not recorded: {exc}")


def on_guest_slight(conn, guest, host, kind, now_min):
    """The lord, a guest at an NPC's keep, slighted or struck his HOST (a slap,
    an assault: crime_actions): noted in the stay's ledger for the host's
    verdict. Never raises."""
    try:
        if guest != player_id(conn):
            return
        v = _live_visit_at(conn, guest, host, states=("staying",))
        if v is None:
            return
        facts_push(conn, v["id"], "slights_by_guest", [int(now_min) // 1440, str(kind)])
    except Exception as exc:
        print(f"[visits] guest slight not recorded: {exc}")


# ---------------------------------------------------------------------------
# the table: what a stay costs the host, per head per day
# ---------------------------------------------------------------------------

def _tier_of(cid):
    try:
        from db import noble_travel
        return int(noble_travel._tier_of(cid))
    except Exception:
        return 2


def _party_of(conn, v, party_v=None):
    """(tier, heads, guards) of the guest's train at the table. A riding
    party's row is not yet saved when the first day is charged: the arriving
    journey's own visit dict is passed in."""
    row = party_v
    if not isinstance(row, dict):
        try:
            from db import noble_travel
            row = noble_travel._visit_row_of(v["id"])
        except Exception:
            row = None
    row = row or {}
    tier = row.get("tier")
    tier = int(tier) if tier is not None else _tier_of(v.get("guest"))   # 0 is a commoner's, not 'missing'
    heads = 1 + len([c for c in (row.get("companions") or []) if c])
    guards = len([c for c in (row.get("guards") or []) if c])
    return max(0, min(5, tier)), heads, guards


def day_cost(tier, heads, guards):
    """{coin, pd} one day's table costs (pence, food person-days)."""
    weight = float(heads) + GUARD_SHARE * float(guards)
    tier = max(0, min(5, int(tier)))
    return {"coin": int(round(HEAD_COIN[tier] * weight)),
            "pd": int(math.ceil(HEAD_PD[tier] * weight))}


class _Hosting:
    """One econ load for a whole pass of charges (the state is big)."""

    def __init__(self, conn):
        from db import econ
        self.conn = conn
        self.econ = econ
        self.st = econ.load(conn)
        self.dirty = False
        self.houses = {}

    def house(self, host):
        h = self.houses.get(host)
        if h is None:
            from db import feasts
            h = feasts.house_of(self.conn, host)
            self.houses[host] = h
        return h

    def save(self):
        if self.dirty:
            self.econ.save(self.conn, self.st)
            self.dirty = False


# The day pass's shared tables (see daily_step): `on` while a pass runs, the one
# _Hosting it built, and the thread running it (an arrival on another thread
# keeps its own load and save).
_PASS = {"on": False, "hosting": None, "thread": None}


def _pass_hosting(conn):
    """The running day pass's _Hosting (built on first need), or None outside a
    pass / on another thread - the caller then loads and saves its own."""
    if not _PASS.get("on") or _PASS.get("thread") != threading.get_ident():
        return None
    if _PASS.get("hosting") is None:
        _PASS["hosting"] = _Hosting(conn)
    return _PASS["hosting"]


def payer_of(conn, v):
    """Whose house sets the table: the host's own, or - when the host lives in
    another lord's castle - the castle lord's (it is his roof and his larder). A
    lord who has since died or lost the castle is not charged: the host is."""
    lord = v.get("lord")
    if lord and lord != v.get("host"):
        try:
            if not _guests()._is_dead_or_missing(conn, lord):
                return lord
        except Exception:
            pass
    return v["host"]


def _charge_day(conn, hosting, v, day, tier, heads, guards):
    """One day's table, through the feast mechanic's own functions: coin out of
    the host's chest to his county's folk, food out of the seat county's store.
    -> {coin, pd, paid, drawn, short}. No new money store."""
    from db import feasts
    from db import purse as purse_mod
    cost = day_cost(tier, heads, guards)
    h = hosting.house(payer_of(conn, v))
    seat = feasts.seat_county(h, hosting.st)
    pay_cty = feasts.pay_county(conn, h, seat, hosting.st)
    # With no county to be found nobody is paid and the coin stays in his chest
    # (feasts.hold's rule): pay_out to None would burn it off the map.
    paid = feasts.pay_out(
        conn, h, cost["coin"], "a guest's table", f"hosting|{v['id']}|{int(day)}",
        int(day), partial=True,
        to=(purse_mod.FOLK, pay_cty), econ_st=hosting.st) if pay_cty else 0
    if paid > 0:
        hosting.dirty = True
    if seat:
        drawn = int(feasts._draw_food(hosting.st, seat, cost["pd"]))
        if drawn > 0:
            hosting.dirty = True
    else:
        drawn = cost["pd"]      # no county store the economy keeps: the household's own board feeds him
    return {"coin": cost["coin"], "pd": cost["pd"], "paid": int(paid), "drawn": drawn,
            "short": bool((pay_cty and paid < cost["coin"]) or drawn < cost["pd"])}


def charge_due(conn, v, upto_day, hosting=None, party_v=None):
    """Charge every day of the table not yet charged, up to `upto_day`
    (arrival day first - there is no free day by sending a guest home before
    dawn - then each night to the day before departure). Replay-safe: the
    ledger's `paid_through` is the cursor and every coin move carries a keyed
    id. A day the host cannot meet goes in the ledger as a shortfall. -> the
    number of days charged."""
    if conn is None or v.get("gate"):
        return 0
    vid = v["id"]
    f = facts_of(conn, vid)
    arrived = int(f.get("arrived_day") or v.get("arrive_day") or 0)
    if not arrived:
        return 0
    pt = int(f.get("paid_through") or 0)
    first = max(pt + 1, arrived)
    last = min(int(upto_day), int(v.get("depart_day") or 0) - 1)
    if pt < arrived:
        last = max(last, arrived)
    last = min(last, first + MAX_CATCHUP_DAYS - 1)
    if last < first:
        return 0
    if hosting is None:
        hosting = _pass_hosting(conn)       # inside the day pass: its one load
    own = hosting is None
    try:
        if own:
            hosting = _Hosting(conn)
        tier, heads, guards = _party_of(conn, v, party_v)
        coin = pd = short = 0
        for day in range(first, last + 1):
            r = _charge_day(conn, hosting, v, day, tier, heads, guards)
            coin += r["paid"]
            pd += r["drawn"]
            short += 1 if r["short"] else 0
        if own:
            hosting.save()
    except Exception as exc:
        print(f"[visits] table not charged for {vid}: {exc}")
        return 0
    d = _facts_load(conn)
    rec = d.setdefault(vid, {})
    rec["paid_through"] = last
    rec["hosted_coin"] = int(rec.get("hosted_coin") or 0) + coin
    rec["hosted_pd"] = int(rec.get("hosted_pd") or 0) + pd
    if short:
        rec["shortfall_days"] = int(rec.get("shortfall_days") or 0) + short
    _facts_save(conn, d)
    return last - first + 1


def expected_cost(conn, guest, host, stay_days):
    """What a stay by `guest` at `host`'s table would cost and whether the
    larder and the purse can bear it - nothing is touched. The composer warns
    from this. {per_day{coin,pd}, days, total{coin,pd}, heads, guards, tier,
    larder_pd, purse, can_bear, warn: ''|'larder'|'purse'|'both'}."""
    from db import econ
    from db import econ_catalog as ec
    from db import feasts
    from db.noble_travel import NPC_RETINUE
    tier = max(0, min(5, _tier_of(guest)))
    if tier == 0:
        heads, guards = 1, 0               # a commoner rides alone (his household is not counted)
    else:
        guards_n, knights_n, comps_n = NPC_RETINUE.get(max(2, min(5, tier)), (3, 0, 1))
        heads, guards = 1 + knights_n + comps_n, guards_n
    per = day_cost(tier, heads, guards)
    days = max(1, int(stay_days))
    total = {"coin": per["coin"] * days, "pd": per["pd"] * days}
    h = feasts.house_of(conn, castle_lord(conn, host) or host)
    st = econ.load(conn)
    seat = feasts.seat_county(h, st)
    larder = int(ec.food_pd(econ.county(st, seat)["stock"])) if seat else 0
    purse = int(feasts.chest_of(conn, h))
    no_larder = bool(seat) and larder < total["pd"]
    no_purse = purse < total["coin"]
    warn = "both" if (no_larder and no_purse) else ("larder" if no_larder else
                                                    ("purse" if no_purse else ""))
    return {"per_day": per, "days": days, "total": total, "heads": heads,
            "guards": guards, "tier": tier, "larder_pd": larder, "purse": purse,
            "can_bear": not warn, "warn": warn}


# ---------------------------------------------------------------------------
# what the guest knows when he is asked (stay_answer's data)
# ---------------------------------------------------------------------------

def _at_any_war(conn, cid):
    try:
        from db import war_engine
        wars = war_engine.active_wars(conn)
        if not wars:
            return False
        ctx = war_engine.WarContext(conn, _today(conn))
        mine_ = _guests()._allegiance_cids(conn, cid)
        for w in wars:
            tops = list(war_engine.side_tops(w, "attacker")) + list(war_engine.side_tops(w, "defender"))
            if any(ctx.char_in_realm(c, t) for c in mine_ for t in tops):
                return True
    except Exception as exc:
        print(f"[visits] war facts skipped: {exc}")
    return False


def _hungry_county(conn, cid):
    try:
        from db import econ
        from db import econ_catalog as ec
        from db import feasts
        h = feasts.house_of(conn, cid)
        st = econ.load(conn)
        seat = feasts.seat_county(h, st)
        return bool(seat) and econ.band_of(st, seat) in (ec.BAND_DEARTH, ec.BAND_FAMINE)
    except Exception:
        return False


def _plague_at(conn, fort_id):
    try:
        from db import feasts
        sick = 0
        for c in feasts.fort_souls(conn, fort_id)[:60]:
            row = _one(conn, "MATCH (x:Character {id: $c}) RETURN x.physical_traits, "
                             "x.visible_traits", {"c": c})
            tr = [str(t) for t in ((row[0] or []) + (row[1] or []))] if row else []
            if "Ill" in tr or "Feverish" in tr:
                sick += 1
        return sick >= 3
    except Exception:
        return False


def _household_death(conn, cid):
    """A close kin of `cid` died within the last ten days."""
    try:
        lo = (_today(conn) - 10) * 1440
        for k in sorted(_kin(conn, cid)):
            row = _one(conn, "MATCH (c:Character {id: $k})-[:INVOLVED_IN]->(d:Deed) "
                             "WHERE d.kind STARTS WITH 'death' AND d.minute >= $lo "
                             "RETURN d.id ORDER BY d.id", {"k": k, "lo": lo})
            if row:
                return True
    except Exception:
        pass
    return False


def world_facts(conn, host):
    """The true state of the host's world, from the server: what a guest
    would know of it, and what catches a false excuse."""
    hf = host_fort_of(conn, host)
    return {"war": _at_any_war(conn, host), "plague": _plague_at(conn, hf),
            "famine": _hungry_county(conn, host),
            "household_death": _household_death(conn, host)}


def reason_is_true(reason, wf):
    """True / False / None (the excuse cannot be checked: duty, none)."""
    key = _REASON_FACT.get(str(reason or ""))
    if key is None:
        return None
    return bool(wf.get(key))


def _home_duties(conn, guest):
    """What calls the guest home: his war, a wife near term, his seat's open
    business. Server facts only."""
    out = {"at_war": _at_any_war(conn, guest), "wife_near_term": False}
    try:
        from db import lifecycle_engine
        today = _today(conn)
        for (w,) in _rows(conn, "MATCH (a:Character {id: $c})-[:MARRIED_TO]-(w:Character) "
                                "RETURN w.id ORDER BY w.id", {"c": guest}):
            p = lifecycle_engine.pregnancy_of(conn, w)
            if p and p.get("due") and (p["due"].toordinal() - today) <= 40:
                out["wife_near_term"] = True
    except Exception:
        pass
    return out


def _traits_of(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.visible_traits, c.hidden_traits",
               {"c": cid})
    vis = [str(t) for t in (row[0] or [])] if row else []
    hid = [str(t) for t in (row[1] or [])] if row else []
    return vis, hid


def _ledger_view(conn, v):
    """The stay's ledger for a prompt: days instead of ordinals, small."""
    f = facts_of(conn, v["id"])
    arrived = int(f.get("arrived_day") or v.get("arrive_day") or 0)
    today = _today(conn)
    return {
        "days_so_far": max(0, today - arrived),
        "received_by": f.get("receiver") or "no one",
        "audiences": int(f.get("audiences") or 0),
        "audience_minutes": int(f.get("audience_min") or 0),
        "feasts": [{"tier": x[1], "occasion": x[2]} for x in (f.get("feasts") or [])],
        "gifts": len(f.get("gifts") or []),
        "slights": [{"kind": x[1], "regard": x[2]} for x in (f.get("slights") or [])],
        "shortfall_days": int(f.get("shortfall_days") or 0),
        "extends": [{"days": x[1], "accepted": bool(x[2])} for x in (f.get("extends") or [])],
        "shortens": [{"days": x[1], "reason": x[2], "reason_true": x[3], "accepted": bool(x[4])}
                     for x in (f.get("shortens") or [])],
        "left_early": bool(f.get("left_early")),
        "unannounced": bool(v.get("unannounced") or f.get("unannounced")),
    }


def _stay_payload(conn, v, ask, wf):
    guest, host = v["guest"], v["host"]
    vis, _hid = _traits_of(conn, guest)
    today = _today(conn)
    return {
        "ask": {"kind": ask.get("kind"), "days": int(ask.get("days") or 0),
                "reason_given": ask.get("reason") or "none", "by": ask.get("by") or "lord"},
        "guest": {"name": _name(conn, guest), "traits": vis, "tier": _tier_of(guest)},
        "host": {"name": _name(conn, host), "tier": _tier_of(host)},
        "purpose": v.get("purpose"),
        "stay": {"arrive_day": int(v.get("arrive_day") or 0),
                 "depart_day": int(v.get("depart_day") or 0), "today": today,
                 "days_left": max(0, int(v.get("depart_day") or 0) - today)},
        "regard": {"guest_of_host": _opinion(conn, guest, host),
                   "host_of_guest": _opinion(conn, host, guest)},
        "duties_at_home": _home_duties(conn, guest),
        "world": wf,
        "reason_is_true": reason_is_true(ask.get("reason"), wf)
        if ask.get("kind") == "shorten" else None,
        "ledger": _ledger_view(conn, v),
    }


# ---------------------------------------------------------------------------
# extend / shorten: the guest's own answer
# ---------------------------------------------------------------------------

def _proud(vis):
    low = " ".join(vis).lower()
    return any(w in low for w in ("proud", "arrogan", "wrath", "vain", "ambiti"))


def _stay_server(conn, v, ask, payload):
    """The SERVER's answer when no model speaks: rule and keyed dice, no line.
    -> {accept, regard_delta}."""
    op = payload["regard"]["guest_of_host"]
    duties = payload["duties_at_home"]
    pull = (0.35 if duties.get("at_war") else 0.0) + (0.3 if duties.get("wife_near_term") else 0.0)
    key = f"stay|{v['id']}|{ask.get('kind')}|{_today(conn)}|{int(ask.get('days') or 0)}"
    h = _h01(key)
    if ask["kind"] == "extend":
        p = max(0.03, min(0.95, 0.55 + op / 100.0 * 0.4 - pull))
        if payload["ledger"]["shortfall_days"]:
            p -= 0.15            # a thin table does not keep a guest
        accept = h < p
        return {"accept": accept, "regard_delta": (2 if accept and op >= 0 else (1 if accept else 0))}
    true_ = payload["reason_is_true"]
    host_t, guest_t = payload["host"]["tier"], payload["guest"]["tier"]
    vis, _h = _traits_of(conn, v["guest"])
    if guest_t > host_t and _proud(vis) and h < 0.5:
        return {"accept": False, "regard_delta": -8}      # a proud superior will not be sent off
    if true_ is True:
        delta = 0 if op >= -20 else -1
    elif true_ is False:
        delta = -6
    elif str(ask.get("reason") or "none") == "duty":
        delta = -1
    else:
        delta = -4
    return {"accept": True, "regard_delta": delta}


def stay_answer(conn, visit_id, ask, facts=None):
    """The guest's answer to the lord's ask to stay on / to go sooner, decided
    SYNCHRONOUSLY on that parley turn (never reaction_lane, which skips parley
    members and allows one decision per soul per day).

    `ask` {kind: 'extend'|'shorten', days, reason (shorten: one of
    STAY_REASONS), by}. `facts` the world facts (default: world_facts of the
    host). The guest's MODEL gets the DATA payload (_stay_payload) under
    STAY_ANSWER_SYS and returns JSON {accept, regard_delta, line}; empty
    constant / no model / a bad reply -> the server rules (_stay_server), line
    ''. The server CLAMPS regard_delta to -10..+10, and to -10..-3 when the
    reason given is false in the facts. -> {accept, regard_delta, line, source,
    reason_true, payload}."""
    v = _load(conn, visit_id)
    if not v:
        return None
    wf = facts if isinstance(facts, dict) else world_facts(conn, v["host"])
    payload = _stay_payload(conn, v, ask, wf)
    out = _call_model(STAY_ANSWER_SYS, payload)
    source = "model"
    if not isinstance(out, dict) or "accept" not in out:
        out, source = _stay_server(conn, v, ask, payload), "server"
        line = ""
    else:
        line = str(out.get("line") or "").strip()[:400]
    accept = bool(out.get("accept"))
    try:
        delta = _clamp(out.get("regard_delta") or 0, -10, 10)
    except (TypeError, ValueError):
        delta = 0
    true_ = payload["reason_is_true"]
    if ask.get("kind") == "shorten" and true_ is False:
        delta = _clamp(delta, -10, -3)        # a lie about the world costs him, caught
    return {"accept": accept, "regard_delta": delta, "line": line, "source": source,
            "reason_true": true_, "payload": payload}


def _apply_stay(conn, v, ask, res):
    """Enact an answer: the regard (guest toward host), the ledger, and on an
    accept the new departure THROUGH set_departure. -> new depart_day or None."""
    vid = v["id"]
    if res["regard_delta"]:
        _bump_opinion(conn, v["guest"], v["host"], res["regard_delta"])
    today = _today(conn)
    days = int(ask.get("days") or 0)
    if ask["kind"] == "extend":
        facts_push(conn, vid, "extends", [today, days, 1 if res["accept"] else 0])
    else:
        facts_push(conn, vid, "shortens", [today, days, str(ask.get("reason") or "none"),
                                           res["reason_true"], 1 if res["accept"] else 0])
    # the guest answered the host's ask: his decision, in his ledger (user 11-05), with what he
    # said when his model answered
    _keep(conn, v["guest"], "stay_answered",
          {"host": _name(conn, v["host"]),
           "asked": (f"to stay {days} days longer" if ask["kind"] == "extend"
                     else f"to leave {days} days sooner"),
           "reason_given": (str(ask.get("reason") or "") if ask["kind"] != "extend" else ""),
           "answer": "agreed" if res["accept"] else "refused",
           "said": res.get("line") if res.get("source") == "model" else ""},
          others=[v["host"]])
    if not res["accept"]:
        return None
    cur = int(v.get("depart_day") or 0)
    new = cur + days if ask["kind"] == "extend" else max(today, cur - days)
    arrive = int(v.get("arrive_day") or 0)
    new = min(new, arrive + MAX_STAY_DAYS)
    got = set_departure(conn, vid, new)
    if got is not None and got <= today:
        v2 = _load(conn, vid)
        if v2 and v2["state"] == "staying":
            _begin_leaving(conn, v2, today)
    return got


def _date_phrase(day):
    return date_words(day)


def extend_stay(conn, visit_id, days):
    """The lord asks a guest to stay `days` longer. -> {ok, accept, line,
    new_depart_day, narration} or {ok: False, code}."""
    v = _load(conn, visit_id)
    if not v or v["state"] not in ("staying", "leaving"):
        return {"ok": False, "code": "not_staying"}
    if v.get("gate"):
        return {"ok": False, "code": "at_gate"}
    days = int(days)
    if days < 1 or days > 14:
        return {"ok": False, "code": "bad_days"}
    ask = {"kind": "extend", "days": days, "by": "lord"}
    res = stay_answer(conn, visit_id, ask)
    v = _load(conn, visit_id)           # the model took seconds: he may have ridden
    if not v or v["state"] not in ("staying", "leaving"):
        return {"ok": False, "code": "not_staying"}
    got = _apply_stay(conn, v, ask, res)
    name = _name(conn, v["guest"])
    narr = (f"{name} will stay until {_date_phrase(got)}." if res["accept"] and got
            else f"{name} cannot stay on.")
    return {"ok": True, "accept": bool(res["accept"] and got is not None),
            "line": res["line"], "new_depart_day": got or int(v.get("depart_day") or 0),
            "narration": narr, "source": res["source"]}


def shorten_stay(conn, visit_id, days, reason="none"):
    """The lord asks a guest to go `days` sooner, giving `reason` (one of
    STAY_REASONS; a lie about the world is caught). -> as extend_stay."""
    v = _load(conn, visit_id)
    if not v or v["state"] not in ("staying", "leaving"):
        return {"ok": False, "code": "not_staying"}
    if v.get("gate"):
        return {"ok": False, "code": "at_gate"}
    days = int(days)
    left = int(v.get("depart_day") or 0) - _today(conn)
    if days < 1 or days > max(1, left):
        return {"ok": False, "code": "bad_days"}
    reason = reason if reason in STAY_REASONS else "none"
    ask = {"kind": "shorten", "days": days, "reason": reason, "by": "lord"}
    res = stay_answer(conn, visit_id, ask)
    v = _load(conn, visit_id)           # the model took seconds: he may have ridden
    if not v or v["state"] not in ("staying", "leaving"):
        return {"ok": False, "code": "not_staying"}
    got = _apply_stay(conn, v, ask, res)
    name = _name(conn, v["guest"])
    narr = (f"{name} will ride on {_date_phrase(got)}." if res["accept"] and got
            else f"{name} will not be hurried.")
    return {"ok": True, "accept": bool(res["accept"] and got is not None),
            "line": res["line"], "new_depart_day": got or int(v.get("depart_day") or 0),
            "narration": narr, "source": res["source"],
            "reason_true": res["reason_true"]}


# ---------------------------------------------------------------------------
# the guest asks (idle intents ask_to_stay_longer / ask_leave_early)
# ---------------------------------------------------------------------------

ASK_INTENTS = {"ask_to_stay_longer": "stay", "ask_leave_early": "leave"}


def _staying_index(conn, now_min):
    """{guest cid: [visit]} for the lord's guests, staying and not at the gate:
    rebuilt at most every half hour of game time (the idle context asks per soul)."""
    idx = _STAY_IDX
    if idx["conn"] is conn and abs(int(now_min) - idx["at"]) < 30:
        return idx["by_guest"]
    by = {}
    try:
        pid = player_id(conn)
        for v in live_for(conn, pid):       # his own visits only, not the realm's
            if v["state"] == "staying" and v.get("host") == pid and not v.get("gate"):
                by.setdefault(v["guest"], []).append(v)
    except Exception as exc:
        print(f"[visits] staying index skipped: {exc}")
    idx.update(conn=conn, at=int(now_min), by_guest=by)
    return by


def received_guest_cids(conn, now_min):
    """The lord's staying guests (lodged at his keep, past the gate) who were
    RECEIVED by anyone - the lord himself or, left to the steward, the steward
    (the visit ledger's 'receiver' fact). idle_engine.priority_queue admits
    them to the league without a SPOKE_WITH edge: the edge is the proof the
    lord has really talked to a soul, and a steward-received guest never has
    it (on_received writes it only when the lord received him) - yet he is a
    lodged guest of the household, whose turns (a word with the lord, an ask
    to stay longer) are the stay's own life. A guest nobody received (the
    lord ignored him in the hall) is not admitted. Never raises."""
    out = set()
    try:
        for cid, vs in _staying_index(conn, now_min).items():
            for v in vs:
                if facts_of(conn, v["id"]).get("receiver"):
                    out.add(cid)
                    break
    except Exception as exc:
        print(f"[visits] received guests skipped: {exc}")
    return out


def ask_offers(conn, cid, now_min):
    """DATA for the idle context: what a guest of the lord's keep may ask him
    today. [{intent, listener_cid, listener_name, visit_id, days_left,
    hosted_days}] - empty for anyone who is not a staying guest of the lord.
    Whether a model is ever shown it is idle_render's, once the choice texts
    are written."""
    try:
        vs = _staying_index(conn, now_min).get(cid)
        if not vs:
            return []
        pid = player_id(conn)
        today = int(now_min) // 1440
        out = []
        for v in vs:
            f = facts_of(conn, v["id"])
            arrived = int(f.get("arrived_day") or v.get("arrive_day") or 0)
            left = int(v.get("depart_day") or 0) - today
            if today <= arrived or left < 1:
                continue
            if f.get("ask") or int(f.get("ask_day") or 0) >= today:
                continue
            base = {"listener_cid": pid, "listener_name": _name(conn, pid),
                    "visit_id": v["id"], "days_left": left,
                    "hosted_days": today - arrived}
            if int(v.get("stay_days") or 0) < MAX_STAY_DAYS:
                out.append(dict(base, intent="ask_to_stay_longer"))
            out.append(dict(base, intent="ask_leave_early"))
        return out
    except Exception as exc:
        print(f"[visits] ask offers skipped for {cid}: {exc}")
        return []


def make_guest_ask(conn, visit_id, intent):
    """The guest has walked up to the lord with an ask (idle_engine's
    _finish_found): it stands in the ledger until the lord answers by chip.
    -> the ask dict, or None."""
    v = _load(conn, visit_id)
    kind = ASK_INTENTS.get(intent)
    if not v or not kind or v["state"] != "staying":
        return None
    today = _today(conn)
    left = int(v.get("depart_day") or 0) - today
    if kind == "stay":
        lo, hi = ASK_STAY_DAYS
        days = lo + int(_h01(f"visit_ask_days|{visit_id}|{today}") * (hi - lo + 1))
    else:
        days = max(1, min(left, 1 + int(_h01(f"visit_ask_days|{visit_id}|{today}") * 2)))
    ask = {"kind": kind, "days": int(days), "day": today}
    d = _facts_load(conn)
    d.setdefault(visit_id, {})["ask"] = ask
    _facts_save(conn, d)
    return ask


def pending_ask(conn, visit_id):
    a = facts_of(conn, visit_id).get("ask")
    return a if isinstance(a, dict) else None


def answer_guest_ask(conn, visit_id, yes):
    """The lord's chip on a guest's ask. A yes moves the day through
    set_departure; a refusal costs a little where the guest wanted it much.
    -> {ok, accept, new_depart_day, narration} or {ok: False, code}."""
    v = _load(conn, visit_id)
    ask = pending_ask(conn, visit_id)
    if not v or not ask or v["state"] not in ("staying", "leaving"):
        return {"ok": False, "code": "no_ask"}
    today = _today(conn)
    d = _facts_load(conn)
    rec = d.setdefault(visit_id, {})
    rec.pop("ask", None)
    rec["ask_day"] = today
    _facts_save(conn, d)
    days = int(ask.get("days") or 1)
    cur = int(v.get("depart_day") or 0)
    name = _name(conn, v["guest"])
    if ask["kind"] == "stay":
        regard = 2 if yes else 0
        new = min(cur + days, int(v.get("arrive_day") or 0) + MAX_STAY_DAYS) if yes else cur
        facts_push(conn, visit_id, "extends", [today, days, 1 if yes else 0])
    else:
        regard = 1 if yes else -3
        new = max(today, cur - days) if yes else cur
        facts_push(conn, visit_id, "shortens", [today, days, "guest_asked", None, 1 if yes else 0])
    if regard:
        _bump_opinion(conn, v["guest"], v["host"], regard)
    got = cur
    if yes and new != cur:
        got = set_departure(conn, visit_id, new) or cur
        if got <= today:
            v2 = _load(conn, visit_id)
            if v2 and v2["state"] == "staying":
                _begin_leaving(conn, v2, today)
    if ask["kind"] == "stay":
        narr = f"{name} will stay until {_date_phrase(got)}." if yes else f"{name} bows to your word."
    else:
        narr = f"{name} will ride on {_date_phrase(got)}." if yes else f"{name} stays, though he would not."
    return {"ok": True, "accept": bool(yes), "new_depart_day": got, "narration": narr}


# ---------------------------------------------------------------------------
# the farewell and the verdict
# ---------------------------------------------------------------------------

def _hosted_days(conn, v):
    f = facts_of(conn, v["id"])
    arrived = int(f.get("arrived_day") or v.get("arrive_day") or 0)
    end = min(_today(conn), int(v.get("depart_day") or 0)) if v["state"] in ("leaving", "staying") else _today(conn)
    return max(0, end - arrived)


def verdict_server(conn, v, f=None):
    """The verdict from the ledger alone: deterministic. Used when no farewell
    was possible (the lord away, asleep all day, in a Span), for every
    NPC<->NPC visit, and as the fallback when the model fails. `f`: a ledger
    already read (a deferred host verdict keeps its own copy: the node's
    ledger goes with the stay). -> (verdict, gist '')."""
    if f is None:
        f = facts_of(conn, v["id"])
    pid = player_id(conn)
    short = int(f.get("shortfall_days") or 0)
    if v.get("unannounced") or f.get("unannounced"):
        short //= 2          # he came with no word sent ahead: a thin table is forgiven more
    if v.get("guest") == pid:
        # the host's judgement of the LORD as a guest: he came and kept his
        # time, or he rode away from the table early
        score = 2 - (4 if f.get("left_early") else 0)
    elif v.get("host") != pid:
        # between two souls of the realm no reception or audience is ledgered;
        # a table that failed is the only thing that sours it
        score = 2 - min(4, 2 * short)
    else:
        score = 0
        rec = f.get("receiver")
        score += 1 if rec == "lord" else (0 if rec == "steward" else -2)
        aud = int(f.get("audiences") or 0)
        score += 2 if aud >= 3 else (1 if aud >= 1 else 0)
        score += min(2, len(f.get("feasts") or []))
        score += min(2, len(f.get("gifts") or []))
        for _s in (f.get("slights") or []):
            score -= 2
        score -= min(4, short)
        for x in (f.get("shortens") or []):
            if x[4]:
                score -= 3 if x[3] is False else (0 if x[3] is True else 2)
        for x in (f.get("extends") or []):
            if x[2]:
                score += 1
    if v.get("purpose") in ("courtship", "betrothal") and score >= 3:
        score += 1
    if score >= 5:
        return "delighted", ""
    if score >= 2:
        return "content", ""
    if score >= -1:
        return "indifferent", ""
    if score >= -4:
        return "disappointed", ""
    return "insulted", ""


def verdict_of(conn, visit_id):
    """How the stay went, by the guest's own judgement: his MODEL is given ONLY
    the ledger, the purpose, his traits and the regard (DATA) under
    FAREWELL_VERDICT_SYS and returns {verdict, gist}. Empty constant / no model
    / a bad reply -> verdict_server. -> (verdict, gist, source)."""
    v = _load(conn, visit_id)
    if not v:
        return "indifferent", "", "server"
    guest, host = v["guest"], v["host"]
    vis, _h = _traits_of(conn, guest)
    payload = {
        "purpose": v.get("purpose"),
        "guest": {"name": _name(conn, guest), "traits": vis, "tier": _tier_of(guest)},
        "host": {"name": _name(conn, host), "tier": _tier_of(host)},
        "regard": {"guest_of_host": _opinion(conn, guest, host),
                   "host_of_guest": _opinion(conn, host, guest)},
        "days_hosted": _hosted_days(conn, v),
        "stay_days": int(v.get("stay_days") or 0),
        "ledger": _ledger_view(conn, v),
        "verdicts": list(VERDICTS),
    }
    out = _call_model(FAREWELL_VERDICT_SYS, payload)
    if isinstance(out, dict) and str(out.get("verdict") or "").strip().lower() in VERDICTS:
        return (str(out["verdict"]).strip().lower(),
                str(out.get("gist") or "").strip()[:200], "model")
    verdict, gist = verdict_server(conn, v)
    return verdict, gist, "server"


def _host_judges_lord(conn, v):
    """Is this the LORD'S stay at an NPC's keep, with a model to judge it (an
    instruction written AND a live client)? Else the server's verdict stands
    (verdict_server), as it always did."""
    pid = player_id(conn)
    return bool(pid and v.get("guest") == pid and v.get("host") != pid
                and (HOST_VERDICT_SYS or "").strip() and _model_ok() is not None)


def _host_ledger_view(conn, v, f, days):
    """The lord's stay as the HOST would know it, for the prompt: facts only
    (days, his audiences with the host, gifts he gave, left early, late,
    slights by him), from the ledger copy `f`."""
    pid = player_id(conn)
    gifts = f.get("gifts_by_guest") or []
    left_day = f.get("left_early")
    depart = int(v.get("depart_day") or 0)
    slip = int(f.get("arrival_slip_days") or 0)
    return {
        "days_hosted": int(days),
        "days_promised": int(v.get("stay_days") or 0),
        "audiences_with_you": int(f.get("audiences") or 0),
        "audience_minutes": int(f.get("audience_min") or 0),
        "gifts_he_gave": len(gifts),
        "gift_pence": sum(int(x[1] or 0) for x in gifts if isinstance(x, list) and len(x) > 1),
        "feasts_held_in_your_keep": [{"tier": x[1], "occasion": x[2]}
                                     for x in (f.get("feasts") or []) if isinstance(x, list) and len(x) > 2],
        "left_early": bool(left_day),
        "days_he_left_before_his_time": (max(0, depart - int(left_day)) if left_day else 0),
        "arrived_days_late": max(0, slip),
        "arrived_days_early": max(0, -slip),
        "slights_by_him": [{"kind": x[1]} for x in (f.get("slights_by_guest") or [])
                           if isinstance(x, list) and len(x) > 1],
        "your_regard_of_him_when_he_came": int(f.get("host_regard_start") or 0)
        if "host_regard_start" in f else None,
        "your_regard_of_him_now": _opinion(conn, v["host"], pid),
    }


def host_verdict_snapshot(conn, v):
    """Everything a HOST's verdict of the lord needs, copied NOW (the node's
    ledger is dropped with the stay): the model's payload, the server verdict
    to fall back on, the visit's small dict and the days kept. DATA only."""
    f = facts_of(conn, v["id"])
    pid = player_id(conn)
    host = v["host"]
    days = _hosted_days(conn, v)
    vis, _h = _traits_of(conn, host)
    payload = {
        "purpose": v.get("purpose"),
        "lord": {"name": _name(conn, pid), "tier": _tier_of(pid)},
        "host": {"name": _name(conn, host), "traits": vis, "tier": _tier_of(host)},
        "regard": {"host_of_lord": _opinion(conn, host, pid),
                   "lord_of_host": _opinion(conn, pid, host)},
        "ledger": _host_ledger_view(conn, v, f, days),
        "verdicts": list(VERDICTS),
    }
    return {"visit_id": v["id"], "days": days, "payload": payload,
            "server": verdict_server(conn, v, f)}


def settle_host_verdict(conn, snap, write=None):
    """The HOST judges the lord's stay: his model is given the snapshot's
    payload under HOST_VERDICT_SYS and returns {verdict, gist}; an empty
    constant, no model or a bad reply keeps the SERVER verdict the snapshot
    holds. THE FIX-BATCH PATTERN (as _settle): the model call is made with NO
    writer held, then `write()` (the caller's world_manager.writing factory)
    opens a short section in which the visit is RE-LOADED and the verdict
    applied once (a node already carrying a verdict is never judged twice).
    -> True when applied now."""
    out = _call_model(HOST_VERDICT_SYS, snap["payload"])
    verdict, gist = snap["server"]
    src = "server"
    if isinstance(out, dict) and str(out.get("verdict") or "").strip().lower() in VERDICTS:
        verdict = str(out["verdict"]).strip().lower()
        gist = str(out.get("gist") or "").strip()[:200]
        src = "model"
    import contextlib
    with (write() if write else contextlib.nullcontext(True)) as ok:
        if ok is False:
            return False
        cur = _load(conn, snap["visit_id"])
        if not cur or cur.get("verdict"):
            return False
        cur["_days"] = snap["days"]
        apply_verdict(conn, cur, verdict, gist, src)
        _write(conn, cur)          # the verdict rides the node's small detail
    return True


def _defer_host_verdict(conn, snap):
    """Release runs inside the day pass / the tick (a writer is held; a model
    call would block the snapshot save for up to 30 s): the host's verdict is
    asked on a thread, no writer held, and lands in a short write section.
    The probe replaces this function."""
    try:
        import threading
        import world_manager

        @world_manager.job("visit-host-verdict")
        def _go(_snap=snap):
            settle_host_verdict(conn, _snap,
                                write=lambda: world_manager.writing("visit-host-verdict"))
        threading.Thread(target=_go, daemon=True).start()
    except Exception as exc:
        print(f"[visits] host verdict not deferred, server's stands: {exc}")
        try:
            verdict, gist = snap["server"]
            cur = _load(conn, snap["visit_id"])
            if cur and not cur.get("verdict"):
                cur["_days"] = snap["days"]
                apply_verdict(conn, cur, verdict, gist, "server")
                _write(conn, cur)
        except Exception as exc2:
            print(f"[visits] server host verdict skipped: {exc2}")


def _prior_visit_within(conn, v):
    """A settled visit between the same pair whose verdict landed within
    REPEAT_WINDOW_DAYS: the good a repeat guest gives is halved."""
    today = _today(conn)
    rows = _rows(conn, "MATCH (e:EventNode) WHERE e.type = 'visit' AND e.state = 'done' "
                       "AND e.subject_id = $g AND e.target_id = $h AND e.id <> $me "
                       "RETURN e.detail ORDER BY e.id",
                 {"g": v["guest"], "h": v["host"], "me": v["id"]})
    for (det,) in rows:
        d = _jload(det)
        if d.get("verdict") and today - int(d.get("left_day") or 0) <= REPEAT_WINDOW_DAYS:
            return True
    return False


def _mint_slight(conn, host, guest, place_id, minute, what):
    """A slight the host did the guest, as a DEED the guest knows (he carries it
    home and it travels from there). The guest learns it WITHOUT the deed's own
    grief rule: the verdict (or the bar) already moved his regard by the
    stated figure, and the grief rule (-30) would count the same wound twice."""
    from db import deeds
    did = deeds.record(conn, "slight", host, roles={guest: "offended"},
                       place_id=place_id or "", minute=int(minute),
                       facts=[f"what:{what}"], witnesses=())
    if did:
        deeds.learn(conn, guest, did, "saw", int(minute), feel=False, queue=False)
    return did


def _at_place(conn, v):
    """' at <the host's keep>' for a server-written memory, '' when it has no name."""
    try:
        name = _guests()._place_name(conn, v.get("host_fort") or "")
    except Exception:
        name = ""
    return f" at {name}" if name else ""


def _days_words(n):
    n = int(n)
    return f"{n} day" if n == 1 else f"{n} days"


def stay_memory_text(conn, v, side, verdict, days):
    """The server's own memory of a stay, as plain FACTS in the third person (who, where,
    how long, the verdict word) - never a sentence in a soul's voice. `side` is 'guest' (the
    guest's memory) or 'host'. A model's verdict gist, when there is one, replaces the
    guest's line and is not touched here."""
    gname, hname = _name(conn, v["guest"]), _name(conn, v["host"])
    where = _at_place(conn, v)
    if side == "host":
        return (f"{hname} hosted {gname} for {_days_words(days)}{where}. "
                f"The stay was judged: {verdict}.")
    return (f"{gname} stayed {_days_words(days)} as a guest of {hname}{where}. "
            f"The stay was judged: {verdict}.")


def _keep(conn, cid, kind, data, others=(), reason=""):
    """One decision of `cid` into the DECISION LEDGER (user 11-05), when it touches the lord or a
    soul he knows (ruler_mind.touches). `reason`: the soul's own model-written line, or ''.
    Never raises."""
    try:
        from db import decisions, ruler_mind
        if not cid or not ruler_mind.touches(conn, cid, others):
            return False
        return decisions.record(conn, cid, kind, data, reason=reason)
    except Exception as exc:
        print(f"[visits] decision not kept ({kind}): {exc}")
        return False


def apply_verdict(conn, v, verdict, gist, source):
    """Enact a verdict: bounded OPINION_OF both ways (the guest toward the host
    by the full figure, the host toward the guest by half; positive only after
    MIN_DAYS_FOR_GOOD full days hosted and halved for a repeat guest within 30
    days), a memory for each side, a deed when it deserves one, and the verdict
    in the node's small detail. The player has no engine-written feeling or
    memory: his side is the narration. -> the guest's regard delta."""
    pid = player_id(conn)
    guest, host = v["guest"], v["host"]
    base = VERDICT_REGARD.get(verdict, 0)
    # a deferred host verdict (the lord a guest) carries the days it counted
    # when the stay ended: the ledger it would count them from is gone by now
    days = int(v["_days"]) if v.get("_days") is not None else _hosted_days(conn, v)
    delta = base
    if delta > 0:
        if days < MIN_DAYS_FOR_GOOD:
            delta = 0
        elif _prior_visit_within(conn, v):
            delta = delta // 2
    back = int(delta / 2)
    if guest == pid:
        # the lord was the guest: the verdict is the HOST's, of him, in full
        back = delta
    now = _now_abs(conn)
    gname, hname = _name(conn, guest), _name(conn, host)
    try:
        from db import idle_engine as ie
        if guest != pid:
            if delta:
                _bump_opinion(conn, guest, host, delta)
            text = gist or stay_memory_text(conn, v, "guest", verdict, days)
            ie._write_act_memory(conn, guest, text, now)
        if host != pid:
            if back:
                _bump_opinion(conn, host, guest, back)
            if guest == pid and source == "model" and gist:
                # the HOST's verdict of the lord, in his own words when his model judged
                ie._write_act_memory(conn, host, gist, now + 1)
            else:
                ie._write_event_memory(conn, host, stay_memory_text(conn, v, "host", verdict, days),
                                     now + 1)
    except Exception as exc:
        print(f"[visits] verdict regard/memory skipped: {exc}")
    # each side's judgement of the stay, in its decision ledger (user 11-05): the guest's own
    # reason when his model judged, the host's when HIS model judged the lord's visit
    if guest != pid:
        _keep(conn, guest, "visit_judged",
              {"stay_at": hname, "days_kept": days, "verdict": verdict, "purpose": v.get("purpose")},
              others=[host], reason=gist if source == "model" else "")
    if host != pid:
        _keep(conn, host, "visit_judged",
              {"guest": gname, "days_kept": days, "verdict": verdict, "purpose": v.get("purpose")},
              others=[guest], reason=gist if (source == "model" and guest == pid) else "")
    # a notable verdict is a deed
    try:
        if verdict == "insulted":
            _mint_slight(conn, host, guest, v.get("host_fort") or "", now, "a stay ill kept")
        elif verdict == "delighted" and v.get("purpose") in ("courtship", "betrothal"):
            from db import life_deeds
            life_deeds.mint(conn, "friendship_begun", host, minute=now,
                            deed_id="deed_visit_" + v["id"][-12:],
                            roles={guest: "other"}, parties=[host, guest],
                            knowers=[], place_id=v.get("host_fort") or "",
                            fort_id=v.get("host_fort") or "",
                            allow_player=(pid,) if pid in (host, guest) else ())
    except Exception as exc:
        print(f"[visits] verdict deed skipped: {exc}")
    v["verdict"] = {"v": verdict, "d": delta, "n": days, "src": source,
                    "gist": (gist or "")[:160]}
    return delta


def _settle(conn, visit_id, model=True, write=None):
    """Apply the stay's verdict ONCE (the ledger's `verdict_done` is the latch).
    `model` False: the server verdict (no farewell happened). -> True if it
    was applied now.

    THREE STEPS, because the guest's model call takes up to 30 s: (a) a cheap
    read to see there is something to settle; (b) the model call with NO writer
    held (a writer held across it blocks the snapshot save, world_manager.
    writing is for short sections); (c) under `write()` - a factory for the
    caller's world_manager.writing section, None where the caller already holds
    one or none is needed - RE-LOAD the visit and re-check. While the model
    spoke the 18:00 bell or the day pass may have released him: a done visit
    has its ledger dropped (so verdict_done reads False) and writing the stale
    copy back would raise him from 'done' to 'leaving' and judge the stay a
    second time. A model answer is never applied to a visit that moved on."""
    v = _load(conn, visit_id)
    if not v or v["state"] not in ("staying", "leaving"):
        return False
    if facts_of(conn, visit_id).get("verdict_done"):
        return False
    pid = player_id(conn)
    use_model = bool(model and pid in (v["guest"], v["host"]) and v["guest"] != pid)
    judged = verdict_of(conn, visit_id) if use_model else None
    import contextlib
    with (write() if write else contextlib.nullcontext(True)) as ok:
        if ok is False:
            return False
        v = _load(conn, visit_id)
        if not v or v["state"] not in ("staying", "leaving"):
            return False
        if facts_of(conn, visit_id).get("verdict_done"):
            return False
        facts_add(conn, visit_id, "verdict_done", True)
        if judged is not None:
            verdict, gist, src = judged
        else:
            verdict, gist = verdict_server(conn, v)
            src = "server"
        apply_verdict(conn, v, verdict, gist, src)
        _write(conn, v)         # the verdict rides the node's small detail
    return True


def farewell(conn, visit_id, write=None):
    """The parley's close (or the lord's chip): the guest says goodbye, the
    verdict is asked of his model, regard moves, he rides. Not subject to any
    day gate; a failing model leaves the server verdict standing. `write` as in
    _settle (the model call must not sit inside a writer). -> True when he was
    sent on."""
    v = _load(conn, visit_id)
    if not v or v["state"] != "leaving":
        return False
    _settle(conn, visit_id, model=True, write=write)
    import contextlib
    with (write() if write else contextlib.nullcontext(True)) as ok:
        if ok is False:
            return False
        mark_farewell_done(conn, visit_id)
    return True


def settle_farewells(conn, visit_ids, write=None):
    """fire_reckoning's hook: the parley that just closed was a leaving
    guest's goodbye. One thread each when a model may speak, so the close
    never waits on it. `write` is the caller's writing-section factory."""
    for vid in visit_ids or ():
        try:
            farewell(conn, vid, write=write)
        except Exception as exc:
            print(f"[visits] farewell of {vid} failed: {exc}")


def ride_offer(conn, visit_id):
    """May the guest offer the lord his company on the road home? Keyed dice
    (the old invitation's 45 per 100), the lord under this roof, no plan of
    his own standing, one offer per visit. DATA for the chip."""
    v = _load(conn, visit_id)
    if not v or v["state"] != "leaving":
        return False
    f = facts_of(conn, visit_id)
    if f.get("ride_asked"):
        return False
    pid = player_id(conn)
    if v.get("host") != pid or not _lord_in_host_fort(conn, v, pid):
        return False
    if _h01(f"ride_invite|{v['guest']}|{v.get('depart_day')}") * 100 >= RIDE_INVITE_CHANCE:
        return False
    try:
        import travel_api
        from db import noble_travel
        if noble_travel.pending_invite() or travel_api._load_pending() is not None:
            return False
        if travel_api._travelling_party(pid) is not None:
            return False
    except Exception:
        return False
    return True


def ride_with(conn, visit_id):
    """The lord's chip 'Ride with them': the stay's verdict is settled now (the
    farewell is said), the guest waits for first light, and the standing
    invitation travel_api answers (/api/travel/invite/answer) is set. Goes
    through set_departure, the one writer of the day. -> the invite dict or
    None."""
    v = _load(conn, visit_id)
    if not v or v["state"] != "leaving" or not ride_offer(conn, visit_id):
        return None
    from db import noble_travel
    row = noble_travel._visit_row_of(visit_id) or {}
    home = row.get("home") or v.get("guest_home") or ""
    if not home:
        return None
    today = _today(conn)
    inv = {"leader": v["guest"], "name": row.get("name") or _name(conn, v["guest"]),
           "home": home, "home_name": noble_travel._name_of_loc(home),
           "from_fort": v.get("host_fort") or "", "asked_day": today,
           "depart_day": today + 1}
    facts_add(conn, visit_id, "ride_asked", True)
    _settle(conn, visit_id, model=True)        # the goodbye is said; the day moves, the verdict stands
    noble_travel.set_invite(inv)
    rows = noble_travel._load_visits()
    for r in rows:
        if r.get("visit_id") == visit_id:
            r["invited"] = True
    noble_travel._save_visits(rows)
    set_departure(conn, visit_id, today + 1)
    return inv


def _lord_room_state(conn, pid, now_min):
    """(here, awake, free): is the lord in the host's keep, awake, free of a Span
    and of a formal sitting - the farewell approach waits for all of it."""
    try:
        import world_clock
        if world_clock.household_night_at(int(now_min)):
            return False
        try:
            from db import span_engine
            if span_engine.is_open(conn):
                return False
        except Exception:
            pass
        import parley_session
        if parley_session.formal_live():
            return False
        return True
    except Exception:
        return True


def farewell_tick(conn, fort_id, now_min, events_out=None):
    """drama_engine.on_tick, per tick at the lord's fort: on the guest's leaving
    day, from FAREWELL_FROM_MIN, if the lord is here, awake and free, the guest
    seeks him to take his leave (idle_engine._begin_search; the opening, if
    any, is the model's - the approach carries DATA only). Retried every half
    hour until the evening bell, after which `tick` sends him on with the
    server verdict. Never raises."""
    try:
        ids = _leaving_ids(conn)
        if not ids:
            return
        now = int(now_min)
        today, minute = now // 1440, now % 1440
        if minute < FAREWELL_FROM_MIN or minute >= LEAVE_HOUR_MIN - FAREWELL_RETRY_MIN:
            return
        fort = _guests()._normalize_fort(conn, fort_id) if fort_id else ""
        for vid, depart in sorted(ids.items()):
            if depart != today or _IDX["fort"].get(vid) != fort:
                continue
            if _TRY.get(vid, 0) > now:
                continue
            _TRY[vid] = now + FAREWELL_RETRY_MIN
            v = get(conn, vid)
            pid = player_id(conn)
            if not v or v["state"] != "leaving" or v.get("host") != pid or v.get("guest") == pid:
                continue
            f = facts_of(conn, vid)
            if f.get("farewell_sought") or f.get("verdict_done"):
                continue
            if not _lord_in_host_fort(conn, v, pid) or not _lord_room_state(conn, pid, now):
                continue
            res = _seek_lord(conn, v, fort, now, events_out)
            # sought for good only when he is on his way or has come up to the
            # lord; a busy lord, a barred door or a council sitting is tried again
            if res in ("seek:begin", "seek_player", "seek:knock"):
                facts_add(conn, vid, "farewell_sought", True)
    except Exception as exc:
        print(f"[visits] farewell approach skipped: {exc}")


def _seek_lord(conn, v, fort, now_min, events_out):
    """The guest walks the keep to find the lord (noble_travel's old ride-home
    approach, without the canned opening). The `why` handed the opener is a
    plain fact of the moment; the flags ride on the approach beat."""
    import tick_engine
    from db import drama_engine as de
    from db import idle_engine as ie
    pid = player_id(conn)
    guest = v["guest"]
    locations = tick_engine._get_locations()
    roster = de._load_roster(conn, fort)
    m = next((x for x in roster if x["cid"] == guest), None)
    if m is None:
        return "seek:absent"
    if locations.get(guest) is None:
        locations[guest] = ie._schedule_room(conn, fort, guest, m, now_min)
    decision = {"opening": None,
                "why": "your stay at this keep ends today and you have come to take your leave of the lord",
                "flags": {"visit_farewell": v["id"]}}
    with ie._PUMP_LOCK:
        return ie._begin_search(conn, fort, guest, m["name"],
                                {"is_player": True, "name": "the lord"}, decision,
                                locations, roster, pid,
                                events_out if events_out is not None else [], now_min,
                                tone="talk")


# ---------------------------------------------------------------------------
# the unbidden guest (D1, R10)
# ---------------------------------------------------------------------------

def _refusal_words(conn, v):
    """The lord's letter to the guest, if one exists (best effort). Looked up BY
    ID - the matter_post record of his answer, else the visit's own letter - not
    by scanning every letter in the realm (post_engine.all_letters is the whole
    book)."""
    try:
        from db import post_engine as pe
        from db import matter_post
        pid = player_id(conn)
        rec = matter_post.records(conn).get(matter_id(v["id"])) or {}
        for lid in (rec.get("letter_id"), v.get("letter")):
            l = pe.load_letter(conn, lid) if lid else None
            if l and l.get("sender_cid") == pid and l.get("recipient_cid") == v["guest"]:
                return str(l.get("body") or "")[:400]
        return ""
    except Exception:
        return ""


def _come_anyway_server(conn, v):
    """No model: proud or wrathful, with little love for the host, now and
    then. Keyed dice; rare."""
    guest, host = v["guest"], v["host"]
    vis, hid = _traits_of(conn, guest)
    low = " ".join(vis + hid).lower()
    op = _opinion(conn, guest, host)
    streak = (0.10 if any(w in low for w in ("proud", "arrogan")) else 0.0) + \
             (0.10 if any(w in low for w in ("wrath", "furious", "vengef")) else 0.0)
    p = streak * (0.5 if op > 10 else (1.0 if op > -20 else 1.6))
    if op > 30:
        p = 0.0
    return _h01(f"come_anyway|{v['id']}|{v.get('round') or 0}") < p


def come_anyway(conn, visit_id):
    """The refused guest's choice: ride in uninvited? Between an NPC and the
    PLAYER it is the guest's MODEL (COME_ANYWAY_SYS; DATA: traits, regard,
    purpose, the refusal's words, rank) -> JSON {come, reasoning}; empty
    constant / no model -> the server's rare, trait-gated roll. NPC<->NPC is
    server-only. -> True when he comes anyway."""
    v = _load(conn, visit_id)
    if not v or v.get("proposer") != "guest":
        return False
    pid = player_id(conn)
    guest, host = v["guest"], v["host"]
    if guest == pid:
        return False
    if host == pid:
        vis, hid = _traits_of(conn, guest)
        payload = {"traits": vis, "regard": {"guest_of_host": _opinion(conn, guest, host),
                                             "host_of_guest": _opinion(conn, host, guest)},
                   "purpose": v.get("purpose"),
                   "refusal_words": _refusal_words(conn, v),
                   "rank": {"guest": _tier_of(guest), "host": _tier_of(host)},
                   "road_days": int(v.get("road") or 0)}
        out = _call_model(COME_ANYWAY_SYS, payload, max_tokens=200)
        if isinstance(out, dict) and "come" in out:
            come = bool(out.get("come"))
            # the guest's choice, in his decision ledger (user 11-05), with his own reasoning
            _keep(conn, guest, "come_anyway",
                  {"host": _name(conn, host), "purpose": v.get("purpose"),
                   "chose": "to ride in unbidden" if come else "to stay away"},
                  others=[host], reason=str(out.get("reasoning") or ""))
            return come
    come = _come_anyway_server(conn, v)
    _keep(conn, guest, "come_anyway",
          {"host": _name(conn, host), "purpose": v.get("purpose"),
           "chose": "to ride in unbidden" if come else "to stay away"}, others=[host])
    return come


def _unbidden_day(conn, v):
    """The day an unbidden guest arrives: the day first proposed if it still
    stands, else the earliest the road lets him."""
    today = _today(conn)
    return max(int(v.get("arrive_day") or 0), today + int(v.get("road") or 0) + 1)


def gate_room(conn, fort_id):
    """The room an unbidden party is held in: the fort's gatehouse, else its
    keep's entrance. None when there is no map to hold him on."""
    try:
        for rid, blob, name in _rows(
                conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)"
                      "-[:CONTAINS]->(rm:LocationNode) WHERE b.type = 'Structure' "
                      "AND rm.type = 'Room' RETURN rm.id, rm.blob, rm.name ORDER BY rm.id",
                {"f": fort_id}):
            try:
                role = (json.loads(blob) or {}).get("room_role") if blob else None
            except (TypeError, ValueError):
                role = None
            if role == "gatehouse" or "Gatehouse" in (name or ""):
                return rid
    except Exception as exc:
        print(f"[visits] gatehouse unread for {fort_id}: {exc}")
    try:
        from db import appointment_engine
        from db import noble_travel
        keep = noble_travel._keep_structure(fort_id)
        ent = appointment_engine._entrance(conn, keep) if keep else None
        return ent[0] if ent else None
    except Exception:
        return None


def is_gate(conn, visit_id):
    v = _load(conn, visit_id)
    return bool(v and v.get("gate"))


def clear_gate(conn, visit_id):
    v = _load(conn, visit_id)
    if v and v.get("gate"):
        v.pop("gate", None)
        _write(conn, v)


def on_gate_arrival(conn, visit_id, party_cids, fort_id, now_min):
    """noble_travel.on_arrival: an unbidden party stands at the gate. The
    herald cries it (kind + the `unbidden` flag, DATA only) and, if the lord is
    not under the roof, the steward carries word. Never raises."""
    try:
        v = _load(conn, visit_id)
        if not v:
            return
        guest = v["guest"]
        from db import arrivals
        room = gate_room(conn, fort_id)
        for c in party_cids:
            if room:
                arrivals._place_char_in_room(conn, c, room)
        arrivals._cry_arrival_safe(conn, fort_id, guest, int(now_min), kind="noble",
                                   unbidden=True)
        pid = player_id(conn)
        if not _lord_in_host_fort(conn, v, pid):
            try:
                from db import word
                word.send_word(
                    conn,
                    facts=[f"{word.tok(guest)} has ridden to the gate unbidden, "
                           f"with {max(0, len(party_cids) - 1)} in company, and waits "
                           f"for the lord's word."],
                    subjects=list(party_cids), origin_id=fort_id, scope=word.HOUSEHOLD,
                    kind="visitor_arrived", bearer=word.steward_of(conn, fort_id),
                    room_id=None, at_minute=int(now_min),
                    until=(_today(conn) + GATE_WAIT_DAYS) * 1440)
            except Exception as exc:
                print(f"[visits] steward word for the gate skipped: {exc}")
        facts_add(conn, visit_id, "unbidden_at_gate", _today(conn))
    except Exception as exc:
        print(f"[visits] gate arrival skipped: {exc}")


def at_gate(conn, pid):
    """The unbidden parties waiting at the lord's gate, if he is under the
    roof to see them: [{id, cid, name, purpose, party, arrived_day}]."""
    out = []
    try:
        from db import name_knowledge
        for v in live_for(conn, pid):
            if not v.get("gate") or v.get("host") != pid or v["state"] != "staying":
                continue
            if not _lord_in_host_fort(conn, v, pid):
                continue
            f = facts_of(conn, v["id"])
            known = name_knowledge.knows_name(conn, pid, v["guest"])
            out.append({"id": v["id"], "cid": v["guest"],
                        "name": _name(conn, v["guest"]) if known else "A stranger",
                        "purpose": v.get("purpose"),
                        "arrived_day": int(f.get("arrived_day") or v.get("arrive_day") or 0),
                        "waits_until_day": int(f.get("arrived_day") or 0) + GATE_WAIT_DAYS})
    except Exception as exc:
        print(f"[visits] gate list skipped: {exc}")
    return out


def let_in(conn, visit_id):
    """The lord opens the gate: the party is lodged and received as any guest
    (the table is charged from today), the stay counts from now. -> {ok} or
    {ok: False, code}."""
    v = _load(conn, visit_id)
    if not v or not v.get("gate") or v["state"] != "staying":
        return {"ok": False, "code": "not_at_gate"}
    today = _today(conn)
    stay = int(v.get("stay_days") or DEFAULT_STAY_DAYS)
    v.pop("gate", None)
    v["arrive_day"] = today
    _write(conn, v)
    set_departure(conn, visit_id, today + stay)
    facts_add(conn, visit_id, "arrived_day", today)
    facts_add(conn, visit_id, "let_in", today)
    try:
        from db import noble_travel
        noble_travel.lodge_gate_visit(conn, visit_id)
    except Exception as exc:
        print(f"[visits] party not lodged for {visit_id}: {exc}")
    v = _load(conn, visit_id)
    charge_due(conn, v, today)
    return {"ok": True, "narration": f"{_name(conn, v['guest'])} is admitted."}


def bar(conn, visit_id):
    """The lord bars the gates: the visit is broken (barred), the guest's
    regard for the host falls, a slight is a deed known to him, and the party
    rides home at once. -> {ok}."""
    v = _load(conn, visit_id)
    if not v or not v.get("gate") or v["state"] != "staying":
        return {"ok": False, "code": "not_at_gate"}
    guest, host = v["guest"], v["host"]
    _bump_opinion(conn, guest, host, UNBIDDEN_BAR_REGARD)
    try:
        _mint_slight(conn, host, guest, v.get("host_fort") or "", _now_abs(conn), "a barred gate")
        from db import idle_engine as ie
        ie._write_event_memory(conn, guest,
                             f"{_name(conn, host)} barred the gate{_at_place(conn, v)} to "
                             f"{_name(conn, guest)}, who had come unbidden. The party rode home.",
                             _now_abs(conn))
    except Exception as exc:
        print(f"[visits] bar deed/memory skipped: {exc}")
    break_(conn, visit_id, "barred")
    return {"ok": True, "narration": f"The gates are barred. {_name(conn, guest)} turns his horses."}


def _gate_step(conn, v, today):
    """Daily: an unbidden party the lord never answered turns for home."""
    f = facts_of(conn, v["id"])
    arrived = int(f.get("arrived_day") or v.get("arrive_day") or today)
    if today > arrived + GATE_WAIT_DAYS:
        _bump_opinion(conn, v["guest"], v["host"], GATE_UNANSWERED_REGARD)
        break_(conn, v["id"], "gate_unanswered")
        return True
    return False


def decline_comes_anyway(conn, v):
    """visits.decline: the refused guest's choice, enacted. -> True when the
    visit stands again as an UNBIDDEN agreed visit instead of a declined one."""
    if v.get("proposer") != "guest" or v.get("guest") == player_id(conn):
        return False
    if (v.get("last") or {}).get("why") == "lord_refused":
        return False        # the castle's lord shut his gate: no host's quarrel to ride past
    if not come_anyway(conn, v["id"]):
        return False
    fresh = _load(conn, v["id"])        # the model may have taken seconds
    if not fresh or fresh["state"] != "proposed":
        return False
    fresh["answers"] = dict(v.get("answers") or fresh.get("answers") or {})
    fresh["word_at"] = v.get("word_at")
    v = fresh
    v["unbidden"] = True
    v["arrive_day"] = _unbidden_day(conn, v)
    v["depart_day"] = v["arrive_day"] + int(v.get("stay_days") or DEFAULT_STAY_DAYS)
    v.setdefault("answers", {})[v["host"]] = "no"
    _write(conn, v, "agreed")
    return True


def _replay_apply_npc_answer(conn, args):
    """A held NPC answer re-run after a restart (ruler_mind saves the retry as data)."""
    return apply_npc_answer(conn, args["visit_id"], args.get("decider") or None)


try:
    from db import ruler_mind as _rm_reg
    _rm_reg.register_handler("visits.apply_npc_answer", _replay_apply_npc_answer)
except Exception as _rm_exc:      # the module still loads without the registry
    print(f"[visits] held-answer handler not registered: {_rm_exc}")


# ===========================================================================
# Layer-B commoner cross-town / cross-county kin trips & travel stays
# ===========================================================================

def _place_chain_ids(conn, loc_id):
    """Climb CONTAINS -> (county_id, place_id, place_name, house_id)."""
    cur = str(loc_id or "")
    county_id = place_id = place_name = house_id = ""
    for _ in range(7):
        if not cur:
            break
        row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type, l.name", {"id": cur})
        if not row:
            break
        ltype, lname = str(row[0] or ""), str(row[1] or "")
        if ltype == "Structure" and not house_id:
            house_id = cur
        if ltype in ("Settlement", "Village", "Hamlet", "Fortification") and not place_id:
            place_id, place_name = cur, lname
        if ltype == "County":
            county_id = cur
            break
        up = _one(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode {id: $id}) "
                        "RETURN p.id ORDER BY p.id LIMIT 1", {"id": cur})
        cur = str(up[0] or "") if up else ""
    return county_id, place_id, place_name, house_id


_NEAR_CO_MEMO = {"key": None, "cos": frozenset()}


def _player_near_counties(conn, today_ord=None):
    """Player's seat/current counties plus immediate adjacent counties (<= 2 road hops),
    memoised per (conn, day, player_loc) so out-of-scope births/deaths stay cheap."""
    from db import merchant_stay as ms, merchant_travel as mt
    ploc = ""
    try:
        prow = _one(conn, "MATCH (p:Character)-[:LOCATED_IN]->(l:LocationNode) "
                          "WHERE 'Player' IN p.roles RETURN l.id ORDER BY l.id LIMIT 1")
        ploc = str(prow[0] or "") if prow else ""
    except Exception:
        ploc = ""
    key = (id(conn), int(today_ord or 0), ploc) if today_ord is not None else None
    if key is not None and _NEAR_CO_MEMO["key"] == key:
        return set(_NEAR_CO_MEMO["cos"])
    near = set(ms.lord_counties(conn))
    if not near:
        if key is not None:
            _NEAR_CO_MEMO.update(key=key, cos=frozenset())
        return near
    hops = (mt.hop_table(conn) or {}).get("hops") or {}
    extra = set()
    for lc in list(near):
        hmap = hops.get(lc) or {}
        found = {c for c, d in hmap.items() if d is not None and int(d) <= 2}
        if not found and hmap:
            found = {c for c, _d in sorted(hmap.items(), key=lambda kv: (kv[1], kv[0]))[:3]}
        extra |= found
    res = near | extra
    if key is not None:
        _NEAR_CO_MEMO.update(key=key, cos=frozenset(res))
    return res


def _in_span_or_catchup(conn, today_ord):
    try:
        import tick_engine as _te_v
        if getattr(_te_v, "SPAN_OPEN", False):
            return True
    except Exception:
        pass
    try:
        from db import merchant_travel as mt
        clk_day = int(mt._clock(conn)[0])
        if clk_day > 0 and abs(clk_day - int(today_ord)) > 2:
            return True
    except Exception:
        pass
    return False


def maybe_dispatch_kin_visit(conn, event_kind, subject_cid, place_id, today_ord):
    """Dispatch 1 lightweight 1-2 day Layer-B kin visit (`kin_visit_run`) for a commoner
    life event (`wedding` | `birth` | `funeral` | `kin`) in the player's county or an adjacent
    county, capped at `MAX_COMMONER_KIN_TRIPS` concurrent trips. Returns the journey dict or None."""
    if conn is None or not subject_cid:
        return None
    today = int(today_ord or _today(conn))
    if _in_span_or_catchup(conn, today):
        return None
    from db import ages, journey_runtime, lieges, merchant_stay as ms, merchant_travel as mt, workplace

    econ_st, _ = mt._active_econ(conn)
    journeys = mt._journeys(conn)
    active_kv = (
        sum(1 for j in journeys if j.get("kind") in (mt.KIN_VISIT_KIND, mt.KIN_VISIT_RETURN_KIND))
        + sum(1 for s in ms._travel_stays(econ_st).values()
              if isinstance(s, dict) and s.get("kind") == mt.KIN_VISIT_KIND)
    )
    if active_kv >= MAX_COMMONER_KIN_TRIPS:
        return None

    ev_k = str(event_kind or "kin").strip().lower()
    if ev_k not in ("wedding", "birth", "funeral", "kin"):
        ev_k = "kin"
    subj = str(subject_cid)
    srow = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name, coalesce(c.home_id, ''), coalesce(c.is_noble, false)", {"c": subj})
    if not srow or bool(srow[2]):
        return None
    subj_name, subj_home = str(srow[0] or "kin"), str(srow[1] or "")
    sloc_r = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
                        "RETURN l.id ORDER BY l.id LIMIT 1", {"c": subj})
    sloc = str(sloc_r[0] or "") if sloc_r else ""
    dst_county, dst_place, dst_name, dst_house = _place_chain_ids(conn, place_id or sloc or subj_home)
    if not dst_house and (subj_home or sloc):
        _hc, _hp, _hn, _hh = _place_chain_ids(conn, subj_home or sloc)
        if _hh and (not dst_place or _hp == dst_place):
            dst_house = _hh
        if not dst_place and _hp:
            dst_county, dst_place, dst_name = _hc, _hp, _hn
    if not dst_county or not dst_place:
        return None
    near = _player_near_counties(conn, today_ord=today)
    if near and dst_county not in near:
        return None

    # Living close kin (parent, child, sibling — siblings include shared DEAD parents from kin_web).
    cands = {}
    def _rec(row, rel, prio):
        kcid = str(row[0] or "")
        if not kcid or kcid == subj:
            return
        if kcid not in cands or prio < cands[kcid][0]:
            cands[kcid] = (prio, rel, row)

    for r in _rows(
            conn, "MATCH (k:Character)-[:IS_PARENT_OF]->(:Character {id: $c}) "
                  "WHERE coalesce(k.is_dead, false) = false AND coalesce(k.is_noble, false) = false "
                  "RETURN DISTINCT k.id, k.name, k.dob, k.roles, coalesce(k.home_id, ''), "
                  "coalesce(k.gaoled_until_day, 0), coalesce(k.outlawed, false) ORDER BY k.id",
            {"c": subj}):
        _rec(r, "parent", 0)
    for r in _rows(
            conn, "MATCH (:Character {id: $c})-[:IS_PARENT_OF]->(k:Character) "
                  "WHERE coalesce(k.is_dead, false) = false AND coalesce(k.is_noble, false) = false "
                  "RETURN DISTINCT k.id, k.name, k.dob, k.roles, coalesce(k.home_id, ''), "
                  "coalesce(k.gaoled_until_day, 0), coalesce(k.outlawed, false) ORDER BY k.id",
            {"c": subj}):
        _rec(r, "child", 1)
    pids = sorted(
        {r[0] for r in _rows(conn, "MATCH (p:Character)-[:IS_PARENT_OF]->(:Character {id: $c}) "
                                   "RETURN DISTINCT p.id ORDER BY p.id", {"c": subj}) if r and r[0]}
        | {r[0] for r in _rows(conn, "MATCH (:Character {id: $c})-[:IS_CHILD_OF]->(p:Character) "
                                     "RETURN DISTINCT p.id ORDER BY p.id", {"c": subj}) if r and r[0]}
    )
    if pids:
        for r in _rows(
                conn, "MATCH (p:Character)-[:IS_PARENT_OF]->(k:Character) "
                      "WHERE p.id IN $pids AND k.id <> $c AND coalesce(k.is_dead, false) = false "
                      "AND coalesce(k.is_noble, false) = false "
                      "RETURN DISTINCT k.id, k.name, k.dob, k.roles, coalesce(k.home_id, ''), "
                      "coalesce(k.gaoled_until_day, 0), coalesce(k.outlawed, false) ORDER BY k.id",
                {"pids": pids, "c": subj}):
            _rec(r, "sibling", 2)
    if not cands:
        return None

    away = journey_runtime.travelling_cids(journeys) | ms.staying_cids(econ_st) | live_cids(conn)
    today_date = datetime.date.fromordinal(max(1, today))
    dst_node = mt.road_node_for(conn, dst_house or dst_place, county_hint=dst_county)
    if not dst_node:
        return None

    ordered = sorted(
        cands.items(),
        key=lambda kv: (kv[1][0], _h01(f"kinvis|{ev_k}|{subj}|{today}|{kv[0]}"), kv[0]),
    )
    existing_ids = {j.get("trip_id") for j in journeys}
    for kcid, (_prio, rel, r) in ordered:
        _id, _kname, dob, roles_raw, k_hid, gaoled, outlawed = r
        roles = list(roles_raw or [])
        if (kcid in away or "Player" in roles or ms.ROLE in roles
                or int(gaoled or 0) > today or bool(outlawed)):
            continue
        if dob is None:
            continue
        d_dob = dob.date() if hasattr(dob, "date") else dob
        age = today_date.year - d_dob.year - ((today_date.month, today_date.day) < (d_dob.month, d_dob.day))
        if ages.is_minor(age):
            continue
        if lieges.is_ruler(conn, kcid) or mt._is_prisoner(conn, kcid):
            continue
        kloc_r = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
                            "RETURN l.id ORDER BY l.id LIMIT 1", {"c": kcid})
        kloc = str(kloc_r[0] or "") if kloc_r else ""
        k_home_loc = workplace.home_loc_of(conn, kcid, fallback_sid=k_hid or kloc)
        k_county, k_place, k_place_name, _k_house = _place_chain_ids(conn, k_home_loc or kloc)
        if not k_place or k_place == dst_place:
            continue
        src_node = mt.road_node_for(conn, k_home_loc or k_place, county_hint=k_county)
        if not src_node or src_node == dst_node:
            continue
        if _crosses_siege(conn, k_home_loc or k_place, dst_house or dst_place, today):
            continue
        row = mt.build_trip_row(
            conn, kcid, mt.KIN_VISIT_KIND, src_node, dst_node, today,
            home_loc=k_home_loc or src_node,
            meta={"event_kind": ev_k, "subject_cid": subj, "kin_cid": subj,
                  "kin_name": subj_name, "kin_rel": rel, "host_house": dst_house,
                  "origin_county": k_county, "origin_name": k_place_name,
                  "dest_name": dst_name},
            existing_ids=existing_ids,
        )
        if row is not None:
            journeys.append(row)
            mt._save_journeys(conn, journeys)
            return row
    return None


def _monastery_room(conn, mon_sid, want):
    keys = {"church": ("_church", "church", "chapel", "grounds_chapel"),
            "dormitory": ("_dormitory", "dormitory", "sleeping", "cells", "hospice"),
            "refectory": ("_refectory", "refectory", "dining", "feast")}.get(want, ())
    fb = None
    for rid, rname, raw in _rows(
            conn, "MATCH (:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
                  "WHERE r.type = 'Room' RETURN r.id, r.name, coalesce(r.blob, '') ORDER BY r.id", {"s": str(mon_sid)}):
        try: b = json.loads(raw) if raw else {}
        except Exception: b = {}
        toks = f"{b.get('plan_key', '')} {b.get('room_role', '')} {rname or ''}".lower()
        if any(k in toks for k in keys): return str(rid)
        if want == "dormitory" and str(b.get("room_role") or "").lower() == "chamber" and fb is None: fb = str(rid)
    return fb or str(mon_sid)


def staying_place_for(conn, cid, hour_f, econ_st=None):
    """Return `(loc_id, activity_label)` for a staying pilgrim or commoner kin visitor
    (`econ_st['travel_stays']`), else `None` (so staying merchants continue into merchant schedule)."""
    if not conn or not cid:
        return None
    try:
        from db import merchant_stay as ms, merchant_travel as mt
        st = econ_st if isinstance(econ_st, dict) else mt._active_econ(conn)[0]
        stay = ms.travel_stay_of(st, cid)
        if not stay or not ms._free_to_travel(conn, cid)[1]:
            return None
        if hour_f is None:
            h = (mt._clock(conn)[1] % 1440) / 60.0
        else:
            h = float(hour_f) % 24.0
        kind = str(stay.get("kind") or "")
        dst = str(stay.get("dst_sid") or "")
        base = str(stay.get("base_sid") or dst)
        inn = str(stay.get("inn_sid") or base)
        meta = stay.get("meta") or {}
        if kind == mt.PILGRIM_KIND:
            mon = str(stay.get("monastery_sid") or "")
            if mon:
                if h >= 21.5 or h < 6.0: return (_monastery_room(conn, mon, "dormitory"), "Asleep")
                if (6.0 <= h < 12.0) or (14.0 <= h < 17.5): return (_monastery_room(conn, mon, "church"), "At the shrine")
                if 19.0 <= h < 21.5: return (_monastery_room(conn, mon, "refectory"), "At table")
                return (mon, "On pilgrimage")
            church = str(stay.get("church_sid") or base)
            if h >= 21.5 or h < 6.0:
                return (inn or base, "Asleep") if (inn or base) else None
            if (6.0 <= h < 12.0) or (14.0 <= h < 17.5):
                return (church or base, "At the shrine") if (church or base) else None
            if 19.0 <= h < 21.5:
                return (inn or base, "At table") if (inn or base) else None
            return (dst or base, "On pilgrimage") if (dst or base) else None
        if kind == mt.KIN_VISIT_KIND:
            host_h = str(meta.get("host_house") or base)
            if h >= 21.5 or h < 6.5:
                return (host_h or inn or base, "Asleep") if (host_h or inn or base) else None
            if (6.5 <= h < 10.0) or (16.5 <= h < 21.5):
                return (host_h or base, "Visiting kin") if (host_h or base) else None
            return (dst or host_h or base, "Visiting kin") if (dst or host_h or base) else None
    except Exception:
        return None
    return None
