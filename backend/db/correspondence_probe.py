"""
correspondence_probe.py - the realm's NPC<->NPC correspondence
(db/correspondence.py). Offline, on a COPY of the world:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe correspondence_probe

  A  writers: living rulers + kin, never the player, none dead / placeholder
  B  a week of deciders mints <= the budget, <= 1 per writer, none to/from the
     player or into his keep, and NO post_engine ltr_* ItemNode appears
  C  a death deed a writer knows produces a condolence to the dead soul's kin
  D  on arrival: regard moves by the bounded amount, KNOWS_DEED is taught, the
     instrument leaves diplomacy_state, the gist is in the ring (gist_of)
  E  the ring caps at 200, oldest dropped
"""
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


def ltr_count(conn):
    return rows(conn, "MATCH (i:ItemNode) WHERE i.id STARTS WITH 'ltr_' "
                      "RETURN count(i)")[0][0]


def opinion(conn, a, b):
    r = rows(conn, "MATCH (a:Character {id: $a})-[o:OPINION_OF]->"
                   "(b:Character {id: $b}) RETURN o.score", {"a": a, "b": b})
    return int(r[0][0]) if r and r[0][0] is not None else 0


def knows(conn, c, did):
    return bool(rows(conn, "MATCH (a:Character {id: $a})-[:KNOWS_DEED]->"
                           "(d:Deed {id: $d}) RETURN a.id",
                     {"a": c, "d": did}))


def run(conn):
    from db import (correspondence as co, deeds, diplomacy as dp, lieges,
                    kin, life_deeds, name_knowledge as nk, drama_engine as de)
    co.configure(conn)
    dp.ensure_schema(conn)
    pid = co._player(conn)
    today = co._today(conn)
    check("fixture: a player and a date", bool(pid) and today > 0)

    # ------------------------------------------------------------- A
    print("A. writers")
    ws = co.writers(conn, today)
    check("there are writers", len(ws) >= 5, str(len(ws)))
    check("the player is not a writer", pid not in ws)
    info = co._info(conn, ws)
    check("none dead, none placeholder",
          all(not info[w][1] and not info[w][2] for w in ws))
    rulers = lieges.top_tiers_of(conn, None)
    check("a living ruler (not the player) is a writer",
          any(r in ws for r in rulers if r != pid))
    vr = co.visit_reason(conn, ws[0], ws[1], today)
    check("visit_reason is None or a {purpose, why, facts} reason (phase 7b)",
          vr is None or bool(vr.get("purpose") and vr.get("why") and vr.get("facts")))

    # ------------------------------------------------------------- B
    print("B. a week of deciders")
    ltr0 = ltr_count(conn)
    import collections
    import time
    pctx = {"last": {}, "pid": pid, "pplace": None, "bad": set(),
            "rulers": set(rulers)}
    seen_by = collections.Counter()
    t0 = time.time()
    for w in ws:
        for x in co._candidates(conn, w, co._circle(conn, w), today, pctx):
            seen_by[x[2]] += 1
    print(f"        (candidates over {len(ws)} writers: {dict(seen_by)}; "
          f"{time.time() - t0:.1f}s)")
    dp.edit(conn, lambda s: s.__setitem__("cursor", today + 20))
    sent = []
    for d in range(today, today + 7):
        sent.extend(co.decide(conn, d))
    check("the realm sent <= 60 in the week", len(sent) <= co.WEEK_BUDGET,
          str(len(sent)))
    print(f"        (sent {len(sent)} letters in 7 days)")
    check("at most 1 per writer", len({s["writer"] for s in sent}) == len(sent))
    check("none to or from the player",
          all(pid not in (s["writer"], s["recipient"]) for s in sent))
    pplace = None
    try:
        from db import word
        pplace = word.lord_place(conn, pid, locations={})
    except Exception:
        pass
    check("none to a soul in the player's keep",
          all(not co.wants_voice(conn, s["recipient"], pplace) for s in sent))
    st = dp.load_state(conn)
    ours = [i for i in st["instruments"].values() if i.get("kind") == co.KIND]
    check("every sent letter is a riding instrument", len(ours) == len(sent),
          f"{len(ours)} vs {len(sent)}")
    check("payloads are tiny gists",
          all(len(str(i.get("payload"))) < 600 for i in ours))
    check("a gist holds no sentence a soul says (keys only)",
          all(set(i["payload"]) <= {"reason", "writer", "recipient",
                                    "deed_ids", "facts", "sent_day",
                                    "visit_id", "purpose"}
              for i in ours))
    check("NO post ItemNode letter minted", ltr_count(conn) == ltr0,
          f"{ltr0} -> {ltr_count(conn)}")
    if pplace:
        mates = [c for c in life_deeds.household(conn, pplace) if c != pid][:1]
        if mates:
            check("wants_voice is True for a soul in the player's keep",
                  co.wants_voice(conn, mates[0], pplace))

    # ------------------------------------------------------------- C
    print("C. a death a writer knows -> condolence to the dead soul's kin")
    pick = None
    for w in sorted(r for r in rulers if r != pid):
        if w not in ws:
            continue
        wf = co._fort(conn, w)
        for r in sorted(rulers):
            if r in (w, pid) or co._fort(conn, r) == wf or not co._fort(conn, r):
                continue
            if co.wants_voice(conn, r, pplace):
                continue
            ri = co._info(conn, [r])
            if not co._live_ok(ri, r, today):
                continue
            sp, pa, ch, sib = co._kin_sets(conn, r)
            for dead in sorted(sp | pa | ch | sib):
                di = co._info(conn, [dead])
                if dead not in (w, pid) and dead in di and not di[dead][1]:
                    pick = (w, r, dead)
                    break
            if pick:
                break
        if pick:
            break
    check("fixture: writer, recipient (apart), a kinsman to be dead",
          pick is not None)
    if not pick:
        return
    w, r, dead = pick
    nk.ensure_knows_name(conn, w, r, "probe", 0)
    now = de.now_abs(conn)
    did = deeds.record(conn, "death_natural", dead, minute=now - 60,
                       deed_id="deed_corr_probe_death", origin="play",
                       teach_doers=False)
    check("fixture: the death deed exists", bool(did) and deeds.get(conn, did))
    deeds.learn(conn, w, did, "told", now - 30, feel=False, queue=False)
    check("fixture: the writer knows it", knows(conn, w, did))
    check("fixture: the recipient does not", not knows(conn, r, did))
    day = next(d for d in range(today, today + 7)
               if co._crc(f"corrday|{w}") % 7 == d % 7) + 7
    conn.__dict__["_sov_corr_writers"] = (day // 7, sorted(set(ws) | {w}))
    # fresh state so the week's budget and cooldowns are not in the way
    st0 = co.load_state(conn)
    st0["sent"], st0["last"] = {}, {}
    co.save_state(conn, st0)
    dp.edit(conn, lambda s: [s["instruments"].pop(k) for k in
                             [k for k, i in s["instruments"].items()
                              if i.get("kind") == co.KIND]])
    out = co.decide(conn, day)
    mine = [s for s in out if s["writer"] == w]
    check("the writer wrote", len(mine) == 1, str(mine))
    if not mine:
        return
    m = mine[0]
    check("and it is a condolence carrying the death deed",
          m["reason"] == "condolence" and did in m["deed_ids"], str(m))
    check("to a kinsman of the dead soul",
          m["recipient"] in (set(life_deeds.spouses_of(conn, dead))
                             | set(kin.close_kin(conn, dead, include_self=False))))

    # ------------------------------------------------------------- D
    print("D. arrival")
    rr = m["recipient"]
    op0 = opinion(conn, rr, w)
    arrive = int(m["arrive_day"])
    dp.edit(conn, lambda s: s.__setitem__("cursor", arrive - 1))
    dp.daily_step(conn, arrive)
    op1 = opinion(conn, rr, w)
    d_ = op1 - op0
    check("regard moved warm by the bounded amount (+1..+3)", 1 <= d_ <= 3,
          f"{op0} -> {op1}")
    check("the carried deed is taught to the recipient", knows(conn, rr, did))
    st = dp.load_state(conn)
    check("the instrument left diplomacy_state",
          not [i for i in st["instruments"].values()
               if i.get("kind") == co.KIND and i.get("id") == m["id"]])
    g = co.gist_of(conn, m["id"])
    check("the gist is in the ring", bool(g) and g["reason"] == "condolence"
          and g["writer"] == w, str(g))
    check("the player learned nothing: not a recipient, no ltr item",
          rr != pid and ltr_count(conn) == ltr0)

    # ------------------------------------------------------------- D2
    print("D2. a quarrel, friendship upkeep, a bride writing home")
    from db import drama_engine
    qd = deeds.record(conn, "assault", r, victim_id=w, minute=now - 50,
                      deed_id="deed_corr_probe_assault", origin="play",
                      teach_doers=False)
    deeds.learn(conn, w, qd, "told", now - 20, feel=False, queue=False)
    for a, b in ((w, r), (r, w)):
        drama_engine._bump_edge(conn, a, b, "OPINION_OF",
                                60 - opinion(conn, a, b))
    print(f"        (opinions w->r {opinion(conn, w, r)}, r->w "
          f"{opinion(conn, r, w)}; circle ops {co._circle(conn, w)['ops'].get(r)})")
    pctx = {"last": {}, "pid": pid, "pplace": pplace, "bad": set(),
            "rulers": set(rulers)}
    real_h01 = co._h01
    co._h01 = lambda k: 0.0              # open the dice gates
    try:
        cands = co._candidates(conn, w, co._circle(conn, w), day, pctx)
    finally:
        co._h01 = real_h01
    reasons = {(c[2], c[3]) for c in cands}
    check("a wrong done to the writer -> a quarrel to the doer",
          ("quarrel", r) in reasons, str(sorted(reasons))[:300])
    check("mutual high regard, apart -> friendship upkeep",
          ("friendship", r) in reasons, str(sorted(reasons))[:300])
    check("the quarrel outranks the friendship",
          max(c[0] for c in cands if c[2] == "quarrel")
          > max(c[0] for c in cands if c[2] == "friendship"))
    check("a quarrel arrival lowers regard by 2..4",
          -4 <= co._delta("quarrel", "k1") <= -2
          and -4 <= co._delta("quarrel", "k2") <= -2)

    # ------------------------------------------------------------- E
    print("E. the ring caps at 200")
    st = co.load_state(conn)
    st["ring"] = [{"id": f"fake{i}", "reason": "friendship", "writer": w,
                   "recipient": rr, "deed_ids": [], "facts": [],
                   "sent_day": 1, "arrived_day": 2} for i in range(205)]
    co.save_state(conn, st)
    inst = {"id": "ins_probe_ring", "payload": {"reason": "friendship",
            "writer": w, "recipient": rr, "deed_ids": [], "facts": [],
            "sent_day": today}, "from_cid": w, "to_cid": rr, "sent_day": today}
    co._arrive_hook(conn, inst, today + 1)
    ring = co.load_state(conn)["ring"]
    check("ring length is exactly 200", len(ring) == 200, str(len(ring)))
    check("oldest dropped, newest kept",
          ring[-1]["id"] == "ins_probe_ring" and ring[0]["id"] != "fake0")
    check("arrival marks the instrument void", inst["state"] == "void")


def main():
    print("=== correspondence probe ===")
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
