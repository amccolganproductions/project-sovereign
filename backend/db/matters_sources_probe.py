"""
matters_sources_probe.py - the last sources of matters (Matters epic P6b, backend).

Runs offline on a COPY of the world (no server, no model):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe matters_sources_probe

THE LAW UNDER TEST
------------------
  A  SANCTUARY     a fugitive in sanctuary on the lord's ground is a matter (line, lede, due
                   = since + 40, cost); pardon is the decree choice and needs an open case of
                   his court; none when the source is absent (clock off, off his ground,
                   nothing stands against the man); the pardon is applied and the matter
                   leaves
  B  THE HALL      a hall case's lede is built from the case's own facts (not its line over
                   again); a by-face case adds the put-offs; `hear` stays
  C  REPORTED DEED a deed the lord saw / was told of, unpressed, no case: the journal's
                   sentence, the lede, no lapse; none when pressed, absolved, old, the doer
                   dead or himself, or a case stands; press from the docket creates the case
                   and the matter leaves; pressed twice is 'already settled'
  D  THE FEUD      a running feud aimed at the lord that has REACHED him; none when unknown,
                   over, or aimed elsewhere; settle_feud resolves the thread, cancels its
                   unstaged beats and moves the feuder's regard once; commanded twice is
                   refused
  E  SUCCESSION    a legitimised child with a trueborn sibling and no ruling is a matter;
                   'beaufort' ranks the child behind every trueborn sibling (HEIR_TO too) and
                   wrongs the child; 'full' wrongs the eldest trueborn sibling; the clause is
                   ruled once; a dead child drops the matter; the clause survives the state
                   round-trip
  F  FIVE PARTS    settle_feud and succession_clause each have MOTION_KINDS, an apply branch,
                   proposal_line, table_facts and MOTION_SEAT (VERBATIM); each goes through
                   apply_decision, the table and the parley's chip group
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
import finance_api  # noqa: E402
import justice_api  # noqa: E402

from db import council_division as cdiv  # noqa: E402
from db import council_engine as ce  # noqa: E402
from db import crime_actions as ca  # noqa: E402
from db import death_engine  # noqa: E402
from db import deeds  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import finance_engine as fe  # noqa: E402
from db import finance_matters as fmat  # noqa: E402
from db import finance_sweep as fsw  # noqa: E402
from db import justice_engine as je  # noqa: E402
from db import matters  # noqa: E402
from db import name_knowledge as nk  # noqa: E402
from db import probe_harness  # noqa: E402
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
    SKIPS.extend(ln for ln in lines if "skipped" in ln and "[matters]" in ln)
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
PLACES, COUNTIES = justice_api._player_counties(pid)
if not PLACES or not COUNTIES:
    print("SKIP: the lord holds no ground the court can read")
    sys.exit(0)
FORT = PLACES[0]
COUNTY = COUNTIES[0]
SPOTS = set(PLACES) | set(COUNTIES)

TODAY = matters._today(conn)
NOW_MIN = TODAY * 1440 + 600
GAME_YEAR = datetime.date.fromordinal(TODAY).year
TODAY_DATE = datetime.date.fromordinal(TODAY)


def soul(cid, age=30, gender="Male", noble=False):
    insert_placeholder_char(conn, cid, f"Name of {cid}",
                            datetime.date(GAME_YEAR - age, 3, 3), gender,
                            is_noble=noble, roles=["Resident"])
    return cid


def place(cid, node):
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                 "CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": node})


def know_name(cid):
    nk.ensure_knows_name(conn, pid, cid, "play", NOW_MIN)


def name_of(cid):
    return rows("MATCH (c:Character {id: $c}) RETURN c.name", {"c": cid})[0][0]


def op(a, b):
    r = rows("MATCH (x:Character {id: $a})-[o:OPINION_OF]->(y:Character {id: $b}) "
             "RETURN o.score", {"a": a, "b": b})
    return int(r[0][0] or 0) if r else 0


def docket():
    dk, lines = quiet(matters.docket, conn, pid)
    return {x["id"]: x for x in dk}


def verbs_of(card):
    return {v["id"]: v for v in card["verbs"]}


def reset_agenda():
    st = fe._load_state(conn)
    for k in ("agenda", "proposal", "tidings", "decisions"):
        st.pop(k, None)
    fe._save_state(conn, st)
    matters.save_matters_state(conn, {"deferred": {}, "petitions": []})
    matters.bump_epoch()


def agenda_ids():
    return [x["matter_id"] for x in matters.agenda(conn, TID)]


def act(mid, verb, **args):
    r, _l = quiet(matters.act, conn, pid, mid, verb, args)
    matters.bump_epoch()
    return r


reset_agenda()
check("0 the default matters_state carries no 'clauses' key until one is ruled",
      "clauses" not in matters.load_matters_state(conn))

# ===========================================================================
print("\n--- A: sanctuary ---")
# ===========================================================================
SANC = soul("ms_sanc")
know_name(SANC)
place(SANC, FORT)
VICT = soul("ms_vict")
SINCE = TODAY - 3
conn.execute("MATCH (c:Character {id: $c}) SET c.sanctuary_since_day = $d", {"c": SANC, "d": SINCE})
dk = docket()
check("A nothing stands against the fugitive: no card (his clock is about to end)",
      f"sanctuary:{SANC}" not in dk)
CASE_S = je.mint_case(conn, "ms_sanc_1", "theft", SANC, accuser_id=VICT, victim_id=VICT,
                      fort_id=FORT, county_id=COUNTY, minted_minute=NOW_MIN - 3000,
                      state="accused", court="hall")
dk = docket()
card = dk.get(f"sanctuary:{SANC}")
check("A a fugitive in sanctuary with a case standing is a matter", card is not None)
if card is None:
    print("SKIP: no sanctuary card; the rest of A cannot run")
else:
    place_name = rows("MATCH (l:LocationNode {id: $l}) RETURN l.name", {"l": FORT})[0][0] or "the church"
    nm = name_of(SANC)
    check("A source 'justice', glyph 'scales', label 'Your court'",
          card["source"] == "justice" and card["glyph"] == "scales"
          and card["source_label"] == "Your court", str((card["source"], card["glyph"], card["source_label"])))
    check("A the line VERBATIM", card["line"] == f"{nm} in sanctuary at {place_name}", card["line"])
    check("A the lede VERBATIM",
          card["lede"] == f"{nm} has taken sanctuary at {place_name}; the hue halts while they stay.",
          card["lede"])
    check("A due = since + 40 and the cost VERBATIM",
          card["due_day"] == SINCE + 40 and card["cost_of_ignoring"]
          == "On the fortieth day they abjure the realm and go free of your court.",
          f"{card['due_day']} {card['cost_of_ignoring']}")
    check("A about the fugitive", card["about"] == [SANC])
    vs = verbs_of(card)
    check("A verbs: decree (choice pardon, armed), table, defer",
          vs["decree"]["enabled"] and [c["id"] for c in vs["decree"]["choices"]] == ["pardon"]
          and vs["decree"].get("armed") and vs["table"]["enabled"] and vs["defer"]["enabled"],
          str(vs))
    check("A the table motion is pardon_case on the standing case",
          (card["motion"] or {}).get("kind") == "pardon_case"
          and card["motion"]["args"]["case_id"] == CASE_S, str(card["motion"]))
    # ---- the table path: one id, once
    r = act(f"sanctuary:{SANC}", "table")
    check("A table puts the pardon to the council under the matter's own id",
          r["ok"] and agenda_ids() == [f"sanctuary:{SANC}"], str((r, agenda_ids())))
    r = act(f"sanctuary:{SANC}", "table")
    check("A ...and a second table is refused (already there)", not r["ok"], str(r))
    check("A ...the docket shows it tabled", docket()[f"sanctuary:{SANC}"]["tabled"])
    # ---- the decree: the pardon applies and the matter leaves
    r = act(f"sanctuary:{SANC}", "decree")
    check("A decree without a choice asks for one", not r["ok"] and r.get("needs") == ["choice"], str(r))
    ca._hue[SANC] = {"until": NOW_MIN + 5000, "fort": FORT, "event_id": "ms_hue", "raised_by": VICT}
    r = act(f"sanctuary:{SANC}", "decree", choice="pardon")
    kase = je.case_of(conn, CASE_S)
    check("A pardon is APPLIED: the case is settled with the pardon doom",
          r["ok"] and kase["state"] == "settled"
          and ((kase.get("detail_obj") or {}).get("doom") or {}).get("kind") == "pardon", str((r, kase["state"])))
    check("A ...the matter leaves and the tabled item with it",
          f"sanctuary:{SANC}" not in docket() and not agenda_ids())
    r = act(f"sanctuary:{SANC}", "decree", choice="pardon")
    check("A ...pardoning twice finds it settled", not r["ok"] and r.get("settled"), str(r))
    check("A (Argon W3) a pardon ends the cry against him and, nothing else standing, his sanctuary clock",
          SANC not in ca._hue and ca.sanctuary_since(conn, SANC) == 0,
          str((SANC in ca._hue, ca.sanctuary_since(conn, SANC))))
    # a pardon with ANOTHER case standing against him leaves the clock running
    conn.execute("MATCH (c:Character {id: $c}) SET c.sanctuary_since_day = $d", {"c": SANC, "d": SINCE})
    CASE_S_A = je.mint_case(conn, "ms_sanc_a", "theft", SANC, accuser_id=VICT, victim_id=VICT,
                            fort_id=FORT, county_id=COUNTY, minted_minute=NOW_MIN - 2500,
                            state="accused", court="hall")
    CASE_S_B = je.mint_case(conn, "ms_sanc_b", "theft", SANC, accuser_id=VICT, victim_id=VICT,
                            fort_id=FORT, county_id=COUNTY, minted_minute=NOW_MIN - 2400,
                            state="bound_over", court="shire")
    quiet(je.apply_doom, conn, CASE_S_A, "pardon", by="lord", at_abs=NOW_MIN)
    check("A (Argon W3) a pardon with another case standing leaves the sanctuary clock running",
          ca.sanctuary_since(conn, SANC) == SINCE, str(ca.sanctuary_since(conn, SANC)))
    conn.execute("MATCH (k:CaseNode) WHERE k.id IN [$a, $b] SET k.state = 'settled'",
                 {"a": CASE_S_A, "b": CASE_S_B})
    conn.execute("MATCH (c:Character {id: $c}) SET c.sanctuary_since_day = $d", {"c": SANC, "d": SINCE})
    # ---- before the shire: no pardon to give
    CASE_S2 = je.mint_case(conn, "ms_sanc_2", "theft", SANC, accuser_id=VICT, victim_id=VICT,
                           fort_id=FORT, county_id=COUNTY, minted_minute=NOW_MIN - 2000,
                           state="bound_over", court="shire")
    card = docket().get(f"sanctuary:{SANC}")
    vs = verbs_of(card) if card else {}
    check("A a case already before the shire: the card stands, pardon DISABLED with its reason",
          card is not None and not vs["decree"]["enabled"] and vs["decree"]["why_not"]
          and not vs["table"]["enabled"] and card["motion"] is None, str(vs.get("decree")))
    r = act(f"sanctuary:{SANC}", "decree", choice="pardon")
    check("A ...and the decree is refused with that reason", not r["ok"] and r["reason"], str(r))
    # ---- absent source
    conn.execute("MATCH (k:CaseNode {id: $k}) SET k.state = 'settled'", {"k": CASE_S2})
    check("A the case settled and nothing else against him: no card",
          f"sanctuary:{SANC}" not in docket())
    conn.execute("MATCH (c:Character {id: $c}) SET c.outlawed = true", {"c": SANC})
    check("A an outlaw in sanctuary still stands before the lord (the wolf's head runs)",
          f"sanctuary:{SANC}" in docket())
    conn.execute("MATCH (c:Character {id: $c}) SET c.sanctuary_since_day = 0", {"c": SANC})
    check("A the clock off: no card", f"sanctuary:{SANC}" not in docket())
    conn.execute("MATCH (c:Character {id: $c}) SET c.outlawed = false, c.sanctuary_since_day = $d",
                 {"c": SANC, "d": SINCE})
    # a fugitive on ground the lord does not hold
    far = [r_[0] for r_ in rows("MATCH (l:LocationNode) WHERE l.type = 'Fortification' "
                                "RETURN l.id ORDER BY l.id")
           if r_[0] not in SPOTS and ca._county_up(conn, r_[0]) not in SPOTS]
    if far:
        ABROAD = soul("ms_abroad")
        place(ABROAD, far[0])
        conn.execute("MATCH (c:Character {id: $c}) SET c.sanctuary_since_day = $d", {"c": ABROAD, "d": SINCE})
        je.mint_case(conn, "ms_sanc_3", "theft", ABROAD, accuser_id=VICT, victim_id=VICT,
                     fort_id=far[0], county_id=ca._county_up(conn, far[0]),
                     minted_minute=NOW_MIN - 100, state="accused", court="hall")
        check("A a fugitive in sanctuary on another lord's ground is none of this lord's matters",
              f"sanctuary:{ABROAD}" not in docket())
    else:
        print("note: the world has no fort outside the lord's ground; the off-ground check was not run")
    conn.execute("MATCH (c:Character {id: $c}) SET c.sanctuary_since_day = 0", {"c": SANC})

# ===========================================================================
print("\n--- B: the hall case's lede, and by-face ---")
# ===========================================================================
ACC = soul("ms_acc")
know_name(ACC)
VIC2 = soul("ms_vic2")
know_name(VIC2)
HALL_MIN = NOW_MIN - 2 * 1440
# bf1104-b: a case among the next sitting's HEARD leaves the docket (no verb is his to use; it
# read as stale, report 20261104-000809). The lede checks run on READ cases, so no case is
# heard here; one heard case is checked absent at the section's end.
from db import justice_model as _jm  # noqa: E402
_HEARD_N = _jm.MOOT_HEARD_PER_SITTING
_jm.MOOT_HEARD_PER_SITTING = 0
CASE_H = je.mint_case(conn, "ms_hall_1", "theft", ACC, accuser_id=VIC2, victim_id=VIC2,
                      fort_id=FORT, county_id=COUNTY, minted_minute=HALL_MIN,
                      state="accused", court="hall")
dk = docket()
card = dk.get(f"case:{CASE_H}")
check("B a hall case awaiting the moot is a matter", card is not None and card["kind"] == "hall_case",
      str(card and card["kind"]))
if card is not None:
    matter_word = justice_api.matter_of("theft")
    check("B the lede names the charge, the accused, the victim",
          f"{name_of(ACC)} stands charged with {matter_word}, against {name_of(VIC2)}." in card["lede"],
          card["lede"])
    check("B ...who brought it and when",
          f"{name_of(VIC2)} brought it on {matters._date_words(HALL_MIN // 1440)}." in card["lede"],
          card["lede"])
    check("B ...and is not the line over again",
          card["lede"] != card["line"] + "." and card["lede"] != matters._cap(card["line"]) + ".")
    check("B no by-face sentence on an ordinary case", "stranger" not in card["lede"])
    check("B the hear verb is present", "hear" in verbs_of(card))
# by face
STRANGER = soul("ms_stranger")
CASE_F = je.mint_case(conn, "ms_face_1", "theft", STRANGER, accuser_id=pid, victim_id=VIC2,
                      fort_id=FORT, county_id=COUNTY, minted_minute=HALL_MIN,
                      detail={"by_face": True, "face_put_offs": 1}, state="accused", court="hall")
card = docket().get(f"case:{CASE_F}")
check("B a by-face case is a matter", card is not None, "")
if card is not None:
    check("B the lede adds the put-offs and the lapse (VERBATIM, 1 time)",
          " The stranger has not been found; it has been put off 1 time, and lapses after "
          f"{je.FACE_PUT_OFF_MAX}." in card["lede"], card["lede"])
    check("B ...and says the lord pressed it himself", "You pressed it" in card["lede"], card["lede"])
    check("B ...the hear verb is there as for any hall case", "hear" in verbs_of(card))
    conn.execute("MATCH (k:CaseNode {id: $k}) SET k.detail = $d",
                 {"k": CASE_F, "d": json.dumps({"by_face": True, "face_put_offs": 2})})
    card = docket().get(f"case:{CASE_F}")
    check("B two put-offs read 'times'", card and "put off 2 times" in card["lede"], card and card["lede"])
    conn.execute("MATCH (k:CaseNode {id: $k}) SET k.detail = $d",
                 {"k": CASE_F, "d": json.dumps({"by_face": True, "face_put_offs": 2, "face_identified": True})})
    card = docket().get(f"case:{CASE_F}")
    check("B once the stranger is found the sentence goes", card and "stranger" not in card["lede"],
          card and card["lede"])
_jm.MOOT_HEARD_PER_SITTING = max(_HEARD_N, 1)
_heard_now = [c["id"] for c in je.moot_split(je.moot_docket(conn, COUNTY, lord_view=True))[0]]
_dk_b = docket()
check("B a case among the next sitting's HEARD is not on the docket (the Moot Roll holds it)",
      bool(_heard_now) and not any(f"case:{c}" in _dk_b for c in _heard_now), str(_heard_now))
_jm.MOOT_HEARD_PER_SITTING = _HEARD_N

# ===========================================================================
print("\n--- C: a reported deed ---")
# ===========================================================================
DOER = soul("ms_doer")
know_name(DOER)
VICT3 = soul("ms_vict3")
know_name(VICT3)
DEED_MIN = TODAY * 1440 - 3000


def make_deed(tag, via="saw", doer=DOER, minute=DEED_MIN, victim=VICT3, learn=True):
    did = deeds.record(conn, "theft", doer, victim_id=victim, place_id=FORT,
                       minute=minute, origin="play", deed_id=f"deed_ms_{tag}")
    if learn:
        deeds.learn(conn, pid, did, via, minute=minute + 30, feel=False, queue=False)
    return did


D1 = make_deed("1")
dk = docket()
card = dk.get(f"deed:{D1}")
check("C a deed the lord saw, unpressed, no case, is a matter", card is not None)
if card is not None:
    sentence = justice_api._clean_sentence(deeds.render_known(
        conn, pid, deeds.get(conn, D1), "saw", NOW_MIN, when=False,
        namer=deeds.viewer_namer(conn, pid))).strip().rstrip(".")
    check("C source justice, glyph scales, label 'What you know'",
          card["source"] == "justice" and card["glyph"] == "scales"
          and card["source_label"] == "What you know")
    check("C the line is the journal's own sentence", card["line"] == matters._cap(sentence) and sentence,
          f"{card['line']!r} vs {sentence!r}")
    # crime-flow C3: a brought crime leads with the lord's choice - "brought is not yet a case"
    check("C the lede VERBATIM (saw)", card["lede"] == "You saw it. It is not yet a case.",
          card["lede"])
    check("C due 0 (no lapse) and the cost VERBATIM",
          card["due_day"] == 0 and card["cost_of_ignoring"] == "Unpressed, it is never answered for.")
    check("C about = [doer, victim]", card["about"] == [DOER, VICT3], str(card["about"]))
    vs = verbs_of(card)
    check("C verbs: decree (choice press), table (motion press_case), defer",
          vs["decree"]["enabled"] and [c["id"] for c in vs["decree"]["choices"]] == ["press"]
          and vs["table"]["enabled"] and vs["defer"]["enabled"]
          and card["motion"]["kind"] == "press_case" and card["motion"]["args"]["deed_id"] == D1,
          str(card["motion"]))
    # told reads differently
    D2 = make_deed("2", via="told")
    c2 = docket().get(f"deed:{D2}")
    check("C a deed he was told of: 'were told of'",
          c2 is not None and c2["lede"].startswith("You were told of it."), c2 and c2["lede"])
    # the absences
    D3 = make_deed("3")
    deeds.set_pressed(conn, pid, D3)
    D4 = make_deed("4")
    deeds.set_outcome(conn, D4, "pardon", absolved=True, absolved_by="test")
    D5 = make_deed("5", minute=TODAY * 1440 - (matters.DEED_NEWS_DAYS + 5) * 1440)
    D6 = make_deed("6", via="moot")
    DEAD = soul("ms_dead_doer")
    D7 = make_deed("7", doer=DEAD)
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": DEAD})
    D8 = make_deed("8", doer=pid)
    D9 = make_deed("9")
    je.mint_case(conn, "ms_deedcase", "theft", DOER, accuser_id=VICT3, victim_id=VICT3,
                 fort_id=FORT, county_id=COUNTY, minted_minute=DEED_MIN, deed_id=D9, state="grievance")
    D10 = make_deed("10", learn=False)
    dk = docket()
    for tag, did, why in (("pressed", D3, "already pressed"), ("absolved", D4, "answered for"),
                          ("old", D5, "older than 90 days"), ("via moot", D6, "not saw/told"),
                          ("dead doer", D7, "the doer is dead"), ("his own", D8, "the doer is the lord"),
                          ("cased", D9, "a case stands"), ("unknown", D10, "he does not know it")):
        check(f"C none when {why}", f"deed:{did}" not in dk, tag)
    # ---- the parley's chip group offers it to the doer's talk
    chips = matters.for_members(conn, pid, [DOER], fresh=True)
    check("C the doer's talk offers the matter as chips",
          any(c["id"] == f"deed:{D1}" for c in chips), str([c["id"] for c in chips]))
    # ---- table then the council's carry applies press_case and settles the agenda
    r = act(f"deed:{D2}", "table")
    check("C table puts press_case to the council under the deed id",
          r["ok"] and f"deed:{D2}" in agenda_ids(), str((r, agenda_ids())))
    spec = matters.motion_of(matters.agenda(conn, TID)[0], TID)
    res, _l = quiet(cdiv.settle_fiscal_ex, conn, pid, TID, spec, True, "table")
    check("C the table's carry presses the deed (a case now stands) and leaves the agenda",
          res["ok"] and not agenda_ids()
          and bool(rows("MATCH (k:CaseNode) WHERE k.deed_id = $d RETURN k.id", {"d": D2})), str(res))
    check("C ...and the matter is gone from the docket", f"deed:{D2}" not in docket())
    # CASES C1 (4f.2): a doer already standing charged with this crime is not charged twice, a
    # second press folds into that case - close D2's, so D1's press makes its own case.
    for (_k2,) in rows("MATCH (k:CaseNode) WHERE k.deed_id = $d RETURN k.id", {"d": D2}):
        je._set_case(conn, _k2, state="settled")
    # ---- the decree: the matter leaves and a case appears
    before = rows("MATCH (k:CaseNode) WHERE k.deed_id = $d RETURN k.id", {"d": D1})
    r = act(f"deed:{D1}", "decree", choice="press")
    after = rows("MATCH (k:CaseNode) WHERE k.deed_id = $d RETURN k.id, k.state, k.accuser_id", {"d": D1})
    check("C press from the docket creates the case (the lord its accuser)",
          r["ok"] and not before and len(after) == 1 and after[0][2] == pid
          and after[0][1] in ("accused", "bound_over"), str((r, after)))
    check("C ...it is told him where it goes", r["ok"] and r["lines"] and "answer for it" in r["lines"][0],
          str(r.get("lines")))
    check("C ...the matter leaves the docket", f"deed:{D1}" not in docket())
    r = act(f"deed:{D1}", "decree", choice="press")
    check("C ...pressing twice finds it settled", not r["ok"] and r.get("settled"), str(r))
    check("C ...and still exactly one case on the deed",
          len(rows("MATCH (k:CaseNode) WHERE k.deed_id = $d RETURN k.id", {"d": D1})) == 1)
    # ---- tabled, then pressed elsewhere: settled elsewhere, with a note
    D11 = make_deed("11")
    act(f"deed:{D11}", "table")
    deeds.press(conn, pid, D11)
    notes, _l = quiet(matters.prune_agenda, conn, pid)
    check("C tabled and then pressed by the Accuse chip: the agenda drops it with a note",
          f"deed:{D11}" not in agenda_ids() and any("settled elsewhere" in n for n in notes), str(notes))
    # ---- a doer dying between table and carry
    D12 = make_deed("12")
    r = act(f"deed:{D12}", "table")
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": DOER})
    res = fsw.apply_decision(conn, fe, pid, TID, matters.motion_of(matters.agenda(conn, TID)[0], TID))
    check("C the carry refuses a doer who died meanwhile", not res.get("ok"), str(res))
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = false", {"c": DOER})
    matters.untable(conn, TID, f"deed:{D12}")

# ===========================================================================
print("\n--- D: a feud aimed at the lord ---")
# ===========================================================================
FEUDER = soul("ms_feuder")
know_name(FEUDER)
NOW_ABS = int(de.now_abs(conn))


def make_thread(th_id, subject, target, state="active", template="feud", created=None):
    created = created or TODAY_DATE
    conn.execute(
        """
        CREATE (e:EventNode {id: $id, description: $descr, type: 'drama_thread',
            fort_id: $fort, room_id: '', room_name: '',
            subject_id: $subj, target_id: $targ, thread_id: '',
            template_key: $tmpl, state: $state, juiciness: 6,
            is_public: false, abs_minute: $abs, duration_min: 0,
            created_date: $day, rumor_t0: 0, detail: $detail})
        """,
        {"id": th_id, "descr": f"arc:{template}", "fort": FORT, "subj": subject,
         "targ": target, "tmpl": template, "state": state,
         "abs": created.toordinal() * 1440 + 360, "day": created,
         "detail": json.dumps({"cast": {"a": subject, "a_name": name_of(subject),
                                        "b": target, "b_name": "the lord"},
                               "flags": {"willed": True}, "skimmed": 0})})
    return th_id


def make_beat(beat_id, th_id, subject, target, state, start, pin=False):
    conn.execute(
        """
        CREATE (e:EventNode {id: $id, description: 'beat', type: 'drama_beat',
            fort_id: $fort, room_id: '', room_name: '',
            subject_id: $subj, target_id: $targ, thread_id: $th,
            template_key: 'insult_beat', state: $state, juiciness: 6,
            is_public: true, abs_minute: $abs, duration_min: 30,
            created_date: $day, rumor_t0: 0, detail: '{}'})
        """,
        {"id": beat_id, "fort": FORT, "subj": subject, "targ": target, "th": th_id,
         "state": state, "abs": start, "day": TODAY_DATE})
    if pin:
        de._pin_rumor(conn, pid, beat_id, NOW_ABS, "eyewitness")
    return beat_id


TH1 = make_thread("ms_th_known", FEUDER, pid)
make_beat("ms_th_known_b0", TH1, FEUDER, pid, "occurred", NOW_ABS - 600, pin=True)
make_beat("ms_th_known_b1", TH1, FEUDER, pid, "scheduled", NOW_ABS + 1440)
make_beat("ms_th_known_b2", TH1, FEUDER, pid, "scheduled", NOW_ABS - 90)    # overdue, the pulse had not reached it
card = docket().get(f"feud:{TH1}")
check("D a running feud with a beat he witnessed is a matter", card is not None)
if card is not None:
    nm = name_of(FEUDER)
    check("D source 'drama', glyph 'scales', label 'Your household'",
          card["source"] == "drama" and card["glyph"] == "scales"
          and card["source_label"] == "Your household")
    check("D the line VERBATIM", card["line"] == f"{nm}'s grudge against you", card["line"])
    check("D the lede VERBATIM (the door is the only cause on record)",
          card["lede"] == f"{nm} has borne you ill will since you turned them from your door.",
          card["lede"])
    check("D due = the resolve day (4 days after the thread began)",
          card["due_day"] == TODAY + 4, str(card["due_day"]))
    check("D the cost VERBATIM", card["cost_of_ignoring"] == "Left alone, the quarrel runs its course.")
    vs = verbs_of(card)
    check("D verbs: decree (choice peace 'Command the peace', armed), table, defer",
          vs["decree"]["enabled"] and vs["decree"].get("armed")
          and [(c["id"], c["label"]) for c in vs["decree"]["choices"]] == [("peace", "Command the peace")]
          and vs["table"]["enabled"] and vs["defer"]["enabled"], str(vs))
    check("D the motion is settle_feud {thread_id, name}",
          card["motion"] == {"kind": "settle_feud", "args": {"thread_id": TH1, "name": nm}}, str(card["motion"]))
    check("D about the feuder", card["about"] == [FEUDER])
    check("D a talk with the feuder offers it",
          any(c["id"] == f"feud:{TH1}" for c in matters.for_members(conn, pid, [FEUDER], fresh=True)))
# the absences
FEUDER2 = soul("ms_feuder2")
TH2 = make_thread("ms_th_unknown", FEUDER2, pid)
make_beat("ms_th_unknown_b0", TH2, FEUDER2, pid, "occurred", NOW_ABS - 600, pin=False)
FEUDER3 = soul("ms_feuder3")
TH3 = make_thread("ms_th_over", FEUDER3, pid, state="culminated")
make_beat("ms_th_over_b0", TH3, FEUDER3, pid, "occurred", NOW_ABS - 600, pin=True)
FEUDER4 = soul("ms_feuder4")
TH4 = make_thread("ms_th_other", FEUDER4, FEUDER2)
make_beat("ms_th_other_b0", TH4, FEUDER4, FEUDER2, "occurred", NOW_ABS - 600, pin=True)
dk = docket()
check("D a feud no beat of which has reached him is not his matter yet", f"feud:{TH2}" not in dk)
check("D a feud already over is not a matter", f"feud:{TH3}" not in dk)
check("D a feud aimed at someone else is not a matter", f"feud:{TH4}" not in dk)
# ---- a wergild refused is the cause
FEUDER5 = soul("ms_feuder5")
know_name(FEUDER5)
TH5 = make_thread("ms_th_wergild", FEUDER5, pid)
make_beat("ms_th_wergild_b0", TH5, FEUDER5, pid, "occurred", NOW_ABS - 600, pin=True)
je.mint_case(conn, "ms_wergild", "murder", pid, accuser_id=FEUDER5, victim_id=VICT3,
             fort_id=FORT, county_id=COUNTY, minted_minute=NOW_MIN - 5000, state="bound_over",
             court="shire", detail={"wergild_denied": True, "kin": FEUDER5})
c5 = docket().get(f"feud:{TH5}")
check("D a feud born of a refused blood-price says so",
      c5 is not None and "since you refused them the blood-price." in c5["lede"], c5 and c5["lede"])
conn.execute("MATCH (k:CaseNode {id: 'case_ms_wergild'}) SET k.state = 'settled'")
conn.execute("MATCH (e:EventNode {id: $t}) SET e.state = 'stale'", {"t": TH5})
# ---- the table path then the act
r = act(f"feud:{TH1}", "table")
check("D table puts settle_feud to the council under the feud id",
      r["ok"] and agenda_ids() == [f"feud:{TH1}"], str((r, agenda_ids())))
r = act(f"feud:{TH1}", "decree")
check("D decree without a choice asks for one", not r["ok"] and r.get("needs") == ["choice"], str(r))
op0 = op(FEUDER, pid)
r = act(f"feud:{TH1}", "decree", choice="peace")
th = de._row_to_ev(rows(
    "MATCH (e:EventNode {id: $t}) RETURN e.id, e.template_key, e.subject_id, e.target_id, e.state, "
    "e.juiciness, e.abs_minute, e.duration_min, e.rumor_t0, e.is_public, e.room_id, e.room_name, "
    "e.detail, e.created_date, e.type", {"t": TH1})[0])
check("D the peace is commanded: the thread is resolved (flags.outcome 'lord_peace', culminated)",
      r["ok"] and th["state"] == "culminated"
      and th["detail_obj"]["flags"].get("outcome") == "lord_peace", str((r, th["state"], th["detail_obj"])))
check("D ...he is told", r["ok"] and r["lines"] and "command the peace" in r["lines"][0], str(r.get("lines")))
check("D ...the feuder's regard moved +5, once", op(FEUDER, pid) == op0 + 5, f"{op0} -> {op(FEUDER, pid)}")
check("D ...the beat not yet staged was cancelled (stale), the one that occurred left alone",
      rows("MATCH (e:EventNode {id: 'ms_th_known_b1'}) RETURN e.state")[0][0] == "stale"
      and rows("MATCH (e:EventNode {id: 'ms_th_known_b0'}) RETURN e.state")[0][0] == "occurred")
check("D (Argon W3) ...an OVERDUE scheduled beat is stale too: the peace stales every scheduled beat",
      rows("MATCH (e:EventNode {id: 'ms_th_known_b2'}) RETURN e.state")[0][0] == "stale")
check("D ...the tabled item left the agenda, the matter the docket",
      not agenda_ids() and f"feud:{TH1}" not in docket())
r = act(f"feud:{TH1}", "decree", choice="peace")
check("D commanded twice: the second is refused as settled", not r["ok"] and r.get("settled"), str(r))
res = fsw.apply_decision(conn, fe, pid, TID, {"kind": "settle_feud", "args": {"thread_id": TH1, "name": "x"}})
check("D ...even through the council's door: refused, and the regard does not move again",
      not res.get("ok") and "already settled" in str(res.get("reason")) and op(FEUDER, pid) == op0 + 5, str(res))
res = fsw.apply_decision(conn, fe, pid, TID, {"kind": "settle_feud", "args": {"thread_id": TH4, "name": "x"}})
check("D a quarrel not aimed at the lord is not his to settle", not res.get("ok"), str(res))
check("D a thread that was never there", not fsw.apply_decision(
    conn, fe, pid, TID, {"kind": "settle_feud", "args": {"thread_id": "nope", "name": "x"}}).get("ok"))
# ---- the council carries a tabled peace
TH6 = make_thread("ms_th_carried", FEUDER, pid)
make_beat("ms_th_carried_b0", TH6, FEUDER, pid, "occurred", NOW_ABS - 600, pin=True)
act(f"feud:{TH6}", "table")
spec = matters.motion_of(matters.agenda(conn, TID)[0], TID)
res, _l = quiet(cdiv.settle_fiscal_ex, conn, pid, TID, spec, True, "table")
check("D the table's carry commands the peace through the same door",
      res["ok"] and rows("MATCH (e:EventNode {id: $t}) RETURN e.state", {"t": TH6})[0][0] == "culminated"
      and not agenda_ids(), str(res))

# ===========================================================================
print("\n--- E: the succession clause ---")
# ===========================================================================
# the world's own children of the lord stand aside for the fixture
conn.execute("MATCH (p:Character {id: $p})-[:IS_PARENT_OF]->(k:Character) "
             "SET k.birth_status = 'bastard'", {"p": pid})


def child(cid, age, status="legitimate"):
    soul(cid, age=age)
    conn.execute("MATCH (p:Character {id: $p}), (k:Character {id: $k}) "
                 "CREATE (p)-[:IS_PARENT_OF]->(k)", {"p": pid, "k": cid})
    conn.execute("MATCH (k:Character {id: $k}) SET k.birth_status = $s", {"k": cid, "s": status})
    know_name(cid)
    return cid


# legitimised child only: no trueborn sibling -> nothing to decide
LEG = child("ms_leg", 14, "legitimized")
check("E a legitimised child with no trueborn sibling is no matter (nothing to decide)",
      f"succession:{LEG}" not in docket())
TRUE_OLD = child("ms_true_old", 20)
TRUE_YOUNG = child("ms_true_young", 8)
TITLE_LAW = (rows("MATCH (t:TitleNode {id: $t}) RETURN t.succession_law", {"t": TID}) or [[""]])[0][0] or ""
dk = docket()
card = dk.get(f"succession:{LEG}")
check("E a legitimised child with trueborn siblings and no ruling is a matter", card is not None)
if card is not None:
    nm = name_of(LEG)
    check("E source 'succession', glyph 'crown', label 'The succession'",
          card["source"] == "succession" and card["glyph"] == "crown"
          and card["source_label"] == "The succession")
    check("E the line VERBATIM", card["line"] == f"Whether {nm} stands in the succession", card["line"])
    check("E the lede VERBATIM",
          card["lede"] == f"{nm} is legitimised. Whether they stand by age, or behind every "
                          f"trueborn sibling, is not yet decided.", card["lede"])
    check("E due 0 and the cost VERBATIM",
          card["due_day"] == 0 and card["cost_of_ignoring"] == "Undecided, they stand by age.")
    vs = verbs_of(card)
    check("E decree (choices full 'By age', beaufort 'Behind the trueborn'), table with the same, defer",
          vs["decree"]["enabled"] and vs["decree"].get("armed")
          and [(c["id"], c["label"]) for c in vs["decree"]["choices"]]
          == [("full", "By age"), ("beaufort", "Behind the trueborn")]
          and [c["id"] for c in vs["table"]["choices"]] == ["full", "beaufort"]
          and vs["defer"]["enabled"], str(vs))
    check("E about the child", card["about"] == [LEG])
    # table with a choice -> succession_clause under the matter id
    r = act(f"succession:{LEG}", "table")
    check("E table asks which clause", not r["ok"] and r.get("needs") == ["choice"], str(r))
    r = act(f"succession:{LEG}", "table", choice="nonsense")
    check("E ...and refuses a clause the succession does not take", not r["ok"], str(r))
    r = act(f"succession:{LEG}", "table", choice="full")
    ag = matters.agenda(conn, TID)
    check("E table puts succession_clause {cid, clause, name} to the council",
          r["ok"] and len(ag) == 1 and ag[0]["kind"] == "succession_clause"
          and ag[0]["args"] == {"cid": LEG, "clause": "full", "name": nm}
          and ag[0]["matter_id"] == f"succession:{LEG}", str(ag))
    r = act(f"succession:{LEG}", "table", choice="beaufort")
    check("E ...a second table (even another clause) is refused: untable first", not r["ok"], str(r))
    check("E a talk with the child offers it",
          any(c["id"] == f"succession:{LEG}" for c in matters.for_members(conn, pid, [LEG], fresh=True)))
    matters.untable(conn, TID, f"succession:{LEG}")

    # ---- the order of the line BEFORE any ruling
    line0 = death_engine.line_of_succession(conn, pid, TITLE_LAW)
    check("E undecided, the child stands by age (between the old and the young)",
          line0[:3] == [TRUE_OLD, LEG, TRUE_YOUNG], str(line0))
    # ---- order_heirs itself: the clause key moves a child last, nothing else
    ks = death_engine._kids_of(conn, pid)
    check("E _kids_of carries no clause while none is ruled", not any(k.get("clause") for k in ks))
    ordered = death_engine.order_heirs(
        [{"cid": "a", "dob": datetime.date(1100, 1, 1), "gender": "Male", "birth_status": "legitimized",
          "clause": "beaufort"},
         {"cid": "b", "dob": datetime.date(1110, 1, 1), "gender": "Male", "birth_status": "legitimate"}], "")
    check("E order_heirs puts a Beaufort child behind the younger trueborn",
          [k["cid"] for k in ordered] == ["b", "a"], str(ordered))
    # ---- 'beaufort'
    op_leg0 = op(LEG, pid)
    op_old0 = op(TRUE_OLD, pid)
    r = act(f"succession:{LEG}", "decree")
    check("E decree without a choice asks for one", not r["ok"] and r.get("needs") == ["choice"], str(r))
    r = act(f"succession:{LEG}", "decree", choice="beaufort")
    check("E beaufort is ruled", r["ok"] and r["lines"] and "behind every trueborn sibling" in r["lines"][0],
          str(r))
    line1 = death_engine.line_of_succession(conn, pid, TITLE_LAW)
    check("E ...the line now ranks the child BEHIND every trueborn sibling",
          line1[:3] == [TRUE_OLD, TRUE_YOUNG, LEG], str(line1))
    heirs = {r_[0]: r_[1] for r_ in rows(
        "MATCH (k:Character)-[h:HEIR_TO]->(t:TitleNode {id: $t}) RETURN k.id, h.line_of_succession", {"t": TID})}
    check("E ...and so do the HEIR_TO ranks the engine reads",
          all(c in heirs for c in (TRUE_OLD, TRUE_YOUNG, LEG))
          and heirs[TRUE_OLD] < heirs[TRUE_YOUNG] < heirs[LEG], str(heirs))
    check("E ...the displaced child's opinion of the lord fell 10; the trueborn took no grievance",
          op(LEG, pid) == op_leg0 - 10 and op(TRUE_OLD, pid) == op_old0, f"{op_leg0}->{op(LEG, pid)}")
    check("E ...the clause is kept in matters_state (and survives a save/load round-trip)",
          matters.load_matters_state(conn).get("clauses") == {LEG: "beaufort"})
    ms = matters.load_matters_state(conn)
    matters.save_matters_state(conn, ms)
    check("E ...the round-trip keeps it", matters.load_matters_state(conn).get("clauses") == {LEG: "beaufort"})
    check("E ...the matter is gone (ruled once)", f"succession:{LEG}" not in docket())
    r = act(f"succession:{LEG}", "decree", choice="full")
    check("E ...ruling again finds it settled", not r["ok"] and r.get("settled"), str(r))
    res = fsw.apply_decision(conn, fe, pid, TID, {"kind": "succession_clause",
                                                  "args": {"cid": LEG, "clause": "full", "name": nm}})
    check("E ...and the council's door refuses a second ruling too",
          not res.get("ok") and "already ruled" in str(res.get("reason")), str(res))

    # ---- 'full' wrongs the eldest trueborn sibling
    LEG2 = child("ms_leg2", 15, "legitimized")
    nm2 = name_of(LEG2)
    # (Argon W3) the grievance falls on who the child actually DISPLACES: the first
    # trueborn sibling ranking BEHIND him (here the young one, not the elder who
    # stays ahead of him), and that sibling's living mother
    MOTHER_Y = soul("ms_mother_y", 40, "Female")
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:IS_PARENT_OF]->(b)", {"a": MOTHER_Y, "b": TRUE_YOUNG})
    op_old1, op_leg2_1, op_young1 = op(TRUE_OLD, pid), op(LEG2, pid), op(TRUE_YOUNG, pid)
    op_mother1 = op(MOTHER_Y, pid)
    res = fsw.apply_decision(conn, fe, pid, TID, {"kind": "succession_clause",
                                                  "args": {"cid": LEG2, "clause": "full", "name": nm2}})
    check("E 'full' goes through apply_decision", res.get("ok"), str(res))
    check("E ...the trueborn sibling the child DISPLACES (first behind him) and her living mother "
          "fell 10; the elder who stays ahead, and the child, did not",
          op(TRUE_YOUNG, pid) == op_young1 - 10 and op(MOTHER_Y, pid) == op_mother1 - 10
          and op(TRUE_OLD, pid) == op_old1 and op(LEG2, pid) == op_leg2_1,
          f"young {op_young1}->{op(TRUE_YOUNG, pid)} old {op_old1}->{op(TRUE_OLD, pid)}")
    line2 = death_engine.line_of_succession(conn, pid, TITLE_LAW)
    check("E ...and the child keeps their age-place in the line (before the younger trueborn)",
          line2.index(LEG2) < line2.index(TRUE_YOUNG) and line2.index(LEG) > line2.index(TRUE_YOUNG), str(line2))
    # an elder legitimised son ruled by age stands first and displaces the eldest trueborn
    LEG4 = child("ms_leg4", 40, "legitimized")
    op_old2 = op(TRUE_OLD, pid)
    r4 = matters.set_succession_clause(conn, pid, LEG4, "full")
    check("E an elder legitimised son ruled 'full' displaces the eldest trueborn (and only him)",
          r4["ok"] and r4["wronged"] == TRUE_OLD and op(TRUE_OLD, pid) == op_old2 - 10, str(r4))
    # a legitimised child who ranks behind every trueborn sibling displaces no one
    LEG5 = child("ms_leg5", 1, "legitimized")
    snap = {c: op(c, pid) for c in (TRUE_OLD, TRUE_YOUNG, MOTHER_Y, LEG5)}
    r5 = matters.set_succession_clause(conn, pid, LEG5, "full")
    check("E a child already behind every trueborn sibling displaces no one: nobody takes the grievance",
          r5["ok"] and r5["wronged"] == "" and r5["wronged_all"] == []
          and {c: op(c, pid) for c in snap} == snap, str(r5))
    # the Beaufort order: behind the legitimate and the 'full', AHEAD of an
    # unlegitimised baseborn child a concubine-admitting law lets in
    bb = [{"cid": "t", "dob": datetime.date(1100, 1, 1), "gender": "Male", "birth_status": "legitimate"},
          {"cid": "bq", "dob": datetime.date(1101, 1, 1), "gender": "Male", "birth_status": "concubine_born"},
          {"cid": "bf", "dob": datetime.date(1102, 1, 1), "gender": "Male", "birth_status": "legitimized",
           "clause": "beaufort"},
          {"cid": "fl", "dob": datetime.date(1103, 1, 1), "gender": "Male", "birth_status": "legitimized"}]
    check("E a Beaufort child sits behind the legitimate and the full, ahead of the baseborn the law admits",
          [k["cid"] for k in death_engine.order_heirs(bb, "Primogeniture (concubine-born inherit)")]
          == ["t", "fl", "bf", "bq"],
          str([k["cid"] for k in death_engine.order_heirs(bb, "Primogeniture (concubine-born inherit)")]))
    check("E ...and where the law shuts the baseborn out, nothing changes for the rest",
          [k["cid"] for k in death_engine.order_heirs(bb, "Primogeniture")] == ["t", "fl", "bf"])
    # a legitimation (religion_mechanics.petition) bumps the docket epoch so the
    # pulse's cached summary sees the new succession matter at once
    BAST = child("ms_bast", 9, "bastard")
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 100000, c.piety = 100", {"c": pid})
    ep0 = matters.epoch()
    from db import religion_mechanics as _rm
    _clergy0 = _rm.clergy_near
    _rm.clergy_near = lambda *a, **k: True        # the church's reach is not under test
    try:
        rl, _l = quiet(_rm.petition, conn, pid, "legitimize", BAST)
    finally:
        _rm.clergy_near = _clergy0
    if rl.get("ok"):
        check("E (Argon W3) a legitimation bumps the matters epoch", matters.epoch() > ep0,
              f"{ep0} -> {matters.epoch()}")
    else:
        print(f"skipped: legitimize refused ({rl.get('reason')}); the epoch bump is unchecked")
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": BAST})
    # the Heir label leaves the child a clause moved down the line
    HEIRS_T = TID
    conn.execute("MATCH (c:Character {id: $c}) SET c.roles = ['Resident', 'Heir']", {"c": LEG})
    quiet(death_engine.refresh_heirs, conn, HEIRS_T)
    lg = rows("MATCH (c:Character {id: $c}) RETURN c.roles", {"c": LEG})[0][0] or []
    first_heir = (rows("MATCH (k:Character)-[h:HEIR_TO]->(t:TitleNode {id: $t}) "
                       "WHERE h.line_of_succession = 1 RETURN k.id", {"t": HEIRS_T}) or [[None]])[0][0]
    check("E (Argon W3) refresh_heirs takes the Heir label off a child of the holder who is not first",
          first_heir != LEG and "Heir" not in lg, str((first_heir, lg)))
    # ---- refusals
    bad = fsw.apply_decision(conn, fe, pid, TID, {"kind": "succession_clause",
                                                  "args": {"cid": TRUE_OLD, "clause": "full", "name": "x"}})
    check("E a trueborn child has no clause to rule", not bad.get("ok") and "not legitimised" in str(bad.get("reason")),
          str(bad))
    bad = fsw.apply_decision(conn, fe, pid, TID, {"kind": "succession_clause",
                                                  "args": {"cid": LEG2, "clause": "banana", "name": "x"}})
    check("E an unknown clause is refused", not bad.get("ok"), str(bad))
    # ---- a legitimised child who dies: the matter drops on read, the tabled item with a note
    LEG3 = child("ms_leg3", 12, "legitimized")
    r = act(f"succession:{LEG3}", "table", choice="full")
    check("E (setup) a third legitimised child is tabled", r["ok"] and f"succession:{LEG3}" in agenda_ids(), str(r))
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": LEG3})
    check("E a legitimised child who dies: the matter drops on read", f"succession:{LEG3}" not in docket())
    notes, _l = quiet(matters.prune_agenda, conn, pid)
    check("E ...and the tabled clause leaves the agenda with a settled-elsewhere note",
          f"succession:{LEG3}" not in agenda_ids() and any("settled elsewhere" in n for n in notes), str(notes))
    res = fsw.apply_decision(conn, fe, pid, TID, {"kind": "succession_clause",
                                                  "args": {"cid": LEG3, "clause": "full", "name": "x"}})
    check("E ...a carry that arrives after the death is refused", not res.get("ok"), str(res))

# ===========================================================================
print("\n--- F: the five parts of each motion kind ---")
# ===========================================================================
NAME = "Wulfric"
for kind, args in (("settle_feud", {"thread_id": "t1", "name": NAME}),
                   ("succession_clause", {"cid": "c1", "clause": "full", "name": NAME})):
    check(f"F {kind} is in MOTION_KINDS", kind in fsw.MOTION_KINDS)
    res = fsw.apply_decision(conn, fe, pid, TID, {"kind": kind, "args": {}})
    check(f"F {kind} has an apply branch (an empty one is 'missing_arg', not 'no_such_motion')",
          str(res.get("reason", "")).startswith("missing_arg"), str(res))
    check(f"F {kind} has a proposal_line (not the default)",
          fmat.proposal_line({"kind": kind, "args": args}, {}) != "the lord's proposal")
    check(f"F {kind} has a MOTION_SEAT entry", kind in cdiv.MOTION_SEAT)
    check(f"F {kind} has table_facts", bool(cdiv.table_facts(conn, {"kind": kind, "args": args})))
check("F settle_feud's proposal_line VERBATIM",
      fmat.proposal_line({"kind": "settle_feud", "args": {"name": NAME}}, {})
      == "the lord's wish to command an end to Wulfric's quarrel with him")
check("F ...and without a name",
      fmat.proposal_line({"kind": "settle_feud", "args": {}}, {})
      == "the lord's wish to command an end to a's quarrel with him")
check("F settle_feud's table_facts VERBATIM",
      cdiv.table_facts(conn, {"kind": "settle_feud", "args": {"name": NAME}}) == "Wulfric bears the lord a grudge.")
check("F settle_feud's seat is the chancellor", cdiv.MOTION_SEAT["settle_feud"] == "chancellor")
check("F succession_clause's proposal_line VERBATIM ('full')",
      fmat.proposal_line({"kind": "succession_clause", "args": {"name": NAME, "clause": "full"}}, {})
      == "that Wulfric stand in the succession by age")
check("F ...('beaufort')",
      fmat.proposal_line({"kind": "succession_clause", "args": {"name": NAME, "clause": "beaufort"}}, {})
      == "that Wulfric stand in the succession behind every trueborn sibling")
check("F ...and without a name",
      fmat.proposal_line({"kind": "succession_clause", "args": {"clause": "full"}}, {})
      == "that the child stand in the succession by age")
n_true = len(matters.succession_siblings(conn, pid, "ms_leg"))
check("F succession_clause's table_facts VERBATIM (n counted from the lord's trueborn)",
      cdiv.table_facts(conn, {"kind": "succession_clause", "args": {"cid": "ms_leg", "clause": "full", "name": NAME}})
      == "Wulfric is legitimised; " + str(n_true) + " trueborn sibling" + ("" if n_true == 1 else "s")
      + " stand in the succession." and n_true == 2,
      cdiv.table_facts(conn, {"kind": "succession_clause", "args": {"cid": "ms_leg", "clause": "full", "name": NAME}}))
check("F succession_clause's seat is the chaplain", cdiv.MOTION_SEAT["succession_clause"] == "chaplain")
check("F the docket's own ids for both kinds agree with the book's",
      matters.matter_id_for("settle_feud", {"thread_id": "t9"}) == "feud:t9"
      and matters.matter_id_for("succession_clause", {"cid": "c9", "clause": "full"}) == "succession:c9")

# ===========================================================================
print("\n--- the cost of the four new adapters (a runtime question: measure it) ---")
# ===========================================================================
import time  # noqa: E402
_t0 = time.perf_counter()
_dk, _l = quiet(matters.build, conn, pid, False, ("military",), True)
_dt = time.perf_counter() - _t0
print(f"note: the cheap (parley) docket pass took {_dt * 1000:.0f} ms with {len(_dk[0])} matters")
check("the docket's cheap pass (every adapter but the military one) builds in under 3 s", _dt < 3.0,
      f"{_dt:.2f}s")

# ===========================================================================
print("\n--- no adapter was swallowed ---")
# ===========================================================================
print("note: matters skip-lines seen:", sorted(set(SKIPS)) or "none")
check("every new adapter ran without a '[matters] <adapter> skipped' print",
      not [s for s in SKIPS if any(a in s for a in ("sanctuary", "deeds", "feuds", "succession", "justice"))],
      "; ".join(SKIPS[:6]))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
