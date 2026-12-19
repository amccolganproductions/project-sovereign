"""THE OPENING HOOK (db/opening_hook.py): a feud on the lord's council or a
scandal exposed in his hall, chosen from souls that exist, that the first
council sits on and the charge page names -- and that is ALREADY TRUE in the
graph and in the lords' dossiers.

THE LAW UNDER TEST
------------------
  A  ELIGIBILITY   a feud needs two adult, living councillors who are neither
                   spouses nor a secret pair; an exposure needs a secret pair
                   the lord is NOT in, both of age and living, with at least
                   one in his own hall (council, court, kin).
  B  THE DICE      every draw is on `random.Random("opening-hook:<player>...")`:
                   the same lord gets the same hook, the global stream is not
                   touched, a world with nothing eligible (or a roll that fails)
                   is left EXACTLY as it was.
  C  THE FEUD      an organic pair (mutual <= -80) is preferred and nothing is
                   forced; otherwise the coldest pair is forced to -85..-100
                   each way, declared met, and flagged rival in the enrichment
                   payload -- and only that pair moves.
  D  THE LINE      a noun phrase, no stop, no "your": it reads correctly in
                   EVERY place it is spliced (the chair's opening, the page's
                   summons, the NPC prompts, the chronicle's realm and charge
                   pages), and the county blob carries kind, cast and trait.
  E  THE GRAPH     (on a copy of the world) write_facts makes the line true:
                   IS_RIVAL both ways and the lord's HAS_MET/KNOWS_NAME for a
                   feud; the lord's KNOWS_FACT 'secret' for each party of an
                   exposure who holds a secret to read, and none for one who
                   does not -- idempotently. The dossier then shows it.
  F  THE READERS   council_session, the chronicle's facts and its charge lane
                   all read the ONE blob; the charge lane tells an exposed pair
                   once ("known to the whole hall") and never hands the same
                   two souls a second hook line.
  G  THE WHOLE FORGE  two real offline forges (no LLM, the roll forced to
                   succeed): whichever hook is dealt is in the blob, in the
                   graph and in the lord's knowledge.
  C2 THE LOVER PASS  a feud never takes a pair the NPC-lover pass could pick
                   (bond_rules.npc_lover_pair_ok: 80 one way, 40 the other,
                   pre-force), so forcing can
                   never change what that pass hands the shared stream; proven
                   on 400 random houses AND shown to fail without the guard.
  F5 THE LINE EXPIRES  county blob keys issue_plain / issue_until; live_issue
                   gives the hook's line only while it is TRUE (date, deaths,
                   seats, rivalry, lovers) and the county's own line after --
                   for all three readers (council_session.county_trouble,
                   main._speaker_county_trouble, player_api._intro_facts).
  E3 STRANGER NAMED, NOT MET  an exposure's party outside the lord's hall gets
                   KNOWS_NAME and the secret fact, never HAS_MET, and is not
                   handed to the painter.
  D2 THE CHARGE LANE  runs only after a COMPLETE chronicle, and calls the model
                   with retries off and a 30 s timeout.
  H  THE HOUSEHOLD  a wife/concubine/betrothed on the council is not "an
                   affair" on the charge page.

Run through the runner (it hands this probe a pristine world copy):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe opening_hook_probe
"""
import contextlib
import copy
import datetime
import inspect
import io
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
sys.path.insert(0, BACKEND)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f"\n       {detail}" if detail and not cond else ""))


# ---------------------------------------------------------------------------
# THE FORGE CHILD: `--forge <params.json>` runs the real pipeline with the roll
# forced to succeed (P > 1), so a forged world always carries a hook when one
# is eligible. Nothing else is patched.
if len(sys.argv) > 2 and sys.argv[1] == "--forge":
    from db import opening_hook as _oh_child
    from db import population_engine as _pe_child
    _oh_child.OPENING_HOOK_P = 1.01
    sys.argv = ["population_engine.py", "--params", sys.argv[2]]
    _pe_child.main()
    sys.exit(0)

from db import opening_hook as oh  # noqa: E402
from db import population_engine as pe  # noqa: E402

SEAT_TITLES = {"Chancellor", "Marshal", "Steward", "Spymaster", "Chaplain",
               "Physician"}

# crime-flow D1 (user 12-01): plan() now deals ONLY oh.CRIME_KINDS; the other kinds'
# code stays for W6 and later. Sections A-F below still prove that code (options,
# lines, graph writes), so in THIS process plan() deals the eight pre-crime-flow kinds
# (the whodunnits, which every lord is eligible for, would mask them). The patch
# covers plan()'s eligibility filter only (write paths read the real CRIME_KINDS);
# the real filter is proven in B (_REAL_PLAN) and by G's forged worlds.
_REAL_PLAN = oh.plan
_REAL_CRIME_KINDS = oh.CRIME_KINDS
_LEGACY_KINDS = tuple(k for k in oh.KINDS if k not in oh.WHODUNNIT_KINDS)


def _plan_all_kinds(*a, **kw):
    oh.CRIME_KINDS = _LEGACY_KINDS
    try:
        return _REAL_PLAN(*a, **kw)
    finally:
        oh.CRIME_KINDS = _REAL_CRIME_KINDS


oh.plan = _plan_all_kinds


# --- a synthetic house ----------------------------------------------------------

class _C:
    def __init__(self, cid, name, age=32, roles=(), council_of=None,
                 gender="Male", **kw):
        self.id, self.name, self.age, self.gender = cid, name, age, gender
        self.roles = list(roles)
        self.council_of = council_of
        self.gen_dead = False
        self.opinions = {}
        for k, v in kw.items():
            setattr(self, k, v)


class _Realm:
    def __init__(self):
        self.characters = []
        self.titles = []
        self.gen_met = set()
        self.secret_pairs = []

    def add(self, c, role=None, relation=None, relative_to=None):
        self.characters.append({"char": c, "role": role, "relation": relation,
                                "relative_to": relative_to})


_NAMES = {"Chancellor": "Tangwystl Cooper", "Steward": "Idonea Miller",
          "Marshal": "Affraic Brook", "Spymaster": "Edgar Smith",
          "Chaplain": "Gorm Potter"}


def house(pid="lord0", seats=("Chancellor", "Steward", "Marshal", "Spymaster",
                              "Chaplain"), with_court=True, with_kin=True):
    """A lord, a council of `seats`, a jester (court, no seat), a sister (kin)
    and a liege's marshal (another court)."""
    realm = _Realm()
    lord = _C(pid, "Aldric of Larkhold", 30, ["Player"])
    realm.add(lord, role="Player")
    for role in seats:
        realm.add(_C(f"{pid}-{role}", _NAMES[role], 30 + len(role), [role],
                     council_of=pid), role=role)
    if with_court:
        realm.add(_C(f"{pid}-jester", "Wat Fool", 30, ["Jester"], council_of=pid),
                  role="Jester")
    if with_kin:
        realm.add(_C(f"{pid}-sister", "Sarra of Larkhold", 24, [], gender="Female"),
                  relation="Sibling", relative_to=lord)
        realm.add(_C(f"{pid}-brother", "Osric of Larkhold", 27, [], gender="Male"),
                  relation="Sibling", relative_to=lord)
    realm.add(_C(f"{pid}-liegeman", "Payne de Valerius", 40, ["Marshal"],
                 council_of="the-liege"), role="Marshal")
    realm.add(_C(f"{pid}-outsider", "Hextilda de Valerius", 36, [],
                 gender="Female"))
    realm.titles = [{"id": "title_player", "capital_id": "cty-lord"}]
    return realm, lord


def cid(pid, tail):
    return f"{pid}-{tail}"


def by_id(realm, i):
    return next(e["char"] for e in realm.characters if e["char"].id == i)


def rel_map(realm, lord):
    out = {}
    chars = [e["char"] for e in realm.characters]
    for a in chars:
        if a.id == lord.id:
            continue
        out[a.id] = [{"char": b, "opinion": a.opinions.get(b.id, 0),
                      "is_rival": False, "met": False}
                     for b in chars if b.id != a.id]
    return out


def find_pid(want_kind, build, tries=4000):
    """A lord id whose roll SUCCEEDS and whose kind draw is `want_kind`."""
    for k in range(tries):
        pid = f"lord{k}"
        realm, lord = build(pid)
        p = oh.plan(realm, lord, [], SEAT_TITLES)
        if p["kind"] == want_kind:
            return pid
    return None


PARTS = ("chars", "seats")  # bookkeeping keys not compared


def snapshot(realm, rmap, nodes=None):
    return (
        {e["char"].id: dict(e["char"].opinions) for e in realm.characters},
        set(realm.gen_met),
        [(o, [(r["char"].id, r["opinion"], r["is_rival"], r["met"]) for r in rows])
         for o, rows in sorted(rmap.items())],
        copy.deepcopy(nodes),
        getattr(realm, "opening_hook", None),
    )


# ===========================================================================
print("\n--- A: who is eligible ---")
# ===========================================================================
_r, _l = house("h1")
_seats = oh.board(_r, _l.id, SEAT_TITLES)
check("A the board is the five seats, in chair order",
      [s for _c, s in _seats] == ["Chancellor", "Steward", "Marshal", "Spymaster",
                                  "Chaplain"], str([s for _c, s in _seats]))
check("A ...and the jester (a court office, no seat), the kin and the liege's "
      "marshal are not on it",
      not any(c.id in (cid("h1", "jester"), cid("h1", "sister"), cid("h1", "liegeman"))
              for c, _s in _seats))
check("A the chair order is council_session's own",
      oh.SEAT_ORDER == __import__("db.council_session", fromlist=["x"]).CHAIR_ORDER)
check("A ten pairs of five councillors are feud options",
      len(oh.feud_options(_r, _l, [], SEAT_TITLES)) == 10)

_r0, _l0 = house("h0", seats=())
check("A no council, no feud", oh.feud_options(_r0, _l0, [], SEAT_TITLES) == [])
_r1, _l1 = house("h1b", seats=("Chancellor",))
check("A one councillor is not a feud", oh.feud_options(_r1, _l1, [], SEAT_TITLES) == [])
_r2, _l2 = house("h2", seats=("Chancellor", "Marshal"))
check("A two councillors are exactly one pair",
      len(oh.feud_options(_r2, _l2, [], SEAT_TITLES)) == 1)

_rj, _lj = house("h3", seats=("Chancellor",))
_rj.add(_C("h3-cup", "Cup Bearer", 30, ["Cupbearer"], council_of="h3"), role="Cupbearer")
check("A a court retinue soul sits no seat: a chancellor and a cupbearer are no feud",
      oh.feud_options(_rj, _lj, [], SEAT_TITLES) == [])

_rd, _ld = house("h4", seats=("Chancellor", "Marshal"))
by_id(_rd, cid("h4", "Marshal")).gen_dead = True
check("A a soul dead before the start is no councillor",
      oh.feud_options(_rd, _ld, [], SEAT_TITLES) == [])
_rk, _lk = house("h5", seats=("Chancellor", "Marshal"))
by_id(_rk, cid("h5", "Marshal")).age = 15
check("A a child (under 16) is no councillor",
      oh.feud_options(_rk, _lk, [], SEAT_TITLES) == [])
_rs, _ls = house("h6", seats=("Chancellor", "Marshal"))
check("A spouses are not a feud",
      oh.feud_options(_rs, _ls, [(cid("h6", "Chancellor"), cid("h6", "Marshal")),
                                 (cid("h6", "Marshal"), cid("h6", "Chancellor"))],
                      SEAT_TITLES) == [])
_rp, _lp = house("h7", seats=("Chancellor", "Marshal"))
_rp.secret_pairs = [(cid("h7", "Chancellor"), cid("h7", "Marshal"), "Adulterer")]
check("A a secret pair is not a feud (the writers put no IS_RIVAL between one)",
      oh.feud_options(_rp, _lp, [], SEAT_TITLES) == [])

# --- exposed ---
_re, _le = house("e1")
_ch, _st, _ma = (cid("e1", "Chancellor"), cid("e1", "Steward"), cid("e1", "Marshal"))
_sis, _bro, _out, _lm = (cid("e1", "sister"), cid("e1", "brother"), cid("e1", "outsider"),
                         cid("e1", "liegeman"))
_re.secret_pairs = [(_ch, _out, "Adulterer")]
check("A a councillor and a stranger: an exposure (one party in the hall is enough)",
      len(oh.exposed_options(_re, _le, SEAT_TITLES)) == 1)
_re.secret_pairs = [(_out, _lm, "Adulterer")]
check("A two souls of another court: no exposure",
      oh.exposed_options(_re, _le, SEAT_TITLES) == [])
_re.secret_pairs = [(_le.id, _ch, "Adulterer")]
check("A THE LORD'S OWN SECRET is never a hook (he the holder)",
      oh.exposed_options(_re, _le, SEAT_TITLES) == [])
_re.secret_pairs = [(_ch, _le.id, "Incestuous")]
check("A ...nor when he is the partner",
      oh.exposed_options(_re, _le, SEAT_TITLES) == [])
_re.secret_pairs = [(_sis, _bro, "Incestuous")]
check("A the lord's own kin: an exposure (siblings, both of his blood)",
      len(oh.exposed_options(_re, _le, SEAT_TITLES)) == 1)
_re.secret_pairs = [(_ch, _out, "Adulterer")]
by_id(_re, _out).gen_dead = True
check("A a dead party is no scandal", oh.exposed_options(_re, _le, SEAT_TITLES) == [])
by_id(_re, _out).gen_dead = False
by_id(_re, _out).age = 12
check("A a child party is no scandal", oh.exposed_options(_re, _le, SEAT_TITLES) == [])
by_id(_re, _out).age = 36
_re.secret_pairs = [(_ch, _out, "Adulterer"), (_st, _ma, "Adulterer")]
_ex = oh.exposed_options(_re, _le, SEAT_TITLES)
check("A a pair wholly in the hall is offered before one half in it",
      len(_ex) == 2 and _ex[0]["in_hall"] == 2 and _ex[1]["in_hall"] == 1,
      str([(o["a"].id, o["in_hall"]) for o in _ex]))
_pick = {k: 0 for k in ("in", "half")}
for _k in range(60):
    _rx, _lx = house(f"ex{_k}")
    _rx.secret_pairs = [(cid(f"ex{_k}", "Chancellor"), cid(f"ex{_k}", "outsider"), "Adulterer"),
                        (cid(f"ex{_k}", "Steward"), cid(f"ex{_k}", "Marshal"), "Adulterer")]
    _pl = oh.plan(_rx, _lx, [], SEAT_TITLES)
    if _pl["kind"] == "exposed":
        _pick["in" if _pl["hook"]["chars"][0].id.endswith("Steward") else "half"] += 1
check("A ...and it is that pair which the plan takes",
      _pick["in"] > 0 and _pick["half"] == 0, str(_pick))

# ===========================================================================
print("\n--- B: the dice ---")
# ===========================================================================
_a = oh.plan(*[house("dice7")[0], house("dice7")[1], [], SEAT_TITLES])
_b = oh.plan(*[house("dice7")[0], house("dice7")[1], [], SEAT_TITLES])
check("B the same lord, the same roll", _a["roll"] == _b["roll"] and _a["kind"] == _b["kind"])
check("B ...and the same hook, to the pair and the line",
      (_a["hook"] or {}).get("line") == (_b["hook"] or {}).get("line")
      and [c["id"] for c in (_a["hook"] or {"cast": []})["cast"]]
      == [c["id"] for c in (_b["hook"] or {"cast": []})["cast"]])
check("B the roll is the seeded stream's first draw",
      _a["roll"] == random.Random("opening-hook:dice7").random())
_rolls = {oh.plan(*[house(f"d{k}")[0], house(f"d{k}")[1], [], SEAT_TITLES])["roll"]
          for k in range(40)}
check("B different lords roll differently", len(_rolls) > 30)

_n, _hooked = 400, 0
# crime-flow D1: plan() deals only the crime kinds (the others' code stays, never picked)
_kinds = {k: 0 for k in oh.CRIME_KINDS}
for _k in range(_n):
    _rr, _ll = house(f"rate{_k}")
    _rr.secret_pairs = [(cid(f"rate{_k}", "Chancellor"), cid(f"rate{_k}", "outsider"),
                         "Adulterer")]
    _p = _REAL_PLAN(_rr, _ll, [], SEAT_TITLES)
    assert set(_p["eligible"]) == set(oh.CRIME_KINDS), str(_p["eligible"])
    if _p["kind"]:
        _hooked += 1
        _kinds[_p["kind"]] += 1
check(f"B an eligible world rolls a hook at OPENING_HOOK_P ({_hooked}/{_n})",
      abs(_hooked / _n - oh.OPENING_HOOK_P) < 0.08 and oh.OPENING_HOOK_P == 1.0)
check(f"B ...and all {len(oh.CRIME_KINDS)} crime kinds are dealt across eligible worlds ({_kinds})",
      all(v > 0 for v in _kinds.values()), str(_kinds))


def _feud_only_house(pid):
    """A minimal world where ONLY 'feud' is eligible (living father holds a
    council seat, no Steward, no outsiders, no non-councillors, no capital)."""
    r = _Realm()
    lord = _C(pid, "Aldric of Larkhold", 30, ["Player"])
    r.add(lord, role="Player")
    r.add(_C(f"{pid}-Chancellor", _NAMES["Chancellor"], 56, ["Chancellor"],
             council_of=pid, gender="Male"),
          role="Chancellor", relation="Parent", relative_to=lord)
    r.add(_C(f"{pid}-Marshal", _NAMES["Marshal"], 36, ["Marshal"],
             council_of=pid), role="Marshal")
    r.titles = []
    return r, lord


_only = {k: 0 for k in oh.KINDS}
for _k in range(200):
    _rr, _ll = _feud_only_house(f"solo{_k}")
    _p = oh.plan(_rr, _ll, [], SEAT_TITLES)
    assert _p["eligible"] == ["feud"], str(_p["eligible"])
    if _p["kind"]:
        _only[_p["kind"]] += 1
check("B only one kind eligible: it is the only one ever dealt",
      _only["feud"] == 200 and all(_only[k] == 0 for k in oh.KINDS if k != "feud"),
      str(_only))

# THE GLOBAL STREAM IS NEVER TOUCHED.
_iso_ok = True
for _k in range(60):
    _rr, _ll = house(f"iso{_k}")
    _rr.secret_pairs = [(cid(f"iso{_k}", "Steward"), cid(f"iso{_k}", "outsider"), "Adulterer")]
    random.seed(_k)
    _st0 = random.getstate()
    with contextlib.redirect_stdout(io.StringIO()):     # sixty worlds of log lines
        oh.choose(_rr, _ll, [], SEAT_TITLES, rel_map(_rr, _ll))
    _iso_ok = _iso_ok and random.getstate() == _st0
check("B choose() draws nothing from the global random stream (60 worlds, hooked "
      "and not): no other soul's roll can move", _iso_ok)
_hs = inspect.getsource(oh)
check("B ...and the module never names the global stream at all",
      not re.search(r"(?<![\w.])random\.(random|choice|randint|shuffle|sample|seed)\(", _hs)
      and "random.Random(f\"opening-hook:" in _hs)

# NOT ELIGIBLE / NOT ROLLED: THE WORLD IS UNTOUCHED.
def _identical_after_choose(realm, lord, patch_p=None):
    rmap = rel_map(realm, lord)
    nodes = [{"id": "cty-lord", "blob": {"wealth_mult": 1.0, "issue": "the winter was hard"}},
             {"id": "cty-x", "blob": {"issue": "elsewhere"}}]
    before = snapshot(realm, rmap, nodes)
    saved = oh.OPENING_HOOK_P
    if patch_p is not None:
        oh.OPENING_HOOK_P = patch_p
    try:
        got = oh.choose(realm, lord, [], SEAT_TITLES, rmap)
        stamped = oh.stamp_county(realm, nodes)
        facts = oh.write_facts(None, realm, lord.id)   # conn=None: must not be touched
    finally:
        oh.OPENING_HOOK_P = saved
    after = snapshot(realm, rmap, nodes)
    return (got is None and stamped is None and facts == {"cast": [], "notes": []}
            and before[:4] == after[:4] and after[4] is None)


def _bare_ineligible_house(pid):
    """A degenerate tiny edge world with zero eligible hooks (one councillor
    who is also the living father, no outsiders, no capital title, no secrets)."""
    r = _Realm()
    lord = _C(pid, "Aldric of Larkhold", 30, ["Player"])
    r.add(lord, role="Player")
    r.add(_C(f"{pid}-Chancellor", _NAMES["Chancellor"], 56, ["Chancellor"],
             council_of=pid, gender="Male"),
          role="Chancellor", relation="Parent", relative_to=lord)
    r.titles = []
    return r, lord


_rn, _ln = _bare_ineligible_house("none1")
check("B an ineligible world (one councillor, no other souls or capital) is "
      "byte-identical after choose, stamp and write_facts",
      _identical_after_choose(_rn, _ln))
_rn, _ln = house("none2")
check("B an eligible world whose roll fails (P=0) is byte-identical too",
      _identical_after_choose(_rn, _ln, patch_p=0.0))
_rn, _ln = house("none3")
oh.OPENING_HOOK_P, _sv = 0.0, oh.OPENING_HOOK_P
_pz = oh.plan(_rn, _ln, [], SEAT_TITLES)
oh.OPENING_HOOK_P = _sv
check("B ...and plan() said so: eligible (wizard-aware 8-hook pool), not rolled",
      "feud" in _pz["eligible"] and len(_pz["eligible"]) >= 2
      and _pz["kind"] is None and _pz["hook"] is None, str(_pz["eligible"]))

# ===========================================================================
print("\n--- C: the feud ---")
# ===========================================================================
_pid_feud = find_pid("feud", lambda p: house(p))
check("C some lord rolls a feud (the search found one)", _pid_feud is not None)
_rf, _lf = house(_pid_feud)
_rmap = rel_map(_rf, _lf)
_before = snapshot(_rf, _rmap)
oh.choose(_rf, _lf, [], SEAT_TITLES, _rmap)
_hk = _rf.opening_hook
_a, _b = _hk["chars"]
check("C a feud was dealt", _hk and _hk["kind"] == "feud" and len(_hk["cast"]) == 2)
check("C ...between two members of the council",
      {_a.id, _b.id} <= {c.id for c, _s in oh.board(_rf, _lf.id, SEAT_TITLES)})
check("C with all-neutral regard nothing is organic: the pair is FORCED",
      not _hk["organic"] and set(_hk["forced"]) == {_a.id, _b.id})
check("C ...to a seeded value in [-100,-85] each way (never past the clamp)",
      all(-100 <= v <= -85 for v in _hk["forced"].values())
      and _a.opinions[_b.id] == _hk["forced"][_a.id]
      and _b.opinions[_a.id] == _hk["forced"][_b.id])
check("C ...declared met (the writers refuse a bond between strangers)",
      frozenset((_a.id, _b.id)) in _rf.gen_met)
_rows_a = [r for r in _rmap[_a.id] if r["char"].id == _b.id][0]
_rows_b = [r for r in _rmap[_b.id] if r["char"].id == _a.id][0]
check("C ...and BOTH enrichment rows carry the rival flag and the new opinion "
      "(the prose the model writes agrees with the edge the graph gets)",
      _rows_a["is_rival"] and _rows_b["is_rival"] and _rows_a["met"] and _rows_b["met"]
      and _rows_a["opinion"] == _a.opinions[_b.id] and _rows_b["opinion"] == _b.opinions[_a.id])
_after = snapshot(_rf, _rmap)
_moved = [(o, k) for o, d in _after[0].items() for k, v in d.items()
          if _before[0][o].get(k) != v]
check("C ONLY that pair's two opinions moved; every other opinion, flag and "
      "acquaintance in the house is as it was",
      sorted(_moved) == sorted([(_a.id, _b.id), (_b.id, _a.id)])
      and sum(1 for (o, rows) in _after[2] for r in rows if r[2]) == 2,
      str(_moved))
check("C the line names both, with their offices",
      _a.name in _hk["line"] and _b.name in _hk["line"]
      and _hk["line"].startswith("the open enmity between ")
      and " the " in _hk["line"])
check("C the cast is in the county blob's own shape ({id, role a|b})",
      [c["role"] for c in _hk["cast"]] == ["a", "b"]
      and [c["id"] for c in _hk["cast"]] == [_a.id, _b.id])

# the coldest pair is the one forced
_pid2 = find_pid("feud", lambda p: house(p))
_rc, _lc = house(_pid2)
_x, _y = by_id(_rc, cid(_pid2, "Marshal")), by_id(_rc, cid(_pid2, "Spymaster"))
_x.opinions[_y.id], _y.opinions[_x.id] = -60, -50
_z = by_id(_rc, cid(_pid2, "Chancellor"))
_z.opinions[_x.id] = -20
_ph = oh.plan(_rc, _lc, [], SEAT_TITLES)
check("C the pair with the coldest natural regard is the one forced",
      _ph["hook"] and {c.id for c in _ph["hook"]["chars"]} == {_x.id, _y.id}
      and not _ph["hook"]["organic"], str(_ph["hook"] and _ph["hook"]["line"]))

# an ORGANIC pair is preferred, nothing forced
_ro, _lo = house(_pid2)
_p1, _p2 = by_id(_ro, cid(_pid2, "Steward")), by_id(_ro, cid(_pid2, "Chaplain"))
_p1.opinions[_p2.id], _p2.opinions[_p1.id] = -92, -81
by_id(_ro, cid(_pid2, "Marshal")).opinions[by_id(_ro, cid(_pid2, "Spymaster")).id] = -99
_rmo = rel_map(_ro, _lo)
oh.choose(_ro, _lo, [], SEAT_TITLES, _rmo)
_ho = _ro.opening_hook
check("C a pair the dice already put at mutual <= -80 is preferred over a colder "
      "one-way grudge",
      _ho and {c.id for c in _ho["chars"]} == {_p1.id, _p2.id} and _ho["organic"])
check("C ...and NOTHING is forced: the opinions stand as rolled",
      _ho["forced"] == {} and _p1.opinions[_p2.id] == -92 and _p2.opinions[_p1.id] == -81)
_ra = [r for r in _rmo[_p1.id] if r["char"].id == _p2.id][0]
check("C ...though the payload rows are flagged rival and met (the sweep's own "
      "test is a strict `< -80`, which knows nothing of this pair)",
      _ra["is_rival"] and _ra["met"])

# never softened
_rq, _lq = house(_pid2)
_q1, _q2 = by_id(_rq, cid(_pid2, "Chancellor")), by_id(_rq, cid(_pid2, "Steward"))
_q1.opinions[_q2.id] = -99
oh.apply_feud(_rq, {"chars": (_q1, _q2), "forced": {_q1.id: -86, _q2.id: -86}}, None)
check("C a forced value never SOFTENS a grudge the dice made colder",
      _q1.opinions[_q2.id] == -99 and _q2.opinions[_q1.id] == -86)

# the whole rule against the writers: the pair oh forces is one insert_into_db writes
_src_ins = inspect.getsource(pe.insert_into_db)
check("C the organic writer's test is <= -80 mutual, met, and not a secret pair "
      "(so a forced -85..-100 pair, declared met, IS written IS_RIVAL)",
      "op_a_to_b <= -80 and op_b_to_a <= -80" in _src_ins
      and "_bond_met(char_a.id, char_b.id)" in _src_ins
      and oh.ORGANIC_LINE == -80 and oh.FEUD_FORCED_OPINION[0] > 80)

# ===========================================================================
print("\n--- C2: a forced feud never moves a lover pick ---")
# ===========================================================================
# THE CONDITION: feud_options drops a pair when `lover_pick_candidates` says the
# NPC-lover pass could pick it -- bond_rules.npc_lover_pair_ok, the pass's own
# pair rule (of age, opinion >= LOVER_MIN_OPINION both ways, attraction >= 80
# one way and >= 40 the other: user, 2026-09-30), on the values as they stand
# BEFORE the force. Forcing a pair to -85..-100 flips it
# out of that pass's candidate list; a shorter list changes what the pass hands
# the shared stream's random.sample, and every later lover pick moves.
def _attract(realm, a_id, b_id, attr, op_a=None, op_b=None):
    a, b = by_id(realm, a_id), by_id(realm, b_id)
    a.attractions = getattr(a, "attractions", {})
    b.attractions = getattr(b, "attractions", {})
    a.attractions[b.id] = b.attractions[a.id] = attr
    if op_a is not None:
        a.opinions[b.id] = op_a
    if op_b is not None:
        b.opinions[a.id] = op_b


def _pair_ok(a, b):
    """population_engine's NPC-lover pair rule on the values as they stand."""
    return pe.npc_lover_pair_ok(a, b, getattr(a, "attractions", {}).get(b.id, 0),
                                getattr(b, "attractions", {}).get(a.id, 0),
                                a.opinions.get(b.id, 0), b.opinions.get(a.id, 0))


def _pass_lists(realm):
    """The candidate list the NPC-lover pass builds for every soul, as
    population_engine builds it (npc_lover_pair_ok), ordered."""
    chars = [e["char"] for e in realm.characters]
    out = {}
    for a in chars:
        out[a.id] = [b.id for b in chars if b.id != a.id and _pair_ok(a, b)]
    return out


_rc2, _lc2 = house("lp1", seats=("Chancellor", "Marshal", "Steward"))
_ch2, _ma2, _st2 = (cid("lp1", "Chancellor"), cid("lp1", "Marshal"), cid("lp1", "Steward"))
_attract(_rc2, _ch2, _ma2, 85, -15, -15)        # the COLDEST natural pair (-30) and lover-eligible
_a2, _b2 = by_id(_rc2, _ch2), by_id(_rc2, _ma2)
check("C2 the pair is a lover-pass candidate (mutual attraction 85, opinions -15 >= the "
      f"floor {pe.LOVER_MIN_OPINION})", oh.lover_pick_candidates(_a2, _b2))
_opts = oh.feud_options(_rc2, _lc2, [], SEAT_TITLES)
check("C2 the coldest natural pair, lover-eligible, is NOT a feud option: the feud takes "
      "another pair, or none",
      len(_opts) == 2 and all({o["a"].id, o["b"].id} != {_ch2, _ma2} for o in _opts),
      str([(o["a"].id, o["b"].id, o["sum"]) for o in _opts]))
def _build_lp(p):
    r, l = house(p, seats=("Chancellor", "Marshal", "Steward"))
    _attract(r, cid(p, "Chancellor"), cid(p, "Marshal"), 85, -15, -15)
    return r, l


_pk = find_pid("feud", _build_lp)
check("C2 (a lord whose roll deals a feud was found)", _pk is not None)
_rk2, _lk2 = house(_pk, seats=("Chancellor", "Marshal", "Steward"))
_attract(_rk2, cid(_pk, "Chancellor"), cid(_pk, "Marshal"), 85, -15, -15)
_before_lists = _pass_lists(_rk2)
oh.choose(_rk2, _lk2, [], SEAT_TITLES, rel_map(_rk2, _lk2))
_hk2 = _rk2.opening_hook
check("C2 ...its feud is between the two the lover pass could NOT pick",
      _hk2 and {c.id for c in _hk2["chars"]}
      != {cid(_pk, "Chancellor"), cid(_pk, "Marshal")}, str(_hk2 and _hk2["line"]))
check("C2 ...and the lover pass's candidate list is unchanged for every soul",
      _pass_lists(_rk2) == _before_lists)

_r3, _l3 = _feud_only_house("lp2")
_attract(_r3, cid("lp2", "Chancellor"), cid("lp2", "Marshal"), 90, 5, 30)
check("C2 the ONLY pair mutually lover-eligible: no feud option at all",
      oh.feud_options(_r3, _l3, [], SEAT_TITLES) == [])
_p3 = oh.plan(_r3, _l3, [], SEAT_TITLES)
check("C2 ...and the plan says a feud is not eligible",
      "feud" not in _p3["eligible"] and _p3["kind"] != "feud", str(_p3))

_r4, _l4 = house("lp3", seats=("Chancellor", "Marshal"))
_a4, _b4 = by_id(_r4, cid("lp3", "Chancellor")), by_id(_r4, cid("lp3", "Marshal"))
_a4.attractions, _b4.attractions = {_b4.id: 95}, {_a4.id: 0}
check("C2 attraction ONE way only is not a lover-pass candidate (the other side must "
      "reach 40), so that pair stays a feud option",
      not oh.lover_pick_candidates(_a4, _b4)
      and len(oh.feud_options(_r4, _l4, [], SEAT_TITLES)) == 1)
_b4.attractions[_a4.id] = 39
check("C2 95 one way and 39 the other: still not a candidate, still a feud option",
      not oh.lover_pick_candidates(_a4, _b4)
      and len(oh.feud_options(_r4, _l4, [], SEAT_TITLES)) == 1)
_b4.attractions[_a4.id] = 40
check("C2 95 one way and 40 the other IS a candidate (the NPC pair rule, 2026-09-30): "
      "no feud option",
      oh.lover_pick_candidates(_a4, _b4)
      and oh.feud_options(_r4, _l4, [], SEAT_TITLES) == [])
_b4.attractions[_a4.id] = 0
_a4.attractions[_b4.id] = _b4.attractions[_a4.id] = 90
_a4.opinions[_b4.id] = _b4.opinions[_a4.id] = pe.LOVER_MIN_OPINION - 1
check("C2 mutual attraction but an opinion past forgiving (< the floor) is not a "
      "candidate either: the writers bar that bed, so forcing it moves nothing",
      not oh.lover_pick_candidates(_a4, _b4)
      and len(oh.feud_options(_r4, _l4, [], SEAT_TITLES)) == 1)
_a4.opinions[_b4.id] = _b4.opinions[_a4.id] = pe.LOVER_MIN_OPINION
check("C2 ...and AT the floor it is (the boundary is the writers' own)",
      oh.lover_pick_candidates(_a4, _b4)
      and oh.feud_options(_r4, _l4, [], SEAT_TITLES) == [])

# THE INVARIANT, on 400 random houses: whatever the dice put between the
# councillors, choosing the hook leaves the lover pass's candidate list of every
# soul exactly as it was. Run twice: with the guard (must hold in all 400) and
# with `lover_pick_candidates` stubbed to False, which IS the old rule (the test
# must then catch it: a probe that cannot fail proves nothing).
def _invariant_run(n=400):
    saved_p, oh.OPENING_HOOK_P = oh.OPENING_HOOK_P, 1.01
    same, forced, cands_seen = 0, 0, 0
    try:
        for k in range(n):
            rr, ll = house(f"inv{k}")
            g = random.Random(f"invariant:{k}")
            ids = [e["char"].id for e in rr.characters]
            # half the houses mild (regard within -25..40: the coldest pair is
            # often a lover-pass candidate), half wild (open hatreds, organic rivals)
            ops = ((-25, -20, -15, -10, -5, 0, 10, 40) if k % 2
                   else (-100, -90, -30, -20, -10, 0, 40, 90))
            for x in ids:
                for y in ids:
                    if x < y and g.random() < 0.9:
                        _attract(rr, x, y, g.choice((0, 30, 85, 95)),
                                 g.choice(ops), g.choice(ops))
                        # ...and the way back its own (the pair rule is 80 one
                        # way, 40 the other: 2026-09-30)
                        by_id(rr, y).attractions[x] = g.choice((0, 30, 45, 85, 95))
            seats = oh.board(rr, ll.id, SEAT_TITLES)
            cands_seen += any(_pair_ok(a, b)
                              for i, (a, _sa) in enumerate(seats)
                              for b, _sb in seats[i + 1:]
                              if hasattr(a, "attractions") and hasattr(b, "attractions"))
            lists = _pass_lists(rr)
            with contextlib.redirect_stdout(io.StringIO()):
                oh.choose(rr, ll, [], SEAT_TITLES, rel_map(rr, ll))
            forced += bool(rr.opening_hook and rr.opening_hook["forced"])
            same += _pass_lists(rr) == lists
    finally:
        oh.OPENING_HOOK_P = saved_p
    return same, forced, cands_seen


_same, _forced, _cands_seen = _invariant_run()
check(f"C2 400 random houses ({_forced} with a feud forced, {_cands_seen} with a "
      "lover-eligible pair on the board): the lover pass's candidate list of every "
      f"soul is identical before and after choose ({_same}/400)",
      _same == 400 and _forced >= 15 and _cands_seen > 100)
_guard = oh.lover_pick_candidates
oh.lover_pick_candidates = lambda a, b, lover_test=None: False   # the OLD rule: no guard
try:
    _same0, _forced0, _ = _invariant_run()
finally:
    oh.lover_pick_candidates = _guard
check(f"C2 ...and the test BITES: with the guard removed (the old rule) the lists moved "
      f"in {400 - _same0} of the 400 houses", _same0 < 400)
# The forge hands its own npc_lover_pair_ok in (the gen child runs
# population_engine.py as __main__: importing it by name would execute the whole
# module a second time), and it is the function that is consulted.
_seen_calls = []


def _spy(a, b, attr_ab, attr_ba, op_ab, op_ba):
    _seen_calls.append((a.id, b.id))
    return pe.npc_lover_pair_ok(a, b, attr_ab, attr_ba, op_ab, op_ba)


_rs2, _ls2 = house("lp5", seats=("Chancellor", "Marshal"))
_attract(_rs2, cid("lp5", "Chancellor"), cid("lp5", "Marshal"), 90, 0, 0)
check("C2 the forge's own function is the one consulted (lover_test), and a test that "
      "calls every pair eligible leaves no feud",
      oh.feud_options(_rs2, _ls2, [], SEAT_TITLES, _spy) == [] and _seen_calls
      and oh.feud_options(_rs2, _ls2, [], SEAT_TITLES, lambda *a: True) == []
      and len(oh.feud_options(_rs2, _ls2, [], SEAT_TITLES, lambda *a: False)) == 1)
_rp5 = inspect.getsource(pe.run_pipeline)
check("C2 run_pipeline hands the NPC-lover pass's own pair rule (npc_lover_pair_ok) "
      "to choose()",
      re.search(r"_oh\.choose\(realm, player, spouse_pairs, _council_titles\(\), "
                r"relationships_map,\s+npc_lover_pair_ok\)", _rp5) is not None
      and "npc_lover_pair_ok(char_a, char_b" in inspect.getsource(pe.insert_into_db))

# ===========================================================================
print("\n--- exposed: choose, and the county blob ---")
# ===========================================================================
def _house_with_scandal(p, trait="Adulterer", holder="Steward", other="outsider"):
    realm, lord = house(p, seats=("Steward",))
    realm.secret_pairs = [(cid(p, holder), cid(p, other), trait)]
    return realm, lord


_pid_ex = find_pid("exposed", lambda p: _house_with_scandal(p))
check("C some lord rolls an exposure", _pid_ex is not None)
_rx, _lx = _house_with_scandal(_pid_ex)
_rmx = rel_map(_rx, _lx)
_snap = snapshot(_rx, _rmx)
oh.choose(_rx, _lx, [], SEAT_TITLES, _rmx)
_hx = _rx.opening_hook
check("C an exposure was dealt: the secret pair, the trait, no forcing",
      _hx and _hx["kind"] == "exposed" and _hx["trait"] == "Adulterer"
      and _hx["forced"] == {} and not _hx["organic"])
_after = snapshot(_rx, _rmx)
check("C ...and choosing it changed nothing in the web (no opinion, no flag, no "
      "acquaintance: the hook asserts only what the graph already holds)",
      _snap[0] == _after[0] and _snap[1] == _after[1] and _snap[2] == _after[2])
check("C ...the line: the exposure, the trait's phrase, 'known to the whole hall'",
      _hx["line"].startswith("the exposure of Idonea Miller, the steward, and Hextilda")
      and "adulterous affair is now known to the whole hall" in _hx["line"]
      and _hx["line"].endswith("and what is to be done about it"), _hx["line"])
check("C ...each trait has its own phrase",
      "forbidden bed between close kin" in oh.describe("exposed", "A", "B", trait="Incestuous")
      and "forbidden bond" in oh.describe("exposed", "A", "B", trait="Against Nature")
      and "adulterous affair" in oh.describe("exposed", "A", "B", trait="Adulterer"))

_nodes = [{"id": "cty-lord", "blob": {"wealth_mult": 1.5, "issue": "the winter was hard"}},
          {"id": "cty-x", "blob": {"issue": "elsewhere"}}]
_orig_x = copy.deepcopy(_nodes[1])
check("C stamp_county writes the lord's own county", oh.stamp_county(_rx, _nodes) == "cty-lord")
_bl = _nodes[0]["blob"]
check("C ...the line, the kind, the cast and the trait, beside what the blob held",
      _bl["issue"] == _hx["line"] and _bl["issue_kind"] == "exposed"
      and _bl["issue_cast"] == _hx["cast"] and _bl["issue_trait"] == "Adulterer"
      and _bl["wealth_mult"] == 1.5)
check("C ...and no other county", _nodes[1] == _orig_x)
check("C ...and, beside them, the county's OWN line it replaced (issue_plain) and the "
      "day the hook stops being the talk (issue_until = the world's first day + "
      "HOOK_DAYS): the keys live_issue lets the line expire on",
      _bl["issue_plain"] == "the winter was hard" and oh.HOOK_DAYS == 30
      and _bl["issue_until"] == (pe.START_DATE + datetime.timedelta(days=30)).isoformat()
      and _bl["issue_until"] == "1066-01-31", str(_bl))
_nodes_b = [{"id": "cty-lord", "blob": {"issue": "the roads are bad"}}]
oh.stamp_county(_rx, _nodes_b, datetime.date(1066, 3, 1))
check("C ...the start date the forge passes is the one counted from (1066-03-01 + 30)",
      _nodes_b[0]["blob"]["issue_until"] == "1066-03-31", str(_nodes_b[0]["blob"]))
oh.stamp_county(_rx, _nodes_b, datetime.date(1066, 3, 1))
check("C ...a SECOND stamp does not promote the first hook's line to 'the county's own'",
      _nodes_b[0]["blob"]["issue_plain"] == "the roads are bad", str(_nodes_b[0]["blob"]))
_nodes_c = [{"id": "cty-lord", "blob": {"wealth_mult": 1.0}}, ]
oh.stamp_county(_rx, _nodes_c)
_nodes_d = [{"id": "cty-lord", "blob": None}]
oh.stamp_county(_rx, _nodes_d)
_nodes_e = [{"id": "cty-lord", "blob": {"issue": "   "}}]
oh.stamp_county(_rx, _nodes_e)
check("C ...a county with no line of its own (absent, no blob, blank) has issue_plain "
      "null, so the fallback is silence",
      all(n[0]["blob"]["issue_plain"] is None for n in (_nodes_c, _nodes_d, _nodes_e)))
_bx = json.loads(json.dumps(_bl))
_rb = oh.read_blob(_bx)
check("C read_blob hands the readers {kind, cast, trait}",
      _rb == {"kind": "exposed", "cast": _hx["cast"], "trait": "Adulterer"})
check("C ...and refuses a plain county blob, and every half-written one",
      oh.read_blob({"issue": "x"}) is None and oh.read_blob(None) is None
      and oh.read_blob({"issue_kind": "feud"}) is None
      and oh.read_blob({"issue_kind": "war", "issue_cast": _hx["cast"]}) is None
      and oh.read_blob({"issue_kind": "feud", "issue_cast": _hx["cast"][:1]}) is None
      and oh.read_blob({"issue_kind": "feud", "issue_cast": "ab"}) is None
      and oh.read_blob([1]) is None)
_nb = [{"id": "cty-lord", "blob": None}]
oh.stamp_county(_rx, _nb)
check("C a county with no blob at all is given one", _nb[0]["blob"]["issue"] == _hx["line"])
_nb = [{"id": "cty-other", "blob": {"issue": "z"}}]
check("C ...and no county found leaves the plain line standing (None, untouched)",
      oh.stamp_county(_rx, _nb) is None and _nb[0]["blob"] == {"issue": "z"})
check("C cast_ids hands the enrichment tier the two souls",
      oh.cast_ids(_rx) == [c["id"] for c in _hx["cast"]] and oh.cast_ids(_Realm()) == [])

# ===========================================================================
print("\n--- D: the line, in every place it is spliced ---")
# ===========================================================================
LINES = {
    "feud": oh.describe("feud", "Tangwystl Cooper", "Edgar of Larkhold",
                        "Chancellor", "Spymaster"),
    "feud (no offices)": oh.describe("feud", "Tangwystl Cooper", "Edgar of Larkhold"),
    "exposed": oh.describe("exposed", "Idonea Miller", "Hextilda de Valerius",
                           "Steward", None, "Adulterer"),
    "exposed (two offices)": oh.describe("exposed", "Idonea Miller", "Affraic Brook",
                                         "Steward", "Marshal", "Incestuous"),
    "exposed (no offices)": oh.describe("exposed", "Sarra of Larkhold",
                                        "Osric of Larkhold", None, None, "Against Nature"),
}
for _k, _v in LINES.items():
    print(f"   [{_k}] {_v}")
_BAD = [r"\b(\w+)\s+\1\b", r",,", r"\.\.", r"\bis is\b", r"\bthe the\b",
        r":\s*\.", r"\s,", r"\s\."]
_FLAWS = re.compile("|".join(f"(?:{b})" for b in _BAD), re.I)


def clean(text):
    return not _FLAWS.search(text)


def clean_line(text):
    """A line has more rules than a sentence around it does."""
    return clean(text) and not re.search(r"\byour\b|^\s|\s$", text, re.I)


check("D every line is a noun phrase: no stop, no 'your', no doubled word, no "
      "stray comma; it opens on an article",
      all(clean_line(v) and not v.endswith(".") and v.startswith("the ")
          for v in LINES.values()), str([v for v in LINES.values() if not clean_line(v)]))
check("D ...and it is spoken of neutrally: NPC prompts read it as well as the "
      "lord (no 'your', 'you', 'my lord')",
      not any(w in v.lower().split() for v in LINES.values()
              for w in ("your", "you", "my", "lord")))

from db import council_session as cs  # noqa: E402
from db import valet_engine as ve  # noqa: E402
from db import council_division as cdiv  # noqa: E402

_MAIN_SRC = open(os.path.join(BACKEND, "main.py"), encoding="utf-8").read()
_VE_SRC = inspect.getsource(ve)
_CS_SRC = inspect.getsource(cs)

check("D the templates rendered below are the code's own (a template edit fails HERE, "
      "loudly, rather than passing on a stale copy): the chair's opening, the "
      "page's summons and the two NPC-prompt clauses",
      'said += f" The matter before the board: {_m}."' in inspect.getsource(cs.opening_words)
      and '_m_txt = f", upon {_matter}"' in _VE_SRC
      and '+ (f", upon {_mtr_cn}" if _mtr_cn else "")' in _MAIN_SRC
      and 'Everyone in this county knows: {trouble}. It is common talk; speak of'
      in open(os.path.join(BACKEND, "dialogue_dynamic_prompts.py"), encoding="utf-8").read()
      and "ddp.DYN_LOCAL_TROUBLE" in _MAIN_SRC)
check("D ...and the drama beat's description and the chair's motion prompt",
      'f"A trouble hangs over the county: {line}"' in _CS_SRC
      and "The matter before the council is: " in inspect.getsource(cdiv.propose_motion))

import player_api as pa  # noqa: E402


def facts_for(line, hooks=None, kind=None):
    return {
        "world_name": "Probeland", "year": 1066,
        "player": {"id": "p", "name": "Aldric of Larkhold", "station": "Count",
                   "age": 30, "gender": "Male", "dynasty": "of Larkhold", "traits": ["Brave"],
                   "looks": [], "likes": [], "dislikes": [], "faith": "Catholic",
                   "goals": [], "secret": ""},
        "realm": {"county": "Larkhold", "duchy": None, "kingdom": None,
                  "liege": {}, "neighbours": []},
        "house": [], "court": [], "home": None, "faith": None, "spotlights": {},
        "council": [{"name": "Tangwystl Cooper", "role": "Chancellor", "regard": "",
                     "pronoun": "her"},
                    {"name": "Edgar of Larkhold", "role": "Spymaster", "regard": "",
                     "pronoun": "him"}],
        "land": {"wealth": None, "issue": line, "hook": None},
        "sitting": {"room": "Council Hall", "when": "at nine", "chair": "Tangwystl Cooper",
                    "chair_role": "Chancellor", "matter": line, "names": ["Tangwystl Cooper"]},
        "hooks": hooks or [],
    }


def sites(line):
    """The line, rendered into every place it is spliced. {site: text}."""
    out = {}
    out["chair opens (council_session.opening_words)"] = cs.opening_words(
        "Tangwystl Cooper", "The Council Hall", line)
    out["page's summons, gathering (valet INTRO_COUNCIL_LINE)"] = ve.INTRO_COUNCIL_LINE.format(
        sir="my lord", room=cs.the("The Council Hall"), matter=f", upon {line}")
    out["page's summons, soon (valet INTRO_COUNCIL_SOON_LINE)"] = ve.INTRO_COUNCIL_SOON_LINE.format(
        sir="my lord", room=cs.the("The Council Hall"), matter=f", upon {line}",
        when="at nine o'clock")
    out["NPC prompt: the council clause (main.py)"] = (
        "THE COUNCIL — your lord's council sits at nine in the Council Hall"
        + f", upon {line}" + ". This is ordinary household knowledge")
    out["NPC prompt: local knowledge (main.py)"] = (
        f"  * Everyone in this county knows: {line}. It is common talk; speak of "
        "it only if it comes up")
    out["the drama beat's description"] = f"A trouble hangs over the county: {line}"
    out["the chair's motion prompt (council_division)"] = (
        f"The chair is Tangwystl Cooper. The matter before the council is: {line}\n")
    f = facts_for(line)
    # The realm side (shared dossier + realm template) no longer carries the
    # trouble: it belongs to the charge page (user, 10-18; Past as Deeds R20).
    # Checked separately below; only the charge sites are spliced here.
    out["chronicle charge page (template)"] = pa._intro_template_body("charge", f)
    out["charge lane's facts"] = next(
        (l for l in pa._charge_facts(f).splitlines() if "THE MATTER BEFORE THEM" in l), "")
    return out


_all_ok = True
for _k, _v in LINES.items():
    _rendered = sites(_v)
    _bad = {s: t for s, t in _rendered.items() if _v not in t or not clean(
        t.replace(_v, "LINE"))}
    _all_ok = _all_ok and not _bad
    check(f"D [{_k}] reads whole in all {len(_rendered)} places it is spliced "
          "(the line intact, no doubled word, no stray stop, no 'is is')",
          not _bad, str(_bad))
for _k, _v in LINES.items():
    _f = facts_for(_v)
    check(f"D [{_k}] the realm side does NOT state the trouble (it is the charge "
          "page's; the two slides used to repeat it)",
          _v not in pa._intro_fact_block(_f)
          and _v not in pa._intro_template_body("realm", _f))
print("\n   the two kinds, as each place shows them:")
for _kind in ("feud", "exposed"):
    for _s, _t in sites(LINES[_kind]).items():
        print(f"   [{_kind}] {_s}: {_t.strip()[:230]}")

# ===========================================================================
print("\n--- ordering in the forge (source) ---")
# ===========================================================================
_rp = inspect.getsource(pe.run_pipeline)
_i_sp = _rp.find("assign_secret_partners(")
_i_ch = _rp.find("_oh.choose(")
_i_th = _rp.find("world_thread.start()")
_i_en = _rp.find("enrich_groups_concurrent(")
_i_ti = _rp.find("_oh_eager.cast_ids(realm)")
_i_tr = _rp.find("tier_for_entry(_e, player.id)")
_i_lv = _rp.find("_living = [c for c in realm.characters")
check("D the hook is chosen AFTER the secret pairs are dealt and BEFORE the world "
      "lane and enrichment (a forced feud must reach the payload flags)",
      0 < _i_sp < _i_ch < _i_th < _i_en, str((_i_sp, _i_ch, _i_th, _i_en)))
check("D ...and the cast is forced EAGER after tier_for_entry and before the "
      "_living filter (an override written first is simply overwritten)",
      0 < _i_tr < _i_ti < _i_lv, str((_i_tr, _i_ti, _i_lv)))
# EVERY READER OF THE COUNTY LINE GOES THROUGH live_issue (fix A). A reader that
# took County.blob['issue'] raw would tell a stale hook to the county for the
# whole game. The three readers are pinned by name, and the tree is scanned for
# a fourth: no source outside opening_hook itself reads the blob's own `issue`.
import glob as _glob  # noqa: E402
_raw_readers = []
for _path in _glob.glob(os.path.join(BACKEND, "**", "*.py"), recursive=True):
    _rel = os.path.relpath(_path, BACKEND).replace("\\", "/")
    if (_rel.startswith((".venv", "worlds", "db/sovereign_probe_run", "db/.probe_cache"))
            or _rel.endswith("_probe.py") or _rel == "db/opening_hook.py"
            or "/.venv/" in _rel):
        continue
    try:
        _txt = open(_path, encoding="utf-8", errors="replace").read()
    except OSError:
        continue
    if re.search(r'(?<!land)\.get\(["\']issue["\']\)', _txt):
        _raw_readers.append(_rel)
check("D no source outside db/opening_hook.py reads the county blob's `issue` raw "
      "(the readers all ask live_issue; the chronicle's `land` dict is not the blob)",
      _raw_readers == [], str(_raw_readers))
_MAIN_SRC_R = open(os.path.join(BACKEND, "main.py"), encoding="utf-8").read()
_PA_SRC_R = open(os.path.join(BACKEND, "player_api.py"), encoding="utf-8").read()
check("D ...and the three readers name it: council_session.county_trouble, "
      "main._speaker_county_trouble and player_api._intro_facts",
      "live_issue(" in inspect.getsource(cs.county_trouble)
      and "_oh_ct.live_issue(conn, blob_raw)" in _MAIN_SRC_R
      and "_oh_land.live_issue(_conn, _cblob)" in _PA_SRC_R
      and "_oh_land.live_hook(_conn, _cblob)" in _PA_SRC_R)
_ins = inspect.getsource(pe.insert_into_db)
check("D the blob is stamped into the map nodes before they are inserted, and the "
      "graph facts are written after the COMMIT and BEFORE the chronicle",
      0 < _ins.find("stamp_county(realm, map_nodes, START_DATE)") < _ins.find("Injecting Locations")
      and _ins.find('conn.execute("COMMIT")') < _ins.find("_oh_post.write_facts(")
      < _ins.find("player_api.pregenerate_intro(conn, client)"))

# ===========================================================================
print("\n--- D2: the charge lane in world-gen's critical path (fix D) ---")
# ===========================================================================
# The charge page's own model call runs inside pregenerate_intro, which the
# whole forge waits for. (1) It runs only when the chronicle is COMPLETE (the
# test that decides `generated`): a partial one is discarded and retried, and a
# second model call spent on it is time nobody gets back. (2) It is called
# with retries off and a short timeout, so a stalled llama costs one wait.
_saved = (pa._generate_intro, pa._generate_charge_body, pa._ai_client,
          os.environ.pop("SOVEREIGN_NO_LLM", None))
_charge_calls = []
try:
    pa._ai_client = object()
    pa._generate_charge_body = lambda f: (_charge_calls.append(1), "THE CHARGE PAGE")[1]
    pa._generate_intro = lambda f: {k: f"M {k}" for k, _ in pa._LLM_SLIDES}
    _sl, _gen = pa._build_intro_slides(facts_for("a trouble"))
    check("D2 a COMPLETE chronicle: the charge lane runs once, its page is the charge "
          "slide, and the chronicle counts as generated",
          _charge_calls == [1] and _gen
          and next(s for s in _sl if s["key"] == "charge")["body"] == "THE CHARGE PAGE")
    for _label, _reply in (("missing a real slide (the 'you' page)",
                            lambda f: {k: f"M {k}" for k, _ in pa._LLM_SLIDES if k != "you"}),
                           ("missing only the chronicle's own charge",
                            lambda f: {k: f"M {k}" for k, _ in pa._LLM_SLIDES if k != "charge"}),
                           ("one slide of many", lambda f: {"realm": "only the realm"}),
                           ("nothing parseable (None)", lambda f: None)):
        _charge_calls.clear()
        pa._generate_intro = _reply
        _sl, _gen = pa._build_intro_slides(facts_for("a trouble"))
        check(f"D2 a PARTIAL chronicle ({_label}): the charge lane is NOT called, and it "
              "is not counted as generated", _charge_calls == [] and not _gen)
finally:
    pa._generate_intro, pa._generate_charge_body, pa._ai_client = _saved[:3]
    if _saved[3] is not None:
        os.environ["SOVEREIGN_NO_LLM"] = _saved[3]


class _Completions:
    def __init__(self, log, tag):
        self.log, self.tag = log, tag

    def create(self, **kw):
        self.log.append((self.tag, kw))
        msg = types.SimpleNamespace(content="You go in to them.", reasoning_content="")
        return types.SimpleNamespace(choices=[types.SimpleNamespace(message=msg)])


class _Client:
    """Stands in for openai.OpenAI: `with_options` returns a copy that logs its
    options (as the real one does)."""
    def __init__(self, log, tag="base"):
        self.log, self.tag = log, tag
        self.chat = types.SimpleNamespace(completions=_Completions(log, tag))

    def with_options(self, **opts):
        self.log.append(("with_options", opts))
        return _Client(self.log, "opts")


class _PlainClient:
    """A test double with no with_options: called exactly as it always was."""
    def __init__(self, log):
        self.chat = types.SimpleNamespace(completions=_Completions(log, "plain"))


_log = []
_saved_cli, _saved_env = pa._ai_client, os.environ.pop("SOVEREIGN_NO_LLM", None)
try:
    pa._ai_client = _Client(_log)
    _body = pa._generate_charge_body(facts_for("a trouble"))
    _wo = [o for t, o in _log if t == "with_options"]
    _cr = [(t, kw) for t, kw in _log if t not in ("with_options",)]
    check("D2 _generate_charge_body calls the client through with_options(max_retries=0, "
          "timeout=30.0): a stalled llama costs one short wait, not the SDK's two retries "
          "on top of a long timeout",
          _wo == [{"max_retries": 0, "timeout": 30.0}] and len(_cr) == 1
          and _cr[0][0] == "opts" and _cr[0][1]["timeout"] == 30.0
          and _body == "You go in to them.", str(_log))
    _log.clear()
    pa._ai_client = _PlainClient(_log)
    check("D2 ...a client with no with_options (a test double) is called as it always was",
          pa._generate_charge_body(facts_for("a trouble")) == "You go in to them."
          and len(_log) == 1 and _log[0][0] == "plain")
    _kw = _log[0][1]
    check("D2 ...and the request body is untouched (model, temperature, max_tokens, "
          "thinking budget)",
          _kw["model"] == "default" and _kw["temperature"] == 0.7
          and _kw["max_tokens"] == 900
          and _kw["extra_body"] == {"thinking_budget_tokens": 0})
finally:
    pa._ai_client = _saved_cli
    if _saved_env is not None:
        os.environ["SOVEREIGN_NO_LLM"] = _saved_env
_real = __import__("openai").OpenAI(base_url="http://127.0.0.1:1/v1", api_key="x")
_ro = _real.with_options(max_retries=0, timeout=30.0)
check("D2 the real client (openai.OpenAI) has with_options and honours it "
      f"(default retries {_real.max_retries} -> {_ro.max_retries})",
      _real.max_retries > 0 and _ro.max_retries == 0)

# ===========================================================================
print("\n--- E/F: the graph, the dossier and the readers (a copy of the world) ---")
# ===========================================================================
_WORLD = os.environ.get("SOVEREIGN_WORLD_DIR")
if not _WORLD:
    print("  (SOVEREIGN_WORLD_DIR unset: the graph sections need a world copy; "
          "run through run_probes.py)")
else:
    import main  # noqa: E402

    from db import familiarity as fam  # noqa: E402
    from db import idle_engine as ie  # noqa: E402
    from db import secret_store as ss  # noqa: E402

    conn = main.conn

    def rows(q, p=None):
        res = conn.execute(q, p or {})
        out = []
        while res.has_next():
            out.append(res.get_next())
        return out

    def edge(t, a, b):
        return bool(rows(f"MATCH (a:Character {{id: $a}})-[r:{t}]->(b:Character {{id: $b}}) "
                         "RETURN a.id ORDER BY a.id LIMIT 1", {"a": a, "b": b}))

    def score(t, a, b):
        r = rows(f"MATCH (a:Character {{id: $a}})-[r:{t}]->(b:Character {{id: $b}}) "
                 "RETURN r.score ORDER BY r.score LIMIT 1", {"a": a, "b": b})
        return r[0][0] if r else None

    def drop(t, a, b):
        conn.execute(f"MATCH (a:Character {{id: $a}})-[r:{t}]->(b:Character {{id: $b}}) "
                     "DELETE r", {"a": a, "b": b})

    pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id "
               "LIMIT 1")[0][0]
    cands = rows("MATCH (c:Character) WHERE c.council_of = $p "
                 "AND coalesce(c.is_dead, false) = false "
                 "AND coalesce(c.is_placeholder, false) = false "
                 "RETURN c.id, c.name, c.roles ORDER BY c.id", {"p": pid})
    _ok_ids = {i for i, _n, _rl in cands}
    # The FIRST FIVE rows of the council circle are what the chronicle reads
    # (`council_rows[:5]`), so the pair is taken from those.
    _circle5 = [r for r in pa.player_circle("council").get("rows", [])[:5]
                if r.get("id") in _ok_ids and r.get("relation")]
    board_rows = [(r["id"], r["name"], r["relation"]) for r in _circle5]
    check(f"E the world copy has a council to test on ({len(board_rows)} of the first "
          "five seats are written souls)", len(board_rows) >= 2)
    if len(board_rows) >= 2:
        (ida, na, ra), (idb, nb, rb) = board_rows[0], board_rows[1]
        _rowa, _rowb = _circle5[0], _circle5[1]
        A = types.SimpleNamespace(id=ida, name=na)
        B = types.SimpleNamespace(id=idb, name=nb)
        cast = [{"id": ida, "role": "a"}, {"id": idb, "role": "b"}]

        # ---- E1: the feud ------------------------------------------------
        for t in ("IS_RIVAL", "IS_FRIEND", "IS_LOVER"):
            for x, y in ((ida, idb), (idb, ida)):
                drop(t, x, y)
        for x, y in ((pid, ida), (pid, idb), (ida, pid), (idb, pid)):
            drop("HAS_MET", x, y)
        for x, y in ((ida, idb), (idb, ida)):
            conn.execute("MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) "
                         "SET r.score = 10", {"a": x, "b": y})
        for x in (ida, idb):
            drop("KNOWS_NAME", pid, x)
        feud_line = oh.describe("feud", na, nb, ra, rb)
        realm = types.SimpleNamespace(opening_hook={
            "kind": "feud", "chars": (A, B), "cast": cast, "line": feud_line,
            "trait": None, "organic": False, "forced": {ida: -90, idb: -90}})
        out = oh.write_facts(conn, realm, pid)
        check("E1 the feud: IS_RIVAL is in the graph BOTH ways (written by the hook "
              "when the organic pass has not)",
              edge("IS_RIVAL", ida, idb) and edge("IS_RIVAL", idb, ida), str(out["notes"]))
        check("E1 ...and both OPINION_OF are past the line the writers use (<= -80)",
              score("OPINION_OF", ida, idb) <= -80 and score("OPINION_OF", idb, ida) <= -80,
              str((score("OPINION_OF", ida, idb), score("OPINION_OF", idb, ida))))
        check("E1 ...the lord has MET both (another soul's page lists a rivalry only "
              "with souls he has met)",
              all(rows("MATCH (a:Character {id: $a})-[:HAS_MET]-(b:Character {id: $b}) "
                       "RETURN a.id LIMIT 1", {"a": pid, "b": x}) for x in (ida, idb)),
              str(out["notes"]))
        check("E1 ...and can put a name to both (via 'opening', which no doctor eats)",
              all(rows("MATCH (a:Character {id: $a})-[r:KNOWS_NAME]->(b:Character {id: $b}) "
                       "WHERE r.via = 'opening' RETURN a.id LIMIT 1", {"a": pid, "b": x})
                  for x in (ida, idb)))
        check("E1 ...and the cast comes back so the painter can draw them",
              out["cast"] == [ida, idb])
        n_rival = len(rows("MATCH ()-[r:IS_RIVAL]->() RETURN r.rowid LIMIT 5")) if False else None
        out2 = oh.write_facts(conn, realm, pid)
        n1 = rows("MATCH (a:Character {id: $a})-[r:IS_RIVAL]->(b:Character {id: $b}) "
                  "RETURN count(r)", {"a": ida, "b": idb})[0][0]
        check("E1 a second run writes nothing twice (IS_RIVAL count stays 1)", n1 == 1,
              str(n1))
        dossier_a = pa.character_dossier(ida)
        rels = [r for r in dossier_a.get("relationships", [])
                if r["kind"] == "rival"]
        check("E1 THE DOSSIER shows it: the rival is listed on the councillor's own page "
              f"({[r['name'] for r in rels]})",
              any(r["id"] == idb for r in rels), str(dossier_a.get("relationships")))
        dossier_b = pa.character_dossier(idb)
        check("E1 ...and on the other's",
              any(r["id"] == ida and r["kind"] == "rival"
                  for r in dossier_b.get("relationships", [])))

        # ---- E2: the exposure --------------------------------------------
        for x, y in ((ida, idb), (idb, ida)):
            drop("IS_RIVAL", x, y)
            drop("IS_LOVER", x, y)
        for x in (ida, idb):
            drop("KNOWS_NAME", pid, x)
            conn.execute("MATCH (a:Character {id: $p})-[r:KNOWS_FACT]->(b:Character {id: $b}) "
                         "WHERE r.via = 'opening' DELETE r", {"p": pid, "b": x})
        ss.write(conn, ida, [])
        ss.write(conn, idb, [])
        ex_line = oh.describe("exposed", na, nb, ra, rb, "Adulterer")
        realm_x = types.SimpleNamespace(opening_hook={
            "kind": "exposed", "chars": (A, B), "cast": cast, "line": ex_line,
            "trait": "Adulterer", "organic": False, "forced": {}})
        SECRET_A = "I have lain with her these three winters, in the wool store."
        ss.add_and_write(conn, ida, SECRET_A, kind="Adulterer", with_id=idb, since="1064")
        out = oh.write_facts(conn, realm_x, pid)

        def fact_rows(x):
            return rows("MATCH (a:Character {id: $p})-[r:KNOWS_FACT]->(b:Character {id: $b}) "
                        "WHERE r.key = 'secret' AND r.via = 'opening' RETURN r.claim",
                        {"p": pid, "b": x})
        check("E2 the party who HOLDS a secret to read is given the lord's fact "
              "(KNOWS_FACT 'secret', via 'opening')", len(fact_rows(ida)) == 1,
              str(out["notes"]))
        check("E2 ...and the party who holds none is SKIPPED and it is SAID (a fact "
              "with nothing behind it is refused: it never happened)",
              len(fact_rows(idb)) == 0
              and any("holds no secret text" in n and nb in n for n in out["notes"]),
              str(out["notes"]))
        check("E2 ...and NO IS_LOVER is invented: the missing affair is REPORTED, not "
              "written (it is write_secret_pair_edges' to write)",
              not edge("IS_LOVER", ida, idb)
              and sum("NO IS_LOVER" in n for n in out["notes"]) == 2, str(out["notes"]))
        SECRET_B = "He comes to me by the back stair, and we say nothing of it."
        ss.add_and_write(conn, idb, SECRET_B, kind="Adulterer", with_id=ida, since="1064")
        for x, y in ((ida, idb), (idb, ida)):
            conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                         "CREATE (a)-[:IS_LOVER]->(b)", {"a": x, "b": y})
        out = oh.write_facts(conn, realm_x, pid)
        check("E2 once the second party holds a secret the next run gives them the "
              "fact too, and the first is not written twice",
              len(fact_rows(ida)) == 1 and len(fact_rows(idb)) == 1
              and not any("NO IS_LOVER" in n for n in out["notes"]), str(out["notes"]))
        oh.write_facts(conn, realm_x, pid)
        check("E2 ...and a third run adds nothing (write-once)",
              len(fact_rows(ida)) == 1 and len(fact_rows(idb)) == 1)
        d_a = pa.character_dossier(ida)
        hides = [r for r in d_a.get("soul_rows", []) if r.get("key") == "secret"]
        check("E2 THE DOSSIER shows it: 'What they hide' is on the councillor's page, "
              "the words the graph holds",
              hides and hides[0]["label"] == "What they hide" and SECRET_A in hides[0]["text"],
              str(d_a.get("soul_rows")))
        d_b = pa.character_dossier(idb)
        check("E2 ...and on the other party's",
              any(r.get("key") == "secret" and SECRET_B in r["text"]
                  for r in d_b.get("soul_rows", [])))

        # ---- E3: a stranger is NAMED to the lord, never MET (fix B) ---------
        # An exposure needs only ONE party in the lord's hall; the other can be
        # anyone in the realm. HAS_MET for a stranger lets his portrait be painted
        # and his face recognised on sight: the hook gives the NAME, not the face.
        import portrait_engine as _pe_face
        from db import placeholder_generator as _pg_e3
        _fam_ids = pa._family_ids(pa._family_of(pid))

        def met_with(x):
            return bool(rows("MATCH (a:Character {id: $a})-[:HAS_MET]-(b:Character {id: $b}) "
                             "RETURN a.id ORDER BY a.id LIMIT 1", {"a": pid, "b": x}))

        def _scan_strangers():
            found = []
            for _sid, _sname in rows(
                    "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                    "AND coalesce(c.is_placeholder, false) = false "
                    "AND coalesce(c.council_of, '') <> $p AND c.id <> $p "
                    "RETURN c.id, c.name ORDER BY c.id LIMIT 600", {"p": pid}):
                if _sid in _fam_ids or met_with(_sid):
                    continue
                found.append((_sid, _sname))
                if len(found) == 2:
                    break
            return found

        _minted_e3 = []
        try:
            _strangers = _scan_strangers()
            if len(_strangers) < 2:
                # An unplayed world only enriches the lord's already-met circle;
                # mint the unmet non-kin enriched fixture souls E3 needs on this copy.
                _d_rows = rows("MATCH (g:GameState) RETURN g.current_date")
                _today_e3 = (_d_rows[0][0] if _d_rows and _d_rows[0][0]
                             else datetime.date(1066, 1, 1))
                for _fid, _fname in (("ch_e3_stranger_1", "Oswin Atwood"),
                                     ("ch_e3_stranger_2", "Gervase Brook")):
                    if len(_strangers) + len(_minted_e3) >= 2:
                        break
                    if rows("MATCH (c:Character {id: $id}) RETURN c.id", {"id": _fid}):
                        continue
                    _pg_e3.insert_placeholder_char(
                        conn, _fid, _fname, _pg_e3.generate_dob(30, _today_e3),
                        "Male", is_noble=False, roles=["Resident"])
                    conn.execute("MATCH (c:Character {id: $id}) SET c.is_placeholder = false",
                                 {"id": _fid})
                    _minted_e3.append(_fid)
                _strangers = _scan_strangers()
            check("E3 the world copy has two souls the lord has never met and who are no kin "
                  "of his (to play the stranger and the kinsman)", len(_strangers) == 2)
            if len(_strangers) == 2:
                (sid, sname), (kid, kname) = _strangers
                S_ = types.SimpleNamespace(id=sid, name=sname)
                K_ = types.SimpleNamespace(id=kid, name=kname, age=30)
                L_ = types.SimpleNamespace(id=pid, name="the lord")
                SECRET_S = "I go to him by the mill lane after vespers, and tell no priest."
                ss.add_and_write(conn, sid, SECRET_S, kind="Adulterer", with_id=ida, since="1064")
                ss.add_and_write(conn, kid, SECRET_S, kind="Adulterer", with_id=ida, since="1064")
                for x in (ida, sid, kid):
                    for y, z in ((pid, x), (x, pid)):
                        drop("HAS_MET", y, z)
                    drop("KNOWS_NAME", pid, x)
                    conn.execute("MATCH (a:Character {id: $p})-[r:KNOWS_FACT]->(b:Character {id: $b}) "
                                 "WHERE r.via = 'opening' DELETE r", {"p": pid, "b": x})
                line3 = oh.describe("exposed", na, sname, ra, None, "Adulterer")
                cast3 = [{"id": ida, "role": "a"}, {"id": sid, "role": "b"}]
                realm3 = types.SimpleNamespace(opening_hook={
                    "kind": "exposed", "chars": (A, S_), "cast": cast3, "line": line3,
                    "trait": "Adulterer", "organic": False, "forced": {}},
                    characters=[])
                out3 = oh.write_facts(conn, realm3, pid)
                check("E3 the councillor party is MET (his council is his hall)", met_with(ida),
                      str(out3["notes"]))
                check("E3 ...the stranger party is NOT: no HAS_MET is minted for a face the "
                      "lord has not seen", not met_with(sid), str(out3["notes"]))
                check("E3 ...he is NAMED to the lord all the same (KNOWS_NAME via 'opening'), "
                      "as the line speaks it aloud",
                      bool(rows("MATCH (a:Character {id: $a})-[r:KNOWS_NAME]->(b:Character {id: $b}) "
                                "WHERE r.via = 'opening' RETURN a.id LIMIT 1",
                                {"a": pid, "b": sid})), str(out3["notes"]))
                check("E3 ...and the affair is still the matter: KNOWS_FACT 'secret' for BOTH",
                      all(len(rows("MATCH (a:Character {id: $p})-[r:KNOWS_FACT]->(b:Character "
                                   "{id: $b}) WHERE r.key = 'secret' AND r.via = 'opening' "
                                   "RETURN r.claim", {"p": pid, "b": x})) == 1 for x in (ida, sid)),
                      str(out3["notes"]))
                check("E3 ...only the met soul is handed to the painter (cast), and the note "
                      "SAYS the stranger was named, not met",
                      out3["cast"] == [ida]
                      and any(sname in n and "not marked as met" in n for n in out3["notes"]),
                      str((out3["cast"], out3["notes"])))
                check("E3 ...so the stranger's face has no dossier portrait to hang "
                      "(portrait_engine.may_paint asks HAS_MET)",
                      not _pe_face.may_paint(conn, sid))
                # a KINSMAN (an entry hung off the lord in the forge's realm) is his hall
                realm3k = types.SimpleNamespace(opening_hook={
                    "kind": "exposed", "chars": (K_, S_),
                    "cast": [{"id": kid, "role": "a"}, {"id": sid, "role": "b"}],
                    "line": line3, "trait": "Adulterer", "organic": False, "forced": {}},
                    characters=[{"char": K_, "role": None, "relation": "Sibling",
                                 "relative_to": L_}])
                out3k = oh.write_facts(conn, realm3k, pid)
                check("E3 a KINSMAN (hall_ids: an entry hung off the lord) is met though he "
                      "sits on no council, and the stranger beside him is still not",
                      met_with(kid) and not met_with(sid) and out3k["cast"] == [kid],
                      str(out3k))
                # a feud is two councillors: both met, both painted (unchanged)
                for x in (ida, idb):
                    for y, z in ((pid, x), (x, pid)):
                        drop("HAS_MET", y, z)
                out3f = oh.write_facts(conn, types.SimpleNamespace(opening_hook={
                    "kind": "feud", "chars": (A, B), "cast": cast, "line": feud_line,
                    "trait": None, "organic": False, "forced": {}}, characters=[]), pid)
                check("E3 a feud's two councillors are both met and both painted, as before",
                      out3f["cast"] == [ida, idb] and met_with(ida) and met_with(idb))
                for x in (sid, kid):
                    for y, z in ((pid, x), (x, pid)):
                        drop("HAS_MET", y, z)
                for x, y in ((ida, idb), (idb, ida)):     # leave the pair as E2 left it
                    drop("IS_RIVAL", x, y)
        finally:
            for _fid in _minted_e3:
                conn.execute("MATCH (c:Character {id: $id}) DETACH DELETE c",
                             {"id": _fid})

        # ---- F: the readers ----------------------------------------------
        fort = ((pa._home_fort_of(pid) or {}).get("id")
                or ie.fort_of_room(conn, main.character_locations.get(pid)))
        county = pa._county_of_chain(pa._capital_chain(pid))
        blob0 = rows("MATCH (l:LocationNode {id: $id}) RETURN l.blob", {"id": county})[0][0]
        check("F the lord's county and fort are found", bool(county) and bool(fort))

        def stamp(line, kind, trait=None):
            b = json.loads(blob0) if blob0 else {}
            b["issue"], b["issue_kind"], b["issue_cast"] = line, kind, cast
            if trait:
                b["issue_trait"] = trait
            else:
                b.pop("issue_trait", None)
            conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b",
                         {"id": county, "b": json.dumps(b)})

        def clear_matter():
            conn.execute("MATCH (e:EventNode {id: $id}) DETACH DELETE e",
                         {"id": cs.matter_id(fort)})

        import datetime as _dt
        # ensure_matter hears the player's acute MONEY matter first (council_
        # session._fiscal_matter), and a world whose lord is under fiscal
        # pressure (northwatchmoor) mints that node instead of the county's
        # trouble. This section tests the hook line becoming the standing
        # matter, so the fiscal beat is held off here and restored after.
        _fiscal_real = cs._fiscal_matter
        cs._fiscal_matter = lambda *a_, **k_: None
        try:
            # F1: the EXPOSED hook
            stamp(ex_line, "exposed", "Adulterer")
            check("F council_session.county_trouble reads the hook's line",
                  cs.county_trouble(conn, fort) == ex_line)
            check("F ...through a query that orders before it limits (AGENTS query law)",
                  "ORDER BY county.id LIMIT 1" in inspect.getsource(cs.county_trouble)
                  and "ORDER BY county.id" in inspect.getsource(main._speaker_county_trouble))
            clear_matter()
            # crime-flow W1: on Day 1 the steward's opening works proposal leads the sitting;
            # the hook's standing matter leads from Day 2 (still inside HOOK_DAYS)
            ev = cs.ensure_matter(conn, fort, _dt.date(1066, 1, 2))
            check("F ...and the standing matter is minted from it: the chair opens on "
                  "the very line", cs.matter_line(conn, ev) == ex_line)
            check("F ...the chair says it whole, no stop doubled",
                  clean(cs.opening_words("Tangwystl", "The Council Hall",
                                         cs.matter_line(conn, ev)).replace(ex_line, "L")))
            f = pa._intro_facts()
            check("F the chronicle's facts carry the hook (kind, cast, trait) and the "
                  "SAME line as the matter",
                  (f["land"].get("hook") or {}).get("kind") == "exposed"
                  and [c["id"] for c in f["land"]["hook"]["cast"]] == [ida, idb]
                  and f["land"]["hook"]["trait"] == "Adulterer"
                  and f["land"]["issue"] == ex_line and f["sitting"]["matter"] == ex_line)
            hk = f.get("hooks") or []
            check("F the charge lane tells the exposed pair FIRST and ONCE, with the "
                  "hook's own word for it: 'known to the whole hall', not 'kept close'",
                  hk and na in hk[0]["fact"] and nb in hk[0]["fact"]
                  and "known to the whole hall" in hk[0]["fact"]
                  and "kept close" not in hk[0]["fact"].replace("not kept close", "")
                  and sum(1 for h in hk if na in h["fact"] and nb in h["fact"]) == 1,
                  str(hk))
            check("F ...no OTHER hook line names either of them (the matter line "
                  "already does)",
                  not any((na in h["fact"] or nb in h["fact"]) for h in hk[1:]), str(hk))
            cf = pa._charge_facts(f)
            check("F ...and the charge lane's dossier prints the matter AND the fact",
                  ex_line in cf and hk[0]["fact"] in cf
                  and "Further facts of the house" in cf)
            check("F ...but the one-call chronicle's dossier is not handed the "
                  "hook fact", hk[0]["fact"] not in pa._intro_fact_block(f))
            charge = pa._intro_template_body("charge", f)
            check("F ...the template charge page carries the matter and the fact's "
                  "plain form", ex_line in charge and hk[0]["plain"] in charge)
            # no IS_LOVER, no line: the fact is gated on the graph
            drop("IS_LOVER", ida, idb)
            drop("IS_LOVER", idb, ida)
            f2 = pa._intro_facts()
            check("F the exposed hook line is GATED ON THE GRAPH: with no IS_LOVER "
                  "between them the charge lane says nothing of them",
                  not any(na in h["fact"] and nb in h["fact"] for h in f2["hooks"]))
            for x, y in ((ida, idb), (idb, ida)):
                conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                             "CREATE (a)-[:IS_LOVER]->(b)", {"a": x, "b": y})

            # F2: the FEUD hook
            stamp(feud_line, "feud")
            for x, y in ((ida, idb), (idb, ida)):
                conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                             "CREATE (a)-[:IS_RIVAL]->(b)", {"a": x, "b": y})
            clear_matter()
            # crime-flow W1: on Day 1 the steward's opening works proposal leads the sitting;
            # the hook's standing matter leads from Day 2 (still inside HOOK_DAYS)
            ev = cs.ensure_matter(conn, fort, _dt.date(1066, 1, 2))
            check("F the feud: the standing matter is the feud line",
                  cs.matter_line(conn, ev) == feud_line)
            f3 = pa._intro_facts()
            check("F the feud: the facts carry kind 'feud', the cast and no trait",
                  (f3["land"].get("hook") or {}).get("kind") == "feud"
                  and f3["land"]["hook"]["trait"] is None)
            check("F ...and the charge lane gives NO second hook line to the same two "
                  "souls (the board's rival-pair hook would repeat the matter line)",
                  not any(na in h["fact"] and nb in h["fact"] for h in f3["hooks"]),
                  str(f3["hooks"]))
            cf3 = pa._charge_facts(f3)
            check("F ...but still prints the matter line", feud_line in cf3)
            # THE SAME PAIR, the charge hook function alone (the two rows only, so
            # the lord's own bonds cannot crowd it out of the two-hook cap):
            _two = [_rowa, _rowb]
            _plain = pa._intro_charge_hooks(pid, _two, {}, None, False)
            _with_feud = pa._intro_charge_hooks(
                pid, _two, {}, None, False,
                opening={"kind": "feud", "cast": cast, "trait": None})
            check("F with NO hook the board's rival-pair line is told as it always was "
                  "(both at the board, rivals of each other)",
                  any(na in h["fact"] and nb in h["fact"] and "rivals of each other"
                      in h["fact"] for h in _plain), str(_plain))
            check("F ...and with the feud as the matter it is NOT told a second time",
                  not any(na in h["fact"] or nb in h["fact"] for h in _with_feud)
                  and len(_plain) > len(_with_feud), str(_with_feud))
            # a plain county keeps today's behaviour
            b = json.loads(blob0) if blob0 else {}
            b["issue"] = "the roads want mending and the bridges are old"
            for k in ("issue_kind", "issue_cast", "issue_trait"):
                b.pop(k, None)
            conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b",
                         {"id": county, "b": json.dumps(b)})
            f4 = pa._intro_facts()
            # crime-flow W1: on Day 1 a county with no crime hook pages the steward's
            # opening works proposal (db/opening_works.py) as its matter, when one stands;
            # with none, the plain line reads exactly as it did
            from db import opening_works as _ow4
            _ow4_rec = _ow4.live(conn, pid)
            if _ow4_rec:
                _ow4_f = _ow4.facts(conn, pid, _ow4_rec)
                check("F a plain county line carries no crime hook: Day 1 pages the steward's "
                      "opening works proposal as the sitting's matter",
                      (f4["land"].get("hook") or {}).get("kind") == "opening_works"
                      and bool(_ow4_f) and f4["land"]["issue"] == _ow4_f[0]
                      and f4["sitting"]["matter"] == f4["land"]["issue"], str(f4["land"]))
            else:
                check("F a plain county line carries no hook (land['hook'] is None) and "
                      "reads exactly as it did",
                      f4["land"].get("hook") is None
                      and f4["land"]["issue"] == "the roads want mending and the bridges are old"
                      and f4["sitting"]["matter"] == f4["land"]["issue"])

            # ---- F5: THE LINE EXPIRES (fix A) ---------------------------------
            # One helper, oh.live_issue, that every reader asks. The hook's line
            # while it is TRUE (before issue_until, every cast soul alive, a feud's
            # pair still seated under the lord and still rivals, an exposure's pair
            # still lovers), else the county's own line (issue_plain).
            _date0 = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]
            _today = _dt.date(1066, 1, 15)          # a day > 10: the readers' own ladder is quiet

            def set_date(d):
                conn.execute("MATCH (g:GameState) SET g.current_date = $d", {"d": d})

            PLAIN = "the garrison is under-strength and the watch has grown slack"
            SOON = (_today + _dt.timedelta(days=16)).isoformat()

            def stamp5(kind, line, until=SOON, plain=PLAIN, trait=None, cast_=None):
                b = json.loads(blob0) if blob0 else {}
                b.update({"issue": line, "issue_kind": kind,
                          "issue_cast": cast if cast_ is None else cast_,
                          "issue_plain": plain, "issue_until": until})
                if trait:
                    b["issue_trait"] = trait
                else:
                    b.pop("issue_trait", None)
                conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b",
                             {"id": county, "b": json.dumps(b)})
                return json.dumps(b)

            def mk(t, x, y):
                conn.execute(f"MATCH (a:Character {{id: $a}}), (b:Character {{id: $b}}) "
                             f"CREATE (a)-[:{t}]->(b)", {"a": x, "b": y})

            def both_bond(t, present):
                for x, y in ((ida, idb), (idb, ida)):
                    drop(t, x, y)
                    if present:
                        mk(t, x, y)

            def setc(cid_, col, val):
                conn.execute(f"MATCH (c:Character {{id: $id}}) SET c.{col} = $v",
                             {"id": cid_, "v": val})

            roles_a = rows("MATCH (c:Character {id: $id}) RETURN c.roles", {"id": ida})[0][0]
            roles_b = rows("MATCH (c:Character {id: $id}) RETURN c.roles", {"id": idb})[0][0]
            _seats = oh.seat_titles()
            check("F5 the two councillors under test hold seat titles "
                  f"({roles_a}, {roles_b})",
                  any(r in _seats for r in roles_a) and any(r in _seats for r in roles_b))
            check("F5 oh.seat_titles() is population_engine's own council titles (a "
                  "runtime reader cannot import that module, so the set is pinned here)",
                  _seats == pe._council_titles())

            try:
                set_date(_today)
                # --- the feud ---
                both_bond("IS_RIVAL", True)
                B_ok = stamp5("feud", feud_line)
                check("F5 a feud still TRUE is returned unchanged (the hook's line)",
                      oh.live_issue(conn, B_ok) == feud_line
                      and oh.live_hook(conn, B_ok)["kind"] == "feud"
                      and oh.live_issue(conn, json.loads(B_ok)) == feud_line)
                for until, live in (((_today + _dt.timedelta(days=1)).isoformat(), True),
                                    (_today.isoformat(), False),
                                    ((_today - _dt.timedelta(days=1)).isoformat(), False)):
                    got = oh.live_issue(conn, stamp5("feud", feud_line, until=until))
                    check(f"F5 feud, issue_until {until} on {_today}: "
                          + ("still the hook's line" if live else "back to the county's own line"),
                          got == (feud_line if live else PLAIN), got)
                B = stamp5("feud", feud_line)
                setc(idb, "is_dead", True)
                check("F5 feud: a cast soul DIES -> the county's own line",
                      oh.live_issue(conn, B) == PLAIN and oh.live_hook(conn, B) is None)
                setc(idb, "is_dead", False)
                setc(ida, "council_of", "")
                check("F5 feud: one LOSES HIS SEAT under the lord (council_of cleared) -> "
                      "the county's own line", oh.live_issue(conn, B) == PLAIN)
                setc(ida, "council_of", pid)
                setc(idb, "roles", ["Jester"])
                check("F5 feud: one LOSES HIS OFFICE (only a court retinue title left) -> "
                      "the county's own line", oh.live_issue(conn, B) == PLAIN)
                setc(idb, "roles", roles_b)
                setc(ida, "council_of", idb)
                setc(idb, "council_of", idb)
                check("F5 feud: the pair sit under a ruler who is no longer the Player -> "
                      "the county's own line", oh.live_issue(conn, B) == PLAIN)
                setc(ida, "council_of", pid)
                setc(idb, "council_of", pid)
                check("F5 feud: ...and restored, the hook's line is back (each cause tested "
                      "alone)", oh.live_issue(conn, B) == feud_line)
                drop("IS_RIVAL", idb, ida)
                check("F5 feud: the rivalry half-forgiven (one direction severed) still "
                      "stands: the game's own bond test is undirected",
                      oh.live_issue(conn, B) == feud_line)
                both_bond("IS_RIVAL", False)
                check("F5 feud: the pair RECONCILE (no IS_RIVAL between them) -> the county's "
                      "own line", oh.live_issue(conn, B) == PLAIN
                      and oh.live_issue(conn, stamp5("feud", feud_line, plain=None)) == ""
                      and oh.live_issue(conn, stamp5("feud", feud_line, plain="")) == "")
                both_bond("IS_RIVAL", True)

                # --- the exposure ---
                both_bond("IS_LOVER", True)
                X_ok = stamp5("exposed", ex_line, trait="Adulterer")
                check("F5 an exposure still TRUE is returned unchanged",
                      oh.live_issue(conn, X_ok) == ex_line)
                setc(ida, "council_of", "")
                setc(ida, "roles", ["Jester"])
                check("F5 exposure: seats do not matter (a scandal needs no council seat) "
                      "-> still the hook's line", oh.live_issue(conn, X_ok) == ex_line)
                setc(ida, "council_of", pid)
                setc(ida, "roles", roles_a)
                setc(ida, "is_dead", True)
                check("F5 exposure: a party DIES -> the county's own line",
                      oh.live_issue(conn, X_ok) == PLAIN)
                setc(ida, "is_dead", False)
                check("F5 exposure: past issue_until -> the county's own line",
                      oh.live_issue(conn, stamp5("exposed", ex_line, trait="Adulterer",
                                                 until=(_today - _dt.timedelta(days=3)).isoformat()))
                      == PLAIN)
                both_bond("IS_LOVER", False)
                check("F5 exposure: they are no longer lovers (no IS_LOVER) -> the county's "
                      "own line", oh.live_issue(conn, X_ok) == PLAIN)
                both_bond("IS_LOVER", True)

                # --- a plain county line, a malformed hook, an unreadable blob ---
                plain_blob = {"issue": "the roads want mending", "issue_plain": "x",
                              "issue_until": "1000-01-01"}
                check("F5 a PLAIN county line (no issue_kind) is returned exactly as stored, "
                      "whatever else is in the blob",
                      oh.live_issue(conn, plain_blob) == "the roads want mending"
                      and oh.live_hook(conn, plain_blob) is None
                      and oh.live_issue(conn, {"issue": None}) == ""
                      and oh.live_issue(conn, {}) == "")
                check("F5 a malformed hook (one cast soul, or an unknown kind) is treated as "
                      "the plain line it is",
                      oh.live_issue(conn, {"issue": "L", "issue_kind": "feud",
                                           "issue_cast": cast[:1], "issue_plain": "P"}) == "L"
                      and oh.live_issue(conn, {"issue": "L", "issue_kind": "war",
                                               "issue_cast": cast, "issue_plain": "P"}) == "L")
                # (blob=None reads the lord's own county since 1b2e5c1f - not a
                # malformed blob, so it is no longer asked here)
                check("F5 an unreadable blob is '' and never raises",
                      oh.live_issue(conn, "{not json") == ""
                      and oh.live_issue(conn, "[1, 2]") == "" and oh.live_issue(conn, 7) == "")
                check("F5 ANY error inside the check falls back to the STORED line (a "
                      "connection that cannot answer, a garbled date)",
                      oh.live_issue(None, B_ok) == feud_line
                      and oh.live_issue(conn, stamp5("feud", feud_line, until="soon")) == feud_line)

                # --- every reader, through the same helper ---
                clear_matter()
                B_live = stamp5("feud", feud_line)
                _saved_h = (main.finance_model.HARVEST_BASE, main.finance_model.HARVEST_SPAN)
                main.finance_model.HARVEST_BASE, main.finance_model.HARVEST_SPAN = 1.0, 0.0
                # ... and no regional drought (scarcity v2.1): a dry year's x0.75 would put the
                # "harvest came in thin" line ahead of the hook
                from db import weather as _w5
                _saved_dm = _w5.DROUGHT_MULT
                _w5.DROUGHT_MULT = 1.0
                try:
                    check("F5 reader main._speaker_county_trouble: the hook's line while true "
                          "(this is what every NPC in the county is told)",
                          main._speaker_county_trouble(conn, pid) == feud_line)
                    check("F5 reader council_session.county_trouble: the same",
                          cs.county_trouble(conn, fort) == feud_line)
                    f5 = pa._intro_facts()
                    check("F5 reader player_api._intro_facts: line, hook and the sitting's "
                          "matter, the same",
                          f5["land"]["issue"] == feud_line
                          and (f5["land"]["hook"] or {}).get("kind") == "feud"
                          and f5["sitting"]["matter"] == feud_line)
                    stamp5("feud", feud_line, until=(_today - _dt.timedelta(days=1)).isoformat())
                    check("F5 reader main._speaker_county_trouble: EXPIRED -> the county's own "
                          "line; villagers no longer speak of it",
                          main._speaker_county_trouble(conn, pid) == PLAIN)
                    check("F5 reader council_session.county_trouble: EXPIRED -> the county's "
                          "own line, so a sitting first convened now is on the county's "
                          "own matter", cs.county_trouble(conn, fort) == PLAIN)
                    f5x = pa._intro_facts()
                    check("F5 reader player_api._intro_facts: EXPIRED -> the county's own "
                          "line, no hook, and the sitting's matter agrees",
                          f5x["land"]["issue"] == PLAIN and f5x["land"]["hook"] is None
                          and f5x["sitting"]["matter"] == PLAIN)
                    stamp5("exposed", ex_line, trait="Adulterer", until=(_today - _dt.timedelta(days=1)).isoformat(),
                           plain=None)
                    check("F5 readers: an expired hook whose county had no line of its own "
                          "is silence, in all three",
                          main._speaker_county_trouble(conn, pid) == ""
                          and cs.county_trouble(conn, fort) == ""
                          and not pa._intro_facts()["land"]["issue"])
                    stamp5("exposed", ex_line, trait="Adulterer",
                           until=(_today - _dt.timedelta(days=1)).isoformat())
                    check("F5 ...and an EXPIRED exposure is not told on the charge page as "
                          "'known to the whole hall'",
                          not any("known to the whole hall" in h["fact"]
                                  for h in pa._intro_facts()["hooks"]))
                    both_bond("IS_LOVER", False)
                    stamp5("exposed", ex_line, trait="Adulterer")
                    check("F5 readers: the pair no longer lovers, still within the 30 days -> "
                          "the county's own line in all three",
                          main._speaker_county_trouble(conn, pid) == PLAIN
                          and cs.county_trouble(conn, fort) == PLAIN
                          and pa._intro_facts()["land"]["issue"] == PLAIN)
                    both_bond("IS_LOVER", True)
                    b = json.loads(blob0) if blob0 else {}
                    b["issue"] = "the roads want mending and the bridges are old"
                    for k in ("issue_kind", "issue_cast", "issue_trait", "issue_plain",
                              "issue_until"):
                        b.pop(k, None)
                    conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b",
                                 {"id": county, "b": json.dumps(b)})
                    check("F5 readers: a world with NO hook is untouched in all three",
                          main._speaker_county_trouble(conn, pid)
                          == "the roads want mending and the bridges are old"
                          and cs.county_trouble(conn, fort)
                          == "the roads want mending and the bridges are old"
                          and pa._intro_facts()["land"]["issue"]
                          == "the roads want mending and the bridges are old")
                finally:
                    main.finance_model.HARVEST_BASE, main.finance_model.HARVEST_SPAN = _saved_h
                    _w5.DROUGHT_MULT = _saved_dm
            finally:
                set_date(_date0)
                for _c, _col, _v in ((idb, "is_dead", False), (ida, "is_dead", False),
                                     (ida, "council_of", pid), (idb, "council_of", pid)):
                    setc(_c, _col, _v)
                setc(ida, "roles", roles_a)
                setc(idb, "roles", roles_b)
        finally:
            cs._fiscal_matter = _fiscal_real
            conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b",
                         {"id": county, "b": blob0 or ""})
            try:
                clear_matter()
            except Exception:
                pass

        # ---- H: the charge page's board loop and the household (fix E) -----
        # A wife (or concubine, or betrothed) who sits on the lord's own council
        # is his lover by MARRIAGE. lover_is_open is False the moment either is
        # married, so the page called her "an affair kept between the two of
        # you". The kin loop already skips them; the board loop did not.
        _bond_kept = {t: [(x, y) for x, y in ((ida, pid), (pid, ida)) if edge(t, x, y)]
                      for t in ("IS_LOVER", "IS_RIVAL")}
        try:
            for t in ("IS_LOVER", "IS_RIVAL"):
                for x, y in ((ida, pid), (pid, ida)):
                    drop(t, x, y)
            for x, y in ((ida, pid), (pid, ida)):
                conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                             "CREATE (a)-[:IS_LOVER]->(b)", {"a": x, "b": y})

            def lover_lines(fam_):
                return [h for h in pa._intro_charge_hooks(pid, [_rowa], fam_, None, False)
                        if na in h["fact"] or na in h["plain"]]
            _ctl = lover_lines({})
            check("H [control] a councillor who is his lover and no kin of his is told "
                  "as ever: 'also your lover'",
                  len(_ctl) == 1 and "also your lover" in _ctl[0]["fact"], str(_ctl))
            for _rel in ("Spouse", "Concubine", "Betrothed"):
                check(f"H a {_rel.lower()} on his council is NOT called his lover (or "
                      "her marriage an affair): no hook line for her",
                      lover_lines({_rel: [(ida, na)]}) == [], str(lover_lines({_rel: [(ida, na)]})))
            check("H ...but a councillor who is merely another's kin in the map "
                  "(a Parent/Child/Sibling entry) is unchanged: the board loop's lover "
                  "line still stands (only the marriage bonds are household)",
                  len(lover_lines({"Sibling": [(ida, na)]})) == 1)
            for x, y in ((ida, pid), (pid, ida)):
                drop("IS_LOVER", x, y)
                conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                             "CREATE (a)-[:IS_RIVAL]->(b)", {"a": x, "b": y})
            _rv = lover_lines({"Spouse": [(ida, na)]})
            check("H a spouse who is his RIVAL is still a hook (only the lover hook is "
                  "skipped for a household soul)",
                  len(_rv) == 1 and "rival" in _rv[0]["fact"], str(_rv))
        finally:
            for t in ("IS_LOVER", "IS_RIVAL"):
                for x, y in ((ida, pid), (pid, ida)):
                    drop(t, x, y)
                for x, y in _bond_kept[t]:
                    conn.execute(f"MATCH (a:Character {{id: $a}}), (b:Character {{id: $b}}) "
                                 f"CREATE (a)-[:{t}]->(b)", {"a": x, "b": y})

        # ---- I: placeholder thieves, zero-gold motive gate & E2E whodunnit ----
        from db import (case_trail as _ct, cover_up as _cu, deeds as _dd, finance_engine as _fe,
                        justice_engine as _je, officer_missions as _om, opening_crimes as _oc,
                        placeholder_generator as _pg_i, purse as _pu, search as _sr, testimony as _ts)
        _dd.configure(conn)
        _is_ph = lambda c: bool(rows("MATCH (c:Character {id: $c}) RETURN c.is_placeholder", {"c": c})[0][0])
        _tid_i = (rows("MATCH (p:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id ORDER BY t.id LIMIT 1", {"p": pid}) or [[""]])[0][0]
        _d0_i = _date0 or _dt.date(1066, 1, 1)
        _m_i = [{"cid": i, "role_key": rk, "rank": rn, "age": 28, "bed": "r_oc", "traits": tr, "is_placeholder": ph}
                for i, rk, rn, tr, ph in (
                    ("ch_oc_enr", "courtier", "courtier", set(), False), ("ch_oc_hon", "chambermaid", "low", {"Honest"}, True),
                    ("ch_oc_grd", "cook", "skilled", {"Greedy"}, True), ("ch_oc_thf", "groom", "low", {"Thief"}, True),
                    ("ch_oc_grg", "porter", "low", set(), True))]
        for _m in _m_i:
            _pg_i.insert_placeholder_char(conn, _m["cid"], _m["cid"], _pg_i.generate_dob(28, _d0_i),
                                          "Male", is_noble=not _m["is_placeholder"], roles=["Resident"])
            if not _m["is_placeholder"]:
                conn.execute("MATCH (c:Character {id: $i}) SET c.is_placeholder = false, c.gold = 10", {"i": _m["cid"]})
        conn.execute("MATCH (a:Character {id: 'ch_oc_grg'}), (b:Character {id: $p}) CREATE (a)-[:OPINION_OF {score: -20}]->(b)", {"p": pid})
        _real_pick, _real_h01 = _oc._pick_thief, _cu._h01
        try:
            _mot = _oc._motives(conn, pid, _m_i)
            check("I _motives: Honest/0g placeholder=0; Greedy/Thief/grudge/0g>0; enriched<24g=+1",
                  _mot == {"ch_oc_enr": 1, "ch_oc_hon": 0, "ch_oc_grd": 2, "ch_oc_thf": 4, "ch_oc_grg": 2}, str(_mot))
            _picks = {_oc._pick_thief(conn, f"oc_s_{k}", _m_i[:3], "chest_short", set()) for k in range(40)}
            check("I _pick_thief: bedded placeholder competes with enriched (0g honest skipped) and stays placeholder",
                  _picks == {"ch_oc_enr", "ch_oc_grd"} and _is_ph("ch_oc_grd"), f"{_picks} ph={_is_ph('ch_oc_grd')}")
            _wpool = [{"cid": i, "role_key": rk, "rank": "garrison", "age": 30, "is_placeholder": ph}
                      for i, rk, ph in (("w_cap", "guard_sergeant", False), ("w_grd", "guard", True))]
            check("I _pick_witness: placeholder night watch competes fairly with enriched watch",
                  {_oc._pick_witness(f"oc_w_{k}", _wpool, set()) for k in range(40)} == {"w_cap", "w_grd"})
            _oc._pick_thief = lambda cn, p, ms, k, ex: _real_pick(cn, p, ms, k, set(ex) | {m["cid"] for m in ms if not m.get("is_placeholder")})
            _hp = _oc._h(pid)
            for _dk in ("chest", "strongbox", "chamber"):
                conn.execute("MATCH (d:Deed {id: $i}) DETACH DELETE d", {"i": f"deed_opening_{_dk}_{_hp}"})
            conn.execute("MATCH (l:LedgerNode) WHERE l.id CONTAINS $k DETACH DELETE l", {"k": f"opening_chest_{_hp}"})
            if _tid_i and _pu.balance(conn, (_pu.TITLE, _tid_i)) < 360:
                conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 600", {"t": _tid_i})
            _v0 = (_oc._victims(conn, {"pid": pid, "meta": {}}, _oc._household(conn, fort)) or [None])[0]
            if _v0 and _oc._fill_box(conn, _v0) < _oc.BOX_MIN_D:
                conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 300", {"c": _v0["cid"]})
            _sord, _res = _d0_i.toordinal(), {}
            for _k, _fn in (("chest_short", _oc._chest_short), ("strongbox_forced", _oc._strongbox_forced), ("chamber_theft", _oc._chamber_theft)):
                _mk_i = _fn(conn, {"pid": pid, "title_id": _tid_i, "county_id": county, "county_name": "", "fort_id": fort, "start_ord": _sord, "meta": {}, "notes": []})
                _did_i = (_mk_i or {}).get("deed_id") or ""
                _th_i = next((c for c, r in _dd.involved(conn, _did_i) if r in _dd.DOER_ROLES), "") if _did_i else ""
                _res[_k] = (_mk_i, _did_i, _th_i, _is_ph(_th_i) if _th_i else False)
            check("I E2E all 3 whodunnits run cleanly on an is_placeholder=True thief (zero flip)",
                  all(all(r) for r in _res.values()), str({k: (bool(v[0]), v[2], v[3]) for k, v in _res.items()}))
            _mk_c, _did_c, _th_c, _ = _res["chamber_theft"]
            if _mk_c and _th_c:
                _bed_c = (rows("MATCH (c:Character {id: $c})-[:SLEEPS_AT]->(r:LocationNode) RETURN r.id ORDER BY r.id LIMIT 1", {"c": _th_c}) or [[""]])[0][0]
                _cid_c = _je.open_inquiry(conn, _did_c, "", opened_by=pid, minute=(_sord + 2) * 1440 + 600)["case_id"]
                _je.note_asked(conn, _cid_c, _th_c)
                _case_c = _je.case_of(conn, _cid_c)
                _clues = _om._inq_clues(conn, {"id": "m_oc_i"}, _sord + 3, _did_c, _ct.trail_of(conn, _did_c), [_th_c], ida, pid, case=_case_c)
                _sr_res = _sr.search_room(conn, pid, _bed_c, _cid_c)
                _tmenu = _ts.menu(conn, _th_c, _case_c, "whereabouts")
                _cu._h01 = lambda k: 0.0
                _fe._save_state(conn, {**_fe._load_state(conn), "cover_up": {"cursor_day": _sord + 2}})
                _cu.daily(conn, _sord + 3)
                _cov_ok = _th_c in ((_je.case_of(conn, _cid_c)["detail_obj"].get("cover_done")) or {})
                check("I downstream (_inq_clues, search_room, testimony.menu, cover_up) works on placeholder thief",
                      any(cl["k"] in ("witness_unknown", "silent") for cl in _clues) and bool(_om._inq_descriptor(conn, _th_c))
                      and any(it["id"] == _mk_c["meta"]["item_id"] and it["tied"] and it["owner"] == _th_c for it in _sr_res["items"])
                      and any(o["kind"] == "confess" for o in _tmenu) and _cov_ok and _is_ph(_th_c),
                      f"clues={_clues} sr={len(_sr_res['items'])} menu={_tmenu} cov={_cov_ok} ph={_is_ph(_th_c)}")
            # Diversified opening clues & strict zero-leak verification across chest_short & strongbox_forced
            for _dk_d in ("chest_short", "strongbox_forced"):
                _mk_d, _did_d, _th_d, _ph_d = _res[_dk_d]
                _tr_d = _ct.trail_of(conn, _did_d) if _did_d else {}
                _tid_tr = (_mk_d or {}).get("meta", {}).get("trace_item_id") or ""
                _th_nm_d = _oc._name(conn, _th_d) if _th_d else ""
                _bed_d = (rows("MATCH (c:Character {id: $c})-[:SLEEPS_AT]->(r:LocationNode) RETURN r.id ORDER BY r.id LIMIT 1", {"c": _th_d}) or [[""]])[0][0] if _th_d else ""
                _cid_d = _je.open_inquiry(conn, _did_d, "", opened_by=pid, minute=(_sord + 2) * 1440 + 600)["case_id"] if _did_d else ""
                _sr_d = _sr.search_room(conn, pid, _bed_d, _cid_d) if (_bed_d and _cid_d) else {"items": []}
                _facts_s = " ".join((_mk_d or {}).get("facts") or [])
                _cast_d = {x["id"] for x in ((_mk_d or {}).get("cast") or ())}
                check(f"I {_dk_d}: physical trace tied in thief's keeping, in trail.items, zero placeholder flip & zero doer leak",
                      bool(_tid_tr) and _tid_tr in (_tr_d.get("items") or ())
                      and any(it["id"] == _tid_tr and it["tied"] and it["owner"] == _th_d for it in _sr_d["items"])
                      and _ph_d and _th_d not in _cast_d and _th_d not in _facts_s
                      and (not _th_nm_d or _th_nm_d not in _facts_s),
                      f"tid={_tid_tr} tr={_tr_d} sr={len(_sr_d['items'])} cast={_cast_d}")
        finally:
            _oc._pick_thief, _cu._h01 = _real_pick, _real_h01
            for _m in _m_i:
                conn.execute("MATCH (c:Character {id: $i}) DETACH DELETE c", {"i": _m["cid"]})

# ===========================================================================
print("\n--- G: two whole forges, offline, the roll forced ---")
# ===========================================================================
_root = tempfile.mkdtemp(prefix="opening_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR"))
try:
    _jobs = []
    for _seed, _gender in ((9001, "Male"), (9002, "Female")):
        _wd = os.path.join(_root, f"w{_seed}")
        os.makedirs(os.path.join(_wd, "gen"), exist_ok=True)
        _pp = os.path.join(_wd, "params.json")
        with open(_pp, "w", encoding="utf-8") as f:
            json.dump({"world_name": f"OpeningProbe{_seed}", "seed": _seed,
                       "map": {"num_counties": 20, "num_duchies": 2, "num_kingdoms": 1},
                       "player": {"first_name": "Aldric" if _gender == "Male" else "Aelfled",
                                  "gender": _gender, "age": 30, "ruler_tier": "Count",
                                  "capital_name": "Larkhold"},
                       "enrich": False, "portraits": False}, f)
        _env = dict(os.environ)
        _env["SOVEREIGN_WORLD_DIR"] = _wd
        _env["SOVEREIGN_NO_LLM"] = "1"
        _jobs.append((_seed, _wd, _pp, _env))
    import kuzu  # noqa: E402
    # One forge at a time (AFK-1129): two concurrent forges inside one probe
    # worker, times -j 8, starved each other into reds under the suite's load.
    for _seed, _wd, _pp, _env in _jobs:
        _proc = subprocess.Popen(
            [sys.executable, "-u", os.path.abspath(__file__), "--forge", _pp],
            cwd=HERE, env=_env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace")
        try:
            _out, _ = _proc.communicate(timeout=540)
        except subprocess.TimeoutExpired:
            _proc.kill()
            _out, _ = _proc.communicate()
            _out = (_out or "") + "\n(forge timed out after 540 s)"
        check(f"G [{_seed}] the forge succeeds", _proc.returncode == 0,
              _out[-1500:] if _proc.returncode else "")
        if _proc.returncode:
            continue
        _log = [l.strip() for l in _out.splitlines() if "opening hook" in l or "opening line" in l
                or "* feud" in l or "* exposed" in l or "[opening]" in l]
        for _l in _log:
            print(f"   [{_seed}] {_l}")
        _db = kuzu.Database(os.path.join(_wd, "world.kuzu"), read_only=True)
        _cn = kuzu.Connection(_db)

        def _r(q, p=None, _cn=_cn):
            res = _cn.execute(q, p or {})
            out = []
            while res.has_next():
                out.append(res.get_next())
            return out
        _pid = _r("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id "
                  "LIMIT 1")[0][0]
        _cty = _r("MATCH (c:Character {id: $id})-[:HOLDS_TITLE]->(:TitleNode)"
                  "-[:CAPITAL_LOCATION]->(l:LocationNode) RETURN l.blob ORDER BY l.id LIMIT 1",
                  {"id": _pid})
        _bl = json.loads(_cty[0][0]) if _cty and _cty[0][0] else {}
        check(f"G [{_seed}] the lord's county has a trouble to sit on", bool(_bl.get("issue")))
        _hook = oh.read_blob(_bl)
        if not _hook:
            check(f"G [{_seed}] no hook was eligible: the plain county line stands, "
                  "untouched by the hook keys",
                  not any(k in _bl for k in ("issue_kind", "issue_cast", "issue_trait"))
                  and any("eligible=none" in l for l in _log), "; ".join(_log))
            _cn.close()
            _db.close()
            continue
        _cast_ids = [c["id"] for c in _hook["cast"]]
        _names = {i: _r("MATCH (c:Character {id: $id}) RETURN c.name ORDER BY c.id LIMIT 1",
                        {"id": i})[0][0]
                  for i in _cast_ids}
        # crime-flow D2: a whodunnit's line names its victim only - the finder (chest_short's
        # chancellor) is cast but not in the line, and no doer is ever named
        _line_names = ({i: n for i, n in _names.items()
                        if any(c["id"] == i and c.get("role") == "victim" for c in _hook["cast"])}
                       if _hook["kind"] in oh.WHODUNNIT_KINDS else _names)
        if _names:
            check(f"G [{_seed}] the {_hook['kind']} hook is in the blob, cast named in "
                  "the line", all(n in _bl["issue"] for n in _line_names.values()), _bl["issue"])
        else:
            check(f"G [{_seed}] the {_hook['kind']} hook is in the blob",
                  bool(_bl.get("issue")) and _bl["issue"].startswith("the "), _bl.get("issue", ""))
        check(f"G [{_seed}] ...with the way out: issue_until is the world's first day + "
              "30 (1066-01-31) and issue_plain is the county's own everyday line, not "
              "the hook's",
              _bl.get("issue_until") == "1066-01-31"
              and isinstance(_bl.get("issue_plain"), str) and _bl["issue_plain"].strip()
              and _bl["issue_plain"] != _bl["issue"], str(_bl))

        def _e(t, x, y, _r=_r):
            return bool(_r(f"MATCH (a:Character {{id: $a}})-[r:{t}]->(b:Character {{id: $b}}) "
                           "RETURN a.id ORDER BY a.id LIMIT 1", {"a": x, "b": y}))
        def _met_x(x, _r=_r):
            return bool(_r("MATCH (a:Character {id: $a})-[:HAS_MET]-(b:Character {id: $b}) "
                           "RETURN a.id ORDER BY a.id LIMIT 1", {"a": _pid, "b": x}))
        named = all(_e("KNOWS_NAME", _pid, x) for x in _cast_ids)
        _deed_ids = list(_bl.get("issue_deed_ids") or [])
        _mk = _bl.get("issue_make") if isinstance(_bl, dict) else None
        if _hook["kind"] in oh.CRIME_KINDS:
            # crime-flow FR1: the forge only DEALS an opening crime; nothing anyone could know is
            # written (no deed, no KNOWS_DEED) until make_pending makes it at the dawn of Day 2
            check(f"G [{_seed}] the opening crime is dealt, not made: no deed yet, its making "
                  "pending for Day 2 (the world's first day + 1)",
                  not _deed_ids and isinstance(_mk, dict) and not _mk.get("done")
                  and int(_mk.get("day") or 0) == datetime.date(1066, 1, 2).toordinal()
                  and bool(_mk.get("deed_id")), str(_bl))
        else:
            check(f"G [{_seed}] fresh opening deed(s) minted and known to lord",
                  bool(_deed_ids) and all(
                      bool(_r("MATCH (p:Character {id: $p})-[:KNOWS_DEED]->(d:Deed {id: $d}) "
                              "RETURN d.id ORDER BY d.id LIMIT 1", {"p": _pid, "d": did}))
                      for did in _deed_ids), str(_deed_ids))
        if _hook["kind"] == "feud":
            _a, _b = _cast_ids[0], _cast_ids[1]
            check(f"G [{_seed}] the lord has met both councillors and knows their names",
                  all(_met_x(x) for x in (_a, _b)) and named)
            check(f"G [{_seed}] the feud is IS_RIVAL both ways in the forged graph, "
                  "at <= -80 each way",
                  _e("IS_RIVAL", _a, _b) and _e("IS_RIVAL", _b, _a)
                  and all((_r("MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character "
                              "{id: $b}) RETURN r.score ORDER BY r.score LIMIT 1",
                              {"a": x, "b": y}) or [[0]])[0][0] <= -80
                          for x, y in ((_a, _b), (_b, _a))))
            _seats = {i: [r for r in (_r("MATCH (c:Character {id: $id}) RETURN c.roles",
                                          {"id": i})[0][0] or []) if r in pa.COUNCIL_ROLES]
                      for i in (_a, _b)}
            check(f"G [{_seed}] ...between two members of the lord's council, and the "
                  "line names their offices",
                  all(_seats.values()) and all(any(x.lower() in _bl["issue"] for x in s)
                                               for s in _seats.values()), str(_seats))
        elif _hook["kind"] == "exposed" and len(_cast_ids) == 2:
            _a, _b = _cast_ids[0], _cast_ids[1]
            _sits = {x: bool(_r("MATCH (c:Character {id: $id}) WHERE c.council_of = $p "
                                "RETURN c.id ORDER BY c.id LIMIT 1", {"id": x, "p": _pid}))
                     for x in (_a, _b)}
            print(f"   [{_seed}] exposed: on his council {list(_sits.values())}, met "
                  f"{[_met_x(x) for x in (_a, _b)]}")
            check(f"G [{_seed}] the lord knows both names and has met the party of his "
                  "hall (at least one of the pair, and every councillor among them)",
                  named and any(_met_x(x) for x in (_a, _b))
                  and all(_met_x(x) for x in (_a, _b) if _sits[x]))
            check(f"G [{_seed}] the exposed pair is IS_LOVER both ways, and the lord is "
                  "not in it",
                  _e("IS_LOVER", _a, _b) and _e("IS_LOVER", _b, _a) and _pid not in (_a, _b))
        else:
            # crime-flow D1/D2: a crime hook is dealt HIDDEN (issue_surfaced_day 0): live_hook is
            # None until the chancellor's Day-3 walk-up surfaces it, and the forge still records the deed
            _hidden = isinstance(_bl, dict) and _bl.get("issue_surfaced_day") == 0
            _hd = [str(d) for d in ((_bl or {}).get("issue_deed_ids") or []) if d]
            if _hidden:
                # crime-flow FR1: the deed is made at the dawn of Day 2 (checked above), so
                # none stands at the forge
                check(f"G [{_seed}] the hidden hook is dark before its surfaced day and no deed stands yet",
                      named and oh.live_hook(_cn, _bl) is None and not _hd
                      and isinstance(_mk, dict) and not _mk.get("done"),
                      str(_hook))
            else:
                check(f"G [{_seed}] cast names (if any) are known to the lord and live_hook holds",
                      named and oh.live_hook(_cn, _bl) is not None, str(_hook))
        _cn.close()
        _db.close()
finally:
    shutil.rmtree(_root, ignore_errors=True)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    print("FAILED:\n  " + "\n  ".join(FAILED))
    sys.exit(1)
