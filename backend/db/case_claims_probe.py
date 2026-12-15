"""
case_claims_probe.py - cases C5g-1: a matter is a CLAIM, not a truth (plan §10f / §4f.1). The courts
no longer acquit a pressed tale for want of proof: proof decides, with counterweights.

Runs on a COPY of the world (never the live file), synthetic fixtures only (any world):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe case_claims_probe

  A. prosecution_weight: saw / evidence 1, 'was told' 0.5; doomed twice x0.5, a known false oath x0.25;
     the dead hearsay never counts, an eyewitness listed as hearsay counts once, whole; firsthand is
     LINEAR, hearsay alone curved HEARSAY_CAP * (1 - exp(-raw / HEARSAY_CAP)) (no crowd of gossips equals
     one eyewitness); three eyewitnesses still hang; proof_of and the church read it
  B. the stand at the moot (doom_at_sitting): the tale's maker as a witness - one who CRACKS (a
     false_witness deed the audience saw, his weight gone, the case exposed; acquitted -> slander and
     disbelief), one who HOLDS (acquitted: no slander, still disbelief), one who holds and the tale
     CONVICTS (the record stands, oft_guilty +1, no perjury on his compurgators, belief unchanged)
  C. every court runs the one acquittal hook: the church (a cracked maker), the shire's iron (sworn
     away: disbelief, no slander), the lord's chair after a look_into's exposure (mark_exposed: slander)
  D. rumours.plant creates a claim its maker alone holds
  E. a REAL deed pressed where a tale's case stands: the tale folds into the real case (deeds.press and
     charge_from_inquiry); a tale pressed after lands on the real case
  F. false_witness is in the catalogue as perjury in law (case=False), with virtues and reactions
  G. the hearsay test (positive provenance only), the retraction (a cracked accuser: every court
     acquits), the doors (accusable / confrontable read a tale's ALLEGED cast; its maker may press it;
     press_witnesses lists the maker as a witness who saw), the word of a slander (the wronged man and
     the court learn it)
"""
import math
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
from db import probe_fixtures, world_paths  # noqa: E402
from db import deeds, rumours, deed_catalog, virtues  # noqa: E402
from db import justice_engine as je, justice_model as jm, church_court as cc  # noqa: E402

PASS = 0
FAIL = 0
M = 760000 * 1440            # a far day: nothing of the world's stands then
D = 760001


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


def main():
    print("=== case claims probe (cases C5g-1) ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)

    def rows(q, p=None):
        r = conn.execute(q, p or {})
        out = []
        while r.has_next():
            out.append(r.get_next())
        return out

    def char(cid, traits=(), piety=50, oft=0, dead=False):
        probe_fixtures.create_cypher(conn,
            "CREATE (c:Character {id: $id, name: $id, gold: 100, roles: [], council_of: '', "
            "visible_traits: $t, hidden_traits: [], piety: $pi, oft_guilty: $o, "
            "is_noble: false, is_dead: $d})",
            {"id": cid, "t": list(traits), "pi": piety, "o": oft, "d": dead})

    def via(c, d):
        r = rows("MATCH (c:Character {id: $c})-[k:KNOWS_DEED]->(d:Deed {id: $d}) RETURN k.via",
                 {"c": c, "d": d})
        return r[0][0] if r else ""

    def belief(c, d):
        r = rows("MATCH (c:Character {id: $c})-[k:KNOWS_DEED]->(d:Deed {id: $d}) "
                 "RETURN k.via, k.belief", {"c": c, "d": d})
        return deeds.belief_of(r[0][0], r[0][1]) if r else ""

    def slanders(by, victim):
        return [r[0] for r in rows(
            "MATCH (s:Character {id: $s})-[:INVOLVED_IN {role: 'actor'}]->(d:Deed {kind: 'slander'}) "
            "WHERE d.victim_id = $v RETURN d.id ORDER BY d.id", {"s": by, "v": victim})]

    def find_tag(prefix, ok):
        # the fixture's case id chosen so its keyed rolls land where the check needs them
        for i in range(40000):
            if ok(f"case_{prefix}{i}"):
                return f"{prefix}{i}"
        raise RuntimeError(f"no case id rolls as {prefix} needs")

    def curve(raw):
        return je.HEARSAY_CAP * (1 - math.exp(-raw / je.HEARSAY_CAP))

    try:
        deeds.configure(conn)
        # crime-flow H: deeds.known_by hides a deed learned after "now" (nobody knows a deed before he
        # learned it); this probe's fixture lives on a far day, so the deeds clock stands past it
        deeds._now = lambda _c: M + 1_000_000
        deeds.ensure_schema(conn)
        je.configure(conn)

        print("\nA. the prosecution's proof, weighed")
        for c in ("cq_w_acc", "cq_w_accuser", "cq_w_vic", "cq_w_eye", "cq_w_proof", "cq_w_h1", "cq_w_x"):
            char(c)
        char("cq_w_h2", oft=2)
        char("cq_w_h3")
        char("cq_w_hdead", dead=True)
        deeds.record(conn, "perjury", "cq_w_h3", victim_id="cq_w_x", witnesses=["cq_w_x"], minute=M,
                     deed_id="deed_cq_w_perj")
        did = deeds.record(conn, "theft", "cq_w_acc", victim_id="cq_w_vic", minute=M,
                           deed_id="deed_cq_w_theft", witnesses=["cq_w_eye"])
        deeds.learn(conn, "cq_w_proof", did, "evidence", M, feel=False, queue=False)
        wits = [{"cid": c, "standing": "was told", "hops": 1}
                for c in ("cq_w_h1", "cq_w_h2", "cq_w_h3", "cq_w_hdead", "cq_w_eye")]
        kid = je.mint_case(conn, "cq_w_case", "theft", "cq_w_acc", accuser_id="cq_w_accuser",
                           victim_id="cq_w_vic", minted_minute=M, state="accused", deed_id=did,
                           detail={"witnesses": wits})
        k = je.case_of(conn, kid)
        pw = je.prosecution_witnesses(conn, k)
        check("the witnesses and their weights (eye 1, proof 1, hearsay 0.5, doomed twice x0.5, "
              "a known perjurer x0.25; the dead hearsay out; the eyewitness once)",
              sorted(pw) == sorted([("cq_w_eye", 1.0, 1.0), ("cq_w_proof", 1.0, 1.0),
                                    ("cq_w_h1", 0.5, 1.0), ("cq_w_h2", 0.5, 0.5),
                                    ("cq_w_h3", 0.5, 0.25)]), str(pw))
        check("firsthand linear (eye 1 + proof 1), hearsay curved: 2 + HEARSAY_CAP * (1 - exp(-0.875))",
              abs(je.prosecution_weight(conn, k) - (2.0 + curve(0.875))) < 1e-3,
              str(je.prosecution_weight(conn, k)))
        check("proof_of's evidence IS the prosecution weight",
              je.proof_of(conn, k)[2] == je.prosecution_weight(conn, k))
        ws = []
        for n in range(1, 9):
            char(f"cq_w_g{n - 1}")
            hw = [{"cid": f"cq_w_g{i}", "standing": "was told", "hops": 1} for i in range(n)]
            ws.append(je.prosecution_weight(conn, {"id": "cq_none", "accused_id": "cq_w_acc",
                                                   "accuser_id": "", "deed_id": "",
                                                   "detail_obj": {"witnesses": hw}}))
        gains = [b - a for a, b in zip([0.0] + ws, ws)]
        check("diminishing returns: each gossip adds less than the last; a crowd never equal one eyewitness",
              all(g2 < g1 for g1, g2 in zip(gains, gains[1:])) and ws[-1] < 1.0,
              str([round(x, 3) for x in ws]))
        char("cq_ch_acc")
        char("cq_ch_head", piety=60)
        cdid = deeds.record(conn, "intimacy", "cq_ch_acc", minute=M, deed_id="deed_cq_ch_ev",
                            witnesses=["cq_w_h1", "cq_w_x"], facts=["married_other"])
        ck = je.case_of(conn, je.mint_case(conn, "cq_ch_odds", "adultery", "cq_ch_acc", minted_minute=M,
                                           state="accused", court="church", deed_id=cdid))
        p_c, _s, _w, seen_c = cc._odds(conn, ck, "cq_ch_head")
        check("the church court weighs the same proof",
              abs(seen_c - 2.0) < 1e-3
              and abs(p_c - jm.oath_clear_p(0, jm.classify("adultery")["oaths"], seen_c, 0)) < 1e-6,
              f"seen {seen_c} p {p_c}")

        print("\nB. the stand at the moot")
        for c in ("cq_s_acc", "cq_s_vic", "cq_s_accuser", "cq_s_h1", "cq_s_sw1", "cq_s_sw2", "cq_s_sw3"):
            char(c)
        char("cq_s_crack", ("Honest",), piety=95)
        char("cq_s_hold", ("Deceitful", "Brave"), piety=5)
        char("cq_s_conv", ("Deceitful", "Brave"), piety=5)
        p_honest, p_liar = je.waver_p(conn, "cq_s_crack"), je.waver_p(conn, "cq_s_hold")
        check("waver_p: piety and honesty crack a man, boldness and deceit hold him (clamped)",
              p_honest > p_liar and je.WAVER_FLOOR <= p_liar and p_honest <= je.WAVER_CEIL,
              f"{p_honest} {p_liar}")
        needed = jm.classify("theft")["oaths"]
        sworn3 = ["cq_s_sw1", "cq_s_sw2", "cq_s_sw3"]
        # the maker stands as a witness who claims to know it (weight 1, firsthand); s_h1 is hearsay
        p_cracked = max(jm.oath_clear_p(3, needed, curve(0.5), 0), je.HEARSAY_CLEAR_FLOOR)  # only hearsay left
        p_held = jm.oath_clear_p(3, needed, 1.0 + curve(0.5), 0)
        p_conv = jm.oath_clear_p(1, needed, 1.0 + curve(0.5), 0)
        cases = (
            ("cracks", "cq_s_crack", sworn3, find_tag("cq_s_c1_", lambda c: je.h01(
                f"{c}|waver|cq_s_crack") < p_honest and je.h01(f"{c}|sitting") < p_cracked)),
            ("holds", "cq_s_hold", sworn3, find_tag("cq_s_c2_", lambda c: je.h01(
                f"{c}|waver|cq_s_hold") >= p_liar and je.h01(f"{c}|sitting") < p_held)),
            ("convicts", "cq_s_conv", ["cq_s_sw1"], find_tag("cq_s_c3_", lambda c: je.h01(
                f"{c}|waver|cq_s_conv") >= je.waver_p(conn, "cq_s_conv")
                and je.h01(f"{c}|sitting") >= p_conv)))
        for n, (label, mk, sworn, tag) in enumerate(cases):
            minute = M + 100000 + n * 1440
            tale = rumours.plant(conn, mk, "theft", [("cq_s_acc", "actor"), ("cq_s_vic", "victim")],
                                 minute=minute)
            for c in ("cq_s_accuser", "cq_s_vic", "cq_s_h1"):
                deeds.learn(conn, c, tale, "told", minute + 10, feel=False, queue=False, source=mk,
                            belief="believed")
            wit = [{"cid": mk, "standing": "saw", "hops": 1},
                   {"cid": "cq_s_h1", "standing": "was told", "hops": 2}]
            kid = je.mint_case(conn, tag, "theft", "cq_s_acc", accuser_id="cq_s_accuser",
                               victim_id="cq_s_vic", minted_minute=minute + 20, state="accused",
                               deed_id=tale, detail={"rumour_deed": True, "witnesses": wit,
                                                     "oaths_sworn": list(sworn)})
            og0 = rows("MATCH (c:Character {id: 'cq_s_acc'}) RETURN coalesce(c.oft_guilty, 0)")[0][0]
            doom = je.doom_at_sitting(conn, je.case_of(conn, kid), None, D + n, [])
            det = je.case_of(conn, kid)["detail_obj"]
            og1 = rows("MATCH (c:Character {id: 'cq_s_acc'}) RETURN coalesce(c.oft_guilty, 0)")[0][0]
            fw = rows("MATCH (c:Character)-[:INVOLVED_IN {role: 'actor'}]->(d:Deed {kind: 'false_witness'}) "
                      "WHERE d.ref_id = $k RETURN c.id, d.id, d.victim_id", {"k": kid})
            perj = rows("MATCH (d:Deed {kind: 'perjury'}) WHERE d.ref_id = $k RETURN d.id", {"k": kid})
            if label == "cracks":
                check("a cracked maker: a false_witness deed, he its doer, the accused its victim",
                      len(fw) == 1 and fw[0][0] == mk and fw[0][2] == "cq_s_acc", str(fw))
                check("...seen by the court's audience and the accused",
                      bool(fw) and via("cq_s_accuser", fw[0][1]) == "saw"
                      and via("cq_s_acc", fw[0][1]) == "saw")
                check("...his weight leaves the proof; the case is exposed",
                      det.get("exposed") is True and det.get("cracked") == [mk]
                      and abs(float(doom.get("seen") or 0) - curve(0.5)) < 1e-3
                      and je.hearsay_only(conn, je.case_of(conn, kid)), str(doom))
                sl = slanders(mk, "cq_s_acc")
                check("the word of the slander: the wronged man and the court saw the maker crack, so "
                      "they know it; the maker is not taught it again",
                      bool(sl) and via("cq_s_acc", sl[0]) == "saw" and via("cq_s_accuser", sl[0]) == "saw"
                      and via(mk, sl[0]) == "did")
                check("acquitted on an exposed lie: slander against the maker, written on the doom",
                      doom.get("kind") == "acquitted" and len(slanders(mk, "cq_s_acc")) == 1
                      and det["doom"].get("slander_id") == slanders(mk, "cq_s_acc")[0], str(det))
                # User's rule (WP-TRUTH): acquittal leaves hearsay audience doubting ('heard'),
                # identically for true deeds and tales.
                check("...and the court's audience doubts the tale ('heard')",
                      belief("cq_s_accuser", tale) == "heard"
                      and belief("cq_s_vic", tale) == "heard")
                check("the stand is keyed: a re-run cracks the same man, one deed",
                      je.waver_at_hearing(conn, je.case_of(conn, kid), D + n) == [mk]
                      and len(rows("MATCH (d:Deed {kind: 'false_witness'}) WHERE d.ref_id = $k "
                                   "RETURN d.id", {"k": kid})) == 1)
            elif label == "holds":
                check("a maker who holds: no false_witness deed, the case not exposed; his word is "
                      "firsthand, so the hearsay floor does not lift the die",
                      not fw and not det.get("exposed")
                      and not je.hearsay_only(conn, je.case_of(conn, kid)))
                # User's rule (WP-TRUTH): bare acquittal brands no slanderer and leaves audience 'heard'.
                check("a bare acquittal brands no one a slanderer; the audience doubts ('heard')",
                      doom.get("kind") == "acquitted" and not slanders(mk, "cq_s_acc")
                      and not det["doom"].get("slander_id")
                      and belief("cq_s_accuser", tale) == "heard", str(doom))
            else:
                check("a tale proved by a held lie CONVICTS: the record stands (oft_guilty +1)",
                      doom.get("kind") not in ("acquitted", "", None) and og1 == og0 + 1
                      and det.get("doom_applied") and not det["doom"].get("dismissed"),
                      f"{doom} oft {og0}->{og1}")
                # User's rule (WP-TRUTH): a guilty doom plays the same right or wrong,
                # so record_perjury records compurgator perjury on a convicted tale too.
                check("...no slander; record_perjury treats a convicted tale like a true deed",
                      not slanders(mk, "cq_s_acc") and bool(perj)
                      and bool(je.record_perjury(conn, je.case_of(conn, kid), ["cq_s_sw1"], D + n)))
                check("...the audience's belief stands", belief("cq_s_accuser", tale) == "believed")

        print("\nC. every court's acquittal runs the one hook")
        for c in ("cq_c_acc", "cq_c_par", "cq_c_accuser"):
            char(c)
        char("cq_c_mk", ("Honest",), piety=95)
        p_church = jm.oath_clear_p(0, jm.classify("adultery")["oaths"], 0.0, 0)
        tc = find_tag("cq_c_", lambda c: je.h01(f"{c}|waver|cq_c_mk") < je.waver_p(conn, "cq_c_mk")
                      and je.h01(f"{c}|church") < p_church)
        ctale = rumours.plant(conn, "cq_c_mk", "intimacy", [("cq_c_acc", "actor"), ("cq_c_par", "partner")],
                              minute=M + 200000, facts=["married_other"])
        deeds.learn(conn, "cq_c_accuser", ctale, "told", M + 200010, feel=False, queue=False,
                    belief="believed")
        ckid = je.mint_case(conn, tc, "adultery", "cq_c_acc", accuser_id="cq_c_accuser",
                            minted_minute=M + 200020, state="accused", court="church", deed_id=ctale,
                            detail={"rumour_deed": True,
                                    "witnesses": [{"cid": "cq_c_mk", "standing": "was told", "hops": 1}]})
        cres = cc.church_doom(conn, ckid, "cq_ch_head", D + 20)
        cdet = je.case_of(conn, ckid)["detail_obj"]
        check("the church: its maker cracks, it acquits, the hook mints slander and doubt ('heard')",
              cres.get("kind") == "acquitted" and cdet.get("cracked") == ["cq_c_mk"]
              and bool(slanders("cq_c_mk", "cq_c_acc"))
              and cdet["doom"].get("slander_id") == slanders("cq_c_mk", "cq_c_acc")[0]
              and belief("cq_c_accuser", ctale) == "heard", str(cdet))
        for c in ("cq_i_acc", "cq_i_accuser", "cq_i_sw1", "cq_i_sw2"):
            char(c)
        char("cq_i_mk", ("Deceitful", "Brave"), piety=0)
        itale = rumours.plant(conn, "cq_i_mk", "theft", [("cq_i_acc", "actor")], minute=M + 300000)
        deeds.learn(conn, "cq_i_accuser", itale, "told", M + 300010, feel=False, queue=False,
                    belief="believed")
        ikid = je.mint_case(conn, "cq_i_case", "theft", "cq_i_acc", accuser_id="cq_i_accuser",
                            minted_minute=M + 300020, state="bound_over", court="shire", deed_id=itale,
                            detail={"rumour_deed": True, "oaths_sworn": ["cq_i_sw1", "cq_i_sw2"]})
        je._try_case(conn, je.case_of(conn, ikid), "", D + 30, [], court="shire")
        idet = je.case_of(conn, ikid)["detail_obj"]
        check("the shire's iron: sworn away; the hook moves audience to 'heard', no slander",
              (idet.get("doom") or {}).get("kind") == "acquitted_by_oath"
              and belief("cq_i_accuser", itale) == "heard" and not slanders("cq_i_mk", "cq_i_acc"),
              str(idet.get("doom")))
        for c in ("cq_a_acc", "cq_a_accuser", "cq_a_mk"):
            char(c)
        atale = rumours.plant(conn, "cq_a_mk", "theft", [("cq_a_acc", "actor")], minute=M + 400000)
        deeds.learn(conn, "cq_a_accuser", atale, "told", M + 400010, feel=False, queue=False,
                    belief="believed")
        akid = je.mint_case(conn, "cq_a_case", "theft", "cq_a_acc", accuser_id="cq_a_accuser",
                            minted_minute=M + 400020, state="accused", court="hall", deed_id=atale,
                            detail={"rumour_deed": True})
        marked = je.mark_exposed(conn, atale)
        ares = je.apply_doom(conn, akid, "acquit", by="lord", at_abs=(D + 40) * 1440 + 600)
        adet = je.case_of(conn, akid)["detail_obj"]
        # User's rule (WP-TRUTH): slander is minted only when a witness actually cracks
        # on the stand (observable courtroom retraction), never from hidden mark_exposed.
        check("mark_exposed without a witness cracking on the stand: chair acquits, audience 'heard', no slander",
              marked == [akid] and ares.get("ok") and adet["doom"]["kind"] == "acquitted"
              and not slanders("cq_a_mk", "cq_a_acc")
              and not adet["doom"].get("slander_id")
              and belief("cq_a_accuser", atale) == "heard", str(adet))

        print("\nD. rumours.plant")
        char("cq_p_mk")
        char("cq_p_t")
        ptale = rumours.plant(conn, "cq_p_mk", "theft", [("cq_p_t", "actor")], minute=M + 500000)
        pd = deeds.get(conn, ptale) or {}
        check("a planted claim its maker alone holds ('did'), told to no one",
              pd.get("rumour") is True and pd.get("rumour_origin") == "planted"
              and pd.get("rumour_by") == "cq_p_mk"
              and deeds.knowers(conn, ptale) == [("cq_p_mk", "did", False)], str(deeds.knowers(conn, ptale)))

        print("\nE. a real deed meets a pressed tale")
        for c in ("cq_f_acc", "cq_f_vic", "cq_f_mk", "cq_f_h", "cq_f_h2", "cq_f_eye",
                  "cq_g_acc", "cq_g_mk", "cq_g_h", "cq_g_lord", "cq_g_vic"):
            char(c)
        ftale = rumours.plant(conn, "cq_f_mk", "theft", [("cq_f_acc", "actor"), ("cq_f_vic", "victim")],
                              minute=M + 600000)
        deeds.learn(conn, "cq_f_h", ftale, "told", M + 600010, feel=False, queue=False, source="cq_f_mk")
        tkid = deeds.press(conn, "cq_f_h", ftale, minute=M + 600020,
                           witnesses=[{"cid": "cq_f_h2", "standing": "was told", "hops": 1}])
        rdid = deeds.record(conn, "theft", "cq_f_acc", victim_id="cq_f_vic", minute=M + 600030,
                            deed_id="deed_cq_f_real", witnesses=["cq_f_eye"])
        rkid = deeds.press(conn, "cq_f_eye", rdid, minute=M + 600040)
        tk, rk = je.case_of(conn, tkid), je.case_of(conn, rkid)
        # crime-flow FR11c N7: no `rumour` branch - a later press folds into the STANDING charge whether
        # either is a tale or a true deed (which case survived would tell the lord which was true): the
        # real deed's press lands on the tale's standing case, its witnesses kept
        check("deeds.press: the standing charge stands; the later press (a true deed here) joins it "
              "(one case, still accused, its witnesses kept)",
              bool(tk and rk) and rkid == tkid and rk["state"] == "accused"
              and any(w.get("cid") == "cq_f_h2" for w in rk["detail_obj"].get("witnesses") or []),
              f"{tk} / {rk}")
        deeds.learn(conn, "cq_f_h2", ftale, "told", M + 600050, feel=False, queue=False, source="cq_f_h")
        check("...a tale pressed after it lands on the real case",
              deeds.press(conn, "cq_f_h2", ftale, minute=M + 600060) == rkid)
        gtale = rumours.plant(conn, "cq_g_mk", "theft", [("cq_g_acc", "actor")], minute=M + 700000)
        deeds.learn(conn, "cq_g_h", gtale, "told", M + 700010, feel=False, queue=False)
        gtk = deeds.press(conn, "cq_g_h", gtale, minute=M + 700020)
        greal = deeds.record(conn, "theft", "cq_g_acc", victim_id="cq_g_vic", minute=M + 700030,
                             deed_id="deed_cq_g_real")
        inq = je.open_inquiry(conn, greal, opened_by="cq_g_lord", minute=M + 700040)
        gres = je.charge_from_inquiry(conn, inq.get("case_id") or "", "cq_g_acc", "theft",
                                      accuser_cid="cq_g_lord")
        gk = je.case_of(conn, gtk) if gtk else None
        # crime-flow FR11c N7: the duplicate charge folds into the standing case whether either is a tale
        # or a true deed: the inquiry folds into the standing (tale) charge, which stays accused
        ik = je.case_of(conn, inq.get("case_id") or "")
        check("charge_from_inquiry: a standing charge on the same matter takes it; the inquiry folds into it",
              bool(gres.get("ok")) and gres.get("case_id") == gtk
              and gres.get("existing") and bool(gk) and gk["state"] == "accused"
              and bool(ik) and ik["detail_obj"].get("merged_into") == gtk, f"{gres} / {gk} / {ik}")

        print("\nF. the false_witness deed kind")
        sp = deed_catalog.CATALOG.get("false_witness")
        check("in the catalogue as perjury in law, never the perjury case kind",
              bool(sp) and sp.crime_key == "perjury" and not sp.case
              and deeds.CASE_KINDS.get("perjury") == "perjury"
              and deeds.law_of(conn, "false_witness") == ("perjury", "secular")
              and sp.render_line and sp.roles == ("actor", "victim"))
        check("...a recantation before a court is PUBLIC (never an inventable tale)",
              sp.publicity == "public")
        check("...on the virtue axis and with a reaction, as perjury",
              virtues.DEED_VIRTUES.get("false_witness") == virtues.DEED_VIRTUES.get("perjury")
              and "false_witness" in deed_catalog.REACTIONS)

        print("\nG. hearsay test, retraction, doors, the maker as witness")
        import justice_api
        from db import matters
        for c in ("cq_h_acc", "cq_h_vic", "cq_h_accuser", "cq_h_eye", "cq_h_w", "cq_h_t"):
            char(c)
        char("cq_h_mk", ("Honest",), piety=95)
        htale = rumours.plant(conn, "cq_h_mk", "theft", [("cq_h_acc", "actor"), ("cq_h_vic", "victim")],
                              minute=M + 800000)
        deeds.learn(conn, "cq_h_accuser", htale, "told", M + 800010, feel=False, queue=False,
                    source="cq_h_mk", belief="believed")

        _hn = [0]

        def hcase(cid, accuser="cq_h_accuser", detail=None, deed=None, eye=False):
            # crime-flow C1: ONE case per deed - a second mint on the same tale joins the standing case
            # (its detail kept), so each hearsay case is laid on its own fresh tale, told the same way
            if deed is None:
                _hn[0] += 1
                _m = M + 800000 + _hn[0] * 1440          # (a tale is keyed by its day: a new day, a new tale)
                deed = rumours.plant(conn, "cq_h_mk", "theft", [("cq_h_acc", "actor"), ("cq_h_vic", "victim")],
                                     minute=_m)
                deeds.learn(conn, "cq_h_accuser", deed, "told", _m + 10, feel=False, queue=False,
                            source="cq_h_mk", belief="believed")
                if eye:
                    deeds.learn(conn, "cq_h_eye", deed, "saw", _m + 30, feel=False, queue=False)
            return je.case_of(conn, je.mint_case(
                conn, cid, "theft", "cq_h_acc", accuser_id=accuser, victim_id="cq_h_vic",
                minted_minute=M + 800020, state="accused", deed_id=deed,
                detail=dict({"rumour_deed": True}, **(detail or {}))))
        check("hearsay_only: an accuser who was only told -> True",
              je.hearsay_only(conn, hcase("cq_h_c1")))
        _c2 = hcase("cq_h_c2", detail={"identified": True})
        check("...False red-handed (identified), however he came to know it",
              not je.hearsay_only(conn, _c2), str(_c2))
        deeds.learn(conn, "cq_h_eye", htale, "saw", M + 800030, feel=False, queue=False)
        check("...False once an un-cracked witness SAW it",
              not je.hearsay_only(conn, hcase("cq_h_c3", eye=True, detail={
                  "witnesses": [{"cid": "cq_h_eye", "standing": "saw", "hops": 0}]})))
        check("...but an eyewitness who cracked no longer counts: True again",
              je.hearsay_only(conn, hcase("cq_h_c4", eye=True, detail={
                  "cracked": ["cq_h_eye"],
                  "witnesses": [{"cid": "cq_h_eye", "standing": "saw", "hops": 0}]})))
        check("...the maker accusing his own tale claims to know it ('did'): False",
              not je.hearsay_only(conn, hcase("cq_h_c5", accuser="cq_h_mk")))
        gr = deeds.record(conn, "theft", "cq_h_acc", victim_id="cq_h_vic", minute=M + 800040,
                          deed_id="deed_cq_h_real")
        check("...a crown-minted case with no provenance at all is NOT hearsay",
              not je.hearsay_only(conn, je.case_of(conn, je.mint_case(
                  conn, "cq_h_crown", "theft", "cq_h_acc", accuser_id="", victim_id="cq_h_vic",
                  minted_minute=M + 800050, state="accused", deed_id=gr))))
        # the retraction: the maker presses his own tale, cracks, and every court acquits
        tg = find_tag("cq_h_r", lambda c: je.h01(f"{c}|waver|cq_h_mk") < je.waver_p(conn, "cq_h_mk"))
        rtale = rumours.plant(conn, "cq_h_mk", "theft", [("cq_h_acc", "actor"), ("cq_h_vic", "victim")],
                              minute=M + 810000)      # (htale has an eyewitness: a fresh tale)
        rk = hcase(tg, accuser="cq_h_mk", deed=rtale)
        rd = je.doom_at_sitting(conn, rk, None, D + 60, [])
        rdet = je.case_of(conn, rk["id"])["detail_obj"]
        check("a cracked ACCUSER retracts: acquitted, exposed, whatever the roll; slander on the doom",
              rd.get("kind") == "acquitted" and rd.get("retracted") is True and rdet.get("exposed")
              and rdet.get("cracked") == ["cq_h_mk"] and bool(slanders("cq_h_mk", "cq_h_acc")), str(rd))
        # the doors
        for c in ("cq_k_mk", "cq_k_h", "cq_k_acc"):
            char(c)
        ktale = rumours.plant(conn, "cq_k_mk", "theft", [("cq_k_acc", "actor")], minute=M + 900000)
        deeds.learn(conn, "cq_k_h", ktale, "told", M + 900010, feel=False, queue=False,
                    source="cq_k_mk", belief="believed")
        check("accusable_deeds: a tale he HEARD, and one he planted himself ('did'), may be pressed",
              any(r["deed_id"] == ktale for r in justice_api.accusable_deeds(conn, "cq_k_h", ["cq_k_acc"]))
              and any(r["deed_id"] == ktale
                      for r in justice_api.accusable_deeds(conn, "cq_k_mk", ["cq_k_acc"])))
        check("confrontable_deeds reads the tale's alleged cast too",
              any(r["deed_id"] == ktale for r in justice_api.confrontable_deeds(conn, "cq_k_h", ["cq_k_acc"])))
        wl = matters.press_witnesses(conn, "cq_k_h", ktale, accused_id="cq_k_acc")
        check("press_witnesses on a tale: its maker stands as a witness who SAW; the alleged never does",
              any(w["cid"] == "cq_k_mk" and w["standing"] == "saw" for w in wl)
              and not any(w["cid"] == "cq_k_acc" for w in wl), str(wl))
        kcase = je.case_of(conn, je.mint_case(
            conn, "cq_k_case", "theft", "cq_k_acc", accuser_id="cq_k_h", minted_minute=M + 900020,
            state="accused", deed_id=ktale, detail={"rumour_deed": True, "witnesses": wl}))
        check("...and his word is firsthand proof (weight 1) until he cracks",
              [(c, b) for c, b, _cr in je.prosecution_witnesses(conn, kcase)] == [("cq_k_mk", 1.0)]
              and not je.hearsay_only(conn, kcase))
        # three honest eyewitnesses of a real crime: linear proof, a murderer still hangs
        for c in ("cq_m_acc", "cq_m_vic", "cq_m_e1", "cq_m_e2", "cq_m_e3"):
            char(c)
        md = deeds.record(conn, "theft", "cq_m_acc", victim_id="cq_m_vic", minute=M + 950000,
                          deed_id="deed_cq_m", witnesses=["cq_m_e1", "cq_m_e2", "cq_m_e3"])
        mk3 = je.case_of(conn, je.mint_case(conn, "cq_m_case", "theft", "cq_m_acc",
                                            accuser_id="cq_m_e1", minted_minute=M + 950010,
                                            state="accused", deed_id=md))
        check("three eyewitnesses weigh 3 (linear), no hearsay floor, p_clear <= 0.40 on 1.5x oaths",
              abs(je.prosecution_weight(conn, mk3) - 3.0) < 1e-6 and not je.hearsay_only(conn, mk3)
              and jm.oath_clear_p(1.5 * jm.classify("theft")["oaths"], jm.classify("theft")["oaths"],
                                  3.0, 0) <= 0.40)
        # H. cases C5g-2a fixes: bring a claim (crime check, docket at once), claims_of's case_id,
        # the inquiry card's "Bring them to answer" on a tale
        print("\nH. bring / claims_of / the inquiry card")
        import cases_api
        import justice_api
        from fastapi import HTTPException
        from db import matters
        for c in ("cq_n_pl", "cq_n_t", "cq_n_o"):
            char(c)
        cases_api._db = lambda: conn
        justice_api._conn = conn
        justice_api._player_id = lambda: "cq_n_pl"
        nocrime = next((k for k, (_f, ck) in deeds.KINDS.items() if not ck), "")
        ntale = rumours.plant(conn, "cq_n_pl", nocrime, [("cq_n_t", "actor")], minute=M + 960000) \
            if nocrime else ""
        if ntale:
            try:
                cases_api.post_bring(ntale, {"forum": "council"})
                refused = False
            except HTTPException as exc:
                refused = exc.status_code == 400
            check("a tale that names no crime cannot be brought to the council", refused)
        ctale = rumours.plant(conn, "cq_n_pl", "theft", [("cq_n_t", "actor")], minute=M + 960100)
        ep0 = matters.epoch()
        br = cases_api.post_bring(ctale, {"forum": "council"})
        kid = br.get("case_id") or ""
        check("bringing a claim bumps the docket epoch (the inquiry is on the docket at once)",
              matters.epoch() != ep0)
        row = next((c for c in cases_api.claims_of(conn, "cq_n_pl") if c["deed_id"] == ctale), {})
        check("brought: the claim names the standing case he opened", bool(kid) and row.get("case_id") == kid,
              str(row))
        cd = deeds.get(conn, ctale)
        check("a tale's doers for the inquiry card come from cast_of (ALLEGED); involved is empty",
              any(r in deeds.DOER_ROLES for _c, r in deeds.cast_of(conn, cd))
              and not deeds.involved(conn, ctale))
        conn.execute("MATCH (k:CaseNode {id: $k}) SET k.state = 'lapsed'", {"k": kid})
        row = next((c for c in cases_api.claims_of(conn, "cq_n_pl") if c["deed_id"] == ctale), {})
        check("a lapsed case leaves the claim bringable again (no case_id)", "case_id" not in row, str(row))
        otale = rumours.plant(conn, "cq_n_o", "theft", [("cq_n_t", "actor")], minute=M + 960200)
        deeds.learn(conn, "cq_n_pl", otale, "did", M + 960210, feel=False, queue=False)
        je.open_inquiry(conn, otale, opened_by="cq_n_o", minute=M + 960220)
        row = next((c for c in cases_api.claims_of(conn, "cq_n_pl") if c["deed_id"] == otale), {})
        check("a covert NPC inquiry's id is never leaked through a claim", "case_id" not in row, str(row))
    finally:
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
