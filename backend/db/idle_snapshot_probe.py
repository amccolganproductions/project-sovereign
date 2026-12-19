"""
Idle snapshot probe - idle v2 phase 1 (plans/idle_prompt_v2.md, section C): the
DATA half of the decide prompt's user message.

`_snapshot_context` now carries, as plain data and with nothing rendered, every
key the v2 user message will read. This probe pins:

  F   the four feeling bands moved to db/feel_words.py: main imports them back
      UNCHANGED (same objects, same words over -120..120), and the neutral band
      per feeling is derived from them
  H   the pure helpers: number and age words (exact for kin, a judgement for a
      face), the next meal, the end of a shift, rank against rank, the faith's
      sins and virtues as lists, news routed onto the people it is about, the
      memories split recent / older (deduped on the act, capped, relevant first)
  K   every new key exists on a real snapshot, with the right type, JSON-clean
  P   the person lines: station, ties, feeling words for co-present souls; a
      stranger is a DESCRIBED FIGURE with no name anywhere in his line; kin
      carry their tie (kin who do not live in the keep ride ELSEWHERE, not in
      it); the lord is a line of his own; everyone in ctx["people"] has a line
  N   news about a listed person moved onto his line; ctx["news"] keeps only
      what no line claims
  M   memories: `you_remember` is what it always was, byte for byte, and
      memories_recent has no repeated act and is capped
  X   the keys that need a story to show: ailments, a scheme, a courtship,
      a room that is someone's own
  D   `_decide_llm` runs on the new ctx with a fake client; the user message
      is headed PROSE (idle_render), never JSON, never a raw key name, and
      the four headings the rules reason from always print

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe idle_snapshot_probe
"""
import datetime
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main                                   # noqa: E402
from db import drama_engine as de            # noqa: E402
from db import feel_words as fw              # noqa: E402
from db import idle_engine as ie             # noqa: E402
from db import snapshot_facts as sf          # noqa: E402
from db import temp_traits_engine as tte     # noqa: E402
from db.drama_probe import pick_fort         # noqa: E402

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


conn = main.conn

# ===========================================================================
# F - the feeling bands
# ===========================================================================


def _orig_opinion(val):
    if val <= -80: return "deep hatred / hostile"
    elif val <= -40: return "dislikes / cool"
    elif val <= -10: return "slightly cool"
    elif val <= 9: return "indifferent"
    elif val <= 39: return "slightly friendly"
    elif val <= 79: return "friendly / warm"
    else: return "devoted / extremely friendly"


def _orig_trust(val):
    if val <= -60: return "paranoiacally suspicious"
    elif val <= -20: return "distrustful"
    elif val <= 19: return "wary / neutral"
    elif val <= 59: return "trusting"
    else: return "complete trust"


def _orig_fear(val):
    if val <= -40: return "unafraid / bold"
    elif val <= 19: return "indifferent"
    elif val <= 59: return "intimidated"
    else: return "terrified"


def _orig_attraction(val):
    if val <= -60: return "repulsed"
    elif val <= -20: return "uninterested"
    elif val <= 19: return "neutral"
    elif val <= 59: return "interested"
    elif val <= 99: return "very attracted"
    else: return "deeply infatuated"


_same = all(
    getattr(main, nm)(v) == orig(v)
    for nm, orig in (("approx_opinion", _orig_opinion),
                     ("approx_trust", _orig_trust),
                     ("approx_fear", _orig_fear),
                     ("approx_attraction", _orig_attraction))
    for v in range(-120, 121))
check("F1 the dialogue's four bands read the same over -120..120 as before "
      "the move", _same)
check("F2 main imports them back: the very same function objects",
      main.approx_opinion is fw.approx_opinion
      and main.approx_trust is fw.approx_trust
      and main.approx_fear is fw.approx_fear
      and main.approx_attraction is fw.approx_attraction)
check("F3 neutral reads None unless named; opinion is always a word",
      fw.words_of(0, 0, 0, 0) == {"opinion": "indifferent", "trust": None,
                                  "fear": None, "attraction": None}
      and fw.words_of(0, 0, 0, 0, always=("opinion", "fear"))["fear"]
      == "indifferent"
      and fw.words_of(-70, 30, 60, 55) == {
          "opinion": "dislikes / cool", "trust": "trusting",
          "fear": "terrified", "attraction": "interested"})
check("F4 a range around the true score, clamped",
      fw.perceived_range(0) == (-15, 15) and fw.perceived_range(95) == (80, 100)
      and fw.perceived_range(-98) == (-100, -83))

# ===========================================================================
# H - the pure helpers
# ===========================================================================
check("H1 number words", [sf.num_word(n) for n in (0, 7, 13, 20, 34, 99, 100)]
      == ["zero", "seven", "thirteen", "twenty", "thirty-four",
          "ninety-nine", "100"])
check("H2 an exact age for kin, a judgement for a face",
      sf.age_word(34, exact=True) == "thirty-four"
      and sf.age_word(33) == "about thirty-five"
      and sf.age_word(30) == "about thirty"
      and sf.age_word(7) == "about seven"
      and sf.age_word(1) == "an infant" and sf.age_word(95) == "very old"
      and sf.age_word(None) is None and sf.age_word("x") is None)
check("H3 rank against rank, and nothing honest to say when one is unranked",
      sf.rank_rel(2.0, 4.0) == "outranks you"
      and sf.rank_rel(2.0, 1.0) == "beneath you"
      and sf.rank_rel(2.0, 2.0) == "your equal"
      and sf.rank_rel(2.0, None) is None
      and sf.rank_score(None, False) is None
      and sf.rank_score("low", True) == 4.5
      and sf.rank_score("family", True) == 5.0)
# Idle v2 follow-up (2026-10-06): the prompt's "yours to command" and the
# sending-out mechanic now share ONE predicate, send_out.commands (the old
# snapshot-only sf.commandable took garrison too and asked the commander's age).
# The same protection - an attendant, a noble's household servants, nobody else
# - is pinned on that predicate; the age term left on purpose (send_out never
# had one, and a child never reaches a sending lane: the minor fence). Y1-Y3
# below pin the rest, and the person lines' use of it.
from db import send_out as _so_h4              # noqa: E402
_h4 = dict(other_serves="", other_rank="low", other_noble=False,
           commander_noble=True, commander_housed=True, other_housed=True,
           servants_here=True)
check("H4 whose to command: an attendant, a noble's household servants",
      _so_h4.commands("me", "x", **dict(_h4, other_serves="me"))
      == (True, "your attendant")
      and _so_h4.commands("me", "x", **_h4)
      == (True, "a servant of your household")
      and _so_h4.commands("me", "x", **dict(_h4, other_rank="officer"))
      == (False, None)                       # an officer has a standing
      and _so_h4.commands("me", "x", **dict(_h4, commander_noble=False))
      == (False, None))
check("H5 posture words", sf.posture_word("Asleep") == "lying"
      and sf.posture_word("At supper") == "sitting"
      and sf.posture_word("At the hearth") == "standing"
      and sf.posture_word("At leisure") == "sitting"
      and sf.posture_word("Wandering the passages") is None
      and sf.posture_word(None) is None)

from db import religion_catalog as _rc  # noqa: E402
_bad = []
for _rid in _rc.CATALOG:
    _m = sf.moral_lists(_rid)
    if not (_m and _m["sins"] and _m["virtues"]
            and not any("NOT sins" in x for x in _m["sins"])
            and not any(x.endswith(".") for x in _m["sins"] + _m["virtues"])):
        _bad.append(_rid)
check("H6 every faith's sins and virtues split into clean lists", not _bad,
      str(_bad))
_norse = sf.moral_lists("rel_norse")
# The catalog no longer carries a "(... NOT sins)" note in its sins (the
# orchestrator's f8425d2: "Lust" moved into Norse not_sins, and the pagan /
# Sunni / Tengri codes stopped saying "NOT sins"), so what H7 protected - the
# allowances never ride the SINS list - is pinned on the catalog as it is now,
# and the lift of a trailing note (still in snapshot_facts, now a no-op for
# the catalog) is pinned on a synthetic faith.
_rc.CATALOG["rel_probe_note"] = {
    "name": "Probe Faith", "group": "christian",
    "moral_code": {"sins": "theft, lying. (Lust and concubinage are NOT sins)",
                   "virtues": "charity"}}
try:
    _noted = sf.moral_lists("rel_probe_note")
finally:
    _rc.CATALOG.pop("rel_probe_note", None)
check("H7 an allowance rides not_sins, never the sins: Norse not_sins holds "
      "Lust and its sins carry no 'NOT sins'; and a trailing '(... NOT sins)' "
      "note in a faith's sins is still lifted out into not_sins",
      "Lust" in (_norse["not_sins"] or "")
      and not any("NOT sins" in x for x in _norse["sins"])
      and _noted["sins"] == ["theft", "lying"]
      and "Lust and concubinage are NOT sins" in (_noted["not_sins"] or "")
      and "deceitfulness" in _norse["sins"]
      and sf.moral_lists("Catholicism")["id"] == "rel_catholic"
      and "divorce (annulment by Rome only)"
      in sf.moral_lists("rel_catholic")["sins"])

_by, _rest = sf.route_news(
    ["(2 Jan 1066) Richard Sawyer treats Derbforgaill Smith worse than the dogs",
     "(3 Jan 1066) Alan Sawyer and Gwladys Carter quarrelled",
     "(4 Jan 1066) the county is half in ruin"],
    [("c-r", "Richard Sawyer"), ("c-a", "Alan Sawyer"), ("c-g", "Gwladys Carter"),
     ("c-s", "Derbforgaill Ashby"), ("c-x", None)])
check("H8 news rides the line of the FULL name it carries, to each person it "
      "names; the rest stays in order",
      set(_by) == {"c-r", "c-a", "c-g"} and len(_by["c-r"]) == 1
      and _by["c-a"] == _by["c-g"] and _rest == [
          "(4 Jan 1066) the county is half in ruin"])

_ME = "Derbforgaill Ashby"
_T = datetime.date(1066, 1, 3)
_PLACES = ("armoury", "chapel", "stables", "kennels", "wardrobe", "buttery",
           "laundry", "mews")


def _rec(i, text, days_ago=0, time=600, imp=4, res=4, about=(), kind="short_term"):
    return {"id": f"m{i}", "kind": kind, "text": text,
            "date": _T - datetime.timedelta(days=days_ago), "time": time,
            "importance": imp, "resonance": res, "about": list(about)}


_recs = (
    [_rec(i, f"{_ME} goes to the Great Hall to find company.", 0, 600 + i)
     for i in range(5)]
    + [_rec(10 + i, f"{_ME} goes to the kitchen to find company.", 1, 700 + i)
       for i in range(3)]
    + [_rec(20, "I saw Sigrun Mason slip a coin into the steward's sleeve.", 0, 900,
            imp=8, res=7, about=["c-sig"]),
       _rec(21, f"{_ME} keeps to their duty.", 1, 100)]
    + [_rec(30 + i, f"Something was done at the {_PLACES[i]} today.", 0,
            100 + i, imp=3) for i in range(6)]
    + [_rec(40, "The summer the river flooded, I pulled hounds from the mud.", 400,
            imp=5, res=5, kind="long_term"),
       _rec(41, "Sarra sat with me by the kennels and shared her bread.", 600,
            imp=8, res=8, about=["c-sarra"], kind="long_term"),
       _rec(42, "I swore I would breed a pack that could run any stag down.", 300,
            imp=6, res=6, kind="long_term"),
       _rec(43, "A quiet harvest.", 100, imp=2, res=2, kind="long_term"),
       _rec(44, "My father taught me the horn.", 900, imp=9, res=9,
            kind="long_term"),
       _rec(45, "A fair at the crossroads.", 250, imp=3, res=3,
            kind="long_term")])
_recent, _older = sf.split_memories(_recs, _T, _ME.split(), {"c-sarra"},
                                    ["to breed a pack of hounds that can hunt "
                                     "any stag in the forest"])
_texts = [r["text"] for r in _recent]
check("H9 the same act in the same place is ONE line, the latest, counted",
      sum("Great Hall to find company" in t for t in _texts) == 1
      and sum("kitchen to find company" in t for t in _texts) == 1
      and next(r for r in _recent if "Great Hall" in r["text"])["count"] == 5
      and next(r for r in _recent if "Great Hall" in r["text"])["id"] == "m4")
check("H10 recent is capped at six, newest first, the weighty kept",
      len(_recent) == 6
      and any("coin into the steward" in t for t in _texts)
      and [r["date"] for r in _recent] == sorted(
          [r["date"] for r in _recent], reverse=True))
check("H11 recent holds only today and yesterday",
      all(r["date"] in ("1066-01-03", "1066-01-02") for r in _recent))
check("H12 older is capped at four: core (8+) first, the people-linked "
      "before the other core, then a goal's, then the weighty; no repeat of a recent line",
      len(_older) == 4 and [r["id"] for r in _older[:3]] == ["m41", "m44", "m42"]
      and not ({r["id"] for r in _older} & {r["id"] for r in _recent}))
check("H13 a text is never rewritten, and carries its date",
      all(r["dated"].endswith(r["text"]) for r in _recent + _older)
      and all(set(r) >= {"id", "text", "dated", "date", "count", "about",
                         "importance", "kind"} for r in _recent + _older))

# ===========================================================================
# The stage
# ===========================================================================
fort, _staff = pick_fort(conn)
assert fort, "no staffed fort in this world"
PID = rows("MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id")[0][0]
NOW = (de.now_abs(conn) // 1440) * 1440 + 14 * 60 + 30     # half past two

# On a pristine unplayed world, the newly materialized keep is staffed mostly
# with placeholders (fewer than the >=8 enriched souls M1 and X1..X3b exercise,
# and zero played-world MemoryNodes). Build out the probe's stage on the copy
# so every check runs at full strength on any world.
from db.placeholder_generator import insert_placeholder_char  # noqa: E402

_keep_srows = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type = 'Structure' RETURN s.id ORDER BY s.id LIMIT 1",
    {"f": fort})
_keep_sid = _keep_srows[0][0]
_rel_rows = rows("MATCH (r:ReligionNode) RETURN r.id ORDER BY r.id LIMIT 1")
_def_rel = _rel_rows[0][0] if _rel_rows else "rel_catholic"
_today_stage = de.date_of_abs(NOW)

# Re-anchor any living non-player fort/room residents of this keep onto its
# Structure if a boot step parked them on a Room or the bare Fortification, so
# de._load_roster (Structure-level walk) sees the whole household.
_tree_ids = [
    r[0] for r in rows(
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)"
        "-[:CONTAINS]->(rm:LocationNode) WHERE s.type = 'Structure' "
        "AND rm.type = 'Room' RETURN rm.id", {"f": fort})
] + [fort]
for (_rcid,) in rows(
    "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
    "WHERE l.id IN $ids AND NOT 'Player' IN c.roles "
    "AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id",
    {"ids": _tree_ids},
):
    conn.execute("MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
                 {"id": _rcid})
    conn.execute("MATCH (c:Character {id: $id}), (s:LocationNode {id: $s}) "
                 "CREATE (c)-[:LOCATED_IN]->(s)", {"id": _rcid, "s": _keep_sid})

_r0 = de._load_roster(conn, fort)
_need_total = max(
    0,
    3 + max(0, 10 - sum(1 for m in _r0 if not m["is_placeholder"]))
    - sum(1 for m in _r0 if m["is_placeholder"]),
)
for _mi in range(_need_total):
    _mcid = f"ch_isnap_res_{_mi:02d}"
    if not rows("MATCH (c:Character {id: $id}) RETURN c.id", {"id": _mcid}):
        insert_placeholder_char(
            conn, _mcid, f"Aldred Cooper {_mi + 1}" if _mi % 2 == 0 else f"Edith Weaver {_mi + 1}",
            datetime.date(1036, 4, 10 + (_mi % 18)), "Male" if _mi % 2 == 0 else "Female",
            is_noble=False, roles=["Resident", "Household", "Servant"],
            visible_traits=["Patient", "Honest"], religion_id=_def_rel,
        )
        conn.execute("MATCH (c:Character {id: $id}), (s:LocationNode {id: $s}) "
                     "CREATE (c)-[:LOCATED_IN]->(s)", {"id": _mcid, "s": _keep_sid})
        conn.execute("MATCH (c:Character {id: $id}) SET c.home_id = $f",
                     {"id": _mcid, "f": fort})

_r0 = de._load_roster(conn, fort)
_real0 = [m for m in _r0 if not m["is_placeholder"]]
_ph0 = [m for m in _r0 if m["is_placeholder"]]
while len(_real0) < 10 and len(_ph0) > 3:
    _prom = _ph0.pop(0)
    conn.execute("MATCH (c:Character {id: $id}) SET c.is_placeholder = false",
                 {"id": _prom["cid"]})
    _real0.append(_prom)

for _rm in _real0:
    _vt = rows("MATCH (c:Character {id: $id}) RETURN coalesce(c.visible_traits, [])",
               {"id": _rm["cid"]})[0][0]
    if not _vt:
        conn.execute("MATCH (c:Character {id: $id}) SET c.visible_traits = $v",
                     {"id": _rm["cid"], "v": ["Patient", "Honest"]})
    if not rows("MATCH (c:Character {id: $id})-[:FOLLOWS_RELIGION]->(r:ReligionNode) RETURN r.id",
                {"id": _rm["cid"]}):
        conn.execute("MATCH (c:Character {id: $id}), (r:ReligionNode {id: $r}) "
                     "CREATE (c)-[:FOLLOWS_RELIGION]->(r)",
                     {"id": _rm["cid"], "r": _def_rel})

ROSTER = de._load_roster(conn, fort)
RBC = {m["cid"]: m for m in ROSTER}
BY_ROLE, _CHAMBERS = ie._castle_pools(conn, fort)
HALL = BY_ROLE["great_hall"][0]
SOLAR = (BY_ROLE.get("solar") or [None])[0]
BY_NAME = {m["name"]: m for m in ROSTER}
REAL = [m for m in ROSTER if not m["is_placeholder"]]
PH = [m for m in ROSTER if m["is_placeholder"]]

# Ensure at least one soul in REAL[:8] holds a MemoryNode (M1 exercises the
# live memory reader over REAL[:8]; a fresh unplayed world starts with zero).
_have_mem = rows(
    "MATCH (c:Character)-[:HAS_MEMORY]->(m:MemoryNode) WHERE c.id IN $ids "
    "AND m.memory_type IN ['short_term', 'long_term'] RETURN m.id ORDER BY m.id LIMIT 1",
    {"ids": [m["cid"] for m in REAL[:8]]})
if not _have_mem and REAL:
    _mem_id = "mem_isnap_probe_01"
    if not rows("MATCH (m:MemoryNode {id: $id}) RETURN m.id", {"id": _mem_id}):
        conn.execute(
            "CREATE (m:MemoryNode {id: $id, subjective_summary: $s, "
            "memory_type: 'short_term', current_date: $d, current_time: 540, "
            "importance: 5, emotional_resonance: 4, narrative: '', moments: '', "
            "deed_id: ''})",
            {"id": _mem_id,
             "s": "Watched the morning hearth fire burn low in the great hall.",
             "d": _today_stage})
    conn.execute(
        "MATCH (c:Character {id: $c}), (m:MemoryNode {id: $m}) "
        "CREATE (c)-[:HAS_MEMORY]->(m)",
        {"c": REAL[0]["cid"], "m": _mem_id})

# Outsiders: living, enriched, NOT of this keep (the lord's far contacts).
OUT = rows("MATCH (c:Character) WHERE 'Contact' IN c.roles "
           "AND coalesce(c.is_dead, false) = false "
           "AND coalesce(c.is_placeholder, false) = false "
           "AND c.dob IS NOT NULL RETURN c.id, c.name ORDER BY c.id LIMIT 12")
if len(OUT) < 2:
    # A newer world carries no 'Contact'-role souls at all: take any living,
    # enriched soul who is not of this keep and not the player by shape.
    OUT = [r for r in rows("MATCH (c:Character) "
                           "WHERE coalesce(c.is_dead, false) = false "
                           "AND coalesce(c.is_placeholder, false) = false "
                           "AND NOT 'Player' IN c.roles "
                           "AND c.dob IS NOT NULL RETURN c.id, c.name "
                           "ORDER BY c.id")
           if r[0] not in RBC]
    # ...and a true stranger: no bond of any kind to the lord or to anyone in
    # the keep (else P4's "no tie, no feeling of history" cannot hold).
    _bonded = {r[0] for r in rows(
        "MATCH (a:Character)-[:IS_PARENT_OF|IS_CHILD_OF|MARRIED_TO|IS_FRIEND|"
        "IS_LOVER|IS_RIVAL|HAS_MET|KNOWS_NAME]-(b:Character) WHERE b.id IN $ids "
        "RETURN DISTINCT a.id", {"ids": [PID] + list(RBC)})}
    OUT = [r for r in OUT if r[0] not in _bonded][:12]
if len(OUT) < 2:
    _other_loc_rows = rows(
        "MATCH (l:LocationNode) WHERE l.type = 'Fortification' AND l.id <> $f "
        "RETURN l.id ORDER BY l.id LIMIT 1", {"f": fort})
    _other_loc = _other_loc_rows[0][0] if _other_loc_rows else fort
    for _oi, (_onm, _osex) in enumerate((("Gervase Barlow", "Male"), ("Rohese Combe", "Female"))):
        _ocid = f"ch_isnap_out_{_oi:02d}"
        if not rows("MATCH (c:Character {id: $id}) RETURN c.id", {"id": _ocid}):
            insert_placeholder_char(
                conn, _ocid, _onm, datetime.date(1034, 6, 12 + _oi), _osex,
                is_noble=False, roles=["Resident"],
                visible_traits=["Temperate", "Just"], religion_id=_def_rel,
            )
            conn.execute("MATCH (c:Character {id: $id}) SET c.is_placeholder = false, c.home_id = $l",
                         {"id": _ocid, "l": _other_loc})
            if _other_loc != fort:
                conn.execute("MATCH (c:Character {id: $id}), (l:LocationNode {id: $l}) "
                             "CREATE (c)-[:LOCATED_IN]->(l)",
                             {"id": _ocid, "l": _other_loc})
        OUT.append([_ocid, _onm])
if OUT:
    _ovt = rows("MATCH (c:Character {id: $id}) RETURN coalesce(c.visible_traits, [])",
                {"id": OUT[0][0]})[0][0]
    if not _ovt:
        conn.execute("MATCH (c:Character {id: $id}) SET c.visible_traits = $v",
                     {"id": OUT[0][0], "v": ["Temperate", "Just"]})
assert len(REAL) >= 6 and len(PH) >= 2 and len(OUT) >= 2, "world too thin"
FORT_NAME = rows("MATCH (l:LocationNode {id: $id}) RETURN l.name",
                 {"id": fort})[0][0]
LEVELS = ("pitch", "dark", "dim", "lit", "bright")

# A subject whose kin do not all live in the keep - and one whose kin do.
KIN_ALL = {m["cid"]: ie._kin_in_fort(conn, m["cid"], sf.EVERYONE)
           for m in ROSTER}
# The kin finder names the dead too (a father long buried); only the living can
# stand beside her or ride elsewhere, so the stage picks its kin among them.
_DEAD = {r[0] for r in rows("MATCH (c:Character) WHERE coalesce(c.is_dead, false) "
                            "RETURN c.id")}
# The lord's own line is a different shape (_lord_line), so he is no "guest kin".
KIN_ALL = {c: [k for k in ks if k["cid"] not in _DEAD and k["cid"] != PID]
           for c, ks in KIN_ALL.items()}
SUBJ = next((m for m in REAL if any(k["cid"] not in RBC
                                    for k in KIN_ALL[m["cid"]])), REAL[0])
SUBJ_KIN_AWAY = [k for k in KIN_ALL[SUBJ["cid"]] if k["cid"] not in RBC]
KIN_HERE_PAIR = next(((m, k) for m in REAL for k in KIN_ALL[m["cid"]]
                      if k["cid"] in RBC), None)
print(f"subject {SUBJ['name']} ({len(SUBJ_KIN_AWAY)} kin away); pair "
      f"{(KIN_HERE_PAIR[0]['name'], KIN_HERE_PAIR[1]['name']) if KIN_HERE_PAIR else None}")

L = dict(main.character_locations)
CROWD = [m for m in REAL if m["cid"] != SUBJ["cid"]][:6] + PH[:3]
for m in CROWD + [SUBJ]:
    L[m["cid"]] = HALL
STRANGERS = [OUT[0], OUT[1]]
for cid, _nm in STRANGERS:
    L[cid] = HALL
L[PID] = HALL
if KIN_HERE_PAIR:
    L[KIN_HERE_PAIR[0]["cid"]] = HALL
    L[KIN_HERE_PAIR[1]["cid"]] = HALL

_calls = {"n": 0}
_real_exec = conn.execute


class _CountingConn:
    def __init__(self, c):
        self._c = c

    def execute(self, q, p=None):
        _calls["n"] += 1
        return self._c.execute(q, p) if p is not None else self._c.execute(q)

    def __getattr__(self, k):
        return getattr(self._c, k)


def snap(member, locs=None, now=NOW, connection=None):
    return ie._snapshot_context(connection or conn, fort, member, ROSTER,
                                locs if locs is not None else L, PID, now)


_cc = _CountingConn(conn)
CTX = snap(SUBJ, connection=_cc)            # cold: fills the memoised readers
_calls["n"] = 0
CTX = snap(SUBJ, connection=_cc)
_q_full = _calls["n"]
_real_v2 = ie._snapshot_v2
ie._snapshot_v2 = lambda *a, **k: {"news_rest": k.get("news_items")}
_calls["n"] = 0
snap(SUBJ, connection=_cc)
_q_base = _calls["n"]
ie._snapshot_v2 = _real_v2
print(f"queries per (warm) snapshot: {_q_full} with the v2 keys, {_q_base} "
      f"without them (+{_q_full - _q_base})")
check("K0 the v2 keys add a bounded number of queries (<= 40 warm), batched "
      "- not one per person", _q_full - _q_base <= 40,
      f"+{_q_full - _q_base}")

# ===========================================================================
# K - every key exists, with the right type, JSON-clean
# ===========================================================================
NEW_KEYS = {
    "clock": (dict, type(None)), "special_day": (list, type(None)),
    "next_meal": (dict, type(None)), "shift_end_hour": (int, type(None)),
    "council_upcoming": (dict, type(None)), "keep_name": (str, type(None)),
    "posture": (str, type(None)), "ailments": (list,),
    "light_level": (str, type(None)), "room_owner": (dict, type(None)),
    "room_public": (bool, type(None)), "trait_play": (list,),
    "faith_moral": (dict, type(None)), "secret": (str, type(None)),
    "rank_word": (str,), "people_lines": (dict,), "away_lines": (list,),
    "far_lines": (list,), "scheme": (dict, type(None)),
    "courtship": (dict, type(None)), "memories_recent": (list,),
    "memories_older": (list,)}
_souls = [SUBJ, BY_NAME.get("Derbforgaill Ashby") or REAL[1], PH[0], REAL[-1]]
_ok_types, _missing = True, []
for _m in _souls:
    _c = snap(_m)
    for k, types in NEW_KEYS.items():
        if k not in _c:
            _missing.append((_m["name"], k))
        elif not isinstance(_c[k], types):
            _ok_types = False
            _missing.append((_m["name"], k, type(_c[k]).__name__))
check("K1 every new key is on the snapshot, of the right type (4 souls)",
      not _missing and _ok_types, str(_missing[:6]))
try:
    json.dumps({k: CTX[k] for k in NEW_KEYS})
    _jsonable = True
except TypeError as exc:
    _jsonable = False
    print("   not JSON-clean:", exc)
check("K2 the new keys are plain data (JSON-clean, no dates or objects)",
      _jsonable)
check("K3 clock: the hour as the dialogue says it, and the part of the day",
      CTX["clock"] == {"hhmm": "2:30 PM", "phase": CTX["clock"]["phase"],
                       "hour": 14} and CTX["clock"]["phase"]
      and CTX["keep_name"] == FORT_NAME)
check("K4 light level is a word of the room's ladder ALWAYS - by day too, "
      "when light_line has nothing to say",
      CTX["light_level"] in LEVELS
      and (CTX["light_level"] not in ("lit", "bright")
           or CTX["light_line"] is None),
      str((CTX["light_level"], CTX["light_line"])))
check("K5 rank word follows nobility",
      CTX["rank_word"] == ("a noble" if CTX["is_noble"] else "a commoner"))
_today_notes = main.special_day_notes(conn, SUBJ["cid"], de.date_of_abs(NOW),
                                      HALL)
_ny_ctx = snap(SUBJ, now=de.abs_of(datetime.date(1066, 1, 1), 14 * 60 + 30))
check("K6 the special day is the dialogue's own reckoning, a list of notes "
      "(New Year's Day shows on the snapshot)",
      CTX["special_day"] == (_today_notes or None)
      and _ny_ctx["special_day"]
      and any("New Year's Day" in n for n in _ny_ctx["special_day"]),
      str((CTX["special_day"], _ny_ctx["special_day"])))
_ny = main.special_day_notes(conn, SUBJ["cid"], datetime.date(1066, 1, 1))
_line = main.special_day_line(conn, SUBJ["cid"], datetime.date(1066, 1, 1))
check("K6b special_day_line is the same notes, worded: every note rides it",
      _ny and all(n in _line for n in _ny) and "THIS DAY IS OF NOTE" in _line)
_quiet_day = next((datetime.date(1066, 3, d) for d in range(2, 28)
                   if not main.special_day_notes(
                       conn, SUBJ["cid"], datetime.date(1066, 3, d), HALL)),
                  None)
_quiet = snap(SUBJ, now=de.abs_of(_quiet_day, 14 * 60 + 30)) \
    if _quiet_day else None
check("K6c an ordinary day is None, not an empty list - and the line is ''",
      _quiet is not None and _quiet["special_day"] is None
      and main.special_day_line(conn, SUBJ["cid"], _quiet_day) == "")
_cook = next((m for m in ROSTER if m["role_key"] == "cook"), None)
_nm_family = sf.next_meal(None, SUBJ["cid"], NOW)
check("K7 the next meal is the rota's: dinner or supper, in the great hall, "
      "with the hour and how far off",
      _nm_family and _nm_family["room_role"] == "great_hall"
      and _nm_family["hour"] in (10, 17) and _nm_family["minutes_away"] >= 0
      and CTX["next_meal"] and CTX["next_meal"]["room_name"]
      and CTX["next_meal"]["hour"] in (10, 11, 17, 18))
check("K8 a cook at the spit may keep no board, never a crash",
      _cook is None or sf.next_meal("cook", _cook["cid"], NOW) is None
      or sf.next_meal("cook", _cook["cid"], NOW)["name"])
_huntsman = next((m for m in ROSTER if m["role_key"] == "huntsman"), None)
check("K9 shift end: the post's own end hour while on shift, else None",
      sf.shift_end("huntsman", "x", 14) == 18
      and sf.shift_end("huntsman", "x", 19) is None
      and sf.shift_end(None, "x", 14) is None
      and sf.shift_end("guard", "g1", 12) in (14, 22, 6, None))
_upc = CTX["council_upcoming"]
check("K10 a called council: hour, room, matter, how far off",
      _upc is None or (isinstance(_upc["hour"], int) and _upc["room_name"]
                       and "matter" in _upc and _upc["minutes_away"] >= 0
                       and isinstance(_upc["in_congregation"], bool)))
check("K11 trait play is data: [{trait, hidden, line}], from the real columns",
      all(set(t) == {"trait", "hidden", "line"} and t["line"]
          for t in CTX["trait_play"]))
_fm = CTX["faith_moral"]
_true_faith = rows("MATCH (c:Character {id: $id})-[:FOLLOWS_RELIGION]->"
                   "(r:ReligionNode) RETURN r.id", {"id": SUBJ["cid"]})
check("K12 the faith is the soul's OWN (the FOLLOWS_RELIGION edge), with its "
      "sins and virtues as lists",
      _fm and _fm["id"] == (_true_faith[0][0] if _true_faith else None)
      and _fm["sins"] and _fm["virtues"]
      and "secret_id" in _fm and "secret_name" in _fm)
from db import secret_store as _ss_k13  # noqa: E402
# The secrets are Deeds now (db/deeds.py), read through secret_store.
_secret_col = _ss_k13.joined(_ss_k13.read(conn, SUBJ["cid"]))
check("K13 the secret is the deeds through secret_store, None when empty",
      (CTX["secret"] is None) == (not _secret_col.strip())
      and (CTX["secret"] is None or isinstance(CTX["secret"], str)))

# ===========================================================================
# P - the person lines
# ===========================================================================
PL = CTX["people_lines"]
BES, ELS = PL["beside"], PL["elsewhere"]
_co = [p for p in CTX["co_present"] if not p.get("is_player")]
check("P1 one line beside for every co-present soul, the lord by his own",
      len([b for b in BES if not b.get("is_lord")]) == len(_co)
      and [b["cid"] for b in BES if not b.get("is_lord")]
      == [p["cid"] for p in _co])
_known = [b for b in BES if not b.get("stranger") and not b.get("is_lord")]
check("P2 a known soul's line carries station, age word, sex, ties, and the "
      "four feelings as words",
      _known and all(b["station"] for b in _known
                     if RBC.get(b["cid"], {}).get("rank") != "family")
      and all(b["age_word"] and b["sex"] in ("Male", "Female") for b in _known)
      and all(set(b["feel"]) == {"opinion", "trust", "fear", "attraction"}
              and b["feel"]["opinion"] for b in _known)
      and all(isinstance(b["ties"], list) for b in _known))
check("P3 ...and their regard of her as a band with a range, what they do, "
      "whether they sleep or are busy",
      all(set(b["their_regard"]) == {"opinion", "opinion_range", "trust",
                                     "fear", "attraction", "tier"}
          and (b["their_regard"]["opinion_range"] is None
               or len(b["their_regard"]["opinion_range"]) == 2) for b in _known)
      and all(isinstance(b["asleep"], bool) and isinstance(b["busy"], bool)
              and "activity" in b and "posture" in b and "strain" in b
              for b in _known))
_strs = [b for b in BES if b.get("stranger")]
_sdump = [json.dumps(b, ensure_ascii=False).lower() for b in _strs]
_names = [nm.lower() for _c, nm in STRANGERS]
check("P4 a stranger is a described figure: no name, no station, no tie, no "
      "feeling of history",
      len(_strs) == 2
      and all(b["name"] is None and b["station"] is None and b["ties"] == []
              and b["feel"]["opinion"] is None and b["their_regard"] is None
              and b["known"] == [] and b["is_guest"] for b in _strs))
check("P5 ...and his true name is nowhere in his line (nor his figure)",
      all(nm not in d for nm in _names for d in _sdump),
      str([nm for nm in _names for d in _sdump if nm in d]))
check("P6 ...his figure is the one the old beside_you shows",
      all(b["shown"] == next(p["shown"] for p in _co if p["cid"] == b["cid"])
          for b in _strs))
_lord = next((b for b in BES if b.get("is_lord")), None)
check("P7 the lord beside is a line of his own: his name, opinion AND fear as "
      "words, beside_you, whether he holds an audience",
      _lord and _lord["name"] == CTX["player_name"]
      and _lord["feel"]["opinion"] and _lord["feel"]["fear"]
      and _lord["beside_you"] is True
      and isinstance(_lord["holding_an_audience"], bool)
      and _lord["rank_rel"] == "outranks you")
_L2 = dict(L)
_L2[PID] = None
_c2 = snap(SUBJ, _L2)
_lord2 = next((b for b in _c2["people_lines"]["elsewhere"]
               if b.get("is_lord")), None)
check("P8 the lord away is on the ELSEWHERE side, beside_you False",
      _lord2 and _lord2["beside_you"] is False
      and not any(b.get("is_lord") for b in _c2["people_lines"]["beside"]))

# kin
if KIN_HERE_PAIR:
    _m, _k = KIN_HERE_PAIR
    _ck = snap(_m)
    _kl = next((b for b in _ck["people_lines"]["beside"]
                if b["cid"] == _k["cid"]), None)
    check("P9 kin beside her carry their tie (and the exact age)",
          _kl and any(t["kind"] in ("kin", "spouse") and t["word"] == _k["tie"]
                      for t in _kl["ties"])
          and _kl["rank_rel"] is None,
          str(_kl and _kl["ties"]))
else:
    check("P9 (no kin pair under one roof in this world: not exercised)", True)
if SUBJ_KIN_AWAY:
    # ...and when such a kinswoman visits and stands beside her, she is a line
    # BESIDE, named (kin are never strangers), her years told exactly.
    _kin_guest = SUBJ_KIN_AWAY[0]
    _Lk = dict(L)
    for _cid, _nm in STRANGERS:
        _Lk[_cid] = None
    _Lk[_kin_guest["cid"]] = HALL
    _ckg = snap(SUBJ, _Lk)
    _kg = next((b for b in _ckg["people_lines"]["beside"]
                if b["cid"] == _kin_guest["cid"]), None)
    check("P9b a kinswoman beside her, though she is not of the keep, is "
          "named, carries her tie, her exact age, and no rank against hers",
          _kg and _kg["stranger"] is False and _kg["name"] == _kin_guest["name"]
          and _kg["is_guest"] is True
          and any(t["kind"] in ("kin", "spouse")
                  and t["word"] == _kin_guest["tie"] for t in _kg["ties"])
          and _kg["age_word"] and not _kg["age_word"].startswith("about")
          and _kg["rank_rel"] is None
          and not any(e["cid"] == _kin_guest["cid"]
                      for e in _ckg["people_lines"]["elsewhere"]),
          str(_kg and (_kg["ties"], _kg["age_word"])))
    _away_cid = SUBJ_KIN_AWAY[0]["cid"]
    _al = next((b for b in ELS if b["cid"] == _away_cid), None)
    check("P10 kin who do not live in the keep ride ELSEWHERE with their tie, "
          "in_keep False and not seekable",
          _al and _al["in_keep"] is False and _al["seekable"] is False
          and any(t["kind"] in ("kin", "spouse") for t in _al["ties"]),
          str(_al))
else:
    check("P10 (no absent kin in this world: not exercised)", True)

# the words are the soul's own feelings, band for band, from the stored edges
_kb = next(b for b in _known if b["cid"] not in KIN_ALL[SUBJ["cid"]])


def _edge(a, b_, table):
    r = rows(f"MATCH (x:Character {{id: $a}})-[e:{table}]->(y:Character "
             "{id: $b}) RETURN e.score", {"a": a, "b": b_})
    return int(r[0][0]) if r else 0


_ok_to = all(
    _kb["feel"][k] == (fw.word(k, _edge(SUBJ["cid"], _kb["cid"], t))
                       if (k == "opinion"
                           or not fw.is_neutral(
                               k, _edge(SUBJ["cid"], _kb["cid"], t)))
                       else None)
    for k, t in (("opinion", "OPINION_OF"), ("trust", "TRUST_OF"),
                 ("fear", "FEAR_OF"), ("attraction", "ATTRACTION_TO")))
# THEIR REGARD IS A READ (2026-10-06): a value rolled within a spread by
# familiarity tier (feel_words.read_of), worded; the range is centred on the
# read, so the TRUE edge lies inside it - bar the traits that fool a reader on
# purpose (a Deceitful soul's mask, a Paranoid or Trusting reader's temper) -
# and its width is the tier's spread as the two souls' traits scale it.
_true_from = _edge(_kb["cid"], SUBJ["cid"], "OPINION_OF")
_rg = _kb["their_regard"]
if not _true_from:
    # NO FEELING, NO READ: an opinion never formed is not guessed at.
    _ok_from = _rg["opinion"] is None and _rg["opinion_range"] is None
else:
    _lo, _hi = _rg["opinion_range"]
    _kb_vis = rows("MATCH (c:Character {id: $i}) "
                   "RETURN coalesce(c.visible_traits, [])",
                   {"i": _kb["cid"]})[0][0]
    _spread = fw.read_spread(_rg.get("tier"), "opinion", SUBJ["traits"],
                             _kb_vis)
    _fooled = ((_true_from < 0
                and fw.READ_MASK_TRAIT in fw._lead_words(_kb_vis))
               or bool(fw._lead_words(SUBJ["traits"])
                       & set(fw.READ_BIAS_OF_READER)))
    _ok_from = ((_lo <= _true_from <= _hi or _fooled)
                and ((_hi - _lo) == 2 * _spread if (-100 < _lo and _hi < 100)
                     else (_hi - _lo) <= 2 * _spread)
                and (not (-100 < _lo and _hi < 100)
                     or _rg["opinion"] == fw.word("opinion",
                                                  (_lo + _hi) // 2)))
check("P15 her feelings are the stored edges' bands (no edge reads 0), and "
      "theirs a READ: the true reverse edge inside a range as wide as her "
      "familiarity and the two souls' traits allow, worded by the read",
      _ok_to and _ok_from, str((_kb["name"], _kb["feel"],
                                _kb["their_regard"])))

# HOW WELL SHE READS rides her traits (feel_words.READ_SKILL_OF_READER): the
# same soul beside her, read by a Genius and by an Imbecile (her own
# intelligence trait swapped, nothing else), shows a narrower range to the
# Genius - through the whole snapshot, member["traits"] to the line.
if _true_from:
    _iq = {"Genius", "Intelligent", "Unintelligent", "Imbecile"}
    _widths = {}
    for _who in ("Genius", "Imbecile"):
        _cw = snap(dict(SUBJ, traits=(set(SUBJ["traits"]) - _iq) | {_who}))
        _lw = next((b for b in _cw["people_lines"]["beside"]
                    if b["cid"] == _kb["cid"]), None)
        _widths[_who] = (_lw["their_regard"]["opinion_range"]
                         if _lw and _lw["their_regard"] else None)
    check("P15b the same person reads narrower to a Genius than to an "
          "Imbecile: her traits reach the read through the snapshot",
          all(_widths.values())
          and (_widths["Genius"][1] - _widths["Genius"][0])
          < (_widths["Imbecile"][1] - _widths["Imbecile"][0]),
          str(_widths))
else:
    check("P15b (no reverse opinion on the first known soul: not exercised)",
          True)

# everyone she can NAME has a line (ctx["people"] feeds the target resolver)
_gap, _nonempty, _seen = [], 0, 0
for _m in REAL:
    _c = snap(_m)
    _seen += 1
    _lined = {b["cid"] for b in _c["people_lines"]["beside"]
              + _c["people_lines"]["elsewhere"]}
    _nonempty += bool(_c["people"])
    _gap += [(_m["name"], p["name"]) for p in _c["people"]
             if p["cid"] not in _lined]
    for e in _c["people_lines"]["elsewhere"]:
        if e.get("seekable") and not e.get("in_keep"):
            _gap.append((_m["name"], "seekable but not in keep"))
check("P11 everyone in ctx['people'] has a person line, across every "
      f"enriched soul ({_seen}; {_nonempty} had someone to name)",
      not _gap, str(_gap[:4]))
check("P12 a person beside her is never also listed ELSEWHERE",
      not ({b["cid"] for b in BES} & {e["cid"] for e in ELS}))
check("P13 elsewhere lines say where: in_keep, seekable",
      all(isinstance(e["in_keep"], bool) and isinstance(e["seekable"], bool)
          for e in ELS if not e.get("is_lord")))

# whom she may send out: an attendant of hers
_att = rows("MATCH (s:Character) WHERE coalesce(s.serves_cid, '') <> '' "
            "AND coalesce(s.is_dead, false) = false RETURN s.id, s.serves_cid "
            "ORDER BY s.id LIMIT 40")
_att_pair = next(((a, o) for a, o in _att if a in RBC and o in RBC
                  and not RBC[a]["is_placeholder"]), None)
if _att_pair:
    _a, _o = _att_pair
    # a crowded hall caps the lines (more_beside): empty it of everyone else, so the
    # attendant is on her line whatever the world's roster
    _La = {c: r for c, r in L.items() if r != HALL}
    _La[_a] = HALL
    _La[_o] = HALL
    _ca = snap(RBC[_o], _La)
    _al = next((b for b in _ca["people_lines"]["beside"] if b["cid"] == _a),
               None)
    check("P14 her own attendant is hers to command, and her tie says so",
          _al and _al["commandable"] is True
          and _al["commandable_why"] == "your attendant"
          and any(t["kind"] == "attendant" for t in _al["ties"]),
          str(_al and (_al["commandable"], _al["ties"])))
else:
    check("P14 (no attendant pair on the roster: not exercised)", True)

# ===========================================================================
# N - news routed onto the people it is about
# ===========================================================================
_beside_named = next(b for b in BES if b.get("name") and not b.get("is_lord"))
_unlisted = next(m for m in REAL if m["cid"] not in
                 {b["cid"] for b in BES} | {e["cid"] for e in ELS}
                 and m["cid"] != SUBJ["cid"])
_GOSSIP = (
    "GOSSIP YOU'VE HEARD (raise it naturally):\n"
    f"- (1 January 1066) {_beside_named['name']} laughed too loudly at supper\n"
    f"- (1 January 1066) {_unlisted['name']} was seen at the cups after hours\n"
    "- (1 January 1066) the county is half in ruin already")
# The Word W5 (080244bd) made the idle turn stop reading drama_engine.gossip_block
# ("Deeds already ride in `deeds_known`; no rumour gossip_block news_block"), so the
# live snapshot carries NO gossip news. The routing itself (snapshot_facts.route_news,
# fed by idle_engine._news_items) is tested directly, on the same block and the same
# listed people the snapshot built.
_real_gossip = de.gossip_block
de.gossip_block = lambda *a, **k: _GOSSIP
try:
    _cn = snap(SUBJ)
finally:
    de.gossip_block = _real_gossip
_bl = next(b for b in _cn["people_lines"]["beside"]
           if b["cid"] == _beside_named["cid"])
_named = [(ln["cid"], ln["name"]) for ln in
          _cn["people_lines"]["beside"] + _cn["people_lines"]["elsewhere"]
          if ln.get("name")]
_by_cid, _rest = sf.route_news(ie._news_items(_GOSSIP), _named)
check("N1 a news item about someone beside her rides HIS line",
      any("laughed too loudly" in k for k in _by_cid.get(_beside_named["cid"], []))
      and not _bl["known"] and not _cn["news"])
check("N2 what no line claims stays as the rest (and the live idle turn carries "
      "no gossip news since the Word W5)",
      len(_rest) == 2
      and not any("laughed too loudly" in n for n in _rest)
      and any(_unlisted["name"] in n for n in _rest)
      and not _cn["news"])

# ===========================================================================
# M - memories
# ===========================================================================


def _orig_recent_memories(conn_, cid, now_min):
    """The reader as it stood before the records split (copied, not imported)."""
    from db import when as _when
    out = []
    try:
        for r in ie._rows(conn_,
                          "MATCH (c:Character {id: $id})-[:HAS_MEMORY]->(m:MemoryNode) "
                          "WHERE m.memory_type = 'short_term' "
                          "RETURN m.subjective_summary, m.current_date "
                          "ORDER BY m.current_date DESC, m.current_time DESC",
                          {"id": cid}):
            if r[0]:
                out.append(_when.dated(str(r[0])[:200], r[1]))
        ltm = []
        today = de.date_of_abs(now_min)
        for r in ie._rows(conn_,
                          "MATCH (c:Character {id: $id})-[:HAS_MEMORY]->(m:MemoryNode) "
                          "WHERE m.memory_type = 'long_term' "
                          "RETURN m.subjective_summary, m.current_date, m.importance, m.emotional_resonance",
                          {"id": cid}):
            if not r[0]:
                continue
            days = max(0, (today - r[1]).days) if r[1] else 0
            imp = r[2] if r[2] is not None else 5
            res = r[3] if r[3] is not None else 5
            # the ONE ranker (db/recall) - the old linear decay buried a
            # ten-year-old grief under last week's quarrel
            from db import recall as _rc
            score = _rc.score(imp, days, res)
            ltm.append((score, _when.dated(str(r[0])[:200], r[1])))
        ltm.sort(key=lambda t: -t[0])
        out.extend(t[1] for t in ltm[:10])
    except Exception:
        pass
    return out


_mem_ok, _mem_n = True, 0
for _m in REAL[:8]:
    _c = snap(_m)
    _want = _orig_recent_memories(conn, _m["cid"], NOW)
    _mem_n += len(_want)
    if _c["you_remember"] != _want or \
            ie._recent_memories(conn, _m["cid"], NOW) != _want:
        _mem_ok = False
check(f"M1 you_remember is what it always was, string for string ({_mem_n} "
      "memories over 8 souls)", _mem_ok and _mem_n > 0)

_real_mr = ie._memory_records
_SYN = {"short": [
    _rec(i, f"{SUBJ['name']} goes to the Great Hall to find company.", 0,
         600 + i) for i in range(7)]
    + [_rec(10 + i, f"{SUBJ['name']} goes to the kitchen to find company.", 0,
            800 + i) for i in range(4)]
    + [_rec(20 + i, f"A thing was done at the {_PLACES[i]} today.", 0,
            100 + i, imp=3) for i in range(8)],
    "long": [_rec(90 + i, f"An old thing number {i}.", 50 + i, imp=5,
                  kind="long_term") for i in range(9)]}
ie._memory_records = lambda *a, **k: _SYN
try:
    _cm = snap(SUBJ)
finally:
    ie._memory_records = _real_mr
_mr = _cm["memories_recent"]
_keys = [sf._norm_memory(r["text"], SUBJ["name"].split()) for r in _mr]
_gh = next((r for r in _mr if "Great Hall" in r["text"]), None)
_kt = next((r for r in _mr if "kitchen" in r["text"]), None)
check("M2 recent: no repeated act, capped at six, repeats counted",
      len(_mr) == 6 and len(set(_keys)) == 6 and _gh and _gh["count"] == 7
      and _kt and _kt["count"] == 4,
      str([(r["text"][-30:], r["count"]) for r in _mr]))
check("M3 older: at most four, none of them a recent line",
      len(_cm["memories_older"]) == 4
      and not ({r["id"] for r in _cm["memories_older"]}
               & {r["id"] for r in _mr}))
check("M4 the real snapshot's recent list is deduped and capped too",
      len(CTX["memories_recent"]) <= 6
      and len({sf._norm_memory(r["text"], SUBJ["name"].split())
               for r in CTX["memories_recent"]}) == len(CTX["memories_recent"])
      and len(CTX["memories_older"]) <= 4)

# ===========================================================================
# X - keys that need a story
# ===========================================================================
_P = next(m for m in REAL if m["cid"] not in (SUBJ["cid"], PID)
          and not any(b["cid"] == m["cid"] for b in BES))
tte.remove_temp_trait(conn, _P["cid"], "Wounded")
tte.add_temp_trait(conn, _P["cid"], "Wounded", 3 * 1440, NOW, source="probe")
tte.add_temp_trait(conn, _P["cid"], "Hungry", 600, NOW, source="probe")
_L3 = dict(L)
_L3[_P["cid"]] = HALL
_cw = snap(_P, _L3)
check("X1 ailments lists the health temp traits, not the needs cards",
      "Wounded" in _cw["ailments"] and "Hungry" not in _cw["ailments"],
      str(_cw["ailments"]))
tte.remove_temp_trait(conn, _P["cid"], "Wounded")
tte.remove_temp_trait(conn, _P["cid"], "Hungry")
check("X1b ...and a hale soul has none", snap(_P, _L3)["ailments"] == [])

_A = next(m for m in REAL if m["cid"] not in (SUBJ["cid"], _P["cid"], PID))
_B = next(m for m in REAL if m["cid"] not in (SUBJ["cid"], _P["cid"], PID,
                                              _A["cid"]))
_day = de.date_of_abs(NOW)
_th = None
try:
    _th = de.create_willed_thread(conn, fort, "feud",
                                  {"cid": _A["cid"], "name": _A["name"]},
                                  {"cid": _B["cid"], "name": _B["name"]}, _day)
except Exception as exc:
    print("   create_willed_thread failed:", exc)
_cs = snap(_A)
_sc = _cs["scheme"]
check("X2 a scheme in motion: its kind, whom it is against, how long, what "
      "comes next - and ctx['arc'] still says only the key",
      _th and _sc and _sc["kind"] == "feud" and _sc["target"] == _B["name"]
      and _sc["days_since"] == 0 and _sc["next_beat"]
      and _sc["next_beat"]["key"] == "sabotage_beat"
      and _sc["next_beat"]["in_days"] == 2 and _sc["next_beat"]["what"]
      and set(_cs["arc"]) == {"key", "id"}, str(_sc))
_cb2 = snap(_B)
check("X2b ...and the one it is against has none of his own",
      _cb2["scheme"] is None and _cb2["arc"] is None)

_C = next(m for m in REAL if m["cid"] not in (SUBJ["cid"], _P["cid"], PID,
                                              _A["cid"], _B["cid"]))
_D = next(m for m in REAL if m["cid"] not in (SUBJ["cid"], _P["cid"], PID,
                                              _A["cid"], _B["cid"], _C["cid"]))
_arc_id = f"rom_probe_{_C['cid'][:8]}"
conn.execute(
    "CREATE (e:EventNode {id: $id, description: $d, type: 'romance_arc', "
    "fort_id: $f, room_id: '', room_name: '', subject_id: $s, target_id: $t, "
    "thread_id: '', template_key: 'romance', state: 'active', juiciness: 4, "
    "is_public: false, abs_minute: $abs, duration_min: 0, created_date: $day, "
    "rumor_t0: 0, detail: $detail})",
    {"id": _arc_id, "d": "arc:romance (probe)", "f": fort, "s": _C["cid"],
     "t": _D["cid"], "abs": NOW, "day": _day,
     "detail": json.dumps({"courter_name": _C["name"],
                           "courtee_name": _D["name"], "affair": False,
                           "dates": 2, "next_date_min": NOW + 150,
                           "history": [], "outcome": None})})
_cc1, _cc2 = snap(_C)["courtship"], snap(_D)["courtship"]
check("X3 a courtship, both ways: who with, which side she is, dates so far, "
      "hours to the next",
      _cc1 and _cc2 and _cc1["with"] == _D["name"] and _cc1["role"] == "courter"
      and _cc2["with"] == _C["name"] and _cc2["role"] == "courtee"
      and _cc1["dates_so_far"] == 2 and _cc1["next_date_in"] == 3
      and _cc1["affair"] is False, str((_cc1, _cc2)))
_E = next(m for m in REAL if m["cid"] not in (
    SUBJ["cid"], _P["cid"], PID, _A["cid"], _B["cid"], _C["cid"], _D["cid"]))
check("X3b ...it is NOT an arc (ctx['arc'] reads drama threads only), and "
      "an uninvolved soul has none",
      snap(_C)["arc"] is None and snap(_E)["courtship"] is None)
conn.execute("MATCH (e:EventNode {id: $id}) SET e.state = 'culminated'",
             {"id": _arc_id})

if SOLAR:
    _Ls = dict(L)
    _Ls[SUBJ["cid"]] = SOLAR
    _cso = snap(SUBJ, _Ls)
    check("X4 a private chamber: public False, its owners named",
          _cso["room_public"] is False and _cso["room_owner"]
          and _cso["room_owner"]["owners"], str(_cso["room_owner"]))
check("X5 the great hall: public, and owned by nobody (pallet-sleepers do "
      "not own it)", CTX["room_public"] is True and CTX["room_owner"] is None,
      str((CTX["room_public"], CTX["room_owner"])))
if SUBJ.get("bed"):
    _Lb = dict(L)
    _Lb[SUBJ["cid"]] = SUBJ["bed"]
    _cb = snap(SUBJ, _Lb)
    check("X6 her own chamber is hers: own True",
          (_cb["room_owner"] or {}).get("own") is True
          and _cb["room_public"] is False, str(_cb["room_owner"]))

# away / far lines: the existing entries plus station and tie
_far_pick = rows("MATCH (c:Character) WHERE 'Contact' IN c.roles "
                 "AND coalesce(c.is_dead, false) = false RETURN c.id, c.name, "
                 "c.roles ORDER BY c.id LIMIT 2")
if len(_far_pick) < 2:       # a newer world has no 'Contact'-role souls: use the strangers
    _far_pick = [r + [rows("MATCH (c:Character {id: $i}) RETURN c.roles",
                           {"i": r[0]})[0][0]] for r in (list(x) for x in OUT[:2])]
_bulk = sf.gather(conn, SUBJ["cid"], [r[0] for r in _far_pick] + [BY_NAME[
    "Derbforgaill Ashby"]["cid"]] if "Derbforgaill Ashby" in BY_NAME
    else [r[0] for r in _far_pick])
_al, _fl = sf.away_far_lines(
    _bulk, me=SUBJ["cid"], kin_all=KIN_ALL[SUBJ["cid"]], spouse=None,
    friends=[{"cid": _far_pick[0][0], "name": _far_pick[0][1]}], lover=None,
    grudge=None,
    away=[{"cid": REAL[1]["cid"], "name": REAL[1]["name"],
           "back_in": "back in about 2 days"}],
    far=[{"cid": r[0], "name": r[1]} for r in _far_pick],
    far_roles={r[0]: r[2] for r in _far_pick}, roster_by_cid=RBC)
check("X7a the character batch carries each soul's visible traits (the read "
      "weighs them): a list on every row, filled on some",
      _bulk.chars and all(isinstance(c.get("visible"), list)
                          for c in _bulk.chars.values())
      and any(c["visible"] for c in _bulk.chars.values()),
      str([(c.get("name"), c.get("visible")) for c in
           list(_bulk.chars.values())[:3]]))
check("X7 away and far lines keep their old entries and add station and tie",
      _al and _al[0]["back_in"] == "back in about 2 days"
      and "station" in _al[0] and "tie" in _al[0]
      and len(_fl) == 2 and all("station" in f and "tie" in f for f in _fl)
      and _fl[0]["tie"] == {"kind": "friend", "word": "friend"}
      and _fl[0]["station"] != "contact", str((_al, _fl)))

# ===========================================================================
# Y - idle v2 data follow-ups: one "yours to command" rule, the lord's own
#     ties, the crowded room's order, the described traits and the mood
# ===========================================================================
from db import send_out as _so                # noqa: E402
from db import door_locks as _dl              # noqa: E402

# --- Y1 the ONE rule: send_out.commands, used by the person lines ----------
check("Y1 snapshot_facts has no rule of its own for 'yours to command'; it "
      "asks send_out.commands, the sending-out mechanic's one predicate",
      not hasattr(sf, "commandable") and sf.send_out is _so
      and callable(_so.commands))
_cmd = dict(other_serves="", other_rank="low", other_noble=False,
            commander_noble=True, commander_housed=True, other_housed=True,
            servants_here=True)
check("Y2 the rule: an attendant is her OWN commander's alone; a household "
      "servant is a noble commander's, in a private room only; never a "
      "noble; never an officer, courtier, soldier or outsider",
      _so.commands("me", "x", **dict(_cmd, other_serves="me"))
      == (True, "your attendant")
      and _so.commands("me", "x", **dict(_cmd, other_serves="someone"))
      == (False, None)                       # bound to somebody else
      and _so.commands("me", "x", **_cmd)
      == (True, "a servant of your household")
      and _so.commands("me", "x", **dict(_cmd, servants_here=False))
      == (False, None)                       # a public room keeps its staff
      and _so.commands("me", "x", **dict(_cmd, commander_noble=False))
      == (False, None)                       # a commoner commands no house
      and _so.commands("me", "x", **dict(_cmd, other_noble=True))
      == (False, None)
      and _so.commands("me", "x", **dict(_cmd, other_noble=True,
                                         other_serves="me"))
      == (False, None)                       # never a noble, even hers
      and _so.commands("me", "x", **dict(_cmd, other_rank="officer"))
      == (False, None)
      and _so.commands("me", "x", **dict(_cmd, other_rank="garrison"))
      == (False, None)                       # the old snapshot rule said yes
      and _so.commands("me", "x", **dict(_cmd, other_housed=False))
      == (False, None)
      and _so.commands("me", "x", **dict(_cmd, commander_housed=False))
      == (False, None)
      and _so.commands("me", "me", **_cmd) == (False, None))

_noble_ids = {r[0] for r in rows(
    "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_noble, false) "
    "= true RETURN c.id", {"ids": [m["cid"] for m in REAL]})}
_bound_ids = {r[0] for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.serves_cid, '') <> '' RETURN c.id")}
_NOBLE = next((m for m in REAL if m["cid"] in _noble_ids), None)
_SERV = next((m for m in ROSTER if m["rank"] in _so.SERVANT_RANKS
              and m["cid"] not in _noble_ids | _bound_ids
              and m["cid"] != PID), None)
_PRIV = next((rid for role, rids in BY_ROLE.items() if role in _dl.BARRED_KINDS
              for rid in rids), None)
if _NOBLE and _SERV and _PRIV:
    _Ly = {c: None for c in L}
    for _m in (_NOBLE, _SERV):
        _Ly[_m["cid"]] = _PRIV
    _cy = snap(_NOBLE, _Ly)
    _sl = next((b for b in _cy["people_lines"]["beside"]
                if b["cid"] == _SERV["cid"]), None)
    _Ly2 = {c: None for c in L}            # the hall, EMPTY but for the pair
    for _m in (_NOBLE, _SERV):
        _Ly2[_m["cid"]] = HALL
    _cy2 = snap(_NOBLE, _Ly2)
    _sl2 = next((b for b in _cy2["people_lines"]["beside"]
                 if b["cid"] == _SERV["cid"]), None)
    check("Y3 a noble in a private room: her household servant's line says "
          "'yours to command' - and in the public hall, where send_out keeps "
          "the staff, it does not",
          _sl and _sl["commandable"] is True
          and _sl["commandable_why"] == "a servant of your household"
          and _sl2 and _sl2["commandable"] is False,
          str((_NOBLE["name"], _SERV["name"], _SERV["rank"], _PRIV,
               _sl and (_sl["commandable"], _sl.get("commandable_why")),
               _sl2 and _sl2["commandable"])))
    _cy3 = snap(_SERV, _Ly)
    _nl = next((b for b in _cy3["people_lines"]["beside"]
                if b["cid"] == _NOBLE["cid"]), None)
    check("Y3b ...and the servant's own view of the noble is never "
          "'yours to command'",
          _nl and _nl["commandable"] is False)
else:
    check("Y3 (no noble + servant + private room in this world: not "
          "exercised)", True)

# --- Y4 the lord's person line carries his kin / spouse / lover tie --------
_PLY = dict(me="me", member={"rank": "family"}, my_noble=False, my_age=30,
            today=de.date_of_abs(NOW), kin_all=[], spouse=None, friends=[],
            lover=None, grudge=None, flames=[], else_order=[], co_present=[],
            co_tiers={}, guest_ages={}, roster_by_cid={}, locations={},
            riders=set(), away_cids=set(), overrides={}, busy=set(),
            activity_of=lambda m: None, asleep_of=lambda m: False,
            player_id="the_lord", player_name="Ketil",
            player_beside=True, player_audience=False, opinion_of_player=40,
            fear_of_player=10, player_grudge=False)


def _lord_of(**over):
    ln = sf.build_people_lines(sf.Bulk(), **dict(_PLY, **over))
    return next(b for b in ln["beside"] + ln["elsewhere"] if b.get("is_lord"))


_l_none = _lord_of()
_l_kin = _lord_of(kin_all=[{"cid": "the_lord", "name": "Ketil",
                            "tie": "son"}])
_l_wife = _lord_of(kin_all=[{"cid": "the_lord", "name": "Ketil",
                             "tie": "husband"}],
                   spouse={"cid": "the_lord", "name": "Ketil"})
_l_lover = _lord_of(lover={"cid": "the_lord", "name": "Ketil"})
_l_bet = _lord_of(spouse={"cid": "the_lord", "name": "Ketil",
                          "betrothed": True})
_l_away = _lord_of(player_beside=False,
                   kin_all=[{"cid": "the_lord", "name": "Ketil",
                             "tie": "son"}])


def _kinds(ln):
    return [t["kind"] for t in ln["ties"]]


check("Y4 the lord's line carries his KIN tie to her (her son), his spouse "
      "tie, his lover tie, a betrothal - and only 'the lord' when he is "
      "none of them; the same when he is away",
      _kinds(_l_none) == ["lord"]
      and _kinds(_l_kin) == ["lord", "kin"]
      and {"kind": "kin", "word": "son"} in _l_kin["ties"]
      and "spouse" in _kinds(_l_wife) and "lord" in _kinds(_l_wife)
      and _kinds(_l_lover) == ["lord", "lover"]
      and _kinds(_l_bet) == ["lord", "betrothed"]
      and _kinds(_l_away) == ["lord", "kin"] and _l_away["beside_you"] is False,
      str([_kinds(x) for x in (_l_none, _l_kin, _l_wife, _l_lover, _l_bet)]))

# --- Y5 a crowded room cuts by relevance, not by cid -----------------------
# This world has no kin pair under one roof, so the tie is a FRIEND - the same
# partition (spouse, lover, kin, friend, grudge, drawn-to first), made on the
# world copy and taken down again. Her friend is the roster's LAST cid, so the
# old cut by cid ([:6] of the roster's own order) would have dropped him.
_roster_ids = [m["cid"] for m in ROSTER if m["cid"] != PID]
_m5 = SUBJ
_pool5 = [c for c in _roster_ids if c != _m5["cid"]]
_fr5 = _pool5[-1] if _pool5 else None
_others5 = _pool5[:-1][:9]
_made5 = False
if _fr5 and len(_others5) >= 7:
    _had5 = rows("MATCH (a:Character {id: $a})-[:IS_FRIEND]-"
                 "(b:Character {id: $b}) RETURN a.id",
                 {"a": _m5["cid"], "b": _fr5})
    if not _had5:
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                     "CREATE (a)-[:IS_FRIEND]->(b)",
                     {"a": _m5["cid"], "b": _fr5})
        _made5 = True
    try:
        _L5 = {c: None for c in L}          # empty the keep
        for _c in _others5 + [_fr5, _m5["cid"]]:
            _L5[_c] = HALL
        _c5 = snap(_m5, _L5)
        _shown5 = [p["cid"] for p in _c5["co_present"]
                   if not p.get("is_player")]
        _hall_order = [c for c in _roster_ids if _L5.get(c) == HALL
                       and c != _m5["cid"]]
        _again5 = [p["cid"] for p in snap(_m5, _L5)["co_present"]
                   if not p.get("is_player")]
        check("Y5 in a crowded hall the people shown beside her are the ones "
              "who matter to her: her friend, last by cid, is shown first and "
              "not cut (the old cut by cid would have dropped him); the rest "
              "are counted in more_beside",
              _hall_order.index(_fr5) >= 6 and _shown5[:1] == [_fr5]
              and len(_shown5) == 6
              and _c5["people_lines"]["more_beside"] >= 1
              and any(b["cid"] == _fr5 and any(t["kind"] == "friend"
                                              for t in b["ties"])
                      for b in _c5["people_lines"]["beside"]),
              f"shown={len(_shown5)} first={_shown5[:1]} friend={_fr5} "
              f"pos={_hall_order.index(_fr5)}")
        check("Y5b ...and the order is stable (the same hall twice, the "
              "same people in the same order)", _again5 == _shown5)
    finally:
        if _made5:
            conn.execute("MATCH (a:Character {id: $a})-[r:IS_FRIEND]->"
                         "(b:Character {id: $b}) DELETE r",
                         {"a": _m5["cid"], "b": _fr5})
else:
    print(f"   Y5: roster of {len(_roster_ids)}: too thin to crowd")
    check("Y5 (roster too thin to crowd a hall: not exercised)", True)

# --- Y6 the profile block fills: described traits, the mood ----------------
_tc = rows("MATCH (c:Character {id: $id}) RETURN "
           "coalesce(c.visible_traits, []), coalesce(c.hidden_traits, [])",
           {"id": SUBJ["cid"]})[0]
_vis6, _hid6 = list(_tc[0]), list(_tc[1])
check("Y6 ctx['traits'] are DESCRIBED strings (the profile block no longer "
      "dies on a missing affect.get_mood), the hidden ones tagged, and "
      "_has_trait finds each by its leading word",
      _vis6 and all(ie._has_trait(CTX, t) for t in _vis6 + _hid6)
      and any(" (" in t for t in CTX["traits"])
      and (not _hid6 or any(t.endswith("[hidden]") for t in CTX["traits"])),
      str(CTX["traits"][:3]))
check("Y6b ...and the mechanical lanes still read the bare names: "
      "ctx['trait_names'] is the roster's own set, and _trait_names turns "
      "either shape into names",
      CTX["trait_names"] == sorted(SUBJ["traits"])
      and sorted(ie._trait_names(CTX)) == sorted(SUBJ["traits"])
      and ie._trait_names({"traits": ["Lustful (You are ...)",
                                      "Brave (You ...) [hidden]", "Shy"]})
      == ["Lustful", "Brave", "Shy"]
      and ie._trait_names({"traits": ["Shy", "Brave"]}) == ["Shy", "Brave"]
      and ie._trait_names({}) == [])
_un = ie._decide_understudy(dict(CTX, letter=None, flame={"cid": "x",
                                                         "name": "X"},
                                 grudge=None, arc=None))
check("Y6c ...so the understudy's trait-weighted choice still runs on the "
      "described ctx", isinstance(_un, dict) and _un.get("intent"))
_sid = SUBJ["cid"]
_had = main.character_moods.pop(_sid, None)
_m_amb = snap(SUBJ)["current_mood"]
main.character_moods[_sid] = "wistful"
_m_set = snap(SUBJ)["current_mood"]
main.character_moods.pop(_sid, None)
if _had is not None:
    main.character_moods[_sid] = _had
check("Y7 the mood falls back to live main.mood_for when character_moods has none, "
      "and explicit main.character_moods overrides it",
      isinstance(_m_amb, str) and bool(_m_amb) and _m_set == "wistful",
      f"{_m_amb!r} {_m_set!r}")

# ===========================================================================
# D - _decide_llm runs on the new ctx; the message is headed prose
# ===========================================================================


class _Msg:
    def __init__(self, content):
        self.content = content
        self.reasoning_content = None


class _Resp:
    def __init__(self, content):
        self.choices = [type("C", (), {"message": _Msg(content)})()]


SENT = []


class _FakeClient:
    def __init__(self, reply):
        outer = self

        class _Comp:
            def create(self_, **kw):
                SENT.append(kw["messages"])
                return _Resp(json.dumps(reply))

        self.chat = type("Chat", (), {"completions": _Comp()})()


_fc = _FakeClient({"reasoning": "a quiet hour", "intent": "brood",
                   "target": None, "doing": "sits with her thoughts",
                   "again_min": 30})
_dec = ie._decide_llm(_fc, CTX)
check("D1 _decide_llm runs on the new ctx and answers", _dec
      and _dec["intent"] == "brood" and SENT)
_user = SENT[-1][1]["content"]
# Idle v2 (2026-10-06) wrote the renderer: the user message is no longer a JSON
# object that could "ignore" the new keys. What D2 protected - the data keys
# are not dumped raw into the prompt - becomes: it is prose, none of the
# machine-style (snake_case) key names appears in it, and the four headings
# the rules reason from always print.
_leaked = [k for k in NEW_KEYS if "_" in k and k in _user]
check("D2 the message is headed prose: not JSON, no raw key name, and the "
      "four always-printed headings are there",
      not _user.lstrip().startswith("{") and not _leaked
      and all(h in _user for h in ("THE MOMENT", "WHERE YOU STAND",
                                   "THE PEOPLE BESIDE YOU", "YOUR SCHEME")),
      str(_leaked) + " | " + _user[:200])
_fc2 = _FakeClient({"reasoning": "to the hall", "intent": "talk",
                    "target": next((b["name"] for b in BES
                                    if b.get("name") and not b.get("is_lord")),
                                   None),
                    "doing": "speaks", "opening": "Good day.", "again_min": 30})
_dec2 = ie._decide_llm(_fc2, CTX)
check("D3 a target named off the old beside list still resolves",
      _dec2 and _dec2["target"] and not _dec2["target"].get("is_player"))

# ===========================================================================
# The sample the orchestrator reads
# ===========================================================================
print("\n=== one full snapshot, the new keys (subject: "
      f"{SUBJ['name']}, a busy hall) ===")
print(json.dumps({k: CTX[k] for k in NEW_KEYS}, indent=2, ensure_ascii=True,
                 default=str))
print("=== the old keys the person lines replace, for comparison ===")
print("news:", json.dumps(CTX["news"], ensure_ascii=True))
print("co_present tags:", json.dumps(
    [(p.get("shown") and p["shown"][:30], p.get("tags")) for p in
     CTX["co_present"]], ensure_ascii=True))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    for f in FAILED:
        print("  FAILED:", f)
    sys.exit(1)
