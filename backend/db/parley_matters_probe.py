"""
parley_matters_probe.py - matter chips in a parley (Matters epic P5, backend).

Runs offline on a COPY of the world (no server, no model):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe parley_matters_probe

THE LAW UNDER TEST
------------------
  A  ABOUT         the adapters name the soul a matter IS: the steward for the chest's own
                   troubles and his ask, the marshal for his, an instrument's sender (and his
                   resident envoy), the kin / accused of a wergild, the accused / accuser /
                   victim of a grievance
  B  FOR_MEMBERS   finds the steward's matter when he is a member and NOTHING when he is not;
                   a sender finds his instrument; housekeeping verbs dropped, enabled first;
                   at most six; a put-off matter is not offered again; NEVER lawful_causes
  C  THE ROUTE     GET /api/parley/matters: the live parley's members, [] outside a parley
  D  THE TOKEN     a `matter` chip decrees / answers / tables / defers through matters.act
                   (the docket's one door), writes the FIXED done line and out['matter'];
                   every refusal is a verdict the box shows (declined deed): a settled
                   matter, a soul not in the talk, a matter that is not theirs, a second
                   chip on one line, a sitting live
  E  THE NOTES     the carried notes, VERBATIM, for every verb; wired into the chat route
"""
import contextlib
import io
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
os.environ.setdefault("SOVEREIGN_ACCOST_P", "0")
os.environ.setdefault("SOVEREIGN_INTRO_DONE", "1")

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def quiet(fn, *a, **kw):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        res = fn(*a, **kw)
    return res, buf.getvalue().splitlines()


def main_():
    import main as m
    conn = m.conn
    import finance_api
    import parley_session as ps
    from db import council_session as cs
    from db import diplomacy as dp
    from db import finance_engine as fe
    from db import justice_engine as je
    from db import matters
    from db import war_engine as we

    pid = matters.player_id(conn)
    title = matters.lord_title(conn, pid)
    if not pid or not title:
        print("SKIP: the lord holds no title")
        return
    TID = title["id"]
    if finance_api._conn is None:
        finance_api.configure(conn)
    today = matters._today(conn)
    now_min = today * 1440 + 600

    souls = [r[0] for r in rows(
        conn, "MATCH (c:Character) WHERE c.id <> $p AND coalesce(c.is_dead, false) = false "
              "AND coalesce(c.council_of, '') = '' RETURN c.id ORDER BY c.id", {"p": pid})]
    if len(souls) < 8:
        print("SKIP: too few souls to cast")
        return
    STEW, MARS, OTHER, SENDER, ENVOY = souls[0], souls[1], souls[2], souls[3], souls[4]
    # the lord's table is cleared (the world may seat a steward of its own); the
    # steward of THIS probe holds the one seat
    conn.execute("MATCH (c:Character) WHERE c.council_of = $p SET c.council_of = ''",
                 {"p": pid})
    conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $p, c.roles = ['steward']",
                 {"c": STEW, "p": pid})
    player = {"id": pid, "name": "The Lord", "roles": ["Player"]}

    def clean_finance(**over):
        st = fe._load_state(conn)
        for k in ("audit_last", "loan_sched", "loan_missed", "loans", "geld", "arrears",
                  "unrest", "matters", "officer_goals", "proposal", "agenda",
                  "decisions", "overruled", "facts", "tax_next", "steward", "marshal"):
            st.pop(k, None)
        st.update(over)
        fe._save_state(conn, st)
        matters.save_matters_state(conn, {})
        matters.bump_epoch()

    def quiet_county():
        for cid, blob in cs.fiscal_blobs(conn, TID).items():
            blob["banditry"] = 0
            blob.pop("works", None)
            conn.execute("MATCH (l:LocationNode {id: $c}) SET l.blob = $b",
                         {"c": cid, "b": json.dumps(blob)})

    def set_talk(*cids):
        m.active_parley_members.clear()
        for c in cids:
            m.active_parley_members.add(c)

    def chip(tokens, npcs_):
        out = {}
        _a, _c, verdicts = m._deed_chips(
            conn, player, [{"id": c, "name": n} for c, n in npcs_], tokens, "",
            now_min, out=out)
        return out, verdicts

    def decisions():
        return fe._load_state(conn).get("decisions") or []

    # ===================================================================== A
    print("\n--- A: about ---")
    clean_finance(steward={TID: {"cid": STEW}}, marshal={TID: {"cid": MARS}})
    quiet_county()
    st = fe._load_state(conn)
    st["arrears"] = {TID: 1}
    st["loan_sched"] = {"pm_loan_a": {"amount": 4800, "day_due": today + 5}}
    st["loans"] = {"pm_loan_a": {"creditor_name": "the abbot", "kind": "abbey"}}
    st["geld"] = {"pending": {"amount": 9600, "day": today}}
    st["officer_goals"] = {TID: {"marshal": {"kind": "set_drill", "args": {"level": "none"}},
                                 "steward": {"kind": "raise_retinue", "args": {"n": 3}}}}
    fe._save_state(conn, st)
    dk, out = quiet(matters.docket, conn, pid)
    by = {x["id"]: x for x in dk}
    fid = lambda key: f"fiscal:{TID}:{key}"
    check("A the chest's troubles a steward carries are ABOUT the steward "
          "(arrears, loan_due, geld)",
          all(by.get(fid(k), {}).get("about") == [STEW]
              for k in ("arrears", "loan_due:pm_loan_a", "geld")),
          str({k: by.get(fid(k), {}).get("about") for k in
               ("arrears", "loan_due:pm_loan_a", "geld")}))
    check("A the steward's own ask is about the steward; the marshal's about the marshal",
          by.get(fid("steward_ask"), {}).get("about") == [STEW]
          and by.get(fid("marshal_ask"), {}).get("about") == [MARS],
          str({k: by.get(fid(k), {}).get("about") for k in ("steward_ask", "marshal_ask")}))
    # an empty seat is no one
    st = fe._load_state(conn)
    st.pop("steward", None)
    fe._save_state(conn, st)
    conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = '', c.roles = []", {"c": STEW})
    matters.bump_epoch()
    dk, out = quiet(matters.docket, conn, pid)
    check("A with no steward seated the arrears are about no one",
          next(x for x in dk if x["id"] == fid("arrears"))["about"] == [])
    conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $p, c.roles = ['steward']",
                 {"c": STEW, "p": pid})
    matters.bump_epoch()
    dk, out = quiet(matters.docket, conn, pid)
    check("A ...and a steward named only by his seat at the table (no finance snapshot) "
          "is found the elbow's way",
          next(x for x in dk if x["id"] == fid("arrears"))["about"] == [STEW])

    # statecraft: the sender, and his resident envoy at the lord's court
    dp.register_kind("parley_matters_probe_kind",
                     answers=lambda inst: [{"id": "yes", "label": "Yes"},
                                           {"id": "no", "label": "No"}],
                     on_answer=lambda c, inst, choice, day: [],
                     narrate=lambda c, inst: "A probe instrument awaits your word")
    dst = dp.load_state(conn)
    dst["instruments"]["pm_inst_1"] = {
        "kind": "parley_matters_probe_kind", "state": "arrived", "from_cid": SENDER,
        "to_cid": pid, "arrived_day": today - 1, "sent_day": today - 2, "payload": {}}
    dst["pending"].append("pm_inst_1")
    dst.setdefault("envoys", {})["pm_env_1"] = {
        "id": "pm_env_1", "cid": ENVOY, "by": SENDER, "to_cid": pid, "state": "posted",
        "arrive_day": today - 3}
    dp.save_state(conn, dst)
    matters.bump_epoch()
    dk, out = quiet(matters.docket, conn, pid)
    inst = next((x for x in dk if x["id"] == "inst:pm_inst_1"), None)
    check("A an instrument is about its sender AND the sender's resident envoy here",
          inst and inst["about"] == [SENDER, ENVOY], str(inst and inst["about"]))

    # justice
    import justice_api
    places, counties = justice_api._player_counties(pid)
    g_id = w_by = None
    if places and counties:
        g_id = je.mint_case(conn, "pm_griev", "theft", souls[5], accuser_id=souls[6],
                            victim_id=souls[7], fort_id=places[0], county_id=counties[0],
                            minted_minute=now_min - 3 * 1440, detail={}, state="grievance")
        w_by = je.mint_murder_case(conn, "pm_wergild_by", pid, souls[5], places[0],
                                   now_min, kin=souls[6])
        matters.bump_epoch()
        dk, out = quiet(matters.docket, conn, pid)
        by = {x["id"]: x for x in dk}
        g = by.get(f"case:{g_id}")
        check("A a grievance is about the accused, the accuser and the victim",
              g and g["about"] == [souls[5], souls[6], souls[7]], str(g and g["about"]))
        wb = by.get(f"case:{w_by}")
        check("A a wergild the lord owes is about the kin it is owed to",
              wb and wb["about"] and wb["about"][0] == souls[6], str(wb and wb["about"]))
        # CASES C5e-1: /api/parley/matters now lists the lord's case rows for a talk with a soul
        # the case is about; close section A's cases so B/C see only the fiscal matters they seed.
        for _kid in (g_id, w_by):
            if _kid:
                je._set_case(conn, _kid, state="settled")
        matters.bump_epoch()
    else:
        print("SKIP A justice: no seat ground")

    # ===================================================================== B
    print("\n--- B: for_members ---")
    clean_finance(steward={TID: {"cid": STEW}})
    quiet_county()
    st = fe._load_state(conn)
    st["arrears"] = {TID: 1}
    fe._save_state(conn, st)
    matters.bump_epoch()
    got, out = quiet(matters.for_members, conn, pid, [STEW])
    arrears = next((x for x in got if x["id"] == fid("arrears")), None)
    check("B the steward's matter is found when the steward is in the talk",
          arrears is not None and arrears["cid"] == STEW and arrears["name"]
          and arrears["line"], str(got))
    check("B ...in exactly the client's ParleyMatter shape",
          # the chip fields + the matter WINDOW's (bug inbox 10-21 eve, matters._matter_window_row)
          arrears and set(arrears) == {"id", "line", "cid", "name", "verbs", "kind", "ref",   # C5e-1 added the kind and the case ref
                                       "full", "source", "asks", "vote", "is_rec", "ask"}
          and all({"id", "label", "enabled", "why_not"} <= set(v) for v in arrears["verbs"]))
    vids = [v["id"] for v in (arrears or {"verbs": []})["verbs"]]
    check("B ...its verbs: housekeeping dropped, the matter's own kept",
          not ({"untable", "undefer", "reorder"} & set(vids))
          and {"decree", "table", "defer"} <= set(vids), str(vids))
    en = [v["enabled"] for v in arrears["verbs"]]
    check("B ...enabled ones first", en == sorted(en, reverse=True), str(en))
    got, _o = quiet(matters.for_members, conn, pid, [OTHER])
    check("B nothing when he is NOT in the talk (a soul with no matter)", got == [], str(got))
    got, _o = quiet(matters.for_members, conn, pid, [])
    check("B nothing for an empty talk", got == [])
    got, _o = quiet(matters.for_members, conn, pid, [pid])
    check("B the lord is never his own member", got == [])
    got, _o = quiet(matters.for_members, conn, pid, [OTHER, STEW])
    check("B ...the steward still found among others, the cid is HIS",
          any(x["cid"] == STEW for x in got) and all(x["cid"] != OTHER for x in got))
    # the sender finds his instrument (the envoy too)
    got, _o = quiet(matters.for_members, conn, pid, [SENDER])
    ins = next((x for x in got if x["id"] == "inst:pm_inst_1"), None)
    av = next((v for v in (ins or {"verbs": []})["verbs"] if v["id"] == "answer"), None)
    check("B an instrument's sender finds it, with the instrument's own choices",
          ins and ins["cid"] == SENDER and av and av["enabled"]
          and [c["id"] for c in av["choices"]] == ["yes", "no"], str(got))
    got, _o = quiet(matters.for_members, conn, pid, [ENVOY])
    check("B ...and so does his resident envoy",
          any(x["id"] == "inst:pm_inst_1" and x["cid"] == ENVOY for x in got), str(got))
    # never lawful_causes
    calls = {"n": 0}
    real_lc = we.lawful_causes

    def boom(*a, **k):
        calls["n"] += 1
        raise RuntimeError("lawful_causes must not run in a parley")

    we.lawful_causes = boom
    try:
        matters.table(conn, TID, "cause:cb_claim:pm_top", "press_claim",
                      {"cb": "cb_claim", "def_top": "pm_top", "def_name": "Nowhere"})
        matters.bump_epoch()
        got, _o = quiet(matters.for_members, conn, pid, [STEW])
        n_members = calls["n"]
        check("B for_members NEVER calls lawful_causes (even with a cause tabled)",
              n_members == 0 and any(x["id"] == fid("arrears") for x in got),
              f"calls={n_members} {got}")
        res, _o = quiet(matters.resolve_chip, conn, pid, STEW, fid("arrears"), "decree")
        check("B ...nor does reading a chip about to be taken", calls["n"] == 0 and res["ok"],
              f"calls={calls['n']} {res}")
        _dk, out = quiet(matters.docket, conn, pid)
        check("B (the full docket DOES call it - the test has teeth)", calls["n"] >= 1
              and any("military skipped" in ln for ln in out), str(out))
    finally:
        we.lawful_causes = real_lc
    clean_finance(steward={TID: {"cid": STEW}})
    quiet_county()
    # bounded: eight loans due, six offered
    st = fe._load_state(conn)
    st["loan_sched"] = {f"pm_l{i}": {"amount": 1200 + i, "day_due": today + 3 + i}
                        for i in range(8)}
    st["loans"] = {f"pm_l{i}": {"creditor_name": f"creditor {i}", "kind": "burgess"}
                   for i in range(8)}
    fe._save_state(conn, st)
    matters.bump_epoch()
    got, _o = quiet(matters.for_members, conn, pid, [STEW])
    check("B at most six matters are offered", len(got) == matters.PARLEY_MATTERS_MAX == 6,
          str(len(got)))
    # a put-off matter is not offered again, but the chip may still be read
    clean_finance(steward={TID: {"cid": STEW}})
    quiet_county()
    st = fe._load_state(conn)
    st["arrears"] = {TID: 1}
    fe._save_state(conn, st)
    matters.bump_epoch()
    r = matters.act(conn, pid, fid("arrears"), "defer", {})
    got, _o = quiet(matters.for_members, conn, pid, [STEW])
    check("B a matter the lord put off is not offered again until its day",
          r["ok"] and not any(x["id"] == fid("arrears") for x in got), f"{r} {got}")
    res, _o = quiet(matters.resolve_chip, conn, pid, STEW, fid("arrears"), "defer")
    check("B ...but a chip already on screen still reads", res["ok"], str(res))
    matters.save_matters_state(conn, {})

    # ===================================================================== C
    print("\n--- C: the route ---")
    clean_finance(steward={TID: {"cid": STEW}})
    quiet_county()
    st = fe._load_state(conn)
    st["arrears"] = {TID: 1}
    fe._save_state(conn, st)
    matters.bump_epoch()
    set_talk(STEW)
    mode0 = rows(conn, "MATCH (g:GameState) RETURN g.current_mode")[0][0]
    conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
    res, _o = quiet(m.get_parley_matters)
    # crime-flow B1: on Day 1 the steward's opening works proposal (db/opening_works.py) is
    # a live matter of his too, so a parley with him lists it beside the arrears
    from db import opening_works as _ow
    _want = [fid("arrears")] + ([_ow.MATTER_ID] if _ow.live(conn, pid) else [])
    check("C GET /api/parley/matters lists the live parley's matters",
          [x["id"] for x in res["matters"]] == _want
          and all(x["cid"] == STEW for x in res["matters"]), str(res))
    set_talk(OTHER)
    res, _o = quiet(m.get_parley_matters)
    check("C ...a talk with nobody the matters are about: an empty list",
          res == {"matters": []}, str(res))
    set_talk(STEW)
    conn.execute("MATCH (g:GameState) SET g.current_mode = 'solo'")
    res, _o = quiet(m.get_parley_matters)
    check("C ...outside a parley: an empty list", res == {"matters": []}, str(res))
    conn.execute("MATCH (g:GameState) SET g.current_mode = $m", {"m": mode0 or "solo"})

    # ===================================================================== D
    print("\n--- D: the token ---")
    clean_finance(steward={TID: {"cid": STEW}})
    quiet_county()
    st = fe._load_state(conn)
    st["arrears"] = {TID: 1}
    fe._save_state(conn, st)
    matters.bump_epoch()
    set_talk(STEW, SENDER)
    steward_n = [(STEW, "the steward")]
    line_arrears = next(x for x in matters.for_members(conn, pid, [STEW])
                        if x["id"] == fid("arrears"))["line"]
    n0 = len(decisions())
    e0 = matters.epoch()
    (out, vv), plog = quiet(chip, [{"verb": "matter", "matter_id": fid("arrears"),
                                    "matter_verb": "decree", "target_cid": STEW}], steward_n)
    dec = decisions()[n0:]
    check("D a decree chip applies through matters.act (the same door as the docket)",
          dec and dec[-1]["kind"] == "set_policy" and dec[-1]["by"] == "decree", str(dec))
    check("D ...the verdict is DONE with the fixed line",
          len(vv) == 1 and vv[0]["outcome"] == "done" and vv[0]["verb"] == "matter"
          and vv[0]["line"] == "*You decree it.*" and vv[0]["target_cid"] == STEW, str(vv))
    mt = out.get("matter") or {}
    check("D ...out['matter'] carries {matter_id, verb, choice, line, cid}",
          mt.get("matter_id") == fid("arrears") and mt.get("verb") == "decree"
          and mt.get("choice") == "" and mt.get("line") == line_arrears
          and mt.get("cid") == STEW, str(mt))
    check("D ...and the docket epoch moved", matters.epoch() > e0)
    own, others = m._matter_carry_notes(mt)
    check("D ...and the carried notes are the verbatim decree sentences",
          own == f"The lord has settled it by a word of the lord's own: {line_arrears.rstrip('.')}."
          and others == own, f"{own!r} {others!r}")

    # an instrument answered by chip, then settled elsewhere
    set_talk(STEW, SENDER)
    sender_n = [(SENDER, "the sender")]
    (out, vv), _o = quiet(chip, [{"verb": "matter", "matter_id": "inst:pm_inst_1",
                                  "matter_verb": "answer", "matter_choice": "yes",
                                  "target_cid": SENDER}], sender_n)
    check("D an answer chip answers the instrument through diplomacy.answer",
          dp.load_state(conn)["instruments"]["pm_inst_1"]["state"] == "answered"
          and vv and vv[0]["outcome"] == "done"
          and vv[0]["line"] == "*You answer it: Yes.*", str(vv))
    own, others = m._matter_carry_notes(out.get("matter") or {})
    il = (out.get("matter") or {}).get("line", "").rstrip(".")
    check("D ...its notes: his answer to the sender, 'answered {name}' to the rest",
          own == f"The lord has given an answer to {il}: yes."
          and others == f"The lord has answered {(out['matter'] or {}).get('name')} on {il}: yes.",
          f"{own!r} {others!r}")
    (out2, vv2), plog = quiet(chip, [{"verb": "matter", "matter_id": "inst:pm_inst_1",
                                      "matter_verb": "answer", "matter_choice": "yes",
                                      "target_cid": SENDER}], sender_n)
    check("D the SAME chip a second time is refused: 'That matter is already settled.'",
          vv2 and vv2[0]["outcome"] == "impossible"
          and vv2[0]["line"] == "*That matter is already settled.*"
          and "matter" not in out2, str(vv2))
    check("D ...and the refusal is printed (guards print)",
          any("matter chip refused" in ln for ln in plog), str(plog))
    deeds = []
    m._seen_refusal_deeds(vv2, deeds, player)
    check("D ...and SEEN: it becomes a declined deed with the server's reason",
          len(deeds) == 1 and deeds[0].get("style") == "declined"
          and "already settled" in (deeds[0].get("text") or ""), str(deeds))

    # settled in the book a moment AFTER the chips were drawn
    clean_finance(steward={TID: {"cid": STEW}})
    quiet_county()
    st = fe._load_state(conn)
    st["arrears"] = {TID: 1}
    fe._save_state(conn, st)
    dst = dp.load_state(conn)
    dst["instruments"]["pm_inst_2"] = {
        "kind": "parley_matters_probe_kind", "state": "arrived", "from_cid": SENDER,
        "to_cid": pid, "arrived_day": today - 1, "sent_day": today - 2, "payload": {}}
    dst["pending"].append("pm_inst_2")
    dp.save_state(conn, dst)
    matters.bump_epoch()
    drawn = matters.for_members(conn, pid, [SENDER])
    check("D (the chips were drawn: the instrument is offered)",
          any(x["id"] == "inst:pm_inst_2" for x in drawn))
    dp.answer(conn, "pm_inst_2", "no")            # settled in the Letters window
    (out3, vv3), _o = quiet(chip, [{"verb": "matter", "matter_id": "inst:pm_inst_2",
                                    "matter_verb": "answer", "matter_choice": "yes",
                                    "target_cid": SENDER}], sender_n)
    check("D a matter settled in the book a moment ago is refused, not applied twice",
          vv3 and vv3[0]["outcome"] == "impossible"
          and vv3[0]["line"] == "*That matter is already settled.*", str(vv3))

    # the soul left the talk
    n0 = len(decisions())
    set_talk(SENDER)                                # the steward walked out
    (out4, vv4), _o = quiet(chip, [{"verb": "matter", "matter_id": fid("arrears"),
                                    "matter_verb": "decree", "target_cid": STEW}], steward_n)
    check("D a chip at a soul NOT in the talk is refused and does nothing",
          vv4 and vv4[0]["outcome"] == "impossible"
          and vv4[0]["line"] == "*They are no longer in the talk with you.*"
          and len(decisions()) == n0 and "matter" not in out4, str(vv4))
    set_talk(STEW, SENDER)
    (out5, vv5), _o = quiet(chip, [{"verb": "matter", "matter_id": fid("arrears"),
                                    "matter_verb": "decree", "target_cid": SENDER}],
                            [(SENDER, "the sender")])
    check("D a matter that is not ABOUT the soul named is refused (a crafted chip)",
          vv5 and vv5[0]["outcome"] == "impossible"
          and vv5[0]["line"] == "*That matter is not theirs to speak to.*"
          and len(decisions()) == n0, str(vv5))
    (out6, vv6), _o = quiet(chip, [{"verb": "matter", "matter_id": "fiscal:nowhere:gone",
                                    "matter_verb": "decree", "target_cid": STEW}], steward_n)
    check("D a matter that never was is 'already settled'",
          vv6 and vv6[0]["line"] == "*That matter is already settled.*", str(vv6))
    (out7, vv7), _o = quiet(chip, [{"verb": "matter", "matter_id": fid("arrears"),
                                    "matter_verb": "untable", "target_cid": STEW}], steward_n)
    check("D agenda housekeeping is not a thing to do in a talk",
          vv7 and vv7[0]["outcome"] == "impossible", str(vv7))
    # one a line: a second matter chip is seen refused
    n0 = len(decisions())
    (out8, vv8), _o = quiet(chip, [
        {"verb": "matter", "matter_id": fid("arrears"), "matter_verb": "defer",
         "target_cid": STEW},
        {"verb": "matter", "matter_id": fid("arrears"), "matter_verb": "decree",
         "target_cid": STEW}], steward_n)
    check("D a second matter chip on one line is refused (and seen)",
          [v["outcome"] for v in vv8] == ["done", "impossible"]
          and vv8[0]["line"] == "*You set it aside for now.*" and len(decisions()) == n0,
          str(vv8))
    check("D ...the defer was written through the docket's deferral state",
          fid("arrears") in matters.load_matters_state(conn)["deferred"])
    matters.save_matters_state(conn, {})
    matters.bump_epoch()
    # put to the council (needs a seated council: the steward sits)
    (out9, vv9), _o = quiet(chip, [{"verb": "matter", "matter_id": fid("arrears"),
                                    "matter_verb": "table", "target_cid": STEW}], steward_n)
    check("D a table chip puts the matter on the agenda, fixed line",
          vv9 and vv9[0]["outcome"] == "done" and vv9[0]["line"] == "*You put it to the council.*"
          and any(a["matter_id"] == fid("arrears") for a in matters.agenda(conn, TID)), str(vv9))
    (outA, vvA), _o = quiet(chip, [{"verb": "matter", "matter_id": fid("arrears"),
                                    "matter_verb": "table", "target_cid": STEW}], steward_n)
    check("D tabling it twice is refused with the agenda's own reason, seen",
          vvA and vvA[0]["outcome"] == "impossible" and "agenda" in vvA[0]["line"], str(vvA))
    # a sitting is live: the talk's chips stand down
    ps_formal = ps.formal_state
    ps.formal_state = lambda: {"live": True}
    try:
        (outB, vvB), _o = quiet(chip, [{"verb": "matter", "matter_id": fid("arrears"),
                                        "matter_verb": "decree", "target_cid": STEW}],
                                steward_n)
    finally:
        ps.formal_state = ps_formal
    check("D a live sitting refuses the chip (it has its own matter card)",
          vvB and vvB[0]["outcome"] == "impossible", str(vvB))

    # ===================================================================== E
    print("\n--- E: the carried notes ---")
    base = {"line": "the debt to the abbot - the quarter day is near.", "choice": "",
            "choice_label": "", "name": "Brother Ansel"}
    L = "the debt to the abbot - the quarter day is near"
    want = {
        "decree": f"The lord has settled it by a word of the lord's own: {L}.",
        "table": f"The lord has put the matter to the council and will not answer it alone: {L}.",
        "defer": f"The lord has set the matter aside for now: {L}.",
        "delegate": f"The lord has handed the matter to an officer to settle: {L}.",
        "hear": f"The lord means to hear the matter at the next moot: {L}.",
    }
    for verb, text in want.items():
        own, others = m._matter_carry_notes(dict(base, verb=verb))
        check(f"E {verb}: the soul and the rest of the talk hear the same fact, verbatim",
              own == text and others == text, f"{own!r} / {others!r}")
    own, others = m._matter_carry_notes(dict(base, verb="answer", choice="accept",
                                             choice_label="Accept the Terms"))
    check("E answer: his answer to the soul, 'answered {name}' to every other member",
          own == f"The lord has given an answer to {L}: accept the terms."
          and others == f"The lord has answered Brother Ansel on {L}: accept the terms.",
          f"{own!r} / {others!r}")
    check("E a verb that carries nothing carries no note",
          m._matter_carry_notes(dict(base, verb="untable")) == ("", ""))
    src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "main.py"),
               encoding="utf-8").read()
    check("E the chat route carries them through carry_note, own to the soul, rest to "
          "every other member, and the soul it concerns answers next",
          "_own, _others = _matter_carry_notes(_mtr)" in src
          and "_pt_mt.carry_note(_sess_mt, _mtr[\"cid\"], _own)" in src
          and "_pt_mt.carry_note(_sess_mt, _mem, _others)" in src
          and "direct_engage_id = _mtr[\"cid\"]" in src)
    # (the lord's `tell` chip, 2026-10-19, joined the same exclusion list)
    # the exclusion tuple grows (tell 10-19, end_marriage 30910a3b) and wraps: match its shape
    import re as _re
    check("E the matter token never reaches the generic token executor",
          bool(_re.search(r'not in \(\s*"attempt",\s*"command",\s*"accuse",\s*"matter"[^)]*\)', src)))
    # ===================================================================== F
    print("\n--- F: Argon wave 3 - the chip group ---")
    # (a) a matter whose only enabled verb is the put-off is a dead end of a chip
    def _v(vid, enabled, why="", **more):
        return dict({"id": vid, "label": vid, "enabled": enabled, "why_not": why}, **more)

    synth = [
        {"id": "pm_dead_end", "line": "only a put-off", "about": [STEW], "band": "week",
         "kind": "fiscal", "verbs": [_v("decree", False, "no"), _v("table", False, "no"),
                                     _v("defer", True)]},
        {"id": "pm_live", "line": "a real choice", "about": [STEW], "band": "week",
         "kind": "fiscal", "verbs": [_v("decree", True), _v("defer", True)]},
        {"id": "pm_prisoner", "line": "a man in the cells", "about": [OTHER], "band": "week",
         "kind": "prisoner",
         "verbs": [_v("decree", True, needs=["fate"],
                      choices=[{"id": f, "label": f, "enabled": True, "why_not": ""}
                               for f in ("release", "execute", "sacrifice", "concubine")]),
                   _v("table", True, needs=["fate"],
                      choices=[{"id": f, "label": f, "enabled": True, "why_not": ""}
                               for f in ("release", "execute")]),
                   _v("defer", True)]},
        {"id": "pm_prisoner_doomed", "line": "a man to die", "about": [SENDER], "band": "week",
         "kind": "prisoner",
         "verbs": [_v("decree", True, needs=["fate"],
                      choices=[{"id": f, "label": f, "enabled": True, "why_not": ""}
                               for f in ("execute", "sacrifice")]),
                   _v("defer", True)]},
    ]
    real_md = matters._member_docket
    matters._member_docket = lambda c, p, fresh=False: synth
    try:
        got, _o = quiet(matters.for_members, conn, pid, [STEW, OTHER, SENDER])
        ids = [x["id"] for x in got]
        check("F a matter whose only enabled verb is 'defer' is not offered (a chip onto nothing)",
              "pm_dead_end" not in ids and "pm_live" in ids, str(ids))
        pr = next((x for x in got if x["id"] == "pm_prisoner"), None)
        dv = next((v for v in (pr or {"verbs": []})["verbs"] if v["id"] == "decree"), {})
        tv = next((v for v in (pr or {"verbs": []})["verbs"] if v["id"] == "table"), {})
        check("F a prisoner in the talk: the decree chip carries no execute / sacrifice "
              "(the dungeon refuses a kill while words pass)",
              pr is not None and [c["id"] for c in dv.get("choices") or []] == ["release", "concubine"],
              str(dv))
        check("F ...the table verb keeps its choices (the council sits when words do not)",
              [c["id"] for c in tv.get("choices") or []] == ["release", "execute"], str(tv))
        check("F ...a prisoner whose every decree choice was a kill has his decree DISABLED, "
              "and with only the put-off left is not offered",
              "pm_prisoner_doomed" not in ids, str(ids))
        cv = matters._chip_verbs(synth[3])
        dv2 = next(v for v in cv if v["id"] == "decree")
        check("F ...(_chip_verbs shows it disabled, with a reason)",
              not dv2["enabled"] and dv2["choices"] == [] and dv2["why_not"], str(dv2))
    finally:
        matters._member_docket = real_md

    # (b) the chip's act builds the parley's cheap docket, not the full one
    clean_finance(steward={TID: {"cid": STEW}})
    quiet_county()
    st = fe._load_state(conn)
    st["arrears"] = {TID: 1}
    fe._save_state(conn, st)
    matters.bump_epoch()
    set_talk(STEW)
    builds = []
    real_build = matters.build

    def spy(conn_, pid_=None, write=False, skip=(), light=False):
        builds.append({"write": write, "skip": tuple(skip), "light": light})
        return real_build(conn_, pid_, write=write, skip=skip, light=light)

    matters.build = spy
    try:
        (outF, vvF), _o = quiet(chip, [{"verb": "matter", "matter_id": fid("arrears"),
                                        "matter_verb": "defer", "target_cid": STEW}],
                                [(STEW, "the steward")])
    finally:
        matters.build = real_build
    wr = [b for b in builds if b["write"]]
    check("F the chip's act builds the docket with the parley's skip and light "
          "(no military world context, no stakes)",
          vvF and vvF[0]["outcome"] == "done" and wr
          and all(b["skip"] == matters._PARLEY_SKIP and b["light"] for b in wr),
          f"{vvF} {builds}")
    builds2 = []
    matters.build = lambda conn_, pid_=None, write=False, skip=(), light=False: (
        builds2.append((skip, light)) or real_build(conn_, pid_, write=write, skip=skip, light=light))
    try:
        quiet(matters.act, conn, pid, fid("arrears"), "undefer", {})
    finally:
        matters.build = real_build
    check("F ...while the docket's own act (no skip, no light) still builds the whole docket",
          builds2 and builds2[0] == ((), False), str(builds2))
    m.active_parley_members.clear()
    matters.save_matters_state(conn, {})
    dp.unregister_kind("parley_matters_probe_kind")


try:
    main_()
except Exception:
    import traceback
    traceback.print_exc()
    FAILED.append("probe crashed")

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
