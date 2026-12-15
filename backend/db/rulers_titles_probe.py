"""
rulers_titles_probe.py - the Rulers window's data once a duke holds his duchy AND his seat
county and a king holds his kingdom, seat duchy and seat county (world-titles epic, plan A8/A9).

Runs offline on a COPY of the world:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe rulers_titles_probe

The fixture is MINTED on the copy (the testbed predates the change): an NPC duke is given a
county of his duchy, an NPC king a duchy and a county under it.
  A  the player never sees his own title as his liege (index + sheet "serves")
  B  a duke's sheet: chain/liege skip his own seat county; vassals never list himself
  C  a king's sheet: a self-held duchy is expanded into its counts; the index tree stays closed
  D  one mil rule: the spy's snapshot and the known sheet sum every title the holder holds
  E  unrest by the seat county's COUNT title id
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402
import player_api  # noqa: E402
import rulers_api  # noqa: E402
from db import realm_knowledge as rk  # noqa: E402

PASS = FAIL = 0
conn = main.conn


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def give(tid, cid):
    """Move a title's HOLDS_TITLE to cid (directed delete, then create)."""
    conn.execute("MATCH (c:Character)-[r:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE r",
                 {"t": tid})
    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                 "CREATE (c)-[:HOLDS_TITLE]->(t)", {"c": cid, "t": tid})


def kids(tid):
    return [r[0] for r in rows("MATCH (a:TitleNode)-[:DE_FACTO_VASSAL_OF]->(b:TitleNode {id: $t}) "
                               "RETURN a.id ORDER BY a.id", {"t": tid})]


def fresh():
    rk.invalidate()
    return rk.survey(conn, rk.player_id(conn), rk.today_ord(conn))


def run():
    rulers_api.configure(conn)
    player_api.configure(conn)
    pid = rk.player_id(conn)
    sv = fresh()

    # ---- A: the player's own titles are never "his liege"
    mine = sorted(sv.held.get(pid) or [])
    check("fixture: the player holds a title", bool(mine))
    rk.invalidate()
    idx = rulers_api.rulers_index()
    rowmap = {t["id"]: t for t in idx["titles"]}
    check("A: no title the player holds is flagged serves (index)",
          all(not rowmap[t]["serves"] and rowmap[t]["relation"] == "mine"
              for t in mine if t in rowmap))
    bad = []
    for t in mine:
        rk.invalidate()
        if rulers_api.ruler_sheet(t)["serves"]:
            bad.append(t)
    check("A: ...nor on his own sheets", not bad, str(bad))

    # ---- B: an NPC duke gets his seat county
    sv = fresh()
    duke = next((t for t in sorted(sv.tier_name) if sv.tier_name[t] == "Duke"
                 and sv.holder.get(t) and sv.holder[t] != pid
                 and any(sv.tier_name.get(k) == "Count" for k in kids(t))), None)
    check("fixture: an NPC duke with a county", bool(duke))
    if not duke:
        return
    dh = sv.holder[duke]
    # A branch-born world already seats every duke on a county he holds: use
    # that real seat; only an old world (duke holds no county) mints one.
    held_counts = [k for k in kids(duke) if sv.tier_name.get(k) == "Count"
                   and sv.holder.get(k) == dh]
    seat = held_counts[0] if held_counts else next(
        k for k in kids(duke) if sv.tier_name.get(k) == "Count"
        and sv.holder.get(k) != pid)
    others = [k for k in kids(duke) if k != seat]
    give(seat, dh)
    # holder_mil sums EVERY title the holder holds: zero any other so the
    # sum is exactly duchy + seat (the fixture's 1000 + 300).
    for extra in rows("MATCH (:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
                      "RETURN t.id ORDER BY t.id", {"c": dh}):
        if extra[0] not in (duke, seat):
            conn.execute("MATCH (t:TitleNode {id: $t}) SET t.military_strength = 0",
                         {"t": extra[0]})
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.military_strength = 1000", {"t": duke})
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.military_strength = 300", {"t": seat})
    sv = fresh()
    idx = rulers_api.rulers_index()
    rowmap = {t["id"]: t for t in idx["titles"]}
    check("B: the de facto tree stays closed (seat county still under the duchy)",
          rowmap[seat]["liege"] == duke and seat in rowmap[duke]["vassals"])
    rk.invalidate()
    sh = rulers_api.ruler_sheet(duke)
    vids = [v["id"] for v in sh["hierarchy"]["vassals"]]
    check("B: the duchy sheet lists no self-held vassal", seat not in vids and duke not in vids,
          str(vids))
    check("B: ...but still the other counties", all(o in vids for o in others), str(vids))
    rk.invalidate()
    sc = rulers_api.ruler_sheet(seat)["hierarchy"]
    expect_liege = sv.liege.get(duke)
    # (every rung the same man holds is skipped, not just the duchy: the duke
    # may be a king's seat duchy, his liege the crown he wears too)
    while expect_liege and sv.holder.get(expect_liege) == dh:
        expect_liege = sv.liege.get(expect_liege)
    check("B: the seat county's liege skips his own duchy",
          (sc["liege"] or {}).get("id") == expect_liege,
          f"{sc['liege']} vs {expect_liege}")
    check("B: ...and the chain holds no title of the same man",
          all(sv.holder.get(c["id"]) != dh for c in sc["chain"]), str(sc["chain"]))

    # ---- D: one mil rule (every title the holder holds)
    check("D: holder_mil sums duchy + seat county from either title",
          rk.holder_mil(conn, duke, sv) == 1300 == rk.holder_mil(conn, seat, sv),
          str(rk.holder_mil(conn, duke, sv)))
    check("D: ...with or without a survey", rk.holder_mil(conn, duke) == 1300)
    snap = rk.snapshot_figures(conn, duke, sv)
    check("D: the spy's mil is that sum", snap["mil"] == 1300, str(snap["mil"]))
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = false", {"c": dh})
    sv = fresh()
    if sv.tier(duke) >= rk.KNOWN:
        sh = rulers_api.ruler_sheet(duke)
        check("D: the known sheet's army band agrees with the spy's",
              sh.get("army") == rk.band_of(snap["mil"], "army"), str(sh.get("army")))
    else:
        print("  note  duke below KNOWN for the player; sheet band not compared")

    # ---- E: unrest by the seat's COUNT title id
    from db import finance_engine as fe
    fs = fe._load_state(conn)
    fs.setdefault("unrest", {})
    fs["unrest"][seat] = 37
    fs["unrest"][duke] = 0
    fe._save_state(conn, fs)
    sv = fresh()
    snap = rk.snapshot_figures(conn, duke, sv)
    check("E: a duke's unrest is his seat county's", snap["un"] == 37, str(snap["un"]))
    check("E: a county's own unrest is read by its own id",
          rk.snapshot_figures(conn, seat, sv)["un"] == 37)
    check("E: seat_count_title resolves the county to its Count title, with or without a survey",
          rk.seat_count_title(conn, sv, duke, sv.cap[seat]) == seat
          and rk.seat_count_title(conn, None, duke, sv.cap[seat]) == seat)

    # ---- C: a king holding a duchy and a county under it
    sv = fresh()
    king = next((t for t in sorted(sv.tier_name) if sv.tier_name[t] == "King"
                 and sv.holder.get(t) and sv.holder[t] != pid
                 and any(sv.tier_name.get(k) == "Duke" and sv.holder.get(k) != sv.holder[t]
                         and sum(1 for c in kids(k) if sv.tier_name.get(c) == "Count") >= 2
                         for k in kids(t))), None)
    check("fixture: an NPC king with a duchy that has counties", bool(king))
    if not king:
        return
    kh = sv.holder[king]
    kd = next(k for k in kids(king) if sv.tier_name.get(k) == "Duke"
              and sv.holder.get(k) != kh
              and sum(1 for c in kids(k) if sv.tier_name.get(c) == "Count") >= 2)
    kc = next(c for c in kids(kd) if sv.tier_name.get(c) == "Count")
    other_counts = [c for c in kids(kd) if c != kc]
    give(kd, kh)
    give(kc, kh)
    sv = fresh()
    idx = rulers_api.rulers_index()
    rowmap = {t["id"]: t for t in idx["titles"]}
    check("C: the index tree stays closed (duchy under king, county under duchy)",
          rowmap[kd]["liege"] == king and rowmap[kc]["liege"] == kd)
    rk.invalidate()
    ks = rulers_api.ruler_sheet(king)["hierarchy"]
    kv = [v["id"] for v in ks["vassals"]]
    check("C: the king's sheet never lists his own titles", kd not in kv and kc not in kv, str(kv))
    check("C: ...but the counts of his seat duchy appear",
          all(c in kv for c in other_counts), f"{kv} want {other_counts}")
    rk.invalidate()
    kcs = rulers_api.ruler_sheet(kc)["hierarchy"]
    check("C: the seat county's chain holds none of the king's titles",
          all(sv.holder.get(c["id"]) != kh for c in kcs["chain"]), str(kcs["chain"]))
    check("C: ...and its liege is above the crown (or none)",
          (kcs["liege"] or {}).get("id") not in (kd, king), str(kcs["liege"]))


def main_():
    print("=== rulers titles probe ===")
    run()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main_()
