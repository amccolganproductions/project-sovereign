"""
dungeon.py - prisoners, CK3-style (Realm Statecraft wave 2, plan section 2.4,
with Argon's review D1-D11 overriding where they differ).

ONE STORE. `PRISONER_OF (Character -> TitleNode, war_id, since_day, ransom)`
stays THE record of a soul held at a ruler's pleasure, and this module is the
ONE door for every write and delete of it (D3): `capture`, `release`, and the
transaction-safe `release_edge` (the peace transaction's term op; the state
and the road home follow post-commit through `release`). A justice sentence
(`gaoled_until_day`) stays a sentence and is not ours.

Per-prisoner state lives in GameState.dungeon_state (JSON STRING, DEFAULT ''),
this module its ONE writer. Compact - ids and day numbers:

    {"v": 1,
     "p": {cid: {"top", "captor", "since", "war", "cause", "home", "bed",
                 "liege", "place": cell|house|seat, "fort", "room",
                 "tried": {fate: day}, "ransom": inst_id, "conv": day,
                 "talks": n}},
     "banished": {cid: {"by": captor_cid, "fort": fort_id, "day": d}},
     "esc": {esc_id: {"cid", "top", "captor", "day", "alarm", "method",
                      "gaoler", "home", "fort", "trip", "searched",
                      "found", "done"}},
     "tidings": [[day, line, esc_id], ...],
     "month": month key last stepped}

WRITES are never made inside a transaction that can roll back (a rolled-back
STRING update over ~1.5 KB wedges the row for good). The column is DDL made
by ensure_schema, guarded by has_column.

THE FATES - apply_fate(conn, captor_cid, prisoner_cid, fate, arg) is the ONE
door for the window, the council's decision and the AI captor. Every fate
re-checks PRISONER_OF and that he lives; every one is a `statecraft` deed
with no crime key (deeds.KINDS), staked by `stake` here; deeds and letters
go out after the graph writes are done.

NO CANNED VOICE. Every line here is fixed NARRATION in the third person or
the lord's own record. The concubine's reaction is model-judged through
dungeon_voice (its prompt is the orchestrator's; today it answers by a
deterministic fallback and SILENCE).
"""
import datetime
import json
import zlib

from db import outfit_store
from db import pass_memo

_COLUMN = "dungeon_state"

# --- tuning -----------------------------------------------------------------
RELEASE_OPINION = 15          # his opinion of the lord who freed him
RELEASE_RULER_OPINION = 10    # his ruler remembers the grace
BITE_P = 0.35                 # monthly: a noble in a cell loses health
BITE_HEALTH = 4
BITE_FLOOR = 20
BITE_OPINION = -2
BITE_FEAR = 1                 # the court's dread of the lord, a little
GUARD_UPKEEP_D = 6            # monthly pence per guarded house-arrest captive
OVERFLOW_UPKEEP_D = 2         # monthly pence per overflow slot past capacity
ESCAPE_P = {"cell": 0.02, "house": 0.06, "seat": 0.03}
SEARCH_BASE = 0.15
SEARCH_MIN, SEARCH_MAX = 0.02, 0.6
TORTURE_HEALTH = 20
TORTURE_FLOOR = 10
TORTURE_COOLDOWN = 30
PRICE_COOLDOWN = 30
PRICE_COUNTER_MULT = 1.5      # coin buyout counter-offer against a political price
PRICE_REFUSE_RANSOM_MULT = 1.25  # stiff fallback ransom after refusing a price
PRICE_REFUSE_OPINION = -10    # captor displeasure when his price is refused
PRICE_ESCALATE_DAYS = 7       # unpaid captivity days before AI considers a price demand
CONVERT_REFUSAL_DAYS = 90
RANSOM_LIEGE_CUT = 3          # the captor's liege takes a third
GAOLER_SUSPICION = -15        # a bribed gaoler found out: his regard of the lord
EXECUTE_SCALE = {"treason": 0.6, "war": 1.4, "tyranny": 1.6}
# ARREST (Epic C3): a lawful arrest earns the prisoner's resentment; one made
# on bare suspicion is tyranny and the whole court feels it.
ARREST_LAWFUL_OPINION, ARREST_LAWFUL_TRUST = -25, -20
ARREST_TYRANNY_OPINION, ARREST_TYRANNY_TRUST = -45, -35
ARREST_TYRANNY_KIN_OPINION, ARREST_TYRANNY_KIN_TRUST = -25, -15
ARREST_TYRANNY_COURT_OPINION, ARREST_TYRANNY_COURT_TRUST = -10, -10
ARREST_TYRANNY_COURT_FEAR = 8
_LIFT_TYRANNY_HOWS = frozenset({"freed", "released", "acquitted", "pardoned"})
AI_RANSOM_DEAR = 0.3

FATES = ("release", "ransom", "execute", "sacrifice", "concubine",
         "conversion", "torture", "price", "banish", "recruit",
         "cell", "house_arrest")
# The deed kind each fate records (deeds.KINDS, family 'statecraft').
FATE_DEED = {
    "release": "prisoner_released",
    "ransom": "prisoner_ransomed",
    "execute": "prisoner_executed",
    "sacrifice": "prisoner_sacrificed",
    "concubine": "prisoner_concubine",
    "conversion": "prisoner_converted",
    "torture": "prisoner_tortured",
    "price": "prisoner_price",
    "banish": "prisoner_banished",
    "recruit": "prisoner_recruited",
}
DEED_KINDS = tuple(sorted(set(FATE_DEED.values()) | {"escape_attempt", "parole_broken"}))
CRUEL_KINDS = ("prisoner_executed", "prisoner_sacrificed", "prisoner_tortured")
FATE_LABELS = {
    "release": "Set free", "ransom": "Ask a ransom", "execute": "Execute",
    "sacrifice": "Give to the gods", "concubine": "Take as concubine",
    "conversion": "Demand conversion", "torture": "Torture",
    "price": "Demand a price", "banish": "Banish", "recruit": "Offer a place",
    "cell": "To the cells", "house_arrest": "House arrest",
}

# Points of opinion each knower's stake is worth (signed: - wronged, + glad),
# stake() returns points / 30 so deeds.react moves OPINION_OF by them.
_STAKE_PTS = {
    "prisoner_released":   {"victim": 15, "kin": 10, "liege": 10, "rival": -5},
    "prisoner_ransomed":   {"victim": -3, "kin": -3, "liege": -5},
    "prisoner_executed":   {"kin": -30, "liege": -20, "rival": 10},
    "prisoner_sacrificed": {"kin": -30, "liege": -20, "rival": 10, "zealot": 10},
    "prisoner_concubine":  {"victim": -20, "spouse": -30, "kin": -15,
                            "liege": -10},
    "prisoner_converted":  {"victim": -10, "kin": -5},
    "prisoner_tortured":   {"victim": -30, "kin": -20, "liege": -10, "rival": 5},
    "prisoner_price":      {"victim": -10, "liege": -15, "rival": 5},
    "prisoner_banished":   {"victim": -15, "kin": -10, "liege": -5},
    "prisoner_recruited":  {"victim": 5, "liege": -5},
    "escape_attempt":      {"victim": -10},
    "parole_broken":       {"victim": -20, "liege": -10},
}
POINTS_PER_W = 30.0

_CACHE = {"loaded": False, "confined": {}, "banished": {}}


# ---------------------------------------------------------------- tiny reads

def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def h01(key):
    return (zlib.crc32(key.encode()) % 100_000) / 100_000.0


def today_ord(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    return row[0].toordinal() if row and row[0] else 0


def _month_key(day_ord):
    d = datetime.date.fromordinal(max(1, int(day_ord)))
    return d.year * 12 + d.month - 1


def _name(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": cid})
    return (row[0] if row and row[0] else "") or "the prisoner"


def _alive(conn, cid):
    return bool(cid) and bool(_one(
        conn, "MATCH (c:Character {id: $c}) WHERE NOT coalesce(c.is_dead, false) "
              "RETURN c.id", {"c": cid}))


def _we():
    from db import war_engine
    return war_engine


def player_id(conn):
    row = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                     "RETURN p.id ORDER BY p.id")
    return row[0] if row else None


def player_tops(conn):
    """(pid, set of titles the player holds + the realm top he rules)."""
    we = _we()
    pid, tids = we._player_and_titles(conn)
    _p, top = we._player_top(conn)
    return pid, set(tids or []) | ({top} if top else set())


def ruler_of_title(conn, tid):
    row = _one(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
                     "WHERE NOT coalesce(c.is_dead, false) RETURN c.id "
                     "ORDER BY c.id", {"t": tid}) if tid else None
    return row[0] if row else ""


@pass_memo.snapshot("dungeon.prisoners", r"PRISONER_OF|(?:PRISONER_OF|_UNLABELED_)\.(?:war_id|since_day|ransom)\b")
def _prisoners_all(conn):
    out = {}
    for cid, tid, wid, since, ransom in _rows(
            conn,
            "MATCH (c:Character)-[p:PRISONER_OF]->(t:TitleNode) "
            "RETURN c.id, t.id, coalesce(p.war_id, ''), "
            "coalesce(p.since_day, 0), coalesce(p.ransom, 0) "
            "ORDER BY c.id, t.id"):
        if cid and cid not in out:
            out[cid] = (tid, wid, int(since), int(ransom))
    return out


def edge_of(conn, cid):
    """(captor_top, war_id, since_day, ransom) or None."""
    if not cid:
        return None
    snap = _prisoners_all(conn)
    if snap is not None:
        return snap.get(cid)
    row = _one(conn, "MATCH (c:Character {id: $c})-[p:PRISONER_OF]->"
                     "(t:TitleNode) RETURN t.id, coalesce(p.war_id, ''), "
                     "coalesce(p.since_day, 0), coalesce(p.ransom, 0) "
                     "ORDER BY t.id", {"c": cid})
    return (row[0], row[1], int(row[2]), int(row[3])) if row else None


def held(conn, cid):
    """He is held (an edge) and alive."""
    return bool(edge_of(conn, cid)) and _alive(conn, cid)


def is_prisoner_of(conn, cid, captor_top):
    e = edge_of(conn, cid) if (cid and captor_top) else None
    return bool(e and e[0] == captor_top and _alive(conn, cid))


def captor_of(conn, cid):
    """The captor soul of a held man: the player when the edge points at one
    of his titles, else the holder of the captor title."""
    e = edge_of(conn, cid)
    if not e:
        return ""
    pid, tops = player_tops(conn)
    if pid and e[0] in tops:
        return pid
    return ruler_of_title(conn, e[0])


def _live_locations():
    try:
        import mainref
        M = mainref.live_main()
        locs = getattr(M, "character_locations", None) if M is not None else None
        return locs if isinstance(locs, dict) else None
    except Exception:
        return None


def _set_loc(conn, cid, loc_id):
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) "
                 "DELETE r", {"c": cid})
    if loc_id:
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                     "CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": loc_id})


def _set_bed(conn, cid, room_id):
    conn.execute("MATCH (c:Character {id: $c})-[r:SLEEPS_AT]->(:LocationNode) "
                 "DELETE r", {"c": cid})
    if room_id:
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                     "CREATE (c)-[:SLEEPS_AT]->(l)", {"c": cid, "l": room_id})


def _bed_of(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $c})-[:SLEEPS_AT]->(l:LocationNode) "
                     "RETURN l.id ORDER BY l.id", {"c": cid})
    return row[0] if row else ""


def _loc_of(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
                     "RETURN l.id ORDER BY l.id", {"c": cid})
    return row[0] if row else ""


def _bump(conn, a, b, table, delta):
    if not a or not b or a == b or not delta:
        return
    try:
        from db.drama_engine import _bump_edge
        _bump_edge(conn, a, b, table, int(delta))
    except Exception as exc:
        print(f"[dungeon] {table} {a}->{b} skipped: {exc}")


def _score(conn, a, b, table):
    try:
        row = _one(conn, f"MATCH (x:Character {{id: $a}})-[r:{table}]->"
                         f"(y:Character {{id: $b}}) RETURN r.score",
                   {"a": a, "b": b})
        return int(row[0] or 0) if row else 0
    except Exception:
        return 0


def _journal(conn, text, key):
    try:
        _we()._journal(conn, player_id(conn), text, key)
    except Exception:
        pass


# --------------------------------------------------------------------- store

def ensure_schema(conn):
    """DDL: never inside a transaction. Guarded by has_column. At boot it
    also forgets the confinement cache (a world switch)."""
    if conn is None or conn.__dict__.get("_sov_ddl_dungeon"):
        return
    _CACHE["loaded"] = False
    if not outfit_store.has_column(conn, "GameState", _COLUMN):
        conn.execute(f"ALTER TABLE GameState ADD {_COLUMN} STRING DEFAULT ''")
    conn.__dict__["_sov_ddl_dungeon"] = True


def load_state(conn):
    st = {}
    if outfit_store.has_column(conn, "GameState", _COLUMN):
        row = _one(conn, f"MATCH (g:GameState) RETURN g.{_COLUMN}")
        if row and row[0]:
            try:
                st = json.loads(row[0])
            except (TypeError, ValueError):
                st = {}
    if not isinstance(st, dict):
        st = {}
    for k in ("p", "banished", "esc"):
        if not isinstance(st.get(k), dict):
            st[k] = {}
    if not isinstance(st.get("tidings"), list):
        st["tidings"] = []
    st["v"] = 1
    return st


def save_state(conn, st):
    ensure_schema(conn)
    st["tidings"] = list(st.get("tidings") or [])[-12:]
    for eid in sorted(st.get("esc") or {}):
        e = st["esc"][eid]
        if e.get("done") and today_ord(conn) - int(e.get("day") or 0) > 180:
            del st["esc"][eid]
    conn.execute(f"MATCH (g:GameState) SET g.{_COLUMN} = $s",
                 {"s": json.dumps(st, separators=(",", ":"), sort_keys=True)})
    _refresh_cache(conn, st)


def _refresh_cache(conn, st=None):
    """confined: cid -> frozenset of the structures of his captor's fort (a
    house-arrested or celled man at the player's keep); banished: cid -> the
    set of structures of the fort he is barred from."""
    try:
        st = st if st is not None else load_state(conn)
        conf, ban = {}, {}
        forts = {}

        def structs(fort):
            if fort not in forts:
                forts[fort] = frozenset(r[0] for r in _rows(
                    conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->"
                          "(s:LocationNode) WHERE s.type = 'Structure' "
                          "RETURN s.id", {"f": fort}))
            return forts[fort]
        for cid, p in (st.get("p") or {}).items():
            if p.get("place") in ("cell", "house") and p.get("fort"):
                conf[cid] = structs(p["fort"])
        for cid, b in (st.get("banished") or {}).items():
            if b.get("fort"):
                ban[cid] = structs(b["fort"])
        _CACHE.update({"loaded": True, "confined": conf, "banished": ban})
    except Exception as exc:
        print(f"[dungeon] cache refresh skipped: {exc}")


def confined(cid, conn=None):
    """Is he confined to a keep (celled or under house arrest at the player's
    seat)? The one check the movement code asks."""
    if not _CACHE["loaded"] and conn is not None:
        _refresh_cache(conn)
    return cid in _CACHE["confined"]


def refuse_room(conn, cid, dest_room, dest_struct):
    """idle_engine.send_to's gate: True when this move must not happen - a
    confined man sent out of the castle (or off the map: the gate turns him
    back), or a banished man sent into the court that banished him."""
    if not _CACHE["loaded"]:
        _refresh_cache(conn)
    keep = _CACHE["confined"].get(cid)
    if keep is not None:
        if dest_room is None or (dest_struct and dest_struct not in keep):
            return True
    barred = _CACHE["banished"].get(cid)
    if barred and dest_struct and dest_struct in barred:
        return True
    return False


def is_banished(conn, cid, by_cid=None):
    b = (load_state(conn).get("banished") or {}).get(cid)
    return bool(b) and (by_cid is None or b.get("by") == by_cid)


# ----------------------------------------------------------------- placement

def _keep_structure(conn, fort):
    if not fort:
        return None
    row = _one(conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
                     "WHERE s.type = 'Structure' AND s.name CONTAINS 'Keep' "
                     "RETURN s.id ORDER BY s.id", {"f": fort})
    if row:
        return row[0]
    row = _one(conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
                     "WHERE s.type = 'Structure' RETURN s.id ORDER BY s.id",
               {"f": fort})
    return row[0] if row else None


def _rooms_by_role(conn, fort, role, with_blob=False):
    out = []
    for rid, blob in _rows(
            conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)"
                  "-[:CONTAINS]->(r:LocationNode) WHERE s.type = 'Structure' "
                  "AND r.type = 'Room' RETURN r.id, r.blob ORDER BY r.id",
            {"f": fort}):
        try:
            b = json.loads(blob) if isinstance(blob, str) and blob else (blob or {})
        except ValueError:
            b = {}
        if isinstance(b, dict) and b.get("room_role") == role:
            out.append((rid, b) if with_blob else rid)
    return out


def free_guest_chamber(conn, fort, st=None, exclude=""):
    """An unowned, unslept guest chamber in the fort (the same pool and test
    as noble_travel._free_guest_room, shared with visiting lords), and one no
    other prisoner holds."""
    st = st if st is not None else load_state(conn)
    taken = {p.get("room") for c, p in (st.get("p") or {}).items()
             if c != exclude and p.get("place") == "house"}
    for rid, blob in _rooms_by_role(conn, fort, "guest_chamber", with_blob=True):
        if rid in taken:
            continue
        if [c for c in (blob.get("owner_cids") or []) if c and c != exclude]:
            continue
        if _one(conn, "MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode {id: $r}) "
                      "WHERE NOT coalesce(c.is_dead, false) AND c.id <> $x "
                      "RETURN c.id ORDER BY c.id", {"r": rid, "x": exclude or ""}):
            continue
        return rid
    return None


def _home_of(conn, cid, avoid_fort=""):
    """Where he goes home to: the fort his own bed stands in (a landed lord
    who lives away from his title's capital goes to his real home); else the
    seat fort of his highest title (a duke's or king's seat is his seat
    COUNTY's fort, never the realm polygon); else where he stood (not a war
    field). `avoid_fort`: a fort that is not his home (his captor's, when a
    prisoner's record is rebuilt after his bed was moved into the keep)."""
    we = _we()
    from db import death_engine as de
    bed = _bed_of(conn, cid)
    if bed:
        row = _one(conn, "MATCH (f:LocationNode)-[:CONTAINS]->(s:LocationNode)"
                         "-[:CONTAINS]->(r:LocationNode {id: $r}) "
                         "WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id",
                   {"r": bed})
        if row and row[0] != avoid_fort:
            return row[0]
    best = None
    for tid, tier in _rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->"
                                 "(t:TitleNode) RETURN t.id, t.tier", {"c": cid}):
        key = (-de.TIER_ORDER.get(tier or "", 0), tid)
        if best is None or key < best[0]:
            best = (key, tid)
    if best:
        fort = we._county_fort(conn, best[1])
        if fort:
            return fort
    here = _loc_of(conn, cid)
    if here and here != avoid_fort and not str(here).startswith("loc_war_field_"):
        return here
    return ""


def _liege_of(conn, cid, captor_top, war_id):
    try:
        top = _ctx(conn).realm_of_character(cid)
    except Exception:
        top = None
    if not top:
        # A landless officer belongs to the realm he SERVES (Argon F7): the
        # highest title of the ruler whose council seat he holds - HIS lord
        # pays, not that lord's liege.
        row = _one(conn, "MATCH (c:Character {id: $c}) "
                         "RETURN coalesce(c.council_of, '')", {"c": cid})
        lord = row[0] if row and row[0] else ""
        if lord:
            from db import death_engine as de
            best = None
            # A DEAD lord has no realm to ransom into (his titles went to
            # his heir; council_engine re-points a held officer there), so
            # only a living lord's titles count - top stays None otherwise.
            for tid, tier in _rows(conn, "MATCH (c:Character {id: $c})-"
                                         "[:HOLDS_TITLE]->(t:TitleNode) "
                                         f"WHERE {de.alive('c')} "
                                         "RETURN t.id, t.tier", {"c": lord}):
                key = (-de.TIER_ORDER.get(tier or "", 0), tid)
                if best is None or key < best[0]:
                    best = (key, tid)
            top = best[1] if best else None
    if top and top != captor_top:
        return top
    if war_id:
        w = _one(conn, "MATCH (w:WarNode {id: $w}) RETURN w.attacker_title, "
                       "w.defender_title", {"w": war_id})
        if w:
            return w[0] if w[1] == captor_top else w[1]
    return top or ""


def _place_in_keep(conn, cid, fort, st, *, house=False, live=None):
    """Anchor him LOCATED_IN the keep STRUCTURE (the roster reads Structure
    presence) and pick his room: a cell (pick_cell; the dungeon by default)
    or a free guest chamber (house arrest). Returns (place, room)."""
    keep = _keep_structure(conn, fort)
    if not keep:
        return "seat", ""
    _set_loc(conn, cid, keep)
    room, place = None, "cell"
    if house:
        room = free_guest_chamber(conn, fort, st, exclude=cid)
        place = "house" if room else "cell"
    if not room:
        from db import crime_actions
        # pick_cell reads occupancy from the live map + room anchors; prisoners
        # we placed are anchored on the keep, so lay our own rooms over it.
        occ = dict(live or {})
        for c, p in (st.get("p") or {}).items():
            if c != cid and p.get("fort") == fort and p.get("room"):
                occ.setdefault(c, p["room"])
        cell = crime_actions.pick_cell(conn, fort, cid, occ)
        room = cell[0] if cell else ""
        place = "cell"
    if live is not None:
        if room:
            live[cid] = room
        else:
            live.pop(cid, None)
    return place, room or ""


# ------------------------------------------------------------ capture/release

def capture(conn, cid, captor_top, day, cause, war_id="", ransom=None,
            locations=None, teardown_note="the lord was taken captive",
            until_day=0, home_fort=""):
    """Take him. THE door for every PRISONER_OF write. Idempotent: a man
    already held is not taken twice. Snapshots his home and his liege. At the
    PLAYER's materialised keep he goes to a cell; an AI captor keeps him at
    his seat as a guest (as ever); the player himself is led to the captor's
    seat (both LOCATED_IN and character_locations, with live scene teardown).
    Never call inside a transaction (it writes the state blob)."""
    if not cid or not captor_top or edge_of(conn, cid) or not _alive(conn, cid):
        return False
    we = _we()
    price = int(ransom if ransom is not None else worth_of(conn, cid))
    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                 "CREATE (c)-[:PRISONER_OF {war_id: $w, since_day: $d, "
                 "ransom: $r}]->(t)",
                 {"c": cid, "t": captor_top, "w": war_id or "", "d": int(day),
                  "r": price})
    st = load_state(conn)
    pid, tops = player_tops(conn)
    captor = pid if (pid and captor_top in tops) else ruler_of_title(conn, captor_top)
    fort = we._county_fort(conn, captor_top)
    home = home_fort or _home_of(conn, cid, avoid_fort=fort if (cause or "") == "war_hostage" else "")
    rec = {"top": captor_top, "captor": captor, "since": int(day),
           "war": war_id or "", "cause": cause or "", "home": home,
           "bed": _bed_of(conn, cid), "liege": _liege_of(conn, cid, captor_top,
                                                        war_id),
           "place": "seat", "fort": "", "room": "", "tried": {}, "ransom": "",
           "price_inst": "", "until_day": int(until_day or 0), "talks": 0}
    live = _live_locations()
    if cid != pid:
        try:
            from db import order_engine
            order_engine.clear(conn, cid)
        except Exception:
            pass
        _loose_hands(conn, cid)
    try:
        from db import infant_care as _ic_cap
        _ic_cap.settle_carried(conn, cid, reason="captured",
                               locations=(locations if isinstance(locations, dict) else live))
    except Exception as _exc_ic:
        print(f"[dungeon] infant settle skipped for {cid}: {_exc_ic}")
    if cid == pid:
        # Tear down active parleys/holds BEFORE relocating pid so formal council
        # excusal (post_parley_leave) and redress_many still see pid's pre-capture room.
        try:
            from db.departure import teardown_player_scene
            teardown_player_scene(conn, pid, note=teardown_note, bank=True)
        except Exception as exc:
            print(f"[dungeon] player capture teardown skipped: {exc}")
        _loose_hands(conn, cid)
    if cid == pid:
        rec["place"] = "chamber"
    if cid != pid and captor == pid and fort and _keep_structure(conn, fort):
        place, room = _place_in_keep(conn, cid, fort, st, live=live)
        rec.update({"place": place, "fort": fort, "room": room})
    elif cid == pid and fort:
        rec["fort"] = fort
        try:
            from db import heir_travel
            import move_engine
            move_engine._ward[0] = ""
            placed = heir_travel.place_player_headless(
                conn, pid, fort, locations=locations, reason="captured")
            rec["room"] = str(placed or "")
            if isinstance(live, dict):
                live[pid] = placed
        except Exception as exc:
            print(f"[dungeon] player capture placer failed, syncing live dict: {exc}")
            _set_loc(conn, cid, fort)
            if isinstance(live, dict):
                live[cid] = fort
            if isinstance(locations, dict):
                locations[cid] = fort
    elif fort:
        _set_loc(conn, cid, fort)
        if live is not None:
            live.pop(cid, None)
    st["p"][cid] = rec
    st["banished"].pop(cid, None)
    save_state(conn, st)
    if captor and captor != cid:
        try:
            from db import book_espionage as _be
            _be.on_capture_seize_books(conn, cid, captor, int(day))
        except Exception as _be_exc:
            print(f"[dungeon] book seizure skipped for {cid}: {_be_exc}")
    try:
        from db import feudal_dues
        feudal_dues.on_ransom_aid(conn, cid, int(day), day=int(day))
    except Exception:
        pass
    try:
        from db import knights as _knights
        _knights.sync_player_titles(conn)
    except Exception:
        pass
    # EVERY PRISONER_OF write passes here, so a plotter taken by arrest, a
    # doom, a caught spy or a war leaves or ends his plot in one place.
    try:
        from db import plots
        plots.on_member_imprisoned(conn, cid, captor, cause=cause or "",
                                   minute=int(day) * 1440)
    except Exception as exc:
        print(f"[dungeon] plot hook for {cid} skipped: {exc}")
    if (cause or "") == "war" and cid != pid:
        _handle_war_overflow(conn, cid, captor, fort, int(day), price)
    return True


def _loose_hands(conn, cid, rolled=None):
    """A man taken into the cells is no longer in the hall's doings: a held
    pose is let go, a live background talk loses him, his walk-up and the
    word he was bringing are dropped."""
    now_m = _now_min(conn)
    _pid = None
    try:
        import move_engine as _me_lh
        _pid = _me_lh.player_id()
    except Exception:
        _pid = None
    _rolled = rolled
    if _rolled is None:
        try:
            from db import npc_scene as _ns_lh
            _sc_lh = _ns_lh.live()
            if _sc_lh and cid in set(_ns_lh.member_cids(_sc_lh)):
                _rolled = getattr(_sc_lh.get("sess"), "bed_rolled_with", None)
        except Exception:
            _rolled = None
    try:
        from db import handshake
        _rel = handshake.release(conn, cid, now_m, player_id=_pid,
                                 rolled=_rolled)
        if _rel:
            # W4-fix (A6/C4): dress whoever was released (redress_if_bare skips
            # the player, sleepers, and anyone still held) so a partner left
            # behind in a 3+ person talk is never stranded bare.
            try:
                from db import dressing as _dr_lh
                _dr_lh.redress_many(conn, [cid] + list(_rel.get("partners") or ()))
            except Exception:
                pass
    except Exception as exc:
        print(f"[dungeon] hold of {cid} not loosed: {exc}")
    try:
        from db import npc_scene
        sc = npc_scene.live()
        if sc and cid in set(npc_scene.member_cids(sc)):
            if not npc_scene.leave(conn, cid, "taken away to the cells"):
                npc_scene.close("one of them was taken away to the cells")
    except Exception as exc:
        print(f"[dungeon] talk of {cid} not ended: {exc}")
    try:
        from db import idle_engine as ie
        n = ie._notes.get(cid) or {}
        n.pop("search", None)
        n.pop("opening_line", None)
        ie.consume_pending_approach(conn, cid)
    except Exception as exc:
        print(f"[dungeon] walk-up of {cid} not cleared: {exc}")
    try:
        from db import word
        word.drop_bearer(conn, cid)
    except Exception as exc:
        print(f"[dungeon] word of {cid} not dropped: {exc}")


def release_edge(conn, cid, war_id=None):
    """Delete the edge only - transaction-safe (no state write, no move).
    The peace transaction's term op uses it; `release` follows post-commit."""
    if war_id is None:
        conn.execute("MATCH (c:Character {id: $c})-[p:PRISONER_OF]->"
                     "(:TitleNode) DELETE p", {"c": cid})
    else:
        conn.execute("MATCH (c:Character {id: $c})-[p:PRISONER_OF]->"
                     "(:TitleNode) WHERE p.war_id = $w DELETE p",
                     {"c": cid, "w": war_id})


def release_war_edges(conn, war_id):
    """Every prisoner of one war, edges only (transaction-safe). Returns the
    cids it freed."""
    cids = sorted(r[0] for r in _rows(
        conn, "MATCH (c:Character)-[p:PRISONER_OF]->(:TitleNode) "
              "WHERE p.war_id = $w RETURN c.id", {"w": war_id}))
    if cids:
        conn.execute("MATCH (:Character)-[p:PRISONER_OF]->(:TitleNode) "
                     "WHERE p.war_id = $w DELETE p", {"w": war_id})
    return cids


def release(conn, cid, how, day=None, *, send_home=True, void_ransom=True,
            evict=True):
    """Let him go. The edge, his state, his place on the live map and his
    standing orders all go; his bed comes back; he is sent home (a living
    man only, never the player - captivity_release re-homes the lord).
    `evict=False` keeps him where he stands (a man saved on the field).
    Idempotent. Never inside a transaction."""
    day = today_ord(conn) if day is None else int(day)
    release_edge(conn, cid)
    st = load_state(conn)
    rec = st["p"].pop(cid, None) or {}
    if void_ransom:
        for _ik in ("ransom", "price_inst"):
            if rec.get(_ik):
                _void_instrument(conn, rec[_ik], "released")
    live = _live_locations()
    pid = player_id(conn)
    evict = evict and cid != pid      # the lord's feet are his own
    if evict and live is not None:
        live.pop(cid, None)
    if evict:
        try:
            from db import order_engine
            order_engine.clear(conn, cid)
        except Exception:
            pass
    alive = _alive(conn, cid)
    walked_knight = False
    if alive and cid != pid:
        if rec.get("place") == "house" and rec.get("bed") is not None:
            _set_bed(conn, cid, rec.get("bed") or "")
        if send_home:
            try:
                from db import knights as _knights
                rrow = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": cid})
                if rrow and "Household Knight" in (rrow[0] or []):
                    if _knights.walk_home(conn, cid):
                        walked_knight = True
            except Exception as exc:
                print(f"[dungeon] knight walk_home fell back: {exc}")
            if not walked_knight:
                home = rec.get("home") or _home_of(conn, cid)
                if home:
                    _set_loc(conn, cid, home)
    save_state(conn, st)
    tyr = rec.get("tyranny") if how in _LIFT_TYRANNY_HOWS else None
    if isinstance(tyr, dict) and tyr.get("captor"):
        tcap = tyr["captor"]
        for k in tyr.get("kin") or ():
            if _alive(conn, k):
                _bump(conn, k, tcap, "OPINION_OF", -ARREST_TYRANNY_KIN_OPINION)
                _bump(conn, k, tcap, "TRUST_OF", -ARREST_TYRANNY_KIN_TRUST)
        for c in tyr.get("court") or ():
            if _alive(conn, c):
                _bump(conn, c, tcap, "OPINION_OF", -ARREST_TYRANNY_COURT_OPINION)
                _bump(conn, c, tcap, "TRUST_OF", -ARREST_TYRANNY_COURT_TRUST)
                f_cur = _score(conn, c, tcap, "FEAR_OF")
                if f_cur > 0:
                    _bump(conn, c, tcap, "FEAR_OF", -min(ARREST_TYRANNY_COURT_FEAR, f_cur))
        if tyr.get("unjust_deed"):
            try:
                from db import deeds as _deeds
                _deeds.set_outcome(conn, tyr["unjust_deed"], "released",
                                   absolved=True, absolved_by=tcap)
            except Exception as exc:
                print(f"[dungeon] unjust_arrest absolve skipped: {exc}")
    if not walked_knight:
        try:
            from db import knights as _knights
            _knights.sync_player_titles(conn)
        except Exception:
            pass
    return {"ok": True, "how": how}


def on_death(conn, cid):
    """Post-commit, from death_engine.kill: drop his state, void every ransom
    instrument that names him, close his escape."""
    try:
        release_edge(conn, cid)
    except Exception:
        pass
    # Cheap for the common death (no prisoner): read only, write nothing.
    st = load_state(conn)
    touched = cid in st["p"] or cid in st["banished"] or any(
        e.get("cid") == cid and not e.get("done") for e in st["esc"].values())
    st["p"].pop(cid, None)
    for e in st["esc"].values():
        if e.get("cid") == cid:
            e["done"] = True
    st["banished"].pop(cid, None)
    try:
        from db import diplomacy as dp
        ds = dp.load_state(conn)
        hit = sorted(i for i, inst in ds["instruments"].items()
                     if inst.get("kind") in ("ransom_demand", "price_demand")
                     and (inst.get("payload") or {}).get("cid") == cid
                     and inst.get("state") in ("riding", "arrived"))
        for iid in hit:
            _void_instrument(conn, iid, "dead")
    except Exception as exc:
        print(f"[dungeon] ransom void on death skipped: {exc}")
    if touched:
        save_state(conn, st)


def _void_instrument(conn, inst_id, why):
    try:
        from db import diplomacy as dp
        dp.void(conn, inst_id, why)
    except Exception as exc:
        print(f"[dungeon] void {inst_id} skipped: {exc}")


def room_overrides(conn, fort_id):
    """{cid: room} for tick_engine._castle_pass, merged into the story
    overrides BEFORE role stationing: a prisoner keeps his cell (or his guest
    chamber) whatever office he holds at home and whatever the hour."""
    if not fort_id:
        return {}
    st = load_state(conn)
    out = {}
    for cid, p in sorted((st.get("p") or {}).items()):
        if p.get("fort") == fort_id and p.get("room") \
                and p.get("place") == "cell":  # OI-2864: house arrest roams keep
            out[cid] = p["room"]
    return out


def prisoner_cids(conn, cids):
    """The held among `cids` (PRISONER_OF), for the gaoler's held set."""
    ids = sorted({c for c in cids if c})
    if not ids:
        return set()
    return {r[0] for r in _rows(
        conn, "MATCH (c:Character)-[:PRISONER_OF]->(:TitleNode) "
              "WHERE c.id IN $ids RETURN c.id", {"ids": ids})}


def _player_seat_fort(conn, pid=None):
    pid = pid or player_id(conn)
    if not pid: return ""
    from db import word as _w_sf
    top = _captor_top(conn, pid)
    return _w_sf.seat_of(conn, pid) or (_we()._county_fort(conn, top) if top else "") or next(
        (p["fort"] for p in (load_state(conn).get("p") or {}).values() if p.get("captor") == pid and p.get("fort")), "")

def _fort_household(conn, fort):
    try:
        from db.roster import fort_roster
        return {r["id"] for r in (fort_roster(conn, fort, deep=True) if fort else ()) if r.get("id") and not r.get("is_placeholder")}
    except Exception: return set()

def recent_tidings(conn, limit=6):
    try: return [str(r[1]) for r in (load_state(conn).get("tidings") or [])[-limit:] if isinstance(r, (list, tuple)) and len(r) >= 2 and r[1]]
    except Exception: return []

def _tell_keep(conn, fort, facts, subjects, kind, *, bearer=None, urgent=False):
    try:
        from db import needs as _nd, word as _w
        if fort and not getattr(_nd, "SPAN_SUSPEND", False):
            _w.send_word(conn, facts=facts, subjects=subjects, origin_id=fort, scope=_w.HOUSEHOLD, kind=kind,
                         bearer=(bearer or _gaoler_of(conn, fort) or _w.steward_of(conn, fort) or None), urgent=urgent)
    except Exception as exc: print(f"[dungeon] {kind} word skipped: {exc}")

def _house_arrest_eligible(conn, cid, rec):
    if (rec.get("cause") or "") in ("envoy_hostage", "war_hostage", "hostage"): return True
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_noble, false)", {"c": cid}) if cid else None
    return bool((row and row[0]) or _titles_of(conn, cid))

def _held_rows(conn):
    return _rows(conn, "MATCH (c:Character)-[p:PRISONER_OF]->(t:TitleNode) WHERE NOT coalesce(c.is_dead, false) "
                       "RETURN c.id, t.id, coalesce(p.ransom, 0), coalesce(c.is_noble, false), coalesce(c.council_of, '') ORDER BY c.id")

def _vip_sets(conn):
    return ({r[0] for r in _rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) RETURN DISTINCT c.id")},
            {r[0] for r in _rows(conn, "MATCH (c:Character)-[:HEIR_TO]->(:TitleNode) RETURN DISTINCT c.id")})

def _is_low_value_commoner(conn, cid, rec, ransom, *, vip=None, noble_val=None, council_of=None):
    if not cid or cid == player_id(conn) or (rec.get("cause") or "") in ("hostage", "war_hostage", "envoy_hostage"): return False
    if noble_val is None or council_of is None:
        row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_noble, false), coalesce(c.council_of, '')", {"c": cid})
        noble_val, council_of = (bool(row[0]), row[1] or "") if row else (False, "")
    titled, heirs = vip if vip is not None else _vip_sets(conn)
    return not noble_val and not council_of and cid not in titled and cid not in heirs and int(ransom or 0) <= int(_we().RANSOM_KNIGHT) // 4

def _place_cids(conn, fort_id, places):
    pm = load_state(conn).get("p") or {}
    return {r[0] for r in _held_rows(conn) if ((pm.get(r[0]) or {}).get("place") or "seat") in places and (not fort_id or (pm.get(r[0]) or {}).get("fort") == fort_id)}
def celled_cids(conn, fort_id=None): return _place_cids(conn, fort_id, ("cell", "chamber") if fort_id else ("cell", "seat", "chamber"))
def house_arrest_cids(conn, fort_id=None): return _place_cids(conn, fort_id, ("house",))
def is_guarded(conn, cid):
    rec = (load_state(conn).get("p") or {}).get(cid) or {} if (cid and held(conn, cid)) else {}
    return bool(rec.get("place") == "house" and rec.get("guarded"))

def toggle_guard(conn, captor, cid, day_ord=None):
    st = load_state(conn)
    rec = st["p"].get(cid) if (cid and held(conn, cid)) else None
    err = ("he is not yours to guard" if (not rec or not _captor_ok(conn, captor, cid))
           else ("only a prisoner under house arrest may have a guard posted" if rec.get("place") != "house" else ""))
    if err: return {"ok": False, "guarded": False, "guard_upkeep_d": GUARD_UPKEEP_D, "line": "", "why_not": err}
    rec["guarded"] = new_g = not bool(rec.get("guarded"))
    save_state(conn, st)
    nm = _name(conn, cid)
    return {"ok": True, "guarded": new_g, "guard_upkeep_d": GUARD_UPKEEP_D,
            "line": f"A guard is posted outside {nm}'s chamber ({GUARD_UPKEEP_D}d/month)." if new_g else f"The guard on {nm} is dismissed."}

def capacity_of(conn, fort_id, *, captor="", day_ord=None):
    from db import crime_actions as _ca
    pm, today, pid = load_state(conn).get("p") or {}, today_ord(conn) if day_ord is None else int(day_ord), player_id(conn)
    cap_cid = captor or (pid if (fort_id and pid and fort_id == _player_seat_fort(conn, pid)) else "")
    rooms = _ca._lockup_rooms(conn, fort_id) if fort_id else []
    num_cells = sum(1 for _r, _n, role in rooms if role == "cell")
    cap = max(_ca.MIN_KEEP_CAP, num_cells * _ca.CELL_CAP_COMMONER + _ca.GAOL_PASSAGE_CAP) if rooms else (16 if (cap_cid and _top_tier(conn, cap_cid) >= 2) else 10)
    vip, held_n, eff, counted, low_comm = _vip_sets(conn), 0, 0, set(), 0
    for cid, _t, ransom, is_nob, cof in _held_rows(conn):
        rec = pm.get(cid) or {}
        pl, rf, rc = rec.get("place") or "seat", rec.get("fort") or "", rec.get("captor") or ""
        if (fort_id and rf == fort_id and pl == "cell") or (cap_cid and rc == cap_cid and (pl in ("cell", "seat") if not fort_id else (not rf and pl == "seat"))):
            counted.add(cid)
            held_n, eff = held_n + 1, eff + (_ca.CELL_CAP_COMMONER if is_nob else 1)
            low_comm += int(_is_low_value_commoner(conn, cid, rec, ransom, vip=vip, noble_val=bool(is_nob), council_of=cof))
    if fort_id:
        try:
            from db import outfit_store as _os_cap
            if _os_cap.has_column(conn, "Character", "gaoled_until_day"):
                from db.roster import fort_tree_ids
                tree = fort_tree_ids(conn, fort_id)
                for cid, loc, is_nob in _rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) WHERE coalesce(c.gaoled_until_day, 0) > $d AND NOT coalesce(c.is_dead, false) RETURN c.id, l.id, coalesce(c.is_noble, false) ORDER BY c.id", {"d": today}):
                    if cid not in counted and loc in tree:
                        counted.add(cid)
                        held_n, eff = held_n + 1, eff + (_ca.CELL_CAP_COMMONER if is_nob else 1)
        except Exception as exc: print(f"[dungeon] sentenced capacity scan skipped: {exc}")
    ratio, ov = eff / float(max(1, cap)), max(0, eff - cap)
    return {"held": held_n, "effective": eff, "cap": cap, "cells": num_cells,
            "status": "packed" if ratio > 1.5 else ("crowded" if ratio > 1.0 else "normal"),
            "load_ratio": round(ratio, 3), "overflow": ov, "overflow_commoners": min(low_comm, ov) if ov > 0 else 0}

def displace_commoner_for_noble(conn, fort_id, new_cid):
    from db import crime_actions as _ca
    rooms = _ca._lockup_rooms(conn, fort_id) if fort_id else []
    cells, passages = [r for r, _n, role in rooms if role == "cell"], [r for r, _n, role in rooms if role == "gaol"]
    if not cells or not passages: return ""
    st, live = load_state(conn), _live_locations()
    pm, inside = st.get("p") or {}, {r: set() for r in cells}
    loc_rows = _rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) WHERE l.id IN $ids RETURN c.id, l.id", {"ids": sorted(inside)})
    anchored = {c for c, _rm in loc_rows}
    for c, rm in [(c, r.get("room")) for c, r in pm.items() if r.get("fort") == fort_id and r.get("place") == "cell"] + list((live or {}).items()) + loc_rows:
        if c != new_cid and rm in inside: inside[rm].add(c)
    cur = (pm.get(new_cid) or {}).get("room")
    if cur in cells and not inside[cur]: return cur
    empty, vip = [r for r in cells if not inside[r]], _vip_sets(conn)
    cands = [(0, empty[0], [])] if empty else sorted(
        (len(inside[r]), r, sorted(inside[r])) for r in cells
        if all(c in pm and _is_low_value_commoner(conn, c, pm[c], (edge_of(conn, c) or (0, 0, 0, 0))[3], vip=vip) for c in inside[r]))
    if not cands: return ""
    chosen, displaced = cands[0][1], cands[0][2]
    keep_s = _keep_structure(conn, fort_id) or passages[0]
    for c, rm in [(c, passages[0]) for c in displaced] + [(new_cid, chosen)]:
        if c in pm: pm[c]["room"] = rm
        if live is not None: live[c] = rm
        if c in displaced and c in anchored: _set_loc(conn, c, keep_s)
    save_state(conn, st)
    return chosen

def parole_overflow(conn, captor, day_ord=None, *, target_ratio=1.0):
    day, pid = today_ord(conn) if day_ord is None else int(day_ord), player_id(conn)
    fort = _player_seat_fort(conn, captor) if (captor and captor == pid) else (_we()._county_fort(conn, _captor_top(conn, captor)) if captor else "")
    cap_d = capacity_of(conn, fort, captor=captor, day_ord=day)
    target_max, eff, names = int(cap_d["cap"] * float(target_ratio)), int(cap_d["effective"]), []
    if eff > target_max:
        pm, vip = load_state(conn).get("p") or {}, _vip_sets(conn)
        for _p, _r, cid in sorted((0 if (pm.get(cid) or {}).get("cause") == "war" else 1, int(ransom or 0), cid)
                                  for cid, _t, ransom, nob, cof in _held_rows(conn)
                                  if (pm.get(cid) or {}).get("captor") == captor and ((pm.get(cid) or {}).get("place") or "seat") in ("cell", "seat")
                                  and _is_low_value_commoner(conn, cid, pm.get(cid) or {}, ransom, vip=vip, noble_val=bool(nob), council_of=cof)):
            if eff <= target_max: break
            names.append(_name(conn, cid))
            release(conn, cid, "paroled", day)
            eff -= 1
        cap_d = capacity_of(conn, fort, captor=captor, day_ord=day)
    n = len(names)
    return {"ok": True, "released": n, "names": names, "capacity": cap_d,
            "line": f"Paroled {n} overflow captive{'s' if n != 1 else ''} on oath." if n else "No overflow commoners to parole."}

def _maybe_warn_crowded(conn, fort, cap, day_ord, note="", tiding="", st=None):
    own, st = st is None, load_state(conn) if st is None else st
    wd = st.setdefault("warn_day", {})
    if fort and day_ord - int(wd.get(fort) or 0) >= 14:
        wd[fort] = day_ord
        st["tidings"].append([day_ord, tiding or f"The cells are {cap['status']} ({cap['effective']}/{cap['cap']}).", ""])
        if own: save_state(conn, st)
        _tell_keep(conn, fort, [note or f"The cells are {cap['status']} ({cap['effective']}/{cap['cap']}): extra watch and rations are needed, and prisoners grow restless."], [], "dungeon_crowded")

def _handle_war_overflow(conn, cid, captor, fort, day_ord, ransom):
    pid, rec = player_id(conn), (load_state(conn).get("p") or {}).get(cid) or {}
    if captor == pid and fort and not _is_low_value_commoner(conn, cid, rec, ransom):
        displace_commoner_for_noble(conn, fort, cid)
    cap = capacity_of(conn, fort or "", captor=captor, day_ord=day_ord)
    if cap["load_ratio"] > 1.25 and captor and captor != pid:
        parole_overflow(conn, captor, day_ord, target_ratio=1.25)
    elif cap["load_ratio"] > 1.25 and captor == pid and fort:
        _maybe_warn_crowded(conn, fort, cap, day_ord, f"War captives crowd the cells ({cap['effective']}/{cap['cap']}); commoner overflow may be paroled on oath.", f"The cells are overflowing with war captives ({cap['effective']}/{cap['cap']}).")

def on_priced_peace_leftovers(conn, war_id, day_ord):
    rows = _rows(conn, "MATCH (c:Character)-[p:PRISONER_OF]->(t:TitleNode) WHERE p.war_id = $w AND NOT coalesce(c.is_dead, false) RETURN c.id, t.id ORDER BY c.id", {"w": str(war_id)}) if war_id else []
    if not rows: return 0
    conn.execute("MATCH (:Character)-[p:PRISONER_OF]->(:TitleNode) WHERE p.war_id = $w SET p.war_id = ''", {"w": str(war_id)})
    st, pid, by_cap = load_state(conn), player_id(conn), {}
    for cid, top in rows:
        rec = st["p"].get(cid)
        if isinstance(rec, dict): rec["war"] = ""
        cap_cid = (rec.get("captor") if isinstance(rec, dict) else "") or captor_of(conn, cid) or ruler_of_title(conn, top)
        if cap_cid: by_cap.setdefault(cap_cid, []).append(cid)
    save_state(conn, st)
    for cap_cid, cids in sorted(by_cap.items()):
        if cap_cid == pid:
            fort = _player_seat_fort(conn, pid)
            cap = capacity_of(conn, fort, captor=pid, day_ord=day_ord) if fort else {}
            if fort and cap.get("load_ratio", 0) > 1.25: _maybe_warn_crowded(conn, fort, cap, day_ord)
        else:
            parole_overflow(conn, cap_cid, day_ord, target_ratio=1.25)
            pm2 = load_state(conn).get("p") or {}
            for cid in cids:
                if held(conn, cid) and not ransom_in_flight(conn, pm2.get(cid) or {}):
                    apply_fate(conn, cap_cid, cid, "ransom", by="ai", day=int(day_ord))
    return len(rows)


def set_place(conn, cid, place):
    """The cell chip: 'cell' or 'house' (house arrest) at the player's keep.
    Returns (ok, reason)."""
    st = load_state(conn)
    rec = st["p"].get(cid)
    if not rec or not held(conn, cid):
        return False, "he is not held"
    fort = rec.get("fort") or ""
    if not fort:
        return False, "he is not held at your keep"
    live = _live_locations()
    if place == "house":
        if rec.get("place") == "house":
            return False, "he is under house arrest already"
        if not _house_arrest_eligible(conn, cid, rec):
            return False, "only nobles and hostages are kept under house arrest"
        room = free_guest_chamber(conn, fort, st, exclude=cid)
        if not room:
            return False, "every guest chamber is taken"
        if rec.get("place") != "house":
            rec["bed"] = _bed_of(conn, cid)
        _set_bed(conn, cid, room)
        rec.pop("bribe_boost", None)
        rec.update({"place": "house", "room": room})
        if live is not None:
            live[cid] = room
    else:
        if rec.get("place") == "cell":
            return False, "he is in the cells already"
        if rec.get("place") == "house":
            _set_bed(conn, cid, rec.get("bed") or "")
        rec.pop("guarded", None)
        rec["place"] = "seat"
        place_, room = _place_in_keep(conn, cid, fort, st, live=live)
        rec.update({"place": place_, "room": room})
    st["p"][cid] = rec
    save_state(conn, st)
    return True, ""


def note_talk(conn, cid):
    """The lord talked with him in his captivity (the rapport the concubine's
    reaction reads). A seam for the parley; counted, nothing else."""
    st = load_state(conn)
    rec = st["p"].get(cid)
    if rec:
        rec["talks"] = int(rec.get("talks") or 0) + 1
        save_state(conn, st)


# ------------------------------------------------------------------- worth

def worth_of(conn, cid):
    """His ransom, by station: a ruler by his highest tier; a noble a knight's
    price; anyone else a little."""
    from db import death_engine as de
    tiers = [r[0] for r in _rows(conn, "MATCH (c:Character {id: $c})-"
                                       "[:HOLDS_TITLE]->(t:TitleNode) RETURN t.tier",
                                 {"c": cid})]
    top = max((de.TIER_ORDER.get(t or "", 0) for t in tiers), default=0)
    base = _we().RANSOM_KNIGHT
    if top >= 4:
        return base * 15
    if top == 3:
        return base * 10
    if top == 2:
        return base * 7
    if top == 1:
        return base * 5
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_noble, false)",
               {"c": cid})
    return base if row and row[0] else base // 4


def _age(conn, cid):
    from db import deeds
    return deeds.age_now(conn, cid)


def _minor(conn, cid):
    from db import ages
    return ages.is_minor(_age(conn, cid))


def _close_kin(conn, a, b):
    try:
        from db.household_generator import _close_kin as ck
        return bool(ck(conn, a, b))
    except Exception:
        return False


def _kin_ids(conn, cid):
    out = set()
    try:
        from db.household_generator import close_kin_set
        out |= set(close_kin_set(conn, cid))
    except Exception:
        pass
    out |= {r[0] for r in _rows(conn, "MATCH (x:Character {id: $a})-[:MARRIED_TO]-"
                                      "(y:Character) RETURN DISTINCT y.id", {"a": cid})}
    out.discard(cid)
    return out


def _widows(conn, cid):
    """The souls `cid`'s death widowed (death_engine: survivor -[:WIDOW_OF]->
    the dead). A fate that kills writes its deed AFTER the kill, when the
    MARRIED_TO is already gone: without this the executed man's own wife
    neither heard of it nor was wronged by it (dungeon_probe C.12)."""
    try:                                   # WIDOW_OF is made lazily (death_engine.ensure_schema)
        return {r[0] for r in _rows(conn, "MATCH (w:Character)-[:WIDOW_OF]->"
                                          "(c:Character {id: $c}) RETURN DISTINCT w.id",
                                    {"c": cid})}
    except Exception:
        return set()


def _spouses(conn, cid):
    return sorted({r[0] for r in _rows(
        conn, "MATCH (x:Character {id: $a})-[:MARRIED_TO]-(y:Character) "
              "WHERE NOT coalesce(y.is_dead, false) RETURN DISTINCT y.id",
        {"a": cid})})


def _faith(conn, cid):
    from db import religion
    rid, _n = religion.religion_of(conn, cid)
    return rid


def _doctrine(conn, cid, key, default=None):
    from db import religion
    return religion.doctrine_of(conn, cid, key, default)


def _titles_of(conn, cid):
    return sorted(r[0] for r in _rows(conn, "MATCH (c:Character {id: $c})-"
                                            "[:HOLDS_TITLE]->(t:TitleNode) "
                                            "RETURN t.id", {"c": cid}))


def _top_tier(conn, cid):
    from db import death_engine as de
    return max((de.TIER_ORDER.get(r[0] or "", 0) for r in _rows(
        conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
              "RETURN t.tier", {"c": cid})), default=0)


_CTX = {"t": 0.0, "ctx": None}


def _ctx(conn):
    """One WarContext per burst of reads (it loads the titled graph)."""
    import time
    now = time.monotonic()
    if _CTX["ctx"] is None or now - _CTX["t"] > 1.0:
        _CTX["ctx"] = _we().WarContext(conn, 0)
        _CTX["t"] = now
    return _CTX["ctx"]


def _ctx_reset():
    _CTX["ctx"] = None


def _realm_top(conn, tid):
    if not tid:
        return ""
    try:
        return _ctx(conn).realm_top(tid)
    except Exception:
        return tid


# ---------------------------------------------------------------- the payer

def _ransom_payer(conn, cid, rec=None):
    """(payer_cid, payer_top) - who is asked for him (D8): the ruler of his
    snapshot liege realm (the WarNode by id when the snapshot is empty, even
    after the war ended). When he IS that ruler his realm still pays and his
    heir (else his nearest free kin) answers the letter. A landless man with
    no realm: his closest landed kin."""
    rec = rec or (load_state(conn)["p"].get(cid) or {})
    top = rec.get("liege") or ""
    if not top:
        e = edge_of(conn, cid)
        top = _liege_of(conn, cid, e[0] if e else "", e[1] if e else "")
    if top:
        ruler = ruler_of_title(conn, top)
        if ruler and ruler != cid:
            return ruler, top
        heir = _one(conn, "MATCH (h:Character)-[:HEIR_TO]->(t:TitleNode {id: $t}) "
                          "WHERE NOT coalesce(h.is_dead, false) AND h.id <> $c "
                          "RETURN h.id ORDER BY h.id", {"t": top, "c": cid})
        if heir:
            return heir[0], top
        for k in sorted(_kin_ids(conn, cid)):
            if _alive(conn, k) and not edge_of(conn, k):
                return k, top
        return "", top
    for k in sorted(_kin_ids(conn, cid)):
        if not _alive(conn, k) or edge_of(conn, k):
            continue
        ts = _titles_of(conn, k)
        if ts:
            return k, ts[0]
    return "", ""


def _inst_in_flight(conn, rec, key):
    iid = (rec or {}).get(key) or ""
    if not iid:
        return None
    try:
        from db import diplomacy as dp
        insts = dp.load_state(conn)["instruments"]
        inst = insts.get(iid)
        if not inst or inst.get("state") not in ("riding", "arrived"):
            return None
        if inst.get("state") == "arrived" and any(
            r.get("reply_of") == iid and r.get("state") != "riding"
            for r in insts.values() if isinstance(r, dict)
        ):
            return None
        return inst
    except Exception:
        return None


def ransom_in_flight(conn, rec):
    return _inst_in_flight(conn, rec, "ransom")


def price_in_flight(conn, rec):
    return _inst_in_flight(conn, rec, "price_inst")


def active_price_demand(conn, pid=None, *, include_riding=False):
    pid = pid or player_id(conn)
    e = edge_of(conn, pid) if pid else None
    if not e or not _alive(conn, pid):
        return None
    states = ("riding", "arrived") if include_riding else ("arrived",)
    inst = price_in_flight(conn, (load_state(conn).get("p") or {}).get(pid))
    if inst and inst.get("state") in states and (inst.get("payload") or {}).get("captor_top") == e[0]:
        return inst
    try:
        from db import diplomacy as dp
        return next((c for c in sorted(dp.load_state(conn)["instruments"].values(), key=lambda x: x.get("id", ""))
                     if c.get("kind") == "price_demand" and c.get("state") in states
                     and c.get("to_cid") == pid and (c.get("payload") or {}).get("cid") == pid
                     and (c.get("payload") or {}).get("captor_top") == e[0]), None)
    except Exception:
        return None


def _player_coin_source(conn, pid, amount, captor_top=""):
    from db import purse
    if purse.balance(conn, (purse.CHAR, pid)) >= amount:
        return (purse.CHAR, pid)
    rows = sorted(_rows(conn, "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) "
                              "RETURN t.id, t.tier, coalesce(t.gold, 0) ORDER BY t.id", {"p": pid}),
                  key=lambda r: (-int(r[2] or 0), 0 if r[1] == "Count" else 1, str(r[0])))
    return next(((purse.TITLE, t) for t, _tr, g in rows if t != captor_top and int(g or 0) >= amount), None)


# ------------------------------------------------------------------- gates

def _captor_ok(conn, captor_cid, cid):
    e = edge_of(conn, cid)
    if not e or not captor_cid:
        return False
    pid, tops = player_tops(conn)
    if captor_cid == pid:
        return e[0] in tops
    return captor_cid == ruler_of_title(conn, e[0])


def _chain_up(conn, tid):
    ctx = _ctx(conn)
    out, cur = [], tid
    while cur and cur not in out and len(out) < 8:
        out.append(cur)
        cur = ctx._liege.get(cur)
    return out


def fealty_why_not(conn, captor_cid, cid, cap_top=None):
    """Pure admissibility check for an oath of fealty from `cid` to `captor_cid`
    (D9). Returns None when admissible, or the refusal reason."""
    if _minor(conn, cid):
        return "a minor cannot swear fealty"
    mine = _titles_of(conn, cid)
    if not mine:
        return "holds no lands"
    if cid == captor_cid:
        return "you cannot ask fealty of yourself"
    from db import death_engine as de
    ctx = _ctx(conn)
    own = sorted(mine, key=lambda t: (
        -de.TIER_ORDER.get(ctx._title.get(t, ("",))[0], 0), t))[0]
    if not cap_top or cap_top not in ctx._title:
        cap_titles = _titles_of(conn, captor_cid)
        cap_top = (sorted(cap_titles, key=lambda t: (
            -de.TIER_ORDER.get(ctx._title.get(t, ("",))[0], 0), t))[0]
            if cap_titles else "")
    if not cap_top:
        return "you hold no title to receive homage"
    chain = set(_chain_up(conn, cap_top))
    if set(mine) & chain:
        return "you cannot ask fealty of your own liege"
    if ctx._liege.get(own) in chain:
        return "already your vassal"
    if _top_tier(conn, cid) >= _top_tier(conn, captor_cid):
        return "not of lower rank than your top title"
    return None


def _price_options(conn, captor_cid, cid, rec):
    """[{arg, label}] - what he may buy his freedom with (D9): fealty only
    when his top tier is BELOW the captor's and no cycle forms; a title only
    if it is not his last (never the player's last); a claim only on the
    captor's realm."""
    out = []
    pid = player_id(conn)
    cap_top = rec.get("top") or ""
    cap_realm = _realm_top(conn, cap_top)
    mine = _titles_of(conn, cid)
    if mine:
        from db import death_engine as de
        ctx = _ctx(conn)
        own = sorted(mine, key=lambda t: (
            -de.TIER_ORDER.get(ctx._title.get(t, ("",))[0], 0), t))[0]
        if fealty_why_not(conn, captor_cid, cid, cap_top=cap_top) is None:
            out.append({"arg": "fealty", "label": "swear fealty"})
        if len(mine) > 1:
            skip = {own}
            counts = [t for t in mine if (ctx._title.get(t, ("",))[0] == "Count")]
            if cid == pid:
                try:
                    from player_api import primary_seat
                    seat_tid = primary_seat(conn, pid)[0] or ""
                except Exception:
                    seat_tid = ""
                skip = {seat_tid} if seat_tid else {own}
                if de.TIER_ORDER.get(ctx._title.get(own, ("",))[0], 0) > 1:
                    skip.add(own)
            for t in mine:
                if t in skip or (cid == pid and t in counts and len(counts) <= 1):
                    continue
                out.append({"arg": f"cede:{t}",
                            "label": f"cede {ctx.title_name(t)}"})
    for (t,) in _rows(conn, "MATCH (c:Character {id: $c})-[:CLAIM_ON]->"
                            "(t:TitleNode) RETURN t.id ORDER BY t.id", {"c": cid}):
        if cap_realm and _realm_top(conn, t) == cap_realm:
            out.append({"arg": f"renounce:{t}", "label":
                        f"renounce the claim on {_ctx(conn).title_name(t)}"})
    return out


def _cession_liege(conn, captor, t, top):
    """The de facto lord a ceded title answers to under its new holder (OI-2861,
    matching war_engine transfer_title): file inside the captor's own highest
    strictly-greater title when one exists, else walk up his chain without cycles."""
    from db import death_engine as de
    ctx = _ctx(conn)
    mine = de.TIER_ORDER.get(ctx._title.get(t, ("",))[0], 0)
    own = [x for x in _titles_of(conn, captor) if x != t]
    anchor = sorted(own, key=lambda x: (-de.TIER_ORDER.get(ctx._title.get(x, ("",))[0], 0), x))[0] if own else top
    for x in _chain_up(conn, anchor or top):
        if x != t and de.TIER_ORDER.get(ctx._title.get(x, ("",))[0], 0) > mine and t not in _chain_up(conn, x):
            return x
    return None


def _concubine_why_not(conn, captor_cid, cid):
    """D4: capacity (cap > 0, room left), adult (fenced by the caller), the
    custom's sexes as can_marry encodes them, never close kin. can_marry
    itself is NOT asked: it refuses the married and the betrothed, whom this
    fate severs."""
    from db import religion_mechanics as rm
    cap = rm.marriage_capacity(conn, captor_cid)
    if cap["concubines_max"] <= 0:
        return "your faith keeps no concubines"
    if cap["concubines"] >= cap["concubines_max"]:
        return "your house is full"
    g = {r[0]: r[1] for r in _rows(conn, "MATCH (c:Character) WHERE c.id IN $ids "
                                         "RETURN c.id, c.gender",
                                   {"ids": [captor_cid, cid]})}
    if not g.get(captor_cid) or g.get(captor_cid) == g.get(cid):
        return "no custom joins you so"
    if _close_kin(conn, captor_cid, cid):
        return "he is your own blood"
    # Never one's own wife, concubine or former wife: the fate severs a
    # captive's marriage to SOMEONE ELSE (marriage-under-strain P0).
    for rel, why in (("MARRIED_TO", "she is already your wife"),
                     ("CONCUBINE_OF", "she is already your concubine"),
                     ("FORMER_SPOUSE_OF", "she was your wife once"),
                     ("FORMER_CONCUBINE_OF", "you put her aside once")):
        try:
            if _rows(conn, f"MATCH (a:Character {{id: $a}})-[:{rel}]-"
                           "(b:Character {id: $b}) RETURN a.id",
                     {"a": captor_cid, "b": cid}):
                return why
        except Exception:
            pass    # lazy marriage-law table
    try:
        from db import contact_engine
        if contact_engine.romance_barred(conn, captor_cid, cid):
            return "it may not be"
    except Exception:
        pass
    return ""


def fate_options(conn, captor_cid, cid, day=None):
    """Every fate with `available` and, when not, `why_not` (fixed words)."""
    day = today_ord(conn) if day is None else int(day)
    st = load_state(conn)
    rec = st["p"].get(cid) or {}
    pid = player_id(conn)
    out = []
    is_held = held(conn, cid)
    ok_captor = is_held and _captor_ok(conn, captor_cid, cid)
    minor = _minor(conn, cid) if is_held else False
    tried = rec.get("tried") or {}
    in_flight = ransom_in_flight(conn, rec) if is_held else None
    p_flight = price_in_flight(conn, rec) if is_held else None
    for fate in FATES:
        why = ""
        if not is_held:
            why = "he is not held"
        elif not ok_captor:
            why = "he is not yours to judge"
        elif cid == pid and fate not in ("release", "ransom", "price"):
            why = "the lord is never so used"
        elif fate == "ransom":
            if in_flight:
                why = "a ransom is already asked"
            elif cid == pid and p_flight:
                why = "a price is already asked"
            elif cid != pid and not _ransom_payer(conn, cid, rec)[0]:
                why = "no kin can be found to ask"
        elif fate in ("execute", "torture", "sacrifice", "concubine") and minor:
            why = "he is a child"
        elif fate == "sacrifice":
            from db import religion_mechanics as rm
            why = rm.human_sacrifice_why_not(conn, captor_cid, cid, day_ord=day)
        elif fate == "concubine":
            why = _concubine_why_not(conn, captor_cid, cid)
        elif fate == "conversion":
            cf, pf = _faith(conn, captor_cid), _faith(conn, cid)
            if not cf or cf == pf:
                why = "he keeps your faith already"
            elif int(rec.get("conv") or 0) > day:
                why = "he has refused, and the refusal stands"
        elif fate == "torture":
            if day - int(tried.get("torture", -10 ** 6)) < TORTURE_COOLDOWN:
                why = "he has not mended from the last time"
        elif fate == "price":
            if cid == pid and p_flight:
                why = "a price is already asked"
            elif not _price_options(conn, captor_cid, cid, rec):
                why = "he has nothing you would take"
            elif day - int(tried.get("price", -10 ** 6)) < PRICE_COOLDOWN:
                why = "he refused the price; ask again later"
        elif fate == "banish":
            mine = _titles_of(conn, cid)
            cap_realm = _realm_top(conn, rec.get("top") or "")
            if mine and _realm_top(conn, mine[0]) != cap_realm:
                why = "a ruler of another realm cannot be banished"
        elif fate == "recruit":
            if _titles_of(conn, cid):
                why = "a landed lord keeps his own court"
            elif _score(conn, cid, captor_cid, "OPINION_OF") < 0:
                why = "he thinks too ill of you"
        elif fate in ("cell", "house_arrest"):
            if not rec.get("fort"):
                why = "he is not held at your keep"
            elif fate == "cell" and rec.get("place") == "cell":
                why = "he is in the cells already"
            elif fate == "house_arrest" and rec.get("place") == "house":
                why = "he is under house arrest already"
            elif fate == "house_arrest" and not _house_arrest_eligible(conn, cid, rec):
                why = "only nobles and hostages are kept under house arrest"
            elif fate == "house_arrest" and not free_guest_chamber(
                    conn, rec["fort"], st, exclude=cid):
                why = "every guest chamber is taken"
        item = {"fate": fate, "label": FATE_LABELS[fate],
                "available": not why, "why_not": why}
        if fate == "price" and not why:
            item["options"] = _price_options(conn, captor_cid, cid, rec)
        out.append(item)
    return out


def _why(options, fate):
    for o in options:
        if o["fate"] == fate:
            return "" if o["available"] else (o["why_not"] or "it may not be")
    return "no such fate"


# -------------------------------------------------------------------- deeds

def _deed_id(kind, cid, day):
    from db import deeds
    return f"deed_{kind}_{deeds.h(f'{cid}|{day}')}"


def _knowers(conn, kind, captor, cid, rec):
    """The bounded set that hears of a fate: the prisoner (alive), his spouse
    and close kin, his liege's ruler, his rivals among the rulers, and for a
    sacrifice the zealous rulers of the captor's faith."""
    cand = {cid} | _kin_ids(conn, cid) | _widows(conn, cid)
    liege = ruler_of_title(conn, rec.get("liege") or "")
    if liege:
        cand.add(liege)
    try:
        rulers = set(_ctx(conn)._ruler.values())
    except Exception:
        rulers = set()
    rivals = {r[0] for r in _rows(conn, "MATCH (x:Character {id: $a})-[:IS_RIVAL]-"
                                        "(y:Character) RETURN DISTINCT y.id",
                                  {"a": cid})}
    rivals |= {r[0] for r in _rows(conn, "MATCH (a:Character)-[o:OPINION_OF]->"
                                         "(b:Character {id: $b}) WHERE o.score <= -40 "
                                         "RETURN DISTINCT a.id", {"b": cid})}
    cand |= (rivals & rulers)
    if kind == "prisoner_sacrificed":
        faith = _faith(conn, captor)
        if faith:
            from db import temperament
            for r in sorted(rulers):
                if _faith(conn, r) == faith and int(
                        temperament.values_of(conn, r).get("zeal") or 0) > 40:
                    cand.add(r)
    # OI-2554: captor's household learns of the prisoner's fate too.
    cand |= _fort_household(conn, rec.get("fort") or _we()._county_fort(conn, rec.get("top") or ""))
    cand.discard(captor)
    cand.discard("")
    ids = sorted(cand)
    if not ids:
        return []
    return sorted(r[0] for r in _rows(
        conn, "MATCH (c:Character) WHERE c.id IN $ids AND "
              "NOT coalesce(c.is_dead, false) RETURN c.id", {"ids": ids}))


def record_fate_deed(conn, kind, actor, victim, rec, day, extra_facts=()):
    """A statecraft deed, no crime key (D10), told to its bounded knowers by
    letter (deeds.learn -> react moves their regard by the stake). Called
    after the fate's graph writes."""
    from db import deeds
    rec = rec or {}
    cause = rec.get("cause") or ""
    facts = [f for f in (cause and f"cause_{cause}",
                         rec.get("liege") and f"liege_{rec['liege']}",
                         *extra_facts) if f]
    try:
        knowers = _knowers(conn, kind, actor, victim, rec)
    except Exception as exc:
        print(f"[dungeon] knowers of {kind} skipped: {exc}")
        knowers = []
    did = deeds.record(conn, kind, actor, victim_id=victim, crime_key="",
                       facts=facts, deed_id=_deed_id(kind, victim, day),
                       ref_id=victim)
    if not did:
        return None
    minute = deeds._now(conn)
    for k in knowers:
        if deeds._is_player(conn, k):
            if deeds.via_of(conn, k, did):
                continue
            if k == victim:
                deeds.learn(conn, k, did, "witnessed", minute)
                continue
            from db import post_engine as pe
            fort = rec.get("fort") or ""
            gaoler = rec.get("gaoler") or (_gaoler_of(conn, fort) if fort else "")
            captor = actor or rec.get("captor") or ""
            writer = (gaoler if (gaoler and gaoler != k)
                      else (captor if (captor and captor != k) else ""))
            body = " ".join(pe.made_known_lines(conn, {"deed_ids": [did]}, k))
            if not body:
                body = (deeds.get(conn, did) or {}).get("text") or kind
            sent_ltr = False
            if writer and writer != k:
                try:
                    lid = pe.create_letter(conn, writer, k, body, intent="news",
                                           signed=True, origin="instrument")
                    if lid:
                        letter = pe.load_letter(conn, lid)
                        if letter:
                            letter["deed_ids"] = [did]
                            letter["narration"] = True
                            pe.save_letter(conn, {**letter, "id": lid})
                            sent_ltr = True
                except Exception as exc:
                    print(f"[dungeon] fate letter skipped: {exc}")
            if not sent_ltr:
                try:
                    from db import word
                    pseat = word.seat_of(conn, k) or ""
                    stw = word.steward_of(conn, pseat) if pseat else None
                    word.send_word(
                        conn,
                        facts=[body],
                        subjects=[s for s in (actor, victim) if s and s != k],
                        origin_id=pseat,
                        scope=word.HOUSEHOLD,
                        kind=kind,
                        bearer=stw,
                        at_minute=minute,
                        deed_id=did,
                    )
                except Exception as exc:
                    print(f"[dungeon] fate word skipped: {exc}")
        else:
            deeds.learn(conn, k, did, "saw" if k == victim else "letter", minute, queue=False)
    return did


def _fact(deed, prefix):
    for f in deed.get("facts") or []:
        if f.startswith(prefix):
            return f[len(prefix):]
    return ""


def stake(conn, knower, deed, inv):
    """(kind, signed w) of `knower` toward a dungeon deed, for
    deeds._statecraft_stake. Points per role in _STAKE_PTS, scaled for an
    execution: a convicted traitor's is just (x0.6), a war captive's tyranny
    (x1.4)."""
    from db import deeds
    kind = deed.get("kind") or ""
    table = _STAKE_PTS.get(kind) or {}
    doers = [c for c, r in inv if r in ("actor", "partner")]
    if knower in doers:
        return "doer", 0.0
    victim = deed.get("victim_id") or ""
    scale = 1.0
    if kind in CRUEL_KINDS:
        scale = EXECUTE_SCALE.get(_fact(deed, "cause_"), 1.0)
    cands = []
    if knower == victim and "victim" in table:
        cands.append(("victim", table["victim"]))
    if victim and knower != victim:
        widowed = knower in _widows(conn, victim)   # a killing fate: the bond is gone
        if "spouse" in table and (deeds._wed(conn, knower, victim) or widowed):
            cands.append(("spouse", table["spouse"]))
        elif "kin" in table and (deeds._kin(conn, knower, victim) or widowed):
            cands.append(("kin", table["kin"]))
        liege_t = _fact(deed, "liege_")
        if "liege" in table and liege_t and knower == ruler_of_title(conn, liege_t):
            cands.append(("liege", table["liege"]))
        if "rival" in table and (deeds._rivals(conn, knower, victim)
                                 or deeds._score(conn, knower, victim,
                                                 "OPINION_OF") <= -40):
            cands.append(("rival", table["rival"]))
    if "zealot" in table and doers:
        if _faith(conn, knower) and _faith(conn, knower) == _faith(conn, doers[0]):
            cands.append(("zealot", table["zealot"]))
    if not cands:
        return "none", 0.0
    k, pts = max(cands, key=lambda t: (abs(t[1]), t[0]))
    if pts < 0:
        pts *= scale
    return k, pts / POINTS_PER_W


# --------------------------------------------------------------- the fates

def _clamp(x, lo, hi):
    return max(lo, min(hi, x))


def _values(conn, cid):
    try:
        from db import temperament
        return temperament.values_of(conn, cid)
    except Exception:
        return {}


def _now_min(conn):
    try:
        from db import drama_engine
        return drama_engine.now_abs(conn)
    except Exception:
        return today_ord(conn) * 1440


def _pro(conn, cid):
    """(he, his) for the prisoner's narration lines - a captive may be a
    woman (the concubine fate is hers to bear)."""
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.gender", {"c": cid})
    return ("she", "her") if row and str(row[0] or "").upper().startswith("F")         else ("he", "his")


def _fate_release(conn, captor, cid, rec, arg, day, name):
    release(conn, cid, "freed", day)
    _bump(conn, cid, captor, "OPINION_OF", RELEASE_OPINION)
    ruler = ruler_of_title(conn, rec.get("liege") or "")
    if ruler and ruler != cid:
        _bump(conn, ruler, captor, "OPINION_OF", RELEASE_RULER_OPINION)
    if captor == player_id(conn):
        try:
            from db import war_field as _wfd
            _wfd._npc_memory(conn, cid, captor, f"mem_freed_{cid}",
                             "The lord held me for ransom and then opened the "
                             "door and asked nothing. I do not know what to "
                             "do with that, except remember it.")
        except Exception:
            pass
        _journal(conn, f"You set {name} free without price. Some will call it "
                       f"grace, some waste; {_pro(conn, cid)[0]} will call it neither, and not "
                       f"forget it.", f"set_free_{cid}_{day}")
    return {"ok": True, "deed": True,
            "lines": [f"{name} is given a horse and the road, and no bill."]}


def _fate_ransom(conn, captor, cid, rec, arg, day, name):
    from db import diplomacy as dp
    e = edge_of(conn, cid)
    price = int(e[3]) if e else worth_of(conn, cid)
    pid = player_id(conn)
    if cid == pid:
        payer, payer_top = pid, ""
    else:
        payer, payer_top = _ransom_payer(conn, cid, rec)
    try:
        # an envoy's treating at the captive's side left a ransom percentage (C6b): 75/100/125
        # of his worth, read here and nowhere else. The terms are keyed by the PAYER's house
        # (the lord who sent the envoy to treat), never the captor's
        _pct = dp.ransom_terms_of(conn, payer_top or rec.get("liege") or payer, cid, day)
        if _pct:
            price = max(1, worth_of(conn, cid) * int(_pct) // 100)
    except Exception as exc:
        print(f"[dungeon] ransom terms unread: {exc}")
    if not payer:
        return {"ok": False, "reason": "no kin can be found to ask"}
    inst = dp.send(conn, "ransom_demand", captor, payer,
                   {"cid": cid, "price": price, "captor_top": rec.get("top") or
                    (e[0] if e else ""), "payer_top": payer_top},
                   day, from_title=rec.get("top") or "", to_title=payer_top,
                   immediate=(cid == pid))
    st = load_state(conn)
    if cid in st["p"]:
        st["p"][cid]["ransom"] = inst["id"]
        save_state(conn, st)
    try:
        from db import feudal_dues
        feudal_dues.on_ransom_aid(conn, cid, int(rec.get("since") or (e[2] if e else day)), day=int(day))
    except Exception:
        pass
    dp.after_commit(conn, inst.get("letters") or [])
    n = max(0, int(inst["arrive_day"]) - int(day))
    return {"ok": True, "sent": True, "inst_id": inst["id"],
            "arrive_day": int(inst["arrive_day"]),
            "lines": [f"The demand for {name}'s ransom rides out under a "
                      f"herald's seal; it should be read in {n} day"
                      f"{'s' if n != 1 else ''}."]}


def _in_parley(cid):
    """He is in talk with the lord right now (main.active_parley_members):
    no death falls mid-sentence (death_engine's `blocked` set)."""
    try:
        import mainref
        M = mainref.live_main()
        return cid in set(getattr(M, "active_parley_members", None) or ())
    except Exception:
        return False


PARLEY_REFUSAL = "not while words are still passing between you"


def _fate_execute(conn, captor, cid, rec, arg, day, name):
    from db import death_engine as de
    if _in_parley(cid):
        return {"ok": False, "reason": PARLEY_REFUSAL}
    r = de.kill(conn, cid, "execution", killer_cid=captor,
                locations=_live_locations())
    if not r:
        return {"ok": False, "reason": "it could not be done today"}
    return {"ok": True, "deed": True,
            "lines": [f"{name} is put to death at your word."]}


def _fate_sacrifice(conn, captor, cid, rec, arg, day, name):
    """D6: shares religion_mechanics.human_sacrifice_why_not (doctrine, 90-day
    cooldown, child fence, noble/war-captive rules); stamps last_sacrifice_day
    and applies the same-faith noble penalty when applicable."""
    from db import death_engine as de
    from db import religion, religion_mechanics as rm
    if _in_parley(cid):
        return {"ok": False, "reason": PARLEY_REFUSAL}
    fort = rec.get("fort") or _we()._county_fort(conn, rec.get("top") or "")
    same_faith_ctx = rm.prepare_same_faith_noble_sacrifice(conn, captor, cid)
    witnesses = []
    if fort:
        witnesses = [r[0] for r in _rows(
            conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)"
                  "<-[:LOCATED_IN]-(w:Character) WHERE NOT coalesce(w.is_dead, "
                  "false) AND w.id <> $v AND w.id <> $a RETURN DISTINCT w.id "
                  "ORDER BY w.id", {"f": fort, "v": cid, "a": captor})]
    r = de.kill(conn, cid, "sacrificed", killer_cid=captor,
                locations=_live_locations())
    if not r:
        return {"ok": False, "reason": "the rite could not be kept today"}
    try:
        rm.ensure_schema(conn)
        conn.execute("MATCH (c:Character {id: $c}) SET c.last_sacrifice_day = $d",
                     {"c": captor, "d": int(day)})
    except Exception as exc:
        print(f"[dungeon] sacrifice cooldown stamp skipped: {exc}")
    try:
        religion.grant_piety(conn, captor, rm.HSAC_PIETY, "human_sacrifice")
    except Exception as exc:
        print(f"[dungeon] sacrifice piety skipped: {exc}")
    for w in witnesses[:30]:
        _bump(conn, w, captor, "FEAR_OF", rm.HSAC_FEAR)
    if same_faith_ctx:
        rm.apply_same_faith_noble_sacrifice_penalty(conn, captor, same_faith_ctx)
    return {"ok": True, "deed": True,
            "lines": [f"{name} is given to the gods. The smoke hangs over the "
                      f"courtyard until evening."]}


def _sever_bonds(conn, cid, day):
    """D4: MARRIED_TO -> FORMER_SPOUSE_OF (both ways), CONCUBINE_OF and
    BETROTHED_TO dissolved."""
    # The marriage ends through the ONE door (db/marriage_end.dissolve, how='captivity'): bonds swapped,
    # the alliance ended, a memory each. The captive is a PRISONER here and stays in her cell - the
    # fate's bring_into_household moves her afterwards; no coin moves and no one is moved.
    from db import marriage_end
    for s in _spouses(conn, cid):
        marriage_end.dissolve(conn, cid, s, "captivity", day=int(day), reason="captivity")
    conn.execute("MATCH (k:Character {id: $k})-[r:CONCUBINE_OF]->(:Character) "
                 "DELETE r", {"k": cid})
    conn.execute("MATCH (a:Character {id: $a})-[r:BETROTHED_TO]->(:Character) "
                 "DELETE r", {"a": cid})
    conn.execute("MATCH (:Character)-[r:BETROTHED_TO]->(a:Character {id: $a}) "
                 "DELETE r", {"a": cid})


def _claim_chamber(conn, cid, fort, st=None):
    """A free guest chamber of the keep for her own: SLEEPS_AT and the room
    blob's owner_cids (never a servants' dorm). Returns the room or None."""
    room = free_guest_chamber(conn, fort, st, exclude=cid) if fort else None
    if not room:
        return None
    _set_bed(conn, cid, room)
    try:
        row = _one(conn, "MATCH (r:LocationNode {id: $r}) RETURN r.blob", {"r": room})
        blob = json.loads(row[0]) if row and row[0] else {}
        if isinstance(blob, dict):
            owners = [c for c in (blob.get("owner_cids") or []) if c]
            if cid not in owners:
                blob["owner_cids"] = owners + [cid]
                conn.execute("MATCH (r:LocationNode {id: $r}) SET r.blob = $b",
                             {"r": room, "b": json.dumps(blob)})
    except Exception as exc:
        print(f"[dungeon] chamber owner skipped: {exc}")
    return room


def concubine_facts(conn, captor, cid, rec, day):
    """What the reaction's prompt will need (dungeon_voice)."""
    spouses = _spouses(conn, cid)
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_noble, "
                     "false), c.visible_traits, c.hidden_traits", {"c": cid})
    from db import religion
    _rid, fname = religion.religion_of(conn, cid)
    return {
        "married": bool(spouses),
        "spouse_name": _name(conn, spouses[0]) if spouses else "",
        "noble": bool(row[0]) if row else False,
        "tier": _top_tier(conn, cid),
        "faith": fname or "",
        "same_faith": _faith(conn, cid) == _faith(conn, captor),
        "traits": list((row[1] or []) if row else []),
        "opinion": _score(conn, cid, captor, "OPINION_OF"),
        "attraction": _score(conn, cid, captor, "ATTRACTION_TO"),
        "trust": _score(conn, cid, captor, "TRUST_OF"),
        "days_held": max(0, int(day) - int(rec.get("since") or day)),
        "talks": int(rec.get("talks") or 0),
    }


REACTION_REGARD = {"content": (10, 5), "resigned": (-5, 0),
                   "resentful": (-25, -15)}


def bring_into_household(conn, lord_id, cid, day, fort=None):
    """Bring `cid` into `lord_id`'s household at his seat keep: release any
    envoy posts and foreign council seat, run knight cleanup, set home_id and
    LOCATED_IN to the keep, add Resident to roles, claim a chamber, and update
    character_locations. Factored out of _fate_concubine (P5c)."""
    if fort:
        try:
            from db import knights as _knights
            fort = _knights.fort_of_node(conn, fort) or ""
        except Exception:
            pass
    if not fort and lord_id:
        from db import death_engine as de
        ctx = _ctx(conn)
        ltitles = _titles_of(conn, lord_id)
        top = (sorted(ltitles, key=lambda t: (
            -de.TIER_ORDER.get(ctx._title.get(t, ("",))[0], 0), t))[0]
            if ltitles else "")
        if top:
            fort = _we()._county_fort(conn, top)
        if not fort:
            try:
                from db import knights as _knights
                fort = _knights.seat_fort_of(conn, top, holder_cid=lord_id)
            except Exception:
                fort = ""
        if not fort:
            try:
                from db import household_roles as hr
                fort = hr.fort_of(conn, lord_id)
            except Exception:
                fort = ""
    keep = _keep_structure(conn, fort) if fort else None
    dest = keep or fort or ""
    try:
        from db import diplomacy as _dp
        _dp.release_envoy_posts(conn, cid, int(day))
    except Exception as exc:
        print(f"[dungeon] bring_into_household envoy release skipped: {exc}")
    try:
        from db import council_engine as _ce
        crow = _one(conn, "MATCH (c:Character {id: $c}) "
                          "RETURN coalesce(c.council_of, '')", {"c": cid})
        if crow and crow[0] and crow[0] != (lord_id or ""):
            _ce.leave_court(conn, cid)
    except Exception:
        pass
    if outfit_store.has_column(conn, "Character", "council_of"):
        conn.execute("MATCH (c:Character {id: $c}) "
                     "WHERE coalesce(c.council_of, '') <> $l "
                     "SET c.council_of = ''",
                     {"c": cid, "l": lord_id or ""})
    rrow_pre = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": cid})
    roles_pre = list((rrow_pre[0] if rrow_pre else None) or [])
    was_knight = "Household Knight" in roles_pre
    if was_knight:
        try:
            from db import knights as _knights
            _knights.on_leave(
                conn, cid, new_home=dest, strip_roles=True, was_knight=True
            )
        except Exception as exc:
            print(f"[dungeon] concubine knight cleanup skipped: {exc}")
    if dest and outfit_store.has_column(conn, "Character", "home_id"):
        conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $h",
                     {"c": cid, "h": dest})
    rrow = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": cid})
    roles = list((rrow[0] if rrow else None) or [])
    if was_knight:
        roles = [r for r in roles if r not in ("Household", "Household Knight")]
    if "Resident" not in roles:
        roles.append("Resident")
    conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r",
                 {"c": cid, "r": roles})
    room = _claim_chamber(conn, cid, fort) if keep else None
    _set_loc(conn, cid, dest)
    live = _live_locations()
    if live is not None and room:
        live[cid] = room
    return {"ok": True, "fort": fort or "", "keep": keep or "", "room": room or ""}


def _fate_concubine(conn, captor, cid, rec, arg, day, name):
    """The STATUS needs no consent; intimacy still does - the bed stays
    behind the existing consent gate, untouched here."""
    from db import religion_mechanics as rm
    facts = concubine_facts(conn, captor, cid, rec, day)
    _sever_bonds(conn, cid, day)
    rm.take_concubine(conn, captor, cid, datetime.date.fromordinal(int(day)))
    release(conn, cid, "concubine", day, send_home=False)
    fort = rec.get("fort") or _we()._county_fort(conn, rec.get("top") or "")
    bring_into_household(conn, captor, cid, day, fort=fort)
    verdict = {"verdict": "resigned", "line": None}
    try:
        from db import dungeon_voice
        verdict = dungeon_voice.concubine_reaction(conn, captor, cid, facts) \
            or verdict
    except Exception as exc:
        print(f"[dungeon] concubine reaction fell back: {exc}")
    op, tr = REACTION_REGARD.get(verdict.get("verdict"), (0, 0))
    _bump(conn, cid, captor, "OPINION_OF", op)
    _bump(conn, cid, captor, "TRUST_OF", tr)
    out = {"ok": True, "deed": True, "verdict": verdict.get("verdict"),
           "facts": ["married"] if facts["married"] else [],
           "lines": [f"{name} leaves the cells for a chamber of the family "
                     f"floor, kept as your concubine."]}
    if verdict.get("line"):
        out["voice"] = {"cid": cid, "line": verdict["line"]}
    return out


def _fate_conversion(conn, captor, cid, rec, arg, day, name):
    from db import religion
    zeal = int(_values(conn, cid).get("zeal") or 0)
    held_days = max(0, int(day) - int(rec.get("since") or day))
    p = _clamp(0.55 - zeal / 200.0 + min(held_days, 180) / 600.0, 0.05, 0.9)
    if h01(f"convert|{cid}|{captor}|{day}") < p:
        religion.follow(conn, cid, _faith(conn, captor))
        return {"ok": True, "deed": True, "accepted": True,
                "lines": [f"{name} bows to your faith before witnesses."]}
    st = load_state(conn)
    if cid in st["p"]:
        st["p"][cid]["conv"] = int(day) + CONVERT_REFUSAL_DAYS
        save_state(conn, st)
    return {"ok": True, "accepted": False,
            "lines": [f"{name} refuses to forswear the old faith; the refusal "
                      f"stands for a season."]}


def _fate_torture(conn, captor, cid, rec, arg, day, name):
    """D11: narration only - one sober line, no pose, no scene. The health
    loss and the Wounded temp trait directly (the flog effect refuses
    nobles). On dice against his boldness he gives up one secret he holds
    (a KNOWS_DEED) or a dated REAL report on his realm. Put to the question about a CASE
    (arg), the case's own line (_torture_case) answers INSTEAD of those generic yields."""
    case_id = arg if isinstance(arg, str) and arg.startswith("case") else ""
    if case_id:
        # CASES C6c review: the case must be one the captor knows BEFORE any wound, cooldown or deed
        try:
            import cases_api
            known = case_id in {k["case_id"] for k in cases_api.known_cases(conn, captor)}
        except Exception as exc:
            print(f"[dungeon] torture case unread: {exc}")
            known = False
        if not known:
            return {"ok": False, "reason": "There is no such case that you know of.", "lines": []}
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.health, 100)",
               {"c": cid})
    h = int(row[0]) if row else 100
    new = h if h <= TORTURE_FLOOR else max(TORTURE_FLOOR, h - TORTURE_HEALTH)
    conn.execute("MATCH (c:Character {id: $c}) SET c.health = $h",
                 {"c": cid, "h": int(new)})
    try:
        from db import conditions
        conditions.add(conn, cid, "wound", 3, int(_now_min(conn)),
                       source="torture", detail="torture wounds", hp_cost=0)
    except Exception as exc:
        print(f"[dungeon] torture wound skipped: {exc}")
    st = load_state(conn)
    if cid in st["p"]:
        st["p"][cid].setdefault("tried", {})["torture"] = int(day)
        if case_id and not st["p"][cid].get("deed_id"):
            # a man seized without a deed cause, put to the question on a case, is held on that case:
            # its acquittal frees him (justice_engine.release_case_prisoner)
            st["p"][cid]["case"] = case_id
        save_state(conn, st)
    bold = int(_values(conn, cid).get("boldness") or 0)
    p = _clamp(0.5 - bold / 250.0, 0.1, 0.85)
    broken = h01(f"torture|{cid}|{day}") < p
    line = f"It is done below, out of sight, and {name} is carried back to the cell."
    if case_id:
        # CASES C6c-1: ONE roll (above). What he gives up is the case's own line; a bare "nothing"
        # is one line for holding out AND for knowing nothing (the lord cannot tell which). No
        # generic secret / report is yielded and no tail says he broke.
        try:
            cline = _torture_case(conn, captor, cid, case_id, day, name, bold, broken)
        except Exception as exc:
            print(f"[dungeon] torture on case {case_id} skipped: {exc}")
            cline = ""
        return {"ok": True, "deed": True, "yielded": "",
                "lines": [line, cline] if cline else [line + " Nothing is given up."]}
    yielded = ""
    if broken:
        # ONE roll (the bolder he is, the less likely he gives way). A man who
        # knows plot deeds the torturer does not gives those up first, whatever
        # he was held for; one who knows none falls through to the generic
        # yield on the same roll.
        yielded = _torture_plot_yield(conn, captor, cid)
        if not yielded:
            yielded = _torture_yield(conn, captor, cid, rec, day)
    tail = {"secret": " Before the end a secret is given up.",
            "report": " Before the end the strength of a realm is told.",
            "": " Nothing is given up."}[yielded]
    return {"ok": True, "deed": True, "yielded": yielded,
            "lines": [line + tail]}


TORTURE_OWN_P = (0.30, 300.0, 0.10, 0.05, 0.6)     # base, boldness divisor, frail bonus, floor, cap


def _torture_case(conn, captor, cid, case_id, day, name, bold, broken):
    """CASES C6c-1: the question put about one case -> the narration line ('' when the case is not
    his to ask about). A DOER who breaks owns it (a testified confess marked `coerced`, the lord
    learns the deed); a witness holding a true sighting tells it; an INNOCENT holding nothing may
    own it falsely on a keyed roll (a `coerced` rumour, the confess, his memory) - and the line is
    the SAME as the doer's. Held out, or nothing to tell: one line."""
    import dialogue_dynamic_ext as ddx
    import cases_api
    import justice_api
    from db import justice_engine as je, testimony, deeds, case_trail
    if case_id not in {k["case_id"] for k in cases_api.known_cases(conn, captor)}:
        return ""
    case = je.case_of(conn, case_id)
    if not case:
        return ""
    matter = justice_api.matter_of(case.get("crime") or "")
    nothing = ddx.DYN_TORTURE_NOTHING.format(name=name, matter=matter)
    did = case.get("deed_id") or ""
    prior = _testified_claims(conn, cid, case_id)
    owns = ddx.DYN_TORTURE_OWNS.format(name=name, matter=matter)
    if "confess" in prior:        # he has owned it already: he repeats, no second rumour or confession
        return owns
    if prior & {"saw", "saw_unknown"}:     # he has told what he saw: it stands, nothing more is minted
        return ddx.DYN_TORTURE_TELLS.format(name=name, matter=matter)
    if not broken or not did:
        return nothing
    conf = {"id": "confess", "kind": "confess", "refs": {}, "coerced": True}
    if testimony._is_doer(conn, cid, did):
        _coerced_own(conn, captor, cid, case, case_id, conf, matter, name)
        return owns
    held = testimony._held(conn, cid, did)
    opts = testimony._holds(conn, cid, case, "what_saw", case_trail.trail_of(conn, did), held)
    saw = [o for o in opts if o.get("kind") in ("saw", "saw_unknown")]
    if saw:
        testimony.record(conn, cid, case, "what_saw", saw[0], ears=(captor,))
        return ddx.DYN_TORTURE_TELLS.format(name=name, matter=matter)
    base, div, frail_b, lo, hi = TORTURE_OWN_P
    frail = bool(_minor(conn, cid)) or (_age(conn, cid) or 0) >= 60
    pf = _clamp(base - bold / div + (frail_b if frail else 0.0), lo, hi)
    if h01(f"tortureown|{case_id}|{cid}|{day}") >= pf:
        return nothing
    _coerced_own(conn, captor, cid, case, case_id, conf, matter, name)
    return owns


def _testified_claims(conn, cid, case_id):
    """The claims (confess / saw / ...) this soul has already testified on this case."""
    out = set()
    try:
        for (f,) in _rows(conn, "MATCH (c:Character {id: $a})-[r:INVOLVED_IN]->(d:Deed) "
                                "WHERE d.kind = 'testified' AND d.ref_id = $k AND r.role = 'actor' "
                                "RETURN d.facts ORDER BY d.id", {"a": cid, "k": case_id}):
            out |= {x[6:] for x in str(f or "").split(",") if x.startswith("claim:")}
    except Exception as exc:
        print(f"[dungeon] prior testimony unread: {exc}")
    return out


def _coerced_own(conn, captor, cid, case, case_id, conf, matter, name):
    """A confession drawn by torture - a doer's or an innocent's, the SAME footprint: a `coerced`
    rumour the lord holds (testimony.record teaches no true deed on a coerced confess), the
    testified confess, and the man's own memory."""
    import dialogue_dynamic_ext as ddx
    from db import testimony, deeds, rumours
    d = deeds.get(conn, case.get("deed_id") or "") or {}
    now = int(_now_min(conn))
    try:
        _vic = d.get("victim_id") or ""     # the tale carries the wronged as the deed does (never a victimless "X stole")
        rid = rumours.mint(conn, d.get("kind") or "", [(cid, "actor")] + ([(_vic, "victim")] if _vic and _vic != cid else []), origin="coerced", by=cid,
                           minute=now, place_id=d.get("place_id") or "", fort_id=d.get("fort_id") or "",
                           ref_id=case_id)
        if rid:
            deeds.learn(conn, captor, rid, "confessed", now, source=cid)
    except Exception as exc:
        print(f"[dungeon] coerced rumour skipped: {exc}")
    testimony.record(conn, cid, case, "what_saw", conf, ears=(captor,))
    try:
        from db import memory_gen
        memory_gen.write_moment(conn, cid, ddx.DYN_COERCED_MEMORY.format(matter=matter), 6, now,
                                about_id=captor)
    except Exception as exc:
        print(f"[dungeon] coerced memory skipped: {exc}")


def _torture_plot_yield(conn, captor, cid):
    """A treason prisoner gives up the plot deeds (plot_begun, conspired,
    pledged) he knows and the torturer does not: KNOWS_DEED -> the torturer,
    via 'confessed'. A pledged deed names only its supporter, so a ring's
    leader stays hidden behind it. '' when he knows none that are new."""
    from db import deeds, plots
    mine = {r[0] for r in _rows(conn, "MATCH (c:Character {id: $c})-[:KNOWS_DEED]->"
                                      "(d:Deed) RETURN d.id", {"c": captor})}
    his = [r[0] for r in _rows(
        conn, "MATCH (c:Character {id: $c})-[:KNOWS_DEED]->(d:Deed) "
              "WHERE d.kind IN $k "
              "RETURN d.id ORDER BY d.id",
        {"c": cid, "k": list(plots.PLOT_DEED_KINDS)})]
    n = 0
    for did in his:
        if did not in mine and deeds.learn(
                conn, captor, did, "confessed", int(_now_min(conn)), source=cid):
            n += 1
    return "secret" if n else ""


def _torture_yield(conn, captor, cid, rec, day):
    from db import deeds
    mine = {r[0] for r in _rows(conn, "MATCH (c:Character {id: $c})-[:KNOWS_DEED]->"
                                      "(d:Deed) RETURN d.id", {"c": captor})}
    his = [r[0] for r in _rows(conn, "MATCH (c:Character {id: $c})-[:KNOWS_DEED]->"
                                     "(d:Deed) RETURN d.id ORDER BY d.id",
                               {"c": cid})]
    fresh = [d for d in his if d not in mine]
    if fresh:
        deeds.learn(conn, captor, fresh[0], "confessed", int(_now_min(conn)),
                    source=cid)
        return "secret"
    def _confess_secret_poi():
        try:
            from db import location_chain as _lc, outlaw_sites as _os
            ctys = list(dict.fromkeys(c for loc in (rec.get("home"), rec.get("fort"))
                                      if loc and (c := _lc.county_of_location(conn, loc))))
            for cty in ctys:
                if _os.reveal_county_secret(conn, captor, cty, how="confession", day_ord=int(day)).get("revealed"):
                    return "secret"
        except Exception as exc:
            print(f"[dungeon] torture secret-poi confession skipped: {exc}")
        return ""
    try:
        from db import justice_engine as _je_t
        if _je_t.is_outlawed(conn, cid) and _confess_secret_poi():
            return "secret"
    except Exception:
        pass
    top = rec.get("liege") or ""
    if top and captor == player_id(conn):
        try:
            from db import realm_knowledge as rk
            rk.record_report(conn, captor, top, int(day),
                             rk.snapshot_figures(conn, top))
            return "report"
        except Exception as exc:
            print(f"[dungeon] torture report skipped: {exc}")
    return _confess_secret_poi()


def _execute_price(conn, captor, cid, rec, arg, day):
    """Apply an accepted D9 price (`fealty`, `cede:<t>`, `renounce:<t>`) and free the prisoner."""
    pid = player_id(conn)
    top = rec.get("top") or (edge_of(conn, cid) or ("",))[0] or ""
    if arg == "fealty":
        if fealty_why_not(conn, captor, cid, cap_top=top) is not None:
            return False, ""
        from db import death_engine as de, titles
        ctx = _ctx(conn)
        own = sorted(_titles_of(conn, cid), key=lambda t: (-de.TIER_ORDER.get(ctx._title.get(t, ("",))[0], 0), t))[0]
        conn.execute("MATCH (t:TitleNode {id: $g})-[r:DE_FACTO_VASSAL_OF]->(:TitleNode) DELETE r", {"g": own})
        conn.execute("MATCH (t:TitleNode {id: $g}), (l:TitleNode {id: $w}) CREATE (t)-[:DE_FACTO_VASSAL_OF]->(l)", {"g": own, "w": top})
        try:
            titles.clear_independent(conn, own)
        except Exception:
            pass
        try:
            from db import life_deeds
            _nm = int(_now_min(conn))
            life_deeds.oath_of_fealty(conn, cid, captor, _nm if _nm // 1440 == int(day) else int(day) * 1440 + 720)
        except Exception as exc:
            print(f"[dungeon] fealty deed skipped: {exc}")
        what = "swears fealty to you"
    elif arg.startswith("cede:"):
        t = arg[5:]
        if t not in set(_titles_of(conn, cid)):
            return False, ""
        from db import titles, death_engine as de
        _price_desc = titles.transfer(conn, t, captor, "price", int(day))
        conn.execute("MATCH (:Character)-[g:GOVERNS]->(t:TitleNode {id: $g}) DELETE g", {"g": t})
        de.refresh_heirs(conn, t)
        conn.execute("MATCH (t:TitleNode {id: $g})-[r:DE_FACTO_VASSAL_OF]->(:TitleNode) DELETE r", {"g": t})
        lord = _cession_liege(conn, captor, t, top)
        if lord:
            conn.execute("MATCH (t:TitleNode {id: $g}), (l:TitleNode {id: $w}) CREATE (t)-[:DE_FACTO_VASSAL_OF]->(l)", {"g": t, "w": lord})
            titles.clear_independent(conn, t)
        try:
            from db import life_deeds
            life_deeds.title_transfer(conn, _price_desc)
        except Exception as exc:
            print(f"[dungeon] title deed skipped: {exc}")
        titles.on_transferred(conn, _price_desc)
        what = "cedes a title into your hands"
    elif arg.startswith("renounce:"):
        conn.execute("MATCH (c:Character {id: $c})-[r:CLAIM_ON]->(t:TitleNode {id: $t}) DELETE r", {"c": cid, "t": arg.split(":", 1)[1]})
        what = "renounces a claim upon your realm"
    else:
        return False, ""
    _ctx_reset()
    if cid == pid:
        _pay_off_player(conn, day)
        if edge_of(conn, pid):
            release(conn, pid, "price", day, send_home=False, void_ransom=False)
    else:
        release(conn, cid, "price", day)
    if arg == "fealty" or arg.startswith("cede:"):
        try:
            from db import station_meetings
            station_meetings.run(conn)
        except Exception as exc:
            print(f"[dungeon] met-by-station skipped: {exc}")
    return True, what


def _send_price_demand(conn, captor, pid, rec, arg, label, day, *, counter_gold=None):
    from db import diplomacy as dp
    e = edge_of(conn, pid)
    cap_top = rec.get("top") or (e[0] if e else "")
    base = int(e[3]) if (e and int(e[3] or 0) > 0) else worth_of(conn, pid)
    cg = max(0, int(round(base * PRICE_COUNTER_MULT)) if counter_gold is None else int(counter_gold))
    inst = dp.send(conn, "price_demand", captor, pid,
                   {"cid": pid, "captor_top": cap_top, "captor_cid": captor, "price": arg, "price_label": label, "counter_gold": cg},
                   int(day), from_title=cap_top, to_title="", immediate=True)
    st = load_state(conn)
    if pid in st["p"]:
        st["p"][pid]["price_inst"] = inst["id"]
        save_state(conn, st)
    dp.after_commit(conn, inst.get("letters") or [])
    return {"ok": True, "sent": True, "inst_id": inst["id"], "arrive_day": int(inst["arrive_day"]),
            "lines": [f"A price is set upon your freedom: {label}."]}


def _fate_price(conn, captor, cid, rec, arg, day, name):
    """D9. AI prisoner weighs by ambition/boldness/days; held player gets a
    `price_demand` instrument handed over in person."""
    opts = {o["arg"]: o["label"] for o in _price_options(conn, captor, cid, rec)}
    if not arg or arg not in opts:
        return {"ok": False, "reason": "name a price he could pay"}
    if cid == player_id(conn):
        return _send_price_demand(conn, captor, cid, rec, arg, opts[arg], day)
    v = _values(conn, cid)
    held_days = max(0, int(day) - int(rec.get("since") or day))
    p = _clamp(0.35 + held_days / 300.0 - int(v.get("ambition") or 0) / 400.0
               - int(v.get("boldness") or 0) / 400.0, 0.05, 0.9)
    if h01(f"price|{cid}|{arg}|{day}") >= p:
        st = load_state(conn)
        if cid in st["p"]:
            st["p"][cid].setdefault("tried", {})["price"] = int(day)
            save_state(conn, st)
        return {"ok": True, "accepted": False,
                "lines": [f"{name} will not pay that price."]}
    ok, what = _execute_price(conn, captor, cid, rec, arg, day)
    if not ok:
        return {"ok": False, "reason": "the price could not be taken"}
    return {"ok": True, "deed": True, "accepted": True, "facts": [arg.split(":")[0]],
            "lines": [f"{name} {what}, and is given the road home."]}


def _fate_banish(conn, captor, cid, rec, arg, day, name):
    """D11: never a foreign landed ruler (gated); his purse is seized to the
    captor's title; he is sent to the nearest other county's TOWN (never a
    bandit hideout); dungeon_state.banished bars him from the court."""
    from db import crime_actions, punishments, purse
    from db import rider_fog
    fort = rec.get("fort") or _we()._county_fort(conn, rec.get("top") or "")
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.gold, 0)",
               {"c": cid})
    gold = int(row[0]) if row else 0
    if gold > 0 and rec.get("top"):
        purse.transfer(conn, (purse.CHAR, cid), (purse.TITLE, rec["top"]), gold,
                       why="banishment", partial=True)
    county = rider_fog._county_of_place(conn, fort) if fort else ""
    dest = None
    try:
        rows = _rows(conn, "MATCH (c:LocationNode) WHERE c.type = 'County' "
                           "RETURN c.id, c.x, c.y ORDER BY c.id")
        me = next(((x, y) for i, x, y in rows if i == county), None)
        cands = sorted(((float(x) - me[0]) ** 2 + (float(y) - me[1]) ** 2
                        if me and me[0] is not None and x is not None else 0.0, i)
                       for i, x, y in rows if i != county)
        for _d, c in cands[:24]:
            town = punishments._town_of(conn, c)
            if town:
                dest = town[0]
                break
    except Exception as exc:
        print(f"[dungeon] banishment town skipped: {exc}")
    release(conn, cid, "banished", day, send_home=False)
    crime_actions.banish(conn, cid, int(day), dest=dest)
    st = load_state(conn)
    st["banished"][cid] = {"by": captor, "fort": fort or "", "day": int(day)}
    save_state(conn, st)
    return {"ok": True, "deed": True,
            "lines": [f"{name} is stripped of {_pro(conn, cid)[1]} purse and put on the road "
                      f"out of your lands, never to come to your court again."]}


def _fate_recruit(conn, captor, cid, rec, arg, day, name):
    """D11: offered a place at court (a Resident at the lord's keep) if his
    opinion and ambition allow; his old service ends first."""
    op = _score(conn, cid, captor, "OPINION_OF")
    amb = int(_values(conn, cid).get("ambition") or 0)
    p = _clamp(0.5 + op / 200.0 - amb / 400.0, 0.05, 0.95)
    if h01(f"recruit|{cid}|{captor}|{day}") >= p:
        st = load_state(conn)
        if cid in st["p"]:
            st["p"][cid].setdefault("tried", {})["recruit"] = int(day)
            save_state(conn, st)
        return {"ok": True, "accepted": False,
                "lines": [f"{name} declines a place at your court."]}
    fort = rec.get("fort") or _we()._county_fort(conn, rec.get("top") or "")
    try:
        from db import knights as _knights
        if fort and not _knights.fort_of_node(conn, fort):
            fort = ""
        if not fort:
            fort = _knights.seat_fort_of(conn, rec.get("top") or "", holder_cid=captor)
    except Exception:
        pass
    release(conn, cid, "recruit", day, send_home=False)
    if outfit_store.has_column(conn, "Character", "council_of"):
        conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = ''",
                     {"c": cid})
    keep = _keep_structure(conn, fort) if fort else None
    row_pre = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": cid})
    roles_pre = list((row_pre[0] if row_pre else None) or [])
    was_knight = "Household Knight" in roles_pre
    if was_knight:
        try:
            from db import knights as _knights
            _knights.on_leave(
                conn,
                cid,
                new_home=(keep or fort or None),
                strip_roles=True,
                was_knight=True,
            )
        except Exception as exc:
            print(f"[dungeon] recruit knight cleanup skipped: {exc}")
        if (keep or fort) and outfit_store.has_column(conn, "Character", "home_id"):
            conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $h",
                         {"c": cid, "h": keep or fort})
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": cid})
    roles = list((row[0] if row else None) or [])
    if was_knight:
        roles = [r for r in roles if r not in ("Household", "Household Knight")]
    if "Resident" not in roles:
        roles.append("Resident")
    conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r",
                 {"c": cid, "r": roles})
    room = _claim_chamber(conn, cid, fort) if keep else None
    _set_loc(conn, cid, keep or fort or "")
    live = _live_locations()
    if live is not None and room:
        live[cid] = room
    return {"ok": True, "deed": True, "accepted": True,
            "lines": [f"{name} takes a place at your court."]}


def _fate_cell(conn, captor, cid, rec, arg, day, name):
    ok, why = set_place(conn, cid, "cell")
    if not ok:
        return {"ok": False, "reason": why}
    return {"ok": True, "lines": [f"{name} is taken down to the cells."]}


def _fate_house(conn, captor, cid, rec, arg, day, name):
    ok, why = set_place(conn, cid, "house")
    if not ok:
        return {"ok": False, "reason": why}
    return {"ok": True, "lines": [f"{name} is given a guest chamber and the run "
                                  f"of the keep, on {_pro(conn, cid)[1]} word."]}


def rec_of(conn, cid, captor_cid="", adopt=True):
    """His dungeon record. An edge written before the dungeon (an old save)
    has none: one is built from the edge (the facts capture snapshots) and,
    with `adopt`, stored - so his cooldowns, ransom and escape keep."""
    st = load_state(conn)
    rec = dict(st["p"].get(cid) or {})
    if rec:
        return rec
    e = edge_of(conn, cid)
    if not e:
        return {}
    rec = {"top": e[0], "war": e[1], "since": e[2],
           "captor": captor_cid or captor_of(conn, cid), "cause": "",
           "liege": _liege_of(conn, cid, e[0], e[1]),
           "home": _home_of(conn, cid, avoid_fort=_we()._county_fort(conn, e[0]) or ""),
           "bed": _bed_of(conn, cid),
           "place": "seat", "fort": "", "room": "", "tried": {},
           "ransom": "", "talks": 0}
    if adopt:
        st["p"][cid] = rec
        save_state(conn, st)
    return dict(rec)


_FATE_FNS = {
    "release": _fate_release, "ransom": _fate_ransom, "execute": _fate_execute,
    "sacrifice": _fate_sacrifice, "concubine": _fate_concubine,
    "conversion": _fate_conversion, "torture": _fate_torture,
    "price": _fate_price, "banish": _fate_banish, "recruit": _fate_recruit,
    "cell": _fate_cell, "house_arrest": _fate_house,
}
_KEEPS_RANSOM = ("ransom", "cell", "house_arrest")


def _unpack_fate_arg(fate, arg):
    """Unpack a flattened parley sub-chip fate ('price:fealty', 'price:cede:...',
    'price:renounce:...') into ('price', arg) when arg was not given separately."""
    fate = (fate or "").strip()
    if arg in (None, ""):
        if fate.startswith("price:"):
            return "price", fate.split(":", 1)[1]
        if fate == "fealty" or fate.startswith(("cede:", "renounce:")):
            return "price", fate
    return fate, arg


def apply_fate(conn, captor_cid, prisoner_cid, fate, arg=None, *, by="lord",
               day=None):
    """THE ONE DOOR for a prisoner's fate (the window, the council's decision,
    the AI captor). Re-checks PRISONER_OF and that he lives, every gate in
    fate_options; any fate but a ransom (or a change of cell) voids a ransom
    in flight. Returns {ok, reason?, lines}."""
    day = today_ord(conn) if day is None else int(day)
    fate, arg = _unpack_fate_arg(fate, arg)
    if fate not in _FATE_FNS:
        return {"ok": False, "reason": "no such fate", "lines": []}
    _ctx_reset()
    why = _why(fate_options(conn, captor_cid, prisoner_cid, day), fate)
    if why:
        return {"ok": False, "reason": why, "lines": []}
    rec = rec_of(conn, prisoner_cid, captor_cid)
    name = _name(conn, prisoner_cid)
    try:
        res = _FATE_FNS[fate](conn, captor_cid, prisoner_cid, rec, arg, day, name)
    except Exception as exc:
        print(f"[dungeon] fate {fate} for {prisoner_cid} failed: {exc}")
        return {"ok": False, "reason": "it could not be done", "lines": []}
    res.setdefault("lines", [])
    # Any fate but a ransom (or a change of room) voids a ransom in flight -
    # once it has actually been done.
    if res.get("ok") and fate not in _KEEPS_RANSOM:
        if rec.get("ransom"):
            _void_instrument(conn, rec["ransom"], fate)
        if rec.get("price_inst"):
            _void_instrument(conn, rec["price_inst"], fate)
    if res.get("ok") and res.pop("deed", False) and fate in FATE_DEED:
        try:
            record_fate_deed(conn, FATE_DEED[fate], captor_cid, prisoner_cid,
                             rec, day, extra_facts=res.get("facts") or ())
        except Exception as exc:
            print(f"[dungeon] deed of {fate} skipped: {exc}")
    res.pop("facts", None)
    res["fate"] = fate
    res["by"] = by
    return res


# ------------------------------------------------------- the ransom letters

def _lsd(pence):
    try:
        from db import finance_model
        return finance_model.fmt_lsd(int(pence))
    except Exception:
        return "the price"


def settle_ransom(conn, cid, src, captor_top, price, day):
    """Gold moves NOW (one credit, one debit, the crown's third up the
    captor's chain), and he goes home. Returns the pence moved."""
    from db import purse
    moved = purse.transfer(conn, src, (purse.TITLE, captor_top), int(price),
                           why="ransom")
    if not moved:
        return 0
    lrow = _one(conn, "MATCH (t:TitleNode {id: $t})-[:DE_FACTO_VASSAL_OF]->"
                      "(l:TitleNode) RETURN l.id ORDER BY l.id", {"t": captor_top})
    cut = int(moved) // RANSOM_LIEGE_CUT
    if lrow and cut > 0:
        purse.transfer(conn, (purse.TITLE, captor_top), (purse.TITLE, lrow[0]),
                       cut, why="ransom_liege_cut")
    st = load_state(conn)
    rec = dict(st["p"].get(cid) or {})
    captor = rec.get("captor") or ruler_of_title(conn, captor_top)
    pid = player_id(conn)
    if cid == pid:
        _pay_off_player(conn, day)
        if edge_of(conn, pid):      # held with no captivity blob (a net)
            release(conn, pid, "ransomed", day, send_home=False,
                    void_ransom=False)
    else:
        release(conn, cid, "ransomed", day, void_ransom=False)
    try:
        record_fate_deed(conn, FATE_DEED["ransom"], captor, cid, rec, day)
    except Exception as exc:
        print(f"[dungeon] ransom deed skipped: {exc}")
    try:
        # Whoever paid is remembered: a purse pays as itself, a house chest
        # through its ruler. The captive paying his own way mints nothing.
        payer = ""
        if src and src[0] == purse.CHAR:
            payer = src[1]
        elif src and src[0] == purse.TITLE:
            payer = ruler_of_title(conn, src[1])
        from db import life_deeds
        life_deeds.ransom_paid(conn, payer, cid, moved, day)
    except Exception as exc:
        print(f"[dungeon] ransom_paid deed skipped: {exc}")
    if captor and captor == pid:
        name = _name(conn, cid)
        _journal(conn, f"The ransom for {name} is paid - {_lsd(moved)} - and "
                       f"{_pro(conn, cid)[0]} rides for home with an escort and "
                       f"{_pro(conn, cid)[1]} sword "
                       f"returned at the border.", f"ransom_paid_{cid}_{day}")
    return int(moved)


def _pay_off_player(conn, day):
    """The captive lord's ransom is met: the captor's patience ends today
    (war_field.captivity_release frees and re-homes him)."""
    we = _we()
    st = we._load_state(conn)
    cap = st.get("captivity") or {}
    if cap:
        cap["until_day"] = int(day)
        st["captivity"] = cap
    try:
        from db import war_field as _wfd
        _wfd.captivity_release(conn, int(day), st, None)
    except Exception as exc:
        print(f"[dungeon] own-ransom release deferred: {exc}")
    we._save_state(conn, st)


def _ransom_narrate(conn, inst):
    from db import diplomacy as dp
    p = inst.get("payload") or {}
    pid = player_id(conn)
    who = dp.label_of(conn, pid, p.get("cid"))
    if p.get("cid") == pid:
        who = "you"
    by = dp.label_of(conn, pid, inst.get("from_cid"))
    if inst.get("from_cid") == pid:
        by = "You"
    return (f"{by} {'hold' if by == 'You' else 'holds'} {who} and "
            f"{'ask' if by == 'You' else 'asks'} {_lsd(p.get('price') or 0)} "
            f"for that freedom.")


def _ransom_answers(inst):
    return [{"id": "pay", "label": "Pay the ransom"},
            {"id": "refuse", "label": "Refuse"}]


def _dearness(conn, payer, cid, payer_top):
    if ruler_of_title(conn, payer_top) == cid:
        return 1.0                       # the realm's own lord
    if _one(conn, "MATCH (a:Character {id: $a})-[:MARRIED_TO]-(b:Character {id: $b}) "
                  "RETURN b.id", {"a": payer, "b": cid}):
        return 1.0
    if _close_kin(conn, payer, cid):
        return 0.8
    if _one(conn, "MATCH (h:Character {id: $c})-[:HEIR_TO]->(t:TitleNode {id: $t}) "
                  "RETURN t.id", {"c": cid, "t": payer_top}):
        return 0.9
    return 0.4


def ransom_odds(conn, payer, cid, payer_top, decider=None):
    """(have, pp): what the paying house holds, and the chance it pays for `cid`. ONE function
    for an AI payer (dungeon._ransom_arrive) and for a child lord's regent (regency_rule), who
    is the `decider`: his greed weighs the price, the dearness is the ward's house's."""
    if payer_top:
        row = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.gold, 0)",
                   {"t": payer_top})
    else:
        row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.gold, 0)",
                   {"c": payer})
    have = int(row[0]) if row else 0
    greed = int(_values(conn, decider or payer).get("greed") or 0)
    pp = _clamp(0.45 + 0.4 * _dearness(conn, payer, cid, payer_top)
                - greed / 300.0, 0.05, 0.95)
    return have, pp


def _ransom_arrive(conn, inst, day):
    """On arrival: moot when he is no longer held by that captor (dead,
    freed, another fate); the player answers by chips; an AI payer decides
    by greed, gold and how dear the man is, and a reply rides back."""
    p = inst.get("payload") or {}
    cid = p.get("cid") or ""
    e = edge_of(conn, cid)
    if not e or not _alive(conn, cid) or (p.get("captor_top") and
                                          e[0] != p.get("captor_top")):
        inst["state"] = "void"
        return []
    pid = player_id(conn)
    if inst.get("to_cid") == pid:
        return []
    payer, payer_top = inst.get("to_cid") or "", p.get("payer_top") or ""
    price = int(p.get("price") or 0)
    from db import purse
    src = (purse.TITLE, payer_top) if payer_top else (purse.CHAR, payer)
    have, pp = ransom_odds(conn, payer, cid, payer_top)
    if have < price:
        outcome = "poor"
    elif h01(f"ransom|{inst['id']}") < pp:
        outcome = "paid" if settle_ransom(conn, cid, src, e[0], price, day) \
            else "poor"
    else:
        outcome = "refused"
    try:
        from db import ruler_mind
        ruler_mind.note(
            conn, payer, "ransom_demand",
            {"what": {"paid": "paid the ransom asked", "poor": "could not pay the ransom asked",
                      "refused": "refused the ransom asked"}.get(outcome, outcome),
             "for": _name(conn, cid), "price": price, "outcome": outcome},
            others=[cid, inst.get("from_cid") or ""], ref=inst["id"])
    except Exception as exc:
        print(f"[dungeon] ransom answer not kept: {exc}")
    return [{"spawn": {"kind": "ransom_reply", "from_cid": payer,
                       "to_cid": inst.get("from_cid") or "",
                       "payload": {"cid": cid, "outcome": outcome,
                                   "price": price},
                       "from_title": payer_top,
                       "to_title": inst.get("from_title") or "",
                       "reply_of": inst["id"]}}]


def _ransom_on_answer(conn, inst, choice, day):
    p = inst.get("payload") or {}
    cid = p.get("cid") or ""
    name = _name(conn, cid)
    pid = player_id(conn)
    if choice != "pay":
        return [{"line": "The demand is refused, and the herald rides back "
                         "with nothing."}]
    e = edge_of(conn, cid)
    if not e or not _alive(conn, cid):
        return [{"line": "There is no one left to ransom; the demand is moot."}]
    from db import purse
    price = int(p.get("price") or e[3])
    if cid == pid:
        src = _player_coin_source(conn, pid, price, e[0]) or (purse.CHAR, pid)
    else:
        _p, tops = player_tops(conn)
        _pp, ruled = _we()._player_top(conn)
        src = (purse.TITLE, ruled) if ruled else (purse.CHAR, pid)
    if not settle_ransom(conn, cid, src, e[0], price, day):
        return [{"line": "The chest cannot meet the price; the herald rides "
                         "back with the excuse."}]
    if cid == pid:
        return [{"line": f"The ransom is counted out - {_lsd(price)} - and "
                         f"the gate opens. The road home is yours again."}]
    return [{"line": f"The ransom is counted out - {_lsd(price)} - and "
                     f"{name} rides for home."}]


def _reply_narrate(conn, inst):
    from db import diplomacy as dp
    p = inst.get("payload") or {}
    pid = player_id(conn)
    who = dp.label_of(conn, pid, p.get("cid"))
    payer = dp.label_of(conn, pid, inst.get("from_cid"))
    out = p.get("outcome")
    if out == "paid":
        return f"The ransom for {who} is paid in counted coin; {who} rides for home."
    if out == "poor":
        return f"{payer} pleads an empty chest: the price asked for {who} cannot be met."
    return f"{payer} will not pay the price asked for {who}."


def _price_narrate(conn, inst):
    from db import diplomacy as dp
    p = inst.get("payload") or {}
    by, cg = dp.label_of(conn, player_id(conn), inst.get("from_cid")), int(p.get("counter_gold") or 0)
    return f"{by} holds you and sets a price on your freedom: {p.get('price_label') or 'a price'}." + (f" Coin in its stead would stand at {_lsd(cg)}." if cg > 0 else "")


def _price_answers(inst):
    p = inst.get("payload") or {}
    cg = int(p.get("counter_gold") or 0)
    return ([{"id": "accept", "label": f"Accept: {p.get('price_label') or 'the price'}"}]
            + ([{"id": "counter_ransom", "label": f"Offer {_lsd(cg)} instead"}] if cg > 0 else [])
            + [{"id": "refuse", "label": "Refuse the price"}])


def _price_arrive(conn, inst, day):
    p = inst.get("payload") or {}
    if not is_prisoner_of(conn, p.get("cid") or "", p.get("captor_top") or ""):
        inst["state"] = "void"
    return []


def _price_reply_narrate(conn, inst):
    from db import diplomacy as dp
    p = inst.get("payload") or {}
    by, out, cg = dp.label_of(conn, player_id(conn), inst.get("from_cid")), p.get("outcome") or "", int(p.get("counter_gold") or 0)
    if out == "counter_accepted": return f"{by} accepts {_lsd(cg)} in place of the price asked; the gate opens."
    if out == "counter_refused": return f"{by} refuses coin in place of the price asked ({p.get('price_label') or 'the terms'})."
    return f"{by} holds to the terms set upon your freedom."


def _side_inst(conn, parent, kind, from_cid, to_cid, payload, day, *, from_title="", arrive_day=None, arrived=False, pending=False):
    from db import diplomacy as dp
    st0, side, seq = dp.load_state(conn), parent.setdefault("_side", {}), 0
    smap = side.setdefault("instruments", {})
    while (iid := f"ins_{dp._crc(f'{kind}|{from_cid}|{to_cid}|{day}|{seq}'):08x}") in st0["instruments"] or iid in smap:
        seq += 1
    ad = int(day if arrive_day is None else arrive_day)
    smap[iid] = {"id": iid, "kind": kind, "from_cid": from_cid, "from_title": from_title or "", "to_cid": to_cid, "to_title": "",
                 "payload": payload or {}, "sent_day": int(day), "arrive_day": ad, "state": "arrived" if arrived else "riding",
                 "answer": None, "reply_of": parent.get("id"), "letter_id": "", "arrived_day": ad if arrived else 0, "safe_conduct": True, "in_person": True}
    if arrived and pending:
        side.setdefault("pending", []).append(iid)
    return smap[iid]


def _price_on_answer(conn, inst, choice, day):
    p = inst.get("payload") or {}
    cid, ctop = p.get("cid") or "", p.get("captor_top") or ""
    captor = p.get("captor_cid") or inst.get("from_cid") or ruler_of_title(conn, ctop)
    arg, lbl = str(p.get("price") or ""), str(p.get("price_label") or "the price")
    if not is_prisoner_of(conn, cid, ctop):
        return [{"line": "You are no longer held by that captor; the demand is moot."}]
    e = edge_of(conn, cid)
    if choice == "accept":
        rec = rec_of(conn, cid, captor, adopt=False)
        if not _execute_price(conn, captor, cid, rec, arg, day)[0]:
            return [{"line": "Those terms can no longer be carried out."}]
        try:
            record_fate_deed(conn, FATE_DEED["price"], captor, cid, rec, day, extra_facts=[arg.split(":")[0]])
        except Exception as exc:
            print(f"[dungeon] price deed skipped: {exc}")
        return [{"line": f"You agree to {lbl}. The terms are sealed and the gate opens; the road home is yours."}]
    if choice == "counter_ransom":
        cg = int(p.get("counter_gold") or 0)
        src = _player_coin_source(conn, cid, cg, ctop) if cg > 0 else None
        if cg <= 0 or not src:
            return [{"refused": True, "line": f"Neither your purse nor your county chest can meet {_lsd(cg)}." if cg > 0 else "No coin buyout is on the table."}]
        v = _values(conn, captor)
        p_acc = _clamp(0.45 + int(v.get("greed") or 0) / 200.0 - int(v.get("ambition") or 0) / 250.0 - int(v.get("vengefulness") or 0) / 300.0, 0.10, 0.90)
        acc = h01(f"price_counter|{cid}|{inst['id']}|{day}") < p_acc
        if acc and not settle_ransom(conn, cid, src, ctop, cg, day):
            return [{"refused": True, "line": "The coin could not be counted out."}]
        rep = _side_inst(conn, inst, "price_reply", captor, cid,
                         {"cid": cid, "outcome": "counter_accepted" if acc else "counter_refused", "counter_gold": cg, "price_label": lbl},
                         day, from_title=ctop, arrived=True)
        if not acc:
            follow = _side_inst(conn, inst, "price_demand", captor, cid,
                                {"cid": cid, "captor_top": ctop, "captor_cid": captor, "price": arg, "price_label": lbl, "counter_gold": 0},
                                day, from_title=ctop, arrive_day=int(day), arrived=True, pending=True)
            st_dg = load_state(conn)
            if cid in st_dg["p"]:
                st_dg["p"][cid]["price_inst"] = follow["id"]
                st_dg["p"][cid].setdefault("tried", {})["counter"] = int(day)
                save_state(conn, st_dg)
        msg = (f"Your captor accepts {_lsd(cg)} in place of the price; the gate opens." if acc
               else f"Your captor refuses {_lsd(cg)} and holds to the demand: {lbl}.")
        return [{"line": msg}, {"sender": captor, "recipient": cid, "body": _price_reply_narrate(conn, rep),
                                "intent": "news", "instrument_id": rep["id"], "deliver": "in"}]
    # Refuse: move to cell, extend captivity up to 60d cap, dock opinion, raise stiff ransom.
    base = int(e[3]) if (e and int(e[3] or 0) > 0) else worth_of(conn, cid)
    stiff = max(base, int(round(base * PRICE_REFUSE_RANSOM_MULT)))
    conn.execute("MATCH (c:Character {id: $c})-[r:PRISONER_OF]->(t:TitleNode {id: $t}) SET r.ransom = $r", {"c": cid, "t": ctop, "r": stiff})
    _bump(conn, captor, cid, "OPINION_OF", PRICE_REFUSE_OPINION)
    we = _we()
    wst = we._load_state(conn)
    if isinstance(wst.get("captivity"), dict):
        cday = int(wst["captivity"].get("since_day") or (e[2] if e else day) or day)
        wst["captivity"]["until_day"] = min(cday + 60, int(wst["captivity"].get("until_day") or (cday + 30)) + 25)
        we._save_state(conn, wst)
    r_inst = _side_inst(conn, inst, "ransom_demand", captor, cid,
                        {"cid": cid, "price": stiff, "captor_top": ctop, "payer_top": ""}, day, from_title=ctop, arrive_day=int(day) + 1)
    st_dg = load_state(conn)
    if cid in st_dg["p"]:
        rec_ref = st_dg["p"][cid]
        rec_ref.update({"place": "cell", "price_inst": "", "ransom": r_inst["id"]})
        rec_ref.setdefault("tried", {})["price"] = int(day)
        fort = rec_ref.get("fort") or we._county_fort(conn, ctop) or ""
        if fort and _keep_structure(conn, fort):
            from db import crime_actions
            live = _live_locations()
            occ = dict(live or {})
            for c_o, p_o in (st_dg.get("p") or {}).items():
                if c_o != cid and p_o.get("fort") == fort and p_o.get("room"):
                    occ.setdefault(c_o, p_o["room"])
            cell = crime_actions.pick_cell(conn, fort, cid, occ)
            if cell:
                if cid == player_id(conn):
                    try:
                        from db import heir_travel
                        placed = heir_travel.place_player_headless(conn, cid, cell[0], locations=live, reason="moved to cell")
                        if isinstance(live, dict):
                            live[cid] = placed
                    except Exception:
                        _set_loc(conn, cid, cell[0])
                        if isinstance(live, dict):
                            live[cid] = cell[0]
                        placed = cell[0]
                    rec_ref.update({"fort": fort, "room": str(placed or cell[0])})
                else:
                    _, rm = _place_in_keep(conn, cid, fort, st_dg, live=live)
                    rec_ref.update({"fort": fort, "room": rm})
        save_state(conn, st_dg)
    return [{"line": f"You refuse the price. You are moved to the cells, and your ransom is set at {_lsd(stiff)}."}]


def _reply_arrive(conn, inst, day):
    cid = str((inst.get("payload") or {}).get("cid") or "")
    rep_of = str(inst.get("reply_of") or "")
    if cid:
        st = load_state(conn)
        rec = (st.get("p") or {}).get(cid)
        if isinstance(rec, dict) and rec.get("ransom") and (not rep_of or rec.get("ransom") == rep_of):
            rec["ransom"] = ""
            save_state(conn, st)
    return []


def register_kinds():
    from db import diplomacy as dp
    dp.register_kind("ransom_demand", arrive=_ransom_arrive,
                     answers=_ransom_answers, on_answer=_ransom_on_answer,
                     narrate=_ransom_narrate)
    dp.register_kind("ransom_reply", arrive=_reply_arrive,
                     narrate=_reply_narrate)
    dp.register_kind("price_demand", arrive=_price_arrive,
                     answers=_price_answers, on_answer=_price_on_answer,
                     narrate=_price_narrate)
    dp.register_kind("price_reply", narrate=_price_reply_narrate)


# --------------------------------------------------------- escape and search

def _gaoler_of(conn, fort):
    if not fort:
        return ""
    from db.household_generator import role_key_of
    from db.roster import fort_roster
    for r in sorted(fort_roster(conn, fort, deep=True), key=lambda r: r["id"]):
        if role_key_of(list(r.get("roles") or [])) == "gaoler":
            return r["id"]
    return ""


def _spymaster_at_home(conn, pid, state=None, day=None):
    """The lord's spymaster seated and watching the court: no matter of his
    own afoot, not abroad, not held (2.2). THE one source - the escape odds
    and the foreign-spy check both read it. `state` is the finance state in
    hand when the caller holds one (officer_missions.daily_step)."""
    try:
        from db import finance_engine, officer_missions
        spy = officer_missions.officer_of(conn, pid, "forge_pretext")
        if not spy:
            return False
        st = state if state is not None else finance_engine._load_state(conn)
        if edge_of(conn, spy):
            return False
        # a sweep of his own court (investigate_court) keeps him at home
        fn = getattr(officer_missions, "at_home_watching",
                     officer_missions.on_duty)
        return fn(st, spy, day)
    except Exception:
        return False


def _skill(conn, cid, name):
    try:
        from db import skills
        return int(skills.skill_of(conn, cid, name) or 0)
    except Exception:
        return 0


def escape_odds(conn, cid, rec, month):
    """(p, method, gaoler). The method by his means: a purse to bribe the
    gaoler (his greed and his regard of the lord move it), intrigue and
    boldness to pick the lock, kin with intrigue for help from outside."""
    place = rec.get("place") or "seat"
    p = ESCAPE_P.get(place, 0.03)
    fort = rec.get("fort") or ""
    gaoler = _gaoler_of(conn, fort) if fort else ""
    v = _values(conn, cid)
    intrigue = _skill(conn, cid, "intrigue")
    method = "slip"
    mult = 1.0
    if rec.get("bribe_boost"):
        p += 0.15
        method = "bribe"
    elif intrigue >= 10 or int(v.get("boldness") or 0) >= 40:
        mult = 1.0 + intrigue / 20.0
        method = "lock"
    else:
        helpers = [k for k in sorted(_kin_ids(conn, cid))
                   if _alive(conn, k) and _skill(conn, k, "intrigue") >= 12]
        if helpers:
            mult, method = 1.5, "help"
    p *= mult
    captor = rec.get("captor") or ""
    if place == "cell" and (fort or captor):
        cst = capacity_of(conn, fort, captor=captor).get("status")
        p *= 2.5 if cst == "packed" else (1.5 if cst == "crowded" else 1.0)
    elif place == "house":
        trow = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.visible_traits, c.hidden_traits", {"c": cid})
        tr = set((trow[0] or []) + (trow[1] or [])) if trow else set()
        op = _score(conn, cid, captor, "OPINION_OF") if captor else 0
        p *= 0.5 if ((tr & {"Honest", "Loyal", "Just"}) or op >= 20) else (1.5 if ((tr & {"Deceitful", "Arbitrary", "Ambitious"}) or op <= -30) else 1.0)
        p *= 0.35 if rec.get("guarded") else 1.0
    pid = player_id(conn)
    if rec.get("captor") == pid and pid and _spymaster_at_home(conn, pid):
        p /= 2.0
    return _clamp(p, 0.0, 0.5), method, (gaoler if method == "bribe" else "")


def _escape_journey(conn, cid, fort, home, esc_id):
    """He rides home as a real journey (kind npc_escape, D7); None when no
    road can be built (a home under an hour's ride, or no route engine):
    the caller re-homes him at once."""
    if not fort or not home or fort == home:
        return None
    try:
        from db import noble_travel
        import tick_engine
        if noble_travel._engine is None or noble_travel._conn is None \
                or tick_engine._conn is None:
            return None
        name = _name(conn, cid)
        trip = f"trip_{esc_id}"
        row = noble_travel._build_trip(
            cid, name, 1, fort, home, "npc_escape", trip,
            {"leader": cid, "companions": [], "guards": []},
            visit={"leader": cid, "home_locs": {cid: home}, "beds": {},
                   "escape": esc_id})
        if row is None:
            return None
        tick_engine.register_journey(row)
        return trip
    except Exception as exc:
        print(f"[dungeon] escape road for {cid} not built: {exc}")
        return None


def escape(conn, cid, day, method="slip", gaoler="", noisy=False):
    """He is gone. The edge goes (not the record: the escape keeps his
    captor and his road), he rides home, and the alarm comes at the gaoler's
    next dawn round (at once when the method failed noisily)."""
    st = load_state(conn)
    rec = dict(st["p"].get(cid) or {})
    if not rec or not held(conn, cid):
        return None
    fort = rec.get("fort") or _we()._county_fort(conn, rec.get("top") or "")
    was_place = rec.get("place") or "seat"
    esc_id = f"esc_{zlib.crc32(f'{cid}|{day}'.encode()) & 0xFFFFFFFF:08x}"
    release(conn, cid, "escaped", day, send_home=False)
    if was_place == "house":
        try:
            from db import deeds
            pdid = deeds.record(conn, "parole_broken", cid, victim_id=rec.get("captor") or "", crime_key="",
                                facts=([f"liege_{rec['liege']}"] if rec.get("liege") else ()),
                                deed_id=_deed_id("parole_broken", cid, day), ref_id=esc_id)
            if pdid:
                now_m, hearers = deeds._now(conn), _kin_ids(conn, cid) | _fort_household(conn, fort) | {rec.get("captor") or "", ruler_of_title(conn, rec.get("liege") or "")}
                for k in sorted(hearers - {cid, "", None}):
                    if _alive(conn, k): deeds.learn(conn, k, pdid, "told", now_m, queue=False)
        except Exception as exc: print(f"[dungeon] parole_broken deed skipped: {exc}")
    home = rec.get("home") or ""
    hideout_id = ""
    try:
        from db import justice_engine as _je_e, location_chain as _lc_e, outlaw_sites as _os_e
        if not home or _je_e.is_outlawed(conn, cid):
            ec = _lc_e.county_of_location(conn, home or fort) or ""
            hideout_id = _os_e.find_hideout_for_county(conn, ec)
            if hideout_id:
                home = hideout_id
    except Exception as exc:
        print(f"[dungeon] escape hideout lookup skipped: {exc}")
    trip = _escape_journey(conn, cid, fort, home, esc_id)
    if not trip and home:
        if hideout_id:
            from db import outlaw_sites as _os_e2
            home = _os_e2.relocate_outlaw_to_hideout(conn, cid, hideout_id) or home
        else:
            _set_loc(conn, cid, home)
    st = load_state(conn)
    st["esc"][esc_id] = {"cid": cid, "top": rec.get("top") or "",
                         "captor": rec.get("captor") or "", "day": int(day),
                         "alarm": int(day) if noisy else int(day) + 1,
                         "method": method, "gaoler": gaoler, "home": home,
                         "fort": fort or "", "trip": trip or "", "place": was_place,
                         "war": rec.get("war") or "", "cause": rec.get("cause") or "",
                         "liege": rec.get("liege") or "",
                         "searched": False, "found": None, "done": not trip}
    save_state(conn, st)
    return esc_id


def on_escape_home(conn, j):
    """tick_engine: an npc_escape journey landed (D7) - he is home."""
    v = dict(j.get("visit") or {})
    try:
        from db import noble_travel
        noble_travel.on_return_arrival(conn, j, [])
    except Exception as exc:
        print(f"[dungeon] escape home-coming skipped: {exc}")
        for c, loc in (v.get("home_locs") or {}).items():
            if loc:
                _set_loc(conn, c, loc)
    eid = v.get("escape")
    if eid:
        st = load_state(conn)
        if eid in st["esc"]:
            st["esc"][eid]["done"] = True
            save_state(conn, st)


def _escapee_county(conn, esc):
    """The county his journey stands in now, or '' when he is not on the
    road (home already)."""
    if not esc.get("trip") or esc.get("done"):
        return ""
    try:
        import tick_engine
        from db import rider_fog
        for r in tick_engine._positioned_journeys():
            if (r.get("_j") or {}).get("trip_id") == esc["trip"]:
                return rider_fog.county_at(conn, r["x"], r["y"]) or ""
    except Exception as exc:
        print(f"[dungeon] escapee position skipped: {exc}")
    return ""


def search_odds(conn, esc, day, searcher=None):
    """About 15% base, raised by the captor's marshal's martial, lowered by
    the escapee's intrigue and by a head start over a day."""
    captor = searcher or esc.get("captor") or ""
    marshal = ""
    try:
        from db import finance_engine
        marshal = _officer(conn, captor, "marshal")
    except Exception:
        marshal = ""
    p = SEARCH_BASE + _skill(conn, marshal or captor, "martial") / 100.0 \
        - _skill(conn, esc.get("cid") or "", "intrigue") / 100.0
    if int(day) - int(esc.get("alarm") or esc.get("day") or day) > 1:
        p -= 0.05
    return _clamp(p, SEARCH_MIN, SEARCH_MAX)


def _officer(conn, lord, role):
    for cid, roles in _rows(conn, "MATCH (c:Character) WHERE "
                                  "coalesce(c.council_of, '') = $p AND "
                                  "NOT coalesce(c.is_dead, false) "
                                  "RETURN c.id, c.roles ORDER BY c.id", {"p": lord}):
        if any(str(r).strip().lower() == role for r in (roles or [])):
            return cid
    return ""


def search(conn, esc_id, day=None, searcher=None):
    """One search per escape (keyed dice h01('search|<id>')). It can find
    him ONLY while his npc_escape journey is still inside the captor's
    county; beyond it - or unlucky inside it - the party comes back with
    the same words. Found: back to a CELL, an escape_attempt deed, and a
    bribed gaoler's regard of the lord drops."""
    day = today_ord(conn) if day is None else int(day)
    st = load_state(conn)
    esc = st["esc"].get(esc_id)
    if not esc:
        return {"ok": False, "reason": "no such escape", "lines": []}
    if esc.get("searched"):
        return {"ok": False, "reason": "the search has been made", "lines": []}
    if esc.get("done") and esc.get("found") is None and not esc.get("trip"):
        pass   # home already: the chip stays, and it is futile
    if int(day) < int(esc.get("alarm") or 0):
        return {"ok": False, "reason": "no alarm has been raised", "lines": []}
    esc["searched"] = True
    cid = esc["cid"]
    from db import rider_fog
    captor_county = rider_fog._county_of_place(conn, esc.get("fort")) \
        if esc.get("fort") else ""
    here = _escapee_county(conn, esc)
    inside = bool(here) and here == captor_county and _alive(conn, cid)
    roll = h01(f"search|{esc_id}")
    found = inside and roll < search_odds(conn, esc, day, searcher)
    esc["found"] = bool(found)
    save_state(conn, st)
    name = _name(conn, cid)
    if not found:
        return {"ok": True, "found": False,
                "lines": ["The riders come back at dusk with no trace of him."]}
    # Back from the road: the journey ends, he is taken again - to a cell.
    try:
        import tick_engine
        js = [j for j in tick_engine._load_journeys()
              if j.get("trip_id") != esc.get("trip")]
        tick_engine._save_journeys(js)
    except Exception as exc:
        print(f"[dungeon] escape road not cleared: {exc}")
    capture(conn, cid, esc["top"], day, esc.get("cause") or "escape",
            war_id=esc.get("war") or "")
    st = load_state(conn)
    st["esc"][esc_id]["done"] = True
    rec = st["p"].get(cid)
    if rec and rec.get("fort") and rec.get("place") != "cell":
        save_state(conn, st)
        set_place(conn, cid, "cell")
    else:
        save_state(conn, st)
    if esc.get("gaoler"):
        _bump(conn, esc["gaoler"], esc.get("captor") or "", "OPINION_OF",
              GAOLER_SUSPICION)
    try:
        from db import deeds
        did = deeds.record(conn, "escape_attempt", cid,
                           victim_id=esc.get("captor") or "", crime_key="",
                           facts=[esc.get("method") or ""],
                           deed_id=_deed_id("escape_attempt", cid, esc["day"]),
                           ref_id=esc_id)
        if did and esc.get("captor"):
            deeds.learn(conn, esc["captor"], did, "told", deeds._now(conn),
                        queue=False)
    except Exception as exc:
        print(f"[dungeon] escape deed skipped: {exc}")
    return {"ok": True, "found": True,
            "lines": [f"{name} is run to ground on the road and brought back "
                      f"in irons to the cells."]}


# ------------------------------------------------------------ the day pass

def _bite(conn, cid, rec, month, *, crowded=False):
    """CK3: a noble in the dungeon loses health on keyed dice, and -2 of
    the captor; the lord's dread rises a little among his court."""
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_noble, "
                     "false), coalesce(c.health, 100)", {"c": cid})
    if not row:
        return
    if not row[0]:
        if crowded and int(row[1]) > 30 and h01(f"crowd_bite|{cid}|{month}") < BITE_P:
            conn.execute("MATCH (c:Character {id: $c}) SET c.health = $h", {"c": cid, "h": max(30, int(row[1]) - 3)})
        return
    if h01(f"bite|{cid}|{month}") < BITE_P:
        h = int(row[1])
        if h > BITE_FLOOR:
            conn.execute("MATCH (c:Character {id: $c}) SET c.health = $h",
                         {"c": cid, "h": max(BITE_FLOOR, h - BITE_HEALTH)})
    captor = rec.get("captor") or ""
    _bump(conn, cid, captor, "OPINION_OF", BITE_OPINION)
    for (k,) in _rows(conn, "MATCH (c:Character) WHERE coalesce(c.council_of, '') "
                            "= $p AND NOT coalesce(c.is_dead, false) "
                            "RETURN c.id ORDER BY c.id", {"p": captor}):
        _bump(conn, k, captor, "FEAR_OF", BITE_FEAR)


def _ai_choose_player_price(conn, captor, pid, rec, day):
    opts = _price_options(conn, captor, pid, rec) if (captor and pid and (rec.get("cause") or "") != "hostage") else []
    if not opts:
        return None
    v = _values(conn, captor)
    amb, greed, veng, hon = (int(v.get(k) or 0) for k in ("ambition", "greed", "vengefulness", "honour"))
    claims = {r[0] for r in _rows(conn, "MATCH (c:Character {id: $c})-[:CLAIM_ON]->(t:TitleNode) RETURN t.id", {"c": captor})}
    wr = _one(conn, "MATCH (w:WarNode {id: $w}) RETURN coalesce(w.goal_title, '')", {"w": rec["war"]}) if rec.get("war") else None
    wanted = claims | ({wr[0]} if wr and wr[0] else set())
    cede_c = next((o["arg"] for o in opts if o["arg"].startswith("cede:") and o["arg"][5:] in wanted), None)
    if cede_c:
        pick, prob = cede_c, _clamp(0.75 + (amb - greed) / 250.0, 0.25, 0.95)
    elif any(o["arg"] == "fealty" for o in opts):
        pick, prob = "fealty", _clamp(0.55 + (amb + veng * 0.3 - greed) / 220.0, 0.15, 0.90)
    elif (any_c := next((o["arg"] for o in opts if o["arg"].startswith("cede:")), None)):
        pick, prob = any_c, _clamp(0.45 + (amb + veng * 0.4 - greed - hon * 0.2) / 220.0, 0.10, 0.85)
    else:
        pick, prob = opts[0]["arg"], _clamp(0.50 + (amb * 0.3 + hon * 0.2 - greed * 0.5) / 220.0, 0.15, 0.85)
    return pick if h01(f"ai_price|{captor}|{pid}|{day}") < prob else None


def on_player_captured(conn, captor_cid, pid, day, cause="war"):
    if not captor_cid or not pid or cause == "hostage":
        return None
    arg = _ai_choose_player_price(conn, captor_cid, pid, rec_of(conn, pid, captor_cid), int(day))
    if arg:
        res = apply_fate(conn, captor_cid, pid, "price", arg, by="ai", day=int(day))
        if res.get("ok"):
            return res
    return apply_fate(conn, captor_cid, pid, "ransom", by="ai", day=int(day))


def _ai_fate(conn, captor, cid, rec, month):
    """AI captors (wave 2's temperament rule): ransom by default (greed),
    execute when vengeful and wronged by him, release when compassionate,
    sacrifice or concubine only with the doctrine AND the temperament, and
    rarely. The player and timed hostages are never executed, sacrificed,
    tortured, banished, or made a concubine."""
    if (rec.get("cause") or "") == "hostage":
        return None
    v = _values(conn, captor)
    pid = player_id(conn)
    roll = h01(f"ai_fate|{cid}|{month}")
    choice = None
    wronged = _score(conn, captor, cid, "OPINION_OF") <= -40
    if cid != pid:
        if int(v.get("vengefulness") or 0) >= 50 and wronged and roll < 0.25:
            choice = "execute"
        elif int(v.get("compassion") or 0) >= 50 and roll < 0.2:
            choice = "release"
        elif int(v.get("zeal") or 0) >= 60 and roll < 0.04 \
                and _doctrine(conn, captor, "human_sacrifice", False):
            choice = "sacrifice"
        elif int(v.get("zeal") or 0) < 0 and roll < 0.03:
            choice = "concubine"
    if choice is None and not ransom_in_flight(conn, rec):
        choice = "ransom"
    if choice is None:
        return None
    res = apply_fate(conn, captor, cid, choice, by="ai")
    if not res.get("ok") and choice != "ransom" and not ransom_in_flight(
            conn, load_state(conn)["p"].get(cid) or {}):
        res = apply_fate(conn, captor, cid, "ransom", by="ai")
    return res


def daily_step(conn, day_ord, events=None):
    """Once a game day, post-commit (war_engine._run_day): the alarm for an
    escape the gaoler finds at his round; once a month (monotonic cursor) the
    dungeon's bite, the escape dice and the AI captors' pass. Replay-safe:
    keyed dice on the month and the man, and the cursor never goes back."""
    day_ord = int(day_ord)
    st = load_state(conn)
    pid = player_id(conn)
    dirty = False
    for eid in sorted(st["esc"]):
        e = st["esc"][eid]
        if e.get("alarmed") or day_ord < int(e.get("alarm") or 0):
            continue
        e["alarmed"] = True
        dirty = True
        if e.get("captor") == pid and pid:
            room_w = "guest chamber" if e.get("place") == "house" else "cell"
            line = (f"At the dawn round the gaoler finds the {room_w} of "
                    f"{_name(conn, e['cid'])} empty.")
            st["tidings"].append([day_ord, line, eid])
            # The gaoler tells the lord (the Word) - never a banner (2026-10-27).
            from db import word as _word
            _tell_keep(conn, e.get("fort") or "",
                       [f"At the dawn round the gaoler found the {room_w} of {_word.tok(e['cid'])} empty: the prisoner has escaped."],
                       [e["cid"]], "escape", bearer=e.get("gaoler"), urgent=True)
        elif e.get("captor") and not e.get("searched"):
            # AI captors search too, by temperament and their marshal
            v = _values(conn, e["captor"])
            if int(v.get("vengefulness") or 0) + int(v.get("honour") or 0) > 0:
                save_state(conn, st)
                search(conn, eid, day_ord)
                st = load_state(conn)
    if dirty:
        save_state(conn, st)
        st = load_state(conn)
    # Timed hostage auto-release (OI-3039) & player captivity escalation (OI-2956).
    for hcid in sorted(list(st["p"])):
        ud = int((st["p"].get(hcid) or {}).get("until_day") or 0)
        if ud > 0 and day_ord >= ud and edge_of(conn, hcid):
            if hcid == pid:
                _pay_off_player(conn, day_ord)
                if edge_of(conn, pid):
                    release(conn, pid, "hostage_term", day_ord, send_home=False)
            else:
                release(conn, hcid, "hostage_term", day_ord)
    if pid and edge_of(conn, pid) and _alive(conn, pid):
        rec_p = rec_of(conn, pid)
        captor_p = rec_p.get("captor") or captor_of(conn, pid)
        if (captor_p and captor_p != pid and (rec_p.get("cause") or "") != "hostage"
                and not price_in_flight(conn, rec_p)):
            held_d = max(0, day_ord - int(rec_p.get("since") or day_ord))
            tried_p = int((rec_p.get("tried") or {}).get("price", -10 ** 6))
            if (held_d >= PRICE_ESCALATE_DAYS and held_d % PRICE_ESCALATE_DAYS == 0
                    and day_ord - tried_p >= PRICE_COOLDOWN):
                arg = _ai_choose_player_price(conn, captor_p, pid, rec_p, day_ord)
                if arg:
                    apply_fate(conn, captor_p, pid, "price", arg, by="ai", day=day_ord)
            elif not ransom_in_flight(conn, rec_p) and held_d >= 1:
                apply_fate(conn, captor_p, pid, "ransom", by="ai", day=day_ord)
    try:
        from db import dungeon_cells as _dcells
        _dcells.daily_step(conn, day_ord, events)
    except Exception as exc:
        print(f"[dungeon] living cells step skipped: {exc}")
    st = load_state(conn)
    if int(st.get("crowd_day") or 0) < day_ord:
        st["crowd_day"] = day_ord
        rd, groups, breakouts = st.setdefault("riot_day", {}), {}, []
        for cid, rec in sorted((st.get("p") or {}).items()):
            if rec.get("place") == "cell" and rec.get("fort") and cid != pid and held(conn, cid):
                groups.setdefault(rec["fort"], (rec.get("captor") or "", []))[1].append(cid)
        for fort, (cap_cid, cids) in sorted(groups.items()):
            cap = capacity_of(conn, fort, captor=cap_cid, day_ord=day_ord)
            if cap_cid == pid and pid and cap["status"] in ("crowded", "packed"):
                _maybe_warn_crowded(conn, fort, cap, day_ord, st=st)
            if cap["status"] == "packed" and day_ord - int(rd.get(fort) or 0) >= 7:
                rd[fort] = day_ord
                try: from db import captain as _cap_m; wf = float(_cap_m.watch_factor(conn, fort) or 1.0)
                except Exception: wf = 1.0
                if h01(f"mass_breakout|{fort}|{day_ord}") < _clamp(0.08 * wf, 0.01, 0.45):
                    breakouts.append((fort, cap_cid, sorted(cids, key=lambda c: (h01(f"breakout|{c}|{day_ord}"), c))[:min(4, max(1, int(cap["overflow"])))]))
        save_state(conn, st)
        for fort, cap_cid, chosen in breakouts:
            res = [(_name(conn, c), escape(conn, c, day_ord, method="slip", noisy=True)) for c in chosen]
            eids, names = [e for _n, e in res if e], [n for n, e in res if e]
            if not eids: continue
            st_b = load_state(conn)
            subs = [st_b["esc"][e]["cid"] for e in eids if e in st_b["esc"]]
            for eid in eids:
                if eid in st_b["esc"]: st_b["esc"][eid]["alarmed"] = True
            if cap_cid == pid and pid:
                st_b["tidings"].append([day_ord, f"Mass breakout in the packed cells: {', '.join(names)} broke free together.", eids[0]])
                from db import word as _word
                _tell_keep(conn, fort, [f"A mass breakout tore through the packed cells: {', '.join(_word.tok(c) for c in subs)} escaped together."], subs, "escape", urgent=True)
            save_state(conn, st_b)
    st = load_state(conn)
    month = _month_key(day_ord)
    if int(st.get("month") or 0) >= month:
        return
    if not st.get("month"):
        st["month"] = month
        save_state(conn, st)
        return
    st["month"] = month
    save_state(conn, st)
    # every held man - an edge from before the dungeon is adopted (rec_of)
    edged = {r[0] for r in _rows(
        conn, "MATCH (c:Character)-[:PRISONER_OF]->(:TitleNode) "
              "WHERE NOT coalesce(c.is_dead, false) RETURN c.id")}
    cap_cache, cleared_boost = {}, []
    for cid in sorted(edged):
        rec = rec_of(conn, cid)
        if not rec:
            continue
        ck = (rec.get("fort") or "", rec.get("captor") or "")
        if ck not in cap_cache:
            cap_cache[ck] = capacity_of(conn, ck[0], captor=ck[1], day_ord=day_ord)
        if rec.get("place") == "cell":
            _bite(conn, cid, rec, month, crowded=cap_cache[ck]["status"] in ("crowded", "packed"))
        if cid == pid:
            continue
        p, method, gaoler = escape_odds(conn, cid, rec, month)
        if h01(f"escape|{cid}|{month}") < p:
            noisy = method == "lock" and h01(f"noisy|{cid}|{month}") < 0.3
            escape(conn, cid, day_ord, method, gaoler, noisy=noisy)
            continue
        if rec.get("bribe_boost"):
            cleared_boost.append(cid)
        captor = rec.get("captor") or ""
        if captor and captor != pid:
            try:
                _ai_fate(conn, captor, cid, rec, month)
            except Exception as exc:
                print(f"[dungeon] AI fate for {cid} skipped: {exc}")
    st_u, sites = load_state(conn), {}
    if cleared_boost:
        for cid in cleared_boost:
            (st_u["p"].get(cid) or {}).pop("bribe_boost", None)
        save_state(conn, st_u)
    for cid, top_c, *_ in _held_rows(conn):
        r = (st_u.get("p") or {}).get(cid) or {}
        if r.get("captor") and top_c:
            sk = (r["captor"], r.get("fort") or "")
            t0, g0 = sites.get(sk, (top_c, 0))
            sites[sk] = (t0 or top_c, g0 + int(r.get("place") == "house" and bool(r.get("guarded"))))
    from db import purse as _purse_up
    for (cap_c, fort_c), (top_fb, gn) in sorted(sites.items()):
        pay_t = _captor_top(conn, cap_c) or top_fb
        amt = OVERFLOW_UPKEEP_D * int(capacity_of(conn, fort_c, captor=cap_c, day_ord=day_ord)["overflow"]) + GUARD_UPKEEP_D * gn
        if amt > 0 and pay_t:
            _purse_up.transfer(conn, (_purse_up.TITLE, pay_t), None, amt, "dungeon_upkeep", partial=True, key=f"dungeon_upkeep:{fort_c or pay_t}:{month}", day_ord=day_ord)


# ------------------------------------------------------------ the window

# ------------------------------------------------------------------ ARREST
# Epic C3: a ruler seizes a soul who stands in his own hall. The cell door is
# the same capture() door as ever; this is the lawful (or tyrannous) road to it.

def _fort_of_here(conn, cid, locations=None):
    """The Fortification `cid` stands in now: his room in the live map
    (`locations`) or his LOCATED_IN, climbed through CONTAINS (Room ->
    Structure -> Fortification, a few hops, no variable paths). '' when he is
    outdoors, on the road, or nowhere."""
    cur = (locations or {}).get(cid) or _loc_of(conn, cid)
    for _hop in range(4):
        if not cur:
            return ""
        row = _one(conn, "MATCH (l:LocationNode {id: $l}) RETURN l.type", {"l": cur})
        if not row:
            return ""
        if row[0] == "Fortification":
            return cur
        up = _one(conn, "MATCH (p:LocationNode)-[:CONTAINS]->"
                        "(l:LocationNode {id: $l}) RETURN p.id ORDER BY p.id "
                        "LIMIT 1", {"l": cur})
        cur = up[0] if up else ""
    return ""


def _captor_top(conn, captor_cid):
    """The title a ruler's dungeon is held in: the player's war title, else
    an NPC's highest. '' when he holds none."""
    if captor_cid == player_id(conn):
        return _we()._player_war_title(conn)[1] or ""
    from db import death_engine as de
    best = None
    for tid, tier in _rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->"
                                 "(t:TitleNode) RETURN t.id, t.tier",
                           {"c": captor_cid}):
        key = (-de.TIER_ORDER.get(tier or "", 0), tid)
        if best is None or key < best[0]:
            best = (key, tid)
    return best[1] if best else ""


def _knows_belief(conn, cid, deed_id):
    """(via, effective belief) of a deed `cid` knows; ('', '') if he does not.
    known_by() never carries the belief, so the one deed is read here."""
    from db import deeds
    via = deeds.via_of(conn, cid, deed_id)
    if not via:
        return "", ""
    bel = ""
    if deeds.has_word_cols(conn):
        row = _one(conn, "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
                         "(d:Deed {id: $d}) RETURN coalesce(r.belief, '')",
                   {"c": cid, "d": deed_id})
        bel = (row[0] if row else "") or ""
    return via, deeds.belief_of(via, bel)


def _lawful_arrest_cause(conn, captor_cid, target_cid, deed_id=""):
    """(lawful, crime_key, deed_id): does the captor know of a crime the
    target stands exposed for? A believed, unabsolved deed with a crime key
    whose exposed doers include him (a pledged deed names only its
    supporter), or an open case against him. Treason is preferred. Bare
    suspicion is (False, 'tyranny', ''). crime-flow C2.2 (PLAN §11 Q3): the deed
    must be BELIEVED or CERTAIN by the captor - a merely heard claim is no lawful
    cause until he believes it or a charge stands; and the lord sees a charge only
    through his own case gate (cases_api._known_row)."""
    from db import deeds, plots
    found = []   # (crime_key, deed_id)

    def _crime_key(d):
        if hasattr(deeds, "effective_crime_key"):
            return deeds.effective_crime_key(d)
        if ((d.get("kind") or "") == "bite"
                and "willing" in (d.get("facts") or ())
                and not d.get("crime_key")):
            return ""
        return d.get("crime_key") or deeds.KINDS.get(d.get("kind") or "", ("", ""))[1]

    def consider(d):
        if not d or d.get("absolved"):
            return
        key = _crime_key(d)
        if key and target_cid in plots.exposed_doers_of_deed(conn, d):
            found.append((key, d["id"]))

    if deed_id:
        via, bel = _knows_belief(conn, captor_cid, deed_id)
        if via not in ("",) + deeds.UNKNOWN_DOER_VIAS and bel in ("believed", "certain"):
            consider(deeds.get(conn, deed_id))
    else:
        for d in deeds.known_by(conn, captor_cid, limit=300):
            if (d.get("via") or "") in ("",) + deeds.UNKNOWN_DOER_VIAS:   # FR11 N13: pieced_unknown too
                continue
            if _knows_belief(conn, captor_cid, d["id"])[1] not in ("believed", "certain"):
                continue            # heard only: no lawful cause yet (C2.2)
            consider(d)
    _gate = None                    # the lord reads a charge only through his case gate
    _gate_inq = None
    try:
        from db import word as _w
        _is_lord = bool(captor_cid) and captor_cid == _w._player(conn)
    except Exception as exc:
        print(f"[dungeon] player unread: {exc}")
        _is_lord = False            # an NPC captor keeps the raw case read
    try:
        if _is_lord:
            import cases_api, justice_api
            _pl, _co = justice_api._player_counties(captor_cid, conn)
            _sp = set(_pl) | set(_co)
            _nm = deeds.viewer_namer(conn, captor_cid)
            _gate = lambda kid: cases_api._known_row(conn, captor_cid, kid, _sp, _nm,
                                                     states=("accused", "bound_over"))
            _gate_inq = lambda kid: cases_api._known_row(conn, captor_cid, kid, _sp, _nm,
                                                         states=("inquiry",))
    except Exception as exc:
        print(f"[dungeon] lord's case gate unread: {exc}")
        _gate = lambda kid: None    # fail closed for the lord
        _gate_inq = lambda kid: None
    for kid, crime, did in _rows(
            conn, "MATCH (k:CaseNode) WHERE k.accused_id = $a "
                  "AND k.state IN ['accused', 'bound_over'] "
                  "RETURN k.id, k.crime, coalesce(k.deed_id, '') ORDER BY k.id",
            {"a": target_cid}):
        if (not deed_id or did == deed_id) and crime and (_gate is None or _gate(kid)):
            found.append((crime, did))
    # #17: an open inquiry on a valid crime deed where target_cid is an exposed doer
    # (even if the lord's KNOWS_DEED belief is still 'heard' after POST /api/cases/open)
    inq_q = ("MATCH (k:CaseNode) WHERE k.state = 'inquiry' AND k.deed_id = $d "
             "RETURN k.id, k.crime, coalesce(k.deed_id, ''), coalesce(k.accused_id, ''), "
             "coalesce(k.accuser_id, '') ORDER BY k.id"
             if deed_id else
             "MATCH (k:CaseNode) WHERE k.state = 'inquiry' AND coalesce(k.deed_id, '') <> '' "
             "RETURN k.id, k.crime, coalesce(k.deed_id, ''), coalesce(k.accused_id, ''), "
             "coalesce(k.accuser_id, '') ORDER BY k.id")
    for kid, crime, did, acc_id, accuser_id in _rows(conn, inq_q, {"d": deed_id} if deed_id else {}):
        if _is_lord:
            if not _gate_inq or not _gate_inq(kid):
                continue
        elif accuser_id != captor_cid and acc_id != target_cid:
            continue
        d = deeds.get(conn, did)
        if not d or d.get("absolved"):
            continue
        via, bel = _knows_belief(conn, captor_cid, did)
        known_doer = (via not in ("",) + deeds.UNKNOWN_DOER_VIAS
                      and bel != "disbelieved"
                      and target_cid in plots.exposed_doers_of_deed(conn, d))
        if acc_id == target_cid or known_doer:
            key = crime or _crime_key(d)
            if key:
                found.append((key, did))
    try:     # CASES C6c review: a man who defied the captor's summons may be seized for it
        for (did,) in _rows(
                conn, "MATCH (t:Character {id: $t})-[r:INVOLVED_IN]->(d:Deed)<-[:KNOWS_DEED]-"
                      "(c:Character {id: $c}) WHERE d.kind = 'defied_summons' AND r.role = 'actor' "
                      "RETURN d.id ORDER BY d.id", {"t": target_cid, "c": captor_cid}):
            if not deed_id or did == deed_id:
                found.append(("defied_summons", did))
    except Exception as exc:
        print(f"[dungeon] defied summons unread: {exc}")
    if not deed_id:
        try:
            defied = (_we()._load_state(conn).get("kings_peace_defied") or {})
            if defied:
                today_i = today_ord(conn)
                dt = [t for t in _titles_of(conn, target_cid) if int(defied.get(t) or 0) >= today_i]
                cap_top = _captor_top(conn, captor_cid) if dt else ""
                if cap_top and any(t != cap_top and t in _we().WarContext(conn, today_i).members(cap_top) for t in dt):
                    found.append(("treason", ""))
        except Exception as exc:
            print(f"[dungeon] kings_peace_defied arrest check skipped: {exc}")
    if not found:
        return False, "tyranny", ""
    found.sort(key=lambda f: (f[0] != "treason", f[0], f[1]))
    return True, found[0][0], found[0][1]


def can_arrest(conn, captor_cid, target_cid, *, deed_id="", locations=None):
    """May `captor_cid` have `target_cid` seized where they stand? Pure read.
    {"ok": False, "reason"} or {"ok": True, "captor_top", "lawful", "cause",
    "deed_id", "warning"}. Arrest on bare suspicion is allowed (it is
    tyranny and the court will feel it); a soul who is not in the captor's
    own hall is out of reach - a distant plotter is charged at the court
    (deeds.press -> shire summons) and `court_only` says so."""
    pid = player_id(conn)
    if not captor_cid or not target_cid or captor_cid == target_cid:
        return {"ok": False, "reason": "no one to seize"}
    top = _captor_top(conn, captor_cid)
    if not top:
        return {"ok": False, "reason": "you hold no dungeon"}
    try:
        from db import regency
        if regency.under_regency(conn, captor_cid):
            return {"ok": False, "reason": "your regent rules in your name"}
    except Exception as exc:
        print(f"[dungeon] regency read skipped: {exc}")
    if not _alive(conn, target_cid):
        return {"ok": False, "reason": "he is dead"}
    if edge_of(conn, target_cid):
        return {"ok": False, "reason": "already held"}
    if captor_cid != pid and target_cid == pid:
        return {"ok": False, "reason": "player_uses_shire_summons"}
    if _top_tier(conn, target_cid) > _top_tier(conn, captor_cid):
        return {"ok": False, "reason": "he is beyond your authority"}
    # SPEED OF WORD: no riding a noble across the county into a cell. He must
    # stand in a hall of the captor's own (a title's county fort).
    away = set()
    if captor_cid == pid:
        try:
            from db import noble_travel
            away = set(noble_travel.away_cids(conn) or ())
        except Exception:
            pass
    own = {f for f in (_we()._county_fort(conn, t)
                       for t in _titles_of(conn, captor_cid) + [top]) if f}
    here = _fort_of_here(conn, captor_cid, locations)
    target_fort = _fort_of_here(conn, target_cid, locations)
    if (captor_cid in away or not here or here not in own
            or target_fort != here):
        return {"ok": False, "reason": "beyond your reach", "court_only": True}
    if captor_cid == pid:
        # THE DOOR LAW, for every route (chip, deeds sheet, POST): the lord
        # cannot have a soul seized through a barred door, nor from a room he
        # is himself shut in.
        try:
            from db import door_locks
            c_room = (locations or {}).get(captor_cid) or _loc_of(conn, captor_cid)
            t_room = (locations or {}).get(target_cid) or _loc_of(conn, target_cid)
            now_m = _now_min(conn)
            if (c_room and t_room and c_room != t_room
                    and (door_locks.shut_in(conn, captor_cid, c_room, now_m,
                                            locations)
                         or door_locks.sealed_against(conn, captor_cid, t_room,
                                                      now_m, locations))):
                return {"ok": False, "reason": "a barred door stands between you"}
        except Exception as exc:
            print(f"[dungeon] door check skipped: {exc}")
    lawful, cause, did = _lawful_arrest_cause(conn, captor_cid, target_cid,
                                              deed_id)
    return {"ok": True, "captor_top": top, "lawful": lawful, "cause": cause,
            "deed_id": did,
            "warning": "" if lawful else "You hold no proof of a crime; "
                                         "the court will see tyranny."}


def _vacate_council(conn, captor_cid, cid):
    """He sat on the captor's own council: running home errands end, the seat
    is vacated (council_engine.leave_court, BEFORE the edge exists - a held
    man keeps council_of by its own rule)."""
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.council_of, '')",
               {"c": cid})
    if not row or row[0] != captor_cid:
        return
    from db import finance_engine, officer_missions as om
    st = finance_engine._load_state(conn)
    changed = False
    for m in om._missions(st):
        if (m.get("officer_cid") == cid and m.get("state") in om.ACTIVE
                and not om.is_travel(m)):
            m["state"], m["result"] = "cancelled", "imprisoned"
            changed = True
    if changed:
        finance_engine._save_state(conn, st)
    from db import council_engine
    council_engine.leave_court(conn, cid)


def arrest(conn, captor_cid, target_cid, *, deed_id="", day=None, minute=None,
           locations=None):
    """Seize `target_cid`, who stands in the captor's hall, into the cells.
    Never inside a transaction (capture writes the state blob). Titles stay
    his (HOLDS_TITLE is never touched). capture() ends or exposes his plot.
    A parley in progress is the CALLER's to leave (main withdraws him)."""
    gate = can_arrest(conn, captor_cid, target_cid, deed_id=deed_id,
                      locations=locations)
    if not gate.get("ok"):
        return gate
    day_i = int(day if day is not None else today_ord(conn))
    min_i = int(minute if minute is not None else _now_min(conn))
    locs = locations if isinstance(locations, dict) and locations else _live_locations()
    t_room = (locs or {}).get(target_cid) or _loc_of(conn, target_cid) or ""   # where he stood, before capture moves him
    _vacate_council(conn, captor_cid, target_cid)
    if not capture(conn, target_cid, gate["captor_top"], day_i, gate["cause"]):
        return {"ok": False, "reason": "capture failed"}
    st = load_state(conn)
    rec = st["p"].get(target_cid)
    if rec is not None:
        rec["deed_id"], rec["lawful"] = gate["deed_id"], bool(gate["lawful"])
    lawful = bool(gate["lawful"])
    _bump(conn, target_cid, captor_cid, "OPINION_OF",
          ARREST_LAWFUL_OPINION if lawful else ARREST_TYRANNY_OPINION)
    _bump(conn, target_cid, captor_cid, "TRUST_OF",
          ARREST_LAWFUL_TRUST if lawful else ARREST_TYRANNY_TRUST)
    try:
        from db import war_field
        war_field._npc_memory(conn, target_cid, captor_cid,
                              f"mem_arrest_{target_cid}_{day_i}",
                              f"{_name(conn, captor_cid)} had me seized and "
                              f"taken to the cells.")
    except Exception as exc:
        print(f"[dungeon] arrest memory skipped: {exc}")
    if not lawful:
        unjust_did = ""
        try:      # cases C6c: seizing a man without cause is remembered (a deed; its reaction is neutral)
            from db import summons
            unjust_did = summons.on_unjust_arrest(conn, captor_cid, target_cid, gate["deed_id"] or "", min_i, locs,
                                                  room=t_room) or ""
        except Exception as exc:
            print(f"[dungeon] unjust_arrest not recorded: {exc}")
        kin_cids = [k for k in sorted(_kin_ids(conn, target_cid)) if k != captor_cid]
        for k in kin_cids:
            _bump(conn, k, captor_cid, "OPINION_OF", ARREST_TYRANNY_KIN_OPINION)
            _bump(conn, k, captor_cid, "TRUST_OF", ARREST_TYRANNY_KIN_TRUST)
        court = {r[0] for r in _rows(
            conn, "MATCH (c:Character) WHERE c.council_of = $l "
                  "AND NOT coalesce(c.is_dead, false) RETURN c.id ORDER BY c.id",
            {"l": captor_cid})}
        try:
            from db import feudal_dues
            court |= {v[2] for v in feudal_dues._direct_vassal_titles(
                conn, captor_cid) if v[2]}
        except Exception as exc:
            print(f"[dungeon] vassals of {captor_cid} unread: {exc}")
        court_cids = sorted(court - {captor_cid, target_cid})
        for v in court_cids:
            _bump(conn, v, captor_cid, "OPINION_OF", ARREST_TYRANNY_COURT_OPINION)
            _bump(conn, v, captor_cid, "TRUST_OF", ARREST_TYRANNY_COURT_TRUST)
            _bump(conn, v, captor_cid, "FEAR_OF", ARREST_TYRANNY_COURT_FEAR)
        if rec is not None:
            rec["tyranny"] = {
                "captor": captor_cid,
                "unjust_deed": unjust_did or "",
                "kin": kin_cids,
                "court": court_cids,
            }
    if rec is not None:
        save_state(conn, st)
    return {"ok": True, "cid": target_cid, "name": _name(conn, target_cid),
            "cause": gate["cause"], "lawful": lawful, "deed_id": gate["deed_id"],
            "room": (load_state(conn)["p"].get(target_cid) or {}).get("room", ""),
            "minute": min_i}


def npc_ruler_counterplay(conn, ruler_cid, deed_id, *, day=None, minute=None, exclude=()):
    """An off-screen NPC ruler who has learned a plot deed deals with its
    exposed doers by a keyed rule (parity with the player's chips): press a
    charge at the court, or - the ruthless, or when the plot is ripe or means
    murder, and the plotter stands in his hall - seize him; a mild lord
    against a minor supporter only confronts. `exclude`: souls already dealt with (one answer each when several
    deeds of one plot are put in turn). A court plot's strike deed (poison, embezzlement) is answered as that
    crime. Returns {"acted": [...]}."""
    from db import deeds, plots
    out = {"acted": []}
    pid_pl = player_id(conn)
    if (not ruler_cid or ruler_cid == pid_pl or not _alive(conn, ruler_cid)
            or not _titles_of(conn, ruler_cid)):
        return out
    deed = deeds.get(conn, deed_id)
    is_plot_deed = bool(deed) and (deed.get("kind") or "") in plots.PLOT_DEED_KINDS
    if not deed or not (is_plot_deed or (
            (deed.get("kind") or "") in ("poison", "embezzlement")
            and ((plots.get_plot(conn, deed.get("ref_id") or "") or {}).get("detail_obj") or {}).get("c4_plot"))):
        return out
    via, bel = _knows_belief(conn, ruler_cid, deed_id)
    if not via or bel == "disbelieved":
        return out
    doers = [c for c in plots.exposed_doers_of_deed(conn, deed)
             if c and c != ruler_cid and c not in exclude and _alive(conn, c) and not edge_of(conn, c)]
    vals = _values(conn, ruler_cid)
    plot = plots.get_plot(conn, deed.get("ref_id") or "")
    day_i = int(day if day is not None else today_ord(conn))
    min_i = int(minute if minute is not None else day_i * 1440 + 600)
    urgent = bool(plot and (plot.get("state") == "ripe" or (plot.get("kind") == "kill" and (plot.get("detail_obj") or {}).get("c4_plot"))
                            or plot.get("aim") in ("murder", "kill", "poison_plot")))
    ruthless = (vals.get("vengefulness", 0) - vals.get("honour", 0)) >= 15
    for plotter in doers:
        if plotter == pid_pl:
            case = deeds.press(conn, ruler_cid, deed_id, minute=min_i,
                               against=plotter)
            if case:
                out["acted"].append({"cid": plotter, "action": "press",
                                     "case_id": case})
            continue
        reach = can_arrest(conn, ruler_cid, plotter, deed_id=deed_id)
        if (urgent or ruthless) and reach.get("ok"):
            ar = arrest(conn, ruler_cid, plotter, deed_id=deed_id, day=day_i,
                        minute=min_i)
            if ar.get("ok"):
                out["acted"].append({"cid": plotter, "action": "arrest",
                                     "cause": ar["cause"]})
                continue
        if vals.get("honour", 0) >= 0 or not reach.get("ok"):
            case = deeds.press(conn, ruler_cid, deed_id, minute=min_i,
                               against=plotter)
            if case:
                out["acted"].append({"cid": plotter, "action": "press",
                                     "case_id": case})
                continue
        if not is_plot_deed:
            continue   # a crime done is not a plot to confess or deny
        # the plotter's own answer, off-screen: owns it, or denies (-10 secrecy)
        verdict = "admit" if h01(f"npc_conf|{deed_id}|{plotter}") < 0.5 else "deny"
        plots.on_plot_deed_confronted(conn, deed_id, ruler_cid, plotter,
                                      verdict, minute=min_i)
        out["acted"].append({"cid": plotter, "action": "confront",
                             "verdict": verdict})
    return out


def view(conn, pid=None):
    """GET /api/dungeon: the lord's prisoners (card data, cell, worth, kin,
    every fate with available + why_not), the escapes with their Search chip,
    the tidings."""
    from db import diplomacy as dp
    pid = pid or player_id(conn)
    _ctx_reset()
    _p, tops = player_tops(conn)
    st = load_state(conn)
    day = today_ord(conn)
    out = []
    ids = sorted(tops)
    rows = _rows(conn, "MATCH (c:Character)-[p:PRISONER_OF]->(t:TitleNode) "
                       "WHERE t.id IN $ids AND NOT coalesce(c.is_dead, false) "
                       "RETURN c.id, c.name, t.id, coalesce(p.war_id, ''), "
                       "coalesce(p.since_day, 0), coalesce(p.ransom, 0) "
                       "ORDER BY c.id", {"ids": ids}) if ids else []
    from db import death_engine as _de
    _rank_of = {v: k for k, v in _de.TIER_ORDER.items()}
    live = _live_locations() or {}
    for cid, name, top, wid, since, ransom in rows:
        rec = st["p"].get(cid) or {}
        kin = [{"cid": k, "name": dp.label_of(conn, pid, k)}
               for k in sorted(_kin_ids(conn, cid)) if _alive(conn, k)][:8]
        inst = ransom_in_flight(conn, rec)
        room_name = ""
        if rec.get("room"):
            r = _one(conn, "MATCH (l:LocationNode {id: $l}) RETURN l.name",
                     {"l": rec["room"]})
            room_name = (r[0] if r else "") or ""
        live_room = str(live.get(cid) or rec.get("room") or "")
        lr = _one(conn, "MATCH (l:LocationNode {id: $l}) RETURN l.name", {"l": live_room}) if (live_room and live_room != (rec.get("room") or "")) else None
        live_room_name = (lr[0] if lr else "") or room_name
        out.append({
            "cid": cid, "name": dp.label_of(conn, pid, cid) or name,
            "captor_top": top, "war_id": wid, "since_day": int(since),
            "days_held": max(0, day - int(since)), "worth": int(ransom),
            "worth_line": _lsd(ransom), "place": rec.get("place") or "seat",
            "room": rec.get("room") or "", "room_name": room_name,
            "live_room": live_room, "live_room_name": live_room_name,
            "guarded": bool(rec.get("place") == "house" and rec.get("guarded")),
            "guard_upkeep_d": GUARD_UPKEEP_D,
            "cause": rec.get("cause") or "", "kin": kin,
            # His rank word for the Prisoners window (Count, Duke...; '' unlanded).
            "rank": _rank_of.get(_top_tier(conn, cid), ""),
            # She or he, for the window's words (a captive may be a woman).
            "fem": _pro(conn, cid)[0] == "she",
            "ransom": ({"inst_id": inst["id"], "state": inst["state"],
                        "arrive_day": int(inst.get("arrive_day") or 0)}
                       if inst else None),
            "fates": fate_options(conn, pid, cid, day),
        })
    escapes = []
    for eid in sorted(st["esc"]):
        e = st["esc"][eid]
        if e.get("captor") != pid:
            continue
        escapes.append({
            "esc_id": eid, "cid": e["cid"],
            "name": dp.label_of(conn, pid, e["cid"]), "day": int(e.get("day") or 0),
            "fem": _pro(conn, e["cid"])[0] == "she",
            "alarmed": bool(e.get("alarmed")),
            "search": {"available": bool(e.get("alarmed")) and not e.get("searched")
                       and e.get("found") is None,
                       "why_not": ("" if e.get("alarmed") and not e.get("searched")
                                   else ("the search has been made"
                                         if e.get("searched")
                                         else "no alarm has been raised"))},
            "found": e.get("found"),
            "home": bool(e.get("done")) and e.get("found") is not True,
        })
    return {"ok": True, "prisoners": out, "escapes": escapes,
            "capacity": capacity_of(conn, _player_seat_fort(conn, pid), captor=pid or "", day_ord=day),
            "tidings": [{"day": t[0], "line": t[1], "esc_id": t[2]}
                        for t in st.get("tidings") or []]}


def act(conn, body):
    """POST /api/dungeon/act: {cid, fate, arg} - a fate, or `search`
    (cid = the escape id), or `council` (queue the proposal, arg = the fate)."""
    pid = player_id(conn)
    fate, arg = _unpack_fate_arg((body.get("fate") or "").strip(), body.get("arg"))
    cid = body.get("cid") or ""
    if fate == "search":
        st = load_state(conn)
        eid = cid if cid in st["esc"] else next(
            (k for k, e in sorted(st["esc"].items())
             if e.get("cid") == cid and not e.get("searched")), "")
        if not eid or st["esc"][eid].get("captor") != pid:
            return {"ok": False, "reason": "no such escape", "lines": []}
        return search(conn, eid)
    if fate == "council":
        return queue_council(conn, pid, cid, str(arg or ""), body.get("arg2"))
    if fate == "house":
        fate = "house_arrest"
    return apply_fate(conn, pid, cid, fate, arg)


def queue_council(conn, pid, cid, fate, arg=None):
    """'Put it to the council': ONE proposal per title, the structured spec
    {kind: prisoner_fate, args: {cid, fate, arg, name}} (D5)."""
    fate, arg = _unpack_fate_arg(fate, arg)
    if fate not in FATES or fate in ("cell", "house_arrest"):
        return {"ok": False, "reason": "no such fate", "lines": []}
    why = _why(fate_options(conn, pid, cid), fate)
    if why:
        return {"ok": False, "reason": why, "lines": []}
    # The matters agenda (db/matters.py) is the one store; a prisoner's matter
    # id is prisoner:<cid>, and a changed mind replaces his earlier entry. It is
    # filed under THE council title (matters.council_title_id), the one every
    # writer and reader of the agenda resolves through.
    from db import matters
    title = matters.council_title_id(conn, pid)
    if not title:
        return {"ok": False, "reason": "you hold no seat for a council", "lines": []}
    args = {"cid": cid, "fate": fate, "arg": arg or "", "name": _name(conn, cid)}
    r = matters.table(conn, title, matters.matter_id_for("prisoner_fate", args),
                      "prisoner_fate", args, replace=True)
    if not r.get("ok"):
        return {"ok": False, "reason": r.get("reason") or "it cannot be tabled",
                "lines": []}
    return {"ok": True, "queued": True, "proposal": r["item"],
            "lines": ["The matter is set down for the council's next sitting."]}


def council_settle(conn, pid, args, by="carried"):
    """finance_sweep.apply_decision's prisoner_fate kind: re-check (apply_fate
    re-checks PRISONER_OF and that he lives) and carry it out."""
    return apply_fate(conn, pid, args.get("cid") or "", args.get("fate") or "",
                      args.get("arg") or None, by=by)


def table_facts(conn, args):
    """The fixed fact line the whole council knows about a prisoner motion:
    who he is, why he is held, his kin, and the fate's faith gate. Fact, not
    directive (council_division.table_facts)."""
    cid = args.get("cid") or ""
    if not cid:
        return ""
    st = load_state(conn)
    rec = st["p"].get(cid) or {}
    name = _name(conn, cid)
    from db import death_engine as de
    tier = _top_tier(conn, cid)
    tiers = {v: k for k, v in de.TIER_ORDER.items()}
    rank = tiers.get(tier, "")
    held_why = {"war": "taken in war", "escape": "taken again after an escape"}\
        .get(rec.get("cause") or "", "held at the lord's pleasure")
    kin = [_name(conn, k) for k in sorted(_kin_ids(conn, cid)) if _alive(conn, k)][:3]
    parts = [f"{name}{', a ' + rank if rank else ''}, {held_why} these "
             f"{max(0, today_ord(conn) - int(rec.get('since') or today_ord(conn)))} days."]
    if kin:
        parts.append("Kin: " + ", ".join(kin) + ".")
    if args.get("fate") == "sacrifice":
        parts.append("The lord's faith permits such offerings."
                     if _doctrine(conn, player_id(conn), "human_sacrifice", False)
                     else "The lord's faith forbids such offerings.")
    if args.get("fate") == "concubine":
        parts.append("The lord's faith keeps concubines."
                     if int(_doctrine(conn, player_id(conn), "concubine_cap", 0) or 0)
                     else "The lord's faith keeps no concubines.")
    return "The prisoner, laid on the table: " + " ".join(parts)


# -------------------------------------------------- compat (war_api names)

def player_prisoner_rows(conn):
    """war_engine.prisoners_of_player's rows (the HUD and the Military book
    chips): the living held by the lord, with the ransom line."""
    v = view(conn)
    return [{"cid": p["cid"], "name": p["name"], "captor": p["captor_top"],
             "war_id": p["war_id"],
             "line": f"{p['name']} is held under your roof; the ransom stands "
                     f"at {p['worth_line']}."} for p in v["prisoners"]]
