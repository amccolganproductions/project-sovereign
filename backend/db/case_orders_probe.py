"""
case_orders_probe.py - CASES C5a-2: the inquiry's ORDERS and CARDS (R2, R8).

Runs offline on a COPY of the world (no server, no model):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe case_orders_probe

THE LAW UNDER TEST
------------------
  A  AUDIT FOLD   an audit that finds a skim opens an inquiry on the deed (the auditor its
                  investigator, the lord its opener) and writes deed_id / deed_ids / steward_id
                  into audit_last; the opening hook's audit choice names an auditor
  B  ONE CARD     _fold_skim_deed: while the skim finding stands the duplicate inquiry card is
                  dropped, and "Bring them to answer" is built from audit_last when the case
                  suppressed the deed card
  C  THE CARD     an open inquiry the lord knows of gets a card: 'Have <officer> look into it'
                  (inquire, one per seated officer, at most 3) and 'Close: no fault found'
                  (close_inquiry, armed)
  D  SEVEN SITES  both motions validate, carry their proposal line, table fact, effect line,
                  seat and matter id; inquire applies through start_inquiry (monkeypatched:
                  the engine is another file) and close_inquiry settles the case no_fault
"""
import contextlib
import datetime
import io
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

import main as m  # noqa: E402
import finance_api  # noqa: E402

from db import council_division as cdiv  # noqa: E402
from db import council_engine as ce  # noqa: E402
from db import deeds  # noqa: E402
from db import finance_audit as fa  # noqa: E402
from db import finance_engine as fe  # noqa: E402
from db import finance_matters as fmat  # noqa: E402
from db import finance_sweep as fsw  # noqa: E402
from db import justice_engine as je  # noqa: E402
from db import matters  # noqa: E402
from db import officer_missions as om  # noqa: E402
from db import probe_harness  # noqa: E402
from db import word  # noqa: E402
from db.placeholder_generator import insert_placeholder_char  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


def quiet(fn, *a, **kw):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*a, **kw)


probe_harness.assert_single_identity()
conn = m.conn
pid = matters.player_id(conn)
if not pid:
    print("SKIP: no player character")
    sys.exit(0)
TID = matters.council_title_id(conn, pid)
if not TID:
    print("SKIP: the lord holds no title")
    sys.exit(0)
if finance_api._conn is None:
    finance_api.configure(conn)
ce.ensure_council(conn, pid)
TODAY = matters._today(conn)
YEAR = datetime.date.fromordinal(TODAY).year


def soul(cid, roles, council=False):
    insert_placeholder_char(conn, cid, f"Name of {cid}",
                            datetime.date(YEAR - 35, 3, 3), "Male",
                            is_noble=False, roles=roles)
    if council:
        conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $p",
                     {"c": cid, "p": pid})
    return cid


def cards():
    matters.bump_epoch()
    ms, _n, _c = quiet(matters.build, conn, pid)
    return {x["id"]: x for x in ms}


def choices_of(card):
    dv = next((v for v in card.get("verbs") or [] if v.get("id") == "decree"), None) or {}
    return list(dv.get("choices") or card.get("_decree_choices") or card.get("choices") or [])


# ===========================================================================
print("\n--- A: the audit fold ---")
# ===========================================================================
STEW = soul("co_steward", ["Steward"])
AUDR = soul("co_chancellor", ["Chancellor"], council=True)
st = fe._load_state(conn)
st.setdefault("steward", {})[TID] = {"cid": STEW}
fe._save_state(conn, st)
# the skim happens on ground he holds (the treasury's county): an inquiry the lord did not open
# himself shows only there (matters._inquiry_cards' spots)
import justice_api  # noqa: E402
_CTY = (list(justice_api._player_counties(pid, conn)[1]) or [""])[0]
DEED = deeds.record(conn, "embezzlement", STEW, victim_id=pid, county_id=_CTY,
                    ref_id=f"treasury_{TID}", facts=["pence:600"], origin="overnight",
                    minute=TODAY * 1440 - 1440, deed_id="deed_co_skim")
check("A0 the fixture skim deed exists", DEED == "deed_co_skim", str(DEED))
DEED2 = deeds.record(conn, "embezzlement", STEW, victim_id=pid, county_id=_CTY,
                     ref_id=f"treasury_{TID}", facts=["pence:400"], origin="overnight",
                     minute=TODAY * 1440 - 2880, deed_id="deed_co_skim2")
res = quiet(fa.start_audit, conn, pid, TID, AUDR)
check("A1 the audit starts with the named auditor", res.get("ok"), str(res))
st = fe._load_state(conn)
due = (st.get("audit") or {}).get(TID, {}).get("due_day", TODAY + 7)
out = quiet(fa.resolve_audits, conn, st, due, lambda key: 0.0)
fe._save_state(conn, st)
last = (fe._load_state(conn).get("audit_last") or {}).get(TID) or {}
check("A2 the audit found the skim", bool(out) and DEED in (out[0].get("found") or []), str(out))
check("A3 audit_last carries deed_id, deed_ids and steward_id",
      last.get("deed_id") == DEED and DEED in (last.get("deed_ids") or [])
      and last.get("steward_id") == STEW, str(last))
row = conn.execute("MATCH (k:CaseNode) WHERE k.deed_id = $d RETURN k.state, k.accuser_id",
                   {"d": DEED})
case = row.get_next() if row.has_next() else None
# FR8b O7: opened in the AUDITOR's name; it reaches the lord on his word (case_ids), not at dawn
check("A4 an inquiry opened on the found deed, the auditor its opener",
      bool(case) and case[0] == "inquiry" and case[1] == AUDR, str(case))
_n = conn.execute("MATCH (k:CaseNode) WHERE k.deed_id IN $d RETURN count(k)",
                  {"d": [DEED, DEED2]}).get_next()[0]
# crime-flow B4: one inquiry per found deed (open_inquiry dedupes on the deed)
check("A4b one inquiry per found deed; audit_last names the newest",
      _n == 2 and last.get("deed_id") == (out[0].get("found") or [""])[-1]
      and DEED2 in (last.get("deed_ids") or []), str((_n, last)))
auds = fsw._auditors(conn, pid)
check("A5 the opening hook's audit args name an auditor",
      matters._audit_args(conn, pid).get("auditor_cid") == (auds[0]["cid"] if auds else None),
      str(matters._audit_args(conn, pid)))

# ===========================================================================
print("\n--- B: one event, one card (the fold, on synthetic cards) ---")
# ===========================================================================
skim = {"id": "fiscal:t:skim_found", "kind": "skim_found",
        "ref": {"fiscal_key": "skim_found", "deed_id": DEED, "deed_ids": [DEED],
                "steward_id": STEW},
        "motion": {"kind": "dismiss_officer", "args": {"office": "steward"}}}
inq_card = {"id": "case:x", "kind": "inquiry", "ref": {"deed_id": DEED, "case_id": "x"}}
folded = matters._fold_skim_deed([skim, inq_card], conn)
ids = [c["id"] for c in folded]
# crime-flow C3: ONE CARD PER CRIME, the case's - the finding folds onto the inquiry's card
check("B1 the finding folds onto the inquiry's card while the inquiry stands",
      "case:x" in ids and "fiscal:t:skim_found" not in ids, str(ids))
_mos = (folded[0].get("ref") or {}).get("motions") or []
check("B2 the dismiss-the-steward choice rides on the case card, keyed to the finding",
      any(x.get("kind") == "dismiss_officer" and x.get("fiscal_key") == "skim_found" for x in _mos),
      str(_mos))
alone = matters._fold_skim_deed([dict(skim, choices=None)], conn)
check("B2b with no case card, the press choice is built from audit_last and ARMED",
      any(c.get("id") == "press_case" and c.get("armed") is True
          for c in (alone[0].get("choices") or [])), str(alone[0].get("choices")))
check("B2c no press is built for a dead steward", matters._synth_press(conn, DEED, "co_nobody") is None)
solo = matters._fold_skim_deed([inq_card], conn)
check("B3 with no finding the inquiry card stays", [c["id"] for c in solo] == ["case:x"])

# ===========================================================================
print("\n--- C: the inquiry card ---")
# ===========================================================================
SPY = soul("co_spymaster", ["Spymaster"], council=True)
# FR8b O7: the auditor's word reaches the lord (word._learn_reported_deed, as its delivery does):
# the case is told him, and only then is it his card
_cid = conn.execute("MATCH (k:CaseNode) WHERE k.deed_id = $d RETURN k.id", {"d": DEED}).get_next()[0]
quiet(word._learn_reported_deed, conn, pid, {"case_ids": [_cid], "deed_id": DEED},
      TODAY * 1440, via="told", source=AUDR)
deeds.learn(conn, pid, DEED, "evidence", TODAY * 1440, feel=False, queue=False)   # he holds the proof
# the skim finding has been heard: while it stands unheard the fold drops the inquiry's card (B1)
st = fe._load_state(conn)
st.setdefault("audit_last", {}).setdefault(TID, {})["heard"] = True
fe._save_state(conn, st)
cs = cards()
card = next((c for c in cs.values() if c["kind"] == "inquiry"
             and (c.get("ref") or {}).get("deed_id") == DEED), None)
check("C1 the lord, who opened it, has an inquiry card", card is not None,
      str([k for k in cs]))
if card is None:
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1 if FAILED else 0)
ch = choices_of(card)
inq_ch = [c for c in ch if c["kind"] == "inquire"]
close_ch = [c for c in ch if c["kind"] == "close_inquiry"]
check("C2 one 'look into it' choice per seated officer, at most 3",
      1 <= len(inq_ch) <= 3 and all(c["label"].startswith("Have ") for c in inq_ch),
      str([c["label"] for c in ch]))
check("C3 'Close: no fault found' is offered and armed",
      len(close_ch) == 1 and close_ch[0]["label"] == "Close: no fault found"
      and close_ch[0].get("armed") is True)
check("C4 the card names no doer (what the lord holds, not the truth)",
      STEW not in (card.get("lede") or "") and "Name of co_steward" not in card["lede"])
check("C5 the card's id is the case's", card["id"] == f"case:{card['ref']['case_id']}")
press_ch = [c for c in ch if c["kind"] == "press_case"]
check("C6 holding the proof, the card still offers 'Bring them to answer' (armed)",
      len(press_ch) == 1 and press_ch[0]["label"] == "Bring them to answer"
      and press_ch[0].get("armed") is True, str([c["label"] for c in ch]))
st = fe._load_state(conn)
st.setdefault("missions", []).append(
    {"id": "co_busy", "kind": "look_into", "officer_cid": SPY, "owner_pid": pid, "title_id": "",
     "target_tid": "", "deed_id": "", "started_day": TODAY, "due_day": TODAY + 9, "cost_month": 0,
     "state": "running", "result": "", "ai": False})
fe._save_state(conn, st)
_busy = card_busy = next((c for c in cards().values() if c["kind"] == "inquiry"
                          and (c.get("ref") or {}).get("deed_id") == DEED), None)
check("C7 an officer already on another matter is not offered",
      _busy is not None and all(c["args"].get("officer_cid") != SPY
                                for c in choices_of(_busy) if c["kind"] == "inquire"))
st = fe._load_state(conn)
st["missions"] = [x for x in st["missions"] if x.get("id") != "co_busy"]
fe._save_state(conn, st)

# ===========================================================================
print("\n--- D: both motions through the seven sites ---")
# ===========================================================================
calls = []
_real = getattr(om, "start_inquiry", None)
om.start_inquiry = lambda c_, p_, case_id, ocid, day_ord=None, state=None: (
    calls.append((case_id, ocid)) or {"ok": True, "mission_id": "co_m", "reason": ""})
try:
    for c in inq_ch[:1] + close_ch:
        spec = {"kind": c["kind"], "args": dict(c["args"])}
        k = c["kind"]
        check(f"D {k} validates", matters._valid_motion(spec))
        check(f"D {k} has a proposal line", bool(fmat.proposal_line(spec, {})))
        check(f"D {k} has a table fact", bool(cdiv.table_facts(conn, spec)))
        check(f"D {k} has an effect line", bool(matters.effect_summary(conn, spec)))
        check(f"D {k} has its seat",
              cdiv.MOTION_SEAT.get(k) == ("spymaster" if k == "inquire" else "chancellor"))
        check(f"D {k} files under the case's matter id",
              matters.matter_id_for(k, spec["args"]) == f"case:{spec['args']['case_id']}")
    check("D close_inquiry is in ARMED_KINDS", "close_inquiry" in matters.ARMED_KINDS)
    r = quiet(fsw.apply_decision, conn, fe, pid, TID,
              {"kind": "inquire", "args": dict(inq_ch[0]["args"])}, by="decree")
    check("D inquire applies through start_inquiry",
          r.get("ok") and calls == [(inq_ch[0]["args"]["case_id"],
                                     inq_ch[0]["args"]["officer_cid"])], str((r, calls)))
    r = quiet(fsw.apply_decision, conn, fe, pid, TID,
              {"kind": "close_inquiry", "args": dict(close_ch[0]["args"])}, by="decree")
    kase = je.case_of(conn, close_ch[0]["args"]["case_id"])
    check("D close_inquiry settles the case no_fault",
          r.get("ok") and kase and kase["state"] == "settled", str((r, kase and kase["state"])))
    import deeds_api
    _nm = len([x for x in om._missions(fe._load_state(conn))])
    _ncases = len(deeds._rows(conn, "MATCH (k:CaseNode) WHERE k.deed_id = $d RETURN k.id", {"d": DEED}))
    r = deeds_api.look_into(conn, pid, DEED)
    kase_re = je.case_of(conn, close_ch[0]["args"]["case_id"])
    # crime-flow FR13 E2: a case closed "no fault" may be looked into again - the SAME case reopened in
    # place (one case per deed; prior closure kept in detail.prior_closures), never a second case
    check("D the Deeds panel looks into a 'no fault' closed case again: the same case, reopened in place",
          r.get("ok") and kase_re and kase_re["state"] == "inquiry"
          and (kase_re.get("detail_obj") or {}).get("prior_closures")
          and len(deeds._rows(conn, "MATCH (k:CaseNode) WHERE k.deed_id = $d RETURN k.id",
                              {"d": DEED})) == _ncases, str((r, kase_re and kase_re["state"])))
    quiet(fsw.apply_decision, conn, fe, pid, TID,
          {"kind": "close_inquiry", "args": dict(close_ch[0]["args"])}, by="decree")
    check("D no press is built once the case is past its inquiry",
          matters._synth_press(conn, DEED, STEW) is None)
finally:
    if _real is not None:
        om.start_inquiry = _real
    else:
        del om.start_inquiry

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
