"""
case_moot_hearing_probe.py - cases C5i: the moot hearing (plan §10n). Offline, the model a fake client,
the world's own player and keep; the staging is moot_court_turn_probe's:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe case_moot_hearing_probe

  A. role_directive(sworn_false=True) gives a witness SAW_NOTE_SWORN (the bought witness); False the old note
  B. the lord judges: calling a case runs waver_at_hearing (forced here) - the bought witness cracks, a
     false_witness deed (oath, no "lord" fact) is minted, he is NOT queued, a court-word beat is returned
  C. at a formal court sitting: _known_row admits the called case; a topic answer is learned by the whole
     HALL (and its prompt block carries DYN_TESTIFY_AT_MOOT); a crack under pressing mints the chargeable
     court false_witness (victim the accused, no "lord" fact), learned by the hall, detail.cracked + exposed
  D. his Justice presides: call_the_moot summons when the lord is in the fort; the lord in the hall holds
     sit_overdue off; moot_here.can_attend; convene lets him attend (court_role spectator, the Justice's
     opening narration); the queue starts with the judge; doom / adjourn answer 403; "Go on" past the last
     speaker dooms that ONE case (the Justice gives it with JUDGE_DOOM_DIRECTIVE); /api/moot/leave
     resolves what is left and rises the court

Never run by an agent that built it (the orchestrator runs it through run_probes.py).
"""
import datetime
import json
import os
import sys
import threading
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402
import moot_prompts as mpr  # noqa: E402
import parley_session as ps  # noqa: E402
import cases_api  # noqa: E402
import dialogue_dynamic_ext as ddx  # noqa: E402
from fastapi import HTTPException  # noqa: E402

from db import case_board, deeds, testimony  # noqa: E402
from db import justice_engine as je  # noqa: E402
from db import justice_model as jm  # noqa: E402
from db import moot_probe as mp  # noqa: E402
from db import moot_session as ms  # noqa: E402
from db import probe_harness  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""))


probe_harness.assert_single_identity()
conn = main.conn
pid, county, fort = mp._player_seat(conn)
if not (pid and county and fort):
    print("SKIP: the player holds no county seat in this world")
    sys.exit(0)

# --- A. the bought witness's directive (pure) ------------------------------------------------
kw = dict(hall="the hall", crime_word="theft", accuser="A", accused="B", did_it=True, saw_it=False,
          charge="a purse.")
d_sworn = mpr.role_directive("witness", sworn_false=True, **kw)
d_plain = mpr.role_directive("witness", **kw)
check("A. a suborned witness's directive carries SAW_NOTE_SWORN", mpr.SAW_NOTE_SWORN in d_sworn)
check("A. ...and an ordinary witness keeps SAW_NOTE", mpr.SAW_NOTE[False] in d_plain
      and mpr.SAW_NOTE_SWORN not in d_plain)
check("A. the judge's role directive exists (no doom in it)",
      "You sit in judgement" in mpr.role_directive("judge", **kw))


def set_abs(m):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                 {"d": datetime.date.fromordinal(int(m) // 1440), "t": int(m) % 1440})


class _Msg:
    def __init__(self, content):
        self.content = content
        self.reasoning_content = ""


class _Resp:
    def __init__(self, content):
        self.choices = [types.SimpleNamespace(message=_Msg(content))]
        self.usage = None


class FakeClient:
    def __init__(self):
        self.lock = threading.Lock()
        self.calls = []
        self.n = 0
        self.chat = types.SimpleNamespace(completions=types.SimpleNamespace(create=self._create))

    def _create(self, **kw_):
        msgs = kw_.get("messages") or []
        if kw_.get("max_tokens") != 900:
            raise RuntimeError("no model in a probe")
        with self.lock:
            self.n += 1
            n = self.n
            self.calls.append({"sys": (msgs[0]["content"] if msgs else ""),
                               "user": (msgs[1]["content"] if len(msgs) > 1 else "")})
        body = {"thought": "probe", "action": "", "speech": f"A plain court line number {n}, said in full.",
                "stated_facts": {}, "whisper": False, "leave_room": False}
        return _Resp(json.dumps(body))


chair = ms.chair_of(conn, fort) or {}
chair_id = chair.get("cid") or ""
residents = [r[0] for r in probe_harness.rows(conn, """
    MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-(c:Character)
    WHERE b.type = 'Structure' AND coalesce(c.is_dead, false) = false
      AND coalesce(c.is_placeholder, false) = false AND NOT 'Player' IN c.roles
    RETURN DISTINCT c.id ORDER BY c.id""", {"fid": fort})]
pool = [c for c in residents if c != chair_id]
if len(pool) < 7 or not chair_id:
    print("SKIP: too few enriched residents or no chair to stage a hearing")
    sys.exit(0)
PLAINTIFF, VICTIM, WIT, X1, X2, JUS, SPARE = pool[:7]
mp._disarm_told_rule(conn)

_saved = {"ai": main.ai_client, "ans": main._llama_answers, "reck": main.fire_reckoning,
          "mem": main.close_scene_memories, "wp": je.waver_p, "wl": case_board.was_lie,
          "pc": case_board._p_crack}
fake = FakeClient()
main.ai_client = fake
main._llama_answers = lambda: True
main.fire_reckoning = lambda *a, **k: None
main.close_scene_memories = lambda *a, **k: None
je.waver_p = lambda conn_, cid: 1.0                 # every knowing liar cracks (the keyed die is not under test)
case_board.was_lie = lambda *a, **k: True           # a press finds a lie in what was said
case_board._p_crack = lambda *a, **k: 1.0           # ...and the soul breaks


def stage(day, tag, justice=False):
    """A fresh Friday docket: a theft by X1 (accuser PLAINTIFF, WIT sworn and bought) and one by X2."""
    mp._clear_docket(conn, county)
    t0 = (day - 3) * 1440
    c1 = mp._case(conn, f"{tag}_theft", "theft", X1, county, fort, t0 + 5, victim=VICTIM, accuser=PLAINTIFF,
                  detail={"sworn": [{"cid": WIT, "suborned": True, "how": "paid", "by": pid}]})
    # the lord bought him (go_between's deed): a bought witness who breaks may name his buyer
    deeds.record(conn, "suborned", pid, partner_ids=[WIT], facts=["for:swear"], ref_id=c1, minute=t0 + 7,
                 deed_id=f"deed_suborned_{deeds.h('swear|' + c1 + '|' + pid + '|' + WIT)}")
    # a lesser wrong (trespass, severity 1): the docket hears the graver theft FIRST (severity desc)
    c2 = mp._case(conn, f"{tag}_emb", "trespass", X2, county, fort, t0 + 6, accuser=PLAINTIFF)
    set_abs(day * 1440 + 540)
    ev = ms.seed_day(conn, fort, day)
    sitting = ms.sitting_of(conn, ev)
    hall = sitting["room_id"]
    if not hall:
        return None
    main.character_locations[pid] = hall
    for m in ms.cast_of(conn, sitting):
        main.character_locations[m["cid"]] = hall
    return c1, c2, sitting, hall


def queue_ids():
    return [q[0] for q in (ps.court_state() or {}).get("queue") or []]


def via(c, d):
    r = probe_harness.rows(conn, "MATCH (c:Character {id: $c})-[k:KNOWS_DEED]->(d:Deed {id: $d}) RETURN k.via",
                           {"c": c, "d": d})
    return r[0][0] if r else ""


try:
    base = jm.next_moot_day(mp._today_ord(conn) + 30)
    st = stage(base, "mh1")
    if not st:
        print("SKIP: this keep has no hall to sit in")
        sys.exit(0)
    c1, c2, sitting, HALL = st
    check("staged: the lord judges (no justice appointed)", ms.judge_of(conn, fort) == pid)

    # --- B. the lord judges: the oaths are tested as the case is called ------------------------
    cv = main.moot_convene(main.MootConvene())
    check("B. the moot convenes", cv.get("convened") is True, str(cv)[:200])
    case1 = je.case_of(conn, c1)
    check("B. the bought witness cracked as the case was called (detail.cracked, exposed)",
          WIT in (case1["detail_obj"].get("cracked") or []) and case1["detail_obj"].get("exposed"),
          str(case1["detail_obj"]))
    fw = probe_harness.rows(conn, "MATCH (c:Character {id: $c})-[:INVOLVED_IN {role: 'actor'}]->"
                                  "(d:Deed {kind: 'false_witness'}) WHERE d.ref_id = $k RETURN d.facts, d.victim_id",
                            {"c": WIT, "k": c1})
    check("B. ...a chargeable false_witness (oath, the accused its victim, no lord fact)",
          bool(fw) and "oath" in fw[0][0].split(",") and "lord" not in fw[0][0].split(",")
          and fw[0][1] == X1, str(fw))
    check("B. ...he is NOT queued", WIT not in queue_ids(), str(queue_ids()))
    check("B. ...and the cracked oath is a court-word beat in the call's notes",
          bool(cv.get("case_notes")), str(cv.get("case_notes")))
    # 6b: he names his buyer on a keyed 50% (case + witness): the hall learns the `suborned` deed, or not
    _bd = f"deed_suborned_{deeds.h('swear|' + c1 + '|' + pid + '|' + WIT)}"
    _named = je.h01(f"{c1}|buyer|{WIT}") < je.BUYER_NAMED_P
    check("B. 6b: the bought witness names his buyer exactly when the keyed die says so",
          (via(PLAINTIFF, _bd) == "saw") == _named, f"named={_named} via={via(PLAINTIFF, _bd)!r}")

    # --- C. testimony and pressing before the court -------------------------------------------
    namer = deeds.viewer_namer(conn, pid)
    check("C. _known_row admits the case called at the live court (no spots, no word of it)",
          bool(cases_api._known_row(conn, pid, c1, set(), namer)))
    opts = testimony.menu(conn, PLAINTIFF, je.case_of(conn, c1), "what_saw")
    blk = testimony.block(conn, PLAINTIFF, je.case_of(conn, c1), "what_saw", opts, lord=pid)
    check("C. the topic prompt block carries DYN_TESTIFY_AT_MOOT", ddx.DYN_TESTIFY_AT_MOOT in blk, blk[:300])
    opt = {"id": "saw", "kind": "saw", "refs": {"doer": [X1]}}
    # 7: only a talk-path turn (at_court) about the CALLED case, the speaker in the hall, is court testimony
    _plain = testimony.record(conn, PLAINTIFF, je.case_of(conn, c1), "what_saw", opt, ears=[])
    check("C. 7: record without at_court (blackmail's _tell_all) is no court testimony: the accused did not hear",
          bool(_plain) and via(X1, _plain) == "", via(X1, _plain))
    check("C. 7: the hall is scoped to the called case and the speaker in the hall",
          testimony.court_hall(conn, c1, PLAINTIFF) is not None
          and testimony.court_hall(conn, c2, PLAINTIFF) is None
          and testimony.court_hall(conn, c1, "nobody_here") is None)
    tdeed = testimony.record(conn, PLAINTIFF, je.case_of(conn, c1), "what_saw", opt, ears=[], at_court=True)
    check("C. the testified deed is learned by the hall (the lord and the accused in it), as a sighting",
          bool(tdeed) and via(pid, tdeed) == "saw" and via(X1, tdeed) == "saw", f"{via(pid, tdeed)} {via(X1, tdeed)}")
    # 6: a crack BY SIDE - the accused confesses, a defence liar forswears without branding the accuser
    _c1c = je.case_of(conn, c1)
    _c1c["detail_obj"]["exposed"] = False
    je._save_case_detail(conn, _c1c)
    main.character_locations[SPARE] = HALL
    t_acc = testimony.record(conn, X1, je.case_of(conn, c1), "what_saw",
                             {"id": "deny", "kind": "deny", "refs": {}}, at_court=True)
    r_acc = case_board.press(conn, pid, {X1}, c1, case_board.item_key_t(t_acc), ears=[])
    fw_x1 = probe_harness.rows(conn, "MATCH (c:Character {id: $c})-[:INVOLVED_IN {role: 'actor'}]->"
                                     "(d:Deed {kind: 'false_witness'}) WHERE d.ref_id = $k RETURN d.id",
                               {"c": X1, "k": c1})
    det_a = je.case_of(conn, c1)["detail_obj"]
    check("C. 6a: the accused breaking on a lie CONFESSES: no false_witness, not cracked, no exposure",
          r_acc.get("outcome") == "crack" and not fw_x1 and X1 not in (det_a.get("cracked") or [])
          and not det_a.get("exposed"), f"{r_acc} {fw_x1} {det_a}")
    check("C. 8: ...and the confession is heard as proof (confessed_hearers, an eyewitness)",
          bool(je.confessed_hearers(conn, je.case_of(conn, c1))) and je.eyewitness_count(conn, je.case_of(conn, c1)) >= 1)
    t_def = testimony.record(conn, SPARE, je.case_of(conn, c1), "what_saw",
                             {"id": "cover1", "kind": "cover", "refs": {"story": "I was abed that night"}},
                             at_court=True)
    r_def = case_board.press(conn, pid, {SPARE}, c1, case_board.item_key_t(t_def), ears=[])
    fw_d = probe_harness.rows(conn, "MATCH (c:Character {id: $c})-[:INVOLVED_IN {role: 'actor'}]->"
                                    "(d:Deed {kind: 'false_witness'}) WHERE d.ref_id = $k RETURN d.id, d.victim_id",
                              {"c": SPARE, "k": c1})
    det_d = je.case_of(conn, c1)["detail_obj"]
    check("C. 6b: a DEFENCE liar who breaks forswore with no victim, learned by the hall; not cracked, not exposed",
          r_def.get("outcome") == "crack" and bool(fw_d) and not fw_d[0][1] and via(pid, fw_d[0][0]) == "saw"
          and SPARE not in (det_d.get("cracked") or []) and not det_d.get("exposed"), f"{r_def} {fw_d} {det_d}")
    res = case_board.press(conn, pid, {PLAINTIFF}, c1, case_board.item_key_t(tdeed), ears=[])
    check("C. pressed before the court he breaks", res.get("ok") and res.get("outcome") == "crack", str(res))
    fw2 = probe_harness.rows(conn, "MATCH (c:Character {id: $c})-[:INVOLVED_IN {role: 'actor'}]->"
                                   "(d:Deed {kind: 'false_witness'}) WHERE d.ref_id = $k RETURN d.id, d.facts, d.victim_id",
                             {"c": PLAINTIFF, "k": c1})
    check("C. ...the court false_witness (oath; the accused its victim; NO lord fact)",
          bool(fw2) and "oath" in fw2[0][1].split(",") and "lord" not in fw2[0][1].split(",")
          and fw2[0][2] == X1, str(fw2))
    check("C. ...learned by the hall", bool(fw2) and via(pid, fw2[0][0]) == "saw" and via(X1, fw2[0][0]) == "saw")
    det2 = je.case_of(conn, c1)["detail_obj"]
    check("C. ...he is marked cracked and the case exposed", PLAINTIFF in (det2.get("cracked") or [])
          and det2.get("exposed"), str(det2))
    aj = main.moot_adjourn()
    check("the lord's court adjourns", aj.get("adjourned") is True and not ps.formal_live())

    # --- D. his Justice presides: the lord looks on -------------------------------------------
    r_ = ms.appoint_justice(conn, pid, JUS)
    check("D. a justice is appointed", r_.get("ok") is True, str(r_))
    base2 = jm.next_moot_day(base + 1)
    st = stage(base2, "mh2")
    if not st:
        raise SystemExit("no hall on the second day")
    d1, d2, sitting2, HALL2 = st
    now2 = base2 * 1440 + 540
    check("D. his justice judges", ms.judge_of(conn, fort) == JUS)
    called = ms.call_the_moot(conn, fort, now2, main.character_locations)
    check("D. the Justice's moot is CALLED when the lord is in the fort (the cast summoned)",
          called is not None, str(called))
    here = main._moot_here_payload(fort, HALL2, pid, now2)
    check("D. moot_here says he can attend (and is not the judge)",
          bool(here) and here.get("can_attend") is True and here.get("is_judge") is False, str(here))
    closed = ms.sit_overdue(conn, fort, now2 + 5, main.character_locations)
    check("D. the lord in the hall holds the sitting off", closed == [], str(closed))
    # 3: the lord in the keep but not yet in the hall: nothing is doomed behind his back inside the cutoff
    _other = probe_harness.rows(conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode) "
                                      "WHERE b.id <> $h RETURN b.id ORDER BY b.id", {"f": fort, "h": HALL2})
    if _other:
        main.character_locations[pid] = _other[0][0]
        closed = ms.sit_overdue(conn, fort, now2 + 5, main.character_locations)
        check("D. 3: the lord walking to the hall holds his Justice's called moot off until the cutoff",
              closed == [] and ms.sitting_of(conn, sitting2["id"])["state"] == "scheduled", str(closed))
        main.character_locations[pid] = HALL2
    # 1: under a regency the moot is the regent's: 409, and it cannot be attended
    from db import regency as _rg
    _rg_saved = _rg.under_regency
    _rg.under_regency = lambda conn_, r_: True
    try:
        try:
            main.moot_convene(main.MootConvene())
            code = 200
            detail = ""
        except HTTPException as exc:
            code, detail = exc.status_code, str(exc.detail)
        check("D. 1: under regency convene is 409 'Your regent holds this moot.'",
              code == 409 and "regent" in detail, f"{code} {detail}")
        check("D. 1: ...and he cannot attend it (can_attend False)",
              main._moot_here_payload(fort, HALL2, pid, now2).get("can_attend") is False)
    finally:
        _rg.under_regency = _rg_saved
    cv2 = main.moot_convene(main.MootConvene())
    check("D. he attends: convened, a spectator, the Justice presides",
          cv2.get("convened") is True and ps.formal_judge() == JUS
          and main.moot_state().get("court_role") == "spectator", str(cv2)[:300])
    check("D. the opening narration is the Justice's seat-taking",
          "judge's seat" in (cv2.get("narration") or ""), str(cv2.get("narration")))
    check("D. the queue starts with the judge", (ps.court_state() or {}).get("queue", [[None]])[0][:2] == [JUS, "judge"],
          str(ps.court_state()))
    _qs = main.moot_state().get("queue") or []
    check("D. 15: moot_state carries the queue, the Justice first, each with a name and a role",
          bool(_qs) and _qs[0].get("cid") == JUS and _qs[0].get("role") == "judge" and "name" in _qs[0], str(_qs)[:200])
    for fn, arg in ((main.moot_doom, main.MootDoom(verb="acquit")), (main.moot_adjourn, None)):
        try:
            fn(arg) if arg is not None else fn()
            code = 200
        except HTTPException as exc:
            code = exc.status_code
        check(f"D. {fn.__name__} is 403 for an onlooker", code == 403, str(code))

    # the hearing runs: every queued soul speaks, then "Go on" dooms THIS one case
    first = main.moot_proceed()
    check("D. the Justice keeps the court first (a judge's turn)", first.get("role") == "judge"
          and first.get("spoke") is True, str(first)[:200])
    check("...his directive is the judge's role note, not a doom",
          mpr.COURT_ROLE["judge"].split("{")[0] in fake.calls[-1]["user"])
    done = None
    for _ in range(14):
        pr = main.moot_proceed()
        if pr.get("doomed") is not None or pr.get("busy"):
            done = pr
            break
    check("D. past the last speaker, 'Go on' dooms the one case", bool(done) and done.get("ok") is True
          and je.case_of(conn, d1)["state"] in ("settled", "bound_over", "moot"), str(done)[:300])
    check("D. ...the Justice gave the doom as JUDGE_DOOM_DIRECTIVE (his turn carried it)",
          any(mpr.JUDGE_DOOM_DIRECTIVE.split("{")[0] in c["user"] for c in fake.calls), "no doom directive seen")
    check("D. ...and the next case is called", (done.get("next_case") or {}).get("case_id") == d2,
          str(done.get("next_case")))
    lv = main.moot_leave()
    check("D. leaving rises the court: what is left resolves, the register closes",
          lv.get("adjourned") is True and not ps.formal_live()
          and je.case_of(conn, d2)["state"] in ("settled", "bound_over", "moot"), str(lv))
    _dm = lv.get("dooms") or []
    # the lord LEFT the hall: the page lists what was doomed while he was there (d1), never what
    # his Justice settled after he walked out (d2 reaches him by his steward's word) - review 11-26
    check("D. P1-B: the rising lists the dooms spoken while he was in the hall, and none spoken after he left",
          [x.get("case_id") for x in _dm] == [d1]
          and all({"case_id", "label", "accused_name", "doom", "doom_label"} <= set(x) for x in _dm)
          and all(x.get("doom") and x.get("doom_label") for x in _dm), str(_dm))
    check("D. P1-B: ...and attended_names pairs each attended cid with a name (attended unchanged)",
          [x.get("cid") for x in lv.get("attended_names") or []]
          == [c for c in (lv.get("attended") or []) if c != pid]
          and all(x.get("name") for x in lv.get("attended_names") or []), str(lv)[:300])
    try:
        main.moot_leave()
        code = 200
    except HTTPException as exc:
        code = exc.status_code
    check("D. leaving with no moot sitting is refused (409)", code == 409, str(code))

    # --- E. a retracting accuser is not queued; a confessed accused is not oath-cleared ----------
    base3 = jm.next_moot_day(base2 + 1)
    st = stage(base3, "mh3")
    if st:
        e1, e2, sitting3, HALL3 = st
        _ce = je.case_of(conn, e1)
        _ce["detail_obj"]["cracked"] = [PLAINTIFF]
        je._save_case_detail(conn, _ce)
        _pre = je.retracted(conn, je.case_of(conn, e1))
        cv3 = main.moot_convene(main.MootConvene())
        if _pre:
            check("E. 10: a case whose accuser broke at the call settles by retraction and the next is called",
                  je.case_of(conn, e1)["state"] in ("settled", "moot", "bound_over")
                  and (cv3.get("case") or {}).get("case_id") == e2
                  and any(je.RETRACTED_WORD in n for n in (cv3.get("case_notes") or [])), str(cv3)[:300])
        else:
            print("NOTE: E. 10 skipped - the staged case still has a firsthand witness (not a retraction)")
        check("E. 10: the cracked accuser is never in the queue", PLAINTIFF not in queue_ids() or not _pre,
              str(queue_ids()))
        main.moot_leave()
    mp._clear_docket(conn, county)
    ce_ = mp._case(conn, "mh4_theft", "theft", X1, county, fort, (base3 - 3) * 1440 + 5, victim=VICTIM,
                   accuser=PLAINTIFF)
    case_e = je.case_of(conn, ce_)
    deeds.learn(conn, SPARE, je._deed_id_of(conn, case_e), "confessed", source=X1)
    _jm_saved = jm.oath_clear_p
    jm.oath_clear_p = lambda *a, **k: 1.0           # the oaths would clear him every time...
    try:
        doom_e = je.doom_at_sitting(conn, case_e, JUS, base3, [], "hall")
    finally:
        jm.oath_clear_p = _jm_saved
    check("E. 8: ...but an accused who confessed before the court is never oath-cleared",
          je.confessed_hearers(conn, case_e) == [SPARE] and doom_e.get("kind") not in ("acquitted", ""),
          str(doom_e))
finally:
    main.ai_client = _saved["ai"]
    main._llama_answers = _saved["ans"]
    main.fire_reckoning = _saved["reck"]
    main.close_scene_memories = _saved["mem"]
    je.waver_p = _saved["wp"]
    case_board.was_lie = _saved["wl"]
    case_board._p_crack = _saved["pc"]
    try:
        ms.dismiss_justice(conn, pid)
    except Exception:
        pass
    ps.set_formal(False)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
