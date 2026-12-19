"""Trip planning HTTP API — the solar's map table (travel epic M1).

Plan a real journey: mode, companions, guards, provisions, and a day-by-day
itinerary with overnight stops. Confirm registers a v2 party journey on the
shared road system (tick-advanced, visible on the map).

Wire-up (main.py, after player_api.configure):
    import travel_api
    travel_api.configure(conn, route_engine,
                         set_room=character_locations.__setitem__,
                         enrich=<placeholder promotion fn or None>)
    app.include_router(travel_api.router)
"""
import contextlib
import datetime
import json
import threading
import zlib
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from db import finance_model
from db import lodging
from db import passage
from db import purse
from db import sites
from db import tolls
from db import travel_model
from db.travel_model import (
    ROUTE_MODE,
    caps_for,
    plan_token,
    provisions_cap,
    provisions_cost,
    provisions_needed,
    realm_stance,
    season_key,
    title_tier,
)

router = APIRouter()

_conn = None
_engine = None
_set_room = None
_enrich = None


def configure(conn, route_engine, set_room=None, enrich=None):
    global _conn, _engine, _set_room, _enrich
    _conn = conn
    _engine = route_engine
    _set_room = set_room
    _enrich = enrich
    lodging.configure(conn)     # the inn ledger's default connection (db/lodging.py)
    ensure_map_tables(conn)
    try:
        conn.execute("ALTER TABLE GameState ADD pending_trip STRING DEFAULT ''")
        print("Added GameState.pending_trip column.")
    except Exception:
        pass


# ---------------------------------------------------------------------------
# The map table itself — backfill for castles emitted before the travel epic.
# ---------------------------------------------------------------------------

def ensure_map_tables(conn):
    """Every existing solar gets a Map Table (new castles emit their own)."""
    import json as _json
    import uuid

    try:
        res = conn.execute(
            "MATCH (r:LocationNode) WHERE r.type = 'Room' RETURN r.id, r.name, "
            "r.local_x, r.local_y, r.z_level, r.blob, r.x, r.y, r.elevation")
        solars = []
        while res.has_next():
            rid, name, lx, ly, z, blob_s, x, y, elev = res.get_next()
            try:
                blob = _json.loads(blob_s) if blob_s else {}
            except (TypeError, ValueError):
                blob = {}
            if blob.get("room_role") == "solar" or blob.get("plan_key") == "solar":
                solars.append((rid, lx, ly, z, x, y, elev))
        added = 0
        for rid, lx, ly, z, x, y, elev in solars:
            has = conn.execute(
                "MATCH (r:LocationNode {id: $rid})-[:CONTAINS]->(a:LocationNode) "
                "RETURN a.name", {"rid": rid})
            found = False
            while has.has_next():
                if has.get_next()[0] == "Map Table":
                    found = True
            if found:
                continue
            aid = f"loc_{uuid.uuid4()}"
            conn.execute(
                "CREATE (a:LocationNode {id: $id, name: 'Map Table', type: 'AssetPoint', "
                "x: $x, y: $y, elevation: $elev, local_x: $lx, local_y: $ly, "
                "width: 0.0, height: 0.0, z_level: $z, polygon: '[]', "
                "blob: '{\"yaw\": 0.0}', footprint: '', visual_buildings: '', visual_roads: ''})",
                {"id": aid, "x": x or 0.0, "y": y or 0.0, "elev": elev or 0.0,
                 "lx": lx or 0.0, "ly": ly or 0.0, "z": z or 0})
            conn.execute(
                "MATCH (r:LocationNode {id: $rid}), (a:LocationNode {id: $aid}) "
                "CREATE (r)-[:CONTAINS]->(a)", {"rid": rid, "aid": aid})
            added += 1
        if added:
            print(f"[travel] map tables added to {added} solar(s)")
    except Exception as e:
        print(f"[travel] map-table backfill skipped: {e}")


# ---------------------------------------------------------------------------
# Shared lookups (player_api owns the player/chain helpers; reuse them)
# ---------------------------------------------------------------------------

def _pa():
    import player_api
    return player_api


def _fort_of_chain(chain):
    for link in chain:
        if link["type"] == "Fortification":
            return link
    return None


def _source_of_chain(chain):
    fort = _fort_of_chain(chain)
    if fort is not None:
        return fort["id"]
    for link in chain:
        if link["type"] in ("Structure", "Settlement", "Village", "County", "Fortification"):
            return link["id"]
    return chain[0]["id"] if chain else None


def _is_hidden_id(loc_id, hidden) -> bool:
    if not hidden or not loc_id:
        return False
    s = str(loc_id)
    if s in hidden:
        return True
    if s.endswith("_scene") and s[:-len("_scene")] in hidden:
        return True
    if s.endswith("_wild") and s[:-len("_wild")] in hidden:
        return True
    return False


def _alt_touches_hidden(alt, hidden) -> bool:
    if not hidden or not isinstance(alt, dict):
        return False
    aid = str(alt.get("id") or "")
    _, sep, rest = aid.partition(":")
    return (_is_hidden_id(alt.get("poi_id"), hidden)
            or _is_hidden_id(rest if sep else aid, hidden))


def _visible_chain(chain, hidden):
    """Drop any hidden node in a leaf-first containment chain (and any room or
    child link standing inside it), leaving the visible parent chain."""
    if not hidden or not chain:
        return chain
    cut = -1
    for idx, link in enumerate(chain):
        if _is_hidden_id(link.get("id"), hidden):
            cut = idx
    return chain[cut + 1:] if cut >= 0 else chain


def _journey_touches_hidden(j, hidden) -> bool:
    if not hidden or not j:
        return False
    if (_is_hidden_id(j.get("to"), hidden)
            or _is_hidden_id(j.get("from"), hidden)
            or _is_hidden_id(j.get("via"), hidden)):
        return True
    for l in (j.get("itinerary") or []):
        st = l.get("stop") or {}
        if _is_hidden_id(st.get("poi_id"), hidden):
            return True
        for pair in (l.get("edges") or []):
            if any(_is_hidden_id(nid, hidden) for nid in (pair or ())):
                return True
    for t in (j.get("tolls") or []):
        if _is_hidden_id((t or {}).get("id"), hidden):
            return True
    return False


@contextlib.contextmanager
def _engine_hidden_scope(hidden):
    wh = getattr(_engine, "with_hidden", None)
    if wh is not None:
        with wh(hidden) as eff:
            yield eff
    elif not hidden or _conn is None:
        yield frozenset()
    else:
        eff = set(hidden)
        frontier = sorted(eff)
        for _ in range(4):
            if not frontier:
                break
            try:
                res = _conn.execute(
                    "MATCH (p:LocationNode)-[:CONTAINS]->(c:LocationNode) "
                    "WHERE p.id IN $ids AND coalesce(c.type, '') <> 'AssetPoint' "  # (C2-1)
                    "RETURN c.id ORDER BY c.id",
                    {"ids": frontier})
                nxt = []
                while res.has_next():
                    cid = str(res.get_next()[0])
                    if cid not in eff:
                        eff.add(cid)
                        nxt.append(cid)
                frontier = nxt
            except Exception:
                break
        yield frozenset(eff)


def _fort_tree_ids(fort_id):
    """The fort node + its structures + their rooms (roster scope)."""
    from db.roster import fort_tree_ids
    return fort_tree_ids(_conn, fort_id)


def _fort_roster(fort_id):
    """Everyone housed under the fort's roof: [(id, name, roles, is_placeholder)].
    One shared walk (db/roster.py) — and the dead no longer muster."""
    from db.roster import fort_roster
    # a servant on her HALF-DAY is anchored here but is down at her kin's (db/outings.py): the
    # muster does not offer her
    try:
        from db import outings
        gone = outings.away_now_cids(_conn, fort_id)
    except Exception:
        gone = set()
    return [(r["id"], r["name"], r["roles"], r["is_placeholder"])
            for r in fort_roster(_conn, fort_id, deep=True) if r["id"] not in gone]


def _travelling_party(pid):
    from db.schedule_model import _journey_of
    return _journey_of(_conn, pid)


def _guards_of(roster):
    return [r for r in roster
            if any(str(role).lower() in ("guard", "guard sergeant", "gate guard",
                                         "captain of the guard")
                   for role in (r[2] or []))]


def _family_of(pid):
    res = _conn.execute(
        "MATCH (p:Character {id: $pid})-[:MARRIED_TO|IS_PARENT_OF|IS_CHILD_OF]-(k:Character) "
        "RETURN DISTINCT k.id, k.name, k.roles, k.is_placeholder", {"pid": pid})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


# Blood and marriage wear the "Kin" chip; a concubine, a betrothed or a
# patron is a household tie (player_api._family_of files them all as family)
# but not kin, and shows by her own relation instead.
_KIN_RELATIONS = ("Spouse", "Parent", "Child", "Sibling")
_RELATION_ORDER = ("Spouse", "Concubine", "Betrothed", "Child", "Parent",
                   "Sibling", "Patron")


def _seat_companions(pa, pid, roster):
    """Who may ride out with you from your own seat — the People-I-Know rule,
    not the whole roof.

    It used to be the fort's whole non-guard roster plus _family_of's three
    blood edges wherever the kin stood: a parent living in another county was
    offered to ride from this keep, every servant the lord had never laid eyes
    on was listed under her TRUE name, and the concubine — not a blood edge —
    fell to the tail of ~50 rows, past the 40 the panel draws.

    Now: only souls under this roof (the roster is the presence test); your
    family by player_api._family_of (the one family map: spouse, concubine,
    betrothed, patron, parents, children, siblings) first, then lovers, then
    everyone else you HAVE MET — the Known panel's own membership — closest
    tier first. A met soul whose name you never learned is shown by her
    descriptor (perceived_npc), never her name. The unmet are not offered."""
    from db.masked_presence import station_role as _sr
    from db.name_knowledge import named_set, perceived_npc
    from db import familiarity as _fam

    present = {}
    for r in roster:
        if r[0] == pid:
            continue
        roles = [str(x) for x in (r[2] or [])]
        if any(x.lower() in ("guard", "guard sergeant", "gate guard",
                             "captain of the guard", "household knight") for x in roles):
            continue
        present[r[0]] = (r[1], roles, bool(r[3]))
    if not present:
        return []
    try:
        from db.sleep_assign import _infants_among
        for _ib in _infants_among(_conn, list(present)):
            present.pop(_ib, None)
    except Exception:
        pass
    if not present:
        return []

    fam = pa._family_of(pid)
    fam_ids = pa._family_ids(fam)
    relation = {}
    for label in _RELATION_ORDER:
        for cid, _n in fam.get(label, []):
            relation.setdefault(cid, label)
    try:
        lovers = {row[0] for row in pa._rows(
            "MATCH (a:Character {id: $id})-[:IS_LOVER]-(b:Character) "
            "RETURN DISTINCT b.id", {"id": pid})}
    except Exception:
        lovers = set()  # table appears with its engine's ensure_schema
    met = {row[0] for row in pa._rows(
        "MATCH (a:Character {id: $id})-[:HAS_MET]-(b:Character) "
        "RETURN DISTINCT b.id", {"id": pid})}
    named = named_set(_conn, pid)  # None = fail-open (pre-feature world)
    try:
        tiers = _fam.tiers_for(_conn, pid, list(present), fam_ids=fam_ids)
    except Exception:
        tiers = {}

    from db import lieges as _lieges
    _ttiers = _lieges.top_tiers_of(_conn, list(present))
    ranked = []
    for idx, (cid, (name, roles, ph)) in enumerate(present.items()):
        rel = relation.get(cid)
        if rel:
            bucket = (0, _RELATION_ORDER.index(rel))
        elif cid in lovers:
            bucket = (1, 0)
        elif cid in met:
            bucket = (2, -tiers.get(cid, 0))
        else:
            continue  # never met — not yours to name, nor to bid along
        known = (cid in fam_ids or named is None or cid in named)
        shown = perceived_npc(_conn, pid, cid, name, roles=roles,
                              known=known, fam_ids=fam_ids)["name"]
        ranked.append((bucket, idx, {
            "id": cid, "name": shown,
            "role": rel or _sr(roles, "Courtier", title_tier=_ttiers.get(cid)),
            "kin": rel in _KIN_RELATIONS,
            "is_placeholder": ph,
        }))
    ranked.sort(key=lambda t: (t[0], t[1]))
    return [t[2] for t in ranked]


def _load_pending():
    """The trip that stands planned but unridden ({row, trip_id, depart_at,
    muster, reminded, gold_cost}) or None."""
    try:
        res = _conn.execute("MATCH (g:GameState) RETURN g.pending_trip")
        raw = res.get_next()[0] if res.has_next() else None
        return json.loads(raw) if raw else None
    except Exception:
        return None


def _save_pending(p):
    _conn.execute("MATCH (g:GameState) SET g.pending_trip = $t",
                  {"t": json.dumps(p) if p else ""})


def _abs_now():
    """Absolute game minutes (day ordinal × 1440 + clock)."""
    pa = _pa()
    g_date, g_time, _d, _t = pa._game_clock()
    import datetime as _dt
    return (g_date or _dt.date(1066, 1, 1)).toordinal() * 1440 + (g_time or 0)


def _muster_point(chain, source_id):
    """Where the party assembles. At a fort: the castle COURTYARD room (the
    plan writes room_role 'courtyard' into room blobs); no courtyard → the
    fort node itself. Anywhere else: the source settlement/village node —
    you stand outdoors to ride. {"node", "name", "kind": "room"|"node"}."""
    fort = _fort_of_chain(chain)
    if fort:
        try:
            res = _conn.execute(
                "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(s:LocationNode)"
                "-[:CONTAINS]->(r:LocationNode) "
                "WHERE s.type = 'Structure' AND r.type = 'Room' "
                "RETURN r.id, r.name, r.blob", {"fid": fort["id"]})
            # castle grammar: many courts/stairs — a multi-ward plan has an
            # inner court, an outer court, a kitchen court. The party musters
            # in the GATE court, which the plan marks with plan_key
            # 'courtyard'; a room that is merely roled courtyard is the
            # fallback, and ties break on the lowest id so the muster point
            # does not wander between worlds or restarts.
            planned, roled = [], []
            while res.has_next():
                rid, rname, blob = res.get_next()
                try:
                    b = json.loads(blob or "{}")
                except (TypeError, ValueError):
                    b = {}
                if not isinstance(b, dict):
                    b = {}
                if b.get("plan_key") == "courtyard":
                    planned.append((rid, rname))
                elif b.get("room_role") == "courtyard":
                    roled.append((rid, rname))
            for bucket in (planned, roled):
                if bucket:
                    bucket.sort()
                    rid, rname = bucket[0]
                    return {"node": rid, "name": rname or "the courtyard",
                            "kind": "room"}
        except Exception:
            pass
        return {"node": fort["id"], "name": fort.get("name") or "the gates",
                "kind": "node"}
    pa = _pa()
    n = pa._node(source_id)
    return {"node": source_id, "name": (n[1] if n else "the open air"),
            "kind": "node"}


def _last_trip():
    """The player's most recent completed party trip ({trip_id, from, to,
    mode, companions, guards}) or None — written on arrival by
    tick_engine._player_arrival."""
    try:
        res = _conn.execute("MATCH (g:GameState) RETURN g.last_trip")
        raw = res.get_next()[0] if res.has_next() else None
        return json.loads(raw) if raw else None
    except (TypeError, ValueError):
        return None
    except Exception:
        return None  # pre-column saves: no trip to remember


def _tree_ids(root_id):
    """root + children + grandchildren — _fort_tree_ids without the type
    filter, so a settlement or village scopes the same way a fort does."""
    ids = {root_id}
    # (C2-1) A town holds hundreds of AssetPoint benches/stalls: they are no
    # place anyone stands, and the old per-child second query was an N+1 over
    # every one. Two root-anchored reads, AssetPoints skipped at both levels.
    for q in ("MATCH (n:LocationNode {id: $id})-[:CONTAINS]->(c:LocationNode) "
              "WHERE coalesce(c.type, '') <> 'AssetPoint' RETURN c.id ORDER BY c.id",
              "MATCH (n:LocationNode {id: $id})-[:CONTAINS]->(c:LocationNode)"
              "-[:CONTAINS]->(g:LocationNode) "
              "WHERE coalesce(c.type, '') <> 'AssetPoint' "
              "AND coalesce(g.type, '') <> 'AssetPoint' RETURN g.id ORDER BY g.id"):
        res = _conn.execute(q, {"id": root_id})
        while res.has_next():
            ids.add(res.get_next()[0])
    return ids


def _seat_knights(pid, roster=None):
    """Household knights free in the hall (`duty == 'hall'`) on the player's
    retinue roster (Knights P3). Sworn knights have their own picker on the
    Travel Planner modal and do not consume `COMPANION_CAP`."""
    try:
        from db import knights as _kn_mod, lieges, skills, war_engine
        top = lieges.top_title(_conn, pid)
        if not top:
            return []
        away = war_engine.away_cids(_conn)
        present_ids = {r[0] for r in roster} if roster is not None else None
        out = []
        for k in _kn_mod.roster(_conn, top):
            if k.get("duty") != "hall" or k["cid"] in away:
                continue
            if present_ids is not None and k["cid"] not in present_ids:
                continue
            rlow = {str(r).strip().lower() for r in (k.get("roles") or []) if r}
            if "captain of the guard" in rlow:
                continue
            m_val = int(k.get("martial") or 0)
            out.append({
                "id": k["cid"],
                "cid": k["cid"],
                "name": k["name"],
                "role": "Household Knight",
                "duty": k["duty"],
                "band": war_engine.knight_martial_band(m_val),
                "band_label": skills.skill_word("martial", m_val),
                "is_noble": bool(k.get("is_noble")),
                "kin": False,
                "is_placeholder": False,
            })
        return out
    except Exception:
        return []


def _send_left_behind_home(row, pid):
    """The lord sets out from a town or village and some of the company that
    rode there with him is not in the party: each of them rides home alone
    (db/ride_home.send_home) instead of standing in that town for ever (her
    anchor travelled there with her; nothing ever sent her back). A soul whose
    home IS this town, one the law holds, one already on a road and the dead
    are left as they are (ride_home.can_send_home). Never from a castle: a
    house keeps its guests by its own rules. No notice to the lord (he chose
    it, and a far rider is nothing he sees); she remembers it. Returns the
    ids sent."""
    from db import ride_home
    from db.journey_runtime import _place_above, last_trip_company
    to_id, cids = last_trip_company(_conn)
    if not to_id or not cids:
        return []
    here = _place_above(_conn, row.get("from"))
    if not here or _place_above(_conn, to_id) != here:
        return []          # his last trip ended somewhere else
    r = _conn.execute("MATCH (l:LocationNode {id: $id}) RETURN l.type, l.name", {"id": here})
    h_type, h_name = r.get_next() if r.has_next() else (None, "")
    if h_type not in ("Settlement", "Village"):
        return []
    party = row.get("party") or {}
    riding = set(party.get("companions") or []) | set(party.get("knights") or [])         | set(party.get("guards") or [])
    sent = []
    for cid in sorted(c for c in cids if c and c != pid and c not in riding):
        a = _conn.execute(
            "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
            "RETURN l.id ORDER BY l.id", {"id": cid})
        anchor = a.get_next()[0] if a.has_next() else None
        if not anchor or _place_above(_conn, anchor) != here:
            continue       # she is not in this town any more
        # FX-A: an inn's key she carries goes back to the house before she rides home with it
        try:
            from db import key_deeds as _kd_home
            _kd_home.return_left_behind(_conn, [cid])
        except Exception as exc:
            print(f"[travel] {cid}'s inn key not returned: {exc}")
        res = ride_home.send_home(_conn, cid, why=f"left behind at {h_name}")
        if not res.get("ok"):
            # She stays (this town is her home, or the law holds her), and she
            # is no longer his company either way (review 2026-11-10: a
            # townswoman who had ridden with him kept "In the lord's company"
            # as her day for as long as his last trip stood).
            try:
                from db.journey_runtime import drop_from_last_trip
                drop_from_last_trip(_conn, [cid])
            except Exception as exc:
                print(f"[travel] {cid} not dropped from his company: {exc}")
            continue
        sent.append(cid)
        try:
            lord_for_home = bool(res.get("to")) and _place_above(_conn, row.get("to")) == res.get("to")
            _left_behind_memory(cid, pid, here, h_name, res.get("to") or "",
                                lord_for_home=lord_for_home)
        except Exception as exc:
            print(f"[travel] left-behind memory skipped for {cid}: {exc}")
    return sent


def _left_behind_memory(cid, pid, town_id, town_name, home_id, lord_for_home=False):
    """Her own memory of it, so she knows why she is home and he is not (the
    shape other systems write: one long_term MemoryNode, once per departure)."""
    import datetime as _dt
    g = _conn.execute("MATCH (g:GameState) RETURN g.current_date, g.current_time")
    g_date, g_time = g.get_next() if g.has_next() else (None, None)
    g_date = g_date or _dt.date(1066, 1, 1)
    g_time = 480 if g_time is None else int(g_time)
    mid = f"mem_left_{cid}_{g_date.toordinal()}_{g_time}"
    chk = _conn.execute("MATCH (m:MemoryNode {id: $id}) RETURN m.id", {"id": mid})
    if chk.has_next():
        return
    lord = _name_of_char(pid) or "My lord"
    home = ""
    if home_id:
        h = _conn.execute("MATCH (l:LocationNode {id: $id}) RETURN l.name", {"id": home_id})
        home = (h.get_next()[0] or "") if h.has_next() else ""
    if lord_for_home:
        # He too was bound for her home: he did not "ride on" anywhere.
        text = (f"{lord} left {town_name or 'the town'} for home without me, "
                f"and I made my own way back{(' to ' + home) if home else ''}.")
    else:
        text = (f"{lord} rode on from {town_name or 'the town'} without me, "
                f"and I took the road home{(' to ' + home) if home else ''} alone.")
    _conn.execute(
        "CREATE (m:MemoryNode {id: $id, subjective_summary: $s, memory_type: 'long_term', "
        "current_date: $d, current_time: $t, importance: 5, emotional_resonance: 4, "
        "moments: '', deed_id: ''})",
        {"id": mid, "s": text[:220], "d": g_date, "t": g_time})
    _conn.execute("MATCH (c:Character {id: $c}), (m:MemoryNode {id: $m}) "
                  "CREATE (c)-[:HAS_MEMORY]->(m)", {"c": cid, "m": mid})
    _conn.execute("MATCH (m:MemoryNode {id: $m}), (a:Character {id: $a}) "
                  "CREATE (m)-[:ABOUT_CHARACTER]->(a)", {"m": mid, "a": pid})
    _conn.execute("MATCH (m:MemoryNode {id: $m}), (l:LocationNode {id: $l}) "
                  "CREATE (m)-[:OCCURRED_AT]->(l)", {"m": mid, "l": town_id})


def _return_escort(pid, source_id):
    """The party who rode out with you and still stands at your side, PLUS
    any living walking company standing here now (`player_company_cids`) —
    {"companions": rows, "knights": rows, "guards": rows} shaped like _fort_roster's
    (id, name, roles, is_placeholder) tuples, split by the LAST TRIP's own
    lists (a guard stays a guard on the road home; walking company joins
    companions). None when nobody is here — wanderers and the dead simply
    drop out of the muster, so a stale record self-heals."""
    if not source_id:
        return None
    lt = _last_trip() or {}
    lt_ids = [c for c in (list(lt.get("companions") or [])
                          + list(lt.get("knights") or [])
                          + list(lt.get("guards") or []))
              if c and c != pid]
    walk_ids = set()
    try:
        from db import idle_engine as _ie_re
        walk_ids = {c for c in (_ie_re.player_company_cids(pid) or ())
                    if c and c != pid}
    except Exception as e:
        print(f"[travel] return escort: walkers unread ({e})")
    ids = list(dict.fromkeys(lt_ids + sorted(walk_ids)))
    if not ids:
        return None
    tree = set(_tree_ids(source_id))
    # Planning from INSIDE a building scoped this to that one building, and the
    # knights and guards waiting in the street outside dropped out of the party:
    # the whole town (or castle) he stands in is "with him".
    try:
        import move_engine as _me_re
        _root = _me_re.outdoor_of(source_id)
        if _root and _root != source_id:
            tree |= set(_tree_ids(_root))
        from db.generate_on_demand import castle_link as _cl_re
        _anchor = _root or source_id
        _lk = (_me_re.castle_link(_anchor)
               if getattr(_me_re, "_conn", None) is not None
               else _cl_re(_conn, _anchor))
        if isinstance(_lk, dict) and not _lk.get("estate"):
            for _k in ("fort_id", "town_id"):
                _partner = _lk.get(_k)
                if _partner and _partner not in tree:
                    tree |= set(_tree_ids(_partner))
    except Exception as e:
        print(f"[travel] return escort: place root unread ({e})")
    # WHO STILL STANDS WITH HIM is the LIVE map first. On the lord's own journey
    # a companion keeps her home edge at the keep and only her live position
    # moves (journey_runtime.company_keeps_home, Living Towns WP-B), so the
    # LOCATED_IN edge alone lost the whole party the moment they reached a town
    # and the ride home could not be planned with them. The durable edge still
    # counts where a house re-anchored them (another lord's castle).
    here = set()
    away = set()
    try:
        import tick_engine
        locs = tick_engine._get_locations() if tick_engine._get_locations else {}
        here = {c for c in ids if locs.get(c) in tree}
        from db.journey_runtime import travelling_cids
        if getattr(tick_engine, "_conn", None) is _conn:
            away = travelling_cids(tick_engine._load_journeys())
        else:
            jres = _conn.execute("MATCH (g:GameState) RETURN g.journeys")
            jraw = jres.get_next()[0] if jres.has_next() else None
            jlist = json.loads(jraw) if jraw else []
            away = travelling_cids(jlist if isinstance(jlist, list) else [])
    except Exception as e:
        print(f"[travel] return escort: live map unread ({e})")
    res = _conn.execute(
        "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
        "WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false "
        "RETURN c.id, c.name, c.roles, c.is_placeholder, l.id ORDER BY c.id",
        {"ids": ids})
    lt_set = set(lt_ids)
    guard_ids = set(lt.get("guards") or [])
    knight_ids = set(lt.get("knights") or [])
    companions, knights, guards = [], [], []
    seen = set()
    # (review 2026-11-10) one the town's law holds (gaol, stocks) does not
    # ride home with him: she is not his to muster until she is let go.
    try:
        from db.journey_runtime import company_at_liberty
        free = set(company_at_liberty(_conn, ids))
    except Exception as e:
        print(f"[travel] return escort: liberty unread ({e})")
        free = set(ids)
    while res.has_next():
        row = res.get_next()
        cid, lid = row[0], row[4]
        if cid in seen or cid not in free or cid in away:
            continue
        if cid in lt_set:
            if cid not in here and lid not in tree:
                continue
        else:
            if cid not in here:
                continue
        seen.add(cid)
        row = row[:4]
        if cid in guard_ids:
            guards.append(row)
        elif cid in knight_ids:
            knights.append(row)
        else:
            companions.append(row)
    if not companions and not knights and not guards:
        return None
    return {"companions": companions, "knights": knights, "guards": guards}


# ---------------------------------------------------------------------------
# Mounts (Epic 2.5 Part A): lord-gated riding, inline same-town collect,
# free home-port reclaim, and away companion/guard mount hire.
# ---------------------------------------------------------------------------

AWAY_MOUNT_HIRE_PENCE = 4


def _horse_snap(h):
    """Compact HorseLook persisted on journey rows and exposed via travel_status."""
    if not isinstance(h, dict):
        return None
    return {
        "item_id": str(h.get("item_id") or ""),
        "name": str(h.get("name") or "A riding horse"),
        "given_name": str(h.get("given_name") or ""),
        "breed": str(h.get("breed") or "rouncy"),
        "breed_label": str(h.get("breed_label") or "Rouncy"),
        "coat": str(h.get("coat") or "bay"),
        "tint": float(h.get("tint") or 1.0),
        "speed_mult": float(h.get("speed_mult") or 1.0),
    }


def _player_mount_context(pid, origin_id, today_ord):
    """Reclaim free home-return horses, lazily seed starter horse once, and read mount status."""
    from db import stables as _st
    if origin_id:
        try:
            _st.reclaim_home_horses(_conn, pid, origin_id)
        except Exception as exc:
            print(f"[travel] reclaim_home_horses skipped: {exc}")
    try:
        _st.ensure_starter_horse(_conn, pid)
    except Exception as exc:
        print(f"[travel] ensure_starter_horse skipped: {exc}")
    ms = _st.mount_status(_conn, pid, today_ord=today_ord)
    stabled_here = _st.stabled_in_place(_conn, pid, origin_id, today_ord=today_ord) if origin_id else []
    return {
        "mounts": ms["available"],
        "lame": ms["lame"],
        "stabled": ms["stabled"],
        "stabled_here": stabled_here,
        "primary": ms["primary"],
        "blocked_reason": ms["blocked_reason"],
    }


def _resolve_plan_mount(mctx, mode, req_horse_id, collect_stabled):
    """-> (chosen_horse, collect_target, blocked_error) for mode=='horse'."""
    if mode != "horse":
        return None, None, ""
    avail, here = mctx["mounts"], mctx["stabled_here"]
    by_avail = {h["item_id"]: h for h in avail}
    by_here = {h["item_id"]: h for h in here}
    by_lame = {h["item_id"]: h for h in mctx["lame"]}
    by_stabled = {h["item_id"]: h for h in mctx["stabled"]}
    def _lame_msg(h):
        return f"{h['name']} is lame until {datetime.date.fromordinal(max(1, int(h['lame_until_day']))).isoformat()}."
    if req_horse_id:
        if req_horse_id in by_avail:
            return by_avail[req_horse_id], None, ""
        if collect_stabled and req_horse_id in by_here:
            cand = by_here[req_horse_id]
            return (None, None, _lame_msg(cand)) if cand.get("is_lame") else (cand, cand, "")
        if req_horse_id in by_lame:
            return None, None, _lame_msg(by_lame[req_horse_id])
        if req_horse_id in by_stabled:
            cand = by_stabled[req_horse_id]
            return None, None, f"{cand['name']} is stabled in {cand.get('stable_town') or 'the stables'}."
        return None, None, "That horse is not at hand to ride."
    if avail:
        return avail[0], None, ""
    if collect_stabled and here:
        ready = [h for h in here if not h.get("is_lame")]
        return (ready[0], ready[0], "") if ready else (None, None, _lame_msg(here[0]))
    return None, None, (mctx["blocked_reason"]
                        or "You have no horse to ride — walk on foot, or buy or hire a mount at a stables.")


def _spare_mount_assignments(pa, pid, companion_mounts):
    """Readout of extra owned horses assigned to named companions: [{"horse_name", "rider_name"}]."""
    if not companion_mounts:
        return []
    cids = list(companion_mounts)
    rows = {}
    try:
        res = _conn.execute(
            "MATCH (c:Character) WHERE c.id IN $ids "
            "RETURN c.id, c.name, c.roles, c.gender", {"ids": cids})
        while res.has_next():
            r = res.get_next()
            rows[str(r[0])] = (r[1] or "", list(r[2] or []), r[3])
    except Exception:
        pass
    try:
        from db.name_knowledge import named_set, perceived_npc
        named = named_set(_conn, pid)
        fam_ids = pa._family_ids(pa._family_of(pid))
    except Exception:
        named, fam_ids, perceived_npc = None, set(), None
    out = []
    for cid, snap in companion_mounts.items():
        if not isinstance(snap, dict):
            continue
        hname = str(snap.get("given_name") or snap.get("name") or "A riding horse")
        raw_name, roles, gender = rows.get(str(cid), ("", [], None))
        known = (cid in fam_ids or named is None or cid in named)
        if perceived_npc is not None and raw_name:
            try:
                rname = perceived_npc(_conn, pid, cid, raw_name, roles=roles,
                                      gender=gender, known=known, fam_ids=fam_ids)["name"]
            except Exception:
                rname = raw_name if known else "a companion"
        else:
            rname = raw_name or "a companion"
        out.append({"horse_name": hname, "rider_name": str(rname)})
    return out


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@router.get("/api/travel/plan/options")
def plan_options():
    pa = _pa()
    p = pa._player()
    pid, gold = p[0], p[2] or 0
    chain, _ = pa._player_chain(pid)
    fort = _fort_of_chain(chain)
    _loc_o = pa._located_node(pid)
    if fort is None:
        fort = _bailey_ward_fort(pa, _loc_o[0] if _loc_o else None)
    origin_id = _source_of_chain(chain) or (_loc_o[0] if _loc_o else None)
    today_ord = (pa._game_clock()[0] or datetime.date(1066, 1, 1)).toordinal()
    mctx = _player_mount_context(pid, origin_id, today_ord)
    tier = title_tier(_conn, pid)
    caps = caps_for(tier)

    from db import knights as _kn_mod
    muster_fort = fort if (fort and _kn_mod.is_player_fort(_conn, fort["id"])) else None

    companions, knights_list, guards_present = [], [], []
    escort = None
    if muster_fort:
        roster = _fort_roster(muster_fort["id"])
        guards_present = _guards_of(roster)
        companions = _seat_companions(pa, pid, roster)
        knights_list = _seat_knights(pid, roster)
    else:
        # Away from any castle (or at an NPC castle): the party who rode out with you still stands
        # at your side — they ARE the muster for the road home.
        escort = _return_escort(pid, _source_of_chain(chain))
        if escort:
            family_ids = {r[0] for r in _family_of(pid)}
            for r in escort["companions"]:
                companions.append({"id": r[0], "name": r[1],
                                   "role": (r[2] or ["Companion"])[0],
                                   "kin": r[0] in family_ids,
                                   "is_placeholder": bool(r[3])})
            from db import skills as _sk_mod, war_engine as _we_mod
            for r in escort.get("knights") or []:
                m_val = int(_we_mod.martial_of(_conn, r[0]))
                knights_list.append({"id": r[0], "cid": r[0], "name": r[1],
                                     "role": "Household Knight",
                                     "duty": "with_lord",
                                     "band": _we_mod.knight_martial_band(m_val),
                                     "band_label": _sk_mod.skill_word("martial", m_val),
                                     "kin": r[0] in family_ids,
                                     "is_placeholder": bool(r[3])})
            guards_present = escort["guards"]

    # At a seat, half the garrison (and at least captain.MIN_HOME_WATCH) keeps
    # the walls; your own escort came to guard YOU, not walls — the whole of it
    # may ride home.
    from db import captain as _cap
    guards_cap = _cap.road_guard_cap(
        _conn,
        muster_fort["id"] if muster_fort else None,
        guards_present,
        title_cap=caps["guards"],
    )
    return {
        "at_seat": muster_fort is not None,
        "seat": muster_fort,
        "gold": gold,
        "tier": tier,
        "modes": ["foot", "horse"] + (["carriage"] if caps["carriages"] >= 1 else []),
        "caps": {"guards": guards_cap, "guards_title": caps["guards"],
                 "companions": caps["companions"], "knights": len(knights_list),
                 "carriages": caps["carriages"]},
        "guards_available": len(guards_present),
        "companions": companions,
        "knights": knights_list,
        # The outbound party's ids, so the road home preticks the same souls.
        "last_party": ({"companions": [r[0] for r in escort["companions"]],
                        "knights": [r[0] for r in (escort.get("knights") or [])],
                        "guards": [r[0] for r in escort["guards"]]}
                       if escort else None),
        "larder_free_days": travel_model.PROVISION_FREE_DAYS,
        "on_the_road": _travelling_party(pid) is not None,
        "mounts": mctx["mounts"],
        "stabled_here": mctx["stabled_here"],
        "mount_blocked_reason": mctx["blocked_reason"],
        "horse_id": mctx["primary"]["item_id"] if mctx["primary"] else None,
        "horse": mctx["primary"],
        # A journey already planned but unridden — the dock warns before
        # letting a second plan shoulder in.
        "pending_trip": ((lambda p: {
            "to_name": p.get("to_name"), "depart_at": p.get("depart_at"),
            "muster": p.get("muster"),
        })(_load_pending()) if _load_pending() else None),
    }


# The road preferences the planner knows. Anything else rides "fastest" —
# every check below reads THIS tuple, so a new preference is added here once.
# "thrifty" ("Spare the purse", toll houses): the search steers around tolls.
ROUTE_PREFS = ("fastest", "safest", "thrifty")


class PlanBody(BaseModel):
    target_id: str
    mode: str = "horse"
    # "fastest" rides the quickest roads; "safest" bends around lawless
    # counties, trading hours for quieter roads (banditry mechanic);
    # "thrifty" rides around toll houses (Atlas epic).
    route_pref: str = "fastest"
    companions: list[str] = []
    knights: list[str] = []
    guards: int = 0
    provision_days: int = 4
    # Per-night stop picks (alternative ids from the preview), indexed by
    # night; None/missing entries mean "let the road decide".
    stops: list[str | None] | None = None
    # One optional "by way of…" waypoint: the road bends through it.
    via: str | None = None
    # When the party rides: at once, or mustered for first light.
    depart: str = "asap"
    # Kept under wraps: only those riding know the road is planned.
    secret: bool = False
    plan_token: str | None = None
    # Specific owned/hired mount item id chosen for this journey, or inline collect from local stables.
    horse_id: str | None = None
    collect_stabled: bool = False
    # The sally port (PLAN_SALLY): "yes, slip out on foot" - a door that would be a sally is a 423 without it.
    sally_confirm: bool = False


# ---------------------------------------------------------------------------
# The inn nights of a plan (Living Inn epic, phase G): what each night's lodging
# costs the party, and what the whole road costs against the purse.
# ---------------------------------------------------------------------------

def _night_views(legs, party_size, party=None, hints=None):
    """{leg index: db.lodging.stop_view} for every night that sleeps under a
    roof. READ-ONLY, and safe on every poll: a settlement whose inn is not yet
    raised is quoted from metadata (`built: False`) — it is raised only at
    CONFIRM (_materialise_halts)."""
    views = {}
    for i, leg in enumerate(legs or []):
        v = lodging.stop_view(_conn, leg.get("stop") or {}, party_size, party=party, hints=hints)
        if v:
            views[i] = v
    return views


def _trip_cost(views, toll_rows, party_size, purse_pence, provisions_pence=0):
    """The road's beds + suppers + tolls against the purse (what is left after
    the packing). `short_by` is 0 when the purse covers it."""
    beds = sum(int(v["beds"]) for v in views.values())
    suppers = sum(int(v["supper"]) for v in views.values())
    toll = sum(int(t.get("per_head") or 0) * int(party_size)
               for t in (toll_rows or []) if not t.get("own"))
    total = beds + suppers + toll
    left = int(purse_pence) - int(provisions_pence)
    return {"beds": beds, "suppers": suppers, "tolls": toll, "total": total,
            "purse": left, "provisions": int(provisions_pence),
            "short_by": max(0, total - left)}


def _short_warning(trip_cost):
    if trip_cost["short_by"] <= 0:
        return None
    return ("The purse will not cover the road's beds, suppers and tolls "
            f"({finance_model.fmt_lsd(trip_cost['total'])} against "
            f"{finance_model.fmt_lsd(trip_cost['purse'])}): short by "
            f"{finance_model.fmt_lsd(trip_cost['short_by'])} — the party will take the "
            "loft, or sleep rough.")


def _materialise_halts(legs):
    """AT CONFIRM, never on a poll: raise the inn each night's halt will sleep
    at — a settlement's best tavern or inn lot, a Traveler's Inn's building — so
    the party sleeps under its roof instead of camping outside a town that keeps
    one. Under world_api._generation_lock (materialize_single_lot's contract),
    ~0.1s a lot and ~0.5s more the first time a settlement's layout is made.
    Best-effort: a halt that cannot be raised (no inn in the town, the lock held
    too long, a failure) stays a camp, exactly as before. Returns the notes."""
    import world_api
    notes = []
    for leg in legs or []:
        st = leg.get("stop") or {}
        if st.get("type") not in ("inn", "settlement") or not st.get("poi_id"):
            continue
        if lodging.halt_structure(_conn, st) is not None:
            continue
        if not world_api._generation_lock.acquire(timeout=20):
            print(f"[travel] inn at {st.get('name')} not raised: generation lock busy")
            continue
        try:
            sid = lodging.materialise_halt(_conn, st)
        except Exception as exc:
            sid = None
            print(f"[travel] inn at {st.get('name')} not raised: {exc}")
        finally:
            world_api._generation_lock.release()
        if sid is None and st.get("type") == "settlement":
            notes.append(f"{st.get('name') or 'The settlement'} keeps no inn; the party will camp.")
    return notes


def _queue_inn_regulars(legs, why):
    """AT CONFIRM / AMEND, never on a poll: the county inns this road halts at
    get their regulars — the villages within an evening's walk are built in the
    background (world_api.inn_regulars -> db/inn_catchment: thin residents only,
    one village per hold of the generation lock). Queued and returned at once
    (the build is on its own thread); the evening's seating
    (_seat_party_at_stop, which travel_status polls) stays read-only and never
    calls this."""
    try:
        import world_api
        pois = []
        for leg in legs or []:
            st = leg.get("stop") or {}
            if st.get("type") == "inn" and st.get("poi_id") and st["poi_id"] not in pois:
                pois.append(st["poi_id"])
        if pois:
            world_api.inn_regulars(pois, reason=why)
    except Exception as exc:
        print(f"[travel] inn regulars not queued: {exc}")


_BESIEGED_IN_LINE = "The leaguer's lines lie closed round the walls."
_SALLY_TRIED_LINE = "The postern is watched now. Not today."
_SALLY_TURNED_LINE = ("You slip out by the sally port and are seen; the watch turns you back to the walls, "
                      "and you are shaken.")
_SALLY_LOTS_LINE = "No cart goes through the sally port. Sell the lots you carry, or stay."


def _siege_door(src, dst, heads):
    """A besieged lord's door (PLAN_SALLY S1c). -> (exit, view): the siege_exit dict and the sally_view band when
    leaving the walls would be a sally, else (None, None). Raises 423 besieged_in for a non-attacker going INTO a
    besieged enclosure. A fortless siege has no walls: free (PLAN_SALLY D2). No mutation, no roll."""
    from db import war_leaguer as wl, war_engine as we
    try:
        if src and dst and (_hbar := wl.hamlet_barred(_conn, src, dst)):
            raise HTTPException(status_code=423, detail={"reason": "besieged", "message": _hbar})
        if dst:      # a camp stop has no src (None): outside every wall, and still may not ride IN
            st = we._load_state(_conn)
            for war, det, sg, fort in wl._live_sieges(_conn):
                if wl.in_enclosure(_conn, war, sg, dst, st) and not wl.in_enclosure(_conn, war, sg, src, st)                         and wl.siege_side(_conn, war, det, sg, fort) != "attacker":
                    raise HTTPException(status_code=423, detail={"reason": "besieged_in", "message": _BESIEGED_IN_LINE})
        ex = wl.siege_exit(_conn, src, dst) if src else None
        if ex:
            war = next((w for w in we.active_wars(_conn) if w["id"] == ex["war_id"]), None)
            if war:
                return ex, wl.sally_view(_conn, war, ex["fort"], heads)
    except HTTPException:
        raise
    except Exception as exc:
        print(f"[travel] siege door read skipped: {exc}")
    return None, None


def _sally_refusals(ex, day):
    """Refusals that come BEFORE asking for sally_confirm (no confirm-then-refuse trap): a leaguer scene still open
    (D5/D9: none is orphaned) and a roll already turned back today. No mutation."""
    from db import war_leaguer as wl
    if wl._scene_open(wl._session(_conn), day):
        raise HTTPException(status_code=423, detail={
            "reason": "scene_open", "message": "The leaguer has you at the walls; finish what stands before you."})
    if wl.sally_tried(_conn, ex["war_id"], day):
        raise HTTPException(status_code=423, detail={"reason": "sally_tried", "message": _SALLY_TRIED_LINE})


def _bailey_ward_fort(pa, here_id):
    """The ward latch's fort (the bailey of a town castle), only while he STANDS on that fort's bailey node."""
    try:
        from db import war_leaguer as wl
        wd = wl.ward_of(_conn)
        if not wd or not here_id or wl._bailey_node(_conn, wd) != here_id:
            return None
        wn = pa._node(wd)
        return ({"id": wn[0], "name": wn[1], "type": wn[2], "x": wn[3], "y": wn[4]}
                if wn and wn[2] == "Fortification" else None)
    except Exception:
        return None


def _clear_ward_latch():
    """He is out of the walls: the bailey latch must not outlive the departure."""
    try:
        from db import war_engine as _we_wd
        import move_engine as _me_wd
        _st_wd = _we_wd._load_state(_conn)
        _st_wd['ward'] = ''
        _we_wd._save_state(_conn, _st_wd)
        _me_wd._ward[0] = ''
    except Exception as exc:
        print(f"[travel] ward latch not cleared: {exc}")


_JOURNEY_DOOR_LOCK = threading.RLock()  # a double-click must not roll (or charge stress) twice; re-entrant: set_out holds it


def _journey_door(j, sally_confirm):
    with _JOURNEY_DOOR_LOCK:
        return _journey_door_locked(j, sally_confirm)


def _park_party_at(j, src, cap):
    """Caught on a live journey: BOTH stores (move_engine law) say the party stands at the halt, inside the walls
    (PLAN_SALLY OPEN_ITEMS: the souls caught with him stay in the besieged place). The lord himself is placed only when
    he was not taken captive (sally_capture has placed a captive at his captor's fort)."""
    from db.journey_runtime import party_cids
    import move_engine as _me
    pid = _pa()._player()[0]
    locs = _me._get_locations() if _me._get_locations else None
    for cid in party_cids(j):
        if cid != pid:
            _db_place(cid, src)
            if isinstance(locs, dict):
                locs[cid] = src
    if not cap:
        from db import heir_travel
        heir_travel.place_player_headless(_conn, pid, src, locations=locs if isinstance(locs, dict) else None,
                                          reason="turned back at the sally port")


def _journey_door_locked(j, sally_confirm):
    """The LIVE journey's besieged door (PLAN_SALLY S1d), shared by /continue and /autopilot(on): the same
    refusals, sally_confirm 423 and one keyed roll as set_out, BEFORE anything is paid or moved. Leaving a stop inside
    a besieged enclosure is a sally; entering one is refused (besieged_in) for a non-attacker. Caught = the journey
    is dropped (what it paid stays paid: no refund), the party unstashed, the halt's keys returned; defender captive,
    guest turned back. -> None (go on) or the caught reply."""
    from db.journey_runtime import current_stop, party_cids
    from db import war_leaguer as wl, war_engine as we
    if _is_ship(j):
        return None
    pa = _pa()
    from db import war_field as _wf_jd
    if _wf_jd.travel_refused(_conn):
        raise HTTPException(status_code=423, detail={
            "reason": "captive", "message": "You are held for ransom. The road is not yours until it is paid."})
    stop = current_stop(j)
    src = stop.get("poi_id")
    legs = j.get("itinerary") or []
    idx = int(j.get("leg_index", 0) or 0)
    nstop = (legs[idx + 1].get("stop") if idx + 1 < len(legs) else None) or {"type": "arrive"}
    dst = j.get("to") if nstop.get("type") == "arrive" else nstop.get("poi_id")
    heads = wl.party_heads(j.get("party"))
    ex, view = _siege_door(src, dst, heads)
    if not ex:
        return None
    pid = pa._player()[0]
    from db import trade_engine as _te
    if _te.carried_lots(_conn, pid):
        raise HTTPException(status_code=423, detail={"reason": "no_cart", "message": _SALLY_LOTS_LINE})
    day = (pa._game_clock()[0] or datetime.date(1066, 1, 1)).toordinal()
    _sally_refusals(ex, day)
    mounted = j.get("mode") != "foot" or bool((j.get("party") or {}).get("carriage"))
    if not sally_confirm:
        line = view["line"] + (" You would go on foot: your horses are left at the stables here, to collect "
                               "after the siege." if mounted else "")
        raise HTTPException(status_code=423, detail={"reason": "sally_confirm", "sally": view, "message": line})
    afoot = None
    if mounted:     # USER 11-19: slip out ON FOOT, same roll. The road ahead is re-laid afoot (the amend machinery),
        # BEFORE the roll, so a road that cannot be laid refuses with nothing spent and nothing rolled.
        try:
            afoot = _build_amend(AmendBody(target_id=j["to"], afoot=True))
        except HTTPException as exc:    # (final review) the last stretch too short to re-lay: walk the road as laid
            if exc.status_code != 422 or (exc.detail or {}).get("reason") != "too_near":
                raise
            afoot = {"errors": [], "itinerary": None}
        if afoot["errors"]:
            raise HTTPException(status_code=422, detail={"reason": "invalid_plan", "message": " ".join(afoot["errors"])})
    war = next((w for w in we.active_wars(_conn) if w["id"] == ex["war_id"]), None)
    caught = bool(war) and we.h01(f"sally|{war['id']}|{day}|{pid}") < wl.sally_odds(_conn, war, heads)
    if war:
        wl.mark_sally_tried(_conn, war["id"], day)
    if not caught:
        try:        # his horses stay behind the walls (stabled, or simply kept) however he goes out
            from db import stables as _st_af
            _st_af.keep_through_siege(_conn, pid, _town_of(src, ex))
        except Exception as exc:
            print(f"[travel] horses not kept: {exc}")
        if afoot:   # dismount at the postern: the new road afoot spliced in
            import tick_engine as _te_af
            from db import journey_runtime as _jr_af
            if afoot["itinerary"] is not None:
                _materialise_halts(afoot["itinerary"]["legs"])
                _jr_af.splice_new_road(j, afoot["itinerary"], afoot["borders"], afoot["target"][0])
            j["mode"] = "foot"
            j.setdefault("party", {})["carriage"] = False
            _te_af.register_journey(j)
        _clear_ward_latch()
        return None
    import tick_engine
    from db import key_deeds as _kd
    tick_engine._save_journeys([x for x in tick_engine._load_journeys() if x.get("char_id") != j.get("char_id")])
    try:
        tick_engine._cancel_arrival_prep("sally_caught")
    except Exception as exc:
        print(f"[travel] arrival prep not cancelled: {exc}")
    _unstash_party(j)
    try:
        _kd.halt_ride_on(_conn, (stop.get("lodged") or {}).get("structure_id"), party_cids(j))
    except Exception as exc:
        print(f"[travel] halt keys not returned: {exc}")
    cap = wl.sally_capture(_conn, war, day, we._load_state(_conn)) if ex["side"] == "defender" else None
    if not cap:
        try:
            _conn.execute("MATCH (c:Character {id: $c}) SET c.stress = coalesce(c.stress, 0) + $s",
                          {"c": pid, "s": wl.POSTERN_CAUGHT_STRESS})
        except Exception:
            pass
        wl._journal(_conn, "You tried the sally port and were turned back.", f"sally_turned_{war['id']}_{day}")
    try:    # no journey now: his people (and a turned-back lord) stand at the halt, in both stores
        _park_party_at(j, src, bool(cap))
    except Exception as exc:
        print(f"[travel] party not parked at the halt: {exc}")
    return {"ok": True, "journey_ended": True,
            "caught": {"line": cap["line"] if cap else _SALLY_TURNED_LINE, "captive": bool(cap)}}


def _captive_leaves(src, dst):
    """A captive leaving the walls of the fort he is held in: src stands inside a Fortification that dst does not, or
    on the bailey (the town node of an embedded castle: the ward latch's fort) and dst is not in that fort. The
    bailey stays his side of the wall for keep -> bailey, but bailey -> town is out: no walking out in two clicks."""
    from db import war_leaguer as wl
    if not src or not dst or src == dst:
        return False
    pa = _pa()
    dchain = set(wl._chain(_conn, dst))
    forts = [n for n in wl._chain(_conn, src) if (pa._node(n) or (0, 0, ""))[2] == "Fortification"]
    wd = wl.ward_of(_conn)
    if wd and wd not in forts and src == wl._bailey_node(_conn, wd):
        forts.append(wd)
    return any(n not in dchain and dst != wl._bailey_node(_conn, n) for n in forts)


def _walk_door_walkers(pid):
    """Every soul that goes through the door with the lord: tails, leaders and hand-in-hand partners (the set
    main._move_parley_hook carries)."""
    try:
        from db import idle_engine as ie
        w = set(ie.player_tails() or ()) | set(ie.player_leaders() or ())
        w |= {c for c, v in (ie.walking_holds_of(pid) or {}).items() if v == "hold_hands"}
        return w - {pid}
    except Exception:
        return set()


def _town_of(src, ex):
    """The Settlement/Village a sally leaves (his horses' livery): the first in src's chain, else the bailey town
    of the besieged fort, else (a lone castle) the fort itself - the stables are searched DOWN from it."""
    from db import war_leaguer as wl
    for n in wl._chain(_conn, src):
        if (_pa()._node(n) or (0, 0, ""))[2] in ("Settlement", "Village"):
            return n
    return wl._bailey_node(_conn, ex["fort"]) or ex.get("fort") or src


def walk_door(src, dst, sally_confirm=False, defer=None):
    """PLAN_SALLY S1e: the ON-FOOT doors (a short player_travel walk, a room travel) through a besieged lord's walls.
    A captive may not leave his captor's fort (423 captive); a non-attacker may not step INTO an enclosure (423
    besieged_in); stepping OUT of one is a sally: the same refusals, the sally_confirm 423 (no roll, no mutation), then
    ONE keyed roll. Moves inside one enclosure (keep -> bailey, fort -> town at the town stage) and every move with no
    siege answer None at once. -> None (go on; his horses kept, the ward latch cleared) or {"ok": True, "caught":
    {line, captive}} (defender captive, guest turned back: he does not move). `defer` (a list): a caller whose move can
    still refuse (a locked door) gets the not-caught commit (sally_tried, horses, ward latch) appended as a callable and
    runs it once the move has landed: nothing is spent or cleared on a move that never happened."""
    from db import war_leaguer as wl, war_engine as we, war_field as wf
    if wf.travel_refused(_conn) and _captive_leaves(src, dst):
        raise HTTPException(status_code=423, detail={
            "reason": "captive", "message": "You are held for ransom. The road is not yours until it is paid."})
    try:    # D3: a castle-stage walk from the bailey into a town the enemy holds stays the TAKEN line, before any sally
        barred = wl.walk_gate(_conn, src, dst)
    except Exception:
        barred = None
    if barred:
        raise HTTPException(status_code=423, detail={"reason": "besieged", "message": barred})
    heads = 1 + len(_walk_door_walkers(_pa()._player()[0]))
    with _JOURNEY_DOOR_LOCK:    # a double-click must not roll (or charge stress) twice
        ex, view = _siege_door(src, dst, heads)
        if not ex:
            return None
        pa = _pa()
        pid = pa._player()[0]
        from db import trade_engine as _te
        if _te.carried_lots(_conn, pid):
            raise HTTPException(status_code=423, detail={"reason": "no_cart", "message": _SALLY_LOTS_LINE})
        day = (pa._game_clock()[0] or datetime.date(1066, 1, 1)).toordinal()
        _sally_refusals(ex, day)
        from db import fight as _fight_wd
        if _fight_wd.current(_conn) is not None:    # no slipping out through a postern mid-swordfight
            raise HTTPException(status_code=423, detail={
                "reason": "in_fight", "message": "You cannot slip out by the postern with a fight on your hands."})
        if not sally_confirm:
            raise HTTPException(status_code=423, detail={"reason": "sally_confirm", "sally": view,
                                                         "message": view["line"]})
        war = next((w for w in we.active_wars(_conn) if w["id"] == ex["war_id"]), None)
        caught = bool(war) and we.h01(f"sally|{war['id']}|{day}|{pid}") < wl.sally_odds(_conn, war, heads)
        if not caught:
            town_id = _town_of(src, ex)

            def _commit():
                if war:
                    wl.mark_sally_tried(_conn, war["id"], day)
                try:    # his horses stay behind the walls (stabled, or simply kept)
                    from db import stables as _st_wd
                    _st_wd.keep_through_siege(_conn, pid, town_id)
                except Exception as exc:
                    print(f"[travel] horses not kept: {exc}")
                _clear_ward_latch()
            if defer is None:
                _commit()
            else:
                defer.append(_commit)
            return None
        if war:
            wl.mark_sally_tried(_conn, war["id"], day)
        cap =wl.sally_capture(_conn, war, day, we._load_state(_conn)) if ex["side"] == "defender" else None
        if not cap:
            try:
                _conn.execute("MATCH (c:Character {id: $c}) SET c.stress = coalesce(c.stress, 0) + $s",
                              {"c": pid, "s": wl.POSTERN_CAUGHT_STRESS})
            except Exception:
                pass
            wl._journal(_conn, "You tried the sally port and were turned back.", f"sally_turned_{war['id']}_{day}")
        return {"ok": True, "caught": {"line": cap["line"] if cap else _SALLY_TURNED_LINE, "captive": bool(cap)}}


def _build_plan(body):
    """Shared preview/confirm computation. Raises HTTPException on hard errors."""
    pa = _pa()
    p = pa._player()
    pid, pname, gold = p[0], p[1], p[2] or 0
    # War epic M6: a captive plans no journeys — the road home comes with
    # the ransom, not before.
    try:
        from db import war_field as _wf
        if _wf.travel_refused(_conn):
            raise HTTPException(status_code=423, detail={
                "reason": "captive",
                "message": "You are held for ransom. The road is not "
                           "yours until it is paid."})
    except HTTPException:
        raise
    except Exception:
        pass
    # The gates are shut in a leaguer, but a sally port stays: the band is read HERE, before the trivial return, and
    # rides on every reply; a preview never rolls (set_out is the commit).
    _here = pa._located_node(pid)
    hidden = sites.hidden_ids(_conn)
    _heads = (1 + len(body.companions or []) + len({str(x) for x in (body.knights or []) if x} - set(body.companions or []))
              + max(0, int(body.guards or 0)))
    sally_ex, sally = _siege_door(
        _here[0] if _here else None, None if body.target_id in hidden else body.target_id, _heads)
    chain, _ = pa._player_chain(pid, hidden=hidden)
    if hidden:
        chain = _visible_chain(chain, hidden)
    fort = _fort_of_chain(chain)
    if fort is None:    # the bailey of a town castle: the ward latch names the keep he came out of (PLAN_SALLY S4)
        fort = _bailey_ward_fort(pa, _here[0] if _here else None)
    source_id = _source_of_chain(chain)
    if source_id is None:
        raise HTTPException(status_code=400, detail={"reason": "nowhere",
                            "message": "You have no known location to travel from."})

    from db import knights as _kn_mod
    muster_fort = fort if (fort and _kn_mod.is_player_fort(_conn, fort["id"])) else None

    from db import trade_engine as _te_mod
    has_lots = bool(_te_mod.carried_lots(_conn, pid))
    mode = "foot" if sally else ("carriage" if has_lots else (
        body.mode if body.mode in ("foot", "horse", "carriage") else "horse"
    ))
    tier = title_tier(_conn, pid)
    caps = caps_for(tier)
    errors, warnings = [], []
    if sally and has_lots:
        errors.append(_SALLY_LOTS_LINE)
    today_ord = (pa._game_clock()[0] or datetime.date(1066, 1, 1)).toordinal()
    mctx = _player_mount_context(pid, source_id, today_ord)
    chosen_horse, collect_target, mount_err = _resolve_plan_mount(
        mctx, mode, body.horse_id, bool(body.collect_stabled))
    if mount_err:
        errors.append(mount_err)
    mount_speed_mult = float(chosen_horse["speed_mult"]) if (mode == "horse" and chosen_horse) else 1.0

    # Away from a fort (or at an NPC castle), the outbound escort still answering your banner may
    # ride again (the road home); without one, retinues need a castle.
    escort = None if muster_fort else _return_escort(pid, source_id)
    req_knights = [c for c in dict.fromkeys(str(x) for x in (body.knights or []) if x)
                   if c not in set(body.companions or [])]
    if (body.guards > 0 or body.companions or req_knights) and muster_fort is None and escort is None:
        raise HTTPException(status_code=423, detail={
            "reason": "not_at_seat",
            "message": "A party is mustered from your own castle. Plan from your seat, or ride alone."})

    if mode == "carriage" and caps["carriages"] < 1 and not has_lots:
        errors.append("Your rank keeps no carriage.")
    if len(body.companions) > caps["companions"]:
        errors.append(f"Your rank allows {caps['companions']} companions.")

    if muster_fort is not None and (req_knights or body.companions):
        try:
            from db import lieges as _lg_mod, war_engine as _we_mod
            _top = _lg_mod.top_title(_conn, pid)
            _kmap = {k["cid"]: k for k in (_kn_mod.roster(_conn, _top) if _top else [])}
            _away = _we_mod.away_cids(_conn)
        except Exception:
            _kmap, _away = {}, set()
        if any(c not in _kmap or _kmap[c].get("duty") != "hall" or c in _away
               for c in req_knights):
            errors.append(
                "Only household knights free in the hall may ride with you.")
        if any(c in _kmap and (_kmap[c].get("duty") != "hall" or c in _away)
               for c in (body.companions or [])):
            errors.append(
                "A household knight assigned to another duty cannot ride with you.")

    if muster_fort is not None and body.companions:
        try:
            from db import outings as _outings_tr
            _gone = _outings_tr.away_now_cids(_conn, muster_fort["id"])
        except Exception:
            _gone = set()
        if any(c in _gone for c in body.companions):
            errors.append("A servant on her half-day is down at her kin's and cannot ride with you.")

    from db import captain as _cap
    guards_present = (_guards_of(_fort_roster(muster_fort["id"])) if muster_fort
                      else (escort["guards"] if escort else []))
    guards_cap = _cap.road_guard_cap(
        _conn,
        muster_fort["id"] if muster_fort else None,
        guards_present,
        title_cap=caps["guards"],
    )
    if body.guards > guards_cap:
        errors.append(
            f"You may take {guards_cap} guards — half the garrison keeps the walls."
            if muster_fort else
            f"Your escort numbers {guards_cap} guards — no garrison musters here.")
    if muster_fort is None and escort is not None and (body.companions or req_knights):
        # The road home re-musters the outbound party — nobody new.
        allowed = ({r[0] for r in escort["companions"]}
                   | {r[0] for r in (escort.get("knights") or [])}
                   | {r[0] for r in escort["guards"]})
        if any(c not in allowed for c in list(body.companions) + list(req_knights)):
            errors.append(
                "Only those who rode out with you may be pressed into the road home.")

    prefer = body.route_pref if body.route_pref in ROUTE_PREFS else "fastest"
    with _engine_hidden_scope(hidden) as eff_hidden:
        target = None if _is_hidden_id(body.target_id, eff_hidden) else pa._node(body.target_id)
        if not target:
            raise HTTPException(status_code=404, detail={"reason": "no_target",
                                "message": "That destination is not known."})

        if body.via and body.via not in (source_id, body.target_id):
            if _is_hidden_id(body.via, eff_hidden):
                raise HTTPException(status_code=404, detail={
                    "reason": "no_route_via", "message": "No road bends that way."})
            # "By way of…" — chain two routes and fold them into one road, so
            # the itinerary cutter (and everything riding on it) sees a single
            # overworld segment exactly as before.
            r1 = _engine.get_route_between(source_id, body.via, mode=ROUTE_MODE[mode], prefer=prefer,
                                           mount_speed_mult=mount_speed_mult)
            r2 = _engine.get_route_between(body.via, body.target_id, mode=ROUTE_MODE[mode], prefer=prefer,
                                           mount_speed_mult=mount_speed_mult)
            if not r1.get("success") or not r2.get("success"):
                raise HTTPException(status_code=404, detail={
                    "reason": "no_route_via", "message": "No road bends that way."})
            route = travel_model.merge_via_routes(r1, r2)
            if route is None:
                raise HTTPException(status_code=422, detail={
                    "reason": "via_trivial",
                    "message": "That waypoint is too near to bend the road."})
        else:
            route = _engine.get_route_between(source_id, body.target_id, mode=ROUTE_MODE[mode], prefer=prefer,
                                              mount_speed_mult=mount_speed_mult)
            if not route.get("success"):
                raise HTTPException(status_code=404, detail={"reason": "no_route",
                                    "message": route.get("error", "No route found.")})

        g_date, g_time, date_s, time_s = pa._game_clock()
        itinerary = travel_model.build_itinerary(_engine, route, mode, g_time,
                                                 stop_choices=body.stops)
        # (sally review) no road by way of, nor a night's stop inside, a leaguer's lines (as _build_amend)
        from db import war_leaguer as _wl_bp
        _src_sd = _here[0] if _here else None
        for _poi in ([body.via] + [(_l.get("stop") or {}).get("poi_id") for _l in (itinerary or {}).get("legs") or []]
                     if _wl_bp._live_sieges(_conn) else []):
            if _poi and not _is_hidden_id(_poi, eff_hidden):
                _siege_door(_src_sd, _poi, 1)
        # TRIVIAL = WHAT "Simply travel there" WILL TAKE (journey-ghost). That
        # button is /api/player/travel, which takes only a walk — the same place,
        # or player_api.SIMPLE_WALK_MAX_MIN on foot — and answers anything longer
        # with a 409 that sends the player back here. The dock's own old rule
        # (<= 60 riding minutes, ~3 hours on foot) offered walks that door now
        # refuses: offered, refused, offered again. One rule, read from there.
        # Only a SHORT road can be a walk: past the old dock's hour of riding no
        # walk is simple, so skip the second (foot) route — it cost a route call
        # on every plan and fed a 'fastest' call into a thrifty plan.
        walk = None
        if route.get("total_time_minutes", 0) <= 60:
            try:
                walk = pa.simple_trip(chain, body.target_id, engine=_engine, hidden=hidden)
            except HTTPException:
                walk = None
    if itinerary is None or (walk is not None and walk["simple"]):
        minutes = (walk["minutes"] if walk is not None
                   else max(5, int(round(route.get("total_time_minutes", 0)))))
        return {"trivial": True, "minutes": minutes, "pid": pid, "pname": pname,
                "source_id": source_id, "target": target, "mode": mode, "sally": sally}
    # His own toll houses wave him through (never a halt, never a charge).
    tolls.mark_own(_conn, itinerary.get("tolls"), pid)

    ow = next((s for s in route.get("segments", [])
               if str(s.get("type", "")).startswith("overworld")), None)
    if mode == "carriage" and ow and ow.get("type") == "overworld_offroad":
        if has_lots:
            errors.append(
                "Your wains cannot leave the roads - sell the lots you carry before riding off the road."
            )
        else:
            errors.append("A carriage cannot leave the roads — take horses instead.")

    party_size = 1 + len(body.companions) + len(req_knights) + body.guards
    riding = itinerary["riding_minutes"]
    # One day's share per leg — the same N the planner's Lean tier packs.
    # riding_minutes / 480 counted a hard-ridden road (fewer, longer days)
    # as MORE days than it has, and cried "Provisions run short" at a Lean
    # pack that covers it exactly (ride hard, 2026-09-22).
    needed = party_size * max(1, len(itinerary["legs"]))
    cap = provisions_cap(mode, party_size, carriage=(mode == "carriage"))
    packed = max(0, min(int(body.provision_days), 30)) * party_size
    packed = min(packed, cap)
    at_seat = muster_fort is not None
    barn_pd = 0
    if at_seat:
        try:
            from db import finance_engine
            barn_pd = int(finance_engine.larder_of(_conn, muster_fort["id"], tier))
        except Exception:
            barn_pd = 0
    cost = provisions_cost(packed, party_size, at_seat=at_seat, barn_pd=barn_pd)
    barn_draw = travel_model.provisions_barn_draw(
        packed, party_size, at_seat=at_seat, barn_pd=barn_pd)
    collect_cost_d = (int(collect_target.get("collect_cost_d") or collect_target.get("owed") or 0)
                      if collect_target else 0)
    companion_mounts, spare_mounts_assigned, mount_hire_cost = {}, [], 0
    if mode == "horse" and chosen_horse:
        extra_mounts = [m for m in mctx["mounts"] if m["item_id"] != chosen_horse["item_id"]]
        companion_mounts = {cid: _horse_snap(extra_mounts[i])
                            for i, cid in enumerate(body.companions) if i < len(extra_mounts)}
        spare_mounts_assigned = _spare_mount_assignments(pa, pid, companion_mounts)
        if not at_seat:
            _lt_m = _last_trip() or {}
            arrived_mounted = (_lt_m.get("to") == source_id
                               and (_lt_m.get("mode") or "horse") in ("horse", "carriage"))
            if not arrived_mounted:
                unmounted_heads = max(0, len(body.companions) - len(companion_mounts)) + max(0, int(body.guards or 0))
                mount_hire_cost = unmounted_heads * AWAY_MOUNT_HIRE_PENCE
    upfront_cost = cost + collect_cost_d + mount_hire_cost
    if packed < needed:
        warnings.append(
            f"Provisions run short: {packed} person-days packed, {needed} needed. "
            "The party will forage (slow) or buy at inns.")
    if upfront_cost > gold:
        if collect_cost_d > 0:
            errors.append(f"Collecting {collect_target['name']} ({finance_model.fmt_lsd(collect_cost_d)}) "
                          f"and setting out costs {finance_model.fmt_lsd(upfront_cost)}; "
                          f"your purse holds {finance_model.fmt_lsd(gold)}.")
        elif mount_hire_cost > 0:
            errors.append(f"Provisions and mount hire cost {finance_model.fmt_lsd(upfront_cost)}; "
                          f"your purse holds {finance_model.fmt_lsd(gold)}.")
        else:
            errors.append(f"Provisions cost {finance_model.fmt_lsd(cost)}; "
                          f"your purse holds {finance_model.fmt_lsd(gold)}.")

    season = season_key(g_date)
    my_realm = None
    if itinerary["borders"]:
        my_realm = travel_model.kingdom_of(_engine, source_id, {})
    border_rows = []
    for b in itinerary["borders"]:
        stance = realm_stance(my_realm, b["to_realm"], season) if my_realm else "open"
        if tier >= 4:
            stance = "open"
        border_rows.append({**b, "stance": stance})
        if stance == "wary":
            warnings.append(f"The border into {b['to_name']} is watched — expect questions.")
        elif stance == "closed":
            warnings.append(f"{b['to_name']} has closed its borders. You may be turned back.")

    wall_minutes = travel_model.eta_wall_minutes(itinerary["legs"], g_time)
    arrive_total = g_time + wall_minutes
    arrive_date = (g_date or datetime.date(1066, 1, 1)) + datetime.timedelta(
        days=arrive_total // 1440)
    a_date_s, a_time_s = pa._fmt_clock(arrive_date, arrive_total % 1440)

    token_payload = {
        "source": source_id, "target": body.target_id, "mode": mode,
        "companions": sorted(body.companions), "knights": sorted(req_knights),
        "guards": body.guards,
        "provision_days": int(body.provision_days),
        "via": body.via or None,
        "horse_id": chosen_horse["item_id"] if (mode == "horse" and chosen_horse) else None,
        "collect_stabled": bool(collect_target is not None),
        # The choices as APPLIED (stale/unknown picks fall back to auto), so
        # preview and confirm agree even if the client sent junk entries. An
        # inn night's lodging rides in its token ("inn:<id>#<lodging>").
        "stops": [travel_model.stop_token(l.get("choice"), l.get("stop"))
                  for l in itinerary["legs"]],
    }

    stops = []
    for leg in itinerary["legs"]:
        st = leg["stop"]
        stops.append({"after_leg": leg["leg"], **st})

    # The inn nights: each night's lodging, priced for this party, and the
    # road's beds + suppers + tolls against what the packing leaves in the purse.
    night_views = _night_views(
        itinerary["legs"], party_size,
        party=[pid] + list(body.companions) + list(req_knights),
        hints={k: "knight" for k in req_knights})
    trip_cost = _trip_cost(night_views, _toll_rows(itinerary.get("tolls")),
                           party_size, gold, upfront_cost)
    short = _short_warning(trip_cost)
    if short:
        warnings.append(short)

    return {
        "trivial": False,
        "pid": pid, "pname": pname, "gold": gold,
        "source_id": source_id, "target": target, "mode": mode, "tier": tier,
        "chain": chain,
        "sally": sally, "sally_ex": sally_ex, "fort": muster_fort, "guards_present": guards_present, "guards_cap": guards_cap,
        "knights": req_knights,
        "itinerary": itinerary, "borders": border_rows,
        "party_size": party_size,
        "provisions": {"needed": needed, "cap": cap, "packed": packed,
                       "cost_gold": cost,
                       "free_days": (travel_model.PROVISION_FREE_DAYS
                                     if at_seat and barn_pd > 0 else 0),
                       "barn_draw": barn_draw},
        "eta": {"riding_minutes": riding, "wall_minutes": wall_minutes,
                "days": max(1, len(itinerary["legs"])),
                "arrive_date": a_date_s, "arrive_time": a_time_s},
        "legs": itinerary["legs"], "stops": stops,
        "lodging": night_views, "trip_cost": trip_cost,
        "warnings": warnings, "errors": errors,
        "horse": _horse_snap(chosen_horse) if (mode == "horse" and chosen_horse) else None,
        "horse_id": chosen_horse["item_id"] if (mode == "horse" and chosen_horse) else None,
        "mounts": mctx["mounts"],
        "stabled_here": mctx["stabled_here"],
        "collect_target": collect_target,
        "collect_cost_d": collect_cost_d,
        "mount_hire_cost": mount_hire_cost,
        "companion_mounts": companion_mounts,
        "spare_mounts_assigned": spare_mounts_assigned,
        "mount_blocked_reason": mount_err if mode == "horse" else mctx["blocked_reason"],
        "plan_token": plan_token(token_payload),
        "date": date_s, "time": time_s,
    }


def _downsample(path, cap=400):
    """The preview polyline is draw-only; cap it so a cross-realm road does
    not ship five thousand points. Endpoints always survive."""
    if not path or len(path) <= cap:
        return path
    step = (len(path) - 1) / (cap - 1)
    return [path[int(round(i * step))] for i in range(cap)]


@router.post("/api/travel/plan/preview")
def plan_preview(body: PlanBody):
    if _engine is None:
        raise HTTPException(status_code=503, detail="Routing engine not configured")
    plan = _build_plan(body)
    if plan["trivial"]:
        return {"ok": False, "trivial": True, "minutes": plan["minutes"],
                "message": "Too near for a planned journey — simply travel there.",
                **({"sally": plan["sally"]} if plan.get("sally") else {})}
    pa = _pa()
    names = {}
    for leg in plan["legs"]:
        for pair in leg["edges"]:
            for nid in pair:
                if nid not in names:
                    n = pa._node(nid)
                    names[nid] = n[1] if n else nid
    # A house destination reads "Miller's cottage · in Bramblewick": the map
    # ribbon deliberately stops at the settlement (a door is invisible at
    # overworld scale); the label carries the last few yards.
    within = None
    if plan["target"][2] == "Structure":
        try:
            parent = _engine.get_parent_settlement(plan["target"][0])
            within = parent.get("name") if parent else None
        except Exception:
            within = None
    return {
        "ok": len(plan["errors"]) == 0,
        "trivial": False,
        "target": {"id": plan["target"][0], "name": plan["target"][1],
                   "x": plan["target"][3], "y": plan["target"][4],
                   "within": within},
        "mode": plan["mode"],
        "party_size": plan["party_size"],
        "eta": plan["eta"],
        # The road itself, for the map to draw (confirm/status always had it;
        # the preview was the only surface that dropped it).
        "path": _downsample(plan["itinerary"]["path"]),
        "via": body.via or None,
        "route_pref": body.route_pref if body.route_pref in ROUTE_PREFS else "fastest",
        **({"sally": plan["sally"]} if plan.get("sally") else {}),
        "legs": [{
            "leg": l["leg"], "road": l["road"],
            "minutes": round(l["m1"] - l["m0"]),
            "f0": l.get("f0"), "f1": l.get("f1"),
            # County road-law along the leg: what the lord's MARSHAL tells him (scarcity
            # v2.11, closing the old banditry-fog-of-war TODO): `banditry` is the number
            # only at high martial, else null; `banditry_band` the band key (what is merely
            # heard, with no marshal, may be a band off). The leg itself keeps the true
            # figure for the event roll, and the 'safest' search stays the realm's own
            # knowledge of its roads - only what leaves in the preview is gated.
            **_leg_banditry(plan["pid"], l),
            "stop": l["stop"],
            "alternatives": l.get("alternatives") or [],
            "choice": l.get("choice"),
            # Ride hard: this day pushes on past its usual halt.
            "hard": bool(l.get("hard")),
            "hard_min": int(l.get("hard_min") or 0),
            # The night's inn (db/lodging.stop_view): None for a camp.
            "lodging": plan["lodging"].get(i),
        } for i, l in enumerate(plan["legs"])],
        "borders": plan["borders"],
        # The toll bars on this road, for the dock's ledger and the map.
        "tolls": _toll_rows(plan["itinerary"].get("tolls")),
        # Beds + suppers + tolls against the purse (short_by > 0 = the road
        # is dearer than the coin left after packing).
        "trip_cost": plan["trip_cost"],
        "provisions": plan["provisions"],
        "caps": {"guards": plan["guards_cap"]},
        "warnings": plan["warnings"],
        "errors": plan["errors"],
        "mount_blocked_reason": plan["mount_blocked_reason"],
        "horse_id": plan["horse_id"],
        "horse": plan["horse"],
        "stabled_here": plan["stabled_here"],
        "collect_cost_d": plan["collect_cost_d"],
        "mount_hire_cost": plan["mount_hire_cost"],
        "spare_mounts_assigned": plan["spare_mounts_assigned"],
        "plan_token": plan["plan_token"],
    }


def _leg_banditry(pid, leg):
    """The leg's road-law as the lord's marshal tells it (council_intel.leg_fields); the
    gate CLOSES on any failure (no number leaves)."""
    try:
        from db import council_intel
        return council_intel.leg_fields(_conn, pid, leg.get("banditry"),
                                        f"{leg.get('road')}|{leg.get('leg')}")
    except Exception as exc:
        print(f"[travel] banditry gate skipped: {exc}")
        return {"banditry": None, "banditry_band": None}


def _toll_rows(rows):
    """Itinerary toll rows as the planner's preview carries them."""
    return [{"id": t.get("id"), "name": t.get("name"),
             "kind": t.get("kind") or tolls.toll_kind(t.get("name")) or "pass",
             "per_head": tolls.per_head(t), "own": bool(t.get("own")),
             "county": t.get("county"), "minute": t.get("minute"),
             "x": t.get("x"), "y": t.get("y")}
            for t in (rows or [])]


def _prestaff_destination(node_id, why):
    """Staff the keep the party is riding toward in the background while it
    rides (world_api.prestaff): the first visit then finds it done. Queued
    and returned at once; never raises, never blocks the request."""
    try:
        import world_api
        world_api.prestaff("place", [node_id], reason=why)
    except Exception as exc:
        print(f"[travel] keep prestaff not queued for {node_id}: {exc}")


@router.post("/api/travel/plan/confirm")
def plan_confirm(body: PlanBody):
    if _engine is None:
        raise HTTPException(status_code=503, detail="Routing engine not configured")
    import tick_engine
    pa = _pa()

    plan = _build_plan(body)
    pid, pname = plan["pid"], plan["pname"]

    if _travelling_party(pid) is not None:
        raise HTTPException(status_code=409, detail={
            "reason": "on_the_road", "message": "You are already on the road."})
    if _load_pending() is not None:
        raise HTTPException(status_code=409, detail={
            "reason": "pending_exists",
            "message": "A journey already stands planned — cancel it first."})
    if plan["trivial"]:
        raise HTTPException(status_code=422, detail={
            "reason": "trivial",
            "message": "Too near for a planned journey — simply travel there."})
    if plan["errors"]:
        raise HTTPException(status_code=422, detail={
            "reason": "invalid_plan", "message": " ".join(plan["errors"])})
    if plan.get("sally"):
        _sally_refusals(plan["sally_ex"], pa._game_clock()[0].toordinal())
        if not body.sally_confirm:
            raise HTTPException(status_code=423, detail={
                "reason": "sally_confirm", "sally": plan["sally"], "message": plan["sally"]["line"]})
    if body.plan_token and body.plan_token != plan["plan_token"]:
        raise HTTPException(status_code=409, detail={
            "reason": "plan_changed",
            "message": "The plan changed since the preview — review it again."})

    g_date, _gt, date_s, time_s = pa._game_clock()
    day_ord = (g_date or datetime.date(1066, 1, 1)).toordinal()
    trip_id = f"trip_{pid[:8]}_{day_ord}_{plan['plan_token'][3:]}"

    # WHICH guards ride out is chosen by the Captain of the Guard (Knights P4b):
    # best men first by martial, the captain leads when four or more ride, and
    # the seat always keeps a minimum watch at home.
    from db import captain as _cap
    guard_ids = _cap.pick_road_guard(
        _conn,
        plan["fort"]["id"] if plan.get("fort") else None,
        body.guards,
        guards_present=[r[0] for r in plan["guards_present"]],
    )

    # Companions the player picked by hand are about to share a fire with
    # him — promote any placeholders to full characters now. Named characters
    # already have sheets; never re-enrich them.
    if _enrich and body.companions:
        res = _conn.execute(
            "MATCH (c:Character) WHERE c.id IN $ids AND c.is_placeholder = true "
            "RETURN c.id", {"ids": list(body.companions)})
        placeholder_ids = []
        while res.has_next():
            placeholder_ids.append(res.get_next()[0])
        for cid in placeholder_ids:
            try:
                _enrich(cid)
            except Exception as e:
                print(f"[travel] companion enrichment skipped for {cid}: {e}")

    collect_paid = 0
    if plan.get("collect_target"):
        from db import stables as _st_c
        ct = plan["collect_target"]
        col = _st_c.collect_horse(_conn, pid, ct.get("sid") or plan["source_id"], ct["item_id"],
                                  allow_closed=True)
        if not col.get("ok"):
            raise HTTPException(status_code=422, detail={
                "reason": "collect_failed",
                "message": col.get("reason") or "Could not collect your horse from the stables."})
        collect_paid = int(col.get("paid") or 0)

    cost = plan["provisions"]["cost_gold"]
    hire_cost = int(plan.get("mount_hire_cost") or 0)
    if cost > 0:
        purse.pay(_conn, pid, cost, to=None, why="provisions")
    if hire_cost > 0:
        purse.pay(_conn, pid, hire_cost, to=None, why="companion mount hire")

    barn_draw_pd = int(plan["provisions"].get("barn_draw") or 0)
    barn_fort_id = plan["fort"]["id"] if plan.get("fort") else None
    barn_eaten = 0
    barn_goods = {}
    if barn_draw_pd > 0 and barn_fort_id:
        try:
            from db import econ as _econ
            st = _econ.load(_conn)
            from db import finance_engine
            finance_engine.larder_of(_conn, barn_fort_id, plan["tier"], econ=st)
            before = dict(_econ.barn(st, barn_fort_id))
            barn_eaten = int(_econ.barn_eat(st, barn_fort_id, barn_draw_pd))
            after = _econ.barn(st, barn_fort_id)
            for g in sorted(before):
                diff = round(float(before.get(g, 0.0) or 0.0)
                             - float(after.get(g, 0.0) or 0.0), 2)
                if diff > 0:
                    barn_goods[g] = diff
            new_larder = _econ.barn_food_pd(st, barn_fort_id)
            _conn.execute("MATCH (l:LocationNode {id: $id}) SET l.larder = $v",
                          {"id": barn_fort_id, "v": int(new_larder)})
            _econ.save(_conn, st)
        except Exception as exc:
            print(f"[travel] barn provisions draw skipped: {exc}")

    # THE INNS ARE RAISED NOW, at confirm and nowhere earlier (a preview is
    # polled, and a settlement's layout and lot are built under the generation
    # lock): the party then sleeps at each town's inn instead of camping outside.
    halt_notes = _materialise_halts(plan["legs"])
    _queue_inn_regulars(plan["legs"], "inn halt booked")

    row = {
        "char_id": pid,
        "char_name": pname,
        "from": plan["source_id"],
        "to": plan["target"][0],
        "path": plan["itinerary"]["path"],
        "minutes_total": plan["itinerary"]["riding_minutes"],
        "minutes_done": 0,
        "is_player": True,
        "v": 2,
        "kind": "party",
        "trip_id": trip_id,
        "mode": plan["mode"],
        "horse": plan["horse"],
        "companion_mounts": plan.get("companion_mounts") or {},
        "tier": plan["tier"],
        "via": body.via or None,
        # Edit route opens on the road as it was chosen (plan_amend_current).
        "route_pref": body.route_pref if body.route_pref in ROUTE_PREFS else "fastest",
        "depart_day": day_ord,
        "tolls": plan["itinerary"].get("tolls") or [],
        "party": {
            "leader": pid,
            "companions": list(body.companions),
            "knights": list(plan.get("knights") or []),
            "guards": guard_ids,
            "wounded": [],
            "carriage": plan["mode"] == "carriage",
        },
        "provisions": plan["provisions"]["packed"],
        "provision_cap": plan["provisions"]["cap"],
        "itinerary": plan["legs"],
        "borders": plan["borders"],
        "leg_index": 0,
        "state": "riding",
        "auto": False,
        "pending_event": None,
        "delay_min": 0,
        "resolved": [],
    }

    # Confirming makes the household READY — nobody rides until the lord
    # stands at the muster. ASAP musters at once; "dawn" waits for first
    # light. The frozen row registers unchanged at set-out (itinerary legs
    # are riding-relative, so no rebuild — only the ETA is clock-bound).
    g_time_now = _gt or 0
    now_abs = day_ord * 1440 + g_time_now
    if body.depart == "dawn":
        depart_at = (day_ord * 1440 + travel_model.WAKE_MINUTE
                     if g_time_now < travel_model.WAKE_MINUTE
                     else (day_ord + 1) * 1440 + travel_model.WAKE_MINUTE)
    elif body.depart == "dusk":
        import world_clock as _wc_dep
        _dusk_min = int(_wc_dep.sun_times(_gd).get("civil_dusk", 1080))
        depart_at = (day_ord * 1440 + _dusk_min
                     if g_time_now < _dusk_min
                     else (day_ord + 1) * 1440 + _dusk_min)
    else:
        depart_at = now_abs
    muster = _muster_point(plan["chain"], plan["source_id"])
    _save_pending({
        "row": row,
        "trip_id": trip_id,
        "to_name": plan["target"][1],
        "depart": body.depart,
        "depart_at": depart_at,
        "created_at": now_abs,
        "muster": muster,
        "reminded": depart_at <= now_abs,  # asap needs no reminder
        "gold_cost": cost + hire_cost,
        "barn_draw": barn_eaten,
        "barn_fort": barn_fort_id or "",
        "barn_goods": barn_goods,
        "eta_days": plan["eta"]["days"],
        "secret": bool(body.secret),
    })
    _prestaff_destination(plan["target"][0], f"journey planned to {plan['target'][1]}")

    # Companions are ASKED, not packed (travel epic M6): the invitations go
    # out the moment the household makes ready; answers come back through
    # the idle summons lane while the muster stands.
    try:
        invite_riders()
    except Exception as exc:
        print(f"[travel] ride invitations skipped: {exc}")

    return {
        "ok": True,
        "trip_id": trip_id,
        "pending": {
            "to": plan["target"][0],
            "to_name": plan["target"][1],
            "depart_at": depart_at,
            "mustered": depart_at <= now_abs,
            "muster": muster,
            "days": plan["eta"]["days"],
            "party_size": plan["party_size"],
        },
        "message": (f"The household makes ready — your party musters in {muster['name']}."
                    if depart_at <= now_abs else
                    f"The household makes ready — you ride at dusk from {muster['name']}."
                    if body.depart == "dusk" else
                    f"The household makes ready — you ride at first light from {muster['name']}."),
        "gold_spent": cost + hire_cost + collect_paid,
        "collect_paid": collect_paid,
        "mount_blocked_reason": "",
        "horse_id": plan["horse_id"],
        "horse": plan["horse"],
        "halt_notes": halt_notes,
        "date": date_s,
        "time": time_s,
    }


# ---------------------------------------------------------------------------
# Edit route (playtest 2026-09-23): a detour decided at a night's halt. The
# party is already on the road, so there is no muster, no walk down to a
# courtyard, no guard hired and nothing charged twice — the road AHEAD is
# rebuilt from tonight's halt by the same builder a fresh plan uses and
# spliced into the LIVE journey row (journey_runtime.splice_new_road). The
# pending-trip record stays null throughout: it was cleared at set-out.
# ---------------------------------------------------------------------------

class AmendBody(BaseModel):
    target_id: str
    route_pref: str = "fastest"
    # Per-night stop picks for the NEW road, indexed from tomorrow's night.
    stops: list[str | None] | None = None
    via: str | None = None
    plan_token: str | None = None
    afoot: bool = False     # internal: the sally port re-lays a mounted road on foot (PLAN_SALLY S1d)


# One amend at a time: a double-click sent twice must not splice from two
# loads of the same row (the _EVENT_RESOLVE_LOCK lesson, 2026-09-22).
_AMEND_LOCK = threading.Lock()


def _nearest_road_node(x, y):
    """The road-graph node nearest a world point (None on an empty graph)."""
    import math
    best, best_d = None, float("inf")
    for nid in _engine.G.nodes:
        n = _engine.locations.get(nid)
        if not n:
            continue
        d = math.hypot((n.get("x") or 0.0) - x, (n.get("y") or 0.0) - y)
        if d < best_d:
            best, best_d = nid, d
    return best


def _amend_origin(j, halt):
    """Where the new road starts: tonight's halt, as a place the route engine
    can route FROM.

    An inn or a settlement halt is a real place — its poi_id (the route
    engine anchors an off-road inn to its nearest road node by itself). A
    CAMP is not: loc_travel_camp is one placeholder structure reused for
    every roadside night, with no position on the map and no node in the
    road graph. A camp therefore routes from the road-graph node NEAREST to
    where the party sits tonight (the camp's own point on the road, else the
    party's point on its path), and splice_new_road joins the ridden road to
    that node with a short straight line."""
    if _engine is not None and hasattr(_engine, "_sync_hidden"):
        _engine._sync_hidden()
    poi = halt.get("poi_id")
    if halt.get("type") in ("inn", "settlement") and poi and poi in _engine.locations:
        return poi
    x, y = halt.get("x"), halt.get("y")
    if x is None or y is None:
        from db.journey_runtime import party_frac
        from position_model import road_point_at
        x, y = road_point_at(j.get("path") or [], party_frac(j))
    return _nearest_road_node(float(x), float(y))


def _halted_journey():
    """The player's live journey, halted for the night: (j, legs, idx, halt)
    with idx tonight's leg and halt its stop. Raises HTTPException otherwise."""
    j = _player_journey()
    if not j:
        raise HTTPException(status_code=404, detail={
            "reason": "not_travelling", "message": "You are not on the road."})
    # NO CHANGING COURSE AT SEA (take-ship): a new road is laid by the route engine from the halt's
    # nearest ROAD node (splice_new_road), and a ship's night halt has none - it lies in open
    # water. Edit route, its preview and its current-road view all come through here.
    if j.get("mode") == passage.MODE or j.get("by_sea"):
        raise HTTPException(status_code=409, detail={
            "reason": "at_sea",
            "message": "There is no changing course at sea - the ship holds for the far port."})
    # Only at a night's halt. Mid-ride the legs' riding minutes and fractions
    # are being ridden against (journey_runtime.advance_party, party_frac):
    # a new road cannot be laid under a moving party without desynchronising
    # minutes_done from the leg it is in.
    if j.get("state") != "at_stop" or j.get("pending_event"):
        raise HTTPException(status_code=409, detail={
            "reason": "not_at_stop",
            "message": "The road can be changed only at a night's halt."})
    legs = j.get("itinerary") or []
    if not legs:
        raise HTTPException(status_code=409, detail={
            "reason": "no_itinerary", "message": "This road has no days to change."})
    idx = max(0, min(len(legs) - 1, int(j.get("leg_index", 0) or 0)))
    return j, legs, idx, legs[idx].get("stop") or {"type": "camp"}


def _amend_ledger(j, halt, new_legs, warnings):
    """What a road from tonight's halt costs the party that rides it: the
    provisions it needs against the sacks in hand (a short-sack warning is
    appended to `warnings`), and when it arrives. Shared by a new road and the
    journey's own (_build_amend, _current_road)."""
    from db.journey_runtime import party_cids
    from db.travel_model import BREAK_CAMP_MIN, WAKE_MINUTE
    pa = _pa()
    size = len(party_cids(j))
    # Provisions carry over — nothing is bought here. The planner's rule (one
    # share a head per day's leg, _build_plan) over the new road, plus
    # TONIGHT's supper, which /api/travel/continue still takes from the sacks.
    in_hand = int(j.get("provisions", 0) or 0)
    needed = size * (len(new_legs) + 1)
    if in_hand < needed:
        warnings.append(
            f"Provisions run short: {in_hand} person-days in hand, {needed} needed. "
            "The party will forage (slow) or buy at inns.")
    g_date, g_time, _date_s, _time_s = pa._game_clock()
    # Tonight is not over: the ETA sleeps it out as /continue will (to
    # WAKE_MINUTE, the break-camp hour, tonight's detour back to the road)
    # and then rides the new days.
    detour = float(halt.get("detour_min", 0) or 0)
    now_clock = int(g_time or 0)
    until_wake = (WAKE_MINUTE - now_clock) % 1440 or 1440
    wall = int(round(until_wake + BREAK_CAMP_MIN + detour + travel_model.eta_wall_minutes(
        new_legs, WAKE_MINUTE + BREAK_CAMP_MIN + detour)))
    arrive_total = now_clock + wall
    arrive_date = (g_date or datetime.date(1066, 1, 1)) + datetime.timedelta(
        days=arrive_total // 1440)
    a_date_s, a_time_s = pa._fmt_clock(arrive_date, arrive_total % 1440)
    return size, in_hand, needed, wall, a_date_s, a_time_s


def _build_amend(body):
    """Tonight's halt to a new destination: the road ahead, weighed against
    the party and the sacks the journey already carries. Shared by the amend
    preview and the amend itself. Raises HTTPException on hard errors."""
    if _engine is None:
        raise HTTPException(status_code=503, detail="Routing engine not configured")
    from db.travel_model import BREAK_CAMP_MIN, WAKE_MINUTE
    pa = _pa()
    j, legs, idx, halt = _halted_journey()
    hidden = sites.hidden_ids(_conn)
    with _engine_hidden_scope(hidden) as eff_hidden:
        origin = _amend_origin(j, halt)
        if not origin:
            raise HTTPException(status_code=422, detail={
                "reason": "no_origin", "message": "No road runs on from tonight's halt."})
        if _is_hidden_id(body.target_id, eff_hidden):
            raise HTTPException(status_code=404, detail={
                "reason": "no_target", "message": "That destination is not known."})
        if body.target_id in (origin, halt.get("poi_id")):
            raise HTTPException(status_code=422, detail={
                "reason": "already_here",
                "message": "The party halts there tonight — choose somewhere further on."})
        target = pa._node(body.target_id)
        if not target:
            raise HTTPException(status_code=404, detail={
                "reason": "no_target", "message": "That destination is not known."})
        _halt_poi = halt.get("poi_id")      # None at a camp: outside every wall
        _siege_door(_halt_poi, body.target_id, 1)    # besieged_in: no amending into a leaguer
        if body.via:
            _siege_door(_halt_poi, body.via, 1)

        # The party rides as it set out: the mode is the journey's, not a choice.
        mode = "foot" if body.afoot else (j.get("mode") if j.get("mode") in ("foot", "horse", "carriage") else "horse")
        prefer = body.route_pref if body.route_pref in ROUTE_PREFS else "fastest"
        if body.via and body.via not in (origin, body.target_id):
            if _is_hidden_id(body.via, eff_hidden):
                raise HTTPException(status_code=404, detail={
                    "reason": "no_route_via", "message": "No road bends that way."})
        via = body.via if body.via and body.via not in (
            origin, body.target_id, halt.get("poi_id")) else None
        amend_speed_mult = (float((j.get("horse") or {}).get("speed_mult") or 1.0)
                            if mode == "horse" else 1.0)
        if via:
            r1 = _engine.get_route_between(origin, via, mode=ROUTE_MODE[mode], prefer=prefer,
                                           mount_speed_mult=amend_speed_mult)
            r2 = _engine.get_route_between(via, body.target_id, mode=ROUTE_MODE[mode], prefer=prefer,
                                           mount_speed_mult=amend_speed_mult)
            if not r1.get("success") or not r2.get("success"):
                raise HTTPException(status_code=404, detail={
                    "reason": "no_route_via", "message": "No road bends that way."})
            route = travel_model.merge_via_routes(r1, r2)
            if route is None:
                raise HTTPException(status_code=422, detail={
                    "reason": "via_trivial",
                    "message": "That waypoint is too near to bend the road."})
        else:
            route = _engine.get_route_between(origin, body.target_id,
                                              mode=ROUTE_MODE[mode], prefer=prefer,
                                              mount_speed_mult=amend_speed_mult)
            if not route.get("success"):
                raise HTTPException(status_code=404, detail={
                    "reason": "no_route", "message": route.get("error", "No route found.")})

        # The new road's first day follows a night on the road: the party wakes
        # at WAKE_MINUTE and rides BREAK_CAMP_MIN later — the clock every later
        # day of a fresh plan is cut against (a whole day, not a first day
        # clamped by the hour of departure). Tonight's detour back to the road
        # is left to the ETA below, as build_itinerary leaves it for later days.
        itinerary = travel_model.build_itinerary(
            _engine, route, mode, WAKE_MINUTE + BREAK_CAMP_MIN, stop_choices=body.stops)
    if itinerary is None or not itinerary.get("legs"):
        raise HTTPException(status_code=422, detail={
            "reason": "too_near",
            "message": "That lies too near tonight's halt to be a road of its own."})
    for _l in itinerary.get("legs") or []:    # no night's stop inside a leaguer's lines either
        _siege_door(_halt_poi, (_l.get("stop") or {}).get("poi_id"), 1)
    tolls.mark_own(_conn, itinerary.get("tolls"),
                   (j.get("party") or {}).get("leader") or j.get("char_id"))

    errors, warnings = [], []
    ow = next((s for s in route.get("segments", [])
               if str(s.get("type", "")).startswith("overworld")), None)
    if mode == "carriage" and ow and ow.get("type") == "overworld_offroad":
        errors.append("A carriage cannot leave the roads.")

    new_legs = itinerary["legs"]
    party = j.get("party") or {}
    size, in_hand, needed, wall, a_date_s, a_time_s = _amend_ledger(j, halt, new_legs, warnings)

    g_date, g_time, _date_s, _time_s = pa._game_clock()
    tier = int(j.get("tier") or 1)
    season = season_key(g_date)
    # Stances are read from the realm the journey set out from, as the plan
    # that started it read them.
    my_realm = (travel_model.kingdom_of(_engine, j.get("from") or origin, {})
                if itinerary["borders"] else None)
    border_rows = []
    for b in itinerary["borders"]:
        stance = realm_stance(my_realm, b["to_realm"], season) if my_realm else "open"
        if tier >= 4:
            stance = "open"
        border_rows.append({**b, "stance": stance})
        if stance == "wary":
            warnings.append(f"The border into {b['to_name']} is watched — expect questions.")
        elif stance == "closed":
            warnings.append(f"{b['to_name']} has closed its borders. You may be turned back.")

    token_payload = {
        "amend": j.get("trip_id"), "leg_index": idx, "origin": origin,
        "target": body.target_id, "mode": mode, "route_pref": prefer, "via": via,
        # as APPLIED, each inn night's lodging riding in its token
        "stops": [travel_model.stop_token(l.get("choice"), l.get("stop"))
                  for l in new_legs],
    }
    from db.journey_runtime import party_cids as _pc_amend
    night_views = _night_views(new_legs, size, party=_pc_amend(j), hints=lodging._party_hints(j))
    trip_cost = _trip_cost(night_views, _toll_rows(itinerary.get("tolls")), size,
                           pa._player()[2] or 0)
    short = _short_warning(trip_cost)
    if short:
        warnings.append(short)
    return {
        "journey": j, "leg_index": idx, "halt": halt, "origin": origin,
        "target": target, "mode": mode, "route_pref": prefer, "via": via,
        "itinerary": itinerary, "borders": border_rows,
        "tolls": itinerary.get("tolls") or [],
        "party_size": size, "guards": len(party.get("guards") or []),
        "provisions": {"needed": needed, "cap": int(j.get("provision_cap") or 0),
                       "packed": in_hand, "cost_gold": 0,
                       "free_days": travel_model.PROVISION_FREE_DAYS},
        "eta": {"riding_minutes": itinerary["riding_minutes"], "wall_minutes": wall,
                "days": max(1, len(new_legs)),
                "arrive_date": a_date_s, "arrive_time": a_time_s},
        "lodging": night_views, "trip_cost": trip_cost,
        "warnings": warnings, "errors": errors,
        "plan_token": plan_token(token_payload),
    }


def _current_road():
    """The road the halted party is ALREADY on, in _build_amend's shape: the
    live journey's legs after tonight's, as they stand in the row (their
    minutes counted from tonight's end, their fractions along the road still
    to ride), and the path from tonight's halt on. Nothing is routed: Edit
    route opens on this (plan_amend_current), because re-routing the same
    destination from tonight's halt is a different road — a camp routes from
    its nearest road-graph node — and "Take this road" with nothing changed
    silently rerouted the party (look bench, 2026-09-23)."""
    from db.travel_model import _cum_distances, _point_at_fraction
    pa = _pa()
    j, legs, idx, halt = _halted_journey()
    hidden = sites.hidden_ids(_conn)
    with _engine_hidden_scope(hidden) as eff_hidden:
        if eff_hidden and _journey_touches_hidden(j, eff_hidden):
            raise HTTPException(status_code=404, detail={
                "reason": "no_target", "message": "That destination is not known."})
        origin = _amend_origin(j, halt)
    offset = float(legs[idx].get("m1") or 0.0)
    cut_f = float(legs[idx].get("f1") or 0.0)
    span = max(1e-9, 1.0 - cut_f)
    full = [[float(p[0]), float(p[1])] for p in (j.get("path") or [])]
    path = []
    if len(full) >= 2:
        cum = _cum_distances(full)
        cut_d = cut_f * cum[-1]
        path = [list(_point_at_fraction(full, cum, cut_f))]
        path += [pt for pt, d in zip(full, cum) if d > cut_d + 1e-9]

    def rel(f):
        return round(max(0.0, (float(f or 0.0) - cut_f) / span), 5)

    ahead = []
    for k, src in enumerate(legs[idx + 1:]):
        leg = dict(src)
        leg["leg"] = k + 1
        leg["m0"] = round(float(src["m0"]) - offset, 1)
        leg["m1"] = round(float(src["m1"]) - offset, 1)
        leg["f0"], leg["f1"] = rel(src.get("f0")), rel(src.get("f1"))
        leg["alternatives"] = [
            {**a, "minute": round(float(a.get("minute") or 0.0) - offset, 1)}
            for a in (src.get("alternatives") or [])
            if not eff_hidden or not _alt_touches_hidden(a, eff_hidden)]
        ahead.append(leg)
    borders = [{**b, "minute": round(float(b.get("minute") or 0.0) - offset, 1)}
               for b in (j.get("borders") or [])
               if float(b.get("minute") or 0.0) > offset + 0.05]
    # The toll bars still ahead, on the same clock (a paid one is behind).
    toll_rows = [{**t, "minute": round(float(t.get("minute") or 0.0) - offset, 1)}
                 for t in (j.get("tolls") or [])
                 if float(t.get("minute") or 0.0) > offset + 0.05]
    warnings = []
    for b in borders:
        if b.get("stance") == "wary":
            warnings.append(f"The border into {b.get('to_name')} is watched — expect questions.")
        elif b.get("stance") == "closed":
            warnings.append(f"{b.get('to_name')} has closed its borders. You may be turned back.")
    party = j.get("party") or {}
    size, in_hand, needed, wall, a_date_s, a_time_s = _amend_ledger(j, halt, ahead, warnings)
    riding = round(sum(float(l["m1"]) - float(l["m0"]) for l in ahead), 1)
    target = pa._node(j["to"]) or (j["to"], j.get("to_name") or j["to"], None, None, None)
    # The nights ahead keep the lodging they were planned with (it rides on
    # each stop, which `leg = dict(src)` carried over untouched).
    from db.journey_runtime import party_cids as _pc_now
    night_views = _night_views(ahead, size, party=_pc_now(j), hints=lodging._party_hints(j))
    trip_cost = _trip_cost(night_views, _toll_rows(toll_rows), size, pa._player()[2] or 0)
    short = _short_warning(trip_cost)
    if short:
        warnings.append(short)
    return {
        "journey": j, "leg_index": idx, "halt": halt, "origin": origin,
        "target": target, "mode": j.get("mode") or "horse",
        "route_pref": j.get("route_pref") if j.get("route_pref") in ROUTE_PREFS else "fastest",
        "via": j.get("via") or None,
        "itinerary": {"legs": ahead, "path": path, "riding_minutes": riding},
        "borders": borders,
        "tolls": toll_rows,
        "party_size": size, "guards": len(party.get("guards") or []),
        "provisions": {"needed": needed, "cap": int(j.get("provision_cap") or 0),
                       "packed": in_hand, "cost_gold": 0,
                       "free_days": travel_model.PROVISION_FREE_DAYS},
        "eta": {"riding_minutes": riding, "wall_minutes": wall,
                "days": max(1, len(ahead)),
                "arrive_date": a_date_s, "arrive_time": a_time_s},
        "lodging": night_views, "trip_cost": trip_cost,
        "warnings": warnings, "errors": [],
        "plan_token": None,
    }


def _amend_preview_payload(plan, current=False):
    """The route planner's preview shape for an amend plan (a new road from
    _build_amend, or the journey's own from _current_road)."""
    pa = _pa()
    within = None
    if plan["target"][2] == "Structure":
        try:
            parent = _engine.get_parent_settlement(plan["target"][0])
            within = parent.get("name") if parent else None
        except Exception:
            within = None
    origin_node = pa._node(plan["origin"]) if plan["origin"] else None
    via_node = pa._node(plan["via"]) if plan["via"] else None
    halt = plan["halt"]
    return {
        "ok": len(plan["errors"]) == 0,
        "trivial": False,
        "amend": {
            "halt": {"type": halt.get("type"), "name": halt.get("name")},
            "origin": {"id": plan["origin"],
                       "name": origin_node[1] if origin_node else plan["origin"]},
            # Tonight is day N of the journey (JourneyBar's "day N of M");
            # the planner numbers the days ahead from N + 1.
            "day": int(plan["leg_index"]) + 1,
            # True: this is the road the party is already on — nothing to take.
            "current": bool(current),
            "via_name": via_node[1] if via_node else None,
        },
        "target": {"id": plan["target"][0], "name": plan["target"][1],
                   "x": plan["target"][3], "y": plan["target"][4],
                   "within": within},
        "mode": plan["mode"],
        "party_size": plan["party_size"],
        "eta": plan["eta"],
        "path": _downsample(plan["itinerary"]["path"]),
        "via": plan["via"],
        "route_pref": plan["route_pref"],
        "legs": [{
            "leg": l["leg"], "road": l["road"],
            "minutes": round(l["m1"] - l["m0"]),
            "f0": l.get("f0"), "f1": l.get("f1"),
            **_leg_banditry(pa._player()[0], l),
            "stop": l["stop"],
            "alternatives": l.get("alternatives") or [],
            "choice": l.get("choice"),
            "hard": bool(l.get("hard")),
            "hard_min": int(l.get("hard_min") or 0),
            "lodging": (plan.get("lodging") or {}).get(i),
        } for i, l in enumerate(plan["itinerary"]["legs"])],
        "borders": plan["borders"],
        "tolls": _toll_rows(plan.get("tolls")),
        "trip_cost": plan.get("trip_cost"),
        "provisions": plan["provisions"],
        "caps": {"guards": plan["guards"]},
        "warnings": plan["warnings"],
        "errors": plan["errors"],
        "horse": (plan.get("journey") or {}).get("horse"),
        "plan_token": plan["plan_token"],
    }


@router.post("/api/travel/plan/amend/preview")
def plan_amend_preview(body: AmendBody):
    """The route planner's preview, in AMEND mode: the same shape as
    /api/travel/plan/preview, for the road from tonight's halt."""
    return _amend_preview_payload(_build_amend(body))


@router.get("/api/travel/plan/amend/current")
def plan_amend_current():
    """Edit route opens here: the road the party is already on, from
    tonight's halt, in the preview's shape with `amend.current` set and no
    plan token — there is nothing to take until the player changes it."""
    return _amend_preview_payload(_current_road(), current=True)


@router.post("/api/travel/plan/amend")
def plan_amend(body: AmendBody):
    """Edit route: take the new road from tonight's halt. The live journey
    keeps its party, guards, provisions, trip_id and mode, tonight's leg and
    the evening's seating exactly as they are, so /api/travel/continue at
    dawn rides the new first leg unchanged."""
    import tick_engine
    from db import journey_runtime
    with _AMEND_LOCK:
        plan = _build_amend(body)
        if plan["errors"]:
            raise HTTPException(status_code=422, detail={
                "reason": "invalid_plan", "message": " ".join(plan["errors"])})
        if body.plan_token and body.plan_token != plan["plan_token"]:
            raise HTTPException(status_code=409, detail={
                "reason": "plan_changed",
                "message": "The road changed since the preview — review it again."})
        j = plan["journey"]
        # The new road's inns are raised now, as a confirm raises a fresh plan's.
        _materialise_halts(plan["itinerary"]["legs"])
        _queue_inn_regulars(plan["itinerary"]["legs"], "inn halt re-booked")
        journey_runtime.splice_new_road(j, plan["itinerary"], plan["borders"],
                                        plan["target"][0], via=plan["via"])
        j["route_pref"] = plan["route_pref"]   # the next Edit route opens on it
        tick_engine.register_journey(j)
    to_name = plan["target"][1]
    _prestaff_destination(plan["target"][0], f"road changed for {to_name}")
    return {
        "ok": True,
        "trip_id": j.get("trip_id"),
        "message": f"The road is changed — at first light the party rides for {to_name}.",
        "eta": plan["eta"],
        "journey": travel_status()["journey"],
    }


@router.get("/api/travel/live_route")
def travel_route(since: Optional[str] = None):
    """The live journey as the WORLD MAP draws it (playtest 2026-09-23: "once
    on the trip, there is no longer any marker on the map"). Small on
    purpose: the road downsampled for drawing, each day's arc-length
    fractions and its night's stop, and the party's fraction. `rev` names the
    road; a caller that passes it back as `since` gets only the moving parts
    while the road is unchanged (the map asks on every tick)."""
    from db.journey_runtime import party_frac
    j = _player_journey()
    if not j:
        return {"route": None}
    hidden = sites.hidden_ids(_conn)
    if hidden:
        with _engine_hidden_scope(hidden) as eff_hidden:
            if _journey_touches_hidden(j, eff_hidden):
                return {"route": None}
    legs = [{"leg": l.get("leg"), "f0": l.get("f0"), "f1": l.get("f1"),
             "stop": {k: (l.get("stop") or {}).get(k) for k in ("type", "name", "x", "y")}}
            for l in (j.get("itinerary") or [])]
    full = j.get("path") or []
    sig = json.dumps([j.get("trip_id"), j.get("to"), len(full), legs],
                     sort_keys=True, default=str)
    rev = f"r{zlib.crc32(sig.encode('utf-8')) & 0xFFFFFFFF:08x}"
    out = {"trip_id": j.get("trip_id"), "rev": rev,
           "state": j.get("state", "riding"),
           "leg_index": int(j.get("leg_index", 0) or 0),
           "frac": party_frac(j)}
    if since != rev:
        path = _downsample(full)
        end = path[-1] if path else None
        to_node = _pa()._node(j["to"])
        out["path"] = path
        out["legs"] = legs
        out["to"] = {"id": j["to"], "name": to_node[1] if to_node else j["to"],
                     "x": end[0] if end else None, "y": end[1] if end else None}
    return {"route": out}


# ---------------------------------------------------------------------------
# Ride invitations (travel epic M6): companions are ASKED, not packed.
# ---------------------------------------------------------------------------

def _name_of_char(cid):
    r = _conn.execute("MATCH (c:Character {id: $id}) RETURN c.name",
                      {"id": cid})
    row = r.get_next() if r.has_next() else None
    return (row[0] if row else None) or "someone"


def invite_riders():
    """Each named companion of the standing plan gets a priority
    in-character turn (the idle summons lane, kind 'ride') to accept or beg
    off before departure. Guards and servants obey; it is the COMPANIONS
    who are asked. Never a dice roll — the decision IS the mechanic."""
    p = _load_pending()
    if not p:
        return 0
    row = p["row"]
    comps = list((row.get("party") or {}).get("companions") or [])
    if not comps:
        return 0
    from db import idle_engine as ie
    now = _abs_now()
    when = (("at dusk" if p.get("depart") == "dusk" else "at first light")
            if now < p["depart_at"] else "at once")
    days = int(p.get("eta_days") or 1)
    hush = (" — and quietly; the trip is not common knowledge"
            if p.get("secret") else "")
    line = (f"Ride with me to {p.get('to_name') or 'distant parts'} — we "
            f"muster {when}; some {days} day{'s' if days != 1 else ''} on "
            f"the road{hush}.")
    # The docstring's law, made real (valet epic): guards and servants OBEY.
    # A bound page/handmaid is never asked — their yes is written in.
    try:
        from db import valet_engine
        obeys = valet_engine.bound_servants_of(_conn, comps, row["char_id"])
    except Exception:
        obeys = set()
    # THE PARTY THAT RODE OUT WITH HIM RIDES BACK WITH HIM (Living Towns,
    # 2026-11-10). The asking below is an idle summons, answered by the actor
    # loop, and that loop does not run in a town, a village or at an inn: a
    # companion asked there never answered, stayed "awaiting", and was left
    # behind at set-out. Away from any castle, whoever came with him on his
    # last trip is already of the party. (In a castle the lane runs, and she is
    # asked as before.)
    try:
        import tick_engine as _te_ir
        import move_engine as _me_ir
        _lt = _last_trip() or {}
        _to = _lt.get("to")
        _locs = _te_ir._get_locations() if _te_ir._get_locations else {}
        _here = _locs.get(row["char_id"])
        if (_to and _here
                and _me_ir._first_of_types(_here, ("Fortification",), 4) is None
                and (_me_ir.outdoor_of(_here) or _here) == (_me_ir.outdoor_of(_to) or _to)):
            _rode = set((_lt.get("companions") or []) + (_lt.get("knights") or [])
                        + (_lt.get("guards") or []))
            obeys = set(obeys) | {c for c in comps if c in _rode}
    except Exception as _e_ir:
        print(f"[travel] return party commitment skipped: {_e_ir}")
    if obeys:
        p.setdefault("answers", {})
        for cid in obeys:
            p["answers"][cid] = "yes"
        _save_pending(p)
    for cid in comps:
        if cid in obeys:
            continue
        ie._note(cid)["summons"] = {
            "kind": "ride", "errand_id": None,
            "principal_cid": row["char_id"],
            "principal_name": row.get("char_name") or "the lord",
            "page_name": None, "line": line,
            "ride": {"to_name": p.get("to_name"), "days": days,
                     "secret": bool(p.get("secret")),
                     "trip_id": p.get("trip_id")},
            "asked_min": now}
    return len(comps)


# A decliner's word comes back by a runner, taking about as long as her own
# walk to the muster would have: the room count, never fewer than this.
RUNNER_HOPS_MIN = 2
RUNNER_HOPS_CAP = 30      # a path longer than this is counted as this


def _hops_to_muster(p, cid):
    """How many rooms lie between her and the muster: idle_engine._first_step
    (the goto lane's own door-path BFS) walked one step at a time, so no new
    graph walk. At least RUNNER_HOPS_MIN. With no door path to follow (an
    outdoor fort-node muster, no live location) the count is the same 2..6
    hash stagger a walk-free arrival takes (_walk_free_due)."""
    import tick_engine
    from db import idle_engine as ie
    node = (p.get("muster") or {}).get("node")
    locs = tick_engine._get_locations() if tick_engine._get_locations else {}
    cur = locs.get(cid)
    hops = 0
    reached = bool(cur) and cur == node
    while cur and node and not reached and hops < RUNNER_HOPS_CAP:
        step = ie._first_step(_conn, cur, node)
        if not step:
            break
        cur = step
        hops += 1
        reached = cur == node
    if not reached and hops < RUNNER_HOPS_CAP:
        h = zlib.crc32(f"{cid}|{p.get('trip_id') or ''}|runner".encode())
        hops = MUSTER_ARRIVE_PULSES_MIN + h % MUSTER_ARRIVE_PULSES_SPAN
    return max(RUNNER_HOPS_MIN, hops)


def on_ride_answer(cid, accepted, line, events, now_min):
    """A companion's answer to the ride invitation (idle summons lane).

    HER ANSWER REACHES THE LORD IN PERSON, NEVER AS A TOAST. It used to be
    appended to `events` the instant she decided — "(Tofa will ride with
    you...)" from across the castle, which the lord had no way to know
    (playtest 2026-09-23), and the user's standing rule is that there are no
    notifications. Nothing is appended to `events` now (the parameter stays
    for the summons lane's call). Instead:

      * yes — the answer, the minute (answered_at) and her line are stored;
        she walks to the muster (_gather_muster), and the muster panel shows
        her words when she ARRIVES and says them (_muster_states).
      * no  — she is pruned from the party as ever, and recorded in
        p["declined"][cid] = {line, word_at_min, hops}: a runner brings her
        words back, taking about as long as her own walk would have
        (_hops_to_muster). Until that word lands — the persisted minute or
        the in-memory pulse deadline (_runner_ticks), whichever first — the
        panel still shows her as sent for."""
    p = _load_pending()
    if not p:
        return
    row = p["row"]
    comps = list(row["party"].get("companions") or [])
    if cid not in comps:
        return
    _muster_memory(p)
    # The panel keeps each companion's row where the lord first saw it: a
    # decliner's row must not jump the moment she answers (that would tell
    # him before her runner does).
    p.setdefault("asked_order", comps)
    p.setdefault("answers", {})
    p["answers"][cid] = "yes" if accepted else "no"
    line = (line or "").strip() or None
    if accepted:
        # The muster counts her walk-free arrival from this minute, not from
        # the hour the muster formed (_muster_due).
        try:
            p.setdefault("answered_at", {})[cid] = int(now_min)
        except (TypeError, ValueError):
            pass
        if line:
            p.setdefault("answer_lines", {})[cid] = line
    else:
        row["party"]["companions"] = [c for c in comps if c != cid]
        hops = _hops_to_muster(p, cid)
        try:
            said_at = int(now_min)
        except (TypeError, ValueError):
            said_at = _abs_now()
        p.setdefault("declined", {})[cid] = {
            "line": line, "word_at_min": said_at + hops, "hops": hops}
        from db import idle_engine as ie
        _runner_ticks[cid] = ie._pulse_tick["n"] + hops
    _save_pending(p)


def _resolve_ride_answers(p, row, pid):
    """At set-out, anyone still weighing the ask answers NOW — the same
    regard-weighted brain the lane's understudy uses — and decliners stay
    home. Returns the pruned cids (for the departure memory)."""
    from db import idle_engine as ie
    answers = p.get("answers") or {}
    keep, pruned = [], []
    for cid in list(row["party"].get("companions") or []):
        note = ie._notes.get(cid) or {}
        if (note.get("summons") or {}).get("kind") == "ride":
            note.pop("summons", None)  # the question is withdrawn — you ride now or never
        a = answers.get(cid)
        if a is None:
            relations = {
                "opinion": ie._rel_score(_conn, cid, pid, "OPINION_OF"),
                "trust": ie._rel_score(_conn, cid, pid, "TRUST_OF"),
                "fear": ie._rel_score(_conn, cid, pid, "FEAR_OF")}
            a = ("yes" if ie.summons_answer(
                relations, cid, p.get("trip_id") or "ride") else "no")
        (keep if a == "yes" else pruned).append(cid)
    row["party"]["companions"] = keep
    return pruned


def _clear_ride_summons(row):
    """A cancelled or lapsed muster withdraws its invitations."""
    try:
        from db import idle_engine as ie
        for cid in (row.get("party") or {}).get("companions") or []:
            n = ie._notes.get(cid) or {}
            if (n.get("summons") or {}).get("kind") == "ride":
                n.pop("summons", None)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# The muster — a planned trip waits for the lord at the courtyard.
# ---------------------------------------------------------------------------

def check_pending_trip(events):
    """Reminder + lapse for the standing plan; called from the tick pass.
    A muster nobody joins for a full day quietly disbands (gold refunded)."""
    p = _load_pending()
    if not p:
        return
    now = _abs_now()
    if now > p["depart_at"] + 1440:
        _refund_pending(p)
        _clear_ride_summons(p.get("row") or {})
        _save_pending(None)
        # By mouth, not a toast (2026-09-23): his page — else whoever of the
        # house is free where the muster stood — comes to tell him.
        try:
            from db import word
            from db.household_generator import page_of
            pid_d = (p.get("row") or {}).get("char_id")
            mname = (p.get("muster") or {}).get("name") or "the muster"
            word.send_word(
                _conn, facts=[f"The party waited a day and a night at "
                              f"{mname} for the lord to set out, and has "
                              f"disbanded; the road goes unridden and the "
                              f"coin laid out for it is back in the "
                              f"coffers."],
                subjects=[], scope=word.HERE, kind="muster_disbanded",
                origin_id=(p.get("muster") or {}).get("node"),
                bearer=page_of(_conn, pid_d) if pid_d else None,
                at_minute=int(p["depart_at"]) + 1440)
        except Exception as exc:
            print(f"[travel] word of the disbanded muster skipped: {exc}")
        return
    if now >= p["depart_at"] and not p.get("reminded"):
        p["reminded"] = True
        _save_pending(p)
        # The word comes by mouth, not toast (travel epic M5): the player's
        # page walks to them and says it. No page free to carry it — no
        # reminder at all; the HUD's pending chip still shows the standing
        # state, but the living nudge is the page's to give.
        # NO CANNED WORDS (2026-09-23): the page is given the FACT and says
        # it in his own voice (the opening writer, through `why`).
        try:
            from db import errand_engine
            errand_engine.page_reminder(
                _conn, events, p["row"]["char_id"], None,
                why=(f"The lord's party stands mustered in "
                     f"{p['muster']['name']}; they wait on the lord to set "
                     f"out."))
        except Exception as exc:
            print(f"[travel] page reminder skipped: {exc}")
    _gather_if_mustered(p, now)


def _gather_if_mustered(p, now):
    """The gathering half of check_pending_trip, behind its own tests: a plan
    stands, its hour has come, and it has not lapsed. ONE helper for both
    callers — the clock path (check_pending_trip, on every advance) and the
    idle pulse (pulse_gather) — so the two can never disagree about when a
    party gathers. Returns (placed, walking), the cids _gather_muster moved."""
    if not p:
        return [], []
    try:
        depart = int(p.get("depart_at") or 0)
    except (TypeError, ValueError):
        return [], []
    # The lapse itself (refund, the disband line) stays the clock path's: a
    # pulse buys no time, so it can never be the thing that runs a day out.
    if now < depart or now > depart + 1440:
        return [], []
    try:
        return _gather_muster(p, now)
    except Exception as exc:
        print(f"[travel] muster gathering skipped: {exc}")
        return [], []


def pulse_gather():
    """The muster gathers on the idle pulse too (playtest 2026-09-23: "the
    muster only progressed when I clicked A minute"). The walks and the
    walk-free placements used to run only when the GAME clock moved, and the
    lord standing at the gate with nothing to do spent none — so his party
    never came. main.idle_pulse calls this BEFORE idle_engine.pump, where the
    pump lock is free (_gather_muster takes it with a short timeout and skips
    the pass if it cannot) and so that pump's goto lane steps a walker the
    same pulse she sets out. Moves NO clock: every deadline it can reach on
    a pulse is an in-memory pulse count (_walk_free_due). Returns True when
    anyone was placed or set walking."""
    p = _load_pending()
    if not p:
        return False
    placed, walking = _gather_if_mustered(p, _abs_now())
    return bool(placed or walking)


# The party ASSEMBLES at the muster (playtest 2026-09-22: "my group was not
# waiting for me" — the muster was a word in the pending JSON and nobody
# moved). Guards and every companion who has said yes walk to the muster the
# moment it stands, and are held there until the lord sets out, cancels, or
# the muster lapses. Unanswered companions are NOT walked (they are still
# deciding under the summons hold, and a decliner must not be seen packing);
# they join the moment their yes lands, or are resolved at set-out.
_muster_walked = {}   # trip_id -> cids already sent walking once

# A soul no walk can bring (an outdoor fort-node muster has no door path)
# still comes in her own time, not in the frame the muster forms: a few game
# minutes each, staggered by a hash of who and which trip — never the world
# RNG — so the lord standing at the gate watches his party gather (the
# muster panel lists who is still on the way). 4..15 minutes.
MUSTER_ARRIVE_MIN = 4
MUSTER_ARRIVE_SPAN = 12
# ...and the same arrival on the PULSE, for a lord who spends no minutes: a
# game-minute deadline never elapses while the clock stands, so a soul no walk
# could bring stood in the keep for as long as he waited at the gate. 2..6
# pulses, staggered by the same kind of hash; whichever deadline runs out
# first brings her (idle_engine._elapsed's dual-clock law).
MUSTER_ARRIVE_PULSES_MIN = 2
MUSTER_ARRIVE_PULSES_SPAN = 5

# LIVE-ONLY muster bookkeeping, one trip at a time (_muster_memory clears it
# when the plan changes). Pulse ticks are an in-memory metronome
# (idle_engine._pulse_tick) and never reach Kuzu; a restart simply re-arms
# each deadline from the pulse it next sees.
_muster_came_from = {}      # cid -> Structure id she left for the muster
_muster_fallback_tick = {}  # cid -> pulse tick her walk-free arrival is due
_runner_ticks = {}          # cid -> pulse tick a decliner's word reaches him
_muster_mem_trip = {"id": None}


def _muster_memory(p):
    """Scope the live-only muster dicts to THIS plan: a new trip starts clean,
    so a soul's door or deadline from an old muster never leaks into the next."""
    tid = (p or {}).get("trip_id") or ""
    if _muster_mem_trip["id"] != tid:
        _muster_came_from.clear()
        _muster_fallback_tick.clear()
        _runner_ticks.clear()
        _muster_mem_trip["id"] = tid


def muster_came_from(place=None, now_min=None):
    """{cid: structure id} — where each soul of the standing muster was when
    the gathering first read her, before anything moved her, unioned with
    outdoor threshold crossings (`thresholds.came_from`) for `place` (or the
    standing muster's node when omitted). The muster stamp stays the first
    source (it is earlier than any crossing). The grounds painter (world_api's
    /life) hands it to the client so a soul new to the grounds walks out of
    that building's door instead of appearing on her spot."""
    out = {}
    p = _load_pending()
    if p and (p.get("trip_id") or "") == _muster_mem_trip["id"]:
        out = {c: s for c, s in _muster_came_from.items() if s}
    target = place or ((p or {}).get("muster") or {}).get("node")
    if target:
        try:
            from db import thresholds as _thr_cf
            for c, s in _thr_cf.came_from(target, now_min=now_min).items():
                out.setdefault(c, s)
        except Exception as exc:
            print(f"[muster] thresholds came_from skipped: {exc}")
    return out


def _structure_of_loc(loc_id):
    """The Structure a soul standing at `loc_id` is inside: a room's parent by
    CONTAINS (LOCATED_IN does not nest), the node itself when it IS a
    structure, None for an outdoor node or anything unreadable."""
    if not loc_id:
        return None
    try:
        r = _conn.execute("MATCH (l:LocationNode {id: $id}) RETURN l.type",
                          {"id": loc_id})
        typ = r.get_next()[0] if r.has_next() else None
        if typ == "Structure":
            return loc_id
        if typ != "Room":
            return None
        r = _conn.execute(
            "MATCH (s:LocationNode)-[:CONTAINS]->(l:LocationNode {id: $id}) "
            "WHERE s.type = 'Structure' RETURN s.id ORDER BY s.id LIMIT 1",
            {"id": loc_id})
        return r.get_next()[0] if r.has_next() else None
    except Exception:
        return None


def _walk_free_due(p, cid, now):
    """Has a soul no walk can bring reached the muster by now? Two deadlines,
    the first to run out wins: the persisted GAME minute (_muster_due), for a
    lord who spends time, and an in-memory PULSE deadline armed the first time
    this is asked for her, for one who stands still."""
    if now >= _muster_due(p, cid):
        return True
    from db import idle_engine as ie
    n = ie._pulse_tick["n"]
    dl = _muster_fallback_tick.get(cid)
    if dl is None:
        h = zlib.crc32(f"{cid}|{p.get('trip_id') or ''}|pulse".encode())
        dl = n + MUSTER_ARRIVE_PULSES_MIN + h % MUSTER_ARRIVE_PULSES_SPAN
        _muster_fallback_tick[cid] = dl
    return n >= dl


def _talking_cids():
    """Souls in a conversation right now: a background scene between two of
    them, or the lord's own parley. The gathering never moves them — a soul
    he is talking with at the muster stays at his side, and one he walked
    off with is not yanked back to the gate mid-sentence."""
    out = set()
    try:
        from parley_session import busy_cids
        out |= set(busy_cids())
    except Exception:
        pass
    try:
        import move_engine
        if move_engine._get_parley is not None:
            out |= set(move_engine._get_parley() or ())
    except Exception:
        pass
    return out


def _muster_due(p, cid):
    """The absolute game minute this soul reaches the muster when nobody
    walks her there: counted from the hour the muster stands, or from her
    yes if that landed later (on_ride_answer stamps it)."""
    start = int(p.get("depart_at") or 0)
    said = (p.get("answered_at") or {}).get(cid)
    if said is not None:
        try:
            start = max(start, int(said))
        except (TypeError, ValueError):
            pass
    h = zlib.crc32(f"{cid}|{p.get('trip_id') or ''}".encode())
    return start + MUSTER_ARRIVE_MIN + h % MUSTER_ARRIVE_SPAN


def _muster_party(p):
    """The souls who stand at the muster: guards, knights, and companions who
    said yes. Declined companions are already pruned from the row."""
    row = p.get("row") or {}
    party = row.get("party") or {}
    answers = p.get("answers") or {}
    out = list(party.get("guards") or []) + list(party.get("knights") or [])
    out += [c for c in (party.get("companions") or [])
            if answers.get(c) == "yes"]
    return out


def muster_hold_cids():
    """Souls standing at (or walking to) a muster that stands NOW — folded
    into idle_engine.spoken_for_cids so the castle rota does not reclaim
    them while the lord takes his time crossing the keep."""
    p = _load_pending()
    if not p:
        return set()
    try:
        if _abs_now() < p["depart_at"]:
            return set()
    except Exception:
        return set()
    return set(_muster_party(p))


def _gather_muster(p, now):
    """Send the standing party to the muster: one walk each (the goto lane,
    so they cross the keep on their own feet), then direct placement for
    anyone the walk cannot bring (an outdoor fort-node muster has no door
    path, a soul with no live location, a walk that gave up) — once her
    arrival is due on the game clock OR the pulse (_walk_free_due), never
    sooner. Souls in a conversation are left in it. Idempotent — runs on
    every clock advance AND every idle pulse while the muster stands.
    Returns (placed, walking)."""
    if not _set_room:
        return [], []
    import tick_engine
    from db import idle_engine as ie
    node = (p.get("muster") or {}).get("node")
    if not node:
        return [], []
    _muster_memory(p)
    locs = tick_engine._get_locations() if tick_engine._get_locations else {}
    busy = _talking_cids()
    walked = _muster_walked.setdefault(p.get("trip_id") or "", set())
    mname = (p.get("muster") or {}).get("name") or "the muster"
    placed, walking = [], []
    # The pump lock guards the idle notes; never block the clock on it —
    # the next advance tries again.
    if not ie._PUMP_LOCK.acquire(timeout=0.25):
        return [], []
    try:
        for cid in _muster_party(p):
            here = locs.get(cid)
            if here == node:
                continue
            # Where she comes FROM, read before anything moves her: the
            # grounds walk her out of that building's door (world_api /life).
            if here and cid not in _muster_came_from:
                _muster_came_from[cid] = _structure_of_loc(here)
            if cid in busy:
                continue
            g = (ie._notes.get(cid) or {}).get("goto")
            if g and g.get("dest") == node:
                continue  # already on the way
            if cid not in walked and here:
                walked.add(cid)
                res = ie._begin_goto(_conn, None, cid,
                                     _name_of_char(cid), node, mname,
                                     locs, now)
                if res == "goto:begin":
                    # THE FIRST STEP OUT OF THE DOORWAY, re-armed exactly as
                    # idle_engine.depart_after_parley does it: _begin_goto
                    # stamps this minute and this pulse as already stepped,
                    # so on a clock pass (or with no pump after us) the walk
                    # would stand in the doorway for one more moment.
                    ng = (ie._notes.get(cid) or {}).get("goto")
                    if ng:
                        ng["last_step_min"] = now - 1
                        ng["last_step_tick"] = ie._pulse_tick["n"] - 1
                    walking.append(cid)
                    continue
                if res == "goto:errand_busy":
                    continue  # the errand owns his feet; placed next pass
            if not _walk_free_due(p, cid, now):
                continue  # still on her way; a later pass brings her
            _set_room(cid, node)
            placed.append(cid)
    finally:
        ie._PUMP_LOCK.release()
    if placed or walking:
        print(f"[travel] muster at {mname} ({node}): walking {walking}, "
              f"placed {placed}")
    if placed:
        try:
            ie.mark_moved()
        except Exception:
            pass
    return placed, walking


def _runner_word_in(cid, d, now):
    """Has a decliner's word reached the muster? The persisted game minute or
    the in-memory pulse deadline, whichever runs out first. A deadline lost
    to a restart is re-armed from the pulse it next sees (pulse ticks never
    reach Kuzu)."""
    try:
        if now >= int(d.get("word_at_min") or 0):
            return True
    except (TypeError, ValueError):
        return True
    from db import idle_engine as ie
    n = ie._pulse_tick["n"]
    dl = _runner_ticks.get(cid)
    if dl is None:
        try:
            hops = max(RUNNER_HOPS_MIN, int(d.get("hops") or 0))
        except (TypeError, ValueError):
            hops = RUNNER_HOPS_MIN
        dl = n + hops
        _runner_ticks[cid] = dl
    return n >= dl


def _muster_states(p):
    """[(cid, is_guard, state, line)] for every soul of the party, guards
    first — the TECHNICAL states, before any name is masked:

      "arrived"    standing at the muster node (the same test _gather_muster
                   uses)
      "awaiting"   a companion who has not answered the ask — or one who
                   begged off whose runner has not yet brought the word
      "declined"   a companion who begged off, once her word has come
      "held"       caught in a conversation elsewhere
      "on_the_way" coming, not here yet

    `line` rides only where the lord has HEARD it: an "arrived" companion's
    answer (she says it in person) and a "declined" one's (the runner's
    report). A yes still on her way carries none. _muster_status dresses
    these for the panel; muster_pulse_changed compares them pulse to pulse."""
    import tick_engine
    _muster_memory(p)
    row = p.get("row") or {}
    party = row.get("party") or {}
    guards = list(party.get("guards") or [])
    knights = list(party.get("knights") or [])
    comps = list(party.get("companions") or [])
    declined = p.get("declined") or {}
    # Companions in the order the lord first saw them, decliners in their
    # own places (on_ride_answer's asked_order), then any newcomer.
    asked = [c for c in (p.get("asked_order") or [])
             if c in comps or c in declined]
    order = asked + [c for c in comps if c not in asked] \
        + [c for c in declined if c not in asked and c not in comps]
    sworn = guards + [c for c in knights if c not in guards]
    ids = sworn + [c for c in order if c not in sworn]
    if not ids:
        return []
    node = (p.get("muster") or {}).get("node")
    answers = p.get("answers") or {}
    said = p.get("answer_lines") or {}
    locs = tick_engine._get_locations() if tick_engine._get_locations else {}
    busy = _talking_cids()
    guard_set = set(guards)
    sworn_set = set(sworn)
    now = _abs_now() if declined else 0
    out = []
    for cid in ids:
        is_guard = cid in guard_set
        is_sworn = cid in sworn_set
        line = None
        if not is_sworn and cid in declined and cid not in comps:
            d = declined[cid] or {}
            if _runner_word_in(cid, d, now):
                state, line = "declined", (d.get("line") or None)
            else:
                state = "awaiting"
        elif not is_sworn and answers.get(cid) != "yes":
            state = "awaiting"
        elif node and locs.get(cid) == node:
            state = "arrived"
            if not is_sworn:
                line = said.get(cid) or None
        elif cid in busy:
            state = "held"
        else:
            state = "on_the_way"
        out.append((cid, is_guard, state, line))
    return out


_muster_sig = {"v": None}


def muster_pulse_changed():
    """Did anything the muster panel shows change since the last pulse asked?
    main.idle_pulse reports it as `muster`, and the client's muster panel
    re-reads /api/travel/pending on it — the clock that used to prompt that
    re-read no longer moves while the party gathers. Compares the technical
    states only: one pending read and the live map, no names, no masking."""
    p = _load_pending()
    sig = None
    if p:
        try:
            if _abs_now() >= int(p.get("depart_at") or 0):
                sig = (p.get("trip_id"), tuple(_muster_states(p)))
        except Exception:
            sig = None
    changed = sig != _muster_sig["v"]
    _muster_sig["v"] = sig
    return changed


def _muster_status(p, pid):
    """Who the lord waits on at the muster — one row per living soul in the
    party, and one per companion who begged off: {id, name, role, guard,
    state[, line]}. `state` and `line` are _muster_states' technical ones —
    "arrived", "awaiting", "declined", "held" or "on_the_way" — and the panel
    decides what of them the lord can know.

    Names obey the planner's fog exactly (_seat_companions): family and the
    souls whose names he has learned by name, everyone else by what he can
    see of them (perceived_npc) — a guard he never asked the name of is "a
    guard". The waiting panel shows these rows and nothing else."""
    from db.masked_presence import station_role as _sr
    from db.name_knowledge import named_set, perceived_npc

    states = _muster_states(p)
    ids = [cid for cid, _g, _s, _l in states]
    if not ids:
        return []
    info = {}
    res = _conn.execute(
        "MATCH (c:Character) WHERE c.id IN $ids "
        "AND coalesce(c.is_dead, false) = false "
        "RETURN c.id, c.name, c.roles", {"ids": ids})
    while res.has_next():
        r = res.get_next()
        info[r[0]] = (r[1] or "someone", [str(x) for x in (r[2] or [])])
    pa = _pa()
    try:
        fam = pa._family_of(pid)
        fam_ids = pa._family_ids(fam)
    except Exception:
        fam, fam_ids = {}, set()
    relation = {}
    for label in _RELATION_ORDER:
        for fcid, _n in (fam.get(label) or []):
            relation.setdefault(fcid, label)
    named = named_set(_conn, pid)  # None = fail-open (pre-feature world)
    from db import lieges as _lieges
    _ttiers = _lieges.top_tiers_of(_conn, ids)
    out = []
    for cid, is_guard, state, line in states:
        if cid not in info:
            continue  # the dead do not muster (set-out prunes them too)
        name, roles = info[cid]
        known = cid in fam_ids or named is None or cid in named
        shown = perceived_npc(_conn, pid, cid, name, roles=roles,
                              known=known, fam_ids=fam_ids)["name"]
        entry = {
            "id": cid, "name": shown,
            "role": relation.get(cid) or ("Guard" if is_guard
                                          else _sr(roles, "Courtier",
                                                   title_tier=_ttiers.get(cid))),
            "guard": is_guard, "state": state,
        }
        if line:
            entry["line"] = line    # said in person, or brought by her runner
        out.append(entry)
    return out


def _end_muster_walks(p, cids):
    """Anyone still walking to this muster stops: the party they were going
    to join has ridden without them, or stood down. Best-effort — a walk
    left running only brings a soul to an empty courtyard."""
    node = (p.get("muster") or {}).get("node")
    if not node or not cids:
        return
    try:
        from db import idle_engine as ie
        if not ie._PUMP_LOCK.acquire(timeout=1.0):
            return
        try:
            now = _abs_now()
            for cid in cids:
                g = (ie._notes.get(cid) or {}).get("goto")
                if g and g.get("dest") == node:
                    ie._end_goto(_conn, cid, now)
        finally:
            ie._PUMP_LOCK.release()
    except Exception as exc:
        print(f"[travel] muster walks not ended: {exc}")


def muster_spot_cids(node_id):
    """The souls standing at the lord's muster on this OUTDOOR node right
    now — the grounds painter (world_api's life endpoint) gathers them at
    the gate instead of scattering them down the tracks. Empty unless a
    node muster stands here and its hour has come."""
    p = _load_pending()
    if not p or not node_id:
        return set()
    m = p.get("muster") or {}
    if m.get("kind") != "node" or m.get("node") != node_id:
        return set()
    try:
        if _abs_now() < p["depart_at"]:
            return set()
        import tick_engine
        locs = (tick_engine._get_locations()
                if tick_engine._get_locations else {})
    except Exception:
        return set()
    return {cid for cid in _muster_party(p) if locs.get(cid) == node_id}


def trip_word(viewer_cid, hidden=None):
    """What this soul knows of the lord's planned journey — one line for a
    prompt, or None. A public plan is keep talk from the moment it is made;
    a trip kept under wraps is known only to those riding in it."""
    p = _load_pending()
    if not p:
        return None
    row = p.get("row") or {}
    party = set([row.get("char_id")]
                + list((row.get("party") or {}).get("companions") or [])
                + list((row.get("party") or {}).get("knights") or [])
                + list((row.get("party") or {}).get("guards") or []))
    if p.get("secret") and viewer_cid not in party:
        return None
    if hidden is None:
        hidden = sites.hidden_ids(_conn)
    if hidden:
        with _engine_hidden_scope(hidden) as eff_hidden:
            if (_journey_touches_hidden(row, eff_hidden)
                    or _is_hidden_id((p.get("muster") or {}).get("node"), eff_hidden)):
                return None
    to_name = p.get("to_name") or "distant parts"
    when = (("at dusk" if p.get("depart") == "dusk" else "at first light")
            if _abs_now() < p["depart_at"]
            else "the moment the lord joins the muster")
    hush = (" You ride in that party — and the trip is NOT common knowledge; "
            "keep it from those outside it." if p.get("secret") else "")
    return (f"The lord has a journey planned to {to_name} — the party rides "
            f"{when}.{hush}")


def _refund_pending(p):
    cost = int(p.get("gold_cost") or 0)
    if cost > 0:
        pid = (p.get("row") or {}).get("char_id")
        try:
            if pid:
                r = _conn.execute(
                    "MATCH (c:Character {id: $id}) RETURN coalesce(c.is_dead, false)",
                    {"id": pid})
                if r.has_next() and bool(r.get_next()[0]):
                    r2 = _conn.execute(
                        "MATCH (c:Character) WHERE 'Player' IN c.roles "
                        "AND coalesce(c.is_dead, false) = false "
                        "RETURN c.id ORDER BY c.id LIMIT 1")
                    pid = r2.get_next()[0] if r2.has_next() else None
        except Exception:
            pass
        if pid:
            purse.transfer(_conn, None, (purse.CHAR, pid), cost,
                           why="provisions refund")
    draw = p.get("barn_draw")
    fort_id = p.get("barn_fort") or (draw.get("fort_id") if isinstance(draw, dict) else None)
    if not fort_id:
        pid = (p.get("row") or {}).get("char_id")
        if pid:
            try:
                r = _conn.execute(
                    "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) "
                    "RETURN t.id ORDER BY t.id LIMIT 1", {"p": pid})
                if not r.has_next():
                    r = _conn.execute(
                        "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                        "WHERE 'Player' IN c.roles "
                        "RETURN t.id ORDER BY t.id LIMIT 1")
                if r.has_next():
                    from db import finance_engine
                    fort_id = finance_engine._seat_fort(_conn, r.get_next()[0])
            except Exception:
                fort_id = None
    pd = int(draw.get("pd") or 0) if isinstance(draw, dict) else int(draw or 0)
    goods = (draw.get("goods") if isinstance(draw, dict) else None) or p.get("barn_goods")
    if fort_id and (pd > 0 or goods):
        try:
            from db import econ as _econ
            st = _econ.load(_conn)
            if goods and isinstance(goods, dict):
                for g, u in sorted(goods.items()):
                    if float(u or 0.0) > 0:
                        _econ.barn_give(st, fort_id, g, float(u))
            elif pd > 0:
                _econ.barn_give(st, fort_id, "grain_sack", float(pd) / 25.0)
            new_larder = _econ.barn_food_pd(st, fort_id)
            _conn.execute("MATCH (l:LocationNode {id: $id}) SET l.larder = $v",
                          {"id": fort_id, "v": int(new_larder)})
            _econ.save(_conn, st)
        except Exception as exc:
            print(f"[travel] barn refund skipped: {exc}")


def clear_dead_player_travel(conn=None, keep=()):
    """Clear the dead lord's standing pending_trip (refunding provisions and
    barn draw), withdraw any ride summons, and clear last_trip (heir epic A3).

    `keep`: souls NOT to send home with the rest of his company (the heir: bring_home
    owns where he goes)."""
    global _conn
    prev_conn = _conn
    if conn is not None:
        _conn = conn
    try:
        if _conn is None:
            return
        p = _load_pending()
        if p:
            _refund_pending(p)
            _clear_ride_summons(p.get("row") or {})
            _end_muster_walks(p, _muster_party(p))
            _muster_walked.pop(p.get("trip_id") or "", None)
            _save_pending(None)
        try:
            from db import idle_engine as ie
            for _cid, n in list((ie._notes or {}).items()):
                if isinstance(n, dict) and (n.get("summons") or {}).get("kind") == "ride":
                    n.pop("summons", None)
        except Exception:
            pass
        # HIS COMPANY GOES HOME (Living Towns review, 2026-11-09). In a town, or at another
        # lord's castle, the anchors of the souls who rode in with him travelled with them
        # (journey_runtime.last_trip_company); wiping last_trip alone left them standing there
        # for ever, with nothing to say whose company they had been. Before the wipe each takes
        # the road home (ride_home: it refuses one already home, on a road, or not at liberty,
        # so a lord who died under his own roof sends nobody anywhere).
        try:
            from db import journey_runtime as _jr_dead, ride_home as _rh_dead
            _to_dead, _cids_dead = _jr_dead.last_trip_company(_conn)
            # (review 2026-11-10) last_trip is written on ARRIVAL: a lord who dies on the
            # road still carries his previous arrival's company in it. So only a soul who
            # is STILL at that place is sent, and never one riding in any party: his own
            # column is heir_travel.convert_dead_party's, and a knight in it is on no
            # journey of his own, so can_send_home alone would have sent him twice.
            import tick_engine as _te_dead
            _riding_dead = set(_jr_dead.travelling_cids(_te_dead._load_journeys()) or ())
            for _c in sorted(c for c in (_cids_dead or ()) if c not in set(keep or ())):
                try:
                    if _c in _riding_dead:
                        continue
                    _a_dead = _conn.execute(
                        "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
                        "RETURN l.id ORDER BY l.id", {"id": _c})
                    _anchor_dead = _a_dead.get_next()[0] if _a_dead.has_next() else None
                    if not _anchor_dead or _jr_dead._place_above(_conn, _anchor_dead) != (
                            _jr_dead._place_above(_conn, _to_dead) or _to_dead):
                        continue
                    if _rh_dead.can_send_home(_conn, _c)[0]:
                        _rh_dead.send_home(_conn, _c, why="the lord is dead")
                except Exception as exc:
                    print(f"[travel] the dead lord's company: {_c} not sent home: {exc}")
        except Exception as exc:
            print(f"[travel] the dead lord's company not sent home: {exc}")
        try:
            _conn.execute("MATCH (g:GameState) SET g.last_trip = ''")
        except Exception:
            pass
    finally:
        if conn is not None and prev_conn is not None and prev_conn is not conn:
            _conn = prev_conn


def _player_at_muster(pid, muster):
    """Standing at the muster: the courtyard room itself, or (for node
    musters) anywhere whose chain begins at that node — you are outdoors
    there. The solar is deliberately NOT enough; the walk is the point."""
    pa = _pa()
    loc = pa._located_node(pid)
    if not loc:
        return False
    if loc[0] == muster["node"]:
        return True
    if muster["kind"] == "node":
        chain = pa._chain_from(loc)
        if bool(chain) and chain[0]["id"] == muster["node"]:
            return True
        # A BUILDING MUSTER (live smoke 11-12): a ride planned from inside an
        # inn musters at the inn itself, and inside it he always stands in one
        # of its rooms (the taproom) - so a Structure muster counts any room of
        # it. An OUTDOOR muster (a town, a road) still wants him outdoors.
        try:
            r = _conn.execute("MATCH (l:LocationNode {id: $id}) RETURN l.type",
                              {"id": muster["node"]})
            if r.has_next() and r.get_next()[0] == "Structure":
                return any(c.get("id") == muster["node"] for c in (chain or []))
        except Exception:
            pass
    return False


def _trip_company(row):
    """The cids who ride with the lord on this trip row: companions, knights, guards."""
    party = (row or {}).get("party") or {}
    return [c for key in ("companions", "knights", "guards") for c in (party.get(key) or []) if c]


@router.get("/api/travel/pending")
def travel_pending():
    p = _load_pending()
    if not p:
        return {"pending": None, "can_set_out": False}
    hidden = sites.hidden_ids(_conn)
    if hidden:
        with _engine_hidden_scope(hidden) as eff_hidden:
            if (_journey_touches_hidden(p.get("row"), eff_hidden)
                    or _is_hidden_id((p.get("muster") or {}).get("node"), eff_hidden)):
                return {"pending": None, "can_set_out": False}
    pa = _pa()
    pid = pa._player()[0]
    now = _abs_now()
    mustered = now >= p["depart_at"]
    at_muster = _player_at_muster(pid, p["muster"])
    # The waiting panel's rows: only once the hour has come and he stands
    # there — every HUD refresh polls this, so it costs nothing otherwise.
    status = None
    if mustered and at_muster:
        try:
            status = _muster_status(p, pid)
        except Exception as exc:
            # None, not []: an empty list reads "you ride alone" on the
            # panel; None keeps the panel down and the HUD chip up.
            print(f"[travel] muster status skipped: {exc}")
            status = None
    # THE KEYS STILL CARRIED (inn-arrival W2c): an inn's key on him or his company as he stands
    # at the muster - his own knowledge, Return / Keep on the panel (POST /api/keys/return).
    # Ridden off with, it is a theft (travel_set_out -> key_deeds.ride_off).
    # FX-A: his own keys, and only those of the company STANDING THERE with him ("arrived") -
    # a companion still across town or one who begged off is nothing he sees at the muster.
    inn_keys = []
    if at_muster:
        try:
            from db import key_deeds as _kd_p
            try:
                # (live smoke 11-12) every soul who will RIDE - all but those who
                # begged off: set-out holds each of their keys to account, so the
                # muster names each one before he gives the word (one listed, two
                # stolen was the smoke's finding).
                _riding_p = set(_trip_company(p.get("row") or {}))
                _here_p = [c for c, _g, st, _l in _muster_states(p)
                           if st != "declined" and c in _riding_p]
            except Exception as exc:
                print(f"[travel] muster states for keys skipped: {exc}")
                _here_p = []
            inn_keys = _kd_p.carried_inn_keys(_conn, pid, _here_p)
        except Exception as exc:
            print(f"[travel] carried inn keys skipped: {exc}")
    return {
        "inn_keys": inn_keys,
        "pending": {
            "trip_id": p["trip_id"],
            "to": p["row"]["to"],
            "to_name": p.get("to_name") or p["row"]["to"],
            "depart_at": p["depart_at"],
            "mustered": mustered,
            "muster": p["muster"],
            "days": p.get("eta_days"),
            "party_size": (1 + len(p["row"]["party"]["companions"])
                           + len(p["row"]["party"].get("knights") or [])
                           + len(p["row"]["party"]["guards"])),
        },
        "can_set_out": mustered and at_muster,
        "at_muster": at_muster,
        "muster_status": status,
        # Everyone who is coming stands here (a companion still weighing the
        # ask answers at set-out, as ever, and does not hold the party; one
        # who begged off is not coming).
        "gathered": status is not None and all(
            s["state"] == "arrived" for s in status
            if s["state"] not in ("awaiting", "declined")),
    }


@router.get("/api/travel/invite")
def travel_invite():
    """A guest noble's standing ask for the player's company (travel M6)."""
    from db import noble_travel
    return {"invite": noble_travel.pending_invite()}


class InviteAnswer(BaseModel):
    accept: bool


@router.post("/api/travel/invite/answer")
def travel_invite_answer(body: InviteAnswer):
    """Answer the guest: ride along (your own party plans the same dawn
    road — the standard muster carries it from there) or beg off (the
    slight is remembered, and their next idle turn comes hot)."""
    from db import noble_travel
    from db import drama_engine as de
    from db import idle_engine as ie
    inv = noble_travel.pending_invite()
    if not inv:
        raise HTTPException(status_code=404, detail={"reason": "no_invite"})
    pa = _pa()
    pid = pa._player()[0]
    now_min = _abs_now()
    if not body.accept:
        noble_travel.clear_invite()
        try:
            de._bump_edge(_conn, inv["leader"], pid, "OPINION_OF", -8)
            n = ie._note(inv["leader"])
            n["urge"] = max(n.get("urge", 0), 5)
            n["next_after"] = now_min
            ie._write_event_memory(
                _conn, inv["leader"],
                f"{inv.get('name') or 'The guest'} asked the lord to ride "
                f"home together; the lord would not ride with them.",
                now_min)
        except Exception:
            pass
        return {"ok": True, "accepted": False,
                "message": f"({inv.get('name') or 'Your guest'} takes your "
                           f"answer with a stiff nod.)"}
    plan = PlanBody(target_id=inv["home"], depart="dawn", guards=2)
    try:
        res = plan_confirm(plan)
    except HTTPException as e:
        msg = (e.detail.get("message") if isinstance(e.detail, dict)
               else str(e.detail))
        raise HTTPException(status_code=e.status_code, detail={
            "reason": "plan_failed",
            "message": msg or "The road could not be planned."})
    noble_travel.clear_invite()
    try:
        ie._write_event_memory(
            _conn, inv["leader"],
            f"The lord agreed to ride with {inv.get('name') or 'the guest'} "
            f"at first light.", now_min)
        pa._write_player_memory(
            pid,
            f"Agreed to ride for {inv.get('home_name') or 'their lands'} at "
            f"dawn, in {inv.get('name') or 'a guest'}'s company.",
            dedup_key=f"invite_{inv['leader']}_{inv.get('asked_day')}")
    except Exception:
        pass
    res["accepted"] = True
    res["message"] = (f"{inv.get('name') or 'Your guest'} clasps your arm — "
                      f"you ride together at first light.")
    return res


@router.post("/api/travel/pending/cancel")
def travel_pending_cancel():
    p = _load_pending()
    if not p:
        raise HTTPException(status_code=404, detail={"reason": "no_pending"})
    _refund_pending(p)
    _clear_ride_summons(p.get("row") or {})
    _end_muster_walks(p, _muster_party(p))
    _muster_walked.pop(p.get("trip_id") or "", None)
    _save_pending(None)
    return {"ok": True, "refunded": int(p.get("gold_cost") or 0)}


class SetOutBody(BaseModel):
    # "Ride without them" (the muster panel): the party takes the road with
    # whoever stands at the muster now; everyone else is dropped from it.
    leave_missing: bool = False
    # The sally port (PLAN_SALLY): "yes, slip out on foot" - the roll is made here, at the true commit.
    sally_confirm: bool = False


def _drop_missing(p, row, pid):
    """Ride without them: every soul of the party not standing at the muster
    — still on the way, held in a conversation, or a companion who never
    answered — leaves the party cleanly. Their ride summons is withdrawn and
    any walk to the muster ends (the hold lifts with the pending plan).
    Returns the dropped rows (_muster_status shape, fog-masked names)."""
    status = _muster_status(p, pid)
    # A companion whose runner brought her "no" is not LEFT behind — she was
    # never coming, and the journal must not say she failed to come.
    gone = [s for s in status if s["state"] not in ("arrived", "declined")]
    if not gone:
        return []
    ids = {s["id"] for s in gone}
    party = row["party"]
    party["guards"] = [c for c in (party.get("guards") or []) if c not in ids]
    party["knights"] = [c for c in (party.get("knights") or []) if c not in ids]
    dropped_comps = [c for c in (party.get("companions") or []) if c in ids]
    party["companions"] = [c for c in (party.get("companions") or [])
                           if c not in ids]
    _clear_ride_summons({"party": {"companions": dropped_comps}})
    _end_muster_walks(p, list(ids))
    print(f"[travel] rode without {sorted(ids)} "
          f"({', '.join(s['state'] for s in gone)})")
    return gone


_COUNT_WORDS = {2: "two", 3: "three", 4: "four", 5: "five", 6: "six"}


def _left_behind_phrase(rows):
    """'Aldgyth, a steward and two guards' from _drop_missing's rows: the
    masked names, a repeated descriptor counted rather than listed."""
    if not rows:
        return ""
    counts, order = {}, []
    for s in rows:
        n = (s.get("name") or "someone").strip()
        if n not in counts:
            order.append(n)
        counts[n] = counts.get(n, 0) + 1
    def _plural(noun):
        if noun.endswith("man"):
            return noun[:-3] + "men"
        if noun.endswith(("s", "sh", "ch", "x")):
            return noun + "es"
        return noun + "s"

    parts = []
    for n in order:
        k = counts[n]
        head, _sp, rest = n.partition(" ")
        described = head in ("A", "An") and rest  # a descriptor, not a name
        if k == 1:
            parts.append(f"{head.lower()} {rest}" if described else n)
            continue
        noun = rest if described else n
        parts.append(f"{_COUNT_WORDS.get(k, str(k))} {_plural(noun)}")
    if len(parts) == 1:
        return parts[0]
    return ", ".join(parts[:-1]) + " and " + parts[-1]


@router.post("/api/travel/set_out")
def travel_set_out(body: Optional[SetOutBody] = None):
    """The lord stands at the muster and the party takes the road — the
    frozen plan becomes a live journey. The server re-validates place and
    hour; a stale client menu cannot cheat the walk. `leave_missing` (the
    muster panel's "Ride without them") rides with only the souls who stand
    at the muster."""
    with _JOURNEY_DOOR_LOCK:    # (sally review) the HUD chip and the muster panel at once must not roll twice
        return _travel_set_out(body)


def _travel_set_out(body):
    import tick_engine
    pa = _pa()
    p = _load_pending()
    if not p:
        raise HTTPException(status_code=404, detail={"reason": "no_pending"})
    pid = pa._player()[0]
    if _travelling_party(pid) is not None:
        raise HTTPException(status_code=409, detail={
            "reason": "on_the_road", "message": "You are already on the road."})
    now = _abs_now()
    if now < p["depart_at"]:
        raise HTTPException(status_code=409, detail={
            "reason": "not_yet",
            "message": "The party rides at first light — rest while you can."})
    if not _player_at_muster(pid, p["muster"]):
        raise HTTPException(status_code=409, detail={
            "reason": "not_at_muster",
            "message": f"Your party waits in {p['muster']['name']}."})

    row = p["row"]
    # A besieged lord's door (PLAN_SALLY S1c): captivity and trade lots refuse first; without the flag a 423 with
    # the band of the PLANNED party and no mutation; the roll itself waits for the real heads, below.
    try:
        from db import war_field as _wf_so
        if _wf_so.travel_refused(_conn):
            raise HTTPException(status_code=423, detail={
                "reason": "captive",
                "message": "You are held for ransom. The road is not yours until it is paid."})
    except HTTPException:
        raise
    except Exception:
        pass
    from db import war_leaguer as _wl_so
    _here = pa._located_node(pid)
    sally_ex, sally_view = _siege_door(_here[0] if _here else None, row.get("to"),
                                       _wl_so.party_heads(row.get("party")))
    if sally_ex:
        from db import trade_engine as _te_so
        if _te_so.carried_lots(_conn, pid):
            raise HTTPException(status_code=423, detail={"reason": "no_cart", "message": _SALLY_LOTS_LINE})
        _sd = pa._game_clock()[0]
        _day = (_sd or datetime.date(1066, 1, 1)).toordinal()
        _sally_refusals(sally_ex, _day)
        from db import fight as _fight_so
        if _fight_so.current(_conn) is not None:    # as walk_door: no slipping out mid-swordfight
            raise HTTPException(status_code=423, detail={
                "reason": "in_fight", "message": "You cannot slip out by the postern with a fight on your hands."})
        if row.get("mode") != "foot" or (row.get("party") or {}).get("carriage"):
            # USER 11-19: planned on a horse or carriage before the siege - his road was priced for it. He may still
            # slip out ON FOOT: confirming cancels this trip (fare refunded, nothing rolled, no day marked) and he
            # plans it afoot, where the one roll is made. Never a soft-lock. Horses are stabled at that roll.
            if body is None or not body.sally_confirm:
                raise HTTPException(status_code=423, detail={
                    "reason": "sally_confirm", "sally": sally_view, "afoot_replan": True, "message":
                    sally_view["line"] + " This trip was planned on a horse or carriage, and none goes through the "
                    "sally port: you would cancel it (the fare is refunded) and plan it afoot; your horses are left "
                    "at the stables here."})
            _refund_pending(p)
            _clear_ride_summons(row)
            _end_muster_walks(p, _muster_party(p))
            _muster_walked.pop(p.get("trip_id") or "", None)
            _save_pending(None)
            return {"ok": True, "refunded": int(p.get("gold_cost") or 0), "replan_afoot": True}
        if body is None or not body.sally_confirm:
            raise HTTPException(status_code=423, detail={
                "reason": "sally_confirm", "sally": sally_view, "message": sally_view["line"]})
        row["mode"] = "foot"                       # no horse, cart or carriage through a 1.2 m door
        row.setdefault("party", {})["carriage"] = False
    _planned_company = set(_trip_company(row))     # FX-A: who does NOT ride gives the inn its keys
    # The road takes only the living: prune anyone dead since the plan.
    for key in ("companions", "knights", "guards"):
        ids = row["party"].get(key) or []
        if ids:
            res = _conn.execute(
                "MATCH (c:Character) WHERE c.id IN $ids "
                "AND coalesce(c.is_dead, false) = false RETURN c.id", {"ids": ids})
            alive = []
            while res.has_next():
                alive.append(res.get_next()[0])
            row["party"][key] = [c for c in ids if c in alive]

    # "Ride without them": whoever has not come to the muster stays behind
    # (before the answers resolve — a companion who never answered is one
    # of them, and is not asked again on the doorstep).
    left = []
    if body is not None and body.leave_missing:
        try:
            left = _drop_missing(p, row, pid)
        except Exception as exc:
            print(f"[travel] ride-without skipped: {exc}")
            left = []

    # And only the WILLING (travel epic M6): open invitations resolve now,
    # and decliners stay home.
    stayed = []
    try:
        stayed = _resolve_ride_answers(p, row, pid)
    except Exception as exc:
        print(f"[travel] ride answers skipped: {exc}")

    # THE ROLL: once a day, on the real heads, keyed like the dungeon's (no free re-roll). Caught = nothing registers
    # and the trip is refunded in full; a defender is taken captive, a guest turned back.
    if sally_ex:
        from db import war_engine as _we_so
        war = next((w for w in _we_so.active_wars(_conn) if w["id"] == sally_ex["war_id"]), None)
        heads = _wl_so.party_heads(row["party"])
        caught = bool(war) and _we_so.h01(f"sally|{war['id']}|{_day}|{pid}") < _wl_so.sally_odds(_conn, war, heads)
        if war:
            _wl_so.mark_sally_tried(_conn, war["id"], _day)
        if not caught:
            try:    # his horses stay behind the walls (stabled, or simply kept)
                from db import stables as _st_so
                _st_so.keep_through_siege(_conn, pid, _town_of(_here[0] if _here else None, sally_ex))
            except Exception as exc:
                print(f"[travel] horses not kept: {exc}")
        if caught:
            _refund_pending(p)
            _clear_ride_summons(row)
            _end_muster_walks(p, _muster_party(p))
            _muster_walked.pop(p.get("trip_id") or "", None)
            _save_pending(None)
            cap = _wl_so.sally_capture(_conn, war, _day, _we_so._load_state(_conn))                 if sally_ex["side"] == "defender" else None
            if not cap:
                try:
                    _conn.execute("MATCH (c:Character {id: $c}) SET c.stress = coalesce(c.stress, 0) + $s",
                                  {"c": pid, "s": _wl_so.POSTERN_CAUGHT_STRESS})
                except Exception:
                    pass
                _wl_so._journal(_conn, "You tried the sally port and were turned back.", f"sally_turned_{war['id']}_{_day}")
            return {"ok": True, "refunded": int(p.get("gold_cost") or 0),
                    "caught": {"line": cap["line"] if cap else _SALLY_TURNED_LINE, "captive": bool(cap)}}

    # WHO DOES NOT RIDE GIVES THE HOUSE ITS KEYS (FX-A): a companion left behind ("Ride without
    # them") or one who begged off stays in the town - the inn's key she carries goes back to it
    # there, never down the road with nobody to answer for it.
    try:
        from db import key_deeds as _kd_lb
        _kd_lb.return_left_behind(_conn, sorted(_planned_company - set(_trip_company(row))))
    except Exception as exc:
        print(f"[travel] left-behind inn keys not returned: {exc}")

    # WHO HE LEAVES IN A TOWN RIDES HOME (Living Towns). Read BEFORE his own
    # journey is registered: it is his last trip's company that is asked about.
    try:
        _send_left_behind_home(row, pid)
    except Exception as exc:
        print(f"[travel] left-behind company not sent home: {exc}")

    # Tear down the open scene (parley, holds, seats, tails, leaders) BEFORE the
    # journey registers; "THE BARS STOP FOR THE ROAD" below stays the single bank.
    _parley_closed = False
    try:
        from db import departure as _dep_so
        _td_so = _dep_so.teardown_player_scene(
            _conn, pid, note=_dep_so.DEPART_NOTE_SET_OUT,
            bank=False, party=_trip_company(row))
        _parley_closed = bool(_td_so.get("parley_closed"))
    except Exception as exc:
        print(f"[travel] set_out scene teardown skipped: {exc}")

    # THE BARS STOP FOR THE ROAD (Living Towns WP-N2): whoever's body was
    # running - the company in a town, the keep's household - is banked as he
    # leaves, by the Kuzu flag (a reload loses the idle engine's own sets).
    # They start again at a castle or in another town (activate re-anchors).
    try:
        from db import idle_engine as _ie_bank, drama_engine as _de_bank
        _ie_bank.bank_all_live(_conn, _de_bank.now_abs(_conn))
    except Exception as exc:
        print(f"[travel] bars not banked on leaving: {exc}")

    # AN INN'S KEY RIDDEN OFF WITH (inn-arrival W2c): the muster listed it; kept, it is the
    # `theft` deed (facts inn_key) the keeper knows, and he has the lock changed - the key goes
    # dead in the hand that carries it (db/key_deeds.ride_off). Riding to the inn's own town is not.
    kept_keys = []
    try:
        from db import key_deeds as _kd_so
        kept_keys = _kd_so.ride_off(_conn, pid, _trip_company(row), row.get("to"), now)
    except Exception as exc:
        print(f"[travel] carried-off inn keys skipped: {exc}")

    try:
        from db import infant_care as _ic_tr
        for _dc in _trip_company(row):
            if _ic_tr.carried_by(_conn, _dc):
                _ic_tr.settle_carried(_conn, _dc, reason="travel")
    except Exception as exc:
        print(f"[travel] infant settle on departure skipped: {exc}")

    tick_engine.register_journey(row)
    _save_pending(None)
    if sally_ex:
        _clear_ward_latch()
    _prestaff_destination(row.get("to"), f"setting out for {p.get('to_name')}")
    _muster_walked.pop(p.get("trip_id") or "", None)

    g_date, g_time, date_s, time_s = pa._game_clock()
    n_comp = len(row["party"]["companions"])
    n_knights = len(row["party"].get("knights") or [])
    n_guards = len(row["party"]["guards"])
    pa._write_player_memory(
        pid,
        f"Set out for {p.get('to_name') or row['to']} with {n_comp} companions and {n_guards} guards.",
        loc_id=row["from"], dedup_key=f"{p['trip_id']}_depart")
    if stayed:
        names = ", ".join(_name_of_char(c) for c in stayed)
        pa._write_player_memory(
            pid, f"{names} stayed behind when the party set out.",
            dedup_key=f"{p['trip_id']}_stayed")
    left_names = _left_behind_phrase(left)
    if left_names:
        # The masked names, as the muster panel showed them — the journal
        # must not out-know the lord.
        pa._write_player_memory(
            pid, f"Rode out without {left_names}; they had not come to the "
                 f"muster.",
            dedup_key=f"{p['trip_id']}_left")
    wall = travel_model.eta_wall_minutes(row["itinerary"], g_time or 0)
    return {
        "ok": True,
        "trip_id": p["trip_id"],
        # "Ride without them": who stayed behind, as the panel named them.
        "left_behind": [s["name"] for s in left],
        "left_behind_phrase": left_names,
        # the inn keys he rode off with (his own choice at the muster; what the keeper does about
        # it is the keeper's, never told here)
        "kept_keys": [k.get("label") for k in kept_keys],
        "journey": {
            "to": row["to"],
            "to_name": p.get("to_name") or row["to"],
            "minutes_total": row["minutes_total"],
            "days": p.get("eta_days") or max(1, len(row["itinerary"])),
            "party_size": 1 + n_comp + n_knights + n_guards,
            "provisions": row["provisions"],
        },
        "wall_minutes": wall,
        "parley_closed": _parley_closed,
        "date": date_s,
        "time": time_s,
    }


# ---------------------------------------------------------------------------
# Overnight stops — the camp singleton, vignette placement, and riding on.
# ---------------------------------------------------------------------------

CAMP_STRUCT_ID = "loc_travel_camp"
CAMP_ROOM_ID = "loc_travel_camp_room"


def ensure_camp(conn):
    """One reusable roadside camp (structure + open-air room + firelit props).
    Only the player's party ever materializes here — NPC trips stay ledger
    rows — so a singleton never collides. Idempotent, and ADDITIVE: a camp
    made before a furnishing joined CAMP_ASSETS gets the missing one on its
    next halt (the lord's pavilion, 2026-09-23), never a second of anything
    it already has."""
    import json as _json
    import math as _math
    import uuid

    half = 8.0
    cx = cy = 50.0
    r = conn.execute("MATCH (l:LocationNode {id: $id}) RETURN l.id", {"id": CAMP_STRUCT_ID})
    fresh = not r.has_next()
    if fresh:
        _create_camp_shell(conn, _json, cx, cy, half)

    def asset(name, ax, ay, face_center=True):
        aid = f"loc_{uuid.uuid4()}"
        yaw = _math.atan2(cx - ax, cy - ay) if face_center else 0.0
        conn.execute(
            "CREATE (a:LocationNode {id: $id, name: $n, type: 'AssetPoint', "
            "x: 0.0, y: 0.0, elevation: 0.0, local_x: $ax, local_y: $ay, "
            "width: 0.0, height: 0.0, z_level: 0, polygon: '[]', blob: $blob, footprint: '', visual_buildings: '', visual_roads: ''})",
            {"id": aid, "n": name, "ax": ax, "ay": ay,
             "blob": _json.dumps({"yaw": yaw})})
        conn.execute(
            "MATCH (r:LocationNode {id: $r}), (a:LocationNode {id: $a}) "
            "CREATE (r)-[:CONTAINS]->(a)", {"r": CAMP_ROOM_ID, "a": aid})

    # What the camp already holds, by name. Counted, so the bedrolls the
    # household top-up lays (generate_on_demand.ensure_enough_beds) count
    # toward the four and a Tent is never pitched twice.
    have = {}
    res = conn.execute(
        "MATCH (r:LocationNode {id: $r})-[:CONTAINS]->(a:LocationNode) "
        "WHERE a.type = 'AssetPoint' RETURN a.name", {"r": CAMP_ROOM_ID})
    while res.has_next():
        n = res.get_next()[0]
        have[n] = have.get(n, 0) + 1
    seen = {}
    added = []
    for name, dx, dy, face in CAMP_ASSETS:
        seen[name] = seen.get(name, 0) + 1
        if seen[name] <= have.get(name, 0):
            continue
        asset(name, cx + dx, cy + dy, face_center=face)
        added.append(name)
    if fresh:
        print("[travel] roadside camp materialized")
    elif added:
        print(f"[travel] roadside camp: added {', '.join(added)}")


# The camp's furnishings, as offsets from its centre: (name, dx, dy, faces
# the fire). ensure_camp adds whichever of these a camp lacks.
#
# The PAVILION is the lord's own tent, and why the camp has one: two ridge
# tents said "some people sleep here" and nothing said whose camp it was.
# It stands at the head of the camp, straddling its north edge, door to the
# fire. Its centre sits within 1.1 m of the edge-midpoint where the bedroll
# top-up would otherwise lay a sleeper (ensure_enough_beds skips any spot
# that close to an asset point), so none is ever laid inside it.
CAMP_ASSETS = (
    ("Campfire", 0.0, 0.0, False),
    ("Tent", -4.4, -4.0, True),
    ("Tent", 4.6, -3.6, True),
    ("Pavilion", 0.0, 6.35, True),
    ("Log Bench", -1.8, 2.2, True),
    ("Log Bench", 2.0, 2.0, True),
    ("Bedroll", -4.0, 3.8, True),
    ("Bedroll", 4.2, 4.0, True),
    ("Bedroll", -5.4, 0.6, True),
    ("Bedroll", 5.6, 0.4, True),
)


def _create_camp_shell(conn, _json, cx, cy, half):
    """The camp's Structure and its one open-air Room."""
    poly = [[cx - half, cy - half], [cx + half, cy - half],
            [cx + half, cy + half], [cx - half, cy + half], [cx - half, cy - half]]
    conn.execute(
        "CREATE (s:LocationNode {id: $id, name: 'Roadside Camp', type: 'Structure', "
        "x: 0.0, y: 0.0, elevation: 0.0, local_x: $cx, local_y: $cy, "
        "width: 16.0, height: 16.0, z_level: 0, polygon: '[]', blob: $blob, footprint: '', visual_buildings: '', visual_roads: ''})",
        {"id": CAMP_STRUCT_ID, "cx": cx, "cy": cy,
         "blob": _json.dumps({"camp": True})})
    conn.execute(
        "CREATE (r:LocationNode {id: $id, name: 'Roadside Camp', type: 'Room', "
        "x: 0.0, y: 0.0, elevation: 0.0, local_x: $cx, local_y: $cy, "
        "width: 0.0, height: 0.0, z_level: 0, polygon: $poly, blob: $blob, footprint: '', visual_buildings: '', visual_roads: ''})",
        {"id": CAMP_ROOM_ID, "cx": cx, "cy": cy,
         "poly": _json.dumps([poly]),
         "blob": _json.dumps({
             # NB: "wall" must pass VALID_WALLS (interiorStyles.ts) or the
             # whole style is DISCARDED and the camp renders walled; the
             # 'courtyard' kind is what actually suppresses walls.
             "style": {"kind": "courtyard", "floor": "dirt", "wall": "stone",
                       "camp": True, "night": True},
             "room_role": "camp", "privacy": 0})})
    conn.execute(
        "MATCH (s:LocationNode {id: $s}), (r:LocationNode {id: $r}) "
        "CREATE (s)-[:CONTAINS]->(r)", {"s": CAMP_STRUCT_ID, "r": CAMP_ROOM_ID})


def _social_room(building_id):
    """The building's common room: the ground floor's most social room."""
    res = _conn.execute(
        "MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode) "
        "WHERE r.type = 'Room' RETURN r.id, r.name, r.z_level ORDER BY r.id",
        {"id": building_id})
    rooms = []
    while res.has_next():
        rooms.append(res.get_next())
    ground = [r for r in rooms if (r[2] or 0) == 0] or rooms
    # (2026-11-10) In id order, so the answer is the same every time; and the
    # Common LOFT is a bedroom, not the common room ("common" matched it).
    named = [r for r in ground
             if any(k in (r[1] or "").lower() for k in ("common", "hall", "tap"))
             and "loft" not in (r[1] or "").lower()]
    return (named or ground)[0][0] if ground else None


def _db_room_of(cid):
    r = _conn.execute(
        "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id",
        {"id": cid})
    return r.get_next()[0] if r.has_next() else None


def _db_place(cid, loc_id):
    _conn.execute(
        "MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
        {"id": cid})
    _conn.execute(
        "MATCH (c:Character {id: $id}), (l:LocationNode {id: $lid}) "
        "CREATE (c)-[:LOCATED_IN]->(l)", {"id": cid, "lid": loc_id})


def _unstash_party(j):
    """Put the vignette party back where they truly were (DB); everyone is
    'on the road' again in the live room map."""
    stash = j.pop("stash_rooms", None) or {}
    for cid, room in stash.items():
        if room:
            try:
                _db_place(cid, room)
            except Exception as e:
                print(f"[travel] unstash skipped for {cid}: {e}")


def _player_journey():
    import tick_engine
    for j in tick_engine._load_journeys():
        if j.get("v") == 2 and j.get("is_player"):
            return j
    return None


# ---------------------------------------------------------------------------
# "While you were away" (travel epic M6): coming home after days on the road,
# the drama engine catches the fort up (ensure_seeded IS catch-up) and the
# steward briefs the juiciest of what happened.
# ---------------------------------------------------------------------------

def homecoming_briefing(j, events):
    """Call on the player's journey arrival. A homecoming hands the best of
    what passed while he was away to his STEWARD, who comes to tell him in
    his own words (db/word.py). Returns [] — the arrival card and the feed
    carry no briefing lines any more (they were canned words)."""
    lines = []
    try:
        pa = _pa()
        pid = j.get("char_id")
        g_date, _gt, _d, _t = pa._game_clock()
        today = g_date.toordinal() if g_date else 0
        depart = int(j.get("depart_day") or 0)
        if not depart:
            try:
                depart = int(str(j.get("trip_id", "")).split("_")[2])
            except (IndexError, ValueError):
                return lines
        if today - depart < 2:
            return lines

        chain, _p = pa._player_chain(pid)
        fort = _fort_of_chain(chain)
        if not fort:
            return lines
        # Their own roof? The bed knows.
        r = _conn.execute(
            "MATCH (c:Character {id: $id})-[:SLEEPS_AT]->(b:LocationNode) RETURN b.id",
            {"id": pid})
        bed = r.get_next()[0] if r.has_next() else None
        if bed is None or bed not in _fort_tree_ids(fort["id"]):
            return lines

        from db import deeds, drama_engine, word, word_spread
        # The fort was frozen in amber while the bubble travelled — this is
        # the drama engine's own day loop, which IS catch-up.
        drama_engine.on_tick(_conn, fort["id"], events_out=None)

        tree_ids = set(_fort_tree_ids(fort["id"]))
        now_min = drama_engine.now_abs(_conn)
        lo_abs = max(int(depart or 0) * 1440,
                     int(now_min - word_spread._news_days() * 1440))
        # BY THE STEWARD'S OWN MOUTH (2026-09-23), not a toast: he comes to
        # find his lord with the best of what passed while he was away, and
        # says it in his own voice (db/word.py -> the opening writer). The
        # deed learning and the journal land when the words are spoken, not
        # here. Nothing is returned for the arrival card: it held canned lines.
        stw = word.steward_of(_conn, fort["id"])
        if not stw:
            return lines
        res = _conn.execute(
            "MATCH (s:Character {id: $stw})-[r:KNOWS_DEED]->(d:Deed) "
            "WHERE d.minute >= $lo AND coalesce(d.part_of, '') = '' "
            "AND coalesce(d.origin, '') <> 'annals' "
            "AND coalesce(d.origin, '') <> 'worldgen' "
            "RETURN d.id, d.kind, d.minute, d.severity, d.facts, "
            "d.victim_id, d.crime_key, d.origin, d.place_id, d.fort_id, "
            "d.ongoing, d.text, r.via "
            "ORDER BY d.severity DESC, d.minute DESC, d.id LIMIT 24",
            {"stw": stw, "lo": lo_abs})
        rows = []
        while res.has_next():
            rows.append(res.get_next())
        dids = [r[0] for r in rows]
        inv_map = deeds.cast_bulk(_conn, dids) if dids else {}
        open_dark = {}
        told = 0
        for row in rows:
            if told >= 3:
                break
            (did, kind, _min, _sev, _facts, _vic, ck, orig,
             place_id, fort_id_d, _ong, dtext, via) = row
            if (via or "") in ("saw_unknown", "told_unknown", "pieced_unknown"):
                continue
            if (orig or "") in ("annals", "worldgen"):
                continue
            if did.startswith("deed_opening_") and word_spread._opening_dark(_conn, open_dark):
                continue
            if (fort_id_d and fort_id_d != fort["id"]
                    and (not place_id or place_id not in tree_ids)):
                continue
            if (place_id and place_id not in tree_ids
                    and fort_id_d != fort["id"]):
                continue
            if deeds.via_of(_conn, pid, did):
                continue
            inv = inv_map.get(did, [])
            # A steward does not welcome his lord home by volunteering his own
            # crimes or shameful deeds (e.g. his own embezzlement skim - the
            # auditor brings that - or his own affair).
            if (ck or not deeds.blameless({"kind": kind})) and (
                    (via or "") == "did"
                    or any(c == stw and rl in ("actor", "partner", "turner")
                           for c, rl in inv)):
                continue
            text = word_spread._lord_fact(_conn, did, inv) or (dtext or "")
            if not text:
                continue
            subjects = [c for c, rl in inv
                        if rl in ("actor", "partner", "turner") and c != pid]
            if word.send_word(
                    _conn, facts=[f"{text.rstrip('.')}."],
                    subjects=subjects, origin_id=fort["id"],
                    scope=word.HOUSEHOLD, kind="homecoming",
                    bearer=stw, deed_id=did):
                told += 1
    except Exception as e:
        print(f"[travel] homecoming briefing skipped: {e}")
    return lines


# ---------------------------------------------------------------------------
# Ride & talk — the riding column (travel epic M5).
# ---------------------------------------------------------------------------

COLUMN_STRUCT_ID = "loc_travel_column"
COLUMN_ROOM_ID = "loc_travel_column_room"
RIDE_TALK_MINUTES = 10          # each settled parley turn costs the road this


def ensure_column(conn):
    """One reusable 'on the road' room for riding parleys. In-memory rooms
    put the party here while they talk; nothing is ever LOCATED_IN it."""
    import json as _json

    r = conn.execute("MATCH (l:LocationNode {id: $id}) RETURN l.id",
                     {"id": COLUMN_STRUCT_ID})
    if r.has_next():
        return
    half = 9.0
    cx = cy = 50.0
    poly = [[cx - half, cy - half], [cx + half, cy - half],
            [cx + half, cy + half], [cx - half, cy + half], [cx - half, cy - half]]
    conn.execute(
        "CREATE (s:LocationNode {id: $id, name: 'On the Road', type: 'Structure', "
        "x: 0.0, y: 0.0, elevation: 0.0, local_x: $cx, local_y: $cy, "
        "width: 18.0, height: 18.0, z_level: 0, polygon: '[]', blob: $blob, footprint: '', visual_buildings: '', visual_roads: ''})",
        {"id": COLUMN_STRUCT_ID, "cx": cx, "cy": cy,
         "blob": _json.dumps({"camp": True})})
    conn.execute(
        "CREATE (r:LocationNode {id: $id, name: 'On the Road', type: 'Room', "
        "x: 0.0, y: 0.0, elevation: 0.0, local_x: $cx, local_y: $cy, "
        "width: 0.0, height: 0.0, z_level: 0, polygon: $poly, blob: $blob, footprint: '', visual_buildings: '', visual_roads: ''})",
        {"id": COLUMN_ROOM_ID, "cx": cx, "cy": cy,
         "poly": _json.dumps([poly]),
         "blob": _json.dumps({
             "style": {"kind": "courtyard", "floor": "dirt", "wall": "none"},
             "room_role": "column", "privacy": 0})})
    conn.execute(
        "MATCH (s:LocationNode {id: $s}), (r:LocationNode {id: $r}) "
        "CREATE (s)-[:CONTAINS]->(r)", {"s": COLUMN_STRUCT_ID, "r": COLUMN_ROOM_ID})
    print("[travel] riding column materialized")


# THE DECK (take-ship, 2026-11-13): the party's room at sea, in the same two roles the land has
# for the road - the night's halt (what ensure_camp is) and the talk under way (what
# ensure_column is) - because a ship's company never leaves its deck. One structure, one room.
DECK_STRUCT_ID = passage.DECK_STRUCT_ID
DECK_ROOM_ID = passage.DECK_ROOM_ID


def ensure_deck(conn):
    """One reusable 'On the Deck' room for a lord's voyage: the party sits here at the night's halt
    at sea and while they talk under sail. Made like the column and the camp, every STRING column
    written (Kuzu law: never a NULL string); nothing is LOCATED_IN the room itself (the halt puts
    the party at the structure, the live room map seats them in the room). Idempotent."""
    import json as _json

    r = conn.execute("MATCH (l:LocationNode {id: $id}) RETURN l.id", {"id": DECK_STRUCT_ID})
    if r.has_next():
        return
    half = 9.0
    cx = cy = 50.0
    poly = [[cx - half, cy - half], [cx + half, cy - half],
            [cx + half, cy + half], [cx - half, cy + half], [cx - half, cy - half]]
    conn.execute(
        "CREATE (s:LocationNode {id: $id, name: 'On the Deck', type: 'Structure', "
        "x: 0.0, y: 0.0, elevation: 0.0, local_x: $cx, local_y: $cy, "
        "width: 18.0, height: 18.0, z_level: 0, polygon: '[]', blob: $blob, footprint: '', visual_buildings: '', visual_roads: ''})",
        {"id": DECK_STRUCT_ID, "cx": cx, "cy": cy,
         "blob": _json.dumps({"camp": True, "deck": True})})
    conn.execute(
        "CREATE (r:LocationNode {id: $id, name: 'On the Deck', type: 'Room', "
        "x: 0.0, y: 0.0, elevation: 0.0, local_x: $cx, local_y: $cy, "
        "width: 0.0, height: 0.0, z_level: 0, polygon: $poly, blob: $blob, footprint: '', visual_buildings: '', visual_roads: ''})",
        {"id": DECK_ROOM_ID, "cx": cx, "cy": cy,
         "poly": _json.dumps([poly]),
         "blob": _json.dumps({
             # NB as the camp's: "wall" must pass VALID_WALLS or the whole style is discarded;
             # the 'courtyard' kind is what keeps the walls off (and the sky over the planks).
             "style": {"kind": "courtyard", "floor": "planks", "wall": "timber", "deck": True},
             "room_role": "deck", "privacy": 0})})
    conn.execute(
        "MATCH (s:LocationNode {id: $s}), (r:LocationNode {id: $r}) "
        "CREATE (s)-[:CONTAINS]->(r)", {"s": DECK_STRUCT_ID, "r": DECK_ROOM_ID})
    print("[travel] ship's deck materialized")


def _is_ship(j):
    return bool(j) and j.get("mode") == passage.MODE


class ColumnBody(BaseModel):
    on: bool = True
    # The toll-bar parley's own dismount (RoadEvents, as the keeper talk
    # ends). Any other "off" while a toll talk holds the column is ignored.
    toll: bool = False


@router.post("/api/travel/column")
def travel_column(body: ColumnBody):
    """Ride & talk: seat the riding party in the 'On the Road' room so a
    parley can happen in the saddle (in-memory placement only). off returns
    everyone to plain 'on the road'.

    AT A TOLL BAR (phase 4b) the column is seated too, halted, and the
    keeper is brought to the bar: "Speak with the keeper" is a real parley
    in this room. The keeper is made if the house stands empty, stands here
    in memory for the talk (his LOCATED_IN stays his toll house), and goes
    home when the column is dismounted. The toll's flag starts at
    "refused": one parley per toll."""
    from db.journey_runtime import party_cids
    j = _player_journey()
    if not j and not body.on:
        # Nothing left to dismount (bug 20261109-201328, 2026-11-15): a ride
        # talk that reaches the gate ends the journey on the server, and the
        # road scene's dispose then sends "off" — that 404'd into the log on
        # every talked arrival. The arrival already placed the party, so "off"
        # with no journey is done, quietly. "on" with no journey stays a 404.
        return {"ok": True, "on": False, "room_id": COLUMN_ROOM_ID,
                "building_id": COLUMN_STRUCT_ID, "present": [], "keeper": None,
                "toll": None, "journey": None}
    if not j:
        raise HTTPException(status_code=404, detail={"reason": "not_travelling"})
    toll_talk = _toll_talk_event(j)
    if body.on and j.get("state") != "riding" and toll_talk is None:
        raise HTTPException(status_code=409, detail={
            "reason": "not_riding",
            "message": "The column only talks in the saddle — settle the halt first."})
    present = []
    keeper = None
    player_col = None
    # AT SEA THE COLUMN IS THE DECK (take-ship): "Ride & talk" is "Talk on deck", the same parley
    # in the ship's own room, never the road scene (the sea has no road to draw).
    at_sea = _is_ship(j)
    talk_room = DECK_ROOM_ID if at_sea else COLUMN_ROOM_ID
    talk_struct = DECK_STRUCT_ID if at_sea else COLUMN_STRUCT_ID
    if body.on:
        if at_sea:
            ensure_deck(_conn)
        else:
            ensure_column(_conn)
        if toll_talk is not None:
            keeper = _bring_keeper_to_bar(j, toll_talk)
            if keeper is None:
                raise HTTPException(status_code=409, detail={
                    "reason": "no_keeper",
                    "message": "Nobody keeps the bar to be spoken with."})
        # The column is named as the lord knows it (playtest 2026-09-22): a
        # guard or a met-but-unnamed companion rode here under the TRUE name,
        # which the talk greeting and the pick label both show. Same rule as
        # the planner's _seat_companions: family always named, else KNOWS_NAME.
        from db.name_knowledge import named_set, perceived_npc
        pid = j.get("char_id")
        named = named_set(_conn, pid)  # None = fail-open (pre-feature world)
        try:
            _p = _pa()
            fam_ids = _p._family_ids(_p._family_of(pid))
        except Exception:
            fam_ids = set()
        from db import presence_payload as _pp_col
        _party_cids = list(_vignette_party(j))
        # (P3.7, G#32) During a toll halt, append the keeper after the riders
        # (present[0] stays the lord - R12) so he shares enrich_presence_rows.
        _present_cids = list(_party_cids)
        _keeper_id = keeper.get("id") if keeper else None
        if _keeper_id and _keeper_id not in _present_cids:
            _present_cids.append(_keeper_id)
        _col_today = None
        try:
            _gt = _conn.execute("MATCH (g:GameState) RETURN g.current_date")
            _col_today = _gt.get_next()[0] if _gt.has_next() else None
        except Exception:
            _col_today = None
        _col_met = set()
        if pid and _present_cids:
            try:
                _mr = _conn.execute(
                    "MATCH (p:Character {id: $pid})-[:HAS_MET]-(c:Character) "
                    "WHERE c.id IN $ids RETURN DISTINCT c.id",
                    {"pid": pid, "ids": _present_cids})
                while _mr.has_next():
                    _col_met.add(_mr.get_next()[0])
            except Exception:
                pass
        for cid in _present_cids:
            if _set_room and cid != _keeper_id:
                _set_room(cid, talk_room)
            r = _conn.execute("MATCH (c:Character {id: $id}) RETURN c.name, "
                              "coalesce(c.is_placeholder, false), c.roles, c.gender, "
                              "c.dob, c.physical_traits, coalesce(c.physique, '')",
                              {"id": cid})
            row = r.get_next() if r.has_next() else (cid, True, [], None, None, [], "")
            known = (cid == pid or cid in fam_ids or named is None or cid in named)
            shown = perceived_npc(_conn, pid, cid, row[0], roles=row[2],
                                  gender=row[3], known=known,
                                  fam_ids=fam_ids)["name"]
            _cage = _pp_col._age_years(row[4], _col_today)
            _look = _pp_col.look_fields(
                _conn, cid, pid, 0 if cid == pid else 2,
                met=(cid == pid or cid in _col_met),
                phys=row[6], gender=row[3], age=_cage, ptraits=row[5])
            present.append({"id": cid, "name": shown, "is_placeholder": bool(row[1]), **_look})
        # (on-foot P1.1, R12) the riders carry the presence keys a room's roster does and the
        # lord's own block rides as `player`; present[0] stays the lord (additive fields only).
        try:
            import mainref
            _riders = [p for p in present if p["id"] != pid]
            _pp_col.enrich_presence_rows(_conn, pid, _riders, heard={p["id"] for p in _riders},
                                         M=mainref.live_main())
            player_col = _pp_col.build_player_block(_conn, _pp_col.player_of(_conn, pid), present,
                                                    M=mainref.live_main())
        except Exception as exc:
            print(f"[column] the presence keys skipped: {exc}")
    else:
        # THE TOLL TALK OWNS THE COLUMN (phase 4c). RoadTier's dispose sends
        # "off" whenever the road scene goes, and a toll interrupts a ride &
        # talk ~1.6 s before that scene is disposed — a Speak clicked inside
        # that window had its column (and the keeper) pulled out from under
        # it. So while the keeper stands at the bar, only the toll talk's own
        # dismount ({toll: true}) moves anyone; any other "off" is a no-op,
        # whatever order the two requests land in.
        if not body.toll and _toll_talk_holds_column(j):
            return {"ok": True, "on": False, "held": True, "room_id": COLUMN_ROOM_ID,
                    "building_id": COLUMN_STRUCT_ID, "present": [], "keeper": None,
                    "toll": None, "journey": None}
        # Dismount ONLY the souls still seated in the column. The road scene
        # fires this from its dispose hook, which runs AFTER /api/travel/stop
        # has already seated the party at the evening's halt — a blanket
        # reset to j["from"] yanked the whole party back to the departure
        # node, and the camp then loaded as "seen from afar" with nobody at
        # the fire (playtest 2026-09-17). The halt owns placement at a stop.
        if _set_room:
            import tick_engine
            locs = tick_engine._get_locations()
            for cid in party_cids(j):
                if locs.get(cid) in (COLUMN_ROOM_ID, DECK_ROOM_ID):
                    _set_room(cid, j["from"])
            # The keeper walks back to his toll house.
            k = ((j.get("pending_event") or {}).get("keeper") or {})
            if k.get("id") and k.get("home") and locs.get(k["id"]) == COLUMN_ROOM_ID:
                _set_room(k["id"], k["home"])
    return {"ok": True, "on": body.on, "room_id": talk_room,
            "building_id": talk_struct, "present": present, "at_sea": at_sea, "player": player_col,
            "keeper": ({"id": keeper["id"], "name": keeper["name"]} if keeper else None),
            # What the toll stands at, for the dock's "Hand over the toll".
            "toll": (toll_chip(j["pending_event"]["toll_outcome"], len(party_cids(j)))
                     if keeper else None),
            "journey": travel_status()["journey"] if body.on else None}


# ---------------------------------------------------------------------------
# The keeper at the bar (phase 4b): the toll is settled by a real parley.
# ---------------------------------------------------------------------------

def _toll_talk_event(j):
    """The player's pending tollgate event when a keeper parley may be held
    there (the toll row names its house), else None."""
    pe = (j or {}).get("pending_event") or {}
    if j and j.get("state") == "event" and pe.get("etype") == "tollgate" \
            and (pe.get("data") or {}).get("id"):
        return pe
    return None


def _skip_toll_backfill(home):
    try:
        r = _conn.execute("MATCH (s:LocationNode {id: $id}) RETURN s.blob", {"id": str(home)})
        b = json.loads(r.get_next()[0] or "{}") if r.has_next() else {}
        return bool(isinstance(b, dict) and (b.get("ever_staffed") or b.get("keeper_vacant")))
    except Exception: return False


def _bring_keeper_to_bar(j, pe):
    """Make the keeper if his house stands empty, stand him at the bar (the
    column room, in memory only), open the toll's flag and remember who he
    is on the event. Returns {id, name, home} or None."""
    import tick_engine
    toll = pe.get("data") or {}
    home = toll["id"]
    k = tolls.keeper_of(_conn, home)
    if k is None and not _skip_toll_backfill(home):
        try:
            import world_api
            from db.generate_on_demand import backfill_structure_occupants
            with world_api._generation_lock:
                backfill_structure_occupants(_conn, home)
        except Exception as e:
            print(f"[toll] keeper backfill failed ({home}): {e}")
        k = tolls.keeper_of(_conn, home)
    if k is None:
        return None
    shown = k[1]
    try:
        from db.name_knowledge import perceived_npc
        shown = perceived_npc(_conn, j.get("char_id"), k[0], k[1], roles=k[2])["name"]
    except Exception:
        pass
    # Home is wherever he stood (a room of his house, once it is built),
    # else the house itself — and a second "on" keeps the home the first
    # one recorded (he stands in the column by then).
    was = tick_engine._get_locations().get(k[0])
    prev = pe.get("keeper") or {}
    if prev.get("id") == k[0] and prev.get("home"):
        home = prev["home"]
    elif was and was != COLUMN_ROOM_ID:
        home = was
    keeper = {"id": k[0], "name": shown, "home": home}
    pe["keeper"] = keeper
    if pe.get("toll_outcome") is None:
        pe["toll_outcome"] = tolls.fresh_outcome(tolls.per_head(toll))
        # Coin counted from here on is coin handed over at this bar.
        try:
            import dialogue_actions as _dax
            _dax.GOLD_MOVES.clear()
        except Exception:
            pass
    tick_engine.register_journey(j)
    if _set_room:
        _set_room(k[0], COLUMN_ROOM_ID)
    return keeper


def _toll_talk_holds_column(j):
    """True while the keeper of the player's halted toll stands at the bar
    (in memory, in the column room): a toll talk is open or starting."""
    pe = _toll_talk_event(j)
    k = ((pe or {}).get("keeper") or {}).get("id")
    if not k:
        return False
    import tick_engine
    return tick_engine._get_locations().get(k) == COLUMN_ROOM_ID


def toll_chip(state, heads):
    """The toll's flag as the client's toll chip reads it: the flag itself
    plus what is owed now (the haggled price when a haggle landed) and
    whether it is settled (the chip hides)."""
    st = dict(state or {})
    owed = tolls.owed(st, heads)
    return {**st, "owed": owed, "owed_label": finance_model.fmt_lsd(owed),
            "decisive": st.get("outcome") in tolls.SETTLED_OUTCOMES}


# The keeper's Toll wedge (Atlas phase 4c): the intent tokens it arms and the
# attempt type each names. THE REGISTRY: main._execute_player_tokens passes
# these verbs through untouched (they are not deeds) and post_chat_turn reads
# them here, so they are neither demoted nor dropped on the way to the roll.
TOLL_INTENT_CTYPE = {"haggle": "haggle", "bribe": "bribery",
                     "intimidate": "intimidation"}


def toll_intent(tokens):
    """(ctype, keeper cid) for the first armed toll intent in a turn's
    composed tokens — a haggle, bribe or intimidate token aimed at the keeper
    of the player's halted toll while it is unsettled — else None."""
    wanted = [t for t in (tokens or [])
              if str((t or {}).get("verb") or "").strip().lower() in TOLL_INTENT_CTYPE]
    if not wanted:
        return None
    j = _player_journey()
    pe = _toll_talk_event(j)
    keeper = ((pe or {}).get("keeper") or {}).get("id")
    state = (pe or {}).get("toll_outcome")
    if not keeper or state is None or state.get("outcome") in tolls.SETTLED_OUTCOMES:
        return None
    for t in wanted:
        if t.get("target_cid") == keeper:
            return TOLL_INTENT_CTYPE[str(t["verb"]).strip().lower()], keeper
    return None


def can_toll_haggle(actor_id, actor_room, keeper_cid):
    """True when `actor_id` stands at a halted toll bar (the column room)
    talking to its keeper while the toll is still unsettled (Atlas 4c)."""
    if not actor_id or not keeper_cid or actor_room != COLUMN_ROOM_ID:
        return False
    j = _player_journey()
    if not j or j.get("char_id") != actor_id:
        return False
    pe = _toll_talk_event(j)
    keeper = ((pe or {}).get("keeper") or {}).get("id")
    state = (pe or {}).get("toll_outcome")
    return (keeper == keeper_cid and state is not None
            and state.get("outcome") not in tolls.SETTLED_OUTCOMES)


def toll_keeper_reason(cid):
    """The keeper's entry reason (main._admit_to_parley's `why`) when `cid`
    keeps the bar the player's journey is halted at, else None."""
    try:
        from db.journey_runtime import party_cids
        j = _player_journey()
        pe = _toll_talk_event(j) or {}
        if not pe or (pe.get("keeper") or {}).get("id") != cid:
            return None
        toll = pe.get("data") or {}
        _lord, lord_name = tolls.county_lord(_conn, toll.get("county"))
        return (f"a travelling lord's party of {len(party_cids(j))} has halted at "
                f"your toll bar. The toll is {tolls.rate_words(tolls.per_head(toll))} "
                f"a head, owed to {lord_name or 'the lord of this county'}, and you "
                "answer for every penny you let through.")
    except Exception as e:
        print(f"[toll] keeper reason skipped: {e}")
        return None


def toll_halt(j):
    """What the scene says of a toll halt: {kind, name, key, keeper} while
    the player's journey is held at a toll bar, else None."""
    pe = (j or {}).get("pending_event") or {}
    if not j or j.get("state") != "event" or pe.get("etype") != "tollgate":
        return None
    toll = pe.get("data") or {}
    return {"kind": toll.get("kind") or tolls.toll_kind(toll.get("name")) or "pass",
            "name": toll.get("name") or "the toll house",
            "key": pe.get("key"),
            "keeper": (pe.get("keeper") or {}).get("id")}


def note_toll_turn(winner_id=None, roll=None, violence=None):
    """After each parley turn at a toll bar: the keeper's dice (when he was
    the one answering) and any coin the party handed him move the toll's
    flag (tolls.next_outcome, tolls.settle_payment). Coin that pays the
    toll goes on from the keeper to the county's Count-tier treasury; what
    is left over stays with him. Returns the flag, or None off the bar."""
    import tick_engine
    from db.journey_runtime import party_cids
    try:
        import dialogue_actions as _dax
        moves = list(_dax.GOLD_MOVES)
        _dax.GOLD_MOVES.clear()
    except Exception:
        moves = []
    j = _player_journey()
    pe = _toll_talk_event(j)
    if pe is None or pe.get("toll_outcome") is None:
        return None
    keeper = (pe.get("keeper") or {}).get("id")
    if not keeper:
        return None
    party = set(party_cids(j))
    coin_in = sum(int(n) for a, b, n in moves if b == keeper and a in party)
    state = dict(pe["toll_outcome"])
    if winner_id == keeper:
        state = tolls.next_outcome(state, roll, bool(violence))
    state, credit = tolls.settle_payment(state, coin_in, len(party_cids(j)))
    if credit:
        # the keeper pays the treasury out of what the party handed him: ONE transfer
        tolls.credit_treasury(_conn, (pe.get("data") or {}).get("county"), credit,
                              payer=("char", keeper))
    if state != pe["toll_outcome"]:
        print(f"[toll] {pe.get('key')}: {pe['toll_outcome'].get('outcome')} -> "
              f"{state.get('outcome')}"
              + (f" (coin in {coin_in}, to the treasury {credit})" if coin_in else ""))
        pe["toll_outcome"] = state
        tick_engine.register_journey(j)
    return toll_chip(state, len(party_cids(j)))


@router.post("/api/travel/toll/hand_over")
def toll_hand_over():
    """"Hand over the toll" (phase 4c): the lord pays inside the keeper
    parley. Everything is re-checked here — a toll pending, the keeper's
    parley open, the flag not yet settled, the purse deep enough — then the
    leader is charged ONCE and the county's treasury credited ONCE, the flag
    is "paid", and one narrator beat joins the parley's transcript so the
    keeper and the riders know the coin has changed hands. A light purse is
    refused with a reason and charges nothing."""
    import mainref
    import tick_engine
    from db import travel_events as _te
    from db.journey_runtime import party_cids
    with _EVENT_RESOLVE_LOCK:
        j = _player_journey()
        pe = _toll_talk_event(j)
        if pe is None:
            return {"ok": False, "reason": "There is no toll to pay here."}
        keeper = (pe.get("keeper") or {}).get("id")
        state = pe.get("toll_outcome")
        m = mainref.live_main()
        members = set(getattr(m, "active_parley_members", None) or ()) if m else set()
        if not keeper or state is None or keeper not in members:
            return {"ok": False, "reason": "No keeper stands at the bar to take it."}
        heads = len(party_cids(j))
        if state.get("outcome") in tolls.SETTLED_OUTCOMES:
            return {"ok": False, "reason": "The toll is already settled.",
                    "toll": toll_chip(state, heads)}
        cost = tolls.owed(state, heads)
        leader = (j.get("party") or {}).get("leader") or j["char_id"]
        if _te._gold_of(_conn, leader) < cost:
            return {"ok": False, "reason": "The purse cannot meet the toll.",
                    "toll": toll_chip(state, heads)}
        # ONE transfer, leader -> the county's Count; the gold check above is the quote
        tolls.credit_treasury(_conn, (pe.get("data") or {}).get("county"), cost,
                              payer=("char", leader))
        state = dict(state, outcome="paid", cost=cost, handed_over=cost)
        pe["toll_outcome"] = state
        tick_engine.register_journey(j)
        beat = f"*The toll is counted into the keeper's box: {finance_model.fmt_lsd(cost)}.*"
        try:
            m.session_history.append(("Narrator", beat))
        except Exception as e:
            print(f"[toll] hand-over beat skipped: {e}")
        print(f"[toll] {pe.get('key')}: handed over {cost} in the parley")
    return {"ok": True, "beat": beat, "cost": cost, "toll": toll_chip(state, heads)}


def is_riding_and_talking():
    """True when the player parleys in the riding column.

    The road owns those minutes, not the castle bubble: ride_talk_advance
    tops the stride up to RIDE_TALK_MINUTES afterwards and journey_runtime
    advances the party, so a chat turn there must NOT also fire castle ticks.
    Same two gates ride_talk_advance itself uses, read-only.
    """
    try:
        import tick_engine
        j = _player_journey()
        # A column halted at a toll bar (or any road event) is NOT riding:
        # its talk spends castle-clock minutes and never moves the party.
        if not j or j.get("state") != "riding" or j.get("pending_event"):
            return False
        return tick_engine._get_locations().get(j["char_id"]) in (COLUMN_ROOM_ID, DECK_ROOM_ID)
    except Exception:
        return False


def ride_talk_advance(already_advanced_min):
    """Called by the chat turn endpoint after it advances the clock: while
    the player parleys in the riding column, each turn costs the road
    RIDE_TALK_MINUTES of real riding. Returns a status dict for the client
    (or None when the player isn't riding-and-talking)."""
    import mainref
    import tick_engine
    from db import journey_runtime
    _main = mainref.live_main()

    j = _player_journey()
    # Halted — at a toll bar talking with the keeper, or any road event —
    # the column does not advance under the words (phase 4b).
    if not j or j.get("state") != "riding" or j.get("pending_event"):
        return None
    locations = tick_engine._get_locations()
    if locations.get(j["char_id"]) not in (COLUMN_ROOM_ID, DECK_ROOM_ID):   # talk on deck counts
        return None

    # THE WORLD STANDS STILL UNDER A BUILD (JourneyBar, commit 3e6d7c93): a
    # talked ride raises the town ahead between turns (B6 talkStep: one
    # /api/world/raise step, ~3 s under _generation_lock). The column's step
    # below moves the party and may arrive it, so it waits for any step in
    # flight rather than running under it. The chat turn never holds this lock.
    # A city's charter step holds it 45-63 s inside one open Kuzu transaction on the
    # shared connection, so the wait is 90 s; if the lock is STILL not ours the column
    # does not step this turn (never touch the world under a build; the next turn will).
    import world_api as _wa
    if not _wa._generation_lock.acquire(timeout=90):
        print("[ride-talk] a town build held the world past 90 s; the column waits a turn")
        return None     # the not-riding answer: the turn is spoken, the road does not move under a build
    try:
        extra = max(0, RIDE_TALK_MINUTES - int(already_advanced_min or 0))
        if extra:
            _main.advance_time(_conn, extra)
        _gd, clock_end, _d, _t = _pa()._game_clock()
        events = []
        status = journey_runtime.advance_party(
            j, RIDE_TALK_MINUTES, events, clock_end, conn=_conn)
        arrival = None
        if status == "arrived":
            locs = tick_engine._get_locations()
            journey_runtime.arrive_party(_conn, j, locs.__setitem__, events)
            tick_engine._save_journeys(
                [x for x in tick_engine._load_journeys()
                 if x.get("char_id") != j["char_id"]])
            # `events`: the welcome at the gate speaks into the turn's narration,
            # as it does into a tick's (the tick's arrival passes its list too).
            tick_engine._player_arrival(j, events)
            homecoming_briefing(j, events)
            arrival = _ride_arrival()
        else:
            tick_engine.register_journey(j)
    finally:
        _wa._generation_lock.release()
    # THROUGH THE GATE (towns-missing B5): arriving is not an interruption. The
    # talk stays open on the companion's last line and the client offers
    # "Enter <town>" from `arrival` (the same nav a tick's arrival hands the
    # JourneyBar); only a halt or an event is the outriders' shout.
    interrupted = status not in ("riding", "arrived")
    if interrupted and _set_room and status != "arrived":
        # The talk is over — the road wants a decision. Everyone falls back
        # to 'on the road'; the JourneyBar picks it up from here. The
        # PLAYER's fallback goes through the move engine (both stores);
        # riders keep the live-position fast path.
        from db.journey_runtime import party_cids
        import move_engine
        for cid in party_cids(j):
            if cid == move_engine.player_id():
                try:
                    move_engine.place_player(j["from"],
                                             reason="ride-interrupt")
                except Exception:
                    _set_room(cid, j["from"])
            else:
                _set_room(cid, j["from"])
    return {
        "minutes": RIDE_TALK_MINUTES,
        "state": "done" if status == "arrived" else j.get("state", "riding"),
        "frac": journey_runtime.party_frac(j) if status != "arrived" else 1.0,
        "interrupted": interrupted,
        "arrived": status == "arrived",
        "arrival": arrival,
        "events": events,
        "sea_news": passage.sea_news(events),
    }


# The places a ride's arrival is named for: the town (or castle, mine, inn) he
# rides in at, never the room the arrival law stood him in.
_ARRIVAL_PLACE_TYPES = ("Settlement", "Village", "Fortification", "Mine", "Traveler's Inn")


def _ride_arrival():
    """Where a ride-and-talk arrival left the lord, for the client's gate chip:
    {"name", "nav", "ride_in"} — nav is player_api._nav_from_chain (what the
    JourneyBar's arrival hands gotoNav); ride_in is true when the arrival law
    stood him INDOORS (his own keep's entrance hall), "Ride in" not "Enter".
    None when the chain cannot be read (the client then falls back to the map)."""
    try:
        pa = _pa()
        pid = pa._player()[0]
        hidden = sites.hidden_ids(_conn)
        chain, _p = pa._player_chain(pid, hidden=hidden)
        if not chain:
            return None
        eff_hidden = hidden
        if hidden:
            with _engine_hidden_scope(hidden) as eff_hidden:
                chain = _visible_chain(chain, eff_hidden)
            if not chain:
                return None
        nav = pa._nav_from_chain(chain, hidden=eff_hidden)
        place = next((l for l in chain if l.get("type") in _ARRIVAL_PLACE_TYPES), chain[0])
        return {"name": place.get("name") or "your destination", "nav": nav,
                "ride_in": bool(nav.get("interior") or nav.get("room"))}
    except Exception as e:
        print(f"[travel] ride arrival nav skipped: {e}")
        return None


# NO CANNED FIRESIDE TALK. A fixed catalogue of exchanges used to be read out
# at every evening camp ("_CAMPFIRE_LINES", two of the party trading four
# lines), sometimes putting words in the PLAYER's mouth and naming guards whose
# names he had never learned (playtest 2026-09-23). The user's design forbids
# canned speech, so it is gone: the camp is quiet until the fire can talk for
# real (a background npc_scene between two of the party, which needs the room
# payload's overheard channel to reach a room outside any fort).


def _vignette_party(j, cap_guards=None):
    """Who shares the fire: leader, companions, and the guards — ALL of them
    by default (playtest 2026-09-23: only two of four guards were ever at the
    camp; the rest stayed LOCATED_IN the leg's origin, on day one back at the
    keep). `cap_guards` still trims the list for a caller that wants fewer."""
    from db.journey_runtime import party_cids
    party = j.get("party") or {}
    cids = [party.get("leader") or j["char_id"]]
    cids += list(party.get("companions") or [])
    cids += list(party.get("knights") or [])
    guards = sorted(party.get("guards") or [],
                    key=lambda c: zlib.crc32(f"{c}|{j.get('trip_id')}|fire".encode()))
    cids += guards if cap_guards is None else guards[:cap_guards]
    seen, out = set(), []
    for c in cids:
        if c not in seen:
            seen.add(c)
            out.append(c)
    return out


# Which halt this PROCESS has already seated: (trip_id, leg_index). Live-only
# by design — a fresh boot is exactly the case the re-seating exists for, and
# a fresh boot has an empty dict.
_seated_stop = {"key": None}


def _seat_party_at_stop(j):
    """Where the night stands, with the vignette party seated in it. MUTATES
    `j` (the stash and the stop's resolved_inn); the caller persists.

    THE ONE DOOR to the evening's seating, because the room map is LIVE-ONLY
    and the DB is not (playtest 2026-09-17). The party is placed in the DB at
    the halt's STRUCTURE and seated in its ROOM in memory; on a fresh boot the
    live map is re-seeded from LOCATED_IN, which knows the structure and
    nothing of the room — so a save reloaded at a camp showed an empty camp
    until /api/travel/stop happened to be called again. travel_status() polls
    first and now calls this, so the camp is peopled before the client asks
    for the building at all.

    Idempotent, and the stash is the marker: a cid already in j["stash_rooms"]
    has been moved once already, and re-stashing would record the CAMP as the
    place to put him back. Only the in-memory seating is redone.

    Returns {"stop", "building_id", "room_id", "inn", "present", "dirty"};
    `dirty` is True when j was changed and owes a register_journey.
    """
    from db.journey_runtime import current_stop
    stop = current_stop(j)

    building_id = None
    room_id = None
    under_a_roof = False
    if stop.get("type") == "inn" and stop.get("poi_id"):
        from db.generate_on_demand import ensure_poi_structures
        structures = ensure_poi_structures(_conn, stop["poi_id"])
        if structures:
            building_id = structures[0]["id"]
            room_id = _social_room(building_id)
            under_a_roof = room_id is not None
    elif stop.get("type") == "settlement" and stop.get("poi_id"):
        # Sleep at the settlement's inn or tavern if it keeps one already
        # built (confirm raises it: _materialise_halts); otherwise the party
        # camps outside the walls. THE SAME HOUSE the lodging ledger books
        # (lodging.halt_structure: best grade first, one fixed order) — the
        # old substring name test took a Skinner's for an inn and picked
        # whichever house the graph listed first.
        bid = lodging.halt_structure(_conn, stop)
        if bid:
            rid = _social_room(bid)
            if rid:
                building_id, room_id, under_a_roof = bid, rid, True
    # Where the night actually landed, so /continue can offer (or refuse)
    # the innkeeper's supper.
    dirty = stop.get("resolved_inn") != under_a_roof
    stop["resolved_inn"] = under_a_roof
    if room_id is None and _is_ship(j):
        # A NIGHT AT SEA is spent on the DECK, never at a roadside camp (take-ship).
        ensure_deck(_conn)
        building_id = DECK_STRUCT_ID
        room_id = DECK_ROOM_ID
    elif room_id is None:
        ensure_camp(_conn)
        building_id = CAMP_STRUCT_ID
        room_id = CAMP_ROOM_ID

    # The evening is REAL: the party is physically placed at the halt (the
    # structure node, per the game's LOCATED_IN convention; the room map
    # seats them inside). Their true placements ride on the journey row and
    # are restored when the party moves on.
    stash = dict(j.get("stash_rooms") or {})
    present = []
    # Named as the lord knows them (playtest 2026-09-23: the camp named
    # guards whose names he had never learned). The column's rule, which is
    # the planner's (_seat_companions): himself and family always, else
    # KNOWS_NAME, else what the eye sees (perceived_npc).
    from db.name_knowledge import named_set, perceived_npc
    pid = j.get("char_id")
    try:
        named = named_set(_conn, pid)  # None = fail-open (pre-feature world)
    except Exception:
        named = None
    try:
        _p = _pa()
        fam_ids = _p._family_ids(_p._family_of(pid))
    except Exception:
        fam_ids = set()
    for cid in _vignette_party(j):
        if cid not in stash:
            stash[cid] = _db_room_of(cid)
            _db_place(cid, building_id)
            dirty = True
        if _set_room:
            _set_room(cid, room_id)
        r = _conn.execute("MATCH (c:Character {id: $id}) RETURN c.name, "
                          "c.roles, c.gender", {"id": cid})
        row = r.get_next() if r.has_next() else (cid, [], None)
        known = (cid == pid or cid in fam_ids or named is None
                 or cid in named)
        try:
            shown = perceived_npc(_conn, pid, cid, row[0], roles=row[1],
                                  gender=row[2], known=known,
                                  fam_ids=fam_ids)["name"]
        except Exception:
            shown = row[0] if known else "someone"
        present.append({"id": cid, "name": shown})
    j["stash_rooms"] = stash

    return {"stop": stop, "building_id": building_id, "room_id": room_id,
            "inn": under_a_roof, "present": present, "dirty": dirty}


def _ensure_lodged(j, stop):
    """Tonight's beds, booked if the arrival has not booked them (a journey
    halted by hand, a save from before the ledger). IDEMPOTENT: the marker is
    stop["lodged"], so a poll or a retire that re-enters books and charges
    nothing twice. MUTATES `stop` (the caller registers the journey). Returns
    the lodged record, or None at a camp."""
    if stop.get("lodged") is not None or stop.get("type") not in ("inn", "settlement"):
        return stop.get("lodged")
    try:
        return lodging.lodge_party_at_halt(_conn, j, stop, _abs_now())
    except Exception as exc:
        print(f"[lodging] booking at {stop.get('name')} skipped: {exc}")
        return None


@router.get("/api/travel/stop")
def travel_stop():
    """The evening vignette: where the party halts, and who sits at the fire.
    Idempotently places the party (in-memory rooms only) so the interior
    tier's live scene works untouched."""
    j = _player_journey()
    if not j:
        raise HTTPException(status_code=404, detail={"reason": "not_travelling"})
    if j.get("state") != "at_stop":
        raise HTTPException(status_code=409, detail={"reason": "still_riding"})

    seat = _seat_party_at_stop(j)
    # The beds are booked on ARRIVAL (journey_runtime.advance_party); this is
    # the backstop for a halt the arrival never reached.
    _ensure_lodged(j, seat["stop"])
    import tick_engine
    tick_engine.register_journey(j)

    return {
        "stop": seat["stop"],
        "building_id": seat["building_id"],
        "room_id": seat["room_id"],
        "inn": seat["inn"],
        "present": seat["present"],
        "provisions": j.get("provisions", 0),
        "party_size": len(_vignette_party(j)),
        # What is booked, what each other lodging would cost as a CHANGE,
        # and the supper (db/lodging.vignette_view): None at a camp.
        "lodging": lodging.vignette_view(_conn, j, seat["stop"]),
    }


class LodgingBody(BaseModel):
    lodging: str


@router.post("/api/travel/lodging")
def travel_lodging(body: LodgingBody):
    """Change tonight's lodging from the dusk vignette. A dearer lodging costs
    the difference; a cheaper one is refunded the difference out of the house's
    till (db/lodging.change_stay's refund rule). 409 when the party is not
    halted at an inn, or the house or the purse cannot make the change."""
    import tick_engine
    j = _player_journey()
    if not j:
        raise HTTPException(status_code=404, detail={"reason": "not_travelling"})
    if j.get("state") != "at_stop":
        raise HTTPException(status_code=409, detail={"reason": "still_riding"})
    from db.journey_runtime import current_stop, party_cids
    stop = current_stop(j)
    _ensure_lodged(j, stop)
    if not (stop.get("lodged") or {}).get("structure_id"):
        raise HTTPException(status_code=409, detail={
            "reason": "no_inn", "message": "There is no inn here to change a booking at."})
    res = lodging.change_stay(_conn, stop, body.lodging, party_cids(j), _abs_now(),
                              hints=lodging._party_hints(j))
    if not res["ok"]:
        raise HTTPException(status_code=409, detail={
            "reason": "refused", "message": res["reason"]})
    tick_engine.register_journey(j)
    d = res["diff"]
    said = (f"You take {lodging.LABELS[res['lodged']['applied']].lower()}: "
            + (f"{finance_model.fmt_lsd(d)} more." if d > 0 else
               f"{finance_model.fmt_lsd(-res['moved'])} back." if d < 0 and res["moved"] < 0 else
               "nothing back." if d < 0 else "no change in the price."))
    return {"ok": True, "message": said, "diff": d,
            "lodging": lodging.vignette_view(_conn, j, stop)}


class AutopilotBody(BaseModel):
    on: bool = True
    sally_confirm: bool = False     # the sally port (PLAN_SALLY S1d): same flag as set_out


@router.post("/api/travel/autopilot")
def travel_autopilot(body: AutopilotBody):
    """'Just arrive': stops resolve themselves (provisions still spend,
    journal still writes). If currently paused at a stop, autopilot also
    settles this evening and rides on."""
    import tick_engine
    from db.journey_runtime import (current_stop, hard_leg_index, is_well_fed,
                                    party_cids, spare_after_tonight)
    from db.travel_model import BREAK_CAMP_MIN, WAKE_MINUTE

    j = _player_journey()
    if not j:
        raise HTTPException(status_code=404, detail={"reason": "not_travelling"})
    if body.on and j.get("state") == "at_stop":
        caught = _journey_door(j, body.sally_confirm)
        if caught:
            return caught
    j["auto"] = bool(body.on)
    _parley_closed = False
    if body.on and j.get("state") == "at_stop":
        pa = _pa()
        stop = current_stop(j)
        prov_before = int(j.get("provisions", 0) or 0)
        # Tonight's worth, read BEFORE the decrement and the leg_index bump:
        # deep sacks sup well (Generous provisions), and a leg ridden hard
        # is paid for at its halt (ride hard) — 2026-09-22.
        well_fed = prov_before > 0 and is_well_fed(
            spare_after_tonight(j, prov_before, len(party_cids(j))))
        hard_idx = hard_leg_index(j)
        j["provisions"] = max(0, int(j.get("provisions", 0)) - len(party_cids(j)))
        _gd, g_time, _d, _t = pa._game_clock()
        # The night abed is until_wake; the party is not in the saddle again
        # until BREAK_CAMP_MIN after it. road_night below is handed the SLEEP,
        # never the delay — the extra hour is tents and horses, not rest
        # (playtest 2026-09-17).
        until_wake = (WAKE_MINUTE - g_time) % 1440 or 1440
        j["delay_min"] = round(until_wake + (0 if _is_ship(j) else BREAK_CAMP_MIN)
                               + float(stop.get("detour_min", 0) or 0), 1)
        j["leg_index"] = int(j.get("leg_index", 0)) + 1
        j["state"] = "riding"
        # The steward settles this evening the same as any other: the party
        # eats what is in the sacks (or forages if they are empty). No
        # innkeeper is paid on autopilot, so no supper — but beds the arrival
        # BOOKED were paid for (journey_runtime.advance_party), and the lord
        # sleeps in them: no rough night.
        slept_in_beds = (stop.get("lodged") or {}).get("slept") == "beds"
        try:
            import player_needs
            # The party rides with him on autopilot as surely as it does at a
            # played halt: who is at the fire is handed over either way
            # (2026-09-17).
            player_needs.road_supper(
                _conn, "stores" if prov_before > 0 else "forage",
                party=_vignette_party(j), well_fed=well_fed)
            hard = (hard_idx is not None
                    and player_needs.road_hard_day(_conn, j, hard_idx))
            player_needs.road_night(_conn, j, until_wake, bed=slept_in_beds, hard=hard)
            if well_fed:
                player_needs.road_party_fare(_conn, j, well_fed=True)
        except Exception as e:
            print(f"[needs] road supper skipped: {e}")
        # Tear down any open halt scene before unstashing and re-registering (see travel_continue).
        try:
            from db import departure as _dep_ap
            _td_ap = _dep_ap.teardown_player_scene(
                _conn, j.get("char_id") or pa._player()[0],
                note=_dep_ap.DEPART_NOTE_CONTINUE,
                bank=True, party=party_cids(j))
            _parley_closed = bool(_td_ap.get("parley_closed"))
        except Exception as exc:
            print(f"[travel] autopilot scene teardown skipped: {exc}")
        _unstash_party(j)
        # A HALT'S KEYS GO BACK as the party rides on (inn-arrival W2c; see travel_continue).
        try:
            from db import key_deeds as _kd_ha
            _kd_ha.halt_ride_on(_conn, (stop.get("lodged") or {}).get("structure_id"),
                                party_cids(j))
        except Exception as exc:
            print(f"[travel] halt keys not returned: {exc}")
        try:
            from db import bodies as _bodies_ap, drama_engine as _de_ap
            _bodies_ap.clear_transient(_conn, (CAMP_ROOM_ID, DECK_ROOM_ID), _de_ap.now_abs(_conn))
        except Exception as exc:
            print(f"[travel] transient bodies clear skipped: {exc}")
        if _set_room:
            for cid in party_cids(j):
                _set_room(cid, j["from"])
    tick_engine.register_journey(j)
    return {"ok": True, "auto": j["auto"], "parley_closed": _parley_closed}


class ContinueBody(BaseModel):
    inn_supper: bool = False
    sally_confirm: bool = False     # the sally port (PLAN_SALLY S1d)


@router.post("/api/travel/continue")
def travel_continue(body: ContinueBody):
    """Retire for the night: settle the evening's costs, sleep to 06:00
    (the rest becomes delay the next ticks consume), strike camp, and ride on
    at 07:00."""
    import tick_engine
    from db.journey_runtime import (current_stop, hard_leg_index, is_well_fed,
                                    party_cids, spare_after_tonight)
    from db.travel_model import BREAK_CAMP_MIN, WAKE_MINUTE

    j = _player_journey()
    if not j:
        raise HTTPException(status_code=404, detail={"reason": "not_travelling"})
    if j.get("state") != "at_stop":
        raise HTTPException(status_code=409, detail={"reason": "still_riding"})

    caught = _journey_door(j, body.sally_confirm)    # before anything is paid
    if caught:
        return caught
    pa = _pa()
    stop = current_stop(j)
    size = len(party_cids(j))
    notes = []
    innish = stop.get("type") == "inn" or bool(stop.get("resolved_inn"))
    # What was in the sacks BEFORE tonight's decrement is what the party ate:
    # `provisions` after it can be zero on the very evening they dined.
    prov_before = int(j.get("provisions", 0) or 0)
    supper, bed = ("stores" if prov_before > 0 else "forage"), False
    # THE BEDS WERE BOOKED ON ARRIVAL (journey_runtime.advance_party; the
    # backstop here covers a halt it never reached) and paid then — never a
    # second charge at the retire. They are what the lord's night is slept in.
    lodged = _ensure_lodged(j, stop) if innish else None
    house = (lodged or {}).get("structure_id")
    if lodged and lodged.get("slept") == "beds":
        bed = True
        notes.append(
            f"Lodged at {lodged.get('sign_name') or 'the inn'}: "
            f"{(lodged.get('label') or 'beds').lower()} — "
            f"{finance_model.fmt_lsd(lodged.get('paid') or 0)} paid on arrival.")
    elif lodged and lodged.get("slept") == "taproom":
        notes.append("No bed was paid for; the party sleeps on the taproom floor.")
    if body.inn_supper and innish:
        _prow = pa._player()
        gold = _prow[2] or 0
        # On the footing the night was booked on: a keeper who took him for
        # gentry at the door charges the gentry supper too.
        house_cost = (lodging.supper_cost(_conn, house, size,
                                          gentry=bool((lodged or {}).get("gentry")))[0]
                      if house else 0)
        if house_cost > 0:
            # SUPPER IS ITS OWN MEAL, priced by the house (place AND quality)
            # and paid to its till — the beds are not in it any more.
            paid = lodging.pay_till(_conn, _prow[0], house, house_cost, "supper at the inn")
            if paid >= house_cost:
                notes.append(f"Supper for {size}: {finance_model.fmt_lsd(house_cost)}.")
                supper = "inn"
            else:
                j["provisions"] = max(0, int(j.get("provisions", 0)) - size)
                notes.append("The purse is too light for the innkeeper; the party eats its own stores.")
        else:
            # An inn with no house to price at (a halt flagged an inn, no
            # building behind it): the old flat per-head supper and beds,
            # bought from nobody in particular — the coin leaves the world.
            cost = travel_model.INN_SUPPER_GOLD * size
            if gold >= cost:
                purse.pay(_conn, _prow[0], cost, why="inn supper and beds")
                notes.append(f"Supper and beds for {size}: {finance_model.fmt_lsd(cost)}.")
                supper, bed = "inn", True   # the beds are bought with the supper
            else:
                j["provisions"] = max(0, int(j.get("provisions", 0)) - size)
                notes.append("The purse is too light for the innkeeper; the party eats its own stores.")
    else:
        j["provisions"] = max(0, int(j.get("provisions", 0)) - size)
    # Tonight's worth, read off the sacks BEFORE the decrement above and
    # BEFORE the leg_index bump below (2026-09-22): a stores supper from deep
    # sacks sups well (Generous provisions); a leg ridden hard is paid for at
    # its halt, once (ride hard).
    well_fed = supper == "stores" and is_well_fed(
        spare_after_tonight(j, prov_before, size))
    hard_idx = hard_leg_index(j)

    _g_date, g_time, _d, _t = pa._game_clock()
    # Two different numbers from here on: until_wake is the hours ABED, and
    # delay_min is the wall time before the party moves again, which is that
    # night PLUS the break-camp hour (playtest 2026-09-17).
    until_wake = (WAKE_MINUTE - g_time) % 1440 or 1440
    # No tents to strike aboard a ship: the sails go up at the wake (take-ship).
    j["delay_min"] = round(until_wake + (0 if _is_ship(j) else BREAK_CAMP_MIN)
                           + float(stop.get("detour_min", 0) or 0), 1)
    if j["provisions"] <= 0 and not (body.inn_supper and innish):
        notes.append("The provision sacks are empty; tomorrow the party forages as it goes.")
        j["delay_min"] = round(j["delay_min"] + 120, 1)
    j["leg_index"] = int(j.get("leg_index", 0)) + 1
    j["state"] = "riding"
    # The lord's own body at the halt: supper now, and the night STAMPED for
    # the wake — see player_needs.road_night for why the sleep cannot be
    # credited here. `until_wake` alone, never j["delay_min"]: that number
    # carries the stop's detour, the forage penalty and the break-camp hour,
    # and none of those is sleep.
    hard = False
    try:
        import player_needs
        player_needs.road_supper(_conn, supper, party=_vignette_party(j),
                                 well_fed=well_fed)
        hard = (hard_idx is not None
                and player_needs.road_hard_day(_conn, j, hard_idx))
        player_needs.road_night(_conn, j, until_wake, bed=bed, hard=hard)
        if well_fed:
            player_needs.road_party_fare(_conn, j, well_fed=True)
    except Exception as e:
        print(f"[needs] road supper skipped: {e}")
    if well_fed:
        notes.append("The sacks are deep; the party sups well tonight.")
    if hard:
        notes.append("A hard day in the saddle — the party is saddle-sore tonight.")
    # Tear down any open halt scene before unstashing and re-registering.
    _parley_closed = False
    try:
        from db import departure as _dep_cn
        _td_cn = _dep_cn.teardown_player_scene(
            _conn, j.get("char_id") or pa._player()[0],
            note=_dep_cn.DEPART_NOTE_CONTINUE,
            bank=True, party=party_cids(j))
        _parley_closed = bool(_td_cn.get("parley_closed"))
    except Exception as exc:
        print(f"[travel] continue scene teardown skipped: {exc}")
    # The fire burns down; the vignette party returns to their true rooms
    # (DB) and everyone is "on the road" again in the live room map.
    _unstash_party(j)
    # A HALT'S KEYS GO BACK as the party rides on (inn-arrival W2c): no muster stands between
    # the bed and the saddle, so the house takes what it cut them (never a theft).
    try:
        from db import key_deeds as _kd_h
        _kd_h.halt_ride_on(_conn, house or ((stop.get("lodged") or {}).get("structure_id")),
                           party_cids(j))
    except Exception as exc:
        print(f"[travel] halt keys not returned: {exc}")
    try:
        from db import bodies as _bodies_tr, drama_engine as _de_tr
        _bodies_tr.clear_transient(_conn, (CAMP_ROOM_ID, DECK_ROOM_ID), _de_tr.now_abs(_conn))
    except Exception as exc:
        print(f"[travel] transient bodies clear skipped: {exc}")
    tick_engine.register_journey(j)
    if _set_room:
        for cid in party_cids(j):
            _set_room(cid, j["from"])

    night_line = ("A night at sea"
                  if _is_ship(j)
                  else "A night at " + stop.get("name", "an inn")
                  if stop.get("type") == "inn"
                  else "A night in " + stop.get("name", "a settlement")
                  if stop.get("type") == "settlement"
                  else "A night under the stars beside the road")
    pa._write_player_memory(
        pa._player()[0], night_line + ".",
        # File under the halt itself, not the departure castle (playtest 2026-09-17).
        loc_id=stop.get("poi_id") or (DECK_STRUCT_ID if _is_ship(j) else CAMP_STRUCT_ID) or j["from"],
        dedup_key=f"{j.get('trip_id')}_{j.get('leg_index')}_night")

    return {
        "ok": True,
        "notes": notes,
        "provisions": j["provisions"],
        "sleep_minutes": j["delay_min"],
        "parley_closed": _parley_closed,
        "journey": travel_status()["journey"],
    }


@router.get("/api/travel/event")
def travel_event():
    """The road event the party is currently held by, with its choices."""
    from db import travel_events
    j = _player_journey()
    if not j or not j.get("pending_event"):
        raise HTTPException(status_code=404, detail={"reason": "no_event"})
    return {"event": travel_events.describe(_conn, j, j["pending_event"])}


class EventBody(BaseModel):
    choice: str


# One resolve at a time (playtest 2026-09-22): FastAPI runs this sync handler
# on a threadpool, so a double-click sent two requests that each loaded the
# journey before either saved it — both saw the event pending and both paid
# it. Under the lock the second load sees the first one's save.
_EVENT_RESOLVE_LOCK = threading.Lock()


@router.post("/api/travel/event/resolve")
def travel_event_resolve(body: EventBody):
    """Face what waits: apply the chosen course, settle its costs, ride on."""
    import tick_engine
    from db import travel_events
    with _EVENT_RESOLVE_LOCK:
        j = _player_journey()
        if not j or not j.get("pending_event"):
            raise HTTPException(status_code=404, detail={"reason": "no_event"})
        try:
            pid_before = _pa()._player()[0]
        except Exception:
            pid_before = (j.get("party") or {}).get("leader") or j.get("char_id")
        out = travel_events.resolve(_conn, j, j["pending_event"], body.choice)
        pid_after, alive_after = None, False
        try:
            r = _conn.execute(
                "MATCH (c:Character) WHERE 'Player' IN c.roles "
                "RETURN c.id, coalesce(c.is_dead, false) ORDER BY c.id LIMIT 1")
            if r.has_next():
                row_p = r.get_next()
                pid_after = row_p[0]
                alive_after = not bool(row_p[1])
        except Exception:
            pass
        if pid_after and pid_after == pid_before and alive_after and j.get("is_player"):
            tick_engine.register_journey(j)
    try:
        j_view = travel_status()["journey"]
    except Exception:
        j_view = None
    return {"ok": True, **out, "journey": j_view}


@router.get("/api/travel/status")
def travel_status():
    """The player's active party journey, if any — itinerary view for the HUD."""
    pa = _pa()
    pid = pa._player()[0]
    j = _travelling_party(pid)
    if not j or j.get("v") != 2:
        out = {"journey": None}
    else:
        hidden = sites.hidden_ids(_conn)
        eff_hidden = frozenset()
        masked = False
        if hidden:
            with _engine_hidden_scope(hidden) as eff_hidden:
                masked = _journey_touches_hidden(j, eff_hidden)
        if masked:
            out = {"journey": None}
        else:
            # THE CAMP IS PEOPLED BEFORE THE CLIENT ASKS FOR IT (playtest 2026-09-17).
            # The seating is half live-only, and a fresh boot re-seeds the room map
            # from LOCATED_IN — which holds the halt's STRUCTURE and not its room — so
            # a save reloaded at a camp showed the player alone by the fire until
            # /api/travel/stop was called again. The client polls THIS first
            # (backend.log lines 45-47), so it is the honest place to seat them.
            # Once per halt per process: _set_room is a live write, and redoing it on
            # every poll would drag the party back to the fire whenever anyone walked
            # off it.
            if j.get("state") == "at_stop":
                key = (j.get("trip_id"), int(j.get("leg_index", 0) or 0))
                if _seated_stop["key"] != key:
                    try:
                        if _seat_party_at_stop(j)["dirty"]:
                            import tick_engine
                            tick_engine.register_journey(j)
                        _seated_stop["key"] = key
                        print(f"[travel] the halt is seated again after a reload ({key[1]})")
                    except Exception as e:
                        print(f"[travel] re-seating the halt skipped: {e}")
            from db.journey_runtime import party_cids, party_frac
            to_node = pa._node(j["to"])
            raw_legs = j.get("itinerary") or []
            if eff_hidden:
                itinerary = [
                    {**leg, "alternatives": [
                        a for a in (leg.get("alternatives") or [])
                        if not _alt_touches_hidden(a, eff_hidden)
                    ]} if leg.get("alternatives") else leg
                    for leg in raw_legs
                ]
            else:
                itinerary = raw_legs
            out = {
                "journey": {
                    "trip_id": j.get("trip_id"),
                    "to": j["to"],
                    "to_name": to_node[1] if to_node else j["to"],
                    "auto": bool(j.get("auto")),
                    "mode": j.get("mode", "foot"),
                    # AT SEA (take-ship): the bar must not say "road" or "saddle", offer Edit route,
                    # or send him to the road scene; `deck_room_id` is where the halt and the talk sit.
                    "by_sea": bool(j.get("by_sea")),
                    "deck_room_id": DECK_ROOM_ID if _is_ship(j) else None,
                    "cast_ashore": bool(j.get("cast_ashore")),
                    "state": j.get("state", "riding"),
                    "leg_index": j.get("leg_index", 0),
                    "minutes_done": j["minutes_done"],
                    "minutes_total": j["minutes_total"],
                    "frac": party_frac(j),
                    "provisions": j.get("provisions", 0),
                    "party_size": len(party_cids(j)),
                    "itinerary": itinerary,
                    "path": j.get("path"),
                    "delay_min": j.get("delay_min", 0),
                    "horse": j.get("horse"),
                }
            }
    try:
        from db import weather
        _w = weather.viewer_weather(_conn, pid)
        if _w is not None:
            out["weather"] = _w
    except Exception as exc:
        print(f"[weather] travel_status skipped: {exc}")
    return out


# ---------------------------------------------------------------------------
# Take ship (towns M2/P4, 2026-11-13): passage from the Docks of an active port. The facts, the
# gate and the fare live in db/passage.py; these are its doors. Nothing here needs a muster: the
# lord is AT the quay with his company, so the voyage registers at once.
# ---------------------------------------------------------------------------

_PASSAGE_STATUS = {"no_coin": 402, "captive": 423, "besieged": 423,
                   "not_in_docks": 409, "not_a_port": 409, "no_dockmaster": 409,
                   "on_the_road": 409, "pending_exists": 409, "carrying_lots": 409}


@router.get("/api/passage/options")
def passage_options(structure_id: Optional[str] = None):
    """The Take-ship panel: always 200. `ok` False carries a plain `reason` code and `message`
    (not inside the Docks, not a seaport, no dockmaster, already afloat...) and no destinations;
    `ok` True lists the ports on these waters with sailing days and the fare for his party."""
    pid = _pa()._player()[0]
    return passage.options(_conn, pid, structure_id=structure_id)


class EmbarkBody(BaseModel):
    dest_id: str
    structure_id: Optional[str] = None
    # Which of the company that stands with him sails (default: all of them).
    ride_with: Optional[list[str]] = None


@router.post("/api/passage/embark")
def passage_embark(body: EmbarkBody):
    """Take ship for `dest_id`: the fare moves lord -> dockmaster, the voyage registers as a v2
    journey (mode "ship"). A refusal is an HTTP error with {reason, message}; nothing moved."""
    pid = _pa()._player()[0]
    res = passage.embark(_conn, pid, body.dest_id, structure_id=body.structure_id,
                         ride_with=body.ride_with)
    if not res.get("ok"):
        raise HTTPException(status_code=_PASSAGE_STATUS.get(res.get("reason"), 422), detail={
            "reason": res.get("reason"), "message": res.get("message")})
    res["journey_status"] = travel_status()["journey"]
    return res
