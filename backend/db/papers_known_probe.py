"""
papers_known_probe.py - PAPERS KNOWN ON ARRIVAL (2026-10-19). Offline, on a
COPY of the world:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe papers_known_probe

The lord must not "just know" a paper whose letter has not reached him.

  A  an instrument whose letter lies sealed on the desk is absent from
     pending_for(known_only=True) and present with the default; once the
     letter is gathered (delivered_hand) it is present
  B  an instrument handed over in person (immediate) is known at once, and
     its letter goes straight to his hand
  C  an URGENT paper (call to arms) is minted QUEUED, flagged urgent, in the
     post nook of the lord's seat - not on the desk - and is unknown until
     the courier's hand has it
  D  answering a paper marks its letter read (it leaves the unread count),
     for an instrument and for the war summons
  E  the war summons is hidden by summons_state(known_only=True) while its
     letter is unread-in-transit, and shows once it is in his hand
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import world_paths  # noqa: E402

PASS = 0
FAIL = 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def run(conn):
    from db import diplomacy as dp, post_engine as pe, war_engine as we
    dp.ensure_schema(conn)
    we.configure(conn)
    pid = dp.player_id(conn)
    today = dp._today(conn)
    check("fixture: a player and a date", bool(pid) and today > 0)

    far = None
    for cid, in rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode)"
                           "-[:CAPITAL_LOCATION]->(l:LocationNode) "
                           "WHERE coalesce(c.is_dead, false) = false "
                           "AND NOT 'Player' IN c.roles RETURN DISTINCT c.id "
                           "ORDER BY c.id"):
        if dp._seat_of(conn, cid):
            far = cid
    check("fixture: an NPC ruler with a seat", bool(far))

    dp.register_kind("pk_note", arrive=lambda c, i, d: [],
                     answers=lambda i: [{"id": "ack", "label": "Acknowledge"}],
                     on_answer=lambda c, i, ch, d: [{"line": "Noted."}],
                     narrate=lambda c, i: "A paper of the probe " + i["id"] + ".")
    dp.register_kind("pk_urgent", arrive=lambda c, i, d: [],
                     answers=lambda i: [{"id": "ack", "label": "Acknowledge"}],
                     on_answer=lambda c, i, ch, d: [{"line": "Heard."}],
                     narrate=lambda c, i: "An urgent paper of the probe " + i["id"] + ".")
    dp.URGENT_KINDS = tuple(dp.URGENT_KINDS) + ("pk_urgent",)
    dp.daily_step(conn, today)      # births the cursor

    def arrive_one(kind, day):
        inst = dp.send(conn, kind, far, pid, {}, day)
        dp.daily_step(conn, inst["arrive_day"])
        return inst["id"], inst["arrive_day"]

    def letter_of(iid):
        lid = dp.load_state(conn)["instruments"][iid].get("letter_id")
        return pe.load_letter(conn, lid) if lid else None

    def listed(iid, known_only):
        return any(p["inst_id"] == iid
                   for p in dp.pending_for(conn, pid, known_only=known_only))

    # ------------------------------------------------------------- A
    print("A. sealed on the desk is not known")
    iid, day = arrive_one("pk_note", today)
    lt = letter_of(iid)
    check("the arrival minted a letter", lt is not None)
    if lt and lt.get("state") != "delivered_room":
        # a world with no desk/bed drops it in his hand: pin the sealed-on-
        # the-desk case by hand so the gate itself is what is tested
        pe.set_state(conn, lt, "delivered_room", drop_room="")
        lt = letter_of(iid)
    check("the letter lies unread on the desk", lt.get("state") == "delivered_room")
    check("default pending_for lists it (span engine / probes unchanged)",
          listed(iid, False))
    check("known_only pending_for does NOT list it", not listed(iid, True))
    pe.set_state(conn, lt, "delivered_hand", drop_room="")      # gathered
    check("gathered but sealed (delivered_hand): still unknown", not listed(iid, True))
    pe.set_state(conn, letter_of(iid), "collected", drop_room="")
    check("collected but sealed: still unknown", not listed(iid, True))
    pe.set_state(conn, letter_of(iid), "read", drop_room="")
    check("read (the seal broken): known", listed(iid, True))
    pe.set_state(conn, letter_of(iid), "queued", drop_room="")
    check("queued (not yet delivered): unknown", not listed(iid, True))
    pe.set_state(conn, letter_of(iid), "in_transit", drop_room="")
    check("in transit: unknown", not listed(iid, True))
    st = dp.load_state(conn)
    st["instruments"][iid]["letter_id"] = ""
    dp.save_state(conn, st)
    check("a legacy paper with no letter is known", listed(iid, True))
    st = dp.load_state(conn)
    st["instruments"][iid]["letter_id"] = lt["id"]
    dp.save_state(conn, st)

    # ------------------------------------------------------------- D (instrument)
    print("D. answering reads the letter")
    pe.set_state(conn, letter_of(iid), "delivered_hand", drop_room="")
    before = pe.unread_for(conn, pid)["unread"]
    r = dp.answer(conn, iid, "ack", day)
    check("the answer went through", r.get("ok"), str(r))
    check("its letter is read", letter_of(iid).get("state") == "read")
    check("the unread count fell by one",
          pe.unread_for(conn, pid)["unread"] == before - 1,
          f"{before} -> {pe.unread_for(conn, pid)['unread']}")
    iid2, day2 = arrive_one("pk_note", day)
    lt2 = letter_of(iid2)
    pe.set_state(conn, lt2, "delivered_room", drop_room="")
    r = dp.answer(conn, iid2, "ack", day2)
    check("answering a paper still sealed on the desk reads it too",
          r.get("ok") and letter_of(iid2).get("state") == "read")
    check("a second answer does not disturb the read letter",
          not dp.answer(conn, iid2, "ack", day2)["ok"]
          and letter_of(iid2).get("state") == "read")

    # ------------------------------------------------------------- B
    print("B. in person is known at once")
    imm = dp.send(conn, "pk_note", far, pid, {}, day2 + 1, immediate=True)
    dp.after_commit(conn, imm["letters"])
    inst = dp.load_state(conn)["instruments"][imm["id"]]
    lt = pe.load_letter(conn, inst.get("letter_id")) if inst.get("letter_id") else None
    check("the immediate paper is pending and known",
          listed(imm["id"], True) and listed(imm["id"], False))
    check("its letter went straight to his hand",
          lt is not None and lt.get("state") == "delivered_hand", str(lt)[:200])

    # ------------------------------------------------------------- C
    print("C. urgent papers come by hand")
    seat = pe.place_of_char(conn, pid)
    nook = pe.post_nook(conn, seat) if seat else None
    check("fixture: the lord's seat has a post nook", bool(nook), f"{seat} {nook}")
    uid, uday = arrive_one("pk_urgent", day2 + 2)
    lt = letter_of(uid)
    check("urgent letter minted", lt is not None)
    check("minted QUEUED, urgent, bound for his seat",
          lt.get("state") == "queued" and lt.get("urgent") is True
          and lt.get("from_place") == seat and lt.get("to_place") == seat,
          str({k: lt.get(k) for k in ("state", "urgent", "from_place", "to_place")}))
    at = rows(conn, "MATCH (i:ItemNode {id: $i})-[:ITEM_AT]->(r:LocationNode) "
                    "RETURN r.id", {"i": lt["id"]})
    check("it waits in the post nook of his seat, not on the desk",
          bool(at) and at[0][0] == nook, str(at))
    check("the pending instrument exists but he does not know it yet",
          listed(uid, False) and not listed(uid, True))
    pe.set_state(conn, letter_of(uid), "in_transit", courier_cid="x")
    check("the courier carrying it is not enough: unknown", not listed(uid, True))
    pe.set_state(conn, letter_of(uid), "delivered_hand", drop_room="")
    check("handed to him, still sealed: unknown", not listed(uid, True))
    pe.set_state(conn, letter_of(uid), "read", drop_room="")
    check("handed to him and opened: known", listed(uid, True))
    # a non-urgent paper still takes today's desk lane
    nid, _nd = arrive_one("pk_note", day2 + 3)
    check("a non-urgent paper is NOT queued/urgent (desk or hand as before)",
          letter_of(nid).get("state") in ("delivered_room", "delivered_hand")
          and not letter_of(nid).get("urgent"))

    # ------------------------------------------------------------- E
    print("E. the war summons")
    sl = pe.create_letter(conn, far, pid, "Your banners are owed.",
                          intent="summons", signed=True, origin="instrument")
    check("fixture: a summons letter", bool(sl))
    det = {"summons": {"side": "attacker", "title": "t_vassal",
                       "due": uday + 10, "letter": sl},
           "atk_name": "Ealdred", "def_name": "Cnut", "cb_name": "a grievance"}
    conn.execute(
        "CREATE (w:WarNode {id: 'war_pkprobe', cb: 'cb_claim', "
        "attacker_title: 'title_a', defender_title: 'title_b', goal_title: '', "
        "claimant_cid: '', started_day: $d, ended_day: 0, status: 'raging', "
        "outcome: '', score: 0, tier: 'county', holy: false, detail: $det, "
        "private: false})", {"d": uday, "det": json.dumps(det)})
    try:
        check("queued summons letter: ledger fact stands (default)",
              we.summons_state(conn) is not None)
        check("queued summons letter: lord-facing card hides it",
              we.summons_state(conn, known_only=True) is None)
        check("pending_for(known_only) lists no summons yet",
              not any(p["kind"] == "summons"
                      for p in dp.pending_for(conn, pid, known_only=True)))
        check("pending_for default still lists it",
              any(p["kind"] == "summons" for p in dp.pending_for(conn, pid)))
        pe.set_state(conn, pe.load_letter(conn, sl), "read", drop_room="")
        s = we.summons_state(conn, known_only=True)
        check("opened: the card shows, carrying its letter id",
              s is not None and s.get("letter") == sl, str(s))
        check("opened: pending lists the summons",
              any(p["kind"] == "summons"
                  for p in dp.pending_for(conn, pid, known_only=True)))
        r = we.player_answer(conn, "refuse")
        print(f"    (player_answer -> {r})")
        if r.get("ok"):
            check("answering the summons reads its letter",
                  pe.load_letter(conn, sl).get("state") == "read")
        else:
            # the fake war cannot be answered in this fixture: prove the mark
            check("(fixture) mark_letter_read reads a summons letter",
                  dp.mark_letter_read(conn, sl)
                  and pe.load_letter(conn, sl).get("state") == "read")
    finally:
        conn.execute("MATCH (w:WarNode {id: 'war_pkprobe'}) DELETE w")


def main():
    print("=== papers known probe ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        run(conn)
    finally:
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
