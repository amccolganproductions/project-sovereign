"""
church_court_probe.py - THE CHURCH'S TEETH (Crimes & Punishment C6), backend.

Run through the runner (it hands this probe a pristine world copy):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe church_court_probe

Sections:
  A. routing   - a church wrong goes to court 'church' WHATEVER the accused's
                 station, but only in a county whose faith keeps a church
                 court; the secular wrongs route as before
  B. the sitting - the Sunday pass dooms the church docket and ONLY on
                 Sunday; a case minted after the hour waits; no church head,
                 no sitting; the dead are beyond the doom of men
  C. the die   - a noble's oath weighs three, an eyewitness lowers the chance
                 of clearing, the head's zeal hardens the doom; every real
                 doom is one of the four
  D. penance   - the fee to the church, piety up, the deed absolved by
                 'penance'; the unpaid fee stands as debt and does not absolve
  E. public penance - the parish learns the deed via 'moot': it is no longer
                 a secret
  F. excommunication - the flag is set, the deed is NOT absolved until
                 penance is paid (the petition's hook absolves it)
  G. heresy    - the trial thread's verdict step MINTS a church case and
                 leaves the doom to the sitting, which calls apply_verdict;
                 a noble is cut off, never burned; a county with no church
                 court keeps the old verdict on the spot
  H. the player - no die excommunicates or burns him; public penance at worst
  I. the liaison's word - the court chaplain brings word to the lord by
                 mouth; a case far from the lord sends none
  J. N daily passes == one N-day jump
  K. the witness lane - a church-forum wrong is PRESSED to the church court
"""
import datetime
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import probe_fixtures  # noqa: E402
from db import world_paths  # noqa: E402
from db import justice_model as jm  # noqa: E402
from db import justice_engine as je  # noqa: E402
from db import church_court as cc  # noqa: E402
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
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _today_ord(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    return row[0].toordinal() if row and row[0] else 389000


def _soul(conn, cid, gold=0, noble=False, piety=None):
    conn.execute("MATCH (c:Character {id: $id}) DETACH DELETE c", {"id": cid})
    probe_fixtures.create_cypher(conn, "CREATE (c:Character {id: $id, name: $id, gold: $g})",
                 {"id": cid, "g": int(gold)})
    if noble:
        conn.execute("MATCH (c:Character {id: $id}) SET c.is_noble = true",
                     {"id": cid})
    if piety is not None:
        conn.execute("MATCH (c:Character {id: $id}) SET c.piety = $p",
                     {"id": cid, "p": int(piety)})


def _gold(conn, cid):
    return je._gold_of(conn, cid)


def _sunday(conn, ahead=140):
    d = cc.next_church_day(_today_ord(conn) + ahead)
    assert cc.is_church_day(d)
    return d


# ---------------------------------------------------------------------------
# the dice, held still
# ---------------------------------------------------------------------------

_ORIG_H01 = cc.h01


def force(clear=None, pick=None):
    """Hold the church's two keyed rolls: clear=True -> the oaths carry the
    day; clear=False -> guilty. pick = the |church_doom roll, 0..1."""
    def fake(key):
        if key.endswith("|church"):
            if clear is None:
                return _ORIG_H01(key)
            return 0.0 if clear else 0.99999
        if key.endswith("|church_doom") and pick is not None:
            return pick
        return _ORIG_H01(key)
    cc.h01 = fake


def unforce():
    cc.h01 = _ORIG_H01


def roll_for(case, want, zeal, sev):
    """A |church_doom roll that picks `want` for this head's zeal."""
    for i in range(0, 1000):
        r = i / 1000.0
        force(clear=False, pick=r)
        got = cc._pick_doom(case, sev, zeal)
        unforce()
        if got == want:
            return r
    return None


# ---------------------------------------------------------------------------
# fixtures
# ---------------------------------------------------------------------------

def _counties(conn):
    """(forum_county, head, other_forum_county|None, no_forum_county|None)."""
    from db import religion, religion_catalog as cat
    forum, nonforum = [], []
    for (cid,) in _rows(conn, "MATCH (c:LocationNode) WHERE c.type = "
                              "'County' RETURN c.id ORDER BY c.id"):
        faith = cat.resolve_id(religion.county_faith(conn, cid))
        (forum if cat.church_forum(faith) else nonforum).append(cid)
    withhead = [c for c in forum if cc.head_of(conn, c)]
    first = withhead[0] if withhead else None
    other = withhead[1] if len(withhead) > 1 else None
    return first, other, (nonforum[0] if nonforum else None)


def _mkdeed(conn, key, a, b, county, minute, facts=("married_other",)):
    return deeds.record(conn, "intimacy", a, partner_ids=[b],
                        county_id=county, minute=minute, facts=list(facts),
                        deed_id=f"deed_{key}")


def _mkcase(conn, key, crime, who, county, minted, accuser="", deed=None,
            court=None, detail=None, state="accused"):
    conn.execute("MATCH (k:CaseNode {id: $id}) DELETE k",
                 {"id": f"case_{key}"})
    return je.mint_case(conn, key, crime, accused_id=who, accuser_id=accuser,
                        county_id=county, minted_minute=minted, court=court,
                        state=state, deed_id=deed or "",
                        detail=detail or {})


def _clear(conn, county):
    conn.execute("MATCH (k:CaseNode) WHERE k.county_id = $c "
                 "AND k.court = 'church' DELETE k", {"c": county})


# ---------------------------------------------------------------------------
# A. routing
# ---------------------------------------------------------------------------

def section_a(conn, county, nofaith):
    print("\nA. routing by the county's faith")
    check("the church sits on Sunday, at the eleventh hour",
          cc.CHURCH_COURT_DAYS == (6,) and cc.CHURCH_COURT_HOUR == 11
          and cc.is_church_day(datetime.date(2026, 10, 11).toordinal())
          and not cc.is_church_day(datetime.date(2026, 10, 9).toordinal()))
    _soul(conn, "probe_cc_a_com", gold=10)
    _soul(conn, "probe_cc_a_lord", gold=10, noble=True)
    _soul(conn, "probe_cc_a_par", gold=10)
    d = _mkdeed(conn, "cc_a_adult", "probe_cc_a_com", "probe_cc_a_par",
                county, 1000)
    dd = deeds.get(conn, d)
    check("an adultery under a strict county faith is a church wrong",
          dd and dd["crime_key"] == "adultery" and dd["forum"] == "church",
          str(dd))
    check("a commoner's adultery goes to the CHURCH court",
          je.court_for(conn, "probe_cc_a_com", "adultery", deed_id=d,
                       county_id=county) == "church")
    check("...and a noble's too: the church judges lords as commoners",
          je.court_for(conn, "probe_cc_a_lord", "adultery",
                       county_id=county) == "church")
    for crime in ("fornication", "incest", "heresy", "apostasy"):
        check(f"{crime} is the church's under this faith",
              je.court_for(conn, "probe_cc_a_com", crime,
                           county_id=county) == "church")
    check("a theft in the same county routes as ever (the lord's moot)",
          je.court_for(conn, "probe_cc_a_com", "theft",
                       county_id=county) == "hall"
          and je.court_for(conn, "probe_cc_a_lord", "theft",
                           county_id=county) == "shire")
    if nofaith:
        check("a county whose faith keeps no church court sends adultery "
              "nowhere to the church (the moot's if anyone's)",
              je.court_for(conn, "probe_cc_a_com", "adultery",
                           county_id=nofaith) == "hall")
        check("...and heresy / incest there are the moot's too",
              je.court_for(conn, "probe_cc_a_com", "incest",
                           county_id=nofaith) == "hall")
        check("no church head stands in a pagan county",
              cc.head_of(conn, nofaith) is None)
    check("the church head is the county's archdeacon (or his faith's)",
          bool(cc.head_of(conn, county)))
    st = cc.seat_of(conn, county)
    check("the head sits in the county town (church or cathedral)",
          bool(st and st["head_id"] and st["kind"] in ("Town", "City")),
          str(st))
    for k in ("cc_a_adult",):
        conn.execute("MATCH (k:CaseNode {id: $id}) DELETE k",
                     {"id": f"case_{k}"})


# ---------------------------------------------------------------------------
# B. the sitting
# ---------------------------------------------------------------------------

def section_b(conn, county, nofaith):
    print("\nB. the Sunday sitting")
    sun = _sunday(conn)
    hour = cc.sitting_minute(sun)
    _clear(conn, county)
    head = cc.head_of(conn, county)
    _soul(conn, "probe_cc_b_a", gold=500)
    _soul(conn, "probe_cc_b_late", gold=500)
    _soul(conn, "probe_cc_b_dead", gold=500)
    conn.execute("MATCH (c:Character {id: 'probe_cc_b_dead'}) "
                 "SET c.is_dead = true")
    c1 = _mkcase(conn, "cc_b_1", "fornication", "probe_cc_b_a", county,
                 (sun - 3) * 1440, court="church")
    c2 = _mkcase(conn, "cc_b_late", "fornication", "probe_cc_b_late", county,
                 hour + 30, court="church")
    c3 = _mkcase(conn, "cc_b_dead", "fornication", "probe_cc_b_dead", county,
                 (sun - 3) * 1440, court="church")
    check("the docket lists the church cases of the county, minted before "
          "the hour",
          [k["id"] for k in cc.church_docket(conn, county,
                                             before_minute=hour)]
          in ([c1], [c1, c3], [c3, c1]), str(cc.church_docket(conn, county)))
    n = cc.church_sittings(conn, sun - 1)
    check("nothing is doomed on a day the church does not sit",
          n == 0 and je.case_of(conn, c1)["state"] == "accused")
    force(clear=False, pick=0.0)
    try:
        n = cc.church_sittings(conn, sun)
    finally:
        unforce()
    k1 = je.case_of(conn, c1)
    check("the Sunday sitting dooms the docket",
          n >= 1 and k1["state"] == "settled"
          and k1["detail_obj"]["doom"]["by"] == "church"
          and k1["detail_obj"]["doom"]["kind"] == "penance",
          str(k1["detail_obj"].get("doom")))
    check("a case minted after the hour waits for the next Sunday",
          je.case_of(conn, c2)["state"] == "accused")
    check("the dead are beyond the doom of men",
          je.case_of(conn, c3)["state"] == "moot")
    again = cc.church_doom(conn, c1, head, sun)
    check("a doom is given once (a second call is refused)",
          not again.get("ok") and not again.get("kind"))
    # no head, no sitting
    if nofaith:
        _soul(conn, "probe_cc_b_nohead", gold=100)
        c4 = _mkcase(conn, "cc_b_nohead", "fornication", "probe_cc_b_nohead",
                     nofaith, (sun - 3) * 1440, court="church")
        force(clear=False, pick=0.0)
        try:
            cc.church_sittings(conn, sun)
        finally:
            unforce()
        check("a county with no church head holds no sitting",
              je.case_of(conn, c4)["state"] == "accused")
        conn.execute("MATCH (k:CaseNode {id: $id}) DELETE k", {"id": c4})
    for c in (c1, c2, c3):
        conn.execute("MATCH (k:CaseNode {id: $id}) DELETE k", {"id": c})


# ---------------------------------------------------------------------------
# C. the die
# ---------------------------------------------------------------------------

def section_c(conn, county):
    print("\nC. the die")
    head = cc.head_of(conn, county)
    sun = _sunday(conn)
    _soul(conn, "probe_cc_c_acc", gold=500)
    for i in range(3):
        _soul(conn, f"probe_cc_c_com{i}")
    _soul(conn, "probe_cc_c_noble", noble=True)
    _soul(conn, "probe_cc_c_w1")
    _soul(conn, "probe_cc_c_w2")

    def p_with(sworn, key):
        cid = _mkcase(conn, key, "adultery", "probe_cc_c_acc", county,
                      (sun - 2) * 1440, court="church",
                      detail={"oaths_sworn": sworn})
        return cc._odds(conn, je.case_of(conn, cid), head)

    p0, _s, w0, _n = p_with([], "cc_c_0")
    p_com, _s, w_com, _n = p_with(["probe_cc_c_com0"], "cc_c_1")
    p_nob, _s, w_nob, _n = p_with(["probe_cc_c_noble"], "cc_c_2")
    p_3com, _s, w_3, _n = p_with([f"probe_cc_c_com{i}" for i in range(3)],
                                 "cc_c_3")
    check("a noble's oath weighs three commoners'",
          w_com == 1.0 and w_nob == 3.0 and w_3 == 3.0, f"{w_com} {w_nob} {w_3}")
    check("oaths raise the chance of clearing; a noble's raise it as three",
          p0 < p_com < p_nob and abs(p_nob - p_3com) < 1e-9,
          f"{p0:.3f} {p_com:.3f} {p_nob:.3f} {p_3com:.3f}")
    check("the church is never certain (clearing is capped)",
          max(p0, p_com, p_nob, p_3com) <= jm.OATH_CLEAR_MAX)
    # evidence
    did = _mkdeed(conn, "cc_c_ev", "probe_cc_c_acc", "probe_cc_c_com1",
                  county, (sun - 2) * 1440)
    cid = _mkcase(conn, "cc_c_ev", "adultery", "probe_cc_c_acc", county,
                  (sun - 2) * 1440, court="church", deed=did)
    p_none, _s, _w, seen0 = cc._odds(conn, je.case_of(conn, cid), head)
    for w in ("probe_cc_c_w1", "probe_cc_c_w2"):
        deeds.learn(conn, w, did, "saw", None, feel=False, queue=False)
    p_seen, _s, _w, seen2 = cc._odds(conn, je.case_of(conn, cid), head)
    # C5g-1: firsthand proof is LINEAR (je.prosecution_weight): two eyewitnesses weigh 2
    want2 = 2.0
    check("each eyewitness lowers the chance of clearing",
          seen0 == 0 and abs(seen2 - want2) < 1e-3 and p_seen < p_none,
          f"{p_none:.3f} -> {p_seen:.3f} seen {seen2} (want {want2:.4f})")
    # zeal
    kase = {"id": "case_zeal"}
    tally = {}
    for z in (-0.4, 0.6):
        t = {"penance": 0, "public_penance": 0, "excommunicate": 0}
        for i in range(400):
            t[cc._pick_doom({"id": f"case_zeal_{i}"}, 4, z)] += 1
        tally[z] = t
    check("the head's zeal raises the chance of a harsh doom",
          tally[0.6]["excommunicate"] > tally[-0.4]["excommunicate"]
          and tally[0.6]["penance"] < tally[-0.4]["penance"], str(tally))
    t2 = {"penance": 0, "public_penance": 0, "excommunicate": 0}
    t6 = dict(t2)
    for i in range(400):
        t2[cc._pick_doom({"id": f"case_sev_{i}"}, 2, 0.2)] += 1
        t6[cc._pick_doom({"id": f"case_sev_{i}"}, 6, 0.2)] += 1
    check("a graver wrong draws a harsher doom (incest over fornication)",
          t6["excommunicate"] > t2["excommunicate"], f"{t2} {t6}")
    # the real dice: only the four dooms ever
    seen_kinds = set()
    for i in range(12):
        who = f"probe_cc_c_real{i}"
        _soul(conn, who, gold=300)
        k = _mkcase(conn, f"cc_c_real{i}", "adultery", who, county,
                    (sun - 2) * 1440, court="church")
        r = cc.church_doom(conn, k, head, sun)
        seen_kinds.add(r.get("kind"))
        if r.get("kind") == "excommunicate":
            conn.execute("MATCH (c:Character {id: $c}) "
                         "SET c.excommunicated = false", {"c": who})
    check("the real dice speak only the church's dooms",
          seen_kinds <= {"acquitted", "penance", "public_penance",
                         "excommunicate"}, str(seen_kinds))
    check("a rope is never among them",
          "hang" not in seen_kinds and "executed" not in seen_kinds)
    # AFK-1129 rev1: every church doom is on the public record (court:church), teaching no one but the lord's word
    recs = _rows(conn, "MATCH (d:Deed) WHERE d.kind = 'judgement' AND d.ref_id STARTS WITH 'case_cc_c_real' "
                       "RETURN d.ref_id, d.facts ORDER BY d.ref_id")
    check("each church doom mints its judgement deed, read as the church court's",
          len(recs) == 12 and all("court:church" in (f or []) for _r, f in recs), f"{len(recs)} {recs[:2]}")
    knowers = _rows(conn, "MATCH (c:Character)-[:KNOWS_DEED]->(d:Deed) WHERE d.kind = 'judgement' "
                          "AND d.ref_id STARTS WITH 'case_cc_c_real' AND NOT list_contains(c.roles, 'Player') RETURN count(*)")
    check("... and no one is taught it at the sitting (no reactions to a far court)",
          knowers and int(knowers[0][0]) == 0, str(knowers))
    _clear(conn, county)


# ---------------------------------------------------------------------------
# D. penance
# ---------------------------------------------------------------------------

def section_d(conn, county):
    print("\nD. penance")
    head = cc.head_of(conn, county)
    sun = _sunday(conn)
    _soul(conn, "probe_cc_d_rich", gold=1000, piety=40)
    _soul(conn, "probe_cc_d_par")
    _soul(conn, "probe_cc_d_poor", gold=0, piety=40)
    d1 = _mkdeed(conn, "cc_d_rich", "probe_cc_d_rich", "probe_cc_d_par",
                 county, (sun - 2) * 1440)
    k1 = _mkcase(conn, "cc_d_rich", "adultery", "probe_cc_d_rich", county,
                 (sun - 2) * 1440, court="church", deed=d1)
    fee = cc.penance_fee(jm.classify("adultery")["severity"])
    head_gold = _gold(conn, head) or 0
    check("the fee to the church is set by severity",
          fee == cc.CHURCH_PENANCE_D[4] and cc.penance_fee(9) == 600
          and cc.penance_fee(2) < cc.penance_fee(6))
    force(clear=False, pick=0.0)
    try:
        r = cc.church_doom(conn, k1, head, sun)
    finally:
        unforce()
    deed = deeds.get(conn, d1)
    check("penance is the doom spoken",
          r.get("ok") and r["kind"] == "penance", str(r))
    check("the fee is paid to the church",
          _gold(conn, "probe_cc_d_rich") == 1000 - fee
          and (_gold(conn, head) or 0) == head_gold + fee,
          f"{_gold(conn, 'probe_cc_d_rich')} / head {_gold(conn, head)}")
    check("piety goes up",
          int(_one(conn, "MATCH (c:Character {id: 'probe_cc_d_rich'}) "
                         "RETURN c.piety")[0]) == 40 + cc.PENANCE_PIETY)
    check("the deed is absolved by penance",
          deed["absolved"] and deed["absolved_by"] == "penance"
          and deed["punishment"] == "penance", str(deed))
    check("a private penance leaves the wrong a secret",
          deeds.is_secret(conn, deed))
    # the destitute: the fee stands as debt, the deed is NOT absolved
    d2 = _mkdeed(conn, "cc_d_poor", "probe_cc_d_poor", "probe_cc_d_par",
                 county, (sun - 2) * 1440)
    k2 = _mkcase(conn, "cc_d_poor", "adultery", "probe_cc_d_poor", county,
                 (sun - 2) * 1440, court="church", deed=d2)
    force(clear=False, pick=0.0)
    try:
        r2 = cc.church_doom(conn, k2, head, sun)
    finally:
        unforce()
    debt = _one(conn, "MATCH (a:Character {id: 'probe_cc_d_poor'})-"
                      "[r:OWES_DEBT]->(b:Character {id: $h}) RETURN r.pence",
                {"h": head})
    deed2 = deeds.get(conn, d2)
    check("what the purse cannot bear stands as debt to the church",
          debt and int(debt[0]) == fee and r2["owed"] == fee, str(debt))
    check("...and an unpaid penance does not absolve",
          not deed2["absolved"], str(deed2))
    _clear(conn, county)


# ---------------------------------------------------------------------------
# E. public penance
# ---------------------------------------------------------------------------

def section_e(conn, county):
    print("\nE. public penance")
    head = cc.head_of(conn, county)
    sun = _sunday(conn)
    town = cc.seat_of(conn, county)
    sid = town["settlement_id"] if town else ""
    cc.PARISH_CAP = 100000      # the real town may out-number the cap
    parish = []
    for i in range(3):
        cid = f"probe_cc_e_pa{i}"
        _soul(conn, cid)
        if sid:
            conn.execute("MATCH (c:Character {id: $c}), "
                         "(l:LocationNode {id: $l}) "
                         "CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": sid})
        parish.append(cid)
    _soul(conn, "probe_cc_e_acc", gold=900)
    _soul(conn, "probe_cc_e_par")
    d = _mkdeed(conn, "cc_e", "probe_cc_e_acc", "probe_cc_e_par", county,
                (sun - 2) * 1440)
    k = _mkcase(conn, "cc_e", "adultery", "probe_cc_e_acc", county,
                (sun - 2) * 1440, court="church", deed=d)
    before = deeds.is_secret(conn, deeds.get(conn, d))
    zeal = cc._zeal(conn, head)
    r_pub = roll_for(je.case_of(conn, k), "public_penance", zeal, 4)
    check("the fixture finds a roll for a public penance", r_pub is not None)
    force(clear=False, pick=r_pub)
    try:
        r = cc.church_doom(conn, k, head, sun)
    finally:
        unforce()
    deed = deeds.get(conn, d)
    check("public penance is the doom spoken",
          r.get("ok") and r["kind"] == "public_penance", str(r))
    check("the wrong was a secret before the reading", before)
    check("it is no longer a secret after (is_secret False)",
          not deeds.is_secret(conn, deed))
    if sid:
        learned = [c for c in parish if any(
            via == "moot" for cc_, via, _p in deeds.knowers(conn, d)
            if cc_ == c)]
        check("every soul of the parish learned it via 'moot'",
              sorted(learned) == sorted(parish), str(learned))
    check("the deed is absolved by penance (public)",
          deed["absolved"] and deed["absolved_by"] == "penance"
          and deed["punishment"] == "public_penance", str(deed))
    check("the head learned it too (the reading is his)",
          any(c == head and via == "moot"
              for c, via, _p in deeds.knowers(conn, d)))
    _clear(conn, county)


# ---------------------------------------------------------------------------
# F. excommunication
# ---------------------------------------------------------------------------

def section_f(conn, county):
    print("\nF. excommunication")
    head = cc.head_of(conn, county)
    sun = _sunday(conn)
    _soul(conn, "probe_cc_f_acc", gold=500)
    _soul(conn, "probe_cc_f_par")
    d = _mkdeed(conn, "cc_f", "probe_cc_f_acc", "probe_cc_f_par", county,
                (sun - 2) * 1440)
    k = _mkcase(conn, "cc_f", "adultery", "probe_cc_f_acc", county,
                (sun - 2) * 1440, court="church", deed=d)
    zeal = cc._zeal(conn, head)
    r_ex = roll_for(je.case_of(conn, k), "excommunicate", zeal, 4)
    check("the fixture finds a roll for excommunication", r_ex is not None)
    force(clear=False, pick=r_ex)
    try:
        r = cc.church_doom(conn, k, head, sun)
    finally:
        unforce()
    row = _one(conn, "MATCH (c:Character {id: 'probe_cc_f_acc'}) RETURN "
                     "coalesce(c.excommunicated, false), c.gold")
    deed = deeds.get(conn, d)
    check("excommunication is the doom spoken",
          r.get("ok") and r["kind"] == "excommunicate", str(r))
    check("the soul is cast out (religion_mechanics' own flag)",
          row and row[0] is True, str(row))
    check("no fee is taken", int(row[1]) == 500)
    check("the deed is NOT absolved until penance is paid",
          not deed["absolved"] and deed["punishment"] == "excommunicate",
          str(deed))
    n = cc.absolve_on_penance(conn, "probe_cc_f_acc")
    deed = deeds.get(conn, d)
    check("penance paid (the petition's hook) absolves it",
          n == 1 and deed["absolved"] and deed["absolved_by"] == "penance",
          str(deed))
    _clear(conn, county)


# ---------------------------------------------------------------------------
# G. heresy through the court
# ---------------------------------------------------------------------------

def _thread(conn, th_id, accused, accuser, fort):
    conn.execute("MATCH (e:EventNode {id: $id}) DELETE e", {"id": th_id})
    conn.execute(
        "CREATE (e:EventNode {id: $id, description: 'probe heresy', "
        "type: 'drama_thread', template_key: 'heresy_trial', "
        "subject_id: $a, target_id: $t, fort_id: $f, state: 'active', "
        "detail: '{}'})", {"id": th_id, "a": accused, "t": accuser, "f": fort})
    return {"id": th_id, "subject_id": accused, "target_id": accuser,
            "template_key": "heresy_trial", "detail_obj": {}}


def _heretic(conn, cid, noble=False, gold=100):
    from db.placeholder_generator import insert_placeholder_char
    conn.execute("MATCH (c:Character {id: $id}) DETACH DELETE c", {"id": cid})
    insert_placeholder_char(conn, cid, cid, datetime.date(1030, 1, 1),
                            "Male", is_noble=noble)
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g",
                 {"c": cid, "g": int(gold)})
    conn.execute("MATCH (c:Character {id: $c}), (r:ReligionNode "
                 "{id: 'rel_cathar'}) CREATE (c)-[:SECRETLY_FOLLOWS]->(r)",
                 {"c": cid})


def section_g(conn, county, nofaith):
    print("\nG. heresy through the court")
    from db import religion_conflict as rc
    head = cc.head_of(conn, county)
    sun = _sunday(conn)
    town = cc.seat_of(conn, county)
    fort = town["settlement_id"]
    check("the heretic's county keeps a church court and a head",
          bool(fort and head))
    _soul(conn, "probe_cc_acc", gold=10)
    orig_h01, orig_apply = rc.h01, rc.apply_verdict
    calls = []

    def spy(*a, **kw):
        calls.append(a[2]["subject_id"] if len(a) > 2 else "")
        return orig_apply(*a, **kw)
    rc.apply_verdict = spy
    try:
        # (a) the verdict step CHARGES instead of judging
        _heretic(conn, "probe_cc_g_h1")
        th = _thread(conn, "probe_cc_g_th1", "probe_cc_g_h1", "probe_cc_acc",
                     fort)
        end_min = (sun - 4) * 1440 + 600
        rc.h01 = lambda key: 0.0              # recant, WHEN it is judged
        rc.heresy_verdict(conn, fort, th, end_min, None)
        case_id = "case_heresy_probe_cc_g_th1"
        k = je.case_of(conn, case_id)
        check("the verdict step mints a church case (heresy, accused)",
              k and k["crime"] == "heresy" and k["court"] == "church"
              and k["state"] == "accused" and k["accused_id"]
              == "probe_cc_g_h1", str(k))
        check("...and does NOT execute the verdict then and there",
              not calls and _one(
                  conn, "MATCH (c:Character {id: 'probe_cc_g_h1'})-"
                        "[:SECRETLY_FOLLOWS]->(r) RETURN r.id") is not None)
        deed = deeds.get(conn, je._deed_id_of(conn, k)) if k else None
        check("the deed is a concealment whose ref is the hidden faith",
              deed and deed["kind"] == "concealment"
              and deed["ref_id"] == "rel_cathar"
              and deed["crime_key"] == "heresy" and deed["forum"] == "church",
              str(deed))
        check("the thread records the charge",
              th["detail_obj"]["flags"].get("outcome") == "heresy_charged")
        # (b) the Sunday sitting judges it and calls apply_verdict
        force(clear=False)
        try:
            n = cc.church_sittings(conn, sun)
        finally:
            unforce()
        k = je.case_of(conn, case_id)
        check("the Sunday sitting calls apply_verdict as the executor",
              n >= 1 and calls == ["probe_cc_g_h1"], str(calls))
        check("the verdict lands (recant: the hidden faith renounced)",
              _one(conn, "MATCH (c:Character {id: 'probe_cc_g_h1'})-"
                         "[:SECRETLY_FOLLOWS]->(r) RETURN r.id") is None
              and k["state"] == "settled"
              and k["detail_obj"]["doom"]["kind"] == "heresy_recant",
              str(k["detail_obj"].get("doom")))
        d2 = deeds.get(conn, deed["id"])
        check("the deed's outcome is written (recanted = absolved)",
              d2["punishment"] == "heresy_recant" and d2["absolved"], str(d2))
        # (c) a commoner found a heretic may burn; a noble never does
        calls.clear()
        _heretic(conn, "probe_cc_g_h2", gold=100)
        th2 = _thread(conn, "probe_cc_g_th2", "probe_cc_g_h2", "probe_cc_acc",
                      fort)
        rc.h01 = lambda key: 0.99999          # the last bucket
        rc.heresy_verdict(conn, fort, th2, end_min, None)
        force(clear=False)
        try:
            cc.church_sittings(conn, sun)
        finally:
            unforce()
        dead = _one(conn, "MATCH (c:Character {id: 'probe_cc_g_h2'}) "
                          "RETURN coalesce(c.is_dead, false), c.death_cause")
        check("a commoner's last verdict is the fire (cause 'heresy')",
              dead and dead[0] and dead[1] == "heresy", str(dead))
        _heretic(conn, "probe_cc_g_h3", noble=True)
        th3 = _thread(conn, "probe_cc_g_th3", "probe_cc_g_h3", "probe_cc_acc",
                      fort)
        rc.heresy_verdict(conn, fort, th3, end_min, None)
        force(clear=False)
        try:
            cc.church_sittings(conn, sun)
        finally:
            unforce()
        row = _one(conn, "MATCH (c:Character {id: 'probe_cc_g_h3'}) RETURN "
                         "coalesce(c.is_dead, false), "
                         "coalesce(c.excommunicated, false)")
        check("a noble is cut off, never burned",
              row and not row[0] and row[1], str(row))
        # (d) a county with no church court keeps the old verdict
        if nofaith:
            ntown = cc.seat_of(conn, nofaith)
            from db import clergy_gen
            tn = clergy_gen._county_town(conn, nofaith)
            nfort = tn[0] if tn else ""
            if nfort:
                calls.clear()
                _heretic(conn, "probe_cc_g_h4")
                th4 = _thread(conn, "probe_cc_g_th4", "probe_cc_g_h4",
                              "probe_cc_acc", nfort)
                rc.h01 = lambda key: 0.0
                rc.heresy_verdict(conn, nfort, th4, end_min, None)
                check("no church court there: no case, the old verdict "
                      "stands at once",
                      calls == ["probe_cc_g_h4"]
                      and je.case_of(conn, "case_heresy_probe_cc_g_th4")
                      is None
                      and th4["detail_obj"]["flags"]["outcome"]
                      == "heresy_recant", str(calls))
            del ntown
    finally:
        rc.h01, rc.apply_verdict = orig_h01, orig_apply
        unforce()
    # (e) the oaths may clear a heretic: the church acquits
    _heretic(conn, "probe_cc_g_h5")
    th5 = _thread(conn, "probe_cc_g_th5", "probe_cc_g_h5", "probe_cc_acc",
                  fort)
    rc.heresy_verdict(conn, fort, th5, (sun - 4) * 1440 + 600, None)
    force(clear=True)
    try:
        cc.church_sittings(conn, sun)
    finally:
        unforce()
    k5 = je.case_of(conn, "case_heresy_probe_cc_g_th5")
    check("acquittal is possible: the heretic is cleared, the faith kept",
          k5 and k5["detail_obj"]["doom"]["kind"] == "acquitted"
          and _one(conn, "MATCH (c:Character {id: 'probe_cc_g_h5'})-"
                         "[:SECRETLY_FOLLOWS]->(r) RETURN r.id") is not None,
          str(k5 and k5["detail_obj"].get("doom")))
    _clear(conn, county)


# ---------------------------------------------------------------------------
# H. the player
# ---------------------------------------------------------------------------

def section_h(conn, county, pid):
    print("\nH. the player")
    head = cc.head_of(conn, county)
    sun = _sunday(conn)
    conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 2000, "
                 "c.excommunicated = false", {"p": pid})
    _soul(conn, "probe_cc_h_par")
    d = _mkdeed(conn, "cc_h", pid, "probe_cc_h_par", county,
                (sun - 2) * 1440)
    k = _mkcase(conn, "cc_h", "adultery", pid, county, (sun - 2) * 1440,
                court="church", deed=d)
    check("the player's adultery in a strict county is the church's matter",
          je.case_of(conn, k)["court"] == "church")
    zeal = cc._zeal(conn, head)
    r_ex = roll_for(je.case_of(conn, k), "excommunicate", zeal, 4)
    force(clear=False, pick=r_ex)
    try:
        r = cc.church_doom(conn, k, head, sun)
    finally:
        unforce()
    row = _one(conn, "MATCH (c:Character {id: $p}) RETURN "
                     "coalesce(c.excommunicated, false)", {"p": pid})
    check("no die excommunicates the player: public penance at worst",
          r.get("kind") == "public_penance" and row and row[0] is False,
          str(r))
    from db import religion_conflict as rc
    calls = []
    orig = rc.apply_verdict
    rc.apply_verdict = lambda *a, **kw: calls.append(a) or orig(*a, **kw)
    try:
        _heretic_pl = _mkcase(conn, "cc_h_heresy", "heresy", pid, county,
                              (sun - 2) * 1440, court="church")
        force(clear=False)
        try:
            r2 = cc.church_doom(conn, _heretic_pl, head, sun)
        finally:
            unforce()
    finally:
        rc.apply_verdict = orig
    alive = _one(conn, "MATCH (c:Character {id: $p}) "
                       "RETURN coalesce(c.is_dead, false)", {"p": pid})
    check("heresy never burns the player (no verdict is executed on him)",
          not calls and r2.get("kind") == "public_penance"
          and alive and not alive[0], str(r2))
    _clear(conn, county)


# ---------------------------------------------------------------------------
# I. the liaison's word
# ---------------------------------------------------------------------------

def _word_events(conn):
    return _rows(conn, "MATCH (e:EventNode) WHERE e.template_key = "
                       "'word_church_news' RETURN e.id, e.detail "
                       "ORDER BY e.id")


def section_i(conn, county, other, pid):
    print("\nI. the liaison's word")
    from db import clergy_gen
    from db import word
    head = cc.head_of(conn, county)
    sun = _sunday(conn)
    seat = word.seat_of(conn, pid)
    if not (pid and seat):
        check("the player has a seat to send word to", False, "skipped")
        return
    clergy_gen.ensure_schema(conn)
    _soul(conn, "probe_cc_i_chap", gold=0)
    conn.execute("MATCH (c:Character {id: 'probe_cc_i_chap'}) "
                 "SET c.council_of = $p", {"p": pid})
    conn.execute("MATCH (a:Character {id: 'probe_cc_i_chap'})-[r:LIAISON_OF]->"
                 "(:Character) DELETE r")
    conn.execute("MATCH (a:Character {id: 'probe_cc_i_chap'}), "
                 "(b:Character {id: $h}) CREATE (a)-[:LIAISON_OF]->(b)",
                 {"h": head})
    check("the chaplain is the head's liaison",
          clergy_gen.liaison_of(conn, "probe_cc_i_chap") == head)
    before_ids = {e[0] for e in _word_events(conn)}
    before = len(before_ids)
    conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 3000", {"p": pid})
    _soul(conn, "probe_cc_i_par")
    d = _mkdeed(conn, "cc_i", pid, "probe_cc_i_par", county,
                (sun - 2) * 1440)
    k = _mkcase(conn, "cc_i", "adultery", pid, county, (sun - 2) * 1440,
                court="church", deed=d)
    force(clear=False, pick=0.0)
    try:
        r = cc.church_doom(conn, k, head, sun)
    finally:
        unforce()
    evs = _word_events(conn)
    check("a doom on the lord's own soul sends word",
          r.get("kind") == "penance" and len(evs) == before + 1,
          f"{before} -> {len(evs)}")
    if len(evs) > before:
        # the NEW event, not the last by id (a world may carry older church news)
        mine = [e for e in evs if e[0] not in before_ids][-1]
        det = json.loads(mine[1] or "{}").get("word") or {}
        check("the court chaplain bears it, by mouth, at the lord's seat",
              det.get("bearer") == "probe_cc_i_chap"
              and det.get("scope") == word.HOUSEHOLD
              and det.get("kind") == "church_news", str(det))
        check("the facts are fixed narration naming the doom",
              det.get("facts") and "penance" in det["facts"][0]
              and "adultery" in det["facts"][0], str(det.get("facts")))
    # a case far from the lord: no word
    pcounty = None
    try:
        from db import justice_engine as _je
        pcounty = _je.county_of(conn, seat)
    except Exception:
        pass
    if other and other != pcounty:
        oh = cc.head_of(conn, other)
        _soul(conn, "probe_cc_i_far", gold=500)
        _soul(conn, "probe_cc_i_farpar")
        d2 = _mkdeed(conn, "cc_i_far", "probe_cc_i_far", "probe_cc_i_farpar",
                     other, (sun - 2) * 1440)
        k2 = _mkcase(conn, "cc_i_far", "adultery", "probe_cc_i_far", other,
                     (sun - 2) * 1440, court="church", deed=d2)
        n0 = len(_word_events(conn))
        force(clear=False, pick=0.0)
        try:
            cc.church_doom(conn, k2, oh, sun)
        finally:
            unforce()
        check("a doom on a soul far from the lord's household and county "
              "sends no word", len(_word_events(conn)) == n0)
        _clear(conn, other)
    _clear(conn, county)


# ---------------------------------------------------------------------------
# J. N daily passes == one N-day jump
# ---------------------------------------------------------------------------

def section_j(conn, county):
    print("\nJ. N daily passes == one N-day jump")
    sun = _sunday(conn, ahead=200)
    hour = cc.sitting_minute(sun)

    def _stage():
        _clear(conn, county)
        for k in ("cc_j_walk", "cc_j_late"):
            conn.execute("MATCH (k:CaseNode {id: $id}) DELETE k",
                         {"id": f"case_{k}"})
        _soul(conn, "probe_cc_j_walker", gold=400, piety=40)
        _soul(conn, "probe_cc_j_late", gold=400, piety=40)
        c1 = _mkcase(conn, "cc_j_walk", "adultery", "probe_cc_j_walker",
                     county, (sun - 3) * 1440, court="church")
        c2 = _mkcase(conn, "cc_j_late", "adultery", "probe_cc_j_late",
                     county, hour + 30, court="church")
        st = je._load_state(conn)
        st["day"] = sun - 5
        je._save_state(conn, st)
        return c1, c2

    def _snap(c1):
        k = je.case_of(conn, c1)
        return (k["state"], (k["detail_obj"].get("doom") or {}).get("kind"),
                _gold(conn, "probe_cc_j_walker"),
                int(_one(conn, "MATCH (c:Character "
                               "{id: 'probe_cc_j_walker'}) RETURN c.piety")[0]))

    c1, c2 = _stage()
    for d in range(sun - 4, sun):
        je.daily_pass(conn, d, [])
        if d == sun - 1:
            check("nothing is doomed between sittings",
                  je.case_of(conn, c1)["state"] == "accused")
    je.daily_pass(conn, sun, [])
    walked = _snap(c1)
    check("the daily pass dooms the church docket on Sunday",
          walked[0] == "settled" and walked[1] is not None, str(walked))
    check("a case minted after the hour waits for the next Sunday",
          je.case_of(conn, c2)["state"] == "accused")
    c1, c2 = _stage()
    je.daily_pass(conn, sun, [])
    jumped = _snap(c1)
    check("N daily passes == one N-day jump", walked == jumped,
          f"walked={walked} jumped={jumped}")
    _clear(conn, county)


# ---------------------------------------------------------------------------
# K. the witness lane presses church wrongs
# ---------------------------------------------------------------------------

def section_k(conn, county):
    print("\nK. the witness lane")
    from db import deed_witness as dw
    sun = _sunday(conn)
    _soul(conn, "probe_cc_k_a", gold=50)
    _soul(conn, "probe_cc_k_b", gold=50)
    _soul(conn, "probe_cc_k_w", gold=50)
    d = _mkdeed(conn, "cc_k", "probe_cc_k_a", "probe_cc_k_b", county,
                (sun - 2) * 1440)
    conn.execute("MATCH (k:CaseNode) WHERE k.deed_id = $d DELETE k", {"d": d})
    out = dw.resolve(conn, "probe_cc_k_w", d, (sun - 2) * 1440,
                     choice="press")
    case = je.case_of(conn, out.get("case_id") or "")
    check("a church-forum wrong is PRESSED, not turned to telling",
          out.get("choice") == "press" and case is not None, str(out))
    check("...and the case reaches the church court, accused",
          case and case["court"] == "church" and case["state"] == "accused",
          str(case))
    _clear(conn, county)


def main():
    print("=== church court probe (Crimes & Punishment C6) ===")
    db_dir = world_paths.db_file()
    print(f"world: {db_dir}")
    db = kuzu.Database(db_dir)
    conn = kuzu.Connection(db)
    try:
        je.configure(conn)
        try:
            deeds.configure(conn)
        except Exception as exc:
            print(f"  [setup] deeds schema: {exc}")
        from db import clergy_gen
        from db import death_engine
        from db import religion_mechanics
        death_engine.ensure_schema(conn)
        religion_mechanics.ensure_schema(conn)
        clergy_gen.ensure_church_clergy(conn)
        county, other, nofaith = _counties(conn)
        check("the world has a forum county with a church head",
              bool(county), str(county))
        if not county:
            return
        pid = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                         "RETURN p.id ORDER BY p.id")
        pid = pid[0] if pid else None
        section_a(conn, county, nofaith)
        section_b(conn, county, nofaith)
        section_c(conn, county)
        section_d(conn, county)
        section_e(conn, county)
        section_f(conn, county)
        section_g(conn, county, nofaith)
        if pid:
            section_h(conn, county, pid)
            section_i(conn, county, other, pid)
        section_j(conn, county)
        section_k(conn, county)
    finally:
        unforce()
        del conn
        db.close()

    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
