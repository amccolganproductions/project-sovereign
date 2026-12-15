"""
war_view_probe.py - the war card's picture (Realm Statecraft 1.9; db/war_view.py
and the `view` block on war_api.my_wars). Offline, on a COPY of the world:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe war_view_probe

  A  the tide: demand from each side has opposite signs and the terms
     composer's scale; the white band is sixty
  B  the clock: fatigue_day is start + 540, and start + 180 once a chest is
     empty (whose, said in words); the date line names a house marking day
  C  the balance: weights in 0..1 sum to 1 and follow perceived_ratio; an
     unseen realm gives "cannot count", no weights
  D  words, not numbers: no digit in any sentence or phrase of the card
     except the fatigue line's year
  E  the edge: our side in full; the enemy's list never carries an input
     only we can know (drill, knights, blessing, companies, the lord's
     words, our chest)
  F  pure: building the card changes nothing in the war or its hosts
"""
import json
import os
import re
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
from db.host_orders_probe import World, one, rows  # noqa: E402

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


def strings(view, skip_fatigue=True):
    out = []
    t = view["tide"]
    out.append(t["tide_line"])
    c = view["clock"]
    out += [c["line"], c["stage_line"], c["broke_line"]]
    if not skip_fatigue:
        out.append(c["fatigue_line"])
    b = view["balance"]
    out += [b["line"], b["counsel"]]
    out += view["edge"]["ours"] + view["edge"]["theirs"]
    return out


def set_score(conn, wid, score):
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.score = $s",
                 {"id": wid, "s": score})


def run(conn):
    from db import war_view
    W = World(conn)
    we = W.we
    check("fixture: the lord alone, a foe with two forted counties", W.ok)
    if not W.ok:
        return
    war = W.war(W.mine, W.foe, W.goals[0])
    W.muster(war)
    war = W.row(war["id"])
    wid = war["id"]

    print("A. the tide")
    set_score(conn, wid, 24)
    war = W.row(wid)
    va = war_view.card(conn, war, "attacker")
    vd = war_view.card(conn, war, "defender")
    da, dd = va["tide"]["demand"], vd["tide"]["demand"]
    check("a war the attacker leads: positive for him, negative for the defender",
          da > 0 > dd, f"{da} {dd}")
    check("the two demands mirror each other", abs(da + dd) < 0.2, f"{da} {dd}")
    check("the white band is sixty", va["tide"]["white_band"] == 60)
    check("the tide line is the existing demand sentence",
          va["tide"]["tide_line"] != vd["tide"]["tide_line"]
          and va["tide"]["tide_line"])
    set_score(conn, wid, -we.SCORE_CAPITULATE)
    v = war_view.card(conn, W.row(wid), "attacker")
    check("the scale ends at minus a hundred", v["tide"]["demand"] == -100.0,
          v["tide"]["demand"])
    set_score(conn, wid, 10)
    war = W.row(wid)

    print("B. the clock")
    for t in (W.mine, W.foe):
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 999999", {"t": t})
    v = war_view.card(conn, war, "attacker")
    c = v["clock"]
    check("fatigue day is the war's start plus five hundred and forty",
          c["fatigue_day"] == int(war["started_day"]) + we.WAR_FATIGUE_DAYS
          and we.WAR_FATIGUE_DAYS == 540, c)
    check("nobody broke: no broke line", c["broke"] == "" and not c["broke_line"])
    check("the fatigue line says white peace and carries a year",
          "white peace" in c["fatigue_line"]
          and re.search(r"\b\d{4}\b", c["fatigue_line"]), c["fatigue_line"])
    check("the age is a sentence", c["line"].endswith(".") and c["age_days"] >= 0,
          c["line"])
    check("the stage is one of the four",
          c["stage"] in ("mustering", "marching", "besieging", "camped"), c["stage"])
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 0", {"t": W.foe})
    war = W.row(wid)
    # Realm knowledge (wave 2, Argon F1): the foe's empty chest is the lord's
    # to read only at the REAL tier. Unread, the card never says it.
    from db import realm_knowledge as rk
    rk.invalidate()
    check("fixture: the foe's realm is not yet REAL to the lord",
          rk.tier_of(conn, W.pid, W.foe, W.cur) < rk.REAL)
    v0 = war_view.card(conn, war, "attacker")
    check("their empty chest is NOT reported while it is unread",
          v0["clock"]["broke"] == "" and not v0["clock"]["broke_line"]
          and not any("chest" in s for s in v0["edge"]["theirs"]), v0["clock"])
    check("the date is worked from our chest alone and said 'at the latest'",
          v0["clock"]["fatigue_day"] == int(war["started_day"]) + we.WAR_FATIGUE_DAYS
          and v0["clock"]["fatigue_line"].startswith("At the latest"),
          v0["clock"])
    rk.record_report(conn, W.pid, W.foe, W.cur, {"mil": 1, "gold": 0})
    war = W.row(wid)
    va = war_view.card(conn, war, "attacker")
    vd = war_view.card(conn, war, "defender")
    check("their chest empty: start plus a hundred and eighty, theirs said",
          va["clock"]["fatigue_day"] == int(war["started_day"]) + we.BROKE_FATIGUE_DAYS
          and va["clock"]["broke"] == "theirs"
          and "Their chest" in va["clock"]["broke_line"], va["clock"])
    check("the same war from the foe's chair says OUR chest",
          vd["clock"]["broke"] == "ours" and "Our chest" in vd["clock"]["broke_line"]
          and vd["clock"]["fatigue_day"] == va["clock"]["fatigue_day"],
          vd["clock"])
    check("the date line names a marking day or the feast",
          bool(re.search(r"(feast of|Epiphany|Candlemas|Lady Day|Easter|Midsummer|"
                         r"Lammas|Michaelmas|All Hallows|Christmas)",
                         va["clock"]["fatigue_line"])), va["clock"]["fatigue_line"])
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 999999", {"t": W.foe})
    war = W.row(wid)

    print("C. the balance")
    b = war_view.card(conn, war, "attacker")["balance"]
    ratio = we.perceived_ratio(conn, war["attacker_title"], war["defender_title"])
    check("weights in 0..1 summing to one",
          not b["unknown"] and 0 <= b["ours"] <= 1 and 0 <= b["theirs"] <= 1
          and abs(b["ours"] + b["theirs"] - 1.0) < 1e-6, b)
    check("ours follows perceived_ratio", abs(b["ours"] - ratio / (ratio + 1)) < 1e-3,
          f"{b['ours']} vs {ratio / (ratio + 1)}")
    bd = war_view.card(conn, war, "defender")["balance"]
    rd = we.perceived_ratio(conn, war["defender_title"], war["attacker_title"])
    check("the foe's chair follows its own perceived_ratio",
          abs(bd["ours"] - rd / (rd + 1)) < 1e-3, f"{bd['ours']} vs {rd / (rd + 1)}")
    check("the counsel sentence is the marshal's", we.counsel_for(ratio)[1] == b["counsel"])
    real = we.perceived_ratio
    we.perceived_ratio = lambda *a, **k: None
    try:
        bu = war_view.card(conn, war, "attacker")["balance"]
    finally:
        we.perceived_ratio = real
    check("an unseen realm: cannot count, no weights",
          bu["unknown"] and bu["ours"] is None and bu["theirs"] is None
          and bu["line"] == "The marshal cannot count their banners.", bu)

    print("D. words, not numbers")
    # Dress our host so every phrase fires.
    hosts = we._hosts_of(conn, wid)
    mine_side = "attacker"
    h = hosts[mine_side]
    hdet = json.loads(h["detail"] or "{}")
    hdet["blessed"] = True
    hdet["quality_pts"] = 1.5
    conn.execute("MATCH (h:HostNode {id: $id}) SET h.detail = $d",
                 {"id": h["id"], "d": json.dumps(hdet)})
    v = war_view.card(conn, W.row(wid), mine_side)
    bad = [s for s in strings(v) if re.search(r"\d", s or "")]
    check("no digit in any sentence or phrase", not bad, bad)
    fl = v["clock"]["fatigue_line"]
    check("the fatigue line's only digits are its year",
          not re.search(r"\d", re.sub(r"\b\d{4}\b", "", fl)), fl)
    check("the card is JSON-plain", bool(json.dumps(v)))

    print("E. the edge")
    ours = v["edge"]["ours"]
    theirs = v["edge"]["theirs"]
    check("ours lists the blessing and the drilled host",
          any("blessed" in s for s in ours) and any("found" in s for s in ours), ours)
    only_ours = ("blessed", "drilled", "knights", "company", "war works", "well found",
                 "Your words", "You stand", "Our chest", "Relief")
    leak = [s for s in theirs if any(k in s for k in only_ours)]
    check("an enemy edge never lists our-only inputs", not leak, leak)
    check("the enemy keeps its commander and its ground only",
          all(("command" in s or "ground" in s or "chest" in s) for s in theirs), theirs)
    check("the attacker's foe holds its own ground",
          any("own ground" in s for s in theirs), theirs)
    vdef = war_view.card(conn, W.row(wid), "defender")
    check("from the defender's chair the ground is ours",
          any("our own ground" in s for s in vdef["edge"]["ours"]),
          vdef["edge"]["ours"])
    check("the defender's view of the enemy carries no blessing of ours",
          not any("blessed" in s for s in vdef["edge"]["theirs"]),
          vdef["edge"]["theirs"])

    print("F. pure")
    before = (one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.score, w.detail",
                  {"id": wid}),
              rows(conn, "MATCH (h:HostNode {war_id: $w}) RETURN h.id, h.state, "
                         "h.banners, h.detail ORDER BY h.id", {"w": wid}),
              rows(conn, "MATCH (t:TitleNode) RETURN t.id, t.gold ORDER BY t.id"))
    war_view.card(conn, W.row(wid), "attacker")
    war_view.card(conn, W.row(wid), "defender")
    after = (one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.score, w.detail",
                 {"id": wid}),
             rows(conn, "MATCH (h:HostNode {war_id: $w}) RETURN h.id, h.state, "
                        "h.banners, h.detail ORDER BY h.id", {"w": wid}),
             rows(conn, "MATCH (t:TitleNode) RETURN t.id, t.gold ORDER BY t.id"))
    check("building the card writes nothing", before == after)


def main():
    print("=== war view probe ===")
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
