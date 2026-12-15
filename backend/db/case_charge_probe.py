"""
case_charge_probe.py - WP-A (plan P6): charging a suspect from an open inquiry,
the proof tally the lord holds, the `charge_suspect` council motion, and
`new_evidence` after acquittal.

Runs on a COPY of the world (never the live file), synthetic fixtures only (any world):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe case_charge_probe

  A. POST /api/cases/{case_id}/charge: unknown-doer inquiry + named soul (even outside
     `_suspects`) succeeds (`accused`, accuser = lord, matters epoch bumped); charging
     a second soul while the first stands charged is refused 409 with the exact reason
     "Withdraw the charge to accuse another."; charging self, dead, unnamed soul,
     unknown case, or invalid crime is refused; withdrawing lets another be charged.
  B. `proof` on case_file counts ONLY what the lord holds: a world-wide eyewitness
     the lord never heard from is NOT counted; testimony only the lord holds counts
     (`saw` -> first_hand, other positive -> hearsay, negative -> none); delivered
     record findings count (`unmask`, undelivered, and opinion `suspect` do not).
  C. Council motion `charge_suspect` appears in `_inquiry_cards` for souls marked
     guilty (`g`) or suspect (`s`) on the case board, not unmarked or cleared (`c`),
     with `armed: True` and `"Charge <name>"`; `finance_sweep.apply_decision` charges
     the suspect and refuses a second while one stands charged.
  D. An innocent soul can be charged identically to a guilty one (same result apart
     from ids).
  E. `new_evidence` after acquittal: blocked without new evidence or with pre-acquittal
     testimony; unlocked by testimony learned after acquittal OR by a finding whose
     report word was DELIVERED (`KNOWS_RUMOR.learned_minute`) after acquittal even when
     its finding day `d` predates the acquittal.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from fastapi import HTTPException  # noqa: E402
import kuzu  # noqa: E402
from db import probe_fixtures  # noqa: E402
from db import world_paths  # noqa: E402
from db import case_board as cb, deeds, drama_engine as de  # noqa: E402
from db import finance_sweep as fsw, justice_engine as je  # noqa: E402
from db import matters, name_knowledge as nk, officer_missions as om  # noqa: E402
from db import testimony as ty  # noqa: E402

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


def char(conn, cid, roles=(), is_dead=False):
    probe_fixtures.create_cypher(
        conn,
        "CREATE (c:Character {id: $id, name: $id, gold: 0, roles: $r, council_of: '', "
        "visible_traits: [], hidden_traits: [], stewardship: 10, is_noble: false, is_dead: $d})",
        {"id": cid, "r": list(roles), "d": bool(is_dead)})


def main():
    print("=== case charge probe (WP-A / plan P6) ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    import cases_api
    import justice_api
    orig_pid = justice_api._player_id
    try:
        deeds.configure(conn)
        deeds.ensure_schema(conn)
        nk.ensure_schema(conn)
        de.ensure_schema(conn)
        je.configure(conn)
        justice_api.configure(conn)
        cases_api.configure(conn)
        justice_api._player_id = lambda: "cc_lord"

        now = deeds._now(conn)
        if now < 1440 * 10:
            now = 400_000
        today = now // 1440
        acq_day = today - 3
        acq_min = acq_day * 1440 + 600

        def call_charge(case_id, body):
            """The CHARGING RULES, called as the engine function the route wraps (P8a, user 11-26: the
            route is gated by who carries the order; this probe tests the rules, not the carrying).
            Answers in the route's shape: (200, {ok, case_id, state}) or (status, {detail})."""
            res = cases_api.charge_case(conn, "cc_lord", case_id, str(body.get("accused_cid") or ""),
                                        str(body.get("crime") or ""))
            if res.get("ok"):
                return 200, res
            return int(res.get("status") or 409), {"detail": res.get("reason")}

        def call_route(case_id, body):
            """The player's ROUTE, with its order gate in front (section F)."""
            try:
                return 200, cases_api.post_charge(case_id, body)
            except HTTPException as exc:
                return exc.status_code, {"detail": exc.detail}

        char(conn, "cc_lord", ["Player"])
        char(conn, "cc_dead", is_dead=True)
        known_souls = (
            "cc_real_doer", "cc_innocent", "cc_second", "cc_beyond", "cc_dead",
            "cc_other_lord", "cc_vic", "cc_wit_hidden", "cc_wit_heard", "cc_off",
            "cc_unmarked", "cc_cleared", "cc_marked_g", "cc_marked_s", "cc_acq1", "cc_acq2",
        )
        for c in known_souls:
            if c != "cc_dead":
                char(conn, c)
            nk.ensure_knows_name(conn, "cc_lord", c, "told", 1)
        char(conn, "cc_stranger")   # never named to cc_lord

        # ------------------------------------------------------------------ A
        print("\nA. POST /api/cases/{case_id}/charge and refusal gates")
        did_a = deeds.record(conn, "theft", "cc_real_doer", victim_id="cc_vic",
                             minute=now - 6000, origin="opening", ref_id="cc_ref_a",
                             deed_id="deed_cc_a", crime_key="theft")
        deeds.learn(conn, "cc_lord", did_a, "told_unknown", now - 5500, queue=False)
        c_a = je.open_inquiry(conn, did_a, opened_by="cc_lord", minute=now - 5000)["case_id"]

        did_hid = deeds.record(conn, "theft", "cc_real_doer", victim_id="cc_vic",
                               minute=now - 6000, origin="opening", ref_id="cc_ref_hid",
                               deed_id="deed_cc_hid", crime_key="theft")
        deeds.learn(conn, "cc_other_lord", did_hid, "told_unknown", now - 5500, queue=False)
        c_hid = je.open_inquiry(conn, did_hid, opened_by="cc_other_lord",
                                minute=now - 5000)["case_id"]

        fa0 = cases_api.case_file(conn, "cc_lord", c_a)
        check("cc_beyond is outside _suspects list",
              fa0 is not None and "cc_beyond" not in [s["cid"] for s in fa0["suspects"]],
              str(fa0 and fa0.get("suspects")))

        st_self, r_self = call_charge(c_a, {"accused_cid": "cc_lord"})
        check("charging himself is refused", st_self == 409, str((st_self, r_self)))
        st_dead, r_dead = call_charge(c_a, {"accused_cid": "cc_dead"})
        check("charging a dead soul is refused", st_dead == 409, str((st_dead, r_dead)))
        st_str, r_str = call_charge(c_a, {"accused_cid": "cc_stranger"})
        check("charging a soul not known by name is refused", st_str == 409, str((st_str, r_str)))
        st_no, r_no = call_charge("case_nope_cc", {"accused_cid": "cc_beyond"})
        check("charging on a nonexistent case is refused", st_no == 404, str((st_no, r_no)))
        st_hid, r_hid = call_charge(c_hid, {"accused_cid": "cc_beyond"})
        check("charging on a covert case he does not know is refused", st_hid == 404,
              str((st_hid, r_hid)))
        st_badc, r_badc = call_charge(c_a, {"accused_cid": "cc_beyond", "crime": "not_a_crime"})
        check("charging with an unknown crime is refused", st_badc == 400, str((st_badc, r_badc)))

        ep0 = matters.epoch()
        st_ok, r_ok = call_charge(c_a, {"accused_cid": "cc_beyond"})
        ka = je.case_of(conn, c_a)
        check("unknown-doer inquiry + named soul outside _suspects succeeds",
              st_ok == 200 and r_ok == {"ok": True, "case_id": c_a, "state": "accused"}
              and ka["state"] == "accused" and ka["accused_id"] == "cc_beyond"
              and ka["accuser_id"] == "cc_lord" and matters.epoch() > ep0,
              str((st_ok, r_ok, ka and (ka["state"], ka["accused_id"], ka["accuser_id"]))))

        st_2, r_2 = call_charge(c_a, {"accused_cid": "cc_second"})
        check("charging a second soul while the first stands charged is refused with exact reason",
              st_2 == 409 and r_2.get("detail") == "Withdraw the charge to accuse another."
              and je.case_of(conn, c_a)["accused_id"] == "cc_beyond",
              str((st_2, r_2)))

        wd = je.withdraw_press(conn, c_a, "cc_lord")
        st_ov, r_ov = call_charge(c_a, {"accused_cid": "cc_second", "crime": "embezzlement"})
        ka2 = je.case_of(conn, c_a)
        check("after withdrawing, another soul can be charged with an explicit valid crime",
              wd.get("ok") and st_ov == 200 and ka2["state"] == "accused"
              and ka2["accused_id"] == "cc_second" and ka2["crime"] == "embezzlement",
              str((wd, st_ov, r_ov, ka2 and (ka2["state"], ka2["accused_id"], ka2["crime"]))))

        # ------------------------------------------------------------------ B
        print("\nB. proof counts only what the lord holds")
        did_p = deeds.record(conn, "theft", "cc_real_doer", victim_id="cc_vic",
                             minute=now - 6000, origin="opening", ref_id="cc_ref_p",
                             deed_id="deed_cc_p", crime_key="theft")
        deeds.learn(conn, "cc_wit_hidden", did_p, "saw", now - 5900, queue=False)
        deeds.learn(conn, "cc_lord", did_p, "told", now - 5500, queue=False)
        c_p = je.open_inquiry(conn, did_p, opened_by="cc_lord", minute=now - 5000)["case_id"]

        fp0 = cases_api.case_file(conn, "cc_lord", c_p)
        check("world-wide eyewitness the lord never heard from is NOT counted",
              fp0 is not None and fp0.get("proof") == {"first_hand": 0, "hearsay": 1, "records": 0},
              str(fp0 and fp0.get("proof")))

        kp = je.case_of(conn, c_p)
        ty.record(conn, "cc_wit_heard", kp, "what_saw",
                  {"id": "saw", "kind": "saw", "refs": {"doer": ["cc_real_doer"]}},
                  ears={"cc_lord"})
        ty.record(conn, "cc_wit_hidden", kp, "what_saw",
                  {"id": "saw", "kind": "saw", "refs": {"doer": ["cc_real_doer"]}},
                  ears={"cc_other_lord"})
        ty.record(conn, "cc_wit_heard", kp, "who_with",
                  {"id": "with", "kind": "with", "refs": {"who": ["cc_second"]}},
                  ears={"cc_lord"})
        ty.record(conn, "cc_wit_heard", kp, "whereabouts",
                  {"id": "dont_know", "kind": "dont_know", "refs": {}},
                  ears={"cc_lord"})
        fp1 = cases_api.case_file(conn, "cc_lord", c_p)
        check("only lord-held positive testimony counts (saw=first_hand, with=hearsay, dont_know=0)",
              fp1 and fp1.get("proof") == {"first_hand": 1, "hearsay": 2, "records": 0},
              str(fp1 and fp1.get("proof")))

        det_p = dict((je.case_of(conn, c_p) or {}).get("detail_obj") or {})
        det_p["found"] = [
            {"k": "record", "c": [], "r": "short_render", "by": "cc_off", "d": today},
            {"k": "unmask", "c": ["cc_real_doer"], "r": "cc_wit_heard", "by": "cc_off", "d": today},
            {"k": "suspect", "c": ["cc_real_doer"], "r": "", "by": "cc_off", "d": today},
        ]
        je._set_case(conn, c_p, detail=json.dumps(det_p))
        fp2 = cases_api.case_file(conn, "cc_lord", c_p)
        check("undelivered findings do not count in proof.records",
              fp2 and fp2.get("proof") == {"first_hand": 1, "hearsay": 2, "records": 0},
              str(fp2 and fp2.get("proof")))

        st = om._fe()._load_state(conn)
        om._missions(st).append({
            "id": "m_cc_p", "kind": "inquire", "case_id": c_p, "owner_pid": "cc_lord",
            "officer_cid": "cc_off", "started_day": today - 1, "state": "done",
            "word_id": "ev_cc_not_delivered",
        })
        om._fe()._save_state(conn, st)
        fp3 = cases_api.case_file(conn, "cc_lord", c_p)
        check("done mission with undelivered report word does not count",
              fp3 and fp3.get("proof") == {"first_hand": 1, "hearsay": 2, "records": 0},
              str(fp3 and fp3.get("proof")))

        st = om._fe()._load_state(conn)
        for m in om._missions(st):
            if m.get("id") == "m_cc_p":
                m.pop("word_id", None)
        om._fe()._save_state(conn, st)
        fp4 = cases_api.case_file(conn, "cc_lord", c_p)
        check("delivered record finding counts; unmask and suspect do not",
              fp4 and fp4.get("proof") == {"first_hand": 1, "hearsay": 2, "records": 1},
              str(fp4 and fp4.get("proof")))

        conn.execute("MATCH (p:Character {id: 'cc_lord'})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
                     "SET r.via = 'saw'", {"d": did_p})
        fp5 = cases_api.case_file(conn, "cc_lord", c_p)
        check("lord's own first-hand KNOWS_DEED (via='saw') moves from hearsay to first_hand",
              fp5 and fp5.get("proof") == {"first_hand": 2, "hearsay": 1, "records": 1},
              str(fp5 and fp5.get("proof")))

        # ------------------------------------------------------------------ C
        print("\nC. council motion charge_suspect")
        did_m = deeds.record(conn, "theft", "cc_real_doer", victim_id="cc_vic",
                             minute=now - 6000, origin="opening", ref_id="cc_ref_m",
                             deed_id="deed_cc_m", crime_key="theft")
        deeds.learn(conn, "cc_lord", did_m, "told_unknown", now - 5500, queue=False)
        c_m = je.open_inquiry(conn, did_m, opened_by="cc_lord", minute=now - 5000)["case_id"]

        allowed_m = {"cc_marked_g", "cc_marked_s", "cc_cleared", "cc_unmarked"}
        cb.apply_op(conn, c_m, {"op": "mark", "cid": "cc_marked_g", "value": "g"}, set(), allowed_m)
        cb.apply_op(conn, c_m, {"op": "mark", "cid": "cc_marked_s", "value": "s"}, set(), allowed_m)
        cb.apply_op(conn, c_m, {"op": "mark", "cid": "cc_cleared", "value": "c"}, set(), allowed_m)

        cards = matters._inquiry_cards(
            conn, "cc_lord", {"today": today, "title_id": ""},
            deeds.viewer_namer(conn, "cc_lord"), set(), only_case=c_m)
        card = next((x for x in cards if x["id"] == f"case:{c_m}"), None)
        ch = (card or {}).get("_decree_choices") or []
        cs_ch = [c for c in ch if c.get("kind") == "charge_suspect"]
        cs_by = {c["args"]["accused_cid"]: c for c in cs_ch}
        check("charge_suspect motion exists for guilty/suspect marks and not unmarked or cleared",
              set(cs_by) == {"cc_marked_g", "cc_marked_s"}
              and cs_by["cc_marked_g"]["label"] == "Charge cc_marked_g"
              and cs_by["cc_marked_g"].get("armed") is True
              and cs_by["cc_marked_s"]["label"] == "Charge cc_marked_s"
              and cs_by["cc_marked_s"].get("armed") is True
              and any(c.get("kind") == "close_inquiry" for c in ch),
              str(ch))

        spec_g = {"kind": "charge_suspect", "args": dict(cs_by["cc_marked_g"]["args"])}
        check("charge_suspect validates, is armed, files under case id, and has effect summary",
              matters._valid_motion(spec_g)
              and "charge_suspect" in matters.ARMED_KINDS
              and matters.matter_id_for("charge_suspect", spec_g["args"]) == f"case:{c_m}"
              and bool(matters.effect_summary(conn, spec_g)),
              str(spec_g))

        res_m = fsw.apply_decision(conn, om._fe(), "cc_lord", "", spec_g, by="decree")
        km = je.case_of(conn, c_m)
        check("apply_decision(charge_suspect) charges the marked soul as accuser=lord",
              res_m.get("ok") is True and km and km["state"] == "accused"
              and km["accused_id"] == "cc_marked_g" and km["accuser_id"] == "cc_lord",
              str((res_m, km and (km["state"], km["accused_id"], km["accuser_id"]))))

        spec_s = {"kind": "charge_suspect", "args": dict(cs_by["cc_marked_s"]["args"])}
        res_m2 = fsw.apply_decision(conn, om._fe(), "cc_lord", "", spec_s, by="decree")
        check("apply_decision(charge_suspect) refuses a second suspect while charged",
              not res_m2.get("ok") and res_m2.get("reason") == "Withdraw the charge to accuse another.",
              str(res_m2))

        # ------------------------------------------------------------------ D
        print("\nD. an innocent soul is charged identically to a guilty one")
        did_g = deeds.record(conn, "theft", "cc_real_doer", victim_id="cc_vic",
                             minute=now - 6000, origin="opening", ref_id="cc_ref_g",
                             deed_id="deed_cc_g", crime_key="theft")
        did_i = deeds.record(conn, "theft", "cc_real_doer", victim_id="cc_vic",
                             minute=now - 6000, origin="opening", ref_id="cc_ref_i",
                             deed_id="deed_cc_i", crime_key="theft")
        deeds.learn(conn, "cc_lord", did_g, "told_unknown", now - 5500, queue=False)
        deeds.learn(conn, "cc_lord", did_i, "told_unknown", now - 5500, queue=False)
        c_g = je.open_inquiry(conn, did_g, opened_by="cc_lord", minute=now - 5000)["case_id"]
        c_i = je.open_inquiry(conn, did_i, opened_by="cc_lord", minute=now - 5000)["case_id"]

        stg, rg = call_charge(c_g, {"accused_cid": "cc_real_doer"})
        sti, ri = call_charge(c_i, {"accused_cid": "cc_innocent"})
        ki = je.case_of(conn, c_i)
        check("innocent and guilty charges give identical results apart from ids",
              stg == 200 and sti == 200
              and {k: v for k, v in rg.items() if k != "case_id"}
              == {k: v for k, v in ri.items() if k != "case_id"}
              and ki["state"] == "accused" and ki["accused_id"] == "cc_innocent"
              and ki["accuser_id"] == "cc_lord",
              str((stg, rg, sti, ri)))

        # ------------------------------------------------------------------ E
        print("\nE. new_evidence after acquittal (testimony learned minute & report delivery minute)")
        did_e1 = deeds.record(conn, "theft", "cc_real_doer", victim_id="cc_vic",
                              minute=acq_min - 5000, origin="opening", ref_id="cc_ref_e1",
                              deed_id="deed_cc_e1", crime_key="theft")
        deeds.learn(conn, "cc_lord", did_e1, "told_unknown", acq_min - 4500, queue=False)
        c_e1 = je.open_inquiry(conn, did_e1, opened_by="cc_lord", minute=acq_min - 4000)["case_id"]
        st_e1a, _ = call_charge(c_e1, {"accused_cid": "cc_acq1"})
        je.apply_doom(conn, je.case_of(conn, c_e1), "acquit", by="lord", at_abs=acq_min)
        je.reopen_inquiry(conn, c_e1)
        st_e1b, r_e1b = call_charge(c_e1, {"accused_cid": "cc_acq1"})
        check("re-charging an acquitted suspect without new evidence is refused",
              st_e1a == 200 and st_e1b == 409, str((st_e1a, st_e1b, r_e1b)))

        td_old = ty.record(conn, "cc_wit_heard", je.case_of(conn, c_e1), "whereabouts",
                           {"id": "at", "kind": "at", "refs": {"place": "hall"}}, ears={"cc_lord"})
        conn.execute("MATCH (p:Character {id: 'cc_lord'})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
                     "SET r.minute = $m", {"d": td_old, "m": acq_min - 500})
        st_e1c, r_e1c = call_charge(c_e1, {"accused_cid": "cc_acq1"})
        check("testimony learned before acquittal does NOT unlock re-charging",
              bool(td_old) and st_e1c == 409, str((td_old, st_e1c, r_e1c)))

        td_new = ty.record(conn, "cc_wit_heard", je.case_of(conn, c_e1), "what_saw",
                           {"id": "saw", "kind": "saw", "refs": {"doer": ["cc_acq1"]}},
                           ears={"cc_lord"})
        conn.execute("MATCH (p:Character {id: 'cc_lord'})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
                     "SET r.minute = $m", {"d": td_new, "m": now})
        st_e1d, r_e1d = call_charge(c_e1, {"accused_cid": "cc_acq1"})
        check("testimony learned after acquittal unlocks re-charging",
              bool(td_new) and st_e1d == 200 and r_e1d.get("state") == "accused",
              str((td_new, st_e1d, r_e1d)))

        did_e2 = deeds.record(conn, "theft", "cc_real_doer", victim_id="cc_vic",
                              minute=acq_min - 5000, origin="opening", ref_id="cc_ref_e2",
                              deed_id="deed_cc_e2", crime_key="theft")
        deeds.learn(conn, "cc_lord", did_e2, "told_unknown", acq_min - 4500, queue=False)
        c_e2 = je.open_inquiry(conn, did_e2, opened_by="cc_lord", minute=acq_min - 4000)["case_id"]
        call_charge(c_e2, {"accused_cid": "cc_acq2"})
        je.apply_doom(conn, je.case_of(conn, c_e2), "acquit", by="lord", at_abs=acq_min)
        je.reopen_inquiry(conn, c_e2)
        det_e2 = dict((je.case_of(conn, c_e2) or {}).get("detail_obj") or {})
        det_e2["found"] = [{"k": "record", "c": [], "r": "short_render",
                            "by": "cc_off", "d": acq_day - 2}]
        je._set_case(conn, c_e2, detail=json.dumps(det_e2))
        wid = "ev_cc_delivered_report"
        probe_fixtures.create_full(conn, "EventNode", {
            "id": wid, "type": "word", "state": "occurred", "abs_minute": acq_min - 2000,
            "detail": json.dumps({"word": {"state": "delivered", "kind": "inquire"}}),
        })
        st = om._fe()._load_state(conn)
        om._missions(st).append({
            "id": "m_cc_e2", "kind": "inquire", "case_id": c_e2, "owner_pid": "cc_lord",
            "officer_cid": "cc_off", "started_day": acq_day - 3, "state": "done",
            "word_id": wid,
        })
        om._fe()._save_state(conn, st)
        st_e2_no, _ = call_charge(c_e2, {"accused_cid": "cc_acq2"})
        check("finding without a recorded delivery minute does NOT unlock re-charging",
              st_e2_no == 409, str(st_e2_no))

        de.mark_event_seen(conn, "cc_lord", wid, now, "cc_off")
        st_e2_ok, r_e2_ok = call_charge(c_e2, {"accused_cid": "cc_acq2"})
        check("finding found before acquittal but DELIVERED after acquittal unlocks re-charging",
              st_e2_ok == 200 and r_e2_ok.get("state") == "accused",
              str((st_e2_ok, r_e2_ok)))

        # ------------------------------------------------------------------ F
        print("\nF. the route's order gate (P8a: a charge is carried by a named officer)")
        did_f = deeds.record(conn, "theft", "cc_real_doer", victim_id="cc_vic",
                             minute=now - 6000, origin="opening", ref_id="cc_ref_f",
                             deed_id="deed_cc_f", crime_key="theft")
        deeds.learn(conn, "cc_lord", did_f, "told_unknown", now - 5500, queue=False)
        c_f = je.open_inquiry(conn, did_f, opened_by="cc_lord", minute=now - 5000)["case_id"]
        import tick_engine
        old_gl = tick_engine._get_locations
        try:
            locs_f = {"cc_lord": "cc_hall_a"}
            tick_engine._get_locations = lambda: locs_f
            # cc_hall_a is a fixture room that belongs to NO place, which matter_post._has_post rightly reads as
            # open country ("No post leaves this place"). This section tests who CARRIES the order, not the
            # post; order_post_probe covers the open-country refusal.
            from db import matter_post as _mp_cc
            old_hp, _mp_cc._has_post = _mp_cc._has_post, (lambda *a, **k: True)
            st_f0, r_f0 = call_route(c_f, {"accused_cid": "cc_off"})
            check("route: no one seated to carry it and the lord away from his seat -> 409, no charge",
                  st_f0 == 409 and r_f0.get("detail") == "There is no one to carry that order."
                  and not je.case_of(conn, c_f).get("accused_id"), str((st_f0, r_f0)))

            char(conn, "cc_chan", ["Chancellor"])
            conn.execute("MATCH (c:Character {id: 'cc_chan'}) SET c.council_of = 'cc_lord'")
            locs_f["cc_chan"] = "cc_hall_b"
            st_f1, r_f1 = call_route(c_f, {"accused_cid": "cc_off"})
            check("route: the chancellor elsewhere -> by_letter to him, nothing charged yet",
                  st_f1 == 200 and r_f1.get("reason") == "by_letter" and r_f1.get("ok") is False
                  and (r_f1.get("letter_to") or {}).get("cid") == "cc_chan"
                  and r_f1.get("order", {}).get("kind") == "charge"
                  and not je.case_of(conn, c_f).get("accused_id"), str((st_f1, r_f1)))

            locs_f["cc_chan"] = "cc_hall_a"
            st_f2, r_f2 = call_route(c_f, {"accused_cid": "cc_off"})
            kf = je.case_of(conn, c_f)
            check("route: the chancellor in the lord's room -> the charge acts at once",
                  st_f2 == 200 and r_f2 == {"ok": True, "case_id": c_f, "state": "accused"}
                  and kf["accused_id"] == "cc_off", str((st_f2, r_f2, kf and kf.get("accused_id"))))
        finally:
            tick_engine._get_locations = old_gl
            try:
                _mp_cc._has_post = old_hp
            except NameError:
                pass
    finally:
        justice_api._player_id = orig_pid
        conn.close()
        db.close()
    print(f"\n{PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
