"""
matters_probe.py - the docket (Matters epic P1: db/matters.py, matters_api.py).

Runs offline on a COPY of the world (no server, no model):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe matters_probe

THE LAW UNDER TEST
------------------
  A  THE COLUMN     GameState.matters_state exists and is '' (a str), never NULL; the
                    birth CREATE writes it; deferral state round-trips through it
  B  THE AGENDA     a legacy finance_state['proposal'] migrates to the FRONT of the
                    agenda and the key is deleted (one store); table / a duplicate is
                    refused with a reason / untable / reorder / pop_settled; the safety
                    bound refuses loudly
  C  THE FACADE     /api/finance/proposal tables (kind) or clears the front (kind '');
                    its reply and the Economy book's title keep `proposal` = agenda[0]
  D  ADAPTERS       each adapter returns well-formed matters on this world (or prints
                    '[matters] <adapter> skipped'); qualified keys keep two loans
                    apart; the claim line widened to every claim cause
  E  THE ACTS       a double table is refused; decree routes through the SAME door
                    /api/finance/decide uses; an instrument is answered through
                    diplomacy.answer; a prisoner's fate is decreed through dungeon.act;
                    a matter settled elsewhere is refused 'already settled'; a charge
                    against the lord shows every verb disabled with its reason
  F  DEFERRAL       defer / undefer round-trip through matters_state; the default day is
                    a council day; a past day is refused; the deferred matter is
                    RETURNED with deferred_until (never hidden)
  G  THE PULSE      summary() hands back the SAME object until bump_epoch(); a failing
                    summary rides the pulse as null; the pulse carries `matters`
"""
import contextlib
import datetime
import io
import json
import os
import re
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
    """Run fn, capturing stdout; (result, [printed lines])."""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        res = fn(*a, **kw)
    return res, buf.getvalue().splitlines()


REQUIRED = ("id", "kind", "source", "line", "about", "title_id", "raised_day",
            "due_day", "cost_of_ignoring", "stakes", "verbs", "motion", "tabled")


def well_formed(m):
    if not all(k in m for k in REQUIRED):
        return False
    if not (isinstance(m["id"], str) and m["id"] and isinstance(m["line"], str)
            and m["line"]):
        return False
    if any(k.startswith("_") for k in m):
        return False
    for v in m["verbs"]:
        if not all(k in v for k in ("id", "label", "enabled", "why_not")):
            return False
        if not v["enabled"] and not v["why_not"]:
            return False
    return True


def main_():
    import main as m
    conn = m.conn
    import finance_api
    import matters_api
    from db import council_session as cs
    from db import diplomacy as dp
    from db import dungeon as dg
    from db import finance_engine as fe
    from db import finance_matters as fmat
    from db import finance_sweep as fsw
    from db import justice_engine as je
    from db import matters

    pid = matters.player_id(conn)
    title = matters.lord_title(conn, pid)
    if not pid or not title:
        print("SKIP: the lord holds no title")
        return
    TID = title["id"]
    if finance_api._conn is None:
        finance_api.configure(conn)
    today = matters._today(conn)

    def clean_finance(**over):
        st = fe._load_state(conn)
        for k in ("audit_last", "loan_sched", "loan_missed", "loans", "geld", "arrears",
                  "unrest", "matters", "officer_goals", "proposal", "agenda",
                  "decisions", "overruled", "facts", "tax_next"):
            st.pop(k, None)
        st.update(over)
        fe._save_state(conn, st)

    def quiet_county():
        for cid, blob in cs.fiscal_blobs(conn, TID).items():
            blob["banditry"] = 0
            blob.pop("works", None)
            conn.execute("MATCH (l:LocationNode {id: $c}) SET l.blob = $b",
                         {"c": cid, "b": json.dumps(blob)})

    def skipped(lines):
        return [ln for ln in lines if "[matters]" in ln and "skipped" in ln]

    # ===================================================================== A
    print("\n--- A: the column ---")
    col = rows(conn, "MATCH (g:GameState) RETURN g.matters_state")
    check("A GameState.matters_state is readable on the world", bool(col))
    check("A ...and is a str ('' when empty), never NULL",
          bool(col) and isinstance(col[0][0], str), repr(col[:1]))
    ms = matters.load_matters_state(conn)
    check("A the state defaults to no deferrals, no petitions",
          {k: v for k, v in ms.items()
           if k not in ("told_seeded", "daily_word_day", "daily_word_mail_min",
                        "reeve_choices")}      # the towns' choosing store (db/reeve_choosing.py): empty by default
          == {"deferred": {}, "petitions": [], "gloss_dismissed_day": 0, "notes": []}, str(ms))
    check("A ...and carries the towns' choosing store, empty (whitelisted: a save keeps it)",
          ms.get("reeve_choices") == {} and "reeve_choices" in matters.STATE_DEFAULT)
    here = os.path.dirname(os.path.abspath(__file__))
    pop_src = open(os.path.join(here, "population_engine.py"), encoding="utf-8").read()
    sch_src = open(os.path.join(here, "schema.py"), encoding="utf-8").read()
    # (since 10-30 the birth writes `told_seeded` into it, so a new world is
    # never "seeded" by the daily word's migration: a parameter, not '')
    check("A the birth CREATE writes matters_state (never left NULL; "
          "born with told_seeded)",
          "weather_state: '', matters_state: $ms" in pop_src
          and '"ms": json.dumps({"told_seeded": 1})' in pop_src)
    check("A the column is in POST_BIRTH_MIGRATIONS with DEFAULT ''",
          "ALTER TABLE GameState ADD matters_state STRING DEFAULT ''" in sch_src)
    matters.save_matters_state(conn, {"deferred": {"x": today + 5}, "petitions": [],
                                      "gloss_dismissed_day": 0})
    raw = rows(conn, "MATCH (g:GameState) RETURN g.matters_state")[0][0]
    check("A a deferral round-trips through the column",
          json.loads(raw)["deferred"] == {"x": today + 5}
          and matters.load_matters_state(conn)["deferred"] == {"x": today + 5})
    matters.save_matters_state(conn, {})
    check("A an emptied state is written '' (never NULL)",
          rows(conn, "MATCH (g:GameState) RETURN g.matters_state")[0][0] == "")

    # ===================================================================== B
    print("\n--- B: the agenda ---")
    clean_finance()
    st = fe._load_state(conn)
    st["proposal"] = {TID: {"kind": "set_tax", "args": {"rate": "light"}}}
    fe._save_state(conn, st)
    ag = matters.agenda(conn, TID)
    st = fe._load_state(conn)
    check("B a legacy proposal migrates to the agenda's front",
          len(ag) == 1 and ag[0]["kind"] == "set_tax" and ag[0]["args"] == {"rate": "light"}
          and ag[0]["matter_id"].startswith("motion:set_tax:"), str(ag))
    check("B ...and the legacy key is deleted (one store, never two)",
          "proposal" not in st and TID in (st.get("agenda") or {}))
    first_id = ag[0]["matter_id"]
    check("B the derived id is motion:<kind>:<8-hex crc32 of the args>",
          re.fullmatch(r"motion:set_tax:[0-9a-f]{8}", first_id) is not None, first_id)
    # a second legacy proposal lands in FRONT of what is already there
    st = fe._load_state(conn)
    st["proposal"] = {TID: {"kind": "set_policy", "args": {"table": "lean"}}}
    fe._save_state(conn, st)
    ag = matters.agenda(conn, TID)
    check("B a later legacy proposal takes the FRONT; the earlier one waits behind it",
          [a["kind"] for a in ag] == ["set_policy", "set_tax"], str(ag))
    r = matters.table(conn, TID, "", "set_tax", {"rate": "light"})
    check("B a duplicate (same motion) is REFUSED with a reason",
          not r["ok"] and "already" in r["reason"], str(r))
    r = matters.table(conn, TID, "fiscal:x:unrest:y", "set_tax", {"rate": "light"})
    check("B ...even under a different matter id", not r["ok"], str(r))
    r = matters.table(conn, TID, "motion:probe", "patrol_road",
                      {"county_id": "c1", "patrol": 1})
    check("B a new matter tables at the END", r["ok"]
          and [a["matter_id"] for a in matters.agenda(conn, TID)][-1] == "motion:probe")
    r = matters.table(conn, TID, "motion:bad", "no_such_kind", {})
    check("B an unknown motion kind is refused", not r["ok"], str(r))
    ids = [a["matter_id"] for a in matters.agenda(conn, TID)]
    matters.reorder(conn, TID, [ids[2], ids[0]])
    check("B reorder puts the named first, the rest keep order",
          [a["matter_id"] for a in matters.agenda(conn, TID)] == [ids[2], ids[0], ids[1]])
    r = matters.untable(conn, TID, "motion:probe")
    check("B untable removes it", r["ok"] and "motion:probe" not in
          [a["matter_id"] for a in matters.agenda(conn, TID)])
    r = matters.untable(conn, TID, "motion:probe")
    check("B untable of a matter not there says so", not r["ok"] and r["reason"], str(r))
    check("B pop_settled drops a matter by id",
          matters.pop_settled(conn, TID, ids[1]) is True
          and ids[1] not in [a["matter_id"] for a in matters.agenda(conn, TID)])
    check("B pop_settled drops the SAME motion queued under another id",
          matters.pop_settled(conn, TID, "other-id",
                              {"kind": "set_policy", "args": {"table": "lean"}}) is True)
    matters.table(conn, TID, "motion:fill", "set_tax", {"rate": "light"})
    old_bound = matters.AGENDA_BOUND
    matters.AGENDA_BOUND = 1
    (r, out) = quiet(matters.table, conn, TID, "motion:over", "set_tax", {"rate": "harsh"})
    matters.AGENDA_BOUND = old_bound
    check("B the safety bound refuses loudly (and prints the warning)",
          not r["ok"] and any("WARNING" in ln for ln in out), f"{r} {out}")
    clean_finance()

    # ===================================================================== C
    print("\n--- C: the facade ---")
    r = finance_api.post_proposal(finance_api.ProposalBody(
        title_id=TID, kind="set_tax", args={"rate": "light"}))
    check("C /api/finance/proposal with a kind tables it; proposal = agenda[0]",
          r["ok"] and r["proposal"] and r["proposal"]["kind"] == "set_tax"
          and r["proposal"]["args"] == {"rate": "light"}, str(r))
    r2 = finance_api.post_proposal(finance_api.ProposalBody(
        title_id=TID, kind="set_tax", args={"rate": "light"}))
    check("C ...a second identical one is refused with a reason (ok false)",
          not r2["ok"] and r2.get("reason"), str(r2))
    r3 = finance_api.post_proposal(finance_api.ProposalBody(
        title_id=TID, kind="set_policy", args={"table": "lean"}))
    check("C ...a different one joins behind it; proposal is still the FRONT",
          r3["ok"] and r3["proposal"]["kind"] == "set_tax" and len(r3["agenda"]) == 2, str(r3))
    eco = finance_api.get_economy()
    trow = next((t for t in eco.get("titles") or [] if t["id"] == TID), None)
    check("C the Economy book's title keeps `proposal` = agenda[0] (+ the agenda)",
          trow is not None and (trow.get("proposal") or {}).get("kind") == "set_tax"
          and len(trow.get("agenda") or []) == 2, str(trow and trow.get("proposal")))
    r4 = finance_api.post_proposal(finance_api.ProposalBody(title_id=TID, kind="", args={}))
    check("C kind '' removes the FRONT item only",
          r4["ok"] and r4["proposal"] and r4["proposal"]["kind"] == "set_policy", str(r4))
    check("C an unknown kind is refused as before",
          finance_api.post_proposal(finance_api.ProposalBody(
              title_id=TID, kind="nonsense", args={})).get("reason") == "no_such_motion")
    check("C the facade left no legacy proposal key behind",
          "proposal" not in fe._load_state(conn))
    clean_finance()

    # ===================================================================== D
    print("\n--- D: the adapters ---")
    clean_finance()
    quiet_county()
    CAP = list(cs.fiscal_blobs(conn, TID))
    # two loans due the same month: the qualified keys keep them apart
    st = fe._load_state(conn)
    st["loan_sched"] = {"probe_loan_a": {"amount": 4800, "day_due": today + 5},
                        "probe_loan_b": {"amount": 2400, "day_due": today + 9}}
    st["loans"] = {"probe_loan_a": {"creditor_name": "the abbot", "kind": "abbey"},
                   "probe_loan_b": {"creditor_name": "a burgess", "kind": "burgess"}}
    st["unrest"] = {TID: 60}
    fe._save_state(conn, st)
    found = fmat.all_acute_matters(conn, fe._load_state(conn), title,
                                   cs.fiscal_blobs(conn, TID), today,
                                   include_claims=False)
    keys = [k for k, _l, _m in found]
    check("D all_acute_matters returns EVERY active matter, qualified, in priority order",
          "loan_due:probe_loan_a" in keys and "loan_due:probe_loan_b" in keys
          and any(k.startswith("unrest:") for k in keys)
          and keys.index("loan_due:probe_loan_a") < [i for i, k in enumerate(keys)
                                                      if k.startswith("unrest:")][0], str(keys))
    first = fmat.acute_matter(conn, fe._load_state(conn), title, cs.fiscal_blobs(conn, TID),
                              today)
    check("D acute_matter keeps its shape: the FIRST, with the BARE key",
          first and first["key"] == "loan_due" and first["qualified_key"].startswith("loan_due:")
          and set(("key", "line", "motion")) <= set(first), str(first))
    check("D ...and a bare-keyed mark_heard still reads a qualified one",
          fmat.mark_heard({"matters": {TID: {"kind": "riot"}}}, TID, "riot:c1") is None)
    (dk, out) = quiet(matters.docket, conn, pid)
    check("D the docket builds with no adapter skipped", not skipped(out), "\n".join(skipped(out)))
    check("D every matter is well-formed (shape, verbs with reasons, no leaked keys)",
          bool(dk) and all(well_formed(x) for x in dk),
          str([x["id"] for x in dk if not well_formed(x)]))
    check("D ids are unique", len({x["id"] for x in dk}) == len(dk))
    fisc = [x for x in dk if x["source"] == "finance"]
    check("D finance: both loans stand as their own matters, ids qualified",
          {f"fiscal:{TID}:loan_due:probe_loan_a", f"fiscal:{TID}:loan_due:probe_loan_b"}
          <= {x["id"] for x in fisc}, str([x["id"] for x in fisc]))
    la = next((x for x in fisc if x["id"].endswith("loan_due:probe_loan_a")), None)
    check("D finance: a loan carries its quarter day as due_day, and a motion",
          la and la["due_day"] == today + 5 and la["motion"]
          and la["motion"]["kind"] == "repay_loan", str(la))
    check("D finance: the fixed cost sentence is one plain sentence",
          la and la["cost_of_ignoring"].endswith("."))
    order = [(x["due_day"] == 0, x["due_day"]) for x in dk]
    check("D the docket is ordered: due day ascending, undated last", order == sorted(order))
    # Since 2026-10-19 a pressed case's card also names its accused and accuser
    # (_stakes_for only); nothing else is staked here yet.
    _new_whys = ("the accused", "brought the charge")
    # And since the council's opening hooks (1b2e5c1f, 11-20) an opening drama's
    # card names who stands where on it (matters._opening_stakes) by design.
    check("D stakes are [] until P2 (one reader function), bar a case's accused/accuser "
          "and an opening drama's parties",
          all(all(s["why"] in _new_whys for s in x["stakes"]) for x in dk
              if not str(x["id"]).startswith("opening:"))
          and (str(dk[0]["id"]).startswith("opening:")
               or all(s["why"] in _new_whys for s in matters._stakes_for(conn, dk[0]))),
          str(sorted({(x["id"].split(":")[0], s["why"]) for x in dk for s in x["stakes"]
                      if s["why"] not in _new_whys
                      and not str(x["id"]).startswith("opening:")})[:8]))
    claims, _o = quiet(fmat._claims_found, conn)
    check("D the claim reader returns a list of well-keyed matters (or none)",
          isinstance(claims, list) and all(k.startswith("claim_found:cb_") for k, _l, _m in claims),
          str(claims))
    check("D _claim_found keeps its single-slot shape",
          fmat._claim_found(conn) in (None,) or fmat._claim_found(conn)[0].startswith("claim_found"))
    check("D raise_toll is gone from the proposal lines",
          fmat.proposal_line({"kind": "raise_toll", "args": {}}, {}) == "the lord's proposal")

    # statecraft: a real pending instrument (a probe kind registered for the test)
    dp.register_kind("matters_probe_kind",
                     answers=lambda inst: [{"id": "yes", "label": "Yes"},
                                           {"id": "no", "label": "No"}],
                     on_answer=lambda c, inst, choice, day: [],
                     narrate=lambda c, inst: "A probe instrument awaits your word")
    dst = dp.load_state(conn)
    other = rows(conn, "MATCH (c:Character) WHERE c.id <> $p AND "
                       "coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id",
                 {"p": pid})
    souls = [r[0] for r in other]
    sender = souls[0]
    dst["instruments"]["probe_inst_1"] = {
        "kind": "matters_probe_kind", "state": "arrived", "from_cid": sender,
        "to_cid": pid, "arrived_day": today - 1, "sent_day": today - 2, "payload": {}}
    dst["pending"].append("probe_inst_1")
    dp.save_state(conn, dst)
    (dk, out) = quiet(matters.docket, conn, pid)
    inst = next((x for x in dk if x["id"] == "inst:probe_inst_1"), None)
    check("D statecraft: a pending instrument is a matter, id inst:<iid>, about the sender",
          inst and inst["source"] == "statecraft" and inst["about"] == [sender]
          and inst["raised_day"] == today - 1, str(inst))
    av = next((v for v in inst["verbs"] if v["id"] == "answer"), None) if inst else None
    tv = next((v for v in inst["verbs"] if v["id"] == "table"), None) if inst else None
    check("D statecraft: Answer carries the instrument's own choices",
          av and av["enabled"] and [c["id"] for c in av["choices"]] == ["yes", "no"], str(av))
    check("D statecraft: Put to council takes the answer (P3): it needs a choice and "
          "carries the instrument's own choices",
          tv and tv.get("needs") == ["choice"]
          and [c["id"] for c in tv.get("choices") or []] == ["yes", "no"], str(tv))
    check("D statecraft: no adapter skipped", not skipped(out), "\n".join(skipped(out)))

    # justice: a grievance, the blood-price both ways, a hall case, a charge against him
    import justice_api
    places, counties = justice_api._player_counties(pid)
    jnames = []
    if places and counties and len(souls) >= 4:
        now_min = today * 1440 + 600
        fort = places[0]
        cnty = counties[0]
        g_id = je.mint_case(conn, "probe_griev", "theft", souls[1], victim_id=souls[2],
                            fort_id=fort, county_id=cnty, minted_minute=now_min - 3 * 1440,
                            detail={}, state="grievance")
        h_id = je.mint_case(conn, "probe_hall", "theft", souls[2], victim_id=souls[3],
                            fort_id=fort, county_id=cnty, minted_minute=now_min - 1440,
                            detail={}, court="hall", state="accused")
        w_to = je.mint_murder_case(conn, "probe_wergild_to", souls[1], souls[2], fort,
                                   now_min, kin=pid)
        w_by = je.mint_murder_case(conn, "probe_wergild_by", pid, souls[3], fort,
                                   now_min, kin=souls[0])
        a_id = je.mint_case(conn, "probe_against", "theft", pid, victim_id=souls[2],
                            fort_id=fort, county_id=cnty, minted_minute=now_min - 1440,
                            detail={}, state="grievance")
        # bf1104-b: the next sitting's HEARD cases leave the docket (report 20261104-000809);
        # a READ case is still his matter - so none is heard here
        from db import justice_model as _jm
        _heard_n, _jm.MOOT_HEARD_PER_SITTING = _jm.MOOT_HEARD_PER_SITTING, 0
        try:
            (dk, out) = quiet(matters.docket, conn, pid)
        finally:
            _jm.MOOT_HEARD_PER_SITTING = _heard_n
        byid = {x["id"]: x for x in dk}
        check("D justice: no adapter skipped", not skipped(out), "\n".join(skipped(out)))
        g = byid.get(f"case:{g_id}")
        from db import justice_model as jm
        check("D justice: a grievance (not the lord's) is a matter that lapses on day + the lapse span",
              g and g["kind"] == "grievance"
              and g["due_day"] == (now_min - 3 * 1440) // 1440 + jm.GRIEVANCE_LAPSE_DAYS
              and g["cost_of_ignoring"].startswith("It lapses unheard on"), str(g))
        h = byid.get(f"case:{h_id}")
        check("D justice: a hall case of his own court awaiting his hearing is a matter",
              h and h["kind"] == "hall_case", str(h and h["kind"]))
        wt, wb = byid.get(f"case:{w_to}"), byid.get(f"case:{w_by}")
        wd = lambda c: (json.loads(rows(conn, "MATCH (k:CaseNode {id: $i}) RETURN k.detail",
                                        {"i": c})[0][0]) or {}).get("due_day")
        check("D justice: the blood-price owed TO him carries the case's due_day",
              wt and wt["kind"] == "wergild" and wt["due_day"] == wd(w_to), str(wt))
        check("D justice: the blood-price he OWES carries its due_day too",
              wb and wb["kind"] == "wergild" and wb["due_day"] == wd(w_by)
              and "you owe" in wb["line"], str(wb))
        ag_ = byid.get(f"case:{a_id}")
        check("D justice: a case against the lord shows every verb disabled with the charge reason",
              ag_ and ag_["kind"] == "charge_against_you"
              and all(not v["enabled"] and "charge against you" in v["why_not"]
                      for v in ag_["verbs"]), str(ag_ and ag_["verbs"]))
        r = matters.act(conn, pid, f"case:{a_id}", "table", {})
        check("D justice: tabling the charge against himself is refused with that reason",
              not r["ok"] and "charge against you" in r["reason"], str(r))
        r = matters.act(conn, pid, f"case:{a_id}", "defer", {})
        check("D justice: ...and so is putting it off", not r["ok"], str(r))
    else:
        print("SKIP D justice: no seat ground or too few souls to cast")

    # dungeon: a prisoner without a fate
    prisoner = None
    tops = dg.player_tops(conn)[1]
    free_souls = [c for c in souls[4:] if not dg.edge_of(conn, c)]
    if tops and free_souls:
        top = sorted(tops)[0]
        for c in free_souls[:6]:
            if rows(conn, "MATCH (x:Character {id: $c}) WHERE coalesce(x.is_noble, false) "
                          "= false AND NOT 'Player' IN x.roles RETURN x.id", {"c": c}):
                dg.ensure_schema(conn)
                if dg.capture(conn, c, top, today, "war"):
                    prisoner = c
                    break
    (dk, out) = quiet(matters.docket, conn, pid)
    check("D dungeon: no adapter skipped", not skipped(out), "\n".join(skipped(out)))
    pm = next((x for x in dk if x["id"] == f"prisoner:{prisoner}"), None) if prisoner else None
    if prisoner:
        check("D dungeon: a prisoner without a fate is a matter, id prisoner:<cid>",
              pm and pm["source"] == "dungeon" and pm["about"] == [prisoner]
              and pm["motion"]["kind"] == "prisoner_fate", str(pm))
        dv = next((v for v in pm["verbs"] if v["id"] == "decree"), None) if pm else None
        tbv = next((v for v in pm["verbs"] if v["id"] == "table"), None) if pm else None
        check("D dungeon: decree and table need a fate, offering the fates with reasons",
              dv and tbv and dv["needs"] == ["fate"] and tbv["needs"] == ["fate"]
              and any(c["id"] == "release" and c["enabled"] for c in dv["choices"])
              and not any(c["id"] in ("cell", "house_arrest") for c in dv["choices"]),
              str(dv))
    else:
        print("SKIP D dungeon prisoner: no one could be captured on this world")

    # military: lawful causes needing a hearing
    mil = [x for x in dk if x["source"] == "military"]
    check("D military: every matter is a cause with a press motion, id cause:<cb>:<def_top>",
          all(x["id"].startswith("cause:") and x["motion"]["kind"] in
              ("press_claim", "press_independence")
              and x["id"] == f"cause:{x['motion']['args']['cb']}:{x['motion']['args']['def_top']}"
              for x in mil), str([x["id"] for x in mil]))
    print(f"  (military matters on this world: {len(mil)})")

    # the agenda adapter and the tabled mark
    unrest_id = f"fiscal:{TID}:unrest:{CAP[0]}" if CAP else ""
    r = matters.act(conn, pid, unrest_id, "table", {}) if unrest_id else {"ok": False}
    check("D agenda: tabling a docket matter puts its motion on the agenda",
          r["ok"] and any(a["matter_id"] == unrest_id for a in matters.agenda(conn, TID)), str(r))
    r = finance_api.post_proposal(finance_api.ProposalBody(
        title_id=TID, kind="set_drill", args={"level": "none"}))
    dk = matters.docket(conn, pid)
    byid = {x["id"]: x for x in dk}
    check("D agenda: the tabled docket matter is marked tabled, once (no duplicate card)",
          byid.get(unrest_id, {}).get("tabled") is True
          and sum(1 for x in dk if x["id"] == unrest_id) == 1)
    orphan = next((x for x in dk if x["source"] == "agenda"), None)
    check("D agenda: a book-queued motion no adapter produced is a tabled matter",
          orphan and orphan["tabled"] and orphan["motion"]["kind"] == "set_drill"
          and orphan["id"].startswith("motion:"), str(orphan))
    check("D agenda: a tabled matter offers Take off the agenda, Put to council is disabled",
          [v["id"] for v in byid[unrest_id]["verbs"] if v["id"] in ("untable", "table")]
          == ["table", "untable"]
          and not next(v for v in byid[unrest_id]["verbs"] if v["id"] == "table")["enabled"])

    # ===================================================================== E
    print("\n--- E: the acts ---")
    r = matters.act(conn, pid, unrest_id, "table", {})
    check("E tabling twice is refused with a line", not r["ok"] and r["reason"], str(r))
    r = matters.act(conn, pid, "fiscal:nowhere:gone", "decree", {})
    check("E a matter no source produces is 'already settled'",
          not r["ok"] and r["reason"] == "That matter is already settled.", str(r))
    r = matters.act(conn, pid, unrest_id, "nonsense", {})
    check("E an unknown verb is refused", not r["ok"] and r["reason"], str(r))
    r = matters.act(conn, pid, byid[unrest_id]["id"], "answer", {"choice": "x"})
    check("E 'answer' on a money matter is refused (it takes none)", not r["ok"], str(r))
    # decree: the SAME door /api/finance/decide uses (apply_decision, by decree)
    r = matters.act(conn, pid, unrest_id, "decree", {})
    st = fe._load_state(conn)
    check("E decree of a fiscal motion applies it through apply_decision",
          r["ok"] and (st.get("tax_next") or {}).get(TID) == "light", str(r))
    log = (st.get("decisions") or [])[-1:] or [{}]
    check("E ...logged as by decree, like /api/finance/decide", log[0].get("by") == "decree"
          and log[0].get("kind") == "set_tax", str(log))
    check("E ...and the tabled copy left the agenda (settled by his word)",
          unrest_id not in [a["matter_id"] for a in matters.agenda(conn, TID)])
    # the book's own decide path also drops a tabled twin
    matters.table(conn, TID, "", "set_tax", {"rate": "customary"})
    finance_api.post_decide(finance_api.DecisionBody(
        title_id=TID, kind="set_tax", args={"rate": "customary"}))
    check("E /api/finance/decide on a tabled motion settles the agenda's twin",
          not any(a["kind"] == "set_tax" for a in matters.agenda(conn, TID)))
    # an instrument
    r = matters.act(conn, pid, "inst:probe_inst_1", "answer", {})
    check("E an instrument answered with no choice is refused", not r["ok"] and r["reason"], str(r))
    r = matters.act(conn, pid, "inst:probe_inst_1", "decree", {"choice": "maybe"})
    check("E an answer that is not one of its choices is refused with a reason",
          not r["ok"] and r["reason"], str(r))
    r = matters.act(conn, pid, "inst:probe_inst_1", "answer", {"choice": "yes"})
    check("E an instrument is answered through diplomacy.answer", r["ok"], str(r))
    check("E ...and is marked answered in the source's own store",
          dp.load_state(conn)["instruments"]["probe_inst_1"]["state"] == "answered")
    r = matters.act(conn, pid, "inst:probe_inst_1", "answer", {"choice": "yes"})
    check("E ...a second answer finds it already settled",
          not r["ok"] and r["reason"] == "That matter is already settled.", str(r))
    dp.unregister_kind("matters_probe_kind")
    # a prisoner
    if prisoner:
        r = matters.act(conn, pid, f"prisoner:{prisoner}", "decree", {})
        check("E a prisoner's decree with no fate asks for one", not r["ok"]
              and r.get("needs") == ["fate"], str(r))
        r = matters.act(conn, pid, f"prisoner:{prisoner}", "table", {"fate": "release"})
        pa = next((a for t in matters.all_agendas(conn).values() for a in t
                   if a["matter_id"] == f"prisoner:{prisoner}"), None)
        check("E tabling a prisoner writes prisoner_fate through the agenda",
              r["ok"] and pa and pa["kind"] == "prisoner_fate"
              and pa["args"]["fate"] == "release", str(r))
        r = matters.act(conn, pid, f"prisoner:{prisoner}", "table", {"fate": "release"})
        check("E ...tabling him again is refused (already on the agenda)",
              not r["ok"] and "agenda" in r["reason"], str(r))
        # Argon wave 2: the chips (and an older client) send the fate as `choice`
        check("E _prisoner_fate: `fate` first, else `choice`; neither asks",
              matters._prisoner_fate({"ref": {"fates": []}}, {"fate": "release"}) == ("release", None)
              and matters._prisoner_fate({"ref": {"fates": []}}, {"choice": "release"}) == ("release", None)
              and matters._prisoner_fate({"ref": {"fates": []}}, {}) == ("", None))
        _priced = {"ref": {"fates": [{"id": "ransom", "options": [{"arg": "gold_10", "label": "x"}]},
                                     {"id": "release"}]}}
        check("E a priced fate (its choice carries options) is refused from the docket without "
              "its argument - the price is set in the Prisoners window, never guessed",
              matters._prisoner_fate(_priced, {"choice": "ransom"})
              == ("ransom", "Set the price in the Prisoners window.")
              and matters._prisoner_fate(_priced, {"fate": "ransom", "arg": "gold_10"})[1] is None
              and matters._prisoner_fate(_priced, {"choice": "release"})[1] is None)
        pm_now = next((x for x in quiet(matters.docket, conn, pid)[0]
                       if x["id"] == f"prisoner:{prisoner}"), None)
        priced_now = next((c for c in (pm_now or {}).get("ref", {}).get("fates", [])
                           if c.get("options")), None)
        if priced_now:
            for verb_ in ("decree", "table"):
                r = matters.act(conn, pid, f"prisoner:{prisoner}", verb_, {"choice": priced_now["id"]})
                check(f"E {verb_} of the priced fate from the docket is refused with the window's name",
                      not r["ok"] and (r["reason"] == "Set the price in the Prisoners window."
                                       or (verb_ == "table" and "council" in r["reason"].lower())),
                      str(r))
        else:
            print("  (no priced fate is on offer for this prisoner: the act-level refusal is "
                  "pinned by the helper line above)")
        r = matters.act(conn, pid, f"prisoner:{prisoner}", "decree", {"choice": "release"})
        check("E a prisoner's decree goes through dungeon.act (he is freed) - fate sent as `choice`",
              r["ok"] and not dg.held(conn, prisoner), str(r))
        check("E ...and his agenda entry is gone with it",
              not any(a["matter_id"] == f"prisoner:{prisoner}"
                      for t in matters.all_agendas(conn).values() for a in t))
        r = matters.act(conn, pid, f"prisoner:{prisoner}", "decree", {"fate": "release"})
        check("E a matter settled elsewhere is refused 'already settled'",
              not r["ok"] and r["reason"] == "That matter is already settled.", str(r))
    # source-backed agenda item whose source let go leaves with a note
    matters.table(conn, TID, "prisoner:ghost", "prisoner_fate",
                  {"cid": "ghost", "fate": "release", "arg": "", "name": "no one"})
    (view, out) = quiet(matters.view, conn, pid)
    check("E an agenda item its source dropped leaves the agenda, with a note",
          not any(a["matter_id"] == "prisoner:ghost" for a in view["agenda"])
          and any("settled elsewhere" in n for n in view["notes"]), str(view["notes"]))
    # the HTTP wrapper
    res = matters_api.post_matter_act(matters_api.MatterActBody(
        matter_id="fiscal:nowhere:gone", verb="decree"))
    check("E POST /api/matters/act wraps the refusal as ok:false + reason",
          res["ok"] is False and res["reason"] == "That matter is already settled.")
    got = matters_api.get_matters()
    check("E GET /api/matters carries matters, agenda, council, notes",
          got.get("ok") and all(k in got for k in ("matters", "agenda", "council", "notes"))
          and "next_day" in got["council"], str(list(got)))

    # ===================================================================== F
    print("\n--- F: deferral ---")
    clean_finance()
    st = fe._load_state(conn)
    st["arrears"] = {TID: 1}
    fe._save_state(conn, st)
    mid = f"fiscal:{TID}:arrears"
    r = matters.act(conn, pid, mid, "defer", {})
    ms = matters.load_matters_state(conn)
    until = ms["deferred"].get(mid)
    days = (0, 2)
    check("F defer with no day lands on a council day, after today",
          r["ok"] and until and until > today
          and datetime.date.fromordinal(until).weekday() in cs.COUNCIL_DAYS, str(r))
    dk = matters.docket(conn, pid)
    dm = next((x for x in dk if x["id"] == mid), None)
    check("F the deferred matter is RETURNED with deferred_until set (never hidden)",
          dm and dm.get("deferred_until") == until
          and any(v["id"] == "undefer" for v in dm["verbs"]), str(dm and dm.get("deferred_until")))
    r = matters.act(conn, pid, mid, "defer", {"until_day": today})
    check("F a day that is not later than today is refused", not r["ok"], str(r))
    r = matters.act(conn, pid, mid, "undefer", {})
    check("F undefer clears it",
          r["ok"] and mid not in matters.load_matters_state(conn)["deferred"])
    r = matters.act(conn, pid, mid, "undefer", {})
    check("F undefer of a matter not put off says so", not r["ok"] and r["reason"], str(r))
    r = matters.act(conn, pid, mid, "defer", {"until_day": today + 20})
    check("F defer to a named day", r["ok"]
          and matters.load_matters_state(conn)["deferred"][mid] == today + 20)
    matters.save_matters_state(conn, {})

    # ===================================================================== G
    print("\n--- G: the pulse summary ---")
    clean_finance()
    quiet_county()
    st = fe._load_state(conn)
    st["arrears"] = {TID: 1}
    fe._save_state(conn, st)
    s1, _o = quiet(matters.summary, conn, pid)
    s2, _o = quiet(matters.summary, conn, pid)
    check("G summary has count, due_soon, top_line",
          isinstance(s1, dict) and {"count", "due_soon", "top_line"} <= set(s1)
          and s1["count"] >= 1 and s1["top_line"], str(s1))
    check("G the SAME object comes back until the epoch moves", s1 is s2)
    e0 = matters.epoch()
    matters.bump_epoch()
    s3, _o = quiet(matters.summary, conn, pid)
    check("G bump_epoch invalidates it (a fresh object, same truth)",
          matters.epoch() == e0 + 1 and s3 is not s1 and s3 == s1)
    matters.act(conn, pid, f"fiscal:{TID}:arrears", "defer", {})
    s4, _o = quiet(matters.summary, conn, pid)
    check("G the lord's own act is never answered stale (a deferred matter stops counting)",
          s4["count"] == s1["count"] - 1, f"{s1} -> {s4}")
    matters.save_matters_state(conn, {})
    matters.bump_epoch()
    real = matters.summary
    matters.summary = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
    (bad, out) = quiet(matters.pulse_summary, conn, pid)
    matters.summary = real
    check("G a failing summary prints and rides as null, never breaking the pulse",
          bad is None and any("pulse summary skipped" in ln for ln in out), str(out))
    (pr, out) = quiet(m.idle_pulse, m.IdlePulseRequest())
    check("G /api/idle/pulse carries a `matters` key (a summary or null)",
          "matters" in pr or pr.get("game_over") or not pr.get("idle", True), str(list(pr)))
    src = open(os.path.join(here, "..", "main.py"), encoding="utf-8").read()
    check("G the pulse route attaches matters on its full path",
          '_pulse_out["matters"] = _mt_pulse.pulse_summary(conn)' in src)
    check("G the docket router is included next to the statecraft/dungeon ones",
          "import matters_api; app.include_router(matters_api.router)" in src)

    # ===================================================================== H
    print("\n--- H: no writes on the pulse path, one agenda per lord, same-day lapse ---")
    from db import finance_matters as fmat
    from db import finance_sweep as fsw
    from db import alliances as _all
    clean_finance()
    matters.save_matters_state(conn, {})
    CID = (CAP or [""])[0]
    county_name = fmat._name(cs.fiscal_blobs(conn, TID).get(CID)) if CID else ""
    matters.table(conn, TID, "cause:ghost", "patrol_road", {"county_id": CID})
    matters.bump_epoch()
    before = json.dumps(fe._load_state(conn), sort_keys=True)
    ms_before = json.dumps(matters.load_matters_state(conn), sort_keys=True)
    (sm, out) = quiet(matters.summary, conn, pid)
    after = json.dumps(fe._load_state(conn), sort_keys=True)
    check("H summary() never writes finance_state", before == after)
    check("H summary() never writes matters_state",
          ms_before == json.dumps(matters.load_matters_state(conn), sort_keys=True))
    check("H ...the settled-elsewhere item is still on the agenda after a summary",
          any(a["matter_id"] == "cause:ghost" for a in matters.agenda(conn, TID)))
    (dk, out) = quiet(matters.docket, conn, pid)
    check("H docket() (write=False) leaves the agenda untouched and the item un-listed",
          any(a["matter_id"] == "cause:ghost" for a in matters.agenda(conn, TID))
          and not any(x["id"] == "cause:ghost" for x in dk), str([x["id"] for x in dk]))
    (v1, out) = quiet(matters.view, conn, pid)
    check("H view() pops it and shows the note ONCE, with the county name",
          not any(a["matter_id"] == "cause:ghost" for a in v1["agenda"])
          and len(v1["notes"]) == 1 and "settled elsewhere" in v1["notes"][0]
          and (not county_name or county_name in v1["notes"][0]), str(v1["notes"]))
    (v2, out) = quiet(matters.view, conn, pid)
    check("H ...and not again", v2["notes"] == [], str(v2["notes"]))
    check("H the note store is empty after being shown",
          matters.load_matters_state(conn)["notes"] == [])
    # one agenda per lord
    clean_finance()
    check("H the council title is the probe's TID", matters.council_title_id(conn) == TID)
    matters.table(conn, TID, "motion:own", "set_tax", {"rate": "light"})
    st = fe._load_state(conn)
    st.setdefault("agenda", {})["title:other"] = [
        {"matter_id": "motion:own", "kind": "set_tax", "args": {"rate": "light"}, "tabled_day": 1},
        {"matter_id": "motion:far", "kind": "set_policy", "args": {"table": "lean"}, "tabled_day": 2}]
    fe._save_state(conn, st)
    ag = matters.agenda(conn, TID)
    ids2 = [a["matter_id"] for a in ag]
    check("H a second title's items fold into the council title's (deduped, order kept)",
          ids2 == ["motion:own", "motion:far"], str(ids2))
    check("H ...the other title's key is gone and it survives a reload",
          "title:other" not in (fe._load_state(conn).get("agenda") or {})
          and [a["matter_id"] for a in matters.agenda(conn, TID)] == ids2)
    # migration: no save on a pure read; an empty legacy proposal key is removed
    clean_finance()
    before = json.dumps(fe._load_state(conn), sort_keys=True)
    matters.all_agendas(conn)
    check("H a pure read of an empty agenda writes nothing",
          before == json.dumps(fe._load_state(conn), sort_keys=True))
    st = fe._load_state(conn)
    st["proposal"] = {}
    fe._save_state(conn, st)
    matters.all_agendas(conn)
    check("H an empty legacy proposal key is removed and the removal persisted",
          "proposal" not in fe._load_state(conn))
    # the alliance lapse is told the SAME day
    real_mod, real_daily, real_take = fsw._mod, _all.daily, _all.take_word
    box = {"w": []}
    def fake_take(c):
        got = list(box["w"])
        box["w"] = []
        return got
    fsw._mod = lambda name: None
    _all.daily = lambda c, d: box["w"].append("The pact with Probe lapsed.")
    _all.take_word = fake_take
    tstate = {}
    try:
        fsw.daily(conn, fe, tstate, 1)
    finally:
        fsw._mod, _all.daily, _all.take_word = real_mod, real_daily, real_take
    check("H finance_sweep.daily tells an alliance lapse the same day",
          "The pact with Probe lapsed." in (tstate.get("tidings") or []), str(tstate))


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
