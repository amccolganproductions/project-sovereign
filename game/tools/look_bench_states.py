"""Game STATES for the look bench (look_bench.py --state NAME[,NAME]).

The bench's default scenes are PLACES. A state is a MOMENT the player must
see — the muster card filling up, a journey drawn on the world map, a night's
halt with its Edit route, the camp, the HUD in the middle of a tick — and
every one of them needs the world put somewhere first. That is done with the
game's own code, never by writing rows by hand:

BEFORE boot, on the world copy (stage(), run as a subprocess of the MAIN venv
python with cwd = this checkout's backend/, as look_bench.stage_camp is):

  muster  muster_scenario's cast: two askable companions under the lord's
          roof (muster_scenario._pick_companions), one staged at +100 regard
          (the understudy always rides) and one at -100 (never does), plus a
          third askable soul left as she is; the clock at 10:00.
  riding  journey_amend_probe's ride-out: a real plan confirmed
          (travel_api.plan_confirm) to the first settlement or village (id
          order) three days or more out, a CAMP for night one, up to four guards and one of the
          lord's household as the companion who said yes, registered the way
          set-out does (tick_engine.register_journey) — the party at the seat,
          day one, not a minute ridden. The driver then rides some hours with
          the client's own __sovereign.tick.
  road    (not a state: the scene bench's `road` scene, look_bench.py --only
          road) the riding ride-out again, but to the first destination whose
          road rides a King's Road stretch AND crosses a river, with the
          party moved up the road to ROAD_LEAD_UNITS short of the crossing
          (state riding, minutes_done set inside its leg) so RoadTier builds
          its column. Returns where the column stands and which way it faces.
  halt    the same ride-out held at night one exactly as advance_party
          leaves it (journey_amend_probe._halt_at_night_one), 19:00. The
          evening is seated by the server itself when the client first asks
          (travel_status -> _seat_party_at_stop), as after any load.
  home    nothing: the lord at home.
  keep    nothing (as home); the Great Hall is found and the clock set after boot.
  inn     (not a state: the scene bench's inn_taproom / inn_chamber / inn_yard
          scenes, look_bench.py --only inn_taproom,...) inn_scenario's own
          staging — a county inn raised through ensure_poi_structures, a
          tavernless village within an evening's walk given ~150 thin adults,
          the first evening venue_life rolls with patrons AND a performer —
          then the clock set to the minute of the performer's set when the
          most patrons are in the house.

AFTER boot, over HTTP (prepare(), in the bench's own process):

  muster  the planner's own calls (options, preview, confirm) with the three
          companions and every guard the seat allows (at most four), then the
          lord stood at the muster (/api/dev/teleport). The IDLE PULSES are
          sent by the browser driver while the page is up — the client's own
          pulse loop is off under webdriver, BY DESIGN, and stays off.
  home    the lord stood on his keep's grounds.
  inn     the lord stood in the taproom and the clock ticked a minute, so the
          venue pass seats tonight's patrons and /api/room books the
          performer onto a Stage Stool; the chamber and the yard named from
          the inn's own rooms.

The server for a state run also gets a dead HTTP proxy (muster_scenario's
trick): main.py's model client always points at 127.0.0.1:8080, where the
user's llama-server may be up, and the answers here must be the understudy's.
"""
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))        # <checkout>/game/tools
CHECKOUT = os.path.dirname(os.path.dirname(HERE))
BACKEND = os.path.join(CHECKOUT, "backend")

STATES = ("muster", "wait-turning", "riding", "halt", "camp",
          "hud-home", "hud-panel", "parley-open", "parley-offers", "prompt", "atlas-route", "county-card",
          "controls", "moot",
          # Crimes & Punishment C5b: the Journal's Deeds tab, the dossier's Deeds
          # block, the Moot Roll with a grievance against the lord, the court
          # strip beside the council's, and the moot-morning margin notice.
          "journal_deeds", "dossier_deeds", "moot_deeds", "court", "moot_morning",
          # The calendar epic P2: the calendar sheet (the plaque's date) on its
          # month and days ahead, then on today's order (+ a bench-served
          # appointment row showing the invitees' answers).
          "calendar", "calendar-day",
          # The 10-22 batch: the chronicle's kin slides (hidden chips, no
          # appearance prose, the kin-officer's one slide) and the dossier's
          # body-in-rows list, on the world's own household.
          "intro_kin",
          # The calendar epic P4: the appointment composer (opened from the
          # calendar's day, two invitees, a venue, an hour), sent for real; the
          # calendar with the meeting; the page's Orders tile; calling it off.
          "appointment",
          # Realm statecraft 1.6: the Letters window over the keep (a bench
          # payload through the panel's fixture door; the composer is real).
          "letters",
          # Realm statecraft 1.9: the Military book's war card (tide, clock,
          # balance, edge) from a bench payload through the fixture door.
          "war-card",
          # Realm statecraft 2.3/2.4: Realms & Rulers (own / known / unknown,
          # real world), the Council (real world, the HUD tab) and the
          # Prisoners (the real gaol, then a bench payload).
          "rulers", "council", "prisoners",
          # Realm statecraft wave 3 (3.4): the Diplomacy leaf with a pact and
          # the match form, the instrument rows, the dossier's Seek a match and
          # a promised child, the war card with an ally, the talk's Statecraft
          # group - over a world copy staged through the game's own doors.
          "w3ui",
          # The matters epic P4: Before You (the docket) - the real world's
          # docket by B, then a busy bench payload through the fixture door.
          "matters",
          # The Economy book (G): every leaf over the keep, then a busy
          # payload through the fixture door (LOOK_ECONOMY_FIXTURE).
          "economy",
          # The Military book (crossed swords): every leaf over the keep, then
          # a busy bench payload through the fixture door, narrow and wide.
          "military",
          # The Deeds window (bug inbox 2026-10-20): a bench payload served
          # over the real routes (page.route) - unfiltered, a deed's sheet, the
          # search, filtered to a soul through the dossier's Deeds button, the
          # Escape order, at 1920x1080 and 5120x2160. journal_deeds now shoots
          # the Journal's Chronicle and dossier_deeds the dossier's button.
          "deeds_window",
          # Deed reactions P6 (2026-10-21): a match, an appeal and a night in
          # Before You, the Deeds window's awaiting flags / how they took it /
          # have it cried, the Council's herald, a letter carrying a match and
          # the talk's match chips - bench payloads through the fixture doors,
          # each beside the window it builds on.
          "deed_reactions",
          # Deeds book review set (11-26): People / Deeds leaves, deed pages, files, bar, hearing risen.
          "deeds_book",
          # Court arrivals (10-31): the hall's reception notices (two visitors
          # cried in, one seeking service) over the keep, at 1x and 5120x2160,
          # and the herald's appointment list with the Seeking service pill -
          # bench payloads on the real routes (page.route).
          "reception",
          # C3 counterplay (10-31): a plot deed's sheet (Lay before the court /
          # Send to the cells), the spymaster's Investigate the court and
          # Stand down, and a talk's Hear news / Put it to / Arrest chips with
          # the tyranny question - bench payloads on the real routes.
          "c3_counterplay",
          # C5 the Intrigue Book (11-01): every bucket, the target view, the
          # talk's plot-ask chips, a letter's invite choices, the docket card -
          # bench payloads through the fixture doors and the real routes.
          "c5_intrigue",
          # C6 spies, envoys, kin abroad, carriers, 'Offer a post' (11-01): the
          # spymaster's staff, the envoys' tasks and the gift purse, the
          # Intrigue Book's Spies leaf, a ruler's Word of war, the talk's
          # tidings seal, the post list, the docket cards - bench payloads.
          "c6_spies",
          # C7 blackmail (11-01): the talk's Use what you know (secret, price,
          # the earshot line), a demand's Comply / Refuse pair, the letter
          # composer's price on silence, a received demand letter, the docket
          # card, the Intrigue Book's Leverage buckets - bench payloads.
          "c7_blackmail",
          # C8 client pass (11-01): the betrayed gate's fight at the hall doors,
          # the council's ultimatum on the docket, a target's "To unseat them",
          # a traitor's offer on its letter, selling what you know in the
          # composer, and Call it in on a favour owed - bench payloads.
          "c8_ui",
          # Living Towns WP-C (11-11): the clothes counter - a Tailor's shelf with
          # its orders (one ready, one waiting), the order picker, a Mercer's
          # showpieces refused by the sumptuary law, a smith's better grade, a
          # bench with no master and a full bench. Driven by --script
          # game/tools/ui_clothes_counter.mjs (window.__sovereign.trade).
          "clothes",
          # Living Towns WP-M2 (11-11): buying at a stall - the lord in his county's town on its
          # market day at 13:30, a seller behind a stall right-clicked ("Buy at her stall") and
          # the stall panel. Driven by --script game/tools/ui_market_stall.mjs.
          "stall",
          # The shop redesign (11-11): the lord in his county town on its market day, a Bakery and
          # a Tailor raised, two orders at the Tailor (one ready); the town map, the stall, the
          # shops from inside (counter, keeper, talk), the Economy book and the parley beside.
          # Driven by --script game/tools/ui_shop.mjs.
          "shop",
          # Gift and wear (11-12): the lord carries a bought cloak and wears another bought piece;
          # a soul (his wife, else a household soul) warm to him has been GIVEN a garment through
          # the real handover and wears it. Shot in his Great Hall: the Give-a-thing picker in a
          # talk with her, and her dossier's Attire. Driven by --script game/tools/ui_gift_wear.mjs.
          "giftwear",
          # Living Towns P6 (11-12): public justice - a townsman in the stocks on the county
          # town's green at noon of its market day, the crowd round him, and the lord's calendar
          # (the stocks today, a hanging at tomorrow's dawn). Driven by
          # --script game/tools/ui_public_justice.mjs.
          "justice",
          # Living Towns (night run 11-12): the town's FAIR (the lord in his county's town on the
          # fair's second day at 12:30: strangers, the performers, the contest-keeper, the stalls)
          # and its FEAST (the same town on a feast of its faith, in the procession's hour).
          # Driven by --script game/tools/ui_town_fair.mjs.
          "fair", "feast",
          # Living Towns town services II (11-12): the post house's "Hire a rider" window, the stables'
          # "Stable a horse" window, and the talk's "Ask for a loan" tiles (a Market Warden and a rich
          # miser in the lord's hall). Driven by --script game/tools/ui_town_services.mjs.
          "services",
          # The jeweller's client (11-12): the lord inside a city's Jeweler with rings, a chain and a
          # circlet of his own; the Wares, each step of the jeweller's picker, the Wardrobe's
          # jewellery place. Driven by --script game/tools/ui_jewel.mjs.
          "jewel",
          # Living Towns 7c (11-12): the lord holds his moot in a town Hall - the offer in the Hall at the
          # reeve's office hours, then the court sitting. Driven by --script game/tools/ui_town_court.mjs.
          "towncourt",
          # Living Towns P8 (night run 11-12): a VILLAGE's green on an evening and at the ale of a feast.
          # Driven by --script game/tools/ui_village_green.mjs.
          "village", "village-feast",
          # crime-flow G2 (12-01): the epic's pages SEEN - Before You with a crime the lord was told of,
          # its deed page, the case page, a talk with a soul in it and the dossier's Orders, the
          # council chamber with the case before it. Driven by --script game/tools/ui_crimeflow.mjs.
          "crimeflow")
# The staging (one world copy, one boot) each state needs. States sharing a
# staging are shot in one boot: halt and camp are one evening.
STAGING_OF = {"muster": "muster", "wait-turning": "home", "riding": "riding",
              "halt": "halt", "camp": "halt",
              # The UI moments for HUD / map comparisons: the lord in his
              # keep's Great Hall at 10:15 (keep), or at home on the map (home).
              "hud-home": "keep", "hud-panel": "keep", "parley-open": "keep", "parley-offers": "keep",
              "intro_kin": "keep",
              "prompt": "keep", "atlas-route": "home", "county-card": "home",
              # The Controls page (F1 in game), raised over the keep.
              "controls": "keep", "moot": "keep",
              # The calendar sheet, opened over the keep by the date itself.
              "calendar": "keep", "calendar-day": "keep",
              # The appointment composer, over the keep (calendar epic P4).
              "appointment": "keep",
              # The Letters window, over the keep (realm statecraft 1.6).
              "letters": "keep", "war-card": "keep",
              # Court arrivals: the hall's reception, over the keep.
              "reception": "keep", "c3_counterplay": "keep", "c5_intrigue": "keep", "c6_spies": "keep",
              "c7_blackmail": "keep", "c8_ui": "keep",
              "rulers": "keep", "council": "keep", "prisoners": "keep",
              "matters": "keep", "economy": "keep", "military": "keep",
              "deed_reactions": "keep", "deeds_book": "keep",
              "w3ui": "w3ui",
              # the lord with deeds staged, on a moot morning (deeds_ui_probe)
              "journal_deeds": "deeds", "dossier_deeds": "deeds",
              "moot_deeds": "deeds", "court": "deeds", "deeds_window": "deeds",
              # the same moot morning, but the lord OUT of the hall (in the hall
              # the room's own "Convene the moot" card stands in for the notice)
              "moot_morning": "mootmorn",
              "clothes": "clothes", "stall": "stall", "shop": "shop", "giftwear": "giftwear",
              "justice": "justice", "fair": "fair", "feast": "feast", "services": "services", "jewel": "jewel", "towncourt": "towncourt", "village": "village", "village-feast": "village-feast",
              "crimeflow": "crimeflow"}
STAGING_ORDER = ("muster", "home", "keep", "deeds", "mootmorn", "riding", "halt", "w3ui", "clothes", "stall", "shop", "giftwear", "justice", "fair", "feast", "services", "jewel", "towncourt", "village", "village-feast", "crimeflow")

MAX_GUARDS = 4          # the 2026-09-23 playtest party rode with four
DEAD_PROXY_ENV = {"HTTP_PROXY": "http://127.0.0.1:9", "HTTPS_PROXY": "http://127.0.0.1:9",
                  "http_proxy": "http://127.0.0.1:9", "https_proxy": "http://127.0.0.1:9",
                  "NO_PROXY": "", "no_proxy": ""}


def stagings_for(states):
    """[(staging, [states...])] in STAGING_ORDER."""
    out = []
    for stg in STAGING_ORDER:
        mine = [s for s in STATES if s in states and STAGING_OF[s] == stg]
        if mine:
            out.append((stg, mine))
    return out


# ---------------------------------------------------------------------------
# BEFORE boot (subprocess; imports this checkout's backend)
# ---------------------------------------------------------------------------

def _backend_on_path():
    if BACKEND not in sys.path:
        sys.path.insert(0, BACKEND)


def _askable(conn, pid, fort, n):
    """muster_scenario._pick_companions, for n souls instead of two: under
    the lord's roof, not a guard, family or met, not a bound servant (whose
    yes is written in), not an infant — people who will be ASKED."""
    from db import muster_scenario as ms
    two = ms._pick_companions(conn, pid, fort)
    if n <= len(two):
        return two[:n]
    from db import probe_harness as ph
    from db.roster import fort_roster
    roster = fort_roster(conn, fort, deep=True)
    met = {r[0] for r in ph.rows(
        conn, "MATCH (a:Character {id: $p})-[:HAS_MET]-(b:Character) "
              "RETURN DISTINCT b.id", {"p": pid})}
    kin = {r[0] for r in ph.rows(
        conn, "MATCH (a:Character {id: $p})-[:MARRIED_TO|IS_PARENT_OF|"
              "IS_CHILD_OF]-(b:Character) RETURN DISTINCT b.id", {"p": pid})}
    today = ph.rows(conn, "MATCH (g:GameState) RETURN g.current_date")[0][0]
    out = list(two)
    for r in sorted(roster, key=lambda r: r["id"]):
        cid = r["id"]
        roles = [str(x).lower() for x in (r.get("roles") or [])]
        if cid == pid or cid in out or r.get("is_placeholder"):
            continue
        if any(x in ("guard", "guard sergeant", "gate guard") for x in roles):
            continue
        if cid not in met and cid not in kin:
            continue
        row = ph.rows(conn, "MATCH (c:Character {id: $c}) RETURN c.dob, "
                            "coalesce(c.serves_cid, ''), "
                            "coalesce(c.is_dead, false)", {"c": cid})
        if not row or row[0][2] or row[0][1]:
            continue
        dob = row[0][0]
        if not dob or (today - dob).days < 16 * 365:
            continue
        out.append(cid)
        if len(out) >= n:
            break
    return out


def _stage_muster(world_db):
    from db import probe_harness as ph
    from db import scenario_harness as sh
    from db import muster_scenario as ms
    db, conn = ph.open_world(world_db)
    try:
        pid, fort = ph.world_ids(conn)
        comps = _askable(conn, pid, fort, 3)
    finally:
        ph.close_world(db, conn)
    if len(comps) < 2:
        raise RuntimeError(f"muster: two askable companions under the lord's roof; found {comps}")
    warm, cold = comps[0], comps[1]
    third = comps[2] if len(comps) > 2 else None
    # muster_scenario's staging, exactly: regard, 10:00, no plan standing.
    stmts = ms._regard(warm, pid, 100) + ms._regard(cold, pid, -100)
    stmts.append(("MATCH (g:GameState) SET g.current_time = 600", {}))
    sh.stage_cypher(os.path.dirname(world_db), stmts)
    try:
        sh.stage_cypher(os.path.dirname(world_db),
                        [("MATCH (g:GameState) SET g.pending_trip = ''", {})])
    except Exception:
        pass
    return {"pid": pid, "fort": fort, "warm": warm, "cold": cold, "third": third}


ROAD_LEAD_UNITS = 28.0   # how far short of the river the road scene parks the column


def _polyline_len(path):
    return sum(math.hypot(path[i][0] - path[i - 1][0], path[i][1] - path[i - 1][1])
               for i in range(1, len(path)))


def _segments(pts):
    return [((float(pts[i][0]), float(pts[i][1])), (float(pts[i + 1][0]), float(pts[i + 1][1])))
            for i in range(len(pts) - 1)]


def _build_grid(segs, cell=16.0):
    """Segment indices by the grid cells their bounding box touches."""
    grid = {}
    for k, (a, b) in enumerate(segs):
        for ix in range(int(min(a[0], b[0]) // cell), int(max(a[0], b[0]) // cell) + 1):
            for iy in range(int(min(a[1], b[1]) // cell), int(max(a[1], b[1]) // cell) + 1):
                grid.setdefault((ix, iy), []).append(k)
    return grid


def _seg_hit(p, p2, q, q2):
    """Where segment p-p2 meets q-q2, as the share along p-p2 (else None)."""
    rx, ry = p2[0] - p[0], p2[1] - p[1]
    sx, sy = q2[0] - q[0], q2[1] - q[1]
    den = rx * sy - ry * sx
    if abs(den) < 1e-12:
        return None
    qpx, qpy = q[0] - p[0], q[1] - p[1]
    s = (qpx * sy - qpy * sx) / den
    u = (qpx * ry - qpy * rx) / den
    return s if 0.0 <= s <= 1.0 and 0.0 <= u <= 1.0 else None


def _crossings(path, segs, grid, cell=16.0):
    """Every place a polyline meets the segment set: [(arc length along the
    path, (x, y))], in path order."""
    out = []
    run = 0.0
    for i in range(len(path) - 1):
        a, b = path[i], path[i + 1]
        seg_len = math.hypot(b[0] - a[0], b[1] - a[1])
        seen = set()
        for ix in range(int(min(a[0], b[0]) // cell), int(max(a[0], b[0]) // cell) + 1):
            for iy in range(int(min(a[1], b[1]) // cell), int(max(a[1], b[1]) // cell) + 1):
                for k in grid.get((ix, iy), ()):
                    if k in seen:
                        continue
                    seen.add(k)
                    s = _seg_hit(a, b, segs[k][0], segs[k][1])
                    if s is not None:
                        out.append((run + s * seg_len, (a[0] + (b[0] - a[0]) * s, a[1] + (b[1] - a[1]) * s)))
        run += seg_len
    out.sort(key=lambda c: c[0])
    return out


def _dist_to_segs(pt, segs, grid, cell=16.0, reach=4.0):
    """Distance from a point to the nearest segment within `reach` (else inf)."""
    best = float("inf")
    for ix in range(int((pt[0] - reach) // cell), int((pt[0] + reach) // cell) + 1):
        for iy in range(int((pt[1] - reach) // cell), int((pt[1] + reach) // cell) + 1):
            for k in grid.get((ix, iy), ()):
                (ax, ay), (bx, by) = segs[k]
                vx, vy = bx - ax, by - ay
                l2 = vx * vx + vy * vy or 1.0
                t = max(0.0, min(1.0, ((pt[0] - ax) * vx + (pt[1] - ay) * vy) / l2))
                best = min(best, math.hypot(pt[0] - (ax + vx * t), pt[1] - (ay + vy * t)))
    return best


def _road_scan(conn, engine, ta, jap, candidates, max_scan=70):
    """The road scene's destination and where to park the column on the way.

    Walks the candidates in id order (as journey_amend_probe's
    _find_long_target does) and takes the FIRST whose road from the seat is at
    least two days long and, in order of preference,
      kings_river  crosses a river ON a King's Road stretch (the column is
                   parked ROAD_LEAD_UNITS short of the crossing, so the road
                   tier's strip shows the riders, the road and the water);
      river        crosses a river on a lesser road;
      kings        rides a King's Road somewhere (parked a third of the way).
    Returns (target, plan, park) or (None, None, None); park = {tier, frac, ...}."""
    from db import probe_harness as ph
    rivers = []
    for (raw,) in ph.rows(conn, "MATCH (:LocationNode)-[e:HAS_RIVER]->(:LocationNode) RETURN e.path"):
        try:
            pts = json.loads(raw) if isinstance(raw, str) else raw
        except ValueError:
            continue
        if pts and len(pts) > 1:
            rivers.extend(_segments(pts))
    kings = []
    for u, v, d in engine.G.edges(data=True):
        if d.get("travel_cost") != 1:
            continue
        pts = d.get("path")
        if not pts:
            lu, lv = engine.locations.get(u), engine.locations.get(v)
            if not lu or not lv:
                continue
            pts = [[lu["x"], lu["y"]], [lv["x"], lv["y"]]]
        kings.extend(_segments(pts))
    rgrid, kgrid = _build_grid(rivers), _build_grid(kings)
    found = {}
    scanned = 0
    for cid in candidates:
        if scanned >= max_scan:
            break
        plan = jap._plan_for(ta, cid)
        if not plan or len(plan["legs"]) < 2:
            continue
        scanned += 1
        path = plan["itinerary"]["path"]
        total = _polyline_len(path)
        if total <= 0:
            continue
        has_kings = any(engine.G.has_edge(u, v) and engine.G[u][v].get("travel_cost") == 1
                        for leg in plan["legs"] for u, v in leg["edges"])
        for pos, pt in _crossings(path, rivers, rgrid):
            if pos < ROAD_LEAD_UNITS + 12.0 or pos > total - 30.0:
                continue
            tier = "kings_river" if _dist_to_segs(pt, kings, kgrid) <= 2.5 else "river"
            found.setdefault(tier, (cid, plan, {
                "tier": tier, "frac": (pos - ROAD_LEAD_UNITS) / total,
                "river_at": [round(pt[0], 1), round(pt[1], 1)], "scanned": scanned}))
            break
        if has_kings:
            found.setdefault("kings", (cid, plan, {"tier": "kings", "frac": 0.34, "scanned": scanned}))
        if "kings_river" in found:
            break
    for tier in ("kings_river", "river", "kings"):
        if tier in found:
            return found[tier]
    return None, None, None


def _stage_journey(world_db, halt, road=False):
    """journey_amend_probe's setup and ride-out, on the world copy.

    road=True (the road tier's scene): the destination is _road_scan's pick
    instead of the first three-day target, and once the ride-out is
    registered the party is moved up the road to where the scan parked it
    (state riding, minutes_done set the way _halt_at_night_one sets them) —
    RoadTier.create builds its column only while a journey is riding, and a
    column at frac 0 is still standing on the seat."""
    from db import probe_harness as ph
    from db import journey_amend_probe as jap
    db, conn = ph.open_world(world_db)
    try:
        locations = ph.wire(conn)
        import player_api
        import tick_engine
        import travel_api as ta
        from db.travel_routing import RouteEngine
        from db import journey_runtime as jr
        engine = RouteEngine(conn)
        player_api.configure(conn, engine, get_room=locations.get,
                             set_room=locations.__setitem__)
        ta.configure(conn, engine, set_room=locations.__setitem__,
                     enrich=lambda cid: None)
        pid, fort = ph.world_ids(conn)
        jap._reset(ta, tick_engine)
        ph.set_clock(conn, 480)
        candidates = sorted(nid for nid, loc in engine.locations.items()
                            if loc.get("type") in ("Settlement", "Village")
                            and nid in engine.G)
        park = None
        if road:
            target, plan, park = _road_scan(conn, engine, ta, jap, candidates)
        if not target:
            target, plan = jap._find_long_target(ta, candidates)
            if road and target:
                park = {"tier": "long", "frac": 0.2}
        if not target:
            raise RuntimeError("journey: no destination three days out")
        guards = min(MAX_GUARDS, int(plan.get("guards_cap") or 0))
        comps = _askable(conn, pid, fort, 1)
        companion = comps[0] if comps else None
        j = jap._ride_out(conn, ta, tick_engine, pid, target, ["camp"], guards,
                          companion)
        if not j:
            raise RuntimeError(f"journey: the ride-out to {target} was refused "
                               f"({jap.FAILED})")
        if halt:
            j = jap._halt_at_night_one(tick_engine, ta, j)
            ph.set_clock(conn, 19 * 60)
        if road:
            j = _park_on_road(conn, ta, tick_engine, ph, j, park["frac"])
        legs = [{"leg": l.get("leg"), "m0": l.get("m0"), "m1": l.get("m1"),
                 "f0": l.get("f0"), "f1": l.get("f1"),
                 "stop": {k: (l.get("stop") or {}).get(k)
                          for k in ("type", "name", "poi_id", "x", "y")}}
                for l in j.get("itinerary") or []]
        until = jr.minutes_until_interrupt(j, 10 ** 6)
        party = j.get("party") or {}
        road_info = _road_info(jr, j, park) if road else None
        return {"pid": pid, "fort": fort, "target": target, "road": road_info,
                "target_name": plan.get("target", {}).get("name") if isinstance(plan.get("target"), dict) else None,
                "state": j.get("state"), "leg_index": j.get("leg_index"),
                "minutes_done": j.get("minutes_done"), "delay_min": j.get("delay_min"),
                "until_interrupt": until, "legs": legs,
                "guards": list(party.get("guards") or []),
                "companions": list(party.get("companions") or []),
                "leader": party.get("leader") or pid,
                "clock": 19 * 60 if halt else 480}
    finally:
        ph.close_world(db, conn)


def _park_on_road(conn, ta, tick_engine, ph, j, frac):
    """Move the freshly registered column `frac` of the way up its road: the
    leg that holds that fraction, minutes_done set inside it, state riding."""
    legs = j.get("itinerary") or []
    idx = next((i for i, l in enumerate(legs) if frac <= l["f1"]), len(legs) - 1)
    leg = legs[idx]
    span = (leg["f1"] - leg["f0"]) or 1.0
    t = max(0.0, min(1.0, (frac - leg["f0"]) / span))
    j["minutes_done"] = leg["m0"] + t * (leg["m1"] - leg["m0"])
    j["leg_index"] = idx
    j["state"] = "riding"
    j["delay_min"] = 0
    # LOOK_BENCH_ROAD_MODE=carriage (on-foot P3.9, the carriage A/B): the same column, by carriage.
    if os.environ.get("LOOK_BENCH_ROAD_MODE") == "carriage":
        j["mode"] = "carriage"
        j.setdefault("party", {})["carriage"] = True
    tick_engine.register_journey(j)
    ph.set_clock(conn, 480 + int(min(600, j["minutes_done"] - leg["m0"])))
    return ta._player_journey()


def _road_info(jr, j, park):
    """Where the column stands and which way it faces, for the road scene's poses."""
    from position_model import road_point_at
    path = j.get("path") or []
    total = _polyline_len(path) or 1.0
    f = jr.party_frac(j)
    x, z = road_point_at(path, f)
    eps = 6.0 / total
    x0, z0 = road_point_at(path, max(0.0, f - eps))
    x1, z1 = road_point_at(path, min(1.0, f + eps))
    n = math.hypot(x1 - x0, z1 - z0) or 1.0
    return {"tier": park["tier"], "frac": f, "path_len": round(total, 1),
            "party": [round(x, 2), round(z, 2)], "heading": [(x1 - x0) / n, (z1 - z0) / n],
            "river_at": park.get("river_at"), "scanned": park.get("scanned"),
            "leg_index": j.get("leg_index"), "state": j.get("state")}


def _stage_inn(world_dir):
    """inn_scenario.stage (the inn raised, its catchment peopled, the evening
    with patrons and a performer chosen), then the clock moved INTO the
    performer's set, at the minute the most patrons are in the house."""
    from db import inn_scenario
    from db import probe_harness as ph
    st = inn_scenario.stage(world_dir)
    perf = st["performer"]
    pats = st["patrons"]
    best_m, best_n = perf["start"] + 10, -1
    for m in range(perf["start"] + 10, max(perf["start"] + 11, perf["end"] - 10), 5):
        n = sum(1 for e in pats.values() if e["arrive"] <= m < e["leave"])
        if n > best_n:
            best_m, best_n = m, n
    # LOOK_BENCH_INN_MINUTE=720 puts the same inn at noon instead (the night-light
    # check's other half: no open room black by day; the evening's patrons are
    # not yet in the house, so the taproom is the keeper's alone).
    at_env = os.environ.get("LOOK_BENCH_INN_MINUTE", "").strip()
    at_min = int(at_env) if at_env else best_m - 1
    db, conn = ph.open_world(os.path.join(world_dir, "world.kuzu"))
    try:
        conn.execute("MATCH (g:GameState) SET g.current_time = $t", {"t": at_min})
    finally:
        ph.close_world(db, conn)
    return {"pid": st["pid"], "inn": st["inn"], "inn_poi": st["inn_poi"],
            "taproom": st["taproom"], "day": str(st["day"]), "minute": at_min,
            "patrons_in": best_n, "patrons": len(pats), "performer": perf}


def _stage_clothes(world_db):
    """Clothier counters on the copy (commission_probe's fixture shape): a Tailor, a Mercer, a
    Blacksmith, a Tailor with nobody at the bench and a Tailor whose bench is full of the lord's
    orders, each a Structure in the first county settlement with its master LOCATED_IN it. The
    Tailor holds two of his orders: one ready today, one due in three days."""
    import datetime
    import json as _json
    from db import probe_harness as ph
    from db import probe_fixtures as pf
    from db import commissions as cm
    from db import trade_engine as te
    from db.placeholder_generator import insert_placeholder_char
    db, conn = ph.open_world(world_db)
    try:
        pid, fort = ph.world_ids(conn)
        conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 12000", {"p": pid})
        host = ph.rows(conn, "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(s:LocationNode) "
                             "WHERE s.type IN ['Settlement', 'Village'] RETURN s.id ORDER BY c.id, s.id")[0][0]
        shops = {}
        for key, subcat, name, master in (
                ("tailor", "Tailor", "Hugh Shearer's, Tailor", "Hugh Shearer"),
                ("mercer", "Mercer", "Odo Lumbard's, Mercer", "Odo Lumbard"),
                ("smith", "Blacksmith", "Wulf Hammer's Forge", "Wulf Hammer"),
                ("empty", "Tailor", "The Widow's Tailoring", None),
                ("full", "Tailor", "Ralf Needler's, Tailor", "Ralf Needler")):
            sid = f"loc_bench_cl_{key}"
            pf.create_full(conn, "LocationNode", {
                "id": sid, "name": name, "type": "Structure",
                "blob": _json.dumps({"charter_subcategory": subcat, "parent_settlement_id": host})})
            conn.execute("MATCH (s:LocationNode {id: $s}), (n:LocationNode {id: $n}) "
                         "CREATE (s)-[:CONTAINS]->(n)", {"s": host, "n": sid})
            # A shop floor to stand on (the counter refuses a lord who is not inside, 11-11; a
            # teleport to a bare Structure lands in its street by the arrival law).
            pf.create_full(conn, "LocationNode", {"id": f"{sid}_floor", "name": "Shop Floor", "type": "Room"})
            conn.execute("MATCH (s:LocationNode {id: $s}), (n:LocationNode {id: $n}) "
                         "CREATE (s)-[:CONTAINS]->(n)", {"s": sid, "n": f"{sid}_floor"})
            if master:
                cid = f"bench_cl_m_{key}"
                insert_placeholder_char(conn, cid, master, datetime.date(1030, 5, 1), "Male",
                                        is_noble=False, roles=["Resident", subcat], dynasty="")
                conn.execute("MATCH (c:Character {id: $c}), (n:LocationNode {id: $n}) "
                             "CREATE (c)-[:LOCATED_IN]->(n)", {"c": cid, "n": sid})
            te.shop_of(conn, sid)
            shops[key] = sid
        placed = []
        for spec in ({"g": "travel_cloak"}, {"g": "shirt"}):
            placed.append(cm.commission(conn, pid, shops["tailor"], spec))
        for g in ("shirt", "braies", "liripipe_hood", "travel_cloak"):
            placed.append(cm.commission(conn, pid, shops["full"], {"g": g}))
        placed.append(cm.commission(conn, pid, shops["smith"], {"g": "longsword"}))
        # the Tailor's cloak is ready today
        ready = placed[0].get("order_id")
        if ready:
            row = ph.rows(conn, "MATCH (e:EventNode {id: $i}) RETURN e.detail", {"i": ready})[0]
            det = _json.loads(row[0])
            det["due_day"] = te.shop_of(conn, shops["tailor"])["day_ord"]
            conn.execute("MATCH (e:EventNode {id: $i}) SET e.detail = $d",
                         {"i": ready, "d": _json.dumps(det)})
        return {"pid": pid, "fort": fort, "host": host, "shops": shops,
                "placed": [{k: o.get(k) for k in ("ok", "reason", "order_id", "price_s", "due_date")}
                           for o in placed]}
    finally:
        ph.close_world(db, conn)


def _stage_giftwear(world_db):
    """Gift and wear (11-12), on the copy through the game's own doors: the lord BUYS (mint_for,
    the counter's mint) a cloak-like piece he carries and a second he puts on; his wife (else the
    first living soul of his household by id) is made warm to him and GIVEN a third through the
    real handover (handshake._settle_gift -> dialogue_actions._give_item), so she wears it at
    once (db/dressing.receive_gift). Each bought piece is a clone of the wearer's own, re-dyed,
    so it fits and reads as new."""
    from db import probe_harness as ph
    from db import clothes_shop, dressing, handshake, outfit_store, wardrobe
    from db import outfit_catalogue as OC
    from db import outfit_values as OV
    from db.drama_engine import _bump_edge
    from db import familiarity
    db, conn = ph.open_world(world_db)
    try:
        pid, fort = ph.world_ids(conn)
        wife = ph.rows(conn, "MATCH (p:Character {id: $p})-[:MARRIED_TO]-(w:Character) "
                             "WHERE coalesce(w.is_dead, false) = false RETURN w.id ORDER BY w.id",
                       {"p": pid})
        target = wife[0][0] if wife else None
        if not target:
            target = ph.rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(:LocationNode)<-[:CONTAINS*1..4]-"
                                   "(f:LocationNode {id: $f}) WHERE coalesce(c.is_dead, false) = false "
                                   "AND NOT 'Player' IN c.roles RETURN DISTINCT c.id ORDER BY c.id",
                             {"f": fort})[0][0]
        for c in (pid, target):
            outfit_store.ensure_dressed(conn, c)
            wardrobe.ensure(conn, c)

        def piece(cid, prefer=("outer", "over", "body", "head")):
            worn = (outfit_store.load_outfit(conn, cid) or {}).get("worn") or {}
            for s in list(prefer) + sorted(worn):
                if worn.get(s):
                    return s, dict(worn[s])
            return None, None

        def redyed(cid, inst):
            for d in sorted(OC.DYES):
                if d == inst.get("dye"):
                    continue
                t = dict(inst, dye=d)
                t.pop("item_id", None)
                if dressing.gift_bar(conn, cid, t) is None and OV.price(t) >= OV.price(inst):
                    return t
            t = dict(inst)
            t.pop("item_id", None)
            return t

        s1, p1 = piece(pid)
        carried = clothes_shop.mint_for(conn, pid, redyed(pid, p1))
        s2, p2 = piece(pid, prefer=("head", "feet", "girdle", "legs"))
        worn_buy = clothes_shop.mint_for(conn, pid, redyed(pid, p2))
        dressing.dress(conn, pid, {s2: worn_buy}, name="Lord")
        st, pt = piece(target)
        gift = clothes_shop.mint_for(conn, pid, redyed(target, pt))
        cur = familiarity.regard(conn, target, pid)["opinion"]
        _bump_edge(conn, target, pid, "OPINION_OF", 60 - int(cur))
        before = ph.rows(conn, "MATCH (c:Character {id: $c}) RETURN c.clothing", {"c": target})[0][0]
        res = handshake._settle_gift(conn, {"verb": "give_item"}, {"id": pid, "name": "Lord"},
                                     {"id": target, "name": "Soul"}, True, 600, locations={},
                                     gift={"item_id": gift, "item_name": "garment"}, tag="bench")
        after = ph.rows(conn, "MATCH (c:Character {id: $c}) RETURN c.clothing", {"c": target})[0][0]
        worn_now = {i.get("item_id") for i in ((outfit_store.load_outfit(conn, target) or {})
                                               .get("worn") or {}).values() if i}
        return {"pid": pid, "fort": fort, "target": target, "is_wife": bool(wife),
                "carried": carried, "worn_buy": worn_buy, "gift": gift, "gift_slot": st,
                "gift_phrase": OV.garment_phrase(redyed(target, pt), detail=True),
                "settled": bool(res.get("done")), "gift_worn": gift in worn_now,
                "clothing_before": before, "clothing_after": after}
    finally:
        ph.close_world(db, conn)


def _stage_services(world_db):
    """Town services II (11-12) on the copy: a Post House in the first county settlement (its Sorting
    Hall the town's nook, two Postmasters, one of the lord's letters lying there with a long road to
    ride), a Stables with its Stablemaster (one horse of the lord's in the stall, kept three nights, and
    one in his own keeping), and two lenders to stand in his hall: a Market Warden and a rich miser."""
    import datetime
    import json as _json
    from db import probe_harness as ph
    from db import probe_fixtures as pf
    from db import post_engine as pe
    from db.placeholder_generator import insert_placeholder_char
    db, conn = ph.open_world(world_db)
    try:
        pid, fort = ph.world_ids(conn)
        conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 12000", {"p": pid})
        host = ph.rows(conn, "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(s:LocationNode) "
                             "WHERE s.type IN ['Settlement', 'Village'] RETURN s.id ORDER BY c.id, s.id")[0][0]

        def node(nid, name, ntype, parent, blob=None):
            pf.create_full(conn, "LocationNode", {"id": nid, "name": name, "type": ntype,
                                                  "blob": _json.dumps(blob or {})})
            conn.execute("MATCH (p:LocationNode {id: $p}), (c:LocationNode {id: $c}) "
                         "CREATE (p)-[:CONTAINS]->(c)", {"p": parent, "c": nid})

        def soul(cid, name, roles, gold=0, traits=None):
            insert_placeholder_char(conn, cid, name, datetime.date(1030, 5, 1), "Male",
                                    is_noble=False, roles=roles, dynasty="")
            conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g, c.is_placeholder = false",
                         {"c": cid, "g": gold})
            if traits:
                conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = $t", {"c": cid, "t": traits})

        node("-bench_post", "The Post House", "Structure", host, {"charter_subcategory": "Post House"})
        node("-bench_post_hall", "Sorting Hall", "Room", "-bench_post", {"room_role": "post_hall"})
        node("-bench_stab", "The Town Stables", "Structure", host, {"charter_subcategory": "Stables"})
        node("-bench_stab_room", "Stables Corridor", "Room", "-bench_stab")
        soul("bench_pm1", "Pip Postmaster", ["Resident", "Postmaster"], 30)
        soul("bench_pm2", "Pell Postmaster", ["Resident", "Postmaster"], 10)
        soul("bench_sm", "Stan Stablemaster", ["Resident", "Stablemaster"], 40)
        for cid, where in (("bench_pm1", "-bench_post_hall"), ("bench_pm2", "-bench_post"),
                           ("bench_sm", "-bench_stab_room")):
            conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
            conn.execute("MATCH (c:Character {id: $c}), (n:LocationNode {id: $n}) "
                         "CREATE (c)-[:LOCATED_IN]->(n)", {"c": cid, "n": where})
        soul("bench_warden", "Walter Warden", ["Resident", "Market Warden"], 9000)
        soul("bench_miser", "Miles Hoarder", ["Resident"], 6000, ["Greedy", "Callous", "Gluttonous"])
        # a letter of the lord's lying in the post house, bound for a soul in another place
        seat = pe.place_of_char(conn, pid)
        far = None
        for (cid,) in ph.rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                                    "AND NOT 'Player' IN c.roles AND NOT c.id STARTS WITH 'bench_' "
                                    "RETURN c.id ORDER BY c.id LIMIT 300"):
            p = pe.place_of_char(conn, cid)
            if p and p not in (host, seat):
                far = cid
                break
        letter = None          # sealed over HTTP in _prepare_services (the first tick would dispatch it)
        # two horses: one of his own, one kept three nights at the stables
        today = ph.rows(conn, "MATCH (g:GameState) RETURN g.current_date")[0][0].toordinal()
        for iid, name, livery in (("item_bench_h1", "A riding horse", None),
                                  ("item_bench_h2", "A riding horse", {"owner": pid, "sid": "-bench_stab",
                                                                       "since_day": today - 3})):
            blob = {"good_key": "riding_horse", "prov": {}}
            if livery:
                blob["livery"] = livery
            pf.create_full(conn, "ItemNode", {"id": iid, "name": name, "value": 240, "bonus": "",
                                              "blob": _json.dumps(blob)})
            conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) CREATE (c)-[:OWNS_ITEM]->(i)",
                         {"c": "bench_sm" if livery else pid, "i": iid})
        return {"pid": pid, "fort": fort, "host": host, "post_room": "-bench_post_hall",
                "stables_room": "-bench_stab_room", "letter": letter, "recipient": far,
                "warden": "bench_warden", "miser": "bench_miser"}
    finally:
        ph.close_world(db, conn)


def _stage_stall(world_db):
    """The lord's county's town (a Settlement in the County that holds his fort) on its next
    market day at 13:30, the lord with coin in his purse (WP-M2: buying at a stall)."""
    import datetime
    from db import probe_harness as ph
    from db import schedule_model as sm
    db, conn = ph.open_world(world_db)
    try:
        pid, fort = ph.world_ids(conn)
        town = None
        for (cty,) in ph.rows(conn, "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS*1..3]->"
                                    "(f:LocationNode {id: $f}) RETURN c.id", {"f": fort}):
            got = ph.rows(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode) "
                                "WHERE s.type = 'Settlement' RETURN s.id ORDER BY s.id", {"c": cty})
            if got:
                town = got[0][0]
                break
        if town is None:
            town = ph.rows(conn, "MATCH (s:LocationNode) WHERE s.type = 'Settlement' "
                                 "RETURN s.id ORDER BY s.id")[0][0]
        today = ph.rows(conn, "MATCH (g:GameState) RETURN g.current_date")[0][0]
        if hasattr(today, "date"):
            today = today.date()
        day = next(today + datetime.timedelta(days=k) for k in range(8)
                   if sm._is_market_day(town, today + datetime.timedelta(days=k)))
        conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                     {"d": day, "t": 13 * 60 + 30})
        conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 4000", {"p": pid})
        return {"pid": pid, "fort": fort, "town": town, "day": str(day)}
    finally:
        ph.close_world(db, conn)


def _stage_townday(world_db, which):
    """THE FAIR / THE FEAST (Living Towns, night run 11-12): the lord's county's chartered town
    (else the first chartered town) on the second day of its fair at 12:30 (`fair`), or on the first
    feast of its faith in the procession's hour (`feast`), the lord with coin in his purse."""
    import datetime
    from db import probe_harness as ph
    from db import holy_day
    from db import religion_calendar
    from db import town_fair
    db, conn = ph.open_world(world_db)
    try:
        pid, fort = ph.world_ids(conn)
        town = None
        for (cty,) in ph.rows(conn, "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS*1..3]->"
                                    "(f:LocationNode {id: $f}) RETURN c.id", {"f": fort}):
            for (sid,) in ph.rows(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode) "
                                        "WHERE s.type = 'Settlement' RETURN s.id ORDER BY s.id", {"c": cty}):
                if town_fair.chartered_kind(conn, sid):
                    town = sid
                    break
            if town:
                break
        if town is None:
            town = next(sid for (sid,) in ph.rows(conn, "MATCH (s:LocationNode) WHERE s.type = 'Settlement' "
                                                        "RETURN s.id ORDER BY s.id")
                        if town_fair.chartered_kind(conn, sid))
        today = ph.rows(conn, "MATCH (g:GameState) RETURN g.current_date")[0][0]
        if hasattr(today, "date"):
            today = today.date()
        if which == "fair":
            day = town_fair.fair_dates(conn, town, today.year)[1]
            if day < today:
                day = town_fair.fair_dates(conn, town, today.year + 1)[1]
            minute = 12 * 60 + 30
        else:
            rid = holy_day.place_faith(conn, town) or "rel_catholic"
            feasts = religion_calendar.catalog.get(rid)["holy_days"].get("festivals", [])
            day = min(d for d in (datetime.date(y, f["month"], f["day"]) for f in feasts for y in (today.year, today.year + 1))
                      if d >= today)
            fday = holy_day.day_of(rid, day)
            minute = (fday["hour"] + 1) * 60 + 25
        conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t", {"d": day, "t": minute})
        conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 4000", {"p": pid})
        return {"pid": pid, "fort": fort, "town": town, "day": str(day), "minute": minute, "which": which}
    finally:
        ph.close_world(db, conn)


def _stage_village(world_db, which):
    """A VILLAGE'S GREEN (Living Towns P8): the lord's seat county's first village on an ordinary
    evening at 18:40 (`village`), or on the first feast of its faith at 15:20, the ale (`village-feast`)."""
    import datetime
    from db import probe_harness as ph
    from db import holy_day
    from db import religion_calendar
    from db import village_life
    db, conn = ph.open_world(world_db)
    try:
        pid, fort = ph.world_ids(conn)
        village = None
        for (cty,) in ph.rows(conn, "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS*1..3]->"
                                    "(f:LocationNode {id: $f}) RETURN c.id", {"f": fort}):
            for (sid,) in ph.rows(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode) "
                                        "WHERE s.type = 'Village' RETURN s.id ORDER BY s.id", {"c": cty}):
                village = sid
                break
            if village:
                break
        if village is None:
            village = next(sid for (sid,) in ph.rows(conn, "MATCH (s:LocationNode) WHERE s.type = 'Village' "
                                                           "RETURN s.id ORDER BY s.id"))
        today = ph.rows(conn, "MATCH (g:GameState) RETURN g.current_date")[0][0]
        if hasattr(today, "date"):
            today = today.date()
        rid = holy_day.place_faith(conn, village) or "rel_catholic"
        if which == "village-feast":
            feasts = religion_calendar.catalog.get(rid)["holy_days"].get("festivals", [])
            day = min(d for d in (datetime.date(y, f["month"], f["day"]) for f in feasts for y in (today.year, today.year + 1))
                      if d >= today)
            minute = 15 * 60 + 20
        else:
            day = next(today + datetime.timedelta(days=k) for k in range(40)
                       if not holy_day.any_day_on(today + datetime.timedelta(days=k))
                       and not village_life.is_court_day(conn, village, today + datetime.timedelta(days=k)))
            minute = 18 * 60 + 40
        conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t", {"d": day, "t": minute})
        return {"pid": pid, "fort": fort, "town": village, "day": str(day), "minute": minute, "which": which}
    finally:
        ph.close_world(db, conn)


def _prepare_village(srv, staged):
    """Raise the village if it is not yet built, then stand the lord on its ground."""
    village = staged["town"]
    for _ in range(80):
        r = srv.post(f"/api/world/raise/{village}", {}, timeout=120.0)
        if r.get("done"):
            break
    srv.get(f"/api/world/settlement/{village}", timeout=600)
    srv.get(f"/api/dev/teleport/{village}")
    life = srv.get(f"/api/world/settlement/{village}/life", timeout=120)
    return {**staged, "green": life.get("green"), "drawn": len(life.get("people") or [])}


def _prepare_stall(srv, staged):
    """Raise the town if it is not yet built, then stand the lord in it."""
    town = staged["town"]
    for _ in range(80):
        r = srv.post(f"/api/world/raise/{town}", {}, timeout=120.0)
        if r.get("done"):
            break
    srv.get(f"/api/world/settlement/{town}", timeout=600)
    srv.get(f"/api/dev/teleport/{town}")
    life = srv.get(f"/api/world/settlement/{town}/life", timeout=120)
    return {**staged, "market_lot_index": life.get("market_lot_index"),
            "market_structure_id": life.get("market_structure_id"),
            "sellers": [p["id"] for p in life.get("people") or [] if p.get("stall")]}


def _stage_justice(world_db):
    """PUBLIC JUSTICE (Living Towns P6): the stall staging (the lord's county town on its market
    day), the clock at 11:40; a written townsman doomed by the lord to the stocks this morning (so
    the green's noon is today's) and another to the rope (the next dawn: the calendar's entry)."""
    import datetime
    from db import probe_harness as ph
    from db import justice_engine as je
    from db import punishments as pun
    from db import deeds
    out = _stage_stall(world_db)
    town = out["town"]
    day = datetime.date.fromisoformat(out["day"])
    db, conn = ph.open_world(world_db)
    try:
        conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                     {"d": day, "t": 11 * 60 + 40})
        je.configure(conn)
        deeds.configure(conn)
        pun.ensure_schema(conn)
        county = je.county_of(conn, town) or ""
        picks = []
        for q in ("MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode {id: $t}) "
                  "WHERE coalesce(c.is_placeholder, false) = false AND coalesce(c.is_dead, false) = false "
                  "AND coalesce(c.is_noble, false) = false AND NOT 'Player' IN c.roles RETURN c.id, c.roles",
                  "MATCH (s:LocationNode {id: $t})-[:CONTAINS]->(l:LocationNode)<-[:LOCATED_IN]-(c:Character) "
                  "WHERE coalesce(c.is_placeholder, false) = false AND coalesce(c.is_dead, false) = false "
                  "AND coalesce(c.is_noble, false) = false AND NOT 'Player' IN c.roles RETURN c.id, c.roles"):
            for cid, roles in ph.rows(conn, q, {"t": town}):
                if not ({"Reeve", "Mayor", "Sheriff", "Visiting"} & set(roles or [])):
                    picks.append(cid)
        picks = sorted(dict.fromkeys(picks))
        if len(picks) < 2:
            # an unraised town has no souls yet: two written townsmen of its own (every string
            # column written by the placeholder door, then marked written), anchored on its node
            from db.placeholder_generator import insert_placeholder_char
            for cid, nm in (("bench_pj_thief", "Wat Turner"), ("bench_pj_red", "Hob Fuller")):
                conn.execute("MATCH (c:Character {id: $c}) DETACH DELETE c", {"c": cid})
                insert_placeholder_char(conn, cid, nm, datetime.date(1036, 5, 1), "Male",
                                        roles=["Labourer"])
                conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = false",
                             {"c": cid})
                conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $t}) "
                             "CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "t": town})
            picks = ["bench_pj_red", "bench_pj_thief"]
            picks = [picks[1], picks[0]]
        sentenced = day.toordinal() * 1440 + 9 * 60 + 30
        thief, red = picks[0], picks[1]
        cs = je.case_of(conn, je.mint_case(conn, "bench_pj_stocks", "theft", accused_id=thief,
                                           county_id=county, court="hall", state="accused",
                                           minted_minute=sentenced - 600,
                                           detail={"identified": True}))
        r1 = je.apply_doom(conn, cs, "stocks", by="lord", at_abs=sentenced)
        ch = je.case_of(conn, je.mint_case(conn, "bench_pj_rope", "murder", accused_id=red,
                                           county_id=county, court="hall", state="accused",
                                           minted_minute=sentenced - 600,
                                           detail={"identified": True}))
        r2 = je.apply_doom(conn, ch, "hang", by="lord", at_abs=sentenced)
        names = {c: (ph.rows(conn, "MATCH (x:Character {id: $c}) RETURN x.name", {"c": c}) or [[c]])[0][0]
                 for c in (thief, red)}
        return {**out, "thief": thief, "red": red, "names": names, "county": county,
                "stocks": {k: r1.get(k) for k in ("ok", "doom", "reason")},
                "rope": {k: r2.get(k) for k in ("ok", "kind", "dawn", "reason")}}
    finally:
        ph.close_world(db, conn)


def _stage_towncourt(world_db):
    """THE LORD'S COURT IN TOWN (Living Towns 7c, 11-12), on the copy: a Town in the lord's county has its
    Town Hall raised (the town hall plan: the Hall with its dais), the reeve and four written townsfolk
    stand in that Hall, two matters of the town wait on the docket (told to the lord), and it is 13:30 - the
    reeve's office hours. The offer ("Hold court here") then stands in the Hall."""
    import datetime
    import json
    from db import clergy_gen, generate_on_demand as gd, justice_engine as je, reeves
    from db import probe_harness as ph
    from db.placeholder_generator import generate_dob, insert_placeholder_char
    db, conn = ph.open_world(world_db)
    try:
        pid, fort = ph.world_ids(conn)
        county = ph.rows(conn, "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS*1..3]->"
                               "(f:LocationNode {id: $f}) RETURN c.id", {"f": fort})[0][0]
        towns = ph.rows(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode) "
                              "WHERE s.type = 'Settlement' RETURN s.id, s.blob ORDER BY s.id", {"c": county})
        pick = None
        for sid, blob in towns:
            try:
                kind = (json.loads(blob or "{}") or {}).get("kind")
            except ValueError:
                kind = None
            if kind != "Town":
                continue
            lay, _ = gd.ensure_layout_geometry(conn, sid)
            idx = next((i for i, b in enumerate(lay.get("buildings") or []) if b.get("name") == "Town Hall"), None)
            if idx is None:
                continue
            raised = bool(clergy_gen._structures_of(conn, sid).get("Town Hall"))
            if not raised:                 # the first town whose hall is yet to be raised gets the new plan
                pick = (sid, idx)
                break
            if pick is None:
                pick = (sid, idx)
        if pick is None:
            raise RuntimeError("towncourt: no Town with a Town Hall lot in the lord's county")
        town, idx = pick
        hall_struct = (clergy_gen._structures_of(conn, town).get("Town Hall") or [None])[0]
        if not hall_struct:
            hall_struct, _made = gd.materialize_single_lot(conn, town, idx)
        from db import town_court as _tc
        hall_room = _tc._entrance_room(conn, hall_struct)     # the room the street door opens into: the Hall
        if not hall_room:
            raise RuntimeError(f"towncourt: {hall_struct} has no street-door room")
        today = ph.rows(conn, "MATCH (g:GameState) RETURN g.current_date")[0][0]
        if hasattr(today, "date"):
            today = today.date()
        conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                     {"d": today, "t": 13 * 60 + 30})
        reeve = reeves.ensure_reeve(conn, town)
        cast = {}
        for key, name, age in (("alice", "Alice Tanner", 34), ("bob", "Bob Tanner", 41),
                               ("wat", "Wat Miller", 52), ("edda", "Edda Wright", 29)):
            cid = f"tcbench_{key}"
            insert_placeholder_char(conn, cid, name, generate_dob(age, today), "Male" if key != "edda" and key != "alice" else "Female",
                                    is_noble=False, roles=["Resident"])
            conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = false", {"c": cid})
            clergy_gen._locate(conn, cid, town)
            cast[key] = cid
        day_ord = today.toordinal()
        cases = []
        for key, crime, acc, accuser in (("tcbench_theft", "theft", cast["bob"], cast["alice"]),
                                         ("tcbench_trespass", "trespass", cast["wat"], cast["edda"])):
            cid = je.mint_case(conn, key, crime, accused_id=acc, accuser_id=accuser, county_id=county,
                               fort_id=town, minted_minute=(day_ord - 2) * 1440, court="hall",
                               state="accused", detail={})
            je.mark_lord_told(conn, cid, (day_ord - 1) * 1440)
            cases.append(cid)
        return {"pid": pid, "fort": fort, "town": town, "county": county, "hall_struct": hall_struct,
                "hall_room": hall_room, "reeve": reeve, "cast": cast, "cases": cases}
    finally:
        ph.close_world(db, conn)


def _prepare_justice(srv, staged):
    """Raise the town and stand the lord in it (the stall preparation), then let the clock run to
    12:10 so the green's noon comes by the tick (punishments.on_tick, the town's own pass)."""
    info = _prepare_stall(srv, staged)
    before = (srv.get("/api/player/hud") or {}).get("time")
    tick = srv.post("/api/tick", {"minutes": 30, "skip_idle": True}, timeout=600) or {}
    after = (srv.get("/api/player/hud") or {}).get("time")
    life = srv.get(f"/api/world/settlement/{staged['town']}/life", timeout=120) or {}
    ppl = life.get("people") or []
    return {**info, "clock": [before, after], "tick_keys": sorted(tick)[:12],
            "thief_drawn": any(p["id"] == staged.get("thief") for p in ppl),
            "held": [p["id"] for p in ppl if p.get("held")],
            "watching": [p["id"] for p in ppl if "Watching" in (p.get("activity") or "")],
            "drawn": len(ppl)}
def _prepare_towncourt(srv, staged):
    """The lord, the reeve, the parties and a bystander stood in the Hall; a minute ticked so the room is live."""
    room = staged["hall_room"]
    srv.get(f"/api/dev/teleport/{room}")
    for cid in [staged["reeve"], *staged["cast"].values()]:
        try:
            srv.get(f"/api/dev/place/{cid}/{room}")
        except Exception as exc:
            staged.setdefault("place_errors", []).append(f"{cid}: {exc}")
    srv.tick(1)
    return dict(staged)


SHOP_LEAD_DAYS = 3


def _stage_shop(world_db):
    """THE SHOP REDESIGN (user 11-11): the stall staging, but SHOP_LEAD_DAYS before the market day
    (13:30), so _prepare_shop can place two orders at the town's Tailor and ride the clock on to
    the market day with one of them ready."""
    import datetime
    from db import probe_harness as ph
    out = _stage_stall(world_db)
    day = datetime.date.fromisoformat(out["day"]) - datetime.timedelta(days=SHOP_LEAD_DAYS)
    db, conn = ph.open_world(world_db)
    try:
        conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                     {"d": day, "t": 13 * 60 + 30})
        conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 12000", {"p": out["pid"]})
    finally:
        ph.close_world(db, conn)
    return {**out, "lead_from": str(day)}


def _prepare_shop(srv, staged):
    """Raise the town; raise its Bakery and its Tailor (or the nearest maker); stand the lord in the
    Tailor's and order two pieces there (the quickest and the slowest); ride the clock on to the
    market day so the quick one is ready; then stand him in the street."""
    info = _prepare_stall(srv, staged)
    town = staged["town"]
    lay = srv.get(f"/api/world/settlement/{town}", timeout=600) or {}
    blds = ((lay.get("layout") or {}).get("buildings")) or lay.get("buildings") or []
    kinds = [(i, (b.get("kind") or b.get("name") or ""), b) for i, b in enumerate(blds)]

    def lot_of(pred):
        for i, k, b in kinds:
            if pred(k):
                return i, b
        return None, None

    picks = {}
    for key, pred in (("bakery", lambda k: k == "Bakery"),
                      ("tailor", lambda k: k in ("Tailor", "Draper")),
                      ("mercer", lambda k: k == "Mercer"),
                      ("smith", lambda k: k in ("Blacksmith", "Smithy"))):
        i, b = lot_of(pred)
        if i is None:
            continue
        sid = b.get("structure_id") or (srv.get(f"/api/world/settlement/{town}/lot/{i}", timeout=120) or {}).get("structure_id")
        picks[key] = {"lot": i, "sid": sid, "kind": b.get("kind") or b.get("name"), "title": b.get("title") or "",
                      "x": b.get("x"), "z": b.get("z")}
    orders = []
    t = picks.get("tailor")
    if t and t.get("sid"):
        # in at its door (a teleport to a Structure lands in its street by the arrival law)
        srv.post("/api/room/travel", {"room_id": t["sid"]}, timeout=120)
        v = srv.get(f"/api/trade/shop/{t['sid']}", timeout=60) or {}
        ks = sorted(((v.get("commission") or {}).get("kinds") or []), key=lambda k: k.get("days", 0))
        for k in ([ks[0], ks[-1]] if len(ks) > 1 else ks):
            orders.append(srv.post("/api/trade/commission", {"sid": t["sid"], "spec": {"g": k["g"]}}, timeout=60))
    for _ in range(SHOP_LEAD_DAYS):
        srv.post("/api/tick", {"minutes": 1440, "skip_idle": True}, timeout=600)
    srv.get(f"/api/dev/teleport/{town}")
    life = srv.get(f"/api/world/settlement/{town}/life", timeout=120) or {}
    return {**info, "shops": picks, "orders": [{k: o.get(k) for k in ("ok", "reason", "phrase", "due_date")}
                                               for o in orders],
            "market_lot_index": life.get("market_lot_index"),
            "market_structure_id": life.get("market_structure_id"),
            "sellers": [p["id"] for p in life.get("people") or [] if p.get("stall")]}


JEWEL_CITIES_MAX = 8      # cities _prepare_jewel raises looking for a Jeweler


def _stage_jewel(world_db):
    """THE JEWELLER'S CLIENT (11-12): the cities of the world (a Settlement whose blob says City,
    or whose county is rich enough to be one, the trade engine's own rule), the lord with coin at
    10:30, and some jewellery of his own minted the counter's way (clothes_shop.mint_for, so it
    is carried and reachable anywhere): three rings, a chain and a circlet."""
    import json as _json
    from db import probe_harness as ph
    from db import clothes_shop
    from db import finance_model as fm
    db, conn = ph.open_world(world_db)
    try:
        pid, fort = ph.world_ids(conn)
        cities = []
        for sid, sblob, cblob in ph.rows(
                conn, "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(s:LocationNode) "
                      "WHERE s.type = 'Settlement' RETURN s.id, s.blob, c.blob ORDER BY s.id"):
            try:
                kind = (_json.loads(sblob or "{}") or {}).get("kind")
                mult = float((_json.loads(cblob or "{}") or {}).get("wealth_mult") or 1.0)
            except Exception:
                kind, mult = None, 1.0
            if kind == "City" or (kind not in ("Town",) and mult >= fm.CITY_WEALTH_MULT_MIN):
                cities.append(sid)
        conn.execute("MATCH (g:GameState) SET g.current_time = $t", {"t": 10 * 60 + 30})
        conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 40000", {"p": pid})
        owned = {}
        for key, inst in (
                ("ring_gold", {"g": "plain_ring", "slot": "ring", "fabric": "gold", "trim": "ruby"}),
                ("ring_signet", {"g": "signet_ring", "slot": "ring", "fabric": "silver"}),
                ("ring_gilt", {"g": "plain_ring", "slot": "ring", "fabric": "gilt", "trim": "garnet"}),
                ("chain", {"g": "chain", "slot": "neck", "fabric": "gold"}),
                ("circlet", {"g": "circlet", "slot": "circlet", "fabric": "silver", "trim": "pearl"})):
            owned[key] = clothes_shop.mint_for(conn, pid, dict(inst, pattern="plain"))
        return {"pid": pid, "fort": fort, "cities": cities, "owned": owned}
    finally:
        ph.close_world(db, conn)


def _prepare_jewel(srv, staged):
    """Raise the cities in turn until one holds a Jeweler; stand the lord inside it."""
    tried = []
    for city in staged["cities"][:JEWEL_CITIES_MAX]:
        for _ in range(80):
            r = srv.post(f"/api/world/raise/{city}", {}, timeout=180.0)
            if r.get("done"):
                break
        lay = srv.get(f"/api/world/settlement/{city}", timeout=600) or {}
        blds = ((lay.get("layout") or {}).get("buildings")) or lay.get("buildings") or []
        tried.append({"city": city, "kinds": sorted({str(b.get("kind") or "") for b in blds})[:60]})
        for i, b in enumerate(blds):
            if (b.get("kind") or b.get("name")) != "Jeweler":
                continue
            sid = b.get("structure_id") or (srv.get(f"/api/world/settlement/{city}/lot/{i}", timeout=120)
                                            or {}).get("structure_id")
            if not sid:
                continue
            srv.get(f"/api/dev/teleport/{city}")
            t = srv.post("/api/room/travel", {"room_id": sid}, timeout=120)
            return {**staged, "city": city, "jeweler": {"lot": i, "sid": sid, "title": b.get("title") or "",
                                                       "room": (t or {}).get("room_id")}, "tried": tried}
    return {**staged, "city": None, "jeweler": None, "tried": tried}


def _stage_crimeflow(world_db):
    """crime-flow G2 (ui_crimeflow.mjs): the lord is TOLD of a crime in his own lands, the way word
    reaches him in play (deeds.learn via 'told', from the soul who told him the opening's skim, else
    one of his court) - the newest theft or assault there by a living soul that he does not know
    yet (a world saved before its first day's crimes holds none: then a theft in his keep is
    recorded by deeds.record, its doer and wronged souls of the keep). Before You then holds a brought
    crime (Open a case / Let it lie / Keep it quiet). Nothing else is written."""
    from db import probe_harness as ph
    from db import deeds
    import justice_api
    db, conn = ph.open_world(world_db)
    try:
        pid, fort = ph.world_ids(conn)
        justice_api.configure(conn)

        def rows(q, prm=None):
            r = conn.execute(q, prm or {})
            out = []
            while r.has_next():
                out.append(r.get_next())
            return out
        places, counties = justice_api._player_counties(pid, conn)
        spots = set(places) | set(counties)
        known = {r[0] for r in rows("MATCH (c:Character {id: $p})-[:KNOWS_DEED]->(d:Deed) RETURN d.id", {"p": pid})}
        cand = rows("MATCH (a:Character)-[r:INVOLVED_IN]->(d:Deed) WHERE d.kind IN ['theft', 'assault'] "
                    "AND r.role = 'actor' AND coalesce(a.is_dead, false) = false AND a.id <> $p "
                    "RETURN d.id, d.fort_id, d.county_id, a.id, a.name ORDER BY d.minute DESC, d.id LIMIT 600",
                    {"p": pid})
        pick = next((c for c in cand if c[0] not in known and (c[1] in spots or c[2] in spots)), None)
        src = rows("MATCH (c:Character {id: $p})-[r:KNOWS_DEED]->(d:Deed) WHERE d.origin = 'opening' "
                   "AND r.source <> '' RETURN r.source LIMIT 1", {"p": pid})
        teller = src[0][0] if src else ""
        made = False
        if not pick:
            # a world saved before its first day's crimes were struck holds none yet: one theft in his own
            # keep, recorded by the game's own deeds.record (law_of names the crime) - a living soul of
            # the keep the doer, another the wronged, a few hours ago
            from db import drama_engine as de, justice_engine as je
            souls = rows("MATCH (c:Character)-[:SLEEPS_AT]->(:LocationNode)<-[:CONTAINS]-(:LocationNode)"
                         "<-[:CONTAINS]-(f:LocationNode {id: $f}) WHERE coalesce(c.is_dead, false) = false "
                         "AND c.id <> $p AND NOT 'Player' IN c.roles RETURN DISTINCT c.id, c.name ORDER BY c.id",
                         {"f": fort, "p": pid})
            # souls he can NAME (deeds.viewer_namer().knows): a theft by "a guard" names no one he can talk to
            nm = deeds.viewer_namer(conn, pid)
            souls = [x for x in souls if x[1] and nm.knows(x[0])]
            if len(souls) < 2:
                return {"pid": pid, "fort": fort, "crime": None, "why": f"no unknown crime in his lands, and too few souls in the keep ({len(souls)})"}
            doer, victim = souls[len(souls) // 3], souls[(2 * len(souls)) // 3]
            did = deeds.record(conn, "theft", doer[0], victim_id=victim[0], fort_id=fort,
                               county_id=je.county_of(conn, fort) or "", minute=int(de.now_abs(conn)) - 300,
                               facts=("a silver cup",))
            if not did:
                return {"pid": pid, "fort": fort, "crime": None, "why": "deeds.record refused the theft"}
            pick, made = (did, fort, "", doer[0], doer[1]), True
        did = pick[0]
        # told IN PLAY at this minute: deeds.learn then releases any opening-pace hold on it, and
        # the docket's sweep takes it as heard in person (bearer.mark_seen), not news for a digest
        from db import bearer, drama_engine as de2
        new = deeds.learn(conn, pid, did, "told", minute=int(de2.now_abs(conn)), queue=False, source=teller)
        bearer.mark_seen(conn, f"deed:{did}")
        return {"pid": pid, "fort": fort, "crime": {"deed_id": did, "doer_id": pick[3], "doer": pick[4],
                                                     "teller": teller, "learned": bool(new), "recorded": made}}
    finally:
        ph.close_world(db, conn)


def _stage_deeds(world_db):
    """The lord with deeds (deeds_ui_probe.stage_deeds) on a MOOT MORNING: the
    clock is set to the next moot day at eight, so the HUD's moot notice is due
    ('The moot sits at nine in the great hall'); no sitting is seeded - the
    notice is the HUD's, not the hall's."""
    import datetime
    from db import probe_harness as ph
    from db import drama_engine as de
    from db import justice_engine as je
    from db import justice_model as jm
    from db import deeds
    from db import deeds_ui_probe as dup
    from db import moot_probe as mp
    db, conn = ph.open_world(world_db)
    try:
        ph.wire(conn)
        je.configure(conn)
        deeds.configure(conn)
        pid, county, fort = mp._player_seat(conn)
        if not (pid and county and fort):
            raise RuntimeError("deeds: the lord holds no county seat in this world")
        today = mp._today_ord(conn)
        day = jm.next_moot_day(today)
        conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = 480",
                     {"d": datetime.date.fromordinal(day)})
        staged = dup.stage_deeds(conn, pid, fort, county, int(de.now_abs(conn)))
    finally:
        ph.close_world(db, conn)
    return {"pid": pid, "fort": fort, "county": county, **staged}


def _stage_w3ui(world_db):
    """Realm statecraft wave 3 (3.4): the lord's realm and five crowns
    (alliance_probe's fixture: his realm and every duke freed into a crown
    of its own, on this COPY), then through the game's own doors - a promise
    between his house and B's (matches' keyed pair, rm.betroth) and the pact
    on it; the same with D; a war of his upon C that B has joined
    (war_engine.join_side) and a call to D riding by courier; E left unbound
    (the talk partner). A promised child and a soul to seek a match for are
    named for the dossier shots."""
    import datetime
    from db import probe_harness as ph
    db, conn = ph.open_world(world_db)
    try:
        ph.wire(conn)
        from db import alliance_probe as ap
        from db import alliances as al, diplomacy as dp, kin, matches
        from db import religion_mechanics as rm, war_engine as we
        F = ap.Fix(conn)
        if not F.ok:
            raise RuntimeError("w3ui: the world has too few crowns for the fixture")
        F.clear_truces()
        pid, day = F.pid, F.now()
        _p, fort = ph.world_ids(conn)
        myk = al.realm_key(conn, F.A)
        today = datetime.date.fromordinal(day)
        bonds = {}

        def age(c):
            ch = rm._char(conn, c) or {}
            return rm._age(ch, today) if ch.get("dob") else None

        # A house of few unwed souls has none left for the forms once two
        # pacts are bound: on this COPY, the lord's wed close kin (never the
        # lord) are unwed until three stand free.
        free = matches._unwed_kin(conn, pid, set())
        for c in sorted(kin.close_kin(conn, pid) - {pid}):
            if len(free) >= 3:
                break
            if rm.spouses_of(conn, c) and (age(c) or 0) >= 16:
                conn.execute("MATCH (a:Character {id: $a})-[m:MARRIED_TO]->(:Character) DELETE m", {"a": c})
                conn.execute("MATCH (:Character)-[m:MARRIED_TO]->(a:Character {id: $a}) DELETE m", {"a": c})
                free = matches._unwed_kin(conn, pid, set())

        def promise(top, keep):
            """A promise between the lord's house and `top`'s through the
            game's own door, keeping `keep` free; a child's pair first."""
            ours = [c for c in matches._unwed_kin(conn, pid, set()) if c not in keep]
            theirs = matches._unwed_kin(conn, F.r[top], set())
            pairs = sorted(((a, b) for a in ours for b in theirs),
                           key=lambda ab: (min(age(ab[0]) or 99, age(ab[1]) or 99) >= 16, ab))
            for a, b in pairs[:40]:
                ok, _why, wed = rm.can_betroth(conn, a, b)
                if ok and rm.betroth(conn, a, b, wed):
                    al.invalidate()
                    bonds[top] = [a, b]
                    return [a, b]
            return None

        keep = set(free[-1:])               # one soul left for Seek a match
        for top in (F.B, F.D, F.F):          # a rite joins one faith: try three
            if len(bonds) >= 2:
                break
            pair = promise(top, keep)
            if pair:
                al.consent(conn, myk, top, day, pair)
                al.invalidate()
        allied = [t for t in (F.B, F.D, F.F) if al.allied(conn, myk, t)]
        war = F.war(F.A, F.C)
        # The lord has heard of his own war (the war cards' rumor gate).
        from db import drama_engine
        evs = [r[0] for r in ap.rows(conn, "MATCH (e:EventNode) WHERE e.type = 'war_event' "
                                           "AND e.subject_id = $w RETURN e.id ORDER BY e.id",
                                     {"w": war["id"]})]
        if not evs:
            # dated today: an old EventNode is swept at boot with the stale news
            evs = [we._mint_event(conn, war, "declared", day, "War is declared.")]
        for ev in evs:
            drama_engine._pin_rumor(conn, pid, ev, day * 1440, "evidence")
        joined = None
        if allied:
            joined = we.join_side(conn, war, "attacker", allied[0], day)
        # The second ally is left for the bench to CALL through the war card's
        # own chip and the form it opens (the real path, sealed in the shot).
        called = None
        # The dossier shots: a promised child (either house's), and a soul of
        # the lord's own house a match may still be sought for.
        promised = None
        for pair in bonds.values():
            for c in pair:
                if (age(c) or 99) < 16:
                    promised = c
        if not promised:
            # Two other ruling houses' children, promised by their houses.
            by_house = {}
            for k, par in ap.rows(conn, "MATCH (p:Character)-[:HOLDS_TITLE]->(:TitleNode), "
                                        "(p)-[:IS_PARENT_OF]->(k:Character) "
                                        "WHERE coalesce(k.is_dead, false) = false "
                                        "RETURN DISTINCT k.id, p.id ORDER BY k.id, p.id"):
                if par != pid and 2 <= (age(k) or 0) < 16 and not rm.betrothed_of(conn, k):
                    by_house.setdefault(par, []).append(k)
            houses = sorted(by_house)
            tries = 0
            for i, ha in enumerate(houses):
                for hb in houses[i + 1:]:
                    for a in by_house[ha]:
                        for b in by_house[hb]:
                            tries += 1
                            if promised or tries > 400:
                                break
                            ok, _why, wed = rm.can_betroth(conn, a, b)
                            if ok and rm.betroth(conn, a, b, wed):
                                promised = a
        seek = None
        taken = matches.souls_in_flight(conn)
        for c in sorted(kin.close_kin(conn, pid)):
            if c in taken or rm.spouses_of(conn, c) or rm.betrothed_of(conn, c):
                continue
            ch = rm._char(conn, c) or {}
            if ch.get("dob") and not ch.get("dead") and rm._age(ch, today) >= 2:
                seek = c
                break
        # LB_ECON_MONTH=1 (scarcity UI shots): strike the finance month on this COPY - six weeks of
        # the daily pass (the folk month settles in the next month's first weekly step) - so the
        # Household/Stores/Trade tabs have a wage book, a folk month, a portion book and a trade
        # month to show. Off by default: the statecraft shots never need it.
        if os.environ.get("LB_ECON_MONTH"):
            from db import finance_engine as _fe_ui
            # A second county for the lord (v2.17 shots: "Your other castles" needs a castle he
            # holds beyond his seat): on this COPY, the first other Count title whose county has a
            # castle passes to him - the castellan, the reduced household and the barns then run.
            forts_ui = _fe_ui._county_forts(conn)
            mine_ui = {r[0] for r in ap.rows(conn, "MATCH (p:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) "
                                                   "RETURN t.id", {"p": pid})}
            for (tid_ui, holder_ui) in ap.rows(conn, "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode {tier: 'Count'}) "
                                                     "RETURN t.id, h.id ORDER BY t.id"):
                if tid_ui in mine_ui or holder_ui == pid or not forts_ui.get(tid_ui[len("title_"):]):
                    continue
                conn.execute("MATCH (h:Character {id: $h})-[r:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE r",
                             {"h": holder_ui, "t": tid_ui})
                conn.execute("MATCH (p:Character {id: $p}), (t:TitleNode {id: $t}) CREATE (p)-[:HOLDS_TITLE]->(t)",
                             {"p": pid, "t": tid_ui})
                break
            _fe_ui.daily_pass(conn, day + 42, [])
    finally:
        ph.close_world(db, conn)
    return {"pid": pid, "fort": fort,
            "mine": myk, "B": F.B, "C": F.C, "D": F.D, "E": F.E, "rE": F.r[F.E],
            "allied": allied, "bonds": bonds, "war": war["id"],
            "joined": joined, "called": (called or {}).get("ok"),
            "promised": promised, "seek": seek}


def _stage_ui_extras(world_db, base):
    """ui_shots: on the w3ui world copy, before boot - for the unbound realm E a spy report, an
    embassy trade picture and one secret (each through realm_knowledge's own writers; the secret
    learned through deeds.learn), and a lifeline offer held for the lord's county (cogs._raise_offer)."""
    from db import probe_harness as ph
    db, conn = ph.open_world(world_db)
    ex = {}
    try:
        ph.wire(conn)
        from db import realm_knowledge as rk, secret_store, deeds, cogs, manpower, econ
        pid, top = base["pid"], base["E"]
        day = rk.today_ord(conn)
        ex["realm"] = top
        rk.record_report(conn, pid, top, day, rk.snapshot_figures(conn, top))
        ex["report"] = True
        pic = rk.trade_picture(conn, top)
        rk.record_trade(conn, pid, top, day, day + 400, pic)
        ex["trade"] = pic
        ruler = base.get("rE")
        secrets = secret_store.read(conn, ruler) if ruler else []
        pick = next((x for x in secrets if x.get("deed_id")), None)
        if pick:
            deeds.learn(conn, pid, pick["deed_id"], "evidence", day * 1440, feel=False, queue=False)
            rk.record_secret(conn, pid, top, day, ruler, pick.get("kind") or "", pick["deed_id"])
            ex["secret"] = {"deed_id": pick["deed_id"], "kind": pick.get("kind"), "text": (pick.get("text") or "")[:80]}
        else:
            ex["secret"] = None
            ex["secret_why"] = f"secret_store.read({ruler}) returned {len(secrets)} entries, none with a deed_id"
        # the lifeline offer, for the first county title the lord holds
        titles = [r[0] for r in conn.execute(
            "MATCH (p:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id ORDER BY t.id",
            {"p": pid}).get_all()]
        ex["titles"] = titles
        for t in titles:
            cid = manpower.county_of_title(conn, t)
            if not cid:
                continue
            nm = (conn.execute("MATCH (l:LocationNode {id: $i}) RETURN l.name", {"i": cid}).get_all() or [[cid]])[0][0]
            fin = cogs._load_fin_state(conn)
            j = {"trip_id": "ui_shots_trip"}
            cogs._raise_offer(conn, fin, j, "tools_crate", 6, cid, t, "ui_port", nm, day)
            cogs._save_fin_state(conn, fin)
            ex["offer"] = {"title": t, "county": cid, "name": nm}
            break
        if "offer" not in ex:
            ex["offer"] = None
    finally:
        ph.close_world(db, conn)
    return ex


def stage(kind, world_dir):
    """Pre-boot staging of one kind on <world_dir>/world.kuzu; returns a dict."""
    _backend_on_path()
    os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
    world_db = os.path.join(world_dir, "world.kuzu")
    if kind == "inn":
        return _stage_inn(world_dir)
    if kind == "muster":
        return _stage_muster(world_db)
    if kind in ("riding", "halt"):
        return _stage_journey(world_db, halt=(kind == "halt"))
    if kind == "road":
        return _stage_journey(world_db, halt=False, road=True)
    if kind in ("deeds", "mootmorn"):
        return _stage_deeds(world_db)
    if kind == "w3ui":
        out = _stage_w3ui(world_db)
        try:
            out["extras"] = _stage_ui_extras(world_db, out)
        except Exception as exc:       # the extras are optional: the shots say what is missing
            import traceback
            traceback.print_exc()
            out["extras"] = {"error": f"{type(exc).__name__}: {exc}"}
        return out
    if kind == "clothes":
        return _stage_clothes(world_db)
    if kind == "stall":
        return _stage_stall(world_db)
    if kind in ("fair", "feast"):
        return _stage_townday(world_db, kind)
    if kind in ("village", "village-feast"):
        return _stage_village(world_db, kind)
    if kind == "shop":
        return _stage_shop(world_db)
    if kind == "giftwear":
        return _stage_giftwear(world_db)
    if kind == "justice":
        return _stage_justice(world_db)
    if kind == "services":
        return _stage_services(world_db)
    if kind == "jewel":
        return _stage_jewel(world_db)
    if kind == "towncourt":
        return _stage_towncourt(world_db)
    if kind == "crimeflow":
        return _stage_crimeflow(world_db)
    if kind in ("home", "keep"):
        from db import probe_harness as ph
        db, conn = ph.open_world(world_db)
        try:
            pid, fort = ph.world_ids(conn)
        finally:
            ph.close_world(db, conn)
        return {"pid": pid, "fort": fort}
    raise ValueError(f"unknown staging {kind!r}")


def run_stage_subprocess(python_exe, kind, world_dir, timeout=900):
    """Run stage() in a child (MAIN venv python, cwd = this checkout's backend)."""
    import subprocess
    out_json = os.path.join(world_dir, f"_stage_{kind}.json")
    env = dict(os.environ, SOVEREIGN_WORLD_DIR=world_dir, SOVEREIGN_NO_LLM="1",
               SOVEREIGN_PROBE_SRC_DB=os.path.join(world_dir, "world.kuzu"),
               SOVEREIGN_PROMPT_LOG_DIR=world_dir, PYTHONIOENCODING="utf-8")
    r = subprocess.run([python_exe, os.path.abspath(__file__), "stage", kind, world_dir, out_json],
                       cwd=BACKEND, env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout)
    if r.returncode != 0 or not os.path.exists(out_json):
        tail = "\n".join((r.stdout + "\n" + r.stderr).strip().splitlines()[-40:])
        raise RuntimeError(f"staging {kind!r} failed (exit {r.returncode}):\n{tail}")
    with open(out_json, "r", encoding="utf-8") as f:
        return json.load(f)


# ---------------------------------------------------------------------------
# AFTER boot (the bench process, over HTTP)
# ---------------------------------------------------------------------------

def _prepare_muster(srv, staged):
    """muster_scenario's HTTP phase up to the pulses: plan, confirm, stand
    the lord at the muster."""
    hud = srv.get("/api/player/hud")
    home = (hud.get("home") or {}).get("id") or staged["fort"]
    srv.get(f"/api/dev/teleport/{home}")
    opts = srv.get("/api/travel/plan/options")
    offered = [c["id"] for c in (opts.get("companions") or [])]
    comps = [c for c in (staged["warm"], staged["cold"], staged.get("third")) if c]
    missing = [c for c in comps if c not in offered]
    if staged["warm"] in missing or staged["cold"] in missing:
        raise RuntimeError(f"muster: the planner does not offer {missing} (offered {offered[:12]})")
    comps = [c for c in comps if c in offered]
    n_guards = min(MAX_GUARDS, int((opts.get("caps") or {}).get("guards") or 0))
    world = srv.get("/api/world/overworld", timeout=300)
    nav = (hud.get("location") or {}).get("nav") or {}
    px, py = float(nav.get("x") or 0), float(nav.get("y") or 0)
    setts = sorted((l for l in world.get("locations", []) if l.get("type") == "Settlement"),
                   key=lambda l: ((l["x"] - px) ** 2 + (l["y"] - py) ** 2, l["id"]))
    body = None
    for s in setts[:25]:
        b = {"target_id": s["id"], "mode": "horse", "companions": comps,
             "guards": n_guards, "provision_days": 3, "depart": "asap"}
        try:
            pv = srv.post("/api/travel/plan/preview", b, timeout=60.0)
        except RuntimeError:
            continue
        if pv.get("ok") and not pv.get("trivial"):
            b["plan_token"] = pv.get("plan_token")
            body = b
            break
    if body is None:
        raise RuntimeError("muster: no destination the planner accepts")
    conf = srv.post("/api/travel/plan/confirm", body, timeout=120.0)
    pending = conf.get("pending") or {}
    if not (conf.get("ok") and pending.get("mustered")):
        raise RuntimeError(f"muster: the plan did not muster: {conf}")
    muster = pending.get("muster") or {}
    srv.get(f"/api/dev/teleport/{muster.get('node')}")
    pend = srv.get("/api/travel/pending")
    if pend.get("at_muster") is not True:
        raise RuntimeError(f"muster: the lord is not at the muster: {pend}")
    return {**staged, "home": home, "companions": comps, "guards_asked": n_guards,
            "destination": body["target_id"], "muster": muster,
            "rows": pend.get("muster_status")}


def _prepare_home(srv, staged):
    hud = srv.get("/api/player/hud")
    home = (hud.get("home") or {}).get("id") or staged["fort"]
    srv.get(f"/api/dev/teleport/{home}")
    return {**staged, "home": home}


def _prepare_keep(srv, staged):
    """The lord in his keep's Great Hall at a lively hour (10:15), found the
    way parley-dock-probe.spec.ts finds it: the fort's Keep lot, its building,
    its Great Hall. Returns the keep's structure id and the hall's room id."""
    hud = srv.get("/api/player/hud")
    home = (hud.get("home") or {}).get("id") or staged["fort"]
    try:        # a warm-up only: an older world's cached plan may lack a field the audit reads
        srv.get(f"/api/dev/plan_audit/{home}", timeout=300)
    except RuntimeError as exc:
        print(f"[look-bench] plan audit skipped: {str(exc)[:200]}")
    s = srv.get(f"/api/world/settlement/{home}", timeout=300)
    blds = (s.get("layout") or {}).get("buildings") or []
    idx = next((i for i, b in enumerate(blds) if b.get("name") == "Keep"), None)
    if idx is None:
        raise RuntimeError(f"keep: {home} has no Keep lot")
    lot = srv.get(f"/api/world/settlement/{home}/lot/{idx}", timeout=300)
    b = srv.get(f"/api/world/building/{lot['structure_id']}", timeout=300)
    hall = next((r for r in b.get("rooms") or [] if r.get("name") == "Great Hall"), None)
    if not hall:
        raise RuntimeError("keep: the keep has no Great Hall")
    srv.get(f"/api/dev/teleport/{hall['id']}")
    t = srv.tick(1)
    hh, mm = (int(x) for x in str(t.get("time")).split(":")[:2])
    delta = (10 * 60 + 15 - (hh * 60 + mm) + 1440) % 1440
    if delta:
        srv.tick(delta)
    room = srv.room() or {}
    return {**staged, "home": home, "keep": lot["structure_id"], "hall": hall["id"],
            "npcs": [{"id": n.get("id"), "name": n.get("name")} for n in (room.get("npcs") or [])]}


def _prepare_inn(srv, staged):
    """Stand the lord in the taproom and tick a minute: the venue pass seats
    the evening's patrons; /api/room then books the performer onto a stool.
    The guest chamber and the yard are found among the inn's own rooms."""
    srv.get(f"/api/dev/teleport/{staged['taproom']}")
    srv.tick(1)
    room = srv.room() or {}
    b = srv.get(f"/api/world/building/{staged['inn']}", timeout=300)
    rooms = sorted(b.get("rooms") or [], key=lambda r: (str(r.get("name")), str(r.get("id"))))
    chamber = next((r for r in rooms if str(r.get("name")).startswith("The ")
                    and str(r.get("name")).endswith("Chamber")), None)
    yard = next((r for r in rooms if r.get("name") == "Yard & Stables"), None)
    loft = next((r for r in rooms if r.get("name") == "Common Loft"), None)
    cellar = next((r for r in rooms if r.get("name") in ("Cellar & Storeroom", "Kitchen & Storeroom")), None)
    bars = sorted((a for a in b.get("asset_points") or [] if a.get("name") == "Service Bar"),
                  key=lambda a: (a.get("room_id") != staged["taproom"], str(a.get("id"))))
    bar = bars[0] if bars else None
    return {**staged, "room_npcs": len(room.get("npcs") or []),
            "bar": [float(bar["local_x"]), float(bar["local_y"])] if bar else None,
            "room_performer": room.get("performer"), "venue": room.get("venue"),
            "chamber": (chamber or {}).get("id"), "chamber_name": (chamber or {}).get("name"),
            "yard": (yard or {}).get("id"), "loft": (loft or {}).get("id"),
            "cellar": (cellar or {}).get("id")}


def prepare(kind, srv, staged):
    """Post-boot HTTP preparation; returns the info the browser driver gets."""
    if kind == "inn":
        return _prepare_inn(srv, staged)
    if kind == "muster":
        return _prepare_muster(srv, staged)
    if kind in ("home", "mootmorn"):
        return _prepare_home(srv, staged)
    if kind in ("keep", "deeds", "crimeflow"):
        return _prepare_keep(srv, staged)
    if kind == "clothes":
        return _prepare_keep(srv, staged)
    if kind in ("stall", "fair", "feast"):
        return _prepare_stall(srv, staged)
    if kind in ("village", "village-feast"):
        return _prepare_village(srv, staged)
    if kind == "shop":
        return _prepare_shop(srv, staged)
    if kind == "jewel":
        return _prepare_jewel(srv, staged)
    if kind == "towncourt":
        return _prepare_towncourt(srv, staged)
    if kind == "giftwear":
        # The lord in his hall, and the soul he gave the garment to stood there with him.
        info = _prepare_keep(srv, staged)
        try:
            srv.get(f"/api/dev/place/{staged['target']}/{info['hall']}")
        except Exception as exc:
            info["place_error"] = str(exc)
        return info
    if kind == "justice":
        return _prepare_justice(srv, staged)
    if kind == "services":
        # The lord in his hall with the Warden and the miser beside him (the talk's loan tiles); the
        # post house and the stables are visited by the driver (teleport to their rooms).
        info = _prepare_keep(srv, staged)
        for key in ("warden", "miser"):
            try:
                srv.get(f"/api/dev/place/{staged[key]}/{info['hall']}")
            except Exception as exc:
                info[f"{key}_place_error"] = str(exc)
        # A letter of his left at the post house, bound for a soul in another place: sealed over HTTP
        # with the lord standing in the house (staged letters are dispatched by the first tick's daily
        # pass, so a staged one would already be on the road).
        letter = None
        if staged.get("recipient"):
            srv.get(f"/api/dev/teleport/{staged['post_room']}")
            letter = srv.post("/api/letter/send", {"recipient_cid": staged["recipient"],
                                                   "body": "The harvest is in, and the roads are dry."},
                              timeout=120)
            srv.get(f"/api/dev/teleport/{info['hall']}")
        return {**info, "letter": letter,
                **{k: staged[k] for k in ("post_room", "stables_room", "warden", "miser")}}
    if kind == "w3ui":
        # The lord in his hall, and E's ruler stood there with him (the talk's
        # Statecraft group needs one who can bind his house, face to face).
        info = _prepare_keep(srv, staged)
        if staged.get("rE"):
            try:
                srv.get(f"/api/dev/place/{staged['rE']}/{info['hall']}")
            except Exception as exc:
                info["place_error"] = str(exc)
        return info
    # riding / halt: the client finds the journey as after any load. Ask
    # once so a failure to read it is the bench's error, not a blank shot.
    st = srv.get("/api/travel/status")
    j = st.get("journey") or {}
    if not j:
        raise RuntimeError(f"{kind}: no live journey after boot: {st}")
    return {**staged, "status_state": j.get("state"), "to_name": j.get("to_name")}


if __name__ == "__main__":
    # python look_bench_states.py stage <kind> <world_dir> <out.json>
    if len(sys.argv) != 5 or sys.argv[1] != "stage":
        sys.exit("usage: look_bench_states.py stage <muster|riding|halt|road|home|inn> <world_dir> <out.json>")
    sys.stdout.reconfigure(line_buffering=True)
    info = stage(sys.argv[2], sys.argv[3])
    with open(sys.argv[4], "w", encoding="utf-8") as f:
        json.dump(info, f, indent=2, default=str)
    print(f"[look-bench] staged {sys.argv[2]}: {json.dumps(info, default=str)[:600]}")
