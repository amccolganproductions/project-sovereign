"""LIVE smoke for the INN & ARRIVAL epic (inn-arrival W1-W7) - REAL LLM, world copy.

What no offline probe can say: do the real endpoints, the real clock and the real model agree on
the arrival, the welcome, the counter, the keeper's ledger, the companion's bed, a key demanded
back, the wrong bed and a key ridden off with? Hard checks are MECHANICAL (the endpoint answered,
the number matches, the prompt carried the line, the deed exists); the model's words are PRINTED
for a human to judge - they are the model's.

One boot, one world copy, scenarios in order (each lazily sets up what it needs, so any one runs
alone with `--only A4`; several: `--only A3,A4`):

  A1 ARRIVAL   plan + ride a short journey to a town of the lord's (a retinue: companions and
               guards), then "skip to arrival" (POST /api/travel/autopilot, strides of
               /api/tick 720). HARD: the clock stops at the arrival (arrival - start < route
               minutes + 60), and the lord's pose (GET /api/player/hud) is the gate the
               settlement payload names as `arrival` (GET /api/world/settlement/{id}), not the
               old fallback (size/2, size*0.22).
  A2 WELCOME   (day only) the head of the town came out: GET /api/arrivals/town_hall shows the
               offer, /api/room stages the walk-up (entry_event), and the head's first word
               (his own parley turn, /api/parley/interject {opener}) is the MODEL's - PRINTED. HARD: the offer
               and the walk-up exist for the same head, and a non-empty line arrives. SKIP when
               the arrival was at night. (Rank clothes are NOT forced: no API dresses the lord;
               the welcome gate is met by the retinue instead - town_welcome.CONSPICUOUS.)
  A3 COUNTER   in the town's inn: GET /api/venue/rooms/{inn} lists the party with defaults by
               kind; POST /api/venue/room {placement} puts the lord in one chamber and a
               companion in another (or the loft). HARD: paid == the panel's total == the purse's
               drop; the response names keys; GET /api/keys/ring holds the lord's chamber key.
  A4 LEDGER    the keeper, the lord's typed line "Which room did I take?". HARD: the prompt
               carried YOUR LEDGER and the lord's room in it. The keeper's answer is PRINTED with
               whether it names the right room.
  A5 BED       the companion, "Where are you sleeping tonight?". HARD: the prompt carried the
               bed line (shared/apart) naming her room. Her answer is PRINTED.
  A6 DEMAND    the lord gives the companion his key (POST /api/keys/give), then demands it back
               (POST /api/keys/demand): a servant hands it over at once; anyone else gets the
               returned token sent as a chip on a chat turn. HARD: the reply_to_offer is parsed
               (backend.log "hands back"/"keeps the key") and the key moved or stayed accordingly.
               Her words are PRINTED.
  A7 WRONG BED the lord walks into a guest chamber that is not his. HARD: /api/room's
               room_lodging.yours names HIS room (not this one) and POST /api/end-scene refuses
               with "This is not your room".
  A8 KEY OFF   a journey out: at the muster GET /api/travel/pending lists inn_keys; setting out
               without returning it: kept_keys names it. HARD: kept_keys non-empty, and (read off
               the copy after the server stops) a `theft` deed with facts inn_key exists.

Usage (from a worktree there is no models/: llama-server must already be up on :8080):
    python backend\\db\\inn_arrival_live_smoke.py <backend_dir> <world_copy_dir> [port] [--only A4]
The world copy dir is created from SOVEREIGN_PROBE_SRC_DB (a world.kuzu path) or the main
checkout's probe testbed when it holds no world yet. Never port 8000. Exit 1 on any HARD failure.
"""
import ast
import datetime
import json
import os
import sys
import time
import traceback
import urllib.request

ONLY = set()
if "--only" in sys.argv:
    _i = sys.argv.index("--only")
    ONLY = {x.strip().upper() for x in sys.argv[_i + 1].split(",") if x.strip()}
    del sys.argv[_i:_i + 2]

BACKEND = os.path.abspath(sys.argv[1])
WORLD = os.path.abspath(sys.argv[2])
PORT = int(sys.argv[3]) if len(sys.argv) > 3 else 8344
assert PORT != 8000, "8000 is the live game"
sys.path.insert(0, BACKEND)

from db import scenario_harness as sh  # noqa: E402
from db import follow_probe as fp  # noqa: E402

RESULTS = []          # (scenario, status, name, detail)
STATS = {"turns": 0, "secs": []}
S = {"cur": "-"}      # shared state across scenarios (the ride, the booking, the key)


def check(name, cond, detail=""):
    RESULTS.append((S["cur"], "PASS" if cond else "FAIL", name, detail))
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail else ""), flush=True)
    return bool(cond)


def skip(name, why):
    RESULTS.append((S["cur"], "SKIP", name, why))
    print(f"SKIP {name} - {why}", flush=True)


def info(msg):
    print(f"  [info] {msg}", flush=True)


def wanted(tag):
    return not ONLY or tag in ONLY


if not os.path.exists(os.path.join(WORLD, "world.kuzu")):
    from db import inn_scenario as _inn_scn
    sh.copy_world(_inn_scn._source_db(BACKEND), WORLD)


def lift(path, name, default=""):
    """A module-level string constant lifted out of a source file by ast (no import)."""
    try:
        src = open(os.path.join(BACKEND, path), encoding="utf-8").read()
        for node in ast.parse(src).body:
            if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == name
                                                    for t in node.targets):
                return str(ast.literal_eval(node.value))
    except Exception:
        pass
    return default


def marker(path, name, default):
    """The fixed text before the first {slot} of a prompt template."""
    return (lift(path, name, default).split("{")[0]).strip() or default


LEDGER_MARK = marker("dialogue_dynamic_prompts.py", "DYN_HOUSE_LEDGER", "YOUR LEDGER")
SHARED_MARK = marker("dialogue_dynamic_prompts.py", "DYN_ROAD_LODGING_SHARED", "You share")
APART_MARK = marker("dialogue_dynamic_prompts.py", "DYN_ROAD_LODGING_APART", "Your bed is in")


# ---------------------------------------------------------------------------
# staging on the COPY, before boot (opening Kuzu read-write mutates it)
# ---------------------------------------------------------------------------
STAGE = {}


def stage():
    os.environ["SOVEREIGN_WORLD_DIR"] = WORLD          # layouts land in the copy
    db, conn = fp.open_world(os.path.join(WORLD, "world.kuzu"))
    try:
        from db import arrivals, lodging, recognition, reeves
        from db import venue_life as vl
        rows = lambda q, p=None: fp.rows(conn, q, p)   # noqa: E731
        pid, fort = fp.world_ids(conn)
        STAGE.update(pid=pid, fort=fort)
        conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 50000", {"p": pid})
        conn.execute("MATCH (g:GameState) SET g.current_time = 450")        # 07:30: a day ride
        STAGE["pname"] = rows("MATCH (c:Character {id: $c}) RETURN c.name", {"c": pid})[0][0]
        kxy = rows("MATCH (f:LocationNode {id: $f}) RETURN f.x, f.y", {"f": fort})
        kx, ky = (float(kxy[0][0] or 0), float(kxy[0][1] or 0)) if kxy else (0.0, 0.0)

        # --- the town: one of the lord's own counties, with a head, ideally a hall and an inn
        seats = recognition.seat_counties(conn, pid)
        vl.reset_caches()
        wv = vl.world_venues(conn)
        # The nearest own-county town is RAISED on the copy before boot (its inns,
        # keepers, chambers), as the journey's raise-ahead would do in play.
        from db import generate_on_demand as _gd_st
        _own = []
        for sid, nm, x, y in rows("MATCH (s:LocationNode) WHERE s.type = 'Settlement' "
                                  "RETURN s.id, s.name, s.x, s.y ORDER BY s.id"):
            if recognition._county_of(conn, sid) in seats:
                _own.append((((float(x or 0) - kx) ** 2 + (float(y or 0) - ky) ** 2) ** 0.5, sid))
        for _d, _sid in sorted(_own)[:2]:
            try:
                _gd_st.raise_town(conn, _sid)
                print(f"[stage] raised {_sid}")
            except Exception as _exc_st:
                print(f"[stage] raise of {_sid} skipped: {_exc_st}")
        vl.reset_caches()
        wv = vl.world_venues(conn)
        cands = []
        for sid, nm, x, y in rows("MATCH (s:LocationNode) WHERE s.type = 'Settlement' "
                                  "RETURN s.id, s.name, s.x, s.y ORDER BY s.id"):
            if recognition._county_of(conn, sid) not in seats:
                continue
            # (on the copy) a town of his with no head yet gets its reeve named now
            try:
                head = reeves.reeve_of(conn, sid, create=True)
            except Exception:
                head = None
            if not head:
                continue
            hall = arrivals.town_hall_of(conn, sid, build=False)
            inns = []
            for v in wv["by_settlement"].get(sid, []):
                f = lodging.inn_facts(conn, v["sid"])
                keeper = lodging.keeper_of(conn, v["sid"]) if f else None
                if f and f["rooms"]["private"] and keeper:
                    ph = rows("MATCH (c:Character {id: $c}) RETURN coalesce(c.is_placeholder, false)",
                              {"c": keeper})
                    inns.append({"sid": v["sid"], "taproom": v["taproom"], "name": v.get("name"),
                                 "keeper": keeper, "keeper_thin": bool(ph and ph[0][0]),
                                 "chambers": len(f["rooms"]["private"])})
            d = ((float(x or 0) - kx) ** 2 + (float(y or 0) - ky) ** 2) ** 0.5
            cands.append({"sid": sid, "name": nm, "head": head, "hall": hall, "inns": inns,
                          "dist": d})
        assert cands, "no own Settlement with a head"
        cands.sort(key=lambda c: (not c["inns"], c["dist"], c["sid"]))
        town = cands[0]
        # a written keeper if there is one
        town["inns"].sort(key=lambda i: (i["keeper_thin"], -i["chambers"], i["sid"]))
        STAGE["town"] = town
        STAGE["inn"] = town["inns"][0] if town["inns"] else None
        # the head must be WRITTEN ("a thin soul does not greet you at the door")
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = false", {"c": town["head"]})
        STAGE["head_name"] = rows("MATCH (c:Character {id: $c}) RETURN c.name", {"c": town["head"]})[0][0]

        # --- the cast: written grown souls bedded at the keep, no soldiers
        cast = []
        for cid, nm, roles in rows(
                "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)"
                "-[:CONTAINS]->(r:LocationNode)<-[:SLEEPS_AT]-(c:Character) "
                "WHERE s.type = 'Structure' AND r.type = 'Room' "
                "AND coalesce(c.is_dead, false) = false AND c.id <> $p "
                "AND coalesce(c.is_placeholder, false) = false AND coalesce(c.soul, '') <> '' "
                "AND coalesce(c.gaoled_until_day, 0) <= 0 "
                "RETURN DISTINCT c.id, c.name, c.roles ORDER BY c.id", {"f": fort, "p": pid}):
            rl = " ".join(str(x).lower() for x in (roles or []))
            if any(w in rl for w in ("knight", "guard", "soldier", "man-at-arms", "sergeant",
                                     "captain", "page", "squire")):
                continue
            cast.append((cid, nm))
        STAGE["cast"] = cast[:6]
    finally:
        fp.close_world(db, conn)


stage()
_t, _i = STAGE["town"], STAGE["inn"]
print(f"[smoke] lord {STAGE['pname']} ({STAGE['pid']}); town {_t['name']} ({_t['sid']}) "
      f"head {STAGE['head_name']} hall={_t['hall'] or 'none'} dist={_t['dist']:.0f}; "
      f"inn={(_i or {}).get('name')} ({(_i or {}).get('sid')}) keeper={(_i or {}).get('keeper')} "
      f"thin={(_i or {}).get('keeper_thin')} chambers={(_i or {}).get('chambers')}; "
      f"cast={[n for _c, n in STAGE['cast']]}", flush=True)

PROMPT_DIR = os.path.join(WORLD, "prompt_logs")
os.makedirs(PROMPT_DIR, exist_ok=True)
server = sh.ScenarioServer(BACKEND, WORLD, port=PORT, probe=True, no_llm=False,
                           extra_env={"SOVEREIGN_PROMPT_LOG_DIR": PROMPT_DIR})


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def get(path, timeout=60.0):
    return server.get(path, timeout=timeout)


def post(path, payload=None, timeout=90.0):
    return server.post(path, {} if payload is None else payload, timeout=timeout)


def try_post(path, payload=None, timeout=90.0):
    """-> (body | None, error text | None): an HTTP refusal carries its body in the text."""
    try:
        return post(path, payload, timeout), None
    except RuntimeError as exc:
        return None, str(exc)


def prompts_since(t0):
    """Texts of the prompts the backend wrote after wall time t0 (the 16-slot ring), newest first."""
    d = os.path.join(PROMPT_DIR, "prompt_ring")
    out = []
    try:
        fs = [os.path.join(d, f) for f in os.listdir(d)]
        for f in sorted(fs, key=os.path.getmtime, reverse=True):
            if os.path.getmtime(f) >= t0 - 1.0:
                out.append(open(f, encoding="utf-8", errors="replace").read())
    except Exception:
        pass
    return out


def say(msg, to, tokens=None, timeout=300.0):
    body = {"message": msg, "to_npc": to}
    if tokens:
        body["tokens"] = tokens
    t0 = time.time()
    r = post("/api/chat", body, timeout=timeout)
    STATS["secs"].append(round(time.time() - t0, 1))
    STATS["turns"] += 1
    t = (r.get("turn") or {}) if isinstance(r, dict) else {}
    sp = (t.get("speech") or "").strip()
    beat = (t.get("beat") or t.get("action") or "").strip()
    print(f"\n  YOU{(' +' + json.dumps(tokens)) if tokens else ''}: {msg or '(empty box)'}", flush=True)
    if beat and beat != "Says":
        print(f"  [beat] {beat}", flush=True)
    print(f"  {t.get('winner_name', '?')}: {sp}", flush=True)
    for d in (r.get("deeds") or t.get("deeds") or []):
        print(f"  [deed] {d.get('style')}: {d.get('text')}", flush=True)
    return r, t, sp, t0


def leave():
    """Close the talk (POST /api/parley/leave). NOT /api/end-scene: that one is the lord's night."""
    try:
        post("/api/parley/leave", {}, timeout=120.0)
    except Exception as exc:
        info(f"parley/leave: {exc}")


def drain_entry_event():
    """The welcome's walk-up is staged at arrival; a scenario that is not A2 closes it so it
    cannot open a talk in the middle of the scene it is testing."""
    try:
        rm = get("/api/room", timeout=120.0)
        if rm.get("entry_event"):
            info(f"closed a pending {rm['entry_event'].get('kind')} walk-up "
                 f"({rm['entry_event'].get('npc_name')})")
            leave()
    except Exception as exc:
        info(f"drain: {exc}")


def abs_min(date_s, time_s):
    d = datetime.date.fromisoformat(str(date_s))
    h, m = str(time_s).split(":")[:2]
    return d.toordinal() * 1440 + int(h) * 60 + int(m)


def money(rows_by_name, placement):
    """The panel's total for a placement: a chamber per room once, the loft per head."""
    heads = {}
    for _cid, rn in placement.items():
        heads[rn] = heads.get(rn, 0) + 1
    total = 0
    for rn, n in heads.items():
        row = rows_by_name[rn]
        total += int(row["price"]) * (n if row["kind"] == "loft" else 1)
    return total


# ---------------------------------------------------------------------------
# the shared ride (A1 checks it; every later scenario needs its company and its town)
# ---------------------------------------------------------------------------

def plan_body(target, companions, guards):
    return {"target_id": target, "mode": "horse", "companions": list(companions),
            "knights": [], "guards": int(guards), "depart": "asap"}


def ride():
    """Plan, muster, set out, 'skip to arrival'. Memoised: S['ride'] holds what was measured."""
    if "ride" in S:
        return S["ride"]
    R = S["ride"] = {"arrived": False}
    town = STAGE["town"]["sid"]
    r0 = post("/api/world/raise/" + town, {}, timeout=120.0)       # as the journey bar does
    info(f"raise: {r0}")
    opts = get("/api/travel/plan/options")
    offered = [c["id"] for c in opts.get("companions", [])]
    comps = [c for c, _n in STAGE["cast"] if c in offered][:2] or offered[:2]
    guards = min(2, int((opts.get("caps") or {}).get("guards") or 0),
                 int(opts.get("guards_available") or 0))
    R["comps"], R["guards"] = comps, guards
    pv = None
    for g in (guards, 0):
        pv = post("/api/travel/plan/preview", plan_body(town, comps, g), timeout=120.0)
        if pv.get("ok"):
            R["guards"] = g
            break
    if not pv or not pv.get("ok"):
        R["error"] = f"preview refused: {json.dumps(pv)[:300]}"
        return R
    body = plan_body(town, comps, R["guards"])
    body["plan_token"] = pv.get("plan_token")
    cf = post("/api/travel/plan/confirm", body, timeout=180.0)
    R["muster"] = ((cf.get("pending") or {}).get("muster") or {}).get("node")
    if R["muster"]:
        get(f"/api/dev/teleport/{R['muster']}")
    for c in comps:
        get(f"/api/dev/bring/{c}", timeout=120.0)
    clock = post("/api/tick", {"minutes": 1, "skip_idle": True}, timeout=120.0)
    for _ in range(30):                                  # until the muster hour has come
        pend = get("/api/travel/pending")
        if pend.get("can_set_out"):
            break
        clock = post("/api/tick", {"minutes": 10, "skip_idle": True}, timeout=120.0)
    R["start"] = abs_min(clock["date"], clock["time"])
    so = post("/api/travel/set_out", {}, timeout=180.0)
    jny = so.get("journey") or {}
    R["route_min"] = max(float(jny.get("minutes_total") or 0), float(so.get("wall_minutes") or 0))
    R["set_out"] = bool(so.get("ok"))
    info(f"set out {clock['date']} {clock['time']}: party {jny.get('party_size')}, "
         f"minutes_total={jny.get('minutes_total')} wall_minutes={so.get('wall_minutes')} "
         f"companions={[c[:8] for c in comps]} guards={R['guards']}")
    ap = post("/api/travel/autopilot", {"on": True}, timeout=120.0)     # "Skip to arrival"
    info(f"autopilot: {json.dumps(ap)[:160]}")
    strides = 0
    for _ in range(60):
        strides += 1
        t = post("/api/tick", {"minutes": 720, "demo_journey": False, "skip_idle": True,
                               "part_of_long": False}, timeout=240.0)
        clock = t
        ji = t.get("journey_interrupt")
        if isinstance(ji, dict):
            k = ji.get("kind")
            if k == "arrival":
                R["arrived"] = True
                break
            if k == "stop":
                post("/api/travel/continue", {"inn_supper": False})
            elif k == "event":
                ev = ji.get("event") or get("/api/travel/event").get("event") or {}
                ch = [c for c in (ev.get("choices") or []) if c.get("available", True)]
                post("/api/travel/event/resolve", {"choice": str((ch[0] if ch else {}).get("id")
                                                                 or "push_on")})
    R["strides"] = strides
    R["end"] = abs_min(clock["date"], clock["time"])
    R["end_clock"] = f"{clock['date']} {clock['time']}"
    R["end_hour"] = int(str(clock["time"]).split(":")[0])
    return R


# ---------------------------------------------------------------------------
# A1 - A8
# ---------------------------------------------------------------------------

def run_a1():
    R = ride()
    if R.get("error"):
        check("A1 the journey could be planned", False, R["error"])
        return
    check("A1 set out with the retinue", R.get("set_out"), str(R))
    check("A1 'skip to arrival' reaches the arrival interrupt", R["arrived"],
          f"strides={R.get('strides')} clock={R.get('end_clock')}")
    if not R["arrived"]:
        return
    elapsed = R["end"] - R["start"]
    bound = R["route_min"] + 60
    check("A1 the clock stops at the arrival (no overshoot): elapsed < route + 60 min",
          elapsed < bound,
          f"elapsed={elapsed} min, route={R['route_min']:.0f} min, bound={bound:.0f}; "
          f"arrived {R['end_clock']}")
    town = STAGE["town"]["sid"]
    # The town is OPENED first (as the client does on arrival): a street plan drawn now
    # gives the lord his pose at the arrival point (world_api's pose catch-up).
    sp = get(f"/api/world/settlement/{town}", timeout=120.0)
    hud = get("/api/player/hud")
    pose = hud.get("pose") or {}
    arr = sp.get("arrival") or {}
    size = float(((sp.get("layout") or {}).get("size")) or 0)
    info(f"hud pose={json.dumps(pose)[:200]}; settlement arrival={json.dumps(arr)[:200]}; size={size}")
    check("A1 the settlement payload carries an `arrival` point", bool(arr) and "x" in arr, str(arr))
    same = (bool(pose) and bool(arr) and pose.get("kind") == "settlement" and pose.get("ref") == town
            and abs(float(pose.get("x", 1e9)) - float(arr.get("x", -1e9))) < 1.0
            and abs(float(pose.get("z", 1e9)) - float(arr.get("z", -1e9))) < 1.0)
    check("A1 the lord's pose IS the arrival point (the stables yard / road mouth)", same,
          f"pose={pose} arrival={arr}")
    if size > 0 and pose:
        old = (size / 2.0, size * 0.22)
        near_old = (abs(float(pose.get("x", 0)) - old[0]) < 1.0
                    and abs(float(pose.get("z", 0)) - old[1]) < 1.0)
        check("A1 ...and it is NOT the old fallback (size/2, size*0.22)", not near_old,
              f"pose=({pose.get('x')},{pose.get('z')}) old={old}")
    info(f"stables lot: {arr.get('stables')}  facing: {arr.get('facing')}")


def run_a2():
    R = ride()
    if not R.get("arrived"):
        skip("A2 the welcome", "no arrival (A1 failed)")
        return
    town, head = STAGE["town"]["sid"], STAGE["town"]["head"]
    if not (7 <= R["end_hour"] < 19):
        skip("A2 the welcome", f"arrived at {R['end_clock']}: not by day - nobody comes out at night")
        return
    offer = (get("/api/arrivals/town_hall") or {}).get("offer")
    log_w = [l for l in server.log_text().splitlines() if l.startswith("[welcome]")]
    for l in log_w[-6:]:
        info(l[:220])
    check("A2 the head's offer is open (GET /api/arrivals/town_hall)",
          bool(offer) and offer.get("head") == head and offer.get("settlement_id") == town,
          f"offer={offer} expected head {head}")
    # In the STREET the walk-up is the client's (SettlementTier opens the talk when the
    # head who came out is drawn beside him); since 11-30 (PLAN_opener) the server opens
    # the welcome's talk (/api/arrivals/town_hall/open) and the head's first word is his
    # own parley turn (/api/parley/interject {opener}) - what is checked here.
    speech = None
    try:
        op = post("/api/arrivals/town_hall/open", {"head": head}, timeout=60.0) or {}
        info(f"welcome open: {op}")
        for _i in range(3):
            r = post("/api/parley/interject", {"opener": head}, timeout=180.0) or {}
            if r.get("spoke"):
                speech = (r.get("turn") or {}).get("speech")
                break
            time.sleep(2.0)
    except Exception as exc:
        info(f"opener: {exc}")
    print("\n========== THE HEAD'S OPENING (verbatim, model-written) ==========", flush=True)
    print(f"{STAGE.get('head_name')} [{head}] ({offer.get('kind') if offer else '?'}): {speech}", flush=True)
    print("==================================================================\n", flush=True)
    check("A2 the head's opening line arrived and is non-empty (model-written)",
          isinstance(speech, str) and bool(speech.strip()), f"speech={speech!r}")
    leave()


def inn_or_skip(tag):
    inn = STAGE["inn"]
    if not inn:
        skip(tag, f"no inn with guest chambers and a keeper in {STAGE['town']['name']} "
                  "(the lord's own towns with a head)")
        return None
    R = ride()
    if not R.get("arrived"):
        skip(tag, "the ride did not arrive")
        return None
    return inn


def enter_inn():
    inn = STAGE["inn"]
    get(f"/api/dev/teleport/{inn['taproom']}")
    where = get(f"/api/dev/where/{STAGE['pid']}")
    return where.get("room") == inn["taproom"], where


def book():
    """The counter booking of A3, once: placement lord -> a chamber, companion -> another / the loft."""
    if "booking" in S:
        return S["booking"]
    B = S["booking"] = {"ok": False}
    inn = STAGE["inn"]
    pid = STAGE["pid"]
    drain_entry_event()
    ok, _where = enter_inn()
    B["inside"] = ok
    panel = get(f"/api/venue/rooms/{inn['sid']}", timeout=120.0)
    B["panel"] = panel
    rooms = {r["name"]: r for r in panel.get("rooms") or []}
    party = panel.get("party") or []
    B["party"] = party
    loft = next((r["name"] for r in rooms.values() if r["kind"] == "loft"), None)
    chambers = [r["name"] for r in sorted(rooms.values(), key=lambda r: (r["kind"] != "chamber", r["price"]))
                if r["kind"] in ("chamber", "best") and r["free"] and not r["mine"]]
    others = [p for p in party if p["cid"] != pid]
    B["loft"], B["chambers"] = loft, chambers
    if not chambers or not others:
        B["reason"] = f"chambers={chambers} others={len(others)}"
        return B
    lord_room = chambers[0]
    comp = next((p for p in others if p["kind"] not in ("servant", "guard")), others[0])
    comp_room = chambers[1] if len(chambers) > 1 else (loft or chambers[0])
    placement = {pid: lord_room, comp["cid"]: comp_room}
    for p in others:
        if p["cid"] not in placement:
            placement[p["cid"]] = p.get("default") or loft or lord_room
    B.update(lord_room=lord_room, comp=comp["cid"], comp_name=comp["name"], comp_kind=comp["kind"],
             comp_room=comp_room, placement=placement)
    B["expect"] = money(rooms, placement)
    B["purse0"] = int(panel.get("purse"))
    res, err = try_post("/api/venue/room", {"structure_id": inn["sid"], "room_name": lord_room,
                                            "placement": placement}, timeout=120.0)
    B["res"], B["err"] = res, err
    B["purse1"] = int((get(f"/api/venue/rooms/{inn['sid']}", timeout=120.0) or {}).get("purse"))
    B["ok"] = bool(res and res.get("ok"))
    return B


def run_a3():
    inn = inn_or_skip("A3 the counter")
    if not inn:
        return
    B = book()
    check("A3 the lord stands inside the inn", B.get("inside"))
    party = B.get("party") or []
    pid = STAGE["pid"]
    print("  [party] " + "; ".join(f"{p['name'] or p['cid'][:8]} ({p['kind']}) default={p.get('default')}"
                                   for p in party), flush=True)
    check("A3 the panel lists the party: the lord and at least one of his company",
          any(p["cid"] == pid for p in party) and len(party) >= 2, f"party={len(party)}")
    loft = B.get("loft")
    low = [p for p in party if p["kind"] in ("servant", "guard")]
    if low:
        check("A3 every servant and guard defaults to the Common Loft (by kind)",
              all(p.get("default") == loft for p in low),
              f"loft={loft} servants/guards={[(p['name'], p.get('default')) for p in low]}")
    else:
        skip("A3 servants/guards default to the loft", "no servant or guard in this company")
    check("A3 every member has a default placement", all(p.get("default") for p in party),
          str([(p['name'], p.get('default')) for p in party if not p.get('default')]))
    if B.get("reason"):
        check("A3 a placement could be made (a free chamber and a companion)", False, B["reason"])
        return
    info(f"placement: lord -> {B['lord_room']!r}; {B['comp_name']} ({B['comp_kind']}) -> {B['comp_room']!r}; "
         f"others by default; panel total {B['expect']}d")
    res = B.get("res") or {}
    check("A3 POST /api/venue/room with a placement succeeded", B["ok"],
          f"err={B.get('err')} res={json.dumps(res)[:300]}")
    if not B["ok"]:
        return
    drop = B["purse0"] - B["purse1"]
    check("A3 paid == the panel's total == the purse's drop",
          int(res.get("paid") if res.get("paid") is not None else -1) == B["expect"] == drop,
          f"paid={res.get('paid')} panel_total={B['expect']} purse {B['purse0']}->{B['purse1']} (drop {drop})")
    plc = res.get("placement") or {}
    check("A3 the response's placement is what was asked (lord and companion)",
          plc.get(pid) == B["lord_room"] and plc.get(B["comp"]) == B["comp_room"], f"placement={plc}")
    check("A3 the response names keys", bool(res.get("keys")), f"keys={res.get('keys')}")
    ring = (get("/api/keys/ring") or {}).get("keys") or []
    print("  [ring] " + json.dumps(ring)[:500], flush=True)
    mine = [k for k in ring if k.get("room_name") == B["lord_room"] and k.get("live")]
    check("A3 GET /api/keys/ring holds the lord's chamber key", bool(mine), f"ring={ring}")


def run_a4():
    inn = inn_or_skip("A4 the keeper's ledger")
    if not inn:
        return
    B = book()
    if not B["ok"]:
        check("A4 a booking exists to be asked about", False, f"{B.get('reason') or B.get('err')}")
        return
    keeper = inn["keeper"]
    drain_entry_event()
    enter_inn()
    get(f"/api/dev/bring/{keeper}", timeout=120.0)
    r, t, sp, t0 = say("Which room did I take?", keeper)
    ps = prompts_since(t0)
    led = next((p for p in ps if LEDGER_MARK in p), "")
    i = led.find(LEDGER_MARK)
    seg = led[i:i + 900].replace("\n", " ") if i >= 0 else ""
    print(f"  [prompt excerpt] {seg[:700] or '(ledger absent)'}", flush=True)
    check("A4 the turn succeeded with a reply from the keeper", bool(sp) and t.get("winner_id") == keeper,
          f"winner={t.get('winner_id')} keeper={keeper}")
    check("A4 the keeper's prompt carried the ledger (YOUR LEDGER)", bool(led),
          f"{len(ps)} prompts since the turn; marker {LEDGER_MARK!r}")
    check("A4 ...and the lord's room is in it", bool(seg) and B["lord_room"] in seg,
          f"room={B['lord_room']!r} excerpt={seg[:300]!r}")
    names = B["lord_room"].lower() in sp.lower()
    print(f"  [A4] the keeper's answer names the right room ({B['lord_room']!r}): {names}", flush=True)
    leave()


def run_a5():
    inn = inn_or_skip("A5 the companion's bed")
    if not inn:
        return
    B = book()
    if not B["ok"]:
        check("A5 a booking exists", False, f"{B.get('reason') or B.get('err')}")
        return
    drain_entry_event()
    enter_inn()
    comp = B["comp"]
    get(f"/api/dev/bring/{comp}", timeout=120.0)
    r, t, sp, t0 = say("Where are you sleeping tonight?", comp)
    ps = prompts_since(t0)
    pr = next((p for p in ps if SHARED_MARK in p or APART_MARK in p), "")
    k = max(pr.find(SHARED_MARK), pr.find(APART_MARK)) if pr else -1
    print(f"  [prompt excerpt] {pr[k:k + 300].replace(chr(10), ' ') if k >= 0 else '(bed line absent)'}",
          flush=True)
    check("A5 the turn succeeded with a reply from the companion",
          bool(sp) and t.get("winner_id") == comp, f"winner={t.get('winner_id')} comp={comp}")
    check("A5 her prompt carried the bed line", bool(pr),
          f"{len(ps)} prompts; markers {SHARED_MARK!r}/{APART_MARK!r}")
    check("A5 ...and it names her room", bool(pr) and B["comp_room"] in pr[k:k + 400],
          f"room={B['comp_room']!r}")
    print(f"  [A5] her answer names her room ({B['comp_room']!r}): {B['comp_room'].lower() in sp.lower()}",
          flush=True)
    leave()


def run_a6():
    inn = inn_or_skip("A6 a key demanded back")
    if not inn:
        return
    B = book()
    if not B["ok"]:
        check("A6 a booking exists", False, f"{B.get('reason') or B.get('err')}")
        return
    comp = B["comp"]
    drain_entry_event()
    enter_inn()
    get(f"/api/dev/bring/{comp}", timeout=120.0)
    ring = (get("/api/keys/ring") or {}).get("keys") or []
    key = next((k for k in ring if k.get("issuer") and k.get("live") and k.get("inn")), None)
    if not key:
        check("A6 the lord holds a live inn key to give", False, f"ring={ring}")
        return
    kid = key["key_id"]
    g, err = try_post("/api/keys/give", {"key_id": kid, "to": comp})
    check("A6 the key is given to the companion", bool(g and g.get("ok")), f"give={g} err={err}")
    if not (g and g.get("ok")):
        return

    def ring_ids():
        return [k["key_id"] for k in (get("/api/keys/ring") or {}).get("keys") or []]

    check("A6 ...and it left the lord's ring", kid not in ring_ids(), f"ring={ring_ids()}")
    held = [k["key_id"] for k in (get(f"/api/keys/held?cid={comp}") or {}).get("keys") or []]
    info(f"keys he may ask of {B['comp_name']}: {held}")
    d, err = try_post("/api/keys/demand", {"key_id": kid, "holder": comp})
    print(f"  [demand] {json.dumps(d)[:300] if d else err}", flush=True)
    check("A6 the demand was accepted as a request", bool(d and d.get("ok")), f"demand={d} err={err}")
    if not (d and d.get("ok")):
        return
    if d.get("handed"):
        check("A6 a servant hands it over at once: the key is back on the ring", kid in ring_ids(),
              f"ring={ring_ids()}")
        return
    token = d.get("token")
    check("A6 the demand returned a chip token (verb demand_key)",
          bool(token) and token.get("verb") == "demand_key", f"token={token}")
    if not token:
        return
    n0 = len(server.log_text().splitlines())
    r, t, sp, t0 = say("", comp, tokens=[token])
    lines = server.log_text().splitlines()[n0:]
    hit = [l for l in lines if kid in l and (" hands back the key " in l or " keeps the key " in l)]
    accepted = any(" hands back the key " in l for l in hit)
    print(f"  [reply_to_offer] accepted={accepted} settle lines={[l[:160] for l in hit]}", flush=True)
    check("A6 her reply_to_offer was parsed and the demand settled (accept or decline)", bool(hit),
          "no 'hands back'/'keeps the key' line in backend.log")
    now = ring_ids()
    check("A6 the key moved or stayed as she answered", (kid in now) == accepted,
          f"accepted={accepted} ring={now}")
    leave()


def run_a7():
    inn = inn_or_skip("A7 the wrong bed")
    if not inn:
        return
    B = book()
    if not B["ok"]:
        check("A7 a booking exists", False, f"{B.get('reason') or B.get('err')}")
        return
    pid = STAGE["pid"]
    drain_entry_event()
    enter_inn()
    rm = get("/api/room", timeout=120.0)
    ven = rm.get("venue") or {}
    vrooms = sorted((ven.get("rooms") or {}).items())
    held_names = {B["lord_room"], B["comp_room"]}
    wrong = next(((rid, r["name"]) for rid, r in vrooms
                  if r.get("is_inn_bed_room") and r["name"] != B["loft"]
                  and not r.get("held") and r["name"] not in held_names), None)
    if not wrong:
        wrong = next(((rid, r["name"]) for rid, r in vrooms
                      if r.get("is_inn_bed_room") and not r.get("rented_by_player")), None)
        info(f"no free chamber: using {wrong}")
    if not wrong:
        skip("A7 the wrong bed", f"no other bed room in the house: {json.dumps(ven)[:200]}")
        return
    rid, rname = wrong
    tr, err = try_post("/api/room/travel", {"room_id": rid}, timeout=180.0)
    where = get(f"/api/dev/where/{pid}")
    if where.get("room") != rid:
        info(f"room/travel did not take him ({err or tr}); teleporting")
        get(f"/api/dev/teleport/{rid}")
        where = get(f"/api/dev/where/{pid}")
    check("A7 the lord stands in a guest chamber that is not his", where.get("room") == rid,
          f"room={where.get('room')} wanted {rid} ({rname})")
    rm = get("/api/room", timeout=120.0)
    rl = rm.get("room_lodging") or {}
    print(f"  [room_lodging] {json.dumps(rl)}  [venue.yours] {json.dumps((rm.get('venue') or {}).get('yours'))}",
          flush=True)
    check("A7 room_lodging: a bed room, not rented by him",
          bool(rl.get("is_inn_bed_room")) and not rl.get("rented_by_player"), str(rl))
    check("A7 room_lodging.yours names HIS room", B["lord_room"] in (rl.get("yours") or []),
          f"yours={rl.get('yours')} his={B['lord_room']!r}")
    res, err = try_post("/api/end-scene", {}, timeout=120.0)
    refused = err is not None and "not your room" in err.lower()
    print(f"  [end-scene] {'REFUSED: ' + err[-260:] if err else 'ACCEPTED (he slept!): ' + json.dumps(res)[:200]}",
          flush=True)
    check("A7 POST /api/end-scene refuses with 'This is not your room'", refused,
          f"err={err} res={json.dumps(res)[:200] if res else None}")


def run_a8():
    inn = inn_or_skip("A8 leaving with the key")
    if not inn:
        return
    B = book()
    if not B["ok"]:
        check("A8 a booking exists", False, f"{B.get('reason') or B.get('err')}")
        return
    drain_entry_event()
    inn_town = STAGE["town"]["sid"]
    world = get("/api/world/overworld", timeout=120.0)
    here = next((l for l in world.get("locations", []) if l.get("id") == inn_town), None) or {}
    px, py = float(here.get("x") or 0), float(here.get("y") or 0)
    setts = sorted((l for l in world.get("locations", [])
                    if l.get("type") in ("Settlement", "Village", "Town", "City")
                    and l.get("id") != inn_town),
                   key=lambda l: (l["x"] - px) ** 2 + (l["y"] - py) ** 2)
    opts = get("/api/travel/plan/options")
    comps = [c["id"] for c in opts.get("companions", [])][:2]
    chosen, err = None, None
    for s in setts[:8]:
        b = plan_body(s["id"], comps, 0)
        pv, err = try_post("/api/travel/plan/preview", b, timeout=120.0)
        if pv and pv.get("ok"):
            chosen = (s, b, pv)
            break
    if not chosen:
        check("A8 a journey out could be planned", False, f"{len(setts)} candidates; last err={err}")
        return
    s, b, pv = chosen
    b["plan_token"] = pv.get("plan_token")
    cf = post("/api/travel/plan/confirm", b, timeout=180.0)
    muster = ((cf.get("pending") or {}).get("muster") or {}).get("node")
    if muster:
        get(f"/api/dev/teleport/{muster}")
    for c in comps:
        get(f"/api/dev/bring/{c}", timeout=120.0)
    pend = {}
    for _ in range(30):
        pend = get("/api/travel/pending")
        if pend.get("can_set_out"):
            break
        post("/api/tick", {"minutes": 10, "skip_idle": True}, timeout=120.0)
    keys = pend.get("inn_keys") or []
    print(f"  [pending] at_muster={pend.get('at_muster')} can_set_out={pend.get('can_set_out')} "
          f"inn_keys={json.dumps(keys)[:500]}", flush=True)
    check("A8 at the muster GET /api/travel/pending lists the inn key he still carries",
          bool(keys), f"pending={json.dumps(pend)[:400]}")
    if not keys:
        return
    labels = [k.get("label") for k in keys]
    so, err = try_post("/api/travel/set_out", {}, timeout=180.0)
    print(f"  [set_out] kept_keys={(so or {}).get('kept_keys')} err={err}", flush=True)
    kept = (so or {}).get("kept_keys") or []
    check("A8 setting out without returning it: kept_keys names it",
          bool(so and so.get("ok")) and bool(kept) and all(k in labels for k in kept),
          f"kept={kept} listed={labels} err={err}")
    S["a8_keys"] = [k.get("key_id") for k in keys]


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

SCENARIOS = [("A1", run_a1), ("A2", run_a2), ("A3", run_a3), ("A4", run_a4),
             ("A5", run_a5), ("A6", run_a6), ("A7", run_a7), ("A8", run_a8)]


def post_mortem():
    """A8, off the copy once the server has let go: the theft deed with facts inn_key."""
    db, conn = fp.open_world(os.path.join(WORLD, "world.kuzu"))
    try:
        return fp.rows(conn, "MATCH (d:Deed) WHERE d.id STARTS WITH 'deed_innkey_' "
                             "RETURN d.id, d.kind, d.facts, d.victim_id, d.place_id")
    finally:
        fp.close_world(db, conn)


try:
    server.__enter__()
    for _ in range(120):
        try:
            urllib.request.urlopen("http://127.0.0.1:8080/v1/models", timeout=3)
            break
        except Exception:
            time.sleep(3)
    get("/api/room", timeout=240.0)
    for tag, fn in SCENARIOS:
        if not wanted(tag):
            continue
        S["cur"] = tag
        print(f"\n=== {tag} ===", flush=True)
        try:
            fn()
        except Exception as exc:
            traceback.print_exc()
            check(f"{tag} ran without an exception", False, f"{type(exc).__name__}: {exc}")
except Exception as exc:
    print("\nSMOKE ERROR (harness or game):", flush=True)
    traceback.print_exc()
    S["cur"] = "-"
    check("the smoke ran to the end", False, f"{type(exc).__name__}: {exc}")
finally:
    lt = server.log_text()
    print("\n=== backend.log scan ===", flush=True)
    print(f"  tracebacks: {lt.count('Traceback')}", flush=True)
    shown = {}
    for l in lt.splitlines():
        if ("Traceback" in l or "skipped" in l or l.startswith(
                ("[welcome]", "[key_deeds]", "[lodging]", "[keys]", "[tick]", "[travel]", "[venue]"))):
            tg = l.split("]")[0]
            shown[tg] = shown.get(tg, 0) + 1
            if shown[tg] <= 15:
                print("  [log] " + l[:260], flush=True)
    print(f"  [log] lines per tag: {shown}", flush=True)
    try:
        server.shutdown()
    except Exception:
        pass
    if S.get("a8_keys") and wanted("A8"):
        S["cur"] = "A8"
        try:
            deeds = post_mortem()
            print(f"  [A8 deeds] {deeds}", flush=True)
            mine = [d for d in deeds if any(d[0].endswith(k) for k in S["a8_keys"])]
            check("A8 a `theft` deed with facts inn_key exists for the key he rode off with",
                  any(d[1] == "theft" and "inn_key" in (d[2] or "") for d in mine),
                  f"deeds={deeds}")
        except Exception:
            traceback.print_exc()
            check("A8 the deed could be read off the copy", False, "post-mortem raised")
    print("\n==================== SUMMARY ====================")
    print(f"{'scn':4s} {'status':6s} check")
    for scn, status, name, detail in RESULTS:
        print(f"{scn:4s} {status:6s} {name}")
        if detail and status != "PASS":
            print(f"{'':11s}{detail[:400]}")
    fails = [r for r in RESULTS if r[1] == "FAIL"]
    secs = STATS["secs"]
    print(f"\n[stats] model turns {STATS['turns']}; secs "
          f"{min(secs) if secs else 0}/{round(sum(secs) / len(secs), 1) if secs else 0}/"
          f"{max(secs) if secs else 0}")
    print(f"{sum(1 for r in RESULTS if r[1] == 'PASS')} passed, {len(fails)} failed, "
          f"{sum(1 for r in RESULTS if r[1] == 'SKIP')} skipped; backend log {server.log_path}",
          flush=True)
    sys.exit(1 if fails else 0)
