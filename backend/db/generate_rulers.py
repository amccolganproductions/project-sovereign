"""
Rulers for every realm, and a home for every named head.

Two idempotent backfills, run at backend startup and available as a CLI:

  ensure_rulers(conn)       — every TitleNode without a holder gets a
      procedurally generated ruler (plus consort and children, with an
      heir), seated at their capital's fortification. They are placeholder-
      class characters: no LLM cost until the player actually meets them,
      exactly like householders. De-jure vassalage is mirrored to de-facto
      so the realm has a liege pyramid.

  ensure_home_anchors(conn) — every named (non-placeholder) character
      without a LOCATED_IN edge is anchored somewhere REAL: title holders
      at their seat, council at their ruler's seat, bound servants with
      their owner, nobles at their house's seat (matched by "… of X" /
      "… de X"), and the rest of the census at a deterministic settlement
      or village — weighted by charter, county-local where a house seat
      gives one. Nobody defaults to the player's court: only kin, council,
      service, or a held title earn a place there. With an anchor,
      schedule_model can answer "where are they right now" for anyone.
"""
import os as _os
import sys as _sys
_BACKEND = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
if _BACKEND not in _sys.path:
    _sys.path.insert(0, _BACKEND)  # script mode: `from db import X` resolves
import datetime as _dt
import json
import random
import sys
import uuid
import zlib
from db import ages
from db import temperament as _temperament

import os
from db.placeholder_generator import (
    FEMALE_NAMES,
    MALE_NAMES,
    PEASANT_SURNAMES,
    generate_dob,
    insert_placeholder_char,
    is_idlike_name,
)

from db.world_params import TIER_STYLE
from db import religion_catalog


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query, params=None):
    r = _rows(conn, query, params)
    return r[0] if r else None


def _clean_place(name):
    for prefix in ("Kingdom of ", "Duchy of ", "County of "):
        while name.startswith(prefix):
            name = name[len(prefix):]
    return name


def _game_date(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    return row[0] if row else None


def _wealth_of(blob):
    """A County LocationNode's wealth_mult, read from its JSON blob (6.0 the
    kingdom's capital county, 2.0 a duchy's, 1.0 else). Missing or unreadable
    -> 1.0."""
    try:
        data = json.loads(blob) if isinstance(blob, str) else (blob or {})
        return float((data or {}).get("wealth_mult", 1.0) or 1.0)
    except Exception:
        return 1.0


def _seat_cands(conn, title_id):
    """A Duke/King title's de-jure counties, premier first (wealth_mult,
    highest first, ties by title id), never the player's own."""
    rows = _rows(
        conn,
        "MATCH (ct:TitleNode)-[:DE_JURE_VASSAL_OF*1..2]->(t:TitleNode {id: $tid}), "
        "(ct)-[:CAPITAL_LOCATION]->(c:LocationNode) "
        "WHERE ct.tier = 'Count' AND NOT EXISTS { "
        "  MATCH (p:Character)-[:HOLDS_TITLE]->(ct) WHERE 'Player' IN p.roles "
        "} RETURN ct.id, c.id, c.blob ORDER BY ct.id",
        {"tid": title_id})
    seen, out = set(), []
    for _ct, cid, _b in sorted(rows, key=lambda r: (-_wealth_of(r[2]), r[0])):
        if cid not in seen:
            seen.add(cid)
            out.append(cid)
    return out


def _holder_county(conn, title_id):
    """The county a Duke/King title's LIVING holder holds himself (his seat,
    world-titles T2): his Count titles' capital counties, premier first by
    wealth_mult, ties by title id. None when he holds no county."""
    rows = _rows(
        conn,
        "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $tid}) "
        "WHERE coalesce(h.is_dead, false) = false "
        "MATCH (h)-[:HOLDS_TITLE]->(ct:TitleNode)-[:CAPITAL_LOCATION]->(c:LocationNode) "
        "WHERE ct.tier = 'Count' RETURN h.id, ct.id, c.id, c.blob",
        {"tid": title_id})
    if not rows:
        return None
    first = min(r[0] for r in rows)   # never two holders; if so, the lowest id
    mine = [r for r in rows if r[0] == first]
    mine.sort(key=lambda r: (-_wealth_of(r[3]), r[1]))
    return mine[0][2]


def _ruler_counties(conn):
    """Where each living duke and king lives, by county, as two lists of
    (title id, county id): by home_id, and by LOCATED_IN (a ruler minted
    earlier in this same pass has only that so far; home_id follows later).
    Three CONTAINS hops: county > fort > structure > room."""
    homes = _rows(
        conn,
        "MATCH (h:Character)-[:HOLDS_TITLE]->(rt:TitleNode) "
        "WHERE rt.tier IN ['Duke', 'King', 'Emperor'] AND h.home_id IS NOT NULL "
        "AND coalesce(h.is_dead, false) = false "
        "MATCH (c:LocationNode)-[:CONTAINS*1..3]->(f:LocationNode) "
        "WHERE c.type = 'County' AND f.id = h.home_id "
        "RETURN DISTINCT rt.id, c.id")
    anchors = _rows(
        conn,
        "MATCH (h:Character)-[:HOLDS_TITLE]->(rt:TitleNode) "
        "WHERE rt.tier IN ['Duke', 'King', 'Emperor'] "
        "AND coalesce(h.is_dead, false) = false "
        "MATCH (h)-[:LOCATED_IN]->(f:LocationNode)<-[:CONTAINS*1..3]-(c:LocationNode) "
        "WHERE c.type = 'County' RETURN DISTINCT rt.id, c.id")
    return homes, anchors


def _seat_for(conn, title_id, claimed_counties=()):
    """The physical seat of a title: its capital county's fortification,
    else the capital's first settlement, else the capital node itself.
    Duke/King capitals are realm nodes, so the county comes from the
    DE-JURE title tree (political realms don't match geographic CONTAINS
    in this world — a county can sit inside another duchy's borders).

    A Duke/King title whose living holder holds a county HIMSELF is seated
    in that county (world-titles T2, 2026-10-28: the anchor liege was seated
    at a premier county that was not his while his own lay elsewhere).
    `claimed_counties`: county LocationNode ids the birth pass has promised
    to rulers not yet minted; a fallback seat never lands in one."""
    cap = _one(
        conn,
        "MATCH (t:TitleNode {id: $id})-[:CAPITAL_LOCATION]->(l:LocationNode) "
        "RETURN l.id, l.type", {"id": title_id})
    if not cap:
        return None
    county_id = cap[0]
    if cap[1] != "County":
        own_county = _holder_county(conn, title_id)
        if own_county:
            return _fort_of_county(conn, own_county)
    if cap[1] in ("Duchy", "Kingdom"):
        # Seat at the premier de-jure county — but never in the PLAYER's
        # castle (a liege cohabiting with his vassal reads as a bug).
        cands = _seat_cands(conn, title_id)
        homes, anchors = _ruler_counties(conn)
        held = _one(conn,
                    "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $tid}) "
                    "WHERE coalesce(h.is_dead, false) = false RETURN h.id LIMIT 1",
                    {"tid": title_id})
        if held:
            # A HELD title's seat is where its holder lives (the council,
            # home_context and the death engine read it so), else the premier
            # county as it always was. It never moves away from anyone.
            own = ({c for t, c in homes if t == title_id}
                   or {c for t, c in anchors if t == title_id})
            row = next(([c] for c in cands if c in own), cands[:1])
        else:
            # A title being MINTED takes the first county no other duke or
            # king calls home: every king used to share his first county's
            # keep with one of his own dukes (2026-10-18). A held ruler not
            # yet anchored (the world-gen liege, homed later by
            # ensure_home_anchors) counts as living at his premier county.
            housed = {t for t, _c in homes + anchors}
            taken = {c for _t, c in homes + anchors}
            for (rt,) in _rows(
                    conn,
                    "MATCH (h:Character)-[:HOLDS_TITLE]->(rt:TitleNode) "
                    "WHERE rt.tier IN ['Duke', 'King', 'Emperor'] "
                    "AND coalesce(h.is_dead, false) = false RETURN DISTINCT rt.id"):
                if rt not in housed and rt != title_id:
                    taken.update(_seat_cands(conn, rt)[:1])
            # A county whose Count title is held (or promised by the birth
            # seat-claim pass) is its holder's hall, not a spare keep
            # (world-titles T2).
            taken.update(r[0] for r in _rows(
                conn,
                "MATCH (:Character)-[:HOLDS_TITLE]->(ct:TitleNode)"
                "-[:CAPITAL_LOCATION]->(c:LocationNode) "
                "WHERE ct.tier = 'Count' RETURN DISTINCT c.id"))
            taken.update(claimed_counties or ())
            # Only when every county is taken does he share.
            row = next(([c] for c in cands if c not in taken), cands[:1])
        if not row:
            row = _one(
                conn,
                "MATCH (l:LocationNode {id: $id})-[:CONTAINS*1..2]->(c:LocationNode) "
                "WHERE c.type = 'County' RETURN c.id ORDER BY c.id LIMIT 1",
                {"id": county_id})
        if row:
            county_id = row[0]
    return _fort_of_county(conn, county_id)


def _fort_of_county(conn, county_id):
    """A county's fortification, else its first settlement, else the county
    node itself."""
    fort = _one(
        conn,
        "MATCH (c:LocationNode {id: $id})-[:CONTAINS]->(f:LocationNode) "
        "WHERE f.type = 'Fortification' RETURN f.id LIMIT 1", {"id": county_id})
    if fort:
        return fort[0]
    settle = _one(
        conn,
        "MATCH (c:LocationNode {id: $id})-[:CONTAINS]->(s:LocationNode) "
        "WHERE s.type IN ['Settlement', 'Village'] RETURN s.id ORDER BY s.id LIMIT 1",
        {"id": county_id})
    return settle[0] if settle else county_id


def _anchor(conn, cid, loc_id):
    conn.execute(
        "MATCH (c:Character {id: $id}), (l:LocationNode {id: $lid}) "
        "CREATE (c)-[:LOCATED_IN]->(l)", {"id": cid, "lid": loc_id})


def _follow_religion(conn, cid, religion_id):
    conn.execute(
        "MATCH (c:Character {id: $id}), (r:ReligionNode {id: $rid}) "
        "CREATE (c)-[:FOLLOWS_RELIGION]->(r)", {"id": cid, "rid": religion_id})


def _state_religion(conn, tid):
    row = _one(
        conn,
        "MATCH (t:TitleNode {id: $tid})-[:STATE_RELIGION]->(r:ReligionNode) "
        "RETURN r.id LIMIT 1", {"tid": tid})
    return row[0] if row else None


# ---------------------------------------------------------------------------
# WORLD TITLES (plan logs/world_titles/plan_v3.md, user decision 2026-10-28)
#
# The CK3 shape at birth: a KING holds his kingdom + his SEAT DUCHY + that
# duchy's SEAT COUNTY; a DUKE holds his duchy + its SEAT COUNTY. Before this,
# every NPC duke and king held only his high title and lived in the keep of an
# unrelated count, on ~225/mo of tribute against a count's ~2,900.
#
# And some titles start INDEPENDENT of their de jure liege, a share rolled per
# world inside a fixed band, each with a grace truce against the realm it left.
#
# Both run only on a world's FIRST crowning (the forge's birth doctor): every
# holder before the pass is an anchor holder (the player, the world-gen liege).
# A booted world, or a probe that unseats a few rulers and calls ensure_rulers
# again, crowns exactly as before.
# ---------------------------------------------------------------------------

# The independence shares: counties BASE + SPAN*u1, duchies BASE + SPAN*u2,
# u seeded per world from the sorted kingdom title ids. One place.
INDEPENDENT_COUNTY_SHARE = (0.08, 0.10)
INDEPENDENT_DUCHY_SHARE = (0.15, 0.20)
# The grace truce of a title that starts free: the war that freed it ended
# recently, so its old overlord may not pounce in the first week.
INDEPENDENCE_TRUCE_DAYS = (365, 1095)
# GameState column stamped (day ordinal) when the birth seat-claim pass ran:
# the durable marker world_titles_probe reads. INT64, so Kuzu law 10 does not
# arise.
BIRTH_MARKER_COLUMN = "titles_born_day"

_ANCHOR_TITLES = ("title_player", "title_player_realm", "title_liege")


def _h01(key):
    return (zlib.crc32(key.encode("utf-8")) % 100_000) / 100_000.0


def independence_shares(kingdom_ids):
    """(county_share, duchy_share) for a world whose King titles are
    `kingdom_ids`. Pure: the probe recomputes it."""
    key = "|".join(sorted(kingdom_ids))
    u1 = _h01(f"indep-counties|{key}")
    u2 = _h01(f"indep-duchies|{key}")
    return (INDEPENDENT_COUNTY_SHARE[0] + INDEPENDENT_COUNTY_SHARE[1] * u1,
            INDEPENDENT_DUCHY_SHARE[0] + INDEPENDENT_DUCHY_SHARE[1] * u2)


def _title_world(conn):
    """Every title's tier, law, capital (loc id, type, wealth, x, y), de jure
    liege, state religion and holders, read once. Python-side joins only."""
    w = {"tier": {}, "law": {}, "cap": {}, "dejure": {}, "faith": {},
         "holders": {}, "kids": {}, "player": set()}
    for tid, tier, law in _rows(
            conn, "MATCH (t:TitleNode) RETURN t.id, t.tier, t.succession_law "
                  "ORDER BY t.id"):
        w["tier"][tid] = tier or ""
        w["law"][tid] = law or ""
    for tid, lid, ltype, blob, x, y in _rows(
            conn, "MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(l:LocationNode) "
                  "RETURN t.id, l.id, l.type, l.blob, l.x, l.y ORDER BY t.id, l.id"):
        w["cap"].setdefault(tid, (lid, ltype or "", _wealth_of(blob),
                                  float(x or 0.0), float(y or 0.0)))
    for a, b in _rows(
            conn, "MATCH (a:TitleNode)-[:DE_JURE_VASSAL_OF]->(b:TitleNode) "
                  "RETURN a.id, b.id ORDER BY a.id, b.id"):
        w["dejure"].setdefault(a, b)
    for a, b in sorted(w["dejure"].items()):
        w["kids"].setdefault(b, []).append(a)
    for tid, rid in _rows(
            conn, "MATCH (t:TitleNode)-[:STATE_RELIGION]->(r:ReligionNode) "
                  "RETURN t.id, r.id ORDER BY t.id, r.id"):
        w["faith"].setdefault(tid, rid)
    for cid, tid, dead, is_player in _rows(
            conn, "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                  "RETURN h.id, t.id, coalesce(h.is_dead, false), "
                  "'Player' IN h.roles ORDER BY t.id, h.id"):
        w["holders"].setdefault(tid, []).append((cid, bool(dead)))
        if is_player:
            w["player"].add(cid)
    return w


def _living_holder(w, tid):
    for cid, dead in w["holders"].get(tid, ()):
        if not dead:
            return cid
    return None


def _is_first_crowning(w):
    """A world's first crowning: Count titles stand unheld and every holder so
    far holds an anchor title (world-gen mints only the player and his liege).
    Never true on a booted world, nor where a probe unseats a few rulers."""
    if not any(w["tier"][t] == "Count" and t not in w["holders"] for t in w["tier"]):
        return False
    anchor_holders = {cid for t in _ANCHOR_TITLES for cid, _d in w["holders"].get(t, ())}
    all_holders = {cid for hs in w["holders"].values() for cid, _d in hs}
    return all_holders <= anchor_holders


def _plan_seat_claims(conn, w):
    """T1, the seat-claim pass. -> {sub_title_id: (owner, top_title_id)},
    owner ("holder", cid) for a living existing holder (the player, the
    world-gen liege) or ("mint", top_title_id) for a ruler this pass mints.

    Kings first, then dukes, ties by id. A king with no duchy claims his SEAT
    DUCHY (the premier unheld, unclaimed de jure duchy: highest wealth_mult
    among its own claimable counties, then the top title's faith, then id; a
    holder who already holds a county prefers the duchy whose land CONTAINS
    it). A duke - and a king's new seat duchy - with no county claims its
    SEAT COUNTY the same way. Never a title anyone holds; never, for an NPC, a
    county whose de jure duchy the player holds or claims (A1). Emperor titles
    are left alone (none exist at birth)."""
    tier, holders = w["tier"], w["holders"]
    claims = {}

    def free(t):
        return t not in holders and t not in claims

    def owned(owner):
        if owner[0] == "holder":
            base = {t for t, hs in holders.items()
                    if any(c == owner[1] and not d for c, d in hs)}
        else:
            base = {owner[1]}
        return base | {s for s, (o, _r) in claims.items() if o == owner}

    def has_tier(owner, want):
        return any(tier.get(t) == want for t in owned(owner))

    def is_player(owner):
        return owner[0] == "holder" and owner[1] in w["player"]

    def player_has(t):
        if any(c in w["player"] for c, _d in holders.get(t, ())):
            return True
        o = claims.get(t)
        return bool(o and is_player(o[0]))

    def same_faith(t, top):
        return w["faith"].get(t) is not None and w["faith"].get(t) == w["faith"].get(top)

    def claimable_counties(duchy, owner):
        if not is_player(owner) and player_has(duchy):
            return []        # A1: the player's duchy keeps its counts
        return [c for c in w["kids"].get(duchy, ())
                if tier.get(c) == "Count" and free(c) and c in w["cap"]]

    def pick_duchy(king, owner):
        cands = [d for d in w["kids"].get(king, ())
                 if tier.get(d) == "Duke" and free(d)]
        mine = [t for t in owned(owner) if tier.get(t) == "Count" and t in w["cap"]]
        if mine and cands:
            # The duchy whose land CONTAINS a county he already holds (the
            # player-king's own county sits in his capital duchy).
            inside = set()
            for t in sorted(mine):
                inside |= {r[0] for r in _rows(
                    conn, "MATCH (d:LocationNode)-[:CONTAINS]->(c:LocationNode {id: $c}) "
                          "WHERE d.type = 'Duchy' RETURN d.id ORDER BY d.id",
                    {"c": w["cap"][t][0]})}
            pref = sorted(d for d in cands if w["cap"].get(d, ("",))[0] in inside)
            if pref:
                return pref[0]
        scored = []
        for d in cands:
            cs = claimable_counties(d, owner)
            if not cs:
                continue     # A2: a duchy with no claimable county is no seat
            best = max(w["cap"][c][2] for c in cs)
            scored.append((-best, 0 if same_faith(d, king) else 1, d))
        return min(scored)[2] if scored else None

    def pick_county(duchy, owner, top):
        cs = claimable_counties(duchy, owner)
        if not cs:
            return None
        return min(cs, key=lambda c: (-w["cap"][c][2],
                                      0 if same_faith(c, top) else 1, c))

    realm = sorted((t for t in tier if tier[t] in ("King", "Duke")),
                   key=lambda t: (0 if tier[t] == "King" else 1, t))
    for top in realm:
        if top in claims:
            continue                       # a king's seat duchy: handled above
        if top in holders:
            cid = _living_holder(w, top)
            if not cid:
                continue                   # held by the dead: not ours to touch
            owner = ("holder", cid)
        else:
            owner = ("mint", top)
        duchy = top
        if tier[top] == "King":
            duchy = None
            if not has_tier(owner, "Duke"):
                duchy = pick_duchy(top, owner)
                if duchy:
                    claims[duchy] = (owner, top)
        if duchy and not has_tier(owner, "Count"):
            county = pick_county(duchy, owner, top)
            if county:
                claims[county] = (owner, top)
    return claims


def _attach_sub(conn, w, sub, top):
    """A claimed sub-title takes its top title's succession law (else
    death_engine.resolve_succession, per-title law, splits the realm from its
    seat) and its state religion (A3: else the ruler is a heretic in his own
    seat and recompute_heirs splits it). Inside the caller's transaction."""
    law = w["law"].get(top) or ""
    if law:
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.succession_law = $law",
                     {"t": sub, "law": law})
    top_faith = w["faith"].get(top)
    if top_faith and w["faith"].get(sub) != top_faith:
        conn.execute("MATCH (t:TitleNode {id: $t})-[r:STATE_RELIGION]->(:ReligionNode) "
                     "DELETE r", {"t": sub})
        conn.execute("MATCH (t:TitleNode {id: $t}), (r:ReligionNode {id: $r}) "
                     "CREATE (t)-[:STATE_RELIGION]->(r)", {"t": sub, "r": top_faith})


def _claim_for_holder(conn, w, cid, sub, top):
    """An EXISTING holder (the player, the world-gen liege) takes a claimed
    sub-title: HOLDS_TITLE, the HEIR_TO lines of his top title copied onto
    it, and the top's law and faith."""
    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                 "CREATE (c)-[:HOLDS_TITLE]->(t)", {"c": cid, "t": sub})
    lines = _rows(conn,
                  "MATCH (k:Character)-[h:HEIR_TO]->(t:TitleNode {id: $t}) "
                  "RETURN k.id, h.line_of_succession "
                  "ORDER BY h.line_of_succession, k.id", {"t": top})
    conn.execute("MATCH (k:Character)-[h:HEIR_TO]->(t:TitleNode {id: $t}) DELETE h",
                 {"t": sub})
    for kid, line in lines:
        conn.execute("MATCH (k:Character {id: $k}), (t:TitleNode {id: $t}) "
                     "CREATE (k)-[:HEIR_TO {line_of_succession: $line}]->(t)",
                     {"k": kid, "t": sub, "line": int(line or 0)})
    _attach_sub(conn, w, sub, top)


def _rewire_player_county(conn, w, duchy, king):
    """A4: the player-king's own county answered straight to his kingdom
    (population_engine's anchor). Once he holds the duchy that CONTAINS it,
    the chain is county -> duchy -> kingdom: both directed vassal edges move
    from the kingdom to the duchy. Inside the caller's transaction."""
    d_loc = w["cap"].get(duchy, ("",))[0]
    moved = []
    for t, parent in sorted(w["dejure"].items()):
        if parent != king or w["tier"].get(t) != "Count":
            continue
        if not any(c in w["player"] for c, _d in w["holders"].get(t, ())):
            continue
        c_loc = w["cap"].get(t, ("",))[0]
        if not (d_loc and c_loc and _one(
                conn, "MATCH (d:LocationNode {id: $d})-[:CONTAINS]->"
                      "(c:LocationNode {id: $c}) RETURN c.id",
                {"d": d_loc, "c": c_loc})):
            continue
        for rel in ("DE_JURE_VASSAL_OF", "DE_FACTO_VASSAL_OF"):
            conn.execute(f"MATCH (t:TitleNode {{id: $t}})-[r:{rel}]->"
                         f"(k:TitleNode {{id: $k}}) DELETE r", {"t": t, "k": king})
            conn.execute(f"MATCH (t:TitleNode {{id: $t}}), (d:TitleNode {{id: $d}}) "
                         f"CREATE (t)-[:{rel}]->(d)", {"t": t, "d": duchy})
        moved.append(t)
    return moved


def _player_subtree(w):
    """Every title in the de jure subtree of a player-held title, the held
    titles included."""
    out, stack = set(), [t for t, hs in w["holders"].items()
                         if any(c in w["player"] and not d for c, d in hs)]
    while stack:
        t = stack.pop()
        if t in out:
            continue
        out.add(t)
        stack.extend(w["kids"].get(t, ()))
    return out


def _seat_xy(w, tid):
    """Where a title's seat lies on the map: its living holder's premier
    county (the claimed seat), else its capital node, whose x/y the forge
    snapped to its capital county's."""
    cid = _living_holder(w, tid)
    if cid:
        mine = [t for t, hs in w["holders"].items()
                if w["tier"].get(t) == "Count" and t in w["cap"]
                and any(c == cid and not d for c, d in hs)]
        if mine:
            best = min(mine, key=lambda t: (-w["cap"][t][2], t))
            return w["cap"][best][3], w["cap"][best][4]
    cap = w["cap"].get(tid)
    return (cap[3], cap[4]) if cap else None


def independence_pools(w):
    """(eligible county ids, eligible duchy ids), sorted. A county: NPC-held,
    not the seat county of a duke or king (held beside a Duke/King title),
    outside every player-held title's de jure subtree, not the world-gen
    liege's, with a de jure liege to be free of. A duchy: NPC-held, not a
    king's seat duchy, outside the player's subtree, not the liege's."""
    tier = w["tier"]
    by_holder = {}
    for t, hs in w["holders"].items():
        for c, d in hs:
            if not d:
                by_holder.setdefault(c, set()).add(t)
    liege_cids = {c for c, _d in w["holders"].get("title_liege", ())}
    mine = _player_subtree(w)
    counties, duchies = [], []
    for t in sorted(tier):
        if t not in w["dejure"] or t in mine:
            continue
        cid = _living_holder(w, t)
        if not cid or cid in w["player"] or cid in liege_cids:
            continue
        held_tiers = {tier.get(x) for x in by_holder.get(cid, ())}
        if tier[t] == "Count" and not (held_tiers & {"Duke", "King", "Emperor"}):
            counties.append(t)
        elif tier[t] == "Duke" and not (held_tiers & {"King", "Emperor"}) \
                and t != "title_liege":
            duchies.append(t)
    return counties, duchies


def _seed_independence(conn, day_ord):
    """I: some titles start independent of their de jure liege. The share is
    rolled per world inside its band; the titles taken are those FAR from
    their de jure liege's seat (distance x (0.5 + h01(tid))). Stamped through
    titles.set_independent BEFORE _mirror_vassalage, which then leaves them
    free. -> [freed title ids]."""
    from db import titles as _titles
    w = _title_world(conn)
    counties, duchies = independence_pools(w)
    c_share, d_share = independence_shares(
        [t for t in w["tier"] if w["tier"][t] == "King"])
    def here_of(t):
        if w["tier"].get(t) == "Count":
            cap = w["cap"].get(t)
            return (cap[3], cap[4]) if cap else None
        return _seat_xy(w, t)

    def dist(a, b):
        return ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5 if a and b else 0.0

    freed = []
    for pool, share in ((duchies, d_share), (counties, c_share)):
        n = int(round(share * len(pool)))
        if n <= 0:
            continue
        weighted = []
        for t in pool:
            liege = w["dejure"][t]
            there = _seat_xy(w, liege)
            # Distance as a share of the liege's own reach (his farthest de
            # jure vassal of the same tier): raw distance put six of eight
            # free counties in one sprawling duchy, the player's liege's.
            reach = max([dist(here_of(k), there) for k in w["kids"].get(liege, ())
                         if w["tier"].get(k) == w["tier"][t]] or [0.0])
            far = dist(here_of(t), there) / reach if reach > 0 else 0.0
            weighted.append((-(far * (0.5 + _h01(f"indep|{t}"))), t))
        for _wgt, t in sorted(weighted)[:n]:
            _titles.set_independent(conn, t, day_ord)
            freed.append(t)
    return freed


def _grace_truces(conn, freed, day_ord):
    """Each title that starts free holds a truce with the realm it left (its
    de jure liege's realm top) and, where that differs, with its de jure liege
    itself: 365..1095 days, keyed on the title. One directed edge per pair -
    war_engine reads TRUCE_WITH both ways. war_id '' (no WarNode)."""
    from db import lieges as _lieges
    made = 0
    for t in sorted(freed):
        row = _one(conn, "MATCH (t:TitleNode {id: $t})-[:DE_JURE_VASSAL_OF]->"
                         "(l:TitleNode) RETURN l.id ORDER BY l.id LIMIT 1", {"t": t})
        if not row:
            continue
        lo, hi = INDEPENDENCE_TRUCE_DAYS
        until = int(day_ord) + lo + int(_h01(f"indep-truce|{t}") * (hi - lo + 1))
        others = []
        # W5: a freed county inside a FREED duchy: the duchy has no de facto
        # edge left, so its realm top is itself. Walk the de jure chain up
        # (duchy -> kingdom) and truce each ancestor and that ancestor's realm.
        chain, cur = [row[0]], row[0]
        for _ in range(3):
            up = _one(conn, "MATCH (a:TitleNode {id: $a})-[:DE_JURE_VASSAL_OF]->"
                            "(l:TitleNode) RETURN l.id ORDER BY l.id LIMIT 1",
                      {"a": cur})
            if not up or up[0] in chain:
                break
            chain.append(up[0])
            cur = up[0]
        cands = [_lieges.realm_top_title(conn, row[0]), row[0]]
        for c in chain[1:]:
            cands += [_lieges.realm_top_title(conn, c), c]
        for o in cands:
            if o and o != t and o not in others:
                others.append(o)
        for o in others:
            conn.execute("MATCH (a:TitleNode {id: $a}), (b:TitleNode {id: $b}) "
                         "CREATE (a)-[:TRUCE_WITH {until_day: $u, war_id: ''}]->(b)",
                         {"a": t, "b": o, "u": until})
            made += 1
    return made


def _ensure_birth_schema(conn):
    """A7: OUTSIDE any transaction (Kuzu law 4, DDL auto-commits). The
    independent_since column (a POST_BIRTH migration), TRUCE_WITH (war
    engine's lazy schema) and the birth marker column."""
    try:
        from db.schema import ensure_migrations
        ensure_migrations(conn)
    except Exception as exc:
        print(f"[rulers] birth schema: migrations skipped: {exc}")
    try:
        from db import war_engine as _we
        _we.ensure_schema(conn)
    except Exception as exc:
        print(f"[rulers] birth schema: war schema skipped: {exc}")
    try:
        conn.execute(f"ALTER TABLE GameState ADD {BIRTH_MARKER_COLUMN} INT64 DEFAULT 0")
    except Exception:
        pass        # already there


def ensure_rulers(conn):
    """Give every unheld title a ruler, a consort, parents, siblings, children
    and an heir — and, once they are crowned, a council of their own.

    On a world's first crowning it also seats every duke and king in a county
    of his own (the seat-claim pass) and frees a share of titles from their
    de jure liege (see WORLD TITLES above)."""
    unheld = _rows(
        conn,
        "MATCH (t:TitleNode) "
        "WHERE NOT EXISTS { MATCH (:Character)-[:HOLDS_TITLE]->(t) } "
        "RETURN t.id, t.name, t.tier ORDER BY t.id")
    if not unheld:
        _mirror_vassalage(conn)
        _seat_councils(conn)
        return 0

    current_date = _game_date(conn)
    crowned = []

    world = _title_world(conn)
    first = _is_first_crowning(world)
    claims = _plan_seat_claims(conn, world) if first else {}
    if first:
        _ensure_birth_schema(conn)
    mint_subs = {}
    for sub, (owner, top) in sorted(claims.items()):
        if owner[0] == "mint":
            mint_subs.setdefault(top, []).append(sub)
    claimed_counties = {world["cap"][s][0] for s in claims
                        if world["tier"].get(s) == "Count" and s in world["cap"]}

    conn.execute("BEGIN TRANSACTION")
    try:
        # Claims for EXISTING holders first (the player-king's seat duchy, the
        # world-gen liege's county and, in a duke start, his seat duchy).
        for sub, (owner, top) in sorted(claims.items()):
            if owner[0] == "holder":
                _claim_for_holder(conn, world, owner[1], sub, top)
                if owner[1] in world["player"] and world["tier"].get(sub) == "Duke":
                    _rewire_player_county(conn, world, sub, top)
        for tid, tname, tier in unheld:
            if tid in claims:
                continue             # a seat title: its lord is crowned with his top
            rng = random.Random(zlib.crc32(tid.encode()))
            place = _clean_place(tname)
            subs = sorted(mint_subs.get(tid, ()))
            seat_county = next((world["cap"][s][0] for s in subs
                                if world["tier"].get(s) == "Count" and s in world["cap"]),
                               None)
            seat = (_fort_of_county(conn, seat_county) if seat_county
                    else _seat_for(conn, tid, claimed_counties))
            style_m, style_f = TIER_STYLE.get(tier, ("Lord", "Lady"))

            gender = "Male" if rng.random() < 0.62 else "Female"
            style = style_m if gender == "Male" else style_f
            first = rng.choice(MALE_NAMES if gender == "Male" else FEMALE_NAMES)
            age = rng.randint(28, 64)
            rid = str(uuid.uuid4())
            insert_placeholder_char(
                conn, rid, f"{style} {first} of {place}",
                generate_dob(age, current_date), gender,
                is_noble=True, roles=["Ruler", tier],
            )
            _temperament.roll_for(conn, rid, age)
            conn.execute(
                "MATCH (c:Character {id: $id}), (t:TitleNode {id: $tid}) "
                "CREATE (c)-[:HOLDS_TITLE]->(t)", {"id": rid, "tid": tid})
            # His seat duchy and seat county, claimed under his top title.
            for sub in subs:
                conn.execute(
                    "MATCH (c:Character {id: $id}), (t:TitleNode {id: $tid}) "
                    "CREATE (c)-[:HOLDS_TITLE]->(t)", {"id": rid, "tid": sub})
                _attach_sub(conn, world, sub, tid)
            crowned.append(rid)
            if seat:
                _anchor(conn, rid, seat)
            # A ruler follows their title's state religion (92%), else a
            # tolerance-adjacent minority faith — the map's painted
            # geography, not a name-weighted coin (religion epic, M2).
            religion = _state_religion(conn, tid) or "rel_catholic"
            if rng.random() >= 0.92:
                kin = religion_catalog.kin_faiths(religion)
                if kin:
                    religion = rng.choice(kin)
            _follow_religion(conn, rid, religion)

            # Consort (85%), sharing seat and faith.
            spouse_id = None
            if rng.random() < 0.85:
                s_gender = "Female" if gender == "Male" else "Male"
                s_style = style_f if s_gender == "Female" else style_m
                s_first = rng.choice(FEMALE_NAMES if s_gender == "Female" else MALE_NAMES)
                s_age = max(18, age + rng.randint(-8, 4))
                spouse_id = str(uuid.uuid4())
                insert_placeholder_char(
                    conn, spouse_id, f"{s_style} {s_first} of {place}",
                    generate_dob(s_age, current_date), s_gender,
                    is_noble=True, roles=["Consort"],
                )
                _temperament.roll_for(conn, spouse_id, s_age)
                conn.execute(
                    "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                    "CREATE (a)-[:MARRIED_TO]->(b)", {"a": rid, "b": spouse_id})
                if seat:
                    _anchor(conn, spouse_id, seat)
                if religion:
                    _follow_religion(conn, spouse_id, religion)

            # Concubines, where the faith keeps them (religion epic M7) —
            # 0-2 for a male ruler of a concubinage faith, sharing his seat.
            ccap = religion_catalog.doctrine(religion, "concubine_cap", 0)
            if gender == "Male" and ccap > 0:
                for ci in range(min(int(rng.random() * 3), ccap)):
                    k_first = rng.choice(FEMALE_NAMES)
                    k_age = rng.randint(18, 34)
                    k_id = str(uuid.uuid4())
                    insert_placeholder_char(
                        conn, k_id, f"{k_first} of {place}",
                        generate_dob(k_age, current_date), "Female",
                        is_noble=False, roles=["Resident", "Concubine"],
                    )
                    _temperament.roll_for(conn, k_id, k_age)
                    try:
                        conn.execute(
                            "MATCH (k:Character {id: $k}), (p:Character {id: $p}) "
                            "CREATE (k)-[:CONCUBINE_OF {since: $d}]->(p)",
                            {"k": k_id, "p": rid, "d": current_date})
                    except Exception:
                        pass  # table appears with ensure_schema on first boot
                    if seat:
                        _anchor(conn, k_id, seat)
                    if religion:
                        _follow_religion(conn, k_id, religion)

            # Children — the eldest stands heir.
            n_children = rng.randint(0, 3) if spouse_id else rng.randint(0, 1)
            max_child_age = max(1, min(age - 18, 26))
            child_ages = sorted(
                (rng.randint(1, max_child_age) for _ in range(n_children)), reverse=True)
            for line, c_age in enumerate(child_ages, start=1):
                c_gender = "Male" if rng.random() < 0.5 else "Female"
                c_first = rng.choice(MALE_NAMES if c_gender == "Male" else FEMALE_NAMES)
                child_id = str(uuid.uuid4())
                insert_placeholder_char(
                    conn, child_id, f"{c_first} of {place}",
                    generate_dob(c_age, current_date), c_gender,
                    is_noble=True, roles=["Heir"] if line == 1 else ["Resident"],
                )
                _temperament.roll_for(conn, child_id, c_age)
                for parent in filter(None, (rid, spouse_id)):
                    conn.execute(
                        "MATCH (p:Character {id: $p}), (k:Character {id: $k}) "
                        "CREATE (p)-[:IS_PARENT_OF]->(k)", {"p": parent, "k": child_id})
                    conn.execute(
                        "MATCH (p:Character {id: $p}), (k:Character {id: $k}) "
                        "CREATE (k)-[:IS_CHILD_OF]->(p)", {"p": parent, "k": child_id})
                # Heir to EVERY title he holds, so his seat follows his crown.
                for held_tid in [tid] + subs:
                    conn.execute(
                        "MATCH (k:Character {id: $k}), (t:TitleNode {id: $tid}) "
                        "CREATE (k)-[:HEIR_TO {line_of_succession: $line}]->(t)",
                        {"k": child_id, "tid": held_tid, "line": line})
                if seat:
                    _anchor(conn, child_id, seat)
                if religion:
                    _follow_religion(conn, child_id, religion)

            # ---- The house this ruler came from: parents, then siblings ----
            #
            # SIBLINGS ARE EXPRESSED THROUGH A SHARED PARENT — every kin walk in
            # the game asks (p)-[:IS_PARENT_OF]->(a),(p)-[:IS_PARENT_OF]->(b) —
            # so the parent nodes must exist or a brother walks his own hall a
            # stranger. That is the same lesson the wizard's family builder
            # learned when it started generating parents it knew to be dead.
            #
            # A ruler old enough that both parents would be past ~78 simply has
            # none living, and no siblings modelled: rather than invent a
            # ninety-year-old dowager, the line stops there.
            father_age = min(age + rng.randint(18, 34), 78)
            mother_age = min(age + rng.randint(ages.ROMANCE_MIN, 32), 74)
            parents = []
            if father_age >= age + ages.ROMANCE_MIN and mother_age >= age + ages.ROMANCE_MIN:
                for p_gender, p_age in (("Male", father_age), ("Female", mother_age)):
                    p_style = style_m if p_gender == "Male" else style_f
                    p_first = rng.choice(
                        MALE_NAMES if p_gender == "Male" else FEMALE_NAMES)
                    p_id = str(uuid.uuid4())
                    insert_placeholder_char(
                        conn, p_id, f"{p_style} {p_first} of {place}",
                        generate_dob(p_age, current_date), p_gender,
                        is_noble=True, roles=["Resident", "Elder"],
                    )
                    _temperament.roll_for(conn, p_id, p_age)
                    conn.execute(
                        "MATCH (p:Character {id: $p}), (k:Character {id: $k}) "
                        "CREATE (p)-[:IS_PARENT_OF]->(k)", {"p": p_id, "k": rid})
                    conn.execute(
                        "MATCH (p:Character {id: $p}), (k:Character {id: $k}) "
                        "CREATE (k)-[:IS_CHILD_OF]->(p)", {"p": p_id, "k": rid})
                    if seat:
                        _anchor(conn, p_id, seat)
                    if religion:
                        _follow_religion(conn, p_id, religion)
                    parents.append(p_id)
                conn.execute(
                    "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                    "CREATE (a)-[:MARRIED_TO]->(b)",
                    {"a": parents[0], "b": parents[1]})

                # Siblings: born of the same womb, so bounded by the mother's
                # fertile years the way every other generator bounds them.
                youngest = max(1, mother_age - ages.ROMANCE_MIN)
                for _s in range(rng.randint(0, 3)):
                    s_age = max(1, min(youngest, age + rng.randint(-12, 12)))
                    s_gender = "Male" if rng.random() < 0.5 else "Female"
                    s_style = style_m if s_gender == "Male" else style_f
                    s_first = rng.choice(
                        MALE_NAMES if s_gender == "Male" else FEMALE_NAMES)
                    s_id = str(uuid.uuid4())
                    insert_placeholder_char(
                        conn, s_id, f"{s_style} {s_first} of {place}",
                        generate_dob(s_age, current_date), s_gender,
                        is_noble=True, roles=["Resident", "Kin"],
                    )
                    _temperament.roll_for(conn, s_id, s_age)
                    for p_id in parents:
                        conn.execute(
                            "MATCH (p:Character {id: $p}), (k:Character {id: $k}) "
                            "CREATE (p)-[:IS_PARENT_OF]->(k)", {"p": p_id, "k": s_id})
                        conn.execute(
                            "MATCH (p:Character {id: $p}), (k:Character {id: $k}) "
                            "CREATE (k)-[:IS_CHILD_OF]->(p)", {"p": p_id, "k": s_id})
                    if seat:
                        _anchor(conn, s_id, seat)
                    if religion:
                        _follow_religion(conn, s_id, religion)
        conn.execute("COMMIT")
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        raise

    # I: some titles start free - stamped BEFORE the mirror, which re-creates
    # every missing de facto edge unless independent_since > 0.
    freed = []
    day_ord = current_date.toordinal() if hasattr(current_date, "toordinal") else 0
    if first and day_ord > 0:
        conn.execute("BEGIN TRANSACTION")
        try:
            freed = _seed_independence(conn, day_ord)
            conn.execute("COMMIT")
        except Exception as exc:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
            freed = []
            print(f"[rulers] independence roll skipped: {exc}")
    _mirror_vassalage(conn)
    if first and day_ord > 0:
        # The grace truces read the de facto realm, so after the mirror. Then
        # the birth marker: this world was crowned the world-titles way.
        conn.execute("BEGIN TRANSACTION")
        try:
            truces = _grace_truces(conn, freed, day_ord)
            conn.execute(f"MATCH (g:GameState) SET g.{BIRTH_MARKER_COLUMN} = $d",
                         {"d": day_ord})
            conn.execute("COMMIT")
        except Exception as exc:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
            truces = 0
            print(f"[rulers] grace truces / birth marker skipped: {exc}")
        print(f"[rulers] seats claimed: {len(claims)} title(s); "
              f"{len(freed)} title(s) start independent, {truces} grace truce(s)")
    _seat_councils(conn, crowned)
    print(f"Crowned {len(crowned)} rulers for {len(unheld)} titles (with consorts, "
          f"parents, siblings, children and heirs).")
    return len(unheld)


def _seat_councils(conn, ruler_ids=None):
    """A COURT FOR EVERY RULER, not only for whoever is made to convene one.

    council_engine.ensure_council is deliberately generic — "works for ANY
    titled ruler" — but its only non-player caller was council_session, at the
    moment a sitting is actually called. So every ruler in the realm sat a
    court of nobody until the player made them hold one, and a vassal's keep
    the player rode to had a lord, a family, and not one officer in it.

    Idempotent and deterministic: _mint_officer derives each officer's id from
    (ruler, role), so a second pass re-finds them rather than minting twins.
    Pure placeholder rows — no LLM cost at all; they are written when the
    player nears the keep (enrichment_warm.warm_fort).
    """
    if ruler_ids is None:
        ruler_ids = [r[0] for r in _rows(
            conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) "
                  "WHERE coalesce(c.is_dead, false) = false RETURN DISTINCT c.id")]
    if not ruler_ids:
        return 0
    seated = 0
    try:
        from db import council_engine as _ce
    except Exception as exc:
        print(f"[rulers] council pass skipped: {exc}")
        return 0
    for cid in ruler_ids:
        try:
            seated += len(_ce.ensure_council(conn, cid))
        except Exception as exc:
            print(f"[rulers] council for {cid} skipped: {exc}")
    if seated:
        print(f"Seated {seated} officers across {len(ruler_ids)} courts.")
    return seated


def _mirror_vassalage(conn):
    """De-jure structure becomes the de-facto liege pyramid where none exists."""
    # Only where NO de facto liege exists (2026-10-18): the old test was
    # "this de jure pair has no de facto twin", so a vassal a war had
    # repointed (a demand of fealty's peace) got his OLD lord back beside the
    # new one at every boot — two de facto lieges. Set difference in Python
    # (Kuzu law 1).
    has_liege = {r[0] for r in _rows(
        conn, "MATCH (a:TitleNode)-[:DE_FACTO_VASSAL_OF]->(:TitleNode) RETURN DISTINCT a.id")}
    missing = [(a, b) for a, b in _rows(
        conn,
        "MATCH (a:TitleNode)-[:DE_JURE_VASSAL_OF]->(b:TitleNode) "
        "RETURN a.id, b.id ORDER BY a.id, b.id") if a not in has_liege]
    missing = list({a: (a, b) for a, b in reversed(missing)}.values())  # one per title
    # A title that WON its independence has no de facto liege on purpose: a
    # reboot must not undo a won independence (titles.set_independent stamps
    # independent_since; the absence of the edge alone is not durable).
    try:
        free = {r[0] for r in _rows(
            conn, "MATCH (a:TitleNode) WHERE a.independent_since > 0 RETURN a.id")}
    except Exception:
        free = set()    # a world forged before the column exists has none
    missing = [(a, b) for a, b in missing if a not in free]
    for a, b in missing:
        conn.execute(
            "MATCH (a:TitleNode {id: $a}), (b:TitleNode {id: $b}) "
            "CREATE (a)-[:DE_FACTO_VASSAL_OF]->(b)", {"a": a, "b": b})
    if missing:
        print(f"Mirrored {len(missing)} de-jure vassalages into the de-facto pyramid.")
    return len(missing)


def _house_of(name):
    """'Baldwin de Valerius' -> 'Valerius'; 'Edith of Oakhaven' -> 'Oakhaven'."""
    for sep in (" de ", " of "):
        if sep in name:
            return name.rsplit(sep, 1)[1].strip()
    return None


# Charter weights for the census draw: a city holds more souls per node
# than a town, a town more than a village — but villages far outnumber
# both, so the majority of the census still lands rural.
SETTLEMENT_WEIGHTS = {"City": 8, "Town": 4, "Village": 1}


def _charter_of(s_type, s_name, s_blob=None):
    # Same rule as generate_on_demand.is_city: the stored kind (blob.kind) first;
    # only an old world's settlement, with no kind, is told by "City" in its name.
    if s_type == "Village":
        return "Village"
    if isinstance(s_blob, str):
        try:
            s_blob = json.loads(s_blob) if s_blob else {}
        except (TypeError, ValueError):
            s_blob = {}
    kind = s_blob.get("kind") if isinstance(s_blob, dict) else None
    if kind:
        return "City" if kind == "City" else "Town"
    return "City" if "City" in (s_name or "") else "Town"


def _weighted_pick(pool, key):
    """Deterministic weighted draw from [(loc_id, weight), ...]."""
    if not pool:
        return None
    total = sum(w for _, w in pool)
    tick = zlib.crc32(key.encode("utf-8")) % total
    for lid, w in pool:
        tick -= w
        if tick < 0:
            return lid
    return pool[-1][0]


def _settlement_pools(conn):
    """county_id -> [(settlement_id, weight)] plus the global pool, both
    sorted by settlement id so the same world deals the same homes."""
    by_county, global_pool = {}, []
    for co_id, s_id, s_name, s_type, s_blob in sorted(_rows(
        conn,
        "MATCH (co:LocationNode {type: 'County'})-[:CONTAINS]->(s:LocationNode) "
        "WHERE s.type IN ['Settlement', 'Village'] "
        "RETURN co.id, s.id, s.name, s.type, s.blob"), key=lambda r: r[1]):
        w = SETTLEMENT_WEIGHTS[_charter_of(s_type, s_name, s_blob)]
        by_county.setdefault(co_id, []).append((s_id, w))
        global_pool.append((s_id, w))
    return by_county, global_pool


def _player_kin_ids(conn, player_cid):
    """The player's kin closure, two hops over blood and marriage — the one
    set the old catch-all was actually right to seat at his court."""
    if not player_cid:
        return set()
    kin = {player_cid}
    seen = {player_cid}
    frontier = {player_cid}
    for _ in range(2):
        step = set()
        for cid in frontier:
            for (other, dead) in _rows(
                conn,
                # CONCUBINE_OF rides with marriage: a lord's concubines live
                # under his roof. Without it the closure seated the wives at
                # the castle and drew the concubines village houses miles
                # away (found the first time the stepper ever rendered,
                # 2026-09-02).
                #
                # THE DEAD ARE BRIDGES, NOT KIN (2026-09-10). Siblings are
                # joined only through their parents; with the parents dead the
                # old WHERE dropped them at hop one and the lord's own twin
                # sister was never reached — the home doctor read her as a
                # squatter and evicted her to a town house. Walk THROUGH the
                # dead, return only the living.
                "MATCH (a:Character {id: $id})-"
                "[:IS_PARENT_OF|IS_CHILD_OF|MARRIED_TO|CONCUBINE_OF]-(b:Character) "
                "RETURN b.id, coalesce(b.is_dead, false)",
                    {"id": cid}):
                if other in seen:
                    continue
                seen.add(other)
                step.add(other)
                if not dead:
                    kin.add(other)
        frontier = step
    return kin


def _flush_anchors(conn, pending, chunk=500):
    """Write pending {cid: loc_id} as LOCATED_IN + home_id in one
    transaction, batched per target location. One statement per ~500 souls
    instead of one auto-commit per soul."""
    if not pending:
        return 0
    groups = {}
    for cid, lid in pending.items():
        groups.setdefault(lid, []).append(cid)
    conn.execute("BEGIN TRANSACTION")
    try:
        for lid, cids in sorted(groups.items()):
            for i in range(0, len(cids), chunk):
                ids = cids[i:i + chunk]
                conn.execute(
                    "MATCH (c:Character), (l:LocationNode {id: $lid}) "
                    "WHERE c.id IN $ids CREATE (c)-[:LOCATED_IN]->(l)",
                    {"lid": lid, "ids": ids})
                conn.execute(
                    "MATCH (c:Character) WHERE c.id IN $ids "
                    "SET c.home_id = $lid", {"lid": lid, "ids": ids})
        conn.execute("COMMIT")
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        raise
    return len(pending)


def _assign_home(cid, name, is_noble, *, house_seats, seat_county,
                 by_county, global_pool, player_kin, player_seat):
    """The Phase-3 rule: where does an unanchored named soul live?
    Pure function — same inputs, same home, every boot."""
    if cid in player_kin and player_seat:
        return player_seat
    house = _house_of(name)
    seat = house_seats.get(house) if house else None
    if seat and is_noble:
        return seat  # a noble lives at the house seat itself
    if seat:
        pool = by_county.get(seat_county.get(seat))
        if pool:
            return _weighted_pick(pool, f"{cid}|home")
    return _weighted_pick(global_pool, f"{cid}|home")


def home_context(conn):
    """The world index the homing rules draw on — built once per pass and
    shared with home_doctor's eviction re-homing."""
    by_county, global_pool = _settlement_pools(conn)

    house_seats = {}
    player_seat = None
    player_cid = None
    ruler_seats = {}
    # Count-tier titles first: a multi-titled ruler's HOME is his county seat
    # (the Duke/King _seat_for deliberately avoids the player's castle).
    _tier_rank = {"Count": 0, "Duke": 1, "King": 2}
    holder_rows = _rows(
        conn,
        "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
        "RETURN h.name, t.id, 'Player' IN h.roles, h.id, t.tier")
    for h_name, t_id, is_player, h_cid, tier in sorted(
            holder_rows, key=lambda r: _tier_rank.get(r[4], 3)):
        house = _house_of(h_name)
        seat = _seat_for(conn, t_id)
        if house and seat and house not in house_seats:
            house_seats[house] = seat
        if is_player:
            player_cid = h_cid
            if seat and player_seat is None:
                player_seat = seat
        if seat and h_cid not in ruler_seats:
            ruler_seats[h_cid] = seat
    if not player_cid:
        row = _one(conn,
                   "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id")
        player_cid = row[0] if row else None

    # seat fort/settlement -> owning county, for county-local census draws
    seat_county = {}
    for seat in set(house_seats.values()):
        row = _one(
            conn,
            "MATCH (co:LocationNode {type: 'County'})-[:CONTAINS]->"
            "(l:LocationNode {id: $id}) RETURN co.id", {"id": seat})
        if row:
            seat_county[seat] = row[0]

    return {
        "by_county": by_county, "global_pool": global_pool,
        "house_seats": house_seats, "seat_county": seat_county,
        "player_seat": player_seat, "player_cid": player_cid,
        "ruler_seats": ruler_seats,
        "player_kin": _player_kin_ids(conn, player_cid),
    }


# ---------------------------------------------------------------------------
# NOBLE MATCHES — the lord's own house marries into the realm
#
# ensure_rulers has just minted every other ruler's consort, children and
# siblings. The player's own grown brothers and sisters, and his liege's, were
# the only nobles in the world left standing unwed at their own hearth: the
# forge gives them no match and matchmaking.daily would need years of play to
# find one. This doctor makes the matches the day the world opens.
#
# The rules it obeys, and why each is here:
#   * DETERMINISTIC. Keyed h01 dice and sorted iteration only — never `random`.
#     A world re-forged from the same seed must deal the same marriages.
#   * IDEMPOTENT. Anyone already carrying a MARRIED_TO or BETROTHED_TO edge is
#     skipped outright, so a second pass weds nobody.
#   * NO TRANSACTION. religion_mechanics.wed's matrilineal fallback may ALTER
#     the MARRIED_TO table, and Kuzu DDL auto-commits — a wrapping transaction
#     would end underneath us and the COMMIT would come home to nothing. Boot
#     runs schema.ensure_migrations first, so that branch is only a backstop.
#   * ORDER. It runs BETWEEN ensure_rulers and ensure_home_anchors. At this
#     point OUR kin (the player's and the liege's, minted by world-gen) have no
#     LOCATED_IN at all, while THEIR kin (minted by ensure_rulers moments ago)
#     do. That asymmetry is the whole of the residence code below.
# ---------------------------------------------------------------------------

_TIER_RANK = {"Count": 0, "Duke": 1, "King": 2}

# A court chaplain does not marry into another house in this pass. The
# catalog's own court titles are read out of the world; these words catch the
# roles written by generators that predate it. Matched WHOLE-WORD, so a role
# like "Kammermeister" is not mistaken for a Tengri Kam.
_CLERGY_WORDS = {"chaplain", "priest", "priestess", "imam", "rabbi", "godi",
                 "shaman", "kam", "bishop", "abbot", "abbess", "monk", "nun",
                 "hegumen", "volkhv", "perfect"}

# The candidate search is DELIBERATELY UNBOUNDED. A cap on how many souls one
# bachelor may be put to can_marry against costs the pass its idempotency: a
# second run has fewer candidates left, so one more slides inside the cap and
# a soul who found nobody the first time weds on the second. The search
# terminates on the first match, which is the common case, and a soul with no
# possible match in the realm walks the pool once — the price of a doctor that
# means the same thing every time it runs.


def _age_on(dob, today):
    if not dob or not today:
        return 0
    return today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))


def _minus_years(d, years):
    """The same calendar day, `years` earlier. 29 Feb steps back to the 28th
    so a backdated wedding always has a day to land on."""
    if not d or years <= 0:
        return d
    day = 28 if (d.month, d.day) == (2, 29) else d.day
    return _dt.date(d.year - years, d.month, day)


def _dob_for(age, today, key):
    """generate_dob, made deterministic. It draws month and day from the
    module-level `random`, so the draw is seeded from `key` and the global
    state put back exactly as it was found — this doctor must deal the same
    children on every boot of the same world."""
    state = random.getstate()
    try:
        random.seed(zlib.crc32(key.encode("utf-8")) & 0xFFFFFFFF)
        return generate_dob(age, today)
    finally:
        random.setstate(state)


def _clergy_titles(conn):
    """The court title of every faith in this world (Chaplain, Court Imam,
    High Priestess, …), straight off the ReligionNode rows."""
    out = set()
    try:
        for (title,) in _rows(conn, "MATCH (r:ReligionNode) "
                                    "RETURN r.chaplain_title"):
            if title:
                out.add(title)
    except Exception:
        pass  # a world without the column keeps the word list below
    return out


def _is_clergy(roles, clergy_titles):
    for role in roles or []:
        if role in clergy_titles:
            return True
        words = {w.strip(" ,.-").lower() for w in str(role).split()}
        if words & _CLERGY_WORDS:
            return True
    return False


def _children_ids(conn, cid):
    """Children by BOTH conventions — some generators write IS_PARENT_OF, some
    IS_CHILD_OF, most write both (player_api._family_of asks the same pair)."""
    out = set()
    for q in (
        "MATCH (p:Character {id: $id})-[:IS_PARENT_OF]->(k:Character) "
        "RETURN DISTINCT k.id",
        "MATCH (k:Character)-[:IS_CHILD_OF]->(p:Character {id: $id}) "
        "RETURN DISTINCT k.id",
    ):
        for (kid,) in _rows(conn, q, {"id": cid}):
            out.add(kid)
    out.discard(cid)
    return out


def _sibling_ids(conn, cid):
    """Siblings THROUGH A SHARED PARENT, both conventions. There is no sibling
    edge in this world and there never was — the parent node is the join."""
    out = set()
    for q in (
        "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character {id: $id}), "
        "(p)-[:IS_PARENT_OF]->(s:Character) RETURN DISTINCT s.id",
        "MATCH (c:Character {id: $id})-[:IS_CHILD_OF]->(p:Character)"
        "<-[:IS_CHILD_OF]-(s:Character) RETURN DISTINCT s.id",
    ):
        for (sid,) in _rows(conn, q, {"id": cid}):
            out.add(sid)
    out.discard(cid)
    return out


def _char_index(conn, ids):
    """id -> the row this pass reasons over, in chunks of 500."""
    out = {}
    ordered = sorted(ids)
    for i in range(0, len(ordered), 500):
        for r in _rows(
            conn,
            "MATCH (c:Character) WHERE c.id IN $ids "
            "RETURN c.id, c.name, c.gender, c.dob, "
            "coalesce(c.is_dead, false), coalesce(c.is_noble, false), "
            "c.roles, coalesce(c.dynasty, '')",
                {"ids": ordered[i:i + 500]}):
            out[r[0]] = {
                "cid": r[0], "name": r[1] or "", "gender": r[2] or "",
                "dob": r[3], "dead": bool(r[4]), "noble": bool(r[5]),
                "roles": list(r[6] or []), "dynasty": r[7] or "",
            }
    return out


def _bound_ids(conn):
    """Everyone already spoken for. The SET DIFFERENCE that keeps this pass
    idempotent is done in Python: a correlated EXISTS{} over these tables is
    exactly the shape Kuzu answers differently on different worlds."""
    bound = set()
    for table in ("MARRIED_TO", "BETROTHED_TO"):
        try:
            for (cid,) in _rows(
                    conn,
                    f"MATCH (a:Character)-[:{table}]-(b:Character) "
                    f"RETURN DISTINCT a.id"):
                bound.add(cid)
        except Exception:
            pass  # BETROTHED_TO arrives with religion_mechanics.ensure_schema
    try:
        for (cid,) in _rows(
                conn,
                "MATCH (k:Character)-[:CONCUBINE_OF]->(:Character) "
                "RETURN DISTINCT k.id"):
            bound.add(cid)
    except Exception:
        pass  # CONCUBINE_OF arrives with religion_mechanics.ensure_schema
    return bound


def _title_lineage(conn, title_id):
    """(duchy_title_id, kingdom_title_id) above a title, walking the DE FACTO
    chain — the political tree as it stands, never CONTAINS: a county can sit
    inside another duchy's borders in this world and does. A title that won
    (or started with) its independence has no liege above it (lieges._free),
    so a freed house is not married back into its old overlord's first
    (world-titles I, 2026-10-28; it walked DE JURE before)."""
    from db import lieges as _lieges
    duchy = kingdom = None
    row = _one(conn, "MATCH (t:TitleNode {id: $id}) RETURN t.tier",
               {"id": title_id})
    tier = row[0] if row else None
    if tier == "Duke":
        duchy = title_id
    elif tier == "King":
        kingdom = title_id
    cur, seen = title_id, set()
    for _ in range(3):
        if cur in seen:
            break
        seen.add(cur)
        try:
            if _lieges._free(conn, [cur]):
                break
        except Exception:
            pass        # a world forged before independent_since: none are free
        up = _one(conn,
                  "MATCH (t:TitleNode {id: $id})-[:DE_FACTO_VASSAL_OF]->"
                  "(p:TitleNode) RETURN p.id, p.tier ORDER BY p.id LIMIT 1",
                  {"id": cur})
        if not up:
            break
        cur = up[0]
        if up[1] == "Duke" and duchy is None:
            duchy = cur
        elif up[1] == "King" and kingdom is None:
            kingdom = cur
    return duchy, kingdom


def _holds_land(conn, cid):
    """A landed heiress (or heir): holds a title outright, or stands first in
    a line of succession."""
    if _one(conn, "MATCH (c:Character {id: $id})-[:HOLDS_TITLE]->(t:TitleNode) "
                  "RETURN t.id ORDER BY t.id LIMIT 1", {"id": cid}):
        return True
    row = _one(conn,
               "MATCH (c:Character {id: $id})-[r:HEIR_TO]->(t:TitleNode) "
               "WHERE r.line_of_succession = 1 "
               "RETURN t.id ORDER BY t.id LIMIT 1", {"id": cid})
    return bool(row)


def _settle(conn, cid, seat, relocate):
    """Put a soul at `seat`. `relocate` means they already live somewhere —
    the LOCATED_IN edge is repointed and home_id follows it, because a soul
    who married away must not still be listed at her father's keep.
    Deliberately NOT matchmaking._relocate: that pass belongs to the daily
    register and carries its own bookkeeping."""
    if not seat:
        return False
    conn.execute("MATCH (c:Character {id: $id})-[r:LOCATED_IN]->"
                 "(:LocationNode) DELETE r", {"id": cid})
    _anchor(conn, cid, seat)
    if relocate:
        try:
            conn.execute("MATCH (c:Character {id: $id}) SET c.home_id = $seat",
                         {"id": cid, "seat": seat})
        except Exception:
            pass  # home_id migration not applied yet (mid-upgrade boot)
    return True


def _move_household(conn, cid, seat, relocate):
    """The mover, and whoever is bound to their service, in one step."""
    moved = _settle(conn, cid, seat, relocate)
    try:
        for (fid,) in _rows(
                conn,
                "MATCH (c:Character) WHERE coalesce(c.serves_cid, '') = $id "
                "AND coalesce(c.is_dead, false) = false RETURN c.id",
                {"id": cid}):
            _settle(conn, fid, seat, relocate)
    except Exception:
        pass  # pre-serves_cid world
    return moved


def _loc_of(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->"
                     "(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1",
               {"id": cid})
    return row[0] if row else None


def _place_name(conn, loc_id):
    if not loc_id:
        return None
    row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.name",
               {"id": loc_id})
    return _clean_place(row[0]) if row and row[0] else None


def ensure_noble_matches(conn, skip_first_heads=False):
    """Marry off every ruling house's grown, unwed kin, and promise its
    children (Realm Statecraft 3.1, Argon F6).

    The player's and the liege's houses go FIRST, exactly as before (the same
    pool, the same buckets, the same rolls); then every other ruling head in
    id order, each against the OTHER rulers' unwed kin (the loop is per head:
    `ruler != head`). Children aged 6-15 are promised to children of other
    houses at a 20 % keyed rate through `rm.can_betroth`, and a founding
    alliance consent is written for half of the cross-house marriages and
    promises between two rulers' kin (keyed; through db/alliances.py when it
    exists). `skip_first_heads` is the rev-9 doctor's switch: an existing
    world's own house and liege's are left to play.

    Returns {'wed', 'matrilineal', 'children', 'promised', 'alliances'}. Never
    raises for want of a match: a world with no eligible pair weds nobody.
    """
    from db import religion as _religion
    from db import religion_catalog as _catalog
    from db import religion_mechanics as _rm

    h01 = _religion.h01
    tally = {"wed": 0, "matrilineal": 0, "children": 0, "promised": 0,
             "alliances": 0}

    # The wizard's switch: "Kin married at the start". A world flag written
    # at the forge beside `portraits`; a world older than the column is On.
    try:
        _row = _one(conn, "MATCH (g:GameState) RETURN g.kin_marriages")
        if _row and _row[0] is not None and not bool(_row[0]):
            print("[boot] noble matches: off by the wizard's choice")
            return tally
    except Exception:
        pass  # pre-flag world: the matches run

    # Marriage law's own schema FIRST, and outside any transaction. `wed`
    # stamps Character.last_wed_day, which arrives with these ALTERs and with
    # nothing else — main.py applies them at boot, but the FORGE runs the
    # BIRTH doctors with no boot at all, and a missing column does not merely
    # fail in Kuzu, it rolls the surrounding transaction back underneath you.
    try:
        _rm.ensure_schema(conn)
    except Exception as exc:
        print(f"[boot] noble matches: marriage schema skipped: {exc}")

    today = _game_date(conn)
    if not today:
        return tally

    ctx = home_context(conn)
    player_cid = ctx["player_cid"]
    ruler_seats = ctx["ruler_seats"]

    from db import lieges as _lieges
    liege_cid = _lieges.player_liege(conn)  # derived, not the stamped role

    first_heads = [c for c in (player_cid, liege_cid) if c]
    skipped = set(first_heads) if skip_first_heads else set()

    # The houses and their seats. The player's seat comes from
    # home_context, which already prefers his COUNTY seat over any grander
    # title — his hall, not a duchy's premier keep.
    our_seat = {}
    if player_cid:
        our_seat[player_cid] = ruler_seats.get(player_cid) or ctx["player_seat"]

    # Every title holder, at their HIGHEST tier — a count who is also a duke
    # ranks as a duke when houses are weighed against each other.
    holder_title, holder_rank = {}, {}
    for h_cid, t_id, tier in _rows(
        conn,
        "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
        "WHERE coalesce(h.is_dead, false) = false "
            "RETURN h.id, t.id, t.tier"):
        rank = _TIER_RANK.get(tier, 0)
        if h_cid not in holder_rank or rank > holder_rank[h_cid]:
            holder_rank[h_cid] = rank
            holder_title[h_cid] = t_id

    # EVERY ruling head, the player's and the liege's first (their results are
    # exactly the old pass's), then the rest in id order.
    heads = first_heads + [c for c in sorted(holder_title)
                           if c not in first_heads]
    if not heads:
        return tally
    for h in heads:
        if h not in our_seat:
            our_seat[h] = ruler_seats.get(h)

    # Proximity is measured from the PLAYER's own title outward for the two
    # first heads (as before), and from each other head's own title for him.
    lineage_cache = {}

    def _lineage(ruler_cid):
        tid = holder_title.get(ruler_cid)
        if not tid:
            return None, None
        if tid not in lineage_cache:
            lineage_cache[tid] = _title_lineage(conn, tid)
        return lineage_cache[tid]

    def _bucket(ruler_cid, head):
        """0 same duchy, 1 same kingdom, 2 the wider realm - as the head
        sees it."""
        if not holder_title.get(ruler_cid):
            return 2
        ref = player_cid if (head in first_heads and player_cid in holder_title) \
            else head
        our_duchy, our_kingdom = _lineage(ref)
        duchy, kingdom = _lineage(ruler_cid)
        if our_duchy and duchy == our_duchy:
            return 0
        if our_kingdom and kingdom == our_kingdom:
            return 1
        return 2

    # ---- OURS: the two houses' living, grown, unwed kin ----
    ours = {}   # cid -> head cid
    for head in heads:
        for kid in sorted(_children_ids(conn, head) | _sibling_ids(conn, head)):
            ours.setdefault(kid, head)
    for head in heads:
        ours.pop(head, None)

    # ---- THEIRS: every OTHER ruler's children and siblings ----
    theirs = {}   # cid -> (ruler cid, 'child' | 'sib')
    for r_cid in sorted(holder_title):
        if r_cid in first_heads:
            continue        # the player's and liege's kin are never the pool
        for kid in sorted(_children_ids(conn, r_cid)):
            theirs.setdefault(kid, (r_cid, "child"))
        for sid in sorted(_sibling_ids(conn, r_cid)):
            if sid not in theirs:
                theirs[sid] = (r_cid, "sib")

    info = _char_index(conn, set(ours) | set(theirs) | set(heads))
    bound = _bound_ids(conn)
    clergy_titles = _clergy_titles(conn)

    # Our own blood is never a candidate for our own blood. Two hops of the
    # closure from each head, unioned — can_marry catches shared parents and
    # grandparents, but a cousin of the liege is still our house's business.
    our_kin = set(ctx["player_kin"])
    if liege_cid:
        our_kin |= _player_kin_ids(conn, liege_cid)
    head_kin_cache = {}

    def _kin_for(head):
        """The blood a head's kin may not marry back into: the two first
        heads share the old union; any other head has his own closure."""
        if head in first_heads:
            return our_kin
        if head not in head_kin_cache:
            head_kin_cache[head] = _player_kin_ids(conn, head)
        return head_kin_cache[head]

    def _eligible(cid, min_age, need_noble, roles_ok):
        c = info.get(cid)
        if not c or c["dead"] or not c["dob"]:
            return None
        if need_noble and not c["noble"]:
            return None
        if not roles_ok(c["roles"]):
            return None
        if cid in bound or _is_clergy(c["roles"], clergy_titles):
            return None
        age = _age_on(c["dob"], today)
        if age < min_age:
            return None
        return age

    # Candidate pool, filtered once: their unwed noble kin, of age, outside
    # our own blood. A 'Heir'/'Resident' child, or a 'Kin' sibling.
    pool = []
    for cid in sorted(theirs):
        r_cid, kind = theirs[cid]
        if cid in our_kin or cid in heads:
            continue

        def _roles_ok(roles, _kind=kind):
            if "Concubine" in roles:
                return False
            if _kind == "child":
                return "Heir" in roles or "Resident" in roles
            return "Kin" in roles
        age = _eligible(cid, ages.ROMANCE_MIN, True, _roles_ok)
        if age is None:
            continue
        pool.append({"cid": cid, "age": age, "ruler": r_cid,
                     "gender": info[cid]["gender"],
                     "rank": holder_rank.get(r_cid, 0)})

    taken = set()
    heir_seeds = set()   # houses whose succession the new children reshuffle

    for cid in sorted(ours):
        head = ours[cid]
        if head in skipped:
            continue
        age = _eligible(cid, 18, False, lambda _r: "Concubine" not in _r)
        if age is None:
            continue
        # The historical roll the rest of the world already marries by
        # (population_engine.generate_family, the `marital_status is None`
        # branch): half at twenty-five and under, three in four above.
        if h01(f"noble-match|{cid}") >= (0.50 if age <= 25 else 0.75):
            continue
        gender = info[cid]["gender"]
        if gender not in ("Male", "Female"):
            continue

        # Near first: same duchy, then same kingdom, then the wider realm;
        # within a bucket the closest in years, then the id, so the same world
        # always deals the same match. A soul who finds nobody within ten
        # years is asked again at fifteen before being left unwed.
        match = None
        tried = set()
        for gap_max in (10, 15):
            head_kin = _kin_for(head)
            ranked = sorted(
                (c for c in pool
                 if c["cid"] not in taken and c["cid"] not in bound
                 and c["cid"] not in tried
                 and c["ruler"] != head and c["cid"] not in head_kin
                 and c["gender"] and c["gender"] != gender
                 and abs(c["age"] - age) <= gap_max),
                key=lambda c: (_bucket(c["ruler"], head),
                               abs(c["age"] - age), c["cid"]))
            for cand in ranked:
                tried.add(cand["cid"])
                groom, bride = ((cid, cand["cid"]) if gender == "Male"
                                else (cand["cid"], cid))
                ok, _why = _rm.can_marry(conn, groom, bride)
                if ok:
                    match = (cand, groom, bride)
                    break
            if match:
                break
        if not match:
            continue
        cand, groom, bride = match

        # ---- matrilineal? the groom joins HER house, and so do the children.
        bride_faith, _n = _religion.religion_of(conn, bride)
        matri = bool(_catalog.doctrine(bride_faith or "rel_catholic",
                                       "matrilocal", False))
        if not matri and _holds_land(conn, bride) and not _holds_land(conn, groom):
            matri = True          # a landed heiress does not leave her land
        if not matri:
            b_rank = (holder_rank.get(head, 0) if bride == cid
                      else cand["rank"])
            g_rank = (holder_rank.get(head, 0) if groom == cid
                      else cand["rank"])
            if b_rank > g_rank and h01(f"matri|{groom}|{bride}") < 0.15:
                matri = True      # she marries down; her house keeps the line

        g_age = _age_on(info[groom]["dob"], today)
        b_age = _age_on(info[bride]["dob"], today)
        years = int(h01(f"wedday|{groom}|{bride}") * 6)
        years = max(0, min(years, g_age - ages.ROMANCE_MIN, b_age - ages.ROMANCE_MIN))
        day = _minus_years(today, years)

        _rm.wed(conn, groom, bride, day, matrilineal=matri)
        # THE PARKED TRYST NOTE (user, 2026-10-20: "there should be a roll
        # whether to continue the tryst or not"): a groom or bride who already
        # holds a live lover who is NOT the spouse rolls it now - no model at
        # the forge, so the rules roll (reaction_lane.on_wedding). Continuing
        # makes both lovers Adulterers (the adultery law); ending closes the
        # affair. Neither can leave an unwed lover pair forming an adultery
        # that only one of them holds.
        try:
            from db import reaction_lane as _rl
            from db import life_deeds as _ld
            # rules_only: this runs at world creation and in the boot doctors -
            # nothing live is queued for the model here; the odds come from
            # the soul's own regard and desire for the new spouse (no wedding
            # deed to read a stance from)
            _rl.on_wedding(conn, groom, bride, "", _ld._minute_of(day, 11),
                           rules_only=True)
        except Exception as _tx:
            print(f"[boot] noble matches: tryst roll skipped: {_tx}")
        bound.add(groom)
        bound.add(bride)
        taken.add(cand["cid"])
        tally["wed"] += 1
        if matri:
            tally["matrilineal"] += 1
        _found_alliance(conn, head, cand["ruler"], groom, bride,
                        holder_title, today, tally)

        # ---- residence. Patrilineal: the bride goes to his seat. Matrilineal:
        # the groom comes to hers. OUR kin have no LOCATED_IN yet (world-gen
        # leaves them for ensure_home_anchors), so ours is anchored where she
        # now belongs; THEIRS is already seated and must be repointed.
        their_seat = _loc_of(conn, cand["cid"]) or ruler_seats.get(cand["ruler"])
        my_seat = our_seat.get(head)
        mover = groom if matri else bride
        stayer = bride if matri else groom
        if mover == cid:
            home = their_seat
            # A head's own kin who is already seated (every head but the two
            # first has a seated house) gets her home_id repointed too; the
            # player's and liege's unanchored kin do not have one yet.
            _move_household(conn, mover, home,
                            relocate=bool(_loc_of(conn, mover)))
        else:
            home = my_seat
            _move_household(conn, mover, home, relocate=True)
        # The one who stays put must actually be somewhere: our kin are still
        # unanchored at this point, and a wife seated in the keep beside an
        # unhoused husband is exactly the split this pass exists to avoid.
        if stayer == cid and my_seat and not _loc_of(conn, cid):
            _anchor(conn, cid, my_seat)
        if not home:
            # A TITULAR ruler holds a title with no CAPITAL_LOCATION, so
            # _seat_for returns nothing and `their_seat` is None. The match
            # still stood, but `home` stayed None: _move_household did nothing,
            # `if home: _anchor(...)` below was skipped, and every child minted
            # for this marriage fell through to the census, which deals random
            # peasant cottages a county from either parent. So the chain never
            # ends in None — their seat, else where that ruler himself sleeps,
            # else our own hall.
            home = their_seat or _loc_of(conn, cand["ruler"]) or my_seat
            print(f"[boot] noble matches: no seat for ruler {cand['ruler']} — "
                  f"{groom} + {bride} housed at {home}")
            # The mover was passed a None seat a moment ago and stayed put. If
            # that left them with no anchor at all (our kin are unanchored at
            # this point in the boot), settle them now.
            if home and not _loc_of(conn, mover):
                _move_household(conn, mover, home, relocate=(mover != cid))

        # ---- children of a marriage old enough to have them ----
        if years < 2:
            continue
        father, mother = groom, bride
        house_parent = mother if matri else father
        other_parent = father if matri else mother
        place = (_house_of(info[house_parent]["name"])
                 or _house_of(info[other_parent]["name"])
                 or _place_name(conn, home) or "the Hall")
        dynasty = info[house_parent]["dynasty"] or info[other_parent]["dynasty"]

        m_rid, _mn = _religion.religion_of(conn, mother)
        f_rid, _fn = _religion.religion_of(conn, father)
        child_rid = None
        try:
            if m_rid and _catalog.doctrine(m_rid, "child_faith", "father") == "mother":
                child_rid = m_rid
            elif f_rid and _catalog.doctrine(f_rid, "child_faith", "father") == "father":
                child_rid = f_rid
            else:
                child_rid = m_rid or f_rid
        except Exception:
            child_rid = m_rid or f_rid

        n_kids = int(h01(f"kids|{groom}|{bride}") * 3)
        for i in range(n_kids):
            seed = f"noblematch|{groom}|{bride}|{i}"
            child_id = f"ch_{zlib.crc32(seed.encode()) & 0xFFFFFFFF:08x}"
            if _one(conn, "MATCH (c:Character {id: $id}) RETURN c.id",
                    {"id": child_id}):
                continue                     # a replay found its own child
            c_gender = "Male" if h01(f"sex|{seed}") < 0.5 else "Female"
            names = MALE_NAMES if c_gender == "Male" else FEMALE_NAMES
            first = names[int(h01(f"name|{seed}") * len(names)) % len(names)]
            # Old enough to have been born inside the marriage, young enough
            # that his mother was over sixteen when she bore him.
            c_age = int(h01(f"kidage|{seed}") * years)
            c_age = max(0, min(c_age, years - 1, max(0, b_age - __import__("db.ages", fromlist=["ROMANCE_MIN"]).ROMANCE_MIN)))
            insert_placeholder_char(
                conn, child_id, f"{first} of {place}",
                _dob_for(c_age, today, seed), c_gender,
                is_noble=True, roles=["Resident"])
            _temperament.roll_for(conn, child_id, c_age)
            if dynasty:
                conn.execute("MATCH (c:Character {id: $id}) SET c.dynasty = $d",
                             {"id": child_id, "d": dynasty})
            for parent in (father, mother):
                conn.execute(
                    "MATCH (p:Character {id: $p}), (k:Character {id: $k}) "
                    "CREATE (p)-[:IS_PARENT_OF]->(k)",
                    {"p": parent, "k": child_id})
                conn.execute(
                    "MATCH (p:Character {id: $p}), (k:Character {id: $k}) "
                    "CREATE (k)-[:IS_CHILD_OF]->(p)",
                    {"p": parent, "k": child_id})
            if child_rid:
                try:
                    _follow_religion(conn, child_id, child_rid)
                except Exception:
                    pass  # a legacy faith id with no node in this world
            if home:
                # home_id too: the rev-9 doctor mints these children AFTER the
                # boot's home backfill has run (home_probe H1b, 10-15).
                _settle(conn, child_id, home, relocate=True)
            tally["children"] += 1
            # Whose succession this new blood stands in: the two houses that
            # made the match, and the parents themselves.
            heir_seeds.update(c for c in (head, cand["ruler"], groom, bride) if c)

    # ---- CHILDREN promised to children of other houses (3.1) ----
    try:
        _promise_children(conn, heads, skipped, first_heads, holder_title,
                          holder_rank, bound, clergy_titles, today, tally)
    except Exception as exc:
        print(f"[boot] noble matches: child promises skipped: {exc}")

    # ---- the lines these births reshuffle ----
    # HEIR_TO is written once at the forge and afterwards only ever rewritten
    # by a DEATH, so without this the children minted above would not appear in
    # any line of succession until somebody died — a lord's new nephew standing
    # outside his own inheritance for a decade of play. Same shape as
    # lifecycle_engine's post-birth refresh, and it may not take the pass down:
    # refresh_heirs reads succession law it does not own.
    if heir_seeds:
        try:
            from db.death_engine import refresh_heirs
            tids = set()
            for seed_cid in sorted(heir_seeds):
                tids |= {r[0] for r in _rows(
                    conn,
                    "MATCH (p:Character {id: $p})-[:HOLDS_TITLE|HEIR_TO]->"
                    "(t:TitleNode) RETURN DISTINCT t.id", {"p": seed_cid})}
            for tid in sorted(tids):
                refresh_heirs(conn, tid)
            if tids:
                print(f"[boot] noble matches: heirs refreshed for "
                      f"{len(tids)} title(s)")
        except Exception as exc:
            print(f"[boot] noble matches: heir refresh skipped: {exc}")

    print(f"[boot] noble matches: {tally['wed']} wed "
          f"({tally['matrilineal']} matrilineal), {tally['children']} children, "
          f"{tally['promised']} promised, {tally['alliances']} alliance(s)")
    return tally


def _found_alliance(conn, head_a, head_b, x, y, holder_title, day, tally):
    """A founding alliance consent for half of the cross-house marriages and
    promises between two rulers' kin (keyed). SEAM: db/alliances.py (wave 3,
    3.2) is the ONE writer of alliance_state and is built beside this; until
    it exists the consent is simply not written."""
    h01 = _religion_h01()
    if head_a == head_b or h01(f"found-ally|{x}|{y}") >= 0.5:
        return
    ta, tb = holder_title.get(head_a), holder_title.get(head_b)
    if not ta or not tb or ta == tb:
        return
    try:
        from db import alliances
    except ImportError:
        return
    try:
        alliances.consent(conn, ta, tb,
                          day.toordinal() if hasattr(day, "toordinal") else int(day),
                          [x, y])
        tally["alliances"] += 1
    except Exception as exc:
        print(f"[boot] noble matches: founding alliance skipped: {exc}")


def _religion_h01():
    from db import religion as _religion
    return _religion.h01


def _promise_children(conn, heads, skipped, first_heads, holder_title,
                      holder_rank, bound, clergy_titles, today, tally):
    """Children aged 6 up to the romance floor (17) of one ruling house promised to a child of another
    at 20 % (keyed), the pair by rm.can_betroth (a minor's gap <= 6)."""
    from db import religion_mechanics as _rm
    h01 = _religion_h01()
    kids_of = {}
    for r_cid in heads:
        kids_of[r_cid] = sorted(_children_ids(conn, r_cid))
    all_kids = {k for ks in kids_of.values() for k in ks}
    kinfo = _char_index(conn, all_kids)
    pool = []
    for r_cid in heads:
        for kid in kids_of[r_cid]:
            c = kinfo.get(kid)
            if not c or c["dead"] or not c["dob"] or not c["noble"]:
                continue
            if c["gender"] not in ("Male", "Female") or _is_clergy(
                    c["roles"], clergy_titles):
                continue
            age = _age_on(c["dob"], today)
            if 6 <= age < ages.ROMANCE_MIN:
                pool.append({"cid": kid, "ruler": r_cid, "age": age,
                             "gender": c["gender"]})
    for kid_row in list(pool):
        kid, head = kid_row["cid"], kid_row["ruler"]
        if head in skipped or kid in bound:
            continue
        if h01(f"noble-betroth|{kid}") >= 0.20:
            continue
        ranked = sorted(
            (c for c in pool
             if c["cid"] not in bound and c["ruler"] != head
             and c["ruler"] not in skipped
             and c["gender"] != kid_row["gender"]
             and abs(c["age"] - kid_row["age"]) <= 6),
            key=lambda c: (abs(c["age"] - kid_row["age"]), c["cid"]))
        for cand in ranked[:6]:
            ok, _why, wed_day = _rm.can_betroth(conn, kid, cand["cid"])
            if not ok:
                continue
            groom, bride = ((kid, cand["cid"]) if kid_row["gender"] == "Male"
                            else (cand["cid"], kid))
            matri = bool(_holds_land(conn, bride) and not _holds_land(conn, groom))
            if not _rm.betroth(conn, groom, bride, wed_day, matrilineal=matri):
                continue
            bound.add(kid)
            bound.add(cand["cid"])
            tally["promised"] += 1
            _found_alliance(conn, head, cand["ruler"], groom, bride,
                            holder_title, today, tally)
            break


def ensure_home_anchors(conn):
    """Anchor every named character somewhere real. Idempotent."""
    # ---- Phase 0: world index, built once ----
    ctx = home_context(conn)
    house_seats = ctx["house_seats"]
    ruler_seats = ctx["ruler_seats"]
    pending = {}  # cid -> loc_id, flushed once at the end

    # ---- Phase 1: title holders belong at their seats ----
    # One seat per HOLDER (world-titles A5): home_context's ruler_seats first
    # (Count title first, so a duke or king lives in his own county), else
    # _seat_for by tier, Count first; never overwritten once set (a dict
    # overwrite used to seat a king at his kingdom's first county).
    _rank = {"Count": 0, "Duke": 1, "King": 2}
    for cid, tid, tier in sorted(_rows(
        conn,
        "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
        "WHERE NOT EXISTS { MATCH (c)-[:LOCATED_IN]->(:LocationNode) } "
        "AND coalesce(c.is_dead, false) = false "  # corpses are not re-homed
        "RETURN c.id, t.id, t.tier"),
            key=lambda r: (r[0], _rank.get(r[2], 3), r[1])):
        if cid in pending:
            continue
        seat = ruler_seats.get(cid) or _seat_for(conn, tid)
        if seat:
            pending[cid] = seat

    # ---- Phase 2: council members serve at THEIR ruler's seat — the
    # liege's chancellor in the liege's keep, the player's in his own ----
    try:
        for cid, owner in _rows(
            conn,
            "MATCH (c:Character) WHERE coalesce(c.council_of, '') <> '' "
            "AND NOT EXISTS { MATCH (c)-[:LOCATED_IN]->(:LocationNode) } "
            "AND coalesce(c.is_dead, false) = false "
            "RETURN c.id, c.council_of"):
            seat = ruler_seats.get(owner)
            if seat:
                pending[cid] = seat
    except Exception:
        pass  # pre-council_of world; the census pass below still anchors

    # ---- Phase 2b: bound servants live where their owner lives ----
    try:
        owner_home = {}
        for cid, owner in _rows(
            conn,
            "MATCH (c:Character) WHERE coalesce(c.serves_cid, '') <> '' "
            "AND NOT EXISTS { MATCH (c)-[:LOCATED_IN]->(:LocationNode) } "
            "AND coalesce(c.is_dead, false) = false "
            "RETURN c.id, c.serves_cid"):
            target = pending.get(owner)
            if not target:
                if owner not in owner_home:
                    row = _one(
                        conn,
                        "MATCH (o:Character {id: $id})-[:LOCATED_IN]->"
                        "(l:LocationNode) RETURN l.id", {"id": owner})
                    owner_home[owner] = row[0] if row else None
                target = owner_home[owner]
            if target:
                pending[cid] = target
    except Exception:
        pass  # pre-serves_cid world

    # ---- Phase 2c: a courtier's household lives under the courtier's roof.
    # The forge gives every hired council seat and retinue role a spouse
    # and children (relation Spouse/Child off the COURTIER, not the lord).
    # Those kin carry no council_of, no serves_cid, no house name, and are
    # not the player's kin — so the census below drew them a random village
    # house while the husband slept in the keep. One hop over marriage or
    # parentage from a council soul seated in Phase 2 (or already housed) ----
    try:
        court_home = {}
        for cid, other in _rows(
            conn,
            "MATCH (c:Character)-[:MARRIED_TO|IS_CHILD_OF]-(o:Character) "
            "WHERE NOT EXISTS { MATCH (c)-[:LOCATED_IN]->(:LocationNode) } "
            "AND coalesce(c.is_dead, false) = false "
            "AND coalesce(o.council_of, '') <> '' "
            "AND coalesce(o.is_dead, false) = false "
            "RETURN c.id, o.id"):
            if cid in pending:
                continue
            target = pending.get(other)
            if not target:
                if other not in court_home:
                    row = _one(
                        conn,
                        "MATCH (o:Character {id: $id})-[:LOCATED_IN]->"
                        "(l:LocationNode) RETURN l.id", {"id": other})
                    court_home[other] = row[0] if row else None
                target = court_home[other]
            if target:
                pending[cid] = target
    except Exception:
        pass  # pre-council_of world

    # ---- Phase 3: the census. NEVER the player's seat — only kin, council,
    # service, or a held title earn his court. Placeholders normally carry
    # a home from their generator, but an orphaned one (an old bug severed
    # its edge) rides the same draw: everyone lives somewhere ----
    for cid, name, is_noble in _rows(
        conn,
        "MATCH (c:Character) "
        "WHERE NOT EXISTS { MATCH (c)-[:LOCATED_IN]->(:LocationNode) } "
        "AND coalesce(c.is_dead, false) = false "  # corpses are not re-homed
        "RETURN c.id, c.name, coalesce(c.is_noble, false)"):
        if cid in pending:
            continue
        home = _assign_home(
            cid, name, is_noble, house_seats=house_seats,
            seat_county=ctx["seat_county"], by_county=ctx["by_county"],
            global_pool=ctx["global_pool"], player_kin=ctx["player_kin"],
            player_seat=ctx["player_seat"])
        if not home:
            # A world with no settlements at all: the county node, never
            # the player's seat.
            row = _one(conn,
                       "MATCH (co:LocationNode {type: 'County'}) "
                       "RETURN co.id ORDER BY co.id LIMIT 1")
            home = row[0] if row else None
        if home:
            pending[cid] = home

    # ---- Phase 4: one batched flush + home_id backfill ----
    anchored = _flush_anchors(conn, pending)
    try:
        backfill = {}
        for cid, lid in _rows(
            conn,
            "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
            "WHERE coalesce(c.home_id, '') = '' "
            "AND NOT 'Player' IN c.roles RETURN c.id, l.id"):
            backfill.setdefault(lid, []).append(cid)
        for lid, cids in sorted(backfill.items()):
            for i in range(0, len(cids), 500):
                conn.execute(
                    "MATCH (c:Character) WHERE c.id IN $ids "
                    "SET c.home_id = $lid", {"lid": lid, "ids": cids[i:i + 500]})
    except Exception:
        pass  # home_id migration not applied yet (mid-upgrade boot)

    if anchored:
        print(f"Anchored {anchored} characters to their homes.")
    return anchored


def repair_idlike_names(conn):
    """Give a real name to every character whose 'name' is actually an
    identifier (a UUID the LLM echoed during world enrichment). The rename
    is a pure function of the character id, so the same database yields the
    same names on every start; repaired names no longer look id-like, so
    reruns are no-ops."""
    rows = _rows(conn, "MATCH (c:Character) RETURN c.id, c.name, c.gender")
    taken = {name for _, name, _ in rows if name and not is_idlike_name(name)}
    repaired = 0
    for cid, name, gender in rows:
        if not is_idlike_name(name or ""):
            continue
        pool = FEMALE_NAMES if gender == "Female" else MALE_NAMES
        h = zlib.crc32(cid.encode())
        # Prefer an unused name, but a shared one is fine — half the village
        # answers to "Wulfric Smith" anyway. Bounded probes: with thousands
        # of pool-named placeholders, every combination may be taken.
        candidate = None
        for probe in range(64):
            k = h + probe * 2654435761  # spread probes across both pools
            c = f"{pool[k % len(pool)]} {PEASANT_SURNAMES[(k >> 8) % len(PEASANT_SURNAMES)]}"
            if candidate is None:
                candidate = c  # deterministic fallback: the first draw
            if c not in taken:
                candidate = c
                break
        conn.execute("MATCH (c:Character {id: $id}) SET c.name = $name",
                     {"id": cid, "name": candidate})
        taken.add(candidate)
        repaired += 1
    print(f"Renamed {repaired} id-like characters.")
    return repaired


def main():
    import kuzu
    from db import world_paths

    db_path = world_paths.db_file()
    db = kuzu.Database(db_path)
    conn = kuzu.Connection(db)
    ensure_rulers(conn)
    ensure_home_anchors(conn)
    repair_idlike_names(conn)
    del conn
    del db


if __name__ == "__main__":
    main()
