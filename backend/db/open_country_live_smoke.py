"""LIVE smoke for Open Country -- REAL LLM, real uvicorn, a world COPY.

Drives the wild the way the client does, over HTTP only (scenario_harness, as inn_live_smoke
and wild_scenario do), by day, with ONE companion at the lord's heels:

   1  a REAL Riverbank point and its REAL Fishing Shack (the test world's own nodes; only the
      shack's coordinates are nudged to 0.42 map units from its point, the geometry wild_scenario
      proves, because the old test world sited landmarks 15+ units from their points -- hours on
      foot): the lord at the point's scene, a warm companion on his tail;
   2  /api/world/building/<point>: scene.biome == Riverbank, scene.water set; /api/room carries
      `wild_menu` with fish, walk and sit_water, all open;
   3  FISH (POST /api/act): ok, `wild.found` or a clean nothing, ~90 minutes billed per try;
      repeated until a fresh_fish is found or four tries. The START DAY is staged (the first spring
      day whose keyed rolls give "nothing, then a fish": wild_menu's own crc32 dice replayed
      offline) so that both outcome branches are exercised -- the roll is deterministic per
      (lord, place, day, try);
   4  EAT the fish (POST /api/inventory/eat): hunger rose by its food value, the item is gone
      from the satchel (a loaf staged on the companion and handed over is the fallback);
   5  WALK with the companion (POST /api/act walk): `wild.companions` names them, and ONE memory
      each with the exact string "a walk with <name> in <place>" (GET /api/dev/memories/<cid>);
   6  WALK TO THE SHACK (POST /api/player/travel): the companion arrives with him; the shack's
      building payload is purpose-built (not the Workshop); the Fisherman is in the room by day;
   7  THE LLM: a parley with the Fisherman (POST /api/chat to_npc, the client's own path) -- one
      ordinary line, then one asking where they are; both replies printed VERBATIM;
   8  PULSE x3 (>= 5.3 s apart): no error, the companion still with him;
   9  STEP OUT (POST /api/parley/leave, then POST /api/room/travel to the point -- what Backspace
      does from a landmark): the lord in the point's scene, the companion with him, the Fisherman
      (not following) left in the shack;
  10  REAL Bandit Hideout (unpeopled: mints no occupants) and REAL Swamp Witch's Hut (peopled:
      mints 1 resident wise-woman with bed, verified in payload, /api/room, and the graph copy).

Finally the harness's backend log is grepped for Traceback, "[world] no scene", "wild pass skipped",
"bubble movement lanes skipped", "sickness skipped" (and the wild's other failure prints).

ONE boot of the backend on one copy; the llama server on :8080 is shared and never touched.

Usage:
    backend\\.venv\\Scripts\\python.exe backend\\db\\open_country_live_smoke.py [work_dir] [port]
"""
import datetime
import json
import os
import re
import sys
import tempfile
import time

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from db import scenario_harness as sh  # noqa: E402

RESULTS = []   # (status, name, evidence)
FACTS = {}     # things the report quotes: replies, outcomes, names


def check(name, cond, evidence=""):
    status = "PASS" if cond else "FAIL"
    RESULTS.append((status, name, evidence))
    print(f"{status} {name}" + (f"  | {evidence}" if evidence else ""), flush=True)
    return bool(cond)


def skip(name, why):
    RESULTS.append(("SKIP", name, why))
    print(f"SKIP {name}  | {why}", flush=True)


def note(msg):
    print(f"[smoke] {msg}", flush=True)


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


# ---------------------------------------------------------------------------
# staging (before the boot, on the copy only)
# ---------------------------------------------------------------------------

def _source_db(backend_dir):
    env = os.environ.get("SOVEREIGN_PROBE_SRC_DB")
    if env:
        return env
    main = sh.find_main_checkout(os.path.join(backend_dir, "db"))
    with open(os.path.join(main, "backend", "db", "probe_testbed.json"), encoding="utf-8") as f:
        wid = json.load(f)["world_id"]
    return os.path.join(main, "backend", "worlds", wid, "world.kuzu")


def _pick_day(conn, pid, point_id):
    """The first spring day (from 21 April) whose keyed fishing rolls at this ground give "nothing"
    on the first try and a fish on the second -- the wild menu's own dice, replayed -- else the first
    day that gives a fish on the first, else 21 April. Returns (date, [fish per try for 4 tries])."""
    from db import wild_menu as wm
    sid = f"{point_id}_scene"
    tm = wm.trait_mod("fish", wm._actor_sheet(conn, pid))
    start = datetime.date(1066, 4, 21)
    first_fish = None
    for k in range(0, 40):
        d = start + datetime.timedelta(days=k)
        season = wm.season_of(d)
        seq = []
        for att in range(4):
            key = wm.roll_key(pid, sid, d.toordinal(), "fish", att)
            r = wm.roll_for("fish", season, key, ease=0, tmod=tm, attempt=att)
            h = wm.haul("fish", season, r["band"], key)
            seq.append(len(h["items"]))
        if seq[0] == 0 and seq[1] > 0:
            return d, seq, tm
        if first_fish is None and seq[0] > 0:
            first_fish = (d, seq)
    if first_fish:
        return first_fish[0], first_fish[1], tm
    return start, [], tm


def stage(work):
    """Pick the real points and landmarks, nudge the shack, warm a companion, set the day and the lord's
    bars, hand the companion a loaf. Returns a dict."""
    os.environ["SOVEREIGN_WORLD_DIR"] = work   # layouts land in the copy
    from db import drama_engine as de
    from db import needs
    from db import probe_harness as ph
    from db import trade_catalog as tc
    db, conn = ph.open_world(os.path.join(work, "world.kuzu"))
    R = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731
    try:
        pid, pname = R("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id, c.name ORDER BY c.id")[0]
        n_chars0 = R("MATCH (c:Character) RETURN count(c)")[0][0]

        # --- the Riverbank point and its Fishing Shack (real nodes) ----------------------------------
        pair = R("MATCH (p:LocationNode)-[:CONTAINS]->(s:LocationNode) WHERE p.type = 'Riverbank' "
                 "AND s.type = 'Structure' AND s.name CONTAINS 'Fishing Shack' "
                 "RETURN p.id, p.name, p.x, p.y, s.id, s.name, s.x, s.y ORDER BY p.id, s.id")
        synthetic = False
        if pair:
            point, pname_pt, px, py, shack, shack_name, sx, sy = pair[0]
            was = (round(float(sx), 2), round(float(sy), 2), round(((sx - px) ** 2 + (sy - py) ** 2) ** 0.5, 2))
        else:
            from db.generate_on_demand import _insert_nodes_edges
            county, cx, cy = R("MATCH (c:LocationNode)-[:CONTAINS]->(p:LocationNode) WHERE c.type = 'County' "
                               "AND p.type = 'Plains' RETURN c.id, p.x, p.y ORDER BY c.id, p.id")[0]
            point, pname_pt, px, py = "loc_oclive_point", "Smoke Ford", float(cx) + 0.2, float(cy) + 0.2
            shack, shack_name = "loc_oclive_shack", "Smoke Ford Fishing Shack"
            _insert_nodes_edges(conn, [
                {"id": point, "name": pname_pt, "type": "Riverbank", "x": px, "y": py, "elevation": 1.0,
                 "local_x": 50.0, "local_y": 50.0, "width": 30.0, "height": 30.0, "z_level": 0, "blob": None},
                {"id": shack, "name": shack_name, "type": "Structure", "x": px + 0.3, "y": py + 0.3,
                 "elevation": 1.0, "local_x": 48.0, "local_y": 52.0, "width": 10.0, "height": 10.0,
                 "z_level": 0, "blob": {"kind": "Fishing Shack", "charter_subcategory": "Fishing Shack"}}],
                [{"type": "CONTAINS", "from": county, "to": point}, {"type": "CONTAINS", "from": point, "to": shack}])
            synthetic = True
            was = None
        # the old test world sited the shack 15 units from its point (hours on foot); a new world sites it
        # 0.8-2.0 units out. wild_scenario's proven walkable geometry: 0.3 each way.
        conn.execute("MATCH (s:LocationNode {id: $s}) SET s.x = $x, s.y = $y",
                     {"s": shack, "x": float(px) + 0.3, "y": float(py) + 0.3})

        # --- the unpeopled landmarks (real nodes) -----------------------------------------------------
        def unpeopled(kind):
            rows = R("MATCH (p:LocationNode)-[:CONTAINS]->(s:LocationNode) WHERE s.type = 'Structure' "
                     "AND s.name CONTAINS $k AND p.type IN ['Riverbank', 'Wetlands', 'Forest', 'Plains', 'Hills'] "
                     "RETURN s.id, s.name, p.id, p.name, p.type ORDER BY s.id", {"k": kind})
            return rows[0] if rows else None
        witch, hideout = unpeopled("Swamp Witch"), unpeopled("Bandit Hideout")

        # --- a companion, warmed so the follow ask's answer is yes (as wild_scenario) -----------------
        journeys = R("MATCH (g:GameState) RETURN g.journeys")[0][0] or ""
        cands = [r for r in R(
            "MATCH (a:Character)-[:HAS_MET]-(p:Character {id: $p}) WHERE coalesce(a.is_placeholder, false) = false "
            "AND coalesce(a.is_dead, false) = false AND NOT 'Player' IN a.roles "
            "RETURN DISTINCT a.id, a.name ORDER BY a.id", {"p": pid}) if r[0] not in journeys]
        warm = []
        for cid, name in cands:
            o = R("MATCH (a:Character {id: $a})-[r:OPINION_OF]->(p:Character {id: $p}) RETURN r.score", {"a": cid, "p": pid})
            t = R("MATCH (a:Character {id: $a})-[r:TRUST_OF]->(p:Character {id: $p}) RETURN r.score", {"a": cid, "p": pid})
            if o and t:
                warm.append((cid, name))
        assert warm, "no met soul with opinion and trust edges toward the lord"
        comp, comp_name = warm[0]
        conn.execute("MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) SET r.score = 100",
                     {"a": comp, "b": pid})
        conn.execute("MATCH (a:Character {id: $a})-[r:TRUST_OF]->(b:Character {id: $b}) SET r.score = 100",
                     {"a": comp, "b": pid})

        # --- the day, the clock, the bars -------------------------------------------------------------
        day, seq, tmod = _pick_day(conn, pid, point)
        start_min = 7 * 60 + 30
        conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t", {"d": day, "t": start_min})
        now = de.now_abs(conn)
        # the lord's bars re-anchored at the staged clock (a date jump must not drain them to a collapse),
        # hunger low enough that a meal visibly raises it
        needs.activate_player(conn, pid, now)
        needs._write(conn, pid, {"hunger": 50, "energy": 90, "social": 70, "ease": 60, "love": 70,
                                 "purpose": 70}, now)
        conn.execute("MATCH (c:Character {id: $c}) SET c.needs_live = true", {"c": pid})

        # --- a loaf in the companion's hands (the fallback meal; never the lord's own satchel before it
        # exists: inventory_api would then skip his starter kit) ---------------------------------------
        loaf = "item_oclive_loaf"
        conn.execute("CREATE (i:ItemNode {id: $id, name: $n, value: $v, bonus: '', blob: $b})",
                     {"id": loaf, "n": tc.good_name("loaf"), "v": tc.good_price("loaf"),
                      "b": json.dumps({"good_key": "loaf", "prov": {"bought": "oclive", "day": 1}})})
        conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) CREATE (c)-[:OWNS_ITEM]->(i)",
                     {"c": comp, "i": loaf})
        return {"pid": pid, "pname": pname, "comp": comp, "comp_name": comp_name,
                "point": point, "point_name": pname_pt, "shack": shack, "shack_name": shack_name,
                "shack_was": was, "synthetic": synthetic, "witch": witch, "hideout": hideout,
                "day": day, "fish_plan": seq, "tmod": tmod, "start_min": start_min, "loaf": loaf,
                "n_chars0": n_chars0}
    finally:
        ph.close_world(db, conn)


# ---------------------------------------------------------------------------
# HTTP helpers
# ---------------------------------------------------------------------------

def clock_min(server):
    t = (server.room() or {}).get("current_time") or ""
    m = re.match(r"\s*(\d{1,2}):(\d{2})\s*([AaPp][Mm])?", t)
    if not m:
        return None
    h, mi, ap = int(m.group(1)), int(m.group(2)), (m.group(3) or "").upper()
    if ap == "PM" and h != 12:
        h += 12
    if ap == "AM" and h == 12:
        h = 0
    return h * 60 + mi


def where(server, cid):
    return (server.get(f"/api/dev/where/{cid}") or {}).get("room")


def npcs_by_id(server):
    return {n.get("id"): n for n in (server.room() or {}).get("npcs") or []}


def hunger_now(server):
    """The lord's hunger bar, off a free no-op move (/api/room/travel to where he stands carries `needs`)."""
    room = (server.room() or {}).get("player_room")
    r = server.post("/api/room/travel", {"room_id": room}, timeout=60.0)
    lv = ((r or {}).get("needs") or {}).get("levels") or {}
    return lv.get("hunger")


def satchel(server, pid):
    return (server.get(f"/api/inventory/{pid}") or {}).get("items") or []


def memories(server, cid):
    return (server.get(f"/api/dev/memories/{cid}") or {}).get("memories") or []


_LEAK_PATTERNS = [
    (r"<\s*/?\s*[a-zA-Z_]+[^>]*>", "angle tag"),
    (r"[\{\}]", "brace (JSON)"),
    (r"\[[^\]]*\]", "bracket tag"),
    (r'"\s*(speech|action|acts|mood|reasoning|thought|intent)\s*"\s*:', "JSON key"),
    (r"(?im)^\s*(reasoning|thinking|thought|analysis|internal)\s*:", "reasoning label"),
    (r"(?i)\b(as an ai|language model)\b", "model self-reference"),
]


def leaks_in(text):
    out = []
    for pat, label in _LEAK_PATTERNS:
        m = re.search(pat, text or "")
        if m:
            out.append(f"{label}: {m.group(0)!r}")
    return out


def _attempt(name, fn):
    """Run one step body; an exception is a FAIL of that step, never the end of the smoke."""
    try:
        return fn()
    except Exception as exc:
        import traceback
        traceback.print_exc()
        check(name + " [exception]", False, f"{type(exc).__name__}: {str(exc)[:600]}")
        return None


# ---------------------------------------------------------------------------
# the run
# ---------------------------------------------------------------------------

def run(server, st):
    pid, comp, point = st["pid"], st["comp"], st["point"]
    out = {}

    # ===== 1 setup: the lord at the point, one companion at his heels ===============================
    t = server.get(f"/api/dev/teleport/{point}") or {}
    scene_room = t.get("room")
    out["scene_room"] = scene_room
    check("1a the lord stands in the Riverbank point's scene (dev teleport resolves the biome node)",
          bool(scene_room) and scene_room.startswith(point) and where(server, pid) == scene_room, f"{t}")
    rm0 = server.room() or {}
    out["clock0"] = rm0.get("current_time")
    note(f"day {rm0.get('current_date')} {rm0.get('current_time')} (staged {st['day']} 07:30); "
         f"fish plan for four tries (items per try) {st['fish_plan']}; lord {st['pname']}; "
         f"companion {st['comp_name']} ({comp[:8]}); point {st['point_name']} ({point})")
    server.get(f"/api/dev/bring/{comp}")
    accepted, tries = False, []
    for _k in range(3):
        fr = server.post(f"/api/follow/request/{comp}", {}, timeout=300.0)
        tries.append(fr)
        if (fr or {}).get("accepted"):
            accepted = True
            break
    npcs = npcs_by_id(server)
    check("1b the companion stands in the scene with him and agrees to walk with him "
          "(the model's own answer to the follow ask)",
          accepted and where(server, comp) == scene_room and (npcs.get(comp) or {}).get("following_you") is True,
          f"asks={tries} where={where(server, comp)} following_you={(npcs.get(comp) or {}).get('following_you')}")
    if not accepted:
        note("the companion REFUSED to follow: the walk/step-out/carry steps below will fail for that reason")
    # the satchel read grants the starter kit now (the lord has not opened it): no later mint can skip it
    inv0 = satchel(server, pid)
    out["inv0_n"] = len(inv0)

    # ===== 2 the point's payload and the wild menu ========================================================
    b = server.get(f"/api/world/building/{point}") or {}
    sc = b.get("scene") or {}
    par = b.get("parent") or {}
    check("2a /api/world/building/<point> serves the scene: biome Riverbank, water set",
          sc.get("biome") == "Riverbank" and bool(sc.get("water")) and (b.get("building") or {}).get("id") == f"{point}_scene",
          f"scene={sc} building.id={(b.get('building') or {}).get('id')} rooms={[r.get('name') for r in b.get('rooms') or []]}")
    check("2b ...and names the way out: parent is the point (typed Riverbank, with its County)",
          par.get("id") == point and par.get("type") == "Riverbank" and bool((par.get("county") or {}).get("id")),
          f"parent={par}")
    rm = server.room() or {}
    wmenu = rm.get("wild_menu") or []
    keys = {r.get("key"): r for r in wmenu}
    check("2c /api/room carries wild_menu with fish, walk and sit_water, all open",
          all(k in keys and keys[k].get("available") for k in ("fish", "walk", "sit_water")),
          f"menu={[(r.get('key'), r.get('available'), r.get('minutes'), r.get('reason')) for r in wmenu]}")
    out["menu_keys"] = sorted(keys)

    # ===== 3 fish ==============================================================================================
    found_fish = []
    fish_log = []
    for k in range(4):
        before = clock_min(server)
        r = server.post("/api/act", {"act": "fish"}, timeout=240.0)
        after = clock_min(server)
        w = (r or {}).get("wild") or {}
        spent = (after - before) if (before is not None and after is not None) else None
        fish_log.append({"try": k + 1, "ok": (r or {}).get("ok"), "refused": (r or {}).get("refused"),
                         "outcome": w.get("outcome"), "band": w.get("band"),
                         "found": [f.get("good_key") for f in w.get("found") or []],
                         "roll": (r or {}).get("roll"), "spent": spent, "narration": (r or {}).get("narration")})
        print(f"[smoke]   fish try {k + 1}: {fish_log[-1]}", flush=True)
        for f in w.get("found") or []:
            if f.get("good_key") == "fresh_fish":
                found_fish.append(f)
        if found_fish:
            break
    FACTS["fish_log"] = fish_log
    check("3a every fish try is ok, carries `wild` (a haul or a clean 'nothing'), and bills ~90 minutes",
          bool(fish_log) and all(x["ok"] and not x["refused"] and x["outcome"] in ("nothing", "little", "good")
                                 and x["spent"] is not None and 85 <= x["spent"] <= 100 for x in fish_log),
          f"tries={[(x['try'], x['outcome'], x['band'], x['spent']) for x in fish_log]}")
    check(f"3b at least one fresh_fish found within {len(fish_log)} tries (<= 4)", bool(found_fish),
          f"found={[f for f in found_fish]} outcomes={[x['outcome'] for x in fish_log]} "
          f"(staged plan items-per-try {st['fish_plan']})")

    # ===== 4 eat =================================================================================================
    meal, via = None, None
    if found_fish:
        meal, via = found_fish[0]["item_id"], "fresh_fish"
    else:
        tr = server.post("/api/inventory/transfer", {"from_id": comp, "to_id": pid, "item_id": st["loaf"]}, timeout=30.0)
        meal, via = st["loaf"], f"loaf (handed over by the companion: {tr})"
    inv = satchel(server, pid)
    row = next((i for i in inv if i.get("id") == meal), None)
    check("4a the meal is in the satchel and the satchel read marks it food", row is not None and bool((row or {}).get("food")),
          f"item={(row or {}).get('name')} food={(row or {}).get('food')} via={via}")
    h0 = hunger_now(server)
    er = server.post("/api/inventory/eat", {"item_id": meal}, timeout=60.0) or {}
    h1 = er.get("hunger")
    food = (row or {}).get("food") or 0
    inv2 = satchel(server, pid)
    check("4b eating it: ok, hunger rose by its food value (clamped at 100), the item is gone from /api/inventory",
          bool(er.get("ok")) and h0 is not None and h1 is not None and h1 >= min(100, h0 + food) - 1 and h1 > h0
          and all(i.get("id") != meal for i in inv2),
          f"hunger {h0} -> {h1} (food {food}); eat={ {k: er.get(k) for k in ('ok', 'refused', 'narration', 'ate', 'ill')} }; "
          f"gone={all(i.get('id') != meal for i in inv2)}")

    # ===== 5 walk with the companion =================================================================================
    pre_clock = clock_min(server)
    wr = server.post("/api/act", {"act": "walk"}, timeout=240.0) or {}
    w = wr.get("wild") or {}
    post_clock = clock_min(server)
    comp_ids = [c.get("cid") for c in w.get("companions") or []]
    check("5a POST /api/act walk: ok, `wild.companions` names the companion, ~45 minutes billed, needs eased",
          bool(wr.get("ok")) and comp in comp_ids and pre_clock is not None and post_clock is not None
          and 40 <= (post_clock - pre_clock) <= 55 and "ease" in (w.get("needs") or {}),
          f"wild={ {k: w.get(k) for k in ('act', 'place', 'companions', 'needs')} } minutes={post_clock - pre_clock if pre_clock is not None and post_clock is not None else None} "
          f"narration={wr.get('narration')!r}")
    place = w.get("place") or st["point_name"]
    comp_mem = next((m for m in memories(server, comp) if (m.get("text") or "").startswith("a walk with")), None)
    lord_mem = next((m for m in memories(server, pid) if (m.get("text") or "").startswith("a walk with")), None)
    want_comp = f"a walk with {st['pname']} in {place}".replace('"', "'")
    want_lord = f"a walk with {st['comp_name']} in {place}".replace('"', "'")
    check("5b the companion's memory holds the exact string 'a walk with <lord> in <place>'",
          comp_mem is not None and (comp_mem.get("text") or "").strip() == want_comp,
          f"want={want_comp!r} got={(comp_mem or {}).get('text')!r} (importance {(comp_mem or {}).get('importance')})")
    check("5c the lord's memory holds the exact string 'a walk with <companion> in <place>'",
          lord_mem is not None and (lord_mem.get("text") or "").strip() == want_lord,
          f"want={want_lord!r} got={(lord_mem or {}).get('text')!r} (importance {(lord_mem or {}).get('importance')})")

    # The walk-with-me tail lasts 240 game minutes from the ask (idle_engine._begin_follow, max_min=240); the fishing
    # (up to four tries of 90 minutes) and the walk spend most of that, and a tail that ends in the middle of the
    # step-out is the clock running out, not a defect (the first run of this smoke tripped on exactly that: the
    # tail ended at 11:30, one minute into step 9). Release and ask again, as a lord would who sees her fall back.
    server.post(f"/api/follow/release/{comp}", {}, timeout=60.0)
    accepted2, tries2 = False, []
    for _k in range(3):
        fr = server.post(f"/api/follow/request/{comp}", {}, timeout=300.0)
        tries2.append(fr)
        if (fr or {}).get("accepted"):
            accepted2 = True
            break
    check("5d (setup) the companion is asked to walk with him again (the 240-minute tail of the first ask is spent) "
          "and agrees", accepted2 and (npcs_by_id(server).get(comp) or {}).get("following_you") is True,
          f"asks={tries2}")

    # ===== 6 walk to the Fishing Shack ================================================================================
    sb = server.get(f"/api/world/building/{st['shack']}") or {}     # the tier's own load: interior and folk minted
    names = [r_.get("name") for r_ in sb.get("rooms") or []]
    room_ids = {r_.get("id") for r_ in sb.get("rooms") or []}
    occ = sb.get("occupants") or []
    out["shack_rooms"] = names
    out["shack_occ"] = occ
    ssc = sb.get("scene") or {}
    check("6a the shack's building payload is purpose-built: >= 2 rooms, none a 'Workshop', a Net Store among them, "
          "scene kind Fishing Shack, parent the point",
          len(names) >= 2 and not any("workshop" in (n or "").lower() for n in names)
          and any("net store" in (n or "").lower() for n in names)
          and ssc.get("kind") == "Fishing Shack" and (sb.get("parent") or {}).get("id") == point,
          f"rooms={names} scene={ssc} parent={(sb.get('parent') or {}).get('id')} occupants={[(o.get('id', '')[:12], o.get('name'), o.get('is_placeholder')) for o in occ]}")
    d0 = clock_min(server)
    tr = server.post("/api/player/travel", {"target_id": st["shack"]}, timeout=120.0) or {}
    lord_room = where(server, pid)
    check("6b /api/player/travel walks him into the shack (a room of its payload, no journey row)",
          lord_room in room_ids and tr.get("journey") is None,
          f"room={lord_room} journey={tr.get('journey')} minutes={tr.get('minutes')} events={tr.get('events')}")
    check("6c the companion arrived WITH him (carried by the same request) and still follows him",
          where(server, comp) == lord_room and (npcs_by_id(server).get(comp) or {}).get("following_you") is True,
          f"comp={where(server, comp)} lord={lord_room} following={(npcs_by_id(server).get(comp) or {}).get('following_you')}")
    # the Fisherman, by day
    fisher = next((o for o in occ if o.get("id") not in (pid, comp)), None)
    fid = (fisher or {}).get("id")
    npcs = npcs_by_id(server)
    natural = fid in npcs
    wh_before = (server.get(f"/api/dev/where/{fid}") or {}) if fid else {}
    if fid and not natural:
        server.tick(2, skip_idle=True)       # the wild bubble's clock pass puts the place's folk at work by day
        npcs = npcs_by_id(server)
    now_min = clock_min(server)
    fn = npcs.get(fid) or {}
    wh_after = (server.get(f"/api/dev/where/{fid}") or {}) if fid else {}
    out["fisher_where_before_tick"] = (wh_before.get("room"), wh_before.get("room_name"))
    out["fisher_seen_without_tick"] = natural
    check("6d the Fisherman is in the room by day (/api/room npcs / masked presences)",
          bool(fid) and fid in npcs and where(server, fid) == lord_room,
          f"clock={now_min // 60:02d}:{now_min % 60:02d} id={fid} role={fn.get('role')!r} name={fn.get('name')!r} "
          f"activity={fn.get('activity')!r} listed_at_first_read={natural} "
          f"where_before_a_clock_pass={wh_before.get('room')} ({wh_before.get('room_name')}) "
          f"after={wh_after.get('room')} ({wh_after.get('room_name')}); lord's room={lord_room}")
    out["fisher"] = fid
    out["lord_room"] = lord_room

    # ===== 7 the LLM: a parley with the Fisherman =========================================================================
    if not fid:
        skip("7 parley with the Fisherman", "no Fisherman was minted in the shack")
    else:
        log_before = len(server.log_text().splitlines())
        msg1 = "Good day to you. How are the fish running in this stretch of the river?"
        t0 = time.time()
        r1 = server.post("/api/chat", {"message": msg1, "to_npc": fid}, timeout=600.0) or {}
        took1 = time.time() - t0
        turn1 = r1.get("turn") or {}
        sp1 = (turn1.get("speech") or "").strip()
        ac1 = (turn1.get("action") or "").strip()
        print("\n========== REPLY 1 (verbatim) ==========", flush=True)
        print(f"LORD ({st['pname']}): {msg1}", flush=True)
        print(f"[action] {ac1}", flush=True)
        print(f"{turn1.get('winner_name')} [{turn1.get('winner_id')}]: {sp1}", flush=True)
        print("=========================================\n", flush=True)
        msg2 = "Forgive me, I have lost my bearings. Where are we, exactly, and what do they call this place?"
        t0 = time.time()
        r2 = server.post("/api/chat", {"message": msg2, "to_npc": fid}, timeout=600.0) or {}
        took2 = time.time() - t0
        turn2 = r2.get("turn") or {}
        sp2 = (turn2.get("speech") or "").strip()
        ac2 = (turn2.get("action") or "").strip()
        print("\n========== REPLY 2 (verbatim) ==========", flush=True)
        print(f"LORD ({st['pname']}): {msg2}", flush=True)
        print(f"[action] {ac2}", flush=True)
        print(f"{turn2.get('winner_name')} [{turn2.get('winner_id')}]: {sp2}", flush=True)
        print("=========================================\n", flush=True)
        FACTS["chat"] = [
            {"lord": msg1, "reply": sp1, "action": ac1, "winner": turn1.get("winner_id"),
             "winner_name": turn1.get("winner_name"), "took": round(took1, 1), "keys": sorted(r1)},
            {"lord": msg2, "reply": sp2, "action": ac2, "winner": turn2.get("winner_id"),
             "winner_name": turn2.get("winner_name"), "took": round(took2, 1), "keys": sorted(r2)}]
        for n_, sp, ac, turn, took in (("7a first line", sp1, ac1, turn1, took1), ("7b second line", sp2, ac2, turn2, took2)):
            lk = leaks_in(sp) + [f"action {x}" for x in leaks_in(ac)]
            check(f"{n_}: a non-empty in-character reply from the Fisherman, no fallback, no leaked reasoning/JSON/tags",
                  bool(sp) and "FALLBACK" not in sp.upper() and turn.get("winner_id") == fid and not lk,
                  f"{took:.1f}s, {len(sp)} chars, winner={turn.get('winner_id')} ({turn.get('winner_name')}) leaks={lk}")
        log_lines = server.log_text().splitlines()[log_before:]
        FACTS["chat_log"] = [ln for ln in log_lines if any(
            k in ln for k in ("[chat-door]", "[materialize]", "[chat]", st["shack_name"], st["point_name"],
                              "Net Store", "Shack"))][:40]

    # ===== 8 pulses ===============================================================================================
    time.sleep(5.6)
    pulses = []
    for i in range(3):
        if i:
            time.sleep(5.6)
        pulses.append(server.post("/api/idle/pulse", {}, timeout=120.0) or {})
    npcs = npcs_by_id(server)
    check("8a three pulses (5.6 s apart) run, none throttled, none an error",
          all(p.get("throttled") is False and not p.get("error") for p in pulses),
          f"pulses={[{k: p.get(k) for k in ('idle', 'throttled', 'refresh', 'error') if k in p} for p in pulses]}")
    check("8b the companion is still with him and still follows him after the pulses",
          where(server, comp) == where(server, pid) and (npcs.get(comp) or {}).get("following_you") is True,
          f"comp={where(server, comp)} lord={where(server, pid)} following={(npcs.get(comp) or {}).get('following_you')}")
    server.tick(2, skip_idle=True)       # extra (not asked): the wild bubble's CLOCK pass with a talk open
    check("8c (extra) a clock pass of two minutes in the shack, with the talk open, leaves the company intact",
          where(server, comp) == where(server, pid), f"comp={where(server, comp)} lord={where(server, pid)}")

    # ===== 9 step out ===============================================================================================
    lv = None
    try:
        lv = server.post("/api/parley/leave", None, timeout=120.0)
    except Exception as exc:
        note(f"parley/leave: {exc}")
    so = server.post("/api/room/travel", {"room_id": point}, timeout=120.0) or {}
    lord_now, comp_now = where(server, pid), where(server, comp)
    check("9a /api/room/travel to the point (what Backspace does from a landmark): the lord stands in the point's scene",
          so.get("status") == "success" and lord_now == scene_room,
          f"room_id={so.get('room_id')} lord={lord_now} scene_room={scene_room} events={so.get('events')} minutes={so.get('minutes')}")
    check("9b the companion came with him", comp_now == scene_room, f"comp={comp_now} scene_room={scene_room}")
    if fid:
        check("9c the Fisherman (not following) stayed in the shack, not at the point",
              where(server, fid) == out["lord_room"] and where(server, fid) != scene_room,
              f"fisherman={where(server, fid)} shack_room={out['lord_room']}")
    return out


def run_unpeopled(server, st):
    """10: Bandit Hideout mints no occupants; Swamp Witch's Hut mints its 1 wise-woman."""
    for label, rec, expect_occ in (("Swamp Witch's Hut", st["witch"], 1), ("Bandit Hideout", st["hideout"], 0)):
        if not rec:
            skip(f"10 {label}", "the world has no such landmark")
            continue
        sid, sname, ppid, ppname, ptype = rec
        b = server.get(f"/api/world/building/{sid}") or {}
        names = [r_.get("name") for r_ in b.get("rooms") or []]
        occ = b.get("occupants") or []
        tp = server.get(f"/api/dev/teleport/{sid}") or {}
        rm = server.room() or {}
        npcs = rm.get("npcs") or []
        if expect_occ == 0:
            check(f"10 {label} ({ptype} point {ppname}): entering it mints no occupants "
                  "(payload roster empty, /api/room empty, built rooms stand)",
                  not occ and not npcs and len(names) >= 1 and bool(tp.get("ok")),
                  f"rooms={names} occupants={occ} room={tp.get('room')} npcs={[n.get('id') for n in npcs]} "
                  f"wild_menu={[r.get('key') for r in (rm.get('wild_menu') or [])]} scene={(b.get('scene') or {}).get('kind')}")
        else:
            check(f"10 {label} ({ptype} point {ppname}): entering it mints its 1 wise-woman "
                  "(payload roster == 1, built rooms stand)",
                  len(occ) == 1 and len(names) >= 1 and bool(tp.get("ok")),
                  f"rooms={names} occupants={occ} room={tp.get('room')} npcs={[n.get('id') for n in npcs]} "
                  f"wild_menu={[r.get('key') for r in (rm.get('wild_menu') or [])]} scene={(b.get('scene') or {}).get('kind')}")


# ---------------------------------------------------------------------------
# after the run: the graph, off the copy; the log
# ---------------------------------------------------------------------------

def read_copy(work, st):
    """What the graph holds after the server has quit: souls anchored at the unpeopled landmarks, the character
    count, the Fisherman, and (reconstructed offline, as the dialogue path builds it) the scene block the
    Fisherman's prompt carries."""
    from db import probe_harness as ph
    os.environ["SOVEREIGN_WORLD_DIR"] = work
    db, conn = ph.open_world(os.path.join(work, "world.kuzu"))
    R = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731
    out = {}
    try:
        out["n_chars1"] = R("MATCH (c:Character) RETURN count(c)")[0][0]
        for key in ("witch", "hideout"):
            rec = st[key]
            if not rec:
                continue
            sid = rec[0]
            # (the lord himself is anchored wherever he stood last: a dev teleport writes his LOCATED_IN; the
            # first run of this smoke counted him and called it an occupant)
            anch = R("MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode) WHERE (s.id = $s OR s.id STARTS WITH $p) "
                     "AND NOT 'Player' IN c.roles RETURN c.id, c.name", {"s": sid, "p": sid + "_"})
            beds = R("MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode)<-[:CONTAINS]-(s:LocationNode {id: $s}) "
                     "RETURN c.id", {"s": sid})
            rooms = R("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' RETURN count(r)",
                      {"s": sid})[0][0]
            out[key] = {"anchored": anch, "beds": beds, "rooms": rooms}
        shack = st["shack"]
        out["shack_anchored"] = R("MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode {id: $s}) "
                                  "WHERE NOT 'Player' IN c.roles "
                                  "RETURN c.id, c.name, c.roles, coalesce(c.is_placeholder, false)", {"s": shack})
        # the dialogue prompt's scene block, rebuilt on the copy from the shack's entrance room
        try:
            import move_engine
            import scene_context
            move_engine.configure(conn, lambda: {})     # a bare world copy: the engine reads the handle it was given
            room = move_engine.entrance_room_of(shack)
            player = {"id": st["pid"], "name": st["pname"]}
            sc = scene_context.build_scene_context(conn, player, {st["pid"]: room})
            out["scene_block"] = scene_context.scene_prompt_block(sc, player, None, include_time=False)
            out["scene_room"] = room
        except Exception as exc:
            out["scene_block"] = f"(not rebuilt: {type(exc).__name__}: {exc})"
    finally:
        ph.close_world(db, conn)
    return out


LOG_PATTERNS = ["Traceback", "[world] no scene", "wild pass skipped", "bubble movement lanes skipped",
                "sickness skipped"]
_EXTRA_RE = re.compile(r"^\[[^\]]+\].*\b(skipped|failed|failure|error|exception)\b", re.I)
LOG_EXTRA_PREFIX = ("[wild_menu]", "[act] wild effects skipped", "[tick] wild", "[pulse] skipped",
                    "[pulse] bubble", "[travel] party carry skipped", "[world] no way out named",
                    "[landmark_plans] WARNING")


def grep_log(path):
    if not os.path.exists(path):
        return [], []
    with open(path, encoding="utf-8", errors="replace") as f:
        lines = f.read().splitlines()
    hits, extra = [], []
    for i, ln in enumerate(lines):
        low = ln.lower()
        if any(p.lower() in low for p in LOG_PATTERNS):
            hits.append((i + 1, ln, lines[i + 1:i + 14] if "Traceback" in ln else []))
        elif ln.startswith(LOG_EXTRA_PREFIX) or _EXTRA_RE.match(ln):
            extra.append((i + 1, ln))
    return hits, extra


def main():
    work_root = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1] else \
        (os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.mkdtemp(prefix="oc_live_"))
    work = os.path.join(work_root, "oc_live_world")
    port = int(sys.argv[2]) if len(sys.argv) > 2 else 8019
    src = _source_db(_BACKEND)
    note(f"source world db: {src}")
    note(f"copy: {work}  port: {port}")
    sh.copy_world(src, work)
    st = stage(work)
    note(f"staged: point {st['point_name']} ({st['point']}), shack {st['shack_name']} ({st['shack']}) "
         f"[real shack was at (x, y, dist) {st['shack_was']}, nudged to 0.42 units; synthetic={st['synthetic']}]; "
         f"day {st['day']} 07:30; lord {st['pname']}; companion {st['comp_name']} ({st['comp']}); "
         f"witch {st['witch'] and st['witch'][:2]}; hideout {st['hideout'] and st['hideout'][:2]}; "
         f"fish plan {st['fish_plan']}")
    log_path = os.path.join(work, "backend.log")
    out = {}
    try:
        with sh.ScenarioServer(_BACKEND, work, port=port, probe=True, no_llm=False) as server:
            server.wait_healthy(timeout_s=240.0)
            server.wait_llama(timeout_s=300.0)
            server.room()
            try:
                out = run(server, st)
            except Exception as exc:
                import traceback
                traceback.print_exc()
                check("steps 1-9 ran to the end without an exception", False, f"{type(exc).__name__}: {exc}")
            _attempt("10", lambda: run_unpeopled(server, st))
            FACTS["log_tail_at_end"] = server._log_tail(25)
    except Exception as exc:
        import traceback
        traceback.print_exc()
        check("the smoke ran to the end without an exception", False, f"{type(exc).__name__}: {exc}")
        if os.path.exists(log_path):
            with open(log_path, encoding="utf-8", errors="replace") as f:
                print("[DIAGNOSIS] log tail:\n" + "\n".join(f.read().splitlines()[-60:]))

    # ---- the graph, off the copy -------------------------------------------------------------------------
    try:
        cp = read_copy(work, st)
        if "hideout" in cp:
            c = cp["hideout"]
            check("10 (graph) Bandit Hideout: no soul anchored at it or its rooms, no bed assigned, rooms built",
                  not c["anchored"] and not c["beds"] and c["rooms"] >= 1, f"{c}")
        witch_souls = []
        if "witch" in cp:
            c = cp["witch"]
            witch_souls = c["anchored"]
            check("10 (graph) Swamp Witch's Hut: 1 soul anchored, 1 bed assigned, rooms built",
                  len(c["anchored"]) == 1 and len(c["beds"]) == 1 and c["rooms"] >= 1, f"{c}")
        shack_souls = cp.get("shack_anchored") or []
        delta = cp["n_chars1"] - st["n_chars0"]
        check("10 (graph) the only souls minted in the whole run are the Fishing Shack's and Swamp Witch's Hut's folk "
              "(character-count delta == souls anchored at shack + witch hut)",
              delta == len(shack_souls) + len(witch_souls),
              f"characters {st['n_chars0']} -> {cp['n_chars1']} (+{delta}); "
              f"shack anchored={[(s[0][:10], s[1], s[2], s[3]) for s in shack_souls]}; witch={witch_souls}")
        FACTS["scene_block"] = cp.get("scene_block")
        FACTS["scene_room"] = cp.get("scene_room")
    except Exception as exc:
        import traceback
        traceback.print_exc()
        check("the copy could be read after the run", False, f"{type(exc).__name__}: {exc}")

    # ---- the log ------------------------------------------------------------------------------------------
    import shutil
    if os.path.exists(log_path):
        shutil.copyfile(log_path, os.path.join(work, "backend_run.log"))
    hits, extra = grep_log(log_path)
    FACTS["log_hits"], FACTS["log_extra"] = hits, extra

    print("\n==================== RESULTS ====================")
    for status, name, ev in RESULTS:
        print(f"{status:4s}  {name}")
        if ev:
            print(f"        {ev}")
    fails = [r for r in RESULTS if r[0] == "FAIL"]
    print(f"\n{sum(1 for r in RESULTS if r[0] == 'PASS')} passed, {len(fails)} failed, "
          f"{sum(1 for r in RESULTS if r[0] == 'SKIP')} skipped")

    print("\n==================== LLM REPLIES (verbatim) ====================")
    for i, c in enumerate(FACTS.get("chat") or [], 1):
        print(f"LINE {i} LORD: {c['lord']}")
        print(f"  [{c['winner_name']} / {c['winner']}] ({c['took']}s, response keys {c['keys']})")
        if c["action"]:
            print(f"  [action] {c['action']}")
        print(f"  REPLY: {c['reply']}\n")

    print("==================== THE PROMPT'S PLACE (rebuilt on the copy) ====================")
    print(f"room {FACTS.get('scene_room')}")
    print(FACTS.get("scene_block"))
    print("---- log lines around the chat (names / chat-door / materialize) ----")
    for ln in FACTS.get("chat_log") or []:
        print("  " + ln[:300])

    print("\n==================== LOG GREP ====================")
    if hits:
        for no, ln, ctx in hits:
            print(f"HIT line {no}: {ln[:300]}")
            for c in ctx:
                print(f"      {c[:300]}")
    else:
        print("no hits for: " + ", ".join(LOG_PATTERNS))
    print(f"-- wild-related and generic failure prints ({len(extra)}) --")
    for no, ln in extra[:60]:
        print(f"  line {no}: {ln[:300]}")
    print(f"\nbackend log: {os.path.join(work, 'backend_run.log')}")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
