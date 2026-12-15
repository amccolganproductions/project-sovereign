"""A TOWN'S GROWTH AND DECAY (town-layout epic, phase B6; logs/townlay/PLAN_B.md "Growth and
decay" and decisions #2 and #9 of "AFTER ARGON revB"). The user: lots fill as a town prospers;
empty and fallen houses, burnt plots and refugees on the green when it does not.

ONLY A v2 PLACE (town_layout.is_v2) is ever touched; a v1 place has no plots and is skipped on
its first line. The states live where town_plots keeps them (the Settlement blob's `plot_states`,
synced into the layout file); this module only moves them, once a month, from
finance_sweep._people_month (after the faith spread), idempotent on the month number kept in
the finance state under `town_growth`. Keyed arithmetic only - no dice, no global random: the
same world and the same months give the same plots. NO CAPS: every rate below is a share of a
real gap (people the county holds against houses the town has, households waiting, houses
standing empty), carried as a fraction from month to month so a small town never rounds to
nothing.

THE MONTH, in order, for a house (a residential plot: Small House, Big House, a village's farm
houses...; shops, halls and the church are landmarks and are never touched here):

  A  RECONCILE   a RAISED house (its Structure exists) with nobody living there (nobody LOCATED_IN
                 it or its rooms, nobody SLEEPS_AT it, no living soul with home_id on it) is
                 `empty`; an empty one that somebody lives in is `built` again.
  G  FIRE        a county ravaged since the last pass (econ `ravaged_week`, set by econ_war.hosts_eat
                 for a host in enemy land) burns houses from the EDGE inward (highest `founded`
                 first): BURN_SHARE of the town's houses, at least one. Their households are made
                 unhoused, their Structures marked burnt. P9: _burn_houses is the ONE burning function (a raid
                 calls it too, db/raid_burn); the burnt-out go to kin, an empty house, the big roofs, the green;
                 each burnt plot is rebuilt by its own record (G2, db/raid_burn.rebuild_step): about two months
                 given timber, so the old 240-day wait is gone. SETTLERS (D) are switched off (SETTLERS_MINT).
  B  DRIFT      (houses nobody has raised yet - the blob moves, no Structure is minted) the town's
                 target of occupied houses is the houses it began with times the county's folk now
                 over the county's folk then; houses above the target are left, edge first.
  C  THE UNHOUSED take an EMPTY house first, by family, before anything is built.
  D  SETTLERS    where the county holds more folk than the town has housed, and the town prospers,
                 new households arrive: into empty houses first.
  E  BUILDING    households still without a house, in a prospering town, are given the next plot by
                 `founded` (a spare plot; a fallen or burnt one after it has lain long enough).
  F  DECAY       a house empty for long in a town that is NOT prospering falls, oldest empty first,
                 the edge before the core.

Prospering: each v2 place's monthly FORTUNE (`THRIVING` / `HOLDING` / `FAILING`, stamped on its
blob under `fortune` with its short reason keys and day) weighs FED (county food band), CONTENT
(county unrest band + riot tax flight), MEANS (folk purse, raised commoners' purses/souls, and
comforts met) and SAFE (no ravaging this quarter, road banditry below the marshal's warning, no
siege or occupation), tilted per town by TRADE (+1 step) and KNOCKS (-1 step each while it lasts).
`prospering()` returns `(fortune != FAILING, strength)` (`0.0` failing, `1.0` holding, `1..2`
thriving).

THE CAMP: unhoused households stand on the town's green until housed. The unhoused are the souls
registered here (note_unhoused: faith_policy._relocate, the burning) whose home is still the
settlement node and who have no bed; `camp(conn, sid)` -> {count, cids, green}.

THE LORD LEARNS BY EYES OR A BEARER: the month's notable change is kept as counts on the town's
record (`news`); news_lines() turns it into one plain fact line for the steward's account
(render_ride.digest_facts) and the head's talk (render_ride.reeve_lines). No toast.
"""
import json
import math
import os
import zlib

from db import finance_roads, finance_works, settlement_setting, town_layout, town_liberties, town_plots

KEY = "town_growth"
BLOB_UNHOUSED = "unhoused"      # {cid: day ordinal} on the Settlement blob: the souls made homeless
BLOB_FORTUNE = "fortune"        # {"state": str, "reasons": [str], "day": int} stamped once a month

# --- rates (each a share of a real gap per month, carried; see the module docstring) -------------
LEAVE_SHARE = 1.0 / 6.0         # of the houses above the county's target that are left, a month
SETTLE_SHARE = 1.0 / 6.0        # of the housing the county's folk lack that settlers fill, a month
BUILD_SHARE = 1.0 / 4.0         # of the households waiting that get a house built, a month (a house
                                # takes a season; x the town's strength)
BURN_SHARE = 0.06               # of a town's houses a month of ravaging burns
FALL_SHARE = 1.0 / 12.0         # of the long-empty houses that fall, a month, in a town that is not prospering
FALL_AFTER_DAYS = 150           # a house is "empty for long" after five months
REBUILD_AFTER_DAYS = {"fallen": 120}    # a fallen house lies this long before it may be built again. A BURNT one
                                        # is not on this list any more (P9, user 11-14: "the 240-day wait goes"):
                                        # it is rebuilt by its own record (db/raid_burn: BLOB_REBUILD) from the
                                        # day it burnt, in about two months given timber
SETTLERS_MINT = False           # P9 / R15 (user 11-14: migration is a future epic): a stranger household is NEVER
                                # minted as a settler; a town grows only by its own unhoused finding roofs
BLOB_BURNT = "burnt_out"        # {cid: {day, cause, by, plot, refuge, where, war}} on the Settlement blob: the
                                # fact of the burning, kept until the soul is spoken to (db/raid_burn)
BLOB_REBUILD = "rebuild"        # {str(plot index): {start, last, labour, need, have, fam, ruling}} (db/raid_burn)
BLOB_LETTERS = "burn_letters"   # [{servant, sender, facts, key, day}]: letters the post could not take on the day
RAVAGE_QUIET_WEEKS = 13         # a quarter after a host's last ravaging, the county is not prospering
HOUSE_STATES = ("built", "empty", "fallen", "burnt", "spare")

# --- fortune states and thresholds (package "A town's fortune", 2026-11-15) ----------------------
FORTUNE_FAILING = "FAILING"
FORTUNE_HOLDING = "HOLDING"
FORTUNE_THRIVING = "THRIVING"
FORTUNE_STEPS = (FORTUNE_FAILING, FORTUNE_HOLDING, FORTUNE_THRIVING)
FAILING_STRENGTH = 0.0
HOLDING_STRENGTH = 1.0
THRIVING_EXTRA_MAX = 1.0
FED_GOOD_BANDS = ("enough", "plenty")
FED_HOLD_BANDS = ("lean",)
FED_FAIL_BANDS = ("dearth", "famine")
CONTENT_GOOD_BANDS = ("quiet",)
CONTENT_HOLD_BANDS = ("grumbling",)
CONTENT_FAIL_BANDS = ("thieving", "riot")
FOLK_PROSPER_FLOOR = 1.0
BANDITRY_WARN_AT = finance_roads.LAWLESS_AT             # 40: the marshal's road-banditry warning floor
RIVER_TRADE_DIST = settlement_setting.HAS_RIVER_DIST    # 5.0 map units (settlement_setting)
COAST_TRADE_DIST = settlement_setting.HAS_SEA_DIST      # 6.0 map units (settlement_setting)
KINGS_ROAD_VALUES = ("through", "ends")
HOME_MERCHANTS_MIN = 1
TRADE_STEP = 1
KNOCK_STEP = 1
LIBERTY_REFUSAL_DAYS = town_liberties.REFUSAL_REST_DAYS  # 365 days
REEVE_OVERRULE_DAYS = 365
BURNT_SHELTERING_REFUGES = ("bailey", "kin", "roof", "green")

_SLOT_CACHE = {}                # sid -> (mtime_ns, size, [house slot summaries])


# ----------------------------------------------------------------------------------------
# small reads
# ----------------------------------------------------------------------------------------
def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _today(conn):
    try:
        for (cd,) in _rows(conn, "MATCH (g:GameState) RETURN g.current_date"):
            if hasattr(cd, "toordinal"):
                return cd.toordinal()
    except Exception:
        pass
    return 0


def _blob(conn, sid):
    rows = _rows(conn, "MATCH (s:LocationNode {id: $id}) RETURN s.blob", {"id": sid})
    try:
        b = json.loads(rows[0][0]) if rows and rows[0][0] else {}
    except (TypeError, ValueError):
        b = {}
    return b if isinstance(b, dict) else {}


def _set_blob(conn, sid, blob):
    conn.execute("MATCH (s:LocationNode {id: $id}) SET s.blob = $b", {"id": sid, "b": json.dumps(blob)})


def _v2_places(conn):
    """[(sid, node type, name, blob, county id)] of every v2 town and village, id order. One read of
    the places (a cheap substring test before any blob is parsed) and one of their counties."""
    cty = {}
    for sid, cid in _rows(conn, "MATCH (c:LocationNode)-[:CONTAINS]->(s:LocationNode) "
                                "WHERE c.type = 'County' AND s.type IN ['Settlement', 'Village'] "
                                "RETURN s.id, c.id ORDER BY s.id, c.id"):
        cty.setdefault(sid, cid)
    out = []
    for sid, typ, name, raw in _rows(conn, "MATCH (s:LocationNode) WHERE s.type IN ['Settlement', 'Village'] "
                                           "RETURN s.id, s.type, s.name, s.blob ORDER BY s.id"):
        if not raw or '"layout_version"' not in raw:
            continue
        try:
            b = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if town_layout.is_v2(b):
            out.append((sid, typ, name, b, cty.get(sid)))
    return out


# A COMPUTE BUDGET, not a game rule: one month_step draws at most this many layouts that no file holds
# (a new world's forge keeps its own; an older world's are drawn here, a few a month, in id order, so
# the first click never freezes). A place past it waits for the next month like a pending seat does.
LAYOUT_DRAW_CAP = 6


def _house_slots(conn, sid, budget=None):
    """The place's HOUSES from its layout, in slot order: [{i, name, founded, structure_id,
    state (the file's)}]: the residential plots (generate_on_demand.RESIDENTIAL_SLOTS, a village's
    charter farm houses among them); the shops, the halls and the church are landmarks, never
    touched. Layout file read once per change of the file (mtime), else regenerated through the
    lazy door and saved. `budget` ({"left", "drawn", "deferred"} or None = unlimited): a draw needed
    with none left is put off (-> [])."""
    from db import generate_on_demand as god
    path = god.layout_path(sid)
    try:
        st = os.stat(path)
        sig = (st.st_mtime_ns, st.st_size)
    except OSError:
        sig = None
    hit = _SLOT_CACHE.get(sid)
    if sig is not None and hit and hit[0] == sig:
        return hit[1]
    layout = god.load_cached_layout(sid)
    if layout is None:
        from db import castle_fit
        if castle_fit.pending_fort(conn, sid):
            return []       # (PLAN_FIT F0-1) a seat town grows only once its castle is fitted (first visit)
        if budget is not None:
            if budget["left"] <= 0:
                budget["deferred"] += 1
                return []
            budget["left"] -= 1
            budget["drawn"] += 1
        layout, _gen = god.ensure_layout_geometry(conn, sid)
    if not town_layout.is_v2_layout(layout):
        return []
    houses = []
    for i, s in enumerate(layout.get("buildings") or []):
        if s.get("name") not in god.RESIDENTIAL_SLOTS or s.get("work_key"):
            # (a work slot keeps its house name until the work stands: growth never builds on it)
            continue
        houses.append({"i": i, "name": s.get("name"), "founded": int(s.get("founded") or 0),
                       "structure_id": str(s.get("structure_id") or ""),
                       "state": town_layout.slot_state(s)})
    try:
        st = os.stat(path)
        sig = (st.st_mtime_ns, st.st_size)
    except OSError:
        sig = None
    if sig is not None:
        _SLOT_CACHE[sid] = (sig, houses)
    return houses


def _residents(conn, sid):
    """{structure id: set of living souls} of the place's Structures: home_id on the building first,
    else SLEEPS_AT one of its rooms (or the building itself). A soul merely LOCATED_IN a building is a
    visitor, not a resident, and each soul belongs to at most one Structure. Plain reads, joined in Python."""
    ids = [r[0] for r in _rows(conn, "MATCH (s:LocationNode {id: $sid})-[:CONTAINS]->(b:LocationNode) "
                                      "WHERE b.type = 'Structure' RETURN b.id ORDER BY b.id", {"sid": sid})]
    if not ids:
        return {}
    claimed = {}
    for bid, cid in _rows(conn, "MATCH (c:Character) WHERE c.home_id IN $ids "
                                "AND coalesce(c.is_dead, false) = false "
                                "RETURN c.home_id, c.id ORDER BY c.home_id, c.id",
                          {"ids": ids}):
        claimed.setdefault(cid, bid)
    q_bed = ("MATCH (s:LocationNode {id: $sid})-[:CONTAINS]->(b:LocationNode)-[:CONTAINS]->(r:LocationNode)"
             "<-[:SLEEPS_AT]-(c:Character) "
             "WHERE b.type = 'Structure' AND coalesce(c.is_dead, false) = false "
             "RETURN b.id, c.id ORDER BY b.id, c.id")
    q_bed_direct = ("MATCH (s:LocationNode {id: $sid})-[:CONTAINS]->(b:LocationNode)<-[:SLEEPS_AT]-(c:Character) "
                    "WHERE b.type = 'Structure' AND coalesce(c.is_dead, false) = false "
                    "RETURN b.id, c.id ORDER BY b.id, c.id")
    for q in (q_bed, q_bed_direct):
        for bid, cid in _rows(conn, q, {"sid": sid}):
            claimed.setdefault(cid, bid)
    # LAST: a soul LOCATED_IN a building (or one of its rooms) whose home_id is EMPTY lives there - a
    # placeholder household is placed by LOCATED_IN alone and gets a home_id only when its house already
    # had a leader (placeholder_generator._place_in_house). Without this most placeholder houses read as
    # empty and decay. A soul whose home_id names ANOTHER place is a visitor (orchestrator, 11-15).
    q_in = ("MATCH (s:LocationNode {id: $sid})-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-(c:Character) "
            "WHERE b.type = 'Structure' AND coalesce(c.is_dead, false) = false "
            "AND coalesce(c.home_id, '') = '' RETURN b.id, c.id ORDER BY b.id, c.id")
    q_room = ("MATCH (s:LocationNode {id: $sid})-[:CONTAINS]->(b:LocationNode)-[:CONTAINS]->(r:LocationNode)"
              "<-[:LOCATED_IN]-(c:Character) "
              "WHERE b.type = 'Structure' AND coalesce(c.is_dead, false) = false "
              "AND coalesce(c.home_id, '') = '' RETURN b.id, c.id ORDER BY b.id, c.id")
    for q in (q_in, q_room):
        for bid, cid in _rows(conn, q, {"sid": sid}):
            claimed.setdefault(cid, bid)
    out = {}
    for cid, bid in claimed.items():
        out.setdefault(bid, set()).add(cid)
    # Non-residential workplaces staffed by commuters (WORKS_AT) count as occupied so
    # they are never flagged empty/decaying while workers keep their home house in `claimed`.
    from db import workplace as _workplace
    if _workplace.has_table(conn):
        for bid, blob_raw, cid in _rows(
            conn,
            "MATCH (s:LocationNode {id: $sid})-[:CONTAINS]->(b:LocationNode)<-[:WORKS_AT]-(c:Character) "
            "WHERE b.type = 'Structure' AND coalesce(c.is_dead, false) = false "
            "RETURN b.id, b.blob, c.id ORDER BY b.id, c.id",
            {"sid": sid},
        ):
            if _workplace._blob(blob_raw).get("charter_category") != "Residential":
                out.setdefault(bid, set()).add(cid)
    return out


# ----------------------------------------------------------------------------------------
# the unhoused and the camp
# ----------------------------------------------------------------------------------------
def note_unhoused(conn, sid, cids, day=None):
    """Register souls as unhoused in place `sid` (faith_policy._relocate leaves a household on the
    settlement node with no bed; the burning does the same). Only a v2 place keeps the register; a
    v1 place, or a node that is not a place, is left alone. One blob read and one UPDATE."""
    cids = [c for c in cids or [] if c]
    if not cids:
        return 0
    b = _blob(conn, sid)
    if not town_layout.is_v2(b):
        return 0
    reg = dict(b.get(BLOB_UNHOUSED) or {})
    day = _today(conn) if day is None else int(day)
    n = 0
    for c in cids:
        if c not in reg:
            reg[c] = day
            n += 1
    if n:
        b[BLOB_UNHOUSED] = reg
        _set_blob(conn, sid, b)
    return n


def _forget_unhoused(conn, sid, cids):
    b = _blob(conn, sid)
    reg = dict(b.get(BLOB_UNHOUSED) or {})
    gone = [c for c in cids if c in reg]
    if gone:
        for c in gone:
            reg.pop(c, None)
        if reg:
            b[BLOB_UNHOUSED] = reg
        else:
            b.pop(BLOB_UNHOUSED, None)
        _set_blob(conn, sid, b)


def unhoused(conn, sid, blob=None):
    """The registered souls still unhoused in place `sid`: alive, home_id still the settlement node,
    no bed. (Kuzu law 1: the bed set difference is done in Python.) Sorted ids."""
    b = blob if blob is not None else _blob(conn, sid)
    reg = b.get(BLOB_UNHOUSED) or {}
    if not reg:
        return []
    ids = sorted(reg)
    ok = {r[0] for r in _rows(conn, "MATCH (c:Character) WHERE c.id IN $ids AND c.home_id = $sid "
                                    "AND coalesce(c.is_dead, false) = false RETURN c.id",
                              {"ids": ids, "sid": sid})}
    bedded = {r[0] for r in _rows(conn, "MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode) "
                                        "WHERE c.id IN $ids RETURN DISTINCT c.id", {"ids": ids})}
    return sorted(ok - bedded)


def camp(conn, sid, layout=None):
    """THE CAMP of place `sid`: {"count", "cids", "green"} - the unhoused households standing on the
    green, the layout's own greens[] polygon [[x, z]...] (the largest "green"; None when the plan has
    none: StreetPlan.green then finds the open ground nearest the middle). v1 place: no camp."""
    out = {"count": 0, "cids": [], "green": None}
    try:
        b = _blob(conn, sid)
    except Exception:
        return out
    if not town_layout.is_v2(b):
        return out
    cids = unhoused(conn, sid, b)
    out["cids"] = cids
    out["count"] = len(cids)
    if cids:
        try:
            if layout is None:
                from db import generate_on_demand as god
                layout = god.load_cached_layout(sid) or {}
            gs = [g for g in (layout.get("greens") or []) if isinstance(g, dict) and g.get("kind") == "green"
                  and len(g.get("poly") or []) >= 3]
            if gs:
                from shapely.geometry import Polygon
                out["green"] = max(gs, key=lambda g: Polygon(g["poly"]).area)["poly"]
        except Exception:
            pass
    return out


def _families(conn, cids):
    """The unhoused souls grouped into households: MARRIED_TO and IS_PARENT_OF among them (a
    union-find). Largest family first, then by first id."""
    parent = {c: c for c in cids}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    if cids:
        for q in ("MATCH (a:Character)-[:MARRIED_TO]->(b:Character) WHERE a.id IN $ids AND b.id IN $ids "
                  "RETURN a.id, b.id ORDER BY a.id, b.id",
                  "MATCH (a:Character)-[:IS_PARENT_OF]->(b:Character) WHERE a.id IN $ids AND b.id IN $ids "
                  "RETURN a.id, b.id ORDER BY a.id, b.id"):
            for a, b in _rows(conn, q, {"ids": list(cids)}):
                ra, rb = find(a), find(b)
                if ra != rb:
                    parent[max(ra, rb)] = min(ra, rb)
    groups = {}
    for c in sorted(cids):
        groups.setdefault(find(c), []).append(c)
    return sorted(groups.values(), key=lambda g: (-len(g), g[0]))


def _move(conn, cid, node):
    """A soul's move: the bed let go, home and LOCATED_IN to `node` (the writes faith_policy._relocate
    and seekers._settle make; a household is seated, or made unhoused, with them)."""
    conn.execute("MATCH (c:Character {id: $c})-[r:SLEEPS_AT]->(:LocationNode) DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $h", {"c": cid, "h": node})
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                 {"c": cid, "l": node})


def _seat(conn, structure_id, cids):
    """A household takes a house: each soul's home and place, then rooms and SLEEPS_AT as any household
    is seated (sleep_assign.ensure_sleep_assignments)."""
    from db.sleep_assign import ensure_sleep_assignments
    for c in cids:
        _move(conn, c, structure_id)
    ensure_sleep_assignments(conn, structure_id)


def _mark_structure(conn, structure_id, state):
    """A Structure on a fallen or burnt plot is marked on its own blob (`plot_state`): nothing deletes a
    node other things reference. state None / 'built' / 'empty' clears the mark (rebuilt)."""
    if not structure_id:
        return
    rows = _rows(conn, "MATCH (b:LocationNode {id: $id}) RETURN b.blob", {"id": structure_id})
    if not rows:
        return
    try:
        b = json.loads(rows[0][0]) if rows[0][0] else {}
    except (TypeError, ValueError):
        b = {}
    if not isinstance(b, dict):
        b = {}
    if state in ("fallen", "burnt"):
        b["plot_state"] = state
    elif "plot_state" in b:
        b.pop("plot_state", None)
    else:
        return
    conn.execute("MATCH (b:LocationNode {id: $id}) SET b.blob = $b", {"id": structure_id, "b": json.dumps(b)})


# ----------------------------------------------------------------------------------------
# the burning: ONE function, the ravaging host's and the raid's (P9, PLAN_D U1)
# ----------------------------------------------------------------------------------------
def _burn_houses(conn, sid, plots, res, n, d_ord, spare_player=False):
    """Burn up to `n` of place `sid`'s standing houses (built or empty), from the EDGE inward (highest
    `founded` first; the ravaging pass's own order, lifted out of _Town._fire unchanged). `plots`: anything
    with `.houses`, `.state(h)` and `.set(h, state)` (a _Town in its month, or raid_burn's _Plots). `res`:
    {structure id: {souls}} (_residents) - the burnt structures are popped from it. Each house's Structure is
    marked burnt (nothing deleted), its plot set burnt, and its living, non-Player residents made unhoused (on
    the place's node, no bed: the existing camp), registered by note_unhoused; a visitor merely LOCATED_IN the
    house keeps their own home (as in a fallen house, LOCATED_IN is left untouched). Each soul is a resident of
    at most one slot (home_id first). `spare_player`: a house with the lord in it is passed over (a raid never
    burns the roof over his head); the ravaging pass leaves it False.
    -> {"slots": [house slots burnt], "homeless": [cids], "by_slot": {slot index: [cids that lived there]}}."""
    alive = [h for h in plots.houses if plots.state(h) in ("built", "empty")]
    out = {"slots": [], "homeless": [], "by_slot": {}}
    if not alive or n <= 0:
        return out
    player = set()
    player_in = set()
    if spare_player:
        player = {r[0] for r in _rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")}
        if player:
            pids = sorted(player)
            for q in ("MATCH (s:LocationNode {id: $sid})-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-(c:Character) "
                      "WHERE b.type = 'Structure' AND c.id IN $ids RETURN b.id",
                      "MATCH (s:LocationNode {id: $sid})-[:CONTAINS]->(b:LocationNode)-[:CONTAINS]->(:LocationNode)"
                      "<-[:LOCATED_IN]-(c:Character) "
                      "WHERE b.type = 'Structure' AND c.id IN $ids RETURN b.id"):
                player_in.update(r[0] for r in _rows(conn, q, {"sid": sid, "ids": pids}))
    counts = {}
    for stid, cs in (res or {}).items():
        if stid:
            for c in cs or ():
                counts[c] = counts.get(c, 0) + 1
    dups = sorted(c for c, k in counts.items() if k > 1)
    home_pref = {}
    if dups:
        for cid, hid in _rows(conn, "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, coalesce(c.home_id, '')",
                              {"ids": dups}):
            if hid and cid in (res.get(hid) or ()):
                home_pref[cid] = hid
    seen_souls = set()
    homeless = []
    for h in sorted(alive, key=lambda h: (-h["founded"], h["i"])):
        if len(out["slots"]) >= n:
            break
        stid = h["structure_id"]
        raw_living = sorted(res.get(stid) or ()) if stid else []
        if player and ((stid and stid in player_in) or (player & set(raw_living))):
            continue
        living = [c for c in raw_living
                  if c not in seen_souls and (c not in home_pref or home_pref[c] == stid)]
        seen_souls.update(living)
        if stid:
            homeless.extend(living)
            _mark_structure(conn, stid, "burnt")
        plots.set(h, "burnt")
        out["slots"].append(h)
        out["by_slot"][h["i"]] = list(living)
    if homeless:
        homeless = sorted(r[0] for r in _rows(
            conn, "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false "
                  "AND NOT 'Player' IN c.roles RETURN c.id",
            {"ids": homeless}))               # the lord, if he lodged there, is not made a refugee
        for c in homeless:
            _move(conn, c, sid)
        note_unhoused(conn, sid, homeless, d_ord)
    if res:
        for h in out["slots"]:
            if h["structure_id"]:
                res.pop(h["structure_id"], None)
    out["homeless"] = homeless
    keep = set(homeless)
    for i in out["by_slot"]:
        out["by_slot"][i] = [c for c in out["by_slot"][i] if c in keep]
    return out


def _dedupe_rebuild(conn, sid, houses, blob=None):
    """A household burnt out twice keeps one rebuild record per slot it lived in; each slot's `fam`
    holds only its own household (never a family already claimed by an earlier rebuild record or
    already brought home to another rebuilt house)."""
    if blob is not None and not (blob.get(BLOB_REBUILD) if isinstance(blob, dict) else None):
        return blob
    b = _blob(conn, sid)
    rb = b.get(BLOB_REBUILD)
    if not isinstance(rb, dict) or not rb:
        return b
    by_i = {int(h["i"]): str(h.get("structure_id") or "") for h in (houses or ())}
    burnt = b.get(BLOB_BURNT)
    burnt = burnt if isinstance(burnt, dict) else {}
    claimed = set()
    new_rb = {}
    changed = False
    ordered = sorted(
        enumerate(rb.items()),
        key=lambda t: (int((t[1][1] or {}).get("start") or 0) if isinstance(t[1][1], dict) else 0, t[0]),
    )
    for _pos, (k, e) in ordered:
        if not isinstance(e, dict):
            new_rb[k] = e
            continue
        try:
            stid = by_i.get(int(k), "")
        except (TypeError, ValueError):
            stid = ""
        fam = list(e.get("fam") or [])
        kept = []
        for c in fam:
            if c in claimed:
                continue
            rec = burnt.get(c)
            if isinstance(rec, dict) and rec.get("refuge") == "home":
                where = str(rec.get("where") or "")
                if where and where != stid:
                    continue
            kept.append(c)
            claimed.add(c)
        if kept != fam:
            e = dict(e, fam=kept)
            changed = True
        new_rb[k] = e
    if changed:
        b = dict(b)
        b[BLOB_REBUILD] = {k: new_rb[k] for k in rb}
        _set_blob(conn, sid, b)
    return b


# ----------------------------------------------------------------------------------------
# prosperity
# ----------------------------------------------------------------------------------------
def _county_facts(econ_st, cid):
    """(people now, band, folk prosperity, ravaged week) of the county; neutral when the economy keeps no
    record of it (an unseeded world, a probe): enough, at the reserve, never ravaged."""
    from db import econ
    c = ((econ_st or {}).get("counties") or {}).get(cid) if cid else None
    if not isinstance(c, dict):
        return 0, "enough", 1.0, 0
    return (econ.folk_people(econ_st, cid), str(c.get("band") or "enough"), float(econ.prosperity(econ_st, cid)),
            int(c.get("ravaged_week") or 0))


def _county_has_record(econ_st, cid):
    """True when the economy keeps a record of county `cid` (a stub or an unseeded world does not)."""
    return bool(cid) and isinstance(((econ_st or {}).get("counties") or {}).get(cid), dict)


def _month_context(conn, econ_st, d_ord):
    """County and realm inputs read ONCE per month_step (never per town): County -> Count TitleNode,
    County road banditry, besieged or occupied counties, active sea ports, blockaded counties, and
    the Michaelmas reeve-choosing ledger."""
    county_title = {}
    title_county = {}
    non_count = []
    try:
        for tid, tier, lid, ltype in _rows(
            conn,
            "MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(l:LocationNode) "
            "RETURN t.id, t.tier, l.id, l.type ORDER BY t.id, l.id",
        ):
            tid_s, lid_s = str(tid), str(lid)
            if str(ltype or "") == "County":
                title_county.setdefault(tid_s, lid_s)
                if str(tier or "") == "Count":
                    county_title.setdefault(lid_s, tid_s)
            else:
                non_count.append(tid_s)
    except Exception:
        pass
    county_banditry = {}
    county_works = {}
    try:
        for cid, raw in _rows(
            conn,
            "MATCH (c:LocationNode) WHERE c.type = 'County' "
            "RETURN c.id, c.blob ORDER BY c.id",
        ):
            try:
                cb = json.loads(raw) if raw else {}
            except (TypeError, ValueError):
                cb = {}
            cb_d = cb if isinstance(cb, dict) else {}
            county_banditry[str(cid)] = finance_roads.banditry_of(cb_d)
            county_works[str(cid)] = finance_works.works_of(cb_d)["built"]
    except Exception:
        pass
    sieged_counties = set()
    need_realm_seat = []
    occ_titles = []
    try:
        for (gtid,) in _rows(
            conn,
            "MATCH (g:TitleNode)-[:OCCUPIED_BY]->(:TitleNode) "
            "RETURN DISTINCT g.id ORDER BY g.id",
        ):
            ts = str(gtid)
            occ_titles.append(ts)
            if ts not in title_county and ts in non_count:
                need_realm_seat.append(ts)
    except Exception:
        pass
    siege_targets = []
    try:
        from db import war_engine
        for w in war_engine.active_wars(conn):
            sg = war_engine.siege_state(w)
            if not sg or sg.get("fallen_day"):
                continue
            if int(sg.get("invest_day") or 0) > int(d_ord):
                continue
            sloc = str(sg.get("target_loc") or "")
            stitle = str(sg.get("target_title") or w.get("goal_title") or "")
            siege_targets.append((sloc, stitle))
            if stitle and stitle not in title_county and stitle in non_count:
                need_realm_seat.append(stitle)
    except Exception:
        pass
    if need_realm_seat:
        try:
            from db import manpower
            for ts, scid in (manpower.realm_seat_counties(conn, sorted(set(need_realm_seat))) or {}).items():
                if scid:
                    title_county.setdefault(str(ts), str(scid))
        except Exception:
            pass
    for ts in occ_titles:
        scid = title_county.get(ts)
        if scid:
            sieged_counties.add(scid)
    if siege_targets:
        try:
            from db import war_engine
            for sloc, stitle in siege_targets:
                scid = (war_engine._county_of(conn, sloc) if sloc else None) or title_county.get(stitle) or ""
                if scid:
                    sieged_counties.add(str(scid))
        except Exception:
            pass
    ports = set()
    try:
        from db import sea_lanes
        ports = set(sea_lanes.ports(conn) or ())
    except Exception:
        pass
    reeve_choices = {}
    try:
        from db import reeve_choosing
        reeve_choices = reeve_choosing.load(conn)
    except Exception:
        pass
    blockade = {str(x) for x in ((econ_st or {}).get("blockade") or ()) if x}
    return {
        "county_title": county_title,
        "county_banditry": county_banditry,
        "county_works": county_works,
        "sieged_counties": sieged_counties,
        "ports": ports,
        "reeve_choices": reeve_choices,
        "blockade": blockade,
    }


class _Town:
    """One settlement's month: its houses, what the county says, and the writes it makes."""

    def __init__(self, conn, sid, typ, name, blob, cid, econ_st, rec, d_ord, fin_state=None, ctx=None,
                 fortune_writes=None, layout_budget=None):
        self._layout_budget = layout_budget
        self.conn, self.sid, self.typ, self.name, self.blob, self.cid = conn, sid, typ, name, blob, cid
        self.econ_st = econ_st
        self.fin_state = fin_state
        self._ctx = ctx
        self._fortune_writes = fortune_writes
        self._blob_stale = False
        self.rec, self.d_ord, self.wk = rec, int(d_ord), int(d_ord) // 7
        self.people, self.band, self.folk, self.rw = _county_facts(econ_st, cid)
        self.out = {"emptied": 0, "filled": 0, "built": 0, "fell": 0, "burnt": 0, "housed": 0, "settled": 0}
        self.houses = []
        self.states = {}
        self.changes = {}
        self._fortune = None
        self._prosper = None
        self.raised = False
        self.res = {}
        self.recs = {}
        self.families = []

    def _context(self):
        if self._ctx is None:
            self._ctx = _month_context(self.conn, self.econ_st, self.d_ord)
        return self._ctx

    # ---- state
    def state(self, h):
        return self.changes.get(h["i"]) or self.states.get(h["i"]) or h["state"]

    def since(self, h):
        rec = self.recs.get(h["i"]) or {}
        return int(rec.get("since") if rec.get("since") is not None else self.d_ord)

    def set(self, h, st):
        self.changes[h["i"]] = st

    def flush(self, stamp_fortune=False):
        """Write the month's plot changes (blob, then the layout file) and, at month's end, stamp
        `blob['fortune']` in the same monthly write path (outside any transaction, under the guard)."""
        if self.changes:
            # the `since` of a record is the day it took the state
            town_plots.set_plot_states(self.conn, self.sid, self.changes, since=self.d_ord)
            self.changes = {}
            b_now = _blob(self.conn, self.sid)
            self.recs = town_plots.states_of_blob(b_now)
            self.states = {i: r["state"] for i, r in self.recs.items()}
            self.blob = b_now
            self._blob_stale = False
        if stamp_fortune:
            ok, _s = self.prospering()
            if self._fortune is not None:
                f_state, f_reasons = self._fortune
            else:
                f_state, f_reasons = (FORTUNE_THRIVING if ok else FORTUNE_FAILING), []
            f_rec = {"state": f_state, "reasons": list(f_reasons), "day": self.d_ord}
            if self._fortune_writes is not None:
                b = _blob(self.conn, self.sid) if self._blob_stale else dict(self.blob)
                self._blob_stale = False
                if b.get(BLOB_FORTUNE) != f_rec:
                    b[BLOB_FORTUNE] = f_rec
                    self._fortune_writes[self.sid] = json.dumps(b)
                self.blob = b
            else:
                with town_plots._guard():
                    b = _blob(self.conn, self.sid)
                    self._blob_stale = False
                    if b.get(BLOB_FORTUNE) != f_rec:
                        b[BLOB_FORTUNE] = f_rec
                        _set_blob(self.conn, self.sid, b)
                    self.blob = b

    # ---- measures
    def fortune(self):
        """(state, reasons) for this v2 place: THRIVING / HOLDING / FAILING and short reason keys."""
        if self._fortune is None:
            self.prospering()
        return self._fortune

    def prospering(self):
        """(prospering?, strength 1..2). Computed once a month from the place's fortune."""
        if self._prosper is not None:
            return self._prosper
        from db import council_intel, econ_step
        ctx = self._context()
        reasons = []
        base_fail = False

        # 1. FED: county food band (enough/plenty fed; lean holds; dearth/famine fails; missing -> enough)
        if self.band in FED_FAIL_BANDS:
            fed_good = False
            base_fail = True
            reasons.append("hungry")
        elif self.band in FED_HOLD_BANDS:
            fed_good = False
            reasons.append("lean")
        else:
            fed_good = True
            reasons.append("fed")

        # 2. CONTENT: county unrest (keyed by Count TitleNode id) + riot tax flight (keyed by county id)
        fin = self.fin_state if isinstance(self.fin_state, dict) else {}
        tid = ctx["county_title"].get(self.cid, "") if self.cid else ""
        unrest_val = int((fin.get("unrest") or {}).get(tid, 0) or 0) if tid else 0
        uband = council_intel.unrest_band(unrest_val)
        flight_until = int((fin.get("flight_until") or {}).get(self.cid, 0) or 0) if self.cid else 0
        in_flight = flight_until > self.d_ord
        if in_flight or uband == "riot":
            content_good = False
            base_fail = True
            reasons.append("riot")
        elif uband in CONTENT_FAIL_BANDS:
            content_good = False
            base_fail = True
            reasons.append(uband)
        elif uband in CONTENT_HOLD_BANDS:
            content_good = False
            reasons.append("grumbling")
        else:
            content_good = True
            reasons.append("quiet")

        # 3. MEANS: folk purse + raised-town commoners' purses/souls + comforts met (wants_status)
        purse_ok = self.folk >= FOLK_PROSPER_FLOOR
        if purse_ok and self.raised:
            try:
                # the town's own purses (town_liberties) when they speak; but a placeholder town's
                # commoners hold no coin yet (measured: 50 souls, mean purse 0 on the testbed), and a
                # measure that is never met would only let raised towns decay. So the purses OR a
                # town's worth of living commoners, on top of the county's means checked above.
                pr = town_liberties.prosperity(self.conn, self.sid)
                purse_ok = bool(town_liberties.is_prosperous(pr)
                                or int(pr.get("souls") or 0) >= town_liberties.PROSPER_MIN_SOULS)
            except Exception:
                purse_ok = False
        c_rec = ((self.econ_st or {}).get("counties") or {}).get(self.cid) if self.cid else None
        if not purse_ok:
            means_good = False
            base_fail = True
            reasons.append("poor")
        elif isinstance(c_rec, dict) and "wm_hist" in c_rec:
            ws = econ_step.wants_status(c_rec)
            comforts_ok = bool((ws.get("comforts") or {}).get("met"))
            means_good = comforts_ok
            reasons.append("purse")
            reasons.append("comforts" if comforts_ok else "no_comforts")
        else:
            means_good = True
            reasons.append("purse")

        # 4. SAFE: no ravaging this quarter; banditry below marshal warning; county not besieged/occupied
        if self.rw and self.wk - self.rw <= RAVAGE_QUIET_WEEKS:
            base_fail = True
            reasons.append("ravaged")
        banditry = ctx["county_banditry"].get(self.cid, finance_roads.NEUTRAL) if self.cid else finance_roads.NEUTRAL
        if banditry >= BANDITRY_WARN_AT:
            base_fail = True
            reasons.append("bandits")
        if self.cid and self.cid in ctx["sieged_counties"]:
            base_fail = True
            reasons.append("siege")

        # Per-town LEAN: TRADE (+1 step) and KNOCKS (-1 step each while it lasts)
        trade_reasons = []
        knock_reasons = []
        try:
            # Pure read via town_liberties (town_fair.fair_held calls ensure_synced -> deal_county,
            # which would write v1 blobs too): evict _PLACE[sid] when the blob's liberties moved.
            cached = town_liberties._PLACE.get(self.sid)
            if isinstance(cached, dict):
                b_lib = self.blob.get("liberties")
                b_lib = b_lib if isinstance(b_lib, dict) else None
                b_ref = self.blob.get("liberties_refused")
                b_ref = b_ref if isinstance(b_ref, dict) else {}
                if (cached.get("type") != self.typ
                        or cached.get("lib") != b_lib
                        or cached.get("refused") != b_ref):
                    town_liberties._PLACE.pop(self.sid, None)
            if town_liberties.held(self.conn, self.sid, "market"):
                trade_reasons.append("market")
            if town_liberties.held(self.conn, self.sid, "fair"):
                trade_reasons.append("fair")
            for lk in town_liberties.KEYS:
                if not town_liberties.held(self.conn, self.sid, lk):
                    rd = town_liberties.refused_day(self.conn, self.sid, lk)
                    if rd > 0 and 0 <= self.d_ord - rd <= LIBERTY_REFUSAL_DAYS:
                        knock_reasons.append("refused_liberty")
                        break
        except Exception:
            pass

        st = self.blob.get("setting")
        if isinstance(st, dict):
            if st.get("kings_road") in KINGS_ROAD_VALUES:
                trade_reasons.append("trade_road")
            rv = st.get("river")
            if isinstance(rv, dict):
                r_dist = rv.get("dist")
                if bool(rv.get("through")) or (r_dist is not None and float(r_dist) <= RIVER_TRADE_DIST):
                    trade_reasons.append("river")
            co = st.get("coast")
            if isinstance(co, dict) and not co.get("lake"):
                c_dist = co.get("dist")
                if c_dist is not None and float(c_dist) <= COAST_TRADE_DIST:
                    trade_reasons.append("coast")

        merchants = [m for m in (((self.econ_st or {}).get("merchants") or {}).get(self.sid) or []) if m]
        if len(merchants) >= HOME_MERCHANTS_MIN:
            trade_reasons.append("merchants")

        if self.sid in ctx["ports"]:
            if self.cid and self.cid in ctx["blockade"]:
                knock_reasons.append("blockade")
            else:
                trade_reasons.append("port")

        rc_entry = ctx["reeve_choices"].get(self.sid)
        if (isinstance(rc_entry, dict)
                and rc_entry.get("state") == "overruled"
                and not rc_entry.get("lord_names")):
            od = int(rc_entry.get("answered_day") or rc_entry.get("day") or 0)
            if od > 0 and 0 <= self.d_ord - od <= REEVE_OVERRULE_DAYS:
                knock_reasons.append("reeve_overruled")

        burnt_raw = self.blob.get(BLOB_BURNT)
        if isinstance(burnt_raw, dict) and burnt_raw:
            fresh_burnt = _blob(self.conn, self.sid).get(BLOB_BURNT)
            reg = fresh_burnt if isinstance(fresh_burnt, dict) else burnt_raw
            sheltering = sorted(
                c for c, r in reg.items()
                if c and isinstance(r, dict) and r.get("refuge") in BURNT_SHELTERING_REFUGES
            )
            if sheltering:
                dead = {
                    r[0] for r in _rows(
                        self.conn,
                        "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = true "
                        "RETURN c.id ORDER BY c.id",
                        {"ids": sheltering},
                    )
                }
                if any(c not in dead for c in sheltering):
                    knock_reasons.append("burnt_quarter")

        built_works = (ctx.get("county_works") or {}).get(self.cid) if self.cid else None
        if self.sid and isinstance(built_works, dict) and any(
            isinstance(ent, dict)
            and self.sid in (ent.get("place_ids") or [ent.get("place_id")])    # every town it stands in (H6)
            and int(100 if ent.get("condition") is None else ent.get("condition")) <= 0
            for ent in built_works.values()
        ):
            knock_reasons.append("works_ruin")

        reasons.extend(trade_reasons)
        reasons.extend(knock_reasons)

        if base_fail:
            state = FORTUNE_FAILING
        else:
            step = 2 if (fed_good and content_good and means_good) else 1
            if trade_reasons:
                step = min(2, step + TRADE_STEP)
            if knock_reasons:
                step = max(0, step - KNOCK_STEP * len(knock_reasons))
            state = FORTUNE_STEPS[step]

        self._fortune = (state, reasons)
        ok = state != FORTUNE_FAILING
        if state == FORTUNE_FAILING:
            strength = FAILING_STRENGTH
        elif state == FORTUNE_HOLDING:
            strength = HOLDING_STRENGTH
        else:
            strength = HOLDING_STRENGTH + max(0.0, min(THRIVING_EXTRA_MAX, self.folk - FOLK_PROSPER_FLOOR))
        self._prosper = (ok, strength)
        return self._prosper

    def carry(self, key, x):
        """x + the carried fraction -> whole units now; the rest carried."""
        rem = self.rec.setdefault("rem", {})
        t = float(x) + float(rem.get(key) or 0.0)
        n = int(math.floor(t + 1e-9))
        rem[key] = round(t - n, 6)
        return n

    def drop_carry(self, key):
        self.rec.setdefault("rem", {})[key] = 0.0

    # ---- the month
    def run(self):
        conn = self.conn
        # (no budget = unlimited: a tally all the same, so a draw is seen whichever it is)
        bud = self._layout_budget if self._layout_budget is not None else {
            "left": 1 << 30, "drawn": 0, "deferred": 0}
        drawn0 = bud["drawn"]
        houses = _house_slots(conn, self.sid, bud)
        if bud["drawn"] != drawn0:
            self._blob_stale = True      # a layout was drawn just now: the draw may have written the blob
        if not houses:
            # A town with no houses read this month (a seat waiting for its castle, a draw put off by
            # LAYOUT_DRAW_CAP) still keeps its month like a drawn one would: a ravaging of its county
            # now is marked seen (else _fire burns its houses for it years later, in peace), and the
            # folk it began with are the county's now, not whatever they are the month it is drawn.
            if self.rw and self.rw > int(self.rec.get("rw_seen") or 0):
                self.rec["rw_seen"] = self.rw
            if "ref_people" not in self.rec and self.people:
                self.rec["ref_people"] = max(1, int(self.people))
            # (nothing was written here: self.blob is still the blob read at the month's start)
            self.flush(stamp_fortune=True)
            return self.out
        self.houses = houses
        self.recs = town_plots.states_of_blob(self.blob)
        self.states = {i: r["state"] for i, r in self.recs.items()}
        self.raised = any(h["structure_id"] for h in houses)
        if "ref_people" not in self.rec:
            self.rec["ref_people"] = max(1, int(self.people))
        if "ref_houses" not in self.rec:
            # the houses it began with: built and empty (as ever) plus burnt (a raid before the first
            # growth month may have burnt some of them: they still count)
            self.rec["ref_houses"] = max(1, sum(1 for h in houses if self.state(h) in ("built", "empty", "burnt")))
        if self.raised:
            self.res = _residents(conn, self.sid)
        self._reconcile()
        self._fire()
        self._rebuild()
        self._drift()
        self._house_the_unhoused()
        self._settlers()
        self._decay()
        self.flush(stamp_fortune=True)
        return self.out

    def _linked(self, h):
        return bool(h["structure_id"])

    # A
    def _reconcile(self):
        # A house is `empty` only once this pass has SEEN somebody living in it: a Structure the raise has
        # laid and not yet peopled (generate_on_demand.raise_town people the buildings in steps, nearest the
        # gate first) is not an emptied house, and the raise's own backfill is left to people it.
        seen = set(self.rec.setdefault("seen", []))
        for h in self.houses:
            if not self._linked(h):
                continue
            st = self.state(h)
            key = "%08x" % (zlib.crc32(h["structure_id"].encode("utf-8")) & 0xFFFFFFFF)
            lived = bool(self.res.get(h["structure_id"]))
            if lived:
                seen.add(key)
            if st == "built" and not lived and key in seen:
                self.set(h, "empty")
                self.out["emptied"] += 1
            elif st == "empty" and lived:
                self.set(h, "built")
                self.out["filled"] += 1
        self.rec["seen"] = sorted(seen)

    # G
    def _fire(self):
        rw = self.rw
        if not rw or rw <= int(self.rec.get("rw_seen") or 0):
            return
        self.rec["rw_seen"] = rw
        alive = [h for h in self.houses if self.state(h) in ("built", "empty")]
        if not alive:
            return
        n = max(1, self.carry("burn", len(alive) * BURN_SHARE))
        got = _burn_houses(self.conn, self.sid, self, self.res, n, self.d_ord)
        self.out["burnt"] += len(got["slots"])
        if got["homeless"]:
            self.blob = _blob(self.conn, self.sid)
            self._blob_stale = False
        if got["slots"]:
            from db import raid_burn
            raid_burn.aftermath(self.conn, self.sid, self, got, self.d_ord, cause="ravage", county=self.cid,
                                name=self.name)
            self.blob = _dedupe_rebuild(self.conn, self.sid, self.houses)
            self._blob_stale = False

    # G2: the burnt are rebuilt by their own record (db/raid_burn)
    def _rebuild(self):
        from db import raid_burn
        # The same guard rebuild_step opens with: no rebuild record, no burnt-out registry, no stranded
        # letters, no burnt plot -> dedupe and rebuild_step both do nothing and self.blob (fresh since
        # _fire, which re-reads whenever it wrote) is still the DB's. Never skip on a stale blob:
        # a stale one is read again first, so the guard and the two steps below see the DB's.
        if self._blob_stale:
            self.blob = _blob(self.conn, self.sid)
            self._blob_stale = False
        b = self.blob
        if (isinstance(b, dict)
                and not (b.get(BLOB_REBUILD) or b.get(BLOB_BURNT) or b.get(BLOB_LETTERS))
                and not any(self.state(h) == "burnt" for h in self.houses)):
            return
        self.blob = _dedupe_rebuild(self.conn, self.sid, self.houses, self.blob)
        raid_burn.rebuild_step(self.conn, self, self.d_ord)
        self.blob = _blob(self.conn, self.sid)
        self._blob_stale = False

    # B
    def _target(self):
        return self.rec["ref_houses"] * (float(self.people) / float(self.rec["ref_people"])) if self.people else \
            float(self.rec["ref_houses"])

    def _occupied(self):
        return sum(1 for h in self.houses if self.state(h) == "built")

    def _drift(self):
        if not self.people:
            return
        gap = self._occupied() - self._target()
        if gap < 1.0:
            self.drop_carry("leave")
            return
        n = self.carry("leave", gap * LEAVE_SHARE)
        for h in sorted((h for h in self.houses if self.state(h) == "built" and not self._linked(h)),
                        key=lambda h: (-h["founded"], h["i"]))[:n]:
            self.set(h, "empty")
            self.out["emptied"] += 1

    # C
    def _empties(self, linked=None):
        out = [h for h in self.houses if self.state(h) == "empty" and (linked is None or self._linked(h) == linked)]
        return sorted(out, key=lambda h: (h["founded"], h["i"]))

    def _house_the_unhoused(self):
        if self._blob_stale:                  # something wrote the blob since it was last read
            self.blob = _blob(self.conn, self.sid)
            self._blob_stale = False
        if not self.blob.get(BLOB_UNHOUSED):  # nobody registered homeless: unhoused() is [] without a read
            self.families = []
            return
        cids = unhoused(self.conn, self.sid, self.blob)
        self.families = _families(self.conn, cids) if cids else []
        if not self.families:
            return
        empties = self._empties(linked=True)
        big = ("Big House", "Large Farm House")
        for fam in list(self.families):
            if not empties:
                break
            pick = next((h for h in empties if h["name"] in big), None) if len(fam) >= 5 else None
            pick = pick or empties[0]
            empties.remove(pick)
            _seat(self.conn, pick["structure_id"], fam)
            self.set(pick, "built")
            self.families.remove(fam)
            self.out["housed"] += len(fam)
            _forget_unhoused(self.conn, self.sid, fam)
            from db import raid_burn
            raid_burn.note_refuge(self.conn, self.sid, fam, "empty", pick["structure_id"])
            self._blob_stale = True

    # D + E
    def _settlers(self):
        ok, strength = self.prospering()
        waiting = len(self.families)
        if not ok:
            self.drop_carry("settle")
            self.drop_carry("build")
            return
        # D: the county holds more folk than the town houses
        short = self._target() - self._occupied() - waiting if self.people else 0.0
        n_set = self.carry("settle", short * SETTLE_SHARE * strength) if short >= 1.0 else 0
        if short < 1.0:
            self.drop_carry("settle")
        if not SETTLERS_MINT:
            n_set = 0                                   # R15: no stranger household is minted (migration epic)
            self.drop_carry("settle")
        newcomers = []                                  # households to be seated: ("real", family) | ("new", None)
        for fam in (self.families if self.raised else []):    # souls are seated only in a raised town's Structures
            newcomers.append(("real", fam))
        for _ in range(n_set):
            newcomers.append(("new", None))
        if not newcomers:
            self.drop_carry("build")
            return
        # the settlers go into an empty house first; the waiting families had theirs in C
        empties = self._empties()
        leftover = []
        for kind, fam in newcomers:
            if kind == "new" and empties:
                self._place(empties.pop(0), kind, fam)
            else:
                leftover.append((kind, fam))
        if not leftover:
            self.drop_carry("build")
            return
        # E: the next plots by `founded`, at the rate the need and the means allow
        n_build = min(len(leftover), self.carry("build", len(leftover) * BUILD_SHARE * strength))
        cands = self._build_candidates()
        for (kind, fam), h in zip(leftover[:n_build], cands):
            self._build(h)
            self._place(h, kind, fam, built=True)

    def _build_candidates(self):
        out = []
        for h in self.houses:
            st = self.state(h)
            if st == "spare":
                out.append(h)
            elif st in REBUILD_AFTER_DAYS and self.d_ord - self.since(h) >= REBUILD_AFTER_DAYS[st]:
                out.append(h)
        return sorted(out, key=lambda h: (h["founded"], h["i"]))

    def _build(self, h):
        """The plot becomes a house: its state first (the gate of every door), then, on a raised town, its
        Structure - minted through the door a clicked lot uses, raised EMPTY; a fallen or burnt house is
        the same Structure raised again."""
        was = self.state(h)
        self.set(h, "built")
        self.flush()
        self.out["built"] += 1
        if not self.raised:
            return
        if h["structure_id"]:
            _mark_structure(self.conn, h["structure_id"], "built")
            return
        from db import generate_on_demand as god
        # A save holds the generation lock while it waits out the writers - this day-pass step
        # among them (bugs-1121b A2, review C1): giving it up at once, not after 5 s, lets the save
        # finish inside its 8 s; the plot stays as it was and builds on a later day.
        try:
            import world_manager
            saving = world_manager.maintenance.is_set()
        except Exception:
            saving = False
        lock = None if saving else _gen_lock()
        got = (not saving) and (lock.acquire(timeout=5) if lock is not None else True)
        if not got:
            self.set(h, was)
            self.flush()
            self.out["built"] -= 1
            raise RuntimeError("generation lock busy")
        try:
            try:
                sid, _gen = god.materialize_single_lot(self.conn, self.sid, h["i"], populate=False)
            except Exception:
                self.set(h, was)
                self.flush()
                self.out["built"] -= 1
                raise
            h["structure_id"] = sid
            self._blob_stale = True
        finally:
            if lock is not None:
                lock.release()

    def _place(self, h, kind, fam, built=False):
        """A household into house `h`: the waiting family seated by its own souls; a settler household
        minted as any placeholder household is (seeded by the house and the month)."""
        if not built:
            self.set(h, "built")
            self.out["filled"] += 1
        if kind == "real":
            if h["structure_id"]:
                _seat(self.conn, h["structure_id"], fam)
                _forget_unhoused(self.conn, self.sid, fam)
                self._blob_stale = True
            self.out["housed"] += len(fam)
            if fam in self.families:
                self.families.remove(fam)
            return
        self.out["settled"] += 1
        if not h["structure_id"]:
            return                                      # unraised: the house is raised with its people
        from db import generate_on_demand as god
        god._populate_structure(self.conn, h["structure_id"], "Residential", h["name"], god._current_game_date(self.conn),
                                seed_key=f"{h['structure_id']}|settle|{self.d_ord // 30}")

    # F
    def _decay(self):
        ok, _s = self.prospering() if any(self.state(h) == "empty" for h in self.houses) else (True, 0.0)
        if ok:
            self.drop_carry("fall")
            return
        old = [h for h in self.houses if self.state(h) == "empty"
               and self.d_ord - self.since(h) >= FALL_AFTER_DAYS]
        if not old:
            self.drop_carry("fall")
            return
        n = self.carry("fall", len(old) * FALL_SHARE)
        for h in sorted(old, key=lambda h: (self.since(h), -h["founded"], h["i"]))[:n]:
            if h["structure_id"]:
                _mark_structure(self.conn, h["structure_id"], "fallen")
            self.set(h, "fallen")
            self.out["fell"] += 1


def _gen_lock():
    try:
        import world_api
        return world_api._generation_lock
    except Exception:
        return None


# ----------------------------------------------------------------------------------------
# the monthly door
# ----------------------------------------------------------------------------------------
def month_step(conn, econ_st, mst, fin_state, d, only=None):
    """Once a month (idempotent on the month number kept in fin_state['town_growth']['m']): every v2
    place's houses. -> {sid: {"emptied", "filled", "built", "fell", "burnt", "housed", "settled"}} for
    the places where anything moved. `econ_st` / `fin_state` are the pass's own dicts (it saves them).
    `only`: a set of place ids to run (a probe's or a bench's own scenario; the game passes none)."""
    d_ord = d.toordinal() if hasattr(d, "toordinal") else int(d)
    month = d_ord // 30
    box = fin_state.setdefault(KEY, {}) if isinstance(fin_state, dict) else {}
    if int(box.get("m") or -1) >= month:
        return {}
    box["m"] = month
    towns = box.setdefault("towns", {})
    moved = {}
    # P10: a month's instalment on every town's loan - a v1 Settlement's as well as a v2 one's (the wall
    # order can fall on either); repay_town_debt is idempotent per month on the town itself
    from db import town_liberties
    for (dsid,) in _rows(conn, "MATCH (s:LocationNode) WHERE s.type = 'Settlement' "
                               "AND s.blob CONTAINS '\"town_debt\"' RETURN s.id ORDER BY s.id"):
        if only is not None and dsid not in only:
            continue
        try:
            town_liberties.repay_town_debt(conn, dsid, d_ord)
        except Exception as exc:
            print(f"[town_growth] {dsid} debt repayment skipped: {exc}")
    places = [
        p for p in _v2_places(conn)
        if only is None or p[0] in only
    ]
    if not places:
        return moved
    ctx = _month_context(conn, econ_st, d_ord)
    fortune_writes = {}
    budget = {"left": LAYOUT_DRAW_CAP, "drawn": 0, "deferred": 0} if only is None else None
    for sid, typ, name, blob, cid in places:
        rec = towns.setdefault(sid, {})
        try:
            t = _Town(conn, sid, typ, name, blob, cid, econ_st, rec, d_ord,
                      fin_state=fin_state, ctx=ctx, fortune_writes=fortune_writes,
                      layout_budget=budget)
            out = t.run()
        except Exception as exc:
            print(f"[town_growth] {sid} skipped: {exc}")
            continue
        post_blob = _blob(conn, sid) if t._blob_stale else t.blob
        camp_n = len(unhoused(conn, sid, post_blob)) if post_blob.get(BLOB_UNHOUSED) else 0
        prev = rec.get("news") if isinstance(rec.get("news"), dict) else {}
        prev_m = int(prev.get("month") if prev.get("month") is not None else -2)
        same = prev_m == month
        burnt_n = (int(prev.get("burnt") or 0) if same else 0) + out["burnt"]
        fell_n = (int(prev.get("fell") or 0) if same else 0) + out["fell"]
        built_n = (int(prev.get("built") or 0) if same else 0) + out["built"]
        if (burnt_n or fell_n or built_n or camp_n) and prev_m == month - 1:
            np = rec.get("news_pass")
            seen_b = int(np[1]) if (isinstance(np, list) and len(np) == 2 and int(np[0]) == prev_m) else 0
            burnt_n += max(0, int(prev.get("burnt") or 0) - seen_b)
        if burnt_n or fell_n or built_n or camp_n:
            rec["news"] = {"month": month, "burnt": burnt_n, "fell": fell_n,
                           "built": built_n, "camp": camp_n}
            if burnt_n:
                rec["news_pass"] = [month, burnt_n]
            else:
                rec.pop("news_pass", None)
        else:
            if prev and prev_m < month - 1:
                rec.pop("news", None)
            elif prev and prev_m == month - 1 and int(prev.get("camp") or 0) != camp_n:
                prev["camp"] = camp_n
                if not (prev.get("burnt") or prev.get("fell") or prev.get("built") or prev.get("camp")):
                    rec.pop("news", None)
            rec.pop("news_pass", None)
        if any(out.values()):
            moved[sid] = out
    if budget and (budget["drawn"] or budget["deferred"]):
        print(f"[town_growth] drew {budget['drawn']} layouts, {budget['deferred']} deferred to next month")
    if fortune_writes:
        # Only the `fortune` key is written, onto the blob as it stands NOW (re-read under the guard): the
        # snapshot taken at the end of a town's pass must never overwrite a later write to that blob
        # (plot states, the burnt-out register, rebuild records) - orchestrator, 11-15.
        with town_plots._guard():
            batch = []
            for sid in sorted(fortune_writes):
                try:
                    f_rec = json.loads(fortune_writes[sid]).get(BLOB_FORTUNE)
                except (TypeError, ValueError):
                    continue
                b_now = _blob(conn, sid)
                b_now[BLOB_FORTUNE] = f_rec
                batch.append({"id": sid, "b": json.dumps(b_now)})
            try:
                for i in range(0, len(batch), 500):
                    conn.execute(
                        "UNWIND $rows AS r MATCH (s:LocationNode {id: r.id}) SET s.blob = r.b",
                        {"rows": batch[i:i + 500]},
                    )
            except Exception:
                for row in batch:
                    conn.execute("MATCH (s:LocationNode {id: $id}) SET s.blob = $b", row)
    return moved


# ----------------------------------------------------------------------------------------
# the lord learns: one plain fact line, by the steward's account or the head's talk
# ----------------------------------------------------------------------------------------
def news_lines(fin_state, sid, name, d_ord):
    """<= 1 plain fact line about place `sid` when it changed notably this month or last (houses burnt or
    fallen, new houses built, a camp on the green): DATA for the steward's account (render_ride.
    digest_facts) and the head's talk (reeve_lines), never speech and never a toast."""
    try:
        rec = (((fin_state or {}).get(KEY) or {}).get("towns") or {}).get(sid) or {}
        nw = rec.get("news") or {}
        if not nw or int(nw.get("month") or 0) < int(d_ord) // 30 - 1:
            return []
        bits = []
        if nw.get("burnt"):
            bits.append(f"{nw['burnt']} {'house' if nw['burnt'] == 1 else 'houses'} burnt")
        if nw.get("fell"):
            bits.append(f"{nw['fell']} empty {'house' if nw['fell'] == 1 else 'houses'} fallen into ruin")
        if nw.get("built"):
            bits.append(f"{nw['built']} new {'house' if nw['built'] == 1 else 'houses'} raised")
        if nw.get("camp"):
            bits.append(f"{nw['camp']} {'soul' if nw['camp'] == 1 else 'souls'} without a roof, camped on the green")
        if not bits:
            return []
        return [f"In {name}: " + ", ".join(bits) + "."]
    except Exception:
        return []
