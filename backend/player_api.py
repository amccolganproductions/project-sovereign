"""
Player-centric HTTP API for the HUD bar (CK3-style lower bar).

Everything the player should never have to wonder about: who am I, where am
I, who do I know, who rules what, what do I remember, how do I travel. All
knowledge is masked server-side by the same tier system /api/room uses
(stranger / acquaintance / inner circle).

Wire-up (main.py, after character_locations exists):
    import player_api
    player_api.configure(conn, route_engine,
                         get_room=character_locations.get,
                         set_room=character_locations.__setitem__)
    app.include_router(player_api.router)
"""
import datetime
import json
import os
import random
import re
import sys
import threading
import uuid

import kuzu

from fastapi import APIRouter, Body, HTTPException
from pydantic import BaseModel

from relationship_text import regard_bars, regard_phrase
from db.ages import is_infant as _is_infant
from db import finance_model
from db import masked_presence as _masked_presence
from db import physique as physique_mod
from db import secret_store as _secrets

router = APIRouter()

_conn = None
_route_engine = None
_get_room = None
_set_room = None
_ai_client = None  # shared llama.cpp client (main.ai_client), for the intro chronicle

# Roles that seat a character at the council table.
# "Liege" was here (2026-10-18: removed): a liege holds no seat at his
# vassal's table, and the stamped role it matched is a legacy marker that
# never moved. Who the liege is comes from db/lieges.py.
COUNCIL_ROLES = {
    "Chancellor", "Marshal", "Steward", "Spymaster", "Seneschal", "Advisor",
    "Chaplain", "Court Chaplain", "Physician", "Court Physician",
    "Captain of the Guard",
}
# The chaplain's seat goes by many names — Court Volkhv, Court Imam, Court
# Godi… one per faith. Pull them from the catalog so a pagan realm seats its
# clergy too (the fixed set above only knew the Christian styles).
try:
    from db.religion_catalog import CATALOG as _FAITH_CATALOG
    COUNCIL_ROLES |= {
        e["clergy"]["court"] for e in _FAITH_CATALOG.values()
        if e.get("clergy", {}).get("court")
    }
except Exception:
    pass

# player 10-29: minor offices are met in play, not on the intro.
INTRO_EXCLUDED_COUNCIL_ROLES = {
    "Captain of the Guard", "Physician", "Court Physician",
}

# LocationNode.type -> which client tier shows it.
NAV_TIER = {
    "Room": "interior",
    "Structure": "interior",
    "Settlement": "settlement",
    "Village": "settlement",
    "County": "county",
    "Duchy": "overworld",
    "Kingdom": "overworld",
}

TIER_ORDER = {"King": 0, "Duke": 1, "Count": 2}


def _clean_title_name(name):
    """Worldgen doubles the style for kingdoms ("Kingdom of Kingdom of X")."""
    for prefix in ("Kingdom of ", "Duchy of ", "County of "):
        if name and name.startswith(prefix + prefix):
            return name[len(prefix):]
    return name


def configure(conn, route_engine=None, get_room=None, set_room=None, ai_client=None, rebind=False):
    global _conn, _route_engine, _get_room, _set_room, _ai_client, _reader, _opening_kicked
    _conn = conn
    _reader = None
    if not rebind:
        _opening_kicked = False
    _route_engine = route_engine
    _get_room = get_room
    _set_room = set_room
    _ai_client = ai_client
    from db.pose_store import ensure_column

    ensure_column(conn)
    # The new-game chronicle is frozen here once, per world (survives reloads).
    try:
        conn.execute("ALTER TABLE GameState ADD intro_payload STRING DEFAULT ''")
    except Exception:
        pass  # already present
    # The inner circle wears the ★ by default (once per soul; pump's daily
    # sweep handles mid-game promotions — this catches up after a reload).
    try:
        from db.idle_engine import seed_inner_circle_stars
        seed_inner_circle_stars(conn)
    except Exception as exc:
        print(f"[stars] boot seeding skipped: {exc}")
    try:
        from db.edge_memory_engine import ensure_memory_node_narrative_column
        ensure_memory_node_narrative_column(conn)
    except Exception as exc:
        print(f"[memories] narrative column ensure skipped: {exc}")
    # A new world (boot or switch): the intro slides' prose starts being
    # written NOW, in the background, while the player is still on loading
    # screens - not when the slideshow finally asks for it.
    try:
        _spotlight_world_changed(prestaff=not rebind)  # a rebind (snapshot/span reopen) is the SAME world: never prestaff
    except Exception as exc:
        print(f"[intro] spotlight early start skipped: {exc}")


# A SECOND, READ-ONLY connection on the same Database, for the dev x-ray
# (character_debug_dump). Its ~150 catalog-walking queries on the shared
# connection queued every room read and pulse behind it (22-27 s dumps in
# play, 7 of 29 watchdog events on e-a-t, 10-03), and the probes that RAISE
# on a table not touching Character would roll back another thread's open
# transaction on the shared connection (OPEN_ITEMS, shared-connection
# transactions). Never write through it: Kuzu allows one write transaction
# at a time, and every other writer is on _conn.
# Kept per-thread on _tls.reader so concurrent readers never share a Connection.
_reader = None
_tls = threading.local()


def _reader_conn():
    # A world switch closes the old Database; a thread's reader from before it
    # is dead, so it is rebuilt whenever the Database it was made on is gone.
    conn = getattr(_tls, "reader", None)
    if conn is None or getattr(_tls, "reader_db", None) is not _conn.database:
        conn = kuzu.Connection(_conn.database)
        _tls.reader, _tls.reader_db = conn, _conn.database
    return conn



def _rows(query, params=None):
    res = (getattr(_tls, "conn", None) or _conn).execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(query, params=None):
    r = _rows(query, params)
    return r[0] if r else None


def _fmt_clock(g_date, g_time):
    g_time = 480 if g_time is None else g_time
    hour, minute = g_time // 60, g_time % 60
    ampm = "AM" if hour < 12 else "PM"
    display_hour = hour % 12 or 12
    months = ["", "Jan", "Feb", "Mar", "Apr", "May", "Jun",
              "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    date_s = f"{g_date.day} {months[g_date.month]}, {g_date.year}" if g_date else "1 Jan, 1066"
    return date_s, f"{display_hour:02d}:{minute:02d} {ampm}"


def _game_clock():
    row = _one("MATCH (g:GameState) RETURN g.current_date, g.current_time")
    if not row:
        return None, 480, "1 Jan, 1066", "08:00 AM"
    date_s, time_s = _fmt_clock(row[0], row[1])
    return row[0], (row[1] if row[1] is not None else 480), date_s, time_s


def _player():
    row = _one(
        "MATCH (c:Character) WHERE 'Player' IN c.roles "
        "RETURN c.id, c.name, c.gold, c.is_noble, c.dob, c.stress, c.health, c.piety, "
        "c.military_strength, c.visible_traits, c.roles, c.gender"
    )
    if not row:
        raise HTTPException(status_code=404, detail="No player character in this world")
    return row


def _age_of(dob, g_date=False):
    # g_date: the game date when the caller already holds it (False = read it). The circle's
    # batched path reads it once per request, not once per row (bf1104: 66 known souls were
    # 66 GameState reads, circle_probe's 70-query bound).
    if g_date is False:
        g_date, _t, _d, _c = _game_clock()
    if not (g_date and dob):
        return None
    return g_date.year - dob.year - ((g_date.month, g_date.day) < (dob.month, dob.day))


_MONTHS = ["January", "February", "March", "April", "May", "June", "July",
           "August", "September", "October", "November", "December"]


def _fmt_birthday(dob):
    """A full birthdate — "5 March 1045" — shown only to the inner circle."""
    try:
        return f"{dob.day} {_MONTHS[dob.month - 1]} {dob.year}"
    except Exception:
        return None


def _relations(a_id, b_id):
    """a's feelings toward b."""
    out = {}
    for key, table in (("opinion", "OPINION_OF"), ("trust", "TRUST_OF"),
                       ("fear", "FEAR_OF"), ("attraction", "ATTRACTION_TO")):
        row = _one(
            f"MATCH (a:Character {{id: $a}})-[r:{table}]->(b:Character {{id: $b}}) RETURN r.score",
            {"a": a_id, "b": b_id},
        )
        out[key] = row[0] if row else 0
    # Esteem (soul M3) carries its two flags beside its score: reproach (envy)
    # and admires (esteem-flags, 10-20). Fail-soft: a pre-migration world
    # simply reads 0 / False.
    try:
        row = _one(
            "MATCH (a:Character {id: $a})-[r:ESTEEM_OF]->(b:Character {id: $b}) "
            "RETURN r.score, r.reproach, r.admires", {"a": a_id, "b": b_id})
        out["esteem"] = row[0] if row else 0
        out["reproach"] = bool(row[1]) if row else False
        out["admires"] = bool(row[2]) if row else False
    except Exception:
        out["esteem"], out["reproach"], out["admires"] = 0, False, False
    return out


def _family_of(pid):
    """Deduped family map: relation label -> [(id, name)]."""
    fam = {"Spouse": [], "Parent": [], "Child": [], "Sibling": [],
           "Concubine": [], "Patron": [], "Betrothed": []}
    seen = set()

    def add(bucket, rows):
        for r in rows:
            if r[0] not in seen and r[0] != pid:
                seen.add(r[0])
                fam[bucket].append((r[0], r[1]))

    add("Spouse", _rows(
        "MATCH (c:Character {id: $id})-[:MARRIED_TO]-(s:Character) RETURN DISTINCT s.id, s.name",
        {"id": pid}))
    # The late spouse stays family — marriage ends, kinship of grief doesn't.
    # GUARDED like the block below: WIDOW_OF is a LAZY table (created by
    # death_engine.ensure_schema at boot), so a never-booted world — above all
    # the world-GEN CHILD calling pregenerate_intro — does not have it yet, and
    # an unguarded walk here killed the whole gen-time chronicle.
    try:
        add("Spouse", _rows(
            "MATCH (c:Character {id: $id})-[:WIDOW_OF]->(s:Character) RETURN DISTINCT s.id, s.name",
            {"id": pid}))
    except Exception:
        pass  # table appears with death_engine.ensure_schema

    # Concubinage and betrothal are household ties too (religion epic M7).
    try:
        add("Concubine", _rows(
            "MATCH (k:Character)-[:CONCUBINE_OF]->(c:Character {id: $id}) "
            "RETURN DISTINCT k.id, k.name", {"id": pid}))
        add("Patron", _rows(
            "MATCH (c:Character {id: $id})-[:CONCUBINE_OF]->(p:Character) "
            "RETURN DISTINCT p.id, p.name", {"id": pid}))
        add("Betrothed", _rows(
            "MATCH (c:Character {id: $id})-[:BETROTHED_TO]-(b:Character) "
            "RETURN DISTINCT b.id, b.name", {"id": pid}))
    except Exception:
        pass  # tables appear with religion_mechanics.ensure_schema
    add("Parent", _rows(
        "MATCH (c:Character {id: $id})-[:IS_CHILD_OF]->(p:Character) RETURN DISTINCT p.id, p.name",
        {"id": pid}))
    add("Parent", _rows(
        "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character {id: $id}) RETURN DISTINCT p.id, p.name",
        {"id": pid}))
    add("Child", _rows(
        "MATCH (c:Character {id: $id})-[:IS_PARENT_OF]->(k:Character) RETURN DISTINCT k.id, k.name",
        {"id": pid}))
    add("Child", _rows(
        "MATCH (k:Character)-[:IS_CHILD_OF]->(c:Character {id: $id}) RETURN DISTINCT k.id, k.name",
        {"id": pid}))
    add("Sibling", _rows(
        "MATCH (c:Character {id: $id})-[:IS_CHILD_OF]->(p:Character)<-[:IS_CHILD_OF]-(s:Character) "
        "RETURN DISTINCT s.id, s.name", {"id": pid}))
    add("Sibling", _rows(
        "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character {id: $id}), (p)-[:IS_PARENT_OF]->(s:Character) "
        "RETURN DISTINCT s.id, s.name", {"id": pid}))
    return fam


def _family_ids(fam):
    # "Betrothed" is NOT family (Realm Statecraft 3.1, Argon F1): a promise
    # makes no one kin until the wedding - figures, coffers, the intimate
    # circle and the open tree all key on this set. The dossier still SHOWS
    # the promise through `fam` (the relation word).
    return {cid for label, members in fam.items() if label != "Betrothed"
            for cid, _n in members}


def _has_met(pid, cid):
    return _one(
        "MATCH (a:Character {id: $a})-[:HAS_MET]-(b:Character {id: $b}) RETURN a",
        {"a": pid, "b": cid}) is not None


def _knows_name_safe(pid, cid):
    """Name knowledge (KNOWS_NAME), falling open to the old met-or-noble
    rule if the table is unreachable."""
    try:
        from db.name_knowledge import knows_name
        return knows_name(_conn, pid, cid)
    except Exception:
        noble = _one("MATCH (c:Character {id: $id}) RETURN c.is_noble", {"id": cid})
        return _has_met(pid, cid) or bool(noble and noble[0])


def _tier_of(pid, cid, fam_ids, ctx=None):
    """0 stranger · 1 acquaintance · 2 inner circle. A thin delegate to the ONE
    rule (db/familiarity.py), which every consumer now shares — the dossier,
    /api/room, every NPC's prompt and the idle league.

    It used to be its own implementation, and there were three of them, and they
    disagreed: a man of the lord's own council whom he had never met read as
    inner-circle here and as a TOTAL STRANGER in the room and in every NPC's
    head. Worse, this one read regard through _relations(), which folds RUMOR
    DRIFT into the score — so a tier could flip on gossip alone, and a friend's
    birthday could vanish from the page because a rumor cooled his trust by two.

    The rule is now: kin and sworn men by station; everyone else by what you have
    LEARNED of them and the hours you have spent — monotonic, so it never falls.
    """
    if ctx is not None and ctx.tiers is not None:
        # The batched twin (tiers_for + fam_ids) computed once per request.
        return ctx.tiers.get(cid, 0)
    from db import familiarity as _fam
    return _fam.tier(_conn, pid, cid, fam_ids=fam_ids, is_player=True)


# Lives with the rest of the knowledge gate in name_knowledge; the alias
# keeps this module's call sites and importers working.
from db.name_knowledge import stranger_descriptor as _stranger_descriptor  # noqa: E402


def _age_blur(age, cid):
    """An acquaintance's age as you'd guess it — deterministically wrong by
    a year or two, so the ledger never leaks the exact figure."""
    if age is None:
        return None
    import zlib as _z
    j = (_z.crc32(f"age:{cid}".encode()) % 5) - 2  # -2..+2, stable per soul
    if age < 16:
        j = max(-1, min(1, j))  # children are easier to judge
    return f"about {max(1, age + j)}"


def _dress_words(conn, cid):
    """What a soul's clothes look like they cost ('' unknown / undressed)."""
    try:
        from db import outfit_values
        return outfit_values.attire_cost_bulk(conn, [cid]).get(cid, "")
    except Exception:
        return ""


def _health_word(h):
    """Health as the eye reads it (an estimate, never the number)."""
    if h is None:
        return None
    if h >= 75:
        return "Seems hale"
    if h >= 45:
        return "Sound enough, by the look of them"
    if h >= 20:
        return "Looks worn"
    return "Looks frail"


def _stress_word(s):
    """Bearing as the eye reads it (an estimate, never the number)."""
    if s is None:
        return None
    if s >= 70:
        return "Visibly troubled"
    if s >= 40:
        return "Somewhat uneasy"
    return "Seems at ease"


def _piety_word(p):
    """Devotion as reputation and bearing show it (never the raw number)."""
    if p is None:
        return None
    if p >= 81:
        return "Zealous in faith"
    if p >= 61:
        return "Devout"
    if p >= 41:
        return "Pious enough"
    if p >= 21:
        return "Lax in observance"
    return "Impious"


def _home_brief(cid, ctx=None):
    """Where they LIVE, coarsely — the settlement/fort on their home chain
    (for grouping the Known list by neighbourhood)."""
    if ctx is not None:
        loc = ctx.node(ctx.located.get(cid))
    else:
        loc = _located_node(cid)
    if not loc:
        return None
    for l in _chain_from(loc, ctx=ctx):
        if l["type"] in ("Settlement", "Village", "Fortification"):
            return l["name"]
    return None


def _strip_uniq(name):
    """Strip graph uniquifier like ' [1]' matching scene_context.room_phrase (2026-10-08)."""
    import re
    return re.sub(r"\s*\[\d+\]\s*$", "", str(name or "")).strip()


def _building_label(name):
    """A building's name for the Whereabouts line. Structures are named
    "<place> — <kind>" ("Greenhollow Keep — Keep"); the kind is dropped when
    the place already ends in it, else it leads: "Gatehouse · Greenhollow Keep"."""
    nm = _strip_uniq(name)
    if " — " not in nm:
        return nm
    place, kind = (p.strip() for p in nm.split(" — ", 1))
    if not kind or place.lower().endswith(kind.lower()):
        return place
    return f"{kind} · {place}"


def _last_seen_brief(pid, cid, ctx=None, hidden=None):
    """Where YOU last laid eyes on them — the player's own sighting, not the
    schedule oracle. None if you never saw them (or the server restarted;
    sightings are session memory, like your own short-term recall)."""
    try:
        from db import drama_engine
        from db.idle_engine import _recall_sighting
        s = _recall_sighting(pid, cid)
        if not s:
            return None
        node = ctx.node(s[0]) if ctx is not None else _node(s[0])
        if not node:
            return None
        if hidden is None:
            hidden = _hidden_ids()
        chain = _visible_chain(_chain_from(node, ctx=ctx), hidden)
        if not chain:
            return None
        now_min = ctx.now_abs() if ctx is not None else drama_engine.now_abs(_conn)
        ago_min = max(0, now_min - int(s[1]))
        if ago_min < 60:
            ago = "within the hour"
        elif ago_min < 1440:
            ago = f"{ago_min // 60}h past"
        else:
            ago = f"{ago_min // 1440}d past"

        # Last seen in room · building, or sensible preposition outside (2026-10-08).
        from scene_context import room_phrase
        if chain[0]["type"] == "Room":
            building = None
            for link in chain[1:]:
                if link["type"] == "Structure":
                    building = _building_label(link["name"])
                    break
            r_phrase = room_phrase(chain[0]["name"]) or "the chamber"
            if building:
                text = f"Last seen in {r_phrase} · {building} ({ago})"
            else:
                text = f"Last seen in {r_phrase} ({ago})"
        else:
            top_name = _strip_uniq(chain[0]["name"])
            if chain[0]["type"] == "Fortification":
                prep = f"on the grounds of {top_name}"
            else:
                place = " · ".join(_strip_uniq(l["name"]) for l in chain[:2])
                prep = f"in {place}"
            text = f"Last seen {prep} ({ago})"
        return {"text": text, "nav": _nav_from_chain(chain, hidden=hidden, ctx=ctx)}
    except Exception:
        return None


def _located_node(cid):
    return _one(
        "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
        "RETURN l.id, l.name, l.type, l.x, l.y", {"id": cid})


def _node(loc_id):
    return _one(
        "MATCH (l:LocationNode {id: $id}) RETURN l.id, l.name, l.type, l.x, l.y",
        {"id": loc_id})


def _chain_from(loc_row, max_hops=8, ctx=None):
    """Containment chain leaf-first: room -> structure -> settlement -> county -> duchy.
    With a bulk ctx the per-hop parent reads come from the prefetched
    CONTAINS map instead of one query per hop."""
    chain = []
    seen = set()
    current = loc_row
    while current and current[0] not in seen and len(chain) < max_hops:
        seen.add(current[0])
        chain.append({
            "id": current[0],
            "name": current[1],
            "type": current[2],
            "x": current[3],
            "y": current[4],
            "tier": NAV_TIER.get(current[2], "overworld"),
        })
        if ctx is not None:
            current = ctx.parent_row(current[0])
        else:
            current = _one(
                "MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode {id: $id}) "
                "RETURN p.id, p.name, p.type, p.x, p.y", {"id": current[0]})
    return chain


def _hidden_ids():
    conn = getattr(_tls, "conn", None) or _conn
    if conn is None:
        return frozenset()
    from db import sites
    return sites.hidden_ids(conn)


def _visible_chain(chain, hidden):
    """Drop any hidden site (and any room/structure inside it) from a
    leaf-first CONTAINS chain, leaving only the visible enclosing chain."""
    if not hidden or not chain:
        return chain
    cut = -1
    for idx, link in enumerate(chain):
        if link.get("id") in hidden:
            cut = idx
    if cut >= 0:
        return chain[cut + 1:]
    return chain


def _hamlet_fort(hamlet_id):
    r = _one("MATCH (l:LocationNode {id: $id}) RETURN l.blob", {"id": hamlet_id})
    try: b = json.loads(r[0]) if r and isinstance(r[0], str) else (r[0] if r else None)
    except (TypeError, ValueError): return None
    return str(b.get("fort_id") or "") or None if isinstance(b, dict) else None


def _nav_plaza_sets(ctx, me_mod):
    """Flat-cost town-plaza candidates for a batched circle pass (1 query per request)."""
    cached = getattr(ctx, "_nav_plaza", None)
    if cached is not None:
        return cached
    keys = sorted(getattr(me_mod, "TOWN_GROUNDS_ROOM_KEYS", ("plaza",)))
    prooms, pstructs = set(), set()
    if keys:
        params = {f"k{i}": k for i, k in enumerate(keys)}
        cond = " OR ".join(f"r.blob CONTAINS $k{i}" for i in range(len(keys)))
        for rid, sid in _rows(
            "MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode) "
            f"WHERE r.type = 'Room' AND ({cond}) RETURN r.id, s.id",
            params,
        ):
            prooms.add(rid)
            pstructs.add(sid)
    cached = (prooms, pstructs)
    ctx._nav_plaza = cached
    return cached


def _nav_from_chain(chain, hidden=None, ctx=None):
    """Navigation targets the client can goto() directly."""
    if hidden is None:
        hidden = _hidden_ids()
    if hidden:
        chain = _visible_chain(chain, hidden)
    nav = {}
    has_town = any(l["type"] in ("Settlement", "Village") for l in chain)
    _skip_plaza_struct = False
    for link in chain:
        if link["type"] == "Room" and "room" not in nav:
            if has_town:
                try:
                    import move_engine as _me_nv
                    if _me_nv._conn is not None:
                        rid = link["id"]
                        if ctx is not None:
                            prooms, _ = _nav_plaza_sets(ctx, _me_nv)
                            if rid in prooms:
                                tg_map = getattr(ctx, "_nav_tg", None)
                                if tg_map is None:
                                    tg_map = ctx._nav_tg = {}
                                if rid not in tg_map:
                                    tg_map[rid] = _me_nv._town_grounds_of(rid)
                                if tg_map[rid]:
                                    _skip_plaza_struct = True
                                    continue
                        elif _me_nv._town_grounds_of(rid):
                            _skip_plaza_struct = True
                            continue
                except Exception:
                    pass
            nav["room"] = link["id"]
        elif link["type"] == "Structure" and "interior" not in nav:
            if _skip_plaza_struct:
                continue
            if has_town:
                try:
                    import move_engine as _me_nv
                    if _me_nv._conn is not None:
                        sid = link["id"]
                        if ctx is not None:
                            _, pstructs = _nav_plaza_sets(ctx, _me_nv)
                            if sid in pstructs:
                                ent_map = getattr(ctx, "_nav_ent", None)
                                if ent_map is None:
                                    ent_map = ctx._nav_ent = {}
                                if sid not in ent_map:
                                    ent_map[sid] = _me_nv.entrance_room_of(sid)
                                _er_nv = ent_map[sid]
                                if _er_nv:
                                    tg_map = getattr(ctx, "_nav_tg", None)
                                    if tg_map is None:
                                        tg_map = ctx._nav_tg = {}
                                    if _er_nv not in tg_map:
                                        tg_map[_er_nv] = _me_nv._town_grounds_of(_er_nv)
                                    if tg_map[_er_nv]:
                                        continue
                        else:
                            _er_nv = _me_nv.entrance_room_of(sid)
                            if _er_nv and _me_nv._town_grounds_of(_er_nv):
                                continue
                except Exception:
                    pass
            nav["interior"] = link["id"]
        elif link["type"] == "Fortification" and "settlement" not in nav:
            # Castles have walkable grounds — served by the settlement tier.
            nav["settlement"] = link["id"]
        elif link["type"] == "Hamlet" and "settlement" not in nav:
            hid = link["id"]
            if ctx is not None:
                hf_map = getattr(ctx, "_nav_hf", None)
                if hf_map is None:
                    hf_map = ctx._nav_hf = {}
                if hid not in hf_map:
                    hf_map[hid] = _hamlet_fort(hid)
                _hf = hf_map[hid]
            else:
                _hf = _hamlet_fort(hid)
            if _hf:
                nav["settlement"] = _hf
        elif link["type"] in ("Mine", "Traveler's Inn") and "poi" not in nav:
            # Lone POIs enter via /api/world/poi -> their structure.
            nav["poi"] = link["id"]
        elif link["type"] in ("Settlement", "Village") and "settlement" not in nav:
            nav["settlement"] = link["id"]
        elif link["type"] == "County" and "county" not in nav:
            nav["county"] = link["id"]
    # (PLAN_CT2 T4b) a keep, or the castle's yard, of a castle the TOWN draws: the outdoor place to land in is the
    # TOWN, at the door's own place in the town's metres (`at`), the fort kept beside it (`fort`)
    fort = next((l["id"] for l in chain if l["type"] == "Fortification"), None)
    if fort is not None:
        try:
            from db import generate_on_demand as _god_nav
            if ctx is not None:
                fort_blobs = getattr(ctx, "_nav_fort_blobs", None)
                if fort_blobs is None:
                    fort_blobs = ctx._nav_fort_blobs = {
                        r[0]: r[1] for r in _rows(
                            "MATCH (l:LocationNode {type: 'Fortification'}) RETURN l.id, l.blob"
                        )
                    }
                cl_map = getattr(ctx, "_nav_castle_links", None)
                if cl_map is None:
                    cl_map = ctx._nav_castle_links = {}
                if fort not in cl_map:
                    cl_map[fort] = (
                        _god_nav.castle_link_for_fort(fort, fort_blobs[fort])
                        if fort in fort_blobs else None
                    )
                link = cl_map[fort]
            else:
                link = _god_nav.castle_link(_conn, fort)
            if link is not None:
                nav["settlement"], nav["fort"] = link["town_id"], fort
                sid = next((l["id"] for l in chain if l["type"] == "Structure"), None)
                door = _god_nav.castle_door_of(_conn, link, sid) if sid else None
                nav["at"] = door or {"stand": (link["feat"].get("keep_door") or {}).get("stand")}
        except Exception as exc:
            print(f"[nav] the town's castle landing skipped for {fort}: {exc}")
    if chain:
        top = chain[-1]
        nav["x"] = top["x"]
        nav["y"] = top["y"]
    return nav


def _county_of_chain(chain):
    for link in chain:
        if link["type"] == "County":
            return link["id"]
    return None


def _write_player_memory(pid, summary, loc_id=None, about_id=None, dedup_key=None):
    """A line in the player's chronicle — the journal grows as you live.
    `dedup_key` makes the entry once-ever: the memory id is derived from it,
    so a re-entered room or a restarted server adds nothing new."""
    g_date_row = _one("MATCH (g:GameState) RETURN g.current_date, g.current_time")
    if dedup_key:
        mid = f"mem_j_{pid}_{dedup_key}"
        if _one("MATCH (m:MemoryNode {id: $id}) RETURN m.id", {"id": mid}):
            return
    else:
        mid = f"mem_{uuid.uuid4()}"
    _conn.execute(
        "CREATE (m:MemoryNode {id: $id, subjective_summary: $s, memory_type: 'journal', "
        "current_date: $d, current_time: $t, importance: 3, emotional_resonance: 2, "
        "moments: '', deed_id: ''})",
        {"id": mid, "s": summary,
         "d": g_date_row[0] if g_date_row else datetime.date(1066, 1, 1),
         "t": (g_date_row[1] if g_date_row and g_date_row[1] is not None else 480)})
    _conn.execute(
        "MATCH (c:Character {id: $cid}), (m:MemoryNode {id: $mid}) CREATE (c)-[:HAS_MEMORY]->(m)",
        {"cid": pid, "mid": mid})
    if loc_id:
        _conn.execute(
            "MATCH (m:MemoryNode {id: $mid}), (l:LocationNode {id: $lid}) CREATE (m)-[:OCCURRED_AT]->(l)",
            {"mid": mid, "lid": loc_id})
    if about_id:
        _conn.execute(
            "MATCH (m:MemoryNode {id: $mid}), (a:Character {id: $aid}) CREATE (m)-[:ABOUT_CHARACTER]->(a)",
            {"mid": mid, "aid": about_id})


def sweep_duplicate_journal():
    """One-time hygiene: the pre-fix build journalled the same discovery on
    every /api/room poll (its cooldown was in-memory and died with each
    restart). Keep the FIRST of each identical machine-written line; honest
    repeats of lived actions ("Set out on the road…" on two real journeys)
    are untouched — only the known-buggy prefixes are swept."""
    prefixes = ("I walked in on it myself:", "You take it quietly:", "Overheard:",
                "Told to me:")
    infixes = ("refused my leverage",)
    rows = _rows(
        "MATCH (c:Character)-[:HAS_MEMORY]->(m:MemoryNode) "
        "WHERE m.memory_type = 'journal' "
        "RETURN c.id, m.id, m.subjective_summary, m.current_date, m.current_time")
    rows = sorted(rows, key=lambda r: (str(r[3] or ""), r[4] or 0, str(r[1])))
    seen = set()
    doomed = []
    for cid, mid, summary, _d, _t in rows:
        if not summary:
            continue
        if not summary.startswith(prefixes) and not any(s in summary for s in infixes):
            continue
        key = (cid, summary)
        if key in seen:
            doomed.append(mid)
        else:
            seen.add(key)
    for mid in doomed:
        _conn.execute("MATCH (m:MemoryNode {id: $id}) DETACH DELETE m", {"id": mid})
    if doomed:
        print(f"[journal] swept {len(doomed)} duplicated discovery entries.")


def _capital_rows(pid):
    """Every capital the soul holds a title for, as (id, name, type, x, y)
    rows in a STABLE order: lowest tier first (County, then Duchy, then
    Kingdom), then title id.

    A Duke's or King's title rows come back in insertion order, kingdom first,
    and a duchy's or kingdom's capital holds no county and no fort. Reading
    "the first row" therefore gave such a lord no county, no home fort and no
    neighbours. The COUNT title's capital is the county he actually sits in,
    so it leads; the higher titles follow as fallbacks."""
    rows = _rows(
        "MATCH (c:Character {id: $id})-[:HOLDS_TITLE]->(t:TitleNode)"
        "-[:CAPITAL_LOCATION]->(l:LocationNode) "
        "RETURN t.id, t.tier, l.id, l.name, l.type, l.x, l.y", {"id": pid})
    # TIER_ORDER ranks King 0 .. Count 2: the reverse puts the Count first.
    rows = sorted(rows, key=lambda r: (-TIER_ORDER.get(r[1], -1), str(r[0])))
    return [tuple(r[2:]) for r in rows]


def _capital_chain(pid):
    """Containment chain of the capital the lord's HOME is in: the first
    capital (lowest tier first) whose chain holds a County, else the first
    capital's chain. [] for a landless soul."""
    first = []
    for row in _capital_rows(pid):
        chain = _chain_from(row)
        if _county_of_chain(chain):
            return chain
        first = first or chain
    return first


def _player_chain(pid, hidden=None):
    """Where the player is: the LOCATED_IN edge, refined by the session room
    (main.character_locations, THE live position the keep's camera and
    /api/room read) when that room is in the same place; else the capital.

    The session room wins WITHIN the same place (bug inbox 10-20): the card read
    the edge while the keep read the dict, so when the two parted inside one
    castle the card said "Efa's Solar" over a body standing at the gate. It
    does NOT win across places: war_field, dungeon capture/ransom and the road
    column move only the edge (or park the dict on a synthetic room), and a
    stale dict there must not drag the card to a battlefield (Argon 10-20)."""
    if hidden is None:
        hidden = _hidden_ids()
    # (MKT B8) An old save whose lord stood IN Market Ground: lift him onto the
    # parent Settlement before reading LOCATED_IN so /api/player/hud never names
    # "Market Ground" nor sends the client to the retired market interior.
    try:
        import move_engine as _me_pc
        _cur_pc = _get_room(pid) if _get_room else None
        if (_me_pc._conn is not None and _me_pc.player_id() == pid
                and (not _cur_pc or _me_pc._town_grounds_of(_cur_pc))):
            _me_pc.ensure_player_placed()
    except Exception:
        pass
    edge = _located_node(pid)
    room = None
    if _get_room:
        room_id = _get_room(pid)
        # the riding column AND the ship's deck (take-ship F18) are synthetic rooms off the map
        if room_id and not str(room_id).startswith(("loc_travel_column", "loc_travel_deck")):
            room = _node(room_id)
    loc = edge
    if room and (not edge or room[0] == edge[0]):
        loc = room
    elif room and edge:
        room_chain = _visible_chain(_chain_from(room), hidden)
        edge_chain = _visible_chain(_chain_from(edge), hidden)
        outer = ("Fortification", "Settlement", "Village", "Traveler's Inn")
        def _place(ch):
            return next((n["id"] for n in ch if n["type"] in outer), None)
        rp = _place(room_chain)
        if rp and rp == _place(edge_chain) and room_chain:
            return room_chain, False
    if loc:
        chain = _visible_chain(_chain_from(loc), hidden)
        if chain:
            return chain, False
    return _visible_chain(_capital_chain(pid), hidden), True


def _likely_room(cid, sched, ctx=None):
    """The most likely Room node (id, name, type, x, y) for this soul right now,
    or None. Read-only oracle chain: asleep -> bed room; castle household ->
    castle oracle; evening cup -> venue taproom; any other Structure ->
    entrance room. Outdoors -> None (2026-10-08)."""
    if not sched or not sched.get("node"):
        return None
    try:
        node = sched["node"]
        activity = sched.get("activity") or ""

        # 1. Asleep -> bed room
        if activity == "Asleep":
            if node.get("type") == "Room":
                r = ctx.node(node["id"]) if ctx is not None else _node(node["id"])
                if r and r[2] == "Room":
                    return r
            bed_id = ctx.sleeps.get(cid) if ctx is not None else None
            if not bed_id:
                brow = _one(
                    "MATCH (c:Character {id: $id})-[:SLEEPS_AT]->(b:LocationNode) "
                    "RETURN b.id", {"id": cid})
                bed_id = brow[0] if brow else None
            if bed_id:
                r = ctx.node(bed_id) if ctx is not None else _node(bed_id)
                if r and r[2] == "Room":
                    return r

        # 2. At a castle (the schedule's home/node is or sits in a Fortification) -> the castle oracle
        from db.schedule_model import _fort_of
        fort = ctx.fort_of(node) if ctx is not None else _fort_of(_conn, node)
        # A servant on her half-day at her kin's (db/outings.py) is NOT in her keep: her node is
        # the house in town, and falling back to her home fort would say "likely in the kitchen".
        from db import outings as _outings_lr
        if not fort and not _outings_lr.is_visit_label(activity):
            home = ctx.home_of(cid) if ctx is not None else None
            if not home:
                loc = _located_node(cid)
                if loc:
                    home = {"id": loc[0], "name": loc[1], "type": loc[2], "x": loc[3], "y": loc[4]}
            if home:
                fort = ctx.fort_of(home) if ctx is not None else _fort_of(_conn, home)
        if fort and fort.get("id"):
            from db.idle_engine import _schedule_room
            from db import drama_engine
            from db.household_generator import role_key_of
            now_min = ctx.now_abs() if ctx is not None else drama_engine.now_abs(_conn)
            roles = ctx.roles_of(cid) if ctx is not None else None
            if roles is None:
                r_row = _one("MATCH (c:Character {id: $id}) RETURN c.roles", {"id": cid})
                roles = (r_row[0] if r_row else None) or []
            role_key = role_key_of(roles)
            bed_id = ctx.sleeps.get(cid) if ctx is not None else None
            member = {"cid": cid, "role_key": role_key, "bed": bed_id}
            rid = _schedule_room(_conn, fort["id"], cid, member, now_min)
            if rid:
                r = ctx.node(rid) if ctx is not None else _node(rid)
                if r and r[2] == "Room":
                    return r
            # A castle post out of doors has no room; a soul whose node is a
            # building the rota had no room for falls to its main room below.
            if node.get("type") != "Structure":
                return None

        # 3. Evening cup at a venue -> its taproom
        if activity.startswith("An evening cup at ") and node.get("id"):
            g_date = ctx.clock[0] if ctx is not None else None
            if not g_date:
                from db.schedule_model import _clock
                g_date, _ = _clock(_conn)
            from db import venue_life
            t = venue_life.tonight_for_venue(_conn, node["id"], g_date)
            taproom_id = t.get("taproom") if t else None
            if taproom_id:
                r = ctx.node(taproom_id) if ctx is not None else _node(taproom_id)
                if r and r[2] == "Room":
                    return r

        # 4. Any other Structure -> entrance_room_of(structure id)
        if node.get("type") == "Structure" and node.get("id"):
            import move_engine
            ent_id = move_engine.entrance_room_of(node["id"])
            if ent_id:
                r = ctx.node(ent_id) if ctx is not None else _node(ent_id)
                if r and r[2] == "Room":
                    return r

        if node.get("type") == "Room" and node.get("id"):
            r = ctx.node(node["id"]) if ctx is not None else _node(node["id"])
            if r and r[2] == "Room":
                return r

        # 5. Outdoors (Fortification grounds with no room, Settlement, open country) -> None
        return None
    except Exception:
        return None


def _court_brief(cid, hidden=None):
    """THE WORD (user, 10-27): a public figure's COURT is common knowledge,
    not the room he stands in this minute - the castle or settlement he is
    in, no closer. None when he is on no such ground."""
    try:
        loc = _located_node(cid)
        if not loc:
            return None
        if hidden is None:
            hidden = _hidden_ids()
        chain = _visible_chain(_chain_from(loc), hidden)
        for link in chain:
            if link.get("type") in ("Fortification", "Settlement"):
                return {"text": f"At {link['name']}",
                        "nav": _nav_from_chain(chain, hidden=hidden)}
    except Exception as exc:
        print(f"[dossier] court brief skipped: {exc}")
    return None


def _location_brief(cid, pid, tier, ctx=None, with_room=False, hidden=None):
    """
    Location summary for list rows — only what the player may know. Everyone
    else's position comes from their deterministic daily schedule; the
    dossier Whereabouts line names a likely room rather than the vague
    schedule activity (2026-10-08). The player's own is his real, physical place.
    """
    if tier < 1:
        return None
    if hidden is None:
        hidden = _hidden_ids()
    if cid == pid:
        from db.schedule_model import _journey_of

        j = _journey_of(_conn, cid)
        if j:
            to_id = j.get("to", "")
            dest = None if (hidden and to_id in hidden) else _node(to_id)
            if dest and hidden and any(l["id"] in hidden for l in _chain_from(dest, ctx=ctx)):
                dest = None
            if dest:
                return {
                    "text": f"On the road to {dest[1]}",
                    "nav": {"x": dest[3], "y": dest[4]},
                }
        loc = _located_node(cid)
        chain = _visible_chain(_chain_from(loc, ctx=ctx), hidden) if loc else []
        if not chain:
            return None
        return {
            "text": " · ".join(l["name"] for l in chain[:3]),
            "nav": _nav_from_chain(chain, hidden=hidden, ctx=ctx),
        }

    from db.schedule_model import resolve_schedule

    sched = resolve_schedule(_conn, cid, ctx=ctx)
    if not sched or not sched.get("node"):
        return None

    from scene_context import room_phrase
    n = sched["node"]
    try:
        # The likely ROOM costs a castle-rota read per soul, so only the
        # dossier (one soul) asks for it; the circle lists keep the building
        # line (circle_probe bounds their query count).
        if with_room and not (hidden and n.get("id") in hidden):
            room = _likely_room(cid, sched, ctx=ctx)
        else:
            room = None
    except Exception:
        room = None

    if room:
        try:
            chain = _chain_from(room, ctx=ctx)
            if chain and not (hidden and any(l["id"] in hidden for l in chain)):
                building = None
                for link in chain[1:]:
                    if link["type"] == "Structure":
                        building = _building_label(link["name"])
                        break
                r_phrase = room_phrase(chain[0]["name"]) or "the chamber"
                text = f"Likely in {r_phrase} · {building}" if building else f"Likely in {r_phrase}"
                nav = _nav_from_chain(chain, hidden=hidden, ctx=ctx)
                return {
                    "text": text,
                    "nav": nav,
                }
        except Exception:
            pass

    chain = _visible_chain(
        _chain_from((n["id"], n["name"], n["type"], n["x"], n["y"]), ctx=ctx),
        hidden,
    )
    if not chain:
        return None
    place = " · ".join(_strip_uniq(l["name"]) for l in chain[:2])
    nav = _nav_from_chain(chain, hidden=hidden, ctx=ctx)
    if with_room and "room" not in nav and nav.get("interior"):
        try:
            import move_engine
            ent = move_engine.entrance_room_of(nav["interior"])
            if ent:
                nav["room"] = ent
                nav["coarse"] = True
        except Exception:
            pass

    top_name = _strip_uniq(chain[0]["name"])
    if chain[0]["type"] == "Fortification":
        text = f"On the grounds · {top_name}"
    elif chain[0]["type"] in ("Settlement", "Village"):
        text = f"About {top_name}"
    elif chain[0]["type"] == "Structure":
        text = f"In {_building_label(chain[0]['name'])}"
    else:
        text = place

    return {
        "text": text,
        "nav": nav,
    }


def _home_fort_of(pid):
    """The player's own castle — the Fortification in their capital county.
    {"id", "name"} or None (a landless soul has no keep to be shown).
    Capitals are tried lowest tier first (`_capital_rows`), so a Duke or King
    gets the keep of his county, not "none" from his duchy's capital."""
    for cap in _capital_rows(pid):
        fort = _one(
            "MATCH (c:LocationNode {id: $id})-[:CONTAINS]->(f:LocationNode) "
            "WHERE f.type = 'Fortification' RETURN f.id, f.name "
            "ORDER BY f.id LIMIT 1", {"id": cap[0]})
        if fort:
            return {"id": fort[0], "name": fort[1]}
    return None


def _promise_word(pid, cid):
    """The relation word for a standing promise: 'Promised by the houses'
    where a child (or a soul of unknown years) is party, else 'Betrothed'.
    The one age test is contact_engine.romance_barred (the minor fence)."""
    try:
        from db import contact_engine as _ce
        return ("Promised by the houses" if _ce.romance_barred(_conn, pid, cid)
                else "Betrothed")
    except Exception:
        return "Promised by the houses"


def _derived_liege():
    """The player's liege, derived from the title chain (db/lieges.py) — the
    stamped 'Liege' role is never read for it. None when he has none."""
    try:
        from db import lieges as _lieges
        return _lieges.player_liege(_conn)
    except Exception as exc:
        print(f"[liege] derivation skipped: {exc}")
        return None


def _facade_roles(roles, cid, liege_cid, tiers=None, gender=None):
    """The roles SENT to the client: the stored Ruler / King / Duke / Count /
    Emperor / Liege stamps stripped (they are set when a title is taken and
    never cleared when it is lost — a deposed duke keeps them for life), then
    the DERIVED rule put first: 'Ruler' and the tier name ('Ruler', 'Duke',
    the order world-gen stamps) only for a soul who holds a title now, and
    'Liege' FIRST only for the derived liege. The client slices role chips to
    2-3. Consort, Heir and the female styles hold no title and pass through.

    `tiers` is the batched {cid: top tier} (lieges.top_tiers_of) a roster
    caller fetched once for its whole list; left None, one query asks for
    this soul alone (the dossier).

    The tier chip is styled by the soul's GENDER (bug inbox 10-21: a woman
    wore a 'DUKE' chip) through death_engine.TIER_STYLE; `gender` None asks
    the db for it, only when a tier is actually shown."""
    from db import lieges as _lieges
    out = _lieges.strip_title_roles(roles)
    if tiers is None:
        try:
            tier = _lieges.top_tier_of(_conn, cid)
        except Exception as exc:
            print(f"[station] facade tier skipped: {exc}")
            tier = None
    else:
        tier = tiers.get(cid)
    if tier:
        if gender is None:
            try:
                _g = _one("MATCH (c:Character {id: $id}) RETURN c.gender", {"id": cid})
                gender = _g[0] if _g else None
            except Exception:
                gender = None
        try:
            from db.death_engine import TIER_STYLE as _TS
            _st = _TS.get(tier)
            if _st:
                tier = _st[1] if str(gender or "").lower().startswith("f") else _st[0]
        except Exception:
            pass
        # A woman's style may already be stamped (world-gen writes 'Duchess'
        # and the strip leaves female styles, a consort's too): one chip, not
        # two (Argon, 10-21).
        out = ["Ruler", tier] + [r for r in out if str(r).strip().lower() != str(tier).lower()]
    if liege_cid and cid == liege_cid:
        out.insert(0, "Liege")
    return out


def _tiers_for(cids):
    """One top_tiers_of for a roster (see _facade_roles)."""
    try:
        from db import lieges as _lieges
        return _lieges.top_tiers_of(_conn, list(cids))
    except Exception as exc:
        print(f"[station] roster tier batch failed: {exc}")
        return {}


def _circle_row(pid, cid, name, fam_ids, relation=None, roles=None, ctx=None,
                liege_cid=False, tiers=None, hidden=None):
    # liege_cid: the derived player liege, computed once per request by the
    # caller; False means "not given" (None is a real answer: no liege).
    if liege_cid is False:
        liege_cid = _derived_liege()
    # A promise is shown but opens nothing (Realm Statecraft 3.1, Argon F1).
    relation_word = None
    if relation == "Betrothed":
        relation_word, relation = _promise_word(pid, cid), None
    tier = _tier_of(pid, cid, fam_ids, ctx=ctx)
    if ctx is not None and cid in ctx.flags:
        deceased, _noble_f, _dob_f, _gender_f, _roles_f = ctx.flags[cid]
        noble = (_noble_f, _dob_f, _gender_f, _roles_f)
    else:
        dead = _one("MATCH (c:Character {id: $id}) RETURN coalesce(c.is_dead, false)",
                    {"id": cid})
        deceased = bool(dead[0]) if dead else False
        noble = _one(
            "MATCH (c:Character {id: $id}) RETURN c.is_noble, c.dob, c.gender, c.roles",
            {"id": cid})
    if ctx is not None and not hasattr(ctx, "game_date"):
        ctx.game_date = _game_clock()[0]
    age = (_age_of(noble[1], ctx.game_date if ctx is not None else False)
           if (noble and noble[1]) else None)
    all_roles = roles if roles is not None else ((noble[3] or []) if noble else [])
    # A name belongs in the list only once you KNOW it — the same rule the
    # dossier cover follows. Your household and kin are seeded; a face met
    # in town stays "A shepherd" until somebody speaks the name.
    from db.name_knowledge import perceived_npc as _pnpc
    _known = None
    if ctx is not None and ctx.named is not None:
        # The batched twin of perceived_npc's own known-derivation.
        _known = (cid == pid or cid in fam_ids or cid in ctx.named)
    _shown = _pnpc(_conn, pid, cid, name, roles=all_roles,
                   gender=noble[2] if noble else None, age=age,
                   known=_known, fam_ids=fam_ids)
    shown_name, named = _shown["name"], _shown["known"]
    # Acquaintances get YOUR last sighting of them, not the schedule oracle;
    # the inner circle's habits are known to you. (Numeric opinion is gone —
    # regard lives in the dossier's fuzzy bars, never in a list.)
    if deceased:
        location = None
    elif relation or tier >= 2:
        location = _location_brief(cid, pid, 2, ctx=ctx, hidden=hidden)
    elif tier >= 1:
        location = _last_seen_brief(pid, cid, ctx=ctx, hidden=hidden)
    else:
        location = _location_brief(cid, pid, tier, ctx=ctx, hidden=hidden)
    if ctx is not None:
        met = (cid in ctx.met) or cid in fam_ids
    else:
        met = _has_met(pid, cid) or cid in fam_ids
    row = {
        "id": cid,
        "name": shown_name,
        "named": named,
        "relation": relation or relation_word,
        # Covert roles never surface as chips — a met informant must not
        # wear a SHADOW badge in your ledgers.
        "roles": _facade_roles(
            [r for r in all_roles if r not in ("Shadow", "Contact")],
            cid, liege_cid, tiers, gender=noble[2] if noble else None),
        "tier": tier,
        "met": met,
        "home": _home_brief(cid, ctx=ctx) if tier >= 1 or roles is not None else None,
        "location": location,
        "deceased": deceased,
    }
    row["is_noble"] = bool(noble[0]) if noble else False
    # dob/age let the family tree sort kin oldest-first (by birthdate).
    row["dob"] = str(noble[1]) if (noble and noble[1]) else None
    row["age"] = age
    return row


def _build_circle_ctx(pid, cids, fam_ids):
    """One bulk read context per circle call — None means 'use the original
    per-row point queries' (flag off, empty list, or bulk failure; the
    original path is always safe and is the equivalence oracle)."""
    if os.environ.get("SOVEREIGN_CIRCLE_CTX", "1") == "0":
        return None
    if not cids:
        return None
    try:
        from db import bulk_reads
        return bulk_reads.build_circle_ctx(_conn, pid, cids, fam_ids=fam_ids)
    except Exception as exc:
        print(f"[circle] bulk ctx failed, inline fallback: {exc}")
        return None


# --------------------------------------------------------------------------
# Endpoints
# --------------------------------------------------------------------------

@router.get("/api/player/presence")
def player_presence(node: str):
    """Authoritative 'is the player at/inside this place?' — the ONE
    presence derivation. The client's scattered hud-chain set-membership
    guesses misfired for keeps (a Fortification nests below no settlement)
    and castle grounds (scenes keyed by the fort id); this walks the
    containment ancestry server-side and also reports whether the saved
    pose belongs to the asked-about scene."""
    import move_engine
    pid = _player()[0]
    info = move_engine.player_inside(node)
    pose = None
    try:
        from db.pose_store import get_pose
        pose = get_pose(_conn, pid)
    except Exception:
        pose = None
    info["pose"] = pose
    info["pose_valid"] = bool(pose) and pose.get("ref") == node
    return info


def _player_body_ref(pid):
    try:
        from db import body_bake
        return body_bake.body_for(_conn, pid, 0)
    except Exception as exc:
        print(f"[hud] player body skipped: {exc}")
        return None


@router.get("/api/player/hud")
def player_hud(map: int = 0):
    p = _player()
    pid, name = p[0], p[1]
    fam = _family_of(pid)

    titles = []
    for r in _rows(
        "MATCH (c:Character {id: $id})-[:HOLDS_TITLE]->(t:TitleNode) "
        "RETURN DISTINCT t.id, t.name, t.tier", {"id": pid}):
        titles.append({"id": r[0], "name": r[1], "tier": r[2]})

    liege = None
    # From the player's TOP title (db/lieges.py), and the LIVING holder: the
    # old query started from any held title and showed a dead man. A King, an
    # independent lord, or a vacant liege seat shows no liege at all.
    try:
        from db import lieges as _lieges
        _lt = _lieges.liege_title_of(_conn, pid)
        _lh = _lieges.holder_of(_conn, _lt) if _lt else None
        if _lh and _lh != pid:
            lg = _one("MATCH (lc:Character {id: $c}), (lt:TitleNode {id: $t}) "
                      "RETURN lt.name, lc.id, lc.name", {"c": _lh, "t": _lt})
            if lg:
                liege = {"realm": lg[0], "id": lg[1], "name": lg[2]}
    except Exception as exc:
        print(f"[hud] liege derivation skipped: {exc}")

    heir = None
    h = _one(
        "MATCH (h:Character)-[r:HEIR_TO]->(t:TitleNode)<-[:HOLDS_TITLE]-(c:Character {id: $id}) "
        "WHERE coalesce(h.is_dead, false) = false "
        "RETURN h.id, h.name, r.line_of_succession ORDER BY r.line_of_succession", {"id": pid})
    if h:
        heir = {"id": h[0], "name": h[1], "line": h[2]}

    religion = _one(
        "MATCH (c:Character {id: $id})-[:FOLLOWS_RELIGION]->(r:ReligionNode) RETURN r.name",
        {"id": pid})

    hidden = _hidden_ids()
    chain, at_capital_fallback = _player_chain(pid, hidden=hidden)

    # On the road? The journey overrides the location line.
    from db.schedule_model import _journey_of

    journey_info = None
    j = _journey_of(_conn, pid)
    if j:
        remaining = max(0, int(j.get("minutes_total", 0)) - int(j.get("minutes_done", 0)))
        to_id = j.get("to") or ""
        dest = None if (hidden and to_id in hidden) else _node(to_id)
        if dest and hidden and any(l["id"] in hidden for l in _chain_from(dest)):
            dest = None
        journey_info = {
            "to": None if (hidden and dest is None and to_id) else j.get("to"),
            "to_name": dest[1] if dest else "…",
            "minutes_remaining": remaining,
            "hours_remaining": round(remaining / 60.0, 1),
            "days_remaining": round(remaining / 1440.0, 2),
            # AT SEA (take-ship): the HUD reads these flags rather than guessing from the mode
            "by_sea": bool(j.get("by_sea")),
            "mode": j.get("mode") or "",
        }

    known = _rows(
        "MATCH (c:Character {id: $id})-[:HAS_MET]-(o:Character) RETURN count(DISTINCT o)",
        {"id": pid})
    memories = _rows(
        "MATCH (c:Character {id: $id})-[:HAS_MEMORY]->(m:MemoryNode) RETURN count(m)", {"id": pid})

    from db.pose_store import get_pose

    sneaking = False
    try:
        from db import sneak_state
        sneaking = sneak_state.is_sneaking(_conn, pid)
    except Exception:
        pass

    _gd, _gt, date_s, time_s = _game_clock()
    game_over = None
    try:
        from db import death_narrative
        game_over = death_narrative.game_over_payload(_conn)
    except Exception:
        pass
    succession = None
    try:
        from db import heir as _heir_mod
        succession = _heir_mod.pending(_conn)
    except Exception:
        pass
    # THE HUD'S OWN FETCH CARRIES THE BARS. The needs plate stays hidden until
    # some response carries `needs`, and until now only /api/tick, /api/chat,
    # the pulse and the council did — so a fresh boot straight into a halted
    # camp showed no plate at all until a minute passed (playtest 2026-09-17).
    # player_needs.attach never raises and reports no bars for a thin lord.
    # is_vampire (vampire epic): the PLAYER's own hidden nature, and only
    # his — the one hidden trait the HUD may know, because it is his soul.
    is_vampire = False
    try:
        from db import needs as _needs_hud
        _hid = _one("MATCH (c:Character {id: $id}) RETURN c.hidden_traits",
                    {"id": pid})
        is_vampire = bool(_hid) and _needs_hud.is_vampire_traits(_hid[0])
    except Exception as e:
        print(f"[needs] hud vampire test skipped: {e}")
    _sw_hud = {"has_hood": False, "hood_up": False, "stained_worn": [],
               "stained_carried": [], "light_level": None, "carrying_light": False}
    try:
        from db import presence_payload as _pp_hud
        _sw_hud = _pp_hud.player_stealth_wardrobe(_conn, pid)
    except Exception as e:
        print(f"[wardrobe] hud stealth/wardrobe skipped: {e}")
    _carry_hud = None
    try:
        from db import infant_care as _ic_hud
        _ci_id = _ic_hud.carried_by(_conn, pid)
        if _ci_id:
            _ci_r = _one("MATCH (c:Character {id: $c}) RETURN c.name", {"c": _ci_id})
            _ci_d, _ci_m = (_gd.toordinal() if _gd else 0), int(_gt or 0)
            _carry_hud = {"id": _ci_id, "name": (_ci_r[0] if _ci_r and _ci_r[0] else "Babe"),
                          "mood": _ic_hud.infant_mood(_conn, _ci_id, _ci_d, _ci_m)}
    except Exception:
        _carry_hud = None
    resp = {
        "pose": get_pose(_conn, pid),
        "sneaking": sneaking,
        **_sw_hud,
        "game_over": game_over,
        "succession": succession,
        "player": {
            "id": pid,
            "name": name,
            "gold": p[2],
            "is_noble": bool(p[3]),
            "age": _age_of(p[4]),
            "stress": p[5],
            "health": p[6],
            "piety": p[7],
            "military_strength": p[8],
            "traits": p[9] or [],
            "gender": p[11],
            "is_vampire": is_vampire,
            "has_hood": _sw_hud["has_hood"],
            "hood_up": _sw_hud["hood_up"],
            "stained_worn": _sw_hud["stained_worn"],
            "stained_carried": _sw_hud.get("stained_carried", []),
            "carrying_infant": _carry_hud,
            "carrying_infant_id": _carry_hud["id"] if _carry_hud else None,
            "carrying_infant_name": _carry_hud["name"] if _carry_hud else None,
            # His own baked 3D body for the settlement tier (the street wisp
            # wears it, as the keep does from /api/room): priority 0, same as
            # the indoor payload. None when baking is off or the id is odd.
            "body": _player_body_ref(pid),
        },
        "titles": titles,
        "liege": liege,
        "heir": heir,
        "religion": religion[0] if religion else None,
        # Your own castle, for the HUD's "Your keep" shortcut.
        "home": _home_fort_of(pid),
        "location": {
            "chain": chain,
            "nav": _nav_from_chain(chain, hidden=hidden),
            "presumed": at_capital_fallback,
        },
        "journey": journey_info,
        "counts": {
            "family": sum(len(v) for v in fam.values()),
            "known": known[0][0] if known else 0,
            "memories": memories[0][0] if memories else 0,
        },
        "date": date_s,
        "time": time_s,
        "fight": None,
    }
    try:
        from db import fight as _fight_hud
        _cur_fight = _fight_hud.current(_conn)
        if _cur_fight is not None:
            _pub_fight = _fight_hud._public_state(_cur_fight)
            if _cur_fight.get("case_id"):
                _pub_fight["case_id"] = _cur_fight["case_id"]
            resp["fight"] = _pub_fight
    except Exception as e:
        print(f"[fight] hud state skipped: {e}")
    # THE LORD'S ARMS AND HIS CONDITION (Epic B, B6-ui): the Combat ring's
    # "Draw <weapon>" names what is on his belt, and the physician and
    # keep-to-bed chips show only while he has a wound or a sickness.
    try:
        from db import arms as _arms_hud
        _wk = _arms_hud.weapon_of(_conn, pid) or "fists"
        _winfo = _arms_hud.WEAPONS.get(_wk) or {}
        resp["arms"] = {"weapon": _wk, "label": str(_winfo.get("label") or _wk)}
    except Exception as e:
        print(f"[arms] hud weapon skipped: {e}")
        resp["arms"] = None
    try:
        from db import conditions as _cond_hud
        _conds = _cond_hud.conditions_of(_conn, pid)
        resp["condition"] = {
            "line": _cond_hud.self_line(_conds) if _conds else "",
            "worst": int(_cond_hud.worst_sev(_conds) or 0),
        }
    except Exception as e:
        print(f"[cond] hud condition skipped: {e}")
        resp["condition"] = None
    resp["pregnancy"] = None
    try:
        _pr = _one(
            "MATCH (c:Character {id: $id}) RETURN c.pregnant_due, c.pregnant_since",
            {"id": pid},
        )
        if _pr and _pr[0]:
            _due, _since = _pr[0], _pr[1]
            _day_ord = _gd.toordinal() if _gd else (_due.toordinal() - 270)
            _since_ord = _since.toordinal() if _since else (_due.toordinal() - 270)
            _days_gone = max(0, _day_ord - _since_ord)
            if _days_gone >= 45:
                _months = max(1, _days_gone // 30)
                if _days_gone >= 90:
                    _pline = f"You are with child — {_months} months gone."
                    _pstage = "certain"
                else:
                    _pline = "You have missed your courses and suspect you may be with child."
                    _pstage = "suspected"
                resp["pregnancy"] = {"stage": _pstage, "months": _months, "line": _pline}
                if isinstance(resp.get("condition"), dict) and not resp["condition"].get("line"):
                    resp["condition"]["line"] = _pline
    except Exception as e:
        print(f"[preg] hud pregnancy skipped: {e}")
    try:
        import player_needs as _pn
        _pn.attach(_conn, resp)
    except Exception as e:
        print(f"[needs] hud attach skipped: {e}")
    try:
        from db import weather
        _w = weather.viewer_weather(_conn, pid)
        if _w is not None:
            resp["weather"] = _w
        # The whole-world map (~100 counties) only when asked (?map=1): the
        # client asks after time moved without a tick (sleep, walking, waiting).
        if map:
            _wm = weather.weather_map(_conn)
            if _wm is not None:
                resp["weather_map"] = _wm
    except Exception as exc:
        print(f"[weather] player_hud skipped: {exc}")
    try:
        import war_api as _wa_hud
        resp["war_alert"] = _wa_hud.war_alert_summary(_conn)
        resp["captivity"] = _wa_hud.captivity_card(_conn)
    except Exception as exc:
        print(f"[war] player_hud war_alert/captivity skipped: {exc}")
    return resp


@router.get("/api/player/whereabouts/{cid}")
def player_whereabouts(cid: str):
    """ONE soul's believed whereabouts, with the likely ROOM — what the circle
    rows' GO TO asks for at click time (2026-10-20). The lists keep the cheap
    building line (the room costs a castle-rota read per soul and circle_probe
    bounds their query count); one soul, once, may pay it. The same gate the
    row used, so GO TO never names more than the row did: the inner circle's
    habits are known (schedule + likely room), an acquaintance is where you
    last saw them (no room), a stranger is nowhere.
      {"location": {"text", "nav"} | None, "kind": "habit"|"last_seen"|None}"""
    p = _player()
    pid = p[0]
    hidden = _hidden_ids()
    if cid == pid:
        return {"location": _location_brief(cid, pid, 2, with_room=True, hidden=hidden), "kind": "habit"}
    dead = _one("MATCH (c:Character {id: $id}) RETURN coalesce(c.is_dead, false)",
                {"id": cid})
    if not dead:
        raise HTTPException(status_code=404, detail="Character not found")
    if dead[0]:
        return {"location": None, "kind": None}
    fam = _family_of(pid)
    fam_ids = _family_ids(fam)
    tier = _tier_of(pid, cid, fam_ids)
    relation = None
    for label, members in fam.items():
        if any(m[0] == cid for m in members):
            relation = label
    if relation == "Betrothed":
        relation = None            # a promise opens nothing (Argon F1)
    if relation or tier >= 2:
        return {"location": _location_brief(cid, pid, 2, with_room=True, hidden=hidden),
                "kind": "habit"}
    if tier >= 1:
        return {"location": _last_seen_brief(pid, cid, hidden=hidden), "kind": "last_seen"}
    return {"location": _location_brief(cid, pid, tier, with_room=True, hidden=hidden),
            "kind": "habit" if tier >= 1 else None}


@router.get("/api/player/fort_present")
def player_fort_present():
    """WHO A PAGE COULD FETCH (bf1107 D-SERV-4, "Fetch shows people who are
    not present in the castle"): the ids of the fort roster the lord stands
    in — the very list errand_engine._command_context builds (post_engine.
    place_of_char + drama_engine._load_roster) and _validate_target checks a
    fetch against, so the Fetch picker offers no one the errand would refuse
    as 'not_here'. Read-only; ids only (the picker keeps the names the
    player's circles already give him). No fort (on the road): empty."""
    from db import drama_engine as _de_fp
    from db import post_engine as _pe_fp
    p = _player()
    pid = p[0]
    try:
        fort = _pe_fp.place_of_char(_conn, pid)
    except Exception as exc:
        print(f"[fetch] fort_present: no fort read ({exc})")
        fort = None
    if not fort:
        return {"fort": None, "ids": []}
    try:
        roster = _de_fp._load_roster(_conn, fort)
    except Exception as exc:
        print(f"[fetch] fort_present: roster read failed ({exc})")
        return {"fort": fort, "ids": []}
    return {"fort": fort,
            "ids": [m["cid"] for m in roster if m.get("cid") and m["cid"] != pid]}


@router.get("/api/player/circle/{group}")
def player_circle(group: str):
    p = _player()
    pid = p[0]
    fam = _family_of(pid)
    fam_ids = _family_ids(fam)
    rows = []

    # Two phases: gather the candidates first, then ONE bulk read context
    # answers every per-member point read (tier, flags, name knowledge,
    # met, chains, schedules). A mature dynasty used to pay ~25 queries per
    # relative here; the ctx is ~22 flat whatever the count.
    # SOVEREIGN_CIRCLE_CTX=0 forces the original per-row queries — the
    # fallback path and circle_probe's equivalence oracle.
    pending = []  # (cid, name, relation, roles) — roles None = "not passed"
    _reuse_ctx = None  # the court filter's ctx doubles as the row ctx

    # The sovereigns stand apart from the court and the legacy council: whoever
    # holds a title now (one query), not whoever kept a 'Ruler'/'Liege' stamp.
    _rulers_c = set()
    if group in ("council", "court"):
        try:
            from db import lieges as _lg_c
            _rulers_c = set(_lg_c.top_tiers_of(_conn))
        except Exception as exc:
            print(f"[station] circle ruler set skipped: {exc}")

    if group == "family":
        for relation, members in fam.items():
            for cid, name in members:
                pending.append((cid, name, relation, None))
    elif group == "council":
        # The council is YOUR council (CK3 rule): the souls whose seat is
        # yours — council_of = you. The liege keeps his own officers now.
        own = []
        try:
            own = _rows(
                "MATCH (c:Character) WHERE coalesce(c.council_of, '') = $pid "
                "AND coalesce(c.is_dead, false) = false "
                "RETURN c.id, c.name, c.roles", {"pid": pid})
        except Exception:
            own = []
        if own:
            for cid, name, roles in own:
                if not name:
                    continue
                roles = roles or []
                seat = next((r for r in roles if r in COUNCIL_ROLES), None)
                if not seat:
                    continue  # court retinue (jester, cupbearer) — not the council
                pending.append((cid, name, seat, roles))
        else:
            # Legacy world before council ownership: the realm's one court.
            for cid, name, roles in _rows(
                    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
                    "AND NOT ('Player' IN c.roles) "
                    "AND coalesce(c.is_dead, false) = false "
                    "RETURN c.id, c.name, c.roles"):
                if not name:
                    continue
                roles = roles or []
                if cid in _rulers_c:
                    continue
                if any(r in COUNCIL_ROLES for r in roles):
                    pending.append((cid, name,
                                    next(r for r in roles if r in COUNCIL_ROLES),
                                    roles))
    elif group == "court":
        # The court is YOUR court: castle household residents/courtiers you have
        # met or know by name, plus your sworn Household Knights. Never pull
        # arbitrary unmet staff merely because background scenes cleared
        # is_placeholder, and never pull transient visitors via LOCATED_IN.
        my_fort = _home_fort_of(pid)
        known_pool = list(_rows(
            "MATCH (p:Character {id: $pid})-[:HAS_MET]-(c:Character) "
            "WHERE NOT ('Player' IN c.roles) "
            "AND coalesce(c.is_dead, false) = false "
            "RETURN DISTINCT c.id, c.name, c.roles",
            {"pid": pid},
        ))
        try:
            known_pool += list(_rows(
                "MATCH (p:Character {id: $pid})-[:KNOWS_NAME]->(c:Character) "
                "WHERE NOT ('Player' IN c.roles) "
                "AND coalesce(c.is_dead, false) = false "
                "RETURN DISTINCT c.id, c.name, c.roles",
                {"pid": pid},
            ))
        except Exception:
            pass
        # Sworn Household Knights belong to the fort by home_id (never by
        # transient LOCATED_IN): keep them even while placeholder/patrol/captive,
        # and exclude foreign Household Knights visiting/captive at my_fort.
        sworn_knights = []
        sworn_ids = set()
        sworn_ok = False
        if my_fort:
            try:
                from db import knights as _kn_c
                _sh = _kn_c.seat_homes(_conn, my_fort["id"])
                sworn_ok = True
                if _sh:
                    sworn_knights = list(_rows(
                        "MATCH (c:Character) WHERE c.home_id IN $homes "
                        "AND coalesce(c.is_dead, false) = false "
                        "AND 'Household Knight' IN c.roles "
                        "AND NOT 'Player' IN c.roles "
                        "RETURN c.id, c.name, c.roles",
                        {"homes": _sh},
                    ))
                    sworn_ids = {r[0] for r in sworn_knights}
            except Exception:
                sworn_knights = []
                sworn_ids = set()
                sworn_ok = False
        # AN EX-WIFE ON HER WAY OUT IS NOT YOUR COURT. marriage_end clears her
        # home and hands her to the seekers' road, but her body stays in the keep
        # until the midnight pass walks her off - and, no longer kin, she fell
        # through to this list (bug inbox 11-02). One taken back into service
        # has a home again and shows as any courtier.
        _leaving = set()
        # One query per table: FORMER_CONCUBINE_OF is made lazily, and a world
        # without it would fail the pair and drop the ex-wives too.
        for _rel in ("FORMER_SPOUSE_OF", "FORMER_CONCUBINE_OF"):
            try:
                for (lcid,) in _rows(
                        f"MATCH (p:Character {{id: $p}})-[:{_rel}]-(c:Character) "
                        "WHERE coalesce(c.home_id, '') = '' RETURN DISTINCT c.id",
                        {"p": pid}):
                    _leaving.add(lcid)
            except Exception:
                pass
        # Gather candidates first, then let one CircleReadCtx answer every
        # residence & row check identically to the inline fallback.
        candidates = []
        _seen_court = set()
        for cid, name, roles in known_pool + sworn_knights:
            if cid in _seen_court:
                continue
            _seen_court.add(cid)
            if not name:
                continue
            roles = roles or []
            if cid in _rulers_c:
                continue
            if any(r in COUNCIL_ROLES for r in roles):
                continue  # council seats live on the Council panel
            if cid in fam_ids or cid in _leaving:
                continue
            # The spymaster's web is covert — informants are not courtiers.
            if {"Shadow", "Contact"} & set(roles):
                continue
            if sworn_ok and "Household Knight" in roles and cid not in sworn_ids:
                continue
            candidates.append((cid, name, None, roles))

        ctx_f = _build_circle_ctx(pid, [c[0] for c in candidates], fam_ids)
        _reuse_ctx = ctx_f

        def _resides_at_fort(cid, fort_id):
            if ctx_f is not None:
                if ctx_f.council_of.get(cid) == pid:
                    return True
                if not fort_id:
                    return False
                hid = ctx_f.home_ids.get(cid) or ""
                if hid:
                    return fort_id in ctx_f.ancestor_ids(hid)
                bed = ctx_f.sleeps.get(cid)
                return bool(bed and fort_id in ctx_f.ancestor_ids(bed))
            try:
                hr = _one(
                    "MATCH (c:Character {id: $id}) "
                    "RETURN coalesce(c.home_id, ''), coalesce(c.council_of, '')",
                    {"id": cid},
                )
            except Exception:
                hr = None
            if hr and hr[1] == pid:
                return True
            if not fort_id:
                return False
            hid = hr[0] if (hr and hr[0]) else ""
            if hid:
                hnode = _node(hid)
                return bool(hnode and any(l["id"] == fort_id for l in _chain_from(hnode)))
            bed = _one(
                "MATCH (c:Character {id: $id})-[:SLEEPS_AT]->(r:LocationNode) "
                "RETURN r.id ORDER BY r.id LIMIT 1",
                {"id": cid},
            )
            if bed and bed[0]:
                bnode = _node(bed[0])
                return bool(bnode and any(l["id"] == fort_id for l in _chain_from(bnode)))
            return False

        fort_id = my_fort["id"] if my_fort else None
        pending = [
            row for row in candidates
            if row[0] in sworn_ids or _resides_at_fort(row[0], fort_id)
        ]
    elif group == "known":
        # bf1104-b: a soul the lord knows ONLY by name (an officer recommended him, a letter named
        # him) is listed too (not the world-birth seeding: every noble is 'heard of') - 'met' is false for him and the client says 'You have not yet spoken'.
        # Two queries and a Python union (no OR across relationship patterns: Kuzu law).
        _known_rows = list(_rows(
            "MATCH (c:Character {id: $id})-[:HAS_MET]-(o:Character) "
            "RETURN DISTINCT o.id, o.name", {"id": pid}))
        _seen_known = {r[0] for r in _known_rows}
        _known_rows += [r for r in _rows(
            "MATCH (c:Character {id: $id})-[r:KNOWS_NAME]->(o:Character) "
            "WHERE NOT coalesce(o.is_dead, false) AND coalesce(r.via, '') <> 'seeded' "
            "RETURN DISTINCT o.id, o.name", {"id": pid}) if r[0] not in _seen_known]
        for cid, name in _known_rows:
            relation = None
            for label, members in fam.items():
                if any(m[0] == cid for m in members):
                    relation = label
            pending.append((cid, name, relation, None))
    else:
        raise HTTPException(status_code=404, detail=f"Unknown circle '{group}'")

    ctx = _reuse_ctx or _build_circle_ctx(pid, [c[0] for c in pending], fam_ids)
    _lg = _derived_liege()
    _tiers_c = _tiers_for(c[0] for c in pending)
    hidden = _hidden_ids()
    for cid, name, relation, roles in pending:
        rows.append(_circle_row(pid, cid, name, fam_ids,
                                relation=relation, roles=roles, ctx=ctx,
                                liege_cid=_lg, tiers=_tiers_c, hidden=hidden))

    payload = {"group": group, "rows": rows}
    if group == "family":
        # Your own birthdate, so the tree can seat you among your siblings in
        # birth order rather than dangling you off the end of the row.
        prow = _one("MATCH (c:Character {id: $id}) RETURN c.dob, c.name", {"id": pid})
        payload["you"] = {
            "id": pid,
            "name": (prow[1] if prow else None) or "You",
            "dob": str(prow[0]) if prow and prow[0] else None,
            "age": _age_of(prow[0], ctx.game_date if (ctx is not None and hasattr(ctx, "game_date")) else False)
            if prow and prow[0] else None,
        }
        # Twins wear it openly: an identical birthdate within one womb is a
        # shared birth (spacing forbids anything closer than ten months).
        # Siblings share the mother's womb with YOU; your children share
        # their own. Parents/spouse are different wombs — never twins here.
        sib_dobs = {}
        for r in rows:
            if r.get("relation") == "Sibling" and r.get("dob"):
                sib_dobs[r["dob"]] = sib_dobs.get(r["dob"], 0) + 1
        you_dob = payload["you"]["dob"]
        if you_dob:
            sib_dobs[you_dob] = sib_dobs.get(you_dob, 0) + 1
        child_dobs = {}
        for r in rows:
            if r.get("relation") == "Child" and r.get("dob"):
                child_dobs[r["dob"]] = child_dobs.get(r["dob"], 0) + 1
        for r in rows:
            counts = sib_dobs if r.get("relation") == "Sibling" else (
                child_dobs if r.get("relation") == "Child" else {})
            r["twin"] = bool(r.get("dob")) and counts.get(r["dob"], 0) >= 2
            # `twin` = born on the same day as another of this womb (two sisters
            # born together are twins of EACH OTHER, and the chart says so). WHOSE
            # twin is the chart's to say from the birthdates: 2026-09-29, the user
            # found "twin sister" beside a card read as the LORD'S twin when it was
            # her sister's. `litter` = the size of the birth: 2 twins, 3 triplets.
            r["litter"] = counts.get(r["dob"], 1) if r.get("dob") else 1
        payload["you"]["twin"] = bool(you_dob) and sib_dobs.get(you_dob, 0) >= 2
    return payload


@router.get("/api/player/realms")
def player_realms():
    p = _player()
    pid = p[0]

    my_titles = {r[0] for r in _rows(
        "MATCH (c:Character {id: $id})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id", {"id": pid})}
    # The whole chain up, as rulers_api's `serves` reads it: a count's king
    # (above his duke) is his liege's liege, not a stranger.
    # Walked hop by hop through lieges.title_liege, which stops at a title
    # that won its independence (a lingering DE_FACTO edge above a free duchy
    # is not a liege) — and avoids a variable-length path (Kuzu law).
    from db import lieges as _lg_r
    liege_titles = set()
    for _t0 in sorted(my_titles):
        _cur = _t0
        for _hop in range(4):
            _up = _lg_r.title_liege(_conn, _cur)
            if not _up or _up in liege_titles or _up in my_titles:
                break
            liege_titles.add(_up)
            _cur = _up

    # Counties bordering the player's capital county => "neighbour" realms.
    neighbour_counties = set()
    _caps = _capital_rows(pid)
    cap = _caps[0] if _caps else None
    if cap:
        for r in _rows(
            "MATCH (a:LocationNode {id: $id})-[:BORDERS]-(b:LocationNode) "
            "WHERE b.type = 'County' RETURN DISTINCT b.id", {"id": cap[0]}):
            neighbour_counties.add(r[0])

    from db import deeds as _deeds_r
    t_rows = _rows(
        "MATCH (t:TitleNode) "
        "OPTIONAL MATCH (h:Character)-[:HOLDS_TITLE]->(t) "
        "OPTIONAL MATCH (t)-[:CAPITAL_LOCATION]->(cap:LocationNode) "
        "RETURN t.id, t.name, t.tier, h.id, h.name, cap.id, cap.name, cap.type, cap.x, cap.y")
    namer = _deeds_r.viewer_namer(_conn, pid)
    namer.prefetch([r[3] for r in t_rows if r[3]])
    # a spy's or envoy's report on the realm names its ruler too (W7d)
    try:
        from db import realm_knowledge as _rk_r
        _sv_r = _rk_r.Survey(_conn, pid)
        _reported = {t for t in _sv_r.tier_name if _sv_r.tier(t) >= _rk_r.KNOWN}
    except Exception as exc:
        print(f"[realms] report tiers skipped: {exc}")
        _reported = set()

    seen = set()
    realms = []
    for r in t_rows:
        tid = r[0]
        if tid in seen:
            continue
        seen.add(tid)
        relation = None
        if tid in my_titles:
            relation = "mine"
        elif tid in liege_titles:
            relation = "liege"
        elif r[5] in neighbour_counties:
            relation = "neighbour"
        hid = r[3]
        known_holder = bool(
            hid and (hid == pid or tid in my_titles or tid in liege_titles
                     or namer.knows(hid) or tid in _reported)
        )
        if not hid:
            holder_obj = None
        elif known_holder:
            holder_obj = {"id": hid, "name": r[4] or "", "known": True}
        else:
            holder_obj = {"id": "", "name": "", "portrait_url": "",
                          "known": False}
        realms.append({
            "id": tid,
            "name": _clean_title_name(r[1]),
            "tier": r[2],
            "holder": holder_obj,
            "capital": {"id": r[5], "name": r[6], "type": r[7], "x": r[8], "y": r[9]} if r[5] else None,
            "relation": relation,
        })
    realms.sort(key=lambda t: (TIER_ORDER.get(t["tier"], 9),
                               0 if t["relation"] else 1, t["name"]))
    return {"realms": realms}


@router.get("/api/player/journal")
def player_journal():
    p = _player()
    pid = p[0]
    fam_ids = _family_ids(_family_of(pid))
    by_id = {}
    _jq = ("MATCH (c:Character {id: $id})-[:HAS_MEMORY]->(m:MemoryNode) "
           "OPTIONAL MATCH (m)-[:ABOUT_CHARACTER]->(a:Character) "
           "OPTIONAL MATCH (m)-[:OCCURRED_AT]->(l:LocationNode) "
           "RETURN m.id, m.subjective_summary, m.memory_type, m.current_date, m.current_time, "
           "m.importance, a.id, a.name, a.roles, a.is_noble, l.name, m.narrative")
    try:
        _jrows = _rows(_jq + ", m.deed_id", {"id": pid})
    except Exception:
        # a world forged before MemoryNode.deed_id: no entry has a deed
        _jrows = [tuple(x) + ("",) for x in _rows(_jq, {"id": pid})]
    for r in _jrows:
        # An 'edge_history' row is a STANDING carried out of the years before
        # play, not an event: it has no day to show (the dossier's rule). Its
        # stand-in stamp, a year before the start, dated every one of the
        # lord's bonds to the same 1 January (bug inbox 10-20).
        entry = by_id.setdefault(r[0], {
            "id": r[0],
            "summary": r[1],
            "type": r[2],
            "date": (None if r[2] == "edge_history"
                     else (_fmt_clock(r[3], r[4])[0] if r[3] else None)),
            # The whole memory, where it is longer than its summary line.
            "narrative": (r[11] if r[11] and r[11] != r[1] else None),
            "sort": (str(r[3] or ""), r[4] or 0),
            "importance": r[5],
            "about": [],
            "place": r[10],
        })
        # the deed this memory was dealt from (the Journal's "Open the deed")
        if r[12] and "deed_id" not in entry:
            entry["deed_id"] = r[12]
        if r[6]:
            # Names are knowledge: an unnamed subject shows as "an under-cook",
            # not the name the whisper never gave you.
            from db.name_knowledge import perceived_npc as _pnpc_m
            shown = _pnpc_m(_conn, pid, r[6], r[7], roles=r[8],
                            fam_ids=fam_ids)["name"]
            if shown and shown not in entry["about"]:
                entry["about"].append(shown)
    entries = sorted(by_id.values(), key=lambda e: e["sort"], reverse=True)
    for e in entries:
        del e["sort"]
    # The relationship STANDINGS (edge_history) are a section of their own in
    # the Journal, one per bond: the 100-entry cap on dated memories must not
    # push them off the page, so they ride OUTSIDE it (Deeds window R7).
    # PREVIOUS CONVERSATIONS ARE THE CONVERSATIONS (bug inbox 10-21 eve): the
    # verbatim 'short_term' records are the lord's own transcripts, long, and
    # numerous in a long game - they ride under their own cap, newest first,
    # so they neither crowd the chronicle out of its 100 nor are crowded out.
    convs = [e for e in entries if e["type"] == "short_term"][:60]
    events = [e for e in entries
              if e["type"] not in ("edge_history", "short_term")][:100]
    standings = [e for e in entries if e["type"] == "edge_history"]
    return {"entries": convs + events + standings}


@router.get("/api/player/rumors")
def player_rumors_endpoint():
    """Deeds the lord has heard of (`KNOWS_DEED` rows whose effective belief is
    not `'certain'`, i.e. `'believed'`, `'heard'`, or `'disbelieved'`), in the
    legacy `/api/player/rumors` JSON shape (`event_id`, `text`, `freshness`,
    `about_you`, `about`, `heard_from`, `state`)."""
    p = _player()
    pid = p[0]
    fam_ids = _family_ids(_family_of(pid))
    from db import deed_record, deed_witness, deeds

    def shown_name(cid):
        if not cid:
            return None
        if cid == pid:
            return "you"
        row = _one("MATCH (c:Character {id: $id}) RETURN c.name, c.roles, c.is_noble",
                   {"id": cid})
        if not row:
            return None
        from db.name_knowledge import perceived_npc as _pnpc_r
        return _pnpc_r(_conn, pid, cid, row[0], roles=row[1],
                       fam_ids=fam_ids)["name"]

    wc = deeds.has_word_cols(_conn)
    q = ("MATCH (p:Character {id: $p})-[r:KNOWS_DEED]->(d:Deed) "
         "RETURN d.id, d.kind, d.minute, d.severity, d.facts, d.victim_id, "
         "d.crime_key, d.origin, d.place_id, d.fort_id, d.ongoing, d.text, "
         "r.via, r.minute"
         + (", r.source, r.sources, r.belief, coalesce(r.pressed, false)" if wc else "")
         + " ORDER BY r.minute DESC, d.minute DESC, d.id")
    rows = _rows(q, {"p": pid})
    picked = []
    for row in rows:
        via = row[12] or ""
        raw_bel = (row[16] or "") if wc else ""
        bel = deeds.belief_of(via, raw_bel)
        if bel == "certain":
            continue
        picked.append((row, bel))
    dids = [r[0][0] for r in picked]
    inv_map = deeds.cast_bulk(_conn, dids) if dids else {}
    full_map = {d["id"]: d for d in deed_record._rows_for(_conn, dids)} if dids else {}
    now_abs = 0
    try:
        from db import drama_engine as _de_r
        now_abs = int(_de_r.now_abs(_conn) or 0)
    except Exception:
        pass
    out = []
    for row, bel in picked:
        did = row[0]
        kind = row[1] or ""
        sev = int(row[3] or 0)
        victim_id = row[5] or ""
        dtext = row[11] or ""
        via = row[12] or ""
        pressed = bool(row[17]) if wc else False
        inv = inv_map.get(did, [])
        d_obj = full_map.get(did) or {
            "id": did, "kind": kind, "minute": int(row[2] or 0),
            "severity": sev,
            "facts": [f for f in (row[4] or "").split(",") if f],
            "victim_id": victim_id, "crime_key": row[6] or "",
            "origin": row[7] or "", "place_id": row[8] or "",
            "fort_id": row[9] or "", "ongoing": bool(row[10]),
            "text": dtext,
        }
        hide_doer = via in ("saw_unknown", "told_unknown", "pieced_unknown") and not pressed
        shown_inv = ([(c, rl) for c, rl in inv if rl not in ("actor", "partner", "turner")]
                     if hide_doer else inv)
        if hide_doer:
            line = deeds.render_known(
                _conn, pid, d_obj, via, now_abs, when=False, pressed=pressed) or dtext or kind
        else:
            line = deed_record.render(
                d_obj, shown_inv, nm=lambda c: shown_name(c) or "someone", viewer=pid)
            if line:
                line = line.replace(deed_record.SEP, ", ")
            else:
                doers = [c for c, rl in shown_inv if rl in ("actor", "partner", "turner")]
                line = dtext or deed_witness.describe(d_obj, _conn, doers) or kind
        if line and "{{cid:" in line:
            line = re.sub(
                r"\{\{cid:([^}]+)\}\}",
                lambda m: shown_name(m.group(1).strip()) or "someone",
                line,
            )
        cast_ids = []
        for c, _rl in shown_inv:
            if c and c not in cast_ids:
                cast_ids.append(c)
        if victim_id and victim_id not in cast_ids:
            cast_ids.append(victim_id)
        about_names = []
        for c in cast_ids:
            nm = shown_name(c)
            if nm and nm not in about_names:
                about_names.append(nm)
        raw_src = ((row[15] or row[14] or "") if wc else "")
        src_ids = [s for s in raw_src.split(",")
                   if s and s not in ("eyewitness", "evidence", "confrontation",
                                      "letter", "torture", "told")]
        freshness = ("an open scandal" if sev >= 7
                     else "common talk" if sev >= 4 else "a whisper")
        out.append({
            "event_id": did,
            "text": line,
            "freshness": freshness,
            "about_you": pid in cast_ids,
            "about": about_names,
            "heard_from": [n for n in (shown_name(c) for c in src_ids) if n],
            "state": bel,
        })
    return {"rumors": out}


# ----------------- New-game intro chronicle -----------------
# A bespoke, LLM-narrated welcome, generated once in the warm-but-idle window
# right after a world is forged. Every fact is drawn from the same masked views
# the player is allowed to see — the chronicler invents nothing and never leaks
# what lies beyond the player's fog of war.

_INTRO_SLIDES = [
    # FAITH LEADS. It is the one page the chronicler does not write — five
    # paragraphs of hand-authored prose from db/faith_slide.py, keyed to the
    # religion, costing nothing and available the instant the payload is built.
    # It used to sit second, behind "You", which is the page most likely to
    # still be a form letter when the reader arrives: the player's own
    # narration is fetched after the slide renders and swapped in only if he is
    # still on it, and it queues behind the whole spotlight batch besides. A
    # long page that needs no model buys the model the time it needs.
    ("faith", "Your Faith"),
    ("you", "You"),
    ("realm", "The Realm"),
    ("charge", "The Charge"),
]

# Slides the chronicler does NOT write. "faith" is hand-authored per religion
# (db/faith_slide.py): its content is the catalog entry, which we hold in full,
# so asking the model for it only bought vaguer prose and an invention risk.
# Keep this set and the prompt's slide list in step — _intro_prompt derives its
# list from here, and the "did the model produce everything?" gate skips these.
_CANNED_SLIDES = {"faith"}
_LLM_SLIDES = [(k, h) for k, h in _INTRO_SLIDES if k not in _CANNED_SLIDES]


def _intro_age(cid):
    r = _one("MATCH (c:Character {id: $id}) RETURN c.dob", {"id": cid})
    return _age_of(r[0]) if r and r[0] else None


def _intro_regard(cid, pid, blood_kin=False):
    # A babe in arms holds no opinion of her lord. Same rule as the bonds
    # above and for the same reason: the numbers exist in the graph, but a
    # one-year-old has not appraised anybody, and prose built on that number
    # reads as a slight from the cradle.
    if _is_infant(_intro_age(cid)):
        return ""
    try:
        return regard_phrase(_relations(cid, pid), blood_kin=blood_kin)
    except Exception:
        return ""


def _bare_place(name):
    """"County of Mistral" -> "Mistral" — the intro supplies its own "county of"."""
    if not name:
        return name
    n = _clean_title_name(name)
    for pre in ("County of ", "Duchy of ", "Kingdom of "):
        if n.startswith(pre):
            return n[len(pre):]
    return n


# _bond_standing and _intro_kin_memory are GONE with the clean cut of
# 2026-09-03. World-gen and the intro no longer pre-seed a BOND_STANDING or
# the lord's memory of a soul, so both readers had nothing left to find and
# the chronicle no longer quotes a memory the player has not lived.


def _intro_affair_sin(pid):
    """Is a lover-affair a sin under the player's faith? -> (bool, faith_id).

    Incest is never blocked for LOVERS in the engine (only marriage is), so the
    only real consequence of a secret affair is a piety hit on exposure — and
    only when the faith lists tryst/affair among its sins. We frame the flavour
    off that same rule so the chronicle never promises a punishment the world
    would not deliver.
    """
    try:
        from db import religion as _religion
        from db import religion_catalog as _rc
        rr = _religion.religion_of(_conn, pid)
        rid = rr[0] if isinstance(rr, (list, tuple)) else rr
        sins = _rc.doctrine(rid or "rel_catholic", "sin_templates", []) or []
        return (("affair" in sins) or ("tryst" in sins)), rid
    except Exception:
        return False, None


def _intro_wealth_word(gold):
    """A coarse wealth descriptor from the county title's coffers (pence —
    banded by finance_model so the whole game agrees on the words)."""
    if gold is None:
        return None
    band = finance_model.money_band(gold, scale="treasury")
    return {"wealthy": "wealthy", "prosperous": "prosperous",
            "modest": "of modest means", "poor": "poor"}.get(band, "poor")


def _intro_faith(pid):
    """The player's faith drawn from the real catalog — theology, tenets, the
    mechanical rules, feasts and clergy. All grounded, so the chronicle can be
    specific about the faith without inventing a thing."""
    try:
        from db import religion as _religion
        from db import religion_catalog as _rc
        rid, name = _religion.religion_of(_conn, pid)
        if not rid:
            return None
        e = _rc.get(rid)
        return {
            "id": rid,
            "name": e.get("name") or name,
            "symbol": _rc.symbol_of(rid),
            "flavor": e.get("flavor"),
            "directive": e.get("acting_directive"),
            "tenets": list(e.get("summary") or []),
            "festivals": [fs["name"] for fs in e.get("holy_days", {}).get("festivals", [])][:3],
            "clergy": (e.get("clergy") or {}).get("court"),
            "holy_city": e.get("holy_city_flavor"),
            "head": e.get("head_of_faith"),
        }
    except Exception as ex:
        print(f"[intro] faith detail unavailable: {ex}")
        return None


def _intro_traits(cid):
    r = _one("MATCH (c:Character {id: $id}) RETURN c.visible_traits", {"id": cid})
    return (r[0] if r and r[0] else []) or []


def _intro_pronoun(cid):
    """Object pronoun for prose — him / her / them."""
    r = _one("MATCH (c:Character {id: $id}) RETURN c.gender", {"id": cid})
    g = ((r[0] if r else "") or "").lower()
    if g.startswith("f"):
        return "her"
    if g.startswith("m"):
        return "him"
    return "them"


def _intro_home_place(cid):
    """The named settlement, village or fort this soul belongs to, or None.

    LOCATED_IN does not nest (AGENTS.md, Kuzu law 3), so the anchor is read
    once and then walked UP through CONTAINS, bounded to three hops — a room
    in a keep in a village is the deepest shape the world builds.
    """
    row = _one("MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
               "RETURN l.id, l.name, l.type", {"id": cid})
    if not row:
        return None
    place_types = ("Settlement", "Village", "Fortification")
    lid, lname, ltype = row
    for _hop in range(4):
        if ltype in place_types and lname:
            return _bare_place(lname)
        up = _one("MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode {id: $id}) "
                  "RETURN p.id, p.name, p.type ORDER BY p.id LIMIT 1", {"id": lid})
        if not up:
            return None
        lid, lname, ltype = up
    return None


def _intro_gloss(cid, pid, fam=None):
    """A short identifying phrase for a named person — "" when nothing marks
    them out.

    A bare name means nothing to a lord who has not met them yet, so every
    name the chronicle prints wants a hook: what they are to HIM first, then
    what they are to the realm, then where they live. Pure graph reads, no
    model. `fam` is the caller's already-built `_family_of(pid)` map — pass it
    when glossing several people so the family walk is paid once.
    """
    if not cid or cid == pid:
        return ""
    row = _one("MATCH (c:Character {id: $id}) RETURN c.roles, c.gender",
               {"id": cid})
    if row is None:
        return ""
    roles = row[0] or []
    gender = (row[1] or "").lower()

    # 1. Kin to the reader. The warmest hook there is, so it wins outright.
    fam = _family_of(pid) if fam is None else fam
    for rel, members in (fam or {}).items():
        if any(m[0] == cid for m in members):
            return f"your {rel.lower()}"

    # 2/3. Their own station — and, when that station is a council seat, whose
    # seat it is. station_role skips the container roles ("Resident" first in
    # insertion order), which is exactly the useless one.
    station = _masked_presence.station_role(roles, None, conn=_conn, cid=cid)
    if station:
        if station in COUNCIL_ROLES:
            mine = False
            try:
                mine = _one("MATCH (c:Character {id: $c}) "
                            "WHERE coalesce(c.council_of, '') = $p "
                            "RETURN 1 LIMIT 1", {"c": cid, "p": pid}) is not None
            except Exception:
                mine = False
            return f"your {station.lower()}" if mine else f"the {station.lower()}"
        return f"the {station.lower()}"

    # 4. Married to somebody the realm knows — "the steward's wife".
    try:
        sp = _one("MATCH (c:Character {id: $id})-[:MARRIED_TO]-(s:Character) "
                  "WHERE s.id <> $pid AND s.name IS NOT NULL "
                  "RETURN s.roles, coalesce(s.is_noble, false), s.id "
                  "ORDER BY s.id LIMIT 1", {"id": cid, "pid": pid})
    except Exception:
        sp = None
    if sp:
        s_station = _masked_presence.station_role(sp[0], None, conn=_conn, cid=sp[2])
        if s_station and (s_station in COUNCIL_ROLES or bool(sp[1])):
            mate = ("wife" if gender.startswith("f")
                    else "husband" if gender.startswith("m") else "spouse")
            return f"the {s_station.lower()}'s {mate}"

    # 5. Failing all that, where they are from still places them.
    place = _intro_home_place(cid)
    return f"of {place}" if place else ""


def _intro_bonds(cid, pid, fam=None):
    """This character's named bonds with OTHERS (not the player).

    Three lanes: friend, rival, and an OPEN courtship. A lover bond where
    EITHER party holds a marriage is a secret affair, not a courtship, and is
    dropped here entirely — the chronicle's secrets machinery owns that, and a
    bond line must never be the thing that lets it slip.

    Returns [(label, [display, ...])] where each display is already the finished
    string — "Wærburh, the steward's wife" — so every caller can go on joining
    the list straight into prose.

    `fam` is the caller's `_family_of(pid)` map; the two spotlight bodies have
    already built one, and the family walk is a dozen queries.
    """
    # A babe in arms is bound to nobody. World-gen no longer mints her an
    # IS_RIVAL/IS_FRIEND edge, but a world forged before 2026-09-04 still
    # carries them, so the READ door closes too — this is the one door every
    # spotlight and dossier asks for a soul's bonds through.
    if _is_infant(_intro_age(cid)):
        return []
    try:
        from db import bond_rules as _bond_rules
    except Exception:
        _bond_rules = None
    out = []
    fam = _family_of(pid) if fam is None else fam
    for label, table in (("thick with", "IS_FRIEND"),
                         ("at odds with", "IS_RIVAL"),
                         ("sweet on", "IS_LOVER")):
        try:
            rows = _rows(
                f"MATCH (c:Character {{id: $id}})-[:{table}]-(o:Character) "
                "WHERE o.id <> $pid AND o.name IS NOT NULL "
                "RETURN DISTINCT o.id, o.name ORDER BY o.name LIMIT 8",
                {"id": cid, "pid": pid})
        except Exception:
            continue  # a world without that lazy table simply has no such bond
        shown = []
        for oid, oname in rows:
            if not oname:
                continue
            # ...and nobody is bound to a babe either. The gate at the top of
            # this function silences the babe's OWN slide; this one keeps her
            # out of the steward's, where "at odds with Guthrum" would read
            # exactly as badly from the other end.
            if _is_infant(_intro_age(oid)):
                continue
            if table == "IS_LOVER":
                if _bond_rules is None or not _bond_rules.lover_is_open(_conn, cid, oid):
                    continue
            gloss = _intro_gloss(oid, pid, fam=fam)
            shown.append(f"{oname}, {gloss}" if gloss else oname)
            if len(shown) >= 2:
                break
        if shown:
            out.append((label, shown))
    return out


def _intro_hint(cid, pid):
    """A one-line 'what to do about them' read, from how they regard the player."""
    op = _relations(cid, pid).get("opinion", 0)
    if op >= 60:
        return "A staunch ally — you have their loyalty already."
    if op <= -40:
        return "No friend of yours; you must win them over or bring them to heel."
    if op <= 10:
        return "As yet unmoved by you; their regard is yours to earn."
    return "Warming to you, though not yet wholly won."


def _intro_subject_pronoun(cid):
    """Subject pronoun for prose — he / she / they."""
    r = _one("MATCH (c:Character {id: $id}) RETURN c.gender", {"id": cid})
    g = ((r[0] if r else "") or "").lower()
    if g.startswith("f"):
        return "she"
    if g.startswith("m"):
        return "he"
    return "they"


def _twin_of(pid, cid):
    """(mate_names, player_is_one) — EVERY other child of this kin's own womb
    who shares the exact dob, else ([], False). `mate_names` lists the OTHER
    kin by name and never the player; `player_is_one` says the player is one
    of the birth too (a sibling born with the lord). Birth spacing forbids
    non-twins closer than ten months, so an identical date IS a shared birth:
    one mate is a twin, two are triplets, three quadruplets. The litter is
    len(mate_names) + player_is_one + 1.
    Siblings share the mother's womb with the player; children their own."""
    fam = _family_of(pid)
    rel = None
    for r, members in fam.items():
        if any(m[0] == cid for m in members):
            rel = r
    if rel not in ("Sibling", "Child"):
        return [], False
    pool = [m[0] for m in fam.get(rel, [])]
    if rel == "Sibling":
        pool.append(pid)
    drow = _one("MATCH (c:Character {id: $id}) RETURN c.dob", {"id": cid})
    if not drow or not drow[0]:
        return [], False
    my_dob = str(drow[0])
    names = []
    player_in = False
    for oid in pool:
        if oid == cid:
            continue
        orow = _one("MATCH (c:Character {id: $id}) RETURN c.dob, c.name", {"id": oid})
        if orow and orow[0] and str(orow[0]) == my_dob:
            if oid == pid:
                player_in = True
            else:
                names.append(orow[1] or "their sibling")
    return names, player_in


_LITTER_WORDS = {3: "triplets", 4: "quadruplets", 5: "quintuplets"}


def _litter_phrase(names, player_in):
    """('triplets', 'you and Hilda') for a birth of three or more, else None —
    a pair of twins keeps its own wording at every call site (byte-identical).
    The player is named 'you'; the others by name."""
    n = len(names) + (1 if player_in else 0) + 1
    if n < 3:
        return None
    word = _LITTER_WORDS.get(n, f"{n} born together")
    who = (["you"] if player_in else []) + list(names)
    joined = who[0] if len(who) == 1 else ", ".join(who[:-1]) + " and " + who[-1]
    return word, joined



def _spotlight_council_body(cid, name, role, pid):
    parts = [f"{name}, your {role}."]
    # Blood set to work: since 2026-10-22 a kin-officer holds ONE (kin) slide
    # that names the seat; this office slide is reached only by a kin-officer
    # past the kin cap, so it still says whose blood they are.
    fam = _family_of(pid)
    rel = next((r for r, members in fam.items()
                if any(m[0] == cid for m in members)), None)
    if rel:
        parts.append(f"Your own {rel.lower()}, set to work for the house.")
    traits = _intro_traits(cid)
    if traits:
        parts.append(f"Men call {_intro_pronoun(cid)} " + ", ".join(t.lower() for t in traits[:3]) + ".")
    for label, names in _intro_bonds(cid, pid, fam=fam):
        parts.append(f"{label.capitalize()} {' and '.join(names)}.")
    regard = _intro_regard(cid, pid)
    if regard:
        parts.append(regard[0].upper() + regard[1:] + ".")
    parts.append(_intro_hint(cid, pid))
    return " ".join(parts)


def _spotlight_kin_body(cid, name, relation, pid, is_lover, affair_is_sin, faith):
    """A kin spotlight — with the flavour of blood, bed and shared memory."""
    blood = relation in ("Parent", "Child", "Sibling")
    head = f"{name}, your {relation.lower()}"
    age = _intro_age(cid)
    if age is not None:
        head += f", aged {age}"
    parts = [head + "."]
    traits = _intro_traits(cid)
    if traits:
        parts.append(f"Men call {_intro_pronoun(cid)} " + ", ".join(t.lower() for t in traits[:3]) + ".")
    tw_names, tw_is_player = _twin_of(pid, cid)
    if tw_names or tw_is_player:
        _lit = _litter_phrase(tw_names, tw_is_player)
        if _lit:
            parts.append(f"{name} is one of {_lit[0]}, born the same day as {_lit[1]}.")
        else:
            parts.append("You two came into the world together — twins, born on one day."
                         if tw_is_player else
                         f"{name} is a twin, born the same day as {tw_names[0]}.")
    if is_lover:
        subj = _intro_subject_pronoun(cid).capitalize()
        if blood:
            parts.append(
                f"{subj} is your lover as well as your kin — "
                + (f"a bond {faith} would name a grave sin." if affair_is_sin
                   else f"{faith} does not forbid it, though it turns heads."))
        else:
            parts.append(f"{subj} shares your bed as well as your name.")
    for label, names in _intro_bonds(cid, pid):
        parts.append(f"{label.capitalize()} {' and '.join(names)}.")
    regard = _intro_regard(cid, pid, blood_kin=blood)
    if regard:
        parts.append(regard[0].upper() + regard[1:] + ".")
    return " ".join(parts)


def _spotlight_bond_body(cid, name, kind, pid):
    try:
        parts = [f"{name}, your {kind.lower()}."]
        traits = _intro_traits(cid)
        if traits:
            parts.append(f"Men call {_intro_pronoun(cid)} " + ", ".join(t.lower() for t in traits[:3]) + ".")
        for label, names in _intro_bonds(cid, pid):
            parts.append(f"{label.capitalize()} {' and '.join(names)}.")
        regard = _intro_regard(cid, pid)
        if regard:
            parts.append(regard[0].upper() + regard[1:] + ".")
        return " ".join(parts)
    except Exception as e:
        print(f"[intro] spotlight bond body failed for {cid}: {e}")
        return f"{name}, your {kind.lower()}."


def _intro_spotlights(pid, council_rows, fam, lover_ids, affair_is_sin, faith):
    """The people who matter, drawn in detail — your kin (blood and bed), your
    bonds (lovers, rivals, friends) and your officers. Grounded in what a lord
    would know of his own household."""
    out = []
    kin_pool = []
    # Kin dead before the story begins (custom-family parents) get no intro
    # slide — the chronicle presents the living household. Guarded read:
    # is_dead is a lazy column and this also runs from the world-gen child.
    _dead = set()
    try:
        _dead = {r[0] for r in _rows(
            "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = true "
            "RETURN c.id")}
    except Exception:
        pass
    for rel, members in (fam or {}).items():
        for cid, name in members:
            if name and cid not in _dead:
                # a promise with a child in it is no "Your Betrothed" page
                # (the minor fence)
                if rel == "Betrothed" and _promise_word(pid, cid) != "Betrothed":
                    continue
                kin_pool.append((cid, name, rel, _intro_age(cid)))
    # The reader walks the house in its natural order: parents first, then
    # siblings in the order they were born, then spouse, children, and the
    # rest — none skipped.
    _rel_rank = {"Parent": 0, "Father": 0, "Mother": 0,
                 "Spouse": 1, "Betrothed": 1, "Concubine": 1,
                 "Sibling": 2, "Twin": 2,
                 "Child": 3, "Patron": 3}
    kin_pool.sort(key=lambda k: (_rel_rank.get(k[2], 4),
                                 -(k[3] if k[3] is not None else -1)))
    # The whole council in seat order — the old [:4] slice on an arbitrary
    # DB row order silently dropped whichever officers came last (a pagan
    # realm's chaplain-equivalent, most visibly).
    _seat_rank = {"Chancellor": 0, "Marshal": 1, "Steward": 2, "Spymaster": 3,
                  "Seneschal": 5, "Physician": 6, "Court Physician": 6,
                  "Advisor": 7}
    seated = sorted((c for c in (council_rows or [])
                     if c.get("name") and c.get("relation") not in INTRO_EXCLUDED_COUNCIL_ROLES),
                    key=lambda c: _seat_rank.get(c.get("relation"), 4))
    # ONE SLIDE FOR A KIN-OFFICER (user, 2026-10-22: "If a family member/spouse
    # is also in the council, don't give them a second slide. Just have the
    # first one say 'Your wife and your marshal'"). This reverses the July
    # design in which a kin-officer held a kin slide AND an office slide: the
    # kin slide keeps its place in the house walk and names the seat too, and
    # the council pass below skips that soul.
    _office_of = {c["id"]: (c.get("relation") or "councillor").lower()
                  for c in seated if c.get("id")}
    _kin_word = {"Parent": ("father", "mother"), "Child": ("son", "daughter"),
                 "Sibling": ("brother", "sister"), "Spouse": ("husband", "wife")}
    for cid, name, rel, _age in kin_pool[:8]:
        rel_disp = rel
        _is_twin = False
        if rel == "Sibling":
            _twn, _twp = _twin_of(pid, cid)
            if _twp:
                # the lord's own twin — say so in the heading (triplets: Triplet)
                rel_disp = {0: "Twin", 1: "Triplet", 2: "Quadruplet"}.get(len(_twn), "Twin")
                _is_twin = True
        heading = f"{name} · Your {rel_disp}"
        office = _office_of.get(cid)
        if office:
            _w = None if _is_twin else _kin_word.get(rel)
            kin_disp = ((_w[1] if _intro_pronoun(cid) == "her" else _w[0]) if _w
                        else rel_disp.lower())
            heading = f"{name} · Your {kin_disp} and your {office}"
        body = _spotlight_kin_body(cid, name, rel, pid, cid in lover_ids, affair_is_sin, faith)
        if office:
            body += f" {name} serves you as your {office}."
        out.append({
            "id": cid, "group": "kin", "kin": True,
            "heading": heading,
            "body": body,
        })

    # Bonds pool: lovers, then rivals, then friends; within each, by name. Cap at 4.
    # Excludes souls already in kin spotlights or seated council spotlights.
    kin_spotlight_ids = {cid for cid, _, _, _ in kin_pool[:8]}
    # A kin-officer already has its (kin) slide; one past the kin cap keeps
    # its office slide.
    seated = [c for c in seated if c.get("id") not in kin_spotlight_ids]
    council_spotlight_ids = {c["id"] for c in seated[:8]}
    exclude_cids = kin_spotlight_ids | council_spotlight_ids | {pid}
    bonds_pool = []
    seen_bonds = set()
    for kind, edge_type in [("Lover", "IS_LOVER"), ("Rival", "IS_RIVAL"), ("Friend", "IS_FRIEND")]:
        rows = []
        try:
            rows = _rows(
                f"MATCH (p:Character {{id: $pid}})-[:{edge_type}]-(o:Character) "
                f"WHERE coalesce(o.is_dead, false) = false "
                f"RETURN DISTINCT o.id, o.name", {"pid": pid})
        except Exception as e:
            print(f"[intro] bond query {edge_type} failed: {e}")
        group = []
        for r in rows:
            cid, name = r[0], r[1]
            # A bond is not an acquaintance (10-23): no slide for a rival he
            # has never met or cannot name - it would read her true name.
            if (cid and name and cid not in _dead and cid not in exclude_cids
                    and _has_met(pid, cid) and _knows_name_safe(pid, cid)):
                group.append((cid, name))
        group.sort(key=lambda x: x[1])
        for cid, name in group:
            if cid not in seen_bonds:
                seen_bonds.add(cid)
                bonds_pool.append((cid, name, kind))
                if len(bonds_pool) >= 4:
                    break
        if len(bonds_pool) >= 4:
            break

    for cid, name, kind in bonds_pool:
        out.append({
            "id": cid, "group": "bond", "kin": False,
            "heading": f"{name} · Your {kind}",
            "body": _spotlight_bond_body(cid, name, kind, pid),
        })

    for c in seated[:8]:
        role = (c.get("relation") or "councillor").lower()
        out.append({
            "id": c["id"], "group": "council", "kin": False,
            "heading": f"{c['name']} · Your {role.title()}",
            "body": _spotlight_council_body(c["id"], c["name"], role, pid),
        })
    return out


def _ensure_officer_names(pid):
    """A lord knows his own officers by name (and they his). The boot-time
    household pass can miss them — it runs before the keep interior has
    materialized, and Kuzu's *0.. hop is unreliable — so the chronicle seeds
    the edges itself before it freezes, or the intro would print 'A marshal'
    over prose that names her."""
    try:
        from db.name_knowledge import ensure_knows_name
        # YOUR officers only (council_of = you); a pre-ownership world falls
        # back to every council-role holder, as before.
        officers = []
        try:
            officers = _rows(
                "MATCH (c:Character) WHERE coalesce(c.council_of, '') = $pid "
                "AND coalesce(c.is_dead, false) = false "
                "RETURN c.id, c.name, c.roles", {"pid": pid})
        except Exception:
            officers = []
        if not officers:
            officers = [r for r in _rows(
                "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
                "AND coalesce(c.is_dead, false) = false AND NOT ('Player' IN c.roles) "
                "RETURN c.id, c.name, c.roles")
                if any(role in COUNCIL_ROLES for role in (r[2] or []))]
        made = 0
        for cid, name, _roles in officers:
            if not name:
                continue
            if len(name) == 36 and name.count("-") == 4:
                continue  # an unnamed head teaches nothing
            made += 1 if ensure_knows_name(_conn, pid, cid, "seeded", 0) else 0
            made += 1 if ensure_knows_name(_conn, cid, pid, "seeded", 0) else 0
        if made:
            print(f"[intro] seeded officer KNOWS_NAME: {made} edges")
    except Exception as e:
        print(f"[intro] officer name seeding failed: {e}")


def _ensure_liege_house_names(pid):
    """A sworn vassal knows his liege's HOUSE — not every cousin, but the near
    kin, by name and by repute.

    Nobody seeded this, so the Duke's whole line sat behind the fog and his
    family chart drew EMPTY (reported 2026-09-07: Duke Amaury, 2 kin edges, 0
    known). That is not how homage works — you have knelt to this man; you know
    who his wife is and who his brother is.

    KNOWS_NAME, never HAS_MET. Knowing OF someone is not having stood in a room
    with them, and minting HAS_MET for a soul the world has not written yet is a
    standing prohibition. Placeholders are seeded exactly like anyone else: an
    unenriched soul is still a real person, and the name is the point.

    via='liege-house' DELIBERATELY, NOT 'seeded'. `repair_placeholder_leak`
    (db/name_knowledge.py) runs on every boot and DELETES seeded KNOWS_NAME
    edges that point at a placeholder with no HAS_MET — which is this seeding
    exactly, since the liege's unwritten kin are the whole reason the chart drew
    empty and HAS_MET is precisely what we must not mint. Written 'seeded', this
    fix un-did itself on the next boot and the fog closed again. household_
    generator.py:1030 dodges the same doctor the same way, and says so.

    His COURT is a coin-toss per head — some of the duke's people you have had
    dealings with, some you have not — rolled on the pair so a re-open of the
    same world gives the same answer.
    """
    try:
        from db.name_knowledge import ensure_knows_name
        # The LIVING liege. Every other query in this function already guards
        # the dead out; this one did not, and a dead man's roles keep saying
        # 'Liege' (db/death_engine.py hands the successor 'Ruler'), so after a
        # succession this seeded the household of a corpse.
        # DERIVED (db/lieges.py): the direct liege only, never the king above.
        lid = _derived_liege()
        if not lid:
            return
        near = _rows(
            "MATCH (l:Character {id: $lid})-[:MARRIED_TO|IS_PARENT_OF|IS_CHILD_OF]-"
            "(k:Character) WHERE coalesce(k.is_dead, false) = false "
            "RETURN DISTINCT k.id ORDER BY k.id", {"lid": lid})
        # Siblings need the parent hop; kept separate so a childless duke still
        # yields his wife above rather than failing the whole walk.
        try:
            near += _rows(
                "MATCH (l:Character {id: $lid})-[:IS_CHILD_OF]->(p:Character)"
                "<-[:IS_CHILD_OF]-(s:Character) WHERE s.id <> $lid "
                "AND coalesce(s.is_dead, false) = false "
                "RETURN DISTINCT s.id ORDER BY s.id", {"lid": lid})
        except Exception:
            pass
        court = []
        try:
            court = _rows(
                "MATCH (c:Character) WHERE coalesce(c.council_of, '') = $lid "
                "AND coalesce(c.is_dead, false) = false "
                "RETURN DISTINCT c.id ORDER BY c.id", {"lid": lid})
        except Exception:
            court = []
        made = 0
        seen = set()
        for r in [(x[0], True) for x in near] + [(x[0], False) for x in court]:
            kid, is_kin = r
            if not kid or kid == pid or kid in seen:
                continue
            seen.add(kid)
            if not is_kin and random.Random(f"liege-court:{pid}:{kid}").random() < 0.5:
                continue  # this one you have never had dealings with
            made += 1 if ensure_knows_name(_conn, pid, kid, "liege-house", 0) else 0
        # The liege himself, in case nothing else has said so.
        made += 1 if ensure_knows_name(_conn, pid, lid, "liege-house", 0) else 0
        if made:
            print(f"[intro] seeded liege-house KNOWS_NAME: {made} edges "
                  f"({len(near)} near kin, {len(court)} court)")
    except Exception as e:
        print(f"[intro] liege house name seeding failed: {e}")


def _intro_charge_hooks(pid, council_rows, fam, faith, affair_is_sin, dead=(),
                        opening=None):
    """THE HOOK the charge page carries into the game (user, 2026-09-29: the
    last page "is meant to have some kind of scandal or initial hook. They
    have been seriously lacking of late").

    The lack had a cause. The WHISPERS slide went on 2026-09-03 and took every
    bond with it, so the one page that looks forward knew only a room, a chair
    and a county trouble (and the trouble was absent from one lord's seat in
    four). What the lord walks into is a table of people, and the graph
    already knows what binds them to him: this reads it.

    Only bonds the LORD HIMSELF is party to or can see across the table — his
    lover at the board, his rival at the board, two officers at each other's
    throats, a rival under his own roof. Never his own secret: the "you" page
    tells that (_spotlight_self_facts) and this page does not repeat it. A
    lover bond is an AFFAIR
    the moment either party is married (bond_rules.lover_is_open), and the
    fact line says so, so the page cannot show the board knowing it.

    THE OPENING HOOK (`opening`, db/opening_hook.py, read off the county blob):
    the matter line already names its two souls, so no hook line is given a
    second time to either of them -- except that an EXPOSED pair is told here
    once, as lovers the whole hall knows of, because the rule for the page's
    model ("an affair kept close is known to the lord and that one soul alone")
    would otherwise read the matter's "known to the whole hall" as a slip. That
    fact is gated on the graph: no IS_LOVER between them, no line.

    Returns [{"fact": line for the model, "plain": template sentence}], most
    pressing first, at most two: a page of five tensions is a list, not a
    hook."""
    try:
        from db import bond_rules as _br
    except Exception:
        _br = None
    cast_names = set()
    _cast = {}
    for _c in (opening or {}).get("cast", []) or []:
        _r = _one("MATCH (c:Character {id: $id}) RETURN c.name", {"id": _c["id"]})
        if _r and _r[0]:
            cast_names.add(_r[0])
            _cast[_c["role"]] = (_c["id"], _r[0])

    def _bound(table, a, b):
        try:
            return bool(_rows(
                f"MATCH (a:Character {{id: $a}})-[:{table}]-(b:Character {{id: $b}}) "
                "RETURN a.id LIMIT 1", {"a": a, "b": b}))
        except Exception:
            return False  # a world without that lazy table has no such bond

    board = [(r["id"], r["name"], str(r.get("relation") or "councillor").lower())
             for r in (council_rows or [])[:5] if r.get("id") and r.get("name")]
    found = []
    # A WIFE, A CONCUBINE OR A BETROTHED WHO SITS ON HIS COUNCIL (nepotism
    # seats a spouse at her husband's board, and it happens) is his lover by
    # MARRIAGE, not by affair: the kin loop below already skips them, and
    # lover_is_open is False the moment either party is married, which would
    # have made this page call his own wife "an affair kept between the two of
    # you ... names it a sin". A spouse who is his RIVAL is still a hook.
    household = {cid for rel in ("Spouse", "Concubine", "Betrothed")
                 for cid, _n in ((fam or {}).get(rel) or [])}
    for cid, name, role in board:
        if name in cast_names:
            continue        # the matter line already names them (opening hook)
        if _bound("IS_LOVER", cid, pid) and cid not in household:
            if _br is not None and _br.lover_is_open(_conn, cid, pid):
                fact = (f"{name}, your {role}, who will sit at the board, is also "
                        "your lover, and the household knows it.")
            else:
                fact = (f"{name}, your {role}, who will sit at the board, is also "
                        "your lover: an affair kept between the two of you, and "
                        "nobody else at the board knows it"
                        + (f"; {faith} names it a sin." if affair_is_sin and faith
                           else "."))
            found.append((0, name, fact, f"{name}, your {role}, is also your lover."))
        elif _bound("IS_RIVAL", cid, pid):
            found.append((1, name,
                          f"{name}, your {role}, who will sit at the board, is your "
                          "rival: there is open enmity between you.",
                          f"{name}, your {role}, is your rival."))
        else:
            # No bond, but an officer who despises his lord is a tension the
            # lord can read in any face at that table — the regard is his to know.
            try:
                _op = int((_relations(cid, pid) or {}).get("opinion", 0) or 0)
            except Exception:
                _op = 0
            if _op <= -50:
                found.append((4, name,
                              f"{name}, your {role}, who will sit at the board, "
                              "despises you.",
                              f"{name}, your {role}, despises you."))
    for i, (a, an, ar) in enumerate(board):
        for b, bn, br in board[i + 1:]:
            if cast_names & {an, bn}:
                continue    # the matter line already names them (opening hook)
            if _bound("IS_RIVAL", a, b):
                found.append((2, an,
                              f"{an}, your {ar}, and {bn}, your {br}, both at the "
                              "board, are rivals of each other.",
                              f"{an} and {bn} sit at your board as rivals."))
    on_board = {c for c, _n, _r in board}
    _kin_word = {"Parent": ("father", "mother"), "Child": ("son", "daughter"),
                 "Sibling": ("brother", "sister"), "Spouse": ("husband", "wife")}
    for relation, members in (fam or {}).items():
        for cid, name in members:
            if (not name or cid in on_board or cid in dead
                    or name in cast_names or _is_infant(_intro_age(cid))):
                continue
            _w = _kin_word.get(relation)
            rel = ((_w[1] if _intro_pronoun(cid) == "her" else _w[0]) if _w
                   else relation.lower())
            if _bound("IS_RIVAL", cid, pid):
                found.append((3, name,
                              f"{name}, your {rel}, is your rival: there is open "
                              "enmity between you, under your own roof.",
                              f"{name}, your {rel}, is your rival."))
            elif (relation in ("Parent", "Child", "Sibling")
                    and _bound("IS_LOVER", cid, pid)):
                # BLOOD KIN WHO IS HIS LOVER. Her own kin page already says so
                # (_spotlight_llm_facts: "your lover as well as your kin"), so
                # this narrates nothing the chronicle keeps back — and it is the
                # scandal the house sleeps on. A wife's or a concubine's lover
                # edge is her marriage, not a hook, so only blood counts here.
                found.append((3, name,
                              f"{name}, your {rel}, is also your lover, under your "
                              "own roof, and nobody else knows it"
                              + (f"; {faith} names it a grave sin." if affair_is_sin
                                 and faith else "."),
                              f"{name}, your {rel}, is also your lover."))
    if (opening or {}).get("kind") == "exposed" and "a" in _cast and "b" in _cast:
        # THE EXPOSED PAIR, told once, first, and only if the graph holds the
        # affair (IS_LOVER between them). "Known to the whole hall" is the
        # opening hook's own word -- this page must not read it as a leak.
        def _desc(cid, name):
            role = next((r for c, _n, r in board if c == cid), None)
            if role is None:
                for _rel, _mem in (fam or {}).items():
                    if any(m[0] == cid for m in _mem):
                        _w = _kin_word.get(_rel)
                        role = ((_w[1] if _intro_pronoun(cid) == "her" else _w[0])
                                if _w else _rel.lower())
                        break
            return f"{name}, your {role}," if role else name
        (_xa, _xan), (_xb, _xbn) = _cast["a"], _cast["b"]
        if _bound("IS_LOVER", _xa, _xb):
            from db import opening_hook as _oh_ch
            _ph = _oh_ch.trait_phrase(opening.get("trait"))
            found.append((-1, _xan,
                          f"{_desc(_xa, _xan)} and {_desc(_xb, _xbn)} are lovers, and "
                          f"their {_ph} is known to the whole hall: it is not kept "
                          "close, and it is the matter now before the council.",
                          f"{_xan} and {_xbn} are lovers, and the hall knows it."))
    elif opening and opening.get("kind") in (
            "father_bastard", "steward_skim", "border_raid", "wreck_or_cargo",
            "sanctuary", "liege_or_charter", "opening_works") or (
            opening and opening.get("kind") == "exposed" and "b" not in _cast):
        _ofacts = [str(x).strip() for x in (opening.get("facts") or []) if str(x).strip()]
        if _ofacts:
            _okey = str(opening.get("title") or opening.get("kind") or "opening")
            _plain_line = _ofacts[0]
            _fact_line = " ".join(_ofacts[:2])
            found.append((-1, f"__opening__{_okey}", _fact_line, _plain_line))
    found.sort(key=lambda h: h[0])
    out, named = [], set()
    for _p, who, fact, plain in found:
        if who in named:
            continue
        named.add(who)
        out.append({"fact": fact, "plain": plain})
        if len(out) >= 2:
            break
    return out


def _intro_facts():
    """Everything the chronicle may know — all fog-of-war-safe."""
    p = _player()
    pid, pname = p[0], p[1]
    _ensure_officer_names(pid)
    _ensure_liege_house_names(pid)
    fam = _family_of(pid)

    srow = _one(
        "MATCH (c:Character {id: $id}) RETURN c.dob, c.gender, c.visible_traits, "
        "c.dynasty, c.goals, c.physical_traits, coalesce(c.soul, '')",
        {"id": pid})
    try:
        from db import soul as _soul_mod
        _psheet = _soul_mod.load_soul(srow[6] if srow else "")
    except Exception:
        _psheet = {}
    player = {
        "id": pid,
        "name": pname,
        "age": _age_of(srow[0]) if srow and srow[0] else None,
        "gender": (srow[1] if srow else None) or "unknown",
        "traits": (srow[2] if srow else None) or [],
        "dynasty": (srow[3] if srow else None) or "",
        "goals": (srow[4] if srow else None) or [],
        # Every secret the lord keeps, not merely the first (db/secret_store.py).
        # (the lord's secrets are Deeds — db/deeds.py — read through the one door)
        "secret": _secrets.joined(_secrets.read(_conn, pid)),
        "looks": (srow[5] if srow else None) or [],
        "likes": _psheet.get("likes") or [],
        "dislikes": _psheet.get("dislikes") or [],
        "arms_line": _arms_prompt_line(pid),
    }

    hud = player_hud()
    player["faith"] = hud.get("religion")
    titles = hud.get("titles") or []
    station = None
    for t in titles:
        tier = t.get("tier")
        if tier == "King":
            station = "King"
            break
        if tier == "Duke":
            station = "Duke"
        elif tier == "Count" and station is None:
            station = "Count"
    if station and str(player.get("gender") or "").lower() == "female":
        station = {"King": "Queen", "Duke": "Duchess", "Count": "Countess"}.get(station, station)
    player["station"] = station

    realms = player_realms().get("realms", [])

    def _first(rel, tier):
        for r in realms:
            if r.get("relation") == rel and r.get("tier") == tier:
                return r
        return None

    mine_county = _first("mine", "Count")
    mine_duke = _first("mine", "Duke")
    mine_king = _first("mine", "King")
    # The duchy/kingdom the seat SITS WITHIN (from containment) — a Count doesn't
    # hold them, but the realm still belongs to them.
    _chain = _capital_chain(pid)
    _within_duchy = next((_bare_place(l["name"]) for l in _chain if l["type"] == "Duchy"), None)
    _within_kingdom = next((_bare_place(l["name"]) for l in _chain if l["type"] == "Kingdom"), None)
    realm = {
        "county": _bare_place(mine_county["name"]) if mine_county else None,
        "duchy": _bare_place(mine_duke["name"]) if mine_duke else _within_duchy,
        "kingdom": _bare_place(mine_king["name"]) if mine_king else _within_kingdom,
        "liege": hud.get("liege"),
        "neighbours": [
            _bare_place(r["name"]) for r in realms if r.get("relation") == "neighbour"
        ][:6],
    }
    # The map's ids for the Realm slide (wg-tweaks T1): the overworld frames the
    # lord's county and the neighbours the slide names. LocationNode ids — the
    # county capitals, which is what the map's polygons are keyed by — drawn
    # from the SAME rows, in the same order and under the same [:6] cap as the
    # names above. Kept OUT of `realm` so the dossier text is untouched.
    realm_map = {
        "county_id": ((mine_county or {}).get("capital") or {}).get("id"),
        "neighbour_ids": [
            (r.get("capital") or {}).get("id")
            for r in realms if r.get("relation") == "neighbour"
        ][:6],
    }

    home = None
    if mine_county and mine_county.get("capital"):
        cap = mine_county["capital"]
        home = {"county_id": cap.get("id"), "x": cap.get("x"), "y": cap.get("y"),
                "name": cap.get("name")}

    # Lovers (IS_LOVER). Kin-lovers are the juiciest, most unusual flavour —
    # frame them by the faith's stance on affairs, not on a rule that isn't there.
    lover_rows = _rows(
        "MATCH (p:Character {id: $id})-[:IS_LOVER]-(o:Character) RETURN DISTINCT o.id, o.name",
        {"id": pid})
    lover_ids = {lr[0] for lr in lover_rows}
    affair_is_sin, _faith_id = _intro_affair_sin(pid)
    player["affair_is_sin"] = affair_is_sin

    rel_of = {}
    for relation, members in fam.items():
        for cid, _n in members:
            rel_of.setdefault(cid, relation)

    # The living household only, as _intro_spotlights reads it: a custom
    # family's unticked parent is generated DEAD, and the house slide was
    # having him "gather about you" with an opinion of you (2026-09-29).
    _dead = set()
    try:
        _dead = {r[0] for r in _rows(
            "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = true "
            "RETURN c.id")}
    except Exception:
        pass
    house = []
    for relation, members in fam.items():
        for cid, name in members:
            if not name or cid in _dead:
                continue
            tw_names, tw_is_player = (_twin_of(pid, cid)
                                      if relation in ("Sibling", "Child") else ([], False))
            _lit = _litter_phrase(tw_names, tw_is_player)
            house.append({
                "name": name, "relation": relation, "age": _intro_age(cid),
                "regard": _intro_regard(cid, pid,
                                        blood_kin=relation in ("Parent", "Child", "Sibling")),
                "lover": cid in lover_ids,
                "twin_with": (None if _lit else
                              "you" if tw_is_player else
                              (tw_names[0] if tw_names else None)),
                # a birth of three or more: ('triplets', 'you and Hilda')
                "litter_with": _lit,
            })
    house = house[:8]

    # notable_lovers is GONE with the whispers slide, its only reader. A
    # forbidden bond is still real in the graph and still shows in the
    # dossier; the chronicle simply no longer announces it on page fifteen.

    # Land — wealth from the county title's coffers (persisted, so it works on
    # any world); the "issue" comes from county flavour seeded at generation.
    land = {"wealth": None, "issue": None, "hook": None}
    seat_tid, county_node = primary_seat(_conn, pid)
    trow = _one(
        "MATCH (t:TitleNode {id: $id}) RETURN t.gold",
        {"id": seat_tid}) if seat_tid else None
    land["wealth"] = _intro_wealth_word(trow[0]) if trow and trow[0] is not None else None
    if not county_node:
        county_node = ((mine_county or {}).get("capital") or {}).get("id")
    if county_node:
        brow = _one("MATCH (l:LocationNode {id: $id}) RETURN l.blob", {"id": county_node})
        if brow and brow[0]:
            try:
                _cblob = json.loads(brow[0]) or {}
                # An OPENING HOOK (db/opening_hook.py) rides beside the line:
                # its kind, the two souls it names and, for a scandal, the trait.
                # None for the everyday county trouble. BOTH go through the
                # opening hook's own "still true?" helpers, the one truth every
                # reader of the county line shares: an expired or broken hook
                # gives the county's own line and no hook (this page is written
                # at world start, when it is always valid).
                from db import opening_hook as _oh_land
                land["issue"] = _oh_land.live_issue(_conn, _cblob) or None
                land["hook"] = _oh_land.live_hook(_conn, _cblob)
                if land["hook"] is None:
                    # crime-flow W1: Day 1 carries no crime (a hidden hook is dark
                    # until the chancellor's Day-3 walk-up); the page's matter is
                    # the steward's proposal to build (db/opening_works.py)
                    try:
                        from db import opening_works as _ow_land
                        from db.world_start import START_DATE as _sd_land
                        # the LIVE day (Neon [13]): ensure's own Day-1 guard stands, so a
                        # Day-50 save is never handed a Day-1 proposal
                        _gd_land = _oh_land._game_day(_conn)
                        _ow_land.ensure(_conn, pid, (_gd_land or _sd_land).toordinal())
                        _ow_rec = _ow_land.live(_conn, pid)
                        if _ow_rec:
                            _ow_cid, _ow_nm = _ow_land.steward(_conn, pid)
                            land["hook"] = {
                                "kind": "opening_works", "trait": None,
                                "cast": ([{"id": _ow_cid, "role": "steward"}] if _ow_cid else []),
                                "title": "The steward's proposal",
                                "facts": _ow_land.facts(_conn, pid, _ow_rec)}
                            if land["hook"]["facts"]:
                                land["issue"] = land["hook"]["facts"][0]   # the sitting's matter
                    except Exception as exc:
                        print(f"[intro] opening works skipped: {exc}")
                # ensure may have just stamped the blob: read it again (Neon [13])
                _brow2 = _one("MATCH (l:LocationNode {id: $id}) RETURN l.blob", {"id": county_node})
                land["hook_facts"] = _oh_land.hook_prompt_facts(
                    _conn, (_brow2[0] if _brow2 and _brow2[0] else _cblob))
            except (TypeError, ValueError):
                pass
    # THE COUNTY'S RECORD (Past as Deeds 4h): the realm-scale deeds the lord
    # KNOWS — the hungry year, the great fire, a seat passing, a tourney —
    # oldest first, a few lines. The realm page used to have only the county
    # trouble to talk about; the trouble now belongs to the charge page.
    try:
        from db import deed_record as _drec
        _realm_kinds = ["calamity", "investiture", "succession", "tournament",
                        "battle_fought", "title_transfer", "alliance_formed",
                        "alliance_broken", "declared_war"]
        _kn = [r[0] for r in _rows(
            "MATCH (p:Character {id: $p})-[:KNOWS_DEED]->(d:Deed) "
            "WHERE d.kind IN $k RETURN DISTINCT d.id", {"p": pid, "k": _realm_kinds})]
        land["past"] = _drec.lines(_conn, pid, _kn, limit=4)
    except Exception as _e:
        print(f"[intro] county record skipped: {_e}")
        land["past"] = []

    council_rows = player_circle("council").get("rows", []) or []
    council = []
    for r in council_rows[:5]:
        if r.get("name"):
            council.append({"name": r["name"], "role": r.get("relation") or "councillor",
                            "regard": _intro_regard(r["id"], pid),
                            "pronoun": _intro_pronoun(r["id"])})
    court = []
    for r in (player_circle("court").get("rows", []) or [])[:5]:
        if r.get("name"):
            court.append({"name": r["name"], "regard": _intro_regard(r["id"], pid)})

    world_row = _one("MATCH (g:GameState) RETURN g.world_name, g.current_date")

    # THE SITTING — for the CHARGE slide, which is the chronicle's hand-off
    # into the game and until now the one slide that used no fact at all
    # ("the hall awaits its lord", said to every lord in every world).
    #
    # Deliberately no sixth slide key. _INTRO_SLIDES is fixed at five and
    # _build_intro_slides only freezes the payload when the model produced ALL
    # of them, so a sixth key is a world that may never freeze its own opening
    # chronicle. The council rides a slide that already exists, and the trouble
    # it will debate is the same County.blob['issue'] the realm slide names and
    # council_session.ensure_matter mints its standing beat from — one truth,
    # spoken by two mouths that cannot drift apart.
    sitting = None
    try:
        # PRECEDENCE, not roster order. council_session.chair_of walks
        # Chancellor → Steward → Marshal → Spymaster and takes the first that
        # answers; picking "the first councillor who happens to hold any of
        # those four offices" instead put the Spymaster in the chair on the
        # opening page while the Chancellor actually gavelled the meeting.
        from db.council_session import CHAIR_ORDER
        by_role = {}
        for c in council:
            by_role.setdefault(str(c.get("role") or ""), c)
        chair = next((by_role[r] for r in CHAIR_ORDER if r in by_role), None)
        # The keep's interior may not be materialized when the chronicle is
        # written (it is generated in the warm-but-idle window right after the
        # forge), so the name is a bonus and the fallback is the answer.
        hall = None
        for _cap in _capital_rows(pid):
            hall = _one("MATCH (cap:LocationNode {id: $cid}) "
                        "MATCH (cap)-[:CONTAINS*1..4]->(r:LocationNode) "
                        "WHERE r.type = 'Room' AND r.name =~ '.*[Cc]ouncil.*' "
                        "RETURN r.name ORDER BY r.id LIMIT 1", {"cid": _cap[0]})
            if hall:
                break
        # WHEN IT SITS — read, never assumed. The chronicle said "this
        # morning" in two places and the opening sitting is no longer in the
        # morning: a world is born at 14:00 and council_session._seat_the_hour
        # moves a sitting whose nine o'clock has already gone. The lord was
        # being told to attend a meeting that had already happened. Ask the
        # calendar for the real hour; only fall back to a bare phrase if the
        # keep has no sitting on the books at all.
        _when = None
        _room_from_ev = None
        try:
            from db import council_session as _cs_i
            from db import drama_engine as _de_i
            from db import post_engine as _pe_i
            _fort_i = _pe_i.place_of_char(_conn, pid)
            if _fort_i:
                _up = _cs_i.upcoming(_conn, _fort_i, _de_i.now_abs(_conn),
                                     within_min=1440)
                if _up:
                    _when = _cs_i.clock_words(_up["abs_minute"])
                    _room_from_ev = _up.get("room_name")
        except Exception as _cwx:
            print(f"[intro] council hour unread: {_cwx}")
        _room = (_room_from_ev or (hall[0] if hall else None)
                 or "council hall")
        # Every mouth says "in the {room}", and a keep's room is often named
        # "The Council Hall": the page read "in the The Council Hall".
        if _room.lower().startswith("the "):
            _room = _room[4:]
        sitting = {
            "room": _room,
            "when": _when,
            "chair": (chair or {}).get("name"),
            "chair_role": (chair or {}).get("role"),
            "matter": land.get("issue"),
            "names": [c["name"] for c in council[:4]],
        }
    except Exception as exc:
        print(f"[intro] council sitting skipped: {exc}")

    hooks = []
    try:
        hooks = _intro_charge_hooks(pid, council_rows, fam, player.get("faith"),
                                    affair_is_sin, dead=_dead,
                                    opening=land.get("hook"))
    except Exception as exc:
        print(f"[intro] charge hooks skipped: {exc}")

    return {
        "world_name": (world_row[0] if world_row else None) or "the realm",
        "year": world_row[1].year if (world_row and world_row[1]) else 1066,
        "player": player, "realm": realm, "realm_map": realm_map, "house": house,
        "council": council, "court": court, "home": home,
        "land": land, "sitting": sitting, "hooks": hooks,
        "faith": _intro_faith(pid),
        "spotlights": _intro_spotlights(pid, council_rows, fam, lover_ids, affair_is_sin, player["faith"]),
    }


def _house_label(dynasty):
    """Clean house name for prompt lines (OI-2599: strips leading 'of ' / 'House ')."""
    d = str(dynasty or "").strip()
    if not d:
        return ""
    low = d.lower()
    for pref in ("the house of ", "house of ", "house ", "of "):
        if low.startswith(pref):
            return d[len(pref):].strip()
    return d


def _arms_prompt_line(cid, conn=None, max_len=118):
    """Compact plain-words Arms:/Livery: clause (<= 120 chars with '- '), read-only."""
    c = conn if conn is not None else _conn
    if c is None or not cid:
        return ""
    try:
        from db import heraldry as _H, outfit_store as _os
        lctx = _os.livery_context_of(c, cid)
        if not lctx or not lctx.get("arms"):
            return ""
        pw = (_H.plain_words(lctx["arms"]) or "").strip()
        if not pw:
            return ""
        is_house = lctx.get("kind") == "house"
        prefix = "Arms: " if is_house else "Livery: "
        hl = "" if is_house else _house_label(lctx.get("house"))
        line = f"{prefix}{pw} ({hl})." if hl else f"{prefix}{pw}."
        if len(line) > max_len and hl:
            line = f"{prefix}{pw}."
        if len(line) > max_len:
            line = line[: max_len - 1].rsplit(" ", 1)[0].rstrip(",;:") + "."
        return line
    except Exception as exc:
        print(f"[heraldry] prompt arms skipped for {cid}: {exc}")
        return ""


def _intro_fact_block(f):
    p, r = f["player"], f["realm"]
    lines = [f"WORLD: {f['world_name']}, in the year {f['year']}."]
    lines.append(f"YOU: {p['name']}.")
    if p["station"] and r["county"]:
        lines.append(f"- Station: {p['station']} of {r['county']}.")
    if p["age"] is not None:
        lines.append(f"- Age {p['age']}, {p['gender']}.")
    hl = _house_label(p.get("dynasty"))
    if hl:
        lines.append(f"- House: {hl}.")
    arms_line = p.get("arms_line")
    if arms_line is None and p.get("id") and _conn is not None:
        arms_line = _arms_prompt_line(p["id"])
    if arms_line:
        lines.append(f"- {arms_line}")
    if p["traits"]:
        lines.append(f"- Nature (traits): {', '.join(p['traits'])}.")
    looks = _looks_words(p.get("looks"), (p.get("gender") or "").lower().startswith("f"))
    if looks:
        lines.append(f"- In the flesh: {', '.join(looks)}.")
    if p.get("likes"):
        lines.append("- Small things that please you: " + "; ".join(p["likes"]) + ".")
    if p.get("dislikes"):
        lines.append("- Small things that vex you: " + "; ".join(p["dislikes"]) + ".")
    fd = f.get("faith") or {}
    if fd:
        lines.append(f"FAITH: {fd['name']}.")
        if fd.get("flavor"):
            lines.append(f"- Its gods/theology: {fd['flavor']}.")
        if fd.get("directive"):
            lines.append(f"- What it demands of you: {fd['directive']}")
        if fd.get("tenets"):
            lines.append("- Its tenets and rules: " + "; ".join(fd["tenets"]) + ".")
        if fd.get("festivals"):
            lines.append("- Its feasts: " + ", ".join(fd["festivals"]) + ".")
        if fd.get("clergy"):
            lines.append(f"- Your household cleric: {fd['clergy']}.")
    elif p["faith"]:
        lines.append(f"- Faith: {p['faith']}.")
    if p["goals"]:
        lines.append(f"- Ambitions, known to you alone: {', '.join(p['goals'])}.")
    # NO SECRET HERE, ON PURPOSE. This dossier feeds the one-call chronicle that
    # writes the realm and charge pages too, and a dossier whose first rule is
    # "use ONLY these facts" hands the chronicler everything in it. The lord's
    # own secret is told on the "you" page by ITS lane (_spotlight_self_facts,
    # 2026-09-29) and nowhere else — which is exactly why it stays out of here.
    seat_bits = []
    if r["duchy"]:
        seat_bits.append(f"the duchy of {r['duchy']}")
    if r["kingdom"]:
        seat_bits.append(f"the kingdom of {r['kingdom']}")
    if r["county"]:
        lines.append("REALM: your seat is the county of " + r["county"]
                     + ((", within " + ", ".join(seat_bits)) if seat_bits else "") + ".")
    liege = r["liege"] or {}
    if liege.get("name"):
        lines.append(f"- Your liege: {liege['name']}"
                     + (f" ({liege.get('realm')})" if liege.get("realm") else "") + ".")
    elif liege.get("realm"):
        lines.append(f"- Your liege realm: {liege['realm']}.")
    if r["neighbours"]:
        lines.append(f"- Neighbouring counties: {', '.join(r['neighbours'])}.")
    land = f.get("land") or {}
    if land.get("wealth"):
        lines.append(f"- The county is {land['wealth']}.")
    # THE TROUBLE BELONGS TO THE CHARGE PAGE (user, bug inbox 10-18; Past as
    # Deeds R20). Realm and Charge both stated it; the charge page has its own
    # call (_charge_facts) that carries it, so this shared dossier does not.
    for ln in land.get("past") or []:
        lines.append(f"- In the county's record: {ln}")
    sit = f.get("sitting") or {}
    if sit.get("room"):
        # For the CHARGE slide. This is not colour: the game genuinely opens
        # on this meeting — the page walks in and offers to lead the lord to
        # this room, and the matter below is the beat the chair opens on.
        bit = (f"THE COUNCIL SITS {(sit.get('when') or 'today').upper()}, "
               f"in the {sit['room']}, and waits on you")
        if sit.get("chair"):
            bit += (f"; {sit['chair']}"
                    + (f", your {str(sit['chair_role']).lower()}"
                       if sit.get("chair_role") else "")
                    + " takes the chair")
        lines.append(bit + ".")
        if sit.get("names"):
            lines.append("- Who will be at the board: "
                         + ", ".join(sit["names"]) + ".")
        # (the matter itself is told by the charge page's own call — R20)
    if f["house"]:
        lines.append("HOUSE (your kin):")
        for k in f["house"]:
            bit = f"- {k['name']} — your {k['relation'].lower()}"
            if k["age"] is not None:
                bit += f", aged {k['age']}"
            if k.get("twin_with"):
                bit += (" — YOUR TWIN, born the same day as you"
                        if k["twin_with"] == "you"
                        else f" — a twin, born the same day as {k['twin_with']}")
            elif k.get("litter_with"):
                bit += (f" — one of {k['litter_with'][0]}, born the same day as "
                        f"{k['litter_with'][1]}")
            if k.get("lover"):
                bit += " (also your lover)"
            if k["regard"]:
                bit += f"; {k['regard']}"
            lines.append(bit + ".")
    if f["council"]:
        lines.append("COUNCIL (your officers):")
        for c in f["council"]:
            bit = f"- {c['name']}, your {c['role'].lower()}"
            if c["regard"]:
                bit += f"; {c['regard']}"
            lines.append(bit + ".")
    if f["court"]:
        lines.append("COURT (others at your seat):")
        for c in f["court"]:
            bit = f"- {c['name']}"
            if c["regard"]:
                bit += f"; {c['regard']}"
            lines.append(bit + ".")
    # NO "RELATIONSHIPS OF NOTE" EITHER. The lover clauses existed to open the
    # whispers slide. With that slide gone they would only spill a forbidden
    # affair onto whichever page the chronicler liked best. The player learns
    # of a lover through the dossier, masked by what he actually knows.
    return "\n".join(lines)


def _intro_template_body(key, f):
    """A grounded, deterministic slide — the fallback when the LLM is absent or
    misbehaves. Invents nothing; drawn straight from the facts."""
    p, r = f["player"], f["realm"]
    if key == "realm":
        s = f"Your seat lies in the county of {r['county']}" if r["county"] else "Your lands lie before you"
        if r["duchy"]:
            s += f", within the duchy of {r['duchy']}"
        if r["kingdom"]:
            s += f", under the kingdom of {r['kingdom']}"
        s += "."
        land = f.get("land") or {}
        w = land.get("wealth")
        if w:
            s += f" It is a county {w}." if w.startswith("of ") else f" It is a {w} county."
        liege = r["liege"] or {}
        if liege.get("name"):
            s += f" You answer to {liege['name']}."
        if r["neighbours"]:
            s += f" Your borders touch {', '.join(r['neighbours'][:3])}."
        return s
    if key == "you":
        s = f"You are {p['name']}."
        if p["age"] is not None:
            s += f" You are {p['age']} years of age."
        if p["traits"]:
            s += f" Men call you {', '.join(t.lower() for t in p['traits'][:3])}."
        return s
    if key == "house":
        if not f["house"]:
            return "Your house is thin, and the weight of its name falls to you alone."

        def _kin(k):
            base = f"{k['name']}, your {k['relation'].lower()}"
            if k.get("lover"):
                base += " and, in secret, your lover"
            if k["regard"]:
                base += f", who {k['regard']}"
            return base
        s = "Your kin gather about you: " + "; ".join(_kin(k) for k in f["house"][:5]) + "."
        return s
    if key == "faith":
        fd = f.get("faith") or {}
        # The bespoke page, hand-written per religion — see db/faith_slide.py.
        # This slide is never the model's: its whole content is the catalog
        # entry, which we already hold in full and in better detail than the
        # model ever returned it.
        try:
            from db import faith_slide as _fs
            canned = _fs.body_for(fd.get("id"))
            if canned:
                return canned
        except Exception as ex:
            print(f"[intro] canned faith page unavailable: {ex}")
        if not fd:
            s = f"You keep the faith of {p['faith']}." if p["faith"] else "You keep the faith of your fathers."
            return s + f" The year is {f['year']}, and it is no gentle age to rule in."
        head = f"You keep the faith of {fd['name']}"
        if fd.get("flavor"):
            head += f" — {fd['flavor']}"
        parts = [head + "."]
        if fd.get("directive"):
            parts.append(fd["directive"])
        if fd.get("tenets"):
            parts.append("Its ways: " + "; ".join(fd["tenets"][:4]) + ".")
        if fd.get("festivals"):
            parts.append("You keep the feasts of " + ", ".join(fd["festivals"]) + ".")
        return " ".join(parts)
    if key == "court":
        def _off(c):
            base = f"{c['name']}, your {c['role'].lower()}" if c.get("role") else c["name"]
            return f"{base}, who {c['regard']}" if c["regard"] else base
        parts = []
        if f["council"]:
            parts.append("your council — " + ", ".join(_off(c) for c in f["council"][:3]))
        if f["court"]:
            parts.append("your court — " + ", ".join(_off(c) for c in f["court"][:3]))
        if not parts:
            return "Your hall stands thinly peopled; you will fill it in your own time."
        return "About you stand " + "; and ".join(parts) + "."
    if key == "charge":
        # THE HAND-OFF. This slide is the last thing read before the world
        # appears, and it used to be the only one in the chronicle that drew on
        # no fact at all — the same two sentences for every lord in every world.
        # It now names the meeting the game actually opens on, which is what a
        # charge IS: not "the realm is yours" but "they are waiting for you,
        # this morning, about this".
        sit = f.get("sitting") or {}
        if sit.get("room"):
            # "this morning" was a guess, and on a world born at 14:00 it was
            # a wrong one. `when` is read off the calendar.
            _w = sit.get("when") or "today"
            s = (f"The realm is yours now, to hold or to squander. Your "
                 f"council sits {_w} in the {sit['room']}")
            if sit.get("chair"):
                s += f", {sit['chair']} in the chair"
            s += "."
            if sit.get("matter"):
                s += f" The matter before them is {sit['matter']}."
            for h in f.get("hooks") or []:
                s += " " + h["plain"]
            return s + " They are waiting on your word."
        return "The realm is yours now, to hold or to squander. Your people are waiting, and the hall awaits its lord."
    return ""


_TELL_IT_STRAIGHT = (
    "TELL IT STRAIGHT. Every sentence carries something a person standing there could see, "
    "hear or count: a hand, an object, a room, a sum, a word actually said. Where a comparison "
    "offers itself, put the thing itself in its place. Name what the dossier gives you in the "
    "word the people of that house would use for it, and let that word stand.\n\n"
)


def _charge_facts(f):
    """The charge page's own dossier: the sitting, the board, the matter, and
    the HOOKS (_intro_charge_hooks). Only this lane is given the hooks -- the
    one-call chronicle writes every other page from a dossier that must not
    carry a lover at the board onto the "you" page."""
    sit = f.get("sitting") or {}
    if not sit.get("room"):
        return None
    p = f.get("player") or {}
    lines = []
    if p.get("name"):
        lines.append(f"THE LORD (the reader, 'you'): {p['name']}.")
    bit = (f"THE COUNCIL SITS {(sit.get('when') or 'today').upper()}, "
           f"in the {sit['room']}, and waits on you")
    if sit.get("chair"):
        bit += (f"; {sit['chair']}"
                + (f", your {str(sit['chair_role']).lower()}"
                   if sit.get("chair_role") else "")
                + " takes the chair")
    lines.append(bit + ".")
    if f.get("council"):
        # Name, office and sex only. Handed each officer's regard, the model
        # walked the table reciting all five, and the hook drowned in them
        # (each officer's own council page already says it). The sex is here
        # because the names are Old English and the model guessed: a
        # Beorhtgifu came out "he".
        lines.append("AT THE BOARD:")
        _sex = {"her": "a woman", "him": "a man"}
        for c in f["council"]:
            row = f"- {c['name']}, your {c['role'].lower()}"
            if _sex.get(c.get("pronoun")):
                row += f" ({_sex[c['pronoun']]})"
            lines.append(row + ".")
    if sit.get("matter"):
        lines.append(f"THE MATTER BEFORE THEM, the county's own trouble: {sit['matter']}.")
    _hfacts = [str(x).strip() for x in ((f.get("land") or {}).get("hook_facts") or [])
               if str(x).strip()]
    if _hfacts:
        lines.append("VERIFIED FACTS OF THIS MATTER (known to the lord and council):")
        for _hf in _hfacts[:4]:
            lines.append(f"- {_hf}")
    if f.get("hooks"):
        lines.append("Further facts of the house, each known to the lord:")
        for h in f["hooks"]:
            lines.append(f"- {h['fact']}")
    return "\n".join(lines)


# The chronicle's last page (the charge), system message. Slots: {year} and
# {tell_it_straight} (the module's _TELL_IT_STRAIGHT block, which carries its own
# trailing blank line).
INTRO_CHARGE_SYS = (
    "You write the last page of a chronicle that presents a new lord to their "
    "inheritance, in the voice of the year {year}: the page that walks "
    "the lord into the game. Write in the SECOND PERSON ('you', 'your'), in the concrete "
    "speech of the age.\n\n"
    "{tell_it_straight}"
    "THE PAGE: the lord is walking now to a sitting of their council. Name the room, who "
    "takes the chair, who waits at the board and the matter before them; name the hour "
    "only if the facts give one. Then set down plainly every further fact of the house "
    "the facts list after the board, in the word that fits it, beside the person it "
    "belongs to and where that person sits. That is the hook of the page: give it the weight of the page, never a "
    "closing aside, and let the page end on it.\n\n"
    "IRON RULES:\n"
    "1. Use ONLY the facts given. Invent NOTHING: no names, schemes, plots, deeds, "
    "glances, words spoken, histories or feelings that are not given.\n"
    "2. Never state how the lord feels about anyone. You may state how others regard the "
    "lord, but only where the facts say so.\n"
    "3. An affair kept close is known to the lord and to that one soul alone: nobody else "
    "in the room may be shown to know it or to react to it.\n"
    "4. 2-3 sentences. No heading, no lists, prose only.")

# The chronicle's opening pages (all slides in one call), system message.
# Slots: {year}, {tell_it_straight}, {slide_list} (the slide keys with their hints).
# "a literate and austere voice ... grounded and plain, no purple excess" once stood
# before the style block: austere and literate are decorum cues to a safety-tuned
# model, and "no purple excess" is a ban that names the thing it bans. This lane
# gets the style governor and NOT the frankness licence: the dossier deliberately
# withholds the lord's secrets and lovers, so a licence with no facts under it
# invites the model to invent the scandal it was told it may write (57803b0).
# The slide body is 2-3 sentences (rule 6): the slide scrolls and the typewriter
# normalises to ~90 ticks whatever the length, so a longer body costs nothing.
INTRO_SLIDES_SYS = (
    "You write the opening pages that present a new lord to their inheritance, in the voice "
    "of the year {year}. Write in the SECOND PERSON ('you', 'your'), in the concrete "
    "speech of the age.\n\n"
    "{tell_it_straight}"
    "IRON RULES:\n"
    "1. Use ONLY the facts in the DOSSIER below. Invent NOTHING — no names, no kin, no battles, "
    "no events, no places, no titles, and no feelings that are not given.\n"
    "2. If a fact is not in the dossier, do not mention it. Omit rather than guess.\n"
    "3. Never state how the lord feels about anyone. You may state how others regard the lord, "
    "but only where the dossier says so.\n"
    "4. Your Ambitions are known to you alone; you may allude to them, and "
    "never tie any other named soul to them.\n"
    "5. The FAITH facts are given so you can frame what the lord's faith makes "
    "of a thing. They are NOT a slide: another hand writes the faith page. Do "
    "not summarise the faith, its gods, its feasts or its rules for their own "
    "sake.\n"
    "6. Each slide body is 2-3 sentences. Do not repeat the heading inside the "
    "body.\n\n"
    "Return STRICT JSON and nothing else: "
    '{"slides":[{"key":"...","heading":"...","body":"..."}]}. '
    "Produce EXACTLY these slides, in this order: {slide_list}.")

# The user message of the opening-pages call. Slot: {dossier} (the fact block).
INTRO_SLIDES_USER = (
    "DOSSIER — every fact you may use:\n{dossier}\n\n"
    "SLIDE GUIDANCE:\n"
    "- realm: the land you hold and where it sits, its wealth, what the county's record holds, your liege, your neighbours.\n"
    "- you: who you are — name, age, station, house — and a portrait of your nature drawn "
    "from the traits: how such a man or woman carries themselves, what the hall sees of "
    "them. Weave the traits into the portrait; do not recite them as a list.\n"
    "- charge: a short close, and the ONE slide that looks forward. Name "
    "THE COUNCIL SITTING THIS MORNING plainly — the room, who takes the "
    "chair, and the matter before it — because the lord walks into that "
    "meeting the moment these pages end. Close on their waiting, not on "
    "abstractions about duty.")


def _generate_charge_body(f):
    """The charge page in its own call, with the hooks only it may see.
    None when the model is down or answers with nothing -- the chronicle's own
    charge (or the template) stands."""
    if _ai_client is None or os.environ.get("SOVEREIGN_NO_LLM") == "1":
        return None
    facts = _charge_facts(f)
    if not facts:
        return None
    # PROMPT TEXT (orchestrator-owned; see AGENTS.md). No example lines: the
    # model parrots them. The hook is given the WEIGHT of the page because a
    # hook placed last and marked optional is the first thing a cautious model
    # drops -- that is how this page went flat.
    from prompt_fill import fill
    system = fill(INTRO_CHARGE_SYS, year=f.get('year') or 1066,
                  tell_it_straight=_TELL_IT_STRAIGHT)
    try:
        # THIS LANE SITS IN WORLD-GEN'S CRITICAL PATH (pregenerate_intro), so a
        # stalled llama must cost it one short wait, not the SDK's default two
        # retries on top of a 45 s timeout (~135 s, and _build_intro_slides can
        # run twice). The real client is an openai.OpenAI, which has
        # with_options; a test double without it is called as it always was.
        _cl = _ai_client
        _wo = getattr(_cl, "with_options", None)
        if callable(_wo):
            _cl = _wo(max_retries=0, timeout=30.0)
        resp = _cl.chat.completions.create(
            model="default",
            messages=[{"role": "system", "content": system},
                      {"role": "user", "content": "FACTS:\n" + facts}],
            # The spotlight lane's budget, for the spotlight lane's reason: a
            # cap is not a target, and a reasoning completion needs the room.
            temperature=0.7, timeout=30.0, max_tokens=900,
            extra_body={"thinking_budget_tokens": 0})
        from llm_util import prose_or_none
        raw = prose_or_none(resp.choices[0].message, "intro[charge]")
        return (raw.strip().strip('"').strip() or None) if raw else None
    except Exception as e:
        print(f"[intro] charge prose failed: {e}")
        return None


def _intro_prompt(f):
    slide_list = ", ".join(f"{k} ({h})" for k, h in _LLM_SLIDES)
    from prompt_fill import fill
    system = fill(INTRO_SLIDES_SYS, year=f['year'],
                  tell_it_straight=_TELL_IT_STRAIGHT, slide_list=slide_list)
    user = fill(INTRO_SLIDES_USER, dossier=_intro_fact_block(f))
    return system, user


def _intro_parse_json(raw):
    if not raw:
        return None
    i, j = raw.find("{"), raw.rfind("}")
    if i < 0 or j <= i:
        return None
    try:
        return json.loads(raw[i:j + 1])
    except (TypeError, ValueError):
        return None


def _generate_intro(f):
    """One LLM call for the whole chronicle. Returns {key: body} for the slides
    it produced, or None if the model is unavailable / unparseable."""
    try:
        system, user = _intro_prompt(f)
        resp = _ai_client.chat.completions.create(
            model="default",
            messages=[{"role": "system", "content": system},
                      {"role": "user", "content": user}],
            response_format={"type": "json_object"},
            # ~8 slides of chronicle: 1500 could truncate the JSON (the same
            # failure that bins enrichment batches) — give it room to close.
            temperature=0.7, timeout=90.0, max_tokens=2600,
            extra_body={"thinking_budget_tokens": 0},
        )
        msg = resp.choices[0].message
        # THE FALLBACK IS LEGITIMATE *HERE* AND NOWHERE IN A PROSE LANE. This is
        # JSON: _intro_parse_json below is the gate, so a leaked thinking trace
        # fails to parse and the chronicle falls back whole. Salvaging a JSON
        # block out of the reasoning channel is free. Do NOT copy this line into
        # a lane whose output is printed as prose — see llm_util.prose_or_none
        # for what that cost on 2026-09-07.
        raw = (msg.content or "").strip() or (getattr(msg, "reasoning_content", "") or "")
        data = _intro_parse_json(raw)
        if not data or not isinstance(data.get("slides"), list):
            return None
        out = {}
        for s in data["slides"]:
            k = (s or {}).get("key")
            b = (s or {}).get("body")
            if k and isinstance(b, str) and b.strip():
                out[k] = b.strip()
        return out or None
    except Exception as e:
        print(f"[intro] generation failed, using template: {e}")
        return None


def _build_intro_slides(f):
    llm = None
    if _ai_client is not None and os.environ.get("SOVEREIGN_NO_LLM") != "1":
        llm = _generate_intro(f)
        # The charge page is rewritten in its own lane, which alone is handed
        # the hooks. The chronicle's own charge is the fallback, so a failed
        # second call costs nothing but the hook. ONLY FOR A COMPLETE
        # CHRONICLE (the very test that decides `generated` below): a partial
        # one is discarded and retried, and this lane sits in world-gen's
        # critical path, so a second model call spent on a page that will be
        # thrown away is time the whole forge waits for.
        if llm and all(k in llm for k, _ in _LLM_SLIDES):
            _charge = _generate_charge_body(f)
            if _charge:
                llm["charge"] = _charge
    spots = f.get("spotlights") or []

    def _spot_slide(sp):
        return {"key": f"spotlight:{sp['id']}", "heading": sp["heading"], "body": sp["body"],
                "char_id": sp["id"], "kin": sp.get("kin", False), "group": sp.get("group")}

    slides = []
    for key, heading in _INTRO_SLIDES:
        # A canned slide is authoritative — if the model answered for it anyway
        # (it was never asked to), that answer is discarded, not preferred.
        body = (_intro_template_body(key, f) if key in _CANNED_SLIDES
                else (llm or {}).get(key) or _intro_template_body(key, f))
        slide = {"key": key, "heading": heading, "body": body}
        # The "You" slide carries your own dossier + family tree (no 3D dip).
        if key == "you" and f["player"].get("id"):
            slide.update({"char_id": f["player"]["id"], "self": True, "kin": True})
        # The Faith slide wears its faith's sigil in place of a portrait.
        if key == "faith" and (f.get("faith") or {}).get("symbol"):
            slide["faith_symbol"] = f["faith"]["symbol"]
        # The Realm slide frames its counties on the map: the lord's own and
        # the neighbours the text was written from (wg-tweaks T1). A frozen
        # payload from before this carries neither, and the map stays as it was.
        if key == "realm":
            rm = f.get("realm_map") or {}
            if rm.get("county_id"):
                slide["county_id"] = rm["county_id"]
                slide["neighbour_ids"] = [i for i in (rm.get("neighbour_ids") or []) if i]
        slides.append(slide)
        # The character tour after the lord's own page: kin first, then
        # bonds, then officers — grouped so the camera dips into the world just
        # once. (Keyed on "you" rather than "faith" since Faith took the opening
        # slot; the tour still follows both framing pages.)
        if key == "you":
            slides.extend(_spot_slide(sp) for sp in spots if sp.get("group") == "kin")
            slides.extend(_spot_slide(sp) for sp in spots if sp.get("group") == "bond")
            slides.extend(_spot_slide(sp) for sp in spots if sp.get("group") == "council")
    # "Generated" means the whole chronicle THE MODEL WAS ASKED FOR: a reply that
    # dropped one key (commonly "you") left that slide the canned template, and
    # freezing such a payload branded the world with it forever. A partial pass
    # counts as a failure — the next open retries, and the "self" spotlight lane
    # upgrades the "You" page besides. _LLM_SLIDES, not _INTRO_SLIDES: the faith
    # page is hand-authored and never comes back from the model, so gating on it
    # would mark EVERY chronicle a failure and freeze none of them, ever.
    return slides, bool(llm) and all(k in llm for k, _ in _LLM_SLIDES)


def _load_intro():
    try:
        row = _one("MATCH (g:GameState) RETURN g.intro_payload")
    except Exception:
        return None
    if not row or not row[0]:
        return None
    try:
        return json.loads(row[0])
    except (TypeError, ValueError):
        return None


def _save_intro(payload):
    try:
        _conn.execute("MATCH (g:GameState) SET g.intro_payload = $p",
                      {"p": json.dumps(payload)})
    except Exception as e:
        print(f"[intro] could not persist chronicle: {e}")


# THE INTRO MEMORY PASS IS RETIRED (the clean cut, 2026-09-03).
# _start_intro_memory_pass and _wait_intro_memories (a 90-second synchronous
# barrier on the spotlight endpoints) are gone with it: the pass existed only to
# batch the lord's memories and the edge memories before the chronicle froze,
# and neither is written any more. Nothing in the intro reads a soul's OWN
# memories, so there is nothing left to wait for.


def _prestaff_intro(payload):
    """Staff, in the background, the keep of every soul the chronicle will
    spotlight — in slide order, so the first dip's keep goes first — and the
    lord's own (world_api.prestaff). The reader is on the parchment for a
    while; by the time a spotlight opens its keep, its household is there.
    Queued and returned at once; never raises."""
    try:
        import world_api
        cids = [s.get("char_id") for s in (payload or {}).get("slides") or []
                if isinstance(s, dict) and s.get("char_id") and not s.get("self")]
        pid = ((payload or {}).get("player") or {}).get("id")
        if pid:
            cids.append(pid)
        if cids:
            world_api.prestaff("soul", list(dict.fromkeys(cids)), reason="intro spotlight")
    except Exception as exc:
        print(f"[intro] keep prestaff not queued: {exc}")


_opening_kicked = False


def _start_opening():
    """The January accounts struck behind the intro (PLAN_I, db/lord_day.start_opening): the
    slides send no pulse and the clock does not move, so the first click never waits on it.
    Cheap once struck; never raises."""
    try:
        from db import lord_day
        if _conn is not None:
            return lord_day.start_opening(_conn, "intro")
    except Exception as exc:
        print(f"[intro] opening day not started (the first pulse starts it): {exc}")
    return "busy"


def _opening_status():
    """Read-only status of the opening strike for closing-wait polls: never re-queues an
    aborted _OPENING_ITEM if _dp_worker dropped it before finance_engine.daily_pass."""
    if _conn is None:
        return "busy"
    try:
        from db import finance_engine, lord_day
        import tick_engine
        if int(finance_engine._load_state(_conn).get("day") or 0) != 0:
            return "running" if lord_day._STRIKE_LOCK.locked() else "done"
        if lord_day._STRIKE_LOCK.locked():
            return "running"
        with tick_engine._dp_cv:
            queued = any(item[0] == tick_engine._OPENING_ITEM for item in tick_engine._dp_queue)
        return "running" if queued else "busy"
    except Exception:
        return "busy"


@router.post("/api/player/intro/slides-loaded")
def player_intro_slides_loaded():
    """The slideshow has its slides in hand (every dossier, room peek and building it will
    show, or its time limit ran out, or the reader skipped): the January accounts are struck in
    the background NOW, while the reader reads, without fighting the slides for the database.
    Idempotent and cheap once struck."""
    global _opening_kicked
    st = _start_opening()
    if _conn is not None:
        _opening_kicked = True
    return {"ok": True, "status": st}


@router.get("/api/player/intro/opening")
def player_intro_opening():
    """Where the opening day's strike stands, for the slideshow's closing wait: "done",
    "running" / "started" (the client waits), or "busy" (a Span, a failed strike: the client
    stops waiting; the first pulse is the fallback). Starts it once if nothing has yet, then
    polls read-only so a worker abort never re-queues in a loop."""
    global _opening_kicked
    if not _opening_kicked:
        st = _start_opening()
        if _conn is not None:
            _opening_kicked = True
        try:
            from db import lord_day
            if st == "done" and lord_day._STRIKE_LOCK.locked():
                st = "running"     # the cursor has moved but the letter hold / restamp are still running
        except Exception:
            pass
        return {"status": st}
    return {"status": _opening_status()}


@router.get("/api/player/intro")
def player_intro(refresh: bool = False):
    """The new-game chronicle. Generated once (in the idle window after a world
    is forged), frozen on GameState, and served instantly thereafter.
    (The opening day is NOT started here any more: the intro's own loading - every slide's
    dossier, room and building, the lord's keep - fought it for the database and both crawled
    (bug 20261125-180309: room peeks 28-58 s, the strike 68 s). The slideshow posts
    /api/player/intro/slides-loaded once its slides are loaded; the first pulse remains the fallback.)"""
    global _opening_kicked
    _opening_kicked = False
    if not refresh:
        cached = _load_intro()
        if cached:
            _prestaff_intro(cached)
            start_spotlight_writer(cached)
            return cached
    try:
        facts = _intro_facts()
    except Exception as e:
        print(f"[intro] facts unavailable: {e}")
        raise HTTPException(status_code=503, detail="intro unavailable")
    slides, generated = _build_intro_slides(facts)
    pl = facts.get("player") or {}
    payload = {"slides": slides, "home": facts.get("home"),
               "world_name": facts["world_name"], "generated": generated,
               # The lord's own id/name, so every narrative slide can hang the
               # player's portrait on the left without a second round-trip.
               "player": {"id": pl.get("id"), "name": pl.get("name")}}
    # Freeze ONLY a real, LLM-written chronicle. A template-only pass means the
    # model was unreachable when this fetch landed (commonly llama evicted by the
    # world-gen portrait batch — the GPU contract). Persisting it would brand the
    # world with the fallback FOREVER (every "you" slide reading like a form:
    # "You are X. You are N years of age. Men call you a, b, c."). Leave it
    # unsaved so the next open retries, once llama is back. If the LLM is switched
    # off entirely (_ai_client is None), _build_intro_slides never calls it, so
    # this just re-serves the cheap template — no wasted call.
    if generated:
        _save_intro(payload)
        start_spotlight_writer(payload)
    _prestaff_intro(payload)
    return payload


def pregenerate_intro(conn, ai_client):
    """Write and freeze the chronicle DURING world-gen, while llama is still warm
    from enrichment. The lazy /api/player/intro path generates on first fetch —
    but that fetch lands right after the portrait batch has KILLED llama for the
    image model (population_engine's painters run last and stop the dialogue
    model), so it is DOWN and the chronicle silently falls back to the template. That
    is why every soul gets rich enrichment but the lord's own intro comes out
    canned: enrichment runs before the painters, this ran after. Generating here,
    before the swap, is the fix.

    Runs in the gen child, which never called configure(), so it wires the
    module globals to the child's conn + llama client for the call and restores
    them after. Best-effort — any failure leaves the lazy path (and its template
    fallback) exactly as it was.
    """
    global _conn, _ai_client
    prev_conn, prev_client = _conn, _ai_client
    _conn, _ai_client = conn, ai_client
    try:
        try:
            conn.execute("ALTER TABLE GameState ADD intro_payload STRING DEFAULT ''")
        except Exception:
            pass  # column exists
        try:
            from db.edge_memory_engine import ensure_memory_node_narrative_column
            ensure_memory_node_narrative_column(conn)
        except Exception as _mem_exc:
            print(f"[intro] gen-time narrative column doctor skipped: {_mem_exc}")
        # The gen CHILD never boots the full schema: WIDOW_OF (a lazy REL table)
        # and is_dead (a lazy ALTER) are created by death_engine.ensure_schema at
        # BOOT — and _intro_facts walks both. Without this doctor the whole
        # chronicle died on 'Table WIDOW_OF does not exist' and the intro stayed
        # the template forever (verified in a live gen.log) — the very bug this
        # function exists to fix.
        try:
            from db import death_engine as _death
            _death.ensure_schema(conn)
        except Exception as _schema_exc:
            print(f"[intro] gen-time schema doctor skipped: {_schema_exc}")
        # EventNode.fort_id/state/abs_minute are boot-lazy too (drama_engine's
        # _EVENT_ALTERS). Without them council_session.upcoming threw "Cannot
        # find property fort_id for e." and the Charge page lost the sitting's
        # hour ("council hour unread" in every gen.log).
        try:
            from db import drama_engine as _drama
            _drama.ensure_schema(conn)
        except Exception as _drama_exc:
            print(f"[intro] gen-time drama schema doctor skipped: {_drama_exc}")
        # GameState.poses is another BOOT-lazy column (pose_store.ensure_column,
        # run from configure()) that the gen child lacks — and player_hud now
        # reads the pose, so _intro_facts dies without it ("Cannot find property
        # poses for g" killed oldcastleholt's whole pre-generation).
        try:
            from db.pose_store import ensure_column as _poses_col
            _poses_col(conn)
        except Exception as _pose_exc:
            print(f"[intro] gen-time poses doctor skipped: {_pose_exc}")
        # GameState.door_state (The Stage M2) is the same class of BOOT-lazy
        # column — any gen-time read that touches it dies on a fresh child
        # without this line (the oldcastleholt lesson, applied forward).
        try:
            from db.door_state import ensure_column as _door_col
            _door_col(conn)
        except Exception as _door_exc:
            print(f"[intro] gen-time door-state doctor skipped: {_door_exc}")
        try:
            from db.pose_book import ensure_column as _book_col
            _book_col(conn)
        except Exception as _book_exc:
            print(f"[intro] gen-time pose-book doctor skipped: {_book_exc}")
        # SLEEPS_AT is the fourth of the same family and the one that was
        # missed: its ONLY DDL lives in sleep_assign.ensure_schema, run from
        # world_api.configure at BOOT, so the gen child has no such table.
        # Three reads walked into it every single generation — both circle
        # panels (bulk_reads.build_circle_ctx) and post_engine.place_of_char —
        # and printed the Binder exception three times. All three fall back
        # correctly and the finished world was never harmed, but the noise hid
        # the shape of a real bug: a gen-time read of a boot-lazy table that
        # silently takes the slower path. Create it here and all three land.
        try:
            from db.sleep_assign import ensure_schema as _sleep_schema
            _sleep_schema(conn)
        except Exception as _sleep_exc:
            print(f"[intro] gen-time sleep doctor skipped: {_sleep_exc}")
        # The lord's own soul sheet, written while llama is warm — the "you"
        # slide (and the self spotlight) can then speak of the small likes and
        # dislikes the dossier will show. Best-effort like everything here.
        _ensure_soul_quiet(_player()[0])
        # THE PAGE'S SHEET, NOW, WHILE LLAMA IS WARM AND NOBODY IS WAITING.
        #
        # The first thing that happens in a new game is the page walking up to
        # introduce himself — and valet_engine.intro_pass calls
        # _ensure_page_enriched SYNCHRONOUSLY on that path, because a
        # placeholder cannot hold a parley. So the greeting was paying for a
        # cold on-demand enrichment at the exact moment the player finished
        # the slides and was watching an empty room: "the page coming to greet
        # the player takes a good 15 seconds to act."
        #
        # Nothing about that call needs to happen THEN. It happens here
        # instead, in the same warm window that writes the chronicle, so by
        # the time the slideshow ends his sheet is already on disk and
        # intro_pass finds nothing to do.
        try:
            from db.household_generator import page_of as _page_of_warm
            from db import valet_engine as _ve_warm
            _pg_warm = _page_of_warm(_conn, _player()[0])
            if _pg_warm and _ve_warm._ensure_page_enriched(_conn, _pg_warm):
                print("[intro] the lord's page is enriched at gen time — his "
                      "hello will not wait on the model")
        except Exception as _pgx:
            print(f"[intro] gen-time page enrichment skipped: {_pgx}")
        facts = _intro_facts()
        slides, generated = _build_intro_slides(facts)
        if (not generated and _ai_client is not None
                and os.environ.get("SOVEREIGN_NO_LLM") != "1"):
            # One more roll while llama is still warm: a single dropped slide
            # key would otherwise push the whole chronicle to the first-open
            # retry — which lands exactly when the painters hold the GPU.
            print("[intro] gen-time chronicle incomplete — one retry while llama is warm")
            slides, generated = _build_intro_slides(facts)
        if not generated:
            print("[intro] gen-time chronicle came back as template — not freezing (llama unhappy?)")
            return False
        pl = facts.get("player") or {}
        payload = {"slides": slides, "home": facts.get("home"),
                   "world_name": facts["world_name"], "generated": True,
                   "player": {"id": pl.get("id"), "name": pl.get("name")}}
        # THE LORD'S OWN PAGE, written here too — and ONLY that one (user,
        # 2026-10-18: "I don't want all the slides written on world gen, but I
        # just don't want to see the canned line on the player's intro slide").
        # Left to the session writer, the "You" slide opened on the chronicle's
        # stand-in and swapped to this prose whenever llama got round to it, so
        # a reader who skipped the faith page quickly read the stand-in. Frozen
        # under the writer's own key, _seed_spotlight_cache serves it at once.
        # No retries: this sits in world-gen's critical path (see the charge lane).
        if pl.get("id"):
            try:
                _wo = getattr(_ai_client, "with_options", None)
                if callable(_wo):
                    _ai_client = _wo(max_retries=0)
                _self_facts = _spotlight_self_facts(pl["id"])
                _self_body = _generate_spotlight_body(_self_facts, "self") if _self_facts else None
                if _self_body:
                    payload["spotlight_bodies"] = {f"{pl['id']}|self": _self_body}
                    # And as the slide's own body, so it is right before the
                    # client's first spotlight poll has even answered.
                    for _s in slides:
                        if _s.get("key") == "you":
                            _s["body"] = _self_body
                    print("[intro] the lord's own page written at gen time")
                else:
                    print("[intro] gen-time self page came back empty — the session writer will try")
            except Exception as _selfx:
                print(f"[intro] gen-time self page skipped: {_selfx}")
        _save_intro(payload)
        print(f"[intro] chronicle pre-generated at gen time — {len(slides)} slides, llama warm")
        return True
    finally:
        _conn, _ai_client = prev_conn, prev_client


# Per-character spotlight narration, generated lazily by the LLM AS THE PLAYER
# READS (the dialogue/idle pipes are idle just after world-gen). Cached per
# character for the session; the client keeps the grounded template until this
# richer prose arrives.
_spotlight_cache = {}


def _looks_words(traits, fem):
    """Dealt looks/build traits as plain prose words for a prompt."""
    label = {"Beautiful/Handsome": "beautiful" if fem else "handsome"}
    return [label.get(t, t.lower()) for t in (traits or [])]


def _intro_looks(cid):
    """What the eye sees of a soul — the enriched appearance prose and the dealt
    looks/build traits. The dossier prints both beside the chronicle, so the
    chronicler should write from the same face the reader is looking at."""
    r = _one("MATCH (c:Character {id: $id}) RETURN c.physical_description, "
             "c.physical_traits, c.gender", {"id": cid})
    if not r:
        return []
    out = []
    desc = (r[0] or "").strip()
    if desc:
        out.append(f"Their appearance: {desc}")
    fem = ((r[2] or "").lower().startswith("f"))
    phys = _looks_words(r[1], fem)
    if phys:
        out.append("In the flesh they are " + ", ".join(phys) + ".")
    return out


def _soul_row_of(cid):
    """A character row shaped for soul.ensure_soul — the same fields the parley
    enrich path (main.py) hands it, read fresh from the graph."""
    r = _one("MATCH (c:Character {id: $id}) RETURN c.id, c.name, c.dob, c.gender, "
             "c.is_noble, c.visible_traits, c.hidden_traits, c.values, c.outlook, "
             "c.personality_description, c.goals, coalesce(c.soul, ''), "
             "c.roles", {"id": cid})
    if not r:
        return None
    roles = [x for x in (r[12] or []) if x and x != "Player"]
    return {
        "id": r[0], "name": r[1], "dob": r[2], "age": _age_of(r[2]) if r[2] else None,
        "gender": r[3], "is_noble": bool(r[4]),
        "visible_traits": r[5] or [], "hidden_traits": r[6] or [],
        "values": r[7] or [], "outlook": r[8],
        "personality_description": r[9],
        # Deeds (db/deeds.py), through the one door
        "secret": _secrets.read(_conn, cid),
        "goals": list(r[10] or []), "soul": r[11],
        # The station, never the container role — [0] is "Resident".
        "role_desc": _masked_presence.station_role(roles, None, conn=_conn, cid=cid),
    }


def _ensure_soul_quiet(cid):
    """Write this soul's sheet now if it is missing (likes, dislikes, the
    wound...), so the chronicle can know what the dossier will later show.
    Best-effort and silent: no model, no sheet, no harm."""
    if _ai_client is None or os.environ.get("SOVEREIGN_NO_LLM") == "1":
        return
    try:
        from db import soul as _soul_mod
        row = _soul_row_of(cid)
        if row:
            _soul_mod.ensure_soul(_conn, _ai_client, row)
    except Exception as e:
        print(f"[intro] soul sheet skipped for {cid}: {e}")


# The chronicle's word for a babe in arms, written by _spotlight_llm_facts and
# read back by _generate_spotlight_body to choose which chronicler writes the
# page. One constant so the two can never drift apart.
_BABE_FACT = "They are a babe in arms:"


def _spotlight_llm_facts(cid, pid, aspect="kin"):
    """Grounded, fog-safe fact lines for ONE character's spotlight.

    aspect: "kin" or "council". Since 2026-10-22 a kin-officer holds ONE
    (kin) slide; the council aspect is reached only past the kin cap. "kin" draws the blood portrait;
    "council" draws the OFFICER, told not to re-tread what the kin slide
    already said."""
    fam = _family_of(pid)
    relation = None
    for rel, members in fam.items():
        if any(m[0] == cid for m in members):
            relation = rel
    nr = _one("MATCH (c:Character {id: $id}) RETURN c.name, c.roles", {"id": cid})
    if not nr:
        return None
    name = nr[0] or "them"
    roles = nr[1] or []
    role = next((r for r in roles if r in COUNCIL_ROLES), None)
    blood = relation in ("Parent", "Child", "Sibling")
    babe = _is_infant(_intro_age(cid))

    lover_ids = {r[0] for r in _rows(
        "MATCH (p:Character {id: $id})-[:IS_LOVER]-(o:Character) RETURN o.id", {"id": pid})}
    affair_is_sin, _fid = _intro_affair_sin(pid)
    fr = _one("MATCH (c:Character {id: $id})-[:FOLLOWS_RELIGION]->(r:ReligionNode) RETURN r.name",
              {"id": pid})
    faith = (fr[0] if fr else None) or "your faith"

    lines = [f"NAME: {name}."]
    if aspect == "council" and role:
        # The officer's portrait. When they are also kin, the kin slide has
        # already drawn the blood — this one is about the seat they hold.
        lines.append(f"They serve you as your {role.lower()}.")
        if relation:
            lines.append(f"They are also your {relation.lower()} — but the lord has ALREADY "
                         "read a full portrait of them as kin earlier in this chronicle.")
            lines.append(f"WRITE THIS PORTRAIT ABOUT THE OFFICE: how they fill the seat of "
                         f"{role.lower()} — their fitness for the work, how their nature shows "
                         "in the duty, the counsel or service the lord can expect. Give their "
                         "kinship a passing nod at most; do not re-tread blood, childhood or "
                         "shared memories.")
    elif aspect == "bond":
        if role:
            lines.append(f"They serve you as your {role.lower()}.")
        age = _intro_age(cid)
        if age is not None:
            lines.append(f"They are {age} years old.")
    else:
        if relation:
            lines.append(f"They are your {relation.lower()}.")
            age = _intro_age(cid)
            if age is not None:
                lines.append(f"They are {age} years old.")
            tw_names, tw_is_player = _twin_of(pid, cid)
            if tw_names or tw_is_player:
                _lit = _litter_phrase(tw_names, tw_is_player)
                if _lit:
                    lines.append(f"They are one of {_lit[0]}, born the same day "
                                 f"as {_lit[1]}.")
                else:
                    # "the two of you came into the world together" read as
                    # "born of your own womb" (blackmere, 2026-10-19): name the
                    # mother so the bearer is never the lord.
                    lines.append("They are your TWIN — your mother bore the two of "
                                 "you on the same day."
                                 if tw_is_player else
                                 f"They are a twin, born the same day as {tw_names[0]}.")
            if role:
                lines.append(f"They also serve you as your {role.lower()}.")
        elif role:
            lines.append(f"They serve you as your {role.lower()}.")
    # Said PLAINLY, and said before anything else about them. Handed a thin
    # page and no reason for it, the chronicler fills the gap with a temper the
    # child does not have — it gave a one-year-old a rival and the patience of
    # a saint to deal with (2026-09-04). The lanes below are all gated on this
    # same flag; this line is what tells the writer WHY they came up empty.
    if babe:
        lines.append(_BABE_FACT + " no nature, no bonds, no opinion of "
                     "anyone, and no deeds.")
    # A babe's nature is not withheld, it does not exist — and a world forged
    # before the infant epic still has traits written on its one-year-olds.
    # Reciting them here would contradict the line just above in the same
    # breath, which is a worse brief than either fact alone.
    traits = [] if babe else _intro_traits(cid)
    if traits:
        lines.append("Their nature: " + ", ".join(t.lower() for t in traits) + ".")
    lines.extend(_intro_looks(cid))
    if not babe:
        arms_line = _arms_prompt_line(cid)
        if arms_line:
            lines.append(arms_line)
    # What the lord KNOWS of this soul beyond sight — faith, trade, and the
    # dossier's inner rows (likes, dislikes, goals, the wound...), through the
    # dossier's OWN familiarity gate, so the chronicle never knows more than
    # the reader's dossier will show. Close kin are born knowing the small
    # likes and dislikes; everything deeper must have been earned. The soul
    # sheet is written lazily, so materialize it first — the model is warm
    # and idle in the intro window, and the cost is paid once per soul.
    if not babe:
        _ensure_soul_quiet(cid)
    try:
        from db import familiarity as _fam_mod
        known = _fam_mod.learned_facts(_conn, pid, cid)
    except Exception:
        known = set()
    if "faith" in known:
        cf = _one("MATCH (c:Character {id: $id})-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
                  "RETURN r.name", {"id": cid})
        if cf and cf[0]:
            lines.append(f"They keep the faith of {cf[0]}.")
    if "trade" in known and not role:
        tr = _one("MATCH (c:Character {id: $id}) RETURN c.roles", {"id": cid})
        trade = next((x for x in (tr[0] if tr else None) or []
                      if x and x != "Player"), None)
        if trade:
            lines.append(f"Their trade: {str(trade).lower()}.")
    if not babe:
        try:
            for srow in _soul_rows(pid, cid, lambda k: k in known):
                lines.append(f"{srow['label']}: {srow['text']}.")
        except Exception as e:
            print(f"[intro] soul rows skipped for {cid}: {e}")
    # Who else they are bound to, and WHO those people are. A bare name is
    # nothing to a lord who has not met them, and the chronicler is forbidden
    # to invent names — so the bonds arrive already glossed, and the glossed
    # names are then listed as the only outside people this portrait may name.
    # Stated as facts; never as a sample sentence (the model parrots those).
    bonded = []
    for label, names in _intro_bonds(cid, pid, fam=fam):
        lines.append(f"They are {label} {', '.join(names)}.")
        bonded.extend(names)
    if bonded:
        lines.append("OTHER PEOPLE YOU MAY NAME (nobody else): "
                     + "; ".join(bonded) + ".")
    regard = _intro_regard(cid, pid, blood_kin=blood if aspect != "bond" else False)
    if regard:
        lines.append(f"Toward you, {_intro_subject_pronoun(cid)} {regard}.")
    is_rival = False
    try:
        is_rival = _one("MATCH (a:Character {id: $a})-[:IS_RIVAL]-(b:Character {id: $b}) RETURN a",
                        {"a": cid, "b": pid}) is not None
    except Exception as e:
        print(f"[intro] rival check failed: {e}")
    is_friend = False
    try:
        is_friend = _one("MATCH (a:Character {id: $a})-[:IS_FRIEND]-(b:Character {id: $b}) RETURN a",
                         {"a": cid, "b": pid}) is not None
    except Exception as e:
        print(f"[intro] friend check failed: {e}")
    if cid in lover_ids:
        if blood and aspect != "bond":
            lines.append("They are your lover as well as your kin — "
                         + (f"a grave sin under {faith}." if affair_is_sin
                            else f"{faith} does not forbid it, though it turns heads."))
        else:
            lines.append("They are your lover, a bond kept close.")
    elif is_rival:
        lines.append("They are your rival.")
    elif is_friend:
        lines.append("They are your friend.")
    return "\n".join(lines)


def _spotlight_self_facts(pid):
    """The lord's OWN slide — the chronicle's "you" page. Everything here is the
    player's to know about themselves: body, nature, station, faith, the small
    likes and dislikes of their own soul, and the SECRET they keep. This is the
    ONE page that tells it (user, 2026-09-29: "the player should really know
    their own character's secret"; it had been left off only because the
    Whispers slide, its old home, was cut on 09-03). No other lane is handed it
    — the one-call chronicle's dossier and every kin, officer and charge page
    stay without it, so it cannot surface anywhere but here."""
    p = _one("MATCH (c:Character {id: $id}) RETURN c.name, c.dob, c.gender, "
             "c.visible_traits, c.dynasty, c.goals, c.physical_description, "
             "c.physical_traits", {"id": pid})
    if not p:
        return None
    lines = [f"NAME: {p[0]}. This is the LORD THEMSELVES — the reader of this chronicle."]
    age = _age_of(p[1]) if p[1] else None
    if age is not None:
        lines.append(f"You are {age} years old.")
    hl = _house_label(p[4])
    if hl:
        lines.append(f"Your house: {hl}.")
    arms_line = _arms_prompt_line(pid)
    if arms_line:
        lines.append(arms_line)
    # The seat: the highest title held, King over Duke over Count.
    best = None
    for r in _rows("MATCH (c:Character {id: $id})-[:HOLDS_TITLE]->(t:TitleNode) "
                   "RETURN t.name, t.tier", {"id": pid}):
        rank = {"King": 3, "Duke": 2, "Count": 1}.get(r[1], 0)
        if rank and (best is None or rank > best[0]):
            best = (rank, r[1], _bare_place(r[0]))
    if best:
        lines.append(f"Your station: {best[1]} of {best[2]}.")
    fr = _one("MATCH (c:Character {id: $id})-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
              "RETURN r.name", {"id": pid})
    if fr and fr[0]:
        lines.append(f"You keep the faith of {fr[0]}.")
    if p[3]:
        lines.append("Your nature: " + ", ".join(t.lower() for t in p[3]) + ".")
    fem = ((p[2] or "").lower().startswith("f"))
    looks = _looks_words(p[7], fem)
    if looks:
        lines.append("In the flesh you are " + ", ".join(looks) + ".")
    if p[6]:
        lines.append(f"Your appearance: {p[6]}")
    # Your own soul sheet — no gate; you know your own small things.
    _ensure_soul_quiet(pid)
    try:
        from db import soul as _soul_mod
        raw = _one("MATCH (c:Character {id: $id}) RETURN coalesce(c.soul, '')",
                   {"id": pid})
        sheet = _soul_mod.load_soul(raw[0] if raw else "")
    except Exception:
        sheet = {}
    if sheet.get("likes"):
        lines.append("Small things that please you: " + "; ".join(sheet["likes"]) + ".")
    if sheet.get("dislikes"):
        lines.append("Small things that vex you: " + "; ".join(sheet["dislikes"]) + ".")
    if sheet.get("never_would"):
        lines.append(f"A line you would never cross: {sheet['never_would']}.")
    if p[5]:
        lines.append("Your ambitions, known to you alone (allude only, never "
                     "recite): " + ", ".join(p[5]) + ".")
    # THE LORD'S OWN SECRET, as the lord would tell it: written in the first
    # person in the store, so the writer is told to restate it in the second.
    # Every entry, not the first (db/secret_store.py: texts, never a truncation).
    # WHO KNOWS IT (Past as Deeds R19, 2026-10-19). This header used to say
    # "known to you alone" for every secret — so a secret shared with a lover,
    # or one a servant had seen, read as the lord's alone, and the model
    # blended it into "how the hall sees you". Each entry now names exactly
    # who shares it (the partner) and who else has learned it (the deed's
    # outside knowers), as the lord may name them.
    _own_entries = [e for e in (_secrets.read(_conn, pid) or [])
                    if (e.get("text") or "").strip()]
    if _own_entries:
        from db import deeds as _dk
        _nm = _dk.viewer_namer(_conn, pid)
        _nm.prefetch([c for e in _own_entries
                      for c in ([e.get("with")] + list(e.get("known_to") or [])) if c])
        lines.append("YOUR OWN SECRET, kept from the hall (the reader of this page is the "
                     "one who keeps it). Set down as you would tell it, with exactly who "
                     "else knows:")
        for e in _own_entries:
            sharer = e.get("with")
            others = [c for c in (e.get("known_to") or []) if c and c != sharer and c != pid]
            if sharer and others:
                who = (f"known to you and {_nm(sharer)}, and also to "
                       + ", ".join(_nm(c) for c in others))
            elif sharer:
                who = f"known to you and {_nm(sharer)} alone"
            elif others:
                who = "known to you, and also to " + ", ".join(_nm(c) for c in others)
            else:
                who = "known to you alone"
            lines.append(f"- {e['text'].strip()} ({who})")
        # KIN CORRECTION (2026-09-30). The secret text is written by the model
        # from the enrichment profile, which now carries `is_your`; but the
        # slide is the safety net: if the secret's own words name the kinship
        # otherwise, this line is the truth. Only added when the IS_LOVER
        # partner is blood kin per the graph (Parent / Child / Sibling bucket).
        # Non-kin partners carry no line — the secret stands on its own.
        try:
            fam = _family_of(pid)
            _kin_buckets = {"Parent": ("mother", "father"),
                            "Child":  ("daughter", "son"),
                            "Sibling": ("sister", "brother")}
            _found_word = None
            _found_name = None
            # Prefer a persisted id from IS_LOVER — the graph is the
            # authoritative record once the world is committed.
            _lover_rows = _rows(
                "MATCH (p:Character {id: $id})-[:IS_LOVER]-(o:Character) "
                "RETURN DISTINCT o.id, o.name, o.gender", {"id": pid})
            for _lid, _lname, _lgender in _lover_rows:
                for _bucket, (_fem_word, _mas_word) in _kin_buckets.items():
                    if any(_lid == _mid for _mid, _mn in fam.get(_bucket, [])):
                        _is_fem = bool(_lgender and
                                       str(_lgender).upper().startswith("F"))
                        _found_word = _fem_word if _is_fem else _mas_word
                        _found_name = _lname
                        break
                if _found_word:
                    break
            if _found_word and _found_name:
                lines.append(
                    f"Kinship, fixed: {_found_name} is your {_found_word}. "
                    f"If the secret's own words name the kinship otherwise, "
                    f"this line is the truth.")
        except Exception as _kcx:
            print(f"[spotlight] kin correction skipped: {_kcx}")
    return "\n".join(lines)


# The new-lord chronicle's portrait pages (_generate_spotlight_body), system
# messages, one per branch. No example lines: the model parrots them.
#
# The lord's OWN page. Slot: {sentence_range} ("2-4" when the facts carry the
# lord's secret, else "2-3"). The secret rides in the FACTS
# (_spotlight_self_facts), so SPOTLIGHT_SELF_SECRET_CLAUSE is added only when the
# facts carry one: a soul with no secret is given no licence to invent a
# scandal (57803b0).
SPOTLIGHT_SELF_SYS = (
    "You are the chronicler, opening the page that presents a new lord to their own "
    "inheritance — this page is the lord THEMSELVES. Write {sentence_range} "
    "sentences of grounded, "
    "plain medieval-chronicle prose in the SECOND PERSON ('you', 'your'): who you are, "
    "your name, age, station and house woven in naturally; a portrait of your nature "
    "and how the hall sees you — weave the traits and the flesh into the portrait, "
    "never recite them as a list. You may name the small things that please or vex "
    "you as the private texture of the man or woman. Ambitions you may ALLUDE to in a "
    "closing clause, never recite. Work only from the facts given; invent no names, "
    "deeds, kin, places or events. No headings, no lists, prose only.")

# Appended (after one space) to SPOTLIGHT_SELF_SYS when the facts carry the secret. No slots.
SPOTLIGHT_SELF_SECRET_CLAUSE = (
    "YOUR OWN SECRET is among the facts, and this page tells it, after the "
    "portrait: say it plainly in the second person, as the fact it is, naming "
    "the person, the deed and the time exactly as the facts give them, in the "
    "word that house would use for the deed, in two sentences at most. It is "
    "what you carry that the hall does not know. Say nothing about it beyond "
    "what the facts state, and give the lord no other scandal.")

# A babe in arms. The kin chronicler below is told to close on "what dealing with
# them will take" and to read the facts as a shrewd counsellor would. Point it at
# a one-year-old and it obliges: a temper, a rival, and the vigilance of a guard.
# A babe gets its own writer, forbidden the whole vocabulary of character. No slots.
SPOTLIGHT_BABE_SYS = (
    "You are the chronicler, noting a babe in arms in a new lord's house. Write 1-2 "
    "sentences of grounded, plain medieval-chronicle prose in the SECOND PERSON about "
    "this child. A child this young has no nature, no will, no friends, no enemies and "
    "no deeds — write only about their PLACE: whose blood they carry, that they are "
    "small and newly come, and what the house may hope of them in the years ahead. "
    "Never give them a temper, an appetite, a virtue or a fault; never weigh what "
    "dealing with them will take or what counsel they might give; never speak of "
    "anyone's regard for anyone. Work only from the facts given; invent no names, "
    "kin, places or events. No headings, no lists, prose only.")

# Every other soul (kin, bond, officer). No slots. "the way a shrewd old
# counsellor would ... where the comfort or the friction lies" once stood here:
# a counsellor is a politic speaker, and comfort/friction is the diplomatic
# register for a thing better named (it is how "he beat her" becomes "there is
# friction there"). The facts-only rules around it are untouched: this lane still
# gets no frankness licence, only a plainer way of saying what it is given.
SPOTLIGHT_SOUL_SYS = (
    "You are sketching one soul in a new lord's life for them. Write 2-3 "
    "sentences of concrete prose in the SECOND PERSON, in the speech of the age, about "
    "this person. Work only from the facts given, but do not recite them as a list — say "
    "what this person has come to be in the lord's life, how their nature and their regard "
    "for the lord sit together, and name where they stand with him in the word that "
    "actually fits. Every sentence carries something a person standing there could see, "
    "hear or count. You may draw plain inferences from the facts; invent no names, "
    "deeds, kin, or events not listed, and never state how the lord feels toward them. If "
    "they are a lover, say so with the stated faith-stance. The lord reads the shared "
    "memory and their regard printed word for word beside your prose — do NOT quote or "
    "retell the memory; let what it reveals of them colour your judgement instead. Close "
    "with a plain sense of what dealing with them will take. No headings, no lists, prose "
    "only.")


def _generate_spotlight_body(facts, aspect="kin"):
    if _ai_client is None or os.environ.get("SOVEREIGN_NO_LLM") == "1":
        return None
    from prompt_fill import fill
    try:
        if aspect == "self":
            # The secret rides in the FACTS (_spotlight_self_facts), so the
            # clause is added only when the facts carry one: a soul with no
            # secret is given no licence to invent a scandal (57803b0).
            _has_secret = "YOUR OWN SECRET" in facts
            system = fill(SPOTLIGHT_SELF_SYS,
                          sentence_range='2-4' if _has_secret else '2-3')
            if _has_secret:
                system += " " + SPOTLIGHT_SELF_SECRET_CLAUSE
        elif _BABE_FACT in facts:
            system = SPOTLIGHT_BABE_SYS
        else:
            system = SPOTLIGHT_SOUL_SYS
        resp = _ai_client.chat.completions.create(
            model="default",
            messages=[{"role": "system", "content": system},
                      {"role": "user", "content": "FACTS:\n" + facts}],
            # max_tokens 300 -> 900. THE PAGE NEEDS ~120; the headroom is for a
            # model that reasons anyway. At 300 a thinking completion was
            # GUARANTEED to strand `content` empty — the cap landed mid-thought,
            # so the answer never began. A cap is not a target: a model that
            # does not reason still stops at its own stop token and costs the
            # same, so this is free in the ordinary case and the difference
            # between a page and a failure in the bad one.
            temperature=0.7, timeout=45.0, max_tokens=900,
            extra_body={"thinking_budget_tokens": 0})
        # PROSE, never the thinking — see llm_util.prose_or_none. Returning None
        # here leaves the client's grounded template standing, which is the
        # right failure: plainer, and true.
        from llm_util import prose_or_none
        raw = prose_or_none(resp.choices[0].message, f"spotlight[{aspect}]")
        # `or None`, not a bare strip: a model that answers with nothing but a
        # pair of quotation marks strips to "", and an empty body must read as
        # a FAILURE (the grounded template stands) rather than as a page.
        return (raw.strip().strip('"').strip() or None) if raw else None
    except Exception as e:
        print(f"[intro] spotlight prose failed: {e}")
        return None


def _spotlight_aspect_of(slide):
    """Which portrait a chronicle slide wants: the lord's own, a kin, a bond, an officer."""
    if slide.get("self"):
        return "self"
    if slide.get("group") == "bond":
        return "bond"
    heading = slide.get("heading") or ""
    if any(heading.endswith(f" · Your {b}") for b in ("Lover", "Rival", "Friend")):
        return "bond"
    return "kin" if slide.get("kin") else "council"


def _seed_spotlight_cache(intro=None):
    """Load spotlight prose written by an EARLIER SESSION out of the intro payload.

    _spotlight_cache is per-process, so without this every backend restart paid to
    write all twelve narrations again — the same work, at the same bad moment, once
    per session forever. They are frozen alongside the chronicle instead, so the
    cost is paid once per WORLD.
    """
    payload = _load_intro() if intro is None else intro
    from llm_util import looks_like_thinking
    for key, body in ((payload or {}).get("spotlight_bodies") or {}).items():
        if body and looks_like_thinking(body):
            # A page frozen BEFORE the outline guard existed (coldfellmark,
            # 2026-09-08: the sister's page was the model's plan, 3.4k chars of
            # bullets). Leave it out of the cache so it is written again, and
            # the rewrite then replaces it in the store on freeze.
            print(f"[intro] frozen spotlight {key} is an outline, not prose — "
                  f"discarding it so it is rewritten")
            continue
        if body and key not in _spotlight_cache:
            _spotlight_cache[key] = body


def _freeze_spotlight_bodies(bodies):
    """Persist newly-written spotlight prose into the intro payload, so the next
    session seeds it instead of writing it again. Best-effort: losing this costs a
    repeat, never a wrong page."""
    try:
        payload = _load_intro()
        if not payload:
            return
        store = dict(payload.get("spotlight_bodies") or {})
        fresh = {k: v for k, v in bodies.items() if v and store.get(k) != v}
        if not fresh:
            return
        store.update(fresh)
        payload["spotlight_bodies"] = store
        _save_intro(payload)
        print(f"[intro] froze {len(fresh)} spotlight narrations into the chronicle")
    except Exception as e:
        print(f"[intro] could not freeze spotlight prose: {e}")


def _llm_slots(default=2):
    """How many llama slots we may decode into at once. Read off the running
    server module rather than imported — main imports US, so a real import
    would be circular."""
    try:
        m = sys.modules.get("main")
        return max(1, min(4, int(getattr(m, "LLAMA_SLOTS", default))))
    except Exception:
        return default


def _spotlight_body_for(cid, pid, aspect="kin"):
    aspect = aspect if aspect in ("kin", "council", "self", "bond") else "kin"
    key = f"{cid}|{aspect}"
    cached = _spotlight_cache.get(key)
    if cached:  # only a NON-empty body is authoritative
        return cached
    try:
        facts = (_spotlight_self_facts(pid) if aspect == "self"
                 else _spotlight_llm_facts(cid, pid, aspect))
    except Exception as e:
        print(f"[intro] spotlight facts failed for {cid}: {e}")
        facts = None
    body = (_generate_spotlight_body(facts, aspect) if facts else None) or ""
    # NEVER cache an empty body: a cold cache, an LLM timeout or the post-genesis
    # generation burst can all fail transiently, and caching "" would freeze that
    # one failure into a permanent "the chronicler set nothing down of them" for
    # the rest of the session. Leaving it uncached lets the next click retry.
    if body:
        _spotlight_cache[key] = body
    return body


@router.get("/api/player/intro/ready")
def player_intro_ready():
    """The intro memory pass's ledger — the slideshow polls this to know
    whether the chronicler is still writing. {started,total,done,finished}.

    The pass is retired (the clean cut, 2026-09-03), so there is never anything
    to wait for: the ledger answers finished from the first poll. The shape is
    kept because the client polls this endpoint and stops on `finished`."""
    return {"started": True, "total": 0, "done": 0, "finished": True}


# ---------------------------------------------------------------------------
# THE SPOTLIGHT WRITER (2026-10-10). The prose used to be written INSIDE the batch
# request, which only returned when every body was done - 13 on the 8 GB playtest,
# so the first slide waited for the last. Now a background writer works through
# the slides IN SLIDE ORDER and each body is available the moment it lands; the
# endpoints only ever report. It is started as soon as the intro exists (world
# load, see configure) and again by any request, and is idempotent.
#
# Facts are still SERIAL (kuzu, and the soul sheets they write); prose still runs
# PARALLEL across the llama slots. The one change from the old two phases: each
# prose job is submitted the moment ITS facts are ready instead of after every
# soul's facts - the soul-sheet write is an LLM call too, so waiting for all of
# them would have put the first slide behind twelve of them.
# ---------------------------------------------------------------------------
_SPOT_MAX_ATTEMPTS = 2   # the first try plus ONE retry on a later request
_spot_lock = threading.Lock()
_spot_freeze_lock = threading.Lock()
_spot_thread = None
_spot_thread_gen = -1
_spot_gen = 0            # bumped by every configure(): a world switch retires a writer
_spot_inflight = set()   # keys the running writer has yet to settle
_spot_attempts = {}      # key -> tries that came back empty


# The pages the spotlight writer pens. Only the lord's own now (user,
# 2026-10-19: the paragraph atop each soul's page was skipped by most testers,
# and the dossier below it says the same), so no writer time is spent on them.
# The writer's machinery is unchanged; its probes widen this to exercise it.
_SPOTLIGHT_ASPECTS = ("self",)


def _spotlight_wanted(intro):
    """[(key, cid, aspect)] for every soul-bearing slide, IN SLIDE ORDER, each
    key once. Keys are "cid|aspect" (a kin-officer holds one kin slide since
    2026-10-22, but the key keeps the aspect); the lord's own rides under "self"."""
    wanted, seen = [], set()
    for s in (intro or {}).get("slides", []):
        cid = s.get("char_id")
        if not cid:
            continue
        aspect = _spotlight_aspect_of(s)
        if aspect not in _SPOTLIGHT_ASPECTS:
            continue
        key = f"{cid}|{aspect}"
        if key not in seen:
            seen.add(key)
            wanted.append((key, cid, aspect))
    return wanted


def _spotlight_wait_llm():
    """If the model is still booting (a world switch reloads it), wait for it
    rather than burn the attempt on a 503. main.ensure_llm_up is added by a
    sibling change; a main without it just proceeds as before."""
    if os.environ.get("SOVEREIGN_NO_LLM") == "1":
        return
    try:
        import mainref
        m = mainref.live_main()
        fn = getattr(m, "ensure_llm_up", None) if m is not None else None
        if callable(fn):
            fn(60)
    except Exception as e:
        print(f"[intro] spotlight llm wait skipped: {e}")


def _spotlight_settle(key, body, gen):
    """One slide is finished (body, or '' for a failure). Never caches an empty
    body: a transient failure would freeze "the chronicler set nothing down of
    them" in for good - a failure is only COUNTED, so one later request retries."""
    with _spot_lock:
        if gen != _spot_gen:
            return  # the world changed under us; this belongs to nobody now
        _spot_inflight.discard(key)
        if body:
            _spotlight_cache[key] = body
        else:
            _spot_attempts[key] = _spot_attempts.get(key, 0) + 1
    if body:
        with _spot_freeze_lock:
            _freeze_spotlight_bodies({key: body})


def _spotlight_write_one(key, aspect, facts, gen):
    try:
        if gen != _spot_gen:
            return
        _spotlight_wait_llm()
        body = _generate_spotlight_body(facts, aspect) or ""
    except Exception as e:
        print(f"[intro] spotlight prose failed for {key}: {e}")
        body = ""
    _spotlight_settle(key, body, gen)


def _spotlight_writer_run(todo, pid, gen):
    # A registered background job for the WHOLE run: it reads facts from the DB
    # between model waits and freezes finished bodies into it, so the world fold
    # (db/world_fold.py) must not reopen under it. The pool's `with` below joins
    # every worker inside this marker.
    import world_manager
    with world_manager.background_job("spotlight-writer") as _job_ok:
        if not _job_ok:
            with _spot_lock:
                if gen == _spot_gen:
                    _spot_inflight.clear()
            return
        _spotlight_writer_body(todo, pid, gen)


def _spotlight_writer_body(todo, pid, gen):
    from concurrent.futures import ThreadPoolExecutor
    try:
        _spotlight_wait_llm()
        workers = max(1, min(_llm_slots(), len(todo)))
        print(f"[intro] spotlight writer: {len(todo)} to write, {workers} at a time")
        with ThreadPoolExecutor(max_workers=workers) as ex:
            for key, cid, aspect in todo:
                if gen != _spot_gen:
                    break
                # ---- facts (serial, kuzu) - in slide order ----
                try:
                    facts = (_spotlight_self_facts(pid) if aspect == "self"
                             else _spotlight_llm_facts(cid, pid, aspect))
                except Exception as e:
                    print(f"[intro] spotlight facts failed for {cid}: {e}")
                    facts = None
                if not facts:
                    _spotlight_settle(key, "", gen)
                    continue
                # ---- prose (parallel, LLM only) - submitted in slide order ----
                ex.submit(_spotlight_write_one, key, aspect, facts, gen)
    except Exception as e:
        print(f"[intro] spotlight writer died: {e}")
    finally:
        with _spot_lock:
            if gen == _spot_gen:
                _spot_inflight.clear()


def start_spotlight_writer(intro=None):
    """Start the background writer for the intro's missing bodies. One at a time
    per process; starting it twice is a no-op. Returns True when a writer is
    running (new or already), False when there is nothing to write. Never raises."""
    global _spot_thread, _spot_thread_gen
    try:
        intro = _load_intro() if intro is None else intro
        if not intro:
            return False
        _seed_spotlight_cache(intro)
        pid = _player()[0]
        with _spot_lock:
            if (_spot_thread is not None and _spot_thread.is_alive()
                    and _spot_thread_gen == _spot_gen):
                return True
            todo = [w for w in _spotlight_wanted(intro)
                    if not _spotlight_cache.get(w[0])
                    and _spot_attempts.get(w[0], 0) < _SPOT_MAX_ATTEMPTS]
            if not todo:
                return False
            _spot_inflight.clear()
            _spot_inflight.update(k for k, _, _ in todo)
            gen = _spot_gen
            t = threading.Thread(target=_spotlight_writer_run, args=(todo, pid, gen),
                                 daemon=True, name="spotlight-writer")
            _spot_thread, _spot_thread_gen = t, gen
            t.start()
            return True
    except Exception as e:
        print(f"[intro] spotlight writer not started: {e}")
        return False


def spotlight_writer_join(timeout=None):
    """Wait for the running writer to finish (tests, and nothing else)."""
    t = _spot_thread
    if t is not None:
        t.join(timeout)


def _prestaff_new_world_home(gen):
    """(perf 11-22) At load of a BRAND-NEW world, queue the lord's own home keep
    for staffing, so its grounds layout is done by the time the first intro
    slide wants it (it used to start only on GET /api/player/intro: 23-27 s to
    the first slide). ONLY that one keep, and ONLY while the world is unplayed:
    the world's `intro_pending` marker (worlds_api; removed by POST
    /api/worlds/active/intro-seen) still stands. A frozen chronicle is NOT the
    signal - it persists for the life of every save. A rebind (snapshot / span
    reopen) never gets here (configure(rebind=True)). The player and his home
    seat are read from the graph on this thread's own reader connection; the
    staffing itself is world_api's queue (prestaff_keep honours maintenance and
    an already-staffed keep). Never raises."""
    prev = getattr(_tls, "conn", None)
    try:
        if gen != _spot_gen:
            return
        import world_manager
        from db import world_paths     # never bare: a bare twin of a db module fails the duality guard
        import worlds_api
        if world_manager.maintenance.is_set():
            return
        wid = world_paths.active_world_id()
        if not wid or not os.path.isfile(worlds_api._intro_marker(wid)):
            return            # a played world (or a save reload): nothing to prestaff
        _tls.conn = _reader_conn()
        res = _tls.conn.execute(
            "MATCH (c:Character) WHERE 'Player' IN c.roles AND coalesce(c.is_dead, false) = false "
            "RETURN c.id ORDER BY c.id LIMIT 1")
        pid = res.get_next()[0] if res.has_next() else None
        home = _home_fort_of(pid) if pid else None
        if not home:
            return
        import world_api
        world_api.prestaff("keep", [home["id"]], reason="new world load")
    except Exception as exc:
        print(f"[intro] new-world keep prestaff skipped: {exc}")
    finally:
        _tls.conn = prev


def _spotlight_world_changed(prestaff=True):
    """configure(): a new world. Retire any writer, forget the attempt ledger,
    and - once main has finished loading - start writing the new world's slides
    from a thread of our own, so a boot or a world switch is never held up."""
    global _spot_gen
    with _spot_lock:
        _spot_gen += 1
        _spot_attempts.clear()
        _spot_inflight.clear()
        gen = _spot_gen
    import mainref
    if mainref.live_main() is None:
        return  # headless (a probe): there is no server to serve these to
    _llm_on = not (_ai_client is None or os.environ.get("SOVEREIGN_NO_LLM") == "1")

    def _early():
        try:
            if not mainref.wait_main_ready(180) or gen != _spot_gen:
                return
            # The keep's grounds layout (12-20 s) is not the model's work, so it
            # sits OUTSIDE the no-LLM return: it queues at once and runs on its
            # own thread while the player is still on the loading screens.
            if prestaff:
                _prestaff_new_world_home(gen)
            if _llm_on:
                start_spotlight_writer()
        except Exception as e:
            print(f"[intro] spotlight early start failed: {e}")

    threading.Thread(target=_early, daemon=True, name="spotlight-early").start()


def _spotlight_status(wanted):
    """{bodies, pending, failed} over `wanted`, slide order. A key is FAILED only
    once it has used every attempt; a key with attempts left and no writer
    running reads as pending, because the very next request restarts it."""
    bodies, pending, failed = {}, [], []
    with _spot_lock:
        for key, _cid, _aspect in wanted:
            hit = _spotlight_cache.get(key)
            if hit:
                bodies[key] = hit
            elif key in _spot_inflight or _spot_attempts.get(key, 0) < _SPOT_MAX_ATTEMPTS:
                pending.append(key)
            else:
                failed.append(key)
    return {"bodies": bodies, "pending": pending, "failed": failed}


@router.get("/api/player/intro/spotlight/{cid}")
def player_intro_spotlight(cid: str, aspect: str = "kin"):
    """One spotlight character's narration, NEVER blocking: the body when it is
    written, else {body: "", pending: true} (the writer is on it) or
    {body: "", failed: true} (it came back empty twice - the client keeps the
    grounded template it already has). `aspect` picks which portrait (a
    kin-officer holds one kin slide since 2026-10-22); `self` is the lord's own "You"
    page. A key that is on no slide is neither pending nor failed."""
    aspect = aspect if aspect in ("kin", "council", "self", "bond") else "kin"
    intro = _load_intro() or {}
    _seed_spotlight_cache(intro)
    key = f"{cid}|{aspect}"
    hit = _spotlight_cache.get(key)
    if hit:
        return {"body": hit, "pending": False, "failed": False}
    wanted = _spotlight_wanted(intro)
    if not any(w[0] == key for w in wanted):
        return {"body": "", "pending": False, "failed": False}
    start_spotlight_writer(intro)
    st = _spotlight_status(wanted)
    return {"body": st["bodies"].get(key, ""), "pending": key in st["pending"],
            "failed": key in st["failed"]}


@router.get("/api/player/intro/spotlights")
def player_intro_spotlights_batch():
    """Every spotlight narration written SO FAR, returned at once.

        {bodies: {"cid|aspect": prose, ...},   # every finished slide
         pending: ["cid|aspect", ...],         # still being written
         failed:  ["cid|aspect", ...]}         # came back empty; keep the template

    Bodies key by "cid|aspect" (a kin-officer holds ONE kin slide since
    2026-10-22); the lord's own rides under "self". The request starts the
    background writer if it is not already running and does NOT wait for it: the
    client polls, and each slide shows its prose the moment it lands.

    What is written is frozen into the intro payload, so every open after the
    first (this session or any later one) is a pure cache read with nothing
    pending. Deliberately NOT moved onto the world-gen path: it would buy the same
    seconds back by making every player wait longer at the progress bar,
    including the ones who never open a kin slide.
    """
    intro = _load_intro() or {}
    _seed_spotlight_cache(intro)
    wanted = _spotlight_wanted(intro)
    start_spotlight_writer(intro)
    return _spotlight_status(wanted)


def _intro_aspect(cid, pid, relation):
    """Which intro slide this soul had, if any: 'kin', 'council', 'bond', or None.

    The chronicler wrote a spotlight for exactly the lord's kin, his bonds (lover,
    rival, friend), and his own council — the same set the forge paints. A soul
    who is BOTH (a kin-officer) holds one kin slide since 2026-10-22; kin wins.
    Council is `council_of == the player`, the same rule portrait_engine and the
    forge use.
    """
    if cid == pid:
        return None
    if relation:
        return "kin"
    try:
        res = _conn.execute(
            "MATCH (c:Character) WHERE c.id = $c AND c.council_of = $p RETURN 1 LIMIT 1",
            {"c": cid, "p": pid})
        if res.has_next():
            return "council"
    except Exception:
        pass
    try:
        for edge in ("IS_LOVER", "IS_RIVAL", "IS_FRIEND"):
            if _one(f"MATCH (a:Character {{id: $a}})-[:{edge}]-(b:Character {{id: $b}}) RETURN a",
                    {"a": cid, "b": pid}) is not None:
                return "bond"
    except Exception as e:
        print(f"[intro] bond aspect check failed: {e}")
    return None


def _intro_aspect_written(cid, pid, relation):
    """The dossier's chronicler button (CharacterCard's info icon) only where
    a page was WRITTEN: since 2026-10-19 the writer pens the lord's own page
    alone, so a soul in a new world has none and the button would open on
    "The chronicler set nothing down of them." Older worlds keep theirs."""
    aspect = _intro_aspect(cid, pid, relation)
    if not aspect:
        return None
    key = f"{cid}|{aspect}"
    if _spotlight_cache.get(key):
        return aspect
    try:
        bodies = (_load_intro() or {}).get("spotlight_bodies") or {}
    except Exception:
        return None
    return aspect if bodies.get(key) else None


def _portrait_view(cid):
    """The face, or why there isn't one.

        ready    — painted; the client hangs the <img>
        queued   — met, but the painters have not reached them. The dossier says
                   so: "will be painted when you next sleep."
        painting — a drain is running right now (progress bar)
        none     — a stranger (no memory of that face), or none painted while the
                   painter is off (a face already painted shows anyway: user 11-23)

    The state, not a bare 404, so the UI can speak plainly instead of guessing.
    """
    try:
        import portrait_engine
        state = portrait_engine.state_of(_conn, cid)
    except Exception:
        return {"state": "none"}
    out = {"state": state}
    if state == "ready":
        out["url"] = f"/api/character/{cid}/portrait"
        # No repaint on the Vulkan build: the painter cannot run there.
        # A reroll PAINTS: only where painting may run (a face shown with the
        # portraits toggle off, or a dead soul's, is kept as it is - user 11-23).
        out["can_reroll"] = (portrait_engine.may_paint(_conn, cid)
                             and not portrait_engine.gpu_blocks_painting())
    return out


def _pregnancy_view(cid, badges, tier, is_public_figure, deceased):
    """What the player may KNOW of a woman's pregnancy: nothing at all until it
    shows (she does not know it herself yet), and then only if they have met."""
    if deceased:
        return None
    try:
        from db import lifecycle_engine as _lc
        p = _lc.pregnancy_of(_conn, cid)
    except Exception:
        return None
    if not p or not p["shows"]:
        return None
    if not (badges.get("met") or tier >= 1 or is_public_figure):
        return None
    return {"months": p["months"], "due": str(p["due"])}


# A DEED THE LORD KNOWS NAMES THE TRAIT BEHIND IT (user, 2026-10-22: "If I
# already KNOW someone's secret trait, I think it should appear here —
# discovering a deed should let me see the associated trait, so not just
# incestuous, but other ones too, like adulterer"). The pair traits belong to
# every doer of the deed; a crime's trait to its ACTOR only — a victim, an heir
# or a beneficiary of someone else's theft is never named a thief by it.
_PAIR_HIDDEN = ("Adulterer", "Incestuous", "Against Nature", "Secret Child")
_DOER_ROLES = ("actor", "partner", "other")
_ROMANCE_KINDS = ("intimacy", "one_night", "courtship_ended")
_CRIME_HIDDEN = {"theft": "Thief", "embezzlement": "Embezzler"}
_KILL_KINDS = ("poison", "murder")
_PLOT_HIDDEN_KINDS = ("plot_begun", "conspired")
# C8: selling a house's secrets / unbarring its gate shows the Traitor (and a
# Schemer); read only from a deed the viewer truly KNOWS (not saw/told_unknown)
_BETRAY_HIDDEN_KINDS = ("sold_secret", "opened_gate")
_FIRST_HAND_VIAS = ("saw", "did", "confessed", "worldgen")


def _deed_known_hidden(pid, cid, held, why=None):
    """The hidden traits of `cid` that a deed the lord KNOWS FIRST HAND (`via`
    in `_FIRST_HAND_VIAS`) reveals: never from anything told, read, proclaimed,
    pieced, or glimpsed as a stranger. An occurrence he SAW speaks for its
    parent affair (saw only).
    User's rule (WP-TRUTH): a CONFESSION (`via == 'confessed'`, on INVOLVED_IN
    or ALLEGED_IN, not disbelieved) reveals the deed-implied trait directly
    from the confession without intersecting ground-truth `c.hidden_traits`, so
    guilty and innocent confessions behave identically; non-confessed firsthand
    deeds stay intersected with `held`. Never raises; [] on any failure.
    `why` (bf1104c W7), when a dict, is filled {trait: (deed_id, via)} with the
    first deed that revealed each, so the dossier can say how it was learned."""
    held = [t for t in (held or []) if t]
    if not pid or not cid or pid == cid:
        return []
    found_held = set()
    found_conf = set()
    try:
        from db import virtues as _virt_kh
        _valid_conf = frozenset(_virt_kh.HIDDEN_VIRTUES)
    except Exception:
        _valid_conf = frozenset()
    try:
        from db import deeds as _deeds_kh
        wc = _deeds_kh.has_word_cols(_conn)
        bel_ret = ", coalesce(r.belief, '')" if wc else ", ''"
        raw_rows = _rows(
            "MATCH (p:Character {id: $p})-[r:KNOWS_DEED]->(d:Deed)"
            "<-[ic:INVOLVED_IN]-(c:Character {id: $c}) "
            "WHERE r.via IN $vias "
            "RETURN d.id, d.kind, coalesce(d.ref_id, ''), coalesce(d.facts, ''), "
            f"coalesce(d.part_of, ''), ic.role, coalesce(r.via, ''){bel_ret}",
            {"p": pid, "c": cid, "vias": list(_FIRST_HAND_VIAS)})
        # Coerced / tale confessions live on ALLEGED_IN (via = 'confessed').
        if _deeds_kh.has_alleged_in(_conn):
            raw_rows = list(raw_rows) + list(_rows(
                "MATCH (p:Character {id: $p})-[r:KNOWS_DEED]->(d:Deed)"
                "<-[ic:ALLEGED_IN]-(c:Character {id: $c}) "
                "WHERE r.via = 'confessed' "
                "RETURN d.id, d.kind, coalesce(d.ref_id, ''), coalesce(d.facts, ''), "
                f"coalesce(d.part_of, ''), ic.role, coalesce(r.via, ''){bel_ret}",
                {"p": pid, "c": cid}))
        rows = []
        via_of = {}
        saw_parents = set()
        for r in raw_rows:
            _v = r[6] or ""
            if _v not in _FIRST_HAND_VIAS:
                continue
            if wc and _deeds_kh.belief_of(_v, r[7] or "") == "disbelieved":
                continue
            rows.append(r[:6])
            via_of[r[0]] = _v
            if r[4] and _v in ("saw", "did"):    # an occurrence he SAW speaks for its parent affair (saw only)
                saw_parents.add(r[4])
                via_of.setdefault(r[4], "saw")
        parents = sorted(saw_parents)
        if parents:
            rows = list(rows) + list(_rows(
                "MATCH (c:Character {id: $c})-[ic:INVOLVED_IN]->(d:Deed) "
                "WHERE d.id IN $ids "
                "RETURN d.id, d.kind, coalesce(d.ref_id, ''), "
                "coalesce(d.facts, ''), '', ic.role",
                {"c": cid, "ids": parents}))
        for _did, kind, ref, facts, _par, role in rows:
            if role not in _DOER_ROLES:
                continue
            _via = via_of.get(_did) or next(iter(via_of.values()), "saw")
            _got = set()
            facts = [f for f in str(facts).split(",") if f]
            # a confession reveals ref_id only when it names a real hidden trait: a coerced
            # confession's ref_id is the case id, and 'Secret Child' is a pair marker
            if (ref in _PAIR_HIDDEN or (ref and role == "actor")) and (
                    _via != "confessed" or ref in _valid_conf):
                _got.add(ref)
            if kind in _ROMANCE_KINDS:
                if "kin" in facts:
                    _got.add("Incestuous")
            if kind in _ROMANCE_KINDS or kind == "lovers_begun":
                _doers = list(dict.fromkeys(
                    c for c, r in _deeds_kh.cast_of(_conn, _did)
                    if r in ("actor", "partner", "other")))
                if len(_doers) == 2 and cid in _doers:
                    _oth = next(c for c in _doers if c != cid)
                    _wed_kh = None
                    _mr = _rows("MATCH (d:Deed {id: $d}) RETURN coalesce(d.minute, 0)",
                                {"d": _did})
                    _min = int((_mr[0][0] if _mr else 0) or 0)
                    if _min >= 1440:
                        from db import past_dealer as _pd_kh
                        _day = _pd_kh._date_of(_min)
                        _wed_kh = {cid: _pd_kh._graph_wed_then(_conn, cid, _oth, _day),
                                   _oth: _pd_kh._graph_wed_then(_conn, _oth, cid, _day)}
                    _got.update(_deeds_kh.pair_traits(_conn, cid, _oth, wed=_wed_kh)
                                .get(cid, ()))
            if kind in _PLOT_HIDDEN_KINDS and role in ("actor", "partner"):
                _got.add("Schemer")
            if kind in _BETRAY_HIDDEN_KINDS and role in ("actor", "partner"):
                _got.add("Traitor")
                _got.add("Schemer")
            if role == "actor":
                if kind in _CRIME_HIDDEN:
                    _got.add(_CRIME_HIDDEN[kind])
                if kind in _KILL_KINDS:
                    _got.add(ref if ref in ("Murderer", "Kinslayer") else "Murderer")
            if _via == "confessed":
                found_conf.update(_got)
            else:
                found_held.update(_got)
            if why is not None:
                for _t in _got:
                    why.setdefault(_t, (_did, _via))
    except Exception as e:
        print(f"[dossier] deed-known hidden traits for {cid} not read: {e}")
        return []
    out = [t for t in held if t in found_held or t in found_conf]
    for t in sorted(found_conf):
        if t in _valid_conf and t not in out:
            out.append(t)
    return out


def _si_key(d):
    """secrets_of's order (world-gen first, then by year and minute) for merging
    the true secrets a dossier shows with the tales it shows the same way."""
    return (d.get("origin") != "worldgen", int(d.get("since_year") or 0),
            int(d.get("minute") or 0), str(d.get("id") or ""))


def _soul_rows(pid, cid, knows):
    """The things a soul only ever DISCLOSES — what they want, what they hold
    dear, the small things, the line they will not cross, the old hurt, and the
    thing they hide. Every one waits for its own fact; not one is given by
    station, by blood, or by being promoted into someone's confidence.

    The secret and the hidden traits had NO path to the player before this: the
    referee saw them, NPCs whispered them to one another, and the lord could not
    learn them at any price.
    """
    from db import soul as _soul_mod
    from db import familiarity as _fam_si
    raw = _one("MATCH (c:Character {id: $id}) RETURN coalesce(c.soul, ''), "
               "c.goals, c.hidden_traits, c.values", {"id": cid})
    if not raw:
        return []
    sheet = _soul_mod.load_soul(raw[0])
    out = []

    def add(key, label, value, intimate=False):
        if not value or not knows(key):
            return
        if isinstance(value, (list, tuple)):
            items = [v for v in value if v]
            if cid != pid:
                # A list fact reveals only what was actually CONFIDED: the
                # fact edge's stored quote picks the item(s), so one goal told
                # over supper no longer unfurls all three (fail-open on legacy
                # edges). Nobody confides in themselves, though — asking the
                # disclosure ledger what the lord has told HIMSELF returns
                # nothing and would blank his own goals and hidden traits.
                items = _fam_si.disclosed_items(_conn, pid, cid, key, items)
            value = "; ".join(str(v) for v in items)
        text = str(value).strip()
        if text:
            out.append({"key": key, "label": label, "text": text,
                        "intimate": intimate})

    add("goal", "What they are working toward", list(raw[1] or []))
    add("value", "What they hold dear", list(raw[3] or []))
    add("like", "Small things that please them", sheet.get("likes"))
    add("dislike", "Small things that vex them", sheet.get("dislikes"))
    add("never_would", "What they would never do", sheet.get("never_would"))
    add("wound", "The old hurt", sheet.get("wound"), intimate=True)
    if cid == pid:
        add("hidden_trait", "What they keep from the world", list(raw[2] or []),
            intimate=True)
    else:
        # Another's hidden traits: what was told (behind the fact flag, with
        # `add`'s own fail-open list filter for legacy edges — the filter is
        # only ever reached WITH the flag) plus what a deed the lord knows
        # reveals, which needs no hidden_trait fact at all (_deed_known_hidden).
        _held_ht = [t for t in (raw[2] or []) if t]
        _told_ht = (_fam_si.disclosed_items(_conn, pid, cid, "hidden_trait",
                                            _held_ht)
                    if knows("hidden_trait") else [])
        _deed_ht = _deed_known_hidden(pid, cid, _held_ht)
        _shown_ht = list(dict.fromkeys(
            [t for t in _held_ht if t in _told_ht or t in _deed_ht]
            + [t for t in _deed_ht if t not in _held_ht]))
        if _shown_ht:
            out.append({"key": "hidden_trait",
                        "label": "What they keep from the world",
                        "text": "; ".join(_shown_ht), "intimate": True})
    # Joined, NOT a list: `add` runs the per-item disclosure filter on a list,
    # and a secret's stored disclosure quote is the whole prose — so a list here
    # would blank secrets that a string reveals. One string, all of them.
    # Only the secrets whose DEED the lord knows (KNOWS_DEED) - not every secret
    # behind one KNOWS_FACT{secret} flag (Past as Deeds D5 R17). His own page
    # lists his own. A flag with no deed behind it on a world that predates
    # the bridge shows the one secret the flag would have named (the oldest).
    if cid == pid:
        add("secret", "What they hide",
            _secrets.joined(_secrets.read(_conn, cid)), intimate=True)
        return out
    # Another soul's secret shows when the lord knows it by the FACT flag OR
    # by a DEED he holds FIRST HAND (`via` in `_FIRST_HAND_VIAS`) - never
    # from anything told, read, proclaimed, pieced, or glimpsed as a
    # stranger. One cheap query decides whether the heavy secret read is
    # worth running at all; an occurrence he SAW names its parent affair.
    # User's rule (WP-TRUTH): do NOT alter secret_store.read (internal callers
    # need truth); on cid != pid also surface ALLEGED_IN tales held firsthand
    # (not disbelieved) alongside _secrets.read.
    try:
        from db import deeds as _deeds_si
        _wc_si = _deeds_si.has_word_cols(_conn)
        _bel_si = ", coalesce(r.belief, '')" if _wc_si else ", ''"
        _held = set()
        for _row in _rows(
                "MATCH (p:Character {id: $p})-[r:KNOWS_DEED]->(d:Deed)"
                "<-[:INVOLVED_IN]-(c:Character {id: $c}) "
                "WHERE r.via IN $vias "
                "RETURN d.id, coalesce(d.part_of, ''), coalesce(r.via, '')"
                f"{_bel_si}",
                {"p": pid, "c": cid, "vias": list(_FIRST_HAND_VIAS)}):
            _did, _par, _via, _bel = _row[0], _row[1], _row[2], _row[3]
            if _via not in _FIRST_HAND_VIAS:
                continue
            if _wc_si and _deeds_si.belief_of(_via, _bel or "") == "disbelieved":
                continue
            _held.add(_did)
            if _par and _via in ("saw", "did"):
                _held.add(_par)
        _alleged = []      # [(sort key, line)] - merged with the true secrets below
        if _deeds_si.has_alleged_in(_conn):
            _seen_al = set()
            # 'did' on a tale means the lord PLANTED it himself: never her secret
            _tale_vias = [v for v in _FIRST_HAND_VIAS if v != "did"]
            for _row in _rows(
                    "MATCH (p:Character {id: $p})-[r:KNOWS_DEED]->(d:Deed)"
                    "<-[al:ALLEGED_IN]-(c:Character {id: $c}) "
                    "WHERE r.via IN $vias "
                    "RETURN d.id, coalesce(r.via, ''), coalesce(al.role, '')"
                    f"{_bel_si} ORDER BY d.minute DESC, d.id ASC",
                    {"p": pid, "c": cid, "vias": _tale_vias}):
                _did, _via, _role, _bel = _row[0], _row[1], _row[2], _row[3]
                if (_via not in _tale_vias or _role not in _DOER_ROLES
                        or _did in _held or _did in _seen_al):
                    continue
                if _wc_si and _deeds_si.belief_of(_via, _bel or "") == "disbelieved":
                    continue
                _seen_al.add(_did)
                _ad = _deeds_si.get(_conn, _did)
                # the same gate a true secret passes (secrets_of): no occurrence, not
                # absolved, shameful and still little known (a cried tale leaves too)
                if (not _ad or _ad.get("part_of") or _ad.get("absolved")
                        or not _deeds_si.is_secret(_conn, _ad)):
                    continue
                # her own first-person line, exactly as a true secret renders
                _ln = (_deeds_si.render_secret(
                    _conn, cid, _ad, inv=_deeds_si.cast_of(_conn, _ad)) or "").strip()
                if _ln:
                    _alleged.append((_si_key(_ad), _ln))
        _flag = bool(knows("secret"))
        _parts = []
        if _held or _flag:
            _ents = _secrets.read(_conn, cid)
            _shown = [e for e in _ents if e.get("deed_id") in _held]
            if not _shown and _flag and _ents:
                _one_id = _deeds_si.secret_deed_for(_conn, cid)
                _shown = [e for e in _ents
                          if _one_id and e.get("deed_id") == _one_id]
            for _e in _shown:
                _et = str(_e.get("text") or "").strip()
                if _et:
                    _ed = (_deeds_si.get(_conn, _e["deed_id"])
                           if _alleged and _e.get("deed_id") else None)
                    _parts.append((_si_key(_ed or {}), _et))
        # one list, one order, one separator: a tale must not read apart from a deed
        _lines = []
        for _k, _ln in sorted(_parts + _alleged, key=lambda t: t[0]):
            if _ln not in _lines:
                _lines.append(_ln)
        _text = _secrets.joined(_lines).strip()
        if _text:
            out.append({"key": "secret", "label": "What they hide",
                        "text": _text, "intimate": True})
    except Exception as _sx:
        print(f"[dossier] secret deeds unread, showing none: {_sx}")
    return out


def _hidden_traits_known_by(pid, traits, fam_ids, intimate_ids):
    """The lord's own page: each of his hidden traits -> who knows it of him,
    as [{cid, name}]. An empty list means nobody this page can name.

    TWO SOURCES, merged and deduped:
      1. The fact ledger (db.familiarity.hidden_trait_knowers): the referee's
         `learned` verdict and a witnessed bite. Strict — a knower is credited
         with a trait only when a stored quote carries THAT trait.
      2. An APPROXIMATION of the dialogue prompt's crc32 gate (`gate_knows_hidden`,
         never written to the graph): the lord's KIN only. `fam_ids` is the
         player's direct-kin closure (spouses incl. the late, concubines and
         patron, betrothed, parents, children, siblings) — exactly the souls
         whose familiarity tier toward him is 2 by kin alone, whatever the room.
         Each is asked with intimate=True only when `intimate_ids` names them
         (spouse, parent, child, sibling: the prompt's own kin flags); a
         concubine, patron or betrothed is asked with intimate=False, as the
         prompt does absent a friend or lover edge. NOT here: souls who reach
         tier 2 by earned facts and hours or by warmth, friend and lover edges,
         extended kin, the lord's council (they are tier 2 FOR HIM; a sworn
         man's tier toward his lord is not given by the oath), and the prompt's
         present-or-mentioned condition. So this page can MISS a soul the
         prompt lets read the trait; on a world that writes IS_PARENT_OF (as
         world-gen does) it never credits one the prompt would not.

    Everyone dead or a placeholder is dropped from the whole map. Names are
    worn through the same mask as every other name on a page: a witness he
    never learned the name of reads as their descriptor ("A girl"), never as
    the name in the graph. Returns None when the ledger cannot be read, so the
    card claims nothing rather than "known to no one".
    """
    from db import familiarity as _fam_hk
    from db.name_knowledge import perceived_npc as _pnpc_hk
    try:
        knowers = _fam_hk.hidden_trait_knowers(_conn, pid, traits)
        gate = _fam_hk.gate_hidden_knowers(
            pid, traits,
            [(k, k in (intimate_ids or ())) for k in sorted(fam_ids or ())])
        for t, ids in gate.items():
            have = knowers.setdefault(t, [])
            have.extend(k for k in ids if k not in have)
        who = {}
        for kid in {k for ids in knowers.values() for k in ids}:
            r = _one("MATCH (c:Character {id: $id}) "
                     "RETURN c.name, c.gender, c.dob, c.roles, "
                     "coalesce(c.is_dead, false), "
                     "coalesce(c.is_placeholder, false)", {"id": kid})
            if not r or r[4] or r[5]:
                continue
            who[kid] = _pnpc_hk(_conn, pid, kid, r[0], roles=r[3],
                                gender=r[1], age=_age_of(r[2]),
                                fam_ids=fam_ids)["name"]
        return {
            t: sorted(({"cid": k, "name": who[k]} for k in ids if k in who),
                      key=lambda e: (str(e["name"]).lower(), e["cid"]))
            for t, ids in knowers.items()}
    except Exception as exc:
        print(f"[dossier] hidden-trait knowers skipped: {exc}")
        return None


def _preset_clothing(row):
    """The station's preset attire for a soul with no authored clothing (a
    placeholder): what the painter would dress them in, as one sentence."""
    try:
        from db import outfit_store as _os_pc
        rec = {"id": row[0], "gender": row[3], "roles": row[7] or [],
               "is_noble": bool(row[12]), "visible_traits": row[8] or [],
               "gold": row[5] or 0, "dob": row[2], "clothing": ""}
        return _os_pc.outfit_sentence(rec) or None
    except Exception as exc:
        print(f"[dossier] preset clothing skipped: {exc}")
        return None


def _dossier_skills_page(pid, cid):
    """skills.dossier_skills on the shared connection (the reader connection
    never writes, and a first glance writes the derived skill back). A failure
    leaves the page without the row, never without the page."""
    try:
        from db import skills as _skills
        return _skills.dossier_skills(_conn, pid, cid)
    except Exception as exc:
        print(f"[dossier] skills skipped: {exc}")
        return []


def _jealousy_page(pid, cid, tier):
    """The jealousy band word ('easy-hearted' .. 'consumed') for a soul the
    viewer knows well (familiarity tier >= 2, or the lord's own page); None
    otherwise. Read-only on the reader connection: a disposition not yet dealt
    is computed, never written, here. A failure leaves the page without it."""
    try:
        if cid == pid or int(tier or 0) < 2:
            return None        # THE PLAYER'S HEART IS NEVER SCORED (his own card shows no band)
        from db import jealousy as _jl
        return _jl.band_word(_jl.jealousy_of(_conn, cid, write=False))
    except Exception as exc:
        print(f"[dossier] jealousy skipped: {exc}")
        return None


def _marital_page(pid, cid, fam_ids, knows_kin, is_public_figure, tier,
                  titled, debug=False):
    """The dossier's Marital status row. THE FAMILY TREE'S GATE, exactly
    (character_tree: not `veiled`), so the row and the tree never disagree:
    the lord's own page always; else he knows the soul's `kin` fact, or the
    soul is his own kin, or a public figure he has met, or a title holder.
    Outside it: None (the client says 'Unknown to you'). The partner's NAME
    goes through the name fog -- a wife he cannot name is `to: None`. A lover
    is never read (db/marital.py). A failure leaves the page without the row."""
    try:
        if cid != pid and not debug and not (
                knows_kin or cid in fam_ids
                or (is_public_figure and tier >= 1) or titled):
            return None
        from db import marital as _marital
        m = _marital.marital_of(_conn, cid)
        if not m:
            return None
        out = {"status": m["status"], "to": None}
        if m.get("to"):
            r = _one("MATCH (c:Character {id: $id}) RETURN c.name, c.gender, "
                     "c.dob, c.roles", {"id": m["to"]})
            if r:
                from db.name_knowledge import perceived_npc as _pnpc_m2
                got = _pnpc_m2(_conn, pid, m["to"], r[0], roles=r[3],
                               gender=r[1], age=_age_of(r[2]),
                               known=(True if debug else None),
                               fam_ids=fam_ids)
                out["to"] = got["name"] if got["known"] else None
        if m.get("more"):
            out["more"] = m["more"]
        return out
    except Exception as exc:
        print(f"[dossier] marital skipped: {exc}")
        return None


@router.get("/api/character/{cid}/dossier")
def character_dossier(cid: str, debug: bool = False, via: str | None = None):
    """One soul's page, masked by what the lord has actually learned of them.
    Graph reads run on the read-only connection so it never holds the shared one."""
    try:
        _tls.conn = _reader_conn()
    except Exception as _rx:
        print(f"[dossier] reader connection unavailable, using shared: {_rx}")
        _tls.conn = None
    try:
        return _character_dossier_impl(cid, debug=debug, via=via)
    finally:
        _tls.conn = None


def _character_dossier_impl(cid: str, debug: bool = False, via: str | None = None):
    """One soul's page, masked by what the lord has actually learned of them.

    `debug=1` (the client's debugDossier toggle) LIFTS THE FOG ENTIRELY: every
    fact reads as learned, the kin section opens, and names stop being masked to
    shapes. It is a developer's x-ray over the ordinary page, so what the mask
    is hiding can be seen beside what it shows — the mask is otherwise invisible
    from the outside, which is how an all-placeholder house came to look like a
    broken panel rather than like fog.

    THE MASK IS NOT WEAKENED. Without the flag this is byte-for-byte the page it
    always was; six readers assert that output and it must not move.
    """
    p = _player()
    pid = p[0]
    fam = _family_of(pid)
    fam_ids = _family_ids(fam)

    row = _one(
        "MATCH (c:Character {id: $id}) RETURN c.id, c.name, c.dob, c.gender, c.stress, "
        "c.gold, c.military_strength, c.roles, c.visible_traits, c.physical_description, "
        "c.personality_description, c.clothing, c.is_noble, c.health, "
        "coalesce(c.is_dead, false), c.died_on, c.death_cause, c.physical_traits, "
        "coalesce(c.physique, ''), c.hidden_traits, coalesce(c.starred, false), "
        "coalesce(c.seen_by_lord_min, 0), coalesce(c.outlook, 50), "
        "coalesce(c.temp_traits, '[]'), coalesce(c.piety, 50)",
        {"id": cid})
    if not row:
        raise HTTPException(status_code=404, detail="Character not found")

    # THE DARK (doors WP4, identity by voice). The page is memory, and memory
    # needs no light: it always opens, less what the eye would take in right
    # now (her dress, her bearing, the mood on her face) while he cannot see
    # her. It is NOT refused for a shape he has not identified — the house
    # panel opens pages by name, and a "too dark" answer there would tell
    # him she is the shape standing beside him. Which shape is whom stays
    # the client's to gate (the Dossier item is greyed on an unidentified
    # figure). The x-ray lifts this like every other fog.
    #
    # `via=scene` (doors review 2026-09-28): the page was asked for FROM A
    # BODY OR A SPEAKER — a click on a figure, the parley rail's card, the NPC
    # menu. Such a path starts from the shape, not from a name, so while the
    # shape is unidentified (main.identity_masked — the voice through a door,
    # the figure in the dark) it is refused 409 TOO_DARK_TO_MAKE_OUT: opening
    # her page there would name the soul behind the door. Without `via` (the
    # house panel, the ledger — paths that start from a name he already
    # knows) the page opens from memory, as above.
    _dark_sight = False
    if cid != pid and not debug:
        try:
            import mainref
            _mm_dk = mainref.live_main()
        except Exception as exc:
            print(f"[dossier] dark check skipped: {exc}")
            _mm_dk = None
        if _mm_dk is not None:
            if via == "scene":
                _masked_id = False
                try:
                    _masked_id = bool(_mm_dk.identity_masked(pid, cid))
                except Exception as exc:
                    print(f"[dossier] identity check skipped: {exc}")
                if _masked_id:
                    raise HTTPException(
                        status_code=409,
                        detail=_mm_dk.TOO_DARK_TO_MAKE_OUT)
            try:
                _dark_sight = bool(_mm_dk.sight_masked(pid, cid))
            except Exception as exc:
                print(f"[dossier] dark check skipped: {exc}")

    # Death is public the moment you know OF it; the cause only once you know
    # the death deed — a 'heard' belief hedges, an unlearned deed tells nothing.
    deceased = bool(row[14])
    # THE WORD (user, 10-27: "what if someone is secretly murdered?"): a
    # death IN PLAY shows only once he holds its death deed - the household's
    # word, a letter, his own eyes. Deaths of the world-gen past (no play-
    # time death deed) stay public; he is never kept from his own.
    if deceased and cid != pid:
        try:
            from db import deeds as _deeds_dd
            _dd = _deeds_dd.get(_conn, _deeds_dd.death_id(cid))
            if _dd and _dd.get("origin") != "worldgen" \
                    and not _deeds_dd.via_of(_conn, pid, _dd["id"]):
                deceased = False
        except Exception as exc:
            print(f"[dossier] death news check skipped: {exc}")
    died_on = str(row[15]) if (deceased and row[15]) else None
    cause_of_death = None
    if deceased:
        try:
            from db import deeds as _deeds_cod
            _ddid = _deeds_cod.death_id(cid)
            if _deeds_cod.has_word_cols(_conn):
                _dpin = _one(
                    "MATCH (p:Character {id: $p})-[r:KNOWS_DEED]->"
                    "(d:Deed {id: $d}) RETURN r.via, r.belief "
                    "ORDER BY r.minute DESC LIMIT 1",
                    {"p": pid, "d": _ddid})
            else:
                _dpin = _one(
                    "MATCH (p:Character {id: $p})-[r:KNOWS_DEED]->"
                    "(d:Deed {id: $d}) RETURN r.via "
                    "ORDER BY r.minute DESC LIMIT 1",
                    {"p": pid, "d": _ddid})
            if _dpin is not None:
                _bel = _deeds_cod.belief_of(
                    _dpin[0] or "",
                    _dpin[1] or "" if len(_dpin) > 1 else "")
                cause = row[16] or ""
                if _bel == "heard" and cause == "illness":
                    cause_of_death = "a fever - so it is said"
                else:
                    base_cause = {
                        "old_age": "the weight of years",
                        "illness": "a sickness",
                        "duel": "steel, in a matter of honor",
                        "road": "violence on the road",
                        "childbirth": "the birthing bed",
                    }.get(cause, cause or None)
                    if base_cause and _bel == "heard":
                        cause_of_death = f"{base_cause} - so it is said"
                    else:
                        cause_of_death = base_cause
        except Exception:
            pass

    tier = _tier_of(pid, cid, fam_ids)
    relation = None
    for label, members in fam.items():
        if any(m[0] == cid for m in members):
            relation = label
    # A promise is shown but opens no gate (Argon F1): the word rides the
    # payload, `relation` stays None for every gate below.
    relation_word = None
    if relation == "Betrothed":
        relation_word, relation = _promise_word(pid, cid), None

    titles = [_clean_title_name(r[0]) for r in _rows(
        "MATCH (c:Character {id: $id})-[:HOLDS_TITLE]->(t:TitleNode) RETURN DISTINCT t.name",
        {"id": cid})]
    heirships = [
        {"title": _clean_title_name(r[0]), "line": r[1]} for r in _rows(
            "MATCH (c:Character {id: $id})-[r:HEIR_TO]->(t:TitleNode) "
            "RETURN t.name, r.line_of_succession", {"id": cid})]
    religion = _one(
        "MATCH (c:Character {id: $id})-[:FOLLOWS_RELIGION]->(r:ReligionNode) RETURN r.name",
        {"id": cid})
    # EVERY marriage, in id order. A lord may hold several at once (religion
    # epic M7), and the old point read was a LIMIT-1 in all but name: it named
    # whichever wife Kuzu's insertion order handed back first, so the same
    # dossier could name a different woman on a different world.
    spouses = _rows(
        "MATCH (c:Character {id: $id})-[:MARRIED_TO]-(s:Character) "
        "RETURN DISTINCT s.id, s.name, s.gender, s.dob, s.roles ORDER BY s.id",
        {"id": cid})

    # Public identity is always visible.
    #
    # KNOWLEDGE AND ACCESS ARE DIFFERENT THINGS, and `show_ledger = tier >= 2`
    # used to conflate them. What you KNOW of a soul (their age, their faith,
    # the wound they carry) is earned fact by fact and is yours forever — you do
    # not forget an enemy's birthday. What you may SEE INTO (their coffers, their
    # strongbox, their true figures) is lent by a warm bond, and a rival takes it
    # back. You can know your enemy exactly and still be shown the door.
    from db import familiarity as _fam
    is_public_figure = bool(row[12]) or bool(titles)
    # SIGHT: what the eye takes in across a room needs no introduction. A
    # stranger standing before you still shows their sex, rough age, build,
    # bearing and dress — the same live reading the mood row has always
    # made. Knowledge (faith, birthday, the ledger) keeps its own gates.
    seen_now = False
    if cid != pid and not deceased and not _dark_sight:
        try:
            _proom_sight = _get_room(pid) if _get_room else None
            seen_now = (_proom_sight is not None
                        and _get_room(cid) == _proom_sight)
        except Exception:
            seen_now = False
    # ...and SIGHT IS REMEMBERED (2026-09-10): a face he has looked at once
    # stays a face he can describe after he walks away. The idle engine's
    # sightings sweep stamps seen_by_lord_min on first sight.
    seen_ever = bool(row[21]) if cid != pid else True
    # THE X-RAY. One flag, applied at the three gates the whole page hangs off,
    # rather than sprinkled through the hundred lines below: what you may SEE,
    # what you have LEARNED, and what the ledger opens.
    show_person = (tier >= 1 or is_public_figure or seen_now or seen_ever
                   or debug)
    # Truly learned facts, reused for facts_missing under debug (user, 2026-10-19).
    learned = (_fam.learned_facts(_conn, pid, cid) if cid != pid
               else set(_fam.FACTS))
    known = set(_fam.FACTS) if (cid == pid or debug) else learned
    show_ledger = True if (cid == pid or debug) else _fam.access(
        _conn, pid, cid, fam_ids=fam_ids)
    # A RULER'S ledger - his coin, strongbox and banners - is the realm's
    # figures, and opens at the REAL tier of realm knowledge only: a warm bond
    # (trust >= 50) no longer opens a ruler's treasury. KNOWN reads in words,
    # UNKNOWN not at all. Non-rulers are untouched; the x-ray lifts it.
    from db import realm_knowledge as _rk_d
    _fig_tier = _rk_d.REAL
    _fig_words = (None, None)
    if cid != pid and not debug and titles:
        _fig_tier = _rk_d.figures_tier(_conn, pid, cid)
        if _fig_tier < _rk_d.REAL:
            show_ledger = False
            _fig_words = _rk_d.figure_words(_fig_tier, row[5] or 0,
                                            row[6] or 0)

    def knows(key):
        """Has the lord actually LEARNED this of them?"""
        return key in known

    # Only ever the NPC->player direction is exposed. The player's OWN feelings
    # toward others stay hidden — you read people, you don't audit your heart.
    their = _relations(cid, pid) if cid != pid else None
    badges = {}
    if cid != pid:
        badges = {
            "met": _has_met(pid, cid),
            "friend": _one("MATCH (a:Character {id: $a})-[:IS_FRIEND]-(b:Character {id: $b}) RETURN a",
                           {"a": cid, "b": pid}) is not None,
            "rival": _one("MATCH (a:Character {id: $a})-[:IS_RIVAL]-(b:Character {id: $b}) RETURN a",
                          {"a": cid, "b": pid}) is not None,
            "lover": _one("MATCH (a:Character {id: $a})-[:IS_LOVER]-(b:Character {id: $b}) RETURN a",
                          {"a": cid, "b": pid}) is not None,
        }

    # "Knows well": family, your council, sworn/bonded, the trusted inner circle,
    # or a courtier who lives at your seat. For these we show the FULL, multi-
    # dimensional regard; a mere acquaintance gets only a vague single line.
    blood_kin = relation in ("Parent", "Child", "Sibling")
    # The liege used to be "close" only because COUNCIL_ROLES held the stamped
    # "Liege" role; now the DERIVED liege is close, exactly as before.
    _lg = _derived_liege()
    on_council = (any(r in COUNCIL_ROLES for r in (row[7] or []))
                  or (_lg is not None and cid == _lg))
    # A BOND IS NOT AN ACQUAINTANCE (2026-10-23). A rival can be made in play
    # with a soul the lord has never laid eyes on (his wife's lover, an officer
    # dismissed unseen) - the user's rule: that is allowed, "that happens in
    # real life". The badge still says rival; but only a bond with a soul he
    # has MET, and can NAME, tells him their heart, their home or their kin.
    # Unmet, the bars read as a stranger's ("Infatuated with you" from a woman
    # he never saw); met in the dark and still unnamed, likewise (Argon 10-23).
    has_bond = bool(badges.get("met")
                    and (badges.get("friend") or badges.get("rival") or badges.get("lover"))
                    and _knows_name_safe(pid, cid))
    # KNOWN IS EARNED. Family, council, a bond, or the inner-circle tier - and
    # nothing else. There used to be a clause here that made anyone MET who
    # lived under the lord's own roof "known", which handed every servant and
    # courtier he had said one word to the tight band and the vibe word, and
    # the acquaintance's wide haze was never seen again (the user, 2026-09-06:
    # "it's skipping the point of having acquaintances - the range gets
    # smaller because you KNOW the person better").
    close = cid != pid and (cid in fam_ids or on_council or tier >= 2 or has_bond)
    # Feelings render as a FUZZY BAR per category, never a number: a region on a
    # track, tight for a confidant and a wide haze for an acquaintance. A
    # stranger's rows are blank placeholders that invite you to go and meet them.
    # regard_bars does all the blurring server-side, so the raw score never
    # reaches the client.
    if their is None or deceased:
        regard_bar_rows = []
    else:
        if close:
            regard_state = "known"
        elif tier >= 1 or badges.get("met"):
            regard_state = "acquaintance"
        else:
            regard_state = "stranger"
        # Romance does not exist around the under-16 in either direction — the
        # engine already pins the score to -100 for them, so an attraction row
        # on a child's page would be a bar drawn under a lie. Drop it outright.
        # db.bond_rules, NOT db.population_engine: the world-gen engine drags in
        # scipy, and this is a hot request path (see db/bond_rules.py).
        from db.bond_rules import LOVER_MIN_AGE
        ages = (_age_of(row[2]), _age_of(p[4]))
        minor = any(a is not None and a < LOVER_MIN_AGE for a in ages)
        regard_bar_rows = regard_bars(their, regard_state, blood_kin=blood_kin,
                                      seed_id=cid, minor=minor)

    # A ruler's court is public knowledge; a stranger commoner's home is not.
    # An ACQUAINTANCE's whereabouts are what YOU last saw, not the schedule
    # oracle — "Last seen: the market" is knowledge, "At the market" is
    # omniscience. The dead are nowhere anyone can visit.
    if deceased:
        location = None
    elif cid == pid or relation or close or (is_public_figure and seen_now):
        location = _location_brief(
            cid, pid, 2 if (relation or close) else max(tier, 1),
            with_room=True)
    elif is_public_figure:
        # THE WORD (10-27): a noble he cannot see - his court, not his room
        location = _court_brief(cid)
    elif tier >= 1:
        location = _last_seen_brief(pid, cid)
    else:
        location = None

    memories = []
    skip_mem_events = set()
    rumors = []
    try:
        mem_rows = _rows(
            "MATCH (c:Character {id: $pid})-[:HAS_MEMORY]->(m:MemoryNode)-[:ABOUT_CHARACTER]->(o:Character {id: $cid}) "
            "OPTIONAL MATCH (m)-[:REFERS_TO_EVENT]->(e:EventNode) "
            "RETURN m.subjective_summary, m.current_date, m.current_time, e.id, "
            "m.narrative, m.memory_type "
            "ORDER BY m.importance DESC, m.current_date DESC LIMIT 12",
            {"pid": pid, "cid": cid})
    except Exception:
        mem_rows = _rows(
            "MATCH (c:Character {id: $pid})-[:HAS_MEMORY]->(m:MemoryNode)-[:ABOUT_CHARACTER]->(o:Character {id: $cid}) "
            "OPTIONAL MATCH (m)-[:REFERS_TO_EVENT]->(e:EventNode) "
            "RETURN m.subjective_summary, m.current_date, m.current_time, e.id "
            "ORDER BY m.importance DESC, m.current_date DESC LIMIT 12",
            {"pid": pid, "cid": cid})
    for r in mem_rows:
        if not r[0]:
            continue  # a memory with no summary has nothing to show (own_memories skips these too)
        if r[3] and r[3] in skip_mem_events:
            continue  # already listed as a rumor line — no triple-surfacing
        narrative = r[4] if len(r) > 4 and r[4] else None
        # The fallback query below has neither column, so both reads are
        # length-guarded. An 'edge_history' row is a STANDING carried out of
        # the years before play, not an event — it has no day to show.
        mem_type = r[5] if len(r) > 5 else None
        memories.append({
            "summary": r[0],
            "date": (None if mem_type == "edge_history"
                     else (_fmt_clock(r[1], r[2])[0] if r[1] else None)),
            "narrative": narrative or r[0]
        })
    # (No BOND_STANDING insert here any more — see the clean cut of
    # 2026-09-03. The dossier shows the dated recollections it actually has.)

    # Possessions: ACCESS, not knowledge. A man opens his strongbox to a friend
    # and shuts it to an enemy, however well the enemy knows him.
    # Garments are not "possessions you know of" (clothes-values review
    # decision 1): what a soul wears is the Attire line; its chest is its own.
    items = []
    if show_ledger:
        from db import outfit_store as _os_poss
        items = [
            {"name": r[0], "value": r[1], "bonus": r[2]} for r in _rows(
                "MATCH (c:Character {id: $id})-[:OWNS_ITEM]->(i:ItemNode) "
                "WHERE " + _os_poss.not_garment("i") + " "
                "RETURN i.name, i.value, i.bonus", {"id": cid})]

    # Dynasties are public; private folk keep their kin to themselves. Kin
    # belongs to the WELL-KNOWN dossier — meeting a girl at the market does
    # not hand you her family tree (the debug x-ray still shows everything).
    # A public figure's HOUSE is realm knowledge, but the NAMES in it are
    # not: an acquaintance sees its shape ("a son", "an old woman") and the
    # names fill in once you know the person well — or know that particular
    # kin yourself.
    known_family = []
    # A title holder's house has a PUBLIC SHAPE even to a stranger (realm
    # knowledge, Argon F3): who stands beside him, not who they are.
    if knows("kin") or relation or (is_public_figure and tier >= 1) or titles:
        # Deliberately TIGHTER than `close`: living at your castle opens the
        # regard view, but a guard you met this morning does not hand you his
        # family's names — that takes real familiarity (or knowing the kin).
        intimate = (bool(relation) or cid in fam_ids or on_council
                    or tier >= 2 or has_bond or debug
                    or (bool(titles) and _fig_tier >= _rk_d.REAL))

        def _kin_name(kid, kname, kgender, kdob, kroles):
            from db.name_knowledge import perceived_npc as _pnpc_k
            return _pnpc_k(_conn, pid, kid, kname, roles=kroles,
                           gender=kgender, age=_age_of(kdob),
                           known=(True if debug else (intimate or None)),
                           fam_ids=fam_ids)["name"]

        for r in _rows(
            "MATCH (c:Character {id: $id})-[:IS_CHILD_OF]->(p:Character) "
            "RETURN DISTINCT 'Parent', p.id, p.name, p.gender, p.dob, p.roles",
            {"id": cid}) + _rows(
            "MATCH (c:Character {id: $id})-[:IS_PARENT_OF]->(k:Character) "
            "RETURN DISTINCT 'Child', k.id, k.name, k.gender, k.dob, k.roles",
            {"id": cid}):
            known_family.append({"relation": r[0], "id": r[1],
                                 "name": _kin_name(r[1], r[2], r[3], r[4], r[5])})
        # The household leads the block: every wife, then every concubine,
        # then the blood. One wife or four, they are all listed — naming one
        # and silently swallowing the rest read as a bug about HER.
        household = []
        for s in spouses:
            household.append({
                "relation": "Spouse", "id": s[0],
                "name": _kin_name(s[0], s[1], s[2], s[3], s[4])})
        if not spouses:
            # Widowhood survives the marriage edge, in either direction.
            w = _one("MATCH (a:Character {id: $id})-[:WIDOW_OF]-(b:Character) "
                     "RETURN b.id, b.name, coalesce(b.is_dead, false), "
                     "b.gender, b.dob, b.roles", {"id": cid})
            if w:
                household.append({
                    "relation": "Late spouse" if w[2] else "Widowed spouse",
                    "id": w[0], "name": _kin_name(w[0], w[1], w[3], w[4], w[5])})
        # Concubinage is a household tie too, and CONCUBINE_OF points ONE way
        # (religion_mechanics): the concubine holds the edge, the patron does
        # not. Guarded on its own — it is a LAZY table, minted by
        # religion_mechanics.ensure_schema, and a never-booted world must lose
        # this one walk rather than the whole kin block. The word is the
        # circle's own: _family_of files these under "Concubine".
        try:
            for k in _rows(
                "MATCH (k:Character)-[:CONCUBINE_OF]->(c:Character {id: $id}) "
                "RETURN DISTINCT k.id, k.name, k.gender, k.dob, k.roles "
                "ORDER BY k.id", {"id": cid}):
                household.append({
                    "relation": "Concubine", "id": k[0],
                    "name": _kin_name(k[0], k[1], k[2], k[3], k[4])})
        except Exception:
            pass  # table appears with religion_mechanics.ensure_schema
        known_family = household + known_family

    # A stranger's dossier has no name on the cover — just what you can see.
    # A name belongs on the cover only once you KNOW it (spoken or seeded).
    age_true = _age_of(row[2])
    from db.name_knowledge import perceived_npc as _pnpc_d
    # `known=True` under the x-ray: the NAME is most of the fog, and a page
    # headed "A man" with his secrets printed beneath it is a half-lifted mask.
    shown_name = _pnpc_d(_conn, pid, cid, row[1], roles=row[7],
                         gender=row[3], age=age_true, fam_ids=fam_ids,
                         known=(True if debug else None))["name"]

    # Mood is worn on the face — anyone can read it, stranger or friend.
    # Share a room and you read it LIVE; apart, you recall the look they
    # wore when you last laid eyes on them (ambient mood is deterministic
    # per time-block, so the sighting minute recomputes it — no storage).
    mood = None
    if not deceased:
        try:
            import mainref
            _main = mainref.live_main()
            npc_m = {"id": cid, "visible_traits": row[8] or [],
                     "hidden_traits": row[19] or [], "stress": row[4],
                     "outlook": row[22]}
            proom = _get_room(pid) if _get_room else None
            # (A face in the dark is not read live — he recalls the look
            # she last wore in the light, doors WP4.)
            if cid == pid or (proom is not None and _get_room(cid) == proom
                              and not _dark_sight):
                # Live temp_traits (drunk, merry) only for the face seen NOW:
                # a recalled sighting predates them (WP-MOOD).
                mood = {"word": _main.mood_for(dict(npc_m, temp_traits=row[23]),
                                               _main._mood_now(_conn)),
                        "when": "now"}
            else:
                from db.idle_engine import _recall_sighting
                s = _recall_sighting(pid, cid)
                if s:
                    amb = _main.ambient_mood(npc_m, s[1])
                    mood = {"word": _main._stress_band(npc_m) if amb == "neutral" else amb,
                            "when": "last_seen"}
        except Exception:
            mood = None

    # --- BEARING: the states a watcher can see on a body today (drunk,
    # wounded, grieving). Resolved through the ONE reader of the temp_traits
    # column (a JSON string with expiries, not a list): the raw column would
    # show a drunkenness three days gone. Gated on SIGHT or the inner circle,
    # never on public figure: a foreign earl's cups a hundred miles off are
    # not yours to watch. The lord always reads his own.
    bearing = []
    if not deceased and not _dark_sight \
            and (cid == pid or seen_now or (close and tier >= 1)):
        try:
            from db import temp_traits_engine as _tte
            from db import drama_engine as _de_bear
            _now_bear = _de_bear.now_abs(_conn)
            bearing = sorted({str(t.get("trait")) for t in
                              _tte.get_active_temp_traits(_conn, cid, _now_bear)
                              if t.get("trait")})
        except Exception:
            bearing = []

    # --- WHO THEY SERVE: an officer's lord or an attendant's charge is their
    # public station. The council_of and serves_cid columns are read on their
    # own so a missing column costs this chip and nothing else.
    serves = None
    if show_person and cid != pid:
        try:
            _sv = _one("MATCH (c:Character {id: $id}) "
                       "RETURN coalesce(c.council_of, ''), coalesce(c.serves_cid, '')",
                       {"id": cid})
            _c_of = _sv[0] if _sv else ""
            _s_cid = _sv[1] if _sv else ""
            if (_c_of and _c_of != cid) or (_s_cid and _s_cid != cid):
                from db.name_knowledge import perceived_npc as _pnpc_sv
                from db.household_roles import format_dossier_serves
                serves = format_dossier_serves(
                    _conn, pid, cid, row[7], _c_of, _s_cid, _pnpc_sv, fam_ids=fam_ids
                )
        except Exception:
            serves = None

    gentle_born = False
    if show_person and not bool(row[12]):
        try:
            from db.household_roles import is_gentle_born
            gentle_born = bool(is_gentle_born(_conn, cid))
        except Exception:
            gentle_born = False

    # --- A MAN KNOWS HIS OWN HEART, and his own hidden faith. Queried ONLY
    # for the lord's own page; every other page gets null from the server
    # (masking is server-side, never a client decision).
    secret_religion = None
    if cid == pid:
        try:
            from db import religion as _rel_sec
            _srid = _rel_sec.secret_religion_of(_conn, pid)
            if _srid:
                _sname = _rel_sec.name_of(_conn, _srid)
                if _sname and _sname != (religion[0] if religion else None):
                    secret_religion = _sname
        except Exception:
            secret_religion = None

    # --- WHAT YOU REMEMBER: the lord's own life, on his own page only. The
    # memories he holds ABOUT a soul are that soul's page (above); these are
    # his own long-term memories (world-gen, and the parley writer's) and his
    # journal of what he has done in play. Typed on purpose: `plan`,
    # `short_term` and `edge_history` rows also hang off him and are not
    # memories a man would read back.
    own_memories = []
    if cid == pid:
        try:
            _own_rows = _rows(
                "MATCH (c:Character {id: $pid})-[:HAS_MEMORY]->(m:MemoryNode) "
                "WHERE m.memory_type IN ['long_term', 'journal'] "
                "RETURN m.subjective_summary, m.current_date, m.current_time, m.narrative, "
                "m.memory_type "
                "ORDER BY m.current_date DESC, m.current_time DESC, m.id LIMIT 40",
                {"pid": pid})
        except Exception:
            _own_rows = _rows(
                "MATCH (c:Character {id: $pid})-[:HAS_MEMORY]->(m:MemoryNode) "
                "WHERE m.memory_type IN ['long_term', 'journal'] "
                "RETURN m.subjective_summary, m.current_date, m.current_time, "
                "'', m.memory_type "
                "ORDER BY m.current_date DESC, m.current_time DESC, m.id LIMIT 40",
                {"pid": pid})
        for r in _own_rows:
            if not r[0]:
                continue
            _narr = r[3] if len(r) > 3 and r[3] else None
            own_memories.append({
                "summary": r[0],
                "date": _fmt_clock(r[1], r[2])[0] if r[1] else None,
                "narrative": _narr,
                # long_term (a memory) or journal (a thing done in play): the
                # intro slide shows memories only.
                "type": (r[4] if len(r) > 4 else None) or "long_term",
            })

    # --- RELATIONSHIPS: the faces of the bonds the lord KNOWS OF. His own
    # page lists every bond he holds. Another soul's page lists their
    # friendships and rivalries with souls the lord has met (a bond between
    # two strangers is not his to see), and a lover only when the lover is
    # the lord himself -- an affair is a secret, and the secret ledger is the
    # only other door to it.
    relationships = []
    try:
        from db.name_knowledge import perceived_npc as _pnpc_rel
        _seen_rel = set()
        for rel_type, kind in (("IS_LOVER", "lover"), ("IS_FRIEND", "friend"), ("IS_RIVAL", "rival")):
            for r in _rows(
                f"MATCH (a:Character {{id: $id}})-[:{rel_type}]-(b:Character) "
                "WHERE coalesce(b.is_dead, false) = false "
                + ("" if debug else
                   "AND coalesce(b.is_placeholder, false) = false ")
                + "RETURN DISTINCT b.id, b.name, b.gender, b.dob, b.roles ORDER BY b.id",
                {"id": cid}):
                oid = r[0]
                if oid in _seen_rel:
                    continue
                if cid != pid:
                    if kind == "lover" and oid != pid:
                        continue
                    if oid != pid and not _has_met(pid, oid):
                        continue
                _seen_rel.add(oid)
                oname = (p[1] if oid == pid else
                         _pnpc_rel(_conn, pid, oid, r[1], roles=r[4], gender=r[2],
                                   age=_age_of(r[3]), fam_ids=fam_ids)["name"])
                relationships.append({
                    "id": oid, "name": oname, "kind": kind,
                    "portrait": _portrait_view(oid).get("url"),
                })
    except Exception:
        relationships = []

    # HIDDEN TRAITS AS TAGS — dossier only, and never folded into `traits`
    # (those are what anyone can see). On another soul's page: only the traits
    # the lord has been positively told, by a stored quote (strict — a tag never
    # unfurls a whole list the way the ledger row may). On his OWN page: all of
    # his hidden traits, and who has learned each. `row[19]` is the column for
    # both; it is sent for cid == pid ONLY.
    known_hidden_traits = []
    self_hidden = {}
    if cid != pid:
        _held_ht = list(row[19] or [])
        _told_ht = (_fam.disclosed_items(_conn, pid, cid, "hidden_trait",
                                         _held_ht, strict=True)
                    if knows("hidden_trait") else [])
        # ...or a deed the lord knows names it (user, 2026-10-22; see
        # _deed_known_hidden). Kept in the soul's own trait order.
        _deed_why = {}
        _deed_ht = _deed_known_hidden(pid, cid, _held_ht, _deed_why)
        known_hidden_traits = list(dict.fromkeys(
            [t for t in _held_ht if t in _told_ht or t in _deed_ht]
            + [t for t in _deed_ht if t not in _held_ht]))
        # bf1104c W7: a trait known through a deed says HOW at the top of "What you recall"
        # (the intro showed Traitor and nothing of how the lord knew). Once per deed; the
        # sentence is the deed's known line as justice_api renders it. Only what
        # _deed_known_hidden already counts as known - nothing widened.
        try:
            from db import deeds as _deeds_w7
            from db import drama_engine as _de_w7
            import justice_api as _ja_w7
            _w7_namer = _deeds_w7.viewer_namer(_conn, pid)
            _w7_seen, _w7_lines = set(), []
            for _t in known_hidden_traits:
                if _t not in _deed_ht or _t not in _deed_why:
                    continue
                _did, _via = _deed_why[_t]
                if _did in _w7_seen:
                    continue
                _w7_seen.add(_did)
                _deed = _deeds_w7.get(_conn, _did)
                if not _deed:
                    continue
                _line = _ja_w7._clean_sentence(_deeds_w7.render_known(
                    _conn, pid, _deed, _via, _de_w7.now_abs(_conn), when=False, namer=_w7_namer))
                if _line:
                    _w7_lines.append({"summary": _line, "date": None, "narrative": _line})
            memories[:0] = _w7_lines
        except Exception as exc:
            print(f"[dossier] how a hidden trait was learned for {cid} not read: {exc}")
    else:
        _own_hidden = list(row[19] or [])
        self_hidden = {
            "hidden_traits": _own_hidden,
            "hidden_traits_known_by": _hidden_traits_known_by(
                pid, _own_hidden, fam_ids,
                {k for lbl in ("Spouse", "Parent", "Child", "Sibling")
                 for k, _n in fam[lbl]}),
        }

    _app_age_d = age_true
    try:
        from db import vampire as _vamp_d
        _app_age_d = _vamp_d.apparent_age(row[18], age_true)
    except Exception:
        _vamp_d = None
    _age_seen_d = _app_age_d if _app_age_d is not None else age_true
    page = {
        "id": row[0],
        "name": shown_name,
        "tier": tier,
        "relation": relation or relation_word,
        "is_noble": bool(row[12]),
        "gentle_born": gentle_born,
        "standing": "Noble" if bool(row[12]) else ("Gentle-born" if gentle_born else None),
        # Covert roles never leak into a ledger chip.
        "roles": _facade_roles(
            [r for r in (row[7] or []) if r not in ("Shadow", "Contact")],
            cid, _lg, gender=row[3]),
        "titles": titles,
        "heirships": heirships,
        # --- KNOWLEDGE: each line waits for its own fact, and once learned is
        # never un-learned. A rival's birthday is still his birthday.
        # Faith is private until they tell you; a public figure's is realm
        # knowledge (their rites are held in the open).
        "religion": (religion[0] if religion else None)
        if (knows("faith") or (is_public_figure and show_person)) else None,
        # An age you were told is exact; an age you have only guessed at is a guess.
        "age": (age_true if knows("age") else _age_blur(_age_seen_d, cid))
        if show_person else None,
        # A BABE IN ARMS — the one age fact that is never a secret and never
        # blurred: you can SEE that a child is a babe in arms, whether or not
        # anyone has told you her birthday. The page reads this flag rather
        # than the age above (which is deliberately fuzzed for a stranger) to
        # decide whether to withhold the trait chips and the regard bars: she
        # has neither yet, and an empty bar is a lie about her feelings.
        "infant": _is_infant(age_true),
        # The five skills, each known by station or by having seen it at work;
        # foggy bands, never numbers (db/skills.py).
        "skills": ([] if _is_infant(age_true) else _dossier_skills_page(pid, cid)),
        # Jealousy (db/jealousy.py): a feeling-band WORD, never a number, only
        # for one who knows the soul well (inner circle, tier 2) - or oneself.
        "jealousy": (None if (deceased or cid == pid or _is_infant(age_true))
                     else _jealousy_page(pid, cid, tier)),
        # Marital status, behind the family tree's own gate (_marital_page).
        "marital": (None if (deceased or _is_infant(age_true)) else _marital_page(
            pid, cid, fam_ids, knows("kin"), is_public_figure, tier,
            bool(titles), debug)),
        "birthday": _fmt_birthday(row[2]) if (knows("birthday") and row[2]) else None,
        "gender": row[3],
        # A pregnancy is not a fact on a page — it is a thing that begins to
        # SHOW. Before the quickening she does not know it herself, so nobody
        # else may read it here; after, it is plain to anyone who has laid eyes
        # on her. (lifecycle owns the reckoning; this only asks.)
        "pregnancy": _pregnancy_view(cid, badges, tier, is_public_figure, deceased),
        # What you can SEE is gated like the rest of the body — and a THIN soul
        # has no written prose at all, so the rolled body stands in for it
        # (2026-09-10: a handmaid's card opened blank). The client draws
        # `appearance`, never `physique`, so the fallback has to happen here.
        "appearance": ((row[9] or None) or (physique_mod.describe_physique(
            physique_mod.get_physique(row[18]), row[3], _age_seen_d,
            cid=row[0], physical_traits=(row[17] or []),
            hidden_traits=(row[19] or [])) or None))
        if show_person else None,
        # The painted face — and, when there isn't one yet, WHY. A met soul waits
        # for the painters (who work while the lord sleeps); a stranger has no
        # portrait at all, because a portrait is your memory of a face and you
        # have never seen theirs. The client would otherwise have to divine all
        # this from a 404.
        "portrait": _portrait_view(cid),
        # The chronicler's opening-slide sketch, if this soul had one (kin or the
        # lord's own council). The client fetches the prose on demand from the
        # 'i' button; here we only say whether the button belongs, and which slide.
        "intro_aspect": _intro_aspect_written(cid, pid, relation),
        # A thin soul has no authored dress either: the station's preset garb
        # (the same sentence the painter dresses them in) stands in.
        # ...and what she wears TODAY is sight: blank while he cannot see
        # her (doors WP4).
        "clothing": ((row[11] or None) or _preset_clothing(row))
        if (show_person and not _dark_sight) else None,
        # (personality_description stays server-side: it scripts the AI's
        # speech, it is not something you can SEE about a person. The key
        # itself was dropped from the payload on 2026-09-05; it was always
        # null and nothing read it.)
        "traits": (row[8] or []) if knows("trait") else [],
        # What the body shows is visible to anyone who has looked at them.
        "physical_traits": (row[17] or []) if show_person else [],
        # The rolled body as one plain line — a look, not a ledger.
        # cid + physical_traits: the cid lets a pre-face-fields sheet derive one,
        # and the traits keep a Homely/Hideous soul from being handed rolled
        # face marks on top of the flaws that already describe their face.
        "physique": (physique_mod.describe_physique(
            physique_mod.get_physique(row[18]), row[3], _age_seen_d,
            cid=row[0], physical_traits=(row[17] or []),
            hidden_traits=(row[19] or []))
            if show_person else None),
        # The same body as labelled rows, for the Appearance section's "in
        # full" list (user, 2026-10-22). Behind the same sight gate.
        "physique_rows": (physique_mod.physique_rows(
            physique_mod.get_physique(row[18]), row[3], _age_seen_d,
            cid=row[0], physical_traits=(row[17] or []),
            hidden_traits=(row[19] or []))
            if show_person else []),
        # A body is READ, never audited — words for everyone, including the
        # lord's own kin and council. These used to hand the raw 0-100 integers
        # to anyone with ledger access, and `access` is true for every blood
        # relative and every sworn officer, i.e. the whole intro cast: clicking
        # the spymaster printed "Stress 47" on a page where every other
        # subjective quantity is blurred on purpose (regard through
        # relationship_text so the score never reaches the client at all, age
        # through _age_blur, coin through fmt_lsd). Ledger access is for gold
        # and levies — what a man will show you in his accounts, not what you
        # can tell from his face. Health and bearing are the only game numbers
        # that ever leaked raw; now they don't.
        "stress": _stress_word(row[4]) if show_person else None,
        "health": _health_word(row[13]) if show_person else None,
        "piety": _piety_word(row[24]) if show_person else None,
        "piety_word": _piety_word(row[24]) if show_person else None,
        # The sum, not the sum AND a word for the sum. describe_money() appends
        # a band ("£8 12s 5d (a princely purse)") which is written for the LLM's
        # ear — on a page that already has the number it is a third line of wrap
        # saying nothing new. The band still rides the prompts; it just does not
        # ride the ledger.
        # NO ONE ELSE'S COIN (cases C2b-1, user 11-22: "you shouldn't be able
        # to see someone else's purse from a dossier, it might give away if
        # someone is skimming"). His own purse, exactly; anyone else's is what
        # their clothes look like they cost (the card labels it Dress), however
        # warm the bond - coin is found in a strongbox, or told, not read here.
        "gold": (finance_model.fmt_lsd(row[5] or 0) if (cid == pid or debug)
                 else ((_dress_words(_conn, cid) or None)
                       if (show_person and not _dark_sight) else None)),
        # (Dress is sight, like `clothing`: nothing for a soul never seen, or
        # in the dark; nothing for one with no clothes on - a card never says
        # "nothing remarkable" of the naked.)
        "military_strength": row[6] if show_ledger else _fig_words[1],
        # --- The intimate things: only ever DISCLOSED, never given by station,
        # birth or promotion. The secret has had no path to the player until now.
        # A MAN KNOWS HIS OWN HEART. `known` is already every fact when the
        # lord reads himself (above) — but this blanked the rows anyway, so
        # his own secret, hidden traits and old wound were the one thing the
        # dossier would not tell him. He could be carrying something that
        # shapes every scene he is in and only learn it from the debug dump.
        # The two rows BELOW stay self-blank on purpose: `facts` and `claims`
        # are the ledger of HOW he came to know a thing, and there is no such
        # story for knowing yourself.
        "soul_rows": _soul_rows(pid, cid, knows),
        # Hidden traits the lord has learned of THIS soul, as tags (strict).
        "known_hidden_traits": known_hidden_traits,
        # Own page only: `hidden_traits` and `hidden_traits_known_by`.
        **self_hidden,
        # The ledger itself: what you know, how you came to know it, and when.
        "facts": _fam.fact_rows(_conn, pid, cid) if cid != pid else [],
        "facts_total": len(_fam.FACTS),
        # What is still there to find out (user, 2026-10-18: "so players know
        # what to try and find out") — the keys, in the ledger's own order.
        # Under debug the profile fog lifts, but missing facts stay what has
        # not genuinely been learned (user, 2026-10-19).
        "facts_missing": [k for k in _fam.FACTS if k not in learned] if cid != pid else [],
        # What you were TOLD — which may be a lie, and is never knowledge.
        "claims": _fam.claims_of(_conn, pid, cid) if cid != pid else [],
        "their_regard_bars": regard_bar_rows,
        "badges": badges,
        "location": location,
        "mood": mood,
        "family": known_family,
        "memories": memories,
        "own_memories": own_memories,
        "relationships": relationships,
        "bearing": bearing,
        "serves": serves,
        "secret_religion": secret_religion,
        "items": items,
        "rumors": rumors,
        "deceased": deceased,
        "died_on": died_on,
        "cause_of_death": cause_of_death,
        # The player's own mark, not knowledge about them — absent on your
        # own page (you cannot be your own favourite).
        "starred": bool(row[20]) if cid != pid else None,
    }
    try:
        from db import town_rites as _tr_dos
        _gp_ids = _tr_dos.godparents_of(_conn, cid) or []
        _gp_rows = _rows("MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.name ORDER BY c.name, c.id",
                         {"ids": _gp_ids}) if _gp_ids else []
        page["godparents"] = [{"id": r[0], "name": r[1]} for r in _gp_rows]
        _gc_raw = _tr_dos.godchildren_of(_conn, cid) if hasattr(_tr_dos, "godchildren_of") else []
        page["godchildren"] = [{"id": x["id"], "name": x["name"]} for x in (_gc_raw or []) if x.get("id")]
    except Exception:
        page["godparents"], page["godchildren"] = [], []
    # LEGITIMISE: on the lord's own baseborn child only, what the clergy's
    # favour would cost and why it would be refused (religion_mechanics owns
    # the gates). The key is ABSENT on every other page, never null, so the
    # page the readers above assert does not move by a byte.
    try:
        from db.religion_mechanics import legitimize_offer
        _legit = legitimize_offer(_conn, pid, cid)
    except Exception as exc:
        print(f"[dossier] legitimise offer skipped: {exc}")
        _legit = None
    if _legit is not None:
        page["legitimize"] = _legit
    # SIRE / CHILDE LINEAGE (Predators & Shadows): gated strictly on self,
    # debug, or confirmed Vampire knowledge (handshake.knows_vampire / KNOWS_DEED).
    # For other characters (not self/debug), filter sire, childer, turned_age,
    # and inherited/dormant flags to only facts the player actually knows (no oracle).
    try:
        from db import handshake as _hs_sr
        _full_sire = (cid == pid or debug)
        if _vamp_d is not None and (
                _full_sire or _hs_sr.knows_vampire(_conn, pid, cid)):
            _si = _vamp_d.sire_info(_conn, cid)
            if _si:
                def _knows_turning(_sire_id, _childe_id):
                    if _full_sire or pid in (_sire_id, _childe_id):
                        return True
                    if not _sire_id or not _childe_id:
                        return False
                    try:
                        from db import deeds as _dd_sr
                        _wc_sr = _dd_sr.has_word_cols(_conn)
                        _tr_rows = _rows(
                            "MATCH (p:Character {id: $p})-[r:KNOWS_DEED]->(d:Deed)"
                            "<-[iv:INVOLVED_IN]-(s:Character {id: $s}) "
                            "WHERE d.kind = 'bite' AND d.victim_id = $v AND iv.role = 'actor' "
                            "RETURN coalesce(d.facts, ''), coalesce(r.via, ''), "
                            + ("coalesce(r.belief, '')" if _wc_sr else "''"),
                            {"p": pid, "s": _sire_id, "v": _childe_id})
                        for _f_s, _via_s, _bel_s in _tr_rows:
                            if _via_s in ("claimed", "saw_unknown", "told_unknown"):
                                continue
                            if _bel_s == "disbelieved":
                                continue
                            if "turned" in str(_f_s or "").lower():
                                return True
                    except Exception:
                        pass
                    return False

                _sire_ok = _full_sire or _knows_turning(_si.get("sire_cid"), cid)
                _age_ok = _full_sire or knows("age")
                _childer_out = [
                    {"cid": c.get("cid"), "name": c.get("name", ""),
                     **({"turned_day": c["turned_day"]}
                        if c.get("turned_day") is not None else {})}
                    for c in (_si.get("childes") or ())
                    if _full_sire or _knows_turning(cid, c.get("cid"))
                ]
                page["sire_info"] = {
                    "sire_cid": _si.get("sire_cid") if _sire_ok else None,
                    "sire_name": _si.get("sire_name") if _sire_ok else None,
                    "turned_by": _si.get("turned_by") if _sire_ok else None,
                    "turned_day": _si.get("turned_day") if (_sire_ok or _age_ok) else None,
                    "turned_age": _si.get("turned_age") if _age_ok else None,
                    "apparent_age": _app_age_d,
                    "childer": _childer_out,
                    "inherited": bool(
                        _full_sire and not _si.get("sire_cid") and not _si.get("turned_by")
                        and (_si.get("dormant") or _vamp_d.is_vampire(row[19]))),
                    "dormant": bool(_full_sire and _si.get("dormant")),
                }
    except Exception as exc:
        print(f"[dossier] sire_info skipped: {exc}")
    # TRUE FATHER (paternity epic): only when the lord KNOWS this soul's Secret
    # Child deed (not disbelieved). A suspicion names no one; a known sire is
    # named as the lord would name him. ABSENT, never null, everywhere else.
    try:
        from db import paternity as _pat, deeds as _dd
        # Only while the blood and the law DIFFER (a SIRED edge stands): an
        # acknowledged or legitimised child's sire is already its father.
        _tf_s = _one("MATCH (s:Character)-[r:SIRED]->(c:Character {id: $c}) "
                     "RETURN s.id, r.deed_id ORDER BY s.id LIMIT 1", {"c": cid})
        _tf_did = ((_tf_s[1] or "") if _tf_s else "") or (
            _pat._deed_of_child(_conn, cid) if _tf_s else "")
        if _tf_s and _tf_did:
            _tf_k = _one("MATCH (p:Character {id: $p})-[r:KNOWS_DEED]->"
                                "(d:Deed {id: $d}) RETURN r.via, coalesce(r.belief, '')",
                         {"p": pid, "d": _tf_did})
            if _tf_k and _dd.belief_of(_tf_k[0], _tf_k[1]) != "disbelieved":
                _tf_sire = next((c for c, r in _dd.involved(_conn, _tf_did)
                                 if r == "actor"), "") or (_tf_s[0] or "")
                _tf_masked = (_tf_k[0] or "") in ("saw_unknown", "told_unknown",
                                                  "pieced_unknown")
                _tf_name = "" if (_tf_masked or not _tf_sire) else                     (_dd.viewer_namer(_conn, pid)(_tf_sire) or "")
                _tf_named_father = bool(_one(
                    "MATCH (f:Character)-[:IS_PARENT_OF]->(c:Character {id: $c}) "
                    "WHERE f.gender = 'Male' RETURN f.id ORDER BY f.id LIMIT 1",
                    {"c": cid}))
                page["true_father"] = {
                    "cid": "" if _tf_masked else _tf_sire,
                    "name": _tf_name,
                    "named_father": _tf_named_father,
                    "suspected": _dd.belief_of(_tf_k[0], _tf_k[1]) == "heard",
                }
    except Exception as exc:
        print(f"[dossier] true father skipped: {exc}")
    # INTRIGUE badges (Epic C5): only what the lord knows of his own schemes and this soul. ABSENT, never null
    # or {}, when no plot of his touches the soul.
    if cid != pid and not deceased:
        try:
            from db import plot_schemes as _ps_dos
            _ibadges = _ps_dos.dossier_intrigue_badges(_conn, pid, cid)
            if _ibadges:
                page["intrigue"] = _ibadges
        except Exception as exc:
            print(f"[dossier] intrigue badges skipped: {exc}")
    # CONCERNS (scarcity v2.14 #4, db/soul_spend.py): what this soul is saving for and what he could not
    # get last month ("there is no wine to be had"). It is the soul's own purse and ledger, so it opens
    # with the ledger (show_ledger: kin, council, courtiers at the seat, a warm bond). ABSENT, never null,
    # when there is nothing to say. Fixed narration, noun phrases.
    if cid != pid and not deceased and show_ledger:
        try:
            from db import finance_engine as _fe_conc
            from db import soul_spend as _ss_conc
            _conc = _ss_conc.concerns_of(_fe_conc._load_state(_conn), cid)
        except Exception as exc:
            print(f"[dossier] concerns skipped: {exc}")
            _conc = None
        if _conc:
            page["concerns"] = _conc
    # A MANOR (scarcity v2.19 C1, petitions.grant_manor): a house bought of the lord, with a courtesy style.
    # A public honour - shown on any dossier the lord can open. ABSENT when there is none.
    if not deceased:
        try:
            from db import petitions as _pt_mn
            _mn = _pt_mn.manor_of(_conn, cid)
            if _mn:
                page["manor"] = {"name": str(_mn.get("name") or ""), "style": _pt_mn.style_of(_conn, cid) or ""}
        except Exception as exc:
            print(f"[dossier] manor skipped: {exc}")
    # DEEDS (Deeds window, 2026-10-20): the dossier carries no deeds block any
    # more - a Deeds button opens the window filtered to this soul. All the page
    # sends is HOW MANY deeds about them the lord knows (the window's own
    # renderable set, deeds_api), so the button can disable at 0.
    if cid != pid:
        try:
            import justice_api
            import deeds_api
            if justice_api._conn is None:
                justice_api.configure(_conn)
            _dk, _pr = deeds_api.dossier_deeds(_conn, pid, cid)     # one build feeds both
            page["deeds_known"] = int(_dk)
            if _pr:
                page["public_record"] = _pr
        except Exception as exc:
            print(f"[dossier] deeds count skipped: {exc}")
            page["deeds_known"] = 0
        # INFAMY (C9): what the lord has HEARD of this soul's shameful, unabsolved
        # deeds, as a word ("talked of", "of ill repute", "notorious"). A read,
        # never stored; ABSENT when there is nothing to say.
        try:
            from db import deeds as _deeds_inf
            _inf = _deeds_inf.infamy_word_of(_conn, pid, cid)
        except Exception as exc:
            print(f"[dossier] infamy skipped: {exc}")
            _inf = ""
        if _inf:
            page["infamy_word"] = _inf
    else:
        # HIS OWN RECORD (11-29): the dooms spoken over the lord himself (a shire's, a pardon) show on
        # his own dossier too - the public record ONLY; the deeds count and infamy stay for others.
        try:
            import justice_api
            import deeds_api
            if justice_api._conn is None:
                justice_api.configure(_conn)
            _pr = deeds_api.public_record(_conn, pid, pid)
            if _pr:
                page["public_record"] = _pr
        except Exception as exc:
            print(f"[dossier] own record skipped: {exc}")
    if cid != pid and not deceased:
        try:
            from db import knights_make as _km_sk
            from db import seekers as _sk_dos
            _s_info = _sk_dos.seeking_service_info(_conn, cid, viewer_cid=pid)
            if _s_info is not None and (show_person or _s_info.get("at_player_court")):
                if page["serves"] is None:
                    page["serves"] = (
                        "Under guest-right" if _s_info.get("guest_right") else "Seeking service"
                    )
                page["seeking_service"] = True
                if _s_info.get("at_player_court"):
                    _fee_d = 0
                    if _s_info.get("is_knight"):
                        try:
                            _d_mk, _mk = _km_sk._load_make_state(_conn)
                            _orec = (_mk.get("offers") or {}).get(cid) or {}
                            _locked = int(_orec.get("fee") or 0) if isinstance(_orec, dict) else 0
                            _fee_d = _locked if _locked > 0 else int(_km_sk.hedge_knight_fee_for(_conn, pid, cid))
                        except Exception:
                            _fee_d = int(_km_sk.hedge_knight_fee_for(_conn, pid, cid))
                    page["seeker_court"] = {
                        "offer_state": _s_info["offer_state"],
                        "is_knight": _s_info["is_knight"],
                        "fee_d": _fee_d,
                        "can_hire": _s_info["can_hire"],
                        "can_refuse": _s_info["can_refuse"],
                        "asking_guest_right": _s_info["asking_guest_right"],
                        "guest_right": _s_info["guest_right"],
                        "guest_right_until_day": _s_info["guest_right_until_day"],
                        "plea": _s_info["guest_right_plea"],
                    }
        except Exception as exc:
            print(f"[dossier] seeker info skipped: {exc}")
    # THE LORD'S OWN PAGE shows what others' hide (bug inbox 10-21): his own
    # sexuality, voice, personality, goals and admired values. Present ONLY
    # when the page is his own - every other page carries no such key.
    if cid == pid:
        try:
            _ss = _one("MATCH (c:Character {id: $id}) RETURN c.sexuality, "
                       "c.voice_profile, c.personality_description, "
                       "c.goals, c.values", {"id": cid})
            if _ss:
                page["self_sheet"] = {
                    "sexuality": _ss[0] or None,
                    "voice": _ss[1] or None,
                    "personality": _ss[2] or None,
                    "goals": [str(g) for g in (_ss[3] or [])],
                    "values": [str(v) for v in (_ss[4] or [])],
                }
        except Exception as exc:
            print(f"[dossier] self sheet skipped: {exc}")
        try:
            from db import conditions as _cond_self
            page["condition_line"] = _cond_self.self_line(
                _cond_self.conditions_of(_conn, pid))
        except Exception as exc:
            print(f"[dossier] condition_line skipped: {exc}")
            page["condition_line"] = ""
    return page


# --------------------------------------------------------------------------
# The timeline — /api/character/{cid}/timeline
#
# THE YEARS OF A SOUL, AS THE LORD MAY KNOW THEM. Everything here is dated
# and already knowable by some other page: the life facts the dossier shows
# (a birth once the birthday is learned, the dead and their years, the
# children), the memories the lord holds, and the turning points the pair
# engine wrote into each shared history (MemoryNode.moments — the stage-1
# `defining_moments`, each a title carrying its year). Nothing private to
# another soul is read: their own long-term memories are the inside of a
# person and have no door onto this page.

_YEAR_RE = None


def _year_in(text):
    global _YEAR_RE
    import re as _re
    if _YEAR_RE is None:
        _YEAR_RE = _re.compile(r"\b(1[0-9]{3})\b")
    m = _YEAR_RE.search(str(text or ""))
    return int(m.group(1)) if m else None


def _tl_label(d):
    """'June 1064' for a date; the year alone is passed through by callers."""
    if isinstance(d, datetime.datetime):
        d = d.date()
    try:
        return f"{_MONTHS[d.month - 1]} {d.year}"
    except Exception:
        return str(d)


# THE WEDDING DAY IS NO LONGER RECKONED HERE. `_wedding_day` lived on this
# page and nowhere else could see it, so the graph still had no wedding and
# every other lane — the dialogue prompt, the pair engine, the chronicle —
# went without one. The rule moved to db/life_facts.wedding_day, unchanged,
# and the day it deals is STAMPED onto the marriage edge by the world doctor
# and by the forge. This page now reads that stamp like any other fact.


def _tl_entry(entries, *, year, date=None, title, body=None, kind, about=None):
    if year is None and date is None:
        return
    if year is None:
        year = date.year
    entries.append({
        "year": int(year),
        "date": (str(date.date() if isinstance(date, datetime.datetime) else date)
                 if date else None),
        "label": _tl_label(date) if date else str(year),
        "title": title,
        "body": body or None,
        "kind": kind,
        "about": about,
    })


@router.get("/api/character/{cid}/timeline")
def character_timeline(cid: str):
    p = _player()
    pid = p[0]
    fam = _family_of(pid)
    fam_ids = _family_ids(fam)
    own = cid == pid

    row = _one(
        "MATCH (c:Character {id: $id}) RETURN c.id, c.name, c.dob, c.gender, "
        "c.roles, coalesce(c.is_noble, false), coalesce(c.is_dead, false), "
        "c.died_on, c.death_cause",
        {"id": cid})
    if not row:
        raise HTTPException(status_code=404, detail="Character not found")
    name, dob, gender, roles = row[1], row[2], row[3], (row[4] or [])
    titles = [r[0] for r in _rows(
        "MATCH (c:Character {id: $id})-[:HOLDS_TITLE]->(t:TitleNode) RETURN DISTINCT t.name",
        {"id": cid})]
    is_public_figure = bool(row[5]) or bool(titles)
    tier = _tier_of(pid, cid, fam_ids)
    relation = None
    for label, members in fam.items():
        if any(m[0] == cid for m in members):
            relation = label
    if relation == "Betrothed":
        relation = None         # a promise is not kinship (Argon F1)
    from db import familiarity as _fam
    known = _fam.learned_facts(_conn, pid, cid) if not own else set(_fam.FACTS)
    from db.name_knowledge import perceived_npc as _pnpc_t
    shown_name = _pnpc_t(_conn, pid, cid, name, roles=roles, gender=gender,
                         age=_age_of(dob), fam_ids=fam_ids)["name"] if not own else name

    entries = []

    # 1. LIFE — the dated facts, from the ONE reckoning (db/life_facts.py).
    #    Born; each marriage, on the day now stamped on the edge; each child's
    #    birth; each death in the house, with its year and its cause. The same
    #    gates as before, and they live inside `facts_of` so the dialogue
    #    prompt and this page can never disagree about what may be said: a
    #    birth is a fact the lord must have LEARNED (a blurred age is not a
    #    year), the kin block opens on the dossier's own rule, the dead are
    #    public and a living relative's NAME needs real familiarity.
    #
    #    The knowledge this endpoint has already computed is handed over
    #    rather than computed a second time.
    _g_date, _gt, _gd, _gc = _game_clock()
    try:
        from db import life_facts as _life_facts
        _facts = _life_facts.facts_of(
            _conn, cid, game_date=_g_date,
            viewer=(None if own else pid),
            viewer_ctx=(None if own else {
                "fam_ids": fam_ids,
                "known": known,
                "tier": tier,
                "relation": bool(relation),
                "is_public_figure": is_public_figure,
            }))
    except Exception:
        _facts = []
    for _f in _facts:
        _tl_entry(entries, year=_f["year"], date=_f["date"],
                  title=(_f["title_second"] if own else _f["title_third"]),
                  kind="life")

    # 2. WHAT THE LORD REMEMBERS. His own page: his own dated memories. Any
    #    other page: the dated memories he holds about that soul.
    if own:
        mem_q = ("MATCH (c:Character {id: $pid})-[:HAS_MEMORY]->(m:MemoryNode) "
                 "WHERE m.memory_type IN ['long_term', 'journal'] ")
        params = {"pid": pid}
    else:
        mem_q = ("MATCH (c:Character {id: $pid})-[:HAS_MEMORY]->(m:MemoryNode)"
                 "-[:ABOUT_CHARACTER]->(o:Character {id: $cid}) "
                 "WHERE m.memory_type IN ['long_term', 'journal'] ")
        params = {"pid": pid, "cid": cid}
    try:
        mrows = _rows(mem_q + "RETURN m.subjective_summary, m.current_date, m.memory_type, "
                      "m.narrative ORDER BY m.current_date, m.id LIMIT 200", params)
    except Exception:
        mrows = _rows(mem_q + "RETURN m.subjective_summary, m.current_date, m.memory_type "
                      "ORDER BY m.current_date, m.id LIMIT 200", params)
    for m in mrows:
        if not m[0] or not m[1]:
            continue
        narr = m[3] if len(m) > 3 and m[3] else None
        _tl_entry(entries, date=m[1], year=None, title=m[0],
                  body=(narr if narr and narr != m[0] else None),
                  kind=("journal" if m[2] == "journal" else "memory"),
                  about=(None if own else {"id": cid, "name": shown_name}))

    # 3. THE TURNING POINTS of every shared history the lord holds — all of
    #    them on his own page, the one with this soul on theirs. `moments`
    #    is a lazy column (write_edge_memories stamps it); a world forged
    #    before it simply has none.
    try:
        if own:
            mo_rows = _rows(
                "MATCH (c:Character {id: $pid})-[:HAS_MEMORY]->(m:MemoryNode {memory_type: 'edge_history'})"
                "-[:ABOUT_CHARACTER]->(o:Character) "
                "RETURN m.moments, o.id, o.name, o.gender, o.dob, o.roles ORDER BY o.id, m.id",
                {"pid": pid})
        else:
            mo_rows = _rows(
                "MATCH (c:Character {id: $pid})-[:HAS_MEMORY]->(m:MemoryNode {memory_type: 'edge_history'})"
                "-[:ABOUT_CHARACTER]->(o:Character {id: $cid}) "
                "RETURN m.moments, o.id, o.name, o.gender, o.dob, o.roles ORDER BY o.id, m.id",
                {"pid": pid, "cid": cid})
    except Exception:
        mo_rows = []
    seen_moments = set()
    for mo in mo_rows:
        if not mo[0]:
            continue
        try:
            moments = json.loads(mo[0])
        except Exception:
            continue
        if isinstance(moments, str):
            moments = [moments]
        oname = (_pnpc_t(_conn, pid, mo[1], mo[2], roles=mo[5], gender=mo[3],
                         age=_age_of(mo[4]), fam_ids=fam_ids)["name"]
                 if own else shown_name)
        for t in moments or []:
            if not isinstance(t, str) or not t.strip():
                continue
            yr = _year_in(t)
            if yr is None or (mo[1], t) in seen_moments:
                continue
            seen_moments.add((mo[1], t))
            _tl_entry(entries, year=yr, title=t.strip(), kind="moment",
                      about={"id": mo[1], "name": oname})

    # 4. BONDS the lord is party to, with the year the dice dealt them. His
    #    own secret store names the partner and the `since`; on another
    #    soul's page only a secret the lord already SHARES is read (its
    #    `with` is him), so nothing is told that the dossier would not.
    try:
        holder = pid if own else cid
        for e in _secrets.read(_conn, holder):   # Deeds (db/deeds.py)
            wid, since = e.get("with"), e.get("since")
            if not wid or not since:
                continue
            if not own and wid != pid:
                continue
            other = _one("MATCH (o:Character {id: $id}) RETURN o.name, o.gender, o.dob, o.roles",
                         {"id": wid})
            if not other:
                continue
            oname = other[0]
            if own and wid != pid:
                oname = _pnpc_t(_conn, pid, wid, other[0], roles=other[3], gender=other[1],
                                age=_age_of(other[2]), fam_ids=fam_ids)["name"]
            title = (f"You take {oname} as a lover, in secret"
                     if own else f"Takes you as a lover, in secret")
            _tl_entry(entries, year=int(since), title=title, kind="bond",
                      about={"id": wid, "name": oname})
    except Exception:
        pass

    entries.sort(key=lambda e: (e["year"], e["date"] or "", e["kind"], e["title"]))
    return {"name": shown_name, "entries": entries}


# --------------------------------------------------------------------------
# The family tree — /api/character/{cid}/tree
# --------------------------------------------------------------------------
# Two generations either side of any soul's dossier, wearing the same fog the
# dossier's kin block already wears. The tree is VEILED unless the lord has
# LEARNED this soul's kin, is kin himself, or the soul is a public figure he
# has at least met. Inside an open tree a relative appears only if the lord
# knows OF them — his own blood, or a face he has met, or a name he can put to
# them. NOBILITY IS NOT KNOWLEDGE OF A PERSON: a countess three counties off
# whom he has never heard of is still a stranger, so an unknown relative is
# OMITTED rather than shaped. Anything hanging off an omitted card goes with
# it — the chain breaks on purpose, because a grandmother whose child you do
# not know of is not a card you can place.
#
# Everything below is NEW and additive. /api/player/circle/family, _family_of,
# _circle_row and character_dossier are untouched: six readers (circle_probe
# among them) assert their output byte for byte.

_TREE_PARENTS_Q = (
    "MATCH (a:Character)-[:IS_CHILD_OF]->(b:Character) "
    "WHERE a.id IN $ids RETURN DISTINCT a.id, b.id",
    "MATCH (b:Character)-[:IS_PARENT_OF]->(a:Character) "
    "WHERE a.id IN $ids RETURN DISTINCT a.id, b.id",
)
_TREE_CHILDREN_Q = (
    "MATCH (a:Character)-[:IS_PARENT_OF]->(b:Character) "
    "WHERE a.id IN $ids RETURN DISTINCT a.id, b.id",
    "MATCH (b:Character)-[:IS_CHILD_OF]->(a:Character) "
    "WHERE a.id IN $ids RETURN DISTINCT a.id, b.id",
)
_TREE_SIBLINGS_Q = (
    "MATCH (a:Character)-[:IS_CHILD_OF]->(p:Character)"
    "<-[:IS_CHILD_OF]-(b:Character) "
    "WHERE a.id IN $ids RETURN DISTINCT a.id, b.id",
    "MATCH (p:Character)-[:IS_PARENT_OF]->(a:Character), "
    "(p)-[:IS_PARENT_OF]->(b:Character) "
    "WHERE a.id IN $ids RETURN DISTINCT a.id, b.id",
)
_TREE_SPOUSES_Q = (
    "MATCH (a:Character)-[:MARRIED_TO]-(b:Character) "
    "WHERE a.id IN $ids RETURN DISTINCT a.id, b.id",
)
_TREE_WIDOWS_Q = (
    "MATCH (a:Character)-[:WIDOW_OF]-(b:Character) "
    "WHERE a.id IN $ids RETURN DISTINCT a.id, b.id",
)
_TREE_CONCUBINES_Q = (
    "MATCH (b:Character)-[:CONCUBINE_OF]->(a:Character) "
    "WHERE a.id IN $ids RETURN DISTINCT a.id, b.id",
)
_TREE_PATRON_Q = (
    "MATCH (a:Character)-[:CONCUBINE_OF]->(b:Character) "
    "WHERE a.id IN $ids RETURN DISTINCT a.id, b.id",
)
_TREE_BETROTHED_Q = (
    "MATCH (a:Character)-[:BETROTHED_TO]-(b:Character) "
    "WHERE a.id IN $ids RETURN DISTINCT a.id, b.id",
)

# The cards that hang STRAIGHT off the root and cross no marriage into another
# house — all a public figure's house shape may show to a man who has merely
# met him. No in-laws, no second generation.
_TREE_ONE_HOP = ("parent", "spouse", "widow", "concubine", "patron",
                 "betrothed", "sibling", "child")


def _tree_edges(queries, ids):
    """(anchor_id, other_id) pairs — one flat query per edge convention.

    BOTH conventions are walked because the graph carries both: IS_CHILD_OF
    and IS_PARENT_OF are written by different engines and the readers are
    split (see _family_of). Each query is guarded on its OWN, because
    WIDOW_OF, CONCUBINE_OF and BETROTHED_TO are LAZY tables (death_engine /
    religion_mechanics mint them at boot) — a world that has never booted must
    lose that one walk, not the whole tree.
    """
    ids = [i for i in dict.fromkeys(ids) if i]
    out = []
    if not ids:
        return out
    for q in queries:
        try:
            for r in _rows(q, {"ids": ids}):
                if r[0] and r[1] and r[0] != r[1]:
                    out.append((r[0], r[1]))
        except Exception:
            pass
    return out


def _tree_attrs(ids):
    """id -> (name, gender, dob, deceased, is_noble, roles, dynasty, died_on)."""
    ids = [i for i in dict.fromkeys(ids) if i]
    if not ids:
        return {}
    base = ("MATCH (c:Character) WHERE c.id IN $ids "
            "RETURN c.id, c.name, c.gender, c.dob, "
            "coalesce(c.is_dead, false), c.is_noble, c.roles")
    try:
        rows = _rows(base + ", c.dynasty", {"ids": ids})
    except Exception:
        # A world older than the dynasty column loses the HOUSE LABEL and
        # nothing else — never the rest of the row, which is how a blanket
        # fallback once silently dropped four fields from every payload.
        rows = [tuple(r) + (None,) for r in _rows(base, {"ids": ids})]
    died_map = {}
    try:
        for r in _rows("MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.died_on", {"ids": ids}):
            if r[0]:
                died_map[r[0]] = r[1]
    except Exception:
        died_map = {}
    return {r[0]: (r[1], r[2], r[3], bool(r[4]), bool(r[5]), r[6] or [], r[7], died_map.get(r[0]))
            for r in rows}


def _tree_known_of(pid, kid, fam_ids, met, named):
    """The lord's rule: a relative is on the tree only if he knows OF them —
    his own kin, a face he has met, or a name he can put to them."""
    if kid == pid or kid in fam_ids or kid in met:
        return True
    if named is None:
        return True  # KNOWS_NAME unreachable — fail open, as _knows_name_safe does
    return kid in named


ARMS_MAX_IDS = 200


def _arms_entry(house, spec):
    from db import heraldry as _H
    return {"house": house, "arms": spec, "blazon": _H.blazon(spec),
            "words": _H.plain_words(spec)}


@router.get("/api/arms")
def arms_lookup(ids: str = "", titles: str = "", declared: str = "", seal: str = ""):
    """The arms behind faces and titles (heraldry plan D4), for the client's
    batched lookup: `ids`, `declared` and `titles` are comma-separated.

    READ-ONLY (the reader connection): a house with no arms yet is simply
    absent - it is minted by the boot/midnight pass, never here.

    A soul's arms say his house, so they follow the rule the room uses for
    his NAME (main /api/room: a person is named only when the lord has MET
    him and KNOWS his name - heraldry tells you the county has a Count
    Aldric, not which hooded figure he is). So, for a FACE (`ids`): the
    lord himself, his own kin (a child born in play has no KNOWS_NAME yet),
    or one he has met and can name. For a DECLARED soul (`declared`: a
    letter's seal, a ruler on the Rulers roll - contexts that already name
    him): one he can name, or any title holder (the roll names every holder).
    Never a masked figure (name_knowledge masks, main.identity_masked: a dark
    shape keeps his house to himself). Titles' arms are public. `named_set`
    None (the table unreachable) fails open, as knows_name does.

    A SEAL (`seal`: a signed letter's wax - the client sends none for an
    unsigned one) shows its arms to ANYONE who holds the letter, as wax does:
    the device is there whether or not he knows whose it is. Only the HOUSE
    is withheld (blank) until he can name the writer or the writer holds a
    title - he sees a red seal with a lion on it, not "House de Lacy"."""
    from db import heraldry_store as _hs
    from db import name_knowledge as _nk
    from db import bulk_reads as _bulk
    rc = _reader_conn()
    pid = _player()[0]
    face = [c for c in dict.fromkeys((ids or "").split(",")) if c][:ARMS_MAX_IDS]
    decl = [c for c in dict.fromkeys((declared or "").split(",")) if c][:ARMS_MAX_IDS]
    seals = [c for c in dict.fromkeys((seal or "").split(",")) if c][:ARMS_MAX_IDS]
    want = list(dict.fromkeys(face + decl + seals))
    people, declared_out, seal_out = {}, {}, {}
    if want:
        named = _nk.named_set(rc, pid)
        try:
            kin = _family_ids(_family_of(pid))
        except Exception:
            kin = set()
        try:
            met = _bulk.met_set(rc, pid, face) if face else set()
        except Exception:
            met = set()
        titled = set()
        if decl or seals:
            try:
                res = rc.execute("MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) "
                                 "WHERE c.id IN $ids RETURN DISTINCT c.id",
                                 {"ids": list(dict.fromkeys(decl + seals))})
                while res.has_next():
                    titled.add(res.get_next()[0])
            except Exception:
                titled = set()
        try:
            import mainref
            mm = mainref.live_main()
        except Exception:
            mm = None

        def masked(cid):
            if cid == pid:
                return False
            if _nk.is_masked(pid, cid):
                return True  # held even when the name table fails open
            if mm is None:
                return False
            try:
                return bool(mm.identity_masked(pid, cid))
            except Exception:
                return True

        def knows(cid):
            return named is None or cid in named

        got_all = _hs.arms_of_characters(rc, want)
        for cid in face:
            got = got_all.get(cid)
            if not got or masked(cid):
                continue
            if cid == pid or cid in kin or (cid in met and knows(cid)):
                people[cid] = _arms_entry(got["house"], got["arms"])
        for cid in decl:
            got = got_all.get(cid)
            if not got or masked(cid):
                continue
            if cid == pid or cid in kin or cid in titled or knows(cid):
                declared_out[cid] = _arms_entry(got["house"], got["arms"])
        for cid in seals:
            got = got_all.get(cid)
            if not got or masked(cid):
                continue
            who = cid == pid or cid in kin or cid in titled or knows(cid)
            seal_out[cid] = _arms_entry(got["house"] if who else "", got["arms"])
    tids = [t for t in dict.fromkeys((titles or "").split(",")) if t][:ARMS_MAX_IDS]
    out_titles = {t: _arms_entry("", s) for t, s in _hs.title_arms(rc, tids).items()}
    return {"people": people, "declared": declared_out, "seal": seal_out,
            "titles": out_titles}


@router.get("/api/character/{cid}/tree")
def character_tree(cid: str, debug: bool = False):
    """Two generations either side of one soul, masked by what the player knows.

    `debug=1` (the client's debugDossier toggle) LIFTS THE FOG: every kin edge
    is drawn whether or not the lord knows of them, and unenriched placeholders
    come with it. It exists because the mask is invisible from the outside — a
    liege whose whole line is placeholders renders an EMPTY tree, which reads as
    a broken panel rather than as fog (reported 2026-09-07, Duke Amaury de
    Valerius: 2 kin, 0 of them known). Cards gained this way are flagged
    `debug_only`, and every card now carries `placeholder`, so the chart can
    say which souls have no sheet behind them yet.

    THE FOG IS NOT WEAKENED. This is a second, explicitly-requested path; the
    default call is byte-for-byte what it was.
    """
    p = _player()
    pid = p[0]
    fam = _family_of(pid)
    fam_ids = _family_ids(fam)

    root = _tree_attrs([cid]).get(cid)
    if not root:
        raise HTTPException(status_code=404, detail="Character not found")
    r_noble, r_roles = root[4], root[5]  # the gate's own inputs; _card reads
    #                                      the rest of the row back out

    # ONE clock read for the whole tree — _age_of queries GameState per call,
    # and a mature dynasty is forty cards.
    g_date = _game_clock()[0]

    def _age(dob):
        if not (g_date and dob):
            return None
        return g_date.year - dob.year - (
            (g_date.month, g_date.day) < (dob.month, dob.day))

    # --- THE GATE. The dossier's kin rule (character_dossier), computed here
    # on the same inputs rather than lifted out of it: that function's output
    # is asserted byte for byte by six readers and must not move.
    from db import familiarity as _fam
    from db import name_knowledge as _nk
    is_self = cid == pid
    relation = cid in fam_ids
    titled = _one(
        "MATCH (c:Character {id: $id})-[:HOLDS_TITLE]->(t:TitleNode) "
        "RETURN t.id", {"id": cid}) is not None
    is_public_figure = bool(r_noble) or titled
    tier = _tier_of(pid, cid, fam_ids)
    known_facts = (set(_fam.FACTS) if is_self
                   else _fam.learned_facts(_conn, pid, cid))
    knows_kin = "kin" in known_facts
    open_tree = knows_kin or relation
    # A TITLE HOLDER's house has a public SHAPE at any tier (realm knowledge,
    # Argon F3): the tree opens shape_only for him even to a stranger. The
    # names inside stay behind kin / the intimate circle / the REAL tier.
    # Debug mode lifts the fog of war completely (bug 20261120-110559) while
    # preserving `real_veiled`/`real_shape_only` so cards revealed only by
    # debug keep their `debug_only` tag.
    real_veiled = not is_self and not (open_tree or (is_public_figure and tier >= 1)
                                       or titled)
    # A public figure you have merely MET opens the house's SHAPE and no more:
    # who stands beside him, never who married his daughter.
    real_shape_only = not real_veiled and not is_self and not open_tree
    veiled = False if debug else real_veiled
    shape_only = False if debug else real_shape_only

    _lg = _derived_liege()
    on_council = (any(x in COUNCIL_ROLES for x in (r_roles or []))
                  or (_lg is not None and cid == _lg))
    has_bond = False
    # Met and named first, as the dossier's has_bond: a rival he has never
    # seen does not open her house - the root card named "Nest Hale", 29, of
    # Moorford Village for a soul whose dossier read "A woman" (2026-10-23).
    if not is_self and _has_met(pid, cid) and _knows_name_safe(pid, cid):
        for _table in ("IS_FRIEND", "IS_RIVAL", "IS_LOVER"):
            try:
                if _one(f"MATCH (a:Character {{id: $a}})-[:{_table}]-"
                        f"(b:Character {{id: $b}}) RETURN a",
                        {"a": cid, "b": pid}) is not None:
                    has_bond = True
                    break
            except Exception:
                pass
    # Exactly the dossier's `intimate`: what decides whether the NAMES in a
    # house fill in, or only its shapes. The lord's own tree is always his.
    intimate = (is_self or bool(relation) or on_council or tier >= 2
                or has_bond)
    if titled and not intimate and not debug:
        from db import realm_knowledge as _rk_t
        intimate = _rk_t.figures_tier(_conn, pid, cid) >= _rk_t.REAL

    # --- the walk. Two hops out, in DISCOVERY order: a soul reached twice
    # keeps the FIRST label, so a cousin who married your brother shows once.
    candidates = []  # (rel, via, kid) — via is always the anchor it hung off
    if not veiled:
        pr = _tree_edges(_TREE_PARENTS_Q, [cid])
        sb = _tree_edges(_TREE_SIBLINGS_Q, [cid])
        ch = _tree_edges(_TREE_CHILDREN_Q, [cid])
        sp = _tree_edges(_TREE_SPOUSES_Q, [cid])
        wd = _tree_edges(_TREE_WIDOWS_Q, [cid])
        cc = _tree_edges(_TREE_CONCUBINES_Q, [cid])
        pt = _tree_edges(_TREE_PATRON_Q, [cid])
        bt = _tree_edges(_TREE_BETROTHED_Q, [cid])
        gp = ss = cs = gc = []
        if not shape_only:
            gp = _tree_edges(_TREE_PARENTS_Q, [b for _a, b in pr])
            ss = _tree_edges(_TREE_SPOUSES_Q, [b for _a, b in sb])
            cs = _tree_edges(_TREE_SPOUSES_Q, [b for _a, b in ch])
            gc = _tree_edges(_TREE_CHILDREN_Q, [b for _a, b in ch])
        for rel, pairs in (("parent", pr), ("grandparent", gp),
                           ("spouse", sp), ("widow", wd), ("concubine", cc),
                           ("patron", pt), ("betrothed", bt),
                           ("sibling", sb), ("sibling_spouse", ss),
                           ("child", ch), ("child_spouse", cs),
                           ("grandchild", gc)):
            for anchor, other in pairs:
                candidates.append((rel, anchor, other))

    kid_ids = [k for _r, _v, k in candidates]
    attrs = _tree_attrs([cid] + kid_ids)
    # ONE bulk read context for the whole tree: _home_brief walks a
    # containment chain per card, and forty cards of point reads is hundreds
    # of queries. A VEILED tree draws one card and does not earn the ctx's two
    # full-table scans — its point reads are cheaper. ctx=None is the safe
    # inline fallback either way.
    ctx = _build_circle_ctx(pid, [cid] + kid_ids, fam_ids) if kid_ids else None

    met, named = set(), None
    if kid_ids:
        try:
            from db import bulk_reads as _bulk
            met = _bulk.met_set(_conn, pid, kid_ids)
        except Exception:
            met = set()
        named = _nk.named_set(_conn, pid)

    # Which of these souls have no sheet behind them. Read SEPARATELY rather
    # than added to _tree_attrs' row: that tuple is unpacked positionally by
    # _card, and widening it is how a payload quietly loses four fields.
    ph_ids = set()
    try:
        for _r in _rows("MATCH (c:Character) WHERE c.id IN $ids "
                        "AND coalesce(c.is_placeholder, false) = true RETURN c.id",
                        {"ids": [cid] + kid_ids}):
            ph_ids.add(_r[0])
    except Exception:
        ph_ids = set()

    def _card(kid, rel=None, via=None):
        a = attrs.get(kid)
        if not a:
            return None
        kname, kgender, kdob, kdead, knoble, kroles, kdyn, kdied = a
        # Names exactly as the dossier's _kin_name resolves them; debug lifts
        # the name/mask fog so every card shows true identity and house.
        if debug:
            shown = {"known": True, "name": kname}
        else:
            shown = _nk.perceived_npc(_conn, pid, kid, kname, roles=kroles,
                                      gender=kgender, age=_age(kdob),
                                      known=(intimate or None), fam_ids=fam_ids)
        card = {
            "id": kid,
            "name": shown["name"],
            "named": bool(shown["known"]),
            "gender": kgender,
            "dob": str(kdob) if kdob else None,
            "died": str(kdied) if kdied else None,
            "age": _age(kdob),
            "deceased": kdead,
            "is_noble": knoble,
            "house": _home_brief(kid, ctx=ctx) or (kdyn or None),
            # A soul with no sheet yet. Sent ALWAYS, not just under debug: it is
            # a fact about the world, and the chart may mark it however it likes.
            "placeholder": kid in ph_ids,
        }
        # A masked soul keeps NO house. `named` false means the name was
        # withheld, and a card reading "A nobleman — of Valerius" hands the
        # lord the dynasty he was not told: the client prints the house line
        # under the shape, so the fog has to be lifted here, not there.
        if not card["named"]:
            card["house"] = None
        if rel:
            card.update({"rel": rel, "via": via, "twin": False, "litter": 1})
        return card

    root_card = _card(cid)
    # ...and no birth date: the chart prints "b. 1036" from `dob` whatever
    # `named` says, so a masked root keeps no dob or age, as it keeps no house.
    if root_card and not root_card["named"] and not is_self and not debug:
        root_card["dob"] = None
        root_card["age"] = None

    nodes, kept = [], set()
    for rel, via, kid in candidates:
        if kid == cid or kid in kept:
            continue
        if shape_only and rel not in _TREE_ONE_HOP:
            continue
        if via != cid and via not in kept:
            continue  # its card was omitted — the chain breaks here, on purpose
        _known = is_self or _tree_known_of(pid, kid, fam_ids, met, named)
        # A title holder's house is drawn as SHAPES (the dossier's own "a
        # consort", "an heir"): the card's name is already a descriptor and
        # its house is withheld below, so no identity rides it.
        if real_shape_only and titled:
            _known = True
        _visible_normally = (not real_veiled
                             and not (real_shape_only and rel not in _TREE_ONE_HOP)
                             and _known)
        if not (_visible_normally or debug):
            continue
        card = _card(kid, rel=rel, via=via)
        if not card:
            continue
        if not _visible_normally:
            card["debug_only"] = True   # drawn only because the fog was lifted
        kept.add(kid)
        nodes.append(card)

    shown_ids = {cid} | kept
    parent_pairs = _tree_edges(_TREE_PARENTS_Q, list(shown_ids))
    parents_by_id = {i: set() for i in shown_ids}
    for child_id, parent_id in parent_pairs:
        if child_id in parents_by_id and parent_id in shown_ids:
            parents_by_id[child_id].add(parent_id)
    if root_card:
        root_card["parents"] = sorted(parents_by_id.get(cid, []))
    for n in nodes:
        n["parents"] = sorted(parents_by_id.get(n["id"], []))

    # Twins wear it openly: an identical birthdate inside ONE womb is a shared
    # birth (spacing forbids anything closer than ten months). Siblings share
    # the root's mother, so the ROOT counts in that tally; children share their
    # own; grandchildren are tallied per child they hang off. Spouses and
    # in-laws are different wombs and are never twins here. (Mirrors the
    # /api/player/circle/family rule.) `litter` is the size of the birth
    # (2 twins, 3 triplets).
    wombs = {}
    for n in nodes:
        if n["rel"] == "sibling":
            wombs.setdefault(("sib", cid), []).append(n)
        elif n["rel"] == "child":
            wombs.setdefault(("kid", cid), []).append(n)
        elif n["rel"] == "grandchild":
            wombs.setdefault(("kid", n["via"]), []).append(n)
    for key, members in wombs.items():
        counts = {}
        for n in members:
            if n["dob"]:
                counts[n["dob"]] = counts.get(n["dob"], 0) + 1
        if key == ("sib", cid) and root_card and root_card["dob"]:
            counts[root_card["dob"]] = counts.get(root_card["dob"], 0) + 1
        for n in members:
            n["twin"] = bool(n["dob"]) and counts.get(n["dob"], 0) >= 2
            # Same as /api/player/circle/family: `litter` is the size of the
            # birth. Whose twin a sibling is (the root's, or another sibling's)
            # the chart works out from the dobs it already holds.
            n["litter"] = counts.get(n["dob"], 1) if n["dob"] else 1

    unions = []
    if not veiled:
        shown_list = list(shown_ids)
        died_by_id = {}
        if root_card:
            died_by_id[root_card["id"]] = root_card.get("died")
        for n in nodes:
            died_by_id[n["id"]] = n.get("died")

        wed_map = {}
        try:
            for r in _rows(
                "MATCH (a:Character)-[:MARRIED_TO]-(b:Character) "
                "WHERE a.id IN $ids AND b.id IN $ids "
                "RETURN DISTINCT a.id, b.id",
                {"ids": shown_list},
            ):
                a, b = r[0], r[1]
                if a and b and a != b and a in shown_ids and b in shown_ids:
                    first, second = (a, b) if a < b else (b, a)
                    wed_map[(first, second)] = {
                        "a": first, "b": second, "status": "wed", "since": None
                    }
        except Exception:
            pass
        # The wedding day, so the tree lays wives out in the order they were
        # wed (FamilyTree byUnionDate). Its own query: a world without the
        # `wed` column must still draw its marriages, only undated.
        if wed_map:
            try:
                for r in _rows(
                    "MATCH (a:Character)-[r:MARRIED_TO]->(b:Character) "
                    "WHERE a.id IN $ids AND b.id IN $ids AND r.wed IS NOT NULL "
                    "RETURN a.id, b.id, r.wed",
                    {"ids": shown_list},
                ):
                    a, b, w = r[0], r[1], r[2]
                    key = (a, b) if (a or "") < (b or "") else (b, a)
                    if key in wed_map and w and not wed_map[key]["since"]:
                        wed_map[key]["since"] = str(w)
            except Exception:
                pass

        widowed_map = {}
        try:
            for r in _rows(
                "MATCH (a:Character)-[:WIDOW_OF]->(b:Character) "
                "WHERE a.id IN $ids AND b.id IN $ids "
                "RETURN DISTINCT a.id, b.id",
                {"ids": shown_list},
            ):
                a, b = r[0], r[1]
                if a and b and a != b and a in shown_ids and b in shown_ids:
                    pair_key = (a, b) if a < b else (b, a)
                    widowed_map[pair_key] = {
                        "a": a, "b": b, "status": "widowed",
                        "since": died_by_id.get(b)
                    }
        except Exception:
            pass

        former_map = {}
        try:
            for r in _rows(
                "MATCH (a:Character)-[r:FORMER_SPOUSE_OF]->(b:Character) "
                "WHERE a.id IN $ids AND b.id IN $ids "
                "RETURN DISTINCT a.id, b.id, r.since",
                {"ids": shown_list},
            ):
                a, b, s = r[0], r[1], r[2]
                if a and b and a != b and a in shown_ids and b in shown_ids:
                    first, second = (a, b) if a < b else (b, a)
                    pair_key = (first, second)
                    s_str = str(s) if s else None
                    if pair_key not in former_map or (s_str and not former_map[pair_key]["since"]):
                        former_map[pair_key] = {
                            "a": first, "b": second, "status": "former",
                            "since": s_str
                        }
        except Exception:
            pass

        concubine_map = {}
        try:
            for r in _rows(
                "MATCH (a:Character)-[r:CONCUBINE_OF]->(b:Character) "
                "WHERE a.id IN $ids AND b.id IN $ids "
                "RETURN DISTINCT a.id, b.id, r.since",
                {"ids": shown_list},
            ):
                a, b, s = r[0], r[1], r[2]
                if a and b and a != b and a in shown_ids and b in shown_ids:
                    pair_key = (a, b) if a < b else (b, a)
                    s_str = str(s) if s else None
                    if pair_key not in concubine_map or (s_str and not concubine_map[pair_key]["since"]):
                        concubine_map[pair_key] = {
                            "a": a, "b": b, "status": "concubine",
                            "since": s_str
                        }
        except Exception:
            pass

        unions_by_pair = {}
        for p, u in concubine_map.items():
            unions_by_pair[p] = u
        for p, u in former_map.items():
            unions_by_pair[p] = u
        for p, u in widowed_map.items():
            unions_by_pair[p] = u
        for p, u in wed_map.items():
            unions_by_pair[p] = u

        unions = list(unions_by_pair.values())
        unions.sort(key=lambda u: (u["a"], u["b"], u["status"]))

    return {"root": root_card, "veiled": veiled, "nodes": nodes, "unions": unions}


class _StarBody(BaseModel):
    on: bool


@router.post("/api/character/{cid}/star")
def character_star(cid: str, body: _StarBody):
    """Toggle the player's favourite mark. A private ledger note: no NPC ever
    learns of it, no knowledge is implied by it. Its one mechanical tooth is
    the idle league's ×1.5 priority boost (idle_engine.priority_queue) — and
    the league's acquaintance gate still applies, so starring a stranger
    changes nothing until the first hello."""
    p = _player()
    if cid == p[0]:
        raise HTTPException(status_code=400, detail="You cannot star yourself")
    if not _one("MATCH (c:Character {id: $id}) RETURN c.id", {"id": cid}):
        raise HTTPException(status_code=404, detail="Character not found")
    # ($on is unusable as a param name: ON is a Cypher keyword.) A manual
    # toggle also claims star_seeded: the player has expressed a will about
    # this soul, so the inner-circle default sweep must never override it.
    _conn.execute("MATCH (c:Character {id: $id}) "
                  "SET c.starred = $flag, c.star_seeded = true",
                  {"id": cid, "flag": bool(body.on)})
    return {"id": cid, "starred": bool(body.on)}


# Geometry / blob columns that would bloat a debug dump to megabytes.
_DEBUG_HEAVY = {"polygon", "footprint", "blob", "visual_buildings",
                "visual_roads", "path", "transcript"}


_DEBUG_COLS = {}


def _debug_cols(table):
    """The columns of a node table the dump will show, from the catalog.

    The relationship walk used to RETURN the whole other node and elide the
    heavy columns afterwards, so every dump READ polygon, footprint, blob and
    the visual_* strings only to throw them away. On a world whose
    visual_buildings chunk is damaged that read is a native access violation
    (grimstead-788e91, 2026-09-22: the backend died mid-dump with nothing in
    the log). Read only what is shown. A catalog miss falls back to the two
    columns every table here has."""
    if table not in _DEBUG_COLS:
        cols = []
        try:
            for r in _rows(f"CALL table_info('{table}') RETURN *"):
                name = r[1]
                if name not in _DEBUG_HEAVY:
                    cols.append(name)
        except Exception:
            cols = []
        _DEBUG_COLS[table] = cols or ["id", "name"]
    return _DEBUG_COLS[table]


def _debug_clean_node(node):
    """A node dict trimmed for the debug dump.

    Untyped node projections in Kuzu carry the UNION of every node table's
    columns (all null for the ones that don't apply), so we drop None to collapse
    each node back to its real populated fields, and elide huge geometry/blobs.
    """
    out = {}
    for k, v in dict(node or {}).items():
        if v is None:
            continue
        if k in _DEBUG_HEAVY and isinstance(v, str):
            out[k] = f"<{len(v)} chars elided>"
        else:
            out[k] = v
    return out


def _debug_taste(cid, pid):
    """This soul's private romantic TYPE (db/taste.py), for the DEV x-ray only
    — it is never stored and shown nowhere else. {"axes": [{axis, rank,
    weight, prefers, loathes}], "age_offset", "fit_to_player"}: `prefers` is
    the human value (the ordinal label, or the loved value), `loathes` the
    categorical aversion (None on an ordinal axis, whose far end is the
    anti-type). `fit_to_player` is taste_score(this soul -> the lord), scored
    through household_generator's `_relation_shim` — the very adapter the
    dossier's baseline_relation feeds the same formula — or None for the lord
    himself / no lord. Best-effort: None on any failure, never a 500."""
    try:
        from db import taste as _taste
        from db.household_generator import _relation_shim
        conn = getattr(_tls, "conn", None) or _conn
        me = _relation_shim(conn, cid) if (conn and cid) else None

        # Omit axes that cannot apply to any sex this soul is drawn to
        # (user, 2026-10-19: today only 'bust', which applies only to women).
        drawn_to_female = True
        if me is not None:
            from db.lovers import is_sexuality_compatible
            from types import SimpleNamespace
            drawn_to_female = is_sexuality_compatible(me, SimpleNamespace(gender="Female"))

        # The PLAYER has no rolled attractions by design (bug inbox 10-21): the
        # client shows a sentence when `player` is true.
        if pid and cid == pid:
            return {"axes": [], "age_offset": 0, "fit_to_player": None,
                    "player": True}

        sheet = _taste.taste_sheet(cid or "")
        filtered = [
            (axis, weight, spec) for axis, weight, spec in (sheet.get("axes") or ())
            if not (axis == "bust" and not drawn_to_female)
        ]

        axes = []
        for rank, (axis, weight, spec) in enumerate(filtered, 1):
            if axis in _taste._ORDINAL:
                scale = _taste._ORDINAL[axis]
                prefers = scale[spec] if isinstance(spec, int) and 0 <= spec < len(scale) else None
                loathes = None
            else:
                prefers, loathes = (tuple(spec) + (None, None))[:2] if spec else (None, None)
            axes.append({"axis": axis, "rank": rank, "weight": weight,
                         "prefers": prefers, "loathes": loathes})
        fit = None
        if pid and pid != cid:
            try:
                lord = _relation_shim(conn, pid)
                if me is not None and lord is not None:
                    fit = int(_taste.taste_score(me, lord))
            except Exception:
                fit = None
        return {"axes": axes,
                "age_offset": _taste.effective_age_offset(
                    sheet.get("age_offset"), getattr(me, "age", None)),
                "fit_to_player": fit}
    except Exception:
        return None


@router.get("/api/character/{cid}/debug_dump")
def character_debug_dump(cid: str):
    """DEV ONLY — the x-ray (_character_debug_dump), its graph reads on the
    read-only connection so it never holds the shared one."""
    try:
        _tls.conn = _reader_conn()
    except Exception as _rx:
        print(f"[debug_dump] reader connection unavailable, using shared: {_rx}")
        _tls.conn = None
    try:
        return _character_debug_dump(cid)
    finally:
        _tls.conn = None


def _debug_where(cid: str):
    """DEV ONLY — the exact room, from BOTH books: the live map the pulse moves
    souls on (`character_locations`) and the graph's LOCATED_IN edge. They are
    meant to agree; when they do not, that is the bug. Best-effort."""
    out = {"live": None, "edge": None, "chain": []}
    try:
        import mainref
        live_id = (getattr(mainref.live_main(), "character_locations", {}) or {}).get(cid)
    except Exception:
        live_id = None
    try:
        row = _one("MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
                   "RETURN l.id ORDER BY l.id LIMIT 1", {"id": cid})
        edge_id = row[0] if row else None
    except Exception:
        edge_id = None
    for key, lid in (("live", live_id), ("edge", edge_id)):
        if not lid:
            continue
        try:
            n = _node(lid)
            chain = _chain_from(n) if n else []
            b_id = next((c["id"] for c in chain if c["type"] == "Structure"), None)
            out[key] = {"id": lid, "name": n[1] if n else None,
                        "type": n[2] if n else None, "building_id": b_id}
            if key == "live" or not live_id:
                out["chain"] = [f"{c['name']} ({c['type']})" for c in chain] if n else []
        except Exception:
            out[key] = {"id": lid, "name": None, "type": None, "building_id": None}
    return out


def _character_debug_dump(cid: str):
    """DEV ONLY — everything the graph stores about a character, unmasked: the
    raw node (hidden traits, secret, personality), the actual feeling scores in
    both directions, and every relationship (both directions) across every rel
    table in the catalog. Gated behind the client's debug toggle. Never 500s on
    an odd table — each probe is best-effort."""
    node_row = _one("MATCH (c:Character {id: $id}) RETURN c", {"id": cid})
    if not node_row:
        raise HTTPException(status_code=404, detail="Character not found")
    node = _debug_clean_node(node_row[0])

    pid = None
    try:
        pid = _player()[0]
    except Exception:
        pass

    # Enumerate every REL table from the live catalog — this catches tables added
    # lazily by later epics (religion, war, letters) that a static list misses.
    # show_tables() returns [id, name, type, database, comment] here; we key off
    # name + type, then try each rel in both directions (tables that don't touch
    # Character just raise and are skipped).
    rel_tables = []
    try:
        for r in _rows("CALL show_tables() RETURN *"):
            name = r[1] if len(r) > 1 else r[0]
            ttype = str(r[2]).upper() if len(r) > 2 else ""
            if ttype and ttype != "REL":
                continue  # a node table — not a relationship
            rel_tables.append(name)
    except Exception:
        pass

    out_rels, in_rels = [], []
    for t in rel_tables:
        if t in ("HAS_MEMORY", "ABOUT_CHARACTER"):
            continue  # surfaced with their TEXT in `memories` below
        # Label both endpoints from the catalog: an unlabeled (o) makes Kuzu
        # plan against the union of every node table, and 46 tables × 2
        # directions of that costs ~10s a dump. With labels (and skipping
        # tables that never touch Character) the whole walk is sub-second.
        probes = None
        try:
            conns = _rows(f"CALL show_connection('{t}') RETURN *")
            probes = []
            for c in conns:
                src, dst = c[0], c[1]
                # Named columns, never the node: see _debug_cols.
                if src == "Character":
                    cols = _debug_cols(dst)
                    proj = ", ".join(f"o.{x}" for x in cols)
                    probes.append(
                        (f"MATCH (c:Character {{id: $id}})-[e:{t}]->(o:{dst}) RETURN e, {proj}",
                         out_rels, dst, cols))
                if dst == "Character":
                    cols = _debug_cols(src)
                    proj = ", ".join(f"o.{x}" for x in cols)
                    probes.append(
                        (f"MATCH (o:{src})-[e:{t}]->(c:Character {{id: $id}}) RETURN e, {proj}",
                         in_rels, src, cols))
            if not probes:
                continue  # this table never touches Character
        except Exception:
            probes = None
        if probes is None:  # catalog probe unavailable — the old blind walk
            # An unlabeled (o) is the union of every node table, so only the
            # columns they all share are safe to name here.
            probes = [
                (f"MATCH (c:Character {{id: $id}})-[e:{t}]->(o) RETURN e, label(o), o.id, o.name",
                 out_rels, None, ["id", "name"]),
                (f"MATCH (o)-[e:{t}]->(c:Character {{id: $id}}) RETURN e, label(o), o.id, o.name",
                 in_rels, None, ["id", "name"]),
            ]
        for query, bucket, label, cols in probes:
            try:
                for r in _rows(query, {"id": cid}):
                    edge = dict(r[0]) if r[0] else {}
                    if label is None:
                        other = {"_label": r[1]}
                        other.update(zip(cols, r[2:]))
                    else:
                        other = {"_label": label}
                        other.update(zip(cols, r[1:]))
                    bucket.append({
                        "type": t,
                        "props": {k: v for k, v in edge.items() if not k.startswith("_")},
                        "other_label": other.get("_label"),
                        "other_id": other.get("id"),
                        "other_name": other.get("name"),
                        "other": _debug_clean_node(other),
                    })
            except Exception:
                continue  # not a rel table, or Character isn't a valid endpoint

    # Memories with their TEXT, not their ids — the client groups these into
    # dropdowns: edge memories by the person they are about, then the loose
    # long-term / short-term / plan / journal stores.
    mem_rows = []
    try:
        # `narrative` holds the long prose of an edge memory (the one-line
        # subjective_summary is only its headline). The column is ensured at
        # boot, but a world last opened before it existed has no such column —
        # and Kuzu ROLLS THE WHOLE TXN BACK on a missing column even when
        # Python catches the error, so the fallback must be a second, separate
        # execute of the exact pre-narrative query rather than a patched one.
        _MEM_TAIL = (
            "MATCH (c:Character {id: $id})-[:HAS_MEMORY]->(m:MemoryNode) "
            "OPTIONAL MATCH (m)-[:ABOUT_CHARACTER]->(o:Character) "
            "RETURN m.id, m.memory_type, m.subjective_summary, m.current_date, "
            "m.current_time, m.importance, m.emotional_resonance, o.id, o.name"
        )
        _MEM_ORDER = " ORDER BY m.current_date, m.current_time LIMIT 500"
        try:
            rows = _rows(_MEM_TAIL + ", m.narrative" + _MEM_ORDER, {"id": cid})
            has_narr = True
        except Exception:
            rows = _rows(_MEM_TAIL + _MEM_ORDER, {"id": cid})
            has_narr = False
        # The OPTIONAL MATCH fans out: a scene memory carries one
        # ABOUT_CHARACTER edge per soul present, so a seven-witness council
        # came back as seven identical long_term rows ("why are long and short
        # term memories saving multiple times?" — they were not; the dump
        # listed one row per edge). One row per memory id; the first target
        # stays on about_id/about_name (the edge-memory grouping key) and
        # every target rides on about_names.
        by_id = {}
        for r in rows:
            row = by_id.get(r[0])
            if row is None:
                row = {
                    "id": r[0], "type": r[1] or "long_term", "text": r[2],
                    "date": str(r[3]) if r[3] else None, "time": r[4],
                    "importance": r[5], "resonance": r[6],
                    "about_id": r[7], "about_name": r[8],
                    "about_names": [],
                    "narrative": (r[9] if has_narr else None),
                }
                by_id[r[0]] = row
                mem_rows.append(row)
            if r[8] and r[8] not in row["about_names"]:
                row["about_names"].append(r[8])
    except Exception:
        pass

    # And the mirror: what OTHER souls remember about this character.
    # Anchored AT this character and walked backwards — the forward phrasing
    # let the planner start from every memory in the world, and on a long-
    # running world that blew past the client's fetch timeout (AbortError).
    mem_about = []
    try:
        for r in _rows(
            "MATCH (c:Character {id: $id})<-[:ABOUT_CHARACTER]-(m:MemoryNode)"
            "<-[:HAS_MEMORY]-(h:Character) "
            "RETURN h.id, h.name, m.memory_type, m.subjective_summary, "
            "m.current_date ORDER BY h.name, m.current_date LIMIT 200", {"id": cid}):
            mem_about.append({
                "holder_id": r[0], "holder_name": r[1],
                "type": r[2] or "long_term", "text": r[3],
                "date": str(r[4]) if r[4] else None,
            })
    except Exception:
        pass

    # The mood the wisp would show RIGHT NOW (explicit [mood:x] override, else
    # trait-weighted ambient, else stress band) — computed, never stored, so
    # the raw node can't answer it.
    mood = None
    now_min = 0
    try:
        import mainref
        _main = mainref.live_main()
        now_min = _main._mood_now(_conn)
        mood = _main.mood_for(node, now_min)
    except Exception:
        try:
            from db import drama_engine as _de
            now_min = _de.now_abs(_conn)
        except Exception:
            now_min = 0

    # Persistent vitals at this moment (Health, Energy, Stress, Piety + vampire Thirst)
    needs_dump = None
    try:
        from db import needs as _needs
        from db import temp_traits_engine as _tte_dbg
        levels = _needs.read(_conn, cid, now_min)
        cond_names = [
            t_.get("trait")
            for t_ in (_tte_dbg.get_active_temp_traits(_conn, cid, now_min) or [])
            if t_.get("trait")
        ]
        if node.get("excommunicated") and "Excommunicated" not in cond_names:
            cond_names.append("Excommunicated")
        needs_dump = {
            "health": node.get("health"),
            "energy": (levels or {}).get("energy"),
            "stress": node.get("stress"),
            "piety": node.get("piety"),
            "live": levels is not None,
            "conditions": cond_names,
        }
        # Vampire 5th vital (DEV x-ray; mortal dumps never carry the key).
        _thirst = _needs.thirst_level(_conn, cid, now_min)
        if _thirst is not None:
            needs_dump["thirst"] = _thirst
    except Exception:
        needs_dump = None

    # The bonds the dev actually wants first: friends, lovers, rivals, each way
    # round, with whether the pair have actually MET (a bond minted at world-gen
    # between two souls with no HAS_MET is the tell for a broken lane).
    # Every endpoint is LABELLED — an unlabeled (o) makes Kuzu plan against the
    # union of every node table, which is what cost ~10s a dump above. And the
    # met test is a plain set difference in Python: correlated EXISTS{} returns
    # different answers on different worlds here (AGENTS.md, Kuzu law 1).
    met_ids = set()
    for q in ("MATCH (c:Character {id: $id})-[:HAS_MET]->(o:Character) RETURN o.id",
              "MATCH (o:Character)-[:HAS_MET]->(c:Character {id: $id}) RETURN o.id"):
        try:
            for r in _rows(q, {"id": cid}):
                if r[0]:
                    met_ids.add(r[0])
        except Exception:
            pass

    bonds = {}
    for table, key in (("IS_FRIEND", "friends"), ("IS_LOVER", "lovers"),
                       ("IS_RIVAL", "rivals")):
        for direction, query in (
            ("out", f"MATCH (c:Character {{id: $id}})-[:{table}]->(o:Character) "
                    "RETURN o.id, o.name"),
            ("in", f"MATCH (o:Character)-[:{table}]->(c:Character {{id: $id}}) "
                    "RETURN o.id, o.name"),
        ):
            people = []
            # Each direction guarded on its own: a bond table that a given
            # world never created (lazy schema, law 9) must cost the other
            # five rows nothing.
            try:
                for r in _rows(query, {"id": cid}):
                    people.append({
                        "id": r[0], "name": r[1], "met": r[0] in met_ids,
                    })
            except Exception:
                people = []
            bonds[f"{key}_{direction}"] = people

    # Raw pregnancy (DEBUG only): the normal card hides it until month 5.
    preg = None
    try:
        from db import lifecycle_engine as _lcp
        _p = _lcp.pregnancy_of(_conn, cid)
        if _p:
            preg = {k: (v.isoformat() if hasattr(v, "isoformat") else v)
                    for k, v in _p.items()}
    except Exception:
        preg = None

    # The soul's secrets (DEBUG only). Since Crimes & Punishment C1 (10-11)
    # they are Deeds, read through the one door; the node's legacy `secret`
    # column is empty on every soul (bug inbox 11-30: "debug doesn't show the
    # secret").
    try:
        secrets_dump = _secrets.read(_conn, cid)
    except Exception:
        secrets_dump = []

    dump = {
        "id": cid,
        "node": node,
        "secrets": secrets_dump,
        "pregnancy": preg,
        "where": _debug_where(cid),
        "mood": mood,
        "needs": needs_dump,
        "bonds": bonds,
        # Their private romantic type (db/taste.py) — derived, never stored.
        "taste": _debug_taste(cid, pid),
        "feelings_toward_player": _relations(cid, pid) if pid and pid != cid else None,
        "player_feelings_toward_them": _relations(pid, cid) if pid and pid != cid else None,
        "relationships_out": out_rels,
        "relationships_in": in_rels,
        "memories": mem_rows,
        "memories_about_them": mem_about,
        "rel_table_count": len(rel_tables),
    }
    return dump


class PoseBody(BaseModel):
    # None/None means "bill these metres, but do not move my pin". A walk
    # reports every 5 metres, and mid-stride the body is already through a
    # doorway while the pose's `ref` still names the room it set out from —
    # so the coordinates and the scene they are measured in disagree, and no
    # legal `ref` can express the pair. The client therefore sends metres
    # alone while walking and the true position once, at settle().
    x: float | None = None
    z: float | None = None
    station: str | None = None
    # Distance walked to get here (layout units ≈ metres). Walking takes
    # time: one minute per 5m, cumulative across clicks (see /api/pose).
    walked: float = 0.0
    # The RENDER-SCENE the client drew these coordinates in (settlement /
    # fort / room id). Pose x/z are scene-local; restoring them into a
    # different scene drops the wisp at that scene's default gate — the
    # old find-me reset. The server sanity-checks the claim (must be the
    # player's node or an ancestor of it) and otherwise falls back to the
    # located-node derivation.
    ref: str | None = None
    # Sent by the client ONLY while its own placement walk (the Pose tab) is in
    # flight: the walk meter posts the lord's position on the way to the spot,
    # which must not read as him walking OFF the placement. Default off.
    keep_place: bool = False
    # Sent ONLY while the lord's own floor walk is under way (a click on the
    # floor, the talk's Walk chip; never a staging walk to a bed or to her
    # side): his walk-off from a hold is not swallowed by WALK_OFF_GRACE_S
    # (bed-council R12: rising from the bed and walking away kept the hold).
    own_walk: bool = False
    # P1c: ONLY `stand: true` releases his pose_book station (he left a seat
    # by a floor/approach walk). `station: null` is not a release - metres
    # flushes and the arrival post send it while he walks TO a chair /api/act
    # just booked.
    stand: bool = False


class AlmsBody(BaseModel):
    gold: int


class PetitionBody(BaseModel):
    kind: str
    arg: str | None = None


def _lord_spot(pid):
    """The node the lord stands at: the live map first (what the pulse moves souls on), else the
    graph's LOCATED_IN edge. None when he stands nowhere."""
    loc = None
    try:
        loc = (_get_room(pid) if _get_room else None) or _live_locations().get(pid)
    except Exception:
        loc = None
    if loc:
        return loc
    row = _one("MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
               "RETURN l.id ORDER BY l.id LIMIT 1", {"id": pid})
    return row[0] if row else None


@router.post("/api/player/faith/alms")
def player_alms(body: AlmsBody):
    """Charity for the poor: coin out (the county's common folk), piety in (per whole shilling of
    the day's total, capped per day). Only at a holy place or a poorhouse (WP-S2): a Church,
    Chapel, Cathedral, Monastery, Shrine or Poorhouse, or a castle's Chapel. Once the day's alms
    reach a shilling the public `alms` deed is recorded, witnessed by the souls of the room.
    Body {gold: pence}. Reply {ok, reason, piety, coin}."""
    from db import religion_mechanics as rm
    from db import town_services
    p = _player()
    rm.ensure_schema(_conn)
    spot = _lord_spot(p[0])
    if not town_services.alms_place(_conn, spot):
        return {"ok": False, "piety": 0,
                "reason": "There is no altar or alms-box to give to here: go to a church, "
                          "a chapel or the poorhouse."}
    date_row = _one("MATCH (g:GameState) RETURN g.current_date")
    day_ord = date_row[0].toordinal() if date_row else 0
    from db import drama_engine as _de_alms
    ok, why, piety = rm.alms(
        _conn, p[0], body.gold, day_ord,
        deed_ctx={"loc_id": spot, "locations": _live_locations(),
                  "now_min": _de_alms.now_abs(_conn)})
    if ok:
        _write_player_memory(p[0], f"You gave {finance_model.fmt_lsd(body.gold)} to the poor. "
                                   f"It sits well on the soul.",
                             dedup_key=f"alms_{day_ord}")
    coin_row = _one("MATCH (c:Character {id: $id}) RETURN coalesce(c.gold, 0)", {"id": p[0]})
    return {"ok": ok, "reason": why, "piety": piety,
            "coin": int(coin_row[0]) if coin_row else 0}


class BathBody(BaseModel):
    # members of the lord's company standing in the room with him who bathe too (2d each, his purse)
    with_cids: list[str] | None = None     # None: every member of his company in the hall


@router.post("/api/player/bath")
def player_bath(body: BathBody):
    """Take a bath (WP-S2): in a town Bathhouse's Bathing Hall, 2d a head to the keeper, ONE HOUR
    spent, energy lifted and stress eased through Calm-Tide comfort; once a day per soul; not
    mid-talk or mid-fight."""
    import player_needs
    from db import affect, drama_engine as de, town_services
    p = _player()
    r = town_services.take_bath(_conn, p[0], {**_live_locations(), p[0]: _lord_spot(p[0])},
                                body.with_cids)
    if not r.get("ok"):
        return {"ok": False, "reason": r.get("reason") or "No bath."}
    try:
        affect.comfort(_conn, p[0], "rest", now_min=int(de.now_abs(_conn)))
    except Exception:
        pass
    snap = r.pop("clock") or {}
    ambient = []
    try:
        import tick_engine
        ambient = tick_engine.drain_ambient()
    except Exception:
        ambient = []
    coin_row = _one("MATCH (c:Character {id: $id}) RETURN coalesce(c.gold, 0)", {"id": p[0]})
    resp = {**r, "date": snap.get("date_s"), "time": snap.get("time_s"),
            "events": ((snap.get("events") or []) + ambient)[:4],
            "moved": snap.get("moved", 0), "refresh": bool(snap.get("moved")),
            "coin": int(coin_row[0]) if coin_row else 0}
    player_needs.attach(_conn, resp)
    return resp


_WELL_COOLDOWN_MIN = 120
_WELL_LAST: dict[str, int] = {}


def well_drink_for(conn, pid: str, locations: dict | None = None) -> dict:
    """Draw water & drink at a town/village well (1 min): Calm-Tide rest comfort + small energy;
    leaves vampire blood-thirst untouched with honest feedback."""
    import player_needs, world_clock
    from db import affect, drama_engine as de, earshot, fight, handshake, needs
    loc = (locations or {}).get(pid) or _lord_spot(pid)
    sc = earshot.scene_of(conn, loc) if loc else None
    r_nd = conn.execute("MATCH (l:LocationNode {id: $i}) RETURN l.type", {"i": sc or loc or ""})
    ntype = r_nd.get_next()[0] if r_nd.has_next() else None
    if ntype not in ("Settlement", "Village"):
        return {"ok": False, "reason": "There is no town well here."}
    st = fight.current(conn)
    if st and not st.get("ended"):
        return {"ok": False, "reason": "Not in the middle of a fight."}
    snap = world_clock.advance(conn, 1, reason="well_drink", dispatch_idle=False,
                               lanes_timeout_s=world_clock.PUMP_WAIT["talk"])
    now_after = int(de.now_abs(conn))
    is_vamp = bool(handshake.is_vampire_soul(conn, {"id": pid}))
    refreshed = False
    if is_vamp:
        note = "You drink a dipper of cold well water, though water cannot touch your thirst."
    elif now_after - int(_WELL_LAST.get(pid, -10**9)) >= _WELL_COOLDOWN_MIN:
        try:
            affect.comfort(conn, pid, "rest", now_min=now_after)
        except Exception:
            pass
        needs.fill(conn, pid, now_after, why="cold well water", energy=4.0)
        _WELL_LAST[pid] = now_after
        refreshed = True
        note = "You haul a dipper of cold water from the town well and drink; the cool draught refreshes you."
    else:
        note = "You haul a dipper of cold water from the town well and drink."
    ambient = []
    try:
        import tick_engine
        ambient = tick_engine.drain_ambient()
    except Exception:
        ambient = []
    resp = {"ok": True, "vampire": is_vamp, "refreshed": refreshed, "note": note, "minutes": 1,
            "date": snap.get("date_s"), "time": snap.get("time_s"),
            "events": ((snap.get("events") or []) + ambient)[:4],
            "moved": snap.get("moved", 0), "refresh": bool(snap.get("moved"))}
    player_needs.attach(conn, resp)
    return resp


@router.post("/api/player/well_drink")
def player_well_drink():
    """Drink cold water at a town or village well (gated on outdoor Settlement/Village)."""
    p = _player()
    return well_drink_for(_conn, p[0], {**_live_locations(), p[0]: _lord_spot(p[0])})


@router.post("/api/player/faith/petition")
def player_petition(body: PetitionBody):
    """The clergy's favors (religion epic M10): bless, absolve, legitimize,
    adopt_law, divorce, annul, convert — priced in piety and gold, and
    only with clergy of the right faith in earshot."""
    from db import religion_mechanics as rm
    p = _player()
    rm.ensure_schema(_conn)
    result = rm.petition(_conn, p[0], body.kind, body.arg)
    if result.get("ok"):
        texts = {
            "bless": "The blessing was said over you. The knot in your chest loosened.",
            "absolve": "You were shriven. The weight is the church's now.",
            "legitimize": "Your child was declared trueborn before witnesses.",
            "adopt_law": "The succession law of your title has been rewritten.",
            "divorce": "The marriage is dissolved.",
            "annul": "The church has unmade the marriage — it never was.",
            "convert": "You have been received into a new faith.",
            "shrive_host": "The host was shriven at the fires. Men went "
                           "back to their places quieter than they came.",
            "bless_host": "The banners were blessed at the gate before "
                          "the host rode.",
            "call_holy_war": "The sermon went out to every pulpit: the "
                             "sword is holy now, for those with cause "
                             "to draw it.",
            "peace_of_god": "The Peace of God was read from the steps. "
                            "No sword of the faith against the faith.",
        }
        if body.kind in texts:
            date_row = _one("MATCH (g:GameState) RETURN g.current_date")
            day_ord = date_row[0].toordinal() if date_row else 0
            _write_player_memory(p[0], texts[body.kind],
                                 dedup_key=f"petition_{body.kind}_{day_ord}")
    return result


class DeclareBody(BaseModel):
    which: str                 # "faith" (profess the secret faith openly) | "realm" (make it the realm's) | "people" (take the faith of his people)


@router.get("/api/player/faith/self_acts")
def player_faith_self_acts():
    """The faith SELF acts the character card may offer now (marriage under strain P4 / P6): declare the
    faith he keeps in secret; make the faith he professes his realm's. Each is {ok, reason, faith,
    faith_name, [titles]} - a chip is shown only where ok, with the reason as its tooltip otherwise. A third
    act, take_people_faith {ok, reason, faith, faith_name, counties} (CONVERSION V3 / C7), is ok when the folk
    majority of the counties he holds keeps a faith other than his; POST /api/player/faith/declare
    {which: "people"} does it. A fourth, seize_church {ok, reason, counties: [{tid, county, name, church,
    redeem}], coin} (CONVERSION V4b / O3), is ok when a county he holds keeps unbelief and its church holds coin;
    POST /api/player/faith/seize_church does it."""
    from db import marriage_player
    p = _player()
    return {"ok": True, **marriage_player.self_acts(_conn, p[0])}


@router.post("/api/player/faith/declare")
def player_faith_declare(body: DeclareBody):
    """Say it aloud: profess the secret faith openly, or make the faith a ruler professes his realm's.
    A refusal is `ok: false` with the reason, not an HTTP error. Fixed narration in `lines`."""
    from db import marriage_player
    p = _player()
    if body.which == "faith":
        return marriage_player.declare_faith(_conn, p[0])
    if body.which == "realm":
        return marriage_player.declare_realm_faith(_conn, p[0])
    if body.which == "people":
        from db import conversion
        return conversion.take_people_faith(_conn, p[0])
    return {"ok": False, "reason": "declare 'faith', 'realm' or 'people'", "lines": []}


@router.post("/api/player/faith/seize_church")
def player_faith_seize_church():
    """CONVERSION V4b / O3: an atheist ruler seizes the church of every county he holds whose official faith is
    unbelief: the church purse in full and a share of the folk's (the land's redemption) into his top chest, a
    large unrest spike, the robbed faith's fervor up, its neighbouring rulers' regard for him down, and a deed the
    world hears. Once per county. `ok: false` with the reason when it cannot be done (the same reason GET
    /api/player/faith/self_acts `seize_church` shows). Fixed narration in `lines`."""
    from db import faith_spread
    p = _player()
    return faith_spread.seize_church(_conn, p[0])


class SacrificeBody(BaseModel):
    kind: str = "animal"
    victim_id: str | None = None


@router.post("/api/player/faith/sacrifice")
def player_sacrifice(body: SacrificeBody):
    """The blót (religion epic M11): animals for piety, or — where the old
    gods still take them — a thrall or prisoner for piety and fear."""
    from db import religion_mechanics as rm
    p = _player()
    rm.ensure_schema(_conn)
    events = []
    ok, why = rm.sacrifice(_conn, p[0], body.kind,
                           victim_cid=body.victim_id, events=events)
    if ok:
        date_row = _one("MATCH (g:GameState) RETURN g.current_date")
        day_ord = date_row[0].toordinal() if date_row else 0
        text = ("The blót is kept. The gods are fed; the household saw you feed them."
                if body.kind == "animal" else
                "You gave a life to the gods. The silence afterward had weight.")
        _write_player_memory(p[0], text, dedup_key=f"sacrifice_{day_ord}")
    return {"ok": ok, "reason": why, "events": events}


# /api/player/propose was DELETED (Realm Statecraft wave 3, 3.1): it had no
# caller, and the formal ask is now the match instrument (db/matches.py,
# statecraft_api `propose_match`), where the lord's own hand is one more choice
# of kin.


class BedFavouriteBody(BaseModel):
    cid: str | None = None


@router.post("/api/bed/favourite")
def player_bed_favourite(body: BedFavouriteBody):
    """THE FAVOURITE'S BED (db/bed_favourite.py): keep ONE of the lord's wives
    or concubines beside him at night (`cid`), change her, or clear her
    (`cid` null: he sleeps alone). She keeps her own chamber; only her night
    place follows. The women concerned remember it as a short-term memory.
    A cid that is not his living wife or concubine is refused (ok false,
    with a `reason`)."""
    from db import bed_favourite, drama_engine
    p = _player()
    return bed_favourite.choose(_conn, p[0], body.cid,
                                drama_engine.now_abs(_conn))


# THE WALK-OFF (the Epic B audit's gap, 2026-09-27). The lord walking away
# inside a room was client-only, so a hold never ended when he walked off.
# A report of more than WALK_OFF_M metres while he is in a bind (not `arm`,
# which walks together) ends it as a `walk` through the one choke point,
# bind_gate.moved — a coupling ended this way is BROKEN and rolls nothing.
# The client's own staging walk (to the bed, to her side) bills metres too,
# moments after the bind was made or changed: those reports fall inside
# WALK_OFF_GRACE_S of idle_engine's real-time stamp and are left alone.
WALK_OFF_M = 1.5
WALK_OFF_GRACE_S = 12.0


def _walk_off(pid, pname, walked, own_walk=False):
    """-> {"lines", "deeds", "pose_broken"} when the walk ended a hold,
    else None. `own_walk`: the lord's own floor walk (PoseBody.own_walk) -
    the grace below is for the client's staging walks only. Never raises."""
    try:
        if not walked or float(walked) <= WALK_OFF_M:
            return None
        from db import bind_gate
        from db import idle_engine as _ie_w
        pose = bind_gate.bound_pose(pid)
        if not pose:
            return None
        # A WALKING HOLD (arm, or a TENDER hand in hand) walks with him
        # (plans/walk-together.md P1): a metres report is the hold walking.
        # An intimate layer on hands still ends on a walk (bind_rules).
        if (_ie_w.walking_hold_partners(pid)
                and (pose.get("nature") or "tender") == "tender"):
            return None
        ago = _ie_w.bind_changed_ago(pid)
        if ago is not None and ago < WALK_OFF_GRACE_S and not own_walk:
            return None
        out = bind_gate.moved(_conn, {"id": pid, "name": pname or "someone",
                                      "roles": ["Player"]},
                              "walk", player_id=pid)
        if not out or out.get("effect") != "ends":
            return None
        lines = list(out.get("lines") or [])
        deeds = list(out.get("deeds") or [])
        try:
            import mainref
            M = mainref.live_main()
            if M is not None:
                mode = _one("MATCH (g:GameState) RETURN g.current_mode")
                if mode and mode[0] == "parley":
                    # The talk's record: stage direction under the lord
                    # (the caption law), so the next reply reads it.
                    for ln in lines:
                        M.session_history.append((pname, ln))
                deeds = M.mask_deeds(pid, deeds) or deeds
        except Exception as exc:
            print(f"[bind] walk-off record skipped: {exc}")
        print(f"[bind] the lord walked {float(walked):.1f} m off his "
              f"{pose.get('verb')} ({pose.get('nature') or 'tender'})")
        return {"lines": lines, "deeds": deeds,
                "pose_broken": out.get("pose_broken")}
    except Exception as exc:
        print(f"[bind] walk-off check skipped: {exc}")
        return None


# THE PLACEMENT ENDS WHERE THE LORD WALKS OFF (the wheel's Pose tab,
# db/bind_gate.place). A settled position more than PLACE_MOVED_M from the one
# stored is a walk of his own (or a change of scene) and ends the placement
# he stood in. The client's own staging walk to the spot posts with
# `keep_place` and never reaches here. (A 12 s grace once stood here too; it
# swallowed a true walk-off made soon after taking a place, and the next
# roster walked him back — review 2026-10-07.)
PLACE_MOVED_M = 0.3


def _clear_placement_if_moved(pid, prior, x, z, ref):
    """Drop the player's placement when this pose post moved him. Never
    raises."""
    try:
        px, pz = (prior or {}).get("x"), (prior or {}).get("z")
        if px is None or pz is None or x is None or z is None:
            return
        same_scene = not (prior or {}).get("ref") or (prior or {}).get("ref") == ref
        moved = (not same_scene) or \
            ((float(x) - float(px)) ** 2 + (float(z) - float(pz)) ** 2) ** 0.5 \
            > PLACE_MOVED_M
        if not moved:
            return
        from db import pose_book
        if pose_book.placed_ago(_conn, pid) is not None:
            pose_book.clear_placement(_conn, pid)
            print(f"[place] the lord walked off his placement ({pid})")
        # ...and whoever stood before, behind or beside him stands so to no
        # one now (pose_book's mirror law: the target moved). Without it a
        # soul who had stepped up to him read "standing before" him after he
        # crossed the room (grounding, 2026-11-10).
        if pose_book.clear_placements_to(_conn, pid):
            print("[place] the lord walked off: placements toward him dropped")
        rec = pose_book._load(_conn).get(pid)
        facing, _ = pose_book.facing_of(rec)
        if facing:
            from db import drama_engine
            now_min = drama_engine.now_abs(_conn)
            room_id = (rec or {}).get("room") or ref
            pose_book.set_facing(_conn, pid, None, room_id, now_min)
            print("[face] the lord walked off his facing")
    except Exception as exc:
        print(f"[place] walk-off clear skipped: {exc}")


def _book_player_station(pid, room, body):
    """The player's seat lives in pose_book only. `stand` books the floor;
    an explicit station is claimed through act_engine's own claim unless the
    book already holds it (/api/act booked it first). Fail-soft."""
    try:
        from db import pose_book, drama_engine
        now = drama_engine.now_abs(_conn)
        if body.stand:
            pose_book.hold_floor(_conn, pid, room, "stand", now, src="act")
            pose_book.drop_parley_pose(pid)
            return
        base, slot = pose_book.split_slot(body.station)
        rec = pose_book.peek(_conn, pid, now)
        held, _hs = pose_book.split_slot((rec or {}).get("station"))
        if rec and rec.get("room") == room and held == base                 and (slot is None or slot == _hs):
            return
        import act_engine
        assets = act_engine.affordances_for(_conn, room)["assets"]
        asset = next((a for a in assets if a.get("id") == base), None)
        if asset:
            pose_book.claim(_conn, pid, room, asset,
                            "lie" if asset.get("kind") == "rest" else "sit", now,
                            slot=slot, assets=assets, src="act")
    except Exception as exc:
        print(f"[pose] book skipped: {exc}")


class RiseBody(BaseModel):
    cid: str


@router.post("/api/pose/rise")
def npc_rise(body: RiseBody):
    """BODY AUTHORITY P3: a soul of the lord's room gets up for a beat the
    server began but never booked - she walks up to him (an entry event), his
    page goes to a knock or back to his corner, a blow or a bout crosses the
    room, a fight stands her out of her chair. The client asks HERE before it
    walks her and applies the answer; it never lets her chair go on its own.
    A floor hold (stand), so the next room read does not sit her straight
    back down on her schedule's bench. A soul in a held pose is the hold's
    (its own end stands her), and only a soul in the lord's room is asked
    for. Fail-soft: {ok: false} changes nothing."""
    pid = _player()[0]
    room = _get_room(pid) if _get_room else None
    cid = (body.cid or "").strip()
    c_room = _get_room(cid) if (_get_room and cid) else None
    if not cid or cid == pid or not room or not c_room:
        return {"ok": False}
    if c_room != room:
        try:
            import mainref
            from db import earshot as _ear_rs
            m = mainref.live_main()
            locs = {**_live_locations(), pid: room, cid: c_room}
            members = getattr(m, "active_parley_members", None) if m is not None else None
            with _ear_rs.lord_scope():
                _ok_here = (_ear_rs.at_hand(room, cid, locs)
                            or _ear_rs.co_present(room, cid, locs, members))
        except Exception:
            _ok_here = False
        if not _ok_here:
            return {"ok": False}
    try:
        from db import bind_gate, drama_engine, idle_engine, pose_book
        held = idle_engine.pose_of(cid) or bind_gate.bound_pose(cid)
        # A plain WALKING hold (hand in hand, arm in arm: no shape, on no
        # one) takes her along on her feet - the lord walks a seated woman
        # off her bench by the hand, so she rises first (steerHoldLock).
        # Every other hold is the hold's: its own end stands her.
        if held and not (held.get("verb") in idle_engine.WALKING_HOLDS
                         and not held.get("variant") and not held.get("on")):
            return {"ok": False, "held": True}
        now = drama_engine.now_abs(_conn)
        rec = pose_book.peek(_conn, cid, now)
        # A stand she already holds here keeps it, unless it is about to
        # run out (a rise from an earlier beat): this beat gets its own.
        if not (rec and not rec.get("station") and rec.get("verb") == "stand"
                and rec.get("room") == c_room
                and (rec.get("until") is None
                     or int(rec["until"]) >= now + pose_book.RISE_HOLD_MIN)):
            # Her own short hold (pose_book.RISE_HOLD_MIN), not a chosen
            # stand's two hours: the hour seats her again soon after.
            pose_book.hold_rise(_conn, cid, c_room, now)
        # On her feet, the talk's acted pose or stance for her is stale:
        # body_truth reads a stance ahead of the book.
        pose_book.drop_parley_pose(cid)
    except Exception as exc:
        print(f"[pose] rise skipped for {cid}: {exc}")
        return {"ok": False}
    return {"ok": True, "pose": {"station_id": None, "kind": "stand", "verb": "stand"}}


def _settle_drawn_arrival(pid, node, x, z):
    """(w1 gate; PLAN_CT2 T4b, PLAN_SALLY D3) A pose pinned on ground his scene draws (the castle his town draws, an
    estate's hamlet: move_engine.on_drawn_ground) is his arrival there - he never travels onto it. The accepted
    walk-together ends as main's travel ends one on arrival (remembered for the talk); a guide's lead by the lead
    lane's own arrival (idle_engine._advance_leads), the pump gate bounded as every walk's lanes. Never raises."""
    try:
        import move_engine
        import mainref
        from db import idle_engine as _ie
        pw = _ie.player_walk()
        if pw and move_engine.on_drawn_ground(node, pw["place_id"], x, z):
            _ie.clear_player_walk()
            _ie.mark_arrived(pw["partner"], pw["place_id"], _ie._room_name_str(_conn, pw["place_id"]), pw["player"])
        m = mainref.live_main()
        if m is None:
            return
        for _cid_la, _n_la in list(_ie._notes.items()):
            _la = (_n_la or {}).get("lead_arrived")
            if _la and move_engine.on_drawn_ground(node, _la.get("dest"), x, z):
                _nm_la = _la.get("name") or "Someone"
                _dn_la = _la.get("dest_name") or ""
                if _cid_la in getattr(m, "active_parley_members", ()):
                    m.session_history.append((_nm_la, f"*{_nm_la} halts at the {_dn_la}.*"))
                _n_la.pop("lead_arrived", None)
                _ie.mark_arrived(_cid_la, _la.get("dest"), _dn_la, _la.get("t_cid") or pid)
        if not any(move_engine.on_drawn_ground(node, ((n or {}).get("lead") or {}).get("dest"), x, z)
                   for n in list(_ie._notes.values())):
            return
        from db import drama_engine as _de
        with _ie.pump_gate(0.25) as got:
            if got:
                _ie._advance_leads(_conn, node, m.character_locations, [], pid, [], _de.now_abs(_conn))
    except Exception as exc:
        print(f"[pose] the drawn ground's arrival skipped at {node}: {exc}")


@router.post("/api/pose")
def set_player_pose(body: PoseBody):
    """
    Reposition within the CURRENT space (walk across the room, sit at a
    station, stroll the courtyard). The walk itself costs real minutes,
    proportional to distance; changing rooms/places still goes through
    /api/room/travel.
    """
    p = _player()
    pid = p[0]
    live = _get_room(pid) if _get_room else None
    if not live:
        node = _located_node(pid)
        live = node[0] if node else None
    if not live:
        raise HTTPException(status_code=400, detail="You are nowhere that can be stood in")
    ref = None
    if body.ref:
        # The client names the scene it drew — accept it when it is the
        # player's own node, an ancestor (the bailey scene is keyed by
        # the fort while the player stands in a room of its keep), or the
        # outdoor scene this node is drawn in (drawn castle fort -> town,
        # estate hamlet -> estate fort; P3.1 R-W3 #16).
        try:
            import move_engine
            from db import earshot as _ear_ref
            if (body.ref == live or body.ref in move_engine.ancestry(live)
                    or body.ref == _ear_ref.scene_of(_conn, live)):
                ref = body.ref
        except Exception:
            ref = None
    if not ref:
        ref = live
    row = _node(ref)
    kind = "room" if row and row[2] == "Room" else "settlement"

    from db.pose_store import get_pose, set_pose

    # Time passes underfoot everywhere you walk — one minute per 5m,
    # cumulative so short hops aren't lost to rounding: the leftover metres
    # ride along on the pose itself until they cross the next threshold, and
    # so survive a save. The arithmetic lives in world_clock with the rest of
    # the tunables; the client reports metres and reads `minutes` back, so
    # there is exactly ONE accumulator and it is this one.
    import world_clock
    prior = get_pose(_conn, pid) or {}
    _walk_mpm = (world_clock.OUTDOOR_METRES_PER_MINUTE if kind != "room"
                 else world_clock.METRES_PER_MINUTE)
    _prior_carry = float(prior.get("walk_carry_m") or 0.0)
    _old_mpm = prior.get("walk_carry_mpm")
    if _old_mpm is None and prior.get("kind"):
        _old_mpm = (world_clock.OUTDOOR_METRES_PER_MINUTE if prior.get("kind") != "room"
                    else world_clock.METRES_PER_MINUTE)
    if _old_mpm and float(_old_mpm) != float(_walk_mpm):
        _prior_carry = _prior_carry * (_walk_mpm / float(_old_mpm))
    minutes, carry_m = world_clock.minutes_for_distance(
        _prior_carry, body.walked, metres_per_minute=_walk_mpm)

    if body.x is None or body.z is None:
        # Metres only (a walk still in progress). Keep the WHOLE prior pin —
        # ref, coordinates and station together — so what is stored stays a
        # self-consistent pair. Writing live coordinates under a stale ref is
        # exactly the corruption this branch exists to avoid; the walk's
        # settle() call supplies the honest position a moment later.
        pose = dict(prior)
        pose.pop("station", None)     # pre-P1c saves: the book owns it now
        pose.pop("verb", None)
        pose["walk_carry_m"] = carry_m
        pose["walk_carry_mpm"] = _walk_mpm
        if not pose.get("ref"):
            pose.update({"kind": kind, "ref": ref})
    else:
        pose = {"kind": kind, "ref": ref, "x": body.x, "z": body.z,
                "walk_carry_m": carry_m, "walk_carry_mpm": _walk_mpm}
        if not body.keep_place:
            _clear_placement_if_moved(pid, prior, body.x, body.z, ref)
    set_pose(_conn, pid, pose)
    _live_sc = None
    if body.x is not None and body.z is not None:
        try:
            from db import earshot as _ear_mv
            _sc_mv = _ear_mv.scene_of(_conn, ref)
            _live_sc = _ear_mv.scene_of(_conn, live)
            if (_sc_mv
                    and (prior.get("ref") == ref
                         or (prior.get("ref")
                             and _ear_mv.scene_of(_conn, prior.get("ref")) == _sc_mv))
                    and isinstance(prior.get("x"), (int, float))
                    and isinstance(prior.get("z"), (int, float))):
                _ear_mv.note_lord_moved(
                    _sc_mv, (float(prior["x"]), float(prior["z"])),
                    (float(body.x), float(body.z)))
        except Exception:
            pass
    if body.stand or body.station:
        _book_player_station(pid, live, body)
    if body.x is not None and body.z is not None and (ref == live or (_live_sc and ref == _live_sc)):
        _settle_drawn_arrival(pid, ref, body.x, body.z)

    date_s, time_s = _game_clock()[2:4]
    world = None
    if minutes > 0:
        # Walking spends time, and every spent minute steps the world ONCE.
        # dispatch_idle=False and a bounded lock budget: a walk must never
        # wait on an LLM call, nor behind a pulse that is running one. If the
        # pump is busy the feet lanes skip this action and the next pulse
        # catches them up — a hunt slows, it never stalls.
        world = world_clock.advance(
            _conn, minutes, reason="walk", dispatch_idle=False,
            lanes_timeout_s=world_clock.PUMP_WAIT["walk"])
        date_s, time_s = world["date_s"], world["time_s"]
        # (The old `queue_idle_act` roll is gone: it fired a retired no-op
        # off an unseeded random(), which is exactly the kind of thing
        # seed_for exists to forbid.)

    # Deliver anything the background world did since we last spoke.
    try:
        import tick_engine
        ambient = tick_engine.drain_ambient()
    except Exception:
        ambient = []
    events = ((world["events"] if world else []) + ambient)[:4]
    walk_off = _walk_off(pid, p[1], body.walked, own_walk=body.own_walk)
    return {"ok": True, "pose": pose, "minutes": minutes, "date": date_s, "time": time_s,
            "events": events,
            "moved": (world["moved"] if world else 0),
            "refresh": bool((world and world["moved"]) or walk_off),
            # The hold his walk ended, if any: the deed line and the churn.
            "pose_broken": (walk_off or {}).get("pose_broken"),
            "deeds": (walk_off or {}).get("deeds") or []}


class SneakBody(BaseModel):
    on: bool | None = None  # None = toggle


@router.post("/api/player/sneak")
def set_player_sneak(body: SneakBody):
    """Slip into (or out of) a skulk. Costs no minutes; holds until you are
    seen or stand tall again. Not mid-parley, not on the open road — and if
    someone in the room is watching, the moment to slip away never comes
    (a soft refusal: no event, no rumor, just their eyes on you)."""
    p = _player()
    pid = p[0]
    mode = _one("MATCH (g:GameState) RETURN g.current_mode")
    if mode and mode[0] == "parley":
        raise HTTPException(status_code=409,
                            detail="You are face to face — end the parley first.")
    from db import sneak_state
    from db import drama_engine
    sneak_state.ensure_column(_conn)
    now_min = drama_engine.now_abs(_conn)
    currently = sneak_state.is_sneaking(_conn, pid)
    want = (not currently) if body.on is None else bool(body.on)

    if want:
        from db.schedule_model import _journey_of
        from db import deed_menu as _dm_sn
        import travel_api as _ta_sn
        _j_sn = _journey_of(_conn, pid)
        _r_sn = _get_room(pid) if _get_room else _live_locations().get(pid)
        if _dm_sn.is_road_held(_conn, _r_sn) or (
            _j_sn and _j_sn.get("state") != "at_stop"
            and _r_sn not in (_ta_sn.CAMP_ROOM_ID, _ta_sn.DECK_ROOM_ID)
        ):
            raise HTTPException(status_code=409,
                                detail="You are on the road — nothing here to hide behind.")

    narration = None
    if want and not currently:
        observers = []
        room = None
        try:
            import mainref
            from db import earshot as _ear_sn
            main_mod = mainref.live_main()
            locations = getattr(main_mod, "character_locations", {}) or {}
            room = _get_room(pid) if _get_room else locations.get(pid)
            if room:
                with _ear_sn.lord_scope() as _ears:
                    hour = (now_min % 1440) // 60
                    day_key = drama_engine.date_of_abs(now_min).isoformat()
                    # (w2+3 review carbon-M01) an unpinned street pose (just arrived) sees no one
                    # by street sight: fall back to the room's own glance, never skip them all
                    _on_street = (_ears is not None and _ears.mode == "street"
                                  and _ears.street_room(room) and _ears.lord_xz is not None)
                    for m in sneak_state.glance_roster(_conn, locations, room):
                        if _on_street and not _ears.sees(m["cid"]):
                            continue
                        m["_state"] = sneak_state._observer_state(m, hour, day_key)
                        try:
                            from db.door_locks import _shown_name
                            m["shown_name"] = _shown_name(_conn, pid, m["cid"])
                        except Exception:
                            pass
                        observers.append(m)
        except Exception as exc:
            print(f"[sneak] toggle observers skipped: {exc}")
        res = sneak_state.set_sneaking(_conn, pid, now_min, observers,
                                       room_id=room)
        sneaking = bool(res.get("sneaking"))
        narration = res.get("narration")
        if sneaking:
            narration = "You draw into the quiet places and move soft."
    elif not want and currently:
        sneak_state.clear_sneaking(_conn, pid, reason="manual")
        sneaking = False
        narration = "You straighten, and walk as a man with business again."
    else:
        sneaking = currently

    _gd, _gt, date_s, time_s = _game_clock()
    return {"ok": True, "sneaking": sneaking, "narration": narration,
            "date": date_s, "time": time_s}


# ---------------------------------------------------------------------------
# THE WARDROBE (clothes-values phase 2, docs/clothes_values_plan.md surface
# A). The player dresses from what he OWNS and can REACH — db/dressing
# decides the reach and every write goes through outfit_store.wear(). Out of
# a parley these deeds fire at once; in one they ride the folio's chips
# (main._execute_player_tokens). The old preset rack (/api/player/outfit)
# is gone: clothes are values, and no one owns everything.
# ---------------------------------------------------------------------------

class WardrobeWornBody(BaseModel):
    worn: dict[str, str | None] = {}


def _wardrobe_ctx():
    p = _player()
    pid = p[0]
    room = _get_room(pid) if _get_room else None
    return pid, p[1], p[11], room


def _wardrobe_view(pid, gender, room):
    from db import dressing, earshot
    with earshot.lord_scope():
        v = dressing.view(_conn, pid, room_id=room, gender=gender,
                          locations=_live_locations())
    if not v.get("ok"):
        raise HTTPException(status_code=409,
                            detail="The wardrobe is not ready in this world.")
    return v


def _wardrobe_deed(verb, worn=None):
    from db import dressing, earshot
    with earshot.lord_scope():
        pid, name, gender, room = _wardrobe_ctx()
        res = dressing.enact(_conn, pid, verb, worn, name=name, room_id=room,
                             locations=_live_locations())
        if not res.get("ok"):
            raise HTTPException(status_code=409, detail={
                "reason": res.get("reason"),
                "narration": (res.get("line") or "").strip("*")})
        out = _wardrobe_view(pid, gender, room)
        _gd, _gt, date_s, time_s = _game_clock()
        out.update({"narration": res.get("self_line") if res.get("changed", True)
                    else None,
                    "clothing": res.get("clothing"), "date": date_s,
                    "time": time_s})
        return out


@router.get("/api/wardrobe")
def get_wardrobe():
    """The player's wardrobe: what he wears, every garment he owns with its
    reach tag (worn / carried / here / packed / away), the places, and the
    derived sentence. The wardrobe is minted the first time it is opened."""
    from db import earshot
    with earshot.lord_scope():
        pid, _name, gender, room = _wardrobe_ctx()
        return _wardrobe_view(pid, gender, room)


@router.post("/api/wardrobe/preview")
def post_wardrobe_preview(body: WardrobeWornBody):
    """The sentence and soft notes for a proposed set — nothing is worn."""
    from db import dressing, earshot
    with earshot.lord_scope():
        pid, _name, _gender, room = _wardrobe_ctx()
        res = dressing.preview(_conn, pid, body.worn or {}, room_id=room,
                               locations=_live_locations())
        if not res.get("ok") and res.get("reason") == "not_ready":
            raise HTTPException(status_code=409,
                                detail="The wardrobe is not ready in this world.")
        return res


@router.post("/api/wardrobe/dress")
def post_wardrobe_dress(body: WardrobeWornBody):
    """Put on {slot: item_id | null}: an id puts that garment on, null takes
    the place off, a place not named is left as it is. An item out of reach
    or not his is refused (409)."""
    return _wardrobe_deed("dress", body.worn or {})


class AutoCoatBody(BaseModel):
    enabled: bool = True


@router.post("/api/wardrobe/auto_coat")
def post_wardrobe_auto_coat(body: AutoCoatBody):
    """Toggle automatic winter-coat dressing when the player crosses indoors
    <-> outdoors in cold weather (default on; mirrors /api/editor/toggle)."""
    from db import winter_coat
    return {"enabled": winter_coat.set_auto_dress(body.enabled)}


@router.get("/api/wardrobe/plain_wish")
def get_wardrobe_plain_wish():
    """The {slot: item_id | null} that puts the lord in his plain riding set
    (db/wardrobe.plain_wish) — send it to POST /api/wardrobe/dress, or arm it
    as the `dress` chip's `worn`. null when he has no plain set (an old
    world, or a soul that was never seeded one), so the self wheel's "Dress
    plainly" shows only for a lord who carries it."""
    from db import wardrobe
    pid, _name, _gender, _room = _wardrobe_ctx()
    try:
        return wardrobe.plain_wish(_conn, pid) or None
    except Exception as exc:
        print(f"[wardrobe] plain_wish skipped: {exc}")
        return None


class WardrobeHairBody(BaseModel):
    style: str | None = None       # one of the view's hair.options ids; None = his own way


@router.post("/api/wardrobe/hair")
def post_wardrobe_hair(body: WardrobeHairBody):
    """The wardrobe's hair row (bugs/triaged/20261120-220110-...-change-my-hai): wear the hair
    another way its length allows. 409 {reason, narration} when it cannot be; else the view, with
    a narration when the style changed (the panel's cue to watch the re-bake)."""
    from db import dressing, earshot
    with earshot.lord_scope():
        pid, _name, gender, room = _wardrobe_ctx()
        res = dressing.set_hair_style(_conn, pid, body.style)
        if not res.get("ok"):
            raise HTTPException(status_code=409, detail={"reason": "hair", "narration": res.get("reason") or ""})
        out = _wardrobe_view(pid, gender, room)
        _gd, _gt, date_s, time_s = _game_clock()
        out.update({"narration": "You dress your hair another way." if res.get("changed") else None,
                    "clothing": None, "date": date_s, "time": time_s})
        return out


class BarberBody(BaseModel):
    length: str


@router.get("/api/player/barber")
def get_player_barber():
    """The barber's window (bugs/triaged/20261120-220110-...-change-my-hai): inside a town
    Barber-Surgeon's shop, the lengths his hair may be cut to, the fee and whether the barber is
    there and open (db/town_services.barber_view)."""
    from db import town_services
    p = _player()
    return town_services.barber_view(_conn, p[0], {**_live_locations(), p[0]: _lord_spot(p[0])})


@router.post("/api/player/barber")
def post_player_barber(body: BarberBody):
    """Have the hair cut to `length` (shorter). Reply {ok: false, reason} or {ok: true, paid,
    length, minutes, date, time, coin}; in a talk with the barber the clock only moves."""
    from db import town_services
    p = _player()
    r = town_services.cut_hair(_conn, p[0], {**_live_locations(), p[0]: _lord_spot(p[0])},
                               body.length)
    if not r.get("ok"):
        return {"ok": False, "reason": r.get("reason") or "No cut."}
    snap = r.pop("clock") or {}
    _gd, _gt, date_s, time_s = _game_clock()
    coin_row = _one("MATCH (c:Character {id: $id}) RETURN coalesce(c.gold, 0)", {"id": p[0]})
    return {**r, "date": snap.get("date_s") or date_s, "time": snap.get("time_s") or time_s,
            "events": (snap.get("events") or [])[:4], "refresh": bool(snap.get("moved")),
            "coin": int(coin_row[0]) if coin_row else 0}


@router.post("/api/wardrobe/undress")
def post_wardrobe_undress():
    """Everything off; what was worn is carried, and remembered for Dress
    again."""
    return _wardrobe_deed("undress")


@router.post("/api/wardrobe/redress")
def post_wardrobe_redress():
    """Put back on what was taken off, for the pieces still within reach."""
    return _wardrobe_deed("redress")


class WardrobeHoodBody(BaseModel):
    up: bool | None = None


class WardrobeWashBody(BaseModel):
    item_ids: list[str] | None = None


class WardrobeBurnBody(BaseModel):
    item_id: str


@router.post("/api/wardrobe/hood")
def post_wardrobe_hood(body: WardrobeHoodBody):
    """Pull a worn hood or hooded cloak up or down."""
    from db import dressing, earshot
    with earshot.lord_scope():
        pid, _name, _gender, _room = _wardrobe_ctx()
        res = dressing.toggle_hood(_conn, pid, up=body.up)
        if not res.get("ok"):
            return {"ok": False, "reason": res.get("reason") or "not wearing a hood"}
        up = bool(res.get("hood_up"))
        gname = res.get("garment") or "hood"
        return {**res, "narration": (f"You pull your {gname} up over your head."
                                     if up else f"You push your {gname} back.")}


@router.post("/api/wardrobe/wash")
def post_wardrobe_wash(body: WardrobeWashBody):
    """Wash blood or intimacy stains out of worn and carried garments (10 min per item)."""
    import world_clock
    from db import drama_engine as _de_w, earshot, wardrobe
    with earshot.lord_scope():
        pid, pname, _gender, room = _wardrobe_ctx()
        if room and not wardrobe.room_has_water(_conn, room):
            return {"ok": False, "washed": [], "reason": "no water source here",
                    "narration": "There is no tub, well, or running water here."}
        now_min = int(_de_w.now_abs(_conn) or 0)
        want = set(body.item_ids) if body.item_ids is not None else None
        all_st = list(wardrobe.all_stains(_conn, pid))
        blood_before = [s for s in all_st
                        if s.get("kind") == "blood" and (want is None or s.get("item_id") in want)]
        if not blood_before and want is not None:
            for iid, b in wardrobe._owned_blobs(_conn, pid).items():
                if iid in want and isinstance(b.get("stain"), dict) and b["stain"].get("kind") == "blood":
                    blood_before.append({"item_id": iid, "kind": "blood"})
        washed = wardrobe.wash_garments(_conn, pid, item_ids=body.item_ids, now_min=now_min)
        if not washed:
            return {"ok": False, "washed": [], "reason": "nothing to wash",
                    "narration": "Nothing you carry needs washing."}
        minutes = 10 * len(washed)
        snap = world_clock.advance(
            _conn, minutes, reason="wardrobe_wash", dispatch_idle=False,
            lanes_timeout_s=world_clock.PUMP_WAIT["act"])
        now_after = int(_de_w.now_abs(_conn) or (now_min + minutes))
        witnessed = False
        if blood_before and room:
            try:
                from db import light_state as _ls_w, sneak_state as _sn_w
                lvl = str((_ls_w.room_light(_conn, room) or {}).get("level") or "lit").lower()
                if lvl not in ("dark", "pitch"):
                    locs = _live_locations()
                    hour = (now_after % 1440) // 60
                    day_key = _de_w.date_of_abs(now_after).isoformat()
                    for obs in _sn_w.glance_roster(_conn, locs, room):
                        ocid = obs.get("cid")
                        if not ocid or ocid == pid or obs.get("is_placeholder"):
                            continue
                        if _sn_w._observer_state(obs, hour, day_key).get("asleep"):
                            continue
                        witnessed = True
                        known = _sn_w.witness_identifies(_conn, ocid, pid, room_id=room,
                                                         now_min=now_after, room_level=lvl)
                        who = pname if known else _sn_w.apparent_descriptor(_conn, pid)
                        _de_w._witness_memory(
                            _conn, {"id": f"laundry_wash_{pid}_{now_after}", "abs_minute": now_after,
                                    "juiciness": 6, "subject_id": pid if known else "",
                                    "target_id": "", "room_id": room},
                            obs, f"I saw {who} scrubbing dark blood from their clothes in haste.")
            except Exception as exc:
                print(f"[wardrobe] wash witness skipped: {exc}")
        narr = ("You scrub the stains out in cold water — though eyes in the room caught the red swirl."
                if witnessed else "You wash the stains cleanly from your garments.")
        return {"ok": True, "washed": washed, "minutes": minutes,
                "date": snap.get("date_s"), "time": snap.get("time_s"),
                "narration": narr, "witnessed": witnessed}


@router.post("/api/wardrobe/burn")
def post_wardrobe_burn(body: WardrobeBurnBody):
    """Destroy an owned worn or carried garment in a hearth (2 min)."""
    import world_clock
    from db import drama_engine as _de_b, earshot, wardrobe
    with earshot.lord_scope():
        pid, _name, _gender, room = _wardrobe_ctx()
        if room and not wardrobe.room_has_hearth(_conn, room):
            return {"ok": False, "reason": "no hearth here",
                    "narration": "There is no hearth or fire burning here."}
        now_min = int(_de_b.now_abs(_conn) or 0)
        res = wardrobe.burn_garment(_conn, pid, body.item_id, now_min=now_min)
        if not res.get("ok"):
            return {"ok": False, "reason": res.get("reason") or "cannot burn garment"}
        snap = world_clock.advance(
            _conn, 2, reason="wardrobe_burn", dispatch_idle=False,
            lanes_timeout_s=world_clock.PUMP_WAIT["act"])
        gname = res.get("name") or "garment"
        return {**res, "minutes": 2, "date": snap.get("date_s"), "time": snap.get("time_s"),
                "narration": f"You feed the {gname} to the hearth until only ash remains."}


# ---------------------------------------------------------------------------
# REACH (clothes-values phase 3, surfaces B and D). db/dressing validates
# every move; these doors only find the lord, his room and the live map.
# ---------------------------------------------------------------------------

class WardrobeItemBody(BaseModel):
    item_id: str


def _live_locations():
    try:
        import mainref
        return getattr(mainref.live_main(), "character_locations", {}) or {}
    except Exception:
        return {}


def _wardrobe_pack_move(verb, item_id):
    from db import dressing, earshot
    with earshot.lord_scope():
        pid, _name, gender, room = _wardrobe_ctx()
        locations = _live_locations()
        fn = dressing.pack if verb == "pack" else dressing.unpack
        res = fn(_conn, pid, item_id, room_id=room, locations=locations)
        if not res.get("ok"):
            raise HTTPException(status_code=409, detail={
                "reason": res.get("reason"), "narration": res.get("line")})
        v = dressing.view(_conn, pid, room_id=room, locations=locations,
                          gender=gender)
        if not v.get("ok"):
            raise HTTPException(status_code=409,
                                detail="The wardrobe is not ready in this world.")
        return v


@router.post("/api/wardrobe/pack")
def post_wardrobe_pack(body: WardrobeItemBody):
    """Surface B: a garment from the chest here into the saddle-roll of the
    page or valet standing with the lord (kept "carried", carrier = the
    page). Refused (409) for a garment not his, not in the chest here, worn,
    or a full roll (capacity dressing.ROLL_CAPACITY)."""
    return _wardrobe_pack_move("pack", body.item_id)


@router.post("/api/wardrobe/unpack")
def post_wardrobe_unpack(body: WardrobeItemBody):
    """Surface B: a garment from the saddle-roll back into the lord's chest
    (his chamber, where he must stand, the page beside him)."""
    return _wardrobe_pack_move("unpack", body.item_id)


def _chest_ctx():
    pid, _name, _gender, room = _wardrobe_ctx()
    return pid, room, _live_locations()


@router.get("/api/wardrobe/chest")
def get_wardrobe_chest():
    """Surface D: the chest of the chamber the lord stands in when it is not
    his own — its owners' garments grouped by owner (their wardrobes minted
    now), each tagged by whether the owner would know it anywhere, and who
    is watching. 409 where there is no one else's chest."""
    from db import dressing
    pid, room, locations = _chest_ctx()
    v = dressing.chest_view(_conn, pid, room, locations=locations)
    if not v.get("ok"):
        raise HTTPException(status_code=409, detail={
            "reason": v.get("reason"), "narration": v.get("line")})
    return v


@router.post("/api/wardrobe/take")
def post_wardrobe_take(body: WardrobeItemBody):
    """Surface D, Take: THEFT through the existing path
    (sneak_state.theft_witness_check — the caught event, the justice case,
    the witness's memory), then the garment is his, carried by him, and
    stamped `taken_from` its owner of record. Returns the chest again with
    the narration and the feed lines."""
    from db import dressing
    from db import drama_engine
    pid, room, locations = _chest_ctx()
    events = []
    res = dressing.take(_conn, pid, body.item_id, room, locations,
                        drama_engine.now_abs(_conn), events)
    if not res.get("ok"):
        raise HTTPException(status_code=409, detail={
            "reason": res.get("reason"), "narration": res.get("line")})
    v = dressing.chest_view(_conn, pid, room, locations=locations)
    if not v.get("ok"):
        v = {"ok": True, "room": room, "groups": [], "watchers": []}
    _gd, _gt, date_s, time_s = _game_clock()
    v.update({"narration": res.get("narration"), "seen": res.get("seen"),
              "events": events, "date": date_s, "time": time_s})
    return v


# THE ONE LINE BETWEEN A WALK AND A JOURNEY (journey-ghost, 2026-09-26).
# /api/player/travel finishes a trip inside its own request only within the
# same place, or at or under this many minutes on foot. Anything longer is a
# JOURNEY: the map table's, with its muster, halts, tolls and road events —
# and this endpoint refuses it (409 "too_far") rather than skip the road.
# travel_api._build_plan reads the same rule (simple_trip) for its "Simply
# travel there" case, so the dock never offers a walk this door would refuse.
SIMPLE_WALK_MAX_MIN = 30


def simple_trip(chain, target_id, mode="foot", engine=None, hidden=None):
    """How /api/player/travel judges a trip from `chain` to `target_id`,
    without taking it. Raises the endpoint's own refusals (400 no source,
    404 no target / no road). Returns
      {"source_id", "route", "total_minutes", "minutes", "same_place",
       "simple"}
    where `minutes` is the overworld leg (local gate-walks are noise) and
    `simple` means the endpoint finishes it here: the same place, or a walk
    of at most SIMPLE_WALK_MAX_MIN minutes."""
    if hidden is None:
        hidden = _hidden_ids()
    if hidden:
        chain = _visible_chain(chain, hidden)
    source_id = None
    for link in chain:
        if link["type"] in ("Structure", "Settlement", "Village", "County", "Fortification"):
            source_id = link["id"]
            break
    if source_id is None and chain:
        source_id = chain[0]["id"]
    if source_id is None:
        raise HTTPException(status_code=400, detail="Player has no known location to travel from")

    if hidden and target_id in hidden:
        raise HTTPException(status_code=404, detail=f"Destination {target_id} not found")
    target = _node(target_id)
    if not target:
        raise HTTPException(status_code=404, detail=f"Destination {target_id} not found")
    t_chain = _chain_from(target); t_chain_ids = {l["id"] for l in t_chain}
    if hidden and (t_chain_ids & hidden):
        raise HTTPException(status_code=404, detail=f"Destination {target_id} not found")
    # P11b: a besieged castle and its own town - the gate between them may be barred (war_leaguer)
    from db import war_leaguer as _wl_walk
    _barred = _wl_walk.walk_gate(_conn, source_id, target_id)
    if _barred:
        raise HTTPException(status_code=423, detail={"reason": "besieged", "message": _barred})

    # The caller's engine when it has one: travel_api plans before, or
    # without, player_api's own engine being set (errand_probe crashed on a
    # None here after journey-ghost merged).
    eng = engine or _route_engine
    if eng is None:
        raise HTTPException(status_code=503, detail="The road network is not loaded")
    # THE SAME-PLACE CHECK COMES BEFORE THE ROAD (2026-10-20). A keep's own
    # structures are not all in RouteEngine, so asking it for a route from
    # "here" to "here" answered a 404 "No route found" and the Travel chip on
    # a row for someone in the keep you stand in did nothing. Containment is
    # settled first; a missing route is a refusal only when the places are apart.
    s_ham = {hf for l in chain if l["type"] == "Hamlet" for hf in (_hamlet_fort(l["id"]),) if hf}
    s_chain_ids = {l["id"] for l in chain} | s_ham
    t_chain_ids |= {hf for l in t_chain if l["type"] == "Hamlet" for hf in (_hamlet_fort(l["id"]),) if hf}
    # Already standing in the very place named: nothing to walk.
    already_here = bool(target_id == source_id
                        or (chain and target_id == chain[0]["id"]))
    contained_same = bool(
        target_id in s_chain_ids
        or source_id in t_chain_ids
        or (s_ham & t_chain_ids)
        or any(
            l["id"] in t_chain_ids
            for l in chain
            if l["type"] in ("Settlement", "Village", "Fortification")
        )
    )
    if already_here:
        res = {"success": True, "total_time_minutes": 0, "segments": [],
               "same_location": True}
    else:
        def _route_anchor(loc_id, loc_chain):
            resolve = getattr(eng, "resolve_location", None)
            if callable(resolve) and resolve(loc_id) is None:
                for link in loc_chain:
                    if link["type"] in ("Fortification", "Settlement", "Village", "County", "Structure"):
                        if resolve(link["id"]) is not None:
                            return link["id"]
            return loc_id

        wh = getattr(eng, "with_hidden", None)
        if callable(wh):
            with wh(hidden):
                route_src = _route_anchor(source_id, chain)
                route_tgt = _route_anchor(target_id, t_chain)
                res = eng.get_route_between(route_src, route_tgt, mode=mode)
        else:
            route_src = _route_anchor(source_id, chain)
            route_tgt = _route_anchor(target_id, t_chain)
            res = eng.get_route_between(route_src, route_tgt, mode=mode)
        if not res.get("success"):
            if not contained_same:
                raise HTTPException(status_code=404, detail=res.get("error", "No route found"))
            # Same place, but the engine cannot draw a road between two of
            # its own rooms: a stroll, not a refusal.
            res = {"success": True, "total_time_minutes": 0, "segments": [],
                   "same_location": True}
    total_minutes = max(5, int(round(res.get("total_time_minutes", 0))))

    # Same PLACE (settlement, castle grounds, even the same building tree):
    # walking distance, no road journey.
    same_place = bool(
        target_id in s_chain_ids
        or source_id in t_chain_ids
        or (s_ham & t_chain_ids)
        or any(
            l["id"] in t_chain_ids
            for l in chain
            if l["type"] in ("Settlement", "Village", "Fortification")
        )
        or res.get("same_location") or res.get("same_settlement")
    )

    # The overworld leg carries the journey; local gate-walks are noise.
    ow = next(
        (s for s in res.get("segments", []) if str(s.get("type", "")).startswith("overworld")),
        None,
    )
    minutes = max(5, int(round((ow or {}).get("time_minutes", total_minutes))))
    return {"source_id": source_id, "route": res, "total_minutes": total_minutes,
            "minutes": minutes, "same_place": same_place,
            "already_here": already_here,
            "simple": same_place or minutes <= SIMPLE_WALK_MAX_MIN}


@router.get("/api/player/walk/{target_id}")
def player_walk(target_id: str, mode: str = "foot"):
    """Would /api/player/travel take the lord to `target_id` on his own feet
    right now, and how long would the walk be? Moves nothing. The county
    map's card asks this before it offers "Travel here", so the chip is
    shown only where the walk would happen (a far place gets only "Plan a
    journey"), and its hover says the minutes.
      {"walk": bool, "minutes": int | None, "same_place": bool,
       "reason": None | "on_the_road" | "too_far" | "no_road"}
    Any journey under way answers on_the_road: the POST refuses a party
    journey, and the old solo grace-finish is never offered from a card."""
    if _route_engine is None:
        return {"walk": False, "minutes": None, "same_place": False, "reason": "no_road"}
    p = _player()
    from db.schedule_model import _journey_of

    if _journey_of(_conn, p[0]):
        return {"walk": False, "minutes": None, "same_place": False, "reason": "on_the_road"}
    hidden = _hidden_ids()
    chain, _presumed = _player_chain(p[0], hidden=hidden)
    try:
        trip = simple_trip(chain, target_id, mode=mode, hidden=hidden)
    except HTTPException as exc:
        if isinstance(exc.detail, dict) and exc.detail.get("reason") == "besieged":
            return {"walk": False, "minutes": None, "same_place": False, "reason": "besieged",
                    "message": exc.detail.get("message")}
        return {"walk": False, "minutes": None, "same_place": False, "reason": "no_road"}
    if not trip["simple"]:
        return {"walk": False, "minutes": trip["minutes"], "same_place": False, "reason": "too_far"}
    return {"walk": True, "minutes": None if trip["same_place"] else trip["minutes"],
            "same_place": trip["same_place"], "reason": None}


class PlayerTravelBody(BaseModel):
    target_id: str
    mode: str = "foot"
    sally_confirm: bool = False     # the lord's yes to the sally port's odds (PLAN_SALLY S1e)


def _player_here():
    """Where the lord stands now (the real LOCATED_IN node: a captured lord was just placed by the sally)."""
    import move_engine
    return move_engine.player_node()


def _notice_signs(pid, final, events):
    """U5: arriving on a wild point, the lord may notice the signs of a hidden site (sites.notice_on_walk):
    his own eyes, a plain line in the arrival's events. Best-effort."""
    try:
        from db import sites as _sites
        _d = _game_clock()[0]
        line = _sites.notice_on_walk(_conn, pid, final, _d.toordinal()) if _d else None
        if line:
            events.append(line)
            return True
    except Exception as exc:
        print(f"[travel] notice skipped: {exc}")
    return False


def _carry_party(old_node, final, events):
    """A walk has exactly ONE mover and everyone else is CARRIED. place_player
    writes only the lord, so a soul at his heels was left standing where the walk
    began, to be caught up by the feet lanes on some later step -- and only where
    the place he arrives in has a bubble that steps them (Open Country phase 1).

    The carry is main's `_move_parley_hook`, the same carry-or-close judgement
    move_engine.move_player runs after every walk, judged per member: whoever
    keeps to his heels (a tail the door law admits) crosses with him; whoever does
    not is left where they stand and drops out of the talk with a leaver's
    bookkeeping; a lead is ended (this door is never a walk behind a leader, so
    `following_lead` stays False). Never a second hand-rolled mover.

    It asks first with noop=True (the hook's own peek: "does anyone walk with
    him?"), so a lord who walks alone pays nothing and closes nothing. Best
    effort: a failed carry costs the company a step, never the walk.

    bugs-1124 P2: player_travel no longer calls this after the fact - it
    passes `carry=` to place_player, which moves the company WITH him (a
    pulse between the two writes broke the hand-hold). Kept for callers that
    placed the lord already (wild_bubble_probe W7)."""
    if not old_node or old_node == final:
        return
    try:
        import mainref
        import move_engine
        hook = getattr(mainref.live_main(), "_move_parley_hook", None)
        if hook is None:
            return
        n_type = move_engine.node_type(final)
        if not hook(old_node, final, n_type, events, noop=True):
            return
        hook(old_node, final, n_type, events, noop=False)
    except Exception as exc:
        print(f"[travel] party carry skipped: {exc}")


def _repoint_pose(pid, old_node, new_node):
    """Re-point the lord's pose onto `new_node` (ref + kind, no x/z) after
    /api/player/travel moves him, instead of clearing it (P3.7, G#13): P1.5
    seats the lord indoors when no pose exists, so clearing on a short walk
    would teleport him indoors on reload."""
    if not new_node or new_node == old_node:
        return
    try:
        from db.pose_store import set_pose
        row = _node(new_node)
        kind = "room" if row and row[2] == "Room" else "settlement"
        set_pose(_conn, pid, {"kind": kind, "ref": new_node})
    except Exception as exc:
        print(f"[travel] pose re-point skipped: {exc}")


@router.post("/api/player/travel")
def player_travel(body: PlayerTravelBody):
    """
    Go somewhere NEAR on your own feet, and arrive in this same request: a
    hop inside the same place is instant, a walk of up to
    SIMPLE_WALK_MAX_MIN minutes spends its minutes first. Anything farther
    is a journey and is refused — 409 {"reason": "too_far"} — with nothing
    moved and no road row written: real travel is planned at the map table
    (travel_api), and the callers open the route planner aimed at the place.
    This door used to register an old-style solo row (no `v`) for the long
    case, which nothing in normal play ever advanced (journey-ghost).
    409 too if already on the road with a party.
    """
    if _route_engine is None:
        raise HTTPException(status_code=503, detail="Routing engine not configured")
    p = _player()
    pid = p[0]

    from db.schedule_model import _journey_of

    hidden = _hidden_ids()
    active = _journey_of(_conn, pid)
    if active:
        if active.get("v") == 2:
            # Party journeys are managed at the map table — no quiet
            # grace-finish that would strand the retinue mid-road.
            raise HTTPException(status_code=409, detail="You are already on the road with your party.")
        remaining = int(active.get("minutes_total", 0)) - int(active.get("minutes_done", 0))
        if remaining <= 60:
            # Nearly there anyway — arrive and carry on with the new plan.
            import tick_engine

            tick_engine.finish_journey(pid, advance_clock_minutes=max(0, remaining))
            chain, _presumed = _player_chain(pid, hidden=hidden)
        else:
            raise HTTPException(status_code=409, detail="You are already on the road.")

    chain, _presumed = _player_chain(pid, hidden=hidden)
    trip = simple_trip(chain, body.target_id, mode=body.mode, hidden=hidden)
    res = trip["route"]
    total_minutes, minutes = trip["total_minutes"], trip["minutes"]
    date_s, time_s = _game_clock()[2:4]

    def _parley_is_live():
        try:
            import mainref
            m = mainref.live_main()
            if m is None:
                return False
            if not (set(getattr(m, "active_parley_members", ()) or ()) - {pid}):
                return False
            _pm = _one("MATCH (g:GameState) RETURN g.current_mode")
            return bool(_pm and _pm[0] == "parley")
        except Exception:
            return False

    # Already standing in the place named: move nothing, spend nothing, and
    # answer 200 so the client can say so quietly (it was a 404 before).
    if trip.get("already_here"):
        return {
            "events": [],
            "journey": None,
            "already_here": True,
            "parley_kept": _parley_is_live(),
            "minutes": 0,
            "hours": 0.0,
            "days": 0.0,
            "segments": [],
            "arrived": {"chain": chain, "nav": _nav_from_chain(chain, hidden=hidden)},
            "date": date_s,
            "time": time_s,
        }

    # THE BESIEGED LORD'S DOOR (PLAN_SALLY S1e): stepping out of his walls is a sally (confirm, one roll, may be
    # caught); stepping into a leaguer's walls is refused; moves inside one enclosure and every unbesieged walk pass.
    if body.mode != "foot":     # D5: horse or carriage becomes foot at the postern - judge the trip on foot first
        from db import war_leaguer as _wl_m
        if _wl_m.siege_exit(_conn, _player_here(), body.target_id):
            trip = simple_trip(chain, body.target_id, mode="foot", hidden=hidden)
            res = trip["route"]
            total_minutes, minutes = trip["total_minutes"], trip["minutes"]
    if trip["simple"] or trip["same_place"]:
        import travel_api
        _caught = travel_api.walk_door(_player_here(), body.target_id, body.sally_confirm)
        if _caught:
            _arr = _visible_chain(_chain_from(_node(_player_here())), hidden)
            return {"events": [], "journey": None, "parley_kept": _parley_is_live(),
                    "minutes": 0, "hours": 0.0, "days": 0.0, "segments": [],
                    "arrived": {"chain": _arr, "nav": _nav_from_chain(_arr, hidden=hidden)},
                    "date": date_s, "time": time_s, **_caught}

    # A stroll within the same settlement isn't a road journey — instant.
    # The move engine applies the arrival law (a Structure resolves to its
    # entrance hall at home, the grounds gate at another lord's castle) and
    # writes BOTH stores — a raw Structure anchor used to enroll the player
    # in the castle roster and let the schedule pass yank him (the W0 bug).
    if trip["same_place"]:
        import move_engine
        # His company crosses WITH him (bugs-1124 P2: the party move, no
        # split write a pulse could see).
        _from = _player_here()
        _events = []
        _carry_out = {}
        final = move_engine.place_player(body.target_id,
                                         reason="travel/instant",
                                         hidden=hidden, carry=_events,
                                         carry_out=_carry_out)
        _repoint_pose(pid, _from, final)
        if _notice_signs(pid, final, _events):
            hidden = _hidden_ids()
        try:
            from db import render_ride as _rr_seen
            _rr_seen.record_town_seen(_conn, pid, final)
        except Exception as _ts_exc:
            print(f"[travel] town-seen record skipped: {_ts_exc}")
        arrived_chain = _visible_chain(_chain_from(_node(final)), hidden)
        return {
            "events": _events,
            "journey": None,
            "parley_kept": bool(_carry_out.get("parley_kept")),
            "minutes": total_minutes,
            "hours": round(total_minutes / 60.0, 1),
            "days": round(total_minutes / 1440.0, 2),
            "segments": [s.get("description", "") for s in res.get("segments", [])],
            "arrived": {"chain": arrived_chain, "nav": _nav_from_chain(arrived_chain, hidden=hidden)},
            "date": date_s,
            "time": time_s,
        }

    # Farther than a walk is a JOURNEY, and this door does not take one
    # (journey-ghost, 2026-09-26). It used to register an old-style solo row
    # (no `v`) and leave it for ticks to carry; only /api/tick's journey pass
    # ever advanced one, and the pulse, the walks and the talk all spend time
    # through world_clock.advance, which never touches journeys — so a trip
    # nobody waited out sat at "0 of 841 minutes" for good, parked on the map
    # at the lord's own seat, and seat_lord_indoors yielded to it at every
    # boot. Finishing it here instead would skip the road (tolls, road
    # events, the muster), so the answer is the map table: nothing moves, no
    # row is written, and the caller opens the planner aimed at the place.
    # 409 is /api/room/travel's own "too far to walk".
    if not trip["simple"]:
        raise HTTPException(status_code=409, detail={
            "reason": "too_far",
            "message": "Too far to simply walk — plan the journey."})

    # Half an hour's walk is not "a journey" — no road state, just arrive.
    # These minutes used to be written straight to GameState and step
    # NOTHING: a half-hour cross-town walk moved the clock and left the
    # world exactly where it stood. Spend them properly — the stride is
    # rapid rather than per-minute at this length (see plan_ticks), and
    # BEFORE place_player, keeping today's clock-then-place order so the
    # minutes are spent around where you set out from.
    import world_clock
    _tw = world_clock.advance(
        _conn, minutes, reason="travel_short", dispatch_idle=False,
        lanes_timeout_s=world_clock.PUMP_WAIT["travel_short"])
    import move_engine
    _from = _player_here()
    _events = []
    _carry_out = {}
    final = move_engine.place_player(body.target_id,
                                     reason="travel/short-walk",
                                     hidden=hidden, carry=_events,
                                     carry_out=_carry_out)
    _repoint_pose(pid, _from, final)
    if _notice_signs(pid, final, _events):
        hidden = _hidden_ids()
    try:
        from db import render_ride as _rr_seen
        _rr_seen.record_town_seen(_conn, pid, final)
    except Exception as _ts_exc:
        print(f"[travel] town-seen record skipped: {_ts_exc}")
    # LEAVING THE PLACE (Living Towns WP-N2): a walk out of a castle or a town
    # to a lone inn, a wild place or the next village stops every body that was
    # running - nothing there runs the league diff, and nobody is fed. The
    # destination's own pump switches them on again where one runs.
    try:
        from db import idle_engine as _ie_bank, drama_engine as _de_bank
        _ie_bank.bank_all_live(_conn, _de_bank.now_abs(_conn))
    except Exception as _bk_exc:
        print(f"[travel] bars not banked on leaving: {_bk_exc}")
    date_s, time_s = _tw["date_s"], _tw["time_s"]
    arrived_chain = _visible_chain(_chain_from(_node(final)), hidden)
    return {
        "events": _events,
        "journey": None,
        "parley_kept": bool(_carry_out.get("parley_kept")),
        "minutes": minutes,
        "hours": round(minutes / 60.0, 1),
        "days": round(minutes / 1440.0, 2),
        "segments": [s.get("description", "") for s in res.get("segments", [])],
        "arrived": {"chain": arrived_chain, "nav": _nav_from_chain(arrived_chain, hidden=hidden)},
        "date": date_s,
        "time": time_s,
    }


def primary_seat(conn, pid):
    """The player's PRIMARY county: (title_id, county_loc_id). The Count title
    named `title_player` if he holds it, else the lowest-tier title he holds
    (ORDER BY tier rank, id - never a bare LIMIT 1 over all titles). The
    county is that title's CAPITAL_LOCATION. (None, None) when he holds none.
    Military options, plans/military-options.md section 10."""
    rank = {"Count": 1, "Duke": 2, "King": 3, "Emperor": 4}
    res = conn.execute(
        "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) "
        "RETURN t.id, t.tier", {"p": pid})
    held = []
    while res.has_next():
        held.append(res.get_next())
    if not held:
        return (None, None)
    held.sort(key=lambda r: (0 if r[0] == "title_player" and r[1] == "Count" else 1,
                             rank.get(r[1], 9), r[0]))
    tid = held[0][0]
    res = conn.execute(
        "MATCH (t:TitleNode {id: $t})-[:CAPITAL_LOCATION]->(l:LocationNode) "
        "RETURN l.id ORDER BY l.id", {"t": tid})
    loc = res.get_next()[0] if res.has_next() else None
    return (tid, loc)


class SuccessionChooseBody(BaseModel):
    cid: str


@router.post("/api/player/succession/choose")
def player_succession_choose(body: SuccessionChooseBody):
    from db import heir as _heir_mod

    locations = None
    try:
        import mainref
        main_mod = mainref.live_main()
        locations = getattr(main_mod, "character_locations", None)
    except Exception:
        locations = None
    try:
        succ = _heir_mod.choose(_conn, body.cid, locations=locations)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"ok": True, "succession": succ}


class SuccessionGrowBody(BaseModel):
    max_days: int | None = None
    chunk_days: int | None = None


@router.post("/api/player/succession/grow")
def player_succession_grow(req: SuccessionGrowBody | None = Body(default=None)):
    """Grow an infant heir to INFANT_AGE, optionally in bounded chunks (OI-2156)."""
    import inspect
    from db import death_narrative, heir, span_engine
    from db.ages import INFANT_AGE

    pid = _player()[0]
    chunk = (req.max_days if req and req.max_days is not None
             else (req.chunk_days if req and req.chunk_days is not None else None))
    sig = inspect.signature(span_engine.run_to_birthday)
    if chunk is not None and "max_days_chunk" in sig.parameters:
        res = span_engine.run_to_birthday(_conn, pid, age=INFANT_AGE, max_days_chunk=int(chunk))
    else:
        res = span_engine.run_to_birthday(_conn, pid, age=INFANT_AGE)
    days_n = int(res)
    done = bool(res.get("done", True))
    out = {
        "ok": bool(res.get("ok")), "done": done, "dead": bool(res.get("dead")),
        "days": days_n, "days_done": int(res.get("days_done", days_n)),
        "days_total": int(res.get("days_total", max(1, days_n))),
        "progress_pct": int(res.get("progress_pct", 100 if done else 0)),
        "age": res.get("age"), "age_months": res.get("age_months"),
        "target_age": int(res.get("target_age", INFANT_AGE)),
        "date": res.get("date"), "events": list(res.get("events") or []),
    }
    if res.get("dead"):
        out["game_over"] = death_narrative.game_over_payload(_conn)
        out["succession"] = heir.pending(_conn)
    return out


@router.post("/api/player/succession/ack")
def player_succession_ack():
    from db import heir as _heir_mod

    _heir_mod.ack(_conn)
    return {"ok": True, "succession": None}


class SeekerRefuseBody(BaseModel):
    cid: str


class SeekerGuestRightBody(BaseModel):
    cid: str
    grant: bool


@router.get("/api/player/seekers")
def player_seekers_at_court():
    from db import deeds as _dd_sk
    from db import household_roles as _hr_sk
    from db import knights_make as _km_sk
    from db import name_knowledge as _nk_sk
    from db import seekers as _sk_api

    pid = _player()[0]
    _p_cid, p_fort = _sk_api._player_cid_and_fort(_conn)
    out = []
    if not pid or not p_fort:
        return {"seekers": out}
    namer = _dd_sk.viewer_namer(_conn, pid)
    _d_mk, _mk = _km_sk._load_make_state(_conn)
    offers_map = (_mk.get("offers") or {}) if isinstance(_mk, dict) else {}
    for v in _sk_api._load_visits(_conn):
        if not _sk_api.is_seek_visit(v) or str(v.get("host") or "") != pid:
            continue
        cid = str(v.get("leader") or "")
        if not cid or not _sk_api.lord_knows_seeker_at_court(_conn, pid, cid):
            continue
        s_info = _sk_api.seeking_service_info(_conn, cid, viewer_cid=pid)
        if not s_info:
            continue
        soul = _sk_api._soul(_conn, cid) or {}
        raw_name = str(soul.get("name") or "")
        if _nk_sk.knows_name(_conn, pid, cid):
            shown_name = raw_name or cid
        else:
            shown_name = namer(cid) or raw_name or "A traveller"
        elig_roles, _why = _hr_sk.eligible_service_roles(_conn, p_fort, cid)
        fee_d = 0
        if s_info.get("is_knight"):
            orec = offers_map.get(cid) or {}
            locked = int(orec.get("fee") or 0) if isinstance(orec, dict) else 0
            fee_d = locked if locked > 0 else int(_km_sk.hedge_knight_fee_for(_conn, pid, cid))
        item = dict(s_info)
        item.update({
            "name": shown_name,
            "roles": [r for r in (soul.get("roles") or []) if r not in ("Shadow", "Contact")],
            "eligible_service_roles": list(elig_roles or []),
            "fee_d": fee_d,
        })
        out.append(item)
    out.sort(key=lambda d: (d.get("lodged_day") or 0, d.get("cid") or ""))
    return {"seekers": out}


@router.post("/api/player/seekers/refuse")
def player_refuse_seeker(body: SeekerRefuseBody):
    from db import seekers as _sk_api

    pid = _player()[0]
    res = _sk_api.refuse_seeker(_conn, pid, body.cid)
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("reason") or "Could not refuse seeker.")
    return res


@router.post("/api/player/seekers/guest-right")
def player_answer_seeker_guest_right(body: SeekerGuestRightBody):
    from db import seekers as _sk_api

    pid = _player()[0]
    res = _sk_api.answer_guest_right(_conn, pid, body.cid, grant=bool(body.grant))
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("reason") or "Could not answer guest-right.")
    return res

@router.post("/api/player/succession/prepare")
def player_succession_prepare():
    """After /ack: the heir meets his circle and the thin souls are written behind
    the loading screen (db/succession_prep.py). One job at a time; returns the status."""
    from db import succession_prep
    return succession_prep.start(_conn)


@router.get("/api/player/succession/prepare")
def player_succession_prepare_status():
    from db import succession_prep
    return succession_prep.status()


@router.post("/api/player/succession/prepare/skip")
def player_succession_prepare_skip():
    """Stop waiting; queued souls carry on in the background at parallel 1."""
    from db import succession_prep
    return succession_prep.skip()

