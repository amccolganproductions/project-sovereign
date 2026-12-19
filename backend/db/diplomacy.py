"""
diplomacy — the courier spine every diplomatic act rides (Realm Statecraft,
wave 1; plans/realm-statecraft.md Laws, Chips, 1.4/1.6, Decisions 11).

THE LAW (war_declare's header, the M5 law): an INSTRUMENT is LEGAL STATE with a
day fuse; the letter is only its vehicle. The instrument lives in
GameState.diplomacy_state (this module is its ONE writer):

    {"instruments": {id: inst}, "pending": [id, ...], "cursor": day_ord}

and later waves add keys, so load/save tolerate anything missing.

    inst = {id, kind, from_cid, from_title, to_cid, to_title, payload,
            sent_day, arrive_day, state: riding|arrived|answered|void,
            answer: None|str, reply_of: None|id, letter_id: '',
            arrived_day, safe_conduct: True}

SAFE-CONDUCT. A diplomatic instrument rides under a herald's safe-conduct, so a
closed war border never stops it. That is ensured by CONSTRUCTION: the fuse is
`courier_days`, which asks the route engine for the mounted road time and
nothing else. It never builds a journey row (`noble_travel._build_trip` marks
each border with `travel_model.realm_stance`, and `post_engine._dispatch_rider`
holds the mail at the nook when one is 'closed'), never calls
`war_engine.stance`, and never travels through post_engine's rider. The letter
that carries the instrument is minted already DELIVERED (or terminal), so the
post's dispatcher, which only moves 'queued' mail, never sees it either.

POST-COMMIT LETTERS. Nothing here mints a letter inside a transaction. `send`
and `answer` and `daily_step` return LETTER DESCRIPTORS
(`{"sender", "recipient", "body", "intent", "instrument_id", "deliver"}`);
`after_commit(conn, descriptors)` mints them (post_engine.create_letter,
origin='instrument') once the state is durable. A rolled-back send therefore
leaves no letter.

NO CANNED VOICE. The text of an instrument is `narrate(conn, inst)`: fixed
NARRATION of its terms in the third person, never a soul's first-person line.

REPLAY-SAFE. Ids are keyed (crc32), the daily step reads only the day it is
given, and its cursor is monotonic: a replayed earlier day is a no-op.
"""
import contextlib
import json
import math
import threading
import zlib

from db import pass_memo

RIDING_MIN_PER_DAY = 480          # travel_model.RIDING_MINUTES_PER_DAY
MOUNTED_UNITS_PER_DAY = 150.0     # travel_routing: 18.75 units/h x 8 h
MIN_COURIER_DAYS = 1

# kind -> {"arrive", "answers", "on_answer", "narrate"}
_KINDS = {}
# kind -> fn(conn, ident) -> loc_id   (hosts, later waves)
_LOCATORS = {}
_engine_cache = {}

# PAPERS KNOWN ON ARRIVAL (2026-10-19): the lord must not "just know" a paper
# whose letter has not reached him. A letter in one of these states has NOT
# yet been in his hand (queued at a far nook, on a courier's back, or lying
# sealed on his desk): the lord-facing readers pass known_only=True and skip it.
# A sealed letter in his hand is not yet read either (Argon review): its
# terms are known once he breaks the seal, so Before You and the Letters
# window agree (the window shows it sealed until then).
LETTER_UNKNOWN_STATES = ("queued", "in_transit", "delivered_room",
                         "delivered_hand", "collected")
# Papers that come BY HAND: the courier walks up to the lord (post_engine's
# urgent lane), not the desk. A call to arms; the liege's summons is minted
# by war_engine with the same blob flag.
URGENT_KINDS = ("call_to_arms",)

SUMMONS_PREFIX = "summons:"
SUMMONS_LABELS = {
    "answer_call": "Answer the call",
    "send_banners": "Send the banners",
    "beg_off": "Beg off, paying scutage",
    "refuse": "Refuse the call",
}


# ---------------------------------------------------------------- small reads

def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _crc(s):
    return zlib.crc32(s.encode()) & 0xFFFFFFFF


def _today(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    return row[0].toordinal() if row and row[0] else 0


def player_id(conn):
    row = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                     "RETURN c.id ORDER BY c.id")
    return row[0] if row else None


def _name(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": cid})
    return (row[0] if row and row[0] else "") or ""


def _title_name(conn, tid):
    if not tid:
        return ""
    row = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.name", {"t": tid})
    return (row[0] if row and row[0] else "") or ""


def _knows(conn, viewer, cid):
    try:
        from db import name_knowledge
        return bool(name_knowledge.knows_name(conn, viewer, cid))
    except Exception:
        return True


def label_of(conn, viewer, cid):
    """A name only as the viewer knows it."""
    if not cid:
        return "no one"
    if viewer and cid != viewer and not _knows(conn, viewer, cid):
        return "a name unknown to you"
    return _name(conn, cid) or "a name unknown to you"


# ---------------------------------------------------------------------- state

def ensure_schema(conn):
    """DDL: never call it inside a transaction."""
    if conn.__dict__.get("_sov_ddl_diplomacy"):
        return
    try:
        from db import schema
        schema.ensure_migrations(conn)
        conn.__dict__["_sov_ddl_diplomacy"] = True
    except Exception:
        pass


@pass_memo.memo("diplomacy.state_raw", r"\bdiplomacy_state\b")
def _read_state_raw_db(conn):
    try:
        row = _one(conn, "MATCH (g:GameState) RETURN g.diplomacy_state")
    except Exception:
        ensure_schema(conn)
        row = _one(conn, "MATCH (g:GameState) RETURN g.diplomacy_state")
    return row[0] if row and row[0] else ""


def _read_state_raw(conn):
    from db import council_session as _cs_dp
    return _cs_dp.memo(("diplomacy_state_raw", id(conn)), lambda: _read_state_raw_db(conn))


def load_state(conn):
    raw = _read_state_raw(conn)
    st = {}
    if raw:
        try:
            st = json.loads(raw)
        except Exception:
            st = {}
    if not isinstance(st, dict):
        st = {}
    if not isinstance(st.get("instruments"), dict):
        st["instruments"] = {}
    if not isinstance(st.get("pending"), list):
        st["pending"] = []
    try:
        st["cursor"] = int(st.get("cursor") or 0)
    except Exception:
        st["cursor"] = 0
    return st


def _merge_side(st, *extra):
    """What an inner door wrote to diplomacy_state while THIS copy was held (an
    'Offer a post' seal inside an arrive, a mind-lane acceptance, a herald seal)
    rides on the instrument as `_side` (contracts._carry_post_effects). This copy
    is the one about to be saved over that write, so every save merges it in: the
    ONE place, whichever door (arrive, edit, edit_instrument, a herald's own
    save) is holding the stale copy."""
    for inst in list((st.get("instruments") or {}).values()) + list(extra):
        side = inst.pop("_side", None) if isinstance(inst, dict) else None
        if isinstance(side, dict):
            for key, recs in side.items():
                if isinstance(recs, dict):
                    st.setdefault(key, {}).update(recs)
                elif isinstance(recs, list):
                    dst = st.setdefault(key, [])
                    for item in recs:
                        if item not in dst:
                            dst.append(item)


def save_state(conn, st):
    from db import council_session as _cs_dp
    _merge_side(st)
    conn.execute("MATCH (g:GameState) SET g.diplomacy_state = $s",
                 {"s": json.dumps(st)})
    _cs_dp.memo_drop(("diplomacy_state_raw", id(conn)))


# ------------------------------------------------------------------- registry

def register_kind(kind, *, arrive=None, answers=None, on_answer=None,
                  narrate=None):
    """arrive(conn, inst, day) -> [descriptor]; answers(inst) -> [{id, label}];
    on_answer(conn, inst, choice, day) -> [descriptor]; narrate(conn, inst)
    -> str (fixed narration of the terms, third person)."""
    _KINDS[kind] = {"arrive": arrive, "answers": answers,
                    "on_answer": on_answer, "narrate": narrate}


def unregister_kind(kind):
    _KINDS.pop(kind, None)


def register_locator(kind, fn):
    """fn(conn, ident) -> loc_id | None. Later waves register 'host'."""
    _LOCATORS[kind] = fn


def narrate(conn, inst):
    if inst.get("kind") == "siege_herald" and "siege_herald" not in _KINDS:
        try:
            from db import siege_parley  # noqa: F401
        except Exception:
            pass
    k = _KINDS.get(inst.get("kind")) or {}
    fn = k.get("narrate")
    if fn:
        try:
            return str(fn(conn, inst) or "")
        except Exception as exc:
            print(f"[diplomacy] narrate {inst.get('kind')} failed: {exc}")
    return str((inst.get("payload") or {}).get("text") or "")


def answers_of(inst):
    k = _KINDS.get(inst.get("kind")) or {}
    fn = k.get("answers")
    if not fn:
        return []
    try:
        raw = fn(inst) if callable(fn) else fn
        out = []
        for a in (raw or []):
            if isinstance(a, dict):
                out.append({"id": str(a["id"]), "label": str(a.get("label", a["id"]))})
            elif isinstance(a, str) and a:
                out.append({"id": a, "label": a.replace("_", " ").capitalize()})
        return out
    except Exception as exc:
        print(f"[diplomacy] answers {inst.get('kind')} failed: {exc}")
        return []


# -------------------------------------------------------------------- routing

def configure(conn, route_engine=None):
    if route_engine is not None:
        _engine_cache["engine"] = route_engine


def _route_engine(conn):
    eng = _engine_cache.get("engine")
    if eng is not None:
        return eng
    for modname in ("post_engine", "noble_travel"):
        try:
            mod = __import__(f"db.{modname}", fromlist=["x"])
            eng = getattr(mod, "_route_engine" if modname == "post_engine"
                          else "_engine", None)
            if eng is not None:
                return eng
        except Exception:
            pass
    try:
        from db.travel_routing import RouteEngine
        eng = RouteEngine(conn)
        _engine_cache["engine"] = eng
        return eng
    except Exception as exc:
        print(f"[diplomacy] no route engine: {exc}")
        return None


_LOCAL_COORD_TYPES = ("Room", "Structure", "AssetPoint")


def _xy(conn, loc_id):
    """Overworld map (x, y) for loc_id. Indoor Rooms/Structures/AssetPoints store
    local interior coordinates, so climb CONTAINS up to the enclosing overworld
    node before reading (x, y)."""
    row = _one(conn, "MATCH (l:LocationNode {id: $l}) RETURN l.type, l.x, l.y",
               {"l": loc_id})
    if not row:
        return None
    cur_id, ltype, x, y = loc_id, row[0], row[1], row[2]
    fallback = (float(x), float(y)) if (x is not None and y is not None and (x or y)) else None
    seen = {cur_id}
    for _ in range(4):
        if ltype not in _LOCAL_COORD_TYPES:
            if x is not None and y is not None and (x or y):
                return float(x), float(y)
            return None
        parent = _one(
            conn,
            "MATCH (p:LocationNode)-[:CONTAINS]->(c:LocationNode {id: $l}) "
            "RETURN p.id, p.type, p.x, p.y ORDER BY p.id LIMIT 1",
            {"l": cur_id},
        )
        if not parent or not parent[0] or parent[0] in seen:
            break
        cur_id, ltype, x, y = parent[0], parent[1], parent[2], parent[3]
        seen.add(cur_id)
    if ltype not in _LOCAL_COORD_TYPES:
        if x is not None and y is not None and (x or y):
            return float(x), float(y)
        return None
    return fallback


def courier_days(conn, from_loc_id, to_loc_id):
    """Days for a mounted courier between two places: the route engine's
    mounted road time over 480 riding minutes a day, rounded up; else the
    straight line over 150 map units a day; never under one day. No border
    stance is consulted (see the module header: safe-conduct)."""
    if not from_loc_id or not to_loc_id or from_loc_id == to_loc_id:
        return MIN_COURIER_DAYS
    eng = _route_engine(conn)
    if eng is not None:
        try:
            route = eng.get_route_between(from_loc_id, to_loc_id, mode="mounted")
            if route.get("success"):
                minutes = float(route.get("total_time_minutes") or 0.0)
                if minutes > 0:
                    return max(MIN_COURIER_DAYS,
                               int(math.ceil(minutes / RIDING_MIN_PER_DAY)))
        except Exception as exc:
            print(f"[diplomacy] route failed, straight line stands: {exc}")
    a, b = _xy(conn, from_loc_id), _xy(conn, to_loc_id)
    if a and b:
        d = math.hypot(a[0] - b[0], a[1] - b[1])
        return max(MIN_COURIER_DAYS, int(math.ceil(d / MOUNTED_UNITS_PER_DAY)))
    return MIN_COURIER_DAYS


_TIER_RANK = {"Emperor": 4, "King": 3, "Duke": 2, "Count": 1}


def _seat_of(conn, cid):
    best = None
    for tid, tier in _rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->"
                                 "(t:TitleNode) RETURN t.id, t.tier", {"c": cid}):
        key = (-_TIER_RANK.get(tier or "", 0), tid)
        if best is None or key < best[0]:
            best = (key, tid)
    if best is None:
        return None
    row = _one(conn, "MATCH (t:TitleNode {id: $t})-[:CAPITAL_LOCATION]->"
                     "(l:LocationNode) RETURN l.id ORDER BY l.id", {"t": best[1]})
    return row[0] if row else None


def where_is(conn, cid, kind="soul"):
    """The place to route from/to. The player: the county under his feet on
    the road (rider_fog.viewer_county, journey-aware), else where he stands
    (his LOCATED_IN place). An NPC ruler: his seat. Other kinds (hosts, later)
    answer through register_locator."""
    if kind != "soul":
        fn = _LOCATORS.get(kind)
        return fn(conn, cid) if fn else None
    if cid and cid == player_id(conn):
        try:
            import tick_engine
            from db import rider_fog
            rows = tick_engine._positioned_journeys()
            county = rider_fog.viewer_county(conn, cid, rows)
            if county:
                on_road = any((r.get("_j") or {}).get("is_player")
                              and (r.get("_j") or {}).get("v") == 2 for r in rows)
                if on_road:
                    return county
        except Exception:
            pass
        row = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->"
                         "(l:LocationNode) RETURN l.id ORDER BY l.id", {"c": cid})
        return row[0] if row else None
    seat = _seat_of(conn, cid)
    if seat:
        return seat
    try:
        from db import post_engine
        return post_engine.place_of_char(conn, cid)
    except Exception:
        return None


# ----------------------------------------------------------------------- send

def _new_id(st, kind, from_cid, to_cid, sent_day):
    seq = 0
    while True:
        iid = f"ins_{_crc(f'{kind}|{from_cid}|{to_cid}|{sent_day}|{seq}'):08x}"
        if iid not in st["instruments"]:
            return iid
        seq += 1


def _siege_of(conn, loc, cid, day_ord):
    from db import war_leaguer as _wl
    hit = _wl.besieged_at(conn, loc, day_ord) if loc else None
    if hit or not cid:
        return hit
    row = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"c": cid})
    return _wl.besieged_at(conn, row[0], day_ord) if row and row[0] and row[0] != loc else None


def _siege_blocked(conn, from_loc, to_loc, day_ord, from_cid="", to_cid="", *, kind=""):
    try:
        if kind in ("siege_herald", "peace_offer"):
            return False
        bf = _siege_of(conn, from_loc, from_cid, day_ord)
        if kind == "host_order":
            return bool(bf)
        bt = _siege_of(conn, to_loc, to_cid, day_ord)
        return bool(bf or bt) and not (bf and bt and bf.get("fort") == bt.get("fort"))
    except Exception:
        return False


def _seal(conn, st, kind, from_cid, to_cid, payload, day_ord, *, from_title="",
          to_title="", reply_of=None, immediate=False, to_kind="soul",
          to_ident=None):
    """Build and register an instrument in `st` (no save). Returns (inst,
    letters). Shared by `send` and by an arrive hook's `spawn` descriptor
    (the reply must live in the SAME in-memory state daily_step will save)."""
    # to_kind/to_ident: an instrument bound for something that is not a soul
    # (a host in the field, 1.4) rides to where its locator says it is.
    from_loc = where_is(conn, from_cid)
    to_loc = where_is(conn, to_ident or to_cid, kind=to_kind)
    immediate = bool(immediate or kind == "siege_herald")
    days = 0 if immediate else courier_days(conn, from_loc, to_loc)
    iid = _new_id(st, kind, from_cid, to_cid, int(day_ord))
    inst = {"id": iid, "kind": kind, "from_cid": from_cid,
            "from_title": from_title or "", "to_cid": to_cid,
            "to_title": to_title or "", "payload": payload or {},
            "sent_day": int(day_ord), "arrive_day": int(day_ord) + days,
            "state": "riding", "answer": None, "reply_of": reply_of,
            "letter_id": "", "arrived_day": 0, "safe_conduct": True}
    if immediate:
        inst["in_person"] = True       # handed over face to face: known at once
    elif _siege_blocked(conn, from_loc, to_loc, day_ord, from_cid, to_cid if to_kind == "soul" else "", kind=kind):
        inst["siege_held"] = True
        inst["from_loc"], inst["to_loc"] = str(from_loc or ""), str(to_loc or "")
    st["instruments"][iid] = inst
    letters = []
    pid = player_id(conn)
    ward = False
    if from_cid and from_cid == pid:
        try:                # sealed in a child lord's name by his regent: no copy for the child
            from db import regency_rule
            ward = regency_rule.rules(conn, pid) is not None
        except Exception as exc:
            print(f"[diplomacy] regency read skipped: {exc}")
    if from_cid and from_cid == pid and not ward and not immediate:
        # his own sealed instrument: a copy in his hand to read back, born
        # terminal so the post never rides it. In-person offers (immediate=True)
        # are spoken face to face, never written letters.
        letters.append({"sender": from_cid, "recipient": to_cid,
                        "body": narrate(conn, inst), "intent": "news",
                        "instrument_id": iid, "deliver": "out"})
    if immediate:
        # handed over in person: the lord is waiting for the answer on a request thread, so a
        # ruler's model, if one is to choose, is asked right here (ruler_mind.synchronous)
        from db import ruler_mind
        with ruler_mind.synchronous():
            letters.extend(_arrive(conn, st, inst, int(day_ord)))
    return inst, letters


def send(conn, kind, from_cid, to_cid, payload, day_ord, *, from_title="",
         to_title="", reply_of=None, immediate=False, to_kind="soul",
         to_ident=None):
    """Seal an instrument and set its fuse. Writes the diplomacy state only
    (no letter): the returned inst carries a transient `letters` list of
    descriptors for `after_commit`. `immediate` arrives today (a lord who
    hands it over in person)."""
    st = load_state(conn)
    inst, letters = _seal(conn, st, kind, from_cid, to_cid, payload, day_ord,
                          from_title=from_title, to_title=to_title,
                          reply_of=reply_of, immediate=immediate,
                          to_kind=to_kind, to_ident=to_ident)
    save_state(conn, st)
    out = dict(inst)
    out["letters"] = letters
    return out


def _arrive(conn, st, inst, day):
    inst["state"] = "arrived"
    inst["arrived_day"] = int(day)
    descs = []
    if inst["kind"] == "correspondence" and "correspondence" not in _KINDS:
        try:                       # a fresh process: the kind registers on import
            from db import correspondence  # noqa: F401
        except Exception as exc:
            print(f"[diplomacy] correspondence kind unavailable: {exc}")
    k = _KINDS.get(inst["kind"]) or {}
    fn = k.get("arrive")
    if fn:
        try:
            descs.extend(fn(conn, inst, day) or [])
        except Exception as exc:
            print(f"[diplomacy] arrive {inst['kind']} failed: {exc}")
    if any(isinstance(d, dict) and d.get("hold") for d in descs):
        # HELD for a ruler's ruling (ruler_mind: the model is asked off the tick): the
        # instrument stays on the road and arrives again the next pass, which finds the ruling.
        # The hook decided nothing before it asked, so there is nothing to undo.
        inst["state"] = "riding"
        inst.pop("arrived_day", None)
        return []
    # what an arrive hook wrote to the state through a door of its own (a post
    # offered and sealed: a staged handoff, an envoy posted) is carried on the
    # instrument, because THIS copy of the state is the one that gets saved
    _merge_side(st, inst)
    # An arrive hook may SPAWN a reply: {"spawn": {kind, from_cid, to_cid,
    # payload, from_title, to_title, reply_of}}. It is sealed into THIS state
    # (a hook that called send() would have its write overwritten by the
    # caller's save). Its letters ride the returned descriptors.
    sealed = []
    for d in descs:
        sp = d.get("spawn") if isinstance(d, dict) else None
        if not sp:
            sealed.append(d)
            continue
        try:
            _i, ls = _seal(conn, st, sp["kind"], sp["from_cid"], sp["to_cid"],
                           sp.get("payload") or {}, int(day),
                           from_title=sp.get("from_title", ""),
                           to_title=sp.get("to_title", ""),
                           reply_of=sp.get("reply_of"))
            sealed.extend(ls)
        except Exception as exc:
            print(f"[diplomacy] spawn {sp.get('kind')} failed: {exc}")
    descs = sealed
    if inst.get("state") == "void":
        return descs        # the hook found it moot: no pending, no letter
    pid = player_id(conn)
    if inst.get("to_cid") and inst["to_cid"] == pid:
        # A CHILD LORD UNDER A REGENT (regency_rule): the regent decides what comes for him; the
        # instrument is HELD - no pending ask, no letter on his desk. He hears of it as news,
        # in the regent's digest letter.
        try:
            from db import regency_rule
            if regency_rule.holds(conn, inst):
                inst["regent_hold"] = True
                regency_rule.on_held(conn, inst)
                return [d for d in descs
                        if not (d.get("deliver") == "in" and d.get("recipient") == pid)]
        except Exception as exc:
            print(f"[diplomacy] regency hold skipped: {exc}")
        if answers_of(inst):
            if inst["id"] not in st["pending"]:
                st["pending"].append(inst["id"])
        # The letter is the vehicle: it lands in the lord's chamber now.
        if not any(d.get("instrument_id") == inst["id"] and d.get("deliver") == "in"
                   for d in descs):
            descs.append({"sender": inst["from_cid"], "recipient": pid,
                          "body": narrate(conn, inst), "intent": "news",
                          "instrument_id": inst["id"], "deliver": "in"})
    return descs


KEEP_DAYS = 180     # answered/void instruments are remembered this long


def _prune(st, day_ord):
    """Keep the blob small: forget old finished instruments (deterministic
    by the day given)."""
    for iid in sorted(st["instruments"]):
        i = st["instruments"][iid]
        if i.get("kind") == "correspondence" and i.get("state") != "riding":
            # NPC<->NPC correspondence (db/correspondence.py) is delivered by
            # its arrive hook and its gist kept in its own ring: never held
            # here (one Kuzu string; at ~60 letters a week it would swell).
            del st["instruments"][iid]
            continue
        if i.get("state") in ("answered", "void"):
            done = int(i.get("answered_day") or i.get("arrived_day") or i.get("sent_day") or 0)
            if day_ord - done > KEEP_DAYS:
                del st["instruments"][iid]
    env = st.get("envoys")
    if isinstance(env, dict):
        for eid in sorted(env):
            e = env[eid] or {}
            if e.get("state") not in ("posted", "recalling") \
                    and day_ord - int(e.get("ended") or 0) > KEEP_DAYS:
                del env[eid]


def _peace_war_over(conn, inst):
    """True when a peace offer's war has ended (or is gone) by other means."""
    try:
        from db import peace_terms
        w = peace_terms._war_any(conn, (inst.get("payload") or {}).get("war_id", ""))
    except Exception as exc:
        print(f"[diplomacy] war_over check skipped: {exc}")
        return False
    return (not w) or w.get("status") == "ended"


def _captive_demand_stale(conn, inst):
    """True when a ransom_demand/price_demand's captive is no longer held by that captor."""
    p = inst.get("payload") or {}
    cid, ctop = str(p.get("cid") or ""), str(p.get("captor_top") or inst.get("from_title") or "")
    if not cid or not ctop:
        return False
    try:
        from db import dungeon
        fn = getattr(dungeon, "is_prisoner_of", None)
        if fn is not None:
            return not bool(fn(conn, cid, ctop))
        edge = dungeon.edge_of(conn, cid)
        return (not edge) or edge[0] != ctop
    except Exception as exc:
        print(f"[diplomacy] captive_stale check skipped: {exc}")
        return False


def _tourney_invite_stale(conn, inst, day_ord=None):
    """True when a tourney_invite's tournament has passed, finished, or been cancelled/answered."""
    p = inst.get("payload") or {}
    today = int(day_ord if day_ord is not None else _today(conn))
    tday = int(p.get("day_ord") or 0)
    if tday > 0 and today > tday:
        return True
    tid = str(p.get("tourney_id") or "")
    if not tid:
        return False
    try:
        from db import tournaments as _trn
        rec = (_trn._load(conn).get("tourneys") or {}).get(tid)
        if not rec or rec.get("done") or rec.get("phase") in ("done", "cancelled"):
            return True
        to_cid = str(inst.get("to_cid") or "")
        if to_cid and to_cid == _trn._pid(conn) and rec.get("player_answer") in ("yes", "no"):
            return True
    except Exception as exc:
        print(f"[diplomacy] tourney_invite_stale check skipped: {exc}")
    return False


def _void_ghost_peace(conn, st, day_ord):
    """Void every pending peace_offer whose war is over (A1.5), stale
    ransom_demand/price_demand whose captive is no longer held, and expired
    tourney_invite instruments. In `st`."""
    for iid in list(st["pending"]):
        inst = st["instruments"].get(iid)
        if not inst or inst.get("state") != "arrived":
            continue
        ik = inst.get("kind")
        why = ("war_over" if ik in ("peace_offer", "kings_peace") and _peace_war_over(conn, inst)
               else "not_captive" if ik in ("ransom_demand", "price_demand") and _captive_demand_stale(conn, inst)
               else "tourney_expired" if ik == "tourney_invite" and _tourney_invite_stale(conn, inst, day_ord)
               else "")
        if why:
            inst["state"] = "void"
            inst["void_why"] = why
            inst["answered_day"] = int(day_ord)
            st["pending"].remove(iid)


def daily_step(conn, day_ord, events=None):
    """Arrivals for every day crossed (monotonic cursor: today or earlier is
    a no-op). State commits first; the letters mint after it."""
    day_ord = int(day_ord)
    st = load_state(conn)
    cur = st["cursor"]
    if cur >= day_ord:
        return []
    if cur == 0:
        cur = day_ord - 1
    # No transaction of ours: the state is ONE statement, written last, so an
    # exception before it leaves nothing half-done. (An explicit ROLLBACK of a
    # JSON-blob UPDATE over ~1.5 KB wedges the row in Kuzu 0.11.3 with a
    # write-write conflict for good - found 2026-10-13 - so we never roll back.)
    descs = []
    for d in range(cur + 1, day_ord + 1):
        due = sorted((i for i in st["instruments"].values()
                      if i.get("state") == "riding"
                      and int(i.get("arrive_day") or 0) <= d),
                     key=lambda i: (int(i["arrive_day"]), i["id"]))
        for inst in due:
            ikind = str(inst.get("kind") or "")
            if (ikind not in ("siege_herald", "peace_offer") and not inst.get("in_person")
                    and _siege_blocked(conn, inst.get("from_loc") or where_is(conn, inst.get("from_cid")),
                                       inst.get("to_loc") or where_is(conn, inst.get("to_cid")), d,
                                       inst.get("from_cid") or "", inst.get("to_cid") or "", kind=ikind)):
                inst["siege_held"] = True
                inst["arrive_day"] = d + 1
                continue
            inst.pop("siege_held", None)
            descs.extend(_arrive(conn, st, inst, d))
    # Resident envoys (2.2): recalls that reached them, expulsions, the
    # month's refresh and the AI's postings - in THIS state, saved below.
    try:
        _envoys_step(conn, st, day_ord, since=cur)
    except Exception as exc:
        print(f"[diplomacy] envoys step skipped: {exc}")
    # The carriers (C6): every report whose road is done lands - on THIS state,
    # which is saved below (a write through diplomacy.edit would be overwritten).
    try:
        from db import carriers
        carriers.daily_step(conn, day_ord, st=st)
    except Exception as exc:
        print(f"[diplomacy] carriers step skipped: {exc}")
    _void_ghost_peace(conn, st, day_ord)
    _prune(st, day_ord)
    st["cursor"] = day_ord
    save_state(conn, st)
    after_commit(conn, descs, events)
    # A child lord's regent decides what reached him (regency_rule): after the state is saved,
    # because its answers go back through answer(), which loads and saves the state itself.
    try:
        from db import regency_rule
        regency_rule.daily(conn, day_ord)
    except Exception as exc:
        print(f"[diplomacy] regent's day skipped: {exc}")
    # one-shot events whose ruler's ruling was HELD (a letter read in view): redone now that
    # nothing is held in memory (ruler_mind.retry_when_ready)
    try:
        from db import ruler_mind
        ruler_mind.drain(conn)
    except Exception as exc:
        print(f"[diplomacy] held rulings skipped: {exc}")
    return descs


# ----------------------------------------------------------------- the answer

def letter_known(conn, letter_id):
    """True when the lord KNOWS the paper whose letter is `letter_id`: no
    letter at all (a legacy paper), a letter that has gone from the world,
    or one that has reached his hand (delivered_hand, collected, read...).
    False while it is queued, on a courier's back, or sealed on his desk."""
    if not letter_id:
        return True
    try:
        from db import post_engine as pe
        letter = pe.load_letter(conn, letter_id)
    except Exception as exc:
        print(f"[diplomacy] letter_known {letter_id} skipped: {exc}")
        return True
    if not letter:
        return True
    return (letter.get("state") or "") not in LETTER_UNKNOWN_STATES


def inst_known(conn, inst):
    """Does the lord know this instrument? In person, or its letter reached him."""
    if inst.get("in_person"):
        return True
    return letter_known(conn, inst.get("letter_id") or "")


def mark_letter_read(conn, letter_id):
    """Answering a paper reads its letter: an unread letter leaves the lord's
    unread count. Only touches a letter still in an unread state."""
    if not letter_id:
        return False
    try:
        from db import post_engine as pe
        letter = pe.load_letter(conn, letter_id)
        if not letter or (letter.get("state") or "") not in (
                "delivered_hand", "delivered_room", "collected"):
            return False
        now_m = pe._now_abs(conn)
        if letter.get("state") == "delivered_room":
            pe.set_state(conn, letter, "read", read_minute=now_m)
            return True
        pe.set_state(conn, letter, "read", drop_room="", read_minute=now_m)
        return True
    except Exception as exc:
        print(f"[diplomacy] mark_letter_read {letter_id} skipped: {exc}")
        return False


def open_paper(conn, inst_id):
    """The paper reaches the lord and he opens it (the Span's wake): its
    letter into his hand, read. A summons by its war's letter. Returns the
    letter id it opened, or ''."""
    lid = ""
    if str(inst_id).startswith(SUMMONS_PREFIX):
        try:
            from db import war_engine as we
            lid = (we.summons_state(conn) or {}).get("letter") or ""
        except Exception as exc:
            print(f"[diplomacy] open_paper summons skipped: {exc}")
    else:
        inst = load_state(conn)["instruments"].get(inst_id) or {}
        lid = inst.get("letter_id") or ""
    if not lid:
        return ""
    from db import post_engine as pe
    letter = pe.load_letter(conn, lid)
    if not letter or (letter.get("state") or "") not in LETTER_UNKNOWN_STATES:
        return ""
    pid = pe._player_id(conn)
    if pid:
        pe._give_to_player(conn, letter, pid, state="read", read_minute=pe._now_abs(conn))
    else:
        pe.set_state(conn, letter, "read", drop_room="", read_minute=pe._now_abs(conn))
    return lid


def _summons_view(conn, known_only=False):
    try:
        from db import war_engine as we
        s = we.summons_state(conn, known_only=known_only)
    except Exception:
        return None
    if not s or s.get("answer") or int(s.get("due_day") or 0) < _today(conn):
        return None     # answered, or the muster has closed
    return s


NOTE_MAX = 240     # the lord's line beneath his seal, as instrument_cover's


def answer(conn, inst_id, choice, day_ord=None, note="", reply_letter_id=""):
    """The player's answer. Validates the choice, runs on_answer, marks the
    instrument answered and drops it from pending. When `reply_letter_id` is
    passed (sealed by post_api.send_letter), player-sent 'out' descriptors are
    skipped so no duplicate outgoing letter is minted."""
    if day_ord is None:
        day_ord = _today(conn)
    note = " ".join(str(note or "").split())[:NOTE_MAX]
    reply_letter_id = str(reply_letter_id or "")
    if str(inst_id).startswith(SUMMONS_PREFIX):
        s = _summons_view(conn)
        if not s or SUMMONS_PREFIX + s["war_id"] != inst_id:
            return {"ok": False, "reason": "no such summons stands", "lines": []}
        if choice not in SUMMONS_LABELS:
            return {"ok": False, "reason": "no such answer", "lines": []}
        from db import war_engine as we
        r = we.player_answer(conn, choice, note=note, reply_letter_id=reply_letter_id)
        return {"ok": bool(r.get("ok")), "reason": r.get("reason", ""),
                "lines": list(r.get("lines") or []),
                "reply_letter_id": r.get("reply_letter_id", reply_letter_id)}
    st = load_state(conn)
    inst = st["instruments"].get(inst_id)
    if not inst:
        return {"ok": False, "reason": "no such instrument", "lines": []}
    if inst.get("state") != "arrived":
        return {"ok": False, "reason": ("already answered"
                                        if inst.get("state") == "answered"
                                        else "it has not arrived"),
                "lines": []}
    if choice not in [a["id"] for a in answers_of(inst)]:
        return {"ok": False, "reason": "no such answer", "lines": []}
    descs, lines, extra = [], [], {}
    try:
        fn = (_KINDS.get(inst["kind"]) or {}).get("on_answer")
        if fn:
            out = list(fn(conn, inst, choice, int(day_ord)) or [])
            if any(d.get("refused") for d in out):
                # the answer could not be given (a dowry his coffers cannot meet, OPEN_ITEMS
                # L2256): the instrument stays arrived and pending, nothing saved, answerable later
                rl = [d["line"] for d in out if "line" in d]
                return {"ok": False, "reason": rl[0] if rl else "it cannot be answered so",
                        "lines": rl}
            for d in out:
                if isinstance(d, dict):
                    for k in ("succession", "game_over", "moved"):
                        if d.get(k) is not None:
                            extra[k] = d[k]
                (lines.append(d["line"]) if "line" in d and "sender" not in d
                 else descs.append(d))
        inst["state"] = "answered"
        inst["answer"] = choice
        inst["answered_day"] = int(day_ord)
        pid = player_id(conn)
        if reply_letter_id:
            inst["reply_letter_id"] = reply_letter_id
            descs = [d for d in descs if not (isinstance(d, dict) and d.get("deliver") == "out" and d.get("sender") == pid)]
        if note:
            inst["answer_note"] = note
            # The line rides on the letter that carries his answer, beneath
            # his seal, in the covering line's own form (instrument_cover).
            for d in ([] if reply_letter_id else descs):
                if d.get("sender") == pid and d.get("recipient") != pid:
                    body = str(d.get("body") or "").rstrip()
                    d["body"] = (f"{body}\n\nBeneath the seal, in the lord's "
                                 f"own hand: “{note}”")
                    break
        if inst_id in st["pending"]:
            st["pending"].remove(inst_id)
        save_state(conn, st)      # one statement, last: nothing to roll back
    except Exception as exc:
        print(f"[diplomacy] answer failed: {exc}")
        return {"ok": False, "reason": "the clerks dropped the seal", "lines": []}
    mark_letter_read(conn, inst.get("letter_id"))   # answered = read
    after_commit(conn, descs)
    res = {"ok": True, "lines": lines, "answer": choice,
           "reply_letter_id": reply_letter_id}
    res.update(extra)
    return res


def void(conn, inst_id, why=""):
    """Void an instrument still riding or awaiting an answer (a later fate
    made it moot: the captive died, was freed, was given another fate). It
    leaves the pending list; nothing is minted. Returns True when voided."""
    st = load_state(conn)
    inst = st["instruments"].get(inst_id)
    if not inst or inst.get("state") not in ("riding", "arrived"):
        return False
    inst["state"] = "void"
    inst["void_why"] = str(why or "")
    inst["answered_day"] = _today(conn)
    if inst_id in st["pending"]:
        st["pending"].remove(inst_id)
    save_state(conn, st)
    return True


def pending_for(conn, pid, known_only=False):
    """[{inst_id, kind, from_name, from_title_name, arrived_day, line,
    answers:[{id,label}]}] — instruments awaiting the lord, plus the war
    summons as a read-only adapter. known_only=True keeps only the papers
    the lord KNOWS (their letter reached him, or they came in person, or
    they have no letter): the lord-facing readers use it. The default keeps
    every pending instrument (span_engine's wakes, the probes)."""
    st = load_state(conn)
    out = []
    for iid in st["pending"]:
        inst = st["instruments"].get(iid)
        if not inst or inst.get("state") != "arrived" or inst.get("to_cid") != pid:
            continue
        if inst.get("kind") in ("peace_offer", "kings_peace") and _peace_war_over(conn, inst):
            continue        # the war ended by other means: no ghost terms
        if inst.get("kind") in ("ransom_demand", "price_demand") and _captive_demand_stale(conn, inst):
            continue        # captive no longer held: no ghost demand
        if inst.get("kind") == "tourney_invite" and _tourney_invite_stale(conn, inst):
            continue        # tournament passed, done, cancelled, or answered
        if known_only and not inst_known(conn, inst):
            continue        # its letter has not reached him: he cannot know it
        lid = inst.get("letter_id") or ""
        out.append({"inst_id": iid, "kind": inst["kind"],
                    "from_name": label_of(conn, pid, inst["from_cid"]),
                    "from_title_name": _title_name(conn, inst.get("from_title")),
                    # whose seal it bears (heraldry P3): the title's arms
                    "from_cid": inst.get("from_cid") or "",
                    "from_title_id": inst.get("from_title") or "",
                    "letter_id": lid,
                    "unread": bool(lid) and not inst_known(conn, inst),
                    "arrived_day": int(inst.get("arrived_day") or 0),
                    "payload": inst.get("payload") or {},
                    "line": narrate(conn, inst), "answers": answers_of(inst)})
    s = _summons_view(conn, known_only=known_only)
    if s:
        side_name = s["atk_name"] if s.get("side") == "attacker" else s["def_name"]
        slid = s.get("letter") or ""
        out.append({"inst_id": SUMMONS_PREFIX + s["war_id"], "kind": "summons",
                    "from_cid": s.get("from_cid") or "",
                    "from_name": s.get("from_name") or "your liege",
                    "from_title_name": s.get("from_title_name") or "",
                    "from_title_id": s.get("from_title_id") or "",
                    "letter_id": slid,
                    "unread": bool(slid) and not letter_known(conn, slid),
                    "arrived_day": 0,
                    "line": (f"The banners of {side_name} are called to muster; "
                             f"{int(s['days_left'])} days remain to answer."),
                    "answers": [{"id": k, "label": v}
                                for k, v in SUMMONS_LABELS.items()]})
    return out


# ------------------------------------------------------------- minting letters

def after_commit(conn, descriptors, events=None):
    """Mint the letters of committed instruments. Each one guarded; returns
    the letter ids. A descriptor: sender, recipient, body, intent,
    instrument_id, deliver: 'in' (lands in the lord's chamber) | 'out' (his
    own copy, terminal) | '' (left as minted)."""
    ids = []
    for d in descriptors or []:
        try:
            lid = _mint(conn, d)
            if lid:
                ids.append(lid)
        except Exception as exc:
            print(f"[diplomacy] letter skipped: {exc}")
    return ids


def _mint(conn, d):
    from db import post_engine as pe
    if not d.get("sender") or not d.get("recipient"):
        return None
    lid = pe.create_letter(conn, d["sender"], d["recipient"], d.get("body", ""),
                           intent=d.get("intent", "news"), signed=True,
                           origin="instrument")
    if not lid:
        return None
    letter = pe.load_letter(conn, lid)
    if letter is None:
        return lid
    letter["instrument_id"] = d.get("instrument_id", "")
    letter["narration"] = True
    if d.get("deed_ids"):
        # The Word: deeds the letter makes known, learned on READING it
        # (post_api.read_letter) - a call to arms carries its war's.
        letter["deed_ids"] = list(d["deed_ids"])
    mode = d.get("deliver", "")
    pid = pe._player_id(conn)
    inst0 = (load_state(conn)["instruments"].get(d.get("instrument_id"))
             if d.get("instrument_id") else None) or {}
    to_lord = mode == "in" and d["recipient"] == pid
    in_person = bool(to_lord and inst0.get("in_person"))
    urgent_nook = None
    if to_lord and not in_person and inst0.get("kind") in URGENT_KINDS:
        # BY HAND (2026-10-19): an urgent paper is not dropped on the desk. It
        # waits QUEUED in the post nook of the lord's own seat, flagged urgent,
        # and the courier walks it up to him (the herald's travel is already
        # in the instrument's delivery day).
        try:
            seat = pe.place_of_char(conn, pid)
            urgent_nook = pe.post_nook(conn, seat) if seat else None
            if urgent_nook:
                letter.update({"urgent": True, "from_place": seat,
                               "to_place": seat})
        except Exception as exc:
            print(f"[diplomacy] urgent nook skipped: {exc}")
            urgent_nook = None
    pe.save_letter(conn, {**letter, "id": lid})
    if urgent_nook:
        pe._place_item(conn, lid, urgent_nook)
    elif in_person:
        pe._give_to_player(conn, letter, pid, state="delivered_hand")
    elif mode == "in" and d["recipient"] == pid:
        bed = pe.desk_room_of(conn, pid)   # his writing desk (the bed if none)
        if bed:
            pe._deliver_room(conn, letter, bed, None)
        else:
            pe._give_item(conn, lid, pid)
            pe.set_state(conn, letter, "delivered_hand", drop_room="")
    elif mode == "out":
        pe._detach_item(conn, lid)
        pe.set_state(conn, letter, "read", drop_room="")
    if d.get("instrument_id"):
        st = load_state(conn)
        inst = st["instruments"].get(d["instrument_id"])
        if inst is not None and not inst.get("letter_id") and mode == "in":
            inst["letter_id"] = lid
            save_state(conn, st)
        # The sender's own line beneath the seal (wave 3, 3.4): model-written
        # on the ambient slot, or none (db/instrument_cover.py).
        if inst is not None and mode == "in" and d["recipient"] == pid:
            try:
                from db import instrument_cover
                instrument_cover.queue(conn, lid, inst, d.get("body", ""))
            except Exception as exc:
                print(f"[diplomacy] covering line skipped: {exc}")
    return lid


def set_cover(conn, iid, text):
    """The sender's covering line onto an instrument's payload (wave 3, 3.4;
    written by instrument_cover once the model has answered). This module
    stays the ONE writer of diplomacy_state."""
    if not iid or not text:
        return False
    st = load_state(conn)
    inst = st["instruments"].get(iid)
    if inst is None:
        return False
    inst.setdefault("payload", {})["cover"] = str(text)
    save_state(conn, st)
    return True


def edit(conn, fn):
    """Load the state, let `fn(st)` change it in memory, save it in ONE
    statement, return what fn returned (deed reactions P3: the contract a
    match instrument carries - db/contracts.py - is changed only through
    here, so this module stays the ONE writer of diplomacy_state). fn must
    not itself save the state (its write would be overwritten); an exception
    in fn leaves nothing saved."""
    st = load_state(conn)
    out = fn(st)
    save_state(conn, st)
    return out


def edit_instrument(conn, iid, fn):
    """edit() for one instrument: fn(inst, st) -> result. None (and nothing
    saved) when there is no such instrument."""
    st = load_state(conn)
    inst = st["instruments"].get(iid)
    if inst is None:
        return None
    out = fn(inst, st)
    save_state(conn, st)
    return out


def match_state(conn, **updates):
    """Matchmaking's small store (wave 3, matches.py): diplomacy_state["match"]
    = {month, player_day} - the AI month cursor (monotonic) and the day of the
    last AI proposal to the lord. This module stays the ONE writer of
    diplomacy_state, so matches.py asks here. With keyword updates it merges
    and saves; without, it only reads. Returns a copy."""
    st = load_state(conn)
    m = st.get("match")
    if not isinstance(m, dict):
        m = {}
    if updates:
        m = {**m, **{k: int(v) for k, v in updates.items()}}
        st["match"] = m
        save_state(conn, st)
    return dict(m)


EMBASSY_BONUS = 0.10     # a proposal's acceptance, while the embassy is fresh


def note_embassy(conn, from_cid, to_tid, day_ord, until_day):
    """A successful embassy from `from_cid` to the realm `to_tid` (Realm
    Statecraft 2.2): wave 3's proposals read the bonus while it stands.
    Stored here (this module the one writer of diplomacy_state); POST-COMMIT
    only (officer_missions.daily_step)."""
    if not from_cid or not to_tid:
        return
    st = load_state(conn)
    emb = st.get("embassies")
    if not isinstance(emb, dict):
        emb = st["embassies"] = {}
    for k in sorted(emb):
        if int((emb[k] or {}).get("until") or 0) < int(day_ord):
            del emb[k]
    emb[f"{from_cid}|{to_tid}"] = {"day": int(day_ord), "until": int(until_day),
                                   "bonus": EMBASSY_BONUS}
    save_state(conn, st)


def embassy_bonus(conn, from_cid, to_tid, day_ord=None):
    """The proposal bonus a standing embassy gives (0.0 when none)."""
    day_ord = _today(conn) if day_ord is None else int(day_ord)
    e = (load_state(conn).get("embassies") or {}).get(f"{from_cid}|{to_tid}")
    if not e or int(e.get("until") or 0) < day_ord:
        return 0.0
    return float(e.get("bonus") or 0.0)


# ------------------------------------------------------------ resident envoys
# Realm Statecraft 2.2. diplomacy_state["envoys"] = {eid: envoy}, this module
# its ONE writer:
#   {"id", "cid", "by", "by_top", "to_cid", "to_top", "home_fort",
#    "dest_fort", "since", "state": posted|recalling|recalled|expelled|dead,
#    "recall_inst", "ended", "physical"}
# A household soul posted as a guest at their seat (noble_travel's errand
# stay, tagged with the envoy id, never auto-returned), a monthly stipend
# (officer_missions.month_step's Envoys line), the realm KNOWN while he is
# there (refreshed monthly), expelled on war or when their opinion of his
# lord falls below ENVOY_EXPEL_OPINION, recalled by post. The AI posts too.

ENVOY_MAX = 3
ENVOY_STIPEND = 60              # pence a month, each
ENVOY_KNOWN_DAYS = 45           # the refresh outlasts a month
ENVOY_EXPEL_OPINION = -40
AI_ENVOY_P = 0.02               # a ruler's monthly chance
AI_ENVOY_CAP = 1                # AI envoys posted world-wide a month
# An AI envoy's term (orchestrator, at the W2-F merge): one posted to the
# lord's hall held a guest chamber for ever - the chamber house arrest and
# visiting lords need. Its own house recalls it after a year and a keyed
# 0-180 days; the lord's own envoys stay until he recalls them.
AI_ENVOY_TERM_DAYS = 365
AI_ENVOY_TERM_JITTER = 180
_ENVOY_LIVE = ("posted", "recalling")

# --- C6 W2: the chancellor's span, the six tasks, the report cadence -----
# ENVOY_MAX stays exported (old imports); the real limit is envoy_max_of():
# what a chancellor can keep instructed - his own diplomacy, no hard cap.
ENVOY_REPORT_DAYS = 30          # a resident envoy writes home this often
ENVOY_LOYALTY_OFFSET = 15       # ...and his heart is weighed half a period later
GIFT_MIN_D = 120                # carry_gifts: the least worth sending (pence)
SOUND_BONUS_DAYS = 90           # a sounded match / alliance bonus lasts this long
CONTINUE_GRACE_DAYS = 14        # (+ twice the road) before an unanswered task idles
SUGGEST_LIFE_DAYS = 21
TASK_DAYS = {"improve_relations": 45, "carry_gifts": 20, "befriend_courtier": 40,
             "sound_out_match": 25, "sound_out_alliance": 25, "ransom_captive": 20,
             "sow_discord": 30, "suborn_vassal": 35}
TASK_DC = {"improve_relations": 10, "carry_gifts": 8, "befriend_courtier": 11,
           "sound_out_match": 10, "sound_out_alliance": 11, "ransom_captive": 12,
           "sow_discord": 12, "suborn_vassal": 13}
ENVOY_TASKS = ("improve_relations", "carry_gifts", "befriend_courtier",
               "sound_out_match", "sound_out_alliance", "ransom_captive")
TASKS = tuple(TASK_DAYS)
TASK_LABELS = {"improve_relations": "Improve relations", "carry_gifts": "Carry gifts",
               "befriend_courtier": "Befriend a courtier",
               "sound_out_match": "Sound out a match",
               "sound_out_alliance": "Sound out an alliance",
               "ransom_captive": "Treat for a captive's ransom",
               "sow_discord": "Sow discord",
               "suborn_vassal": "Suborn a vassal"}
# bf1104-b: what an officer says an envoy is FOR, per task (fixed narration, not a soul's voice).
ENVOY_PURPOSE = {
    "improve_relations": "to keep your name at the court of {court}",
    "carry_gifts": "to carry your gifts to the court of {court}",
    "befriend_courtier": "to win friends among the courtiers of {court}",
    "sound_out_match": "to sound out a match with the court of {court}",
    "sound_out_alliance": "to sound out an alliance with the court of {court}",
    "ransom_captive": "to treat for a captive's ransom at the court of {court}",
    "sow_discord": "to sow discord at the court of {court}",
    "suborn_vassal": "to turn the court of {court} against its liege",
}


def envoy_purpose(task, court):
    return ENVOY_PURPOSE.get(task or "improve_relations", ENVOY_PURPOSE["improve_relations"]).format(
        court=court or "that court")


_POOL_PHRASES = {"noble": "a noble of your hall", "clerk": "one of your clerks",
                 "chaplain": "one of your chaplains", "knight": "one of your household knights"}


def station_phrase(conn, cid):
    """Where a hall soul stands, as an officer would say it ('one of your clerks')."""
    from db.household_generator import role_key_of
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles, coalesce(c.is_noble, false)",
               {"c": cid})
    if not row:
        return "of your hall"
    return _POOL_PHRASES.get(_envoy_pool(list(row[0] or []), bool(row[1]), role_key_of), "of your hall")


_CLERK_TOKENS = ("clerk", "town clerk", "city clerk", "scribe", "scholar", "notary")
_POOL_LABELS = {"noble": "Noble", "clerk": "Clerk", "chaplain": "Chaplain",
                "knight": "Household Knight"}


def _envoys(st):
    e = st.get("envoys")
    if not isinstance(e, dict):
        e = st["envoys"] = {}
    return e


# menus-perf P1: ONE request's envoy facts. The council book asks "would 'Offer a post' (envoy) take
# this soul?" of every candidate through offer_eligibility.one (never shortcut: its guards are the
# point), and each ask walked envoy_post_for -> every realm court x _envoy_gate -> envoy_max_of (~900
# calls, 4 s). Nothing in that walk writes, so the facts that do not depend on the candidate - state,
# graph, the lord's envoys and span, the courts that would receive one, the hall's candidate ids - are
# computed once and held here, thread-local, for the span of the `with` only (cleaned in finally; an
# other-thread or other-connection caller never sees it). Same shape as noble_lodging.facts_pass.
_EP = threading.local()


def _pass_for(conn, lord_id=None):
    ctx = getattr(_EP, "ctx", None)
    if ctx is None or ctx["conn"] is not conn:
        return None
    if lord_id is not None and ctx["lord"] != lord_id:
        return None
    return ctx


class _PassCtx(dict):
    """The facts of one envoy_pass, each read on FIRST use (a pass opened for a target who never
    reaches an envoy question costs no diplomacy queries). The fills run with the pass switched
    off so they are the real, uncached reads."""

    def __missing__(self, key):
        prev = getattr(_EP, "ctx", None)
        _EP.ctx = None
        try:
            if key == "st":
                v = load_state(self["conn"])
            elif key == "g":
                v = _om()._graph(self["conn"])
            elif key == "envoys":
                v = envoys_of(self["conn"], self["lord"], self["st"])
            elif key == "cids":
                v = envoy_cids(self["conn"], self["st"])
            elif key == "max":
                v = int(envoy_max_of(self["conn"], self["lord"]))
            elif key == "today":
                v = _today(self["conn"])
            else:
                raise KeyError(key)
        finally:
            _EP.ctx = prev
        self[key] = v
        return v


@contextlib.contextmanager
def envoy_pass(conn, lord_id, st=None, g=None, span=None):
    """Hold the envoy facts of `lord_id` for the block (read-only work only: nothing inside may
    post, recall or otherwise change an envoy, a title holder or a war). Whatever is not given
    (st, g, span) and the envoys / cids are read when first asked for."""
    prev = getattr(_EP, "ctx", None)
    ctx = _PassCtx(conn=conn, lord=lord_id, courts={}, cand_ids=None)
    if st is not None:
        ctx["st"] = st
    if g is not None:
        ctx["g"] = g
    if span is not None:
        ctx["max"] = int(span)
    _EP.ctx = ctx
    try:
        yield ctx
    finally:
        _EP.ctx = prev


def open_envoy_courts(conn, st, lord_id, g, day=None):
    """[court dict] - the realm courts that would receive an envoy of `lord_id` now (the
    officer_missions._realm_targets 'embassy' list, in its order, minus those _envoy_gate refuses).
    [] when the lord already keeps all the envoys his chancellor can instruct. The span and his
    envoys are read once, not once per court. envoy_post_for reads this; so may
    household_roles.eligible_posts_for. Within a pass the courts are held per day."""
    ctx = _pass_for(conn, lord_id)
    day_ord = (ctx["today"] if ctx is not None else _today(conn)) if day is None else int(day)
    if ctx is not None and (g is None or ("g" in ctx and ctx["g"] is g)) and (
            st is None or ("st" in ctx and ctx["st"] is st)):   # `in`: never builds a lazy value to compare
        if day_ord not in ctx["courts"]:
            ctx["courts"][day_ord] = _open_envoy_courts(conn, ctx["st"], lord_id, ctx["g"], day_ord)
        return list(ctx["courts"][day_ord])
    if g is None:
        g = _om()._graph(conn)
    return _open_envoy_courts(conn, st if st is not None else load_state(conn), lord_id, g, day_ord)


def _open_envoy_courts(conn, st, lord_id, g, day=None):
    envs = envoys_of(conn, lord_id, st)
    mx = envoy_max_of(conn, lord_id)
    if len(envs) >= mx:
        return []
    day_ord = _today(conn) if day is None else int(day)
    return [t for t in _om()._realm_targets(conn, lord_id, "embassy", g, {"missions": []}, day_ord)
            if not _envoy_gate(conn, st, lord_id, t["id"], g, envs=envs, span=mx)]


def envoys_of(conn, by_cid, st=None):
    """The sender's envoys still abroad (posted or being recalled), sorted."""
    ctx = _pass_for(conn, by_cid)
    if ctx is not None and (st is None or ("st" in ctx and st is ctx["st"])):
        return [dict(e) for e in ctx["envoys"]]
    st = st if st is not None else load_state(conn)
    return sorted((dict(e) for e in _envoys(st).values()
                   if e.get("by") == by_cid and e.get("state") in _ENVOY_LIVE),
                  key=lambda e: (int(e.get("since") or 0), e["id"]))


def envoy_cids(conn, st=None):
    ctx = _pass_for(conn)
    if ctx is not None and (st is None or ("st" in ctx and st is ctx["st"])):
        return set(ctx["cids"])
    st = st if st is not None else load_state(conn)
    return {e.get("cid") for e in _envoys(st).values()
            if e.get("state") in _ENVOY_LIVE}


def _om():
    from db import officer_missions
    return officer_missions


def envoy_candidates(conn, pid, st=None, check_offers=False):
    """[{"cid", "name", "pool", "diplomacy_word", "loyalty_hint"}] - the
    souls of his HALL he could post (the fort he sits in): a noble of the
    household, a clerk / scholar / tutor / advisor, an unseated chaplain or
    priest, a household knight - grown, free, landless, on no council, not
    captive, not on the road, not already abroad. Real (named) souls come
    first. Town clerks and priests outside the hall are NOT here: they are
    asked through 'Offer a post' (they owe him no journey). `pool` is one of
    noble|clerk|chaplain|knight; `diplomacy_word` is the lord's own reading
    of the man's skill ('' unless he has seen it; NPC rulers get ''), and
    `loyalty_hint` a word for the man's regard of the lord."""
    om = _om()
    fort = om._fort_of(conn, pid)
    if not fort:
        return []
    try:
        from db.roster import fort_roster
        roster = fort_roster(conn, fort, deep=True)
    except Exception:
        return []
    ids = sorted({r["id"] for r in roster
                  if r["id"] != pid and "Player" not in (r.get("roles") or [])})
    if not ids:
        return []
    busy = envoy_cids(conn, st)
    try:
        from db import noble_travel
        busy |= noble_travel.away_cids(conn)
    except Exception:
        pass
    from db import dungeon
    from db.household_generator import role_key_of
    landed = {r[0] for r in _rows(
        conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
              "WHERE c.id IN $ids RETURN DISTINCT c.id", {"ids": ids})}
    held = {r[0] for r in _rows(
        conn, "MATCH (c:Character)-[:PRISONER_OF]->(t:TitleNode) "
              "WHERE c.id IN $ids RETURN DISTINCT c.id", {"ids": ids})}
    out = []
    for cid, name, noble, council, roles, ph in _rows(
            conn, "MATCH (c:Character) WHERE c.id IN $ids "
                  "AND NOT coalesce(c.is_dead, false) RETURN c.id, c.name, "
                  "coalesce(c.is_noble, false), coalesce(c.council_of, ''), "
                  "c.roles, coalesce(c.is_placeholder, false) "
                  "ORDER BY c.id", {"ids": ids}):
        if council or cid in busy or cid in landed or cid in held:
            continue          # a landed man keeps his own hall
        pool = _envoy_pool(roles, noble, role_key_of)
        if not pool:
            continue
        if dungeon._minor(conn, cid):
            continue
        out.append({"cid": cid, "name": name or "", "pool": pool,
                    "pool_label": _POOL_LABELS[pool], "_ph": bool(ph)})
    out.sort(key=lambda c: (c["_ph"], c["cid"]))      # named souls first
    pid_player = player_id(conn)
    for c in out:
        c.pop("_ph", None)
        word = ""
        if pid == pid_player:
            try:
                from db import skills
                if skills.knows_skill(conn, pid, c["cid"], "diplomacy"):
                    word = skills.skill_word(
                        "diplomacy", skills.skill_of(conn, c["cid"], "diplomacy"))
            except Exception:
                word = ""
        c["diplomacy_word"] = word
        op = om.rel(conn, c["cid"], pid, "opinion")
        c["loyalty_hint"] = ("devoted" if op >= 30 else "loyal" if op >= 10
                             else "uncertain" if op > -15 else "disaffected")
    if check_offers and pid == pid_player:
        out = offerable_envoys(conn, pid, out)
    return out


def envoy_offerable(conn, pid, cid, cache=None):
    """bf1104-b: would 'Offer a post' (envoy) take this soul? Never suggest one it would then refuse
    (the card used to fail with 'Already in household service'). ONE soul at a time: each ask walks
    offer eligibility, which reads envoy_pool_ok -> envoy_candidates (check_offers=False, so it never
    recurses) - asking it for every candidate inside envoy_candidates made every daily pass n^2
    (envoy_tasks_probe and contract_probe ran past 600 s). Callers check only what they show/pick."""
    if cache is not None and cid in cache:
        return cache[cid]
    from db import offer_eligibility
    try:
        ok = bool(offer_eligibility.one(conn, pid, cid, "household_service",
                                        detail={"post": "envoy"}).get("ok"))
    except Exception:
        ok = True
    if cache is not None:
        cache[cid] = ok
    return ok


def offerable_envoys(conn, pid, cands, limit=None):
    """The candidates 'Offer a post' would take, in order, stopping at `limit`."""
    keep = []
    for c in cands:
        if limit is not None and len(keep) >= limit:
            break
        if envoy_offerable(conn, pid, c["cid"]):
            keep.append(c)
    return keep


def envoy_pool_ok(conn, lord_id, target_id):
    """True when `target_id` may be posted abroad as an envoy of `lord_id`: a noble, a clergyman, or a
    soul of the hall's envoy pools. household_roles.eligible_posts_for reads this hook (getattr).
    Recursion-free: never asks offer eligibility."""
    from db import household_roles
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_noble, false), c.roles",
               {"c": target_id})
    if not row:
        return False
    if row[0] or household_roles._is_chaplain(list(row[1] or [])):
        return True
    ctx = _pass_for(conn, lord_id)
    if ctx is not None:
        if ctx["cand_ids"] is None:
            ctx["cand_ids"] = {c["cid"] for c in envoy_candidates(conn, lord_id, check_offers=False)}
        return target_id in ctx["cand_ids"]
    return target_id in {c["cid"] for c in envoy_candidates(conn, lord_id, check_offers=False)}


def envoy_post_for(conn, lord_id, target_id):
    """The 'envoy' post dict (household_roles._post shape, with `targets`) the lord could offer
    `target_id`, or None - the same gate eligible_posts_for applies to its envoy family, for the one
    case that walk skips (an attendant named envoy: a reassignment)."""
    from db import household_roles
    om2 = _om()
    if target_id in envoy_cids(conn):
        return None
    if not envoy_pool_ok(conn, lord_id, target_id):
        return None
    if len(envoys_of(conn, lord_id)) >= envoy_max_of(conn, lord_id):
        return None
    ctx = _pass_for(conn, lord_id)
    if ctx is not None:
        courts = open_envoy_courts(conn, ctx["st"], lord_id, ctx["g"])   # g is never None here
    else:
        g = om2._graph(conn)
        courts = open_envoy_courts(conn, load_state(conn), lord_id, g, _today(conn))
    tids = [t["id"] for t in courts]
    if not tids:
        return None
    post = household_roles._post("envoy", "envoy", "Envoy", "Envoy", "diplomacy",
                                 fort_id=household_roles.fort_of(conn, lord_id) or "",
                                 target_tids=tids)
    post["targets"] = [{"id": t["id"], "name": t.get("name") or t["id"]} for t in courts]
    return post


def _envoy_pool(roles, noble, role_key_of):
    """Which pool a hall soul belongs to as an envoy ('' = none): the post he
    holds decides before his blood does."""
    toks = [str(r).strip().lower() for r in (roles or [])]
    key = role_key_of(roles)
    if key == "household_knight":
        return "knight"
    if key in ("advisor", "tutor", "astrologer", "antiquarian") \
            or any(t in _CLERK_TOKENS for t in toks):
        return "clerk"
    if key == "chaplain" or any(t in ("chaplain", "priest", "monk") for t in toks):
        return "chaplain"
    return "noble" if noble else ""


def envoy_max_of(conn, ruler_cid):
    """How many envoys this ruler's chancellor can keep instructed: a natural
    span of his diplomacy, not a hard cap. No chancellor seated (or held
    captive): one. diplomacy <=4 -> 1, 5-9 -> 2, 10-14 -> 3, 15-17 -> 4, 18+ -> 5."""
    ctx = _pass_for(conn, ruler_cid) if ruler_cid else None
    if ctx is not None:
        return ctx["max"]
    om = _om()
    chan = om.seat_holder(conn, ruler_cid, "chancellor") if ruler_cid else ""
    if not chan:
        return 1
    try:
        from db import dungeon
        if dungeon.edge_of(conn, chan):
            return 1
    except Exception:
        pass
    dip = om._skill(conn, chan, "diplomacy")
    return 1 if dip <= 4 else 2 if dip <= 9 else 3 if dip <= 14 \
        else 4 if dip <= 17 else 5


def _envoy_gate(conn, st, by_cid, to_tid, g, envs=None, span=None):
    """`envs` / `span` (menus-perf P1): the caller's already-read envoys_of / envoy_max_of for this
    lord - invariant across a loop over courts - so the loop does not re-read them per court."""
    om = _om()
    if envs is None:
        envs = envoys_of(conn, by_cid, st)
    if len(envs) >= (span if span is not None else envoy_max_of(conn, by_cid)):
        return "that is all the envoys the chancellor can keep instructed"
    ruler = g["holder"].get(to_tid) or ""
    if not ruler or ruler == by_cid:
        return "there is no court there to receive an envoy"
    if any(e.get("to_top") == to_tid for e in envs):
        return "an envoy of yours already sits at that court"
    mine = om._top_title_of(g, by_cid)
    if mine and om._at_war(conn, g, mine, to_tid):
        return "no envoy is received from an enemy"
    if om._rel(conn, ruler, by_cid, "opinion") < ENVOY_EXPEL_OPINION:
        return "that court would not receive him"
    return ""


def _new_envoy_id(st, by_cid, cid, day):
    seq = 0
    while True:
        eid = f"env_{_crc(f'{by_cid}|{cid}|{day}|{seq}'):08x}"
        if eid not in _envoys(st):
            return eid
        seq += 1


def _post(conn, st, by_cid, envoy_cid, to_tid, day, g, physical):
    om = _om()
    ruler = g["holder"].get(to_tid) or ""
    home = om._fort_of(conn, envoy_cid) or om._fort_of(conn, by_cid)
    dest = om._seat_fort(conn, ruler)
    if not home or not dest:
        return None, "no road can be found to that court"
    eid = _new_envoy_id(st, by_cid, envoy_cid, day)
    road = None
    if physical:
        try:
            from db import noble_travel
            road = noble_travel.start_errand(envoy_cid, _name(conn, envoy_cid),
                                             home, dest, eid, host_cid=ruler)
        except Exception as exc:
            print(f"[diplomacy] envoy road not built: {exc}")
    # Read it from the errand's own result BEFORE the days fallback below
    # overwrites `road` (a built road is a count of day legs, never None).
    road_built = bool(physical and road is not None)
    if road is None:
        road = courier_days(conn, home, dest)
    _envoys(st)[eid] = {
        "id": eid, "cid": envoy_cid, "by": by_cid,
        "by_top": om._top_title_of(g, by_cid), "to_cid": ruler, "to_top": to_tid,
        "home_fort": home, "dest_fort": dest, "since": int(day),
        "arrive_day": int(day) + int(road), "state": "posted",
        "recall_inst": "", "ended": 0, "physical": bool(physical),
        "road_built": road_built}
    _task_fields(_envoys(st)[eid])
    return eid, int(road)


def post_envoy(conn, by_cid, envoy_cid, to_tid, day_ord=None):
    """The lord posts a household soul as his resident envoy at a court.
    -> {"ok", "reason", "lines", "envoy_id"}."""
    day = _today(conn) if day_ord is None else int(day_ord)
    st = load_state(conn)
    g = _om()._graph(conn)
    why = _envoy_gate(conn, st, by_cid, to_tid, g)
    # (no offer check here: the lord posting his own man is not an 'Offer a post' - that check is
    # for what the chancellor and the book SUGGEST; envoy_tasks A2.3)
    if not why and envoy_cid not in {c["cid"] for c in envoy_candidates(conn, by_cid, st)}:
        why = "he is not free to go"
    if why:
        return {"ok": False, "reason": why, "lines": []}
    eid, road = _post(conn, st, by_cid, envoy_cid, to_tid, day, g,
                      physical=True)
    if not eid:
        return {"ok": False, "reason": road, "lines": []}
    save_state(conn, st)
    who = _name(conn, envoy_cid) or "Your envoy"
    court = _title_name(conn, to_tid) or "that court"
    return {"ok": True, "reason": "", "envoy_id": eid,
            "lines": [f"{who} rides to take up residence at the court of "
                      f"{court}; the road is {road} day{'s' if road != 1 else ''}."]}


def recall_envoy(conn, by_cid, envoy_id, day_ord=None):
    """Recalled by POST: the letter rides to him; a second recall refused."""
    day = _today(conn) if day_ord is None else int(day_ord)
    st = load_state(conn)
    e = _envoys(st).get(envoy_id)
    if not e or e.get("by") != by_cid:
        return {"ok": False, "reason": "no such envoy", "lines": []}
    if e.get("state") == "recalling":
        return {"ok": False, "reason": "a rider is already on the road to him",
                "lines": []}
    if e.get("state") != "posted":
        return {"ok": False, "reason": "he is no longer abroad", "lines": []}
    inst = send(conn, "envoy_recall", by_cid, e["cid"],
                {"envoy_id": envoy_id, "to_top": e.get("to_top") or ""}, day,
                to_kind="envoy", to_ident=envoy_id)
    st = load_state(conn)
    e = _envoys(st)[envoy_id]
    e["state"] = "recalling"
    e["recall_inst"] = inst["id"]
    save_state(conn, st)
    after_commit(conn, inst.get("letters") or [])
    n = max(0, int(inst["arrive_day"]) - day)
    return {"ok": True, "reason": "", "arrive_day": int(inst["arrive_day"]),
            "lines": [f"The letter of recall rides; it should reach him in {n} "
                      f"day{'s' if n != 1 else ''}."]}


def _locate_envoy(conn, envoy_id):
    e = _envoys(load_state(conn)).get(envoy_id) or {}
    if e.get("physical"):
        try:
            from db import noble_travel
            v = noble_travel.errand_of(envoy_id)["visit"]
            if v and v.get("dest"):
                return v["dest"]
        except Exception:
            pass
    if _today(conn) >= int(e.get("arrive_day") or 0):
        return e.get("dest_fort") or None
    return e.get("home_fort") or None


def _envoy_recall_narrate(conn, inst):
    pid = player_id(conn)
    who = label_of(conn, pid, inst.get("to_cid"))
    by = "You" if inst.get("from_cid") == pid else label_of(conn, pid,
                                                             inst.get("from_cid"))
    court = _title_name(conn, (inst.get("payload") or {}).get("to_top")) \
        or "the court where he resides"
    return f"{by} call{'' if by == 'You' else 's'} {who} home from {court}."


def envoy_news(conn, envoy):
    """The envoy's news by courier: model-written or SILENT. The prompt is
    the orchestrator's; until it exists the seam returns silence."""
    return None


def release_envoy_posts(conn, cid, day_ord=None):
    """A soul wedded away from his lord's household holds no resident post:
    every live envoy post of his ends (this module is the blob's one writer).
    Returns how many were ended."""
    day = _today(conn) if day_ord is None else int(day_ord)
    st = load_state(conn)
    n = 0
    for e in sorted(_envoys(st).values(), key=lambda x: x["id"]):
        if e.get("cid") == cid and e.get("state") in _ENVOY_LIVE:
            _end_envoy(conn, e, "recalled", day)
            n += 1
    if n:
        save_state(conn, st)
    return n


def _end_envoy(conn, e, state, day):
    e["state"] = state
    e["ended"] = int(day)
    _refund_gift(conn, e, day)
    if e.get("physical"):
        try:
            from db import noble_travel
            noble_travel.end_errand(e["id"], day)
        except Exception as exc:
            print(f"[diplomacy] envoy {e['id']} road home not built: {exc}")


def _expel_day(day_ord, e):
    """The expulsion check is weekly (the finance weekday) for AI envoys
    nobody sees, daily for the lord's own and for those in his hall."""
    pid_side = e.get("physical")
    return bool(pid_side) or int(day_ord) % 7 == 3


def _task_fields(e):
    """Give an envoy record its task fields (an old record gets them lazily):
    the task he is on, its target and argument, when it began and falls due,
    whether the lord's leave is awaited, how the last ended, and whether he
    has been turned."""
    e.setdefault("task", "improve_relations")
    e.setdefault("task_target", "")
    e.setdefault("task_arg", {})
    e.setdefault("task_started_day", int(e.get("arrive_day") or e.get("since") or 0))
    if "task_due_day" not in e:
        e["task_due_day"] = int(e["task_started_day"]) + TASK_DAYS.get(e["task"], 45)
    e.setdefault("task_pending", None)
    e.setdefault("awaiting_continue", False)
    e.setdefault("awaiting_since", 0)
    e.setdefault("last_outcome", "")
    e.setdefault("defected", "")
    e.setdefault("turned_by", "")
    e.setdefault("gift_held", 0)
    return e


def _bump_rel(conn, table, a, b, delta):
    """Nudge a's OPINION_OF / TRUST_OF b by delta (clamped +-100)."""
    if not a or not b or not delta:
        return
    if table == "OPINION_OF":
        from db import finance_engine as fe
        fe._bump_opinion(conn, a, b, int(delta))
        return
    try:
        row = _one(conn, "MATCH (a:Character {id: $a})-[r:TRUST_OF]->"
                         "(b:Character {id: $b}) RETURN r.score", {"a": a, "b": b})
        if row is not None:
            conn.execute("MATCH (a:Character {id: $a})-[r:TRUST_OF]->"
                         "(b:Character {id: $b}) SET r.score = $s",
                         {"a": a, "b": b,
                          "s": max(-100, min(100, int(row[0] or 0) + int(delta)))})
        else:
            conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                         "CREATE (a)-[:TRUST_OF {score: $s}]->(b)",
                         {"a": a, "b": b, "s": max(-100, min(100, int(delta)))})
    except Exception as exc:
        print(f"[diplomacy] trust bump skipped: {exc}")


def _traits_of(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $c}) "
                     "RETURN c.visible_traits, c.hidden_traits", {"c": cid})
    return (set(row[0] or []) | set(row[1] or [])) if row else set()


def _same_house(conn, a, b):
    from db import houses

    def _h(cid):
        r = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.dynasty, c.name, "
                       "coalesce(c.is_noble, false)", {"c": cid})
        if not r:
            return ""
        titled = bool(_one(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->"
                                 "(t:TitleNode) RETURN t.id ORDER BY t.id LIMIT 1",
                           {"c": cid}))
        return houses.house_of_row(r[0], r[1], r[2], titled=titled)
    x, y = _h(a), _h(b)
    return bool(x) and x == y


def _ctx_graph(conn, ctx):
    if ctx.get("g") is None:
        ctx["g"] = _om()._graph(conn)
    return ctx["g"]


def _ctx_war(conn, ctx):
    if ctx.get("ws") is None:
        from db import war_engine as we
        ctx["ws"] = we._load_state(conn)
    return ctx["ws"]


# ---------------------------------------------------------------- the gift

def _gift_source(conn, e, arg, by_cid):
    """Where a gift's coin comes from: the realm / title chest or the lord's
    own privy purse (the PLAYER chooses each time; an NPC ruler's is always
    his title's chest). A landless lord has only his purse."""
    pid = player_id(conn)
    want = str((arg or {}).get("gift_from") or "title")
    top = e.get("by_top") or ""
    if want == "purse" and by_cid == pid or not top:
        return ("char", by_cid)
    return ("title", top)


def _refund_gift(conn, e, day):
    """A gift the envoy still carries goes back whence it came (he was
    recalled, sent home, died, or taken)."""
    held = int(e.get("gift_held") or 0)
    if held <= 0:
        return 0
    src = e.get("gift_src") or ["char", e.get("by")]
    back = 0
    try:
        from db import purse
        back = purse.transfer(conn, ("char", e["cid"]), (src[0], src[1]), held,
                              "envoy_gift_returned", partial=True,
                              day_ord=int(day))
    except Exception as exc:
        print(f"[diplomacy] envoy gift not returned: {exc}")
    e["gift_held"] = 0
    return back


# ----------------------------------------------------------- ordering tasks

def _vassal_liege(conn, to_top, host_cid=""):
    if not to_top: return "", ""
    lrow = _one(conn, "MATCH (t:TitleNode {id: $t})-[:DE_FACTO_VASSAL_OF]->(l:TitleNode) RETURN l.id ORDER BY l.id LIMIT 1", {"t": to_top})
    if not lrow or not lrow[0]: return "", ""
    r = _one(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(l:TitleNode {id: $l}) WHERE NOT coalesce(c.is_dead, false) RETURN c.id ORDER BY c.id LIMIT 1", {"l": lrow[0]})
    return (lrow[0], r[0]) if (r and r[0] and r[0] != host_cid) else ("", "")


def _discord_target(conn, to_top, host_cid, by_cid="", foes=()):
    cands = []
    try:
        from db import alliances as _al
        for a in _al.allies_of(conn, _al.realm_key(conn, to_top)):
            rc = _al.ruler_of(conn, a)
            if rc and rc not in (host_cid, by_cid):
                s = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.military_strength, 0)", {"t": a})
                cands.append((0 if a in foes else 1, -(int(s[0]) if s else 0), a, rc))
    except Exception: pass
    ltid, lcid = _vassal_liege(conn, to_top, host_cid)
    if lcid and lcid != by_cid: cands.append((0 if ltid in foes else 2, 0, ltid, lcid))
    cands.sort()
    return (cands[0][2], cands[0][3]) if cands else ("", "")


def _sender_foes(conn, by_cid, by_top, d, ctx=None):
    foes = set()
    if not by_top: return foes
    try:
        ws = _ctx_war(conn, ctx) if ctx is not None else __import__("db.war_engine", fromlist=["_load_state"])._load_state(conn)
        amb = (ws.get("ambitions") or {}).get(by_top)
        if isinstance(amb, dict) and amb.get("target_top"): foes.add(amb["target_top"])
    except Exception: pass
    try:
        from db import finance_engine as _fe_d, realm_knowledge as _rk_d
        if int((((_fe_d._load_state(conn).get("ruler_ai") or {}).get("rulers") or {}).get(by_top) or {}).get("threat_until") or 0) > int(d):
            foes.update(ent["attacker_top"] for ent in _rk_d.intents_against(conn, by_cid, by_top, day=int(d))
                        if ent.get("level") == "sure" and ent.get("attacker_top"))
    except Exception: pass
    return foes


def _validate_task(conn, e, task, target, arg, by_cid):
    """'' when the order can be given, else the plain reason."""
    om = _om()
    if task not in TASKS:
        return "no such task"
    if task == "carry_gifts":
        gd = int((arg or {}).get("gift_d") or 0)
        if gd < GIFT_MIN_D:
            return "a gift under ten shillings is no gift"
        from db import purse
        if purse.balance(conn, _gift_source(conn, e, arg, by_cid)) < gd:
            return "that purse cannot cover the gift"
    elif task == "befriend_courtier":
        if not target or target == e.get("to_cid") or not om._alive(conn, target):
            return "name a courtier of that court"
        if om._fort_of(conn, target) != e.get("dest_fort"):
            return "he is not at that court"
    elif task == "sound_out_match":
        ours, theirs = (arg or {}).get("ours") or "", (arg or {}).get("theirs") or ""
        if not (ours and theirs and om._alive(conn, ours) and om._alive(conn, theirs)):
            return "name one of yours and one of theirs"
    elif task == "ransom_captive":
        from db import dungeon
        edge = dungeon.edge_of(conn, target) if target else None
        if not edge or edge[0] != e.get("to_top"):
            return "he is not held at that court"
    elif task in ("sow_discord", "suborn_vassal"):
        tcid = (_vassal_liege(conn, e.get("to_top"), e.get("to_cid") or "")[1] if task == "suborn_vassal"
                else _discord_target(conn, e.get("to_top"), e.get("to_cid") or "", by_cid)[1])
        if not tcid or tcid == by_cid:
            return "that court answers to no rival liege" if task == "suborn_vassal" else "that court has no ally or liege to divide"
    return ""


def _begin_task(conn, st, e, task, target, arg, d):
    """He takes the task up TODAY. A gift is handed to him from its purse now
    (the rider has reached him); if it cannot be covered he keeps to polite
    court presence instead."""
    _task_fields(e)
    arg = dict(arg or {})
    if task == "carry_gifts":
        gd = int(arg.get("gift_d") or 0)
        moved = 0
        try:
            from db import purse
            src = _gift_source(conn, e, arg, e["by"])
            moved = purse.transfer(conn, src, ("char", e["cid"]), gd,
                                   "envoy_gift_sent", day_ord=int(d)) if gd > 0 else 0
        except Exception as exc:
            print(f"[diplomacy] envoy gift not handed over: {exc}")
        if moved < gd or gd <= 0:
            task, arg, target = "improve_relations", {}, ""
        else:
            e["gift_held"], e["gift_src"] = int(moved), [src[0], src[1]]
    e["task"], e["task_target"], e["task_arg"] = task, target or "", arg
    e["task_started_day"] = int(d)
    e["task_due_day"] = int(d) + TASK_DAYS[task]
    e["awaiting_continue"] = False
    if e.get("defected") == "quiet" and task in ("sound_out_match", "sound_out_alliance",
                                                 "carry_gifts", "ransom_captive",
                                                 "sow_discord", "suborn_vassal"):
        e.setdefault("leaked", []).append({"task": task, "day": int(d)})


def _order_task(conn, st, e, task, target, arg, day, by_cid):
    """Give the order: it begins when the rider reaches him (at once if he is
    still in the hall, or already at court and the road is no distance).
    -> (ok, reason, effective_day)."""
    if e.get("state") != "posted" or e.get("defected") == "open":
        return False, "he is no longer in your service abroad", 0
    why = _validate_task(conn, e, task, target, arg, by_cid)
    if why:
        return False, why, 0
    _task_fields(e)
    arrive = int(e.get("arrive_day") or 0)
    if day <= int(e.get("since") or 0):
        eff = arrive                                   # he carries the order out
    else:
        rd = courier_days(conn, e.get("home_fort"), e.get("dest_fort")) \
            if e.get("home_fort") and e.get("dest_fort") else 0
        eff = max(arrive, day + int(rd))
    e["awaiting_continue"] = False
    if eff <= day and day >= arrive:
        _begin_task(conn, st, e, task, target, arg, day)
        e["task_pending"] = None
    else:
        e["task_pending"] = {"task": task, "target": target or "",
                             "arg": dict(arg or {}), "effective_day": int(eff),
                             "ordered_day": int(day)}
    return True, "", int(eff)


def set_envoy_task(conn, by_cid, envoy_id, task, *, target_cid="", arg=None,
                   day_ord=None):
    """The lord sets his resident envoy a task. `arg`: {"gift_d": pence,
    "gift_from": "title"|"purse"} for carry_gifts; {"ours": cid, "theirs":
    cid} for sound_out_match. `target_cid`: the courtier (befriend_courtier) or
    the captive (ransom_captive). The order rides the road: it begins when the
    rider reaches him. -> {"ok", "reason", "lines", "effective_day"}."""
    day = _today(conn) if day_ord is None else int(day_ord)
    st = load_state(conn)
    e = _envoys(st).get(envoy_id)
    if not e or e.get("by") != by_cid:
        return {"ok": False, "reason": "no such envoy", "lines": []}
    ok, why, eff = _order_task(conn, st, e, task, target_cid or "", arg or {},
                               day, by_cid)
    if not ok:
        return {"ok": False, "reason": why, "lines": []}
    save_state(conn, st)
    n = max(0, eff - day)
    return {"ok": True, "reason": "", "effective_day": eff,
            "lines": [f"The order rides to {_name(conn, e['cid']) or 'your envoy'}; "
                      + ("it will begin at once." if n == 0 else
                         f"it should reach him in {n} day{'s' if n != 1 else ''}.")]}


def continue_envoy_task(conn, by_cid, envoy_id, continue_flag, *,
                        next_task="improve_relations", target_cid="", arg=None,
                        day_ord=None):
    """Answer an envoy who awaits the lord's leave: press on with the same
    task (continue_flag True; a gift must be named again) or set `next_task`.
    The answer rides back to him. -> as set_envoy_task."""
    day = _today(conn) if day_ord is None else int(day_ord)
    st = load_state(conn)
    e = _envoys(st).get(envoy_id)
    if not e or e.get("by") != by_cid:
        return {"ok": False, "reason": "no such envoy", "lines": []}
    if not e.get("awaiting_continue") or not report_heard(conn, e.get("report_id"), st):
        return {"ok": False, "reason": "he awaits no word of yours", "lines": []}
    if continue_flag:
        task = e.get("task") or "improve_relations"
        target = target_cid or e.get("task_target") or ""
        a = dict(arg or {}) or dict(e.get("task_arg") or {})
        if task == "carry_gifts" and not (arg or {}).get("gift_d"):
            return {"ok": False, "reason": "name the gift again", "lines": []}
    else:
        task, target, a = next_task or "improve_relations", target_cid or "", dict(arg or {})
    ok, why, eff = _order_task(conn, st, e, task, target, a, day, by_cid)
    if not ok:
        return {"ok": False, "reason": why, "lines": []}
    save_state(conn, st)
    return {"ok": True, "reason": "", "effective_day": eff,
            "lines": [f"Your answer rides to {_name(conn, e['cid']) or 'your envoy'}."]}


def envoy_tasks_menu(conn, by_cid, day_ord=None):
    """What the Envoys page needs for tasks: the six tasks (days, what each
    asks), each envoy's task, due day, pending order, whether he awaits leave,
    how the last ended (a defection is NEVER shown), the purses a gift may
    come from, and the chancellor's open suggestion."""
    day = _today(conn) if day_ord is None else int(day_ord)
    st = load_state(conn)
    pid = player_id(conn)
    tasks = [{"key": k, "label": TASK_LABELS[k], "days": TASK_DAYS[k],
              "asks": {"carry_gifts": ["gift_d", "gift_from"],
                       "befriend_courtier": ["target_cid"],
                       "sound_out_match": ["ours", "theirs"],
                       "ransom_captive": ["target_cid"]}.get(k, [])}
             for k in TASKS]
    envs = []
    for e in envoys_of(conn, by_cid, st):
        _task_fields(e)
        pend = e.get("task_pending") or {}
        envs.append({"envoy_id": e["id"], "cid": e["cid"], "task": e["task"],
                     "task_label": TASK_LABELS.get(e["task"], ""),
                     "task_target": e.get("task_target") or "",
                     "started_day": int(e["task_started_day"]),
                     "due_day": int(e.get("task_due_day") or 0),
                     "pending_task": pend.get("task") or "",
                     "pending_effective_day": int(pend.get("effective_day") or 0),
                     "awaiting_continue": bool(e.get("awaiting_continue"))
                     and report_heard(conn, e.get("report_id"), st),
                     "last_outcome": (e.get("last_outcome") or "")
                     if report_heard(conn, e.get("report_id"), st) else ""})
    purses = {}
    try:
        from db import purse
        top = _om()._top_title_of(_om()._graph(conn), by_cid)
        purses = {"title_d": purse.balance(conn, ("title", top)) if top else 0,
                  "purse_d": purse.balance(conn, ("char", by_cid)),
                  "chooses": by_cid == pid}
    except Exception:
        pass
    ce = _ce(st)
    return {"tasks": tasks, "envoys": envs, "gift_min_d": GIFT_MIN_D,
            "purses": purses, "max": envoy_max_of(conn, by_cid),
            "suggestion": dict(ce["open"]) if ce.get("open") and by_cid == pid else None}


# ---------------------------------------------------------- resolving tasks

def _task_odds(conn, e, task, host):
    """(p_success, p_partial): the envoy's diplomacy against the host's
    chancellor, the host's regard of his lord and the task's difficulty. A
    task never auto-succeeds (p_success <= 0.82) nor auto-fails the other way
    (p_failure >= 0.10)."""
    om = _om()
    dip = om._skill(conn, e["cid"], "diplomacy")
    if task in ("sow_discord", "suborn_vassal"):
        dip = (dip + om._skill(conn, e["cid"], "intrigue")) / 2.0
    chan = om.seat_holder(conn, host, "chancellor")
    cdip = om._skill(conn, chan, "diplomacy") if chan else 0
    op = om.rel(conn, host, e["by"], "opinion")
    score = dip - 0.35 * cdip + op / 20.0 - (TASK_DC.get(task, 10) - 10)
    p_s = min(0.82, max(0.15, min(0.80, 0.45 + 0.04 * score)))
    p_p = min(0.25, max(0.0, 1.0 - p_s - 0.10))
    return p_s, p_p


def _lerp_gift(gd, lo, hi):
    f = max(0.0, min(1.0, (int(gd) - GIFT_MIN_D) / 1080.0))
    return lo + int(round((hi - lo) * f))


def _sound_match_read(conn, e, arg, d):
    from db import matches
    ours, theirs = arg.get("ours") or "", arg.get("theirs") or ""
    try:
        w = matches._world(conn, d)
        ok, why = matches.check(conn, w, e["by"], e["to_cid"], ours, theirs)
        if not ok:
            try:
                text = matches.rm.reason_text(why)[1]
            except Exception:
                text = str(why)
            return False, ("They cannot make this match as things stand: "
                           f"{text}.")
        p, _parts = matches.acceptance(conn, w, e["by"], e["to_cid"], ours, theirs,
                                       False, False, "envoy", d)
        return True, ("Their willingness to a match between "
                      f"{_tok(ours)} and {_tok(theirs)} stands at: "
                      f"{_om().odds_word(p)}.")
    except Exception as exc:
        print(f"[diplomacy] match sounding skipped: {exc}")
        return None, "The envoy could not judge their mind on the match."


def _sound_alliance_read(conn, e, d):
    from db import alliances
    try:
        p = alliances.alliance_p(conn, e["by"], e["to_cid"], e.get("by_top") or "",
                                 e["to_top"], d, via="envoy")
        return True, ("Their willingness to an alliance with your house stands "
                      f"at: {_om().odds_word(p)}.")
    except Exception as exc:
        print(f"[diplomacy] alliance sounding skipped: {exc}")
        return None, "The envoy could not judge their mind on an alliance."


def _tok(cid):
    from db import word
    return word.tok(cid)


def _apply_task(conn, st, e, task, outcome, host, d):
    """The result of the period, on the world. -> [plain fact sentences]."""
    ok, part = outcome == "success", outcome == "partial"
    by, cid = e["by"], e["cid"]
    court = _title_name(conn, e.get("to_top")) or "that court"
    facts = [f"{_tok(cid)} was set to {TASK_LABELS[task].lower()} at the court of "
             f"{court}; it went {'well' if ok else 'only in part' if part else 'badly'}."]
    arg = e.get("task_arg") or {}
    tgt = e.get("task_target") or ""
    if task == "improve_relations":
        delta = 8 if ok else 3 if part else -4
        _bump_rel(conn, "OPINION_OF", host, by, delta)
        if ok:
            _bump_rel(conn, "TRUST_OF", host, by, 3)
        facts.append(f"{_tok(host)} thinks "
                     + ("the better of your house." if delta > 0 else
                        "the worse of your house; the envoy gave offence at that court."))
    elif task == "carry_gifts":
        gd = int(arg.get("gift_d") or 0)
        held = int(e.get("gift_held") or 0)
        moved = 0
        if held > 0:
            try:
                from db import purse
                moved = purse.transfer(conn, ("char", cid), ("char", host), held,
                                       "envoy_gift", partial=True, day_ord=int(d))
            except Exception as exc:
                print(f"[diplomacy] envoy gift not presented: {exc}")
            e["gift_held"] = 0
        delta = _lerp_gift(gd, 10, 18) if ok else _lerp_gift(gd, 5, 9) if part else 0
        _bump_rel(conn, "OPINION_OF", host, by, delta)
        if ok:
            _bump_rel(conn, "TRUST_OF", host, by, 4)
        facts.append(f"The gift ({moved // 12}s {moved % 12}d) was "
                     + ("received gladly." if ok else "received coolly." if part else
                        "taken as a crude bribe."))
    elif task == "befriend_courtier" and tgt:
        if ok:
            _bump_rel(conn, "OPINION_OF", tgt, cid, 12)
            _bump_rel(conn, "TRUST_OF", tgt, cid, 8)
            _bump_rel(conn, "OPINION_OF", tgt, by, 6)
            e["befriended"] = {"cid": tgt, "until": int(d) + 90}
        elif part:
            _bump_rel(conn, "OPINION_OF", tgt, cid, 5)
        else:
            _bump_rel(conn, "OPINION_OF", tgt, cid, -5)
        facts.append(f"{_tok(tgt)} " + ("has become the envoy's friend." if ok else
                     "is warmer to the envoy than before." if part else "rebuffed the envoy."))
    elif task == "sound_out_match":
        willing, line = _sound_match_read(conn, e, arg, d)
        if ok or part:
            facts.append(line)
            key = f"{by}|{host}|{arg.get('ours', '')}|{arg.get('theirs', '')}"
            st.setdefault("sounded_matches", {})[key] = {
                "bonus": 10 if ok else 4, "expires_day": int(d) + SOUND_BONUS_DAYS}
        else:
            _bump_rel(conn, "OPINION_OF", host, by, -3)
            facts.append("The envoy misread their court, and your interest in the match "
                         "was noticed.")
    elif task == "sound_out_alliance":
        willing, line = _sound_alliance_read(conn, e, d)
        if ok or part:
            facts.append(line)
            st.setdefault("sounded_alliances", {})[f"{e.get('by_top') or by}|{e['to_top']}"] = {
                "bonus": 10 if ok else 4, "expires_day": int(d) + SOUND_BONUS_DAYS}
        else:
            _bump_rel(conn, "OPINION_OF", host, by, -4)
            facts.append("The overture was clumsy, and the court took note of it.")
    elif task == "ransom_captive" and tgt:
        pct = 75 if ok else 100 if part else 125
        st.setdefault("ransom_terms", {})[f"{e.get('by_top') or by}|{tgt}"] = {
            "pct": pct, "until_day": int(d) + (90 if pct <= 100 else 60)}
        facts.append(f"{_tok(host)} will treat for {_tok(tgt)} at "
                     + ("a fair price, less than the usual." if ok else
                        "the usual price." if part else
                        "a higher price than the usual, and will not hear less for a time."))
    elif task in ("sow_discord", "suborn_vassal"):
        om = _om()
        sk = max(0.0, min(1.0, (om._skill(conn, cid, "diplomacy") + om._skill(conn, cid, "intrigue")) / 40.0))
        is_sub = task == "suborn_vassal"
        _tt, tcid = (_vassal_liege(conn, e.get("to_top"), host) if is_sub
                     else _discord_target(conn, e.get("to_top"), host, by, foes=_sender_foes(conn, by, e.get("by_top") or "", d)))
        drop = (15 + int(round(sk * 9))) if is_sub else (12 + int(round(sk * 8)))
        if not tcid:
            facts.append(f"No rival bond remained at {court} to work upon.")
        elif ok or part:
            _bump_rel(conn, "OPINION_OF", host, tcid, -(drop if ok else max(8 if is_sub else 6, drop // 2)))
            if is_sub:
                _bump_rel(conn, "TRUST_OF", host, tcid, -10 if ok else -4)
                if ok:
                    frow = _one(conn, "MATCH (a:Character {id: $a})-[r:FEAR_OF]->(b:Character {id: $b}) RETURN r.score", {"a": host, "b": tcid})
                    if frow and int(frow[0] or 0) > 0:
                        conn.execute("MATCH (a:Character {id: $a})-[r:FEAR_OF]->(b:Character {id: $b}) SET r.score = $s",
                                     {"a": host, "b": tcid, "s": max(0, int(frow[0]) - 8)})
                    if om.rel(conn, host, tcid, "opinion") <= -45:
                        try: __import__("db.drama_engine", fromlist=["_ensure_flag_edge"])._ensure_flag_edge(conn, host, tcid, "IS_RIVAL")
                        except Exception: pass
            facts.append(f"{_tok(host)} was turned against {_tok(tcid)}." if is_sub
                         else f"Whispers took root; {_tok(host)} regards {_tok(tcid)} more coldly.")
        else:
            _bump_rel(conn, "OPINION_OF", host, by, -8 if is_sub else -10)
            _bump_rel(conn, "OPINION_OF" if (is_sub and tcid) else "TRUST_OF", tcid if (is_sub and tcid) else host, by, -12 if (is_sub and tcid) else -6)
            try:
                from db import deeds
                deeds.record(conn, "bribery" if is_sub else "slander", cid, partner_ids=[by], victim_id=tcid or host,
                             fort_id=e.get("dest_fort") or "", minute=int(d) * 1440 + 600, ref_id=e["id"],
                             witnesses=[x for x in (host, tcid) if x])
            except Exception as exc: print(f"[diplomacy] {task} deed skipped: {exc}")
            facts.append(f"The attempt at {court} was exposed as {'bribery' if is_sub else 'slander'}.")
    return facts


def _host_of(conn, e, ctx):
    g = _ctx_graph(conn, ctx)
    return g["holder"].get(e.get("to_top") or "") or ""


def report_heard(conn, report_id, st=None):
    """Has the lord HEARD (or read) the report that carries a task's outcome?
    Speed of word: until the carrier report is committed the outcome is known at
    the foreign court only, never to the lord (no last_outcome, no leave to
    continue). No report (an NPC lord's envoy) -> True; a voided report is never
    heard, so it stays False."""
    if not report_id:
        return True
    try:
        from db import carriers
        it = carriers.get(conn, report_id, st)
    except Exception:
        return True
    return it is None or it.get("state") == "committed"


def _dispatch_to_lord(conn, st, e, d, kind, payload):
    """An envoy's word to his lord, through the ONE carrier pipeline. A turned
    (quiet) envoy's reports go out FALSE."""
    from db import carriers
    om = _om()
    quiet = e.get("defected") == "quiet"
    to_fort = om._seat_fort(conn, e["by"]) or om._fort_of(conn, e["by"]) \
        or e.get("home_fort") or ""
    # a CHILD LORD's envoy writes to his REGENT, who rules the realm (regency_rule), not to the boy
    reader = e["by"]
    try:
        from db import regency_rule
        reader = regency_rule.decider_for(conn, e["by"])
    except Exception as exc:
        print(f"[diplomacy] regency read skipped: {exc}")
    return carriers.dispatch_report(
        conn, kind=kind, source_kind="envoy", source_cid=e["cid"],
        viewer_cid=reader, recipient_cid=reader, from_fort=e.get("dest_fort") or "",
        to_fort=to_fort, sent_day=int(d), payload=payload,
        subject_top=e.get("to_top") or "", false_report=quiet, st=st)


def _resolve_task(conn, st, e, d, ctx):
    pid = ctx["pid"]
    host = _host_of(conn, e, ctx)
    if not host:
        return
    task = e["task"]
    due = int(e["task_due_day"])
    p_s, p_p = _task_odds(conn, e, task, host)
    r = _om().h01(f"envoy_task|{e['id']}|{due}")
    outcome = "success" if r < p_s else "partial" if r < p_s + p_p else "failure"
    facts = _apply_task(conn, st, e, task, outcome, host, d)
    e["last_outcome"] = outcome
    e["task_due_day"] = 0
    if e["by"] == pid and not ctx.get("ward"):
        e["awaiting_continue"] = True
        e["awaiting_since"] = int(d)
        try:
            rd = courier_days(conn, e.get("home_fort"), e.get("dest_fort"))
        except Exception:
            rd = 0
        e["await_until"] = int(d) + CONTINUE_GRACE_DAYS + 2 * int(rd)
        _it = _dispatch_to_lord(conn, st, e, d, "envoy_task", {
            "facts": facts,
            "task_result": {"task": task, "outcome": outcome, "await_continue": True,
                            "envoy_id": e["id"]}})
        # the outcome stays on the carrier until it is delivered (report_heard)
        e["report_id"] = (_it or {}).get("id") or ""
    else:
        # an NPC lord answers at once, by his own keyed rule
        nt, tg, ag = _npc_pick_task(conn, st, e, d, ctx)
        _begin_task(conn, st, e, nt, tg, ag, d)


# ----------------------------------------------------- the periodic report

_PLOT_DEED_KINDS = ("plot_begun", "conspired", "pledged")


def _overhear_pick(conn, e, d):
    """The one secret thing a quick ear might catch at that court: a plot deed
    known to two or more souls there, else any secret deed known there.
    -> {"deed_id", "kind", "about"} or None."""
    from db import deed_catalog
    fort = e.get("dest_fort") or ""
    if not fort:
        return None
    rows = _rows(conn, "MATCH (c:Character)-[:KNOWS_DEED]->(x:Deed) "
                       "WHERE x.fort_id = $f RETURN x.id, x.kind, x.victim_id, c.id "
                       "ORDER BY x.id, c.id LIMIT 400", {"f": fort})
    by_deed, meta = {}, {}
    for did, kind, victim, knower in rows:
        by_deed.setdefault(did, set()).add(knower)
        meta[did] = (kind, victim or "")
    secret = []
    for did in sorted(by_deed):
        kind = meta[did][0]
        sp = deed_catalog.CATALOG.get(kind)
        if sp is None or sp.publicity != "secret" or e["by"] in by_deed[did]:
            continue
        secret.append(did)
    for did in secret:
        if meta[did][0] in _PLOT_DEED_KINDS and len(by_deed[did]) >= 2:
            return {"deed_id": did, "kind": meta[did][0], "about": meta[did][1]}
    for did in secret:
        return {"deed_id": did, "kind": meta[did][0], "about": meta[did][1]}
    return None


def _envoy_report(conn, st, e, d, ctx):
    """Every ENVOY_REPORT_DAYS an envoy writes home. As an honoured guest he
    always sees the court: the realm stays KNOWN, the host's regard of his
    lord, and the SIGNS of a war being prepared (never its aim). Now and then a
    quick ear catches more: the aim of that war, or a secret deed."""
    from db import realm_knowledge as rk
    om = _om()
    host = _host_of(conn, e, ctx)
    to_top = e.get("to_top") or ""
    pl = {"known": True, "known_days": ENVOY_KNOWN_DAYS, "facts": []}
    op = om.rel(conn, host, e["by"], "opinion") if host else 0
    if host:
        pl["facts"].append(
            f"{_tok(host)}, who rules that court, regards your house "
            + ("warmly." if op >= 40 else "kindly." if op >= 10 else
               "coolly." if op > -10 else "with ill will."))
    amb = None
    try:
        amb = rk.inspect_court_ambition(conn, to_top, "signs", state=_ctx_war(conn, ctx))
    except Exception as exc:
        print(f"[diplomacy] envoy sight of war skipped: {exc}")
    if amb and amb.get("signs"):
        pl["intent"] = {"level": "signs", "attacker_top": to_top,
                        "stage": amb.get("stage") or "", "signs": list(amb["signs"])}
        pl["facts"].append("The envoy saw signs at that court that war is being prepared.")
    dip = om._skill(conn, e["cid"], "diplomacy")
    p = min(0.22, 0.05 + 0.006 * dip)
    bf = e.get("befriended") or {}
    if bf and int(bf.get("until") or 0) >= int(d):
        p = min(0.44, p * 2)
    if om.h01(f"envoy_overhear|{e['id']}|{d}") < p:
        sure = None
        try:
            sure = rk.inspect_court_ambition(conn, to_top, "sure", state=_ctx_war(conn, ctx))
        except Exception:
            sure = None
        if sure:
            pl["intent"] = {"level": "sure", "attacker_top": to_top,
                            "target_top": sure.get("target_top") or "",
                            "cause": sure.get("cause") or "",
                            "stage": sure.get("stage") or "",
                            "signs": list(sure.get("signs") or [])}
            pl["facts"].append("The envoy overheard whom that war is meant for, and why.")
        else:
            hit = _overhear_pick(conn, e, d)
            if hit:
                pl["deed_ids"] = [hit["deed_id"]]
                if hit["kind"] not in _PLOT_DEED_KINDS:
                    pl["secrets"] = [{"about_cid": hit["about"], "kind": hit["kind"],
                                      "deed_id": hit["deed_id"]}]
                pl["facts"].append("The envoy overheard a secret of that court that touches "
                                   "your interest, and set it in the letter.")
    if e.get("defected") == "quiet":
        # a double agent: he never shows the host's war against his old lord
        pl.pop("intent", None)
        pl.pop("deed_ids", None)
        pl.pop("secrets", None)
    _dispatch_to_lord(conn, st, e, d, "envoy_report", pl)


# ------------------------------------------------------------- defection

def _envoy_loyalty(conn, st, e, d, ctx):
    """Half a period after each report his heart is weighed. One who loves
    the host and not his lord may turn: openly (he joins them), or, if he is a
    liar or a clever hand, quietly (a double agent whose reports run false)."""
    om = _om()
    host = _host_of(conn, e, ctx)
    if not host or e.get("defected"):
        return
    op_s = om.rel(conn, e["cid"], e["by"], "opinion")
    op_h = om.rel(conn, e["cid"], host, "opinion")
    if not (op_s < -15 and op_h > 25):
        return
    tr = _traits_of(conn, e["cid"])
    if "Loyal" in tr:
        return
    mod = 0.03 if tr & {"Greedy", "Ambitious", "Deceitful"} else 0.0
    p = max(0.0, min(0.18, 0.03 + 0.002 * (op_h - op_s - 40) + mod))
    if om.h01(f"envoy_turn|{e['id']}|{d}") >= p:
        return
    quiet = "Deceitful" in tr or om._skill(conn, e["cid"], "intrigue") >= 12
    e["turned_by"] = host
    if quiet:
        e["defected"] = "quiet"
        return
    e["defected"], e["state"], e["ended"] = "open", "defected", int(d)
    _refund_gift(conn, e, d)
    try:
        from db import deeds
        deeds.record(conn, "envoy_defected", e["cid"], victim_id=e["by"],
                     beneficiary_ids=[host], fort_id=e.get("dest_fort") or "",
                     minute=int(d) * 1440 + 600, witnesses=[host, e["by"]])
    except Exception as exc:
        print(f"[diplomacy] envoy_defected deed skipped: {exc}")
    try:
        from db import household_roles
        household_roles.take_into_service(conn, host, e["cid"], "Courtier", int(d))
    except Exception as exc:
        print(f"[diplomacy] defector not taken into service: {exc}")
    if e["by"] == ctx["pid"]:
        _dispatch_to_lord(conn, st, e, d, "envoy_task", {
            "facts": [f"{_tok(e['cid'])}, whom you sent to that court, has turned "
                      f"his coat and entered the service of {_tok(host)}."],
            "task_result": {"task": e.get("task") or "", "outcome": "defected",
                            "await_continue": False, "envoy_id": e["id"]}})


# --------------------------------------------------------- NPC task choice

def _npc_pick_task(conn, st, e, d, ctx):
    """A ruler's purposeful task for his envoy, by keyed rule: a kinsman held
    there -> treat for his ransom; a war in the making -> sound out allies;
    rich and facing a stronger court -> gifts; else a friend at court or plain
    good relations. -> (task, target, arg)."""
    om = _om()
    g = _ctx_graph(conn, ctx)
    by, top, to = e["by"], e.get("by_top") or "", e["to_top"]
    for cid, in _rows(conn, "MATCH (c:Character)-[:PRISONER_OF]->(t:TitleNode {id: $t}) "
                            "WHERE NOT coalesce(c.is_dead, false) RETURN c.id "
                            "ORDER BY c.id LIMIT 30", {"t": to}):
        if _same_house(conn, cid, by):
            return "ransom_captive", cid, {}
    foes = _sender_foes(conn, by, top, d, ctx)
    if foes:
        ltid, lcid = _vassal_liege(conn, to, g["holder"].get(to) or "")
        if lcid and lcid != by and (ltid in foes or om._realm_top(g, ltid) in foes):
            return "suborn_vassal", "", {}
        try:
            from db import alliances as _al
            to_als = set(_al.allies_of(conn, _al.realm_key(conn, to)))
            if (to_als & foes) or (to in foes and bool(to_als - {top})): return "sow_discord", "", {}
        except Exception: pass
    try:
        amb = ((_ctx_war(conn, ctx).get("ambitions") or {}).get(top))
    except Exception:
        amb = None
    if amb and (amb.get("target_top") or "") != to:
        return "sound_out_alliance", "", {}
    gold = int(g["gold"].get(top, 0)) if top else 0
    if top and gold >= 2400 and int(g["mil"].get(to, 0)) > int(g["mil"].get(top, 0)):
        return "carry_gifts", "", {"gift_d": min(480, max(GIFT_MIN_D, gold // 20)),
                                   "gift_from": "title"}
    host = g["holder"].get(to) or ""
    if om.h01(f"aienv|friend|{e['id']}|{d}") < 0.5:
        try:
            from db.roster import fort_roster
            from db import dungeon
            ids = sorted({r["id"] for r in fort_roster(conn, e.get("dest_fort"), deep=True)
                          if r["id"] != host and not r.get("is_placeholder")})
        except Exception:
            ids = []
        for k in range(min(3, len(ids))):
            pick = ids[int(om.h01(f"aienv|who2|{e['id']}|{d}|{k}") * len(ids))]
            if om._alive(conn, pick) and not dungeon._minor(conn, pick):
                return "befriend_courtier", pick, {}
    return "improve_relations", "", {}


# ------------------------------------------------------------ the daily pass

def _envoys_step(conn, st, day_ord, since=None):
    """Inside daily_step, on THIS state, DAY BY DAY for every day crossed (so
    a jump equals the days played): recalls that reached them, the dead,
    landing, expulsions, tasks falling due, the 30-day reports and the weighing
    of loyalty; then, once, the month's KNOWN refresh and the AI's postings."""
    day_ord = int(day_ord)
    start = day_ord if since is None else int(since) + 1
    env = _envoys(st)
    om = _om()
    pid = player_id(conn)
    ctx = {"g": None, "ws": None, "pid": pid, "alive": set(), "checked": set()}
    try:
        # a child lord's envoys are his regent's to run, as an AI ruler's are (regency_rule)
        from db import regency_rule
        ctx["ward"] = regency_rule.rules(conn)
    except Exception as exc:
        print(f"[diplomacy] regency read skipped: {exc}")
    live0 = [e for e in env.values() if e.get("state") in _ENVOY_LIVE]
    _prime_alive(conn, ctx, {e["cid"] for e in live0})
    crossed = False
    for d in range(start, day_ord + 1):
        live = sorted((e for e in env.values() if e.get("state") in _ENVOY_LIVE),
                      key=lambda x: x["id"])
        for e in live:
            if e.get("state") in _ENVOY_LIVE:
                _envoy_day(conn, st, e, d, ctx)
        if pid and not ctx.get("ward"):
            _chancellor_envoy_day(conn, st, d, ctx)
        # The AI's postings are monthly: a month turned inside a jump is posted
        # on its own day, so a jump equals the days played.
        mk = om._month_key(d)
        if int(st.get("envoy_month") or 0) < mk:
            first = not st.get("envoy_month")
            st["envoy_month"] = mk
            if not first:
                crossed = True
                _ai_envoys(conn, st, d, mk, _ctx_graph(conn, ctx), ward=ctx.get("ward"))
    if not crossed:
        return
    from db import realm_knowledge as rk
    for e in sorted(env.values(), key=lambda x: x["id"]):
        if e.get("state") == "posted" and int(e.get("arrive_day") or 0) <= day_ord:
            try:
                rk.record_known(conn, e["by"], e["to_top"],
                                int(day_ord) + ENVOY_KNOWN_DAYS)
            except Exception as exc:
                print(f"[diplomacy] envoy refresh skipped: {exc}")


def _prime_alive(conn, ctx, cids):
    """Which of these souls live: one read for the lot (cached on ctx)."""
    cids = sorted(c for c in cids if c and c not in ctx["checked"])
    if not cids:
        return
    ctx["alive"] |= {r[0] for r in _rows(
        conn, "MATCH (c:Character) WHERE c.id IN $ids AND "
              "NOT coalesce(c.is_dead, false) RETURN c.id", {"ids": cids})}
    ctx["checked"] |= set(cids)


def _envoy_day(conn, st, e, d, ctx):
    om = _om()
    _task_fields(e)
    _prime_alive(conn, ctx, {e["cid"]})
    if e["cid"] not in ctx["alive"]:
        e["state"], e["ended"] = "dead", int(d)
        _refund_gift(conn, e, d)
        try:
            from db import noble_travel
            noble_travel.drop_errand(e["id"])
        except Exception:
            pass
        return
    arrive = int(e.get("arrive_day") or 0)
    if e.get("state") == "posted" and not e.get("landed") and d >= arrive:
        # He is at their court TODAY: the realm is known to his lord from
        # this day (not from the next month's refresh), and an envoy whose
        # road could not be built is simply there - his stay opens now.
        e["landed"] = 1
        try:
            from db import realm_knowledge as _rk
            _rk.record_known(conn, e["by"], e["to_top"], int(d) + ENVOY_KNOWN_DAYS)
        except Exception as exc:
            print(f"[diplomacy] envoy known skipped: {exc}")
        if e.get("physical") and not e.get("road_built"):
            try:
                from db import noble_travel
                if not noble_travel.errand_of(e["id"])["visit"]:
                    noble_travel.open_errand_stay(
                        e["cid"], _name(conn, e["cid"]), e.get("home_fort"),
                        e.get("dest_fort"), e["id"], int(d),
                        host_cid=e.get("to_cid") or "")
            except Exception as exc:
                print(f"[diplomacy] envoy stay not opened: {exc}")
    if e.get("state") == "recalling":
        inst = st["instruments"].get(e.get("recall_inst") or "")
        if not inst or inst.get("state") in ("arrived", "answered", "void"):
            _end_envoy(conn, e, "recalled", d)
        return
    if (e.get("by") != ctx["pid"] or ctx.get("ward")) and e.get("state") == "posted":
        term = AI_ENVOY_TERM_DAYS + int(om.h01(f"aienv|term|{e['id']}")
                                        * AI_ENVOY_TERM_JITTER)
        if int(d) >= int(e.get("arrive_day") or e.get("since") or d) + term:
            _end_envoy(conn, e, "recalled", d)
            return
    if _expel_day(d, e):
        g = _ctx_graph(conn, ctx)
        ruler = g["holder"].get(e.get("to_top") or "") or ""
        if not ruler or ruler == e.get("by"):
            _end_envoy(conn, e, "recalled", d)
            return
        by_top = om._top_title_of(g, e["by"]) or e.get("by_top")
        at_war = bool(by_top and om._at_war(conn, g, by_top, e["to_top"]))
        sour = om._rel(conn, ruler, e["by"], "opinion") < ENVOY_EXPEL_OPINION
        if at_war and not sour and arrive <= d and _same_house(conn, e["cid"], e["by"]):
            # one of the dynasty is not sent home: the host may hold him
            if not e.get("hostage_weighed"):
                e["hostage_weighed"] = 1
                # the player as host holds him under house guard until he rules on him
                # (the player decides; an NPC host weighs it by his own traits)
                if ruler == ctx["pid"] or _host_holds_hostage(conn, ruler, e):
                    _take_hostage(conn, e, ruler, d, g=g)
                    return
        elif at_war or sour:
            _end_envoy(conn, e, "expelled", d)
            return
    if e.get("state") != "posted" or d < arrive:
        return
    _envoy_tasks_day(conn, st, e, d, ctx)
    if e.get("state") != "posted":
        return
    rel = int(d) - arrive
    if rel > 0 and rel % ENVOY_REPORT_DAYS == 0:
        _envoy_report(conn, st, e, d, ctx)
    if rel > 0 and rel % ENVOY_REPORT_DAYS == ENVOY_LOYALTY_OFFSET:
        _envoy_loyalty(conn, st, e, d, ctx)


def _envoy_tasks_day(conn, st, e, d, ctx):
    pend = e.get("task_pending")
    if isinstance(pend, dict) and d >= int(pend.get("effective_day") or 0):
        e["task_pending"] = None
        _begin_task(conn, st, e, pend.get("task") or "improve_relations",
                    pend.get("target") or "", pend.get("arg") or {}, d)
    if e.get("awaiting_continue"):
        if d >= int(e.get("await_until") or 0):
            # the lord has not answered: he keeps to polite court presence
            _begin_task(conn, st, e, "improve_relations", "", {}, d)
        return
    due = int(e.get("task_due_day") or 0)
    if due and d >= due:
        _resolve_task(conn, st, e, d, ctx)


def _host_holds_hostage(conn, ruler, e):
    """An NPC host seizes a dynasty envoy at war unless he is Honest or Just
    and holds the lord in real regard (opinion +25)."""
    tr = _traits_of(conn, ruler)
    if tr & {"Honest", "Just"} and _om().rel(conn, ruler, e["by"], "opinion") >= 25:
        return False
    return True


def war_between(conn, g, a_top, b_top):
    """The id of the active war that stands between the realms of two titles
    ('' when none): the hostage a war takes is tied to it, so its peace frees him
    (war_engine release_prisoners -> dungeon.release_war_edges, by war_id)."""
    om = _om()
    try:
        from db import war_engine as we
        pair = frozenset((om._realm_top(g, a_top), om._realm_top(g, b_top)))
        for w in we.active_wars(conn):
            for atk in we.side_tops(w, "attacker"):
                for dfd in we.side_tops(w, "defender"):
                    if frozenset((om._realm_top(g, atk), om._realm_top(g, dfd))) == pair:
                        return w["id"]
    except Exception as exc:
        print(f"[diplomacy] war_between: {exc}")
    return ""


def _take_hostage(conn, e, ruler, d, g=None):
    e["state"], e["ended"] = "hostage", int(d)
    _refund_gift(conn, e, d)
    try:
        from db import dungeon
        g = g or _om()._graph(conn)
        wid = war_between(conn, g, e.get("by_top") or _om()._top_title_of(g, e["by"]), e["to_top"])
        dungeon.capture(conn, e["cid"], e["to_top"], int(d), "envoy_hostage", wid)
        dungeon.apply_fate(conn, ruler, e["cid"], "house_arrest", by="ai", day=int(d))
        if ruler == player_id(conn):
            from db import kin_abroad
            kin_abroad._tell_court(conn, {"cid": e["cid"], "host_ruler": ruler,
                                          "dest_fort": e.get("dest_fort") or ""}, d, [
                f"{_tok(e['cid'])}, an envoy of the house now at war with you, was placed under "
                "house guard in your keep, until you rule on him."])
    except Exception as exc:
        print(f"[diplomacy] envoy hostage not taken: {exc}")


# --------------------------------------------- the chancellor's suggestions

def _ce(st):
    ce = st.get("chancellor_envoy")
    if not isinstance(ce, dict):
        ce = st["chancellor_envoy"] = {}
    ce.setdefault("open", None)
    if not isinstance(ce.get("cooldowns"), dict):
        ce["cooldowns"] = {}
    ce.setdefault("global_until", 0)
    return ce


def _answer_riding(conn, matter_id):
    """The lord's answer to this matter rides in a letter (db/matter_post.py):
    the suggestion does not lapse under the rider."""
    try:
        from db import matter_post
        return matter_id in matter_post.riding_ids(conn)
    except Exception as exc:
        print(f"[diplomacy] riding answers unread: {exc}")
        return False


def _close_suggestion(ce, d):
    op = ce.get("open")
    if isinstance(op, dict):
        ce["cooldowns"][f"{op['candidate_cid']}|{op['target_tid']}"] = int(d) + 30
    ce["open"] = None
    ce["global_until"] = int(d) + 15


def _chancellor_envoy_day(conn, st, d, ctx):
    pid = ctx["pid"]
    ce = _ce(st)
    op = ce.get("open")
    if isinstance(op, dict):
        if d > int(op.get("expires_day") or 0) and not _answer_riding(conn, f"envoy_suggest:{op.get('id')}"):
            _close_suggestion(ce, d)
        return
    if d < int(ce.get("global_until") or 0):
        return
    om = _om()
    if "chan" not in ctx:
        ctx["chan"] = om.seat_holder(conn, pid, "chancellor")
        ctx["chan_dip"] = om._skill(conn, ctx["chan"], "diplomacy") if ctx["chan"] else 0
    if not ctx["chan"]:
        return
    if om.h01(f"chanenv|find|{pid}|{d}") >= min(0.5, 0.03 + 0.01 * ctx["chan_dip"]):
        return
    chancellor_suggest(conn, day_ord=d, st=st, ctx=ctx)


def chancellor_suggest(conn, day_ord=None, st=None, ctx=None):
    """The player's seated chancellor, at home and free, tables AT MOST ONE
    envoy suggestion when the lord has envoys to spare: the best (soul, court)
    pair by his own noisy judgement - a poor diplomat judges worse. It waits on
    the lord (accept_envoy_suggestion / decline_envoy_suggestion); nothing is
    posted by itself. Decline or a 21-day lapse sets cooldowns. Pass `st` from
    inside the daily pass. -> {"ok", "reason"?, "suggestion"?}."""
    om = _om()
    day = _today(conn) if day_ord is None else int(day_ord)
    own = st is None
    st = load_state(conn) if own else st
    pid = player_id(conn)
    ce = _ce(st)
    ctx = ctx or {"g": None, "ws": None, "pid": pid, "alive": set()}
    if not pid:
        return {"ok": False, "reason": "no lord"}
    if ce.get("open") or day < int(ce.get("global_until") or 0):
        return {"ok": False, "reason": "the chancellor has nothing new to bring"}
    chan = om.seat_holder(conn, pid, "chancellor")
    if not chan or not om._alive(conn, chan):
        return {"ok": False, "reason": "no chancellor is seated"}
    try:
        from db import dungeon, noble_travel
        if dungeon.edge_of(conn, chan) or chan in noble_travel.away_cids(conn):
            return {"ok": False, "reason": "the chancellor is not at home"}
    except Exception:
        pass
    if len(envoys_of(conn, pid, st)) >= envoy_max_of(conn, pid):
        return {"ok": False, "reason": "he has envoys enough"}
    g = _ctx_graph(conn, ctx)
    cdip = om._skill(conn, chan, "diplomacy")
    cands = envoy_candidates(conn, pid, st)
    scored = []
    for ruler in sorted(om._neighbours(g, pid)):
        to_top = om._top_title_of(g, ruler)
        if not to_top or _envoy_gate(conn, st, pid, to_top, g):
            continue
        for c in cands:
            if int(ce["cooldowns"].get(f"{c['cid']}|{to_top}", 0)) > day:
                continue
            noise = (om.h01(f"chanenv|n|{c['cid']}|{to_top}|{day}") - 0.5) * \
                max(2, 20 - cdip)
            score = om._skill(conn, c["cid"], "diplomacy") + noise
            scored.append((score, len(scored), c["cid"], to_top))
    # the best pair whose soul 'Offer a post' would take (asked only down the ranking, once a soul)
    best, _seen_ok = None, {}
    for _s, _i, _cid, _top in sorted(scored, key=lambda x: (-x[0], x[1])):
        if envoy_offerable(conn, pid, _cid, _seen_ok):
            best = (_cid, _top)
            break
    if not best:
        return {"ok": False, "reason": "no soul and court seem worth proposing"}
    sug = {"id": f"envsug_{_crc(f'{best[0]}|{best[1]}|{day}'):08x}",
           "chancellor_cid": chan, "candidate_cid": best[0], "target_tid": best[1],
           "task": "improve_relations", "created_day": day,
           "expires_day": day + SUGGEST_LIFE_DAYS}
    ce["open"] = sug
    if own:
        save_state(conn, st)
    # the candidate's NAME is told when the lord learns of the card, never at mint
    # (db/bearer.teach_suggested: the Known Circle must not know before the officer speaks)
    return {"ok": True, "suggestion": dict(sug)}


def accept_envoy_suggestion(conn, by_cid, day_ord=None, suggestion_id="", by_letter=False):
    """The lord takes the chancellor's suggestion. ONE door (the Docket card and
    the Council Book both come here): the soul is ASKED through 'Offer a post'
    (offers.make - face to face when he is in the lord's keep, else by letter; his
    answer and the posting come at the speed of word). The suggestion closes only
    once the offer was MADE."""
    day = _today(conn) if day_ord is None else int(day_ord)
    st = load_state(conn)
    op = _ce(st).get("open")
    if (not isinstance(op, dict) or by_cid != player_id(conn)
            or (suggestion_id and op.get("id") != suggestion_id)):
        return {"ok": False, "reason": "no suggestion is before you", "lines": []}
    from db import household_roles, offers
    cand = op["candidate_cid"]
    try:
        same = bool(household_roles.fort_of(conn, cand)) and             household_roles.fort_of(conn, cand) == household_roles.fort_of(conn, by_cid)
    except Exception:
        same = False
    r = offers.make(conn, by_cid, cand, "household_service",
                    detail={"post": "envoy", "target_tid": op["target_tid"]},
                    channel="parley" if same and not by_letter else "letter", day=day)
    if not r.get("ok"):
        return {"ok": False, "reason": r.get("reason") or "That soul cannot be asked now.",
                "lines": []}

    def _fn(s):
        ce = _ce(s)
        cur = ce.get("open")
        if isinstance(cur, dict) and cur.get("id") == op.get("id"):
            _close_suggestion(ce, day)
    edit(conn, _fn)
    return {"ok": True, "reason": "", "lines": list(r.get("lines") or [])}


def decline_envoy_suggestion(conn, by_cid, day_ord=None):
    day = _today(conn) if day_ord is None else int(day_ord)
    st = load_state(conn)
    if not isinstance(_ce(st).get("open"), dict) or by_cid != player_id(conn):
        return {"ok": False, "reason": "no suggestion is before you", "lines": []}
    _close_suggestion(_ce(st), day)
    save_state(conn, st)
    return {"ok": True, "reason": "", "lines": ["You decline; the chancellor will not "
                                                 "press the matter soon."]}


# ----------------------------------------- what a task leaves for the others

def sounded_bonus(conn, kind, key, day=None):
    """The acceptance bonus (a probability, +0.10 / +0.04) a sounding left, or
    0.0: kind 'match' (key 'from|to|ours|theirs') or 'alliance' (key
    'from_top|to_top'). For matches.acceptance / alliances.alliance_p to add."""
    day = _today(conn) if day is None else int(day)
    rec = ((load_state(conn).get("sounded_matches" if kind == "match"
                                 else "sounded_alliances") or {}).get(key))
    if isinstance(rec, dict) and int(rec.get("expires_day") or 0) >= day:
        return int(rec.get("bonus") or 0) / 100.0
    return 0.0


def ransom_terms_of(conn, by_top, captive_cid, day=None):
    """The ransom percentage (75 / 100 / 125 of dungeon.worth_of) an envoy's
    treating left for this captive, or None. For dungeon's ransom fate."""
    day = _today(conn) if day is None else int(day)
    rec = ((load_state(conn).get("ransom_terms") or {}).get(f"{by_top}|{captive_cid}"))
    if isinstance(rec, dict) and int(rec.get("until_day") or 0) >= day:
        return int(rec.get("pct") or 100)
    return None


def _ai_envoys(conn, st, day_ord, mk, g, ward=None):
    """The AI posts envoys through the same door: keyed, by sociability, at
    most AI_ENVOY_CAP a month world-wide, envoy_max_of per house (his
    chancellor's span); AI envoys to AI courts keep their time by days (nobody
    sees them); one to the player's court rides a real road and sits in his
    hall. Each is given a purposeful task by keyed rule. `ward`: a child lord's realm joins
    the senders, his REGENT's temper deciding (regency_rule)."""
    om = _om()
    from db import temperament
    pid = player_id(conn)
    posted = 0
    rulers = sorted({h for h in g["holder"].values() if h and (h != pid or ward)},
                    key=lambda r: om.h01(f"aienv|order|{r}|{mk}"))
    for ruler in rulers:
        if posted >= AI_ENVOY_CAP:
            break
        vals = temperament.values_of(conn, ward["regent_cid"] if ward and ruler == pid else ruler)
        p = AI_ENVOY_P * (1.0 + vals.get("sociability", 0) / 100.0)
        if om.h01(f"aienv|{ruler}|{mk}") >= p:
            continue
        cands = om._neighbours(g, ruler)
        if not cands:
            continue
        to = cands[int(om.h01(f"aienv|tgt|{ruler}|{mk}") * len(cands))]
        to_tid = om._top_title_of(g, to)
        if not to_tid or _envoy_gate(conn, st, ruler, to_tid, g):
            continue
        souls = envoy_candidates(conn, ruler, st)
        if not souls:
            continue
        who = souls[int(om.h01(f"aienv|who|{ruler}|{mk}") * len(souls))]["cid"]
        eid, _road = _post(conn, st, ruler, who, to_tid, day_ord, g,
                           physical=(to == pid))
        if eid:
            posted += 1
            e = _envoys(st)[eid]
            if ward and ruler == pid:
                try:
                    from db import regency_rule
                    regency_rule.note_initiative(
                        conn, ward["regent_cid"], f"sent {_name(conn, who) or 'a man of the house'} "
                        f"as the lord's envoy to the court of {_title_name(conn, to_tid) or 'a neighbour'}")
                except Exception as exc:
                    print(f"[diplomacy] regent's envoy line skipped: {exc}")
            try:
                task, tg, ag = _npc_pick_task(conn, st, e, day_ord,
                                              {"g": g, "ws": None, "pid": pid})
                if task != "improve_relations":
                    e["task_pending"] = {"task": task, "target": tg, "arg": ag,
                                         "effective_day": int(e["arrive_day"]),
                                         "ordered_day": int(day_ord)}
            except Exception as exc:
                print(f"[diplomacy] AI envoy task not chosen: {exc}")


def envoy_stipends(conn, by_cid):
    """The month's stipend for his envoys abroad (pence), and their count."""
    n = len(envoys_of(conn, by_cid)) if by_cid else 0
    return n * ENVOY_STIPEND, n


def riding_from(conn, pid):
    """The lord's own instruments still on the road (for 'on the road')."""
    st = load_state(conn)
    return sorted((i for i in st["instruments"].values()
                   if i.get("state") == "riding" and i.get("from_cid") == pid),
                  key=lambda i: (int(i["arrive_day"]), i["id"]))


# The built-in kinds register themselves on import. Imported LAST so every
# name above exists when peace_terms (which imports this module) runs.
try:
    from db import peace_terms as _peace_terms  # noqa: E402,F401
except Exception as _exc:  # pragma: no cover
    print(f"[diplomacy] peace_terms kinds not registered: {_exc}")
try:
    from db import host_orders as _host_orders  # noqa: E402,F401
except Exception as _exc:  # pragma: no cover
    print(f"[diplomacy] host_order kind not registered: {_exc}")
try:
    from db import matches as _matches  # noqa: E402,F401
except Exception as _exc:  # pragma: no cover
    print(f"[diplomacy] match kinds not registered: {_exc}")
try:
    from db import herald as _herald  # noqa: E402,F401
except Exception as _exc:  # pragma: no cover
    print(f"[diplomacy] herald_cry kind not registered: {_exc}")
try:
    from db import dungeon as _dungeon  # noqa: E402
    _dungeon.register_kinds()
except Exception as _exc:  # pragma: no cover
    print(f"[diplomacy] ransom kinds not registered: {_exc}")
try:
    from db import war_warning as _war_warning  # noqa: E402
    _war_warning.register_kinds()
except ImportError:
    pass
except Exception as _exc:  # pragma: no cover
    print(f"[diplomacy] war_warning kinds not registered: {_exc}")
for _mod_name, _fn_name in (("risings", "register_kinds"), ("war_engine", "register_kings_peace"), ("protection", "register_kinds")):
    try:
        _mod = __import__(f"db.{_mod_name}", fromlist=[_fn_name])
        if callable(getattr(_mod, _fn_name, None)):
            getattr(_mod, _fn_name)()
    except Exception as _exc:  # pragma: no cover
        print(f"[diplomacy] {_mod_name}.{_fn_name} not registered: {_exc}")
try:
    from db import officer_missions as _officer_missions  # noqa: E402
    _officer_missions.register_kinds()
except Exception as _exc:  # pragma: no cover
    print(f"[diplomacy] mission recall kind not registered: {_exc}")
register_kind("envoy_recall", narrate=_envoy_recall_narrate)
register_locator("envoy", _locate_envoy)
try:
    from db import guests as _guests  # noqa: E402
    _guests.register_kinds()
except Exception as _exc:  # pragma: no cover
    print(f"[diplomacy] feast_invite kind not registered: {_exc}")
try:
    from db import offers_statecraft as _offers_statecraft  # noqa: E402
    _offers_statecraft.register_kinds()
except Exception as _exc:  # pragma: no cover
    print(f"[diplomacy] offers_statecraft kinds not registered: {_exc}")
try:
    from db import marriage_player as _marriage_player  # noqa: E402
    _marriage_player.register_kinds()
except Exception as _exc:  # pragma: no cover
    print(f"[diplomacy] marriage player kinds not registered: {_exc}")
