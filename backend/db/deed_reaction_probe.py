"""
deed_reaction_probe.py - DEED REACTIONS P1: the stance, the rules decider, the
echo, severity and the new beneficiaries (plan ~/.claude/plans/deed-reactions.md
sections 3-5, 10), through the real doors on souls minted into a world copy.

Pins:
  A. CATALOGUE   every kind carries subjects / weigh / sides / benefit; a
                 subject role is one of the kind's roles; GLAD_RULES stays the
                 legacy seven
  B. BETROTHAL   the match chain (religion_mechanics.betroth -> life_deeds.
                 betrothal) records both sealing rulers as 'arranger'; groom and
                 bride take PARTY stances by rule (stance_by 'rule', a day, a
                 why key); a bride with a lover, no desire and a wide age gap is
                 unwilling, and her own regard of the arrangers falls
  C. THE ECHO    the bride's mother (kin, same fort) echoes against both
                 arrangers once (echo_day set); her sister in ANOTHER fort does
                 not; a rival who learns later leans the other way, a friend
                 with her; a second pass moves no one; an arranger is never an
                 echo's receiver; a parish self-match (no arranger) echoes
                 nothing
  D. MURDER      the victim's kin grieve (and fall hard), the murderer's brother
                 is against but falls LESS than a stranger, a rival of the
                 victim is a glad beneficiary, the heir decides: an Ambitious
                 heir who thought ill of the dead approves and does not fall; a
                 fond heir grieves
  E. SEVERITY    a bystander's fall scales by severity / 4 (assault exactly as
                 before); the victim's own fall is never scaled
  F. BENEFIT     an assault's victim's rival is a beneficiary at 0.35; an
                 execution names the accuser of the case against the dead
  G. SLIGHT      the slapped is aggrieved; her husband, a witness who learned
                 FIRST, gets the echo when her stance is written (party path)
  H. NO VIEW     the doer and the player take no stance
  I. LIFE        a birth: the mother glad, her sister approving; a natural
                 death: the dead's kin grieve, a stranger is neutral
  J. KNOWN LINES the bride's known_lines carries the betrothal and her stance
                 - only when another of its people is by or named (her own
                 presence counts for nothing)
  M. NO DOUBLE   a crime's victim's kin fall once (react), never echo on top
  N. NO LEARNERS the dead learn nothing of their death or funeral, a newborn
                 nothing of its naming, a dead knower takes no stance; a bride
                 who arranged her own match is in the cast before the groom
                 learns (his PARTY move reaches her)
  O. RANKING     a theft known as a bystander outranks five glad births in
                 the four pressing slots
  P. SUPPORTERS  an assault's glad rival is no supporter of the assailant
                 (supports.stands_with) until he is fond of him
  Q. PERF        a public burst never reads the player per knower
  R. WORLD-GEN   a world-gen deed learned in play takes a stance; the backfill
                 none
  T. ECHO LATCH  a receiver tied to both subjects takes the strongest echo
  K. KUZU 10     no NULL in the five new KNOWS_DEED columns (deed_batch's raw
                 CREATE included)
  L. OLD WORLD   a KNOWS_DEED forged without the columns gains them through
                 deeds.ensure_schema AND schema.ensure_migrations; its old edge
                 reads '' / 0

Runs on a COPY of the world (never the live file), through the runner:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe deed_reaction_probe
"""
import datetime
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

from db import world_paths  # noqa: E402
from db import deed_batch  # noqa: E402
from db import deed_catalog  # noqa: E402
from db import deeds  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import justice_engine as je  # noqa: E402
from db import life_deeds  # noqa: E402
from db import religion_mechanics as rm  # noqa: E402
from db import schema  # noqa: E402
from db.placeholder_generator import insert_placeholder_char  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


def finish():
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    for f in FAILED:
        print(f"  FAILED: {f}")
    sys.exit(1 if FAILED else 0)


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def one(conn, q, p=None):
    r = rows(conn, q, p)
    return r[0] if r else None


_n = {"i": 0}


def soul(conn, tag, year, age=30, gender="Male", room="", traits=()):
    _n["i"] += 1
    cid = f"drp_{tag}_{_n['i']}"
    insert_placeholder_char(conn, cid, f"Name{_n['i']} of {tag}",
                            datetime.date(year - age, 3, 3), gender,
                            roles=["Resident"], visible_traits=list(traits))
    if room:
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                     "CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": room})
    return cid


def edge(conn, table, a, b, score=None):
    if score is None:
        conn.execute(f"MATCH (x:Character {{id: $a}}), (y:Character {{id: $b}}) "
                     f"CREATE (x)-[:{table}]->(y)", {"a": a, "b": b})
    else:
        conn.execute(f"MATCH (x:Character {{id: $a}}), (y:Character {{id: $b}}) "
                     f"CREATE (x)-[:{table} {{score: $s}}]->(y)",
                     {"a": a, "b": b, "s": int(score)})


def parent(conn, p, c):
    edge(conn, "IS_PARENT_OF", p, c)


def marry(conn, a, b):
    for x, y in ((a, b), (b, a)):
        conn.execute("MATCH (x:Character {id: $a}), (y:Character {id: $b}) "
                     "CREATE (x)-[:MARRIED_TO {wed: date('1060-01-01')}]->(y)",
                     {"a": x, "b": y})


def score(conn, table, a, b):
    r = one(conn, f"MATCH (x:Character {{id: $a}})-[r:{table}]->"
                  f"(y:Character {{id: $b}}) RETURN r.score", {"a": a, "b": b})
    return int(r[0] or 0) if r else 0


def st(conn, cid, did):
    return deeds.stance_of(conn, cid, did)


def roles_on(conn, did):
    return deeds.involved(conn, did)


def pick_forts(conn):
    got = rows(conn,
               "MATCH (f:LocationNode)-[:CONTAINS]->(s:LocationNode)"
               "-[:CONTAINS]->(r:LocationNode) WHERE f.type = 'Fortification' "
               "AND s.type = 'Structure' AND r.type = 'Room' "
               "RETURN f.id, r.id ORDER BY f.id, r.id")
    if not got:
        return []
    fort, room = got[0]
    # "there": any other room NOT under that fort (another fort's, a town's)
    inside = {r[0] for r in rows(
        conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS*1..5]->"
              "(l:LocationNode) RETURN l.id", {"f": fort})}
    for (rid,) in rows(conn, "MATCH (l:LocationNode) WHERE l.type = 'Room' "
                             "RETURN l.id ORDER BY l.id"):
        if rid not in inside:
            return [(fort, room), ("", rid)]
    return [(fort, room)]


# ---------------------------------------------------------------------------

def section_catalogue():
    print("\nA. the catalogue")
    cat = deed_catalog.CATALOG
    # 95 = 87 + the commodities deeds (open_granary, hoard_in_dearth,
    # claim_wreck, return_wreck, ravage_lands) + the market crimes
    # (forestalling, false_measure, smuggling)
    # 99 = 95 + the four feast kinds (scarcity P4: feast_modest / feast_grand / feast_lavish /
    # feast_in_dearth)
    # 109 = 101 + the Word: battle, siege, storming, fall_of_place, peace_made (W5),
    # broken_confidence (W4b) + Knights II: left_unpaid (K1b), knight_retired (K5m)
    # 114 = 109 + the economy rebalance (10-28): relief_paid, relief_forgiven, aid_asked,
    # subsidy_levied, left_service
    # 116 = 114 + the swearing deeds (Epic A, A9): refused_fealty, crowned
    # 121 = 116 + the fight kinds (Epic B): spared_foe, struck_yielding, duel_fought,
    # refused_challenge, looted_dead
    # 125 = 121 + the plot deeds (Epic C, C1): plot_begun, conspired, pledged, informed
    # 132 = 126 on base + C6a informer_service, spy_defected + C6b kin_informant,
    # envoy_defected, office_handed_off + C7 extorted
    # 134 = 132 + C8 sold_secret, opened_gate; 139 = + marriage under strain P1: divorce, repudiation, annulment, khul, concubine_put_aside; 140 = + P6 faith_declared; 141 = + CONVERSION V3 converted; 142 = + V4b church_seized; 143 = + paternity pregnancy; 144 = + WP-S2 alms
    check("A every kind has a REACTIONS entry (167 kinds: + bribe_taken, parole_broken; 165 before)",
          len(cat) == 167 and "bribe_taken" in cat and deed_catalog.REACTIONS.get("bribe_taken") == ((), "crime", "wrong", ()) and "parole_broken" in cat and deed_catalog.REACTIONS.get("parole_broken") == (deed_catalog._V, "statecraft", "state", ()) and "wrecking" in cat and "broken_vow" in cat and "testified" in cat and "false_witness" in cat and "hallmote_ruling" in cat and "judgement" in cat and "rite_attended" in cat and "godparent" in cat and "public_punishment" in cat and "overrule_choice" in cat and "pregnancy" in cat and "sold_secret" in cat and "opened_gate" in cat and "informer_service" in cat and "spy_defected" in cat and "kin_informant" in cat and "envoy_defected" in cat and "office_handed_off" in cat and "extorted" in cat and "left_unpaid" in cat and "relief_forgiven" in cat and "plot_begun" in cat and "witch_hex" in cat and set(cat) == set(deed_catalog.REACTIONS),
          str(len(cat)))
    weighs = {"", "crime", "bond", "jilt", "office", "rite", "inherit", "life",
              "loss", "favour", "gain", "statecraft"}
    sides = {"", "wrong", "joy", "grief", "grievance", "houses", "state"}
    bad = [k for k, s in cat.items() if s.weigh not in weighs
           or s.sides not in sides
           or any(r not in s.roles and r not in ("victim", "beneficiary")
                  for r in s.subjects)
           or (s.subjects and not s.weigh)]
    check("A every subject role is the kind's own, every weigher/side known",
          not bad, str(bad))
    check("A GLAD_RULES is still the legacy seven", len(deeds.GLAD_RULES) == 7,
          str(deeds.GLAD_RULES))
    check("A assault's beneficiaries are small (0.35), murder's the classic 0.7",
          deed_catalog.benefit_weight("assault", 0.7) == 0.35
          and deed_catalog.benefit_weight("murder", 0.7) == 0.7)
    check("A the betrothal's subjects are groom and bride, weighed as a bond",
          cat["betrothal"].subjects == ("groom", "bride")
          and cat["betrothal"].weigh == "bond")


def section_betrothal(conn, year, here, there, today):
    print("\nB. the betrothal (match chain) and C. the echo")
    groom = soul(conn, "groom", year, 50, "Male", here)
    bride = soul(conn, "bride", year, 18, "Female", here)
    lover = soul(conn, "lover", year, 20, "Male", there)
    father = soul(conn, "father", year, 45, "Male", here)    # arranger 1
    lord2 = soul(conn, "lord2", year, 55, "Male", there)     # arranger 2
    mother = soul(conn, "mother", year, 42, "Female", here)
    sister = soul(conn, "sister", year, 20, "Female", there)
    rival = soul(conn, "rival", year, 19, "Female", here)
    friend = soul(conn, "friend", year, 19, "Female", here)
    for k in (bride, sister):
        parent(conn, father, k)
        parent(conn, mother, k)
    marry(conn, father, mother)
    edge(conn, "IS_LOVER", bride, lover)
    edge(conn, "IS_LOVER", lover, bride)
    edge(conn, "ATTRACTION_TO", bride, groom, -80)
    edge(conn, "OPINION_OF", bride, groom, -50)
    edge(conn, "ATTRACTION_TO", groom, bride, 90)
    edge(conn, "IS_RIVAL", rival, bride)
    edge(conn, "IS_FRIEND", friend, bride)
    for c in (mother, sister, rival, friend):
        edge(conn, "OPINION_OF", c, father, 0)
        edge(conn, "OPINION_OF", c, lord2, 0)
    edge(conn, "OPINION_OF", bride, father, 0)
    wed = datetime.date.fromordinal(today + 60)
    ok = rm.betroth(conn, groom, bride, wed, deed=True,
                    arrangers=(father, lord2))
    check("B the promise stood", ok)
    did = one(conn, "MATCH (c:Character {id: $b})-[:INVOLVED_IN]->(d:Deed) "
                    "WHERE d.kind = 'betrothal' RETURN d.id ORDER BY d.id",
              {"b": bride})
    did = did[0] if did else ""
    check("B a betrothal deed was minted", bool(did))
    inv = roles_on(conn, did)
    check("B both sealing rulers are recorded as 'arranger'",
          (father, "arranger") in inv and (lord2, "arranger") in inv, str(inv))
    sb, sg = st(conn, bride, did), st(conn, groom, did)
    check("B the bride took a PARTY stance by rule, with a day and a why",
          sb.get("stance") in deeds.PARTY_STANCES and sb.get("stance_by") == "rule"
          and sb.get("stance_day", 0) > 0 and sb.get("stance_why"), str(sb))
    check("B the groom took a PARTY stance by rule",
          sg.get("stance") in deeds.PARTY_STANCES and sg.get("stance_by") == "rule",
          str(sg))
    check("B a bride with a lover, no desire and a wide gap is unwilling",
          sb.get("stance") == "unwilling", str(sb))
    check("B an arranger takes no stance (he did it)",
          st(conn, father, did).get("stance") == "", str(st(conn, father, did)))
    check("B the bride's own regard of the arranger fell (party move)",
          score(conn, "OPINION_OF", bride, father) == -deeds.PARTY_MOVE,
          str(score(conn, "OPINION_OF", bride, father)))
    # C. the echo
    sm = st(conn, mother, did)
    want = int(round(deeds.ECHO_BASE * -1.0 * deeds.ECHO_KIN))
    check("C the mother (kin, same fort) learned it and holds a view",
          sm.get("stance") in deeds.ONLOOKER_STANCES, str(sm))
    check("C the mother echoes the bride against BOTH arrangers",
          score(conn, "OPINION_OF", mother, father) == want
          and score(conn, "OPINION_OF", mother, lord2) == want,
          f"{score(conn, 'OPINION_OF', mother, father)} / "
          f"{score(conn, 'OPINION_OF', mother, lord2)} want {want}")
    check("C the mother's echo is marked (echo_day)", sm.get("echo_day", 0) > 0,
          str(sm))
    ss = st(conn, sister, did)
    check("C the sister in ANOTHER fort knows it but takes no echo",
          bool(ss) and ss.get("echo_day") == 0
          and score(conn, "OPINION_OF", sister, lord2) == 0, str(ss))
    check("C the arranger father receives no echo toward his co-arranger",
          score(conn, "OPINION_OF", father, lord2) == 0,
          str(score(conn, "OPINION_OF", father, lord2)))
    # a rival and a friend who learn later (the learn-path echo)
    deeds.learn(conn, rival, did, "told", queue=False)
    deeds.learn(conn, friend, did, "told", queue=False)
    rw = int(round(deeds.ECHO_BASE * -1.0 * -deeds.ECHO_RIVAL))
    fw = int(round(deeds.ECHO_BASE * -1.0 * deeds.ECHO_FRIEND))
    check("C a rival who learns later leans the other way",
          score(conn, "OPINION_OF", rival, lord2) == rw,
          f"{score(conn, 'OPINION_OF', rival, lord2)} want {rw}")
    check("C a friend who learns later leans with her",
          score(conn, "OPINION_OF", friend, lord2) == fw,
          f"{score(conn, 'OPINION_OF', friend, lord2)} want {fw}")
    # once and only once: replay the bride's stance through a fresh context
    before = score(conn, "OPINION_OF", mother, father)
    ctx = {}
    deeds._stance_ctx(conn, ctx, did)
    deeds._after_stance(conn, bride, "unwilling", de.now_abs(conn), ctx)
    check("C a second pass echoes nothing (echo_day holds)",
          score(conn, "OPINION_OF", mother, father) == before,
          f"{before} -> {score(conn, 'OPINION_OF', mother, father)}")
    # a parish self-match: no arranger, no echo
    g2 = soul(conn, "g2", year, 24, "Male", here)
    b2 = soul(conn, "b2", year, 22, "Female", here)
    m2 = soul(conn, "m2", year, 48, "Female", here)
    parent(conn, m2, b2)
    edge(conn, "OPINION_OF", b2, g2, -60)
    edge(conn, "ATTRACTION_TO", b2, g2, -70)
    rm.betroth(conn, g2, b2, wed, deed=True)
    d2 = one(conn, "MATCH (c:Character {id: $b})-[:INVOLVED_IN]->(d:Deed) "
                   "WHERE d.kind = 'betrothal' RETURN d.id ORDER BY d.id",
             {"b": b2})
    d2 = d2[0] if d2 else ""
    check("C a self-match records no arranger",
          bool(d2) and not any(r == "arranger" for _c, r in roles_on(conn, d2)))
    check("C ...and its bride's mother takes no echo (no one to turn on)",
          st(conn, m2, d2).get("echo_day") == 0, str(st(conn, m2, d2)))
    return bride, groom, did


def section_murder(conn, year, here):
    print("\nD. murder: kin, the doer's kin, the rival, the heir")
    now = de.now_abs(conn)
    M = soul(conn, "murderer", year, 35, "Male", here)
    V = soul(conn, "victim", year, 40, "Male", here)
    P = soul(conn, "vparent", year, 70, "Male", here)
    K = soul(conn, "vbrother", year, 38, "Male", here)
    PM = soul(conn, "mparent", year, 66, "Female", here)
    MB = soul(conn, "mbrother", year, 33, "Male", here)
    RV = soul(conn, "vrival", year, 41, "Male", here)
    H = soul(conn, "heir", year, 30, "Male", here, traits=("Ambitious",))
    S = soul(conn, "stranger", year, 30, "Male", here)
    parent(conn, P, V)
    parent(conn, P, K)
    parent(conn, PM, M)
    parent(conn, PM, MB)
    edge(conn, "IS_RIVAL", RV, V)
    edge(conn, "OPINION_OF", RV, V, -60)
    edge(conn, "OPINION_OF", H, V, -30)
    did = deeds.record(conn, "murder", M, victim_id=V, heir_id=H,
                       minute=now, deed_id="deed_drp_murder")
    check("D the murder recorded", did == "deed_drp_murder")
    inv = roles_on(conn, did)
    check("D the victim's rival is a beneficiary, the heir an 'heir'",
          (RV, "beneficiary") in inv and (H, "heir") in inv, str(inv))
    for c in (K, MB, RV, H, S):
        deeds.learn(conn, c, did, "told", now, queue=False)
    f = deeds.severity_factor(deeds.get(conn, did))
    check("D a murder's severity scales up (factor > 1)", f > 1.0, str(f))
    sk = st(conn, K, did)
    check("D the victim's brother grieves", sk.get("stance") == "grieving", str(sk))
    check("D ...and falls hard (kin 0.7 x severity)",
          score(conn, "OPINION_OF", K, M) == -int(round(30 * abs(-0.7 * f))),
          str(score(conn, "OPINION_OF", K, M)))
    smb = st(conn, MB, did)
    check("D the murderer's brother is against it",
          smb.get("stance") == "against" and smb.get("stance_why") == "doer_kin",
          str(smb))
    mb, s = score(conn, "OPINION_OF", MB, M), score(conn, "OPINION_OF", S, M)
    check("D ...but falls LESS than a stranger", s < mb < 0, f"brother {mb} stranger {s}")
    check("D the stranger is against it (shame)",
          st(conn, S, did).get("stance") == "against", str(st(conn, S, did)))
    check("D the victim's rival quietly approves (and warms to the killer)",
          st(conn, RV, did).get("stance") == "approving"
          and score(conn, "OPINION_OF", RV, M) > 0,
          f"{st(conn, RV, did)} {score(conn, 'OPINION_OF', RV, M)}")
    sh = st(conn, H, did)
    check("D an Ambitious heir who thought ill of the dead approves",
          sh.get("stance") == "approving" and sh.get("stance_why") == "heir_ambition",
          str(sh))
    check("D ...and takes no hurt from it (no fall)",
          score(conn, "OPINION_OF", H, M) == 0, str(score(conn, "OPINION_OF", H, M)))
    # a fond heir grieves
    V2 = soul(conn, "victim2", year, 60, "Male", here)
    H2 = soul(conn, "heir2", year, 30, "Male", here)
    parent(conn, V2, H2)
    edge(conn, "OPINION_OF", H2, V2, 30)
    d2 = deeds.record(conn, "murder", M, victim_id=V2, heir_id=H2,
                      minute=now + 1, deed_id="deed_drp_murder2")
    deeds.learn(conn, H2, d2, "told", now + 1, queue=False)
    check("D a fond heir (his son) grieves",
          st(conn, H2, d2).get("stance") == "grieving", str(st(conn, H2, d2)))
    check("D ...and is wronged as kin",
          score(conn, "OPINION_OF", H2, M) < 0, str(score(conn, "OPINION_OF", H2, M)))
    return M, S


def section_severity(conn, year, here):
    print("\nE. severity scales the onlooker, never the victim")
    now = de.now_abs(conn)
    out = {}
    for kind in ("theft", "assault", "murder"):
        a = soul(conn, f"{kind}_doer", year, 30, "Male", here)
        v = soul(conn, f"{kind}_vic", year, 30, "Male", here)
        b = soul(conn, f"{kind}_by", year, 30, "Male", here)
        did = deeds.record(conn, kind, a, victim_id=v, minute=now,
                           deed_id=f"deed_drp_sev_{kind}")
        deeds.learn(conn, b, did, "told", now, queue=False)
        deeds.learn(conn, v, did, "told", now, queue=False)
        out[kind] = (score(conn, "OPINION_OF", b, a), score(conn, "OPINION_OF", v, a),
                     deeds.severity_factor(deeds.get(conn, did)), st(conn, v, did))
    check("E an assault (severity 4) moves a bystander exactly as before",
          out["assault"][2] == 1.0
          and out["assault"][0] == -int(round(30 * deeds.STAKE["bystander"])),
          str(out["assault"]))
    check("E murder moves a bystander more than assault, theft less",
          out["murder"][0] < out["assault"][0] < 0
          and out["assault"][0] <= out["theft"][0] < 0, str(out))
    check("E the victim's own fall is never scaled (-30 for a theft too)",
          out["theft"][1] == -30 and out["assault"][1] == -30, str(out))
    check("E the victim is aggrieved", out["theft"][3].get("stance") == "aggrieved",
          str(out["theft"][3]))


def section_benefit(conn, year, here, today):
    print("\nF. the new beneficiaries")
    now = de.now_abs(conn)
    AA = soul(conn, "assailant", year, 30, "Male", here)
    AV = soul(conn, "assaulted", year, 30, "Male", here)
    AR = soul(conn, "arival", year, 30, "Male", here)
    edge(conn, "IS_RIVAL", AR, AV)
    edge(conn, "OPINION_OF", AR, AV, -50)
    did = deeds.record(conn, "assault", AA, victim_id=AV, minute=now,
                       deed_id="deed_drp_assault_ben")
    check("F an assault names the victim's rival a beneficiary",
          (AR, "beneficiary") in roles_on(conn, did), str(roles_on(conn, did)))
    deeds.learn(conn, AR, did, "told", now, queue=False)
    check("F ...who approves and warms a little (0.35)",
          st(conn, AR, did).get("stance") == "approving"
          and score(conn, "OPINION_OF", AR, AA) == int(round(30 * 0.35)),
          f"{st(conn, AR, did)} {score(conn, 'OPINION_OF', AR, AA)}")
    # an execution: the accuser of the case against the dead
    C = soul(conn, "condemned", year, 30, "Male", here)
    AC = soul(conn, "accuser", year, 30, "Male", here)
    E = soul(conn, "executioner", year, 30, "Male", here)
    je.configure(conn)
    case = je.mint_case(conn, "ev_drp_case_1", "theft", C, accuser_id=AC,
                        minted_minute=now - 1440, state="accused")
    check("F the case against the condemned was minted", bool(case))
    lk = deeds.record(conn, "lawful_kill", E, victim_id=C, minute=now,
                      facts=["cause:execution"], deed_id="deed_drp_lawful")
    check("F an execution names the accuser a beneficiary",
          (AC, "beneficiary") in roles_on(conn, lk), str(roles_on(conn, lk)))
    deeds.learn(conn, AC, lk, "told", now, queue=False)
    check("F ...who approves", st(conn, AC, lk).get("stance") == "approving",
          str(st(conn, AC, lk)))


def section_slight(conn, year, here, pid):
    print("\nG. a slap: the slapped is aggrieved, her husband echoes")
    now = de.now_abs(conn)
    O = soul(conn, "slapper", year, 30, "Male", here)
    W = soul(conn, "slapped", year, 28, "Female", here)
    Hu = soul(conn, "husband", year, 31, "Male", here)
    marry(conn, W, Hu)
    edge(conn, "OPINION_OF", Hu, O, 0)
    # the husband is listed FIRST: he knows before she takes her stance, so
    # the echo reaches him down the PARTY path
    did = deeds.record(conn, "slight", O, roles={W: "offended"},
                       witnesses=[Hu, W], minute=now, place_id=here,
                       facts=["what:a slap"], deed_id="deed_drp_slight")
    sw, sh = st(conn, W, did), st(conn, Hu, did)
    check("G the slapped is aggrieved", sw.get("stance") == "aggrieved", str(sw))
    check("G her husband is against it (kin of the offended)",
          sh.get("stance") == "against", str(sh))
    want = int(round(deeds.ECHO_BASE * -1.0 * deeds.ECHO_KIN))
    check("G ...and her stance echoed to him (written before she learned)",
          score(conn, "OPINION_OF", Hu, O) == want and sh.get("echo_day", 0) > 0,
          f"{score(conn, 'OPINION_OF', Hu, O)} want {want}; {sh}")
    print("\nH. no view: the doer, the player")
    check("H the slapper (the doer) takes no stance",
          st(conn, O, did).get("stance") == "", str(st(conn, O, did)))
    if pid:
        deeds.learn(conn, pid, did, "told", now, queue=False)
        check("H the player takes no stance",
              st(conn, pid, did) and st(conn, pid, did).get("stance") == "",
              str(st(conn, pid, did)))


def section_life(conn, year, here):
    print("\nI. a birth and a natural death")
    now = de.now_abs(conn)
    BM = soul(conn, "bmother", year, 25, "Female", here)
    BS = soul(conn, "bsister", year, 27, "Female", here)
    GP = soul(conn, "bgran", year, 55, "Female", here)
    parent(conn, GP, BM)
    parent(conn, GP, BS)
    child = soul(conn, "babe", year, 0, "Male", here)
    did = life_deeds.mint(conn, "birth", BM, minute=now,
                          deed_id="deed_drp_birth", roles={child: "child"},
                          parties=[BM], knowers=[BS], place_id=here)
    check("I the mother is glad of the birth",
          st(conn, BM, did).get("stance") == "glad", str(st(conn, BM, did)))
    check("I her sister approves",
          st(conn, BS, did).get("stance") == "approving", str(st(conn, BS, did)))
    D = soul(conn, "dead", year, 70, "Male", here)
    DK = soul(conn, "deadson", year, 40, "Male", here)
    DS = soul(conn, "deadstranger", year, 40, "Male", here)
    parent(conn, D, DK)
    dd = life_deeds.mint(conn, "death_natural", D, minute=now,
                         deed_id="deed_drp_death", knowers=[DK, DS],
                         facts=["what:old_age"], place_id=here)
    check("I the dead's son grieves",
          st(conn, DK, dd).get("stance") == "grieving", str(st(conn, DK, dd)))
    check("I a stranger takes no side",
          st(conn, DS, dd).get("stance") == "neutral", str(st(conn, DS, dd)))


def section_known_lines(conn, bride, groom, did):
    print("\nJ. known_lines")
    alone = deeds.known_lines(conn, bride, present_ids=[bride])
    check("J her own lived betrothal does not come up with no one of it by "
          "(her own presence counts for nothing)",
          not [ln for ln in alone if "betrothed" in ln], str(alone))
    lines = deeds.known_lines(conn, bride, present_ids=[bride, groom])
    hit = [ln for ln in lines if "betrothed" in ln]
    check("J the bride's known lines carry her betrothal (the groom is by)",
          bool(hit), str(lines))
    gname = (one(conn, "MATCH (c:Character {id: $c}) RETURN c.name",
                 {"c": groom}) or [""])[0]
    from db import name_knowledge as nk
    nk.ensure_knows_name(conn, bride, groom, "told", de.now_abs(conn))
    named = deeds.known_lines(conn, bride, present_ids=[bride],
                              transcript=f"what of {gname}?")
    check("J ...or when the groom is NAMED in the talk",
          bool([ln for ln in named if "betrothed" in ln]), str(named))
    check("J ...with her stance as narration",
          bool(hit) and deeds.STANCE_WORDS["unwilling"] in hit[0], str(hit))
    kb = [d for d in deeds.known_by(conn, bride, limit=None) if d["id"] == did]
    check("J known_by reads the stance back",
          bool(kb) and kb[0].get("stance") == "unwilling", str(kb[:1]))
    ka = [r for r in deeds.knowers_all(conn, did, stances=True)
          if r["cid"] == bride]
    check("J knowers_all(stances=True) reads it too",
          bool(ka) and ka[0]["stance"] == "unwilling", str(ka))
    check("J knowers_all's default rows are still (cid, via, pressed)",
          all(len(t) == 3 for t in deeds.knowers_all(conn, did)))


def section_null(conn, year, here):
    print("\nK. Kuzu law 10")
    a = soul(conn, "batch_a", year, 30, "Male", here)
    deed_batch.write(conn, [{"id": "deed_drp_batch", "kind": "feast",
                             "minute": de.now_abs(conn), "origin": "annals",
                             "parties": [(a, "actor")],
                             "knowers": [(a, "did", de.now_abs(conn))]}])
    sb = st(conn, a, "deed_drp_batch")
    check("K deed_batch's raw CREATE writes the stance columns ('' / 0)",
          sb == {"stance": "", "stance_by": "", "stance_day": 0,
                 "stance_why": "", "echo_day": 0}, str(sb))
    bad = one(conn, "MATCH ()-[r:KNOWS_DEED]->() WHERE r.stance IS NULL "
                    "OR r.stance_by IS NULL OR r.stance_why IS NULL "
                    "OR r.stance_day IS NULL OR r.echo_day IS NULL "
                    "RETURN count(r)")
    check("K no KNOWS_DEED stance column is NULL anywhere", bad and bad[0] == 0,
          str(bad))


def section_old_world():
    print("\nL. an old world gains the columns")
    work = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.mkdtemp()
    for tag, door in (("deeds", "ensure_schema"), ("schema", "migrations")):
        path = os.path.join(work, f"drp_old_{tag}")
        if os.path.exists(path):
            shutil.rmtree(path, ignore_errors=True)
            try:
                os.remove(path)
            except Exception:
                pass
        db = kuzu.Database(path)
        c = kuzu.Connection(db)
        c.execute("CREATE NODE TABLE Character (id STRING, PRIMARY KEY (id))")
        c.execute("CREATE NODE TABLE Deed (id STRING, kind STRING DEFAULT '', "
                  "PRIMARY KEY (id))")
        c.execute("CREATE REL TABLE KNOWS_DEED (FROM Character TO Deed, "
                  "via STRING DEFAULT '', minute INT64 DEFAULT 0, "
                  "pressed BOOLEAN DEFAULT false)")
        c.execute("CREATE (:Character {id: 'c1'})")
        c.execute("CREATE (:Deed {id: 'd1', kind: 'theft'})")
        c.execute("MATCH (a:Character {id: 'c1'}), (d:Deed {id: 'd1'}) "
                  "CREATE (a)-[:KNOWS_DEED {via: 'told', minute: 5, "
                  "pressed: false}]->(d)")
        c.close()
        c = kuzu.Connection(db)
        check(f"L ({tag}) an old KNOWS_DEED has no stance columns",
              not deeds.has_stance_cols(c))
        if door == "ensure_schema":
            deeds.ensure_schema(c)
        else:
            schema.ensure_migrations(c)
        check(f"L ({tag}) the SAME connection sees them at once (a False "
              "answer is never cached)", deeds.has_stance_cols(c))
        c.close()
        c = kuzu.Connection(db)
        check(f"L ({tag}) ...and gains them",
              deeds.has_stance_cols(c))
        r = one(c, "MATCH (a:Character)-[r:KNOWS_DEED]->(d:Deed) RETURN "
                   "r.stance, r.stance_by, r.stance_day, r.stance_why, r.echo_day")
        check(f"L ({tag}) its old edge reads '' / 0, never NULL",
              r is not None and list(r) == ["", "", 0, "", 0], str(r))
        c.close()
        db.close()


# ---------------------------------------------------------------------------
# The Argon review folds (P1 review, 2026-10-21)
# ---------------------------------------------------------------------------

def set_dead(conn, cid):
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": cid})


def section_no_double(conn, year, here):
    print("\nM. no pair moves twice (react scores a crime's circle; no echo)")
    now = de.now_abs(conn)
    A = soul(conn, "dm_doer", year, 30, "Male", here)
    V = soul(conn, "dm_vic", year, 30, "Male", here)
    P = soul(conn, "dm_parent", year, 60, "Male", here)
    K1 = soul(conn, "dm_kin_first", year, 32, "Male", here)
    K2 = soul(conn, "dm_kin_after", year, 34, "Male", here)
    for c in (V, K1, K2):
        parent(conn, P, c)
    did = deeds.record(conn, "assault", A, victim_id=V, minute=now,
                       deed_id="deed_drp_double")
    f = deeds.severity_factor(deeds.get(conn, did))
    want = -int(round(30 * 0.7 * f))
    # K1 knows BEFORE the victim takes her stance (the party path), K2 after
    # (the learn path): either way react's kin fall is the ONLY move
    deeds.learn(conn, K1, did, "told", now, queue=False)
    deeds.learn(conn, V, did, "told", now, queue=False)
    deeds.learn(conn, K2, did, "told", now, queue=False)
    check("M the victim is aggrieved", st(conn, V, did).get("stance") == "aggrieved",
          str(st(conn, V, did)))
    for tag, k in (("before", K1), ("after", K2)):
        check(f"M the victim's brother who learned {tag} her falls ONCE "
              "(react's kin move, no echo on top)",
              score(conn, "OPINION_OF", k, A) == want
              and st(conn, k, did).get("echo_day") == 0,
              f"{score(conn, 'OPINION_OF', k, A)} want {want}; {st(conn, k, did)}")


def section_dead_newborn(conn, year, here, there):
    print("\nN. the dead and the newborn learn nothing; a ruler-bride arranges")
    now = de.now_abs(conn)
    D = soul(conn, "nd_dead", year, 70, "Male", here)
    DK = soul(conn, "nd_son", year, 40, "Male", here)
    parent(conn, D, DK)
    set_dead(conn, D)
    dd = life_deeds.mint(conn, "death_natural", D, minute=now,
                         deed_id="deed_drp_nd_death", knowers=[DK],
                         facts=["what:old_age"], place_id=here)
    check("N the dead man does not learn of his own death",
          deeds.via_of(conn, D, dd) == "", deeds.via_of(conn, D, dd))
    check("N ...his son does, and grieves",
          st(conn, DK, dd).get("stance") == "grieving", str(st(conn, DK, dd)))
    fu = life_deeds.mint(conn, "funeral", D, minute=now + 60,
                         deed_id="deed_drp_nd_funeral", roles={DK: "chief_mourner"},
                         knowers=[DK], place_id=here)
    check("N ...nor of his own funeral", deeds.via_of(conn, D, fu) == "",
          deeds.via_of(conn, D, fu))
    babe = soul(conn, "nd_babe", year, 0, "Female", here)
    nm = life_deeds.mint(conn, "naming", babe, minute=now,
                         deed_id="deed_drp_nd_naming", roles={DK: "parent"},
                         parties=[], knowers=[DK], place_id=here)
    check("N a newborn does not learn of its own naming",
          deeds.via_of(conn, babe, nm) == "", deeds.via_of(conn, babe, nm))
    # a dead soul who comes to know a deed never takes a stance
    M = soul(conn, "nd_killer", year, 30, "Male", here)
    V = soul(conn, "nd_victim", year, 30, "Male", here)
    md = deeds.record(conn, "murder", M, victim_id=V, minute=now,
                      deed_id="deed_drp_nd_murder")
    set_dead(conn, V)
    deeds.learn(conn, V, md, "told", now, queue=False)
    check("N the dead take no view (no stance written for the murdered)",
          st(conn, V, md).get("stance") == "", str(st(conn, V, md)))
    # a ruler-bride who sealed her own match: the groom's regard of her
    # (his PARTY move toward the arranger) moves - she was in the cast
    # before he learned it
    G = soul(conn, "nd_groom", year, 22, "Male", here)
    B = soul(conn, "nd_bride", year, 24, "Female", here)
    GF = soul(conn, "nd_gfather", year, 50, "Male", there)
    parent(conn, GF, G)
    edge(conn, "ATTRACTION_TO", G, B, -80)
    edge(conn, "OPINION_OF", G, B, -60)
    wed = datetime.date.fromordinal(de.game_clock(conn)[0].toordinal() + 30)
    rm.betroth(conn, G, B, wed, deed=True, arrangers=(B, GF))
    bd = one(conn, "MATCH (c:Character {id: $b})-[:INVOLVED_IN]->(d:Deed) "
                   "WHERE d.kind = 'betrothal' RETURN d.id ORDER BY d.id", {"b": B})
    bd = bd[0] if bd else ""
    inv = roles_on(conn, bd)
    check("N the bride is both bride and arranger",
          (B, "bride") in inv and (B, "arranger") in inv, str(inv))
    sg = st(conn, G, bd).get("stance")
    v = deeds.PARTY_VALUE.get(sg, 0.0)
    check("N the groom (no desire, no regard) is set against it",
          v < 0, str(st(conn, G, bd)))
    check("N ...and his regard of the bride who ARRANGED it moved by his stance",
          score(conn, "OPINION_OF", G, B) == -60 + int(round(deeds.PARTY_MOVE * v)),
          f"{score(conn, 'OPINION_OF', G, B)} want {-60 + int(round(deeds.PARTY_MOVE * v))}")
    check("N the bride (a subject) still takes her PARTY stance",
          st(conn, B, bd).get("stance") in deeds.PARTY_STANCES, str(st(conn, B, bd)))


def section_known_rank(conn, year, here):
    print("\nO. known_lines: the wrongs of others before the benign")
    now = de.now_abs(conn)
    X = soul(conn, "kr_gran", year, 60, "Female", here)
    for i in range(5):
        m = soul(conn, f"kr_mother{i}", year, 25, "Female", here)
        parent(conn, X, m)
        kid = soul(conn, f"kr_babe{i}", year, 0, "Male", here)
        life_deeds.mint(conn, "birth", m, minute=now - i, roles={kid: "child"},
                        deed_id=f"deed_drp_kr_birth{i}", parties=[m],
                        knowers=[X], place_id=here)
    T = soul(conn, "kr_thief", year, 30, "Male", here)
    TV = soul(conn, "kr_robbed", year, 30, "Male", here)
    td = deeds.record(conn, "theft", T, victim_id=TV, minute=now - 3 * 1440,
                      deed_id="deed_drp_kr_theft")
    deeds.learn(conn, X, td, "told", now - 3 * 1440, queue=False)
    births = [d for d in deeds.known_by(conn, X, limit=None)
              if d["kind"] == "birth"]
    check("O the grandmother approves five births",
          len(births) == 5 and all(d["stance"] == "approving" for d in births),
          str([(d["id"], d["stance"]) for d in births]))
    lines = deeds.known_lines(conn, X)
    benign = [ln for ln in lines if ln.startswith("You know of it:")]
    check("O the four pressing slots hold the theft first, three births after",
          len(lines) == 4 and len(benign) == 3
          and not lines[0].startswith("You know of it:"), str(lines))


def section_supporters(conn, year, here):
    print("\nP. a rival glad of the victim's harm is no supporter of the doer")
    from db import council_engine as ce
    from db import supports
    now = de.now_abs(conn)
    AA = soul(conn, "sp_assailant", year, 30, "Male", here)
    AV = soul(conn, "sp_assaulted", year, 30, "Male", here)
    AR = soul(conn, "sp_rival", year, 30, "Male", here)
    edge(conn, "IS_RIVAL", AR, AV)
    edge(conn, "OPINION_OF", AR, AV, -50)
    did = deeds.record(conn, "assault", AA, victim_id=AV, minute=now,
                       deed_id="deed_drp_sp_assault")
    check("P the rival is a beneficiary of the assault",
          AR in deeds.beneficiaries(conn, did), str(deeds.beneficiaries(conn, did)))
    check("P ...but not the assailant's supporter (no fondness for him)",
          AR not in supports.supporters(conn, did)
          and AR not in ce._supporters_of(conn, AA)
          and not supports.supports_officer(conn, AR, AA, [did], ""),
          f"{supports.supporters(conn, did)} {ce._supporters_of(conn, AA)}")
    edge(conn, "OPINION_OF", AR, AA, 40)
    check("P a rival who is FOND of the assailant does stand with him",
          AR in supports.supporters(conn, did)
          and AR in ce._supporters_of(conn, AA),
          f"{supports.supporters(conn, did)}")


def section_perf(conn, year, here):
    print("\nQ. a burst reads the player once, never per knower")
    now = de.now_abs(conn)
    calls = {"n": 0}
    real = deeds._is_player

    def counting(c, cid):
        calls["n"] += 1
        return real(c, cid)
    m = soul(conn, "pf_mother", year, 25, "Female", here)
    kin = [soul(conn, f"pf_kin{i}", year, 30, "Female", here) for i in range(4)]
    for k in kin:
        parent(conn, m, k)
    kid = soul(conn, "pf_babe", year, 0, "Male", here)
    deeds._is_player = counting
    try:
        did = life_deeds.mint(conn, "birth", m, minute=now, roles={kid: "child"},
                              deed_id="deed_drp_pf_birth", parties=[m],
                              knowers=kin, place_id=here)
    finally:
        deeds._is_player = real
    check("Q the burst took stances", all(st(conn, k, did).get("stance")
                                          for k in kin))
    check("Q ...without a per-knower player read", calls["n"] == 0, str(calls))


def section_worldgen(conn, year, here):
    print("\nR. a world-gen deed learned IN PLAY takes a view; the backfill none")
    now = de.now_abs(conn)
    T = soul(conn, "wg_thief", year, 30, "Male", here)
    TV = soul(conn, "wg_robbed", year, 30, "Male", here)
    B1 = soul(conn, "wg_dealt", year, 30, "Male", here)
    B2 = soul(conn, "wg_hears", year, 30, "Male", here)
    did = deeds.record(conn, "theft", T, victim_id=TV, minute=now - 400 * 1440,
                       origin="worldgen", deed_id="deed_drp_wg_theft")
    deeds.learn(conn, B1, did, "told", now - 400 * 1440, feel=False,
                sctx={"backfill": True})
    deeds.learn(conn, B2, did, "confessed", now, queue=False)
    check("R the forge's dealt knower holds no view",
          st(conn, B1, did).get("stance") == "", str(st(conn, B1, did)))
    check("R one who hears it confessed in play does",
          st(conn, B2, did).get("stance") == "against", str(st(conn, B2, did)))


def section_echo_latch(conn, year, here, there):
    print("\nT. two subjects: the receiver takes the STRONGEST echo")
    G = soul(conn, "el_groom", year, 24, "Male", here)
    B = soul(conn, "el_bride", year, 22, "Female", here)
    BM = soul(conn, "el_bmother", year, 48, "Female", here)
    AR1 = soul(conn, "el_arr", year, 55, "Male", there)
    parent(conn, BM, B)
    edge(conn, "IS_FRIEND", BM, G)          # her friend, the groom's
    edge(conn, "ATTRACTION_TO", G, B, 90)
    edge(conn, "OPINION_OF", G, B, 70)
    edge(conn, "ATTRACTION_TO", B, G, -80)
    edge(conn, "OPINION_OF", B, G, -50)
    L = soul(conn, "el_lover", year, 23, "Male", there)
    edge(conn, "IS_LOVER", B, L)
    edge(conn, "IS_LOVER", L, B)
    edge(conn, "OPINION_OF", BM, AR1, 0)
    wed = datetime.date.fromordinal(de.game_clock(conn)[0].toordinal() + 40)
    rm.betroth(conn, G, B, wed, deed=True, arrangers=(AR1,))
    bd = one(conn, "MATCH (c:Character {id: $b})-[:INVOLVED_IN]->(d:Deed) "
                   "WHERE d.kind = 'betrothal' RETURN d.id ORDER BY d.id", {"b": B})
    bd = bd[0] if bd else ""
    sg, sb = st(conn, G, bd).get("stance"), st(conn, B, bd).get("stance")
    check("T the groom is glad, the bride unwilling", sg == "glad"
          and sb == "unwilling", f"{sg} / {sb}")
    deeds.learn(conn, BM, bd, "told", queue=False)
    want = int(round(deeds.ECHO_BASE * -1.0 * deeds.ECHO_KIN))   # -10 beats +7
    check("T the bride's mother (her kin, his friend) takes the bride's echo, "
          "once", score(conn, "OPINION_OF", BM, AR1) == want
          and st(conn, BM, bd).get("echo_day", 0) > 0,
          f"{score(conn, 'OPINION_OF', BM, AR1)} want {want}")


def main():
    print("=== deed reaction probe (deed reactions P1) ===")
    section_catalogue()
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        je.configure(conn)
        de.ensure_schema(conn)
        deeds.configure(conn)
        schema.ensure_migrations(conn)
        d0, _m0 = de.game_clock(conn)
        check("the world has a clock", d0 is not None)
        if d0 is None:
            finish()
        year, today = d0.year, d0.toordinal()
        forts = pick_forts(conn)
        check("two forts with rooms to stage in", len(forts) == 2, str(forts))
        if len(forts) < 2:
            finish()
        here, there = forts[0][1], forts[1][1]
        pid = (one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                         "RETURN p.id ORDER BY p.id LIMIT 1") or [""])[0]
        bride, groom, bdid = section_betrothal(conn, year, here, there, today)
        section_murder(conn, year, here)
        section_severity(conn, year, here)
        section_benefit(conn, year, here, today)
        section_slight(conn, year, here, pid)
        section_life(conn, year, here)
        section_known_lines(conn, bride, groom, bdid)
        section_no_double(conn, year, here)
        section_dead_newborn(conn, year, here, there)
        section_known_rank(conn, year, here)
        section_supporters(conn, year, here)
        section_perf(conn, year, here)
        section_worldgen(conn, year, here)
        section_echo_latch(conn, year, here, there)
        section_null(conn, year, here)
    finally:
        del conn
        db.close()
    section_old_world()
    finish()


if __name__ == "__main__":
    main()
