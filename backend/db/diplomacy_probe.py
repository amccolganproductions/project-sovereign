"""
diplomacy_probe.py - the diplomacy courier spine (db/diplomacy.py,
backend/statecraft_api.py). Offline, on a COPY of the world:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe diplomacy_probe

  A  courier_days: >= 1, grows with distance, closed borders do not touch it
  B  a notice from an NPC ruler arrives on exactly arrive_day, joins pending,
     is answered once (a second answer refused), a bad choice refused
  C  a replayed earlier day is a no-op
  D  letters mint post-commit: a rolled-back send leaves no letter
  E  the war summons appears in pending through the adapter
  F  /api/letters/book and /api/statecraft/pending return the documented shapes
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


def letters_of(conn):
    from db import post_engine as pe
    return {l["id"]: l for l in pe.all_letters(conn)}


def run(conn):
    from db import diplomacy as dp, post_engine as pe, travel_model, war_engine as we
    import statecraft_api as sa
    import war_api
    dp.ensure_schema(conn)
    we.configure(conn)
    war_api.configure(conn)
    sa.configure(conn)

    pid = dp.player_id(conn)
    today = dp._today(conn)
    check("fixture: a player and a date", bool(pid) and today > 0)

    # Rulers with a seat, by straight-line distance from the player's place.
    seated = []
    for cid, tid in rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode)"
                               "-[:CAPITAL_LOCATION]->(l:LocationNode) "
                               "WHERE coalesce(c.is_dead, false) = false "
                               "AND NOT 'Player' IN c.roles "
                               "RETURN c.id, t.id ORDER BY c.id, t.id"):
        seat = dp._seat_of(conn, cid)
        xy = dp._xy(conn, seat) if seat else None
        if xy and cid not in [s[0] for s in seated]:
            seated.append((cid, tid, seat, xy))
    check("fixture: NPC rulers with seats", len(seated) >= 3, str(len(seated)))
    me = dp.where_is(conn, pid)
    check("where_is(player) answers a place", bool(me), str(me))
    mxy = dp._xy(conn, me) or (0.0, 0.0)
    seated.sort(key=lambda s: ((s[3][0] - mxy[0]) ** 2 + (s[3][1] - mxy[1]) ** 2, s[0]))
    near, far = seated[0], seated[-1]

    # ------------------------------------------------------------- A
    print("A. courier_days")
    d_near = dp.courier_days(conn, me, near[2])
    d_far = dp.courier_days(conn, me, far[2])
    check("courier_days >= 1", d_near >= 1 and d_far >= 1, f"{d_near} {d_far}")
    check("same place is one day", dp.courier_days(conn, near[2], near[2]) == 1)
    check("grows with distance (nearest <= farthest, farthest > 1)",
          d_near <= d_far and d_far > 1, f"{d_near} {d_far}")
    check("where_is(ruler) is his seat", dp.where_is(conn, near[0]) == near[2])

    # ------------------------------------------------------------- B
    print("A2. letters mint post-commit (a rolled-back send, first - the blob is small)")
    before = set(letters_of(conn))
    before_state = json.dumps(dp.load_state(conn), sort_keys=True)
    conn.execute("BEGIN TRANSACTION")
    rolled = dp.send(conn, "notice", pid, near[0], {"about": "the near march"},
                     today, to_title=near[1])
    conn.execute("ROLLBACK")
    check("the send returned its descriptors, minted nothing",
          rolled["letters"] and set(letters_of(conn)) == before)
    check("a rolled-back send leaves no instrument",
          json.dumps(dp.load_state(conn), sort_keys=True) == before_state
          and rolled["id"] not in dp.load_state(conn)["instruments"])

    print("B. a notice arrives on its day")
    dp.register_kind(
        "notice",
        arrive=lambda c, inst, day: [],
        answers=lambda inst: [{"id": "ack", "label": "Acknowledge"},
                              {"id": "spurn", "label": "Spurn"}],
        on_answer=lambda c, inst, choice, day: [
            {"line": f"The notice is {choice}ed."}],
        narrate=lambda c, inst: "A notice from the court of " + str(
            (inst["payload"] or {}).get("about", "a foreign lord")) + ".")
    dp.daily_step(conn, today)     # births the cursor
    # safe-conduct: every border closed, the notice rides all the same
    travel_model.set_stance_provider(lambda a, b, s: "closed")
    try:
        check("the stance provider says closed",
              travel_model.realm_stance("a", "b", "s") == "closed")
        inst = dp.send(conn, "notice", far[0], pid, {"about": "the far march"},
                       today, from_title=far[1])
        check("courier_days ignores a closed border",
              dp.courier_days(conn, far[2], me) >= 1)
    finally:
        travel_model.set_stance_provider(None)
    check("send returns the inst, riding, safe-conducted",
          inst["state"] == "riding" and inst["safe_conduct"] is True
          and inst["id"].startswith("ins_"), str(inst)[:200])
    arrive = inst["arrive_day"]
    check("arrive_day = sent_day + courier_days",
          arrive == today + dp.courier_days(conn, far[2], me), str(arrive))
    check("the id is deterministic",
          inst["id"] == f"ins_{dp._crc(f'notice|{far[0]}|{pid}|{today}|0'):08x}")
    check("a riding notice sits in no pending list",
          not any(p["inst_id"] == inst["id"] for p in dp.pending_for(conn, pid)))
    before = set(letters_of(conn))
    dp.daily_step(conn, arrive - 1)
    st = dp.load_state(conn)
    check("not arrived the day before",
          st["instruments"][inst["id"]]["state"] == "riding"
          and inst["id"] not in st["pending"])
    check("no letter before arrival", set(letters_of(conn)) == before)
    dp.daily_step(conn, arrive)
    st = dp.load_state(conn)
    got = st["instruments"][inst["id"]]
    check("arrived on exactly arrive_day",
          got["state"] == "arrived" and got["arrived_day"] == arrive, str(got))
    check("joined pending", inst["id"] in st["pending"])
    new = set(letters_of(conn)) - before
    lt = letters_of(conn)[next(iter(new))] if len(new) == 1 else {}
    check("one letter minted post-arrival, carrying the instrument",
          len(new) == 1 and lt.get("instrument_id") == inst["id"]
          and lt.get("recipient_cid") == pid
          and lt.get("state") in ("delivered_room", "delivered_hand"), str(lt)[:200])
    check("the instrument remembers its letter", got["letter_id"] in new)
    pend = dp.pending_for(conn, pid)
    mine = [p for p in pend if p["inst_id"] == inst["id"]]
    check("pending_for shape",
          len(mine) == 1 and {"inst_id", "kind", "from_name", "from_title_name",
                              "arrived_day", "line", "answers"} <= set(mine[0])
          and mine[0]["kind"] == "notice" and mine[0]["arrived_day"] == arrive
          and [a["id"] for a in mine[0]["answers"]] == ["ack", "spurn"]
          and mine[0]["line"].startswith("A notice from the court"), str(mine)[:300])
    r = dp.answer(conn, inst["id"], "bogus", arrive)
    check("a choice outside answers() is refused", not r["ok"], str(r))
    r = dp.answer(conn, inst["id"], "ack", arrive)
    check("answered once", r["ok"] and r["lines"] == ["The notice is acked."]
          or (r["ok"] and r["answer"] == "ack"), str(r))
    r2 = dp.answer(conn, inst["id"], "spurn", arrive)
    st = dp.load_state(conn)
    check("a second answer is refused", not r2["ok"], str(r2))
    check("answered, out of pending, answer kept",
          st["instruments"][inst["id"]]["state"] == "answered"
          and st["instruments"][inst["id"]]["answer"] == "ack"
          and inst["id"] not in st["pending"])

    # ------------------------------------------------------------- C
    print("C. replay is a no-op")
    snap = json.dumps(dp.load_state(conn), sort_keys=True)
    out = dp.daily_step(conn, arrive - 1) + dp.daily_step(conn, arrive)
    check("replayed days change nothing",
          out == [] and json.dumps(dp.load_state(conn), sort_keys=True) == snap)
    check("the cursor is monotonic", dp.load_state(conn)["cursor"] == arrive)

    # ------------------------------------------------------------- D
    print("D. his own copy, immediate")
    print("D. letters mint post-commit")
    before = set(letters_of(conn))
    sent = dp.send(conn, "notice", pid, near[0], {"about": "the near march"},
                   arrive, to_title=near[1])
    check("a committed send mints nothing until after_commit",
          set(letters_of(conn)) == before)
    ids = dp.after_commit(conn, sent["letters"])
    lt = letters_of(conn).get(ids[0]) if ids else {}
    check("after_commit mints his own copy, terminal, never queued for the post",
          len(ids) == 1 and lt.get("instrument_id") == sent["id"]
          and lt.get("sender_cid") == pid and lt.get("state") == "read", str(lt)[:200])
    check("his own notice rides (not pending, not arrived)",
          dp.load_state(conn)["instruments"][sent["id"]]["state"] == "riding")
    imm = dp.send(conn, "notice", far[0], pid, {"about": "in person"}, arrive,
                  immediate=True)
    check("immediate arrives today and is pending",
          imm["arrive_day"] == arrive and imm["state"] == "arrived"
          and imm["id"] in dp.load_state(conn)["pending"]
          and dp.load_state(conn)["instruments"][imm["id"]]["state"] == "arrived")
    dp.after_commit(conn, imm["letters"])

    # ------------------------------------------------------------- E
    print("E. the summons adapter")
    check("no summons, none in pending",
          not any(p["kind"] == "summons" for p in dp.pending_for(conn, pid)))
    det = {"summons": {"side": "attacker", "title": "t_vassal",
                       "due": arrive + 10, "letter": ""},
           "atk_name": "Ealdred", "def_name": "Cnut", "cb_name": "a grievance"}
    conn.execute(
        "CREATE (w:WarNode {id: 'war_dipprobe', cb: 'cb_claim', "
        "attacker_title: 'title_a', defender_title: 'title_b', goal_title: '', "
        "claimant_cid: '', started_day: $d, ended_day: 0, status: 'raging', "
        "outcome: '', score: 0, tier: 'county', holy: false, detail: $det, "
        "private: false})", {"d": arrive, "det": json.dumps(det)})
    s = [p for p in dp.pending_for(conn, pid) if p["kind"] == "summons"]
    check("the live summons is listed with its existing answer ids",
          len(s) == 1 and s[0]["inst_id"] == "summons:war_dipprobe"
          and [a["id"] for a in s[0]["answers"]] == list(we.ANSWER_KINDS)
          and {"line", "from_name", "arrived_day"} <= set(s[0]), str(s)[:300])
    r = dp.answer(conn, "summons:war_dipprobe", "nonsense")
    check("an unknown summons answer is refused", not r["ok"], str(r))
    det["summons"]["answer"] = "refuse"
    conn.execute("MATCH (w:WarNode {id: 'war_dipprobe'}) SET w.detail = $d",
                 {"d": json.dumps(det)})
    check("an answered summons leaves the list",
          not any(p["kind"] == "summons" for p in dp.pending_for(conn, pid)))
    conn.execute("MATCH (w:WarNode {id: 'war_dipprobe'}) DELETE w")

    # ------------------------------------------------------------- F
    print("F. the API shapes")
    pend_api = sa.statecraft_pending.__wrapped__() if hasattr(
        sa.statecraft_pending, "__wrapped__") else sa.statecraft_pending()
    check("/api/statecraft/pending -> {pending: list}",
          isinstance(pend_api, dict) and isinstance(pend_api["pending"], list))
    book = sa.build_letters_book(conn)
    check("/api/letters/book top-level keys",
          set(book) == {"threads", "pending", "on_the_road", "me", "me_name"}
          and isinstance(book["threads"], list))
    th = {t["cid"]: t for t in book["threads"]}
    check("threads carry cid, name, title_name, unread, letters",
          all({"cid", "name", "title_name", "portrait", "unread", "letters"} <= set(t)
              for t in th.values()) and th, str(list(th)))
    far_th = th.get(far[0])
    check("the far ruler's thread holds the received notice (in, instrument_id)",
          far_th and any(l["dir"] == "in" and l.get("instrument_id") == inst["id"]
                         and "narration" in l and {"id", "day", "intent"} <= set(l)
                         for l in far_th["letters"]), str(far_th)[:300])
    near_th = th.get(near[0])
    check("the near ruler's thread holds his own copy (out)",
          near_th and any(l["dir"] == "out" and l.get("instrument_id") == sent["id"]
                          for l in near_th["letters"]))
    check("unread counts the unread letter",
          far_th and far_th["unread"] >= 1)
    check("on_the_road lists the riding instrument",
          any(x["kind"] == "notice" and x["arrive_day"] == sent["arrive_day"]
              and x["days_left"] == max(0, sent["arrive_day"] - dp._today(conn))
              and "to_name" in x for x in book["on_the_road"]), str(book["on_the_road"]))
    r = sa.do_act(conn, sa.ActBody(action="answer", inst_id=imm["id"], choice="ack"))
    check("act answer -> ok envelope", r["ok"] and isinstance(r["lines"], list), str(r))
    r = sa.do_act(conn, sa.ActBody(action="nope"))
    check("an unknown act is a refused envelope",
          r["ok"] is False and r["reason"] and isinstance(r["lines"], list), str(r))
    r = sa.do_act(conn, sa.ActBody(action="answer", inst_id=imm["id"], choice="ack"))
    check("answering twice through the API is refused", r["ok"] is False, str(r))

    print("G. an inner door's write rides the instrument and survives any stale save")
    # (finding 1) 'Offer a post' seals inside an arrive / a mind-lane acceptance: the records
    # the door wrote ride on inst["_side"]; ANY save of the held copy must merge them in
    def _stale(inst, st):
        inst["_side"] = {"post_handoffs": {"h_probe": {"id": "h_probe", "state": "open"}},
                         "envoys": {"e_probe": {"id": "e_probe"}},
                         "herald": {"of": {"lord_probe": "herald_probe"}, "done": [], "cried": {},
                                    "skip": {}}}
    dp.edit_instrument(conn, imm["id"], _stale)
    st_g = dp.load_state(conn)
    check("edit_instrument saves the side records (handoff, envoy, herald)",
          (st_g.get("post_handoffs") or {}).get("h_probe") and (st_g.get("envoys") or {}).get("e_probe")
          and ((st_g.get("herald") or {}).get("of") or {}).get("lord_probe") == "herald_probe",
          str({k: st_g.get(k) for k in ("post_handoffs", "envoys", "herald")})[:300])
    check("and the side key is gone from the instrument",
          "_side" not in st_g["instruments"][imm["id"]])
    def _clean(s_):
        (s_.get("post_handoffs") or {}).pop("h_probe", None)
        (s_.get("envoys") or {}).pop("e_probe", None)
        ((s_.get("herald") or {}).get("of") or {}).pop("lord_probe", None)
    dp.edit(conn, _clean)


def main():
    print("=== diplomacy probe ===")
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
