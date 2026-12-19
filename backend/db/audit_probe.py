"""
audit_probe.py — the steward's skim and the audit (Finances II, P3b).

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe audit_probe

Sections:
  A. honesty — the lean by trait, the 70% base over many stewards, the stored
     roll (once per steward, re-rolled only when the seated steward changes)
  B. the skim — 10-20% of the coin render, 0 when honest or no steward, the
     month step's coin move (treasury charge + the steward's purse credit are
     the same pence), no ledger line, the lower reported render
  C. the deed — exactly one Deed with the deterministic id, replay-safe, the
     lord does not know it; the counting-room witnesses (role-keyed, never the
     steward or the lord) learn it by 'saw' and are not asked twice
  D. the audit — one at a time, seven days, the 180-day window, failure reads
     clean and teaches nothing, success teaches via 'evidence', the fondness
     dampener (-15) and the support_mod seam, an honest steward reads clean
  E. the view — found_total_pence from the deeds the lord has learned; the
     steward's honesty is never in it
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import probe_fixtures  # noqa: E402
from db import world_paths  # noqa: E402
from db import finance_engine as fe  # noqa: E402
from db import finance_audit as fa  # noqa: E402
from db import deeds  # noqa: E402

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


def _rows(conn, q, p=None):
    return fe._rows(conn, q, p)


def _one(conn, q, p=None):
    return fe._one(conn, q, p)


# ---------------------------------------------------------------------------
# Fixtures (a throwaway copy of the world; probes build what they read)
# ---------------------------------------------------------------------------

def char(conn, cid, roles=(), traits=(), stw=10, gold=0):
    probe_fixtures.create_cypher(conn,
        "CREATE (c:Character {id: $id, name: $id, gold: $g, roles: $r, "
        "visible_traits: $t, hidden_traits: [], stewardship: $s, "
        "is_noble: false})",
        {"id": cid, "g": gold, "r": list(roles), "t": list(traits), "s": stw})


def node(conn, nid, ntype, blob="{}"):
    conn.execute("CREATE (n:LocationNode {id: $id, name: $id, type: $t, "
                 "blob: $b, polygon: '', footprint: '', visual_buildings: '', "
                 "visual_roads: ''})", {"id": nid, "t": ntype, "b": blob})


def contains(conn, a, b):
    conn.execute("MATCH (x:LocationNode {id: $a}), (y:LocationNode {id: $b}) "
                 "CREATE (x)-[:CONTAINS]->(y)", {"a": a, "b": b})


def located(conn, cid, nid):
    conn.execute("MATCH (c:Character {id: $c}), (n:LocationNode {id: $n}) "
                 "CREATE (c)-[:LOCATED_IN]->(n)", {"c": cid, "n": nid})


def fort_with_counting_room(conn, fid):
    node(conn, fid, "Fortification")
    node(conn, f"{fid}_keep", "Structure")
    node(conn, f"{fid}_count", "Room", json.dumps({"room_role": "counting"}))
    contains(conn, fid, f"{fid}_keep")
    contains(conn, f"{fid}_keep", f"{fid}_count")
    return f"{fid}_count"


def title(conn, tid, lord):
    conn.execute("CREATE (t:TitleNode {id: $id, name: $id, tier: 'Count', "
                 "gold: 10000, military_strength: 0, succession_law: '', "
                 "polygon: ''})", {"id": tid})
    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                 "CREATE (c)-[:HOLDS_TITLE]->(t)", {"c": lord, "t": tid})


def gold_of(conn, cid):
    return int(_one(conn, "MATCH (c:Character {id: $c}) RETURN "
                          "coalesce(c.gold, 0)", {"c": cid})[0])


def n_deeds(conn, did):
    return int(_one(conn, "MATCH (d:Deed {id: $d}) RETURN count(d)",
                    {"d": did})[0])


def ctx_for(steward, render, year=1066, month=10):
    return {"year": year, "month": month, "coin_render": render,
            "steward": ({"cid": steward, "stw": 10} if steward else None),
            "h01": fe.h01}


def dishonest_state(tid, steward):
    return {"steward": {tid: {"cid": steward, "stw": 10, "honest": False,
                              "honest_cid": steward}}}


def honest_state(tid, steward):
    return {"steward": {tid: {"cid": steward, "stw": 10, "honest": True,
                              "honest_cid": steward}}}


# ---------------------------------------------------------------------------
# A. honesty
# ---------------------------------------------------------------------------

def section_a(conn):
    print("\nA. honesty")
    p0 = fa.honest_p(set())
    check("base honesty is 70%", abs(p0 - 0.70) < 1e-9, str(p0))
    check("greedy+deceitful lean dishonest",
          fa.honest_p({"greedy", "deceitful"}) < p0 - 0.3,
          str(fa.honest_p({"greedy", "deceitful"})))
    check("ambitious leans dishonest", fa.honest_p({"ambitious"}) < p0)
    check("honest+just+diligent+pious lean honest",
          fa.honest_p({"honest", "just", "diligent", "pious"}) > p0 + 0.25,
          str(fa.honest_p({"honest", "just", "diligent", "pious"})))
    check("honesty is clamped",
          0 < fa.honest_p({"greedy", "deceitful", "ambitious", "grasping"})
          and fa.honest_p({"honest", "just", "diligent", "pious"}) < 1)

    n = sum(1 for i in range(600) if fa.honest_of(conn, f"nobody_{i}", fe.h01))
    check("a thousand-ish stewards: about 70% honest", 0.62 <= n / 600 <= 0.78,
          f"{n}/600")
    check("honest_of is a keyed die (stable)",
          all(fa.honest_of(conn, f"nobody_{i}", fe.h01)
              == fa.honest_of(conn, f"nobody_{i}", fe.h01) for i in range(40)))
    check("no steward -> honest", fa.honest_of(conn, "", fe.h01) is True)

    char(conn, "au_greedy", traits=("Greedy", "Deceitful", "Ambitious"))
    char(conn, "au_saint", traits=("Honest", "Just", "Pious", "Diligent"))
    check("honest_of reads the trait source (saint 97%, rogue 5%): the saint "
          "outlives the rogue over many keyed dice",
          sum(fa.honest_of(conn, "au_saint", lambda k, i=i: fe.h01(f"{k}{i}"))
              for i in range(300))
          > sum(fa.honest_of(conn, "au_greedy", lambda k, i=i: fe.h01(f"{k}{i}"))
                for i in range(300)) + 100)

    st = {}
    first = fa.snapshot_honesty(conn, st, "T1", "au_greedy", fe.h01)
    snap = st["steward"]["T1"]
    check("snapshot_honesty stores honest + the cid it was rolled for",
          snap["honest"] is first and snap["honest_cid"] == "au_greedy"
          and snap["cid"] == "au_greedy" and "stw" in snap, str(snap))
    snap["honest"] = not first                       # tamper: must be kept
    fa.snapshot_honesty(conn, st, "T1", "au_greedy", fe.h01)
    check("same steward: the stored roll is never re-rolled",
          st["steward"]["T1"]["honest"] is (not first))
    fa.snapshot_honesty(conn, st, "T1", "au_saint", fe.h01)
    check("a new steward is re-rolled for his own cid",
          st["steward"]["T1"]["honest_cid"] == "au_saint"
          and st["steward"]["T1"]["honest"]
          is fa.honest_of(conn, "au_saint", fe.h01))
    keeps = {"steward": {"T2": {"cid": "au_saint", "stw": 9}}}
    fa.snapshot_honesty(conn, keeps, "T2", "au_saint", fe.h01)
    check("an existing snapshot keeps its cid/stw",
          keeps["steward"]["T2"]["stw"] == 9
          and keeps["steward"]["T2"]["cid"] == "au_saint")


# ---------------------------------------------------------------------------
# B. the skim
# ---------------------------------------------------------------------------

def section_b(conn):
    print("\nB. the skim")
    char(conn, "au_s", roles=("Steward",), gold=100)
    char(conn, "au_lordB", gold=0)
    t = {"id": "au_tB", "tier": "Count", "gold": 5000,
         "holder_cid": "au_lordB"}
    st = dishonest_state("au_tB", "au_s")

    fracs = []
    for m in range(1, 25):
        key = f"1066-{m:02d}"
        s = fa.skim_for(st, "au_tB", 10000, key, fe.h01)
        fracs.append(s / 10000)
    check("a dishonest steward skims 10-20% every month (24 months)",
          all(0.10 <= f <= 0.20 for f in fracs) and min(fracs) < 0.14
          and max(fracs) > 0.16, f"{min(fracs):.3f}..{max(fracs):.3f}")
    check("the skim die is keyed (same month, same pence)",
          fa.skim_for(st, "au_tB", 777, "1066-03", fe.h01)
          == fa.skim_for(st, "au_tB", 777, "1066-03", fe.h01))
    check("an honest steward skims 0 for a year",
          all(fa.skim_for(honest_state("au_tB", "au_s"), "au_tB", 9000,
                          f"1067-{m:02d}", fe.h01) == 0 for m in range(1, 13)))
    check("no snapshot / no steward / no render -> 0",
          fa.skim_for({}, "au_tB", 9000, "1066-01", fe.h01) == 0
          and fa.skim_for({"steward": {"au_tB": {"cid": "", "honest": False,
                                                 "honest_cid": ""}}},
                          "au_tB", 9000, "1066-01", fe.h01) == 0
          and fa.skim_for(st, "au_tB", 0, "1066-01", fe.h01) == 0)
    stale = {"steward": {"au_tB": {"cid": "au_s", "honest": False,
                                    "honest_cid": "someone_else"}}}
    check("a roll made for another man is never charged to this one",
          fa.skim_for(stale, "au_tB", 9000, "1066-01", fe.h01) == 0)

    out = fa.month_step(conn, st, t, ctx_for("au_s", {"cA": 3000, "cB": 1000}))
    skim = -out["gold_delta"]
    check("month_step: a dishonest steward's skim is charged to the treasury",
          400 <= skim <= 800, str(out["gold_delta"]))
    check("month_step: reported render = true render - skim, strictly lower",
          out["reported_render"] == 4000 - skim and out["reported_render"]
          < 4000)
    check("month_step: no ledger line (the book is the steward's account)",
          out["lines"] == [])
    sk_flag = out["flags"].get("skim") or {}
    check("month_step: the flag carries cid, pence, month_key, and deterministic alibi",
          sk_flag.get("cid") == "au_s" and sk_flag.get("pence") == skim
          and sk_flag.get("month_key") == "1066-10"
          and sk_flag.get("alibi") in fa.STEWARD_ALIBIS and bool(sk_flag.get("alibi_text")),
          str(out["flags"]))
    check("month_step: executes nothing itself",
          gold_of(conn, "au_s") == 100)
    before = gold_of(conn, "au_s")
    for q, p in out["stmts"]:
        conn.execute(q, p)
    check("the credit statement lands exactly the skim in his purse "
          "(coin conserved with the treasury charge)",
          gold_of(conn, "au_s") - before == skim == -out["gold_delta"])

    # Honesty is read AT THE MONTH now (deed reactions P2 review: a thin
    # steward's opinion of his lord bends it and must not freeze at month 1),
    # so "honest" is a steward whose keyed die passes TODAY - a saint, with a
    # die well under his 97%.
    saint = next(f"au_hs{i}" for i in range(400)
                 if fe.h01(f"honest|au_hs{i}") < 0.85)
    char(conn, saint, roles=("Steward",), gold=100,
         traits=("Honest", "Just", "Pious", "Diligent"))
    hs = honest_state("au_tB", saint)
    out = fa.month_step(conn, hs, t, ctx_for(saint, {"cA": 3000}))
    check("month_step: an honest steward takes nothing",
          out["gold_delta"] == 0 and out["stmts"] == [] and out["flags"] == {}
          and out["reported_render"] == 3000)
    out = fa.month_step(conn, {}, t, ctx_for(None, {"cA": 3000}))
    check("month_step: no steward, no skim",
          out["gold_delta"] == 0 and out["reported_render"] == 3000)
    own = {"id": "au_tB", "tier": "Count", "gold": 5000,
           "holder_cid": "au_s"}
    out = fa.month_step(conn, dishonest_state("au_tB", "au_s"), own,
                        ctx_for("au_s", {"cA": 3000}))
    check("month_step: a holder who is his own steward robs no one",
          out["gold_delta"] == 0)
    # the month step rolls honesty itself when the sweep hands it a bare ctx
    fresh = {}
    fa.month_step(conn, fresh, t, ctx_for("au_s", {"cA": 3000}))
    check("month_step stores the honesty roll in the snapshot",
          "honest" in fresh["steward"]["au_tB"])


# ---------------------------------------------------------------------------
# C. the deed
# ---------------------------------------------------------------------------

def section_c(conn):
    print("\nC. the deed")
    count_room = fort_with_counting_room(conn, "au_fort")
    char(conn, "au_lordC")
    char(conn, "au_sC", roles=("Steward",))
    located(conn, "au_sC", "au_fort_count")
    flag = {"cid": "au_sC", "pence": 640, "month_key": "1066-10"}
    did = fa.record_skim_deed(conn, {}, "au_tC", flag, 400000, "au_lordC",
                              "au_fort", "")
    check("record_skim_deed returns the deterministic id",
          did == "deed_embezzlement_au_sC_au_tC_1066-10", str(did))
    again = fa.record_skim_deed(conn, {}, "au_tC", flag, 400000, "au_lordC",
                                "au_fort", "")
    check("re-calling returns the same id and duplicates nothing",
          again == did and n_deeds(conn, did) == 1)
    d = deeds.get(conn, did)
    check("it is an embezzlement against the lord's treasury, 640 pence",
          d and d["kind"] == "embezzlement" and d["victim_id"] == "au_lordC"
          and d["ref_id"] == "treasury_au_tC" and "pence:640" in d["facts"]
          and d["origin"] == "overnight", str(d))
    check("placed in the counting room when it can be found",
          d and d["place_id"] == count_room and d["fort_id"] == "au_fort",
          str(d and (d["place_id"], d["fort_id"])))
    check("the doer knows it; the steward is the actor, the lord the victim",
          sorted(deeds.involved(conn, did)) == [("au_lordC", "victim"),
                                                ("au_sC", "actor")])
    check("the lord does not know it", deeds.via_of(conn, "au_lordC", did) == "")
    check("the lord's known deeds hold no embezzlement",
          not [k for k in deeds.known_by(conn, "au_lordC")
               if k["kind"] == "embezzlement"])
    d2 = fa.record_skim_deed(conn, {}, "au_tC", {**flag, "month_key": "1066-11"},
                             400030, "au_lordC", "au_fort", "")
    check("a new month is a new deed",
          d2 == "deed_embezzlement_au_sC_au_tC_1066-11" and d2 != did)
    nf = fa.record_skim_deed(conn, {}, "au_tC", {**flag, "month_key": "1066-12"},
                             400060, "au_lordC", "", "")
    check("a fort that cannot be found still records",
          nf == "deed_embezzlement_au_sC_au_tC_1066-12" and n_deeds(conn, nf) == 1)

    # the witnesses: a second fort with a crowded counting house
    fort_with_counting_room(conn, "au_fort2")
    char(conn, "au_lordC2")
    char(conn, "au_sC2", roles=("Steward",))
    located(conn, "au_sC2", "au_fort2_count")
    eligible = []
    for i in range(14):
        cid = f"au_clerk_{i}"
        char(conn, cid, roles=(("Clerk",) if i % 2 else ("Butler",)))
        located(conn, cid, "au_fort2_count")
        eligible.append(cid)
    char(conn, "au_chamb", roles=("Chamberlain",))
    located(conn, "au_chamb", "au_fort2")
    eligible.append("au_chamb")
    char(conn, "au_groom", roles=("Groom",))
    located(conn, "au_groom", "au_fort2_count")
    char(conn, "au_cook", roles=("Cook",))
    located(conn, "au_cook", "au_fort2")
    # Slow-burn single keep-wide leak roll across 36 months (at most 1 witness per month,
    # low ~10-14% leak rate independent of counting-room headcount, zero-oracle saw_unknown default)
    leaked_months, saw_any, all_wits, leaked_vias = 0, [], set(), set()
    did2 = None
    for m_i in range(36):
        yr, mo = 1066 + m_i // 12, (m_i % 12) + 1
        fl_i = {"cid": "au_sC2", "pence": 900, "month_key": f"{yr:04d}-{mo:02d}"}
        d_i = fa.record_skim_deed(conn, {}, "au_tC2", fl_i, 400000 + m_i * 30,
                                  "au_lordC2", "au_fort2", "")
        if did2 is None:
            did2 = d_i
        w_rows = _rows(conn, "MATCH (c:Character)-[k:KNOWS_DEED]->(d:Deed {id: $d}) "
                             "WHERE k.via IN ['saw', 'saw_unknown'] RETURN c.id, k.via ORDER BY c.id", {"d": d_i})
        if w_rows:
            leaked_months += 1
            saw_any.append((d_i, [r[0] for r in w_rows]))
            all_wits.update(r[0] for r in w_rows)
            leaked_vias.update(r[1] for r in w_rows)
    check("single keep-wide leak roll: low rate across 36 months, at most 1 witness per month",
          0 < leaked_months <= 14 and all(len(ws) == 1 for _, ws in saw_any),
          f"leaked={leaked_months}/36 sample={saw_any[:3]}")
    check("every witness is a counting-room role in that fort (and defaults to zero-oracle saw_unknown)",
          all_wits <= set(eligible) and "saw_unknown" in leaked_vias,
          f"wits={all_wits} vias={leaked_vias}")
    check("the groom, the cook, the steward and the lord are never witnesses",
          not ({"au_groom", "au_cook", "au_sC2", "au_lordC2"} & all_wits))
    check("the steward knows it as its doer",
          deeds.via_of(conn, "au_sC2", did2) == "did")
    hit_did, hit_wits = saw_any[0]
    hit_mkey = hit_did.rsplit("_", 1)[-1]
    again2 = fa.record_skim_deed(conn, {}, "au_tC2", {"cid": "au_sC2", "pence": 900, "month_key": hit_mkey},
                                 400000, "au_lordC2", "au_fort2", "")
    saw2 = [r[0] for r in _rows(
        conn, "MATCH (c:Character)-[k:KNOWS_DEED]->(d:Deed {id: $d}) "
              "WHERE k.via IN ['saw', 'saw_unknown'] RETURN c.id ORDER BY c.id", {"d": hit_did})]
    check("a replay finds the same witness and duplicates nothing",
          again2 == hit_did and saw2 == hit_wits and n_deeds(conn, hit_did) == 1)
    check("witnesses_for is deterministic",
          fa.witnesses_for(conn, hit_did, "au_fort2", exclude={"au_sC2", "au_lordC2"})
          == fa.witnesses_for(conn, hit_did, "au_fort2", exclude={"au_sC2", "au_lordC2"}))


# ---------------------------------------------------------------------------
# D. the audit
# ---------------------------------------------------------------------------

BASE = 400000


def _state_with(conn, tid, steward, honest=False):
    st = fe._load_state(conn)
    st.setdefault("steward", {})[tid] = {"cid": steward, "stw": 10,
                                         "honest": honest,
                                         "honest_cid": steward}
    st.pop("audit", None)
    fe._save_state(conn, st)
    return st


def section_d(conn):
    print("\nD. the audit")
    fort_with_counting_room(conn, "au_fortD")
    char(conn, "au_lordD")
    char(conn, "au_sD", roles=("Steward",), stw=10)
    char(conn, "au_auditor", roles=("Chancellor",), stw=12)
    title(conn, "au_tD", "au_lordD")
    _state_with(conn, "au_tD", "au_sD")

    # three skims: one outside the 180-day window, two inside
    ids = {}
    for key, back, pence in (("1066-01", 250, 500), ("1066-07", 100, 700),
                             ("1066-08", 70, 650)):
        ids[key] = fa.record_skim_deed(
            conn, {}, "au_tD", {"cid": "au_sD", "pence": pence,
                                "month_key": key},
            BASE - back, "au_lordD", "au_fortD", "")
    # a skim of ANOTHER treasury by the same man must not be found
    # (recorded straight through the door: record_skim_deed's id is keyed on
    # steward + month, so a second treasury of his in one month would dedupe)
    other = deeds.record(
        conn, "embezzlement", "au_sD", victim_id="au_lordD",
        ref_id="treasury_au_tOther", facts=["pence:9999"], origin="overnight",
        fort_id="au_fortD", minute=(BASE - 70) * 1440 + 600,
        deed_id="deed_embezzlement_au_sD_other")
    check("fixtures: four deeds recorded", all(ids.values()) and other)

    r = fa.start_audit(conn, "au_nobody", "au_tD", "au_auditor", day_ord=BASE)
    check("start_audit: not your seal -> refused", not r["ok"], str(r))
    r = fa.start_audit(conn, "au_lordD", "au_tD", "au_sD", day_ord=BASE)
    check("start_audit: a steward does not audit himself", not r["ok"], str(r))
    r = fa.start_audit(conn, "au_lordD", "au_tD", "au_missing", day_ord=BASE)
    check("start_audit: needs a real auditor", not r["ok"], str(r))
    r = fa.start_audit(conn, "au_lordD", "au_tD", "au_auditor", day_ord=BASE)
    check("start_audit: seven days", r.get("ok") and r["due_day"] == BASE + 7,
          str(r))
    st = fe._load_state(conn)
    a = st["audit"]["au_tD"]
    check("the audit is stored {by, due_day, support_mod}",
          a["by"] == "au_auditor" and a["due_day"] == BASE + 7
          and a["support_mod"] == 0, str(a))
    r = fa.start_audit(conn, "au_lordD", "au_tD", "au_auditor", day_ord=BASE + 1)
    check("one audit at a time", not r["ok"], str(r))

    check("nothing resolves before the due day",
          fa.resolve_audits(conn, st, BASE + 6, lambda k: 0.0) == []
          and "au_tD" in st["audit"])

    # failure first: it must teach the lord nothing
    res = fa.resolve_audits(conn, st, BASE + 7, lambda k: 0.999)
    check("a failed audit reads clean and finds nothing",
          len(res) == 1 and res[0]["clean"] and res[0]["found"] == []
          and not res[0]["success"], str(res))
    check("the failed audit taught the lord nothing",
          deeds.via_of(conn, "au_lordD", ids["1066-07"]) == "")
    check("the audit is cleared and a tiding is left",
          "au_tD" not in st["audit"] and st["tidings"]
          and "order" in st["tidings"][-1])
    check("resolving again the same day does nothing",
          fa.resolve_audits(conn, st, BASE + 7, lambda k: 0.0) == [])

    def run(h, support=0, fond=None, by="au_auditor"):
        conn.execute("MATCH (a:Character {id: $a})-[o:OPINION_OF]->"
                     "(b:Character {id: $b}) DELETE o",
                     {"a": by, "b": "au_sD"})
        if fond is not None:
            conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                         "CREATE (a)-[:OPINION_OF {score: $s}]->(b)",
                         {"a": by, "b": "au_sD", "s": fond})
        s = _state_with(conn, "au_tD", "au_sD")
        ok = fa.start_audit(conn, "au_lordD", "au_tD", by, day_ord=BASE)
        s = fe._load_state(conn)
        s["audit"]["au_tD"]["support_mod"] = support
        res = fa.resolve_audits(conn, s, ok["due_day"], h)[0]
        fe._save_state(conn, s)          # the orchestrator saves after the pass
        return res

    plain = run(lambda k: 0.4)
    check("plain: auditor 12+8 vs steward 10+10 -> margin 0, even odds",
          plain["margin"] == 0 and abs(plain["p"] - 0.5) < 1e-9
          and plain["fond_mod"] == 0, str(plain))
    check("plain: the roll (0.4 < 0.5) succeeds", plain["success"])
    # that success has already taught the lord; reset him for the remaining
    # tests by clearing his knowledge of the skims
    conn.execute("MATCH (c:Character {id: 'au_lordD'})-[k:KNOWS_DEED]->"
                 "(d:Deed {kind: 'embezzlement'}) DELETE k")

    fond = run(lambda k: 0.4, fond=50)
    check("fond auditor (OPINION_OF >= 40): the margin falls by exactly 15",
          fond["fond_mod"] == 15 and fond["margin"] == plain["margin"] - 15,
          str(fond))
    check("fond auditor: the same die now FAILS (dampened)",
          not fond["success"] and fond["p"] < plain["p"], str(fond))
    check("fond auditor: nothing learned",
          deeds.via_of(conn, "au_lordD", ids["1066-07"]) == "")
    edge = run(lambda k: 0.4, fond=39)
    check("OPINION_OF 39 is not fond", edge["fond_mod"] == 0
          and edge["success"])
    conn.execute("MATCH (c:Character {id: 'au_lordD'})-[k:KNOWS_DEED]->"
                 "(d:Deed {kind: 'embezzlement'}) DELETE k")
    sup = run(lambda k: 0.4, support=5)
    check("support_mod bends the margin by exactly its size",
          sup["support_mod"] == 5 and sup["margin"] == plain["margin"] - 5
          and sup["p"] < plain["p"], str(sup))

    won = run(lambda k: 0.0)
    want = sorted([ids["1066-07"], ids["1066-08"]])
    check("success finds every skim of the last 180 days, no older, no other "
          "treasury's", sorted(won["found"]) == want
          and ids["1066-01"] not in won["found"]
          and other not in won["found"], str(won["found"]))
    check("total_pence is the sum of the found skims", won["total_pence"] == 1350,
          str(won["total_pence"]))
    check("the lord learned them via 'evidence'",
          all(deeds.via_of(conn, "au_lordD", d) == "evidence" for d in want))
    check("the older skim and the other treasury's stay unknown",
          deeds.via_of(conn, "au_lordD", ids["1066-01"]) == ""
          and deeds.via_of(conn, "au_lordD", other) == "")
    check("a found skim leaves a tiding that names the sum",
          "unaccounted" in won["tiding"] and "£" in won["tiding"],
          won["tiding"])
    s = fe._load_state(conn)
    check("the last result is stored for the book",
          s["audit_last"]["au_tD"]["found"] == 2
          and s["audit_last"]["au_tD"]["total_pence"] == 1350
          and not s["audit_last"]["au_tD"]["clean"], str(s.get("audit_last")))
    check("the tidings list is capped",
          len(s["tidings"]) <= fa.TIDINGS_KEEP)

    # an honest steward: even a won audit reads clean
    fort_with_counting_room(conn, "au_fortE")
    char(conn, "au_lordE")
    char(conn, "au_sE", roles=("Steward",), stw=10)
    title(conn, "au_tE", "au_lordE")
    _state_with(conn, "au_tE", "au_sE", honest=True)
    fa.start_audit(conn, "au_lordE", "au_tE", "au_auditor", day_ord=BASE)
    s = fe._load_state(conn)
    res = fa.resolve_audits(conn, s, BASE + 7, lambda k: 0.0)
    check("an honest steward's audit, however well won, reads clean",
          res and res[0]["clean"] and res[0]["found"] == []
          and res[0]["success"], str(res))


# ---------------------------------------------------------------------------
# E. the view
# ---------------------------------------------------------------------------

def section_e(conn):
    print("\nE. the view")
    s = fe._load_state(conn)
    t = {"id": "au_tD", "tier": "Count", "gold": 0, "holder_cid": "au_lordD"}
    v = fa.view(conn, s, t)
    check("view: found_total_pence is what the lord has learned",
          v["found_total_pence"] == 1350 and v["found_count"] == 2, str(v))
    check("view: no audit pending after the roll", v["audit_pending"] is False
          and v["audit_due_day"] is None)
    check("view: the last audit result is shown",
          v["last_audit"] and v["last_audit"]["found"] == 2)
    check("view: the steward's honesty is never shown",
          "honest" not in json.dumps(v) and "steward" not in v)
    fe_state = {"audit": {"au_tD": {"by": "au_auditor", "due_day": BASE + 9,
                                    "support_mod": 0, "lord": "au_lordD"}}}
    v2 = fa.view(conn, fe_state, t)
    check("view: a pending audit shows its due day",
          v2["audit_pending"] and v2["audit_due_day"] == BASE + 9
          and v2["audit_by"] == "au_auditor", str(v2))
    v3 = fa.view(conn, {}, {"id": "au_tZ", "holder_cid": "au_lordE"})
    check("view: a lord who has learned nothing sees nothing found",
          v3["found_total_pence"] == 0 and v3["found_count"] == 0)


def section_f(conn):
    """fix2 E1: a steward can only steal coin that is there - the skim is a share of the render that
    REACHED the title (net of tribute and the gage), once per county title, and it is cut to what
    the chest holds with the steward's credit cut by the same pence."""
    print("\nF. the skim is bounded by what reached the title")
    import datetime
    from db import finance_sweep as fsw
    t = {"id": "au_tF", "tier": "Count", "gold": 5000, "holder_cid": "au_lordF"}
    # month_step reads the net render when the sweep hands one, the gross otherwise
    ctx = ctx_for("au_s", {"cA": 4000})
    ctx["audit_render"] = {"cA": 500}
    out = fa.month_step(conn, dishonest_state("au_tF", "au_s"), t, ctx)
    sk = -out["gold_delta"]
    check("month_step skims the net render, not the gross (500 net of 4000: at most 20% of 500)",
          0 < sk <= 100 and out["reported_render"] == 500 - sk, str((sk, out["reported_render"])))
    # bound_skim: the cut rides the purse statement, the flag and the debit together
    def fresh():
        return fa.month_step(conn, dishonest_state("au_tF", "au_s"), t, ctx_for("au_s", {"cA": 4000}))
    a = fresh()
    full = -a["gold_delta"]
    fa.bound_skim(a, full + 50)
    check("bound_skim: a chest that holds enough changes nothing",
          -a["gold_delta"] == full and a["flags"]["skim"]["pence"] == full)
    b = fresh()
    cut = max(1, full // 3)
    fa.bound_skim(b, cut)
    check("bound_skim: a short chest cuts the debit, the steward's credit and the flag to the SAME pence",
          -b["gold_delta"] == cut and b["flags"]["skim"]["pence"] == cut
          and b["stmts"][0][1]["d"] == cut and b["reported_render"] == 4000 - cut, str(b))
    c = fresh()
    fa.bound_skim(c, 0)
    check("bound_skim: an empty chest is skimmed of nothing (no statement, no flag, no debit)",
          c["gold_delta"] == 0 and c["stmts"] == [] and c["flags"] == {} and c["reported_render"] == 4000, str(c))
    d_ = fresh()
    fa.bound_skim(d_, -300)
    check("bound_skim: a chest already below nothing is skimmed of nothing",
          d_["gold_delta"] == 0 and d_["flags"] == {})
    # the sweep: each county title is skimmed on its OWN net render; the top title is not skimmed over all
    # of its counties (the double skim), and the tribute and the gage come off first
    for tid in ("au_tX", "au_tY"):
        conn.execute("CREATE (t:TitleNode {id: $id, name: $id, tier: 'Count', gold: 9000, "
                     "military_strength: 0, succession_law: '', polygon: ''})", {"id": tid})
    state = {"steward": {"au_tX": {"cid": "au_s", "stw": 10, "honest": False, "honest_cid": "au_s"},
                         "au_tY": {"cid": "au_s", "stw": 10, "honest": False, "honest_cid": "au_s"}}}
    tx = {"id": "au_tX", "tier": "Count", "gold": 9000, "holder": "au_lordF", "is_player": True, "name": "X"}
    ty = {"id": "au_tY", "tier": "Count", "gold": 9000, "holder": "au_lordF", "is_player": True, "name": "Y"}
    render_of = {"au_tX": {"county": "cX", "coin": 5000, "tribute": 500, "gaged_d": 500},
                 "au_tY": {"county": "cY", "coin": 2000, "tribute": 0, "gaged_d": 0}}
    orig_people = fsw._people_month
    fsw._people_month = lambda *a_, **k_: None
    try:
        res = fsw.month_modules(conn, fe, state, [tx, ty], render_of, {}, datetime.date(1066, 10, 1),
                                datetime.date(1066, 10, 1).toordinal(), datetime.date(1066, 10, 1).toordinal(),
                                {}, econ=None)
    finally:
        fsw._people_month = orig_people
    skx = ((res["au_tX"]["outs"].get("finance_audit") or {}).get("flags") or {}).get("skim") or {}
    sky = ((res["au_tY"]["outs"].get("finance_audit") or {}).get("flags") or {}).get("skim") or {}
    check("the sweep skims a county title on the render net of tribute and gage (4000: 400..800)",
          400 <= int(skx.get("pence", 0)) <= 800, str(skx))
    check("the top title is skimmed on its OWN county only (2000: 200..400, never over both counties)",
          200 <= int(sky.get("pence", 0)) <= 400, str(sky))


def main():
    print("=== audit probe (the steward's skim and the audit) ===")
    db_dir = world_paths.db_file()
    print(f"world: {db_dir}")
    db = kuzu.Database(db_dir)
    conn = kuzu.Connection(db)
    try:
        fe.ensure_schema(conn)
        deeds.configure(conn)
        section_a(conn)
        section_b(conn)
        section_c(conn)
        section_d(conn)
        section_e(conn)
        section_f(conn)
    finally:
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
