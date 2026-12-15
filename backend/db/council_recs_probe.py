"""
council_recs_probe.py - the council's pending recommendations (D2 of "the council
sits without you"): db/council_recs.py (the store) and the docket overlay and
verbs in db/matters.py.

Runs offline on a COPY of the world (no server, no model):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe council_recs_probe

THE LAW UNDER TEST
------------------
  A  THE STORE     add / pending / get / resolve; idempotent by key (a re-run
                   sitting replaces the pending rec); resolve keeps the first
                   status; the blob is JSON-safe
  B  THE OVERLAY   a rec lays over the matter's OWN card (never two cards): a
                   carried one offers Seal / Refuse, a rejected one Overrule /
                   Let it stand, a tied one keeps the card's own verbs; tally,
                   names and "the council advised" ride the card
  C  STANDALONE    a free motion with no source card gets exactly one card
  D  THE VERBS     seal applies through the one settle door and the second Seal
                   finds it dealt with; a stale rec LAPSES with a reason; refuse
                   and let-stand resolve without doing it; overrule does it
  E  THE SOURCE    a rec whose source card is gone lapses on a write pass and is
                   merely left out on a read pass
"""
import contextlib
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

import main  # noqa: E402
import finance_api  # noqa: E402

from db import council_engine as ce  # noqa: E402
from db import council_recs as cr  # noqa: E402
from db import finance_engine as fe  # noqa: E402
from db import matters  # noqa: E402
from db import probe_harness  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


def quiet(fn, *a, **kw):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        res = fn(*a, **kw)
    return res, buf.getvalue().splitlines()


probe_harness.assert_single_identity()
conn = main.conn
pid = matters.player_id(conn)
if not pid:
    print("SKIP: no player character")
    sys.exit(0)
if finance_api._conn is None:
    finance_api.configure(conn)
ce.ensure_council(conn, pid)
TID = matters.council_title_id(conn, pid)
if not TID:
    print("SKIP: the lord holds no title")
    sys.exit(0)
NOW = 0
try:
    from db import drama_engine as de
    NOW = int(de.now_abs(conn))
except Exception:
    pass


def docket(write=True):
    res, _o = quiet(matters.build, conn, pid, write, light=True)
    return res[0]


def card(mid):
    return [m for m in docket() if m["id"] == mid]


def vids(m):
    return [v["id"] for v in m["verbs"]]


def rec(key, verdict, motion, matter_id="", **kw):
    r = {"key": key, "matter_id": matter_id, "motion": motion, "verdict": verdict,
         "votes": {"cidA": "for", "cidB": "for", "cidC": "against"},
         "reasons": {"cidA": "the coin is there"}, "seated": [], "mover_id": "",
         "chair_id": "", "officer_cid": "", "ev_id": "", "sat_abs": NOW, "by": "mechanical",
         "delivered": True}
    r.update(kw)
    return r


def tax_of():
    t = fe._load_state(conn).get("tax_next")
    return t.get(TID) if isinstance(t, dict) else None


# ---- A: the store
a = cr.add(conn, TID, rec("k1", "carried", {"kind": "", "args": {}, "line": "first"}))
check("A1 add returns the rec, pending", a and a["status"] == "pending")
check("A2 pending lists it", [r["key"] for r in cr.pending(conn, TID)] == ["k1"])
cr.add(conn, TID, rec("k1", "rejected", {"kind": "", "args": {}, "line": "second"}))
p = cr.pending(conn, TID)
check("A3 a re-run sitting replaces the pending rec of the same key",
      len(p) == 1 and p[0]["verdict"] == "rejected" and p[0]["motion"]["line"] == "second", str(p))
check("A4 get finds it", (cr.get(conn, TID, "k1") or {}).get("verdict") == "rejected")
cr.resolve(conn, TID, "k1", "sealed")
cr.resolve(conn, TID, "k1", "refused")
check("A5 resolve keeps the FIRST status; no longer pending",
      cr.get(conn, TID, "k1")["status"] == "sealed" and not cr.pending(conn, TID))
check("A6 get of nothing is None", cr.get(conn, TID, "nope") is None)
cr.add(conn, TID, {"key": "k2", "motion": {"kind": "x", "args": {"n": {1, 2}}}, "votes": {1: "for"}})
check("A7 a rec with odd values is stored JSON-safe", cr.get(conn, TID, "k2") is not None)
cr.resolve(conn, TID, "k2", "lapsed")

# ---- B: the overlay on a finance card (the audit's skim_found is a stable one)
st = fe._load_state(conn)
st.setdefault("audit_last", {})[TID] = {"found": True, "total_pence": 240, "heard": False}
fe._save_state(conn, st)
SKIM = f"fiscal:{TID}:skim_found"
before = card(SKIM)
if len(before) != 1:
    print(f"SKIP B: the skim card did not appear ({len(before)})")
else:
    own = vids(before[0])
    n_before = len(docket())
    mo = {"kind": "dismiss_officer", "args": {"office": "steward"}, "line": "dismiss the steward"}
    cr.add(conn, TID, rec("skim", "carried", mo, matter_id=SKIM))
    d = docket()
    cs_ = [m for m in d if m["id"] == SKIM]
    check("B1 one card, not two (docket length unchanged)", len(d) == n_before and len(cs_) == 1)
    c = cs_[0]
    check("B2 carried: Seal it / Refuse", vids(c)[:2] == ["seal", "rec_refuse"], str(vids(c)))
    check("B3 labels", [v["label"] for v in c["verbs"][:2]] == ["Seal it", "Refuse"])
    cv = c.get("council_rec") or {}
    check("B4 tally and voters ride the card",
          cv.get("tally") == {"for": 2, "against": 1, "abstain": 0} and len(cv.get("voters") or []) == 3
          and cv.get("advised", "").startswith("the council advised"), str(cv))
    cr.add(conn, TID, rec("skim", "rejected", mo, matter_id=SKIM))
    check("B5 rejected: Overrule / Let it stand",
          vids(card(SKIM)[0])[:2] == ["overrule", "let_stand"], str(vids(card(SKIM)[0])))
    cr.add(conn, TID, rec("skim", "tied", mo, matter_id=SKIM, votes={"cidA": "for", "cidB": "against"}))
    c = card(SKIM)[0]
    check("B6 tied: the card's own verbs plus the tally",
          vids(c) == own and (c.get("council_rec") or {}).get("verdict") == "tied", f"{vids(c)} vs {own}")
    # the same matter found by its motion key when the rec carries no matter id
    cr.add(conn, TID, rec("skim", "carried", mo, matter_id=""))
    check("B7 matched by motion key too (still one card)",
          len(docket()) == n_before and vids(card(SKIM)[0])[:1] == ["seal"])
    r, _o = quiet(matters.act, conn, pid, SKIM, "rec_refuse")
    after = card(SKIM)
    check("B8 refuse ok, rec refused, the card is back to its own verbs",
          r["ok"] and cr.get(conn, TID, "skim")["status"] == "refused"
          and (not after or "seal" not in vids(after[0])), str(r))

# ---- C/D: standalone free motion; seal applies
cur = tax_of()
new_rate = "harsh" if cur != "harsh" else "customary"
mo_tax = {"kind": "set_tax", "args": {"rate": new_rate}, "line": f"set the tax to {new_rate}"}
cr.add(conn, TID, rec("tax", "carried", mo_tax))
sa = card("council:tax")
check("C1 a free motion gets exactly one standalone card",
      len(sa) == 1 and vids(sa[0])[:2] == ["seal", "rec_refuse"],
      str([m["id"] for m in docket() if m["source"] == "council"]))
r1, _o = quiet(matters.act, conn, pid, "council:tax", "seal")
check("D1 seal applies the motion", r1["ok"] and tax_of() == new_rate, f"{r1} tax={tax_of()}")
check("D2 rec sealed, card gone",
      cr.get(conn, TID, "tax")["status"] == "sealed" and not card("council:tax"))
r2, _o = quiet(matters.act, conn, pid, "council:tax", "seal")
check("D3 a second Seal is 'already dealt with', not done twice",
      not r2["ok"] and r2.get("settled"), str(r2))

# stale: abandon a work that does not exist -> lapses with a reason
mo_bad = {"kind": "abandon_work", "args": {"county_id": "no_such_county"}, "line": "abandon a work"}
cr.add(conn, TID, rec("stale", "carried", mo_bad))
r3, _o = quiet(matters.act, conn, pid, "council:stale", "seal")
check("D4 a stale rec lapses and says why",
      (not r3["ok"]) and r3.get("lapsed") and "no longer holds" in r3["reason"]
      and cr.get(conn, TID, "stale")["status"] == "lapsed", str(r3))

# officer replaced
mo_off = {"kind": "set_tax", "args": {"rate": cur or "customary"}, "line": "set the tax back"}
cr.add(conn, TID, rec("offr", "carried", mo_off, officer_cid="cid_who_is_gone"))
r4, _o = quiet(matters.act, conn, pid, "council:offr", "seal")
if r4.get("lapsed"):
    check("D5 the officer replaced: lapsed with the reason", "seat" in r4["reason"], str(r4))
else:
    print("NOTE D5: no current officer for the tax seat in this world; skipped")
    cr.resolve(conn, TID, "offr", "lapsed")

# refuse (standalone) does not do it
t0 = tax_of()
mo_r = {"kind": "set_tax", "args": {"rate": "harsh" if t0 != "harsh" else "customary"},
        "line": "tax again"}
cr.add(conn, TID, rec("ref", "carried", mo_r))
r5, _o = quiet(matters.act, conn, pid, "council:ref", "rec_refuse")
check("D6 refuse resolves without doing it",
      r5["ok"] and tax_of() == t0 and cr.get(conn, TID, "ref")["status"] == "refused", str(r5))

# overrule a rejected rec does it; let it stand does not
t1 = tax_of()
want = "harsh" if t1 != "harsh" else "customary"
cr.add(conn, TID, rec("ov", "rejected",
                      {"kind": "set_tax", "args": {"rate": want}, "line": "overrule me"}))
check("D7 rejected standalone: Overrule / Let it stand",
      vids(card("council:ov")[0])[:2] == ["overrule", "let_stand"])
r6, _o = quiet(matters.act, conn, pid, "council:ov", "overrule")
check("D8 overrule does it",
      r6["ok"] and tax_of() == want and cr.get(conn, TID, "ov")["status"] == "sealed",
      f"{r6} tax={tax_of()}")
t2 = tax_of()
cr.add(conn, TID, rec("ls", "rejected",
                      {"kind": "set_tax",
                       "args": {"rate": "harsh" if t2 != "harsh" else "customary"},
                       "line": "let me stand"}))
r7, _o = quiet(matters.act, conn, pid, "council:ls", "let_stand")
check("D9 let it stand resolves without doing it",
      r7["ok"] and tax_of() == t2 and cr.get(conn, TID, "ls")["status"] == "refused", str(r7))
r8, _o = quiet(matters.act, conn, pid, "council:ls", "seal")
check("D10 a verb on a dealt-with rec is refused", not r8["ok"])

# ---- E: the source gone
mo_sk = {"kind": "pardon_case", "args": {"case_id": "nonexistent"}, "line": "pardon a case"}
cr.add(conn, TID, rec("gone", "carried", mo_sk, matter_id="case:nonexistent"))
docket(write=False)
check("E1 the read path leaves a source-gone rec out but does not write",
      cr.get(conn, TID, "gone")["status"] == "pending")
docket(write=True)
check("E2 the write path lapses it", cr.get(conn, TID, "gone")["status"] == "lapsed")
cr.add(conn, TID, rec("old", "carried", mo_tax,
                      sat_abs=max(0, NOW - 1440 * (matters.REC_STANDALONE_LAPSE_DAYS + 3))))
docket(write=True)
check("E3 advice on a free motion goes cold after the lapse days",
      cr.get(conn, TID, "old")["status"] == "lapsed")

# ---- F: no omniscience - advice enters the docket only once word of it is delivered
_chars = conn.execute("MATCH (c:Character) WHERE c.id <> $p RETURN c.id ORDER BY c.id LIMIT 2", {"p": pid})
_ids = []
while _chars.has_next():
    _ids.append(_chars.get_next()[0])
if len(_ids) >= 2:
    chair_c, other_c = _ids[0], _ids[1]
    mo_f = {"kind": "set_tax", "args": {"rate": new_rate, "again": 1}, "line": "set the tax a little higher"}
    cr.add(conn, TID, rec("hid", "carried", mo_f, delivered=False,
                          chair_id=chair_c, seated=[chair_c]))
    check("F1 a rec is born unheard: not in pending()", not any(r["key"] == "hid" for r in cr.pending(conn, TID)))
    check("F2 ...but the chair's guard sees it (delivered_only=False)",
          any(r["key"] == "hid" for r in cr.pending(conn, TID, delivered_only=False)))
    check("F3 ...and the docket does not show it", not card("council:hid"))
    check("F4 the chair is in the card's about once heard",
          cr.mark_delivered(conn, TID, "hid") == 1
          and chair_c in ((card("council:hid") or [{}])[0].get("about") or []))
    check("F5 mark_delivered is idempotent", cr.mark_delivered(conn, TID, "hid") == 0)
    cr.add(conn, TID, rec("hid2", "carried", mo_f, delivered=False, chair_id=chair_c, seated=[chair_c]))
    _fm0 = matters.for_members(conn, pid, [other_c], fresh=True)
    check("F6 a talk with an incidental soul does not offer the rec",
          not any(x["id"] == "council:hid2" for x in _fm0))
    _fm1 = matters.for_members(conn, pid, [chair_c], fresh=True)
    _row = next((x for x in _fm1 if x["id"] == "council:hid2"), None)
    check("F7 a talk with the seated chair hears it (flips delivered) and offers it with the window fields",
          bool(_row) and _row["is_rec"] and (_row["vote"] or {}).get("tally") and _row["asks"]["cid"] == chair_c
          and _row["full"], str(_row))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAIL:", f)
sys.exit(1 if FAILED else 0)
