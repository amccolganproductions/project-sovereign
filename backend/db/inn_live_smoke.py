"""LIVE smoke for the Living Inn — REAL LLM, real uvicorn, a world COPY.

Drives the inn the way the client does, over HTTP only, and checks the coin
and the talk at the HTTP level:

  1. the lord in a county inn's taproom at evening: /api/room carries the
     house's `venue_menu` with prices;
  2. a cup of ale through the client's own act path (POST /api/act
     {act: drink, item: ale_cup} -> act_engine._act_consume ->
     venue_menu.order): the purse drops by exactly the menu's price, and the
     keeper's till (read off the copy between boots — no HTTP surface shows
     an exact till) rises by the same;
  3. a parley opened with the keeper (POST /api/chat to_npc) asking for the
     news: a model-written reply arrives in the keeper's voice, with no leaked
     reasoning, JSON or bracket tags — printed VERBATIM for a human to read;
  4. /api/venue/rooms lists priced rooms; /api/venue/room rents one; the
     purse drops by the quote; the room is held (and the till rises by it);
  5. /api/venue/dice: one throw against a patron for a small stake; the purse
     moves exactly as the reported outcome says;
  6. a planned journey with an inn night: the preview quotes each lodging
     for that night; the plan is confirmed and ridden to the halt; there
     POST /api/travel/lodging takes a private room: the response carries the
     cost and the card records the choice (and GET /api/travel/stop agrees);
  7. a town tavern at ~19:00: /api/room lists a plausible few patrons —
     exactly tonight's (venue_life) — stable across two ticks + pulses.

STAGING reuses inn_scenario.stage() (the county inn raised through the ensure
path, a tavernless catchment peopled, an evening with patrons chosen), then on
the same copy: the lord's purse filled, the inn's counter opened (so its till
exists before the first coin), the keeper found, a dice opponent with coin
picked, and a town tavern with tonight's patrons at 19:00 chosen.

Three boots on one copy (the llama server on :8080 is shared, never killed):
  A  menu + the ale            -> quit -> till delta == the ale's price
  B  keeper's news (LLM), rooms + rent, dice -> quit -> till delta == the rent
  C  the town tavern at 19:00, the journey and its inn night

Usage:
    backend\\.venv\\Scripts\\python.exe backend\\db\\inn_live_smoke.py [work_dir] [port]
"""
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
from db import inn_scenario as inn_scn  # noqa: E402

RESULTS = []   # (status, name, evidence)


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


# ---------------------------------------------------------------------------
# staging (before any boot, on the copy only)
# ---------------------------------------------------------------------------

def _rows(conn, q, p=None):
    return inn_scn._rows(conn, q, p)


def stage_live(work):
    st = inn_scn.stage(work)            # the inn, its catchment, its evening
    from db import probe_harness as ph
    from db import purse
    from db import trade_engine
    from db import venue_life as vl
    from db import venue_menu
    from db import venues
    db, conn = ph.open_world(os.path.join(work, "world.kuzu"))
    try:
        pid = st["pid"]
        pname = _rows(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": pid})[0][0]
        conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 5000", {"c": pid})
        prof = venues.venue_of(conn, st["inn"]) or {}
        keeper = venue_menu.keeper_of(conn, st["inn"], prof)
        kname = (_rows(conn, "MATCH (c:Character {id: $c}) RETURN c.name, c.roles",
                       {"c": keeper}) or [[None, None]])[0] if keeper else [None, None]
        # The counter opened now (what lodging.pay_till does on the first coin)
        # so the till is a fixed number before any boot.
        trade_engine.shop_of(conn, st["inn"])
        till0 = purse.balance(conn, (purse.TILL, st["inn"]))
        # dice: patrons by coin; the one with the most coin and a long evening
        pats = []
        for cid, e in st["patrons"].items():
            g = purse.balance(conn, (purse.CHAR, cid))
            pats.append((g, e["leave"] - e["arrive"], cid))
        pats.sort(reverse=True)
        # A patron with no coin declines every stake ("nothing left to stake"):
        # give each coinless patron a little (the copy only), so whoever is at
        # the table when the dice come out can play. Recorded for the report.
        natural_gold = {c: g for g, _s, c in pats}
        dice_staged = sorted(c for g, _s, c in pats if g < 6)
        for cid in dice_staged:
            conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 60", {"c": cid})
        pats = [(60 if c in dice_staged else g, s, c) for g, s, c in pats]
        pats.sort(reverse=True)
        # the town tavern: a venue of a materialised settlement with patrons at 19:00
        vl.reset_caches()
        wv = vl.world_venues(conn)
        def anchored(sid):
            """Souls whose LOCATED_IN is the house itself: (all, placeholders)."""
            rr = _rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode {id: $s}) "
                             "WHERE coalesce(c.is_dead, false) = false "
                             "RETURN c.id, coalesce(c.is_placeholder, false)", {"s": sid})
            return len(rr), sum(1 for r in rr if r[1])

        cands = []
        for sett in sorted(wv["by_settlement"]):
            for v in sorted(wv["by_settlement"][sett], key=lambda v: v["sid"]):
                if v.get("county_inn"):
                    continue
                t = vl.tonight_for_venue(conn, v["sid"], st["day"])
                if not t:
                    continue
                at19 = sorted(c for c, e in t["patrons"].items()
                              if e["arrive"] <= 19 * 60 < e["leave"])
                if len(at19) >= 2:
                    n_all, n_ph = anchored(v["sid"])
                    cands.append({"sid": v["sid"], "name": v.get("name"), "settlement": sett,
                                  "kind": v.get("kind"), "taproom": t["taproom"],
                                  "patrons": t["patrons"], "at19": at19,
                                  "anchored": n_all, "anchored_placeholders": n_ph})
        # The primary: the busiest at 19:00 (no regard to staff). A second, if
        # the first has no placeholder anchored under its roof: the busiest
        # that does — the contrast isolates /api/room's masked-presence gate.
        town = max(cands, key=lambda c: (len(c["at19"]), c["sid"]), default=None)
        town2 = None
        if town and not town["anchored_placeholders"]:
            staffed = [c for c in cands if c["anchored_placeholders"]]
            town2 = max(staffed, key=lambda c: (len(c["at19"]), c["sid"]), default=None)
        for tv in (town, town2):
            if not tv:
                continue
            r = _rows(conn, "MATCH (s:LocationNode {id: $s}) RETURN s.name, s.x, s.y",
                      {"s": tv["settlement"]})
            if r:
                tv["settlement_name"] = r[0][0]
                tv["xy"] = (r[0][1], r[0][2])
        return {**st, "pname": pname, "keeper": keeper, "keeper_name": kname[0],
                "keeper_roles": kname[1], "till0": till0,
                "dice_order": [c for _g, _s, c in pats], "dice_staged": dice_staged,
                "patron_gold": natural_gold, "town": town, "town2": town2}
    finally:
        ph.close_world(db, conn)


def read_copy(work, inn_sid):
    """The till and the clock, off the copy, with no server holding it."""
    from db import probe_harness as ph
    from db import purse
    db, conn = ph.open_world(os.path.join(work, "world.kuzu"))
    try:
        till = purse.balance(conn, (purse.TILL, inn_sid))
        g = _rows(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time")[0]
        return {"till": till, "date": g[0], "time": int(g[1] or 0)}
    finally:
        ph.close_world(db, conn)


# ---------------------------------------------------------------------------
# HTTP helpers
# ---------------------------------------------------------------------------

def clock_min(server):
    """Minutes of the day from /api/room's formatted 'HH:MM AM'."""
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


def purse_at(server, sid):
    return int((server.get(f"/api/venue/rooms/{sid}") or {}).get("purse"))


def present_ids(server):
    rm = server.room() or {}
    return {n.get("id") for n in rm.get("npcs") or []}, rm


def stand_in(server, room_id, pid):
    server.get(f"/api/dev/teleport/{room_id}")
    w = server.get(f"/api/dev/where/{pid}") or {}
    return w.get("room") == room_id, w


def tick_to(server, target_min, step=10):
    """Spend the lord's minutes up to target_min (minutes of the day)."""
    now = clock_min(server)
    guard = 0
    while now is not None and now < target_min and guard < 60:
        server.tick(min(step, target_min - now))
        now = clock_min(server)
        guard += 1
    return now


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


# ---------------------------------------------------------------------------
# boots
# ---------------------------------------------------------------------------

def boot(work, port):
    return sh.ScenarioServer(_BACKEND, work, port=port, probe=True, no_llm=False)


def keep_log(work, tag):
    """Each boot rewrites backend.log: keep a copy per boot for the evidence."""
    import shutil
    src = os.path.join(work, "backend.log")
    if os.path.exists(src):
        shutil.copyfile(src, os.path.join(work, f"backend_{tag}.log"))


def boot_a(work, port, st):
    """1 the menu, 2 the ale."""
    out = {}
    with boot(work, port) as server:
        server.wait_healthy(timeout_s=240.0)
        server.wait_llama(timeout_s=300.0)
        server.room()
        server.get(f"/api/world/poi/{st['inn_poi']}")
        ok, w = stand_in(server, st["taproom"], st["pid"])
        check("setup: the lord stands in the county inn's taproom", ok, f"where={w}")
        tick_to(server, st["start_min"] + 30)
        ids, rm = present_ids(server)
        menu = rm.get("venue_menu")
        ale = next((r for r in (menu or []) if r.get("key") == "ale_cup"), None)
        priced = bool(menu) and all(isinstance(r.get("price"), int) and r["price"] > 0
                                    and r.get("price_text") for r in menu)
        check("1 /api/room carries the house's venue_menu with prices (inn taproom, evening)",
              priced and ale is not None,
              f"time={rm.get('current_time')} sign={((rm.get('venue') or {}).get('sign_name'))} "
              f"menu={[(r['key'], r['price'], r['price_text']) for r in (menu or [])]}")
        out["menu"] = menu
        if not ale:
            return out
        p0 = purse_at(server, st["inn"])
        r = server.post("/api/act", {"act": "drink", "item": "ale_cup"}, timeout=120.0)
        cons = (r or {}).get("consumed") or {}
        p1 = purse_at(server, st["inn"])
        out.update({"ale_price": ale["price"], "ale_paid": cons.get("paid"), "p0": p0, "p1": p1})
        check("2a the ale is ordered through POST /api/act (act_engine._act_consume -> venue_menu.order)",
              bool(cons) and cons.get("item") == "ale_cup",
              f"narration={(r or {}).get('narration')!r} consumed={cons}")
        check("2b the purse drops by exactly the menu's price",
              p0 - p1 == ale["price"] and cons.get("paid") == ale["price"],
              f"menu ale={ale['price']}d purse {p0}->{p1} (drop {p0 - p1}) paid={cons.get('paid')} "
              f"gentry={cons.get('gentry')}")
    return out


def boot_b(work, port, st):
    """3 the keeper's news (LLM), 4 a room, 5 dice."""
    out = {}
    with boot(work, port) as server:
        server.wait_healthy(timeout_s=240.0)
        server.wait_llama(timeout_s=300.0)
        server.room()
        ok, w = stand_in(server, st["taproom"], st["pid"])
        check("setup: the lord stands in the inn's taproom again (boot B)", ok, f"where={w}")
        # --- 3: the keeper's news -------------------------------------------
        keeper = st["keeper"]
        if not keeper:
            skip("3 keeper's news", "venue_menu.keeper_of found no keeper for this inn")
        else:
            ids, rm = present_ids(server)
            natural = keeper in ids
            if not natural:
                server.get(f"/api/dev/bring/{keeper}")
                ids, rm = present_ids(server)
            note(f"keeper {st['keeper_name']} ({keeper}) roles={st['keeper_roles']} "
                 f"in the taproom on his own: {natural}; present now: {keeper in ids}")
            msg = "Good evening, keeper. What news is there, of the roads and the county?"
            t0 = time.time()
            r = server.post("/api/chat", {"message": msg, "to_npc": keeper}, timeout=400.0)
            took = time.time() - t0
            turn = (r or {}).get("turn") or {}
            speech = (turn.get("speech") or "").strip()
            action = (turn.get("action") or "").strip()
            print("\n========== KEEPER'S REPLY (verbatim) ==========", flush=True)
            print(f"LORD ({st['pname']}): {msg}", flush=True)
            print(f"[action] {action}", flush=True)
            print(f"{turn.get('winner_name')} [{turn.get('winner_id')}]: {speech}", flush=True)
            print("===============================================\n", flush=True)
            out.update({"speech": speech, "action": action, "winner": turn.get("winner_id"),
                        "winner_name": turn.get("winner_name"), "took": took})
            given = (st["pname"] or "").split()[0] if st["pname"] else ""
            lord_voice = bool(st["pname"]) and (
                re.match(rf"\s*({re.escape(st['pname'])}|{re.escape(given)})\s*[:(]", speech)
                is not None or f"{st['pname']} (" in speech)
            lk = leaks_in(speech) + [f"action {x}" for x in leaks_in(action)]
            check("3a an LLM reply arrives and is non-empty", bool(speech),
                  f"{took:.1f}s, {len(speech)} chars")
            check("3b the reply is the keeper's (winner_id == keeper) and not in the lord's voice",
                  turn.get("winner_id") == keeper and not lord_voice,
                  f"winner={turn.get('winner_id')} name={turn.get('winner_name')} lord_voice={lord_voice}")
            check("3c no leaked reasoning / JSON / bracket tags in the speech or action", not lk,
                  f"leaks={lk}")
            log = server.log_text()
            fb = "FALLBACK" in speech.upper()
            note(f"prompt carried 'YOUR HOUSE' facts in the log: {'YOUR HOUSE' in log}; "
                 f"fallback speech: {fb}")
            # Take leave (the client's close). NOT /api/end-scene: that is the
            # lord's NIGHT — it sleeps him to morning and the evening is lost.
            try:
                server.post("/api/parley/leave", None, timeout=120.0)
            except Exception as exc:
                note(f"parley/leave: {exc}")
        # --- 4: a room at the counter --------------------------------------
        ok, w = stand_in(server, st["taproom"], st["pid"])
        rooms = server.get(f"/api/venue/rooms/{st['inn']}") or {}
        rows = rooms.get("rooms") or []
        priced = bool(rows) and all(isinstance(x.get("price"), int) and x["price"] > 0 for x in rows)
        check("4a /api/venue/rooms lists rooms with prices",
              priced, f"sign={rooms.get('sign_name')} gentry={rooms.get('gentry')} "
                      f"rooms={[(x['name'], x['kind'], x['price'], x['free']) for x in rows]}")
        pick = next((x for x in rows if x["kind"] == "chamber" and x["free"] and not x["mine"]), None) \
            or next((x for x in rows if x["free"] and not x["mine"]), None)
        if not pick:
            skip("4b rent a room", "no free room listed")
        else:
            p0 = int(rooms.get("purse"))
            res = server.post("/api/venue/room", {"structure_id": st["inn"],
                                                  "room_name": pick["name"]}, timeout=60.0)
            p1 = purse_at(server, st["inn"])
            after = server.get(f"/api/venue/rooms/{st['inn']}") or {}
            mine = next((x for x in after.get("rooms") or [] if x["name"] == pick["name"]), {})
            rm = server.room() or {}
            vroom = ((rm.get("venue") or {}).get("rooms") or {})
            rid = ((res or {}).get("room") or {}).get("id")
            held_room = (vroom.get(rid) or {}) if rid else {}
            out.update({"rent_price": pick["price"], "rent_paid": (res or {}).get("paid")})
            check("4b /api/venue/room rents it and the purse drops by the quoted price",
                  bool((res or {}).get("ok")) and p0 - p1 == pick["price"]
                  and (res or {}).get("paid") == pick["price"],
                  f"room={pick['name']!r} quote={pick['price']}d paid={(res or {}).get('paid')} "
                  f"purse {p0}->{p1} until={(res or {}).get('until')}")
            check("4c the room is held for him (rooms: mine; /api/room venue: rented_by_player)",
                  bool(mine.get("mine")) and (not rid or bool(held_room.get("rented_by_player"))),
                  f"rooms row={mine} room_id={rid} venue.rooms[id]={held_room}")
        # --- 5: dice ---------------------------------------------------------
        played = None
        tried = []
        for _round in range(8):
            ids, rm = present_ids(server)
            cands = [c for c in st["dice_order"] if c in ids]
            for cid in cands:
                if cid in [t[0] for t in tried]:
                    continue
                p0 = purse_at(server, st["inn"])
                res = server.post("/api/venue/dice", {"opponent_cid": cid, "stake": 3}, timeout=90.0)
                p1 = purse_at(server, st["inn"])
                tried.append((cid, (res or {}).get("ok"), (res or {}).get("reason")))
                if (res or {}).get("ok"):
                    played = (cid, res, p0, p1)
                    break
            if played:
                break
            server.tick(10)
        if not played:
            check("5 /api/venue/dice: a game is played against a patron", False,
                  f"tried={tried}")
        else:
            cid, res, p0, p1 = played
            win = res.get("winner")
            moved = int(res.get("moved") or 0)
            want = moved if win == "you" else -moved if win == "them" else 0
            check("5 /api/venue/dice: one throw for a small stake, the purse moves as reported",
                  (p1 - p0) == res.get("net") == want and (win == "push" or moved == 3),
                  f"opponent={res.get('opponent')} staged_coin={cid in st['dice_staged']} "
                  f"throws you={res.get('throws_you')} them={res.get('throws_them')} "
                  f"winner={win} moved={moved} net={res.get('net')} purse {p0}->{p1} "
                  f"narration={res.get('narration')!r}")
    return out


def look_tavern(server, st, town, tag):
    """Stand in a town tavern's taproom at ~19:00 and look three times (two
    ticks + pulses between): who of tonight's patrons /api/room lists."""
    ok, w = stand_in(server, town["taproom"], st["pid"])
    check(f"setup {tag}: the lord stands in a town tavern's taproom",
          ok, f"{town['name']} ({town['kind']}) in {town.get('settlement_name')}; "
              f"souls anchored under its roof={town['anchored']} "
              f"(placeholders {town['anchored_placeholders']})")
    now = clock_min(server)
    if now is not None and now < 19 * 60:
        tick_to(server, 19 * 60, step=10)
    rd = (server.room() or {}).get("current_date")
    note(f"{tag} look on {rd!r} (patrons staged for {st['day']})")
    looks = []
    for k in range(3):
        if k > 0:
            server.tick(2)
            time.sleep(5.2)
            server.pulse(1)
        ids, rm = present_ids(server)
        m = clock_min(server)
        here = sorted(c for c in ids if c in town["patrons"])
        due = sorted(c for c, e in town["patrons"].items() if e["arrive"] <= m < e["leave"])
        live = []
        for c in due[:3]:     # the live map's own answer (dev/where)
            wh = server.get(f"/api/dev/where/{c}") or {}
            live.append((c[:8], wh.get("room") == town["taproom"]))
        looks.append((rm.get("current_time"), m, here, due, len(ids), live))
    for tm, m, here, due, n, live in looks:
        print(f"[smoke]   look {tm}: {len(here)} of tonight's patrons listed by /api/room, "
              f"{len(due)} due, {n} souls listed; live map (dev/where) has them in the taproom: {live}",
              flush=True)
    plausible = all(1 <= len(lk[2]) <= 15 for lk in looks)
    exact = all(set(lk[2]) == set(lk[3]) for lk in looks)
    check(f"7a{tag} /api/room lists a plausible few patrons at ~19:00 (1-15)",
          plausible, f"counts={[len(lk[2]) for lk in looks]}")
    check(f"7b{tag} they are exactly tonight's patrons (venue_life), stable across "
          "two ticks + pulses", exact,
          "; ".join(f"{lk[0]}: listed={[c[:8] for c in lk[2]]} due={[c[:8] for c in lk[3]]}"
                    for lk in looks))


def boot_c(work, port, st):
    """7 the town tavern at 19:00, 6 the journey's inn night."""
    out = {}
    with boot(work, port) as server:
        server.wait_healthy(timeout_s=240.0)
        server.wait_llama(timeout_s=300.0)
        server.room()
        # --- 7: the town tavern ----------------------------------------------
        if not st["town"]:
            skip("7 town tavern at 19:00", "no materialised town tavern with 2+ patrons at 19:00")
        else:
            now = clock_min(server)
            if now is not None and now < 18 * 60 + 40:
                tick_to(server, 18 * 60 + 40, step=30)
            look_tavern(server, st, st["town"], "")
            if st.get("town2"):
                look_tavern(server, st, st["town2"], " (staffed contrast)")
        # --- 6: the journey's inn night ----------------------------------------
        out.update(journey(server, st))
    return out


def journey(server, st):
    out = {}
    # A road planned at dusk halts at once (the first day's riding is clamped
    # to the daylight left: a roadside camp a mile out). Plan in the morning.
    now = clock_min(server)
    guard = 0
    while now is not None and not (6 * 60 + 30 <= now < 10 * 60) and guard < 30:
        server.tick(60, skip_idle=True)
        now = clock_min(server)
        guard += 1
    last_town = st.get("town2") or st.get("town")     # where the lord stands now
    # Out of doors to ride: a plan made from inside a building musters at the
    # building, and set_out then refuses a lord standing in its room
    # ("Your party waits in Tavern") — the client walks him out first.
    if last_town:
        tp = server.get(f"/api/dev/teleport/{last_town['settlement']}") or {}
        note(f"stepped out into {last_town.get('settlement_name')}: {tp}")
    note(f"planning the journey at {(server.room() or {}).get('current_date')} "
         f"{(server.room() or {}).get('current_time')}")
    world = server.get("/api/world/overworld") or {}
    hud = server.get("/api/player/hud") or {}
    nav = (hud.get("location") or {}).get("nav") or {}
    if last_town and last_town.get("xy"):
        px, py = last_town["xy"]
    else:
        px, py = float(nav.get("x") or 0), float(nav.get("y") or 0)
    setts = sorted((loc for loc in world.get("locations", [])
                    if loc.get("type") in ("Settlement", "Village", "Town", "City")),
                   key=lambda loc: (loc["x"] - px) ** 2 + (loc["y"] - py) ** 2)
    chosen = None
    tried = 0
    diag = []
    no_private = {}     # halt id -> True: its house lets no private chamber
    # Far enough for a night on the road: from the middle of the distance
    # ladder outward, a spread sample (the near ones are one-day rides).
    n = len(setts)
    order = setts[n // 6:] if n > 12 else setts
    step = max(1, len(order) // 30)
    for s in order[::step]:
        b = {"target_id": s["id"], "mode": "horse", "provision_days": 3, "depart": "asap"}
        try:
            pv = server.post("/api/travel/plan/preview", b, timeout=90.0)
        except RuntimeError as exc:
            diag.append((s.get("name"), "err", str(exc)[:80]))
            continue
        tried += 1
        legs = pv.get("legs") or []
        l0 = legs[0] if legs else {}
        diag.append((s.get("name"), pv.get("ok"), len(legs), (l0.get("stop") or {}).get("type"),
                     sorted({a.get("type") for a in l0.get("alternatives") or []}),
                     (pv.get("errors") or [])[:1]))
        if not pv.get("ok") or len(legs) < 2:
            if tried >= 30:
                break
            continue
        # The first night (of the first three) at a house that lets private
        # chambers: nights before it keep the road's own choice (None).
        for night in range(min(3, len(legs) - 1)):
            leg = legs[night]
            picks = [a["id"] for a in (leg.get("alternatives") or [])
                     if a.get("type") in ("inn", "settlement")]
            cur = leg.get("stop") or {}
            if cur.get("type") in ("inn", "settlement") and leg.get("choice"):
                picks.insert(0, str(leg["choice"]).split("#")[0])
            for pick in list(dict.fromkeys(picks))[:4]:
                if no_private.get(pick):
                    continue
                b2 = dict(b, stops=[None] * night + [f"{pick}#loft"])
                pv2 = server.post("/api/travel/plan/preview", b2, timeout=90.0)
                ln = (pv2.get("legs") or [{}] * (night + 1))[night]
                lod = ln.get("lodging") or {}
                priv = next((o for o in lod.get("options") or [] if o["key"] == "lord_private"), {})
                diag.append(("  night", night, pick, pv2.get("ok"), lod.get("applied"),
                             lod.get("sign_name"), lod.get("grade_label"), priv.get("available")))
                # a house that lets private chambers (an alehouse has none)
                if pv2.get("ok") and lod.get("applied") == "loft" and priv.get("available"):
                    chosen = (s, b2, pv2, night)
                    break
                if lod and not priv.get("available"):
                    no_private[pick] = True
            if chosen:
                break
        if chosen or tried >= 30:
            break
    if not chosen:
        for d in diag:
            print(f"[smoke]   preview {d}", flush=True)
        skip("6 travel lodging", f"no target in {tried} previews has a first night at a house with private chambers")
        return out
    s, body, pv, night = chosen
    lod = pv["legs"][night]["lodging"]
    opts = {o["key"]: o for o in lod.get("options") or []}
    check("6a the plan preview quotes the inn night: each lodging priced, the choice applied",
          lod.get("applied") == "loft" and opts.get("lord_private", {}).get("price", 0) > 0
          and (pv.get("trip_cost") or {}).get("beds", 0) > 0,
          f"to={s.get('name')} night{night}={pv['legs'][night]['stop'].get('name')} "
          f"house={lod.get('sign_name')} ({lod.get('grade_label')}, built={lod.get('built')}) "
          f"applied={lod.get('applied')} options={[(k, o['price'], o['available']) for k, o in opts.items()]} "
          f"trip_cost={pv.get('trip_cost')}")
    body["plan_token"] = pv.get("plan_token")
    conf = server.post("/api/travel/plan/confirm", body, timeout=180.0)
    muster = ((conf or {}).get("pending") or {}).get("muster") or {}
    if not (conf or {}).get("ok"):
        check("6b the plan is confirmed", False, f"{conf}")
        return out
    if muster.get("node"):
        server.get(f"/api/dev/teleport/{muster['node']}")
    so = server.post("/api/travel/set_out", {}, timeout=180.0)
    note(f"set out: {str(so)[:200]}")
    state = None
    events = []
    nights_passed = []
    for _i in range(160):
        js = (server.get("/api/travel/status") or {}).get("journey") or {}
        state = js.get("state")
        if not js:
            state = "no_journey"
            break
        if state == "at_stop":
            li = int(js.get("leg_index") or 0)
            if li >= night:
                break
            # an earlier night of the road: sleep it and ride on
            server.get("/api/travel/stop")
            nights_passed.append(li)
            server.post("/api/travel/continue", {}, timeout=180.0)
            continue
        try:
            ev = server.get("/api/travel/event")
            e = (ev or {}).get("event") or {}
            ch = (e.get("choices") or e.get("options") or [{}])[0]
            cid = ch.get("id") or ch.get("key") or ch.get("choice")
            events.append((e.get("kind") or e.get("title"), cid))
            if cid:
                server.post("/api/travel/event/resolve", {"choice": cid}, timeout=90.0)
            continue
        except RuntimeError:
            pass
        server.tick(60, skip_idle=True)
    if state != "at_stop":
        check("6b the party rides to the inn night", False,
              f"state={state} after the ride; nights passed={nights_passed} events={events}")
        return out
    stop = server.get("/api/travel/stop") or {}
    card = stop.get("lodging") or {}
    sid = card.get("structure_id")
    check("6b the party halts under the inn's roof with the planned lodging booked",
          bool(sid) and card.get("applied") == "loft",
          f"stop={(stop.get('stop') or {}).get('name')} house={card.get('sign_name')} "
          f"applied={card.get('applied')} paid={card.get('paid')} rooms={card.get('rooms')} "
          f"night={night} earlier nights slept={nights_passed} events={events}")
    if not sid:
        return out
    want = next((o for o in card.get("options") or [] if o["key"] == "lord_private"), {})
    p0 = purse_at(server, sid)
    res = server.post("/api/travel/lodging", {"lodging": "lord_private"}, timeout=90.0)
    p1 = purse_at(server, sid)
    newcard = (res or {}).get("lodging") or {}
    again = (server.get("/api/travel/stop") or {}).get("lodging") or {}
    check("6c POST /api/travel/lodging takes a private room: the cost is carried and paid",
          bool((res or {}).get("ok")) and res.get("diff") == want.get("diff")
          and p0 - p1 == res.get("diff") and newcard.get("paid") == want.get("price"),
          f"quoted lord_private={want.get('price')}d (diff {want.get('diff')}) "
          f"response diff={res.get('diff')} message={res.get('message')!r} purse {p0}->{p1} "
          f"paid now={newcard.get('paid')}")
    check("6d the choice is recorded (response card and GET /api/travel/stop: lord_private)",
          newcard.get("applied") == "lord_private" and again.get("applied") == "lord_private",
          f"response applied={newcard.get('applied')} rooms={newcard.get('rooms')} "
          f"stop applied={again.get('applied')}")
    return out


def main():
    work_root = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1] else \
        (os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.mkdtemp(prefix="inn_live_"))
    work = os.path.join(work_root, "inn_live_world")
    port = int(sys.argv[2]) if len(sys.argv) > 2 else 8771
    src = inn_scn._source_db(_BACKEND)
    note(f"source world db: {src}")
    note(f"copy: {work}  port: {port}")
    sh.copy_world(src, work)
    st = stage_live(work)
    note(f"inn {st['inn']} (poi {st['inn_poi']}) taproom {st['taproom']} on {st['day']}, "
         f"start {st['start_min'] // 60:02d}:{st['start_min'] % 60:02d}; "
         f"{len(st['patrons'])} patrons; keeper {st['keeper_name']} ({st['keeper']}); "
         f"till0 {st['till0']}d; lord {st['pname']}")
    note(f"patrons' own coin before staging: {[(c[:8], st['patron_gold'].get(c)) for c in st['dice_order']]}; "
         f"staged 60d on: {[c[:8] for c in st['dice_staged']]}")
    for t in (st["town"], st.get("town2")):
        if t:
            note(f"town tavern {t['name']} ({t['kind']}, {t['sid']}) in {t.get('settlement_name')}: "
                 f"{len(t['at19'])} patrons due at 19:00; anchored under its roof {t['anchored']} "
                 f"(placeholders {t['anchored_placeholders']})")

    try:
        try:
            a = boot_a(work, port, st)
        finally:
            keep_log(work, "A")
        c1 = read_copy(work, st["inn"])
        if a.get("ale_price") is not None:
            check("2c the keeper's till rises by the same (read off the copy after boot A)",
                  c1["till"] - st["till0"] == a["ale_price"],
                  f"till {st['till0']}->{c1['till']} (+{c1['till'] - st['till0']}) ale={a['ale_price']}d")
        try:
            b = boot_b(work, port, st)
        finally:
            keep_log(work, "B")
        c2 = read_copy(work, st["inn"])
        if b.get("rent_price") is not None:
            check("4d the keeper's till rises by the rent (read off the copy after boot B)",
                  c2["till"] - c1["till"] == b["rent_price"],
                  f"till {c1['till']}->{c2['till']} (+{c2['till'] - c1['till']}) rent={b['rent_price']}d "
                  f"(the parley and the dice against a patron move no till coin)")
        note(f"clock after boot B: {c2['date']} {c2['time'] // 60:02d}:{c2['time'] % 60:02d}")
        try:
            boot_c(work, port, st)
        finally:
            keep_log(work, "C")
    except Exception as exc:
        import traceback
        traceback.print_exc()
        check("the smoke ran to the end without an exception", False, f"{type(exc).__name__}: {exc}")
        log = os.path.join(work, "backend.log")
        if os.path.exists(log):
            with open(log, encoding="utf-8", errors="replace") as f:
                print("[DIAGNOSIS] log tail:\n" + "\n".join(f.read().splitlines()[-60:]))

    print("\n==================== RESULTS ====================")
    for status, name, ev in RESULTS:
        print(f"{status:4s}  {name}")
        if ev:
            print(f"        {ev}")
    fails = [r for r in RESULTS if r[0] == "FAIL"]
    print(f"\n{sum(1 for r in RESULTS if r[0] == 'PASS')} passed, {len(fails)} failed, "
          f"{sum(1 for r in RESULTS if r[0] == 'SKIP')} skipped")
    print(f"backend logs per boot: {os.path.join(work, 'backend_[ABC].log')}")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
