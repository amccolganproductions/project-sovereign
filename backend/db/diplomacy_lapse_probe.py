"""
diplomacy_lapse_probe.py - instruments the lord lets lie (Matters P0, A1.5 and
A2.1-A2.3). Offline, on a COPY of the world:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe diplomacy_lapse_probe

  A  a match ask lapses on its own day mid-month (day 91, not the 1st), is told
     once, and a repeated daily step tells nothing twice
  B  an alliance offer asked of the lord lapses at 90 days, told once
  C  a call to arms lapses at 45 days, the caller's regard is cut ONCE, the
     lord is told ("will not forget it"), and a repeat sweep does nothing
  D  a peace offer whose war ended by other means is absent from pending_for at
     once, and the daily step voids it with reason war_over, no tiding; an
     offer for a live war is left alone
"""
import datetime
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
from db.alliance_probe import Fix, opinion, set_today  # noqa: E402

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


def plant(conn, dp, al, ma, day):
    """Park both month cursors on `day`'s month: no AI month fires mid-probe."""
    dp.match_state(conn, month=ma._month_key(day))
    st = al.load_state(conn)
    st["month"] = al.month_key(day)
    al.save_state(conn, st)


def put(conn, dp, iid, kind, frm, to, payload, arrived, state="arrived"):
    st = dp.load_state(conn)
    st["instruments"][iid] = {
        "id": iid, "kind": kind, "from_cid": frm, "from_title": "",
        "to_cid": to, "to_title": "", "payload": payload, "sent_day": arrived - 2,
        "arrive_day": arrived, "state": state, "answer": None, "reply_of": None,
        "letter_id": "", "arrived_day": arrived, "safe_conduct": True}
    if iid not in st["pending"]:
        st["pending"].append(iid)
    dp.save_state(conn, st)


def run(conn):
    from db import matches as ma
    from db import finance_engine as fe
    F = Fix(conn)
    al, dp, we = F.al, F.dp, F.we
    check("fixture: the lord alone and five other independent realms", F.ok)
    if not F.ok:
        return
    pid, B = F.pid, F.B
    yr = datetime.date.fromordinal(F.d0).year + 1

    def told(st):
        return list(st.get("tidings", []))

    # ---------------------------------------------------------------- A
    print("A. a match ask lapses on its own day")
    a0 = datetime.date(yr, 1, 10).toordinal()
    put(conn, dp, "probe_match", ma.MATCH_OFFER, F.r[B], pid,
        {"ask": True, "ours": "x", "theirs": "y"}, a0)
    fs = {}
    day = a0 + ma.ASK_EXPIRE_DAYS
    set_today(conn, day)
    plant(conn, dp, al, ma, day)
    ma.daily_step(conn, fs, day)
    check("day 90: still waiting", dp.load_state(conn)["instruments"]
          ["probe_match"]["state"] == "arrived" and not told(fs))
    day += 1
    check("(day 91 is mid-month, not a rollover)",
          datetime.date.fromordinal(day).day != 1, str(datetime.date.fromordinal(day)))
    set_today(conn, day)
    ma.daily_step(conn, fs, day)
    i = dp.load_state(conn)["instruments"]["probe_match"]
    check("day 91: voided 'unanswered', off the pending list",
          i["state"] == "void" and i["void_why"] == "unanswered"
          and "probe_match" not in dp.load_state(conn)["pending"], str(i))
    check("... told once, in fixed narration",
          len(told(fs)) == 1 and "lapsed unanswered" in fs["tidings"][0]
          and "match" in fs["tidings"][0], str(fs))
    ma.daily_step(conn, fs, day)
    ma.daily_step(conn, fs, day + 1)
    check("a repeated daily step tells nothing twice", len(told(fs)) == 1, str(fs))
    put(conn, dp, "probe_match2", ma.MATCH_OFFER, F.r[B], pid,
        {"ask": True}, day - ma.ASK_EXPIRE_DAYS - 1)
    ma.daily_step(conn, None, day)
    check("with no state handed in, the tiding goes to finance_state",
          any("lapsed unanswered" in x for x in fe._load_state(conn).get("tidings", [])))

    # ---------------------------------------------------------------- B
    print("B. an alliance offer lapses at 90 days")
    b0 = datetime.date(yr, 2, 3).toordinal()
    put(conn, dp, "probe_offer", "alliance_offer", F.r[B], pid,
        {"ask": True, "ta": B, "tb": F.A}, b0)
    fs = {}
    day = b0 + al.OFFER_EXPIRE_DAYS
    set_today(conn, day)
    plant(conn, dp, al, ma, day)
    al.daily(conn, day)
    ma.daily_step(conn, fs, day)
    check("day 90: still waiting", dp.load_state(conn)["instruments"]
          ["probe_offer"]["state"] == "arrived" and not told(fs))
    day += 1
    set_today(conn, day)
    al.daily(conn, day)
    ma.daily_step(conn, fs, day)
    i = dp.load_state(conn)["instruments"]["probe_offer"]
    check("day 91: voided, off pending", i["state"] == "void"
          and "probe_offer" not in dp.load_state(conn)["pending"], str(i))
    check("... told once ('offer of alliance lapsed unanswered')",
          len(told(fs)) == 1
          and "offer of alliance lapsed unanswered" in fs["tidings"][0], str(fs))
    for k in (1, 2):
        al.daily(conn, day + k)
        ma.daily_step(conn, fs, day + k)
    check("repeat steps tell nothing twice", len(told(fs)) == 1, str(fs))

    # ---------------------------------------------------------------- C
    print("C. a call lapses at 45 days")
    set_today(conn, F.d0)
    F.pact(B, F.A)
    wl = F.war(B, F.F)
    mine = [c for c in F.calls().values() if c["war_id"] == wl["id"]
            and c["ally_top"] == F.A]
    check("(an AI leader's war calls the lord)", len(mine) == 1 and mine[0]["inst_id"])
    F.muster(wl)
    F.arrive(mine[0]["inst_id"])
    cid = mine[0]["id"]
    call = F.calls()[cid]
    check("(the call is asked)", call["state"] == "asked", str(call))
    done = int(call["done_day"])
    op0 = opinion(conn, F.r[B], pid)
    fs = {}
    day = done + al.CALL_WAIT_DAYS
    set_today(conn, day)
    plant(conn, dp, al, ma, day)
    al.daily(conn, day)
    ma.daily_step(conn, fs, day)
    check("day 45: still asked, no word", F.calls()[cid]["state"] == "asked"
          and not told(fs))
    day += 1
    set_today(conn, day)
    al.daily(conn, day)
    ma.daily_step(conn, fs, day)
    check("day 46: lapsed", F.calls()[cid]["state"] == "lapsed")
    check("... the caller's regard fell once (SILENT_OPINION)",
          opinion(conn, F.r[B], pid) == max(-100, op0 + we.SILENT_OPINION),
          f"{op0} -> {opinion(conn, F.r[B], pid)}")
    check("... the lord is told, with the cost",
          len(told(fs)) == 1 and "call to arms lapsed unanswered" in fs["tidings"][0]
          and "will not forget it" in fs["tidings"][0], str(fs))
    op1 = opinion(conn, F.r[B], pid)
    for k in (1, 2):
        al.daily(conn, day + k)
        ma.daily_step(conn, fs, day + k)
    check("repeat steps: opinion and tidings unchanged",
          opinion(conn, F.r[B], pid) == op1 and len(told(fs)) == 1, str(fs))
    F.end(wl)

    # ---------------------------------------------------------------- D
    print("D. a peace offer whose war ended")
    set_today(conn, F.d0)
    w1 = F.war(F.B, F.F)
    w2 = F.war(F.C, F.D)
    base = max(F.now(), dp.load_state(conn)["cursor"]) + 1
    for n, w in (("probe_peace1", w1), ("probe_peace2", w2)):
        put(conn, dp, n, "peace_offer", F.r[F.B], pid,
            {"ask": True, "war_id": w["id"], "winner_side": "attacker",
             "sender_side": "attacker", "basket": [], "mode": "terms"}, base)

    def ids():
        return [p["inst_id"] for p in dp.pending_for(conn, pid)]
    check("(both offers show while both wars are live)",
          "probe_peace1" in ids() and "probe_peace2" in ids(), str(ids()))
    F.end(w1)
    check("pending_for skips the offer of the ended war at once",
          "probe_peace1" not in ids() and "probe_peace2" in ids(), str(ids()))
    fs = {}
    day = base + 1
    set_today(conn, day)
    dp.daily_step(conn, day)
    st = dp.load_state(conn)
    i1, i2 = st["instruments"]["probe_peace1"], st["instruments"]["probe_peace2"]
    check("the daily step voids it with reason war_over, off pending",
          i1["state"] == "void" and i1["void_why"] == "war_over"
          and "probe_peace1" not in st["pending"], str(i1))
    check("the offer of the live war is untouched",
          i2["state"] == "arrived" and "probe_peace2" in st["pending"], str(i2))
    ma.daily_step(conn, fs, day)
    check("no tiding for it", not told(fs), str(fs))
    F.end(w2)


def main():
    print("=== diplomacy lapse probe ===")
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
