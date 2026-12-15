"""
knowledge_probe.py - realm knowledge (db/realm_knowledge.py), Realm
Statecraft wave 2 phase B.

Runs offline on a COPY of the world (no server, no model):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe knowledge_probe

  A  the schema: GameState.knowledge_state exists, an empty store reads empty
  B  natural REAL: his titles and every de facto vassal under them
  C  natural KNOWN: the liege chain, a bordering realm, a de jure duchy
     neighbour, anyone he has HAS_MET (all that ruler's titles)
  D  spice: 2-3 merchant-train partners, keyed and replay-safe
  E  earned: record_known expires; a report is REAL for 360 days then KNOWN
  F  figures_tier: a ruler reads at his top title's tier, a non-ruler is REAL
  G  perceived_ratio: the player's bands/None/report vs the AI's true ratio,
     and the counsel bands' representatives land inside their bands
  H  band words, and the blob stays compact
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
    from db import realm_knowledge as rk, war_engine as we, merchant_travel
    from db import death_engine as de

    rk.ensure_schema(conn)
    rk.invalidate()
    pid = rk.player_id(conn)
    today = rk.today_ord(conn)
    sv = rk.survey(conn, pid, today)
    mine = sv.held.get(pid) or []
    if not pid or not mine:
        check("fixtures (skipped: the player holds no title)", True)
        return

    # ------------------------------------------------------------- A
    print("A. schema")
    from db import outfit_store
    check("GameState.knowledge_state exists",
          outfit_store.has_column(conn, "GameState", "knowledge_state"))
    check("an empty store reads empty", rk._load(conn)["p"] == {})
    rk.ensure_schema(conn)
    check("ensure_schema is idempotent",
          outfit_store.has_column(conn, "GameState", "knowledge_state"))

    # ------------------------------------------------------------- B
    print("B. natural REAL")
    own = set()
    for t in mine:
        own |= sv.subtree(t)
    check("his own titles are REAL",
          all(sv.tier(t) == rk.REAL and sv.why(t) in ("own", "vassal") for t in mine))
    check("every de facto vassal under them is REAL",
          all(sv.tier(t) == rk.REAL for t in own), str(sorted(own)[:3]))
    vassals = sorted(own - set(mine))
    if vassals:
        check("a vassal reads 'vassal'", sv.why(vassals[0]) == "vassal")
    outside = sorted(t for t in sv.tier_name if t not in own)
    check("a title outside his realm is not REAL by nature (no report yet)",
          all(sv.tier(t) < rk.REAL for t in outside))

    # ------------------------------------------------------------- C
    print("C. natural KNOWN")
    chain = []
    for t in mine:
        chain += sv.chain_up(t)
    check("his liege chain is KNOWN or better",
          all(sv.tier(t) >= rk.KNOWN for t in chain), str(chain))
    check("his liege is live for a ratio", all(sv.live(t) for t in chain))
    mine_counties = [sv.cap[t] for t in own if t in sv.cap]
    nbr = {r[0] for r in rows(
        conn, "MATCH (x:LocationNode)-[:BORDERS]-(y:LocationNode) "
              "WHERE x.id IN $m AND y.type = 'County' RETURN DISTINCT y.id",
        {"m": mine_counties})} - set(mine_counties)
    nbr_titles = {sv.loc_title[l] for l in nbr if l in sv.loc_title}
    check("fixture: the player's realm has bordering counties", bool(nbr_titles))
    check("a bordering realm is KNOWN", all(sv.tier(t) >= rk.KNOWN for t in nbr_titles))
    duchies = {sv.dj_duchy(t) for t in mine} - {None}
    jure = [t for t in sv.tier_name if sv.dj_duchy(t) in duchies]
    check("his de jure duchy's titles are KNOWN", all(sv.tier(t) >= rk.KNOWN for t in jure),
          str(jure[:3]))

    unknown = sorted(t for t in sv.tier_name if sv.tier(t) == rk.UNKNOWN)
    check("fixture: some realm is UNKNOWN to him", bool(unknown))
    if not unknown:
        return
    target = next((t for t in unknown if sv.holder.get(t)
                   and sv.holder[t] != pid), None)
    check("fixture: an unknown title with a living ruler", bool(target))
    ruler = sv.holder.get(target)
    # HAS_MET: every title that ruler holds becomes KNOWN
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:HAS_MET]->(b)", {"a": pid, "b": ruler})
    sv2 = rk.survey(conn, pid, today)
    check("a ruler he has met is KNOWN, why 'met'",
          sv2.tier(target) == rk.KNOWN and sv2.why(target) == "met")
    check("...every title that ruler holds",
          all(sv2.tier(t) >= rk.KNOWN for t in sv2.held.get(ruler, [])))
    conn.execute("MATCH (a:Character {id: $a})-[r:HAS_MET]->(b:Character {id: $b}) DELETE r",
                 {"a": pid, "b": ruler})
    check("unmet again, the realm falls back to UNKNOWN",
          rk.tier_of(conn, pid, target, today) == rk.UNKNOWN)

    # ------------------------------------------------------------- D
    print("D. spice")
    # spice adds knowledge: realms already KNOWN by other means are not picks
    realm_tops = sorted(t for t in {sv.realm_top(t) for t in sv.cap} - own
                        if sv.tier(t) < rk.KNOWN)
    # A world need not hold two far realms (northwatchmoor: two kings, the
    # player's liege under one). The fixture frees unknown dukes from their
    # king on this copy so the spice has realms to pick among.
    if len(realm_tops) < 2:
        for duke in sorted(r[0] for r in rows(
                conn, "MATCH (t:TitleNode) WHERE t.tier = 'Duke' RETURN t.id")):
            if len(realm_tops) >= 2:
                break
            if duke in own or duke in realm_tops or sv.tier(duke) >= rk.KNOWN:
                continue
            conn.execute("MATCH (t:TitleNode {id: $t})-[r:DE_FACTO_VASSAL_OF]"
                         "->(:TitleNode) DELETE r", {"t": duke})
            rk.invalidate()
            sv = rk.survey(conn, pid, today)
            realm_tops = sorted(t for t in {sv.realm_top(t) for t in sv.cap} - own
                                if sv.tier(t) < rk.KNOWN)
    own_county = sorted(mine_counties)[0]
    trains = []
    for i, top in enumerate(realm_tops):
        far = next((sv.cap[t] for t in sorted(sv.cap) if sv.realm_top(t) == top), None)
        if far:
            trains.append({"kind": merchant_travel.KIND, "trip_id": f"probe_{i}",
                           "cargo": {"origin_county": own_county,
                                     "dest_county": far, "good": "wool"}})
    check("fixture: more than one far realm", len(trains) >= 2, str(len(trains)))
    saved = rows(conn, "MATCH (g:GameState) RETURN coalesce(g.journeys, '')")[0][0]
    conn.execute("MATCH (g:GameState) SET g.journeys = $j", {"j": json.dumps(trains)})
    a = rk.survey(conn, pid, today)
    b = rk.survey(conn, pid, today)
    spiced_a = sorted(t for t in a.tier_name if a.why(t) == "spice")
    spiced_b = sorted(t for t in b.tier_name if b.why(t) == "spice")
    check("two or three spice realms (fewer only when fewer partners exist)",
          len(spiced_a) in (2, 3) or len(spiced_a) == len(realm_tops), str(spiced_a))
    check("spice is deterministic", spiced_a == spiced_b)
    want_n = 2 + (1 if rk.h01(f"spice|{pid}|count") >= 0.5 else 0)
    cands = sorted(realm_tops, key=lambda t: (rk.h01(f"spice|{pid}|{t}"), t))
    check("the picks follow the keyed dice (count and order)",
          spiced_a == sorted(cands[:min(want_n, len(cands))]),
          f"{spiced_a} vs {cands[:want_n]}")
    check("spice realms are KNOWN, not REAL",
          all(a.tier(t) == rk.KNOWN for t in spiced_a))
    check("a realm no train touches is not spice",
          all(a.why(t) != "spice" for t in sv.tier_name if t not in realm_tops))
    other_viewer = rk.survey(conn, "someone_else", today)
    check("another viewer's spice is keyed on him (no crash, no player spice)",
          other_viewer.viewer == "someone_else")
    conn.execute("MATCH (g:GameState) SET g.journeys = $j", {"j": saved})
    check("no trains, no spice",
          not any(rk.survey(conn, pid, today).why(t) == "spice" for t in a.tier_name))

    # ------------------------------------------------------------- E
    print("E. earned and reported")
    rk.record_known(conn, pid, target, today + 10)
    check("record_known: KNOWN through its last day",
          rk.tier_of(conn, pid, target, today + 10) == rk.KNOWN
          and rk.tier_of(conn, pid, target, today) == rk.KNOWN)
    check("...and UNKNOWN the day after",
          rk.tier_of(conn, pid, target, today + 11) == rk.UNKNOWN)
    rk.record_known(conn, pid, target, today + 5)
    check("a shorter grant never shortens a longer one",
          rk.tier_of(conn, pid, target, today + 10) == rk.KNOWN)

    fig = {"mil": 321, "gold": 4567, "ratio": 1.7}
    t2 = next(t for t in unknown if t != target)
    rk.record_report(conn, pid, t2, today, fig)
    check("a fresh report is REAL", rk.tier_of(conn, pid, t2, today) == rk.REAL)
    check("...at 359 days still REAL", rk.tier_of(conn, pid, t2, today + 359) == rk.REAL)
    check("...stale at 360 days: KNOWN, an old report",
          rk.tier_of(conn, pid, t2, today + 360) == rk.KNOWN
          and rk.survey(conn, pid, today + 360).why(t2) == "old_report")
    rep = rk.report_of(conn, pid, t2, today + 40)
    check("report_of is the SNAPSHOT, dated, with its age",
          rep and rep["figures"] == {"mil": 321, "gold": 4567, "ratio": 1.7}
          and rep["day"] == today and rep["age"] == 40 and rep["fresh"], str(rep))
    rk.record_report(conn, pid, t2, today - 30, {"mil": 1})
    check("an older report does not replace a newer",
          rk.report_of(conn, pid, t2)["figures"]["mil"] == 321)
    rk.record_report(conn, pid, t2, today + 3, {"mil": 999})
    check("a newer report replaces the older",
          rk.report_of(conn, pid, t2, today + 3)["figures"]["mil"] == 999)

    rk.record_report(conn, pid, t2, today + 4, {
        "mil": 5, "rmil": 50, "co": [["c1", "free_company", "The Pike", 40, 3]],
        "wb": [["wall", 80]], "wa": "", "fs": [["rel_x", 70], ["rel_y", 30]],
        "rn": [today, -120]})
    rep = rk.report_of(conn, pid, t2, today + 4)
    check("a report keeps its NESTED snapshot (companies, works, shares, renders)",
          rep and rep["figures"]["co"] == [["c1", "free_company", "The Pike", 40, 3]]
          and rep["figures"]["wb"] == [["wall", 80]]
          and rep["figures"]["fs"] == [["rel_x", 70], ["rel_y", 30]]
          and rep["figures"]["rn"] == [today, -120] and rep["figures"]["rmil"] == 50,
          str(rep))
    svr = rk.survey(conn, pid, today + 4)
    kids = sorted(k for k in svr._kids.get(t2, ()) if sv.tier(k) == rk.UNKNOWN)
    check("a report covers the title it was made on: no vassal is handed its numbers",
          svr.report(t2) is not None and all(svr.report(k) is None for k in kids))
    check("...a vassal falls to its own tier: KNOWN by the report, never REAL",
          all(svr.tier(k) == rk.KNOWN and svr.why(k) == "report" for k in kids),
          str([(k, svr.tier(k)) for k in kids]))
    real_snap = rk.snapshot_figures(conn, t2)
    check("snapshot_figures: numbers and ids only, and it fits the compact store",
          all(k in real_snap for k in ("mil", "rmil", "gold", "co", "kn", "un", "wb"))
          and rk._compact_figures(real_snap) == real_snap
          and len(json.dumps(real_snap)) < 2500, str(real_snap)[:300])

    # ------------------------------------------------------------- F
    print("F. figures_tier")
    rulers_unknown = sv.holder.get(unknown[0])
    non_ruler = rows(conn, "MATCH (c:Character) WHERE NOT 'Player' IN c.roles "
                           "AND NOT (c)-[:HOLDS_TITLE]->(:TitleNode) "
                           "RETURN c.id ORDER BY c.id")[0][0]
    rk.invalidate()
    check("a soul who rules nothing reads REAL",
          rk.figures_tier(conn, pid, non_ruler) == rk.REAL)
    check("the lord himself reads REAL", rk.figures_tier(conn, pid, pid) == rk.REAL)
    top_of_unknown = None
    for t in unknown:
        h = sv.holder.get(t)
        if h and h != pid and sv.top_title(h) == t and t not in (target, t2):
            top_of_unknown = (h, t)
            break
    if top_of_unknown:
        h, t = top_of_unknown
        check("an unmet ruler of an UNKNOWN realm reads UNKNOWN",
              rk.figures_tier(conn, pid, h) == rk.UNKNOWN)
    vassal_rulers = [sv.holder[t] for t in vassals if sv.holder.get(t)]
    if vassal_rulers:
        check("his own vassal ruler reads REAL",
              rk.figures_tier(conn, pid, vassal_rulers[0]) == rk.REAL)
    batch = rk.figures_tiers(conn, pid, [non_ruler, pid] + vassal_rulers[:2])
    check("figures_tiers answers a batch", batch[non_ruler] == rk.REAL and batch[pid] == rk.REAL)
    rk.invalidate()

    # ------------------------------------------------------------- G
    print("G. perceived_ratio")
    ptop = we._player_war_title(conn)[1]
    ctx = we.WarContext(conn, today)
    for floor, rep_ in we.COUNSEL_BANDS:
        risk_rep = we.counsel_for(rep_)
        # the representative sits INSIDE the band whose floor it carries
        above = [f for f, _r in we.COUNSEL_BANDS if f > floor]
        inside = rep_ >= floor and (not above or rep_ < min(above))
        check(f"counsel representative {rep_} lies inside its band (floor {floor})",
              inside, str(risk_rep))
    # an AI viewer keeps the TRUE ratio, whoever he sizes up
    kings = sorted(t for t, tier in sv.tier_name.items() if tier in ("King", "Duke")
                   and t != ptop)
    ai_a, ai_b = kings[0], kings[-1]
    true_ai = ctx.strength(ai_a) / max(1, ctx.strength(ai_b))
    check("an AI viewer's ratio is the TRUE float",
          abs(we.perceived_ratio(conn, ai_a, ai_b, ctx) - true_ai) < 1e-9)
    # the player's war title against each tier
    def pr(def_top, day_ctx=None):
        c = we.WarContext(conn, today)
        return we.perceived_ratio(conn, ptop, def_top, c), \
            c.strength(ptop) / max(1, c.strength(def_top))
    rk.invalidate()
    unk_t = next((t for t in unknown if t not in (target, t2) and ctx.strength(t) > 0),
                 None)
    if unk_t:
        got, true_r = pr(unk_t)
        check("UNKNOWN realm: None, 'we cannot count banners'", got is None, str((got, true_r)))
        check("...and the counsel says so", we.counsel_for(got)[0] == "unknown")
    known_t = next((t for t in sorted(nbr_titles) if ctx.strength(t) > 0
                    and t not in own), None)
    if known_t:
        got, true_r = pr(known_t)
        reps = {r_ for _f, r_ in we.COUNSEL_BANDS}
        check("KNOWN realm: a counsel band's representative, never the float",
              got in reps and (abs(got - true_r) > 1e-6 or true_r in reps),
              str((got, true_r)))
        check("...the band the true ratio falls in",
              we.counsel_for(got)[0] == we.counsel_for(true_r)[0], str((got, true_r)))
    if vassals:
        got, true_r = pr(vassals[0])
        check("his own vassal: the live ratio", abs(got - true_r) < 1e-9, str((got, true_r)))
    if chain:
        got, true_r = pr(chain[0])
        check("his liege: the live ratio", abs(got - true_r) < 1e-9, str((got, true_r)))
    if unk_t:
        rk.record_report(conn, pid, unk_t, today, {"mil": 500})
        c = we.WarContext(conn, today)
        got = we.perceived_ratio(conn, ptop, unk_t, c)
        check("REAL by a report: our live count over the report's banners",
              got is not None and abs(got - c.strength(ptop) / 500.0) < 1e-9, str(got))
        # a changed realm after the report: the report's number is frozen
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.military_strength = "
                     "t.military_strength + 100", {"t": unk_t})
        c = we.WarContext(conn, today)
        got2 = we.perceived_ratio(conn, ptop, unk_t, c)
        check("the report is a snapshot: a later change does not move it",
              abs(got2 - got) < 1e-9, str((got, got2)))
        rk.record_report(conn, pid, unk_t, today - 400, {"mil": 500})   # older: ignored
        c = we.WarContext(conn, today + 400)
        got3 = we.perceived_ratio(conn, ptop, unk_t, c)
        check("a stale report is KNOWN: a counsel band again",
              got3 in {r_ for _f, r_ in we.COUNSEL_BANDS}, str(got3))
    # None is survivable everywhere it is read
    check("counsel_for(None) is the unknown risk", we.counsel_for(None)[0] == "unknown")
    from db import council_division, war_catalog, war_view
    unk2 = next((t for t in unknown if t not in (target, t2, unk_t)
                 and ctx.strength(t) > 0 and rk.tier_of(conn, pid, t, today) == rk.UNKNOWN),
                None)
    check("fixture: a second UNKNOWN realm (never reported) for the callers", bool(unk2))
    if unk2:
        rk.invalidate()
        facts = council_division.table_facts(
            conn, {"kind": "press_claim", "args": {"def_top": unk2}})
        check("council table_facts: an UNKNOWN realm reads 'cannot count'",
              "cannot count" in facts, facts)
        c2 = we.WarContext(conn, today)
        check("Demand fealty's 2x test refuses an UNKNOWN realm (None is not >= 2)",
              war_catalog._valid_demand_fealty(conn, c2, ptop, unk2) == [])
        lc = we.lawful_causes(conn)
        unk_rows = [c for c in lc.get("causes", []) if c["def_top"] == unk2]
        check("lawful_causes lists an UNKNOWN realm's cause with risk 'unknown' (or not at all)",
              all(c["risk"] == "unknown" for c in unk_rows), str(unk_rows))
    if known_t:
        facts = council_division.table_facts(
            conn, {"kind": "press_claim", "args": {"def_top": known_t}})
        check("council table_facts: a KNOWN realm reads a band sentence",
              facts.startswith("The marshal's count"), facts)
        c3 = we.WarContext(conn, today)
        true_r = c3.strength(ptop) / max(1, c3.strength(known_t))
        ok_fealty = war_catalog._valid_demand_fealty(conn, c3, ptop, known_t)
        check("Demand fealty at KNOWN follows the band: only a true 2x+ passes",
              bool(ok_fealty) == (true_r >= 2.0 and c3.border_pair(ptop, known_t) is not None
                                  and c3.realm_top(ptop) != c3.realm_top(known_t)
                                  and c3._liege.get(known_t) != ptop)
              or not ok_fealty, f"{true_r} {ok_fealty}")

    # ------------------------------------------------------------- H
    print("H. bands and the blob")
    check("army bands are words, rising", rk.band_of(0, "army") != rk.band_of(5000, "army")
          and all(not any(ch.isdigit() for ch in rk.band_of(v, "army"))
                  for v in (0, 3, 50, 200, 600, 5000)))
    check("wealth bands are the purse phrases",
          rk.band_of(5, "wealth") != rk.band_of(5000, "wealth"))
    check("treasury bands are the coffers phrases",
          "coffers" in rk.band_of(5000, "treasury"))
    check("figure_words: REAL gives the caller the figures", rk.figure_words(rk.REAL, 10, 10) == (None, None))
    gw, mw = rk.figure_words(rk.KNOWN, 500, 300)
    check("figure_words: KNOWN gives two words", isinstance(gw, str) and isinstance(mw, str))
    check("figure_words: UNKNOWN gives nothing", rk.figure_words(rk.UNKNOWN, 500, 300) == (None, None))
    blob = rows(conn, "MATCH (g:GameState) RETURN g.knowledge_state")[0][0]
    check("the blob is compact JSON (< 1.5 KB with a few rows)",
          len(blob) < 1500 and json.loads(blob)["v"] == 1, str(len(blob)))


def main():
    print("=== knowledge probe ===")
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
