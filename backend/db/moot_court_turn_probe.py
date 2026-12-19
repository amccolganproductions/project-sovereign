"""
moot_court_turn_probe.py - the lord's moot HEARING with the model UP, on a fake
model (Crimes & Punishment C5a).

moot_hearing_scenario.py proves the structure over HTTP with the model DOWN
(every court beat is narration). This probe proves the other half - what a
court turn is HANDED when the model answers - by driving the endpoints
in-process against a fake client that records every request:

  * a role directive rides the turn's VOLATILE user message (the cache law),
    never the cached system prompt;
  * a court turn is an ORDINARY parley turn: the council's division rules and
    schema (DLG_STATIC_RULES_FORMAL / the 'vote' key) are NOT in its prompt;
  * the accused is told the TRUTH from the deed (did it / did not), a witness
    whether they SAW it;
  * a doom chip reaches the accused's reply through outcome_directive
    (SECTION 1.5, the decided-outcome turn) with the doom's words;
  * the model's own line is what the box shows - never a canned one - and the
    queue pops chair -> accuser -> accused -> witnesses;
  * a soul who is not in the hall is skipped with ONE narration line, and an
    absent ACCUSED means the matter is heard in absence (no accused turn).

Run through the runner (it hands this probe a pristine world copy):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe moot_court_turn_probe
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

from db import deeds  # noqa: E402
from db import justice_engine as je  # noqa: E402
from db import justice_model as jm  # noqa: E402
from db import moot_probe as mp  # noqa: E402
from db import moot_session as ms  # noqa: E402
from db import probe_harness  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


probe_harness.assert_single_identity()
conn = main.conn
pid, county, fort = mp._player_seat(conn)
if not (pid and county and fort):
    print("SKIP: the player holds no county seat in this world")
    sys.exit(0)


def set_abs(m):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, "
                 "g.current_time = $t",
                 {"d": datetime.date.fromordinal(int(m) // 1440),
                  "t": int(m) % 1440})


# --- the fake model ---------------------------------------------------------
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
        self.chat = types.SimpleNamespace(
            completions=types.SimpleNamespace(create=self._create))

    def _create(self, **kw):
        msgs = kw.get("messages") or []
        if kw.get("max_tokens") != 900:
            raise RuntimeError("no model in a probe")   # sheets, memories
        with self.lock:
            self.n += 1
            n = self.n
            self.calls.append({"sys": (msgs[0]["content"] if msgs else ""),
                               "user": (msgs[1]["content"]
                                        if len(msgs) > 1 else ""),
                               "kw": kw})
        body = {"thought": "probe", "action": "",
                "speech": f"A plain court line number {n}, said in full.",
                "stated_facts": {}, "whisper": False, "leave_room": False}
        return _Resp(json.dumps(body))


# --- stage a Friday docket and the cast in the hall --------------------------
base = jm.next_moot_day(mp._today_ord(conn) + 30)
chair = ms.chair_of(conn, fort) or {}
chair_id = chair.get("cid") or ""
residents = [r[0] for r in probe_harness.rows(conn, """
    MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode)
          <-[:LOCATED_IN]-(c:Character)
    WHERE b.type = 'Structure'
      AND coalesce(c.is_dead, false) = false
      AND coalesce(c.is_placeholder, false) = false
      AND NOT 'Player' IN c.roles
    RETURN DISTINCT c.id ORDER BY c.id""", {"fid": fort})]
pool = [c for c in residents if c != chair_id]
if len(pool) < 6 or not chair_id:
    print("SKIP: too few enriched residents or no chair to stage a hearing")
    sys.exit(0)
PLAINTIFF, VICTIM, WIT, X1, X2, X_AWAY = pool[:6]

mp._disarm_told_rule(conn)   # told_gate_probe owns the told-before-tried rule
mp._clear_docket(conn, county)
t0 = (base - 3) * 1440
c1 = mp._case(conn, "mct_poison", "poison", X1, county, fort, t0 + 5,
              accuser=PLAINTIFF)
c2 = mp._case(conn, "mct_emb", "embezzlement", X_AWAY, county, fort, t0 + 6,
              accuser=PLAINTIFF)
c3 = mp._case(conn, "mct_theft", "theft", X2, county, fort, t0 + 7,
              victim=VICTIM, accuser=PLAINTIFF)
deeds.learn(conn, WIT, je._deed_id_of(conn, je.case_of(conn, c1)), "saw", t0)
# crime-flow FR11 N9: the moot calls only witnesses ON THE CASE (never raw deeds.seen_by): the case's
# inquiry turned this eyewitness up (a witness finding), so the court calls her
_det_w = dict(je.case_of(conn, c1).get("detail_obj") or {})
# FR13 N1: a witness finding is {k: witness, c: [the doer she named], r: the witness}; `by` the lord
# himself = his own find (delivered at once, matters._delivered_found)
_det_w["found"] = list(_det_w.get("found") or []) + [{"k": "witness", "c": [], "r": WIT, "by": pid,
                                                       "d": t0 // 1440}]
je._set_case(conn, c1, detail=json.dumps(_det_w))
set_abs(base * 1440 + 540)
ev = ms.seed_day(conn, fort, base)
sitting = ms.sitting_of(conn, ev)
HALL = sitting["room_id"]
if not HALL:
    print("SKIP: this keep has no hall to sit in")
    sys.exit(0)
elsewhere = probe_harness.rows(
    conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(:LocationNode)"
          "-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' AND r.id <> $h "
          "RETURN r.id ORDER BY r.id", {"f": fort, "h": HALL})
OTHER = elsewhere[0][0]
main.character_locations[pid] = HALL
cast = ms.cast_of(conn, sitting)
for m in cast:
    main.character_locations[m["cid"]] = HALL
# the second case's accused is NOT in the hall, though the case names them
heard_ids = sitting["detail"]["heard"]
check("staged: three heard cases, poison first (most severe)",
      heard_ids[0] == c1 and len(heard_ids) == 3, str(heard_ids))
main.character_locations[X_AWAY] = OTHER
check("staged: the cast holds the plaintiff, accused and the witness",
      {PLAINTIFF, X1, WIT} <= {m["cid"] for m in cast})

# stand-ins: the model, the llama knock, and the close's model jobs
fake = FakeClient()
_saved = {"ai": main.ai_client, "ans": main._llama_answers,
          "reck": main.fire_reckoning, "mem": main.close_scene_memories}
main.ai_client = fake
main._llama_answers = lambda: True
main.fire_reckoning = lambda *a, **k: None
main.close_scene_memories = lambda *a, **k: None

try:
    cv = main.moot_convene(main.MootConvene())
    check("the moot convenes (the cast stands in the hall)",
          cv.get("convened") is True, str(cv)[:300])
    check("the register is a court, judged by the player",
          ps.formal_is_court() and ps.formal_judge() == pid)

    # ---- the chair opens poison: a role directive on the VOLATILE side
    pr = main.moot_proceed()
    check("proceed: the chair speaks first, in the model's own words",
          pr.get("spoke") is True and pr.get("role") == "chair"
          and "A plain court line" in (pr["turn"].get("speech") or ""),
          str(pr)[:300])
    call = fake.calls[-1]
    chair_dir = mpr.COURT_ROLE["chair"].split("{")[0]
    check("the chair's role directive rides the VOLATILE user message",
          chair_dir in call["user"], call["user"][-400:])
    check("...and never the cached system prompt (the cache law)",
          chair_dir not in call["sys"])
    check("a court turn uses the ORDINARY parley rules, not the council's "
          "division dress",
          main.DLG_STATIC_RULES_FORMAL not in call["sys"]
          and main.DLG_STATIC_SCHEMA_FORMAL not in call["sys"]
          and main.DLG_STATIC_RULES in call["sys"])
    check("...and not the council chair's section",
          "YOU CHAIR THIS COUNCIL" not in call["sys"]
          and "YOU CHAIR THIS COUNCIL" not in call["user"])

    pr = main.moot_proceed()
    check("proceed: the accuser", pr.get("role") == "accuser"
          and pr.get("spoke") is True, str(pr)[:200])
    check("...told only what to say as accuser (the accuser directive)",
          mpr.COURT_ROLE["accuser"].split("{")[0] in fake.calls[-1]["user"])

    pr = main.moot_proceed()
    check("proceed: the accused", pr.get("role") == "accused"
          and pr.get("spoke") is True, str(pr)[:200])
    check("...the accused is told the TRUTH from the deed (he did it)",
          mpr.TRUTH_NOTE[True] in fake.calls[-1]["user"]
          and mpr.TRUTH_NOTE[False] not in fake.calls[-1]["user"])

    pr = main.moot_proceed()
    check("proceed: the witness who saw it", pr.get("role") == "witness"
          and pr.get("spoke") is True, str(pr)[:200])
    check("...is told they SAW it", mpr.SAW_NOTE[True].strip(" —")
          in fake.calls[-1]["user"])

    pr = main.moot_proceed()
    check("proceed: the queue is spent - the court awaits the doom",
          pr.get("awaiting_doom") is True and pr.get("spoke") is False,
          str(pr)[:200])

    # ---- the doom chip reaches the accused's reply as an OUTCOME
    n_before = len(fake.calls)
    d1 = main.moot_doom(main.MootDoom(verb="acquit"))
    check("doom: acquit lands and the accused answers in the model's words",
          d1.get("ok") is True and d1.get("spoke") is True
          and "A plain court line" in (d1["turn"].get("speech") or ""),
          str(d1)[:300])
    reply = fake.calls[-1] if len(fake.calls) > n_before else {"user": ""}
    check("...the reply was given the DOOM as a decided outcome "
          "(SECTION 1.5)",
          "SECTION 1.5" in reply["user"]
          and mpr.doom_directive("acquit") in reply["user"],
          reply["user"][-500:])
    check("...the doom is narrated (fixed third person) and the next case "
          "is called (embezzlement)",
          bool(d1.get("narrations"))
          and (d1.get("next_case") or {}).get("crime") == "embezzlement",
          str(d1.get("next_case")))
    check("the deed carries the acquittal (the engine's one choke point)",
          je.case_of(conn, c1)["state"] == "settled")

    # ---- the next case: its accused is NOT in the hall -> heard in absence
    pr = main.moot_proceed()          # chair
    check("the next case opens with the chair", pr.get("role") == "chair",
          str(pr)[:200])
    pr = main.moot_proceed()          # accuser
    check("...the accuser speaks", pr.get("role") == "accuser", str(pr)[:200])
    # A soul still in the castle within the grace is WAITED for: the queue
    # head stays, one waiting line, nobody speaks.
    from db import justice_model as _jm_g
    _head = ((ps.court_state() or {}).get("queue") or [[None]])[0]
    _grace_was = _jm_g.MOOT_WAIT_GRACE_MIN
    _jm_g.MOOT_WAIT_GRACE_MIN = 10 ** 6
    pw = main.moot_proceed()
    check("a called soul still in the castle is WAITED for, not skipped",
          pw.get("waiting") is True
          and ((ps.court_state() or {}).get("queue") or [[None]])[0] == _head,
          str(pw)[:300])
    # past the grace the matter goes on without them
    _jm_g.MOOT_WAIT_GRACE_MIN = -(10 ** 6)
    pr = main.moot_proceed()          # accused: away
    absent_name = main._moot_name(X_AWAY, True)
    check("an ABSENT accused: the matter is heard in absence, no accused turn",
          pr.get("role") is None and pr.get("awaiting_doom") is True
          and any(mpr.HEARD_IN_ABSENCE_NARRATION.split("{")[0] in n
                  or "heard in their absence" in n
                  for n in pr.get("narrations") or []),
          str(pr)[:300])
    n_calls = len(fake.calls)
    d2 = main.moot_doom(main.MootDoom(verb="doom_wite"))
    check("...and the doom reply to an absent accused is narration only "
          "(no model call)",
          d2.get("ok") is True and d2.get("spoke") is False
          and len(fake.calls) == n_calls, str(d2)[:300])

    # ---- a soul the queue names who is not in the hall is skipped, once
    ps.set_court(list((ps.court_state() or {}).get("case_ids") or []),
                 2, [(X_AWAY, "witness"), (X2, "accused")], called=c3)
    pr = main.moot_proceed()
    check("a queued soul who is away is skipped with ONE narration line and "
          "the next soul speaks",
          len(pr.get("narrations") or []) == 1 and pr.get("role") == "accused"
          and pr.get("spoke") is True, str(pr)[:300])

    # ---- the judge may not be anyone but the player; no hearing, no doom
    ps_judge = ps.formal_judge()
    check("the judge is the player", ps_judge == pid)
    _jm_g.MOOT_WAIT_GRACE_MIN = _grace_was
    aj = main.moot_adjourn()
    check("adjourn rises the court: doomed what was left, hall released",
          aj.get("adjourned") is True and not ps.formal_live())
    check("...and the third case (undoomed) was doomed by the chair at the "
          "rise", je.case_of(conn, c3)["state"] in ("settled", "bound_over"))

    # ---- regression: compact keyed template variety in moot read-outs ------
    check("doom_phrase without key preserves canonical wording",
          ms.doom_phrase({"kind": "acquitted"}) == "cleared of it"
          and ms.doom_phrase({"kind": "bot"}) == "bot to the wronged")
    dp_vars = {ms.doom_phrase({"kind": "acquitted"}, key=f"case_{i}") for i in range(20)}
    ro_vars = {ms.format_read_out("Aldred", "theft, cleared", key=f"sit_{i}") for i in range(20)}
    check("keyed doom_phrase and format_read_out vary deterministically without LLM prompt quotes",
          len(dp_vars) >= 2 and len(ro_vars) >= 2
          and ms.doom_phrase({"kind": "acquitted"}, key="case_5") == ms.doom_phrase({"kind": "acquitted"}, key="case_5")
          and ms.format_read_out("Aldred", "theft, cleared", key="sit_5") == ms.format_read_out("Aldred", "theft, cleared", key="sit_5")
          and all("matter(s)" not in t for t in ms._MOOT_HELD_TMPLS),
          f"dp={dp_vars} ro={ro_vars}")
finally:
    main.ai_client = _saved["ai"]
    main._llama_answers = _saved["ans"]
    main.fire_reckoning = _saved["reck"]
    main.close_scene_memories = _saved["mem"]
    ps.set_formal(False)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
