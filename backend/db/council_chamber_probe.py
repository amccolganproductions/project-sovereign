"""
council_chamber_probe.py - the backend of the CASES C5f council chamber window
(main.council_state's spoken / floor / soundings / leans / agenda, and
GET /api/council/transcript).

Runs offline on a COPY of the world (no server, no model):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe council_chamber_probe

THE LAW UNDER TEST
------------------
  A  SHAPES      spoken / floor / soundings / leans exist on a live state, one
                 spoken and one lean row per seated soul; agenda rows carry
                 {matter_id, line, kind, on_floor, deferred_until}
  B  FLOOR       empty until a round is noted; then strengths, strongest first,
                 seated souls only; cleared when the sitting closes
  C  LEANS       a soul with no KNOWN stake reads "unknown"; a sounding answer
                 alone never invents a stance; the hidden supporter cast and a
                 bound vote are NEVER read into a lean
  D  TRANSCRIPT  empty when no sitting is live; after convening, a line the sitting
                 spoke comes back as {speaker, cid, text, kind}
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
os.environ.setdefault("SOVEREIGN_INTRO_DONE", "1")

import main  # noqa: E402
import parley_session as ps  # noqa: E402

from db import council_engine as ce  # noqa: E402
from db import council_session as cs  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import matters  # noqa: E402
from db import probe_harness  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


probe_harness.assert_single_identity()
conn = main.conn
pid = matters.player_id(conn)
if not pid:
    print("SKIP: no player character")
    sys.exit(0)
if not main.character_locations.get(pid):
    _r = conn.execute("MATCH (c:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) "
                      "RETURN l.id", {"p": pid})
    if _r.has_next():
        main.character_locations[pid] = _r.get_next()[0]
fort = ie.fort_of_room(conn, main.character_locations.get(pid))
if not fort:
    print("SKIP: the lord is not in a fort")
    sys.exit(0)
ce.ensure_council(conn, pid)
hall = cs.council_room(conn, fort)
if not hall:
    print("SKIP: this keep has no council hall")
    sys.exit(0)
HALL_ID = hall[0]
seated_rows, _ex = cs.attendees(conn, fort, pid)
if len(seated_rows) < 2:
    print("SKIP: no table to seat")
    sys.exit(0)
SEATED = [m["cid"] for m in seated_rows]

# ---- D0: nothing live
ps.set_formal(False)
t0 = main.council_transcript()
check("D the transcript is {ok, lines: []} when no sitting is live",
      t0.get("ok") is True and t0.get("lines") == [], str(t0))
check("D the state is just {live: False} when no sitting is live",
      main.council_state() == {"live": False})

# ---- a live sitting (the register only; no model)
ps.set_formal(True, chair_id=SEATED[0], ev_id="", ends_abs=10 ** 9,
              seated=SEATED, room_id=HALL_ID)
ps.set_sitting_mark(len(main.session_history))
main.parley_spoke_count.clear()
st = main.council_state()
check("A the live state carries spoken / floor / soundings / leans",
      st.get("live") is True and all(isinstance(st.get(k), list)
                                     for k in ("spoken", "floor", "soundings", "leans")),
      str(list(st)))
check("A one spoken row and one lean row per seated soul",
      {r["cid"] for r in st["spoken"]} == set(SEATED)
      and {r["cid"] for r in st["leans"]} == set(SEATED)
      and all(set(r) >= {"cid", "count"} for r in st["spoken"])
      and all(set(r) >= {"cid", "lean", "why"} for r in st["leans"]))
check("A every seated row carries its office (a string, '' for none)",
      all(isinstance(r.get("office"), str) for r in st["seated"]), str(st["seated"]))
# a great officer of the table (the attendees' own station word) shows his office on his card
_great = [m["cid"] for m in seated_rows if any(
    w in str(m.get("seat") or "").lower() for w in ("chancellor", "marshal", "steward", "spymaster"))]
print(f"  offices: {[(r['name'], r['office']) for r in st['seated']]}")
check("A a great officer's card names his office",
      all(next(r["office"] for r in st["seated"] if r["cid"] == c) for c in _great),
      str(st["seated"]))
# an office at ANOTHER ruler's court, and a household band past OFFICE_DEFAULT, are no
# office of this table (review Carbon rev2): the card reads "" (on the probe's copy, restored)
_fx = SEATED[-1]
_fx_row = conn.execute("MATCH (c:Character {id: $c}) RETURN c.roles, coalesce(c.council_of, '')",
                       {"c": _fx}).get_next()
try:
    conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r, c.council_of = $o",
                 {"c": _fx, "r": ["Marshal"], "o": "ch_probe_other_ruler"})
    _o1 = next(r["office"] for r in main.council_state()["seated"] if r["cid"] == _fx)
    conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r, c.council_of = $o",
                 {"c": _fx, "r": ["Jester", "Master of Hounds"], "o": pid})
    _o2 = next(r["office"] for r in main.council_state()["seated"] if r["cid"] == _fx)
    conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r, c.council_of = $o",
                 {"c": _fx, "r": ["Marshal"], "o": pid})
    _o3 = next(r["office"] for r in main.council_state()["seated"] if r["cid"] == _fx)
finally:
    conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r, c.council_of = $o",
                 {"c": _fx, "r": list(_fx_row[0] or []), "o": _fx_row[1] or ""})
check("A an office held at another ruler's court is no office of this table",
      _o1 == "", repr(_o1))
check("A household bands (the fool, the hounds) are no council office",
      _o2 == "", repr(_o2))
check("A ...while his own court's Marshal still reads Marshal", _o3 == "Marshal", repr(_o3))
check("A every lean is for / against / unknown",
      all(r["lean"] in ("for", "against", "unknown") for r in st["leans"]))
check("A agenda rows carry the full contract",
      isinstance(st.get("agenda"), list)
      and all(set(a) >= {"matter_id", "line", "kind", "on_floor", "deferred_until"}
              for a in st["agenda"]), str(st.get("agenda")))

# ---- B: the floor
check("B no round computed: the floor is empty", st["floor"] == [])
for _i in range(3):
    ps.note_sitting_spoke(SEATED[1])
ps.note_floor_bids({SEATED[0]: {"bid": 4, "raw_bid": 5},
                    SEATED[1]: {"bid": 7, "raw_bid": 8},
                    "not_seated_cid": {"bid": 9}})
st = main.council_state()
check("B the round shows seated souls only, strongest first",
      [f["cid"] for f in st["floor"]] == [SEATED[1], SEATED[0]]
      and st["floor"][0]["strength"] == 7, str(st["floor"]))
check("B the spoken count is the table's own tally",
      next(r["count"] for r in st["spoken"] if r["cid"] == SEATED[1]) == 3)

# ---- C: leans never read the hidden cast or a bound vote
ps.add_sounding("What say you?", [{"cid": SEATED[1], "name": "x",
                                   "line": "I have my doubts.", "silent": False}])
st = main.council_state()
snd = {s["cid"]: s["line"] for s in st["soundings"]}
check("C a sounding answer is listed for its soul", SEATED[1] in snd, str(st["soundings"]))
lean1 = next(r for r in st["leans"] if r["cid"] == SEATED[1])
check("C ...but a spoken answer alone is no stance: unknown",
      lean1["lean"] == "unknown", str(lean1))
_orig_cast = main._supporter_cast
_orig_bound = None
try:
    main._supporter_cast = lambda *a, **k: "for"      # a hidden cast must not leak
    try:
        from db import blackmail as _bm
        _orig_bound = _bm.bound_vote_of
        _bm.bound_vote_of = lambda *a, **k: "for"      # nor a bound vote
    except Exception:
        _bm = None
    st = main.council_state()
    stakes = {s["cid"] for s in ((st.get("matter_card") or {}).get("stakes") or [])}
    check("C a lean 'for' appears only where the card names a known stake",
          all(r["lean"] == "unknown" for r in st["leans"] if r["cid"] not in stakes),
          str(st["leans"]))
finally:
    main._supporter_cast = _orig_cast
    if _orig_bound is not None:
        _bm.bound_vote_of = _orig_bound

# ---- D: the transcript
main.session_history.append((main.conn.execute(
    "MATCH (c:Character {id: $i}) RETURN c.name", {"i": SEATED[1]}).get_next()[0],
    "I would hear the steward first."))
main.session_history.append(("Narrator", "*The hall falls quiet.*"))
t1 = main.council_transcript()
kinds = [ln["kind"] for ln in t1.get("lines", [])]
check("D the sitting's lines come back as {speaker, cid, text, kind}",
      t1.get("ok") is True and len(t1["lines"]) >= 2
      and all(set(ln) >= {"speaker", "cid", "text", "kind"} for ln in t1["lines"]),
      str(t1))
check("D the soul's line carries his cid; narration is flagged",
      t1["lines"][-2]["cid"] == SEATED[1] and kinds[-1] == "narration", str(t1["lines"][-2:]))

# ---- E: what the lord heard, as he knows the names (decision 1)
from db import when as _when  # noqa: E402
from db import name_knowledge as _nk  # noqa: E402
import parley_turn as _pt  # noqa: E402
_nm1 = main.conn.execute("MATCH (c:Character {id: $i}) RETURN c.name",
                         {"i": SEATED[1]}).get_next()[0]
_other = frozenset({SEATED[0], SEATED[1]})
main.session_history.append((_nm1, _when.Said("A whisper over the lord's head.", 1,
                                              voice="whisper", heard=_other)))
main.session_history.append((_nm1, _when.Said("Said while the lord was out.", 2,
                                              heard=_other)))
main.session_history.append((_nm1, _when.Said("Said to all, lord hearing.", 3,
                                              heard=frozenset({pid, SEATED[1]}))))
t2 = main.council_transcript()
_texts = [ln["text"] for ln in t2["lines"]]
check("E a whisper not to the lord is absent", "A whisper over the lord's head." not in _texts)
check("E a line said while he was out is absent", "Said while the lord was out." not in _texts)
check("E a line he heard stays", "Said to all, lord hearing." in _texts, str(_texts))
_orig_nset, _orig_fc = _nk.named_set, main.fetch_characters
try:
    _nk.named_set = lambda c, v: set()
    main.fetch_characters = lambda c, *a, **k: (None, [{"id": SEATED[1], "name": _nm1,
                                                        "roles": [], "gender": "male", "age": 40}])
    t3 = main.council_transcript()
    _last = [ln for ln in t3["lines"] if ln["text"] == "Said to all, lord hearing."]
    check("E a stranger's name is masked", bool(_last) and _last[0]["speaker"] != _nm1,
          str(_last))
finally:
    _nk.named_set, main.fetch_characters = _orig_nset, _orig_fc

# ---- F: one sitting, one id (decision 2)
sid1 = ps.sitting_id()
check("F the state and the transcript carry the sitting id",
      main.council_state().get("sitting_id") == sid1 and t2.get("sitting_id") == sid1)
check("F the moot alias serves the same function",
      any(getattr(r, "path", "") == "/api/moot/transcript" for r in main.app.routes))
ps.set_formal(True, chair_id=SEATED[0], ev_id="", ends_abs=10 ** 9,
              seated=SEATED, room_id=HALL_ID)      # not a new sitting: already live
check("F a set_formal on a live sitting keeps the id", ps.sitting_id() == sid1)

# ---- G: the floor is only who wants it (decision 3)
# the CURRENT urge (bid) decides, as the parley's urge list shows it: a laddered
# claimant (raw 2, bid 5) wants the floor; a pulled-back one (raw 6, bid 3) does not
ps.note_floor_bids({SEATED[0]: {"bid": 5, "raw_bid": 2},
                    SEATED[1]: {"bid": 9, "raw_bid": 9},
                    SEATED[0] + "y": {"bid": 3, "raw_bid": 6},
                    SEATED[0] + "x": {"bid": 8, "raw_bid": 8}},
                   min_bid=_pt.SETTLE_FLOOR, last_speaker=SEATED[0] + "x")
check("G only claimants whose current urge is at or above the settle floor, not the last speaker",
      ps.floor_bids() == {SEATED[0]: 5, SEATED[1]: 9}, str(ps.floor_bids()))
check("G who_next's council_floor is the chamber's own floor rows",
      main._council_floor_rows() == main.council_state()["floor"]
      and [f["cid"] for f in main.council_state()["floor"]] == [SEATED[1], SEATED[0]],
      str(main._council_floor_rows()))
main._note_floor_bids({})
check("G a settle (no bids) clears the floor", ps.floor_bids() == {})

# ---- H: spoken = at this sitting (decision 4)
main.parley_spoke_count[SEATED[1]] = 99
st = main.council_state()
check("H spoken reads the sitting's own tally, never parley_spoke_count",
      next(r["count"] for r in st["spoken"] if r["cid"] == SEATED[1]) == 3)

# ---- I: the agenda is read once per poll (decision 5)
_calls = [0]
_orig_cai = matters.council_agenda_items
def _counting(*a, **k):
    _calls[0] += 1
    return _orig_cai(*a, **k)
try:
    matters.council_agenda_items = _counting
    main.council_state()
finally:
    matters.council_agenda_items = _orig_cai
check("I council_agenda_items is called once per council_state", _calls[0] <= 1, str(_calls[0]))

# ---- a NEW sitting bumps the id and clears the tally
ps.set_formal(False)
ps.set_formal(True, chair_id=SEATED[0], ev_id="", ends_abs=10 ** 9,
              seated=SEATED, room_id=HALL_ID)
check("F a new sitting bumps the id", ps.sitting_id() == sid1 + 1)
check("H ...and starts a fresh spoken tally", ps.sitting_spoken() == {})

# ---- B2: closing clears the floor
ps.set_formal(False)
check("B the floor is cleared when the sitting closes", ps.floor_bids() == {})
check("D ...and the transcript is empty again", main.council_transcript().get("lines") == [])

# ---- J: sounding leans, debate lean shifts, vote reminder, anti-oracle & targeted floor grant
import asyncio, json as _json  # noqa: E402
from db import blackmail as _bm2, council_division as cdiv, deed_menu as dm, earshot as _es  # noqa: E402

class _FakeLLM:
    _is_fake_preview = True
    def __init__(self, replies):
        self.replies, self.prompts, self.chat = list(replies), [], type("C", (), {"completions": self})()
    def create(self, **kw):
        self.prompts.append(kw["messages"][0]["content"])
        txt = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        return type("R", (), {"choices": [type("Ch", (), {"message": type("M", (), {"content": txt, "reasoning_content": ""})()})()]})()

async def _drain_sse(resp):
    return "".join([c.decode("utf-8") if isinstance(c, bytes) else str(c) async for c in resp.body_iterator])

def _tr(speech, lean=None):
    return _json.dumps({"thought": "I weigh the cost.", "acts": [], "voice": "normal", "speech": speech, "beat": "",
                        "feelings": [], "mood": None, "leave_room": False, "new_purpose": False,
                        "resolve": None, "order_response": None, "vote": None, "lean": lean, "note_to_self": None})

_ask_ids = sorted(c for c in SEATED if c != pid)
_orig_ai, _orig_mem = main.ai_client, set(main.active_parley_members)
_orig_mode = conn.execute("MATCH (g:GameState) RETURN g.current_mode").get_next()[0]
_orig_rooms = {c: (r.get_next()[0] if (r := conn.execute("MATCH (c:Character {id: $i})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id", {"i": c})).has_next() else main.character_locations.get(c)) for c in [pid, *_ask_ids]}
try:
    _es.clear()
    for _c in [pid, *_ask_ids]:
        main.move_engine._write_both(_c, HALL_ID)
    conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
    ps.set_formal(True, chair_id=_ask_ids[0], ev_id="", ends_abs=10 ** 9, seated=SEATED, room_id=HALL_ID)
    ps.begin_matter("Begin the mill at Penborough", matter_id="m_mill")
    _fk = _FakeLLM(['{"line": "Build it now.", "lean": "for"}', '{"line": "Wait and see.", "lean": "maybe"}'])
    check("J sound_one parses lean, defaults bad enum to unknown, and omits lean when free",
          cdiv.sound_one(_fk, cdiv.sound_head("?", "C", []), "T") == {"line": "Build it now.", "lean": "for"} and cdiv.sound_one(_fk, cdiv.sound_head("?", "C", []), "T")["lean"] == "unknown"
          and "lean" not in (cdiv.sound_one(_FakeLLM(['{"line": "Fair."}']), cdiv.sound_head("?", "C", [], free=True), "T", free=True) or {}))
    main.ai_client = _FakeLLM([_json.dumps({"line": "I speak my mind.", "lean": "for" if i == 0 else ("against" if i == 1 else "unknown")}) for i in range(len(_ask_ids))])
    asyncio.run(_drain_sse(main.council_sound(main.CouncilSound(question="Where stand you?"))))
    lmap = {r["cid"]: r for r in main.council_state()["leans"]}
    check("J council_sound increments sitting_spoken and records non-unknown leans",
          ps.sitting_spoken().get(_ask_ids[0], 0) >= 1 and lmap[_ask_ids[0]]["lean"] == "for" and lmap[_ask_ids[1]]["lean"] == "against" and (len(_ask_ids) < 3 or lmap[_ask_ids[2]]["lean"] == "unknown"), str(lmap))
    _pl_j, _np_j = main.fetch_characters(conn, scene_ids={pid, *_ask_ids[:min(3, len(_ask_ids))]})
    _by_j = {n["id"]: n for n in _np_j}
    check("J active council turn_schema offers nullable lean", "lean" in dm.turn_schema(dm.build_deed_menu(conn, _by_j[_ask_ids[0]], [_pl_j, *_np_j], formal_council=True), formal=True)["properties"])
    main.active_parley_members = {pid, *_ask_ids[:min(3, len(_ask_ids))]}
    ps.note_floor_bids({_ask_ids[1]: {"bid": 9}})
    main._hold_pending_bid({"settled": False, "winning_id": _ask_ids[1], "highest_bid": 9, "bids": {_ask_ids[1]: {"bid": 9, "raw_bid": 9}}, "bidding_prompt": "", "prompts": {}}, _by_j.keys())
    main.ai_client = _FakeLLM([_tr("You have moved me, my lord; our chest cannot bear the mill.", lean="against")])
    _g1 = main.post_parley_interject(main.InterjectRequest(deliberate=True, speaker_id=_ask_ids[0]))
    check("J speaker_id grants floor directly, clears pending_bid & stale floor_bids, and debate lean shifts stance to against",
          _g1.get("spoke") is True and _g1["turn"]["winner_id"] == _ask_ids[0] and main._pending_bid["sel"] is None and ps.floor_bids() == {} and next(r["lean"] for r in main.council_state()["leans"] if r["cid"] == _ask_ids[0]) == "against")
    _vb = cdiv.voter_block(_by_j[_ask_ids[0]], known_stakes={_ask_ids[0]: {"lean": "for"}})
    _pcli, _rem = _FakeLLM(['{"note": "n", "why": "w", "cast": "against"}']), cdiv.voter_lean_reminder(_ask_ids[0], known_stakes={_ask_ids[0]: {"lean": "for"}})
    cdiv.poll_one(_pcli, "HEAD", _vb, voter_id=_ask_ids[0])
    check("J voting prompt injects 1 compact lean reminder sentence (expressed overrides stake, never duplicated)", bool(_rem) and _rem.count(".") == 1 and "lean against" in _vb and _pcli.prompts[0].count(_rem) == 1, repr(_rem))
    _oc, _ob = main._supporter_cast, _bm2.bound_vote_of
    try:
        main._supporter_cast, _bm2.bound_vote_of = (lambda *a, **k: "for"), (lambda *a, **k: "for")
        ps.begin_matter("A fresh matter", matter_id="m_fresh")
        _st_fr = main.council_state()
        _stk_fr = {s["cid"] for s in ((_st_fr.get("matter_card") or {}).get("stakes") or [])}
        check("J new matter scopes leans clean and anti-oracle never leaks hidden casts", all(r["lean"] == "unknown" for r in _st_fr["leans"] if r["cid"] not in _stk_fr) and ps.expressed_leans_for("m_fresh") == {}, str(_st_fr["leans"]))
    finally:
        main._supporter_cast, _bm2.bound_vote_of = _oc, _ob
    ps.set_phase(ps.PHASE_BETWEEN_MATTERS)
    check("J between_matters omits lean from turn_schema", "lean" not in dm.turn_schema(dm.build_deed_menu(conn, _by_j[_ask_ids[0]], [_pl_j, *_np_j], formal_council=True), formal=True)["properties"])
    main.ai_client = _FakeLLM([_tr("Hear my open-floor word, my lord.")])
    _g2, _g_bad = main.post_parley_interject(main.InterjectRequest(deliberate=True, speaker_id=_ask_ids[1])), main.post_parley_interject(main.InterjectRequest(deliberate=True, speaker_id=pid))
    check("J open-floor speaker_id grants floor directly and refuses player/non-member", _g2.get("spoke") is True and _g2["turn"]["winner_id"] == _ask_ids[1] and _g_bad.get("spoke") is False)
finally:
    main.ai_client, main.active_parley_members = _orig_ai, _orig_mem
    conn.execute("MATCH (g:GameState) SET g.current_mode = $m", {"m": _orig_mode})
    for _c, _rm in _orig_rooms.items():
        if _rm:
            main.move_engine._write_both(_c, _rm)
    ps.set_formal(False)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAIL:", f)
sys.exit(1 if FAILED else 0)
