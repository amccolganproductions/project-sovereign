"""
petitions_probe.py - petitions as a source of matters (Matters epic P6a, backend).

Runs offline on a COPY of the world (no server, no model):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe petitions_probe

THE LAW UNDER TEST
------------------
  A  THE SPAN      _queue_petition writes a PERSISTENT petition (matters_state) beside the
                   span's own chronicle line; officer vs advancement; one a soul; the cap
  B  THE ROLL      candidates under the roof (debt / redress), never a minor, a
                   prisoner or the lord's spouse; at most one per window; deterministic on
                   replay; the lapse drops it ONCE with the opinion cost; the dead drop
  C  THE DOCKET    the adapter's matter shape: line, lede, due, cost, about, verbs
  D  THE ACTS      grant presses a redress / moves regard; refuse moves regard; both
                   write the tiding and settle it; a second answer finds it gone; legacy
                   alms petition closes quietly; respite prints its skip
  E  THE COUNCIL   answer_petition: table with a choice, the council's door (settle_fiscal_ex),
                   proposal_line / table_facts / MOTION_SEAT / MOTION_KINDS; a lapsed
                   petition leaves the agenda "settled elsewhere"
  F  THE CHIP      the matter token grants / refuses in a talk (fixed done line), and the
                   carried notes VERBATIM
  G  THE APPROACH  one petitioner staged once (stub _stage_arrival), retried only after a
                   fizzle and RETRY_MIN, never in a sitting / pastime / circle
"""
import contextlib
import datetime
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

import main as m  # noqa: E402
import parley_session as ps  # noqa: E402
import finance_api  # noqa: E402

from db import council_division as cdiv  # noqa: E402
from db import council_engine as ce  # noqa: E402
from db import deeds  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import finance_engine as fe  # noqa: E402
from db import finance_matters as fmat  # noqa: E402
from db import finance_sweep as fsw  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import matters  # noqa: E402
from db import pastime_engine as pt  # noqa: E402
from db import petitions  # noqa: E402
from db import bearer  # noqa: E402

# This probe tests the STORE, the walk-up and the card of a petition. Five of
# its kinds now come as the petitioner's own letter and are held from the
# docket until it is opened (db/bearer.py): that route is proved in
# bearer_docket_probe, so here the letter route is off and the legacy
# mechanics (card at once, the petitioner walks up) are tested as they stand.
bearer.LETTER_PETITIONS = ()
from db import post_engine  # noqa: E402
from db import probe_harness  # noqa: E402
from db import span_choice  # noqa: E402
from db import span_pursuits as sp  # noqa: E402
from db import supports  # noqa: E402
from db.placeholder_generator import insert_placeholder_char  # noqa: E402

PASSED, FAILED = [], []
SKIPS = []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


def rows(q, p=None):
    res = m.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def quiet(fn, *a, **kw):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        res = fn(*a, **kw)
    lines = buf.getvalue().splitlines()
    SKIPS.extend(ln for ln in lines if "skipped" in ln and ("[petitions]" in ln or "[matters]" in ln))
    return res, lines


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
FORT = petitions._household_fort(conn, pid)
ROOMS = [r[0] for r in rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->(r:LocationNode) "
    "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id", {"f": FORT})] if FORT else []
if len(ROOMS) < 2:
    print("SKIP: the household fort has too few rooms to seat a cast")
    sys.exit(0)

TODAY = matters._today(conn)
TD = (TODAY // 3) * 3                    # the first day of a roll window
NOW_MIN = TODAY * 1440 + 600
GAME_YEAR = datetime.date.fromordinal(TODAY).year


def pick(role, days, die=0.05):
    """A cid whose die is under `die` on every one of `days` (keyed dice: the
    probe chooses its cast so the roll is a certainty, not a hope)."""
    for i in range(200000):
        cid = f"pt_{role}{i}"
        if all(de.h01(f"petition|{cid}|{d}") < die for d in days):
            return cid
    raise SystemExit(f"no cid found for {role}")


def soul(cid, age=30, gold=0, roles=None):
    insert_placeholder_char(conn, cid, f"Name of {cid}",
                            datetime.date(GAME_YEAR - age, 3, 3), "Male",
                            is_noble=False, roles=roles or ["Resident"])
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g", {"c": cid, "g": gold})
    conn.execute("MATCH (c:Character {id: $c}), (r:LocationNode {id: $r}) "
                 "CREATE (c)-[:SLEEPS_AT]->(r)", {"c": cid, "r": ROOMS[0]})
    return cid


def reset_store(**extra):
    ms = {"petitions": [], "deferred": {}}
    ms.update(extra)
    matters.save_matters_state(conn, ms)
    matters.bump_epoch()


def reset_finance(gold_title=1000, gold_purse=0):
    st = fe._load_state(conn)
    for k in ("agenda", "proposal", "tidings", "decisions"):
        st.pop(k, None)
    fe._save_state(conn, st)
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = $g", {"t": TID, "g": gold_title})
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g", {"c": pid, "g": gold_purse})
    matters.bump_epoch()


def gold(cid):
    return int(rows("MATCH (c:Character {id: $c}) RETURN coalesce(c.gold, 0)", {"c": cid})[0][0])


def title_gold():
    return int(rows("MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.gold, 0)", {"t": TID})[0][0])


def trust(a, b):
    r = rows("MATCH (x:Character {id: $a})-[o:TRUST_OF]->(y:Character {id: $b}) RETURN o.score",
             {"a": a, "b": b})
    return int(r[0][0] or 0) if r else 0


def op(a, b):
    return supports._opinion(conn, a, b)


def tidings():
    return list(fe._load_state(conn).get("tidings") or [])


def agenda_ids():
    return [x["matter_id"] for x in matters.agenda(conn, TID)]


def docket_by_id():
    dk, _o = quiet(matters.docket, conn, pid)
    return {x["id"]: x for x in dk}


def verbs_of(card):
    return {v["id"]: v for v in card["verbs"]}


# bf1104-b: an 'advancement' petition is never raised by a soul already of the lord's household
# (petitions._already_of_household; matter_fixes_probe proves that gate). THIS probe's cast all live
# under the lord's roof and it tests the petition machinery (mint, stage, answer, lapse), so the
# gate is stood down here.
petitions._already_of_household = lambda *a, **k: False

# the cast: every cid a die under 0.05 on the roll day and the next window's
ELIG = pick("elig", [TD, TD + 3])
MINOR = pick("minor", [TD])
PRISONER = pick("prisoner", [TD])
SPOUSE = pick("spouse", [TD])
VICTIM = pick("victim", [TD])
DEBTOR = pick("debtor", [TD])
DOER = "pt_doer"
for c in (ELIG, PRISONER, SPOUSE, VICTIM, DEBTOR, DOER):
    soul(c)
soul(MINOR, age=9)
conn.execute("MATCH (c:Character {id: $c}) SET c.gaoled_until_day = $d",
             {"c": PRISONER, "d": TD + 10})
for a_, b_ in ((pid, SPOUSE), (SPOUSE, pid)):
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:MARRIED_TO]->(b)", {"a": a_, "b": b_})
# every other soul under the roof is comfortable: the roll's only poor are the cast
_homes, _under = petitions._roof(conn, FORT)
CAST = {ELIG, MINOR, PRISONER, SPOUSE, VICTIM, DEBTOR, DOER}
for c in _under:
    if c not in CAST and c != pid:
        conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 500", {"c": c})
# a wrong done to VICTIM by DOER, which VICTIM knows; a debt DEBTOR owes the lord
DEED = deeds.record(conn, "theft", DOER, victim_id=VICTIM, place_id=FORT,
                    minute=TD * 1440 - 3000, origin="play", deed_id="deed_pt_1")
deeds.learn(conn, VICTIM, DEED, "told", minute=TD * 1440 - 2900, feel=False, queue=False)
conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
             "CREATE (a)-[:OWES_DEBT {pence: 240, case_id: 'pt_case_1', kind: 'wite', "
             "opened_day: $d}]->(b)", {"a": DEBTOR, "b": pid, "d": TD - 20})

# ===========================================================================
print("\n--- A: the Span ---")
# ===========================================================================
reset_store()
span = {}
quiet(sp._queue_petition, conn, span, ELIG, "seek_advancement", pid, day_ord=TD)
store = petitions.open_petitions(conn)
check("A the Span's petition is minted into matters_state (it outlives the span's dict)",
      len(store) == 1 and store[0]["id"] == f"petition:{ELIG}:{TD}"
      and store[0]["kind"] == "advancement" and store[0]["cid"] == ELIG
      and store[0]["asked_day"] == TD and store[0]["staged"] is False, str(store))
check("A ...the chronicle's own line is still written (both writes kept, on purpose)",
      len(span.get("petitions") or []) == 1 and span["petitions"][0]["cid"] == ELIG)
check("A ...the ask is the authored table's, verbatim",
      store[0]["ask"] == "a place in your household", store[0]["ask"])
check("A ...and a NEW span's empty dict does not lose it",
      len(petitions.open_petitions(conn)) == 1)
quiet(sp._queue_petition, conn, {}, ELIG, "seek_advancement", pid, day_ord=TD + 1)
check("A the same soul never petitions twice at once",
      len(petitions.open_petitions(conn)) == 1)
real_ask = span_choice._officer_petition_ask
span_choice._officer_petition_ask = lambda *a, **k: "sending a patrol onto the county roads"
try:
    quiet(sp._queue_petition, conn, {}, VICTIM, "petition", pid, day_ord=TD)
finally:
    span_choice._officer_petition_ask = real_ask
off = [p for p in petitions.open_petitions(conn) if p["cid"] == VICTIM]
check("A an officer's petition is kind 'officer' with the officer's own ask",
      off and off[0]["kind"] == "officer"
      and off[0]["ask"] == "sending a patrol onto the county roads", str(off))
quiet(sp._queue_petition, conn, {}, MINOR, "seek_advancement", pid, day_ord=TD)
quiet(sp._queue_petition, conn, {}, PRISONER, "seek_advancement", pid, day_ord=TD)
quiet(sp._queue_petition, conn, {}, SPOUSE, "seek_advancement", pid, day_ord=TD)
check("A a minor, a prisoner and the lord's spouse never mint (the store refuses, and prints)",
      not any(p["cid"] in (MINOR, PRISONER, SPOUSE) for p in petitions.open_petitions(conn)))
reset_store()
filled = []
for i in range(petitions.PETITION_OPEN_CAP):
    c = soul(f"pt_cap{i}", gold=50)
    filled.append(c)
    petitions.open_petition(conn, "advancement", c, TD, pid=pid)
check("A the cap: eight open", len(petitions.open_petitions(conn)) == petitions.PETITION_OPEN_CAP)
res_cap, plog = quiet(petitions.open_petition, conn, "advancement", ELIG, TD, pid=pid)
check("A ...a ninth simply does not mint (and the refusal prints)",
      res_cap is None and len(petitions.open_petitions(conn)) == petitions.PETITION_OPEN_CAP
      and any("open already" in ln for ln in plog), str(plog))

# ===========================================================================
print("\n--- B: the roll ---")
# ===========================================================================
reset_store()
cands, _o = quiet(petitions._candidates, conn, pid, TD, set())
kinds = {c[1]: c[2] for c in cands}
check("B candidates: redress (a wrong she knows), debt",
      kinds.get(VICTIM) == "redress" and kinds.get(DEBTOR) == "debt"
      and ELIG not in kinds, str(kinds))
check("B ...never a minor, a prisoner or the lord's spouse (all poor, all dice under 0.05)",
      not ({MINOR, PRISONER, SPOUSE} & set(kinds)), str(kinds))
check("B ...and not the doer (nothing owed him), nor a comfortable soul",
      DOER not in kinds and not any(c[1] in _under and c[1] not in CAST for c in cands))
first, plog = quiet(petitions.daily, conn, TD)
store = petitions.open_petitions(conn)
check("B the day roll mints exactly ONE petition",
      first is not None and len(store) == 1 and store[0]["id"] == first["id"], str(store))
check("B ...it is the lowest die among the candidates (deterministic)",
      first["cid"] == min(cands, key=lambda c: (c[0], c[1]))[1], str(first))
again, _o = quiet(petitions.daily, conn, TD)
nxt, _o = quiet(petitions.daily, conn, TD + 1)
check("B ...a replay of the day, and the next day of the window, mint nothing more",
      again is None and nxt is None and len(petitions.open_petitions(conn)) == 1)
reset_store()
replay, _o = quiet(petitions.daily, conn, TD)
check("B ...and from a clean store the same day mints the SAME petition (keyed dice)",
      replay is not None and replay["id"] == first["id"] and replay["kind"] == first["kind"],
      f"{replay} vs {first}")
if first["kind"] == "redress":
    check("B ...a redress carries the deed, the doer's name and the matter's word",
          replay["deed_id"] == DEED and replay["target_cid"] == DOER
          and replay["matter"] == "a theft"
          and replay["ask"] == f"justice against Name of {DOER} for a theft", str(replay))
n3, _o = quiet(petitions.daily, conn, TD + 3)
check("B the next window may mint another (a soul with one open never doubles)",
      n3 is None or n3["cid"] != replay["cid"], str(n3))

# lapse
reset_store(petition_window=TD // 3)
LAPSER = soul("pt_lapser", gold=50)
FRESH = soul("pt_fresh", gold=50)
petitions.open_petition(conn, "advancement", LAPSER, TD - petitions.PETITION_LAPSE_DAYS, pid=pid)
petitions.open_petition(conn, "advancement", FRESH, TD - petitions.PETITION_LAPSE_DAYS + 1, pid=pid)
o0 = op(LAPSER, pid)
f0 = op(FRESH, pid)
quiet(petitions.daily, conn, TD)
ids = {p["cid"] for p in petitions.open_petitions(conn)}
check("B a petition PETITION_LAPSE_DAYS old is dropped; a day younger stands",
      LAPSER not in ids and FRESH in ids, str(ids))
check("B ...the petitioner's opinion of the lord moves PETITION_LAPSE_OPINION",
      op(LAPSER, pid) == max(-100, min(100, o0 + petitions.PETITION_LAPSE_OPINION))
      and op(FRESH, pid) == f0, f"{op(LAPSER, pid)} vs {o0}")
quiet(petitions.daily, conn, TD)
check("B ...ONCE: another pass moves nothing more", op(LAPSER, pid) == o0 + petitions.PETITION_LAPSE_OPINION)
check("B ...and no word is sent (no tiding)", not any("petition" in t for t in tidings()))
conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": FRESH})
quiet(petitions.daily, conn, TD)
check("B a petitioner who dies has his petition dropped on the day pass",
      FRESH not in {p["cid"] for p in petitions.open_petitions(conn)})
conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = false", {"c": FRESH})

# ===========================================================================
print("\n--- C: the docket ---")
# ===========================================================================
reset_store()
reset_finance()
COOK = soul("pt_cook", gold=0, roles=["Cook"])
p_pet = petitions.open_petition(conn, "advancement", ELIG, TODAY, pid=pid)
p_cook = petitions.open_petition(conn, "advancement", COOK, TODAY - 5, pid=pid)
dk = docket_by_id()
card = dk.get(p_pet["id"])
check("C the petition stands on the docket under its own id", card is not None, str(list(dk)[:6]))
due = TODAY + petitions.PETITION_LAPSE_DAYS
check("C ...line: '<name>'s petition: <ask>'",
      card["line"] == "Name of %s's petition: a place in your household" % ELIG,
      card["line"])
check("C ...lede names the soul, his role (else 'of your household') and the ask",
      card["lede"] == "Name of %s, of your household, comes to ask a place in your "
                      "household." % ELIG
      and dk[p_cook["id"]]["lede"] == "Name of pt_cook, cook, comes to ask "
                                       "a place in your household.", card["lede"])
check("C ...source 'petition', glyph scroll, label 'A petition', about the petitioner",
      card["source"] == "petition" and card["glyph"] == "scroll"
      and card["source_label"] == "A petition" and card["about"] == [ELIG], str(card))
check("C ...due = asked + PETITION_LAPSE_DAYS, raised = asked",
      card["due_day"] == due and card["raised_day"] == TODAY, str(card))
check("C ...cost of ignoring: the lapse date, and he thinks the less of you",
      card["cost_of_ignoring"] == "Unanswered, it lapses on %s, and Name of %s thinks the "
                                  "less of you." % (matters._date_words(due), ELIG),
      card["cost_of_ignoring"])
vb = verbs_of(card)
check("C ...verbs: grant (armed), refuse (armed), table, defer - and no decree",
      set(vb) >= {"grant", "refuse", "table", "defer"} and "decree" not in vb
      and vb["grant"]["armed"] and vb["refuse"]["armed"]
      and vb["grant"]["label"] == "Grant it" and vb["refuse"]["label"] == "Refuse it"
      and vb["grant"]["enabled"] and vb["refuse"]["enabled"], str(vb))
check("C ...table takes a choice (grant / refuse) like an instrument",
      vb["table"]["needs"] == ["choice"]
      and [c["id"] for c in vb["table"]["choices"]] == ["grant", "refuse"], str(vb["table"]))
check("C ...delegate is shown disabled: this is the lord's to decide",
      "delegate" in vb and not vb["delegate"]["enabled"])
mem = matters.for_members(conn, pid, [ELIG], fresh=True)
check("C for_members offers the petitioner's matter in a talk with him, grant first",
      any(x["id"] == p_pet["id"] and x["cid"] == ELIG
          and {"grant", "refuse"} <= {v["id"] for v in x["verbs"] if v["enabled"]} for x in mem),
      str(mem))
check("C ...and nothing in a talk with someone else",
      not any(x["id"] == p_pet["id"] for x in matters.for_members(conn, pid, [DOER], fresh=True)))

# ===========================================================================
print("\n--- D: the acts ---")
# ===========================================================================
reset_finance(gold_title=1000, gold_purse=0)
e0 = matters.epoch()
o0, tr0 = op(ELIG, pid), trust(ELIG, pid)
res, plog = quiet(matters.act, conn, pid, p_pet["id"], "grant")
check("D grant advancement: ok, with the tiding line", res["ok"] and res["lines"] == [
    "You granted Name of %s's petition." % ELIG], str(res))
check("D ...his regard moves: opinion +10, trust +6",
      op(ELIG, pid) == o0 + 10 and trust(ELIG, pid) == tr0 + 6,
      f"{op(ELIG, pid)} {trust(ELIG, pid)}")
check("D ...the petition is gone, the tiding written, the epoch bumped",
      not any(p["id"] == p_pet["id"] for p in petitions.open_petitions(conn))
      and "You granted Name of %s's petition." % ELIG in tidings()
      and matters.epoch() > e0)
res2, _o = quiet(matters.act, conn, pid, p_pet["id"], "grant")
check("D grant TWICE: 'already settled'",
      not res2["ok"] and res2.get("settled"), str(res2))

# an open alms petition in an old save closes quietly (no KeyError anywhere)
reset_store()
ms = matters.load_matters_state(conn)
ms["petitions"] = ms.get("petitions", []) + [{"id": "petition:old_alms:1", "kind": "alms",
                                              "cid": ELIG, "asked_day": TODAY}]
matters.save_matters_state(conn, ms)
check("D legacy alms petition is marked invalid by still_valid",
      not petitions.still_valid(conn, pid, {"id": "petition:old_alms:1", "kind": "alms", "cid": ELIG})[0])
check("D ...and does not appear on the docket",
      not any(x["id"] == "petition:old_alms:1" for x in matters.docket(conn, pid)))
# a stale chip answers through petitions.answer (the docket never lists it, so
# matters.act refuses it before the petition is reached)
res_old, _o = quiet(petitions.answer, conn, pid, "petition:old_alms:1", "grant")
check("D ...answering it drops it quietly with 'already settled'",
      not res_old["ok"] and res_old.get("reason") == "That petition is already settled."
      and not any(p.get("id") == "petition:old_alms:1" for p in petitions.open_petitions(conn)))
# ...and one nobody answers is dropped by the next day pass
reset_store()
ms = matters.load_matters_state(conn)
ms["petitions"] = ms.get("petitions", []) + [{"id": "petition:old_alms:2", "kind": "alms",
                                              "cid": ELIG, "asked_day": TODAY}]
matters.save_matters_state(conn, ms)
quiet(petitions.daily, conn, TODAY)
check("D ...an unanswered one is dropped by the day pass",
      not any(p.get("id") == "petition:old_alms:2" for p in petitions.open_petitions(conn)))

# refuse
reset_finance()
reset_store()
p_ref = petitions.open_petition(conn, "advancement", ELIG, TODAY, pid=pid)
who = p_ref["cid"]
o0 = op(who, pid)
res, _o = quiet(matters.act, conn, pid, p_ref["id"], "refuse")
check("D refuse: ok, 'You refused ...', opinion -6, petition gone",
      res["ok"] and res["lines"] == ["You refused Name of %s's petition." % who]
      and op(who, pid) == o0 - 6
      and petitions.petition_by_id(conn, p_ref["id"]) is None
      and "You refused Name of %s's petition." % who in tidings(), str(res))
res2, _o = quiet(matters.act, conn, pid, p_ref["id"], "refuse")
check("D refuse twice: settled", not res2["ok"] and res2.get("settled"), str(res2))

# redress: presses the deed
reset_store()
reset_finance()
p_red = petitions.open_petition(conn, "redress", VICTIM, TODAY, pid=pid, deed_id=DEED,
                                target_cid=DOER, target_name="Name of %s" % DOER,
                                matter="a theft")
check("D a redress petition's ask names the doer and the matter",
      p_red["ask"] == "justice against Name of %s for a theft" % DOER, p_red["ask"])
o0, tr0 = op(VICTIM, pid), trust(VICTIM, pid)
res, _o = quiet(matters.act, conn, pid, p_red["id"], "grant")
case = rows("MATCH (k:CaseNode) WHERE k.deed_id = $d RETURN k.id, k.state, k.accuser_id",
            {"d": DEED})
check("D grant redress: the lord PRESSES the deed (deeds.press, he is the accuser)",
      res["ok"] and case and case[0][1] in ("accused", "bound_over")
      and case[0][2] == pid, f"{res} {case}")
check("D ...regard: opinion +10, trust +6",
      op(VICTIM, pid) == o0 + 10 and trust(VICTIM, pid) == tr0 + 6)
reset_store()
p_red2 = petitions.open_petition(conn, "redress", VICTIM, TODAY, pid=pid, deed_id=DEED,
                                 target_cid=DOER, target_name="D", matter="a theft")
check("D a wrong already before the court is no petition: not on the docket",
      p_red2["id"] not in docket_by_id())
res, _o = quiet(matters.act, conn, pid, p_red2["id"], "grant")
check("D ...and granting it is refused as settled", not res["ok"] and res.get("settled"))

# debt: respite has no due day to push
reset_store()
p_debt = petitions.open_petition(conn, "debt", DEBTOR, TODAY, pid=pid)
o0 = op(DEBTOR, pid)
res, plog = quiet(matters.act, conn, pid, p_debt["id"], "grant")
edge = rows("MATCH (a:Character {id: $a})-[r:OWES_DEBT]->(b:Character {id: $b}) "
            "RETURN r.pence, r.opened_day", {"a": DEBTOR, "b": pid})
rsp = (matters.load_matters_state(conn).get("debt_respite") or {}).get(DEBTOR) or {}
check("D grant debt: opinion +12; the respite is recorded (to the lord, 90 days) and the debt stands",
      res["ok"] and op(DEBTOR, pid) == o0 + 12 and edge and edge[0][0] == 240
      and rsp.get("to") == pid and int(rsp.get("until") or 0) == TODAY + 90, f"{res} {edge} {rsp}")
from db import justice_engine as _je  # noqa: E402
_gold_snap = rows("MATCH (c:Character) WHERE c.id IN $c RETURN c.id, c.gold", {"c": [DEBTOR, pid]})
_tgold_snap = rows("MATCH (t:TitleNode) RETURN t.id, t.gold")
conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 5000", {"c": DEBTOR})
_d1 = datetime.date.fromordinal(TODAY + 30).replace(day=1).toordinal()
_je._service_debts(conn, _d1, [])
_e1 = rows("MATCH (a:Character {id: $a})-[r:OWES_DEBT]->(b:Character {id: $b}) RETURN r.pence",
           {"a": DEBTOR, "b": pid})
_d2 = datetime.date.fromordinal(TODAY + 120).replace(day=1).toordinal()
_je._service_debts(conn, _d2, [])
_e2 = rows("MATCH (a:Character {id: $a})-[r:OWES_DEBT]->(b:Character {id: $b}) RETURN r.pence",
           {"a": DEBTOR, "b": pid})
check("D ...the month's servicing takes nothing within the respite, and collects after it",
      _e1 and _e1[0][0] == 240 and not _e2, f"{_e1} {_e2}")
conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
             "CREATE (a)-[:OWES_DEBT {pence: 240, case_id: 'pt_case_1', kind: 'wite', opened_day: $d}]->(b)",
             {"a": DEBTOR, "b": pid, "d": TD - 20})
for _c, _g in _gold_snap:
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g", {"c": _c, "g": _g})
for _t, _g in _tgold_snap:
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = $g", {"t": _t, "g": _g})
# the debt paid elsewhere: the petition is no longer on the docket
reset_store()
p_debt2 = petitions.open_petition(conn, "debt", DEBTOR, TODAY, pid=pid)
conn.execute("MATCH (a:Character {id: $a})-[r:OWES_DEBT]->(b:Character {id: $b}) DELETE r",
             {"a": DEBTOR, "b": pid})
check("D a debt paid in the meantime: the petition drops off the docket",
      p_debt2["id"] not in docket_by_id())
# the dead
reset_store()
p_dead = petitions.open_petition(conn, "advancement", ELIG, TODAY, pid=pid)
conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": ELIG})
check("D a petitioner who has died is dropped on read", p_dead["id"] not in docket_by_id())
res, _o = quiet(matters.act, conn, pid, p_dead["id"], "grant")
check("D ...and cannot be granted", not res["ok"])
conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = false", {"c": ELIG})
# defer: the clock still runs
reset_store()
p_def = petitions.open_petition(conn, "advancement", ELIG, TODAY - 3, pid=pid)
res, _o = quiet(matters.act, conn, pid, p_def["id"], "defer")
card = docket_by_id()[p_def["id"]]
check("D defer: set aside with its lapse date still on the card (the clock does not stop)",
      res["ok"] and card["band"] == "set_aside"
      and card["due_day"] == TODAY - 3 + petitions.PETITION_LAPSE_DAYS
      and petitions.petition_by_id(conn, p_def["id"]) is not None, str(card["band"]))

# ===========================================================================
print("\n--- E: the council ---")
# ===========================================================================
reset_store()
reset_finance()
st = fe._load_state(conn)
st.pop("agenda", None)
fe._save_state(conn, st)
p_cn = petitions.open_petition(conn, "advancement", ELIG, TODAY, pid=pid)
res_nc, _o = quiet(matters.act, conn, pid, p_cn["id"], "table", {})
res_bad, _o = quiet(matters.act, conn, pid, p_cn["id"], "table", {"choice": "hang"})
check("E table with no choice, or a wrong one, is refused and files nothing",
      not res_nc["ok"] and res_nc.get("needs") == ["choice"] and not res_bad["ok"]
      and not agenda_ids(), str((res_nc, res_bad)))
res, _o = quiet(matters.act, conn, pid, p_cn["id"], "table", {"choice": "grant"})
ag = matters.agenda(conn, TID)
check("E table WITH a choice files an answer_petition carrying it, under the petition's id",
      res["ok"] and ag and ag[0]["kind"] == "answer_petition"
      and ag[0]["matter_id"] == p_cn["id"] and ag[0]["args"]["choice"] == "grant"
      and ag[0]["args"]["petition_id"] == p_cn["id"]
      and ag[0]["args"]["name"] == "Name of %s" % ELIG, str(ag))
res_dup, _o = quiet(matters.act, conn, pid, p_cn["id"], "table", {"choice": "refuse"})
check("E ...and tabling it TWICE is refused (one petition, one agenda line)",
      not res_dup["ok"] and len(matters.agenda(conn, TID)) == 1, str(res_dup))
card = docket_by_id()[p_cn["id"]]
check("E ...the card is tabled (one id, one card)", card["tabled"] and len([
    1 for x in matters.docket(conn, pid) if x["id"] == p_cn["id"]]) == 1)
o0 = op(ELIG, pid)
spec = {"kind": "answer_petition", "args": dict(ag[0]["args"])}
res_c, _o = quiet(cdiv.settle_fiscal_ex, conn, pid, TID, spec, True, "council")
check("E the council's door carries it: settle_fiscal_ex applies the grant through "
      "apply_decision and the agenda is popped",
      res_c["ok"] and op(ELIG, pid) == o0 + 10 and not agenda_ids()
      and petitions.petition_by_id(conn, p_cn["id"]) is None,
      f"{res_c} opinion={op(ELIG, pid)} want={o0 + 10} agenda={agenda_ids()}")
res_c2, _o = quiet(cdiv.settle_fiscal_ex, conn, pid, TID, spec, True, "council")
check("E ...carried twice applies nothing twice (the petition is gone: 'could not be done')",
      not res_c2["ok"] and op(ELIG, pid) == o0 + 10, str(res_c2))
res_r, _o = quiet(fsw.apply_decision, conn, fe, pid, TID,
                  {"kind": "answer_petition", "args": {"petition_id": "petition:nobody:1",
                                                       "choice": "refuse"}}, "council")
check("E answer_petition of a petition that is not there is refused with a reason",
      not res_r.get("ok") and res_r.get("reason"), str(res_r))
check("E proposal_line, verbatim, and its defaults",
      fmat.proposal_line({"kind": "answer_petition",
                          "args": {"name": "Edda", "ask": "a place in your household"}}, {})
      == "Edda's petition for a place in the lord's household: to grant it"
      and fmat.proposal_line({"kind": "answer_petition", "args": {"choice": "refuse"}}, {})
      == "a petitioner's petition for a favour: to refuse it")
check("E table_facts, verbatim: who the petitioner is, and the role",
      cdiv.table_facts(conn, {"kind": "answer_petition",
                              "args": {"name": "Edda", "role": "cook"}})
      == "The petitioner is Edda, cook."
      and cdiv.table_facts(conn, {"kind": "answer_petition", "args": {"name": "Edda"}})
      == "The petitioner is Edda, of your household."
      and cdiv.table_facts(conn, {"kind": "answer_petition", "args": {}}) == "")
check("E MOTION_SEAT is the steward, and the kind is in MOTION_KINDS",
      cdiv.MOTION_SEAT.get("answer_petition") == "steward"
      and "answer_petition" in fsw.MOTION_KINDS)
check("E matter_id_for names the petition's own id",
      matters.matter_id_for("answer_petition", {"petition_id": "petition:x:9"}) == "petition:x:9")
# a lapsed petition leaves the agenda, with a note, when the docket next WRITES
reset_store(petition_window=TD // 3)
p_lp = petitions.open_petition(conn, "advancement", ELIG, TD - petitions.PETITION_LAPSE_DAYS, pid=pid)
res, _o = quiet(matters.act, conn, pid, p_lp["id"], "table", {"choice": "grant"})
check("E (a petition on its last day is tabled)", res["ok"] and p_lp["id"] in agenda_ids(), str(res))
quiet(petitions.daily, conn, TD)
dk, notes, _ctx = matters.build(conn, pid, write=True)
check("E a lapsed petition that was on the agenda leaves it: 'settled elsewhere'",
      p_lp["id"] not in agenda_ids() and not any(x["id"] == p_lp["id"] for x in dk)
      and any("settled elsewhere" in n for n in notes), str(notes))

# ===========================================================================
print("\n--- F: the chip ---")
# ===========================================================================
reset_store()
reset_finance()
player = {"id": pid, "name": "The Lord", "roles": ["Player"]}


def set_talk(*cids):
    m.active_parley_members.clear()
    for c in cids:
        m.active_parley_members.add(c)


def chip(tokens, npcs_):
    out = {}
    _a, _c, verdicts = m._deed_chips(
        conn, player, [{"id": c, "name": n} for c, n in npcs_], tokens, "",
        NOW_MIN, out=out)
    return out, verdicts


p_ch = petitions.open_petition(conn, "advancement", ELIG, TODAY, pid=pid)
set_talk(ELIG, DOER)
npcs = [(ELIG, "the petitioner")]
o0 = op(ELIG, pid)
(out, vv), plog = quiet(chip, [{"verb": "matter", "matter_id": p_ch["id"],
                                "matter_verb": "grant", "target_cid": ELIG}], npcs)
check("F a grant chip grants through matters.act: the fixed done line, regard moved",
      len(vv) == 1 and vv[0]["outcome"] == "done" and vv[0]["line"] == "*You grant the petition.*"
      and op(ELIG, pid) == o0 + 10, f"{vv} opinion={op(ELIG, pid)} want={o0 + 10}")
mt = out.get("matter") or {}
check("F ...out['matter'] carries the verb and the petition's ask",
      mt.get("verb") == "grant" and mt.get("cid") == ELIG
      and mt.get("ask") == "a place in your household", str(mt))
own, others = m._matter_carry_notes(mt)
ask = "a place in your household"
third = "a place in the lord's household"
check("F ...the carried notes, VERBATIM, in the third person: petitioner / every other member",
      own == f"The lord has granted your petition for {third}."
      and others == f"The lord has granted {mt.get('name')}'s petition for {third}.",
      f"{own!r} {others!r}")
(out2, vv2), _o = quiet(chip, [{"verb": "matter", "matter_id": p_ch["id"],
                                "matter_verb": "grant", "target_cid": ELIG}], npcs)
check("F the same chip a second time is refused: already settled",
      vv2 and vv2[0]["outcome"] == "impossible"
      and vv2[0]["line"] == "*That matter is already settled.*" and op(ELIG, pid) == o0 + 10
      and "matter" not in out2, str(vv2))
p_ch2 = petitions.open_petition(conn, "advancement", COOK, TODAY, pid=pid)
set_talk(COOK, ELIG)
o0 = op(COOK, pid)
(out3, vv3), _o = quiet(chip, [{"verb": "matter", "matter_id": p_ch2["id"],
                                "matter_verb": "refuse", "target_cid": COOK}],
                        [(COOK, "the cook")])
mt3 = out3.get("matter") or {}
own, others = m._matter_carry_notes(mt3)
ask2 = "a place in the lord's household"
check("F a refuse chip refuses: the fixed line, opinion -6, and the refuse notes verbatim",
      vv3 and vv3[0]["line"] == "*You refuse the petition.*" and op(COOK, pid) == o0 - 6
      and own == f"The lord has refused your petition for {ask2}."
      and others == f"The lord has refused {mt3.get('name')}'s petition for {ask2}.",
      f"{vv3} {own!r} {others!r}")
src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "main.py"),
           encoding="utf-8").read()
check("F the done lines are wired in the token branch",
      '"grant": "You grant the petition."' in src and '"refuse": "You refuse the petition."' in src)
m.active_parley_members.clear()

# ===========================================================================
print("\n--- R: rest, and the lord abroad ---")
# ===========================================================================
reset_store()
reset_finance()
p_r = petitions.open_petition(conn, "advancement", ELIG, TODAY, pid=pid)
quiet(matters.act, conn, pid, p_r["id"], "grant")
rest_map = matters.load_matters_state(conn)["petition_rest"]
check("R a soul answered rests PETITION_REST_DAYS from asking again",
      rest_map.get(ELIG) == TODAY + petitions.PETITION_REST_DAYS, str(rest_map))
again, plog = quiet(petitions.open_petition, conn, "advancement", ELIG, TODAY + 1, pid=pid)
check("R ...he cannot be minted again inside it (printed), the Span's roll too",
      again is None and any("resting" in ln for ln in plog), str(plog))
cands, _o = quiet(petitions._candidates, conn, pid, TD, set(petitions._rest_map(conn, TD)))
check("R ...and the day roll leaves him out", ELIG not in {c[1] for c in cands})
later = petitions.open_petition(conn, "advancement", ELIG,
                                TODAY + petitions.PETITION_REST_DAYS + 1, pid=pid)
check("R ...the rest ends: after it he may ask again", later is not None)
reset_store()
p_d2 = petitions.open_petition(conn, "debt", DEBTOR, TODAY, pid=pid)
conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
             "CREATE (a)-[:OWES_DEBT {pence: 240, case_id: 'pt_case_2', kind: 'wite', "
             "opened_day: $d}]->(b)", {"a": DEBTOR, "b": pid, "d": TD - 20})
quiet(matters.act, conn, pid, p_d2["id"], "grant")
check("R a granted debt rests for its respite_days (90) - no farming regard from one debt",
      matters.load_matters_state(conn)["petition_rest"].get(DEBTOR) == TODAY + 90,
      str(matters.load_matters_state(conn)["petition_rest"]))
reset_store()
LAP2 = soul("pt_lap2", gold=50)
petitions.open_petition(conn, "advancement", LAP2, TD - petitions.PETITION_LAPSE_DAYS, pid=pid)
win = matters.load_matters_state(conn)
win["petition_window"] = TD // 3
matters.save_matters_state(conn, win)
quiet(petitions.daily, conn, TD)
check("R a lapse rests him too",
      matters.load_matters_state(conn)["petition_rest"].get(LAP2) == TD + petitions.PETITION_REST_DAYS)
# the lord is abroad: nothing is rolled (he would come home to petitions that lapsed unseen)
reset_store()
from db import word as _word_abroad
# the guard reads where he STANDS (word.lord_place), not his bed's roof (11-05 lord-abroad)
real_place = _word_abroad.lord_place
_word_abroad.lord_place = lambda c, cid_, locations=None: "loc_far_away" if cid_ == pid else real_place(c, cid_, locations)
try:
    away, plog = quiet(petitions.daily, conn, TD)
finally:
    _word_abroad.lord_place = real_place
check("R the lord abroad: no petition is rolled (and the pass says why)",
      away is None and not petitions.open_petitions(conn)
      and any("away from his hall" in ln for ln in plog), str(plog))
home, _o = quiet(petitions.daily, conn, TD)
check("R ...and the same day with him home rolls as before", home is not None)

# ===========================================================================
print("\n--- G: the approach ---")
# CONTRACT CHANGE (opening pace, user 11-24; deliberate): on the world's first days no petitioner
# walks up before day 2, 09:00, then one visit a day (opening_pace_probe). This section is about
# the approach itself: the pace gate stands open here.
from db import opening_pace as _op  # noqa: E402
_gate0 = _op.gate
_op.gate = lambda *a, **k: True
# ===========================================================================
reset_store()
reset_finance()
locs = m.character_locations
lord_room = ROOMS[1]
locs[pid] = lord_room
locs[ELIG] = ROOMS[0]
locs[COOK] = ROOMS[0]
lord_place = post_engine.place_of_char(conn, pid)
her_place = post_engine.place_of_char(conn, ELIG)
check("G (the lord and the petitioner are under one roof)", lord_place == her_place,
      f"{lord_place} vs {her_place}")
calls = []
verdict = ["seek_player"]
real_stage = ie._stage_arrival


def fake_stage(c, ctx, decision, locations, player_id, events_out, room, cordial, now_min,
               ttl_s=None):
    calls.append({"cid": ctx["cid"], "decision": decision, "room": room, "cordial": cordial,
                  "now_min": now_min})
    return verdict[0]


ie._stage_arrival = fake_stage
try:
    p_ap = petitions.open_petition(conn, "advancement", ELIG, TODAY, pid=pid)
    p_ap2 = petitions.open_petition(conn, "advancement", COOK, TODAY, pid=pid)
    t0 = NOW_MIN
    r1, plog = quiet(petitions.pass_, conn, [], t0)
    check("G the pass stages ONE petitioner (never two in a pulse), oldest first",
          r1 is True and len(calls) == 1 and calls[0]["cid"] in (ELIG, COOK), str(calls))
    d = calls[0]["decision"]
    pet = next(p for p in petitions.open_petitions(conn) if p["cid"] == calls[0]["cid"])
    check("G ...with the kind's `why` filled, the petition flag, urgent False, cordial True",
          d["why"] == petitions.fill(petitions.PETITION_KINDS[pet["kind"]]["why"], pet)
          and d["flags"] == {"petition": {"id": pet["id"], "kind": pet["kind"]}}
          and d["urgent"] is False and calls[0]["cordial"] is True
          and calls[0]["room"] == lord_room, str(d))
    check("G ...the advancement why is the table's, verbatim",
          petitions.fill(petitions.PETITION_KINDS["advancement"]["why"],
                         {"name": "Edda"})
          == "Edda comes to ask to be remembered for a place in your household")
    check("G ...and it is marked staged once it LANDED", pet["staged"] is True)
    r2, _o = quiet(petitions.pass_, conn, [], t0 + 5)
    check("G the next pulse stages the OTHER one, then nobody (each once)",
          r2 is True and len(calls) == 2 and calls[1]["cid"] != calls[0]["cid"])
    r3, _o = quiet(petitions.pass_, conn, [], t0 + 10)
    check("G ...nothing staged twice", r3 is False and len(calls) == 2)

    # a staging that fizzles is retried only after RETRY_MIN
    reset_store()
    del calls[:]
    petitions.open_petition(conn, "advancement", ELIG, TODAY, pid=pid)
    locs[ELIG] = ROOMS[0]
    verdict[0] = "seek:waits"
    r, _o = quiet(petitions.pass_, conn, [], t0)
    fz = petitions.open_petitions(conn)[0]
    check("G a fizzled staging is NOT marked staged; its attempt is stamped",
          r is False and fz["staged"] is False and fz["staged_min"] == t0 and len(calls) == 1)
    check("G ...and the soul goes back where he stood (the placement was the arrival)",
          locs[ELIG] == ROOMS[0], str(locs[ELIG]))
    quiet(petitions.pass_, conn, [], t0 + petitions.RETRY_MIN - 1)
    check("G ...no retry inside RETRY_MIN", len(calls) == 1)
    verdict[0] = "seek_player"
    r, _o = quiet(petitions.pass_, conn, [], t0 + petitions.RETRY_MIN)
    check("G ...retried after it; staged once it lands",
          r is True and len(calls) == 2 and petitions.open_petitions(conn)[0]["staged"] is True)

    # the lord is busy
    reset_store()
    del calls[:]
    petitions.open_petition(conn, "advancement", ELIG, TODAY, pid=pid)
    real_fs, real_ml, real_act = ps.formal_state, ps.multi_live, pt.active
    ps.formal_state = lambda: {"live": True}
    quiet(petitions.pass_, conn, [], t0)
    ps.formal_state = real_fs
    ps.multi_live = lambda *a, **k: True
    quiet(petitions.pass_, conn, [], t0)
    ps.multi_live = real_ml
    pt.active = lambda c: {"kind": "dice"}
    quiet(petitions.pass_, conn, [], t0)
    pt.active = real_act
    check("G never in a sitting, a circle of talk or a pastime (nothing staged, nothing stamped)",
          not calls and petitions.open_petitions(conn)[0]["staged_min"] == 0)
    # a ONE-ON-ONE talk too (bug inbox 10-21 eve): _stage_arrival would answer it
    # with the open-room ask ("seek:door"), and _stage would put her back where
    # she stood while the ask stayed live for the room she left
    real_busy = ps.player_parley_busy
    ps.player_parley_busy = lambda: True
    quiet(petitions.pass_, conn, [], t0)
    ps.player_parley_busy = real_busy
    check("G ...nor while he is in a one-on-one talk (nothing staged, nothing stamped)",
          not calls and petitions.open_petitions(conn)[0]["staged_min"] == 0)
    locs[pid] = "loc_not_this_fort"
    quiet(petitions.pass_, conn, [], t0)
    check("G ...nor while he stands away from his fort", not calls)
    locs[pid] = FORT
    quiet(petitions.pass_, conn, [], t0)
    locs[pid] = lord_room
    check("G ...on his fort's grounds a petitioner walks up to him (P3.5)",
          len(calls) == 1 and calls[0]["room"] == FORT, str(calls))
    reset_store()
    del calls[:]
    petitions.open_petition(conn, "advancement", ELIG, TODAY, pid=pid)
    locs.pop(ELIG, None)
    quiet(petitions.pass_, conn, [], t0)
    locs[ELIG] = ROOMS[0]
    check("G ...nor for a petitioner the world cannot place", not calls)
    quiet(petitions.pass_, conn, [], t0)
    check("G ...and when the lord is free again he is staged", len(calls) == 1)
finally:
    ie._stage_arrival = real_stage

# ===========================================================================
print("\n--- W: Argon wave 3 ---")
# ===========================================================================
from db import needs as _needs  # noqa: E402

# (1) nobody lapses and nobody rolls while a Span is stepping
reset_store(petition_window=TD // 3 - 1)
LAPSE_W = soul("pt_lapse_w", gold=50)
petitions.open_petition(conn, "advancement", LAPSE_W, TD - petitions.PETITION_LAPSE_DAYS, pid=pid)
ow0 = op(LAPSE_W, pid)
_needs.SPAN_SUSPEND = True
try:
    rolled, _o = quiet(petitions.daily, conn, TD)
finally:
    _needs.SPAN_SUSPEND = False
check("W a day pass inside a Span rolls nothing and lapses nothing (the lord is not there to answer)",
      rolled is None and LAPSE_W in {p["cid"] for p in petitions.open_petitions(conn)}
      and op(LAPSE_W, pid) == ow0
      and int(matters.load_matters_state(conn).get("petition_window") or 0) == TD // 3 - 1)
quiet(petitions.daily, conn, TD)
check("W ...and the first real day pass after it lapses him as it always did",
      LAPSE_W not in {p["cid"] for p in petitions.open_petitions(conn)}
      and op(LAPSE_W, pid) == ow0 + petitions.PETITION_LAPSE_OPINION)

# (2) a settled petitioner no longer walks up: the staged approach is consumed
consumed = []
real_consume = ie.consume_pending_approach
ie.consume_pending_approach = lambda c, cid_: consumed.append(cid_)
try:
    reset_store()
    reset_finance(gold_title=1000, gold_purse=0)
    p_c1 = petitions.open_petition(conn, "advancement", ELIG, TODAY, pid=pid)
    quiet(petitions.answer, conn, pid, p_c1["id"], "refuse")
    check("W answering a petition consumes the petitioner's staged approach", consumed == [ELIG], str(consumed))
    del consumed[:]
    reset_store(petition_window=TD // 3)
    petitions.open_petition(conn, "advancement", LAPSE_W, TD - petitions.PETITION_LAPSE_DAYS, pid=pid)
    quiet(petitions.daily, conn, TD)
    check("W ...a lapsed petition consumes it too", consumed == [LAPSE_W], str(consumed))
    del consumed[:]
    reset_store(petition_window=TD // 3)
    petitions.open_petition(conn, "advancement", LAPSE_W, TD, pid=pid)
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": LAPSE_W})
    quiet(petitions.daily, conn, TD)
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = false", {"c": LAPSE_W})
    check("W ...and a dropped one", consumed == [LAPSE_W], str(consumed))
finally:
    ie.consume_pending_approach = real_consume

# (3) a redress is not pressed against the dead: the doer must live
reset_store()
DEED_W = deeds.record(conn, "theft", DOER, victim_id=VICTIM, place_id=FORT,
                      minute=TD * 1440 - 2900, origin="play", deed_id="deed_pt_w3")
p_red = petitions.open_petition(conn, "redress", VICTIM, TD, pid=pid, deed_id=DEED_W, target_cid=DOER,
                                matter="a theft")
ok_live, _w = petitions._redress_open(conn, DEED_W)
conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": DOER})
ok_dead, why_dead = petitions._redress_open(conn, DEED_W)
valid_dead = petitions.still_valid(conn, pid, p_red)
ans_dead = petitions.answer(conn, pid, p_red["id"], "grant") if p_red else {}
conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = false", {"c": DOER})
check("W a redress stands while the doer lives, and not once he is dead",
      p_red is not None and ok_live and not ok_dead and "dead" in why_dead, str((ok_live, ok_dead, why_dead)))
check("W ...so a grant never presses a case against the dead (the petition is dropped with the reason)",
      not valid_dead[0] and not ans_dead.get("ok") and "dead" in str(ans_dead.get("reason"))
      and not petitions.open_petitions(conn), str((valid_dead, ans_dead)))

# (4) the landing: the passes run when the Span lands, never on an intermediate day
reset_store(petition_window=TD // 3)
reset_finance()
from db import finance_elbow as _felbow  # noqa: E402
from db import span_engine as _se  # noqa: E402
_se._bind_conn(conn)
if _se.is_open(conn):
    print("skipped: a span was already open in the probe world; the landing check is not run")
else:
    pass_calls = []
    real_pp, real_fp = petitions.pass_, _felbow.pass_
    petitions.pass_ = lambda c, ev, nm: pass_calls.append(("petitions", int(nm)))
    _felbow.pass_ = lambda c, ev, nm: pass_calls.append(("elbow", int(nm)))
    try:
        LAPSE_S = soul("pt_lapse_s", gold=50)
        petitions.open_petition(conn, "advancement", LAPSE_S,
                                TODAY - petitions.PETITION_LAPSE_DAYS + 1, pid=pid)
        wk_off = {k: False for k in _se.DEFAULT_WAKES}
        beg, _o = quiet(_se.begin, conn, pid, 2, [], wk_off)
        if not beg.get("ok"):
            print(f"skipped: span begin refused ({beg.get('reason')}); the landing check is not run")
        else:
            s1, _o = quiet(_se.step, conn, pid)
            mid = list(pass_calls)
            still = LAPSE_S in {p["cid"] for p in petitions.open_petitions(conn)}
            check("W day 1 of a 2-day Span: neither the steward's nor the petitioners' pass ran, "
                  "and a petition due to lapse inside the Turning still stands",
                  not s1.get("done") and not mid and still, str((s1.get("done"), mid, still)))
            s2, _o = quiet(_se.step, conn, pid)
            check("W the landing day runs both passes, once, at the landing minute",
                  s2.get("done") and sorted(k for k, _n in pass_calls) == ["elbow", "petitions"]
                  and len({n for _k, n in pass_calls}) == 1, str((s2.get("done"), pass_calls)))
    finally:
        petitions.pass_, _felbow.pass_ = real_pp, real_fp
        if _se.is_open(conn):
            quiet(_se.stop, conn, pid)

# ===========================================================================
print("\n--- no adapter was swallowed ---")
# ===========================================================================
UNEXPECTED = [s for s in SKIPS if "respite" not in s]
check("every '[petitions]/[matters] ... skipped' print was the expected respite one",
      not UNEXPECTED, "; ".join(UNEXPECTED[:6]))
for s in sorted(set(SKIPS)):
    print("  note:", s)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
_op.gate = _gate0                      # the probe leaves the gate as it found it
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
