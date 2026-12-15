"""LIVE smoke for Living Towns (towns 2) - REAL LLM, world copy.

What no offline probe can say: does the real model, in a town, answer "what is
being said?" from what a soul of the place truly holds, take (or decline) a
hungry company member's road home, speak of the lord's order at a bench, and
sit when asked out of doors? Hard checks are mechanical (the turn succeeded,
the soul was written, the prompt carried the line, a decision parsed); the
prose is PRINTED for a human to judge - the model's words are the model's.

  S1  the lord in the seat TOWN's street, a THIN townsman, the chip
      {verb: 'ask_news'} with an empty box: the soul is written, holds the
      town's common deeds as 'told' rows (or the prompt said "nothing of note"),
      and answers.
  S2  a soul who holds a deed the lord lacks, the same chip: her words printed.
  S4  an IDLE turn in town: a hungry companion of the lord's (hunger 15):
      her decision is logged and valid; whether she chose take_road_home is
      reported (her own choice, either answer is fine).
  S5  a maker with an order: a commission at a Tailor, then the plain typed
      line "Is my order ready?" - the prompt carried THE LORD'S ORDER line.
  S6  a plain talk turn outdoors: "sit on the grass with me" - the reply and
      whether a sit/kneel act came back are printed.
  S7  Michaelmas (run alone: `--only S7`): the clock set to the evening of 28
      September, ticked over midnight THROUGH THE RUNNING BACKEND; the reeve
      choosing runs in the day pass, the head's letter to the lord is written by
      the MODEL (pulses drive the drafter), the matter is listed with Confirm
      and Overrule, and Confirm over HTTP closes it. The letter body is PRINTED.
  S8  (alone: `--only S8`) a notable's WEDDING made by town_rites.daily_pass through the
      running backend's day pass: the family's letter to the lord is drafted by the MODEL
      from town_rites.letter_facts; the body is PRINTED.
  S9  (alone) Michaelmas in a place WITHOUT the liberty of free election: the head's letter
      asks the lord to NAME him (reeve_choosing lord_names); model-written, matter listed.
  S10 (alone) the chip {verb:'loan'} to a Market Warden in the talk: the prompt carries the
      loan terms line and the lender's own reply_to_offer is parsed (accept or decline).
  S11 (alone) a LIBERTY PETITION by rule (town_liberties.ask_by_rule in the day pass): the
      head's petition letter is drafted by the MODEL; the docket lists the petition.
  (S3 healing / bath / alms are not model paths: skipped.)

Usage (from a worktree there is no models/: llama-server must already be up
on :8080):
    python backend\\db\\town_live_smoke.py <backend_dir> <world_copy_dir> [port]
The world copy dir is created from SOVEREIGN_PROBE_SRC_DB (a world.kuzu path)
or the main checkout's testbed when it holds no world yet. Never port 8000.
"""
import ast
import json
import os
import re
import sys
import time
import traceback
import urllib.request

ONLY = ""
if "--only" in sys.argv:
    _i = sys.argv.index("--only")
    ONLY = sys.argv[_i + 1].upper()
    del sys.argv[_i:_i + 2]


class _Done(Exception):
    """S7 alone: skip the S1-S6 body."""


BACKEND = os.path.abspath(sys.argv[1])
WORLD = os.path.abspath(sys.argv[2])
PORT = int(sys.argv[3]) if len(sys.argv) > 3 else 8342
assert PORT != 8000, "8000 is the live game"
sys.path.insert(0, BACKEND)

from db import scenario_harness as sh  # noqa: E402

PASSED, FAILED, STATS = [], [], {"turns": 0, "secs": []}
SRC = os.environ.get("SOVEREIGN_PROBE_SRC_DB") or (
    r"C:\Users\afoot\Documents\Project Sovereign\backend\worlds"
    r"\frostholdshire-da6a2f\world.kuzu")


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


def intents():
    """INTENTS lifted out of idle_engine.py by ast (no import of the engine)."""
    src = open(os.path.join(BACKEND, "db", "idle_engine.py"), encoding="utf-8").read()
    for node in ast.parse(src).body:
        if isinstance(node, ast.Assign) and any(
                getattr(t, "id", "") == "INTENTS" for t in node.targets):
            return tuple(ast.literal_eval(node.value))
    return ()


# ---------------------------------------------------------------------------
# stage the world BEFORE boot (opening Kuzu read-write mutates it)
# ---------------------------------------------------------------------------
if not os.path.exists(os.path.join(WORLD, "world.kuzu")):
    sh.copy_world(SRC, WORLD)

from db import follow_probe as fp  # noqa: E402

STAGE = {}


def stage_night(conn, rows, pid, fort):
    """Staging for S8-S11 (a world copy, before boot; nothing here is production code)."""
    import datetime
    from db import reeve_choosing as rch
    places = rch.places(conn, pid)
    STAGE["places"] = [p[0] for p in places]
    cur = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]
    if ONLY == "S8":
        from db import reeves, town_rites as tr
        busy = {r[0] for r in rows("MATCH (a:Character)-[:MARRIED_TO]->(:Character) RETURN a.id")}
        busy |= {r[0] for r in rows("MATCH (a:Character)-[:BETROTHED_TO]->(:Character) RETURN a.id")}

        def adult(cid, lo=18, hi=50):
            r = rows("MATCH (c:Character {id: $c}) WHERE coalesce(c.is_dead, false) = false "
                     "RETURN c.dob, c.gender", {"c": cid})
            if not r or not r[0][0]:
                return None
            age = (cur - r[0][0]).days // 365
            return r[0][1] if lo <= age <= hi else None
        done = False
        for sid, nm, _t in places:
            for ncid, _what, _pl in reeves.town_notables(conn, sid, 12):
                g = adult(ncid)
                if ncid == pid or ncid in busy or not g:
                    continue
                if not tr._church(conn, sid, tr._faith_of(conn, ncid, sid)):
                    continue
                want = "Female" if g == "Male" else "Male"
                pool = [c for c in rch._souls_of(conn, sid) if c not in busy and c != pid
                        and c != ncid and adult(c) == want]
                if not pool:
                    continue
                part = sorted(pool)[0]
                wed = cur + datetime.timedelta(days=10)
                for x, y in ((ncid, part), (part, ncid)):
                    conn.execute("MATCH (x:Character {id: $x}), (y:Character {id: $y}) "
                                 "CREATE (x)-[:BETROTHED_TO {wed_day: $d}]->(y)",
                                 {"x": x, "y": y, "d": wed})
                names = [rows("MATCH (c:Character {id: $c}) RETURN c.name", {"c": c})[0][0]
                         for c in (ncid, part)]
                STAGE["rite"] = {"town": sid, "town_name": nm, "a": ncid, "b": part, "names": names}
                done = True
                break
            if done:
                break
        assert done, "S8: no notable with a church and an unwed partner could be staged"
        conn.execute("MATCH (g:GameState) SET g.current_time = $t", {"t": 23 * 60 + 40})
    elif ONLY in ("S9", "S11"):
        from db import town_liberties as tl
        for sid in STAGE["places"]:
            r = rows("MATCH (l:LocationNode {id: $i}) RETURN l.blob", {"i": sid})
            b = json.loads(r[0][0]) if r and r[0][0] else {}
            b["liberties"] = {k: {"day": 0, "by": "custom", "sum_d": 0, "farm_d": 0}
                              for k in ("market", "fair")}      # dealt, WITHOUT the election
            b.pop("liberties_refused", None)
            conn.execute("MATCH (l:LocationNode {id: $i}) SET l.blob = $b",
                         {"i": sid, "b": json.dumps(b)})
        if ONLY == "S11":
            # one place is prosperous and able; the day is chosen so the keyed die lets it ask
            town = STAGE["town"] if STAGE["town"] in STAGE["places"] else STAGE["places"][0]
            for c in rch._souls_of(conn, town):
                if c != pid:
                    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 3000", {"c": c})
            base = cur.toordinal()
            n = next(k for k in range(1, 600)
                     if tl._h01(f"libask|{town}|{base + k + 1}") < tl.ASK_P)
            conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                         {"d": cur + datetime.timedelta(days=n), "t": 23 * 60 + 40})
            STAGE["s11"] = {"town": town, "days_ahead": n}
    elif ONLY == "S10":
        w, wn = STAGE["sitter"]
        r = rows("MATCH (c:Character {id: $c}) RETURN c.roles", {"c": w})
        roles = list(r[0][0] or [])
        conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r, c.gold = 30000",
                     {"c": w, "r": roles + ["Market Warden"]})
        STAGE["warden"] = (w, wn)


def stage():
    db, conn = fp.open_world(os.path.join(WORLD, "world.kuzu"))
    try:
        from db import acquaintance, deeds, drama_engine, name_knowledge, needs
        from db import commissions
        pid, fort = fp.world_ids(conn)
        now = int(drama_engine.now_abs(conn))
        rows = lambda q, p=None: fp.rows(conn, q, p)  # noqa: E731
        STAGE["pid"], STAGE["fort"] = pid, fort
        conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 50000", {"p": pid})
        conn.execute("MATCH (g:GameState) SET g.current_time = 540")      # 09:00
        if ONLY in ("S7", "S9"):
            import datetime
            cur = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]
            y = cur.year + (1 if (cur.month, cur.day) > (9, 28) else 0)
            conn.execute("MATCH (g:GameState) SET g.current_date = $d, "
                         "g.current_time = $t",
                         {"d": datetime.date(y, 9, 28), "t": 23 * 60 + 40})
            STAGE["year"] = y
        # the seat town: first Town of the home county that keeps a Weaver (it
        # becomes the Tailor's bench) - else the first Town
        cty = rows("MATCH (c:LocationNode)-[:CONTAINS]->(f:LocationNode {id: $f}) "
                   "RETURN c.id ORDER BY c.id", {"f": fort})
        town = shop = None
        for (co,) in cty:
            for sid, blob in rows(
                    "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode) "
                    "WHERE s.type = 'Settlement' RETURN s.id, s.blob ORDER BY s.id",
                    {"c": co}):
                try:
                    b = json.loads(blob) if blob else {}
                except Exception:
                    b = {}
                if b.get("kind") != "Town":
                    continue
                town = town or sid
                for bid, bblob in rows(
                        "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode) "
                        "WHERE b.type = 'Structure' RETURN b.id, b.blob ORDER BY b.id",
                        {"s": sid}):
                    try:
                        bb = json.loads(bblob) if bblob else {}
                    except Exception:
                        bb = {}
                    if bb.get("charter_subcategory") == "Weaver":
                        town, shop = sid, bid
                        break
                if shop:
                    break
            if shop:
                break
        assert town, "no Town in the home county"
        STAGE["town"], STAGE["shop"] = town, shop
        # the cast: written, grown, bedded at the castle, unsworn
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
        assert len(cast) >= 7, f"need 7 written castle souls, got {len(cast)}"
        STAGE["comps"] = cast[:3]
        STAGE["holder"], STAGE["actor"] = cast[3], cast[4]
        STAGE["master"], STAGE["sitter"] = cast[5], cast[6]
        # S4: the companion candidates are hungry (the first of them that the
        # travel plan offers rides with him)
        for cid, _nm in STAGE["comps"]:
            needs.activate(conn, cid, now)
            needs.set_level(conn, cid, now, hunger=15, energy=70, social=70,
                            ease=70, love=70, purpose=70)
        # S2: a public, fresh deed the HOLDER saw; the lord holds nothing
        deeds.ensure_schema(conn)
        name_knowledge.ensure_schema(conn)
        h, _hn = STAGE["holder"]
        a, _an = STAGE["actor"]
        co = cty[0][0] if cty else ""
        did = deeds.record(conn, "open_granary", a, fort_id=fort, county_id=co,
                           minute=now - 1440, deed_id="tls_news", teach_doers=False)
        conn.execute("MATCH (d:Deed {id: 'tls_news'}) SET d.severity = 4")
        deeds.learn(conn, h, did, "saw", now - 5, feel=False, queue=False)
        name_knowledge.ensure_knows_name(conn, h, a, "met", now - 100)
        acquaintance.ensure_has_met(conn, h, pid)
        for tbl, sc in (("OPINION_OF", 50), ("TRUST_OF", 50)):
            conn.execute(f"MATCH (:Character {{id: $a}})-[r:{tbl}]->(:Character "
                         f"{{id: $b}}) DELETE r", {"a": h, "b": pid})
            conn.execute(f"MATCH (x:Character {{id: $a}}), (y:Character {{id: $b}}) "
                         f"CREATE (x)-[:{tbl} {{score: $s}}]->(y)",
                         {"a": h, "b": pid, "s": sc})
        STAGE["deed"] = did
        # S5: a written soul keeps the bench of the town's Weaver, made a Tailor
        if shop:
            m, _mn = STAGE["master"]
            r = rows("MATCH (n:LocationNode {id: $i}) RETURN n.blob", {"i": shop})
            b = json.loads(r[0][0]) if r and r[0][0] else {}
            b["charter_subcategory"] = "Tailor"
            conn.execute("MATCH (n:LocationNode {id: $i}) SET n.blob = $b",
                         {"i": shop, "b": json.dumps(b)})
            rr = rows("MATCH (c:Character {id: $c}) RETURN c.roles", {"c": m})
            roles = list(rr[0][0] or []) if rr else []
            conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r",
                         {"c": m, "r": roles + ["Tailor"]})
            conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->"
                         "(:LocationNode) DELETE r", {"c": m})
            conn.execute("MATCH (c:Character {id: $c}), (n:LocationNode {id: $n}) "
                         "CREATE (c)-[:LOCATED_IN]->(n)", {"c": m, "n": shop})
        STAGE["shop_rooms"] = [r[0] for r in rows(
            "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
            "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id", {"s": shop})] \
            if shop else []
        if ONLY in ("S8", "S9", "S10", "S11"):
            stage_night(conn, rows, pid, fort)
        STAGE["kinds"] = commissions.cloth_kinds()[:12]
        # thin souls of the world (placeholders), to pick a THIN townsman later
        STAGE["thin"] = {r[0] for r in rows(
            "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = true "
            "AND coalesce(c.is_dead, false) = false RETURN c.id")}
    finally:
        fp.close_world(db, conn)


stage()
print(f"[smoke] town {STAGE['town']} shop {STAGE['shop']} "
      f"comps {[n for _c, n in STAGE['comps']]} holder {STAGE['holder'][1]} "
      f"actor {STAGE['actor'][1]} master {STAGE['master'][1]} "
      f"sitter {STAGE['sitter'][1]} thin={len(STAGE['thin'])}", flush=True)

PROMPT_DIR = os.path.join(WORLD, "prompt_logs")
os.makedirs(PROMPT_DIR, exist_ok=True)
server = sh.ScenarioServer(BACKEND, WORLD, port=PORT, probe=True, no_llm=False,
                           extra_env={"SOVEREIGN_PROMPT_LOG_DIR": PROMPT_DIR})
BASE = server.base_url


def http(path, payload=None, timeout=60):
    req = urllib.request.Request(
        BASE + path,
        data=(json.dumps(payload).encode() if payload is not None else None),
        headers={"Content-Type": "application/json"},
        method=("POST" if payload is not None else "GET"))
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def logtext():
    return server.log_text()


def last_prompt():
    """The newest prompt the backend wrote (the 16-slot ring)."""
    d = os.path.join(PROMPT_DIR, "prompt_ring")
    try:
        fs = [os.path.join(d, f) for f in os.listdir(d)]
        f = max(fs, key=os.path.getmtime)
        return open(f, encoding="utf-8", errors="replace").read()
    except Exception:
        return ""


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
    deeds = r.get("deeds") or t.get("deeds") or []
    print(f"\n  YOU{(' +' + json.dumps(tokens)) if tokens else ''}: "
          f"{msg or '(empty box)'}", flush=True)
    if beat and beat != "Says":
        print(f"  [beat] {beat}", flush=True)
    print(f"  {t.get('winner_name', '?')}: {sp}", flush=True)
    for d in deeds:
        print(f"  [deed] {d.get('style')}: {d.get('text')}", flush=True)
    if t.get("move_to") or t.get("place") or t.get("pose"):
        print(f"  [turn] move_to={t.get('move_to')} place={t.get('place')} "
              f"pose={json.dumps(t.get('pose'))[:200]}", flush=True)
    return r, t, deeds, sp


def end_scene():
    """Close the talk (POST /api/parley/leave). NOT /api/end-scene: that one
    jumps the clock to the next morning (it is the sleep door)."""
    try:
        http("/api/parley/leave", {}, timeout=120)
    except Exception as e:
        print(f"  [parley/leave] {e}", flush=True)


def post_mortem_rows(cid):
    """After the server is stopped: (is_placeholder, {deed id: via}) of `cid`."""
    db, conn = fp.open_world(os.path.join(WORLD, "world.kuzu"))
    try:
        ph = fp.rows(conn, "MATCH (c:Character {id: $c}) RETURN "
                           "coalesce(c.is_placeholder, false)", {"c": cid})
        kd = {r[0]: (r[1] or "") for r in fp.rows(
            conn, "MATCH (:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed) "
                  "RETURN d.id, r.via", {"c": cid})}
        return (ph[0][0] if ph else None), kd
    finally:
        fp.close_world(db, conn)


RESULTS = {}

LETTER_IDS = set()


def _reeve_letters(ps):
    return [l for l in ps.get("letters", [])
            if (l.get("draft") or {}).get("purpose") == "reeve_choice"
            or l.get("id") in LETTER_IDS]


def run_s7(tag="S7", named=False):
    """Michaelmas through the running backend: the choosing, the model-written
    letter, the matter, Confirm."""
    pid = STAGE["pid"]
    print(f"\n=== {tag}: Michaelmas - the reeve's choosing and letter"
          + (" (no free election: the lord names)" if named else "") + " ===", flush=True)
    http("/api/room", timeout=180)
    for _ in range(3):                      # across midnight: the day pass runs
        http("/api/tick", {"minutes": 30, "skip_idle": True}, timeout=1500)
        rm = http("/api/room", timeout=120)
        print(f"  [clock] {rm.get('current_date')} {rm.get('current_time')}", flush=True)
        if "29" in str(rm.get("current_date")):
            break
    letter = None
    for i in range(60):
        ps = http("/api/dev/post_state", timeout=60)
        for l in _reeve_letters(ps):
            LETTER_IDS.add(l["id"])
        got = [l for l in _reeve_letters(ps) if (l.get("body") or "").strip()]
        print(f"  [poll {i}] reeve_choice letters {len(LETTER_IDS)}, written {len(got)}",
              flush=True)
        if got:
            letter = got[0]
            break
        http("/api/idle/pulse", {}, timeout=180)
        http("/api/tick", {"minutes": 60, "skip_idle": True}, timeout=240)
        time.sleep(3)
    check(f"{tag} a reeve_choice letter to the lord exists", bool(letter))
    if letter:
        body = (letter.get("body") or "").strip()
        print(f"  [letter] id={letter.get('id')} from={letter.get('sender_cid')} "
              f"to={letter.get('recipient_cid')} state={letter.get('state')}", flush=True)
        print("  [letter body, verbatim]\n" + body + "\n  [end body]", flush=True)
        check(f"{tag} addressed to the lord", letter.get("recipient_cid") == pid)
        check(f"{tag} body non-empty and written by the model",
              bool(body) and "No model is running" not in body)
        check(f"{tag} the letter is not from the lord", letter.get("sender_cid") != pid)
    # the matter is HELD on the letter until the post has carried it to him
    # (or a head stands before him): ride the post rounds on
    mine = []
    for j in range(16):
        mv = http("/api/matters", timeout=60)
        mine = [m for m in mv.get("matters", []) if "reeve_choice" in str(m.get("id"))]
        ps = http("/api/dev/post_state", timeout=60)
        st = [(l.get("state"), l.get("from_place", "")[-6:], l.get("to_place", "")[-6:])
              for l in ps.get("letters", []) if l.get("id") in LETTER_IDS]
        print(f"  [matters {j}] reeve_choice cards listed: {[m.get('id') for m in mine]}"
              f"; letter states {st}", flush=True)
        if mine or all(x[0] == "delivered_room" for x in st):
            break
        http("/api/idle/pulse", {}, timeout=180)
        http("/api/tick", {"minutes": 360, "skip_idle": True}, timeout=1500)
    if not mine and letter:
        # the letters lie in the lord's chamber (delivered_room): he walks in and
        # opens them, which ends the hold (post_api.read_letter -> release_letter)
        ps = http("/api/dev/post_state", timeout=60)
        for l in ps.get("letters", []):
            if l.get("id") not in LETTER_IDS:
                continue
            if l.get("drop_room"):
                http(f"/api/dev/teleport/{l['drop_room']}", timeout=120)
            try:
                rl = http(f"/api/letter/{l['id']}", timeout=60)
                print(f"  [read letter {l['id']}] ok", flush=True)
            except Exception as e:
                print(f"  [read letter {l['id']}] {e}", flush=True)
        mv = http("/api/matters", timeout=60)
        mine = [m for m in mv.get("matters", []) if "reeve_choice" in str(m.get("id"))]
        print(f"  [matters after reading] {[m.get('id') for m in mine]}", flush=True)
    check(f"{tag} the matter is listed for the lord", bool(mine))
    if mine:
        m = mine[0]
        print(f"  [card] {json.dumps(m)[:1200]}", flush=True)
        verbs = json.dumps(m)
        if named:
            check(f"{tag} the card is the lord-names card (no charter to choose)",
                  "holds no charter" in verbs or "asks you to name" in verbs
                  or "needs a" in verbs, verbs[:300])
        check(f"{tag} the card offers Confirm and Overrule",
              "confirm_reeve" in verbs and "overrule_reeve" in verbs, verbs[:300])
        r = http("/api/matters/act", {"matter_id": m["id"], "verb": "confirm_reeve"},
                 timeout=60)
        print(f"  [act] {json.dumps(r)[:400]}", flush=True)
        check(f"{tag} Confirm over HTTP succeeded", bool(r.get("ok")), json.dumps(r)[:300])
        mv2 = http("/api/matters", timeout=60)
        still = [x for x in mv2.get("matters", []) if x.get("id") == m["id"]]
        check(f"{tag} the matter is closed", not still, "still listed")
    RESULTS[tag] = True


def cross_midnight(limit=4):
    """Tick on from late evening across midnight THROUGH THE RUNNING BACKEND (the day pass runs)."""
    rm0 = http("/api/room", timeout=180)
    d0 = str(rm0.get("current_date"))
    print(f"  [clock] start {d0} {rm0.get('current_time')}", flush=True)
    for _ in range(limit):
        http("/api/tick", {"minutes": 30, "skip_idle": True}, timeout=1500)
        rm = http("/api/room", timeout=120)
        print(f"  [clock] {rm.get('current_date')} {rm.get('current_time')}", flush=True)
        if str(rm.get("current_date")) != d0:
            return True
    return False


def wait_letters(purpose, rounds=60, accept=None):
    """Pulse the drafter until a letter of draft purpose `purpose` has a body. -> (letter, ids)."""
    ids = set()
    for i in range(rounds):
        ps = http("/api/dev/post_state", timeout=60)
        for l in ps.get("letters", []):
            if (l.get("draft") or {}).get("purpose") == purpose \
                    and (accept is None or accept(l)):
                ids.add(l["id"])
        got = [l for l in ps.get("letters", []) if l.get("id") in ids
               and (l.get("body") or "").strip()]
        print(f"  [poll {i}] {purpose} letters {len(ids)}, written {len(got)}", flush=True)
        if got:
            return got[0], ids
        http("/api/idle/pulse", {}, timeout=180)
        http("/api/tick", {"minutes": 60, "skip_idle": True}, timeout=240)
        time.sleep(3)
    return None, ids


def show_letter(tag, letter, pid):
    body = (letter.get("body") or "").strip()
    print(f"  [letter] id={letter.get('id')} from={letter.get('sender_cid')} "
          f"to={letter.get('recipient_cid')} state={letter.get('state')}", flush=True)
    print(f"  [draft facts] {json.dumps((letter.get('draft') or {}).get('facts'))[:900]}",
          flush=True)
    print("  [letter body, verbatim]\n" + body + "\n  [end body]", flush=True)
    check(f"{tag} addressed to the lord", letter.get("recipient_cid") == pid)
    check(f"{tag} body non-empty and written by the model",
          bool(body) and "No model is running" not in body)
    check(f"{tag} the letter is not from the lord", letter.get("sender_cid") != pid)
    return body


def run_s8():
    pid = STAGE["pid"]
    rt = STAGE["rite"]
    print(f"\n=== S8: the town rite letter - wedding of {rt['names']} at {rt['town_name']} ===",
          flush=True)
    http("/api/room", timeout=180)
    check("S8 the clock crossed midnight", cross_midnight())
    letter, ids = wait_letters("town_rite")
    check("S8 a town_rite letter to the lord exists", bool(letter))
    if letter:
        body = show_letter("S8", letter, pid)
        low = body.lower()
        words = [rt["town_name"]] + [w for n in rt["names"] for w in n.split() if len(w) > 3]
        check("S8 the body names the place or a principal",
              any(w.lower() in low for w in words), f"looked for {words}")
        RESULTS["S8_letter"] = (letter.get("id"), letter.get("sender_cid"))
    RESULTS["S8"] = True


def run_s11():
    pid = STAGE["pid"]
    print(f"\n=== S11: a liberty petition by rule ({STAGE['s11']}) ===", flush=True)
    http("/api/room", timeout=180)
    check("S11 the clock crossed midnight", cross_midnight())
    mv = http("/api/matters", timeout=60)
    print("  [matters] " + json.dumps([m.get("id") for m in mv.get("matters", [])])[:600],
          flush=True)

    def is_lib(l):
        t = json.dumps((l.get("draft") or {}).get("facts") or []).lower()
        return any(w in t for w in ("charter", "market", "fair", "election", "liberty",
                                    "the town offers", "right to choose"))
    letter, ids = wait_letters("petition", accept=is_lib)
    check("S11 a liberty petition letter to the lord exists", bool(letter))
    if letter:
        body = show_letter("S11", letter, pid)
        check("S11 the body speaks of the ask",
              any(w in body.lower() for w in ("charter", "market", "fair", "elect", "liberty",
                                              "reeve", "choose")), "no mention of the ask")
        RESULTS["S11_letter"] = (letter.get("id"), letter.get("sender_cid"))
    RESULTS["S11"] = True


def run_s10():
    pid = STAGE["pid"]
    w, wn = STAGE["warden"]
    print(f"\n=== S10: a loan asked in person of the Warden {wn} ===", flush=True)
    http("/api/room", timeout=180)
    http(f"/api/dev/bring/{w}", timeout=120)
    try:
        pr0 = http("/api/parley/initiate", {"npc_id": w, "type": "forced",
                                            "opener": "A word, if you will."}, timeout=300)
        print(f"  [initiate] {json.dumps(pr0)[:300]}", flush=True)
    except Exception as e:
        print(f"  [initiate] {e}", flush=True)
    cm = http("/api/parley/chip_menu", timeout=60)
    lf = (cm.get("loan_from") or {})
    print(f"  [chip_menu loan_from] {json.dumps(lf)[:600]}", flush=True)
    check("S10 the chip menu lists the Warden as a lender", w in lf)
    row = lf.get(w) or {}
    check("S10 the Warden would lend (ok, with sums)", bool(row.get("ok") and row.get("sums")),
          json.dumps(row)[:300])
    if row.get("sums"):
        amt = int(row["sums"][0])
        r, t, deeds, sp = say("", w, tokens=[{"verb": "loan", "target_cid": w, "amount": amt}])
        pr = last_prompt()
        check("S10 the turn succeeded with a reply", bool(sp))
        check("S10 the prompt carried the loan terms line ('you could put up')",
              "you could put up" in pr, "line absent from the newest prompt")
        i = pr.find("SOMEONE ASKS YOU FOR A LOAN")
        print("  [prompt excerpt] " + (pr[i:i + 700].replace("\n", " ") if i >= 0 else "(block absent)"),
              flush=True)
        lt = logtext()
        declined = "declines the loan" in lt
        lent = " lends " in lt and "d at" in lt
        print(f"  [reply_to_offer] declined={declined} lent={lent}", flush=True)
        check("S10 a reply_to_offer parsed (accept or decline)", declined or lent,
              "no settle line in backend.log")
        print("  [log] " + " | ".join(l[:200] for l in lt.splitlines()
                                       if "loan" in l.lower())[:1200], flush=True)
    end_scene()
    RESULTS["S10"] = True


try:
    server.__enter__()
    for _ in range(120):
        try:
            urllib.request.urlopen("http://127.0.0.1:8080/v1/models", timeout=3)
            break
        except Exception:
            time.sleep(3)
    pid, town, shop = STAGE["pid"], STAGE["town"], STAGE["shop"]
    if ONLY in ("S7", "S9", "S8", "S10", "S11"):
        {"S7": run_s7, "S9": lambda: run_s7("S9", named=True), "S8": run_s8,
         "S10": run_s10, "S11": run_s11}[ONLY]()
        raise _Done()
    http("/api/room", timeout=180)

    # ---- S5 (the order is placed first: the master stands at his bench) ----
    print("\n=== S5a: an order at the Tailor's bench ===", flush=True)
    order = None
    if shop:
        # SHOPPING HAPPENS INSIDE THE SHOP (user 11-11): the counter refuses a lord who stands
        # elsewhere, so he steps into the Tailor's for the order and back out to his hall after.
        home_room = (http("/api/room", timeout=180) or {}).get("player_room")
        http(f"/api/dev/teleport/{(STAGE['shop_rooms'] or [shop])[0]}", timeout=60)
        for g in STAGE["kinds"]:
            r = http("/api/trade/commission",
                     {"sid": shop, "spec": {"g": g}, "quote": False}, timeout=60)
            if r.get("ok"):
                order = r
                print(f"  [order] {g}: {r.get('phrase')} - price {r.get('price_s')},"
                      f" paid {r.get('paid_s')}, due {r.get('due_date')}", flush=True)
                break
            print(f"  [order] {g}: refused - {r.get('reason')}", flush=True)
        if home_room:
            http(f"/api/dev/teleport/{home_room}", timeout=60)
    check("S5a the commission was placed", bool(order and order.get("order_id")),
          "no order placed")

    # ---- the ride into the seat town with the hungry companion ------------
    print("\n=== ride: the lord and a hungry companion into the town ===", flush=True)
    opts = http("/api/travel/plan/options", timeout=60)
    offered = {c["id"] for c in opts.get("companions", [])}
    comp = comp_name = None
    for cid, nm in STAGE["comps"]:
        if cid in offered:
            comp, comp_name = cid, nm
            break
    check("ride: a hungry candidate is offered by the travel plan", bool(comp),
          f"offered={sorted(offered)[:6]}")
    body = {"target_id": town, "mode": "horse", "companions": [comp] if comp else [],
            "knights": [], "guards": 0, "depart": "asap"}
    pv = http("/api/travel/plan/preview", body, timeout=90)
    cb = dict(body)
    if pv.get("plan_token"):
        cb["plan_token"] = pv["plan_token"]
    cf = http("/api/travel/plan/confirm", cb, timeout=90)
    mn = ((cf.get("pending") or {}).get("muster") or {}).get("node")
    if mn:
        http(f"/api/dev/teleport/{mn}")
    if comp:
        http(f"/api/dev/bring/{comp}", timeout=120)
    so = http("/api/travel/set_out", {}, timeout=90)
    check("ride: set out with the company",
          bool(so.get("ok")) and (so.get("journey") or {}).get("party_size", 0) >= 2,
          json.dumps(so)[:300])
    arrived = False
    for _ in range(60):
        t = http("/api/tick", {"minutes": 720, "demo_journey": False,
                               "skip_idle": True, "part_of_long": False}, timeout=180)
        ji = t.get("journey_interrupt")
        if isinstance(ji, dict):
            k = ji.get("kind")
            if k == "arrival":
                arrived = True
                break
            if k == "stop":
                http("/api/travel/continue", {"inn_supper": False})
            elif k == "event":
                ev = ji.get("event") or http("/api/travel/event").get("event") or {}
                ch = [c for c in (ev.get("choices") or []) if c.get("available", True)]
                http("/api/travel/event/resolve",
                     {"choice": str((ch[0] if ch else {}).get("id") or "push_on")})
    check("ride: arrived in the town", arrived)
    pres = http(f"/api/player/presence?node={town}")
    check("ride: the lord is present in the town", pres.get("present") is True, str(pres))
    if comp:
        w = http(f"/api/dev/where/{comp}")
        print(f"  [where] {comp_name} -> {w.get('room_name')} ({w.get('room_type')})",
              flush=True)
        check("ride: the companion stands in the town with him",
              w.get("room") == http(f"/api/dev/where/{pid}").get("room"), str(w))

    # ---- S4: an idle turn in town ------------------------------------------
    print("\n=== S4: a hungry companion's own choice in town ===", flush=True)
    valid = intents()
    seq0 = http("/api/idle/log?since=0").get("seq", 0)
    mine = None
    for i in range(45):
        http("/api/idle/pulse", {}, timeout=120)
        time.sleep(5.2)
        ents = http(f"/api/idle/log?since={seq0}").get("entries", [])
        # a DECISION row (the lane rows - search, seek:found - carry a `kind`)
        mine = next((e for e in ents if e.get("cid") == comp
                     and not e.get("kind")), None)
        if mine:
            break
    if mine:
        print(f"  [decision] {comp_name}: intent={mine.get('intent')} "
              f"applied={mine.get('applied')} target={mine.get('target')}\n"
              f"  [doing] {mine.get('doing')}\n  [reasoning] {mine.get('reasoning')}",
              flush=True)
    check("S4 her decision was logged", bool(mine),
          f"no entry for {comp} in {i + 1} pulses")
    if mine:
        check("S4 the decision is a valid intent", mine.get("intent") in valid,
              f"intent={mine.get('intent')!r}")
        RESULTS["road_home"] = (mine.get("intent") == "take_road_home"
                                or str(mine.get("applied") or "").startswith(
                                    "take_road_home"))
        print(f"  [S4] take_road_home chosen: {RESULTS['road_home']}", flush=True)
    for l in logtext().splitlines():
        if l.startswith("[town]") or (comp_name and l.startswith(f"[actor] {comp_name}")):
            print("  [log] " + l[:260], flush=True)
    end_scene()

    # ---- S1: the chip on a THIN townsman ------------------------------------
    print("\n=== S1: 'What is being said?' to a thin townsman ===", flush=True)
    # the street is empty at dawn: spend the lord's time to mid-morning first
    for _ in range(60):
        rm = http("/api/room", timeout=120)
        m = re.match(r"(\d+):(\d+)\s*([AP]M)", str(rm.get("current_time") or ""))
        hh = (int(m.group(1)) % 12 + (12 if m.group(3) == "PM" else 0)) if m else 11
        if 10 <= hh < 16:
            break
        http("/api/tick", {"minutes": 30, "skip_idle": True}, timeout=180)
    print(f"  [clock] {rm.get('current_time')} {rm.get('current_date')}", flush=True)
    life = http(f"/api/world/settlement/{town}/life", timeout=90)
    thin_here = [p["id"] for p in life.get("people", [])
                 if p.get("id") in STAGE["thin"]]
    check("S1 a thin townsman stands in the street", bool(thin_here))
    T1 = thin_here[0] if thin_here else None
    if T1:
        r, t, deeds, sp = say("", T1, tokens=[{"verb": "ask_news"}])
        pr = last_prompt()
        RESULTS["S1_prompt_none"] = "nothing of note" in pr
        check("S1 the turn succeeded with a reply", bool(sp))
        print(f"  [S1] prompt carried 'nothing of note': {RESULTS['S1_prompt_none']}",
              flush=True)
        RESULTS["S1_soul"] = T1
    end_scene()

    # ---- S2: a soul who holds a deed the lord lacks ---------------------------
    print("\n=== S2: 'What is being said?' to a soul who holds a deed ===", flush=True)
    h, hn = STAGE["holder"]
    http(f"/api/dev/bring/{h}", timeout=120)
    r, t, deeds, sp = say("", h, tokens=[{"verb": "ask_news"}])
    pr = last_prompt()
    check("S2 the turn succeeded with a reply", bool(sp))
    print(f"  [S2] prompt named the news line: "
          f"{'They have asked what is being said hereabouts.' in pr}; "
          f"mentions the deed ('tls_news' / granary): "
          f"{'granary' in pr.lower()}", flush=True)
    end_scene()

    # ---- S5b: the lord's order, at the bench ---------------------------------
    print("\n=== S5b: 'Is my order ready?' at the bench ===", flush=True)
    m, mname = STAGE["master"]
    if shop and order:
        # walk in at the door, the way the client does (POST /api/room/travel)
        tp = None
        for rid in STAGE.get("shop_rooms", []) + [shop]:
            try:
                tp = http("/api/room/travel", {"room_id": rid}, timeout=180)
            except Exception as e:
                tp = {"error": str(e)[:200]}
            here = http(f"/api/dev/where/{pid}")
            print(f"  [enter {rid}] {str(tp)[:160]} -> lord now in "
                  f"{here.get('room_name')} ({here.get('room_type')})", flush=True)
            if here.get("room") != town:
                break
        check("S5b the lord stands inside the shop", here.get("room") != town,
              f"room={here.get('room')}")
        http(f"/api/dev/bring/{m}", timeout=120)
        r, t, deeds, sp = say("Is my order ready?", m)
        pr = last_prompt()
        check("S5b the turn succeeded", bool(sp))
        check("S5b the prompt carried THE LORD'S ORDER AT YOUR BENCH",
              "THE LORD'S ORDER AT YOUR BENCH" in pr,
              "line absent from the newest prompt in the ring")
        end_scene()
    else:
        print("  [skip] no shop or no order", flush=True)

    # ---- S6: out of doors, sit on the grass -----------------------------------
    print("\n=== S6: a plain talk outdoors - sit on the grass ===", flush=True)
    http(f"/api/dev/teleport/{town}")
    s, sn = STAGE["sitter"]
    http(f"/api/dev/bring/{s}", timeout=120)
    r, t, deeds, sp = say("Come, sit on the grass with me a while.", s)
    pr = last_prompt()
    check("S6 the turn succeeded", bool(sp))
    sat = bool(re.search(r"\b(sit|sits|sat|kneel|kneels|knelt|sinks)\b",
                         json.dumps([t.get("pose"), t.get("beat"), t.get("place"),
                                     deeds]), re.I))
    print(f"  [S6] outdoors body line in the prompt: "
          f"{'open sky' in pr.lower() or 'outdoors' in pr.lower() or 'grass' in pr.lower()}"
          f"; a sit/kneel act or pose came back: {sat}", flush=True)
    end_scene()
except _Done:
    pass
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
                or l.startswith(("[common_knowledge]", "[needs]", "[trade]", "[town]",
                              "[reeve", "[bearer]", "[word", "[post", "[town-rites]", "[town_liberties]", "[petition", "[handshake", "[chat]"))):
            tag = l.split("]")[0]
            shown[tag] = shown.get(tag, 0) + 1
            if shown[tag] <= 25:
                print("  [log] " + l[:300], flush=True)
    print(f"  [log] lines per tag: {shown}", flush=True)
    try:
        server.shutdown()
    except Exception:
        pass
    # post-mortem: the DB is free now
    try:
        s1 = RESULTS.get("S1_soul")
        if s1:
            isph, kd = post_mortem_rows(s1)
            told = {d: v for d, v in kd.items() if v == "told"}
            print(f"\n[S1 post-mortem] is_placeholder={isph}; KNOWS_DEED={kd}",
                  flush=True)
            check("S1 the soul was written (no longer a placeholder)", isph is False,
                  f"is_placeholder={isph}")
            check("S1 she holds told deeds OR the prompt said 'nothing of note'",
                  bool(told) or RESULTS.get("S1_prompt_none"),
                  f"kd={kd} none_line={RESULTS.get('S1_prompt_none')}")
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
