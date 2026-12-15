"""
motion_witness_probe.py - A CARRIED COUNCIL MOTION DOES WHAT IT SAYS (bug inbox
10-30, "Is the deed attached to the motion, or is the motion just a string
which won't actually get actioned?"; user yes, OPEN_ITEMS: "a carried council
matter is the motion (motion_spec), carrying a witnesses list").

  A. matters.enrich_press_spec: the witnesses are the word that reached the
     LORD (KNOWS_DEED source back from him), closest to the deed first; a
     secret eyewitness who told nobody is NOT listed; a teller he cannot name
     is masked ('an unnamed informant') in what he and the chair see; his own
     seated spymaster is not a witness to what he did not see.
  B. The court: a commoner's case names the next OPEN regular sitting of the
     lord's moot (moot_session.next_open_sitting_day - a sitting already risen
     points a week on); a noble accused goes to the shire.
  C. Motion identity survives the derived keys: motion_key, parley_session
     .same_spec / spec_settled, settle_on_agenda pops the tabled item.
  D. Carried (finance_sweep.apply_decision): the case's detail carries the
     witnesses, the moot summons them closest-first (WITNESS_CAP), the result
     names the court and the day; pressed twice, no witness twice.
  E. Proof: a 'was told' witness weighs HEARSAY_WEIGHT on the die (proof_of),
     and does not count as an eyewitness (eyewitness_count).
  F. The chair's prompt: no quoted example motions, the probe-pinned matter
     phrase kept, effect_facts keyword-only.

Run through the runner (it hands this probe a pristine world copy):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe motion_witness_probe
"""
import inspect
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402

import parley_session as ps  # noqa: E402
from db import council_division as cdiv  # noqa: E402
from db import deeds  # noqa: E402
from db import finance_engine as fe  # noqa: E402
from db import finance_sweep as fsw  # noqa: E402
from db import justice_engine as je  # noqa: E402
from db import justice_model as jm  # noqa: E402
from db import matters  # noqa: E402
from db import moot_probe as mp  # noqa: E402
from db import moot_session as ms  # noqa: E402
from db import name_knowledge as nk  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


conn = main.conn
rows = lambda q, p=None: mp._rows(conn, q, p)  # noqa: E731


def forget(pid, cid):
    """The lord cannot put a name to cid (directed deletes: Kuzu refuses an
    undirected one)."""
    for rel in ("HAS_MET", "KNOWS_NAME"):
        conn.execute(f"MATCH (p:Character {{id: $p}})-[r:{rel}]->"
                     f"(c:Character {{id: $c}}) DELETE r", {"p": pid, "c": cid})


def run():
    pid, county, fort = mp._player_seat(conn)
    if not (pid and county and fort):
        print("SKIP: the player holds no county seat in this world")
        return
    mp._clear_docket(conn, county)
    spy = ""
    try:
        from db import officer_missions as om
        spy = om.seat_holder(conn, pid, "spymaster") or ""
    except Exception:
        spy = ""
    people = [r[0] for r in rows(
        "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
        "AND coalesce(c.is_placeholder, false) = false "
        "AND NOT 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 120")]
    titled = {r[0] for r in rows(
        "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) RETURN c.id")}
    commoners = [c for c in people if c != spy and c not in titled
                 and not je._is_noble(conn, c)]
    nobles = [c for c in people if c != spy and je._is_noble(conn, c)]
    if len(commoners) < 8:
        print("SKIP: too few commoners")
        return
    DOER, ROOT, MID, SECRET, VICTIM, DOER2, GRV, DOER3 = commoners[:8]
    today = mp._today_ord(conn)
    t0 = (today - 2) * 1440 + 600
    title_id = matters.council_title_id(conn, pid) or ""

    # ---- A. the witnesses -------------------------------------------------
    print("\nA. who the lord's case rests on")
    did = deeds.record(conn, "theft", DOER, victim_id=VICTIM, fort_id=fort,
                       county_id=county, minute=t0, crime_key="theft",
                       deed_id="mw_deed1")
    deeds.learn(conn, SECRET, did, "saw", t0, feel=False, queue=False)
    deeds.learn(conn, ROOT, did, "told", t0, feel=False, queue=False)
    deeds.learn(conn, MID, did, "told", t0 + 60, feel=False, queue=False,
                source=ROOT)
    # crime-flow FR11c N8: the press lists ONLY souls the lord holds (his own edge's sources), never a
    # walk up NPCs' private told chains - so the root teller stands only because he told the lord too
    # (directly, before MID did); the order, closest to the deed first, is the same
    deeds.learn(conn, pid, did, "told", t0 + 100, feel=False, queue=False,
                source=ROOT)
    deeds.learn(conn, pid, did, "told", t0 + 120, feel=False, queue=False,
                source=MID)
    if spy:
        deeds.learn(conn, spy, did, "told", t0 + 90, feel=False, queue=False,
                    source=ROOT)
        deeds.learn(conn, pid, did, "told", t0 + 130, feel=False, queue=False,
                    source=spy)
    forget(pid, ROOT)
    nk.ensure_knows_name(conn, pid, MID, "probe", t0)
    spec = {"kind": "press_case",
            "args": {"deed_id": did, "doer_id": DOER, "doer_name": "the thief",
                     "matter": "a theft"}}
    enr = matters.enrich_press_spec(conn, pid, spec)
    wits = enr["args"].get("witnesses") or []
    wcids = [w["cid"] for w in wits]
    check("A1 his own tellers, closest to the deed first: the root teller FIRST, then "
          "the one who had it from him", wcids[:2] == [ROOT, MID], str(wits))
    check("A2 every witness is 'was told' here",
          all(w["standing"] == "was told" for w in wits), str(wits))
    check("A3 a secret eyewitness who told nobody is NOT listed",
          SECRET not in wcids, str(wcids))
    check("A4 never the lord, never the doer", pid not in wcids and DOER not in wcids)
    if spy:
        check("A5 the lord's own spymaster is no witness to what he did not see",
              spy not in wcids, str(wcids))
    eff = matters.press_effect(conn, pid, enr)
    names = [w["name"] for w in eff.get("witnesses") or []]
    mid_name = (rows("MATCH (c:Character {id: $c}) RETURN c.name",
                     {"c": MID}) or [[""]])[0][0]
    root_name = (rows("MATCH (c:Character {id: $c}) RETURN c.name",
                      {"c": ROOT}) or [[""]])[0][0]
    secret_name = (rows("MATCH (c:Character {id: $c}) RETURN c.name",
                        {"c": SECRET}) or [[""]])[0][0]
    check("A6 a teller the lord cannot name is masked; one he knows is named",
          names[:2] == [matters.UNNAMED_INFORMANT, mid_name], str(names))
    line = matters.press_effect_line(eff)
    check("A7 the effect line names neither the masked teller nor the secret "
          "eyewitness", bool(line) and (not root_name or root_name not in line)
          and (not secret_name or secret_name not in line), line)
    check("A8 a free question binds nothing",
          matters.press_effect(conn, pid, None) == {"binding": False})
    tf = cdiv.table_facts(conn, enr)
    check("A9 table_facts: the charge first, then what carrying it does",
          tf.startswith("The charge laid: a theft, against the thief.")
          and "summoned to speak" in tf and "moot" in tf, tf)

    # ---- B. the court and the day -----------------------------------------
    print("\nB. which court, and when")
    day = enr["args"].get("sitting_day")
    check("B1 a commoner's case goes to the lord's moot",
          enr["args"].get("court") == "hall", str(enr["args"].get("court")))
    check("B2 ...on its next open regular sitting (a moot day, not before today)",
          bool(day) and day >= today and jm.is_moot_day(day), str(day))
    fut = jm.next_moot_day(today + 1)
    before = fut * 1440 + 60
    after = fut * 1440 + jm.MOOT_HOUR * 60 + jm.MOOT_DURATION_MIN + 1
    check("B3 before a moot day's sitting, that day is named",
          ms.next_open_sitting_day(conn, fort, before) == fut)
    check("B4 after it has risen, the next week's",
          ms.next_open_sitting_day(conn, fort, after) == jm.next_moot_day(fut + 1),
          str(ms.next_open_sitting_day(conn, fort, after)))
    if nobles:
        NOBLE = nobles[0]
        did_n = deeds.record(conn, "theft", NOBLE, victim_id=VICTIM,
                             fort_id=fort, county_id=county, minute=t0,
                             crime_key="theft", deed_id="mw_deed_noble")
        deeds.learn(conn, MID, did_n, "told", t0, feel=False, queue=False)
        deeds.learn(conn, pid, did_n, "told", t0 + 60, feel=False, queue=False,
                    source=MID)
        enr_n = matters.enrich_press_spec(conn, pid, {
            "kind": "press_case", "args": {"deed_id": did_n, "doer_id": NOBLE,
                                           "doer_name": "the noble",
                                           "matter": "a theft"}})
        check("B5 a noble accused goes to the shire, not the moot",
              enr_n["args"].get("court") == "shire", str(enr_n["args"]))

    # ---- C. identity ------------------------------------------------------
    print("\nC. the motion is the same motion with its witnesses")
    check("C1 motion_key ignores the derived keys",
          matters.motion_key("press_case", spec["args"])
          == matters.motion_key("press_case", enr["args"]))
    check("C2 parley_session.same_spec ignores them", ps.same_spec(spec, enr))
    keep = list(ps._formal.get("settled_specs") or [])
    ps._formal["settled_specs"] = [dict(spec)]
    check("C3 spec_settled finds the enriched spec settled",
          ps.spec_settled(enr))
    ps._formal["settled_specs"] = keep
    if title_id:
        r = matters.table(conn, title_id, f"deed:{did}", "press_case",
                          spec["args"], today)
        check("C4 setup: the bare motion tabled", bool(r.get("ok")), str(r))
        matters.mark_on_floor(conn, enr, True)
        on = [x for x in matters.agenda(conn, title_id)
              if x.get("matter_id") == f"deed:{did}"]
        check("C5 mark_on_floor by the enriched spec marks the tabled item",
              bool(on) and on[0].get("on_floor"), str(on))
        check("C6 settle_on_agenda by the enriched spec pops it",
              matters.settle_on_agenda(conn, enr)
              and not any(x.get("matter_id") == f"deed:{did}"
                          for x in matters.agenda(conn, title_id)))

    # ---- D. carried --------------------------------------------------------
    print("\nD. carried, it is done")
    res = fsw.apply_decision(conn, fe, pid, title_id, spec, by="council")
    case_id = res.get("case_id") or ""
    check("D1 carried: a case, before the moot, on the named day",
          bool(res.get("ok")) and bool(case_id) and res.get("court") == "hall"
          and res.get("sitting_day") == day, str(res))
    kase = je.case_of(conn, case_id) if case_id else None
    kw = [w.get("cid") for w in ((kase or {}).get("detail_obj") or {}).get(
        "witnesses") or []]
    check("D2 the case's detail carries the witnesses, closest first",
          kw[:2] == [ROOT, MID], str(kw))
    summoned = ms._witnesses_of(conn, kase) if kase else []
    check("D3 the moot summons them, closest to the deed first (the cap)",
          summoned[:2] == [ROOT, MID] and len(summoned) <= ms.WITNESS_CAP,
          str(summoned))
    check("D4 the sitting it goes before is on the calendar",
          bool(ms.sitting_of(conn, ms.event_id(fort, day))), str(day))
    res2 = fsw.apply_decision(conn, fe, pid, title_id, enr, by="decree")
    kase2 = je.case_of(conn, case_id) if case_id else None
    kw2 = [w.get("cid") for w in ((kase2 or {}).get("detail_obj") or {}).get(
        "witnesses") or []]
    check("D5 pressed twice: the same case, no witness twice",
          res2.get("case_id") in (None, case_id) and len(kw2) == len(set(kw2))
          and kw2[:2] == [ROOT, MID], f"{res2} {kw2}")
    # an existing grievance: its accuser is a witness too (and stays accuser)
    did_g = deeds.record(conn, "theft", DOER2, victim_id=GRV, fort_id=fort,
                         county_id=county, minute=t0, crime_key="theft",
                         deed_id="mw_deed_grv")
    deeds.learn(conn, GRV, did_g, "saw", t0, feel=False, queue=False)
    deeds.learn(conn, pid, did_g, "told", t0 + 60, feel=False, queue=False)
    gcase = je.mint_case(conn, "mw_grv", "theft", DOER2, accuser_id=GRV,
                         victim_id=GRV, fort_id=fort, county_id=county,
                         minted_minute=t0, state="grievance", deed_id=did_g)
    res_g = fsw.apply_decision(conn, fe, pid, title_id, {
        "kind": "press_case", "args": {"deed_id": did_g, "case_id": gcase,
                                       "doer_id": DOER2, "doer_name": "x",
                                       "matter": "a theft"}}, by="decree")
    gk = je.case_of(conn, gcase) or {}
    gw = (gk.get("detail_obj") or {}).get("witnesses") or []
    check("D6 a grievance's accuser who saw it: a witness, standing 'saw', on "
          "the existing case", bool(res_g.get("ok"))
          and any(w.get("cid") == GRV and w.get("standing") == "saw" for w in gw),
          f"{res_g} {gw}")

    # ---- E. proof ----------------------------------------------------------
    print("\nE. what the word weighs")
    did_e = deeds.record(conn, "theft", DOER3, victim_id=VICTIM, fort_id=fort,
                         county_id=county, minute=t0, crime_key="theft",
                         deed_id="mw_deed_e")
    deeds.learn(conn, MID, did_e, "told", t0, feel=False, queue=False)
    deeds.learn(conn, pid, did_e, "told", t0 + 60, feel=False, queue=False,
                source=MID)
    ecase = deeds.press(conn, pid, did_e, witnesses=matters.press_witnesses(
        conn, pid, did_e, DOER3))
    ek = je.case_of(conn, ecase) if ecase else None
    check("E1 a told witness is no eyewitness (the thin-proof doom still bites)",
          bool(ek) and je.eyewitness_count(conn, ek) == 0)
    check("E2 ...but weighs half on the die",
          bool(ek) and je.hearsay_weight(conn, ek) == je.HEARSAY_WEIGHT,
          str(je.hearsay_weight(conn, ek) if ek else None))
    check("E3 oath_clear_p honours a fractional count",
          jm.oath_clear_p(0, 3, 0.5) < jm.oath_clear_p(0, 3, 0))

    # ---- F. the chair's prompt ---------------------------------------------
    print("\nF. the chair's prompt")
    src = inspect.getsource(cdiv.propose_motion)
    body = src.split('system_prompt = (', 1)[-1]
    check("F1 no quoted example motion in the prompt",
          "'What shall we do" not in body and "'That the garrison" not in body)
    check("F2 the pinned matter phrase stands",
          "The matter before the council is: " in src)
    sig = inspect.signature(cdiv.propose_motion)
    check("F3 effect_facts is keyword-only, the positional signature unchanged",
          sig.parameters["effect_facts"].kind == inspect.Parameter.KEYWORD_ONLY
          and list(sig.parameters)[:6] == ["client", "chair_name", "matter_line",
                                           "history_lines", "decided", "slot_id"])
    check("F4 the derived keys are one tuple in both places",
          tuple(ps.DERIVED_ARG_KEYS) == tuple(matters.DERIVED_ARG_KEYS))


run()
print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED:", f)
sys.exit(1 if FAILED else 0)
