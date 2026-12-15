"""LIVE smoke for Towns M2 + M6 (towns-m2m6) - REAL LLM, world copy, real uvicorn over HTTP.

  S1 A TOWN'S CHARACTER IN TALK (M6): a townsman whose HOME is a town of the lord's county is
     hailed and talked to; the prompt must carry "What every soul of this town grows up knowing"
     with the town's real facts (`town_character.facts`), and at least one of 3 replies draws on a
     dealt fact. Control: a castle servant standing in that town must NOT have the line.
  S2 THE MILL: lord in a town mill with its miller; /api/mill/state, buy flour, /api/mill/measure,
     a second watch the same day is refused with its reason.
  S3 BOOKS: at a Scribe - the commission menu carries the book flag; order the cheapest book;
     advance the clock; collect; it is in his goods; sell it back.
  S4 CUSTOMS: a Docks (customs) of his own county with its officer: ledger, search one landing,
     refused at night.
  S5 MUSTER: a town barracks of his own county with the sergeant: /api/muster/state, raise spears,
     the company appears in /api/military/book.
  S6 TAKE SHIP: Docks of an active port with a dockmaster and a companion: options, embark, drive
     the voyage, TALK ON DECK (2 turns), sail on to arrival.
  S7 LEARNED DIRECTORY: a town outside his realm (known.all false, no lots), learn two lots while
     present, refused while not present; his own county's town has known.all true.
  S8 DEBT FOR A LIBERTY: SKIPPED here (needs finance/liberty fixtures; debt_liberty_probe covers it).

Staging (people, mills, docks, a logged landing, the clock) is done on the world COPY before boot;
everything a scenario asserts is then driven through the running server's HTTP doors.

Usage (llama-server must already be up on :8080):
    python backend\\db\\towns_m2m6_live_smoke.py <backend_dir> <world_copy_dir> [port] [--only S1,S6]
Never port 8000. The world copy is made from SOVEREIGN_PROBE_SRC_DB or the testbed world.
"""
import datetime
import glob
import json
import os
import re
import sys
import time
import traceback
import urllib.error
import urllib.request

ONLY = []
if "--only" in sys.argv:
    _i = sys.argv.index("--only")
    ONLY = [x.strip().upper() for x in sys.argv[_i + 1].split(",") if x.strip()]
    del sys.argv[_i:_i + 2]

BACKEND = os.path.abspath(sys.argv[1])
WORLD = os.path.abspath(sys.argv[2])
PORT = int(sys.argv[3]) if len(sys.argv) > 3 else 8344
assert PORT != 8000, "8000 is the live game"
sys.path.insert(0, BACKEND)

from db import scenario_harness as sh  # noqa: E402

LOGDIR = r"C:\Users\afoot\Documents\Project Sovereign\logs\townlay"
os.makedirs(LOGDIR, exist_ok=True)
SRC = os.environ.get("SOVEREIGN_PROBE_SRC_DB") or (
    r"C:\Users\afoot\Documents\Project Sovereign\backend\worlds"
    r"\frostholdshire-da6a2f\world.kuzu")
ORDER = ["S1", "S7", "S2", "S3", "S4", "S5", "S6", "S8"]
WANT = [t for t in ORDER if not ONLY or t in ONLY]

RESULT = {}          # tag -> (PASS|FAIL|SKIP, reason)
STATS = {"turns": 0, "secs": []}
CUR = {"tag": None}


def P(msg=""):
    """Print and append to the current scenario's log file."""
    print(msg, flush=True)
    tag = CUR["tag"]
    if tag:
        with open(os.path.join(LOGDIR, f"smoke_{tag}.txt"), "a", encoding="utf-8") as f:
            f.write(str(msg) + "\n")


def verdict(tag, status, reason):
    RESULT[tag] = (status, reason)
    P(f"{status} {tag} - {reason}")


# ---------------------------------------------------------------------------
# stage the world COPY before boot
# ---------------------------------------------------------------------------
if not os.path.exists(os.path.join(WORLD, "world.kuzu")):
    sh.copy_world(SRC, WORLD)

from db import follow_probe as fp  # noqa: E402

ST = {}


def _blob(s):
    try:
        return json.loads(s) if s else {}
    except Exception:
        return {}


def stage():
    from db import (cogs, econ, passage, probe_fixtures as pf, purse, realm_knowledge,
                    sea_lanes as sl, tolls, town_character as tch)
    from db.placeholder_generator import OCCUPATIONS, insert_placeholder_char
    db, conn = fp.open_world(os.path.join(WORLD, "world.kuzu"))
    rows = lambda q, p=None: fp.rows(conn, q, p)  # noqa: E731
    try:
        pid, fort = fp.world_ids(conn)
        ST["pid"], ST["fort"] = pid, fort
        conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 60000", {"p": pid})
        own = rows("MATCH (c:LocationNode)-[:CONTAINS]->(f:LocationNode {id: $f}) "
                   "RETURN c.id ORDER BY c.id", {"f": fort})[0][0]
        ST["own"] = own
        try:
            mine = set(realm_knowledge.mine_counties(conn, pid))
        except Exception as exc:
            print(f"[stage] mine_counties: {exc}")
            mine = {own}
        ST["mine"] = mine

        # the clock: forward to a Tuesday, 10:00 (never a holy rest, never night)
        cur = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]
        if isinstance(cur, datetime.datetime):
            cur = cur.date()
        d = cur
        while d.weekday() != 1:
            d += datetime.timedelta(days=1)
        conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = 600", {"d": d})

        def soul(cid, name, roles, gold=200):
            insert_placeholder_char(conn, cid, name, datetime.date(1030, 1, 1), "Male",
                                    roles=roles)
            conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g, c.is_placeholder = false",
                         {"c": cid, "g": int(gold)})
            return cid

        def place(cid, node):
            conn.execute("MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
                         {"id": cid})
            conn.execute("MATCH (c:Character {id: $id}), (l:LocationNode {id: $l}) "
                         "CREATE (c)-[:LOCATED_IN]->(l)", {"id": cid, "l": node})

        def link(a, b):
            conn.execute("MATCH (a:LocationNode {id: $a}), (b:LocationNode {id: $b}) "
                         "CREATE (a)-[:CONTAINS]->(b)", {"a": a, "b": b})

        def mint_struct(sid, name, parent, blob, room_name="Floor"):
            pf.create_full(conn, "LocationNode", {
                "id": sid, "name": name, "type": "Structure", "blob": json.dumps(blob),
                "x": 0.0, "y": 0.0, "elevation": 0.0, "local_x": 0.0, "local_y": 0.0,
                "width": 20.0, "height": 20.0, "z_level": 0, "polygon": "[]"})
            link(parent, sid)
            rid = sid + "_room"
            pf.create_full(conn, "LocationNode", {
                "id": rid, "name": room_name, "type": "Room", "blob": "{}", "polygon": "[]",
                "x": 0.0, "y": 0.0, "elevation": 0.0, "local_x": 0.0, "local_y": 0.0,
                "width": 0.0, "height": 0.0, "z_level": 0})
            link(sid, rid)
            return rid

        def first_room(struct_id, prefer=()):
            rr = rows("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
                      "WHERE r.type = 'Room' RETURN r.id, r.name ORDER BY r.id", {"s": struct_id})
            for pn in prefer:
                for rid, nm in rr:
                    if nm == pn:
                        return rid
            bad = ("Window", "Stairs")
            for rid, nm in rr:
                if nm not in bad:
                    return rid
            return rr[0][0] if rr else struct_id

        # --- the cast: written castle souls (companion, control servant)
        cast = []
        for cid, nm, roles in rows(
                "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)"
                "-[:CONTAINS]->(r:LocationNode)<-[:SLEEPS_AT]-(c:Character) "
                "WHERE s.type = 'Structure' AND r.type = 'Room' "
                "AND coalesce(c.is_dead, false) = false AND c.id <> $p "
                "AND coalesce(c.is_placeholder, false) = false "
                "AND coalesce(c.soul, '') <> '' AND coalesce(c.gaoled_until_day, 0) <= 0 "
                "RETURN DISTINCT c.id, c.name, c.roles ORDER BY c.id", {"f": fort, "p": pid}):
            rl = " ".join(str(x).lower() for x in (roles or []))
            if any(w in rl for w in ("knight", "guard", "soldier", "man-at-arms", "sergeant",
                                     "captain", "page", "squire")):
                continue
            cast.append((cid, nm, list(roles or [])))
        ST["cast"] = cast
        # the control servant: written, castle-homed, no town character of his own
        servant = None
        for cid, nm, roles in cast:
            if not tch.facts_for_char(conn, cid):
                servant = (cid, nm)
                break
        ST["servant"] = servant
        comp = next(((c, n) for c, n, _r in cast if not servant or c != servant[0]), None)
        ST["comp"] = comp

        # --- S1: a town of the county with a homed soul, and its character
        towns = []
        for sid, nm, ty, blob in rows(
                "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode) "
                "WHERE s.type IN ['Settlement', 'Village'] RETURN s.id, s.name, s.type, s.blob "
                "ORDER BY s.id", {"c": own}):
            towns.append((sid, nm, ty, _blob(blob).get("kind") or ""))
        ST["towns"] = towns
        s1 = None
        for sid, nm, ty, kind in towns:
            homed = rows("MATCH (c:Character) WHERE c.home_id = $s AND coalesce(c.is_dead, false) = false "
                         "AND NOT 'Player' IN c.roles AND NOT (c)-[:HOLDS_TITLE]->(:TitleNode) "
                         "RETURN c.id, c.name, c.roles, coalesce(c.is_placeholder, false) ORDER BY c.id",
                         {"s": sid})
            homed = [h for h in homed if tch.facts_for_char(conn, h[0])]
            if homed:
                s1 = (sid, nm, homed[0])
                break
        if s1:
            ch = tch.of(conn, s1[0])
            ST["s1"] = {"sid": s1[0], "name": s1[1], "cid": s1[2][0], "cname": s1[2][1],
                        "roles": list(s1[2][2] or []), "thin": bool(s1[2][3]),
                        "char": ch, "facts": tch.facts(conn, s1[0])}
        # also keep the facts of every town (so the log can compare)
        # --- S2: a mill with a miller in a town of his county
        mill_town = next((t for t in towns if t[2] == "Settlement" and (not s1 or t[0] != s1[0])),
                         towns[0] if towns else None)
        if mill_town:
            mid = "loc_t26_mill"
            mroom = mint_struct(mid, "Smoke Watermill", mill_town[0],
                                {"charter_subcategory": "Watermill",
                                 "parent_settlement_id": mill_town[0]}, "Grinding Floor")
            miller = soul("ch_t26_miller", "Aldwin Miller", ["Resident", "Miller"])
            conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = $v, c.outlook_rolled = 1",
                         {"c": miller, "v": ["Honest", "Just", "Content"]})
            place(miller, mid)
            est = econ.load(conn)
            econ.ensure_seeded(conn, est)
            crec = econ.county(est, own)
            crec["stock"]["flour_sack"] = 5.0
            econ.reprice_county(est, own)
            econ.save(conn, est)
            ST["mill"] = {"sid": mid, "room": mroom, "town": mill_town[1], "miller": miller}
        # --- S3: the Scribe of the county
        sc = rows("MATCH (n:LocationNode) WHERE n.type = 'Structure' AND n.blob CONTAINS "
                  "'\"charter_subcategory\": \"Scribe\"' RETURN n.id, n.name ORDER BY n.id")
        for sid, nm in sc:
            up = rows("MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(t:LocationNode)-[:CONTAINS]->"
                      "(s:LocationNode {id: $s}) RETURN t.id", {"c": own, "s": sid})
            if up:
                title = OCCUPATIONS.get("Scribe", ("Scribe", 1))[0]
                m = soul("ch_t26_scribe", "Osric Scribe", ["Resident", title], gold=900)
                rm = first_room(sid, prefer=("Workshop",))
                place(m, rm)
                ST["scribe"] = {"sid": sid, "name": nm, "room": rm, "master": m, "town": up[0][0]}
                break
        # --- S5: a barracks of the county with a sergeant
        bk = rows("MATCH (n:LocationNode) WHERE n.type = 'Structure' AND n.blob CONTAINS "
                  "'\"charter_subcategory\": \"Barracks\"' RETURN n.id, n.name ORDER BY n.id")
        for sid, nm in bk:
            up = rows("MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(t:LocationNode)-[:CONTAINS]->"
                      "(s:LocationNode {id: $s}) WHERE t.type = 'Settlement' RETURN t.id", {"c": own, "s": sid})
            if up:
                sg = soul("ch_t26_sergeant", "Godric Sergeant", ["Resident", "Watch Sergeant"])
                rm = first_room(sid)
                place(sg, rm)
                ST["barracks"] = {"sid": sid, "name": nm, "room": rm, "sergeant": sg}
                break
        # --- S4: a Docks of his own county (customs) with its officer and logged landings
        if towns:
            ctown = next((t for t in towns if t[2] == "Settlement"), towns[0])
            did = "loc_t26_customs_docks"
            droom = mint_struct(did, "Wharf & Docks", ctown[0],
                                {"charter_category": "Function", "charter_subcategory": "Docks",
                                 "parent_settlement_id": ctown[0]}, "Quay")
            off = soul("ch_t26_cust_dock", "Dunstan Dock", ["Resident", "Dockmaster"], gold=50)
            place(off, droom)
            masters = {}
            for tag, nm in (("clean", "Wulfgar Fairwind"), ("smug", "Ragnar Nighttide")):
                masters[tag] = soul(f"ch_t26_ship_{tag}", nm, ["Resident", "Shipmaster"], gold=500)
            est = econ.load(conn)
            if not int(est.get("seeded_day") or 0) or not est.get("counties"):
                econ.ensure_seeded(conn, est)
            est["cog_log"] = []
            est["deed_marks"] = {}
            purse.transfer(conn, None, (purse.FOLK, own), 50000, "smoke_folk_seed", econ_st=est)
            econ.save(conn, est)
            today_ord = int(econ.world_date(conn)[0])
            other_county = next((r[0] for r in rows(
                "MATCH (c:LocationNode) WHERE c.type = 'County' AND c.id <> $o RETURN c.id ORDER BY c.id",
                {"o": own})), own)
            landed = []
            for tag, good, units, forced, back in (("clean", "salt_sack", 20.0, False, 3),
                                                    ("smug", "wine_cask", 12.0, True, 2)):
                try:
                    cogs.on_arrival(conn, {
                        "trip_id": f"smoke_{tag}", "cog_id": f"cog_smoke_{tag}", "kind": cogs.KIND,
                        "char_id": masters[tag], "to": ctown[0], "force_evade_customs": forced,
                        "cargo": {"cog_id": f"cog_smoke_{tag}", "cog_type": "merchant",
                                  "dest_port": ctown[0], "dest_county": own,
                                  "origin_county": other_county, "good": good, "units": units},
                    }, day_ord=today_ord - back)
                    landed.append(tag)
                except Exception as exc:
                    print(f"[stage] cogs.on_arrival {tag}: {exc!r}")
            ST["customs"] = {"sid": did, "room": droom, "town": ctown[1], "officer": off,
                             "landed": landed}
        # --- S6 / S7: two active ports on one sea, the departure OUTSIDE his realm if any
        ports = sl.ports(conn)
        by_comp = {}
        for sid, info in sorted(ports.items()):
            by_comp.setdefault(info["component"], []).append(sid)
        best = None
        for compn in sorted(by_comp, key=lambda c: (-len(by_comp[c]), str(c))):
            mem = by_comp[compn]
            for a in mem[:25]:
                if ports[a]["county"] in mine:
                    continue
                for b in mem[:25]:
                    if a == b:
                        continue
                    itin = sl.itinerary(conn, a, b)
                    if itin and (best is None or len(itin["legs"]) > best[2]):
                        best = (a, b, len(itin["legs"]))
            if best:
                break
        if best and comp:
            src, dst, days = best
            nm = {r[0]: r[1] for r in rows("MATCH (l:LocationNode) WHERE l.id IN $i RETURN l.id, l.name",
                                           {"i": [src, dst]})}
            dsid = "loc_t26_ship_docks"
            qroom = mint_struct(dsid, "Wharf & Docks", src,
                                {"charter_category": "Function", "charter_subcategory": "Docks",
                                 "parent_settlement_id": src}, "Quay")
            dm = soul("ch_t26_dockmaster", "Aelfric Dockmaster", ["Resident", "Dockmaster"], gold=50)
            place(dm, dsid)
            place(comp[0], qroom)
            conn.execute("MATCH (g:GameState) SET g.last_trip = $t", {"t": json.dumps(
                {"trip_id": "t0", "from": "x", "to": src, "mode": "horse", "by_sea": False,
                 "companions": [comp[0]], "knights": [], "guards": []})})
            ST["ship"] = {"src": src, "dst": dst, "days": days, "src_name": nm.get(src),
                          "dst_name": nm.get(dst), "docks": dsid, "room": qroom, "master": dm,
                          "src_in_realm": ports[src]["county"] in mine}
    finally:
        fp.close_world(db, conn)


stage()
P_STAGE = {k: (v if k not in ("mine",) else sorted(v)) for k, v in ST.items() if k != "cast"}
print("[stage] " + json.dumps(P_STAGE, default=str)[:3000], flush=True)

PROMPT_DIR = os.path.join(WORLD, "prompt_logs")
os.makedirs(PROMPT_DIR, exist_ok=True)
server = sh.ScenarioServer(BACKEND, WORLD, port=PORT, probe=True, no_llm=False,
                           extra_env={"SOVEREIGN_PROMPT_LOG_DIR": PROMPT_DIR})
BASE = server.base_url


def req(path, payload=None, timeout=60):
    """-> (status, parsed json or text). A 4xx/5xx is an answer to log, not a crash."""
    r = urllib.request.Request(
        BASE + path,
        data=(json.dumps(payload).encode() if payload is not None else None),
        headers={"Content-Type": "application/json"},
        method=("POST" if payload is not None else "GET"))
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            raw = resp.read().decode()
            return resp.status, (json.loads(raw) if raw.strip() else {})
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, raw[:500]


def http(path, payload=None, timeout=60):
    code, body = req(path, payload, timeout)
    if code >= 400:
        raise RuntimeError(f"{path} -> HTTP {code}: {str(body)[:300]}")
    return body


def clock():
    rm = http("/api/room", timeout=120)
    months = {m: i for i, m in enumerate(
        ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
    m = re.match(r"\s*(\d+)\s+([A-Za-z]+)\.?,?\s+(\d+)", str(rm.get("current_date")))
    t = re.match(r"\s*(\d+):(\d+)\s*([AP]M)", str(rm.get("current_time")), re.I)
    hh = int(t.group(1)) % 12 + (12 if t.group(3).upper() == "PM" else 0)
    return int(m.group(1)), months[m.group(2)[:3].lower()], int(m.group(3)), hh * 60 + int(t.group(2))


def to_midday():
    for _ in range(60):
        _d, _m, _y, mins = clock()
        if 10 * 60 <= mins < 15 * 60:
            break
        http("/api/tick", {"minutes": 60 if mins < 10 * 60 else 30, "skip_idle": True,
                           "part_of_long": mins >= 15 * 60}, timeout=900)


def teleport(node):
    http("/api/room", timeout=180)
    r = http(f"/api/dev/teleport/{node}", timeout=120)
    P(f"  [teleport {node}] {r}")
    return r


def bring(cid):
    r = http(f"/api/dev/bring/{cid}", timeout=120)
    return r


def where(cid):
    return http(f"/api/dev/where/{cid}", timeout=60)


def last_prompt(cid, since):
    best = None
    for p in glob.glob(os.path.join(PROMPT_DIR, "prompt_ring", "*.txt")):
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                txt = f.read()
        except Exception:
            continue
        if f"cid={cid} " in txt.split("\n", 1)[0] and os.path.getmtime(p) >= since - 2:
            if best is None or os.path.getmtime(p) > best[0]:
                best = (os.path.getmtime(p), txt)
    return best[1] if best else ""


def say(msg, to, timeout=280):
    t0 = time.time()
    body = {"message": msg, "to_npc": to}
    r = http("/api/chat", body, timeout=timeout)
    STATS["secs"].append(round(time.time() - t0, 1))
    STATS["turns"] += 1
    t = (r.get("turn") or {}) if isinstance(r, dict) else {}
    sp = (t.get("speech") or "").strip()
    prompt = last_prompt(to, t0)
    P(f"\n  YOU: {msg}")
    P(f"  {t.get('winner_name', '?')}: {sp}")
    return r, t, sp, prompt


def end_scene():
    try:
        http("/api/parley/leave", {}, timeout=120)
    except Exception as e:
        P(f"  [parley/leave] {e}")


def excerpt(prompt, marker, span=700):
    i = prompt.find(marker)
    return prompt[max(0, i - 80): i + span] if i >= 0 else "(marker ABSENT)"


# ---------------------------------------------------------------------------
# S1
# ---------------------------------------------------------------------------
LINE = "What every soul of this town grows up knowing about it:"


def run_s1():
    s1 = ST.get("s1")
    if not s1:
        return verdict("S1", "SKIP", "no town of his county has a soul homed in it with a character")
    ch = s1["char"] or {}
    P(f"town {s1['name']} ({s1['sid']}); townsman {s1['cname']} ({s1['cid']}) thin={s1['thin']} roles={s1['roles']}")
    P("town_character.of: " + json.dumps(ch, default=str)[:1500])
    P("town_character.facts: " + json.dumps(s1["facts"]))
    to_midday()
    teleport(s1["sid"])
    bring(s1["cid"])
    P(f"  [where] townsman {where(s1['cid']).get('room')} lord {where(ST['pid']).get('room')}")
    code, hail = req("/api/hail", {"npc_id": s1["cid"]}, 300)
    P(f"  [hail] {code} {str(hail)[:300]}")
    terms = []
    for k in ("trade", "famous_good", "patron", "rival"):
        v = ch.get(k)
        if isinstance(v, dict) and v.get("name"):
            terms.append((k, str(v["name"])))
    P(f"  dealt terms: {terms}")
    msgs = ["Tell me about this town of yours - what is it known for?",
            "Who watches over this place, and how do you stand with the towns around it?",
            "Is there some old quarrel the folk here still carry?"]
    prompts, replies = [], []
    for m in msgs:
        r, t, sp, prompt = say(m, s1["cid"])
        prompts.append(prompt)
        replies.append(sp)
    pr = next((p for p in prompts if LINE in p), "")
    P("  --- prompt excerpt (first turn):\n" + excerpt(prompts[0], LINE))
    has_line = bool(pr)
    line_txt = ""
    if has_line:
        i = pr.find(LINE)
        line_txt = pr[i: pr.find("\n", i)]
    facts_ok = has_line and all(f[:40] in line_txt for f in s1["facts"][:3])
    hits = []
    for rep in replies:
        low = rep.lower()
        got = []
        for k, v in terms:
            words = [w for w in re.findall(r"[a-z']+", v.lower()) if len(w) > 4] or [v.lower()]
            if v.lower() in low or any(w in low for w in words):
                got.append(k)
        hits.append(got)
    P(f"  line present: {has_line}; carries the dealt facts: {facts_ok}; reply hits by term: {hits}")
    end_scene()
    # control
    ctrl_ok = None
    sv = ST.get("servant")
    if sv:
        P(f"\n  CONTROL: castle servant {sv[1]} ({sv[0]}) standing in {s1['name']}")
        bring(sv[0])
        code, h2 = req("/api/hail", {"npc_id": sv[0]}, 300)
        P(f"  [hail] {code} {str(h2)[:200]}")
        r, t, sp, prompt = say("What do you make of this town?", sv[0])
        ctrl_ok = bool(prompt) and LINE not in prompt
        P(f"  control prompt read: {bool(prompt)}; line absent: {LINE not in prompt}")
        end_scene()
    else:
        P("  CONTROL: no castle servant without a town character found")
    spoke = any(hits)
    if not has_line:
        verdict("S1", "FAIL", "the townsman's prompt lacks the town-character line")
    elif not facts_ok:
        verdict("S1", "FAIL", "the line is present but does not carry the town's facts")
    elif not spoke:
        verdict("S1", "FAIL", "line present with real facts, but none of 3 replies drew on a dealt fact")
    elif ctrl_ok is False:
        verdict("S1", "FAIL", "the castle servant's prompt carries the town line (control broken)")
    else:
        verdict("S1", "PASS", f"line present with the town's facts, replies hit {hits}, "
                              f"control {'clean' if ctrl_ok else 'not run'}")


# ---------------------------------------------------------------------------
# S7
# ---------------------------------------------------------------------------
def run_s7():
    sh_ = ST.get("ship")
    if not sh_:
        return verdict("S7", "SKIP", "no foreign port staged")
    src = sh_["src"]
    P(f"foreign town {sh_['src_name']} ({src}); in realm per staging: {sh_['src_in_realm']}")
    teleport(sh_["room"])
    code, pay = req(f"/api/world/settlement/{src}", None, 400)
    if code != 200:
        return verdict("S7", "FAIL", f"settlement payload HTTP {code}: {str(pay)[:200]}")
    known = pay.get("known")
    lay = pay.get("layout") or {}
    nb = len(lay.get("buildings") or []) if isinstance(lay, dict) else 0
    P(f"  payload known={known}; buildings={nb}")
    if nb < 2:
        return verdict("S7", "SKIP", "layout has fewer than 2 lots")
    c1, l1 = req(f"/api/world/settlement/{src}/learn", {"lots": [0, 1], "how": "sign"}, 60)
    P(f"  [learn while present] {c1} {l1}")
    c2, pay2 = req(f"/api/world/settlement/{src}", None, 120)
    k2 = (pay2 or {}).get("known") if isinstance(pay2, dict) else None
    P(f"  payload after learn known={k2}")
    own_town = next((t for t in ST["towns"] if t[2] == "Settlement"), ST["towns"][0])[0]
    c3, l3 = req(f"/api/world/settlement/{own_town}/learn", {"lots": [0, 1], "how": "sign"}, 60)
    P(f"  [learn while NOT present (own town {own_town})] {c3} {l3}")
    c4, pay4 = req(f"/api/world/settlement/{own_town}", None, 400)
    k4 = (pay4 or {}).get("known") if isinstance(pay4, dict) else None
    P(f"  own town payload known={k4}")
    ok = (isinstance(known, dict) and known.get("all") is False and not known.get("lots")
          and isinstance(l1, dict) and l1.get("ok") and sorted((l1.get("known") or {}).get("lots") or []) == [0, 1]
          and isinstance(k2, dict) and sorted(k2.get("lots") or []) == [0, 1]
          and isinstance(l3, dict) and l3.get("ok") is False and l3.get("not_here")
          and isinstance(k4, dict) and k4.get("all") is True)
    why = (f"outside: all={known and known.get('all')} lots={known and known.get('lots')}; learn present ok="
           f"{isinstance(l1, dict) and l1.get('ok')}; learn absent refused={isinstance(l3, dict) and l3.get('not_here')}; "
           f"own all={k4 and k4.get('all')}")
    verdict("S7", "PASS" if ok else "FAIL", why)


# ---------------------------------------------------------------------------
# S2
# ---------------------------------------------------------------------------
def run_s2():
    m = ST.get("mill")
    if not m:
        return verdict("S2", "SKIP", "no mill could be staged")
    to_midday()
    teleport(m["room"])
    http(f"/api/dev/bring/{m['miller']}")        # miller to the lord's room (the mill's floor)
    c, st = req("/api/mill/state", None, 60)
    P(f"  [mill/state] {c} {json.dumps(st)[:600]}")
    miller_name_ok = isinstance(st, dict) and isinstance(((st.get("miller") or {}).get("name")), str) \
        and bool((st.get("miller") or {}).get("name"))
    c, sh_ = req(f"/api/trade/shop/{m['sid']}", None, 60)
    flour = None
    if isinstance(sh_, dict):
        for g in sh_.get("goods") or []:
            if "flour" in json.dumps(g).lower():
                flour = g.get("key") or g.get("good_key") or g.get("id")
                break
    P(f"  [shop] {c} flour key={flour} stock keys={[g.get('key') or g.get('good_key') for g in (sh_.get('goods') or [])][:6] if isinstance(sh_, dict) else sh_}")
    c, buy = req("/api/trade/buy", {"structure_id": m["sid"], "good_key": flour or "flour_peck"}, 60)
    P(f"  [buy flour] {c} {json.dumps(buy)[:300]}")
    c, me1 = req("/api/mill/measure", {"structure_id": m["sid"]}, 60)
    P(f"  [measure 1] {c} {json.dumps(me1)[:500]}")
    c, me2 = req("/api/mill/measure", {"structure_id": m["sid"]}, 60)
    P(f"  [measure 2 same day] {c} {json.dumps(me2)[:500]}")
    c, st2 = req("/api/mill/state", None, 60)
    P(f"  [mill/state after] {c} {json.dumps(st2)[:400]}")
    ok = (isinstance(st, dict) and st.get("ok") and st.get("here") and st.get("can_watch") and miller_name_ok
          and isinstance(buy, dict) and buy.get("ok")
          and isinstance(me1, dict) and me1.get("ok")
          and isinstance(me2, dict) and me2.get("ok") is False and bool(me2.get("reason")))
    verdict("S2", "PASS" if ok else "FAIL",
            f"state ok={st.get('ok') if isinstance(st, dict) else st}, miller name string={miller_name_ok}, "
            f"buy ok={buy.get('ok') if isinstance(buy, dict) else buy}, measure1 ok={me1.get('ok') if isinstance(me1, dict) else me1}, "
            f"measure2 refused='{(me2.get('reason') if isinstance(me2, dict) else me2)}'")


# ---------------------------------------------------------------------------
# S3
# ---------------------------------------------------------------------------
def advance_days(n):
    for _ in range(n):
        http("/api/tick", {"minutes": 1440, "skip_idle": True, "part_of_long": True}, timeout=1500)


def run_s3():
    sc = ST.get("scribe")
    if not sc:
        return verdict("S3", "SKIP", "no Scribe in his county")
    to_midday()
    teleport(sc["room"])
    http(f"/api/dev/bring/{sc['master']}")
    c, shop = req(f"/api/trade/shop/{sc['sid']}", None, 60)
    com = shop.get("commission") if isinstance(shop, dict) else None
    P(f"  [shop] {c} commission.book={com and com.get('book')} maker={com and com.get('maker')} "
      f"kinds={[(k['g'], k.get('price'), k.get('days')) for k in (com or {}).get('kinds', [])]}")
    if not com or not com.get("book"):
        return verdict("S3", "FAIL", f"commission menu lacks the book flag: {str(shop)[:200]}")
    kinds = sorted(com["kinds"], key=lambda k: (k.get("price") or 0, k["g"]))
    k0 = kinds[0]
    c, od = req("/api/trade/commission", {"structure_id": sc["sid"], "spec": {"g": k0["g"]}}, 60)
    P(f"  [order {k0['g']}] {c} {json.dumps(od)[:400]}")
    if not (isinstance(od, dict) and od.get("ok")):
        return verdict("S3", "FAIL", f"order refused: {od}")
    c, early = req("/api/trade/collect", {"structure_id": sc["sid"], "order_id": od["order_id"]}, 60)
    P(f"  [collect too early] {c} {json.dumps(early)[:300]}")
    advance_days(int(k0.get("days") or 3) + 1)
    to_midday()
    teleport(sc["room"])
    http(f"/api/dev/bring/{sc['master']}")
    c, col = req("/api/trade/collect", {"structure_id": sc["sid"], "order_id": od["order_id"]}, 60)
    P(f"  [collect] {c} {json.dumps(col)[:400]}")
    if not (isinstance(col, dict) and col.get("ok")):
        return verdict("S3", "FAIL", f"collect failed: {col}")
    c, inv = req(f"/api/inventory/{ST['pid']}", None, 60)
    held = col["item_id"] in json.dumps(inv)
    P(f"  [inventory] {c} item in goods: {held}")
    c, sell = req("/api/trade/sell", {"structure_id": sc["sid"], "item_id": col["item_id"]}, 60)
    P(f"  [sell back] {c} {json.dumps(sell)[:300]}")
    ok = held and isinstance(sell, dict) and sell.get("ok") and isinstance(early, dict) and early.get("ok") is False
    verdict("S3", "PASS" if ok else "FAIL",
            f"book flag true, ordered {k0['g']}, early collect refused, collected, in goods={held}, "
            f"sold back ok={sell.get('ok') if isinstance(sell, dict) else sell}")


# ---------------------------------------------------------------------------
# S4
# ---------------------------------------------------------------------------
def run_s4():
    cu = ST.get("customs")
    if not cu:
        return verdict("S4", "SKIP", "no customs building staged")
    if not cu["landed"]:
        return verdict("S4", "SKIP", "cogs.on_arrival could not log a landing on the copy")
    # the staged clock days have passed; make sure the lord is in daylight
    to_midday()
    teleport(cu["room"])
    http(f"/api/dev/bring/{cu['officer']}")
    c, led = req(f"/api/customs/ledger?structure_id={cu['sid']}", None, 60)
    P(f"  [ledger] {c} ok={led.get('ok') if isinstance(led, dict) else led} officer={led.get('officer') if isinstance(led, dict) else ''}")
    entries = (led.get("entries") if isinstance(led, dict) else None) or []
    for e in entries:
        P(f"    landing {e.get('landing_id')} master={e.get('master_name')} cargo={e.get('cargo')} "
          f"customs={e.get('customs_s')} evaded={e.get('evaded')} searchable={e.get('searchable')}")
    if not entries:
        return verdict("S4", "FAIL", f"ledger lists no landings: {str(led)[:300]}")
    tgt = next((e for e in entries if e.get("searchable")), entries[0])
    c, sr = req("/api/customs/search", {"structure_id": cu["sid"], "landing_id": tgt["landing_id"]}, 60)
    P(f"  [search {tgt['landing_id']}] {c} {json.dumps(sr)[:500]}")
    # at night: move the clock to 23:00 and try again on another landing
    d, mo, y, mins = clock()
    http("/api/tick", {"minutes": (23 * 60 - mins) % 1440 or 60, "skip_idle": True}, timeout=900)
    d, mo, y, mins = clock()
    P(f"  [clock] minute {mins}")
    teleport(cu["room"])
    other = next((e for e in entries if e["landing_id"] != tgt["landing_id"]), tgt)
    c, night = req("/api/customs/search", {"structure_id": cu["sid"], "landing_id": other["landing_id"]}, 60)
    P(f"  [search at night] {c} {json.dumps(night)[:400]}")
    ok = (isinstance(led, dict) and led.get("ok") and isinstance(sr, dict) and sr.get("ok")
          and isinstance(night, dict) and night.get("ok") is False)
    verdict("S4", "PASS" if ok else "FAIL",
            f"{len(entries)} landings listed, search ok={sr.get('ok') if isinstance(sr, dict) else sr} "
            f"outcome={sr.get('outcome') if isinstance(sr, dict) else ''}, night refused="
            f"{isinstance(night, dict) and night.get('ok') is False} ({night.get('code') if isinstance(night, dict) else night})")


# ---------------------------------------------------------------------------
# S5
# ---------------------------------------------------------------------------
def run_s5():
    b = ST.get("barracks")
    if not b:
        return verdict("S5", "SKIP", "no barracks in his county")
    to_midday()
    teleport(b["room"])
    http(f"/api/dev/bring/{b['sergeant']}")
    c, ms = req(f"/api/muster/state?structure_id={b['sid']}", None, 60)
    P(f"  [muster/state] {c} ok={ms.get('ok') if isinstance(ms, dict) else ms} open={ms.get('open') if isinstance(ms, dict) else ''} "
      f"reason={ms.get('reason') if isinstance(ms, dict) else ''} title={ms.get('title_id') if isinstance(ms, dict) else ''} "
      f"slots_free={ms.get('slots_free') if isinstance(ms, dict) else ''} treasury={ms.get('treasury') if isinstance(ms, dict) else ''}")
    if not (isinstance(ms, dict) and ms.get("ok")):
        return verdict("S5", "FAIL", f"muster state not open: {str(ms)[:300]}")
    opts = ms.get("hire_options") or []
    for o in opts:
        P(f"    option {json.dumps(o)[:300]}")
    if not opts:
        return verdict("S5", "FAIL", "no hire options (not even blocked ones with reasons)")
    c, rec = req("/api/muster/recruit", {"structure_id": b["sid"], "kind": "spears"}, 60)
    P(f"  [recruit spears] {c} {json.dumps(rec)[:500]}")
    if not (isinstance(rec, dict) and rec.get("ok")):
        reasons = [(o.get("kind") or o.get("id"), o.get("reason") or o.get("blocked")) for o in opts]
        return verdict("S5", "SKIP", f"raising blocked in this world: {rec.get('reason') if isinstance(rec, dict) else rec}; "
                                     f"options' reasons {reasons}")
    comp = rec.get("company") or {}
    cid_ = str(comp.get("id") or comp.get("company_id") or "") if isinstance(comp, dict) else str(comp)
    c, bk = req("/api/military/book", None, 60)
    txt = json.dumps(bk)
    seen = bool(cid_) and cid_ in txt
    P(f"  [military/book] {c} company id {cid_} present={seen}; title raised under {rec.get('title_id')}")
    verdict("S5", "PASS" if seen else "FAIL",
            f"recruit ok, company {cid_} under title {rec.get('title_id')}, in the book={seen}")


# ---------------------------------------------------------------------------
# S6
# ---------------------------------------------------------------------------
FURN = re.compile(r"\b(table|chair|bench|hearth|fireplace|bed|candle|rug|shelf|stool|chest)\b", re.I)
HORSE = re.compile(r"\b(horse|horses|saddle|stable|stables|mount|rode|riding|ride|hoof|hooves|reins)\b", re.I)
WALKOFF = re.compile(r"\b(let us walk|let's walk|walk (?:over|off|to)|stroll|go (?:down|up) to|step outside|into the (?:hall|town|street))\b", re.I)


def run_s6():
    sp_ = ST.get("ship")
    if not sp_ or not ST.get("comp"):
        return verdict("S6", "SKIP", "no port pair / companion could be staged")
    comp_id, comp_name = ST["comp"]
    P(f"ports {sp_['src_name']} -> {sp_['dst_name']} ({sp_['days']} sailing days); companion {comp_name} ({comp_id})")
    to_midday()
    teleport(sp_["room"])
    bring(comp_id)
    bring(sp_["master"])
    c, opt = req("/api/passage/options", None, 60)
    P(f"  [passage/options] {c} ok={opt.get('ok') if isinstance(opt, dict) else opt} reason={opt.get('reason') if isinstance(opt, dict) else ''} "
      f"party={opt.get('party') if isinstance(opt, dict) else ''} dests={[(d['name'], d['days'], d['fare']) for d in (opt.get('destinations') or [])][:5] if isinstance(opt, dict) else ''}")
    if not (isinstance(opt, dict) and opt.get("ok")):
        return verdict("S6", "FAIL", f"passage options refused: {str(opt)[:300]}")
    dst = sp_["dst"] if any(d["id"] == sp_["dst"] for d in opt["destinations"]) else opt["destinations"][0]["id"]
    in_party = comp_id in (opt["party"].get("companions") or [])
    P(f"  companion in party: {in_party}; destination {dst}")
    c, emb = req("/api/passage/embark", {"dest_id": dst}, 120)
    P(f"  [embark] {c} {json.dumps(emb)[:500]}")
    if c != 200:
        return verdict("S6", "FAIL", f"embark refused: {str(emb)[:300]}")
    talk = {"done": False, "prompts": [], "replies": []}

    def deck_talk(how):
        P(f"\n  === TALK ON DECK ({how}) ===")
        if how == "riding":
            col = http("/api/travel/column", {"on": True}, timeout=120)
            P(f"  [column] {json.dumps(col)[:300]}")
        w = where(ST["pid"])
        P(f"  [where] lord -> {w.get('room')} ({w.get('room_type')}) comp -> {where(comp_id).get('room')}")
        for m in ("What do you make of this crossing?", "How long until we make landfall?"):
            try:
                r, t, sp, prompt = say(m, comp_id)
            except Exception as exc:
                P(f"  [say] {exc}")
                break
            talk["prompts"].append(prompt)
            talk["replies"].append(sp)
            ride = r.get("journey_ride") if isinstance(r, dict) else None
            P(f"  [journey_ride] {json.dumps(ride)[:400]}")
            if (ride or {}).get("arrived"):
                break
        talk["done"] = True
        end_scene()

    arrived, interrupts = False, []
    if sp_["days"] < 2:
        # a one-day crossing never halts: talk on deck while under sail
        http("/api/tick", {"minutes": 30, "demo_journey": False, "skip_idle": True, "part_of_long": False}, timeout=600)
        deck_talk("riding")
    for _ in range(400):
        st = (http("/api/travel/status", timeout=60) or {}).get("journey")
        if not st:
            arrived = True
            break
        state = st.get("state")
        if state == "at_stop":
            try:
                stop = http("/api/travel/stop", timeout=60)
                P(f"  [stop] room={stop.get('room_id')} building={stop.get('building_id')} present={str(stop.get('present'))[:120]}")
            except Exception as exc:
                P(f"  [stop] {exc}")
            if not talk["done"]:
                deck_talk("night")
            http("/api/travel/continue", {"inn_supper": False}, timeout=900)
            continue
        step = 120
        try:
            t = http("/api/tick", {"minutes": step, "demo_journey": False, "skip_idle": True,
                                   "part_of_long": False}, timeout=900)
        except Exception as exc:
            P(f"  [tick] {exc}")
            break
        ji = t.get("journey_interrupt")
        if isinstance(ji, dict):
            interrupts.append(ji.get("kind"))
            k = ji.get("kind")
            if k == "arrival":
                arrived = True
                P(f"  [arrival] {json.dumps(ji)[:400]}")
                break
            if k == "stop":
                continue
            if k == "event":
                ev = ji.get("event") or {}
                ch = [x for x in (ev.get("choices") or []) if x.get("available", True)]
                http("/api/travel/event/resolve", {"choice": str((ch[0] if ch else {}).get("id") or "push_on")})
    w = where(ST["pid"])
    P(f"  [after voyage] arrived={arrived} interrupts={interrupts} lord -> {w.get('room')} anchor={w.get('anchor')}")
    ST["s6_dst"] = dst
    # the talk's checks
    if not talk["done"]:
        return verdict("S6", "FAIL", "no deck talk could be held (voyage ended / never riding) " + f"interrupts={interrupts}")
    pr = next((p for p in talk["prompts"] if p), "")
    at_sea = bool(pr) and "AT SEA" in pr
    # the generic mechanics text NAMES the block in passing; the BLOCK itself opens a line with it
    no_feet = bool(pr) and not re.search(r"^WHERE YOUR FEET CAN TAKE YOU\s+[-—]", pr, re.M)
    bad = []
    for rep in talk["replies"]:
        for nm, rx in (("furniture", FURN), ("horse", HORSE), ("walking off", WALKOFF)):
            mm = rx.search(rep)
            if mm:
                bad.append((nm, mm.group(0), rep[:120]))
    P(f"  prompt has AT SEA: {at_sea}; FEET block absent: {no_feet}; flagged words in replies: {bad}")
    P("  --- prompt excerpt around AT SEA:\n" + excerpt(pr, "AT SEA", 500))
    at_dst = (w.get("anchor") == dst or w.get("room") == dst or dst in json.dumps(w))
    P(f"  lord at destination port: {at_dst}")
    problems = []
    if not pr:
        problems.append("prompt not captured")
    if not at_sea:
        problems.append("prompt lacks AT SEA")
    if not no_feet:
        problems.append("WHERE YOUR FEET block present")
    if bad:
        problems.append(f"replies mention {[b[:2] for b in bad]}")
    if not arrived:
        problems.append("voyage did not reach arrival")
    elif not at_dst:
        problems.append("lord not at the destination port")
    ST["s6_problems"] = problems
    verdict("S6", "FAIL" if problems else "PASS",
            "; ".join(problems) if problems else "deck prompt AT SEA, no destinations offered, replies clean, arrived at the port")


def run_s8():
    verdict("S8", "SKIP", "needs finance/liberty fixtures not reachable in a few lines over HTTP; "
                          "debt_liberty_probe covers it")


# ---------------------------------------------------------------------------
# post-mortem: last_trip once the server is stopped
# ---------------------------------------------------------------------------
def post_mortem():
    if "S6" not in WANT or "s6_dst" not in ST:
        return
    db, conn = fp.open_world(os.path.join(WORLD, "world.kuzu"))
    try:
        r = fp.rows(conn, "MATCH (g:GameState) RETURN g.last_trip")
        lt = _blob(r[0][0]) if r else {}
        P(f"[post-mortem] last_trip = {json.dumps(lt)[:400]}")
        ok = lt.get("mode") == "ship"
        P(f"[post-mortem] last_trip.mode == 'ship': {ok}")
        if not ok and RESULT.get("S6", ("",))[0] == "PASS":
            RESULT["S6"] = ("FAIL", f"last_trip.mode is {lt.get('mode')!r}, not 'ship'")
        elif ok and RESULT.get("S6", ("",))[0] == "PASS":
            RESULT["S6"] = ("PASS", RESULT["S6"][1] + "; last_trip.mode == ship")
    finally:
        fp.close_world(db, conn)


RUN = {"S1": run_s1, "S7": run_s7, "S2": run_s2, "S3": run_s3, "S4": run_s4, "S5": run_s5,
       "S6": run_s6, "S8": run_s8}
try:
    server.__enter__()
    for _ in range(120):
        try:
            urllib.request.urlopen("http://127.0.0.1:8080/v1/models", timeout=3)
            break
        except Exception:
            time.sleep(3)
    http("/api/room", timeout=180)
    for tag in WANT:
        CUR["tag"] = tag
        open(os.path.join(LOGDIR, f"smoke_{tag}.txt"), "w").close()
        P(f"\n=== {tag} ===")
        try:
            RUN[tag]()
        except Exception:
            P(f"{tag} ERROR (script or harness):\n" + traceback.format_exc())
            RESULT.setdefault(tag, ("FAIL", "raised (see log)"))
            end_scene()
finally:
    CUR["tag"] = None
    lt = server.log_text()
    print("\n=== backend.log scan ===")
    print(f"  tracebacks: {lt.count('Traceback')}")
    shown = 0
    for l in lt.splitlines():
        if "Traceback" in l or "skipped" in l or "Error" in l:
            shown += 1
            if shown <= 25:
                print("  [log] " + l[:260])
    try:
        server.shutdown()
    except Exception:
        pass
    try:
        post_mortem()
    except Exception:
        traceback.print_exc()
    secs = STATS["secs"]
    print(f"\n[stats] model turns {STATS['turns']}; secs {min(secs) if secs else 0}/"
          f"{round(sum(secs) / len(secs), 1) if secs else 0}/{max(secs) if secs else 0}")
    print("\n=== RESULTS ===")
    for t in ORDER:
        if t in RESULT:
            print(f"{RESULT[t][0]} {t} - {RESULT[t][1]}")
    sys.exit(1 if any(v[0] == "FAIL" for v in RESULT.values()) else 0)
