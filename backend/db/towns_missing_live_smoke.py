"""LIVE smoke for Towns - the missing pieces (towns-missing M1-M5) - REAL LLM, world copy.

What no offline probe can say: with the real model, does the road talk end at the gate, does the
steward's render-day letter come out model-written, does a street talk reach the lord and take him
in, does the reeve's clerk answer a hail, and does a soul the lord stops beside get written without
any hail? Hard checks are mechanical (the turn succeeded, the flag was set, the soul was written);
the prose is PRINTED for a human to judge - the model's words are the model's, never asserted on.

  T1  THE GATE TALK (B5): the lord rides to a town of his county with a companion in the column;
      the ride is ticked to a few minutes short of the gate; ONE plain chat turn to the companion
      (POST /api/chat, the road parley's own door) carries the column through: journey_ride.arrived,
      arrival names the town and its nav enters it, the lord stands in the town and not in the
      column room. The companion's reply and the turn's events are printed.
  T2  THE STEWARD'S LETTER (B11): the lord in a town of his county (not his keep) across render
      day (the 1st): the clock walked THROUGH THE RUNNING BACKEND to the last evening of the month,
      over midnight, to past 17:00 on the 1st; pulses drive the drafter. Exactly one steward
      officer_digest letter to him, routed to that town, written by the MODEL. Body printed.
      (Alone: `--only T2` stages the last day of this month before boot, saving the long walk.)
  T3  STREET TALK (B4): two written souls in the lord's town street, one of the pair already known
      to him; pulses (and small ticks) until scene_talk lines arrive (cap 4 minutes), carrying
      written speakers' cids and a Join; then POST /api/scene/join seats every member. Lines printed.
  T4  THE REEVE'S HOUSEHOLD (B7): the head of a town of his county has the house (staged on the
      world copy before boot if the town predates it); the lord hails the CLERK (POST /api/hail),
      asks one plain line through the real chat path; the clerk is written afterwards.
  T5  WRITTEN ON INTENT (B8): a THIN townsman in the street, POST /api/world/settlement/<town>/intent
      with him held: written without any hail by the enrichment queue (cap 3 minutes); a second thin
      soul NOT held stays thin. His new name and sheet are printed.
  T0  (NOT WIRED) town_live_smoke's own scenarios run at import time and exit the interpreter: they
      cannot be imported. Run `python backend\\db\\town_live_smoke.py <backend> <world> [port]` apart.

Order of a full run: T5, T4, T3, T1, T2 (street scenes first, in daylight; the ride and the month
walk move the clock and the lord last).

Usage (from a worktree there is no models/: llama-server must already be up on :8080):
    python backend\\db\\towns_missing_live_smoke.py <backend_dir> <world_copy_dir> [port] [--only T3]
The world copy dir is created from SOVEREIGN_PROBE_SRC_DB (a world.kuzu path) or the main
checkout's testbed when it holds no world yet. Never port 8000.
"""
import calendar
import datetime
import json
import os
import re
import sys
import time
import traceback
import urllib.error
import urllib.request

ONLY = ""
if "--only" in sys.argv:
    _i = sys.argv.index("--only")
    ONLY = sys.argv[_i + 1].upper()
    del sys.argv[_i:_i + 2]

BACKEND = os.path.abspath(sys.argv[1])
WORLD = os.path.abspath(sys.argv[2])
PORT = int(sys.argv[3]) if len(sys.argv) > 3 else 8343
assert PORT != 8000, "8000 is the live game"
sys.path.insert(0, BACKEND)

from db import scenario_harness as sh  # noqa: E402

PASSED, FAILED, STATS = [], [], {"turns": 0, "secs": []}
SRC = os.environ.get("SOVEREIGN_PROBE_SRC_DB") or (
    r"C:\Users\afoot\Documents\Project Sovereign\backend\worlds"
    r"\frostholdshire-da6a2f\world.kuzu")

ORDER = ["T5", "T4", "T3", "T1", "T2"]
WANT = [ONLY] if ONLY in ORDER else ORDER
if ONLY == "T0":
    print("T0 is not wired here: run town_live_smoke.py apart (it executes at import).")
    sys.exit(0)

COLUMN_ROOM = "loc_travel_column_room"        # travel_api.COLUMN_ROOM_ID


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


# ---------------------------------------------------------------------------
# stage the world BEFORE boot (opening Kuzu read-write mutates it)
# ---------------------------------------------------------------------------
if not os.path.exists(os.path.join(WORLD, "world.kuzu")):
    sh.copy_world(SRC, WORLD)

from db import follow_probe as fp  # noqa: E402

STAGE = {}


def _blob(s):
    try:
        return json.loads(s) if s else {}
    except Exception:
        return {}


def stage():
    db, conn = fp.open_world(os.path.join(WORLD, "world.kuzu"))
    try:
        from db import acquaintance, drama_engine, name_knowledge, needs, reeves
        pid, fort = fp.world_ids(conn)
        now = int(drama_engine.now_abs(conn))
        rows = lambda q, p=None: fp.rows(conn, q, p)  # noqa: E731
        STAGE["pid"], STAGE["fort"] = pid, fort
        conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 50000", {"p": pid})
        conn.execute("MATCH (g:GameState) SET g.current_time = 540")      # 09:00
        cur = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]
        if isinstance(cur, datetime.datetime):
            cur = cur.date()
        if ONLY == "T2":
            # the last evening of this month (a fresh month when it is already past the 1st's
            # render day - the same month's last day): the walk over midnight is the scenario
            last = calendar.monthrange(cur.year, cur.month)[1]
            conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                         {"d": datetime.date(cur.year, cur.month, last), "t": 20 * 60})

        # the towns of the lord's county (type Settlement): (id, name, kind)
        cty = rows("MATCH (c:LocationNode)-[:CONTAINS]->(f:LocationNode {id: $f}) "
                   "RETURN c.id ORDER BY c.id", {"f": fort})
        towns = []
        for (co,) in cty:
            for sid, nm, blob in rows(
                    "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode) "
                    "WHERE s.type = 'Settlement' RETURN s.id, s.name, s.blob ORDER BY s.id",
                    {"c": co}):
                towns.append((sid, nm, _blob(blob).get("kind") or ""))
        assert towns, "no Settlement in the lord's county"
        STAGE["towns"] = towns
        STAGE["town_names"] = {sid: nm for sid, nm, _k in towns}
        try:
            STAGE["seat"] = reeves.seat_settlement(conn, pid)
        except Exception:
            STAGE["seat"] = None

        # T4: a town whose head has the household: the Clerk of his house. Raise the house on
        # the copy when the town predates it (reeves.seat_stamped / raise_house).
        today = cur
        big = [t for t in towns if t[2] in ("Town", "City")] or towns
        clerk = None
        town = None
        for sid, nm, _k in big:
            try:
                head = reeves.reeve_of(conn, sid, create=True)
                if not head:
                    continue
                try:
                    reeves.seat_stamped(conn, sid)
                except Exception as exc:
                    print(f"[stage] seat_stamped {sid}: {exc}")

                def find():
                    hl = rows("MATCH (c:Character {id: $h})-[:LOCATED_IN]->(l:LocationNode) "
                              "RETURN l.id", {"h": head})
                    if not hl or hl[0][0] == sid:
                        return None
                    r = rows("MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode {id: $l}) "
                             "WHERE 'Clerk' IN c.roles AND coalesce(c.is_dead, false) = false "
                             "RETURN c.id, coalesce(c.is_placeholder, false) ORDER BY c.id",
                             {"l": hl[0][0]})
                    return r[0] if r else None
                got = find()
                if not got:
                    try:
                        reeves.raise_house(conn, reeves._home_target(conn, sid), today)
                    except Exception as exc:
                        print(f"[stage] raise_house {sid}: {exc}")
                    got = find()
                if got:
                    clerk, town = got, sid
                    STAGE["head"] = head
                    break
            except Exception as exc:
                print(f"[stage] household of {sid} skipped: {exc}")
        STAGE["town"] = town or big[0][0]
        STAGE["clerk"] = clerk[0] if clerk else None
        STAGE["clerk_thin"] = bool(clerk[1]) if clerk else None

        # the cast: written, grown, bedded at the castle, unsworn (as town_live_smoke's)
        cast = []
        for cid, nm, roles in rows(
                "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)"
                "-[:CONTAINS]->(r:LocationNode)<-[:SLEEPS_AT]-(c:Character) "
                "WHERE s.type = 'Structure' AND r.type = 'Room' "
                "AND coalesce(c.is_dead, false) = false AND c.id <> $p "
                "AND coalesce(c.is_placeholder, false) = false "
                "AND coalesce(c.soul, '') <> '' "
                "AND coalesce(c.gaoled_until_day, 0) <= 0 "
                "RETURN DISTINCT c.id, c.name, c.roles ORDER BY c.id",
                {"f": fort, "p": pid}):
            rl = " ".join(str(x).lower() for x in (roles or []))
            if any(w in rl for w in ("knight", "guard", "soldier", "man-at-arms",
                                     "sergeant", "captain", "page", "squire")):
                continue
            cast.append((cid, nm))
        assert len(cast) >= 5, f"need 5 written castle souls, got {len(cast)}"
        STAGE["comps"] = cast[:3]            # T1: the companion candidates
        STAGE["pair"] = cast[3:5]            # T3: the two who talk in the street

        # T3: the pair know each other, one of them knows the lord (HAS_MET both ways, opinions
        # and names), and both want company - so the street league has a reason to talk.
        name_knowledge.ensure_schema(conn)
        (a, _an), (b, _bn) = STAGE["pair"]
        for x, y in ((a, pid), (pid, a), (a, b), (b, a)):
            acquaintance.ensure_has_met(conn, x, y)
        name_knowledge.ensure_knows_name(conn, a, b, "met", now - 100)
        name_knowledge.ensure_knows_name(conn, b, a, "met", now - 100)
        for tbl, sc in (("OPINION_OF", 50), ("TRUST_OF", 50)):
            for x, y in ((a, pid), (a, b), (b, a)):
                conn.execute(f"MATCH (:Character {{id: $a}})-[r:{tbl}]->(:Character "
                             f"{{id: $b}}) DELETE r", {"a": x, "b": y})
                conn.execute(f"MATCH (x:Character {{id: $a}}), (y:Character {{id: $b}}) "
                             f"CREATE (x)-[:{tbl} {{score: $s}}]->(y)",
                             {"a": x, "b": y, "s": sc})
        for cid in (a, b):
            needs.activate(conn, cid, now)
            needs.set_level(conn, cid, now, hunger=70, energy=70, social=10,
                            ease=70, love=70, purpose=40)
        STAGE["thin"] = {r[0] for r in rows(
            "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = true "
            "AND coalesce(c.is_dead, false) = false RETURN c.id")}
    finally:
        fp.close_world(db, conn)


stage()
print(f"[smoke] town {STAGE['town']} ({STAGE['town_names'].get(STAGE['town'])}) "
      f"head {STAGE.get('head')} clerk {STAGE.get('clerk')} (thin={STAGE.get('clerk_thin')}) "
      f"pair {[n for _c, n in STAGE['pair']]} comps {[n for _c, n in STAGE['comps']]} "
      f"towns={len(STAGE['towns'])} thin={len(STAGE['thin'])}", flush=True)

PROMPT_DIR = os.path.join(WORLD, "prompt_logs")
os.makedirs(PROMPT_DIR, exist_ok=True)
server = sh.ScenarioServer(BACKEND, WORLD, port=PORT, probe=True, no_llm=False,
                           extra_env={"SOVEREIGN_PROMPT_LOG_DIR": PROMPT_DIR})
BASE = server.base_url
RESULTS = {}
POST = {}                                    # cids to read once the server is stopped


def http(path, payload=None, timeout=60):
    req = urllib.request.Request(
        BASE + path,
        data=(json.dumps(payload).encode() if payload is not None else None),
        headers={"Content-Type": "application/json"},
        method=("POST" if payload is not None else "GET"))
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def try_http(path, payload=None, timeout=60):
    """-> (ok, body or the error text): a 409/503 is an answer to print, not a crash."""
    try:
        return True, http(path, payload, timeout)
    except urllib.error.HTTPError as e:
        try:
            return False, e.read().decode()[:300]
        except Exception:
            return False, str(e)
    except Exception as e:
        return False, str(e)[:300]


def logtext():
    return server.log_text()


def say(msg, to, tokens=None, timeout=280):
    body = {"message": msg, "to_npc": to}
    if tokens:
        body["tokens"] = tokens
    t0 = time.time()
    r = http("/api/chat", body, timeout=timeout)
    STATS["secs"].append(round(time.time() - t0, 1))
    STATS["turns"] += 1
    t = (r.get("turn") or {}) if isinstance(r, dict) else {}
    sp = (t.get("speech") or "").strip()
    beat = (t.get("beat") or t.get("action") or "").strip()
    print(f"\n  YOU: {msg or '(empty box)'}", flush=True)
    if beat and beat != "Says":
        print(f"  [beat] {beat}", flush=True)
    print(f"  {t.get('winner_name', '?')}: {sp}", flush=True)
    return r, t, sp


def end_scene():
    """Close the talk (POST /api/parley/leave). NOT /api/end-scene: that one jumps the clock."""
    try:
        http("/api/parley/leave", {}, timeout=120)
    except Exception as e:
        print(f"  [parley/leave] {e}", flush=True)


def parse_clock(rm):
    """-> (day, month, year, minute of day) of /api/room's '2 Jan, 1066' and '9:00 AM'."""
    months = {m: i for i, m in enumerate(
        ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
    m = re.match(r"\s*(\d+)\s+([A-Za-z]+)\.?,?\s+(\d+)", str(rm.get("current_date")))
    t = re.match(r"\s*(\d+):(\d+)\s*([AP]M)", str(rm.get("current_time")), re.I)
    assert m and t, f"clock unreadable: {rm.get('current_date')!r} {rm.get('current_time')!r}"
    hh = int(t.group(1)) % 12 + (12 if t.group(3).upper() == "PM" else 0)
    return int(m.group(1)), months[m.group(2)[:3].lower()], int(m.group(3)), hh * 60 + int(t.group(2))


def to_midday():
    """The street is empty at dawn: spend the lord's time to mid-morning first."""
    rm = {}
    for _ in range(60):
        rm = http("/api/room", timeout=120)
        _d, _m, _y, mins = parse_clock(rm)
        if 10 * 60 <= mins < 16 * 60:
            break
        http("/api/tick", {"minutes": 30, "skip_idle": True}, timeout=180)
    print(f"  [clock] {rm.get('current_time')} {rm.get('current_date')}", flush=True)


def go_town(town=None):
    town = town or STAGE["town"]
    http("/api/room", timeout=180)
    ok, r = try_http(f"/api/dev/teleport/{town}", None, 60)
    print(f"  [teleport {town}] {r}", flush=True)
    return town


# ---------------------------------------------------------------------------
# T5  written on intent (B8)
# ---------------------------------------------------------------------------
def run_t5():
    print("\n=== T5: a soul he stops beside is written without a hail (B8) ===", flush=True)
    town = go_town()
    to_midday()
    life = http(f"/api/world/settlement/{town}/life", timeout=90)
    people = life.get("people", [])
    thin = [p["id"] for p in people if not p.get("written") and p["id"] != STAGE["pid"]]
    print(f"  [life] {len(people)} figures, {len(thin)} thin", flush=True)
    check("T5 two thin souls stand in the street", len(thin) >= 2, f"thin={len(thin)}")
    if len(thin) < 2:
        return
    held, other = thin[0], thin[1]
    POST["T5_held"], POST["T5_other"] = held, other
    ok, r = try_http(f"/api/world/settlement/{town}/intent", {"held": [held]}, 60)
    print(f"  [intent] {json.dumps(r)[:400]}", flush=True)
    check("T5 the intent door answers and queued the held soul",
          ok and isinstance(r, dict) and r.get("ok") and held in (r.get("queued") or []), str(r)[:300])
    written = False
    t_end = time.time() + 180
    while time.time() < t_end:
        try:
            http("/api/idle/pulse", {}, timeout=180)
        except Exception as e:
            print(f"  [pulse] {e}", flush=True)
        time.sleep(5.2)
        try:
            lf = http(f"/api/world/settlement/{town}/life", timeout=90)
            mine = next((p for p in lf.get("people", []) if p["id"] == held), None)
            if mine and mine.get("written"):
                written = True
                break
        except Exception as e:
            print(f"  [life] {e}", flush=True)
    print(f"  [T5] held soul written in the street read: {written}; "
          f"log lines: {[l[:160] for l in logtext().splitlines() if held in l and 'enrich' in l][:4]}",
          flush=True)
    RESULTS["T5"] = True


# ---------------------------------------------------------------------------
# T4  the reeve's household: hail the clerk (B7)
# ---------------------------------------------------------------------------
def run_t4():
    print("\n=== T4: hail the reeve's CLERK (B7) ===", flush=True)
    clerk = STAGE.get("clerk")
    check("T4 a clerk of the head's house exists on the world copy", bool(clerk))
    if not clerk:
        return
    POST["T4_clerk"] = clerk
    town = go_town()
    to_midday()
    ok, r = try_http("/api/hail", {"npc_id": clerk}, 300)
    print(f"  [hail] {str(r)[:300]}", flush=True)
    check("T4 the hail succeeded", ok and isinstance(r, dict) and r.get("status") == "ok", str(r)[:300])
    if not ok:
        return
    r2, t, sp = say("Good day to you. What is your work in this town?", clerk)
    check("T4 the clerk's reply parsed (a turn with speech)", bool(sp))
    end_scene()
    RESULTS["T4"] = True


# ---------------------------------------------------------------------------
# T3  street talk overheard (B4)
# ---------------------------------------------------------------------------
def run_t3():
    print("\n=== T3: a talk in the street reaches the lord and takes him in (B4) ===", flush=True)
    (a, an), (b, bn) = STAGE["pair"]
    town = go_town()
    to_midday()
    for cid in (a, b):
        http(f"/api/dev/bring/{cid}", timeout=120)
    where = [http(f"/api/dev/where/{c}").get("room") for c in (a, b, STAGE["pid"])]
    print(f"  [where] {an}, {bn}, lord -> {where}", flush=True)
    check("T3 the pair and the lord stand in the same street room", len(set(where)) == 1, str(where))
    got, joinable, key = [], None, None
    t_end = time.time() + 240
    i = 0
    while time.time() < t_end:
        try:
            r = http("/api/idle/pulse", {}, timeout=180)
        except Exception as e:
            print(f"  [pulse] {e}", flush=True)
            r = {}
        st = (r or {}).get("scene_talk")
        if st:
            key = st.get("key") or key
            for ln in st.get("lines") or []:
                got.append(ln)
                print(f"  [scene_talk] {ln.get('name')} ({ln.get('cid')}): {ln.get('text')}", flush=True)
            print(f"  [scene_talk] key={st.get('key')} joinable={st.get('joinable')}", flush=True)
            if st.get("joinable"):
                joinable = st
                break
        time.sleep(5.2)
        i += 1
        if i % 6 == 0:                      # the round's clock: a few minutes of the lord's time
            try:
                http("/api/tick", {"minutes": 5, "skip_idle": True}, timeout=180)
            except Exception as e:
                print(f"  [tick] {e}", flush=True)
    check("T3 scene_talk lines arrived on the pulse (a street talk the model made)", bool(got),
          "no scene_talk within 4 minutes (the soul's own choice to talk; pulse log below)")
    speakers = {ln.get("cid") for ln in got if ln.get("cid")}
    POST["T3_speakers"] = sorted(speakers)
    check("T3 the lines carry speaker cids", bool(got) and all(ln.get("cid") for ln in got), str(got)[:300])
    check("T3 the speakers are souls of the staged pair (written)",
          bool(speakers) and speakers <= {a, b} | set(c for c, _n in STAGE["comps"]),
          str(speakers))
    check("T3 a Join was offered (joinable)", bool(joinable))
    if joinable and key:
        members = set(key.split("|"))
        ok, r = try_http("/api/scene/join", {"npc_id": next(iter(speakers), None)}, 120)
        print(f"  [join] {str(r)[:400]}", flush=True)
        check("T3 the street join door opened", ok, str(r)[:300])
        if ok and isinstance(r, dict):
            seated = {m.get("cid") for m in r.get("members") or []}
            check("T3 the join seats every member of the talk", members <= seated,
                  f"talk {members} seated {seated}")
        end_scene()
    RESULTS["T3"] = True


# ---------------------------------------------------------------------------
# T1  the gate talk (B5)
# ---------------------------------------------------------------------------
def run_t1():
    print("\n=== T1: the saddle talk that reaches the gate (B5) ===", flush=True)
    pid, fort = STAGE["pid"], STAGE["fort"]
    http("/api/room", timeout=180)
    http(f"/api/dev/teleport/{fort}", timeout=60)
    opts = http("/api/travel/plan/options", timeout=60)
    offered = [c["id"] for c in opts.get("companions", [])]
    comp = next((c for c, _n in STAGE["comps"] if c in offered), None) or (offered[0] if offered else None)
    comp_name = next((n for c, n in STAGE["comps"] if c == comp), comp)
    check("T1 the travel plan offers a companion", bool(comp), f"offered={offered[:6]}")
    if not comp:
        return
    # the nearest town that is not too near for a planned journey
    best = None
    for sid, nm, _k in STAGE["towns"][:8]:
        ok, pv = try_http("/api/travel/plan/preview",
                          {"target_id": sid, "mode": "horse", "companions": [comp], "knights": [],
                           "guards": 0, "depart": "asap"}, 90)
        if not ok or not isinstance(pv, dict) or not pv.get("ok"):
            print(f"  [plan] {nm}: {str(pv)[:120]}", flush=True)
            continue
        mins = ((pv.get("eta") or {}).get("riding_minutes")) or 10 ** 9
        print(f"  [plan] {nm}: {mins} riding minutes", flush=True)
        if best is None or mins < best[0]:
            best = (mins, sid, nm, pv)
    check("T1 a town of the county can be ridden to", bool(best))
    if not best:
        return
    _m, dest, dest_name, pv = best
    body = {"target_id": dest, "mode": "horse", "companions": [comp], "knights": [],
            "guards": 0, "depart": "asap"}
    cb = dict(body)
    if pv.get("plan_token"):
        cb["plan_token"] = pv["plan_token"]
    cf = http("/api/travel/plan/confirm", cb, timeout=90)
    mn = ((cf.get("pending") or {}).get("muster") or {}).get("node")
    if mn:
        http(f"/api/dev/teleport/{mn}")
    http(f"/api/dev/bring/{comp}", timeout=120)
    so = http("/api/travel/set_out", {}, timeout=90)
    check("T1 set out with the company",
          bool(so.get("ok")) and (so.get("journey") or {}).get("party_size", 0) >= 2,
          json.dumps(so)[:300])
    # ride to within a few minutes of the gate (ticks; the talk's one turn must arrive)
    near = False
    for _ in range(400):
        st = (http("/api/travel/status", timeout=60) or {}).get("journey")
        if not st:
            break
        rem = float(st["minutes_total"]) - float(st["minutes_done"])
        if st.get("state") == "riding" and not st.get("delay_min") and rem <= 7:
            near = True
            print(f"  [ride] {rem:.1f} riding minutes to the gate", flush=True)
            break
        if st.get("state") == "riding" and not st.get("delay_min"):
            step = int(max(1, min(rem - 5, 240)))
        else:
            step = 60
        t = http("/api/tick", {"minutes": step, "demo_journey": False, "skip_idle": True,
                               "part_of_long": False}, timeout=600)
        ji = t.get("journey_interrupt")
        if isinstance(ji, dict):
            k = ji.get("kind")
            if k == "arrival":
                break
            if k == "stop":
                http("/api/travel/continue", {"inn_supper": False})
            elif k == "event":
                ev = ji.get("event") or http("/api/travel/event").get("event") or {}
                ch = [c for c in (ev.get("choices") or []) if c.get("available", True)]
                http("/api/travel/event/resolve",
                     {"choice": str((ch[0] if ch else {}).get("id") or "push_on")})
    check("T1 the column is a few minutes short of the gate, riding", near,
          "the ride overshot or never came near (arrived by tick, or never riding)")
    if not near:
        return
    # Ride & talk: the road tier seats the party in the riding column first (RoadTier posts
    # /api/travel/column {on: true} on entry; travel_api ~l.3471). The first run skipped it,
    # so the "saddle talk" was spoken in the castle courtyard and never advanced the column.
    col = http("/api/travel/column", {"on": True})
    print(f"  [column] {json.dumps(col)[:300]}", flush=True)
    w = http(f"/api/dev/where/{pid}")
    check("T1 the lord rides in the column room", w.get("room") == COLUMN_ROOM, str(w))
    ride = None
    for turn in range(1, 4):
        r, t, sp = say("Friend, how long till we reach the gate?", comp)
        ride = r.get("journey_ride") if isinstance(r, dict) else None
        print(f"  [journey_ride] {json.dumps(ride)[:700]}", flush=True)
        for ev in (ride or {}).get("events") or []:
            print(f"  [ride event] {ev}", flush=True)
        for ev in (r.get("events") or t.get("events") or []) if isinstance(r, dict) else []:
            print(f"  [turn event] {ev}", flush=True)
        check(f"T1 turn {turn} succeeded with a reply", bool(sp))
        if (ride or {}).get("arrived"):
            break
    arr = (ride or {}).get("arrival") or {}
    nav = arr.get("nav") or {}
    check("T1 journey_ride.arrived is true", bool(ride and ride.get("arrived")), str(ride)[:300])
    check("T1 arrival is not an interruption", bool(ride) and ride.get("interrupted") is False, str(ride)[:200])
    check("T1 arrival names the town", arr.get("name") == STAGE["town_names"].get(dest, dest_name), str(arr))
    check("T1 arrival nav enters the town's settlement tier",
          nav.get("settlement") == dest and not nav.get("interior"), str(nav))
    w2 = http(f"/api/dev/where/{pid}")
    pres = http(f"/api/player/presence?node={dest}")
    print(f"  [where] lord -> {w2.get('room_name')} ({w2.get('room_type')}); presence {pres}", flush=True)
    check("T1 the lord stands in the town, not in the column room",
          w2.get("room") != COLUMN_ROOM and pres.get("present") is True, f"{w2} {pres}")
    end_scene()
    RESULTS["T1"] = True


# ---------------------------------------------------------------------------
# T2  the steward's render-day letter (B11)
# ---------------------------------------------------------------------------
_DIGEST_SEEN = {}   # letter id -> its draft facts, from the first poll that saw it held


def _digests(ps, pid):
    """The steward's render-day digests to the lord. A held letter is known by its draft; once
    the model writes it, post_engine.finish_draft POPS the draft, so a letter seen held is
    followed by its id from then on (the first run lost it the moment it was written)."""
    out = []
    for l in ps.get("letters", []):
        d = l.get("draft") or {}
        if (d.get("purpose") == "officer_digest" and d.get("office") == "steward"
                and l.get("recipient_cid") == pid
                and any("render day" in str(f) for f in d.get("facts") or [])):
            _DIGEST_SEEN.setdefault(l.get("id"), list(d.get("facts") or []))
            out.append(l)
        elif l.get("id") in _DIGEST_SEEN:
            out.append(l)
    return out


def run_t2():
    print("\n=== T2: the steward's render-day letter to a lord away in a town (B11) ===", flush=True)
    pid = STAGE["pid"]
    town = go_town()
    # to the last evening of the month (HTTP, day strides: the day passes run)
    for _ in range(80):
        rm = http("/api/room", timeout=120)
        day, mon, yr, mins = parse_clock(rm)
        last = calendar.monthrange(yr, mon)[1]
        delta = (last - day) * 1440 + (21 * 60 - mins)
        if delta <= 0:
            break
        http("/api/tick", {"minutes": min(delta, 1440), "skip_idle": True, "part_of_long": True},
             timeout=1500)
    print(f"  [clock] {rm.get('current_date')} {rm.get('current_time')} (last day {last})", flush=True)
    check("T2 the clock stands on the last evening of a month", day == last and mins >= 21 * 60,
          f"{day}/{mon} {mins}")
    # over midnight, then through the 1st to past the hall's close (17:00)
    for _ in range(10):
        http("/api/tick", {"minutes": 30, "skip_idle": True}, timeout=1500)
        day, mon, yr, mins = parse_clock(http("/api/room", timeout=120))
        if day == 1:
            break
    check("T2 it is the 1st (render day)", day == 1, f"day {day}")
    for _ in range(14):
        day, mon, yr, mins = parse_clock(http("/api/room", timeout=120))
        if day != 1 or mins >= 17 * 60 + 30:
            break
        http("/api/tick", {"minutes": 120, "skip_idle": True}, timeout=1500)
    day, mon, yr, mins = parse_clock(http("/api/room", timeout=120))
    print(f"  [clock] day {day} minute {mins}", flush=True)
    here = http(f"/api/dev/where/{pid}")
    print(f"  [where] lord -> {here.get('room_name')} ({here.get('room_type')})", flush=True)
    letter = None
    t_end = time.time() + 600
    i = 0
    while time.time() < t_end:
        ps = http("/api/dev/post_state", timeout=60)
        mine = _digests(ps, pid)
        got = [l for l in mine if (l.get("body") or "").strip()]
        print(f"  [poll {i}] steward digests {len(mine)}, written {len(got)}", flush=True)
        if got:
            letter = got[0]
            break
        try:
            http("/api/idle/pulse", {}, timeout=180)
        except Exception as e:
            print(f"  [pulse] {e}", flush=True)
        time.sleep(5.2)
        if i % 6 == 5:
            http("/api/tick", {"minutes": 5, "skip_idle": True}, timeout=300)
        i += 1
    check("T2 a steward officer_digest letter exists with a body", bool(letter))
    if letter:
        body = (letter.get("body") or "").strip()
        print(f"  [letter] id={letter.get('id')} from={letter.get('sender_cid')} "
              f"to={letter.get('recipient_cid')} to_place={letter.get('to_place')} "
              f"state={letter.get('state')}", flush=True)
        print(f"  [draft facts] {json.dumps(_DIGEST_SEEN.get(letter.get('id')))[:900]}", flush=True)
        print("  [letter body, verbatim]\n" + body + "\n  [end body]", flush=True)
        check("T2 routed to the town the lord is in", letter.get("to_place") == town,
              f"to_place={letter.get('to_place')} town={town}")
        check("T2 body written by the model (not the no-model marker)",
              bool(body) and "No model is running" not in body)
        # more pulses and time: never a second letter
        for _ in range(4):
            try:
                http("/api/idle/pulse", {}, timeout=180)
            except Exception:
                pass
            time.sleep(5.2)
        http("/api/tick", {"minutes": 30, "skip_idle": True}, timeout=600)
        again = _digests(http("/api/dev/post_state", timeout=60), pid)
        check("T2 exactly one steward render-day letter", len(again) == 1, f"n={len(again)}")
    RESULTS["T2"] = True


# ---------------------------------------------------------------------------
# post-mortem: the DB is free once the server is stopped
# ---------------------------------------------------------------------------
def post_row(cid):
    db, conn = fp.open_world(os.path.join(WORLD, "world.kuzu"))
    try:
        r = fp.rows(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_placeholder, false), "
                          "c.name, c.roles, coalesce(c.soul, '')", {"c": cid})
        return r[0] if r else None
    finally:
        fp.close_world(db, conn)


def post_mortem():
    c = POST.get("T4_clerk")
    if c:
        r = post_row(c)
        print(f"\n[T4 post-mortem] clerk {c}: {r[1:3] if r else None}", flush=True)
        check("T4 the clerk is written after the hail (is_placeholder false)",
              bool(r) and r[0] is False, str(r[:3] if r else None))
    h, o = POST.get("T5_held"), POST.get("T5_other")
    if h:
        r = post_row(h)
        print(f"\n[T5 post-mortem] held {h}: name={r[1] if r else None} roles={r[2] if r else None}\n"
              f"  sheet: {(r[3] or '')[:500] if r else ''}", flush=True)
        check("T5 the held soul is written without any hail (is_placeholder false)",
              bool(r) and r[0] is False, str(r[:3] if r else None))
    if o:
        r = post_row(o)
        check("T5 the soul NOT held stays thin (is_placeholder true)",
              bool(r) and r[0] is True, str(r[:3] if r else None))
    for s in POST.get("T3_speakers") or []:
        r = post_row(s)
        check(f"T3 speaker {s} is a written soul", bool(r) and r[0] is False, str(r[:3] if r else None))


# ---------------------------------------------------------------------------
try:
    server.__enter__()
    for _ in range(120):
        try:
            urllib.request.urlopen("http://127.0.0.1:8080/v1/models", timeout=3)
            break
        except Exception:
            time.sleep(3)
    http("/api/room", timeout=180)
    RUN = {"T5": run_t5, "T4": run_t4, "T3": run_t3, "T1": run_t1, "T2": run_t2}
    for tag in WANT:
        try:
            RUN[tag]()
        except Exception:
            print(f"\n{tag} ERROR (harness or game):", flush=True)
            traceback.print_exc()
            FAILED.append(f"{tag} raised")
            end_scene()
except Exception:
    print("\nSMOKE ERROR (harness or game):", flush=True)
    traceback.print_exc()
    FAILED.append("smoke raised")
finally:
    lt = logtext()
    print("\n=== backend.log scan ===", flush=True)
    print(f"  tracebacks: {lt.count('Traceback')}", flush=True)
    shown = {}
    for l in lt.splitlines():
        if ("skipped" in l or "Traceback" in l or "Error" in l
                or l.startswith(("[town", "[enrich]", "[accost]", "[hail]", "[ride-talk]",
                                 "[travel]", "[render-day]", "[bearer]", "[post", "[word",
                                 "[scene", "[npc_scene", "[chat]"))):
            tag = l.split("]")[0]
            shown[tag] = shown.get(tag, 0) + 1
            if shown[tag] <= 20:
                print("  [log] " + l[:300], flush=True)
    print(f"  [log] lines per tag: {shown}", flush=True)
    try:
        server.shutdown()
    except Exception:
        pass
    try:
        post_mortem()
    except Exception:
        traceback.print_exc()
        FAILED.append("post-mortem raised")
    secs = STATS["secs"]
    print(f"\n[stats] model turns {STATS['turns']}; secs "
          f"{min(secs) if secs else 0}/{round(sum(secs) / len(secs), 1) if secs else 0}"
          f"/{max(secs) if secs else 0}", flush=True)
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed", flush=True)
    for f in FAILED:
        print("  FAILED: " + f)
    sys.exit(1 if FAILED else 0)
