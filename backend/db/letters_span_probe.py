"""Letters-span probe (bf1104 WP-D): castle residents write to the lord through a
Span, news is never told to someone it is about, the lord's desk may be in his solar.

  1. SPAN MAIL    - on a Span day step (needs.SPAN_SUSPEND) a castle resident's due
                    letter is answered (the understudy marker under NO_LLM); on a
                    normal tick the same resident is left to the idle engine's mail
                    lane (it walks her to her desk); and no second reply is written.
  2. TELLABLE     - a deed whose cast holds the recipient (victim) is not tellable to
                    them (justice_api.tellable_deeds, GET /api/letters/tellable?to_cid=),
                    but is to a stranger.
  3. DESK         - desk_room_of picks a study, then a solar, then any room with a desk.

Runs on a world copy (the runner sets SOVEREIGN_WORLD_DIR):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe letters_span_probe
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use the runner "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402  - boots the world copy exactly as uvicorn would
from db import (  # noqa: E402
    deeds, drama_engine as de, needs, post_engine as pe,
)
from db.household_generator import ensure_castle_household  # noqa: E402

conn = main.conn
fails = []
TOTAL = 0


def check(label, ok, detail=""):
    global TOTAL
    TOTAL += 1
    print(f"  [{'PASS' if ok else 'FAIL'}] {label}" + (f" ({detail})" if detail else ""))
    if not ok:
        fails.append(label)


pid = pe._one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")[0]
fort = pe.place_of_char(conn, pid)
ensure_castle_household(conn, fort)
conn.execute("MATCH (g:GameState) SET g.current_time = 600")
roster = de._load_roster(conn, fort)
de.BUBBLE_FORT['id'] = fort  # the bubble is set each tick; the probe's tick is this
today = pe._now_abs(conn) // 1440


# --- 1. span mail ----------------------------------------------------------
_n = [0]


def _due_letter(rcid, body, overdue_min):
    # letter ids are clock-keyed: a distinct minute per mint
    _n[0] += 1
    conn.execute("MATCH (g:GameState) SET g.current_time = $t", {"t": 600 + _n[0]})
    lid = pe.create_letter(conn, pid, rcid, body, intent="request", origin="player")
    lt = pe.load_letter(conn, lid)
    pe._give_item(conn, lid, rcid)
    pe.set_state(conn, lt, "delivered_hand")
    lt["reply_due_minute"] = pe._now_abs(conn) - overdue_min
    pe.save_letter(conn, lt)
    return lid


def _replies_to(lid):
    return [l for l in pe.all_letters(conn) if l.get("reply_to") == lid]


cands = []
for m in (roster.values() if isinstance(roster, dict) else roster):
    cid = m.get("cid") if isinstance(m, dict) else None
    if cid and cid != pid and pe.place_of_char(conn, cid) == pe._bubble_fort():
        cands.append(cid)
cands = sorted(set(cands))
check("the world has castle residents in the bubble", len(cands) >= 1)
if cands:
    rcid = cands[0]
    lid = _due_letter(rcid, "A word for you.", 60)  # due an hour ago, inside the window
    now = pe._now_abs(conn)
    needs.SPAN_SUSPEND = False
    pe._remote_replies(conn, today, now)
    check("normal tick: a due castle resident is left to the idle lane",
          pe.load_letter(conn, lid)["state"] == "delivered_hand" and not _replies_to(lid))
    needs.SPAN_SUSPEND = True
    try:
        pe._remote_replies(conn, today, now)
        st1 = pe.load_letter(conn, lid)["state"]
        n1 = len(_replies_to(lid))
        check("span day step: the castle resident's letter is answered",
              st1 in ("replied", "ignored") and (st1 == "ignored" or n1 == 1),
              f"{st1}/{n1}")
        pe._remote_replies(conn, today, now)
        check("span day step again: no second reply", len(_replies_to(lid)) == n1)
        # a backlog: more letters than the normal daily budget
        extra = cands[1:6]
        lids = [_due_letter(c, "Another word.", 60) for c in extra]
        now = pe._now_abs(conn)
        pe._remote_replies(conn, today, now)
        done = [pe.load_letter(conn, x)["state"] in ("replied", "ignored") for x in lids]
        check("span: several castle letters answered in one day step", all(done),
              f"{sum(done)}/{len(done)}")
    finally:
        needs.SPAN_SUSPEND = False
    held = pe.load_letter(conn, lid)
    check("an answered letter no longer reads as held mail (idle turn skips it)",
          held["state"] not in ("delivered_hand", "collected"))

# --- 2. tellable -----------------------------------------------------------
npcs = [r[0] for r in pe._rows(
    conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
          "AND NOT 'Player' IN c.roles RETURN c.id ORDER BY c.id")][:6]
if len(npcs) >= 4:
    D, V, X = npcs[1], npcs[2], npcs[3]
    now = pe._now_abs(conn)
    did = deeds.record(conn, "officer_dismissed", D, victim_id=V, fort_id=fort,
                       county_id="", minute=now - 30, deed_id="ls_d1",
                       teach_doers=False)
    deeds.learn(conn, pid, did, "saw", now - 10, feel=False, queue=False)
    import justice_api
    from db import name_knowledge as _nk
    # bf1104c W3: a deed whose people he cannot name is not tellable; he names these two
    for _c in (D, V):
        conn.execute("MATCH (a:Character {id: $p})-[r:KNOWS_NAME]->(b:Character {id: $c}) "
                     "DELETE r", {"p": pid, "c": _c})
    check("tellable: a deed of two he cannot name is not listed",
          did not in {r["deed_id"] for r in justice_api.tellable_deeds(conn, pid)})
    for _c in (D, V):
        _nk.ensure_knows_name(conn, pid, _c, "probe", 0)

    def ids(to):
        return {r["deed_id"] for r in justice_api.tellable_deeds(conn, pid, [to])}

    check("tellable: not to the victim of the deed", did not in ids(V))
    check("tellable: not to its doer", did not in ids(D))
    check("tellable: to a stranger", did in ids(X))
    check("tellable: with no listener the deed is listed",
          did in {r["deed_id"] for r in justice_api.tellable_deeds(conn, pid)})
    import post_api

    def got(to):
        return {r["deed_id"] for r in post_api.letters_tellable(to)["deeds"]}

    try:
        check("GET /api/letters/tellable?to_cid= filters the same way",
              did not in got(V) and did in got(X) and did in got(""))
    except Exception as exc:
        check(f"letters_tellable endpoint crashed: {exc}", False)
else:
    check("the world has four souls for the tellable check", False)

# --- 3. desk ---------------------------------------------------------------
seat = pe.place_of_char(conn, pid)
rooms = []
for rid, blob in pe._rows(
        conn, "MATCH (p:LocationNode {id: $p})-[:CONTAINS]->(b:LocationNode)-[:CONTAINS]->"
              "(rm:LocationNode) WHERE b.type = 'Structure' AND rm.type = 'Room' "
              "RETURN rm.id, rm.blob ORDER BY rm.id", {"p": seat}):
    try:
        role = json.loads(blob).get("room_role") if blob else None
    except (TypeError, ValueError):
        role = None
    rooms.append((rid, role))
real_has, real_bed = pe._room_has_desk, pe._bed_of
try:
    pe._bed_of = lambda c, p: None
    if rooms:
        any_room = rooms[0][0]
        pe._room_has_desk = lambda c, r: r == any_room
        check("desk: any room of the seat with a desk is found",
              pe.desk_room_of(conn, pid) == any_room)
        solar = next((r for r, ro in rooms if ro == "solar"), None)
        study = next((r for r, ro in rooms if ro == "study"), None)
        if solar:
            every = {r for r, _ in rooms}
            pe._room_has_desk = lambda c, r: r in every
            check("desk: study first, then the solar, over any other room",
                  pe.desk_room_of(conn, pid) == (study or solar))
            pe._room_has_desk = lambda c, r: r == solar
            check("desk: a desk in the solar is the lord's desk",
                  pe.desk_room_of(conn, pid) == solar)
        else:
            check("desk: (this world has no solar; solar rank not exercised)", True)
    else:
        check("the seat has rooms", False)
finally:
    pe._room_has_desk, pe._bed_of = real_has, real_bed

print(f"letters span probe: {TOTAL - len(fails)}/{TOTAL} checks passed"
      + ("" if not fails else "  FAILURES: " + "; ".join(fails)))
sys.exit(1 if fails else 0)
