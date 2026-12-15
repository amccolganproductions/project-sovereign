"""
council_fiscal_probe.py - Finances II, D7/D11: the council hears money.

Runs offline on a COPY of the world (no server, no model):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe council_fiscal_probe

THE LAW UNDER TEST
------------------
  A  NO PRESSURE   with nothing pressing the sitting's matter is the county's
                   trouble (never a fiscal node), and a queued proposal rides
                   /api/council/state as has_proposal; /api/council/propose
                   sets the register's motion_spec from the proposal (the
                   motion string is finance_matters.proposal_line, the phase
                   is debate) and clears the queue entry
  B  ACUTE MATTER  unrest >= 50 -> acute_matter says 'unrest'; ensure_matter
                   mints the fiscal EventNode under its deterministic id, twice
                   without duplicating, carrying the motion_spec, and the
                   sitting minted on it carries matter, line and spec; convene
                   puts the spec on the register and chair-side put_motion
                   keeps it apart from the question text
  C  CARRIED       a carried fiscal motion is applied ONCE through the one door
                   (tax_next == light), logged as by 'council', the chair's line
                   takes the "— and it is done" tail, and a second settle does
                   not apply again; carried or decreed marks the matter heard;
                   a motion the table LOST does nothing
  D  PEOPLE        a decree over the count costs the steward 5 (fiscal kinds)
                   or the marshal 5 (raise_retinue); a second marshal overrule
                   inside 90 days costs 10 more and leaves the fixed FACTS line
  E  THE EVEN TABLE (bed-council BE, user 12-02) the chair's hand is counted
                   like any councillor's; a tie with the lord at the board is
                   his casting vote (/api/council/casting_vote): decided, the
                   tally and every hand minuted, no overrule, no penalty; a tie
                   without him is the chair's own cast (abstained: it falls);
                   and a 60-minute fade across the call time calls the table on
                   time, and across the cutoff opens it on time
"""
import datetime
import json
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
from db import council_engine as ce  # noqa: E402
from db import council_session as cs  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import finance_engine as fe  # noqa: E402
from db import finance_matters as fmat  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import probe_harness  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name)


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def set_abs(m):
    main.conn.execute(
        "MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
        {"d": datetime.date.fromordinal(int(m) // 1440), "t": int(m) % 1440})


probe_harness.assert_single_identity()
conn = main.conn
pid_row = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
               "RETURN c.id ORDER BY c.id LIMIT 1")
if not pid_row:
    print("SKIP: no player character")
    sys.exit(0)
pid = pid_row[0][0]
try:
    if main.player_journey(conn):
        conn.execute("MATCH (g:GameState) SET g.journeys = ''")
        main.seat_lord_indoors(conn)
except Exception as _sx:
    print(f"  [setup] road clearance skipped: {_sx}")
if not main.character_locations.get(pid):
    _lrow = rows("MATCH (c:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) "
                 "RETURN l.id", {"p": pid})
    if _lrow:
        main.character_locations[pid] = _lrow[0][0]
fort = ie.fort_of_room(conn, main.character_locations.get(pid))
if not fort:
    print("SKIP: the lord is not in a fort")
    sys.exit(0)
ce.ensure_council(conn, pid)
hall = cs.council_room(conn, fort)
if not hall:
    print("SKIP: this keep has no council hall")
    sys.exit(0)
HALL_ID, HALL_NAME = hall
seated_m, _ex = cs.attendees(conn, fort, pid)
if len(seated_m) < 3:
    print("SKIP: no table to seat")
    sys.exit(0)
SEATED = [m["cid"] for m in seated_m]
CHAIR = (cs.chair_of(conn, seated_m) or {}).get("cid") or SEATED[0]
# the chair votes like every councillor (user 12-02)
VOTERS = [c for c in SEATED if c != pid]
NONCHAIR = [c for c in VOTERS if c != CHAIR]
title = cs.fiscal_title(conn, fort, pid)
if not title:
    print("SKIP: the lord holds no title")
    sys.exit(0)
TID = title["id"]
check("0 the board of this keep hears the lord's title", bool(TID))
CAP = list(cs.fiscal_blobs(conn, TID))
check("0 the title has a capital county to read", len(CAP) == 1)

today = de.date_of_abs(de.now_abs(conn))
council_days = [today + datetime.timedelta(days=i) for i in range(1, 40)
                if cs.is_council_day(today + datetime.timedelta(days=i))]
if len(council_days) < 4:
    print("SKIP: the calendar gave too few council days")
    sys.exit(0)


def sitting_detail(ev_id):
    r = rows("MATCH (e:EventNode {id: $id}) RETURN e.detail", {"id": ev_id})
    return json.loads(r[0][0] or "{}") if r else {}


def clean_state(**over):
    """The finance state with nothing pressing, then `over` laid on."""
    st = fe._load_state(conn)
    for k in ("audit_last", "loan_sched", "loan_missed", "geld", "arrears",
              "unrest", "matters", "officer_goals", "proposal", "agenda", "decisions",
              "overruled", "facts", "marshal", "steward", "tax_next"):
        st.pop(k, None)
    st.update(over)
    fe._save_state(conn, st)
    return st


def quiet_county():
    """The probe's own copy: no banditry, no stalled work in the capital."""
    for cid, blob in cs.fiscal_blobs(conn, TID).items():
        blob["banditry"] = 0
        blob.pop("works", None)
        conn.execute("MATCH (l:LocationNode {id: $c}) SET l.blob = $b",
                     {"c": cid, "b": json.dumps(blob)})
    # ...and no opening drama still live: since the council's opening hooks
    # (1b2e5c1f) a world's first trouble leads every sitting until it is
    # settled, and this probe asks about the FISCAL matter on a quiet seat.
    from db import opening_hook as _oh
    for _ in range(3):
        _h = _oh.live_hook(conn)
        if not _h:
            break
        _oh.mark_resolved(conn, _h.get("kind"), "probe: a quiet county")


def opinion(a, b):
    r = rows("MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) "
             "RETURN r.score", {"a": a, "b": b})
    return int(r[0][0]) if r else 0


def sit(ev_id, matter_line=""):
    ps.set_formal(True, chair_id=CHAIR, ev_id=ev_id, ends_abs=0,
                  seated=SEATED, room_id=HALL_ID)
    ps.set_matter_line(matter_line)
    main.parley_votes.clear()


# ===========================================================================
print("\n--- A: no pressure - the county's trouble, and the proposal chip ---")
# ===========================================================================
quiet_county()
clean_state()
D0 = council_days[0]
m0 = cs.ensure_matter(conn, fort, D0, pid)
check("A with nothing pressing the matter is never a fiscal node",
      m0 is None or not str(m0).startswith("ev_fiscal_"))
ev0 = cs.mint_sitting(conn, fort, pid, D0, matter_ev=m0) or cs.event_id(fort, D0)
check("A ...and the sitting carries no matter_spec",
      sitting_detail(ev0).get("matter_spec") is None)

sit(ev0)
check("A no proposal queued: has_proposal is false",
      main.council_state().get("has_proposal") is False)
try:
    main.council_propose()
    check("A proposing with nothing queued is refused (409)", False)
except Exception as exc:
    check("A proposing with nothing queued is refused (409)",
          getattr(exc, "status_code", None) == 409)
PROPOSAL = {"kind": "set_tax", "args": {"rate": "light"}}
st = fe._load_state(conn)
st.setdefault("proposal", {})[TID] = dict(PROPOSAL)
fe._save_state(conn, st)
check("A a queued proposal rides /api/council/state as has_proposal",
      main.council_state().get("has_proposal") is True)
out = main.council_propose()
check("A /api/council/propose sets the register's motion_spec to the proposal",
      ps.formal_motion_spec() == PROPOSAL)
check("A ...the motion is the fixed proposal line",
      ps.formal_motion() == fmat.proposal_line(PROPOSAL, cs.fiscal_blobs(conn, TID))
      and out.get("motion") == ps.formal_motion())
check("A ...and the phase is debate, the lord the mover",
      ps.formal_phase() == ps.PHASE_DEBATE and ps.formal_mover() == pid)
check("A ...and the queue entry is cleared",
      TID not in (fe._load_state(conn).get("proposal") or {})
      and main.council_state().get("has_proposal") is False)
try:
    main.council_propose()
    check("A a second proposal while one stands is refused (409)", False)
except Exception as exc:
    check("A a second proposal while one stands is refused (409)",
          getattr(exc, "status_code", None) == 409)
ps.put_motion("a free question")
check("A a question put without a spec carries none",
      ps.formal_motion_spec() is None)
ps.set_formal(False)

# ===========================================================================
print("\n--- B: the acute matter ---")
# ===========================================================================
st = clean_state(unrest={TID: 60})
matter = fmat.acute_matter(conn, st, title, cs.fiscal_blobs(conn, TID),
                           council_days[1].toordinal())
check("B unrest 60 -> acute_matter says 'unrest'",
      bool(matter) and matter["key"] == "unrest")
D1 = council_days[1]
f1 = cs.ensure_matter(conn, fort, D1, pid)
check("B ensure_matter mints the fiscal node under its deterministic id",
      f1 == cs.fiscal_matter_id(fort, D1, "unrest")
      and f1 == f"ev_fiscal_{fort}_{D1.year}-{D1.month:02d}_unrest")
f1b = cs.ensure_matter(conn, fort, D1, pid)
check("B ...twice without duplicating",
      f1b == f1 and len(rows("MATCH (e:EventNode {id: $id}) RETURN e.id",
                             {"id": f1})) == 1)
node = rows("MATCH (e:EventNode {id: $id}) RETURN e.type, e.template_key, e.detail",
            {"id": f1})
det = json.loads(node[0][2] or "{}") if node else {}
check("B ...a drama_beat of template 'fiscal_matter'",
      bool(node) and node[0][0] == "drama_beat" and node[0][1] == "fiscal_matter")
check("B ...carrying the line, the motion_spec and the key",
      det.get("line") == matter["line"] and det.get("motion_spec") == matter["motion"]
      and det.get("fiscal_key") == "unrest")
check("B matter_spec reads the node, with the key",
      (cs.matter_spec(conn, f1) or {}).get("kind") == matter["motion"]["kind"]
      and (cs.matter_spec(conn, f1) or {}).get("fiscal_key") == "unrest")
check("B the county's trouble has no spec", cs.matter_spec(conn, m0) is None)

ev1 = cs.mint_sitting(conn, fort, pid, D1, matter_ev=f1) or cs.event_id(fort, D1)
d1 = sitting_detail(ev1)
check("B the sitting's matter is the fiscal node, line and spec",
      d1.get("matter") == f1 and d1.get("matter_line") == matter["line"]
      and (d1.get("matter_spec") or {}).get("kind") == "set_tax")

# convene puts the spec on the register
ABS1 = cs.sitting_abs(D1)
for cid in SEATED:
    main.character_locations[cid] = HALL_ID
main.character_locations[pid] = HALL_ID
set_abs(ABS1 - 20)
try:
    cv = main.council_convene(None)
    check("B convene opened the sitting", cv.get("convened") is True)
except Exception as exc:
    cv = {}
    check(f"B convene opened the sitting ({exc})", False)
check("B ...and the register carries the matter's spec beside its line",
      (ps.formal_matter_spec() or {}).get("kind") == "set_tax"
      and ps.formal_matter_line() == matter["line"])
ps.put_motion("That the render be eased a little.", ps.formal_matter_spec())
check("B the chair's question stays the model's text, the spec rides apart",
      ps.formal_motion() == "That the render be eased a little."
      and (ps.formal_motion_spec() or {}).get("args") == {"rate": "light"})

# ===========================================================================
print("\n--- C: carried or decreed -> applied, once ---")
# ===========================================================================
spec = ps.formal_motion_spec()
st = fe._load_state(conn)
st["audit_last"] = {TID: {"found": True, "total_pence": 240, "heard": False}}
fe._save_state(conn, st)
spec_skim = dict(spec, fiscal_key="skim_found")
tail = main._council_fiscal_settle(pid, spec_skim, ps.formal_applied(), True,
                                   "council")
st = fe._load_state(conn)
check("C a carried motion is applied through the one door (tax_next light)",
      (st.get("tax_next") or {}).get(TID) == "light")
check("C ...the chair's line takes the tail", tail == "— and it is done")
check("C ...the decision is logged by 'council'",
      any(d.get("by") == "council" and d.get("kind") == "set_tax"
          for d in (st.get("decisions") or [])))
check("C ...and the matter is marked heard",
      st["audit_last"][TID].get("heard") is True)
n_dec = len(st.get("decisions") or [])
again = main._council_fiscal_settle(pid, spec_skim, ps.formal_applied(), True,
                                    "council")
check("C a second settle does not apply it again (the applied guard)",
      again == "" and len(fe._load_state(conn).get("decisions") or []) == n_dec
      and ps.formal_applied() is True)

# a lost motion does nothing
clean_state()
ps.put_motion("That the toll be raised.", {"kind": "set_tax",
                                           "args": {"rate": "harsh"}})
lost = main._council_fiscal_settle(pid, ps.formal_motion_spec(),
                                   ps.formal_applied(), False, "council")
st = fe._load_state(conn)
check("C a motion the table lost applies nothing and logs nothing",
      lost == "" and (st.get("tax_next") or {}).get(TID) is None
      and not st.get("decisions"))

# the decree route, end to end: ruled so over an empty count
clean_state()
ps.put_motion("That the render be eased a little.",
              {"kind": "set_tax", "args": {"rate": "light"}})
main.parley_votes.clear()
r = main.council_decree(main.CouncilDecree(carry=True))
st = fe._load_state(conn)
check("C a decree on a money motion applies it (by decree) and says so",
      (st.get("tax_next") or {}).get(TID) == "light"
      and r.get("verdict", "").endswith("— and it is done")
      and any(d.get("by") == "decree" for d in (st.get("decisions") or [])))
check("C ...and nothing was overruled (no count stood)", r.get("overruled") is False)

# a failure is narrated, not hidden
clean_state()
ps.put_motion("That a work be begun.", {"kind": "start_work", "args": {}})
r = main.council_decree(main.CouncilDecree(carry=True))
check("C a motion that cannot be done says why",
      "— but it could not be done:" in r.get("verdict", ""))

# the skim card (review Carbon rev2): a press_case the lord OVERRULED / killed by
# decree (no carry_out) leaves skim_found unheard while the steward still holds
# office - "Dismiss the steward" must stay; with no steward seated it is heard.
_sk_row = rows("MATCH (c:Character) WHERE NOT 'Player' IN c.roles AND c.id <> $p "
               "RETURN c.id, c.roles ORDER BY c.id LIMIT 1", {"p": pid})
if _sk_row:
    _sk_cid, _sk_roles0 = _sk_row[0]
    _sk_spec = {"kind": "press_case", "args": {"deed_id": "dd_probe_skim"}, "fiscal_key": "skim_found"}
    try:
        conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r", {"c": _sk_cid, "r": ["Steward"]})
        clean_state(audit_last={TID: {"found": True, "total_pence": 240, "heard": False,
                                      "steward_id": _sk_cid}})
        cdiv.settle_fiscal_ex(conn, pid, TID, _sk_spec, False, "decree")
        check("C a press on the skim, overruled while the steward sits, leaves it unheard",
              fe._load_state(conn)["audit_last"][TID].get("heard") is False)
        conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r", {"c": _sk_cid, "r": ["Groom"]})
        cdiv.settle_fiscal_ex(conn, pid, TID, _sk_spec, False, "decree")
        check("C ...and with the steward gone from office, the same is heard",
              fe._load_state(conn)["audit_last"][TID].get("heard") is True)
    finally:
        conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r",
                     {"c": _sk_cid, "r": list(_sk_roles0 or [])})
        clean_state()
from db import matters as _mt_probe  # noqa: E402
_cm = _mt_probe._choice_motion({"kind": "fiscal", "ref": {"motions": [
    {"id": "press_case", "kind": "press_case", "args": {"deed_id": "d"}, "fiscal_key": "skim_found"}]}},
    "press_case")
check("C a card's chosen motion keeps its fiscal_key (matters._choice_motion)",
      (_cm or {}).get("fiscal_key") == "skim_found")

# ===========================================================================
print("\n--- D: a decree over the table costs people ---")
# ===========================================================================
MARSHAL = NONCHAIR[0]
STEWARD = NONCHAIR[1] if len(NONCHAIR) > 1 else NONCHAIR[0]
clean_state(marshal={TID: {"cid": MARSHAL}}, steward={TID: {"cid": STEWARD, "stw": 8}})


def table_for():
    main.parley_votes.clear()
    for c in VOTERS:
        main.parley_votes[c] = "for"


before = opinion(MARSHAL, pid)
ps.put_motion("That the sworn men be doubled.",
              {"kind": "raise_retinue", "args": {"n": 2}})
table_for()
r = main.council_decree(main.CouncilDecree(carry=False))
check("D ruled down over a carrying table: overruled", r.get("overruled") is True)
check("D ...the marshal thinks the worse of his lord by 5",
      opinion(MARSHAL, pid) == before - 5)
check("D ...and the overrule is counted against him",
      len(((fe._load_state(conn).get("overruled") or {}).get(TID) or {})
          .get("marshal") or []) == 1)
check("D ...no fact line yet, the retinue untouched",
      "the marshal has twice been overruled at the board"
      not in ((fe._load_state(conn).get("facts") or {}).get(TID) or [])
      and not any(d.get("kind") == "raise_retinue"
                  for d in (fe._load_state(conn).get("decisions") or [])))

before = opinion(MARSHAL, pid)
ps.put_motion("That the roads be patrolled.",
              {"kind": "patrol_road", "args": {"county_id": CAP[0], "patrol": 1}})
table_for()
main.council_decree(main.CouncilDecree(carry=False))
check("D a second marshal overrule inside 90 days costs 5 and 10 more",
      opinion(MARSHAL, pid) == before - 15)
check("D ...and leaves the fixed FACTS line",
      "the marshal has twice been overruled at the board"
      in ((fe._load_state(conn).get("facts") or {}).get(TID) or []))

before_s = opinion(STEWARD, pid)
ps.put_motion("That the render be eased.",
              {"kind": "set_tax", "args": {"rate": "light"}})
table_for()
main.council_decree(main.CouncilDecree(carry=False))
check("D a fiscal kind overruled costs the STEWARD 5",
      opinion(STEWARD, pid) == before_s - 5)

before_s = opinion(STEWARD, pid)
ps.put_motion("That the render be eased.",
              {"kind": "set_tax", "args": {"rate": "light"}})
main.parley_votes.clear()
main.council_decree(main.CouncilDecree(carry=True))
check("D ruling WITH an empty table (no count to contradict) costs nothing",
      opinion(STEWARD, pid) == before_s)

# the lord's overrule of a LOST count applies the money by his word, once
clean_state()
ps.put_motion("That the render be eased.",
              {"kind": "set_tax", "args": {"rate": "light"}})
ps.settle_motion(ps.formal_motion(), "rejected",
                 tally={"for": 1, "against": 3, "abstain": 0})
check("D the register keeps the spec on the last count",
      (ps.formal_last_counted() or {}).get("spec", {}).get("kind") == "set_tax")
r = main.council_decree(main.CouncilDecree(carry=True, overrule=True))
check("D overruling a lost count applies it by decree",
      (fe._load_state(conn).get("tax_next") or {}).get(TID) == "light"
      and r.get("overruled") is True)

# the register survives a reload with its spec
ps.put_motion("That the render be eased.",
              {"kind": "set_tax", "args": {"rate": "light"}})
ps.set_matter_spec({"kind": "pay_geld", "args": {}, "fiscal_key": "geld"})
snap = ps.formal_snapshot()
ps.set_formal(False)
check("D a reload restores motion_spec and matter_spec",
      ps.restore_formal(snap)
      and (ps.formal_motion_spec() or {}).get("kind") == "set_tax"
      and (ps.formal_matter_spec() or {}).get("fiscal_key") == "geld")
ps.set_formal(False)

# ===========================================================================
print("\n--- E: the even table - the chair votes, one casting vote decides ---")
# ===========================================================================


def checkd(name, cond, detail=""):
    check(name, cond)
    if not cond and detail:
        print("     " + str(detail)[:400])


_r = cdiv.count({CHAIR: "for", NONCHAIR[0]: "against"}, [CHAIR, NONCHAIR[0]],
                chair_id=CHAIR)
check("E the chair's hand is counted like any councillor's (1-1, tied)",
      _r["tally"]["for"] == 1 and _r["tied"] and _r["unrecorded"] == 0)
check("E ...and named on his side of the division",
      cdiv.tally_out({CHAIR: "for"}, [CHAIR], CHAIR, {CHAIR: {"name": "Chair"}},
                     "m")["yeas"] == ["Chair"])
_roster_v = [v["id"] for v in cdiv.division_roster(main, conn, SEATED, CHAIR,
                                                   player_id=pid)[2]]
check("E the division's roster polls the chair, never the lord",
      CHAIR in _roster_v and pid not in _roster_v)

# the lord at the board, the table even: his casting vote decides it
clean_state(steward={TID: {"cid": STEWARD, "stw": 8}})
_loc0 = main.character_locations.get(pid)
sit("ev_probe_cast")
main.character_locations[pid] = HALL_ID
ps.put_motion("That the render be eased.", {"kind": "set_tax", "args": {"rate": "light"}})
_half = VOTERS[: (len(VOTERS) // 2) * 2]
main.parley_votes.clear()
for _i, _c in enumerate(_half):
    main.parley_votes[_c] = "for" if _i % 2 == 0 else "against"
if len(VOTERS) % 2:
    main.parley_votes[VOTERS[-1]] = "abstain"
_tie = cdiv.count(main.parley_votes, SEATED, chair_id=CHAIR)
main.council_tie.clear()
check("E (setup) the table counts even", _tie["tied"] and sum(_tie["tally"].values()) > 0)
try:
    main.council_casting_vote(main.CouncilCasting(carry=True))
    check("E no casting vote before a division counted the tie (409)", False)
except Exception as exc:
    check("E no casting vote before a division counted the tie (409)",
          getattr(exc, "status_code", None) == 409)
main.council_tie.update(motion=ps.formal_motion(), tally=dict(_tie["tally"]))
_st = main.council_state()
checkd("E the strip is told the casting vote is open, every seat counted",
       _st.get("casting_open") is True
       and _st.get("unspoken") == len(SEATED) - len(main.parley_votes),
       {k: _st.get(k) for k in ("casting_open", "unspoken", "phase")})
_before_s = opinion(STEWARD, pid)
_hands = dict(main.parley_votes)
_rc = main.council_casting_vote(main.CouncilCasting(carry=True))
_mi = (ps.formal_minutes_items() or [{}])[-1]
checkd("E the lord's casting vote decides it: carried, no overrule",
       _rc.get("carried") is True and _rc.get("overruled") is False
       and _rc.get("casting_vote") is True,
       {k: _rc.get(k) for k in ("carried", "overruled", "casting_vote", "verdict")})
check("E ...the order is carried out by the council's decision, once",
      (fe._load_state(conn).get("tax_next") or {}).get(TID) == "light")
checkd("E ...minuted as his casting vote with every hand kept, the chair's too",
       _mi.get("casting") == "lord" and not _mi.get("by_lord")
       and _mi.get("votes") == _hands and CHAIR in (_mi.get("votes") or {}), _mi)
checkd("E ...the decided line names the casting vote and the tally",
       any("casting vote" in d and f"{_tie['tally']['for']}-{_tie['tally']['against']}" in d
           for d in (ps.formal_state().get("decided") or ())),
       ps.formal_state().get("decided"))
check("E ...and costs no one anything (no overrule penalty)",
      opinion(STEWARD, pid) == _before_s)
check("E ...the tie is spent: no second casting vote",
      main.council_state().get("casting_open") is False)
main.character_locations[pid] = _loc0
ps.set_formal(False)
main.council_tie.clear()

# the lord away: the chair's own cast decides an even table
check("E absent: the chair for -> carried",
      cdiv.chair_casting({CHAIR: "for"}, CHAIR) == ("carried", "for"))
check("E absent: the chair against -> rejected",
      cdiv.chair_casting({CHAIR: "against"}, CHAIR) == ("rejected", "against"))
check("E absent: the chair abstained -> the motion falls",
      cdiv.chair_casting({CHAIR: "abstain"}, CHAIR) == ("rejected", "abstain"))
from db import council_absent as _ca  # noqa: E402
from db import council_recs as _crec  # noqa: E402
_ctx = {"ev_id": "ev_probe_absent_tie", "seated": sorted(VOTERS), "chair": CHAIR,
        "pid": pid, "tid": TID, "live": False}
# an even table with the chair FOR: the chair and every other councillor paired off
_others = [c for c in sorted(VOTERS) if c != CHAIR]
_av = {CHAIR: "for"}
for _i, _c in enumerate(_others):
    _av[_c] = "against" if _i % 2 == 0 else "for"
_f = sum(1 for v in _av.values() if v == "for")
_a = sum(1 for v in _av.values() if v == "against")
if _f != _a:                     # an odd table: one hand abstains to even it
    _odd = next(c for c in reversed(_others) if _av[c] == ("for" if _f > _a else "against"))
    _av[_odd] = "abstain"
_item = {"key": "probe_absent_tie", "kind": "set_tax", "args": {"rate": "light"},
         "votes": dict(_av), "motion": "That the render be eased.",
         "line": "the render"}
_rec = _ca._record(conn, None, _ctx, _item)
checkd("E an even table without the lord: the chair's casting vote (for) carries it",
       _rec.get("verdict") == "carried"
       and (_rec.get("casting") or {}).get("by") == "chair"
       and (_rec.get("casting") or {}).get("cast") == "for", _rec)
_acct = _ca.account([_crec.get(conn, TID, "probe_absent_tie") or _rec])[0]
checkd("E ...and the account says so", "chair's casting vote" in _acct, _acct)

# THE COUNCIL CLOCK LAW: a 60-minute fade across the call, and across the cutoff
import world_clock  # noqa: E402
ps.set_formal(False)
D3 = council_days[3]
EV3 = cs.mint_sitting(conn, fort, pid, D3) or cs.event_id(fort, D3)
_abs3 = int(rows("MATCH (e:EventNode {id: $id}) RETURN e.abs_minute", {"id": EV3})[0][0])
_away = _loc0 if _loc0 and _loc0 != HALL_ID else None
if not _away:      # another room of this keep, not the hall
    _rr = rows("MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(:LocationNode)"
               "-[:CONTAINS]->(r:LocationNode) WHERE r.id <> $h "
               "RETURN r.id ORDER BY r.id LIMIT 1", {"f": fort, "h": HALL_ID})
    _away = _rr[0][0] if _rr else None
if not _away:
    print("SKIP-E: the lord has no room in the keep but the hall")
else:
    main.character_locations[pid] = _away
    _call = _abs3 - cs.CALL_LEAD_MIN
    set_abs(_call - 27)
    world_clock.advance(conn, 60, reason="intimacy", dispatch_idle=False)
    _called = sitting_detail(EV3).get("called")
    checkd("E a 60-minute fade across the call time calls the table ON TIME "
           "(within the stride that crossed it)",
           isinstance(_called, int)
           and _call <= _called <= _call + world_clock.RAPID_STRIDE_MIN,
           f"called={_called} call={_call}")
    # the cutoff: the hour + half an hour (the call came on time)
    set_abs(_abs3 + cs.ABSENT_CUTOFF_MIN - 23)
    world_clock.advance(conn, 60, reason="intimacy", dispatch_idle=False)
    _fs = ps.formal_state()
    _sat = _fs.get("excused_at")
    checkd("E ...and a fade across the half-hour cutoff opens the sitting without "
           "him ON TIME, not at the fade's end",
           ps.formal_is_council() and _fs.get("ev_id") == EV3 and _sat is not None
           and _abs3 + cs.ABSENT_CUTOFF_MIN <= int(_sat)
           <= _abs3 + cs.ABSENT_CUTOFF_MIN + world_clock.RAPID_STRIDE_MIN,
           f"live={ps.formal_is_council()} ev={_fs.get('ev_id')} excused_at={_sat}")
    ps.set_formal(False)
    main.character_locations[pid] = _loc0

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
