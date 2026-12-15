"""
Headless letters-epic probe (M7) — the post office, end to end.

Asserts what no screenshot can:
  1. SUBSTRATE      — mint/blob roundtrip, nook placement, ltr_ escapes the
                      evidence sweep, per-origin cap gate defers.
  2. THE ROUND      — hand delivery by the oracle, chamber drop + collect,
                      the player's banner path, never-auto-collect for the
                      player, deputy coverage while couriers ride.
  3. THE ROADS      — cross-holding dispatch, arrival at the far nook, the
                      return rider carrying replies, dead-courier requeue.
  4. REPLIES        — the pump's mail fast-path answers with the understudy
                      under SOVEREIGN_NO_LLM; overdue letters anywhere fall
                      to the daily understudy; silence is possible.
  5. DRAMA LETTERS  — love_letter is a real unsigned letter, letter_from_home
                      lands in the subject's hand, word_from_afar reaches the
                      player, the purloin guard never teleports letters back.
  6. REBIND         — close + reopen the database mid-transit: every letter
                      and rider resumes exactly where the blobs say.
  7. EQUIVALENCE    — hourly strides vs day strides converge to the same
                      terminal letter states (catch-up never forks the mail).
  8. TICK BUDGET    — warm no-mail passes early-out fast.

Runs on a COPY of the world (never the live file — outer-snapshot lesson):
    backend\\.venv\\Scripts\\python.exe backend\\db\\probe_letters.py
Optionally SOVEREIGN_PROBE_SRC_DB points at a different world.kuzu.
"""
import datetime
import os
import shutil
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

BACKEND = os.path.join(os.path.dirname(__file__), "..")
SRC_DB = os.environ.get("SOVEREIGN_PROBE_SRC_DB") or os.path.join(
    BACKEND, "worlds", "legacy", "world.kuzu")
# Scratch lives in the per-probe dir the runner hands out
# (SOVEREIGN_PROBE_WORK_DIR), so parallel jobs and concurrent runs never
# share it and a green run leaves no litter behind.
WORK_DIR = os.path.join(os.environ.get("SOVEREIGN_PROBE_WORK_DIR")
                        or os.path.dirname(__file__), "probe_letters_tmp")

PASSED = []
FAILED = []


def check(name, cond):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name)


def member(roster, role_key, exclude=()):
    """A household soul for a scenario to write to — THE NAMED ROLE IF THE
    WORLD HAS ONE, otherwise any other body under the roof.

    Every one of these lookups used to be a bare
    `next(m for m in roster if m["role_key"] == "baker")`, and the master world
    DRIFTS: the day a forge dealt no baker, that raised StopIteration, took the
    whole scenario down mid-way and — because this probe signed no summary
    contract — the batch runner filed the entire file as CRASHED. The role is
    incidental to every one of these checks; what they need is a soul who is
    not the player and not the other party. Deterministic (sorted by cid) so a
    fallback does not make the run vary between worlds."""
    pool = [m for m in roster if m.get("cid") and m["cid"] not in exclude]
    exact = sorted((m for m in pool if m.get("role_key") == role_key),
                   key=lambda m: m["cid"])
    if exact:
        return exact[0]
    rest = sorted(pool, key=lambda m: m["cid"])
    if rest:
        print(f"[letters] no '{role_key}' in this world — standing in "
              f"{rest[0].get('role_key') or '?'}")
        return rest[0]
    return None


def fresh_world(tag):
    """A pristine copy per scenario — pollution cannot bake forward."""
    os.makedirs(WORK_DIR, exist_ok=True)
    dst = os.path.join(WORK_DIR, f"{tag}.kuzu")
    for suffix in ("", ".wal"):
        if os.path.exists(dst + suffix):
            os.remove(dst + suffix)
        if os.path.exists(SRC_DB + suffix):
            shutil.copyfile(SRC_DB + suffix, dst + suffix)
    return dst


def open_world(path):
    db = kuzu.Database(path)
    return db, kuzu.Connection(db)


def close_world(db, conn):
    """Release the single-writer lock properly — del + GC is not enough."""
    try:
        conn.close()
    except Exception:
        pass
    try:
        db.close()
    except Exception:
        pass


def wire(conn, with_routes=False):
    """Configure every module the mail touches, the way main.py does."""
    from db import post_engine, noble_travel
    import tick_engine
    locations = {}
    route_engine = None
    if with_routes:
        from db.travel_routing import RouteEngine
        route_engine = RouteEngine(conn)
        noble_travel.configure(conn, route_engine)
    post_engine.configure(conn, route_engine)
    tick_engine.configure(conn, None, lambda: locations)
    post_engine._round_state["last"] = -10**9
    return locations


def world_ids(conn):
    from db import post_engine as pe
    pid = pe._one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                        "RETURN c.id")[0]
    fort = pe.place_of_char(conn, pid)
    return pid, fort


def set_clock(conn, minutes=600, plus_days=0):
    conn.execute("MATCH (g:GameState) SET g.current_time = $t", {"t": minutes})
    if plus_days:
        row_ = conn.execute("MATCH (g:GameState) RETURN g.current_date")
        d = row_.get_next()[0]
        conn.execute("MATCH (g:GameState) SET g.current_date = $d",
                     {"d": d + datetime.timedelta(days=plus_days)})


def day_ord(conn):
    row = conn.execute("MATCH (g:GameState) RETURN g.current_date")
    return row.get_next()[0].toordinal()


# ---------------------------------------------------------------------------
# 1. Substrate
# ---------------------------------------------------------------------------

def scenario_substrate():
    db, conn = open_world(fresh_world("sub"))
    wire(conn)
    from db import post_engine as pe, drama_engine as de
    pid, fort = world_ids(conn)
    set_clock(conn)
    rcid = pe._one(conn,
                   "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->"
                   "(b:LocationNode)<-[:LOCATED_IN]-(c:Character) "
                   "WHERE b.type = 'Structure' AND NOT 'Player' IN c.roles "
                   "AND coalesce(c.is_dead, false) = false "
                   "RETURN c.id LIMIT 1", {"f": fort})[0]

    lid = pe.create_letter(conn, pid, rcid, "A test of the post.",
                           intent="news", origin="player")
    l = pe.load_letter(conn, lid)
    nook = pe.post_nook(conn, fort)
    at = pe._one(conn, "MATCH (i:ItemNode {id: $i})-[:ITEM_AT]->(r) "
                       "RETURN r.id", {"i": lid})
    check("substrate: mint + blob roundtrip + nook",
          l and l["state"] == "queued" and l["body"] == "A test of the post."
          and nook and at and at[0] == nook)

    conn.execute("CREATE (i:ItemNode {id: 'itm_probe', name: 'a token', "
                 "value: 1, bonus: '', blob: ''})")
    conn.execute("MATCH (i:ItemNode {id: 'itm_probe'}), "
                 "(l:LocationNode {id: $l}) CREATE (i)-[:ITEM_AT]->(l)",
                 {"l": nook})
    de._evidence_sweep["last"] = -10**9
    de._sweep_stale_evidence(conn)
    check("substrate: sweep takes itm_, spares ltr_",
          pe._one(conn, "MATCH (i:ItemNode {id: 'itm_probe'}) RETURN i.id")
          is None
          and pe._one(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.id",
                      {"i": lid}) is not None)

    d1 = pe.create_letter(conn, rcid, pid, "d1", origin="drama")
    d2 = pe.create_letter(conn, rcid, pid, "d2", origin="drama")
    i1 = pe.create_letter(conn, rcid, pid, "i1", origin="idle")
    i2 = pe.create_letter(conn, rcid, pid, "i2", origin="idle")
    check("substrate: cap gate (drama and idle defer, player never)",
          bool(d1) and d2 is None and bool(i1) and i2 is None
          and bool(pe.create_letter(conn, pid, rcid, "p2", origin="player")))
    close_world(db, conn)


# ---------------------------------------------------------------------------
# 2. The round
# ---------------------------------------------------------------------------

def _staff_in_room_check(conn, fort, pe):
    """Move a courier's LOCATED_IN to a room beneath a structure of the fort
    and confirm _fort_staff still finds him."""
    from db.household_generator import role_key_of
    cs = [c for c, r in pe._fort_staff(conn, fort)
          if role_key_of(r or []) == "courier"]
    if not cs:
        return False
    room = pe._one(conn,
                   "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->"
                   "(b:LocationNode)-[:CONTAINS]->(r:LocationNode) "
                   "WHERE b.type = 'Structure' AND r.type = 'Room' "
                   "RETURN r.id ORDER BY r.id LIMIT 1", {"f": fort})
    if not room:
        return False
    c = cs[0]
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) "
                 "DELETE r", {"c": c})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                 "CREATE (c)-[:LOCATED_IN]->(l)", {"c": c, "l": room[0]})
    return c in [x for x, _r in pe._fort_staff(conn, fort)]


def scenario_round():
    db, conn = open_world(fresh_world("round"))
    locations = wire(conn)
    from db import post_engine as pe, drama_engine as de
    from db.household_generator import ensure_castle_household, role_key_of
    pid, fort = world_ids(conn)
    set_clock(conn)
    ensure_castle_household(conn, fort)
    now = pe._now_abs(conn)
    roster = de._load_roster(conn, fort)
    steward = member(roster, "steward")
    maid = member(roster, "chambermaid", exclude={steward["cid"]} if steward else ())
    if not steward or not maid:
        check("round: the world has a household to write to", False)
        close_world(db, conn)
        return
    couriers = [c for c, r in pe._fort_staff(conn, fort)
                if role_key_of(r or []) == "courier"]
    check("round: couriers on the roll", len(couriers) >= 1)

    l1 = pe.create_letter(conn, pid, steward["cid"], "To my steward.",
                          intent="request", origin="player")
    pe._round_state["last"] = -10**9
    pe.on_tick(conn, fort, {}, [])
    lt = pe.load_letter(conn, l1)
    # 79addba6 (no canned first-person memories): the receipt is a third-person
    # FACT (post_engine._receive_memory -> idle_engine._write_event_memory,
    # "A letter reached <name>, from <sender>."), no longer "A letter came to
    # my hand" in the steward's voice. Same row, same fact.
    mem = pe._one(conn, "MATCH (c:Character {id: $c})-[:HAS_MEMORY]->"
                        "(m:MemoryNode) WHERE m.subjective_summary CONTAINS "
                        "'A letter reached' RETURN m.id ORDER BY m.id LIMIT 1",
                  {"c": steward["cid"]})
    check("round: oracle hand-delivery + memory + reply due",
          lt["state"] == "delivered_hand" and mem is not None
          and int(lt.get("reply_due_minute") or 0) > 0)

    nook = pe.post_nook(conn, fort)
    l2 = pe.create_letter(conn, steward["cid"], pid, "To my lord.",
                          origin="player")
    pe._round_state["last"] = -10**9
    events = []
    pe.on_tick(conn, fort, {pid: nook}, events)
    # THE DESK (2026-10-19): at the lord's own seat a letter to him lies on his
    # writing desk (no courier hunts him). The in-transit / hand-over path is
    # kept for a lord who is a guest at another keep (and for saved worlds).
    desk = pe.desk_room_of(conn, pid)
    mid = pe.load_letter(conn, l2)
    check("round: a letter at the seat lands on the desk, no courier",
          bool(desk) and mid["state"] == "delivered_room"
          and mid.get("drop_room") == desk)
    info = pe.unread_for(conn, pid)
    check("round: unread_for counts the desk letter",
          info["unread"] >= 1 and info["on_desk"] >= 1
          and info["newest_minute"] > 0)
    got = pe.gather_desk(conn, pid, pe._now_abs(conn))
    held = pe._one(conn, "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->"
                         "(i:ItemNode {id: $i}) RETURN i.id",
                   {"c": pid, "i": l2})
    check("round: gather_desk puts it in his hand, once",
          l2 in got and held is not None
          and pe.load_letter(conn, l2)["state"] == "delivered_hand"
          and pe.gather_desk(conn, pid, pe._now_abs(conn)) == []
          and pe.unread_for(conn, pid)["on_desk"] == 0)
    # The courier-in-person path survives for a hand-over (guest at another keep).
    l2b = pe.create_letter(conn, steward["cid"], pid, "Hand it over.",
                           origin="player")
    handover = []
    pe.deliver_courier_hand(conn, l2b, pid, pe._now_abs(conn), handover)
    check("round: deliver_courier_hand still hands over",
          pe.load_letter(conn, l2b)["state"] == "delivered_hand"
          and handover and "courier finds you" in handover[0])

    l3 = pe.create_letter(conn, steward["cid"], pid, "While away.",
                          origin="player")
    pe._round_state["last"] = -10**9
    pe.on_tick(conn, fort, {}, [])
    lt3 = pe.load_letter(conn, l3)
    pe._round_state["last"] = -10**9
    pe.on_tick(conn, fort, {pid: lt3["drop_room"]}, [])
    check("round: absent player gets a chamber drop and never auto-collects",
          lt3["state"] == "delivered_room"
          and pe.load_letter(conn, l3)["state"] == "delivered_room")

    l4 = pe.create_letter(conn, pid, maid["cid"], "For the maid.",
                          origin="player")
    real = pe._locate_in_fort
    pe._locate_in_fort = lambda *a, **k: None
    pe._round_state["last"] = -10**9
    pe.on_tick(conn, fort, {}, [])
    pe._locate_in_fort = real
    lt4 = pe.load_letter(conn, l4)
    drop = lt4["drop_room"]
    pe._round_state["last"] = -10**9
    pe.on_tick(conn, fort, {maid["cid"]: drop}, [])
    check("round: drop then co-located collect",
          lt4["state"] == "delivered_room"
          and pe.load_letter(conn, l4)["state"] == "collected")

    l5 = pe.create_letter(conn, pid, steward["cid"], "Deputy run.",
                          origin="player")
    real_t = pe._travelling
    pe._travelling = lambda c: set(couriers)
    pe._round_state["last"] = -10**9
    pe.on_tick(conn, fort, {}, [])
    pe._travelling = real_t
    check("round: a deputy walks it while couriers ride",
          pe.load_letter(conn, l5)["state"]
          in ("delivered_hand", "delivered_room"))
    check("round: _fort_staff finds a courier housed LOCATED_IN a room",
          _staff_in_room_check(conn, fort, pe))
    close_world(db, conn)


# ---------------------------------------------------------------------------
# 3. The roads (+ 6. rebind mid-transit)
# ---------------------------------------------------------------------------

def scenario_roads_and_rebind():
    path = fresh_world("roads")
    db, conn = open_world(path)
    locations = wire(conn, with_routes=True)
    from db import post_engine as pe, noble_travel
    from db.household_generator import ensure_castle_household
    import tick_engine
    pid, home = world_ids(conn)
    ensure_castle_household(conn, home)
    set_clock(conn)
    d0 = day_ord(conn)

    remote = None
    from db.travel_routing import RouteEngine
    for cid, _n, _t in noble_travel._rulers():
        fort = pe.place_of_char(conn, cid)
        # A far nook with no rider of its own: the reply must WAIT there for the return rider to scoop it up (a
        # fort with a courier sends its own mail home the same day, and the two riders just pass on the road).
        if fort and fort != home and pe._rider_for(conn, fort, pe._travelling(conn)) is None                 and pe._route_engine.get_route_between(home, fort, mode="mounted").get("success"):
            remote = (cid, fort)
            break
    check("roads: a routable remote ruler exists", remote is not None)
    rcid, rfort = remote

    out_id = pe.create_letter(conn, pid, rcid, "Across the realm.",
                              origin="player")
    back_id = pe.create_letter(conn, rcid, pid, "News from afar.",
                               origin="player")
    pe.daily_pass(conn, d0 + 1, [])
    lt = pe.load_letter(conn, out_id)
    check("roads: rider out, letter in the saddlebag",
          lt["state"] == "in_transit" and lt["courier_cid"]
          and any(j.get("kind") == "post_run"
                  for j in tick_engine._load_journeys()))

    # --- REBIND mid-transit: close the world, reopen, reconfigure ----------
    tick_engine._advance_journeys(300, [])  # partway down the road
    mid = pe.load_letter(conn, out_id)
    close_world(db, conn)
    time.sleep(0.2)
    db, conn = open_world(path)
    locations = wire(conn, with_routes=True)
    from db import post_engine as pe2
    after = pe2.load_letter(conn, out_id)
    check("rebind: in-transit letter survives close/reopen intact",
          after == mid)

    arrived = False
    import tick_engine as te2
    for _ in range(80):
        te2._advance_journeys(1440, [])
        if not any(j.get("kind") == "post_run"
                   for j in te2._load_journeys()):
            arrived = True
            break
    lt = pe2.load_letter(conn, out_id)
    rets = [j for j in te2._load_journeys() if j.get("kind") == "post_return"]
    check("roads: arrival at the far nook + return rider with the mail",
          arrived and lt["state"] == "queued" and lt["from_place"] == rfort
          and rets and back_id in (rets[0].get("letters") or []))

    set_clock(conn, plus_days=2)
    pe2.daily_pass(conn, d0 + 3, [])
    lt = pe2.load_letter(conn, out_id)
    if lt["state"] == "delivered_room":
        set_clock(conn, plus_days=1)
        pe2.daily_pass(conn, d0 + 4, [])
        lt = pe2.load_letter(conn, out_id)
    check("roads: the remote ruler holds the letter",
          lt["state"] in ("delivered_hand", "collected"))

    home_again = False
    for _ in range(80):
        te2._advance_journeys(1440, [])
        if not any(str(j.get("kind", "")).startswith("post_")
                   for j in te2._load_journeys()):
            home_again = True
            break
    back = pe2.load_letter(conn, back_id)
    check("roads: the reply carrier lands the mail at home",
          home_again and back["state"] == "queued"
          and back["from_place"] == home)

    kill_id = pe2.create_letter(conn, pid, rcid, "Ride again.",
                                origin="player")
    pe2.daily_pass(conn, d0 + 5, [])
    k = pe2.load_letter(conn, kill_id)
    if k["state"] == "in_transit":
        conn.execute("MATCH (c:Character {id: $id}) SET c.is_dead = true",
                     {"id": k["courier_cid"]})
        pe2.daily_pass(conn, d0 + 6, [])
        k = pe2.load_letter(conn, kill_id)
    check("roads: a dead courier's satchel requeues at the origin",
          k["state"] == "queued" and not k["courier_cid"])
    close_world(db, conn)


# ---------------------------------------------------------------------------
# 4. Replies
# ---------------------------------------------------------------------------

def scenario_replies():
    db, conn = open_world(fresh_world("replies"))
    locations = wire(conn)
    from db import post_engine as pe, drama_engine as de, idle_engine as ie
    from db.household_generator import ensure_castle_household
    pid, fort = world_ids(conn)
    ensure_castle_household(conn, fort)
    set_clock(conn)
    now = pe._now_abs(conn)
    roster = de._load_roster(conn, fort)
    cook = member(roster, "cook")
    if not cook:
        check("replies: the world has a household to write to", False)
        close_world(db, conn)
        return

    lid = pe.create_letter(conn, pid, cook["cid"], "A feast this week.",
                           intent="request", origin="player")
    lt = pe.load_letter(conn, lid)
    pe._give_item(conn, lid, cook["cid"])
    pe.set_state(conn, lt, "delivered_hand")
    lt["reply_due_minute"] = now
    pe.save_letter(conn, lt)

    answered = False
    for i in range(30):
        set_clock(conn, minutes=600 + (i + 1) * 20)
        ie.pump(conn, fort, locations, roster, pid, [], None)
        if pe.load_letter(conn, lid)["state"] in ("replied", "ignored"):
            answered = True
            break
    reply = next((l for l in pe.all_letters(conn)
                  if l.get("reply_to") == lid), None)
    final = pe.load_letter(conn, lid)
    check("replies: the pump's mail fast-path answers under NO_LLM",
          answered and (final["state"] == "ignored" or (
              reply is not None and reply["recipient_cid"] == pid
              and reply["origin"] == "reply")))

    other = member(roster, "baker", exclude={cook["cid"]})
    if not other:
        check("replies: the world has a second soul to write to", False)
        close_world(db, conn)
        return
    lid2 = pe.create_letter(conn, pid, other["cid"], "Answer swiftly.",
                            intent="summons", origin="player")
    lt2 = pe.load_letter(conn, lid2)
    pe._give_item(conn, lid2, other["cid"])
    pe.set_state(conn, lt2, "delivered_hand")
    lt2["reply_due_minute"] = pe._now_abs(conn) - 800
    pe.save_letter(conn, lt2)
    pe.daily_pass(conn, day_ord(conn) + 1, [])
    check("replies: overdue mail anywhere falls to the daily understudy",
          pe.load_letter(conn, lid2)["state"] in ("replied", "ignored"))
    close_world(db, conn)


# ---------------------------------------------------------------------------
# 5. Drama letters
# ---------------------------------------------------------------------------

def scenario_drama():
    db, conn = open_world(fresh_world("drama"))
    wire(conn)
    from db import post_engine as pe, drama_engine as de
    from db.schedule_model import build_castle_pools
    pid, fort = world_ids(conn)
    set_clock(conn)
    day = datetime.date.fromordinal(day_ord(conn))
    pools = build_castle_pools(conn, fort)
    roster = de._load_roster(conn, fort)
    a = member(roster, "chamberlain")
    b = member(roster, "steward", exclude={a["cid"]} if a else ())
    if not a or not b:
        check("drama: the world has two souls to write between", False)
        close_world(db, conn)
        return

    ev_id = de._create_beat_event(conn, fort, "probe_love", "love_letter",
                                  {"cid": a["cid"], "name": a["name"]},
                                  {"cid": b["cid"], "name": b["name"]},
                                  day, pools)
    row = pe._one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.id, "
                        "e.template_key, e.subject_id, e.target_id, e.state, "
                        "e.juiciness, e.abs_minute, e.duration_min, "
                        "e.rumor_t0, e.is_public, e.room_id, e.room_name, "
                        "e.detail, e.created_date, e.type", {"id": ev_id})
    ev = de._row_to_ev(row)
    de._mint_evidence_item(conn, ev)
    item = ev["detail_obj"]["evidence"].get("item")
    love = pe.load_letter(conn, item) if item else None
    check("drama: the love letter is a real unsigned letter",
          love and not love["signed"] and love["intent"] == "affection"
          and love["drama_ev"] == ev_id)

    de._transfer_evidence_custody(conn, ev, pid)
    love = pe.load_letter(conn, item)
    pe._collect(conn, love, pe._now_abs(conn))
    check("drama: the purloin guard holds",
          pe.load_letter(conn, item)["state"] == "purloined")

    kin_subject = None
    for m in roster:
        if pe._one(conn, "MATCH (c:Character {id: $id})-"
                         "[:IS_PARENT_OF|IS_CHILD_OF|MARRIED_TO]-"
                         "(k:Character) WHERE coalesce(k.is_dead, false) = "
                         "false RETURN k.id LIMIT 1", {"id": m["cid"]}):
            kin_subject = m
            break
    de._create_beat_event(conn, fort, "probe_home", "letter_from_home",
                          {"cid": kin_subject["cid"],
                           "name": kin_subject["name"]}, None, day, pools)
    home_l = next((l for l in pe.all_letters(conn)
                   if l.get("drama_ev") == "probe_home"), None)
    check("drama: the letter from home lands in the subject's hand",
          home_l is not None and home_l["state"] == "delivered_hand"
          and home_l["recipient_cid"] == kin_subject["cid"])

    ord0 = day_ord(conn)
    lucky = next(o for o in range(ord0 + 2, ord0 + 400)
                 if pe._crc(f"afar|{o}") % 100 < 3)
    before = {l["id"] for l in pe.all_letters(conn)}
    pe._word_from_afar(conn, lucky)
    afar = [l for l in pe.all_letters(conn) if l["id"] not in before]
    # NO CANNED BODY (2026-09-23): the unprompted letter is handed to the
    # word door as FACTS from its sender; its drafter writes it in their
    # voice, and under NO_LLM there is no voice — so no letter, never a
    # canned one.
    from db import word as _word
    afar_w = [i for i in _word.debug_state(conn)["items"]
              if i.get("kind") == "afar"]
    check("drama: word from afar is handed to the door, from a known sender",
          len(afar_w) == 1 and afar_w[0].get("scope") == "far"
          and afar_w[0].get("state") == "pending"
          and bool(afar_w[0].get("sender")))
    check("drama: under NO_LLM no canned letter is minted", not afar)
    close_world(db, conn)


# ---------------------------------------------------------------------------
# 7. Equivalence — hourly strides vs day strides converge
# ---------------------------------------------------------------------------

def _drive(tag, stride_min, days=6):
    db, conn = open_world(fresh_world(tag))
    locations = wire(conn, with_routes=True)
    from db import post_engine as pe, noble_travel
    from db.household_generator import ensure_castle_household
    import tick_engine
    pid, home = world_ids(conn)
    ensure_castle_household(conn, home)
    set_clock(conn)
    d0 = day_ord(conn)

    remote = None
    for cid, _n, _t in noble_travel._rulers():
        fort = pe.place_of_char(conn, cid)
        # A far nook with no rider of its own: the reply must WAIT there for the return rider to scoop it up (a
        # fort with a courier sends its own mail home the same day, and the two riders just pass on the road).
        if fort and fort != home and pe._rider_for(conn, fort, pe._travelling(conn)) is None                 and pe._route_engine.get_route_between(home, fort, mode="mounted").get("success"):
            remote = cid
            break
    lid = pe.create_letter(conn, pid, remote, "The same letter.",
                           origin="player")

    minutes_total = days * 1440
    t = 0
    while t < minutes_total:
        step = min(stride_min, minutes_total - t)
        t += step
        # the tick's order: clock, then journeys, then the daily passes
        base = 600 + t
        set_clock(conn, minutes=base % 1440,
                  plus_days=(base // 1440) - ((600 + max(0, t - step)) // 1440))
        tick_engine._advance_journeys(step, [])
        pe.daily_pass(conn, d0 + (600 + t) // 1440, [])
        pe._round_state["last"] = -10**9
        pe.on_tick(conn, home, {}, [])

    # SETTLE: dispatch granularity legitimately differs by stride (a day
    # stride fires its daily pass at day's end), so equivalence is about
    # CONVERGENCE — give both runs road-time until the mail rests.
    settle_day = d0 + (600 + t) // 1440
    for extra in range(1, 25):
        lt = pe.load_letter(conn, lid)
        replies = [l for l in pe.all_letters(conn)
                   if l.get("reply_to") == lid]
        riding = any(str(j.get("kind", "")).startswith("post_")
                     for j in tick_engine._load_journeys())
        orig_done = lt["state"] in ("replied", "ignored", "read")
        reply_done = (not replies) or replies[0]["state"] in (
            "delivered_room", "delivered_hand", "read", "collected",
            "replied", "ignored")
        if orig_done and reply_done and not riding:
            break
        set_clock(conn, plus_days=1)
        tick_engine._advance_journeys(1440, [])
        pe.daily_pass(conn, settle_day + extra, [])

    final = pe.load_letter(conn, lid)
    replies = [l for l in pe.all_letters(conn) if l.get("reply_to") == lid]
    out = (final["state"], final.get("from_place"), bool(replies),
           replies[0]["state"] if replies else None)
    close_world(db, conn)
    return out


def scenario_equivalence():
    hourly = _drive("eq_hourly", 60)
    daily = _drive("eq_daily", 1440)
    print(f"  hourly={hourly}  daily={daily}")
    check("equivalence: settled letter states match across stride patterns",
          hourly == daily)


# ---------------------------------------------------------------------------
# 8. Budget
# ---------------------------------------------------------------------------

def scenario_budget():
    db, conn = open_world(fresh_world("budget"))
    wire(conn)
    from db import post_engine as pe
    pid, fort = world_ids(conn)
    set_clock(conn)
    # warm once, then measure the no-mail early-out
    pe._round_state["last"] = -10**9
    pe.on_tick(conn, fort, {}, [])
    t0 = time.perf_counter()
    for _ in range(10):
        pe._round_state["last"] = -10**9
        pe.on_tick(conn, fort, {}, [])
    per = (time.perf_counter() - t0) / 10 * 1000
    print(f"  warm no-mail round: {per:.1f} ms")
    check("budget: warm no-mail round under 50 ms", per < 50)
    close_world(db, conn)


if __name__ == "__main__":
    for fn in (scenario_substrate, scenario_round, scenario_roads_and_rebind,
               scenario_replies, scenario_drama, scenario_equivalence,
               scenario_budget):
        print(f"--- {fn.__name__} ---")
        try:
            fn()
        except Exception as exc:
            import traceback
            traceback.print_exc()
            check(f"{fn.__name__} crashed: {exc}", False)
    print()
    # run_probes reads THIS line and nothing else, and a failing probe that does
    # not print it is filed as CRASHED — indistinguishable from one that died on
    # import. (A probe that passes without it is fine: the runner falls back to
    # the exit code. It is only failure that needs the signature.)
    print(f"{len(PASSED)} passed, {len(FAILED)} failed")
    print(f"letters probe: {len(PASSED)}/{len(PASSED) + len(FAILED)} "
          f"checks passed"
          + ("" if not FAILED else "  FAILURES: " + "; ".join(FAILED)))
    try:
        shutil.rmtree(WORK_DIR, ignore_errors=True)
    except Exception:
        pass
    sys.exit(1 if FAILED else 0)
