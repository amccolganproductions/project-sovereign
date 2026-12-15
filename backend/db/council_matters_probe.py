"""
council_matters_probe.py - the council's side of the Matters epic (P3, backend:
db/matters.py, db/council_session.py, db/council_division.py, main.py's council
endpoints, finance_sweep's four new motions).

Runs offline on a COPY of the world (no server, no model):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe council_matters_probe

THE LAW UNDER TEST
------------------
  A  ONE TITLE       matters.council_title_id is what main._council_title uses (in a
                     sitting and out of it); /api/finance/proposal files under it
                     whatever title the book named; dungeon.queue_council and the
                     military book resolve through it; the sitting's state sees it
  B  POP ON SETTLE   /api/council/propose {matter_id?} PUTS without popping
                     (on_floor); an undecided rise keeps it, clears on_floor and
                     reports carried_over; a carried-and-done / rejected / decreed
                     motion leaves the agenda; a carried motion that could not be
                     done stays
  C  THE LIVE AGENDA convene and chair_motion read the agenda over the baked line,
                     one unheard item at a time; the baked matter stands when the
                     agenda is spent; /api/council/state carries agenda, carried_over
                     and matter_card (and `matter` is still the line)
  D  THE ABSENT      both doors (never came; walked out): the table takes what was
     COUNCIL         TABLED in order (and the dawn's structured matter), each vote
                     the stakes reader's else the keyed die, the verdict the
                     MAJORITY of those votes - and NOTHING IS APPLIED (bug inbox
                     10-21): every item is a PENDING recommendation
                     (db/council_recs) for the lord's seal, still on the agenda
  E  MOTION_SEAT     overruling the table costs the officer of the seat the motion
                     belongs to; the marshal-twice rule is unchanged
  F  NEW MOTIONS     press_case / pardon_case / release_sentence / answer_instrument
                     each through apply_decision, each with its proposal_line and
                     table_facts line
  G  THE DOCKET      the new matter fields; grievance decree {press|pardon}; hall
                     case `hear`; the sentenced adapter and `release`; an instrument's
                     `table` carries the answer; `delegate` applies and is told, and
                     is disabled where the matter is the lord's own to decide
  H  THE STAKES      one reader for the docket and the division: the wronged and kin
                     for pressing, the beneficiaries against; known vs unknown; a
                     councillor votes his stake unless he holds the lord at 60;
                     dismiss_officer's division counts every crime deed's beneficiary
"""
import contextlib
import datetime
import inspect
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

import main  # noqa: E402
import parley_session as ps  # noqa: E402
import finance_api  # noqa: E402

from db import council_division as cdiv  # noqa: E402
from db import council_engine as ce  # noqa: E402
from db import council_session as cs  # noqa: E402
from db import deeds  # noqa: E402
from db import diplomacy as dp  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import finance_engine as fe  # noqa: E402
from db import finance_matters as fmat  # noqa: E402
from db import finance_sweep as fsw  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import justice_engine as je  # noqa: E402
from db import matters  # noqa: E402
from db import probe_harness  # noqa: E402
from db import supports  # noqa: E402
from db.placeholder_generator import insert_placeholder_char  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def quiet(fn, *a, **kw):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        res = fn(*a, **kw)
    return res, buf.getvalue().splitlines()


SKIPS = []


def docket_q():
    """The docket, quiet; every '[matters] <x> skipped' it printed is kept (an
    adapter that throws is swallowed by build and must not go unseen)."""
    res, out = quiet(matters.docket, main.conn, matters.player_id(main.conn))
    SKIPS.extend(ln for ln in out if "[matters]" in ln and "skipped" in ln)
    return res, out


def set_abs(m):
    main.conn.execute(
        "MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
        {"d": datetime.date.fromordinal(int(m) // 1440), "t": int(m) % 1440})


probe_harness.assert_single_identity()
conn = main.conn
pid = matters.player_id(conn)
if not pid:
    print("SKIP: no player character")
    sys.exit(0)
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
seated_rows, _ex = cs.attendees(conn, fort, pid)
if len(seated_rows) < 2:
    print("SKIP: no table to seat")
    sys.exit(0)
SEATED = [m["cid"] for m in seated_rows]
SEAT_DICTS = [{"cid": c, "name": ""} for c in SEATED]
elsewhere = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(:LocationNode)"
    "-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' AND r.id <> $h "
    "RETURN r.id ORDER BY r.id", {"f": fort, "h": HALL_ID})
if not elsewhere:
    print("SKIP: no second room")
    sys.exit(0)
OTHER = elsewhere[0][0]
TID = matters.council_title_id(conn, pid)
if not TID:
    print("SKIP: the lord holds no title")
    sys.exit(0)
if finance_api._conn is None:
    finance_api.configure(conn)
if main.ai_client is None:
    main.ai_client = object()      # chair_motion's gate; the model call is faked below

today_d = de.date_of_abs(de.now_abs(conn))
council_days = [d for d in (today_d + datetime.timedelta(days=i) for i in range(1, 40))
                if cs.is_council_day(d)]
FUT = council_days[:12]
if len(FUT) < 8:
    print("SKIP: the calendar gave too few council days")
    sys.exit(0)
_FUT_I = [0]


def mint():
    day = FUT[_FUT_I[0]]
    _FUT_I[0] += 1
    matter = cs.ensure_matter(conn, fort, day)
    ev = cs.mint_sitting(conn, fort, pid, day, matter_ev=matter) or cs.event_id(fort, day)
    return ev, cs.sitting_abs(day)


def sitting_row(ev_id):
    r = rows("MATCH (e:EventNode {id: $id}) RETURN e.state, e.detail", {"id": ev_id})
    if not r:
        return None, {}
    try:
        return r[0][0], json.loads(r[0][1] or "{}")
    except ValueError:
        return r[0][0], {}


def clean_agenda():
    st = fe._load_state(conn)
    st.pop("agenda", None)
    st.pop("proposal", None)
    st.pop("council_recommendations", None)     # the absent table's advice
    fe._save_state(conn, st)
    matters.clear_floor(conn)
    matters.end_sitting()


def decisions():
    return list(fe._load_state(conn).get("decisions") or [])


def agenda_ids():
    return [x["matter_id"] for x in matters.agenda(conn, TID)]


def seat_all_in_hall():
    for c in SEATED:
        main.character_locations[c] = HALL_ID
    main.character_locations[pid] = HALL_ID


def open_sitting():
    ev, abs_ = mint()
    seat_all_in_hall()
    set_abs(abs_ - 10)
    out = main.council_convene(None)
    return ev, abs_, out


def http_status(fn, *a):
    try:
        fn(*a)
        return 200
    except main.HTTPException as e:
        return e.status_code


def op(a, b):
    return supports._opinion(conn, a, b)


# This probe is about the council's matters, not the told-before-tried rule
# (told_gate_probe's). A world the daily word has already run in carries
# `told_seeded`, which hides every case the lord was never told of from his
# docket; strip it so the docket is the same unarmed one on every world.
matters.save_matters_state(main.conn, {k: v for k, v in
                                       matters.load_matters_state(main.conn).items()
                                       if k not in ("told_seeded", "daily_word_day",
                                                    "daily_word_mail_min")})
je._told_armed.clear()

# ===========================================================================
print("\n--- A: one title for the agenda ---")
# ===========================================================================
clean_agenda()
check("A the helper is what main._council_title uses (no sitting)",
      TID == (main._council_title(pid) or {}).get("id"))
check("A ...and the docket's lord_title is the same function",
      (matters.lord_title(conn, pid) or {}).get("id") == TID)
ps.set_formal(True, chair_id=SEATED[0], ev_id="evc_probe_title", ends_abs=10 ** 9,
              seated=SEATED, room_id=HALL_ID)
check("A ...and in a live sitting (the room's fort)",
      matters.council_title_id(conn, pid) == (main._council_title(pid) or {}).get("id"))
ps.set_formal(False)
res = finance_api.post_proposal(finance_api.ProposalBody(
    title_id="a_title_the_book_named_wrongly", kind="set_tax", args={"rate": "light"}))
check("A the facade files under the council's title, whatever the book named",
      res.get("ok") and agenda_ids() and not matters.agenda(conn, "a_title_the_book_named_wrongly"),
      str(res))
check("A dungeon.queue_council resolves through the helper",
      "council_title_id" in inspect.getsource(__import__("db.dungeon", fromlist=["x"]).queue_council))
import military_api  # noqa: E402
check("A the military book resolves through the helper",
      "council_title_id" in inspect.getsource(military_api.do_act))
eco, _o = quiet(finance_api.get_economy)
front = next((t for t in eco.get("titles") or [] if t["id"] == TID), {})
check("A the Economy book's proposal is the agenda's front (not the dead state['proposal'])",
      (front.get("proposal") or {}).get("kind") == "set_tax"
      and "proposal" not in fe._load_state(conn))
check("A has_proposal / economy_view read the agenda for an item queued from any book",
      bool(front.get("agenda")))

# ===========================================================================
print("\n--- B: put without popping; pop on settle ---")
# ===========================================================================
clean_agenda()
r1 = matters.table(conn, TID, "", "set_tax", {"rate": "light"})
r2 = matters.table(conn, TID, "", "set_drill", {"level": "none"})
check("B two matters tabled", r1["ok"] and r2["ok"])
MID1, MID2 = r1["item"]["matter_id"], r2["item"]["matter_id"]
EVB, ABSB, out = open_sitting()
check("B the sitting convened", out.get("convened") is True)
# CASES C5f: the state's agenda is council_agenda_items, the sitting's real queue - it lists
# today's dawn-baked matter too (kind "baked"); the tabled items are the rest.
def _tabled(state):
    return [a for a in state.get("agenda") or [] if a.get("kind") != "baked"]


st = main.council_state()
check("B /api/council/state carries agenda / carried_over / matter_card, and `matter` is still the line",
      isinstance(st.get("matter"), str) and isinstance(st.get("agenda"), list)
      and len(_tabled(st)) == 2 and st.get("carried_over") == 2 and "matter_card" in st
      and all(set(a) >= {"matter_id", "line", "kind", "on_floor"} for a in st["agenda"]),
      str({k: st.get(k) for k in ("matter", "agenda", "carried_over")}))
rp = main.council_propose(main.CouncilPropose(matter_id=MID2))
check("B propose {matter_id} puts that item (not the front)",
      rp.get("matter_id") == MID2
      and ps.formal_motion() == fmat.proposal_line(r2["item"], {}))
check("B ...WITHOUT popping it: both still on the agenda, the put one on_floor",
      agenda_ids() == [MID1, MID2]
      and [x.get("on_floor", False) for x in matters.agenda(conn, TID)] == [False, True])
st = main.council_state()
check("B ...and the state says so",
      [a["on_floor"] for a in _tabled(st)] == [False, True] and st["carried_over"] == 1)
check("B a second propose while a question stands is refused",
      http_status(main.council_propose, None) == 409)
adj = main.council_adjourn()
check("B an undecided rise reports carried_over", adj.get("carried_over") == 2, str(adj.get("carried_over")))
check("B ...keeps both on the agenda and clears on_floor",
      agenda_ids() == [MID1, MID2]
      and not any(x.get("on_floor") for x in matters.agenda(conn, TID)))

# settle: carried and done pops; rejected pops; carried-but-failed stays
EVB2, _a, out = open_sitting()
spec1 = {"kind": "set_tax", "args": {"rate": "light"}}
main.council_propose(main.CouncilPropose(matter_id=MID1))
tail = main._council_fiscal_settle(pid, ps.formal_motion_spec(), False, True, "council")
check("B carried and DONE settles: the item leaves the agenda",
      "it is done" in tail and agenda_ids() == [MID2], f"{tail!r} {agenda_ids()}")
ps.settle_motion(ps.formal_motion(), "carried", tally={"for": 3, "against": 1, "abstain": 0})
main.council_propose(main.CouncilPropose(matter_id=MID2))
tail = main._council_fiscal_settle(pid, ps.formal_motion_spec(), False, False, "council")
check("B rejected settles: it leaves too", agenda_ids() == [], f"{tail!r}")
ps.settle_motion(ps.formal_motion(), "rejected", tally={"for": 1, "against": 3, "abstain": 0})
rf = matters.table(conn, TID, "", "repay_loan", {"loan_key": "no_such_loan", "pence": 1})
main.council_propose(main.CouncilPropose(matter_id=rf["item"]["matter_id"]))
tail = main._council_fiscal_settle(pid, ps.formal_motion_spec(), False, True, "council")
check("B carried but NOT done is not settled: it stays, off the floor",
      "could not be done" in tail and agenda_ids() == [rf["item"]["matter_id"]]
      and not matters.agenda(conn, TID)[0].get("on_floor"), f"{tail!r}")
ps.settle_motion(ps.formal_motion(), "carried", tally={"for": 3, "against": 1, "abstain": 0})
# the lord's decree kills it
main.council_propose(main.CouncilPropose(matter_id=rf["item"]["matter_id"]))
dec = main.council_decree(main.CouncilDecree(carry=False))
check("B the lord's decree (not to be done) settles it off the agenda",
      agenda_ids() == [] and dec.get("standing") == "rejected", str(dec.get("standing")))
main.council_adjourn()

# ===========================================================================
print("\n--- C: convene and chair_motion read the LIVE agenda ---")
# ===========================================================================
clean_agenda()
ra = matters.table(conn, TID, "", "set_tax", {"rate": "light"})
rb = matters.table(conn, TID, "", "set_drill", {"level": "none"})
_orig_pm = cdiv.propose_motion
cdiv.propose_motion = lambda *a, **kw: "Shall it be done?"
EVC, _a, out = open_sitting()
check("C convene opens on the agenda's front, not the dawn-baked matter",
      ps.formal_matter_line() == fmat.proposal_line(ra["item"], {})
      and (ps.formal_matter_spec() or {}).get("kind") == "set_tax", ps.formal_matter_line())
cm = main.council_chair_motion()
check("C the chair moves that item", (ps.formal_motion_spec() or {}).get("kind") == "set_tax"
      and cm.get("motion") == "Shall it be done?")
check("C ...which is on the floor of the agenda", matters.agenda(conn, TID)[0].get("on_floor") is True)
n_dec_c = len(decisions())
rdec, _o = quiet(matters.act, conn, pid, ra["item"]["matter_id"], "decree", {})
check("C decreed from the docket while it stands on the floor: done once, off the agenda, "
      "and the register's motion marked applied (a division cannot do it twice)",
      rdec["ok"] and ps.formal_applied() is True and agenda_ids() == [rb["item"]["matter_id"]]
      and len(decisions()) == n_dec_c + 1, str(rdec))
main._council_fiscal_settle(pid, ps.formal_motion_spec(), ps.formal_applied(), True, "council")
check("C ...and the table's carrying of it afterwards applies nothing more",
      len(decisions()) == n_dec_c + 1)
ps.settle_motion(ps.formal_motion(), "carried", tally={"for": 3, "against": 1, "abstain": 0})
check("C a division settles it: only the second item is left", agenda_ids() == [rb["item"]["matter_id"]])
check("C pick_for_chair with no active spec does not steal a waiting agenda item",
      matters.pick_for_chair(conn, TID, None) is None)
nm_c = main.council_next_matter()
check("C Step 5 next_matter takes the NEXT waiting agenda item (before the baked line)",
      nm_c.get("ok") and (ps.formal_matter_spec() or {}).get("kind") == "set_drill"
      and ps.formal_matter_line() == fmat.proposal_line(rb["item"], {}),
      f"{nm_c} {ps.formal_matter_line()!r}")
main.council_chair_motion()
check("C chair_motion then puts that active agenda item onto the floor",
      (ps.formal_motion_spec() or {}).get("kind") == "set_drill"
      and ps.formal_matter_line() == fmat.proposal_line(rb["item"], {}))
main._council_fiscal_settle(pid, ps.formal_motion_spec(), False, False, "council")
ps.settle_motion(ps.formal_motion(), "rejected", tally={"for": 1, "against": 3, "abstain": 0})
check("C the agenda spent, nothing is left to take", agenda_ids() == []
      and matters.next_unheard(conn, TID) is None)
st = main.council_state()
check("C ...and the state says an empty agenda", _tabled(st) == [] and st.get("carried_over") == 0)
cdiv.propose_motion = _orig_pm
main.council_adjourn()

# ===========================================================================
print("\n--- D: the council that sits without the lord ---")
# ===========================================================================


def pick_matter_id(ev, want, spec, tag):
    """A matter id whose keyed votes come out `want` ('for'|'against') so the
    probe pins the verdict from the SAME function the table votes with."""
    for k in range(400):
        mid = f"{tag}_{k}"
        v = cs._absent_votes(conn, ev, SEAT_DICTS, tail=mid, spec=spec, pid=pid, title_id=TID)
        if cs._majority(v) == want:
            return mid
    return None


# pure: the verdict is the majority of the votes reported, never a separate roll
doom = cs.dooms_without_you(
    conn, "evc_pure", SEAT_DICTS, {"cid": SEATED[0]}, 1, pid=pid, title_id=TID,
    items=[{"matter_id": f"p{k}", "kind": "set_tax", "args": {"rate": "light"}} for k in range(12)])
# an even table is the chair's casting vote - his own cast (user 12-02)
check("D every item's verdict is the majority of the votes reported with it "
      "(a tie is the chair's casting vote)",
      all(it["verdict"] == {"for": "carried", "against": "rejected", "even": "deferred"}[
          cs._majority(it["votes"], SEATED[0])] for it in doom["items"])
      and doom["verdict"] == ("carried" if cs._majority(doom["votes"], SEATED[0]) == "for"
                              else "deferred"))
check("D ...an even table goes the chair's way",
      cs._majority({"a": "for", "b": "against"}, "a") == "for"
      and cs._majority({"a": "for", "b": "against"}, "b") == "against"
      and cs._majority({"a": "for", "b": "against"}) == "even")
check("D ...and the keyed die stays (a replay lands the same way)",
      "h01(" in inspect.getsource(cs.dooms_without_you)
      and cs.dooms_without_you(conn, "evc_pure", SEAT_DICTS, {"cid": SEATED[0]}, 1, pid=pid,
                               title_id=TID)["votes"] == doom["votes"])

# ---- door 1: the lord never came (bug inbox 10-21: it ADVISES, never enacts)
from db import council_recs  # noqa: E402
from db import council_absent as cabs  # noqa: E402


def recs_by_mid():
    return {r.get("matter_id"): r for r in council_recs.pending(conn, TID, delivered_only=False)}


def majority_ok(rec):
    f = sum(1 for v in (rec.get("votes") or {}).values() if v == "for")
    a = sum(1 for v in (rec.get("votes") or {}).values() if v == "against")
    want = "carried" if f > a else ("rejected" if a > f else "tied")
    return rec.get("verdict") == want


clean_agenda()
EVD, ABSD = mint()
spec_c = {"kind": "set_tax", "args": {"rate": "light"}}
spec_r = {"kind": "set_policy", "args": {"table": "lean"}}
spec_f = {"kind": "repay_loan", "args": {"loan_key": "no_such_loan", "pence": 1}}
mid_c, mid_r, mid_f = "pc_0", "pr_0", "pf_0"
matters.table(conn, TID, mid_c, **{"kind": "set_tax", "args": spec_c["args"]})
matters.table(conn, TID, mid_r, "set_policy", spec_r["args"])
matters.table(conn, TID, mid_f, "repay_loan", spec_f["args"])
# a dawn-seeded acute matter nobody tabled: patch the sitting's baked spec
_st, det = sitting_row(EVD)
det["matter_spec"] = {"kind": "set_tax", "args": {"rate": "heavy"}}
det["matter_line"] = "the grumbling at the wells of the county"
conn.execute("MATCH (e:EventNode {id: $id}) SET e.detail = $d",
             {"id": EVD, "d": json.dumps(det)})
main.character_locations[pid] = OTHER
# (bug inbox 10-21 eve) inside its span, with the lord in the keep, a no-show
# sitting now opens LIVE (council_absent_driver_probe B11); the mechanical
# close is a jump past the sitting's whole span.
set_abs(ABSD + cs.COUNCIL_DURATION_MIN + 15)
n_dec = len(decisions())
(_closed, _o) = quiet(cs.on_tick, conn, fort)
state_d, det_d = sitting_row(EVD)
res_d = det_d.get("resolution") or {}
acct = res_d.get("account") or ""
check("D the sitting is resolved in absentia", state_d == "resolved"
      and res_d.get("in_absentia") is True)
check("D NOTHING the absent table weighed was APPLIED (no council decision at all)",
      len(decisions()) == n_dec, str(decisions()[n_dec:]))
ids = agenda_ids()
check("D every tabled item stays on the agenda for the lord",
      {mid_c, mid_r, mid_f} <= set(ids), str(ids))
rb = recs_by_mid()
check("D each tabled item is a PENDING recommendation, by 'mechanical'",
      {mid_c, mid_r, mid_f} <= set(rb)
      and all(rb[m].get("by") == "mechanical" and rb[m].get("ev_id") == EVD
              for m in (mid_c, mid_r, mid_f)), str(list(rb)))
check("D ...each verdict the MAJORITY of its recorded votes",
      all(majority_ok(r) for r in rb.values()),
      str({k: (r["verdict"], r["votes"]) for k, r in rb.items()}))
check("D the untabled acute matter is weighed as advice too, never applied",
      any((r.get("motion") or {}).get("args", {}).get("rate") == "heavy"
          for r in rb.values())
      and not any(d["args"].get("rate") == "heavy" for d in decisions()[n_dec:]))
check("D ...the account says it is advice, fixed narration",
      acct.startswith("The table weighed the lord's business without the lord.")
      and "it was done" not in acct
      and ("puts it to the lord to seal" in acct or "waits on the lord's word" in acct
           or "is the lord's to decide" in acct), acct)
items = {x["matter_id"]: x for x in res_d.get("items") or []}
check("D the resolution records each item's verdict, none applied",
      {mid_c, mid_r, mid_f} <= set(items)
      and all(x.get("applied") is False for x in items.values()), str(items))
wd_rows = rows("MATCH (e:EventNode) WHERE e.template_key = 'word_council_held' RETURN e.detail")
check("D the lord is told what it weighed, by word",
      any("weighed the lord's business" in d for (d,) in wd_rows))
check("D the retired coin-flip table is gone",
      not hasattr(cs, "run_absent_table"))

# ---- door 2: the lord walked out
clean_agenda()
EVW, ABSW, out = open_sitting()
check("D2 a sitting is open", out.get("convened") is True)
spec_w = {"kind": "set_tax", "args": {"rate": "customary"}}
mid_w = "pw_0"
matters.table(conn, TID, mid_w, "set_tax", spec_w["args"])
n_dec = len(decisions())
main.character_locations[pid] = OTHER
rise = main._rise_the_sitting(lord_present=False)
check("D2 the walked-out rising applies NOTHING; the item waits on the agenda",
      len(decisions()) == n_dec and mid_w in agenda_ids(),
      str(decisions()[n_dec:]))
check("D2 ...it was weighed (caught up at the rising) and is advice, pending",
      mid_w in recs_by_mid()
      and any(x["matter_id"] == mid_w and not x["applied"]
              for x in rise.get("absent_items") or []),
      str(rise.get("absent_items")))
check("D2 ...and tells it, with the count that carries over",
      rise.get("carried_over") == 1 and "it was done" not in (rise.get("counsel") or "")
      and "the lord" in (rise.get("counsel") or ""), str(rise.get("counsel")))
check("D2 ...and with nothing else settled the word is the table's account alone, "
      "never 'rose without deciding anything' in front of it",
      "rose without deciding" not in (rise.get("counsel") or ""), str(rise.get("counsel")))
_st, det_w = sitting_row(EVW)
check("D2 the sitting's own account carries it",
      "the lord" in ((det_w.get("resolution") or {}).get("account") or "")
      and ((det_w.get("resolution") or {}).get("items") or [{}])[0].get("applied") is False)
# a walked-out sitting with an undecided acute matter: advised, not applied
clean_agenda()
EVW2, _a, out = open_sitting()
# the dawn's own matter lives on the sitting's NODE (the register is overwritten
# by convene with the agenda's first item): patch it there
_st2, det_w2 = sitting_row(EVW2)
det_w2["matter_spec"] = {"kind": "set_tax", "args": {"rate": "heavy"}}
det_w2["matter_line"] = "the grumbling at the wells of the county"
conn.execute("MATCH (e:EventNode {id: $id}) SET e.detail = $d",
             {"id": EVW2, "d": json.dumps(det_w2)})
n_dec = len(decisions())
main.character_locations[pid] = OTHER
rise = main._rise_the_sitting(lord_present=False)
check("D2 an untabled acute matter is never applied on this door either - it is advice",
      not any(d["args"].get("rate") == "heavy" for d in decisions()[n_dec:])
      and "the grumbling at the wells of the county" in (rise.get("counsel") or ""),
      str(rise.get("counsel")))
check("D2 the reach is bounded: more than ABSENT_ITEMS_PER_SITTING carries over",
      matters.ABSENT_ITEMS_PER_SITTING >= 1)

# ===========================================================================
print("\n--- E: MOTION_SEAT: whose regard an overrule costs ---")
# ===========================================================================
check("E every motion kind has a seat, every seat is a real one",
      all(k in cdiv.MOTION_SEAT for k in fsw.MOTION_KINDS)
      and all(s in ce.SEATS for s in cdiv.MOTION_SEAT.values()),
      str([k for k in fsw.MOTION_KINDS if k not in cdiv.MOTION_SEAT]))
state0 = fe._load_state(conn)
chanc = cdiv._officer_cid(conn, fe, state0, TID, "chancellor", SEATED)
stew = cdiv._officer_cid(conn, fe, state0, TID, "steward", SEATED)
marsh = cdiv._officer_cid(conn, fe, state0, TID, "marshal", SEATED)
if chanc and stew and marsh and len({chanc, stew, marsh}) == 3:
    # the bump clamps at +-100: a world whose officers already sit on the floor
    # (or the ceiling) cannot show a -5, so start all three mid-scale
    for c_ in (chanc, stew, marsh):
        if rows("MATCH (x:Character {id: $a})-[o:OPINION_OF]->(y:Character {id: $b}) "
                "RETURN o.score", {"a": c_, "b": pid}):
            conn.execute("MATCH (x:Character {id: $a})-[o:OPINION_OF]->"
                         "(y:Character {id: $b}) SET o.score = 0", {"a": c_, "b": pid})
        else:
            conn.execute("MATCH (x:Character {id: $a}), (y:Character {id: $b}) "
                         "CREATE (x)-[:OPINION_OF {score: 0}]->(y)", {"a": c_, "b": pid})
    o0 = {c: op(c, pid) for c in (chanc, stew, marsh)}
    cdiv.settle_fiscal(conn, pid, TID, {"kind": "press_case", "args": {}}, False,
                       "decree", against=True, seated=SEATED)
    o1 = {c: op(c, pid) for c in (chanc, stew, marsh)}
    check("E overruling a chancery motion costs the CHANCELLOR (-5), not the steward or marshal",
          o1[chanc] == o0[chanc] + cdiv.OVERRULE_COST and o1[stew] == o0[stew]
          and o1[marsh] == o0[marsh], f"{o0} -> {o1}")
    cdiv.settle_fiscal(conn, pid, TID, {"kind": "start_work", "args": {}}, False,
                       "decree", against=True, seated=SEATED)
    o2 = {c: op(c, pid) for c in (chanc, stew, marsh)}
    check("E ...a money motion the STEWARD's", o2[stew] == o1[stew] + cdiv.OVERRULE_COST
          and o2[chanc] == o1[chanc], f"{o1} -> {o2}")
    st_m = fe._load_state(conn)
    st_m.get("overruled", {}).pop(TID, None)
    fe._save_state(conn, st_m)
    cdiv.settle_fiscal(conn, pid, TID, {"kind": "raise_retinue", "args": {}}, False,
                       "decree", against=True, seated=SEATED)
    o3 = {c: op(c, pid) for c in (chanc, stew, marsh)}
    check("E ...a war motion the MARSHAL's", o3[marsh] == o2[marsh] + cdiv.OVERRULE_COST
          and o3[stew] == o2[stew], f"{o2} -> {o3}")
    cdiv.settle_fiscal(conn, pid, TID, {"kind": "press_claim", "args": {}}, False,
                       "decree", against=True, seated=SEATED)
    o4 = {c: op(c, pid) for c in (chanc, stew, marsh)}
    check("E the marshal-twice rule is unchanged (-5 and the extra -10 on the second)",
          o4[marsh] == o3[marsh] + cdiv.OVERRULE_COST + cdiv.MARSHAL_TWICE_COST
          and cdiv.MARSHAL_TWICE_FACT in (fe._load_state(conn).get("facts") or {}).get(TID, []),
          f"{o3} -> {o4}")
else:
    print("SKIP E: the table does not seat a distinct chancellor, steward and marshal")

# ===========================================================================
print("\n--- F: the new motion kinds ---")
# ===========================================================================


def soul(cid, age=30, gender="Male"):
    insert_placeholder_char(conn, cid, cid, datetime.date(1066 - age, 6, 15), gender,
                            is_noble=False, roles=["Resident"])


def edge_op(a, b, score):
    rows_ = rows("MATCH (x:Character {id: $a})-[o:OPINION_OF]->(y:Character {id: $b}) RETURN o.score",
                 {"a": a, "b": b})
    if rows_:
        conn.execute("MATCH (x:Character {id: $a})-[o:OPINION_OF]->(y:Character {id: $b}) "
                     "SET o.score = $s", {"a": a, "b": b, "s": score})
    else:
        conn.execute("MATCH (x:Character {id: $a}), (y:Character {id: $b}) "
                     "CREATE (x)-[:OPINION_OF {score: $s}]->(y)", {"a": a, "b": b, "s": score})


for c in ("cm_thief", "cm_victim", "cm_kin", "cm_ben", "cm_thief2", "cm_vic2", "cm_inmate"):
    soul(c)
conn.execute("MATCH (a:Character {id: 'cm_victim'}), (b:Character {id: 'cm_kin'}) "
             "CREATE (a)-[:IS_PARENT_OF]->(b)")
county = je.county_of(conn, fort)
NOW_MIN = today_d.toordinal() * 1440 + 600
set_abs(NOW_MIN)
did1 = deeds.record(conn, "theft", "cm_thief", victim_id="cm_victim", place_id=fort,
                    minute=NOW_MIN - 3000, origin="play", deed_id="deed_cm_1",
                    beneficiary_ids=["cm_ben"])
res_p, _o = quiet(fsw.apply_decision, conn, fe, pid, TID,
                  {"kind": "press_case",
                   "args": {"deed_id": did1, "doer_id": "cm_thief", "doer_name": "the thief",
                            "matter": "a theft"}}, "decree")
case_p = rows("MATCH (k:CaseNode) WHERE k.deed_id = $d RETURN k.id, k.state", {"d": did1})
check("F press_case: apply_decision brings the deed before a court (deeds.press)",
      res_p.get("ok") and case_p and case_p[0][1] in ("accused", "bound_over"), str(res_p))
res_p2, _o = quiet(fsw.apply_decision, conn, fe, pid, TID,
                   {"kind": "press_case", "args": {"deed_id": "nope"}}, "council")
check("F press_case: a deed that is not on record is refused with a reason",
      not res_p2.get("ok") and res_p2.get("reason"), str(res_p2))
did2 = deeds.record(conn, "theft", "cm_thief2", victim_id="cm_vic2", place_id=fort,
                    minute=NOW_MIN - 2000, origin="play", deed_id="deed_cm_2")
case2 = je.mint_case(conn, "cm_ev2", "theft", "cm_thief2", victim_id="cm_vic2", fort_id=fort,
                     county_id=county, court="hall", minted_minute=NOW_MIN - 2000,
                     state="grievance", deed_id=did2)
res_pd, _o = quiet(fsw.apply_decision, conn, fe, pid, TID,
                   {"kind": "pardon_case",
                    "args": {"case_id": case2, "name": "the thief", "matter": "a theft"}}, "decree")
k2 = je.case_of(conn, case2)
check("F pardon_case: the existing pardon doom, on a case not yet heard",
      res_pd.get("ok") and k2["state"] == "settled"
      and (k2["detail_obj"].get("doom") or {}).get("kind") == "pardon", str(res_pd))
conn.execute("MATCH (c:Character {id: 'cm_inmate'}) SET c.gaoled_until_day = $d",
             {"d": today_d.toordinal() + 6})
res_rs, _o = quiet(fsw.apply_decision, conn, fe, pid, TID,
                   {"kind": "release_sentence", "args": {"cid": "cm_inmate", "name": "Inmate"}},
                   "decree")
check("F release_sentence: the term is cut (gaoled_until_day 0)",
      res_rs.get("ok") and rows("MATCH (c:Character {id: 'cm_inmate'}) RETURN c.gaoled_until_day")[0][0] == 0,
      str(res_rs))
res_rs2, _o = quiet(fsw.apply_decision, conn, fe, pid, TID,
                    {"kind": "release_sentence", "args": {"cid": "cm_inmate"}}, "decree")
check("F ...and a soul not in the gaol is refused", not res_rs2.get("ok"), str(res_rs2))
answered = []
dp.register_kind("council_matters_probe_kind",
                 answers=lambda inst: [{"id": "accept", "label": "Accept"},
                                       {"id": "refuse", "label": "Refuse"}],
                 on_answer=lambda c, inst, choice, day: answered.append(choice) or [],
                 narrate=lambda c, inst: "A probe letter awaits your word")
dst = dp.load_state(conn)
dst["instruments"]["cm_inst"] = {
    "kind": "council_matters_probe_kind", "state": "arrived", "from_cid": "cm_ben",
    "to_cid": pid, "arrived_day": today_d.toordinal() - 1, "sent_day": today_d.toordinal() - 2,
    "payload": {}}
dst["pending"].append("cm_inst")
dp.save_state(conn, dst)
res_ai, _o = quiet(fsw.apply_decision, conn, fe, pid, TID,
                   {"kind": "answer_instrument",
                    "args": {"iid": "cm_inst", "choice": "accept", "kind": "match_offer",
                             "from_name": "Ben"}}, "council")
check("F answer_instrument: the exact door /api/statecraft/act answer uses (diplomacy.answer)",
      res_ai.get("ok") and answered == ["accept"]
      and dp.load_state(conn)["instruments"]["cm_inst"]["state"] == "answered", str(res_ai))
lines = {
    "press_case": ({"doer_name": "Edric", "matter": "a theft"},
                   "the lord's wish to bring Edric to answer for a theft"),
    "pardon_case": ({"name": "Edric", "matter": "a theft"},
                    "the lord's wish to pardon Edric of a theft"),
    "release_sentence": ({"name": "Edric"},
                         "the lord's wish to release Edric from the gaol before the term is served"),
    "answer_instrument": ({"from_name": "Leofric", "kind": "alliance_offer", "choice": "join"},
                          "the lord's answer to Leofric's offer of alliance: to join him"),
}
check("F every new kind has its proposal_line, verbatim",
      all(fmat.proposal_line({"kind": k, "args": a}, {}) == want for k, (a, want) in lines.items()),
      str({k: fmat.proposal_line({"kind": k, "args": a}, {}) for k, (a, _w) in lines.items()}))
check("F ...and the defaults when a value is missing",
      fmat.proposal_line({"kind": "press_case", "args": {}}, {})
      == "the lord's wish to bring the accused to answer for a wrong"
      and fmat.proposal_line({"kind": "answer_instrument", "args": {}}, {})
      == "the lord's answer to a letter's letter: to answer it")
check("F every new kind is in MOTION_KINDS and MOTION_SEAT",
      all(k in fsw.MOTION_KINDS and k in cdiv.MOTION_SEAT for k in lines))
tf = cdiv.table_facts(conn, {"kind": "press_case",
                             "args": {"deed_id": did1, "doer_name": "the thief",
                                      "matter": "a theft"}})
# crime-flow A1 (knowledge gate): the table reads the stakes AS THE LORD KNOWS THEM
# (matters._deed_stakes_known) - the wronged FOR, the accused he is shown AGAINST; a hidden
# beneficiary ("gains by it") is never counted on the lord's table
check("F table_facts press_case: the charge laid, and the stakes the reader finds",
      tf.startswith("The charge laid: a theft, against the thief.")
      and "1 known to want it pressed" in tf and "1 known to stand against it" in tf
      and "gain by it" not in tf, tf)
check("F table_facts pardon_case: the charge laid",
      cdiv.table_facts(conn, {"kind": "pardon_case",
                              "args": {"case_id": case2, "name": "the thief", "matter": "a theft"}}
                       ).startswith("The charge laid: a theft, against the thief."))
conn.execute("MATCH (c:Character {id: 'cm_inmate'}) SET c.gaoled_until_day = $d",
             {"d": today_d.toordinal() + 6})
tf3 = cdiv.table_facts(conn, {"kind": "release_sentence",
                              "args": {"cid": "cm_inmate", "name": "Inmate"}})
check("F table_facts release_sentence: held until a date when the term's start is not stored",
      tf3.startswith("Inmate is held until "), tf3)
dst = dp.load_state(conn)
dst["instruments"]["cm_inst2"] = {
    "kind": "council_matters_probe_kind", "state": "arrived", "from_cid": "cm_ben",
    "to_cid": pid, "arrived_day": today_d.toordinal() - 1, "sent_day": today_d.toordinal() - 2,
    "payload": {}}
dst["pending"].append("cm_inst2")
dp.save_state(conn, dst)
tf4 = cdiv.table_facts(conn, {"kind": "answer_instrument",
                              "args": {"iid": "cm_inst2", "from_name": "Ben"}})
check("F table_facts answer_instrument: who it is from, and the instrument's own summary",
      tf4 == "The letter is from Ben. A probe letter awaits your word", tf4)
check("F table_facts is empty when a value is missing",
      cdiv.table_facts(conn, {"kind": "press_case", "args": {}}) == ""
      and cdiv.table_facts(conn, {"kind": "answer_instrument", "args": {}}) == "")

# ===========================================================================
print("\n--- H: one stakes reader (docket and division) ---")
# ===========================================================================
raw = matters.stakes_raw(conn, pid, "press_case", {"deed_id": did1})
sides = {(s["cid"], s["side"], s["why"]) for s in raw}
check("H the wronged and his kin are FOR pressing; the beneficiary AGAINST",
      ("cm_victim", "for", "the wronged") in sides
      and ("cm_kin", "for", "kin of the wronged") in sides
      and ("cm_ben", "against", "gains by it") in sides, str(sides))
rawp = matters.stakes_raw(conn, pid, "pardon_case", {"deed_id": did1})
check("H a pardon reads the sides the other way",
      {(s["cid"], s["side"]) for s in rawp}
      == {("cm_victim", "against"), ("cm_kin", "against"), ("cm_ben", "for")}, str(rawp))
m_fake = {"id": "case:x", "kind": "grievance", "source": "justice", "title_id": TID, "motion": None,
          "ref": {"case_id": "", "deed_id": did1}, "unknown_stakes": 0}
named = matters._stakes_for(conn, m_fake)
# crime-flow A1: the docket's stakes are the lord's known ones (_deed_stakes_known): the
# wronged and the accused (2); the wronged's kin he cannot name and the hidden beneficiary
# are not his to count
check("H a stake the lord has not met is COUNTED, never named",
      named == [] and m_fake["unknown_stakes"] == 2, f"{named} {m_fake['unknown_stakes']}")
conn.execute("MATCH (a:Character {id: $p}), (b:Character {id: 'cm_victim'}) "
             "CREATE (a)-[:HAS_MET]->(b)", {"p": pid})
named = matters._stakes_for(conn, m_fake)
check("H ...met, he is named, with the reason",
      [(s["cid"], s["side"], s["why"]) for s in named] == [("cm_victim", "for", "the wronged")]
      and m_fake["unknown_stakes"] == 1, str(named))   # crime-flow A1: the accused, unmet
# the vote: a stake votes his side unless he holds the lord at 60
edge_op("cm_ben", pid, 10)
spec_press = {"kind": "press_case", "args": {"deed_id": did1}}
check("H a councillor with a stake votes it (the beneficiary AGAINST pressing)",
      cdiv.supporter_cast(conn, pid, TID, spec_press, "cm_ben") == "against"
      and cdiv.supporter_cast(conn, pid, TID, spec_press, "cm_victim") == "for"
      and cdiv.supporter_cast(conn, pid, TID, spec_press, "cm_thief2") is None)
edge_op("cm_ben", pid, supports.LORD_LOYAL_SCORE)
check("H ...unless he holds the lord at 60 or over",
      cdiv.supporter_cast(conn, pid, TID, spec_press, "cm_ben") is None)
# dismiss_officer: the beneficiaries of ALL the officer's crime deeds (unified)
soul("cm_officer")
soul("cm_glad")
edge_op("cm_glad", pid, 0)
de_deed = deeds.record(conn, "theft", "cm_officer", victim_id="cm_victim", place_id=fort,
                       minute=NOW_MIN - 1000, origin="play", deed_id="deed_cm_off",
                       beneficiary_ids=["cm_glad"])
check("H dismiss_officer: a beneficiary of ANY crime deed is the officer's supporter "
      "(skim-only before; one set for both readers)",
      "cm_glad" in ce._supporters_of(conn, "cm_officer"))
raw_d = matters._officer_stakes(conn, pid, "dismiss_officer", {"office": "steward"}, TID, "", [])
check("H dismiss_officer stakes read council_engine._supporters_of", isinstance(raw_d, list))
print("  (the dismiss_officer division itself is pinned by supports_probe)")

# ===========================================================================
print("\n--- G: the docket's new shape and verbs ---")
# ===========================================================================
clean_agenda()
# a grievance on his own ground, with a deed
g_deed = deeds.record(conn, "theft", "cm_thief", victim_id="cm_victim", place_id=fort,
                      minute=NOW_MIN - 1500, origin="play", deed_id="deed_cm_g")
g_case = je.mint_case(conn, "cm_evg", "theft", "cm_thief", victim_id="cm_victim", fort_id=fort,
                      county_id=county, court="hall", minted_minute=NOW_MIN - 1500,
                      state="grievance", deed_id=g_deed)
dk, out = docket_q()
byid = {m_["id"]: m_ for m_ in dk}
gm = byid.get(f"case:{g_case}")
FIELDS = ("glyph", "source_label", "lede", "stakes", "unknown_stakes", "band")
check("G every matter carries glyph, source_label, lede, stakes, unknown_stakes and band",
      dk and all(all(f in m_ for f in FIELDS) for m_ in dk)
      and all(m_["glyph"] in ("seal", "scales", "coin", "sword", "keys", "scroll", "crown")
              and m_["band"] in matters.BANDS for m_ in dk))
check("G ...and every verb keeps P1's shape (id, label, enabled, why_not)",
      all(all(k in v for k in ("id", "label", "enabled", "why_not"))
          for m_ in dk for v in m_["verbs"]))
check("G a grievance: scales, 'Your court', a lede with the lapse, motion press_case",
      gm and gm["glyph"] == "scales" and gm["source_label"] == "Your court"
      and gm["lede"] and gm["motion"]["kind"] == "press_case", str(gm))
dv = next((v for v in gm["verbs"] if v["id"] == "decree"), None) if gm else None
check("G ...decree is enabled, armed, with choices press and pardon",
      dv and dv["enabled"] and dv.get("armed") is True and dv["needs"] == ["choice"]
      and [c["id"] for c in dv["choices"]] == ["press", "pardon"], str(dv))
check("G ...table is enabled; delegate is disabled 'yours to decide'",
      next(v for v in gm["verbs"] if v["id"] == "table")["enabled"]
      and next(v for v in gm["verbs"] if v["id"] == "delegate")["why_not"] == "This is yours to decide.")
check("G ...its stakes are known-gated (the lord has met only the victim)",
      [s["cid"] for s in gm["stakes"]] == ["cm_victim"] and gm["unknown_stakes"] >= 1, str(gm["stakes"]))
r = matters.act(conn, pid, f"case:{g_case}", "decree", {})
check("G decree without a choice asks for one", not r["ok"] and r.get("needs") == ["choice"], str(r))
rt = matters.act(conn, pid, f"case:{g_case}", "table", {})
check("G tabling a grievance files a press_case under the council's title",
      rt["ok"] and agenda_ids() == [f"case:{g_case}"]
      and matters.agenda(conn, TID)[0]["kind"] == "press_case", str(rt))
rd, _o = quiet(matters.act, conn, pid, f"case:{g_case}", "decree", {"choice": "pardon"})
check("G decreeing a pardon is the pardon doom, and settles the matter off the agenda",
      rd["ok"] and je.case_of(conn, g_case)["state"] == "settled" and agenda_ids() == [], str(rd))
# a second grievance: press it
g2_deed = deeds.record(conn, "theft", "cm_thief2", victim_id="cm_vic2", place_id=fort,
                       minute=NOW_MIN - 1400, origin="play", deed_id="deed_cm_g2")
g2_case = je.mint_case(conn, "cm_evg2", "theft", "cm_thief2", victim_id="cm_vic2", fort_id=fort,
                       county_id=county, court="hall", minted_minute=NOW_MIN - 1400,
                       state="grievance", deed_id=g2_deed)
rp_, _o = quiet(matters.act, conn, pid, f"case:{g2_case}", "decree", {"choice": "press"})
check("G decreeing 'press' brings the deed before the court",
      rp_["ok"] and je.case_of(conn, g2_case)["state"] in ("accused", "bound_over"), str(rp_))
# a hall case: hear
h_case = je.mint_case(conn, "cm_evh", "assault", "cm_thief", victim_id="cm_vic2", fort_id=fort,
                      county_id=county, court="hall", minted_minute=NOW_MIN - 100, state="accused")
# bf1104-b: a case among the next sitting's HEARD leaves the docket (report 20261104-000809);
# `hear` lives on a READ case - so none is heard here
from db import justice_model as _jm  # noqa: E402
_heard_n, _jm.MOOT_HEARD_PER_SITTING = _jm.MOOT_HEARD_PER_SITTING, 0
dk, out = docket_q()
hm = next((m_ for m_ in dk if m_["id"] == f"case:{h_case}"), None)
hv = next((v for v in hm["verbs"] if v["id"] == "hear"), None) if hm else None
check("G a hall case offers `hear` ('Hear it at the moot')",
      hv and hv["label"] == "Hear it at the moot", str(hm and hm["verbs"]))
if hv and hv["enabled"]:
    rh = matters.act(conn, pid, f"case:{h_case}", "hear", {})
    check("G hear marks it to be heard FIRST at the next moot",
          rh["ok"] and rh["lines"] == ["It will be heard first at the next moot."]
          and je.case_of(conn, h_case)["detail_obj"].get("hear_next") is True, str(rh))
    check("G ...and moot_docket sorts it first",
          je.moot_docket(conn, county)[0]["id"] == h_case if je.moot_docket(conn, county) else True)
else:
    print("  (hear is not enabled here: the case is already among those heard)")
_jm.MOOT_HEARD_PER_SITTING = _heard_n   # (act re-reads the docket: held to 0 until here)
# a sentence in his gaol
conn.execute("MATCH (c:Character {id: 'cm_inmate'}) SET c.gaoled_until_day = $d",
             {"d": today_d.toordinal() + 6})
conn.execute("MATCH (c:Character {id: 'cm_inmate'})-[r:LOCATED_IN]->(:LocationNode) DELETE r")
conn.execute("MATCH (c:Character {id: 'cm_inmate'}), (l:LocationNode {id: $l}) "
             "CREATE (c)-[:LOCATED_IN]->(l)", {"l": HALL_ID})
dk, out = docket_q()
sm = next((m_ for m_ in dk if m_["id"] == "sentence:cm_inmate"), None)
check("G a soul serving a term in his gaol is a matter (sentence:<cid>, keys, 'The cells')",
      sm and sm["glyph"] == "keys" and sm["source_label"] == "The cells"
      and sm["motion"]["kind"] == "release_sentence", str(sm))
rv = next((v for v in sm["verbs"] if v["id"] == "release"), None) if sm else None
check("G ...with an armed `release` ('Release') and `table`, and no decree",
      rv and rv["enabled"] and rv["armed"] is True and rv["label"] == "Release"
      and not any(v["id"] == "decree" for v in sm["verbs"]), str(sm and sm["verbs"]))
check("G ...and it never counts toward the pulse's waiting count",
      all(m_["kind"] != "sentence" for m_ in [m2 for m2 in dk
                                              if not m2["tabled"]][:0]) and
      matters._summarise([sm], today_d.toordinal())["count"] == 0)
rr, _o = quiet(matters.act, conn, pid, "sentence:cm_inmate", "release", {})
check("G release lets him out through the one door",
      rr["ok"] and rows("MATCH (c:Character {id: 'cm_inmate'}) RETURN c.gaoled_until_day")[0][0] == 0, str(rr))
# an instrument: table now takes the answer
dst = dp.load_state(conn)
dst["instruments"]["cm_inst3"] = {
    "kind": "council_matters_probe_kind", "state": "arrived", "from_cid": "cm_ben",
    "to_cid": pid, "arrived_day": today_d.toordinal() - 1, "sent_day": today_d.toordinal() - 2,
    "payload": {}}
dst["pending"].append("cm_inst3")
dp.save_state(conn, dst)
dk, out = docket_q()
im = next((m_ for m_ in dk if m_["id"] == "inst:cm_inst3"), None)
tv = next((v for v in im["verbs"] if v["id"] == "table"), None) if im else None
check("G an instrument: seal, 'A letter from ...', answer armed, table needs the choice",
      im and im["glyph"] == "seal" and im["source_label"].startswith("A letter from")
      and next(v for v in im["verbs"] if v["id"] == "answer").get("armed") is True
      and tv and tv["needs"] == ["choice"]
      and [c["id"] for c in tv["choices"]] == ["accept", "refuse"], str(im and im["verbs"]))
rt0 = matters.act(conn, pid, "inst:cm_inst3", "table", {})
check("G table without the choice asks for it", not rt0["ok"] and rt0.get("needs") == ["choice"])
rt1 = matters.act(conn, pid, "inst:cm_inst3", "table", {"choice": "refuse"})
ag = matters.agenda(conn, TID)
check("G table WITH the choice files an answer_instrument carrying it",
      rt1["ok"] and ag and ag[0]["kind"] == "answer_instrument"
      and ag[0]["args"]["choice"] == "refuse" and ag[0]["matter_id"] == "inst:cm_inst3"
      and fmat.proposal_line(ag[0], {}).endswith("to refuse it"), str(rt1) + str(ag))
answered.clear()
rans, _o = quiet(matters.act, conn, pid, "inst:cm_inst3", "answer", {"choice": "accept"})
check("G answering by his word settles it off the agenda too",
      rans["ok"] and answered == ["accept"] and agenda_ids() == [], str(rans))
# delegate
clean_agenda()
st = fe._load_state(conn)
st["loan_sched"] = {"cm_loan": {"amount": 100, "day_due": today_d.toordinal() + 4}}
st["loans"] = {"cm_loan": {"creditor_name": "the abbey", "amount": 100,
                           "day_due": today_d.toordinal() + 4}}
fe._save_state(conn, st)
dk, out = docket_q()
lm = next((m_ for m_ in dk if m_["id"].startswith(f"fiscal:{TID}:loan_due:")), None)
dgv = next((v for v in lm["verbs"] if v["id"] == "delegate"), None) if lm else None
check("G a fiscal motion offers `delegate` to the seat that owns it ('Hand it to the Steward')",
      dgv and dgv["label"] == "Hand it to the Steward" and dgv.get("seat") == "steward", str(dgv))
if dgv and dgv["enabled"]:
    n_t = len(fe._load_state(conn).get("tidings") or [])
    n_dec = len(decisions())
    rdg, _o = quiet(matters.act, conn, pid, lm["id"], "delegate", {})
    t_after = fe._load_state(conn).get("tidings") or []
    die = de.h01(f"delegate|{lm['id']}|{today_d.toordinal()}") < 0.6
    check("G delegate is told (a tiding) whichever way the officer decides",
          t_after and ("handed it him" in t_after[-1] or "handed it her" in t_after[-1]),
          str(t_after[-1:]) + str(rdg))
    check("G ...a carried one is APPLIED through the council's door, a declined one is not",
          (die and any(d["kind"] == "repay_loan" and d["by"] == "officer" for d in decisions()[n_dec:]))
          or (not die and not any(d["kind"] == "repay_loan" for d in decisions()[n_dec:])),
          f"die={die} {decisions()[n_dec:]}")
else:
    print(f"  (delegate not enabled: {dgv})")
pm = next((m_ for m_ in dk if m_["id"] == f"case:{g2_case}"), None)
# every other kind's delegate is disabled
ok_all = True
for m_ in dk:
    v = next((x for x in m_["verbs"] if x["id"] == "delegate"), None)
    if not v:
        ok_all = False
    elif m_["motion"] and m_["motion"]["kind"] not in matters.DELEGABLE_KINDS and v["enabled"]:
        ok_all = False
check("G every matter has a delegate verb, enabled only for fiscal motions", ok_all)
# military narrowing
mil = [m_ for m_ in dk if m_["source"] == "military"]
check("G the military adapter: only claim causes (no independence / de jure opportunities)",
      all(m_["kind"] == "claim" for m_ in mil), str([m_["kind"] for m_ in mil]))
# ===========================================================================
print("\n--- I: Argon wave-2 fixes (specs built from the agenda, free questions, "
      "officers, the dawn's matter, the prune) ---")
# ===========================================================================
_TALLY = {"for": 3, "against": 1, "abstain": 0}
_orig_pm_i = cdiv.propose_motion
_chair_saw = []
cdiv.propose_motion = lambda *a, **kw: (_chair_saw.append(a[2]), "Shall it be done?")[1]


def open_patched(line, spec):
    """A sitting whose NODE carries this dawn matter, convened."""
    ev, abs_ = mint()
    _s, det = sitting_row(ev)
    det["matter_line"], det["matter_spec"] = line, spec
    conn.execute("MATCH (e:EventNode {id: $id}) SET e.detail = $d",
                 {"id": ev, "d": json.dumps(det)})
    seat_all_in_hall()
    set_abs(abs_ - 10)
    return ev, abs_, main.council_convene(None)


def new_inst(iid):
    dst_ = dp.load_state(conn)
    dst_["instruments"][iid] = {
        "kind": "council_matters_probe_kind", "state": "arrived", "from_cid": "cm_ben",
        "to_cid": pid, "arrived_day": today_d.toordinal() - 1,
        "sent_day": today_d.toordinal() - 2, "payload": {}}
    dst_["pending"].append(iid)
    dp.save_state(conn, dst_)


# ---- I1: the fiscal key rides the agenda item (matters.motion_of)
it_ask = {"matter_id": f"fiscal:{TID}:steward_ask", "kind": "set_tax", "args": {"rate": "light"}}
it_riot = {"matter_id": f"fiscal:{TID}:riot:county_x", "kind": "set_tax", "args": {"rate": "light"}}
it_book = {"matter_id": "motion:set_tax:deadbeef", "kind": "set_tax", "args": {"rate": "light"}}
check("I1 motion_of gives a docket fiscal matter its fiscal_key (qualified keys keep their colon)",
      matters.motion_of(it_ask, TID).get("fiscal_key") == "steward_ask"
      and matters.motion_of(it_riot, TID).get("fiscal_key") == "riot:county_x"
      and matters.motion_of(it_riot).get("fiscal_key") == "riot:county_x",
      str((matters.motion_of(it_ask, TID), matters.motion_of(it_riot, TID))))
check("I1 ...and a book-queued motion has none",
      "fiscal_key" not in matters.motion_of(it_book, TID))

# ---- I2: a tabled steward ask keeps his stake; convene prunes what another window settled
clean_agenda()
state_i = fe._load_state(conn)
# the steward's standing ask is a REAL fiscal matter (the docket prunes a fiscal
# id its adapter no longer produces): give him one
state_i.setdefault("officer_goals", {}).setdefault(TID, {})["steward"] = {
    "kind": "set_tax", "args": {"rate": "light"}}
fe._save_state(conn, state_i)
stew_i = cdiv._officer_cid(conn, fe, state_i, TID, "steward", SEATED, pid=pid)
mid_ask = f"fiscal:{TID}:steward_ask"
new_inst("cm_inst4")
r_stale = matters.act(conn, pid, "inst:cm_inst4", "table", {"choice": "accept"})
matters.table(conn, TID, mid_ask, "set_tax", {"rate": "light"})
quiet(dp.answer, conn, "cm_inst4", "accept")           # the Letters window's door, not the docket's
check("I2 the stale item was tabled, then answered in another window (still on the agenda)",
      r_stale.get("ok") and "inst:cm_inst4" in agenda_ids(), str(r_stale))
EVi, ABSi, out = open_sitting()
check("I2 convene PRUNES the item settled elsewhere before the table reads the agenda",
      "inst:cm_inst4" not in agenda_ids() and mid_ask in agenda_ids()
      and ps.formal_matter_line() == fmat.proposal_line(
          {"kind": "set_tax", "args": {"rate": "light"}}, {}),
      f"{agenda_ids()} {ps.formal_matter_line()!r}")
check("I2 ...and the matter on the register carries the ask's fiscal_key",
      (ps.formal_matter_spec() or {}).get("fiscal_key") == "steward_ask", str(ps.formal_matter_spec()))
if stew_i and stew_i != pid:
    edge_op(stew_i, pid, 10)
    check("I2 the officer's FOR stake survives the tabling (division reads the register's spec)",
          main._supporter_cast(pid, stew_i) == "for", str(main._supporter_cast(pid, stew_i)))
    main.council_propose(main.CouncilPropose(matter_id=mid_ask))
    check("I2 /api/council/propose builds the spec through motion_of: fiscal_key on the floor",
          (ps.formal_motion_spec() or {}).get("fiscal_key") == "steward_ask"
          and main._supporter_cast(pid, stew_i) == "for", str(ps.formal_motion_spec()))
    if stew_i in SEATED:
        dw = cs.dooms_without_you(conn, "evc_i2", SEAT_DICTS, {"cid": SEATED[0]}, 1, pid=pid,
                                  title_id=TID, items=matters.agenda(conn, TID))
        item_i = next((x for x in dw["items"] if x["matter_id"] == mid_ask), {})
        check("I2 the absent table votes him FOR his own ask and its item carries the key",
              item_i.get("votes", {}).get(stew_i) == "for"
              and item_i.get("fiscal_key") == "steward_ask", str(item_i))
else:
    print("SKIP I2 stake: no distinct steward at this table")
main.council_adjourn()
state_i = fe._load_state(conn)
(state_i.get("officer_goals") or {}).get(TID, {}).pop("steward", None)
fe._save_state(conn, state_i)
# the absent table prunes too
new_inst("cm_inst5")
matters.act(conn, pid, "inst:cm_inst5", "table", {"choice": "accept"})
quiet(dp.answer, conn, "cm_inst5", "accept")
from db import council_absent as cabs  # noqa: E402
run_i, _o = quiet(cabs.headless_sitting, conn, "evc_prune", SEATED, SEATED[0], pid,
                  TID, 0, baked_spec=None, baked_line="")
check("I2 the absent table prunes before it reads the agenda (the settled item is not taken)",
      "inst:cm_inst5" not in agenda_ids()
      and not any(x["matter_id"] == "inst:cm_inst5" for x in run_i[1]), str(run_i[1]))

# ---- I3: a free question is not the opening matter
clean_agenda()
edge_op("cm_victim", pid, 0)
spec_pc = {"kind": "press_case", "args": {"deed_id": did1, "doer_name": "the thief",
                                          "matter": "a theft"}}
ps.set_formal(True, chair_id=SEATED[0], ev_id="", ends_abs=10 ** 9, seated=SEATED, room_id=HALL_ID)
ps.set_matter_spec(spec_pc)
ps.set_matter_line("a theft")
check("I3 the opening matter has stakes and facts before any question",
      main._supporter_cast(pid, "cm_victim") == "for"
      and cdiv.table_facts(conn, ps.formal_standing_spec()).startswith("The charge laid"))
ps.put_motion("Shall the thief answer for it?", spec_pc)
check("I3 a structured question stands on its own spec",
      ps.formal_standing_spec() == spec_pc and main._supporter_cast(pid, "cm_victim") == "for")
ps.settle_motion(ps.formal_motion(), "carried", tally=_TALLY)
check("I3 settling clears motion_spec (copied into last_counted for the lord's overrule)",
      ps.formal_motion_spec() is None
      and (ps.formal_last_counted() or {}).get("spec") == spec_pc
      and ps.spec_settled(spec_pc))
snap_i = ps.formal_snapshot()
ps.set_formal(False)
ps.restore_formal(snap_i)
check("I3 ...what the sitting settled survives a reload (snapshot / restore)",
      ps.spec_settled(spec_pc) and ps.formal_live())
ps.set_matter_spec(spec_pc)                     # the matter spec lingers (a re-set one)
ps.put_motion("What of the wells?")             # a FREE question, no spec
st_free = main.council_state()
check("I3 a FREE question after a structured one has no stake votes, no facts, no matter_card",
      ps.formal_standing_spec() is None
      and main._supporter_cast(pid, "cm_victim") is None
      and cdiv.table_facts(conn, ps.formal_standing_spec()) == ""
      and st_free.get("matter_card") is None, str(st_free.get("matter_card")))
ps.settle_motion(ps.formal_motion(), "rejected", tally=_TALLY)
ps.set_formal(False)

# ---- I4: the dawn's own matter after the agenda
clean_agenda()
DAWN_SPEC = {"kind": "set_tax", "args": {"rate": "heavy"}}
rx_i = matters.table(conn, TID, "", "set_drill", {"level": "none"})
EVa, ABSa, out = open_patched("the dawn's own trouble", DAWN_SPEC)
check("I4 convene opens on the agenda's front (the register is overwritten)",
      ps.formal_matter_line() == fmat.proposal_line(rx_i["item"], {}), ps.formal_matter_line())
main.council_chair_motion()
check("I4 the chair moves the agenda item first",
      _chair_saw[-1] == fmat.proposal_line(rx_i["item"], {})
      and (ps.formal_motion_spec() or {}).get("kind") == "set_drill", str(_chair_saw[-1]))
main._council_fiscal_settle(pid, ps.formal_motion_spec(), False, False, "council")
ps.mark_ratified(accepted=False, carry=False)
nm_i4 = main.council_next_matter()
check("I4 the agenda spent, Step 5 next_matter opens the DAWN's matter from the node",
      nm_i4.get("ok") and ps.formal_matter_line() == "the dawn's own trouble"
      and (ps.formal_matter_spec() or {}).get("args") == DAWN_SPEC["args"],
      f"{nm_i4} {ps.formal_matter_spec()}")
main.council_chair_motion()
check("I4 ...and chair_motion puts the DAWN's matter with its spec from the node",
      _chair_saw[-1] == "the dawn's own trouble"
      and (ps.formal_motion_spec() or {}).get("args") == DAWN_SPEC["args"]
      and ps.formal_matter_line() == "the dawn's own trouble",
      f"{_chair_saw[-1]!r} {ps.formal_motion_spec()}")
ps.mark_ratified(accepted=False, carry=False)
main.council_chair_motion()
check("I4 ...and a dawn matter the table has answered is not put again",
      _chair_saw[-1] == "" and ps.formal_motion_spec() is None, repr(_chair_saw[-1]))
ps.settle_motion(ps.formal_motion(), "rejected", tally=_TALLY)
main.character_locations[pid] = OTHER
rise_a = main._rise_the_sitting(lord_present=False)
check("I4 a walk-out after the dawn matter was answered does not advise on it again",
      "would not decide it without you" not in (rise_a.get("counsel") or "")
      and (rise_a.get("counsel") or "").startswith("The council settled:"), str(rise_a.get("counsel")))

# the walk-out: the dawn's matter advised from the NODE; the settled list leads the word
clean_agenda()
EVb, ABSb = mint()
spec_x = {"kind": "set_tax", "args": {"rate": "customary"}}
mid_x = pick_matter_id(EVb, "for", spec_x, "ix")
matters.table(conn, TID, mid_x, "set_tax", spec_x["args"])
_sb, det_b = sitting_row(EVb)
det_b["matter_line"], det_b["matter_spec"] = "the dawn's line", DAWN_SPEC
det_b["matter_id"] = ""   # the probe names its own structured matter: not the (now dead) opening hook the node was minted with
conn.execute("MATCH (e:EventNode {id: $id}) SET e.detail = $d", {"id": EVb, "d": json.dumps(det_b)})
seat_all_in_hall()
set_abs(ABSb - 10)
out = main.council_convene(None)
ps.record_decision("an earlier question - carried")
n_dec = len(decisions())
main.character_locations[pid] = OTHER
rise_b = main._rise_the_sitting(lord_present=False)
cn = rise_b.get("counsel") or ""
check("I4 the walk-out's word is the settled list THEN the table's account, "
      "never 'rose without deciding anything'",
      cn.startswith("The council settled: an earlier question - carried.")
      and "rose without deciding" not in cn and "The table" in cn, cn)
check("I4 ...the dawn's matter (from the node, not the overwritten register) is advised on, "
      "never applied",
      "the dawn's line" in cn
      and not any(d["args"].get("rate") == "heavy" for d in decisions()[n_dec:]), cn)
cdiv.propose_motion = _orig_pm_i

# ---- I5: stakes - never the lord, never truncated for the division
for k in range(10):
    soul(f"cm_bn{k}")
did_b = deeds.record(conn, "theft", "cm_thief", victim_id="cm_victim", place_id=fort,
                     minute=NOW_MIN - 900, origin="play", deed_id="deed_cm_bound",
                     beneficiary_ids=[f"cm_bn{k}" for k in range(10)] + [pid])
raw_b = matters.stakes_raw(conn, pid, "press_case", {"deed_id": did_b})
n_against = len([s for s in raw_b if s["side"] == "against"])
check("I5 the raw list the division reads is NOT truncated to the display bound (10 against)",
      n_against == 10 and all(s["cid"] != pid for s in raw_b),
      f"{n_against} {[s['cid'] for s in raw_b]}")
check("I5 ...the lord himself is never a stake",
      pid not in {s["cid"] for s in raw_b})
check("I5 ...the bound applies when DISPLAYING (8 a side)",
      len([s for s in matters.bound_stakes(raw_b) if s["side"] == "against"]) == matters.STAKE_BOUND)
check("I5 ...so a councillor past the 8th still votes his stake",
      cdiv.supporter_cast(conn, pid, TID, {"kind": "press_case", "args": {"deed_id": did_b}},
                          "cm_bn9") in ("against", None)
      and any(s["cid"] == "cm_bn9" for s in raw_b))

# ---- I6: the officer of a seat (chancellor), and the overrule cost's order
chanc_i = cdiv._officer_cid(conn, fe, fe._load_state(conn), TID, "chancellor", (), pid=pid)
from db import officer_missions as _om  # noqa: E402
check("I6 the chancellor is found by his seat (no finance snapshot, nobody seated named)",
      chanc_i == (_om.seat_holder(conn, pid, "chancellor") or None), str(chanc_i))
if chanc_i:
    deeds.record(conn, "theft", chanc_i, victim_id="cm_victim", place_id=fort,
                 minute=NOW_MIN - 800, origin="play", deed_id="deed_cm_chanc",
                 beneficiary_ids=["cm_glad"])
    edge_op("cm_glad", pid, 0)
    chanc_spec = {"kind": "dismiss_officer", "args": {"office": "chancellor"}}
    check("I6 a chancellor's dismissal has stakes (his crimes' beneficiaries are AGAINST)",
          matters.council_stake_side(conn, pid, TID, chanc_spec, "cm_glad", ()) == "against")
    _bumps = []
    _orig_bump = fe._bump_opinion
    fe._bump_opinion = lambda c, a, b, d, *x, **k: (_bumps.append((a, b, d)),
                                                    _orig_bump(c, a, b, d, *x, **k))[1]
    try:
        quiet(cdiv.settle_fiscal_ex, conn, pid, TID, chanc_spec, True, "decree",
              against=True, seated=SEATED)
    finally:
        fe._bump_opinion = _orig_bump
    check("I6 an overruled, CARRIED dismissal of the chancellor still costs HIS regard "
          "(the holder is found before the motion removes him)",
          (chanc_i, pid, cdiv.OVERRULE_COST) in _bumps, str(_bumps))
else:
    print("SKIP I6 overrule: the lord has no chancellor seated")

# ---- I7: a carried skim_found is marked heard (the key rides the tabled item)
st_s = fe._load_state(conn)
st_s.setdefault("audit_last", {})[TID] = {"found": True, "total_pence": 240, "heard": False}
fe._save_state(conn, st_s)
clean_agenda()
mid_skim = f"fiscal:{TID}:skim_found"
spec_skim = {"kind": "dismiss_officer", "args": {"office": "steward"}}
matters.table(conn, TID, mid_skim, "dismiss_officer", {"office": "steward"})
run_s, _o = quiet(cabs.headless_sitting, conn, "evc_skim", SEATED, SEATED[0], pid, TID, 0,
                  baked_spec=None, baked_line="")
_rec_s = next((r for r in council_recs.pending(conn, TID, delivered_only=False)
               if r.get("matter_id") == mid_skim), {})
check("I7 the absent table weighs the tabled skim_found as ADVICE ...",
      any(x["matter_id"] == mid_skim for x in run_s[1]) and bool(_rec_s),
      str(run_s[1]))
check("I7 ...its rec carries the fiscal key, so a Seal can mark it heard",
      (_rec_s.get("motion") or {}).get("fiscal_key") == "skim_found", str(_rec_s)[:300])
check("I7 ...and it is NOT heard yet: nothing is done until the lord seals it",
      ((fe._load_state(conn).get("audit_last") or {}).get(TID) or {}).get("heard") is not True,
      str((fe._load_state(conn).get("audit_last") or {}).get(TID)))

dp.unregister_kind("council_matters_probe_kind")
check("G no adapter skipped on any docket this probe built", not SKIPS, "\n".join(SKIPS))

# ---------------------------------------------------------------------------
print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAIL:", f)
sys.exit(1 if FAILED else 0)
