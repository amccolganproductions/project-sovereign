"""
supports_retrofit_probe.py - the SUPPORTS retrofit (matters epic A3 / B4).

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe supports_retrofit_probe

  A. a murder through death_engine.kill: the victim's HEIR (the eldest living
     child, captured before succession) and a rival of the victim at opinion
     <= -40 are beneficiaries; a rival at -10, the younger child, the doer
     and the victim are not
  B. the heir never sides with the killer: stake_of is wronged (negative), the
     oath rail does not swear him automatically, learning the deed LOWERS his
     opinion of the killer; a rival of the victim who does not KNOW the deed
     gets no automatic swear (and does once he knows)
  C. the old SUPPORTS behaviour is kept: a gift-taker of the accused swears at
     (True, 1.0), a gift receiver's opinion of the giver rises on the gift
  D. perjury: the accused is the perjury deed's beneficiary and knows it
  E. a theft names the thief's living spouse (never a dead one)
  F. a GUILTY doom wrongs a knowing beneficiary once (re-run: no second bump;
     the victim's kin, the one who does not know and the dead are untouched);
     a pardon moves nothing
  G. the crooked judge: a beneficiary judge, or one who owes a beneficiary
     (opinion >= 40, or kin), leans the doom LIGHT (no wite) and leaves
     `crooked_judge` on the case and a log line; an honest judge does not; the
     heir of the victim does not make a judge crooked
  H. the back-fill doctor (glad-deeds, revision 11): adds the expected
     beneficiaries to a deed with none (open case or under a year old), skips
     a settled deed older than a year, leaves a deed that has one alone, and a
     second run adds nothing
  J. the rope and the shire: condemn-then-pardon wrongs nobody; condemn-then-
     hang wrongs the knowing glad once; a shire doom names the SHERIFF as
     judge; a crooked sheriff leans light and leaves the marker
  I. slander and brawl are catalogued; a span-recorded slander names the
     victim's rivals
"""
import contextlib
import datetime
import io
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import world_paths  # noqa: E402
from db import finance_engine as fe  # noqa: E402
from db import deeds, supports  # noqa: E402
from db import death_engine as dth  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import justice_engine as je  # noqa: E402
from db import world_doctors as wd  # noqa: E402
from db import span_pursuits as sp_mod  # noqa: E402
from db.placeholder_generator import insert_placeholder_char  # noqa: E402
from db.supports_probe import char, edge  # noqa: E402  (fixtures reused)
import dialogue_actions as dax  # noqa: E402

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


def soul(conn, cid, age=30, gender="Male", dead=False):
    insert_placeholder_char(conn, cid, cid, datetime.date(1066 - age, 6, 15),
                            gender, is_noble=False, roles=["Resident"])
    if dead:
        conn.execute("MATCH (c:Character {id: $id}) SET c.is_dead = true, "
                     "c.death_cause = 'illness'", {"id": cid})


def parent(conn, p, k):
    conn.execute("MATCH (a:Character {id: $p}), (b:Character {id: $k}) "
                 "CREATE (a)-[:IS_PARENT_OF]->(b)", {"p": p, "k": k})


def wed(conn, a, b):
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:MARRIED_TO]->(b)", {"a": a, "b": b})


def rival(conn, r, v, opinion):
    de._ensure_flag_edge(conn, r, v, "IS_RIVAL")
    edge(conn, r, v, "OPINION_OF", opinion)


def op(conn, a, b):
    return deeds._score(conn, a, b, "OPINION_OF")


def bens(conn, did):
    return sorted(deeds.beneficiaries(conn, did))


def heirs(conn, did):
    """The deed's heir(s): recorded under the role 'heir' (a motive), never
    'beneficiary' (Argon W1: a distant heir must not be glad of the killer)."""
    return sorted(c for c, r in deeds.involved(conn, did) if r == "heir")


def knows(conn, c, did):
    v = deeds.via_of(conn, c, did)
    return bool(v) and v not in ("saw_unknown", "told_unknown")


def seat(conn, node, lord):
    """A fort that is also the capital of a title its `lord` holds: the soke
    lord and the county lord of anything placed there."""
    conn.execute("MATCH (n:LocationNode {id: $id}) DETACH DELETE n", {"id": node})
    conn.execute("CREATE (n:LocationNode {id: $id, name: $id, type: 'Fortification', "
                 "blob: '{}', polygon: '', footprint: '', visual_buildings: '', "
                 "visual_roads: ''})", {"id": node})
    tid = "t_" + node
    conn.execute("MATCH (t:TitleNode {id: $id}) DETACH DELETE t", {"id": tid})
    conn.execute("CREATE (t:TitleNode {id: $id, name: $id, tier: 'Count', "
                 "gold: 0, military_strength: 0, succession_law: '', "
                 "polygon: ''})", {"id": tid})
    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                 "CREATE (c)-[:HOLDS_TITLE]->(t)", {"c": lord, "t": tid})
    conn.execute("MATCH (t:TitleNode {id: $t}), (n:LocationNode {id: $n}) "
                 "CREATE (t)-[:CAPITAL_LOCATION]->(n)", {"t": tid, "n": node})


def case_for(conn, key, crime, accused, victim, did, fort="rt_seat",
             state="accused"):
    conn.execute("MATCH (k:CaseNode {id: $k}) DELETE k", {"k": "case_" + key})
    cid = je.mint_case(conn, key, crime, accused_id=accused, victim_id=victim,
                       fort_id=fort, county_id=fort, court="hall",
                       minted_minute=1440 * 50, state=state, deed_id=did)
    return je.case_of(conn, cid)


def capture(fn, *a, **k):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        out = fn(*a, **k)
    return out, buf.getvalue()


# ---------------------------------------------------------------------------

STATE = {}


def section_a(conn):
    print("\nA. a murder names its glad")
    for c, age in (("rt_V", 50), ("rt_K1", 25), ("rt_K2", 20), ("rt_X", 35),
                   ("rt_R1", 40), ("rt_R2", 41)):
        soul(conn, c, age)
    parent(conn, "rt_V", "rt_K1")
    parent(conn, "rt_V", "rt_K2")
    rival(conn, "rt_R1", "rt_V", -50)
    rival(conn, "rt_R2", "rt_V", -10)
    r = dth.kill(conn, "rt_V", "slain", at_minute=500000 * 1440 + 600,
                 killer_cid="rt_X")
    check("fixture: the victim died by a killer", bool(r) and r.get("dead") == "rt_V",
          str(r))
    did = deeds.death_id("rt_V")
    STATE["murder"] = did
    d = deeds.get(conn, did)
    check("fixture: a murder deed with the killer as actor",
          bool(d) and d["kind"] == "murder"
          and ("rt_X", "actor") in deeds.involved(conn, did), str(d))
    got = bens(conn, did)
    check("the heir (eldest living child, captured before succession) is "
          "recorded as HEIR, not as a glad beneficiary",
          heirs(conn, did) == ["rt_K1"] and "rt_K1" not in got,
          str((heirs(conn, did), got)))
    # kill() severs the dead man's IS_RIVAL flag edges (death_narrative.on_death,
    # step before the death deed) - so a rival can only be glad through kill()
    # if kill captures the rivals first, as it does the heir.
    check("through kill(): the rival at -50 is glad too",
          "rt_R1" in got, str(got))
    check("the younger child is not (one heir)", "rt_K2" not in got)
    check("a rival at only -10 is not glad", "rt_R2" not in got)
    check("the doer and the victim never are",
          "rt_X" not in got and "rt_V" not in got)
    check("glad without knowing: the heir does not know it yet",
          not knows(conn, "rt_K1", did) and not knows(conn, "rt_R1", did))
    # The same rules on a murder recorded directly (victim still holding his
    # rivalries): the rival test in isolation from kill()'s own severing.
    for c, age in (("rt_V2", 50), ("rt_H2", 25), ("rt_Q1", 40), ("rt_Q2", 41)):
        soul(conn, c, age)
    parent(conn, "rt_V2", "rt_H2")
    rival(conn, "rt_Q1", "rt_V2", -50)
    rival(conn, "rt_Q2", "rt_V2", -10)
    did2 = deeds.record_death(conn, "rt_V2", "slain", killer_id="rt_X",
                              minute=500000 * 1440 + 700, heir_id="rt_H2")
    STATE["murder2"] = did2
    got2 = bens(conn, did2 or "")
    check("recorded directly: the rival at -50 glad, not the rival at -10, "
          "never the doer or the victim; the heir under his own role",
          got2 == ["rt_Q1"] and heirs(conn, did2 or "") == ["rt_H2"],
          str((got2, heirs(conn, did2 or ""))))


def section_b(conn):
    print("\nB. the heir never sides with the killer")
    did = STATE["murder"]
    d = deeds.get(conn, did)
    kind, w = deeds.stake_of(conn, "rt_K1", d)
    check("stake_of: the heir is WRONGED (kin, negative), not 'beneficiary'",
          kind != "beneficiary" and w < 0, str((kind, w)))
    did2 = STATE["murder2"]
    d2 = deeds.get(conn, did2)
    kind_r, w_r = deeds.stake_of(conn, "rt_Q1", d2)
    check("stake_of: the rival who is glad stays glad (positive)",
          kind_r == "beneficiary" and w_r > 0, str((kind_r, w_r)))
    kind_h, w_h = deeds.stake_of(conn, "rt_H2", d2)
    check("stake_of: the recorded-directly heir is wronged too",
          kind_h != "beneficiary" and w_h < 0, str((kind_h, w_h)))
    case = case_for(conn, "rt_b", "murder", "rt_X", "rt_V", did)
    edge(conn, "rt_K1", "rt_X", "OPINION_OF", 0)
    sw, p = je.oath_answer(conn, case, "rt_K1")
    check("oath_answer: the heir is NOT the automatic (True, 1.0)",
          not (sw is True and p == 1.0), str((sw, p)))
    case2 = case_for(conn, "rt_b2", "murder", "rt_X", "rt_V2", did2)
    edge(conn, "rt_Q1", "rt_X", "OPINION_OF", 0)
    sw, p = je.oath_answer(conn, case2, "rt_Q1")
    check("a rival of the victim who does NOT know the deed: no automatic swear",
          not (sw is True and p == 1.0), str((sw, p)))
    deeds.learn(conn, "rt_Q1", did2, "told", 500001 * 1440)
    sw, p = je.oath_answer(conn, case2, "rt_Q1")
    check("...once he knows it he swears without a roll (glad of the man)",
          sw is True and p == 1.0, str((sw, p)))
    sw, p = je.oath_answer(conn, case2, "rt_H2")
    check("the directly-recorded heir is not the automatic swear either",
          not (sw is True and p == 1.0), str((sw, p)))
    before = op(conn, "rt_K1", "rt_X")
    deeds.learn(conn, "rt_K1", did, "told", 500001 * 1440)
    after = op(conn, "rt_K1", "rt_X")
    check("learning the deed LOWERS the heir's opinion of the killer",
          after < before, f"{before} -> {after}")


def section_c(conn):
    print("\nC. the gift: the old behaviour is kept")
    for c, g in (("rc_S", 5000), ("rc_C", 0), ("rc_L", 0)):
        char(conn, c, gold=g)
    skim = deeds.record(conn, "embezzlement", "rc_S", victim_id="rc_L",
                        ref_id="treasury_rc", facts=["pence:300"],
                        origin="overnight", minute=500000 * 1440,
                        deed_id="deed_embezzlement_rc_S_1")
    check("fixture: the skim deed has no beneficiary yet (no spouse)",
          bool(skim) and bens(conn, skim) == [], str(bens(conn, skim or "")))
    edge(conn, "rc_C", "rc_S", "OPINION_OF", 0)
    moved = dax._give_gold(conn, "rc_S", "rc_C", 12)
    check("fixture: the 12d gift moved", moved == 12)
    check("the receiver is a beneficiary of the skim",
          bens(conn, skim) == ["rc_C"], str(bens(conn, skim)))
    check("the gift receiver's opinion of the giver RISES on the gift",
          op(conn, "rc_C", "rc_S") > 0, str(op(conn, "rc_C", "rc_S")))
    case = case_for(conn, "rt_c", "embezzlement", "rc_S", "rc_L", skim)
    sw, p = je.oath_answer(conn, case, "rc_C")
    check("the gift-taker of the accused still swears at (True, 1.0)",
          sw is True and p == 1.0, str((sw, p)))


def section_d(conn):
    print("\nD. perjury names the accused")
    for c in ("rd_A", "rd_acc", "rd_help"):
        soul(conn, c)
    case = case_for(conn, "rt_d", "theft", "rd_A", "rd_acc", "")
    case["accuser_id"] = "rd_acc"
    ids = je.record_perjury(conn, case, ["rd_help"], 60)
    check("a perjury deed is recorded", len(ids) == 1, str(ids))
    if not ids:
        return
    check("the accused is its beneficiary (never its doer)",
          bens(conn, ids[0]) == ["rd_A"]
          and ("rd_A", "actor") not in deeds.involved(conn, ids[0]),
          str(deeds.involved(conn, ids[0])))
    check("...and he knows it (he stood in the court)",
          knows(conn, "rd_A", ids[0]))


def section_e(conn):
    print("\nE. a theft names the thief's spouse")
    for c in ("re_T", "re_W", "re_Wd", "re_V"):
        soul(conn, c)
    soul(conn, "re_T2")
    soul(conn, "re_W2", dead=True)
    wed(conn, "re_T", "re_W")
    wed(conn, "re_T2", "re_W2")
    d = deeds.record(conn, "theft", "re_T", victim_id="re_V",
                     minute=500000 * 1440, origin="play")
    check("the thief's spouse is the beneficiary", bens(conn, d) == ["re_W"],
          str(bens(conn, d)))
    d2 = deeds.record(conn, "theft", "re_T2", victim_id="re_V",
                      minute=500000 * 1440 + 5, origin="play")
    check("a dead spouse is not", bens(conn, d2) == [], str(bens(conn, d2)))


def theft(conn, key, thief, victim, bene, learners=()):
    did = deeds.record(conn, "theft", thief, victim_id=victim,
                       minute=500002 * 1440, origin="play", deed_id=key,
                       beneficiary_ids=list(bene))
    for c in learners:
        deeds.learn(conn, c, did, "told", 500002 * 1440 + 10)
    return did


def at_place(conn, cid, loc):
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                 "CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": loc})


def section_f(conn):
    print("\nF. a guilty doom wrongs the glad; a pardon moves nothing")
    for c in ("rf_L", "rf_T", "rf_V", "rf_B1", "rf_B2", "rf_B3", "rf_B5",
              "rf_T2", "rf_V2", "rf_B6"):
        soul(conn, c)
    seat(conn, "rt_seat", "rf_L")
    # User's rule (WP-TRUTH): _wrong_glad reads only souls who heard the doom
    # (at the court's hall / audience) rather than global omniscient beneficiaries.
    for b in ("rf_B1", "rf_B2", "rf_B3", "rf_B5", "rf_B6"):
        at_place(conn, b, "rt_seat")
    conn.execute("MATCH (c:Character {id: 'rf_T'}) SET c.gold = 1000")
    conn.execute("MATCH (c:Character {id: 'rf_T2'}) SET c.gold = 1000")
    parent(conn, "rf_V", "rf_B3")            # B3 is the victim's kin
    did = theft(conn, "deed_rt_f1", "rf_T", "rf_V",
                ["rf_B1", "rf_B2", "rf_B3", "rf_B5"], learners=["rf_B1", "rf_B3"])
    conn.execute("MATCH (c:Character {id: 'rf_B5'}) SET c.is_dead = true")
    for b in ("rf_B1", "rf_B2", "rf_B3", "rf_B5"):
        edge(conn, b, "rf_L", "OPINION_OF", 0)
    case = case_for(conn, "rt_f1", "theft", "rf_T", "rf_V", did)
    res = je.apply_doom(conn, case["id"], "bot", by="lord", at_abs=1440 * 51)
    check("the doom lands", res.get("ok") is True, str(res))
    ten = -10
    try:
        from db import council_engine
        ten = int(council_engine.DISMISS_STAKE_PTS["supporter"])
    except Exception as exc:
        print(f"  (council weight unread: {exc})")
    check("the knowing beneficiary resents the JUDGE by the council's weight",
          op(conn, "rf_B1", "rf_L") == ten == -10, str(op(conn, "rf_B1", "rf_L")))
    check("the beneficiary who does not know the deed is untouched",
          op(conn, "rf_B2", "rf_L") == 0)
    check("the victim's kin (he is not sorry) is untouched",
          op(conn, "rf_B3", "rf_L") == 0)
    check("a beneficiary who died between the deed and the doom is untouched",
          op(conn, "rf_B5", "rf_L") == 0)
    det = je.case_of(conn, case["id"])["detail_obj"]
    check("the marker is written on the case",
          det.get("glad_wronged") == ["rf_B1"], str(det))
    again = je._wrong_glad(conn, case["id"], "bot", "lord")
    check("re-run (a replay / re-doom): no second bump",
          again == [] and op(conn, "rf_B1", "rf_L") == -10,
          str((again, op(conn, "rf_B1", "rf_L"))))
    # a pardon
    did2 = theft(conn, "deed_rt_f2", "rf_T2", "rf_V2", ["rf_B6"],
                 learners=["rf_B6"])
    edge(conn, "rf_B6", "rf_L", "OPINION_OF", 0)
    case2 = case_for(conn, "rt_f2", "theft", "rf_T2", "rf_V2", did2)
    res2 = je.apply_doom(conn, case2["id"], "pardon", by="lord",
                         at_abs=1440 * 52)
    check("a pardon lands", res2.get("ok") is True, str(res2))
    check("a PARDON moves nothing for the beneficiary",
          op(conn, "rf_B6", "rf_L") == 0
          and not (je.case_of(conn, case2["id"])["detail_obj"]
                   .get("glad_wronged")))
    # the cap
    cap_ids = [f"rf_C{i}" for i in range(11)]
    for c in cap_ids:
        soul(conn, c)
        at_place(conn, c, "rt_seat")
        edge(conn, c, "rf_L", "OPINION_OF", 0)
    soul(conn, "rf_T3")
    soul(conn, "rf_V3")
    did3 = theft(conn, "deed_rt_f3", "rf_T3", "rf_V3", cap_ids,
                 learners=cap_ids)
    case3 = case_for(conn, "rt_f3", "theft", "rf_T3", "rf_V3", did3)
    first = je._wrong_glad(conn, case3["id"], "bot", "lord")
    check("at most 8 beneficiaries resent one doom", len(first) == 8,
          str(len(first)))


def sitting_case(conn, tag, accused, victim, did):
    """A case whose moot roll is certainly GUILTY (h01 over the 0.85 ceiling
    of the clear chance), so the guilty half runs."""
    for n in range(2000):
        key = f"rt_g_{tag}_{n}"
        if je.h01(f"case_{key}|sitting") >= 0.9:
            return case_for(conn, key, "theft", accused, victim, did)
    raise RuntimeError("no guilty roll found")


def section_g(conn):
    print("\nG. the crooked judge")
    for c in ("rg_V", "rg_T1", "rg_T2", "rg_T3", "rg_Jc", "rg_Js", "rg_Jo",
              "rg_Jk", "rg_B", "rg_H", "rg_Jh"):
        soul(conn, c)
    for t in ("rg_T1", "rg_T2", "rg_T3"):
        # nobles: a commoner's petty wrong may draw the stocks (C9) instead
        # of the fine, which would hide the wite we compare
        conn.execute("MATCH (c:Character {id: $t}) SET c.gold = 1000, "
                     "c.is_noble = true", {"t": t})
    # B is the beneficiary; Jc IS one
    did1 = theft(conn, "deed_rt_g1", "rg_T1", "rg_V", ["rg_Jc", "rg_B"])
    case1 = sitting_case(conn, "1", "rg_T1", "rg_V", did1)
    doom1, out = capture(je.doom_at_sitting, conn, case1, "rg_Jc", 60, [], "hall")
    det1 = je.case_of(conn, case1["id"])["detail_obj"]
    check("a beneficiary judge: the doom is GUILTY but leans light (no wite)",
          doom1.get("ok") and doom1.get("kind") == "guilty"
          and int(doom1.get("wite_paid") or 0) == 0
          and int(doom1.get("bot_paid") or 0) > 0, str(doom1))
    check("...the fact is left on the case", det1.get("crooked_judge") == "rg_Jc",
          str(det1))
    check("...and logged", f"[justice] crooked judge rg_Jc on {case1['id']}" in out,
          out[-300:])
    # an honest judge, same crime
    did2 = theft(conn, "deed_rt_g2", "rg_T2", "rg_V", ["rg_B"])
    case2 = sitting_case(conn, "2", "rg_T2", "rg_V", did2)
    doom2, out2 = capture(je.doom_at_sitting, conn, case2, "rg_Js", 60, [], "hall")
    det2 = je.case_of(conn, case2["id"])["detail_obj"]
    check("an honest judge dooms the standard wite besides",
          doom2.get("kind") == "guilty" and int(doom2.get("wite_paid") or 0) > 0,
          str(doom2))
    check("...and leaves no marker", "crooked_judge" not in det2
          and "crooked judge" not in out2)
    # the guilty doom through the sitting wrongs the knowing beneficiary of
    # the HONEST case (the judge here is the stamped Js)
    # thresholds, tested on _crooked_judge directly
    did3 = theft(conn, "deed_rt_g3", "rg_T3", "rg_V", ["rg_B"])
    case3 = case_for(conn, "rt_g3", "theft", "rg_T3", "rg_V", did3)
    edge(conn, "rg_Jo", "rg_B", "OPINION_OF", 39)
    check("opinion of a beneficiary at 39: not crooked",
          not je._crooked_judge(conn, case3, "rg_Jo"))
    edge(conn, "rg_Jo", "rg_B", "OPINION_OF", 40)
    check("opinion of a beneficiary at 40: crooked (the audit's number)",
          je._crooked_judge(conn, case3, "rg_Jo") and supports.OWES_SCORE == 40)
    parent(conn, "rg_Jk", "rg_B")
    check("kin of a beneficiary: crooked", je._crooked_judge(conn, case3, "rg_Jk"))
    check("a stranger: not crooked", not je._crooked_judge(conn, case3, "rg_Js"))
    # the victim's heir does not make a judge crooked
    parent(conn, "rg_V", "rg_H")
    deeds.add_beneficiary(conn, did3, "rg_H")
    edge(conn, "rg_Jh", "rg_H", "OPINION_OF", 80)
    check("a judge who loves the victim's HEIR is not crooked (the heir is wronged)",
          not je._crooked_judge(conn, case3, "rg_Jh"))
    check("the heir as judge is not crooked either",
          not je._crooked_judge(conn, case3, "rg_H"))
    # the player is never touched
    conn.execute("MATCH (c:Character {id: 'rg_B'}) SET c.roles = ['Player']")
    check("the player's own judgement is never touched",
          not je._crooked_judge(conn, case3, "rg_B"))
    conn.execute("MATCH (c:Character {id: 'rg_B'}) SET c.roles = ['Resident']")


def section_h(conn):
    print("\nH. the back-fill doctor")
    now = deeds._now(conn)
    check("fixture: the game clock reads", now > 1000 * 1440, str(now))
    docs = [d for d in wd.REGISTRY if d.name == "glad-deeds"]
    check("registered as migration revision 11; WORLD_REVISION >= 11",
          len(docs) == 1 and docs[0].revision == 11 and wd.WORLD_REVISION >= 11
          and docs[0].phase == wd.MIGRATION)
    for c, age in (("rh_V", 50), ("rh_K1", 30), ("rh_K2", 20), ("rh_X", 35),
                   ("rh_R1", 40), ("rh_R2", 41), ("rh_T", 30), ("rh_W", 30),
                   ("rh_V2", 40), ("rh_Vold", 60), ("rh_Kold", 30),
                   ("rh_Vopen", 60), ("rh_Kopen", 30), ("rh_Tk", 30),
                   ("rh_Wk", 30), ("rh_Z", 30), ("rh_Told", 30),
                   ("rh_Wold", 30)):
        soul(conn, c, age)
    parent(conn, "rh_V", "rh_K1")
    parent(conn, "rh_V", "rh_K2")
    rival(conn, "rh_R1", "rh_V", -60)
    rival(conn, "rh_R2", "rh_V", -10)
    conn.execute("MATCH (c:Character {id: 'rh_V'}) SET c.is_dead = true")
    wed(conn, "rh_T", "rh_W")
    wed(conn, "rh_Tk", "rh_Wk")
    wed(conn, "rh_Told", "rh_Wold")
    parent(conn, "rh_Vold", "rh_Kold")
    parent(conn, "rh_Vopen", "rh_Kopen")
    conn.execute("MATCH (c:Character {id: 'rh_Vold'}) SET c.is_dead = true")
    conn.execute("MATCH (c:Character {id: 'rh_Vopen'}) SET c.is_dead = true")

    def bare(kind, actor, victim, key, minute):
        did = deeds.record(conn, kind, actor, victim_id=victim, minute=minute,
                           origin="play", deed_id=key)
        conn.execute("MATCH (c:Character)-[r:INVOLVED_IN]->(d:Deed {id: $d}) "
                     "WHERE r.role = 'beneficiary' DELETE r", {"d": did})
        return did

    recent = now - 10 * 1440
    old = now - 400 * 1440
    m1 = bare("murder", "rh_X", "rh_V", "deed_rt_h_murder", recent)
    t1 = bare("theft", "rh_T", "rh_V2", "deed_rt_h_theft", recent + 1)
    mo = bare("murder", "rh_X", "rh_Vold", "deed_rt_h_old", old)
    mop = bare("murder", "rh_X", "rh_Vopen", "deed_rt_h_open", old + 1)
    to = bare("theft", "rh_Told", "rh_V2", "deed_rt_h_theft_old", old + 2)
    conn.execute("MATCH (k:CaseNode {id: 'case_rt_h_open'}) DELETE k")
    je.mint_case(conn, "rt_h_open", "murder", accused_id="rh_X",
                 victim_id="rh_Vopen", court="hall",
                 minted_minute=old, state="accused", deed_id=mop)
    kept = bare("theft", "rh_Tk", "rh_V2", "deed_rt_h_kept", recent + 2)
    deeds.add_beneficiary(conn, kept, "rh_Z")
    check("fixture: the bare deeds have no beneficiary",
          all(bens(conn, d) == [] for d in (m1, t1, mo, mop, to)))

    _r, out = capture(wd._mig_glad_deeds, conn)
    check("the murder gains the -60 rival (glad) and its heir (eldest living "
          "child, under the role 'heir')",
          bens(conn, m1) == ["rh_R1"] and heirs(conn, m1) == ["rh_K1"],
          str((bens(conn, m1), heirs(conn, m1))))
    check("the rival at -10 and the younger child are not named",
          "rh_R2" not in bens(conn, m1) and "rh_K2" not in bens(conn, m1))
    check("the theft gains the thief's spouse", bens(conn, t1) == ["rh_W"],
          str(bens(conn, t1)))
    check("a settled deed older than a year is skipped",
          bens(conn, mo) == [] and bens(conn, to) == [],
          str((bens(conn, mo), bens(conn, to))))
    check("an old deed with an OPEN case is back-filled (its heir)",
          heirs(conn, mop) == ["rh_Kopen"], str(heirs(conn, mop)))
    check("a deed that already has a beneficiary is left alone",
          bens(conn, kept) == ["rh_Z"], str(bens(conn, kept)))
    check("one summary line, naming the approximation",
          "[doctor] glad-deeds:" in out and "deeds," in out
          and "heirs approximated by eldest child" in out, out[-300:])
    before = deeds._one(conn, "MATCH ()-[r:INVOLVED_IN {role: 'beneficiary'}]->"
                              "(:Deed) RETURN count(r)")[0]
    _r2, out2 = capture(wd._mig_glad_deeds, conn)
    after = deeds._one(conn, "MATCH ()-[r:INVOLVED_IN {role: 'beneficiary'}]->"
                             "(:Deed) RETURN count(r)")[0]
    check("a second run adds nothing", before == after, f"{before} -> {after}")
    check("...and says so", "glad-deeds: 0 deeds, 0 beneficiaries" in out2,
          out2[-300:])
    check("no doctor failure was printed", "skipped:" not in out + out2,
          (out + out2)[-300:])


def section_i(conn):
    print("\nI. slander and brawl")
    check("slander and brawl are catalogued",
          "slander" in deeds.KINDS and "brawl" in deeds.KINDS)
    for c in ("ri_S", "ri_V", "ri_R1", "ri_R2", "ri_B1", "ri_B2"):
        soul(conn, c)
    rival(conn, "ri_R1", "ri_V", -50)
    rival(conn, "ri_R2", "ri_V", -10)
    did = sp_mod._record_span_deed(conn, "slander", "ri_S", victim_id="ri_V",
                                   now_min=500000 * 1440, text="a slander")
    check("a span-recorded slander is a deed", bool(did)
          and deeds.get(conn, did)["kind"] == "slander", str(did))
    if did:
        check("it names the victim's rival at -50 (not the one at -10, nor "
              "the slanderer)", bens(conn, did) == ["ri_R1"], str(bens(conn, did)))
    bid = sp_mod._record_span_deed(conn, "brawl", "ri_B1",
                                   partner_ids=("ri_B2",),
                                   now_min=500000 * 1440 + 3, text="a brawl")
    check("a brawl is a deed and names no one glad",
          bool(bid) and bens(conn, bid) == [], str(bid))


def section_j(conn):
    print("\nJ. the rope falls late; the shire's judge is the sheriff")
    from db import punishments, shire_session, clergy_gen
    for c in ("rj_L", "rj_T1", "rj_T2", "rj_V", "rj_B1", "rj_B2", "rj_T3",
              "rj_T4"):
        soul(conn, c)
    seat(conn, "rj_seat", "rj_L")
    for t in ("rj_T1", "rj_T2", "rj_T3", "rj_T4"):
        conn.execute("MATCH (c:Character {id: $t}) SET c.gold = 1000, "
                     "c.is_noble = true", {"t": t})
    for b in ("rj_B1", "rj_B2"):
        at_place(conn, b, "rj_seat")
        edge(conn, b, "rj_L", "OPINION_OF", 0)
    # condemn, then pardon before dawn: nobody resents the lord
    did1 = theft(conn, "deed_rt_j1", "rj_T1", "rj_V", ["rj_B1"],
                 learners=["rj_B1"])
    case1 = case_for(conn, "rt_j1", "theft", "rj_T1", "rj_V", did1,
                     fort="rj_seat")
    r1, out1 = capture(je.apply_doom, conn, case1["id"], "hang", by="lord",
                       at_abs=1440 * 51)
    det1 = je.case_of(conn, case1["id"])["detail_obj"]
    check("the lord condemns", r1.get("kind") == "condemned", str((r1, out1)))
    check("condemned: no resentment yet",
          op(conn, "rj_B1", "rj_L") == 0 and not det1.get("glad_wronged"),
          str((op(conn, "rj_B1", "rj_L"), det1.get("glad_wronged"))))
    r1p = je.apply_doom(conn, case1["id"], "pardon", by="lord",
                        at_abs=1440 * 51 + 60)
    check("the lord pardons before dawn", r1p.get("ok") is True, str(r1p))
    check("pardoned: still no resentment",
          op(conn, "rj_B1", "rj_L") == 0
          and not je.case_of(conn, case1["id"])["detail_obj"].get(
              "glad_wronged"))
    # condemn, then hang at dawn: exactly one bump
    did2 = theft(conn, "deed_rt_j2", "rj_T2", "rj_V", ["rj_B2"],
                 learners=["rj_B2"])
    case2 = case_for(conn, "rt_j2", "theft", "rj_T2", "rj_V", did2,
                     fort="rj_seat")
    r2, out2 = capture(je.apply_doom, conn, case2["id"], "hang", by="lord",
                       at_abs=1440 * 51)
    check("a second condemned", r2.get("kind") == "condemned", str((r2, out2)))
    check("...no resentment before dawn", op(conn, "rj_B2", "rj_L") == 0)
    dawn = int(r2.get("dawn") or 0)
    hanged, out2b = capture(punishments.fire_due_executions, conn, dawn + 1,
                            set(), {})
    check("the rope falls", "rj_T2" in (hanged or []),
          str((hanged, out2b[-300:])))
    check("hanged: the glad resent the lord ONCE",
          op(conn, "rj_B2", "rj_L") == -10
          and je.case_of(conn, case2["id"])["detail_obj"].get(
              "glad_wronged") == ["rj_B2"],
          str(op(conn, "rj_B2", "rj_L")))
    # the shire: the sheriff is the judge
    county = "rj_seat"
    sid = clergy_gen._cid("sheriff", county, 0)
    insert_placeholder_char(conn, sid, sid, datetime.date(1020, 6, 15), "Male",
                            is_noble=False,
                            roles=["Resident", shire_session.SHERIFF_ROLE])
    check("the sheriff is found", shire_session.sheriff_of(
        conn, county, create=True) == sid)
    soul(conn, "rj_B3")
    at_place(conn, "rj_B3", "rj_seat")
    edge(conn, "rj_B3", sid, "OPINION_OF", 0)
    did3 = theft(conn, "deed_rt_j3", "rj_T3", "rj_V", ["rj_B3"],
                 learners=["rj_B3"])
    case3 = case_for(conn, "rt_j3", "theft", "rj_T3", "rj_V", did3,
                     fort="rj_seat")
    check("the shire's judge of record is the sheriff, never the lord",
          je._judge_of(conn, case3, "shire") == sid != "rj_L",
          je._judge_of(conn, case3, "shire"))
    d3, o3 = capture(je.shire_doom_guilty, conn, case3, county, 60, [], [])
    det3 = je.case_of(conn, case3["id"])["detail_obj"]
    check("an honest sheriff: standard doom, no marker",
          int(d3.get("wite_paid") or 0) > 0 and "crooked_judge" not in det3
          and "crooked judge" not in o3, str((d3, det3)))
    check("the knowing glad resent the SHERIFF, not the lord",
          op(conn, "rj_B3", sid) == -10 and op(conn, "rj_B3", "rj_L") == 0
          and det3.get("judged_by") == sid, str(det3))
    # a crooked sheriff: he is a beneficiary of the deed
    did4 = theft(conn, "deed_rt_j4", "rj_T4", "rj_V", [sid, "rj_B3"])
    case4 = case_for(conn, "rt_j4", "theft", "rj_T4", "rj_V", did4,
                     fort="rj_seat")
    d4, o4 = capture(je.shire_doom_guilty, conn, case4, county, 60, [], [])
    det4 = je.case_of(conn, case4["id"])["detail_obj"]
    check("a crooked sheriff leans light (no wite)",
          int(d4.get("wite_paid") or 0) == 0
          and int(d4.get("bot_paid") or 0) > 0, str(d4))
    check("...the marker and the log line",
          det4.get("crooked_judge") == sid
          and f"[justice] crooked judge {sid} on {case4['id']}" in o4,
          str((det4, o4[-300:])))
    check("public wrappers", callable(je.release_from_gaol)
          and callable(je.save_case_detail))
    je.save_case_detail(conn, case4["id"], dict(det4, probe_mark=1))
    check("save_case_detail writes the detail",
          je.case_of(conn, case4["id"])["detail_obj"].get("probe_mark") == 1)


def main():
    print("=== supports retrofit probe (matters A3/B4) ===")
    db_dir = world_paths.db_file()
    print(f"world: {db_dir}")
    db = kuzu.Database(db_dir)
    conn = kuzu.Connection(db)
    try:
        fe.ensure_schema(conn)
        deeds.configure(conn)
        je.configure(conn)
        for sec in (section_a, section_b, section_c, section_d, section_e,
                    section_f, section_g, section_h, section_i, section_j):
            sec(conn)
    finally:
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
