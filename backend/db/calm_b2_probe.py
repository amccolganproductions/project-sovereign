"""calm_b2_probe — offline probe for CALM-TIDE B2 (R-T3, R-M2, R-M3, R-M4).

Checks:
  1. M2 / R-M2: _MOOD_TRAIT_WEIGHTS uses ONLY real traits from traits.json
     (case-insensitive whole-name match, no substring match, dead keys dropped);
     jovial weights (Witty, Gregarious, Content, Drunkard, Generous); active
     temp_traits (Drunk / Tipsy) boost jovial & flirty while expired ones do
     nothing; feast-day boost on New Year (1 Jan) and religion_calendar feasts
     (and NOT on ordinary Sundays or now_abs == 0); _stress_band uses heat
     (stress - resting_point) at +15 uneasy / +35 afraid.
  2. M4 / R-M4: mood_for derives room-mates' EXPLICIT moods from module globals
     (character_locations + character_moods) with susceptibility scaling
     (Gregarious x1.5 > untraited x1.0 > Paranoid x0.3) and zero recursion on
     ambient moods.
  3. M3 / R-M3: mood_sight.sight appended to posture in idle_render._person and
     main.run_dialogue_generation BODIES AROUND YOU (named _others_b only,
     suppressed in pitch dark, omitted for calm/neutral/asleep); snapshot_facts
     person line carries "mood" beside "strain" (None in pitch dark or asleep).
  4. T3 / R-T3: heat gate in idle_engine offer builders (_crime_offers,
     _tale_offers, _suspicion_offers, _plot_offers, offer_begin_scheme) via
     h01(f"{cid}|{day}|{kind}") < clamp(0.15 + heat/40, 0.15, 1.0); continuing
     offers never gated; idle_render._tail defaults offer_begin_scheme True and
     lists seek_drink first when heat <= 0; _decide_understudy scales grudge
     initiation by _dark_heat_prob and avoids forbidden tokens.

Run via:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe calm_b2_probe
"""
import datetime
import inspect
import json
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main                      # noqa: E402
import move_engine               # noqa: E402
from db import affect, drama_engine as de, holy_day, idle_engine as ie  # noqa: E402
from db import idle_render as ir, light_state, mood_sight, noble_travel  # noqa: E402
from db import plot_keep, religion_calendar, snapshot_facts as sf       # noqa: E402
from db import temp_traits_engine as tte                                # noqa: E402
from db.ages import is_infant                                           # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""), flush=True)


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


conn = main.conn

# ---------------------------------------------------------------------------
# 1. M2 / R-M2 — Real trait weights, temp_traits, feast days, heat stress band
# ---------------------------------------------------------------------------
with open(os.path.join(_HERE, "traits.json"), encoding="utf-8") as _tf:
    _tj = json.load(_tf)
_real_traits = set()
for _sec in ("visible_personality", "physical", "hidden"):
    _blk = _tj.get(_sec) or {}
    for _grp in _blk.get("mutually_exclusive_groups") or ():
        _real_traits.update(_grp)
    _real_traits.update(_blk.get("independent") or ())
_real_traits.update((_tj.get("hidden_personality_conditions") or {}).keys())
_real_traits.update((_tj.get("descriptions") or {}).keys())
_real_low = {t.lower() for t in _real_traits}

_bad_keys = [k for k in main._MOOD_TRAIT_WEIGHTS if k.lower() not in _real_low]
_dead = {"cheer", "kind", "optimist", "melanchol", "stoic", "irritab", "proud"}
check("M2a _MOOD_TRAIT_WEIGHTS keys are all real traits.json names, dead keys gone",
      not _bad_keys and not (_dead & {k.lower() for k in main._MOOD_TRAIT_WEIGHTS}),
      f"bad={_bad_keys}")

check("M2b jovial trait weights match plan (Witty +6, Gregarious +3, Content +2, Drunkard +2, Generous +1)",
      main._MOOD_TRAIT_WEIGHTS.get("Witty", {}).get("jovial") == 6
      and main._MOOD_TRAIT_WEIGHTS.get("Gregarious", {}).get("jovial") == 3
      and main._MOOD_TRAIT_WEIGHTS.get("Content", {}).get("jovial") == 2
      and main._MOOD_TRAIT_WEIGHTS.get("Drunkard", {}).get("jovial") == 2
      and main._MOOD_TRAIT_WEIGHTS.get("Generous", {}).get("jovial") == 1)

_t_ord = de.abs_of(datetime.date(1066, 1, 4), 720)  # Wednesday, non-feast
check("M2c whole-name case-insensitive match (no substring match on fake 'Discontent')",
      [main.ambient_mood({"id": "m2_sub", "visible_traits": ["Discontent"]}, _t_ord + i * 180)
       for i in range(80)]
      == [main.ambient_mood({"id": "m2_sub", "visible_traits": []}, _t_ord + i * 180)
          for i in range(80)]
      and [main.ambient_mood({"id": "m2_sub", "visible_traits": ["witty"]}, _t_ord + i * 180)
           for i in range(80)]
      == [main.ambient_mood({"id": "m2_sub", "visible_traits": ["Witty"]}, _t_ord + i * 180)
          for i in range(80)])

_jov_plain = sum(1 for i in range(240)
                 if main.ambient_mood({"id": f"p_{i}"}, _t_ord) == "jovial")
_jov_witty = sum(1 for i in range(240)
                 if main.ambient_mood({"id": f"p_{i}", "visible_traits": ["Witty"]}, _t_ord) == "jovial")
_jov_drunk = sum(1 for i in range(240)
                 if main.ambient_mood({"id": f"p_{i}",
                                       "temp_traits": json.dumps([{"trait": "Drunk", "until_min": _t_ord + 60}])},
                                      _t_ord) == "jovial")
_exp_rolls = [main.ambient_mood({"id": f"p_{i}",
                                 "temp_traits": json.dumps([{"trait": "Drunk", "until_min": _t_ord}])},
                                _t_ord) for i in range(120)]
_base_rolls = [main.ambient_mood({"id": f"p_{i}"}, _t_ord) for i in range(120)]
check("M2d Witty and active Drunk boost jovial; expired temp_traits have zero effect",
      _jov_witty > _jov_plain + 20 and _jov_drunk > _jov_plain + 20
      and _exp_rolls == _base_rolls,
      f"plain={_jov_plain} witty={_jov_witty} drunk={_jov_drunk}")

_ny_abs = de.abs_of(datetime.date(1066, 1, 1), 720)
_feast_date = next(
    datetime.date(1066, 1, 1) + datetime.timedelta(days=d)
    for d in range(1, 365)
    if religion_calendar.feasts_on(datetime.date(1066, 1, 1) + datetime.timedelta(days=d))
)
_sun_ord = next(
    datetime.date(1066, 1, 1) + datetime.timedelta(days=d)
    for d in range(1, 365)
    if (datetime.date(1066, 1, 1) + datetime.timedelta(days=d)).weekday() == 6
    and not holy_day.is_new_year(datetime.date(1066, 1, 1) + datetime.timedelta(days=d))
    and not religion_calendar.feasts_on(datetime.date(1066, 1, 1) + datetime.timedelta(days=d))
)
check("M2e feast-day check true on 1 Jan & faith feasts, false on ordinary Sunday & now_abs=0",
      main._is_feast_day_abs(_ny_abs)
      and main._is_feast_day_abs(de.abs_of(_feast_date, 720))
      and not main._is_feast_day_abs(de.abs_of(_sun_ord, 720))
      and not main._is_feast_day_abs(0))

_f_warm = sum(1 for i in range(300)
              if main.ambient_mood({"id": f"f_{i}"}, _ny_abs) in ("happy", "jovial"))
_o_warm = sum(1 for i in range(300)
              if main.ambient_mood({"id": f"f_{i}"}, de.abs_of(_sun_ord, 720)) in ("happy", "jovial"))
check("M2f feast day lifts happy/jovial vs non-feast Sunday",
      _f_warm > _o_warm + 15, f"feast={_f_warm} sunday={_o_warm}")

# Paranoid r = 14 + 12 = 26 -> uneasy at 41, afraid at 61; Calm+Content r = 0 -> uneasy at 15, afraid at 35
check("M2g _stress_band uses heat (stress - resting_point) at +15 uneasy and +35 afraid",
      main._stress_band({"visible_traits": ["Paranoid"], "stress": 40, "outlook": 50}) == "calm"
      and main._stress_band({"visible_traits": ["Paranoid"], "stress": 41, "outlook": 50}) == "uneasy"
      and main._stress_band({"visible_traits": ["Paranoid"], "stress": 60, "outlook": 50}) == "uneasy"
      and main._stress_band({"visible_traits": ["Paranoid"], "stress": 61, "outlook": 50}) == "afraid"
      and main._stress_band({"visible_traits": ["Calm", "Content"], "stress": 14, "outlook": 50}) == "calm"
      and main._stress_band({"visible_traits": ["Calm", "Content"], "stress": 15, "outlook": 50}) == "uneasy"
      and main._stress_band({"visible_traits": ["Calm", "Content"], "stress": 35, "outlook": 50}) == "afraid")

# ---------------------------------------------------------------------------
# 2. M4 / R-M4 — Contagion from explicit room-mate moods (no recursion)
# ---------------------------------------------------------------------------
_saved_locs = dict(main.character_locations)
_saved_moods = dict(main.character_moods)
try:
    main.character_locations.clear()
    main.character_moods.clear()
    main.character_locations.update({"rm_p1": "r_test", "rm_p2": "r_test"})
    main.character_moods.update({"rm_p1": "jovial", "rm_p2": "jovial"})

    def _jov_count(traits, placed=True):
        cnt = 0
        for i in range(300):
            cid = f"ct_{i}"
            if placed:
                main.character_locations[cid] = "r_test"
            else:
                main.character_locations.pop(cid, None)
            if main.mood_for({"id": cid, "visible_traits": traits, "stress": 14}, _t_ord) == "jovial":
                cnt += 1
        return cnt

    _c_none = _jov_count([], placed=False)
    _c_par = _jov_count(["Paranoid"], placed=True)
    _c_mid = _jov_count([], placed=True)
    _c_open = _jov_count(["Trusting"], placed=True)
    check("M4a explicit room-mate contagion scales by susceptibility (Trusting > base > Paranoid > isolated)",
          _c_open > _c_mid > _c_par > _c_none,
          f"open={_c_open} mid={_c_mid} par={_c_par} none={_c_none}")

    # Non-recursion: remove explicit moods, leave room-mates in room -> identical to isolated
    main.character_moods.clear()
    _amb_with_peers = []
    for i in range(80):
        main.character_locations[f"nr_{i}"] = "r_test"
        _amb_with_peers.append(main.mood_for({"id": f"nr_{i}", "stress": 14}, _t_ord + i * 180))
    main.character_locations.clear()
    _amb_alone = [main.mood_for({"id": f"nr_{i}", "stress": 14}, _t_ord + i * 180)
                  for i in range(80)]
    check("M4b ambient moods of room-mates never recurse into contagion",
          _amb_with_peers == _amb_alone)
finally:
    main.character_locations.clear()
    main.character_locations.update(_saved_locs)
    main.character_moods.clear()
    main.character_moods.update(_saved_moods)

# ---------------------------------------------------------------------------
# 3. M3 / R-M3 — Seen moods in idle_render, snapshot_facts, and BODIES AROUND YOU
# ---------------------------------------------------------------------------
_base_p = {"cid": "x1", "name": "Edith", "shown": "Edith", "stranger": False,
           "station": "maid", "rank_rel": None, "ties": [], "married_to": None,
           "feel": {"opinion": "warm", "trust": None, "fear": None, "attraction": None},
           "their_regard": None, "asleep": False, "busy": False,
           "posture": "Standing", "activity": "Warming hands.", "strain": None,
           "known": [], "recollection": None}
_ln_jov = ir._person({**_base_p, "mood": "jovial"}, True)
_ln_calm = ir._person({**_base_p, "mood": "calm"}, True)
_ln_slp = ir._person({**_base_p, "asleep": True, "mood": "jovial"}, True)
check("M3a idle_render appends mood_sight.sight to posture when visible, silent for calm/asleep",
      "Now: Standing, in high good humour, warming hands." in _ln_jov
      and "Now: Standing, warming hands." in _ln_calm
      and "in high good humour" not in _ln_slp and "Asleep." in _ln_slp,
      _ln_jov)

pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")[0][0]
fort_id = noble_travel._fort_of(pid)
keep_rows = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type = 'Structure' RETURN s.id, s.name ORDER BY s.id",
    {"f": fort_id})
keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")),
               keep_rows[0][0] if keep_rows else None)
if keep_id:
    main.travel_to_room(main.TravelRequest(room_id=keep_id))
ROOM = main.character_locations.get(pid)
_today = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]
_grown_rows = [
    r for r in rows(
        "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
        "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
        "RETURN c.id, c.name, c.dob ORDER BY c.id")
    if r[2] and not is_infant((_today - r[2]).days // 365) and (_today - r[2]).days >= 18 * 365
][:2]
check("M3b world stage has keep room and two grown NPCs", bool(ROOM) and len(_grown_rows) == 2)

if ROOM and len(_grown_rows) == 2:
    A, B = _grown_rows[0][0], _grown_rows[1][0]
    for _c in (A, B):
        move_engine._write_both(_c, ROOM)
    _now_db = de.now_abs(conn)
    tte.add_temp_trait(conn, A, "Drunk", 360, _now_db, source="probe")
    _rm_payload = main.get_room_details()
    _rm_by_id = {n["id"]: n for n in (_rm_payload.get("npcs") or [])}
    check("M2h get_room_details runs with temp_traits enrichment on room NPCs",
          A in _rm_by_id and bool(_rm_by_id[A].get("mood")))

    main.character_moods[B] = "jovial"
    main.character_mood_at[B] = _now_db

    class _FakeLLM:
        def __init__(self):
            self.calls = []
            outer = self

            class _C:
                def create(self, **kw):
                    outer.calls.append(kw)
                    msg = type("M", (), {"content": '{"thought":"","action":"","speech":"Aye."}',
                                         "reasoning_content": ""})()
                    return type("R", (), {"choices": [type("Ch", (), {"message": msg})()]})()
            self.chat = type("Chat", (), {"completions": _C()})()

    player_d, npcs_d = main.fetch_characters(conn)
    npc_a = next((n for n in npcs_d if n["id"] == A), None)
    fk_lit = _FakeLLM()
    main.run_dialogue_generation(fk_lit, npc_a, [], conn, [player_d] + npcs_d)
    _um_lit = next((m["content"] for m in fk_lit.calls[-1]["messages"] if m["role"] == "user"), "")
    check("M3c BODIES AROUND YOU shows visible mood sight in lit room",
          mood_sight.sight("jovial") in _um_lit, _um_lit[-400:])

    _orig_rl = light_state.room_light
    try:
        light_state.room_light = lambda *a, **kw: {"level": "pitch", "score": 0.0}
        fk_dark = _FakeLLM()
        main.run_dialogue_generation(fk_dark, npc_a, [], conn, [player_d] + npcs_d)
        _um_dark = next((m["content"] for m in fk_dark.calls[-1]["messages"] if m["role"] == "user"), "")
        check("M3d BODIES AROUND YOU suppresses mood sight in pitch dark",
              mood_sight.sight("jovial") not in _um_dark)
    finally:
        light_state.room_light = _orig_rl

    # Snapshot person lines: mood populated when lit, None when pitch dark
    roster_f = de._load_roster(conn, fort_id)
    mem_a = next((m for m in roster_f if m["cid"] == A),
                 {"cid": A, "name": _grown_rows[0][1], "role_key": "family",
                  "roles": [], "traits": set(), "dob": _grown_rows[0][2],
                  "gender": "Male", "rank": None, "bed": None})
    if all(m["cid"] != B for m in roster_f):
        roster_f = list(roster_f) + [{"cid": B, "name": _grown_rows[1][1], "role_key": "family",
                                      "roles": [], "traits": set(), "dob": _grown_rows[1][2],
                                      "gender": "Female", "rank": None, "bed": None}]
    snap_lit = ie._snapshot_context(conn, fort_id, mem_a, roster_f, main.character_locations, pid, _now_db)
    b_line_lit = next((p for p in snap_lit["people_lines"]["beside"] if p.get("cid") == B), None)
    check("M3e snapshot_facts beside person line carries mood == 'jovial' when lit",
          b_line_lit is not None and b_line_lit.get("mood") == "jovial", str(b_line_lit))

    _orig_ll = ie._light_level
    try:
        ie._light_level = lambda *a, **kw: "pitch"
        snap_dark = ie._snapshot_context(conn, fort_id, mem_a, roster_f, main.character_locations, pid, _now_db)
        b_line_dark = next((p for p in snap_dark["people_lines"]["beside"] if p.get("cid") == B), None)
        check("M3f snapshot_facts beside person line clears mood in pitch dark",
              b_line_dark is not None and b_line_dark.get("mood") is None, str(b_line_dark))
    finally:
        ie._light_level = _orig_ll
    main.character_moods.pop(B, None)

# ---------------------------------------------------------------------------
# 4. T3 / R-T3 — State-driven dark unlocks (no daily RNG gate), mood/drink/jealousy
# ---------------------------------------------------------------------------
check("T3a _dark_heat_prob curve & _scheme_offer_open deterministic state catalysts",
      abs(ie._dark_heat_prob(-20) - 0.15) < 1e-9
      and abs(ie._dark_heat_prob(0) - 0.15) < 1e-9
      and abs(ie._dark_heat_prob(10) - 0.40) < 1e-9
      and abs(ie._dark_heat_prob(34) - 1.0) < 1e-9
      and abs(ie._dark_heat_prob(60) - 1.0) < 1e-9
      and not ie._scheme_offer_open(set(), 0, mood="calm", energy=80)
      and ie._scheme_offer_open({"Schemer"}, -10, mood="calm", energy=80)
      and ie._scheme_offer_open(set(), 0, mood="angry", energy=80)
      and ie._scheme_offer_open(set(), 0, grudge={"over": "jealousy"}, energy=80)
      and ie._scheme_offer_open(set(), 15, mood="calm", energy=80)
      and not ie._scheme_offer_open({"Schemer"}, 40, mood="angry", energy=10))

_tail_calm = "\n".join(ir._tail({"age": 30, "stress": 5, "outlook": 50,
                                 "grudge": {"cid": "g1", "name": "Foe"}}, "", "", ""))
_tail_hot = "\n".join(ir._tail({"age": 30, "stress": 45, "outlook": 50,
                                "grudge": {"cid": "g1", "name": "Foe"}}, "", "", ""))
_tail_gated = "\n".join(ir._tail({"age": 30, "stress": 5, "outlook": 50,
                                  "offer_begin_scheme": False,
                                  "grudge": {"cid": "g1", "name": "Foe"}}, "", "", ""))
_tail_cont = "\n".join(ir._tail({"age": 30, "stress": 5, "outlook": 50,
                                 "offer_begin_scheme": False,
                                 "scheme": {"kind": "feud", "target": "Foe"},
                                 "grudge": {"cid": "g1", "name": "Foe"}}, "", "", ""))
check("T3b _tail defaults offer_begin_scheme True, honours False, and never gates press_scheme",
      "- begin_scheme:" in _tail_calm
      and "- begin_scheme:" not in _tail_gated
      and "- press_scheme:" in _tail_cont)
check("T3c _tail puts seek_drink FIRST when heat <= 0 and after begin_scheme when heat > 0",
      _tail_calm.index("- seek_drink:") < _tail_calm.index("- begin_scheme:")
      and _tail_hot.index("- begin_scheme:") < _tail_hot.index("- seek_drink:"))

# _plot_offers: trusts plot_keep earned motives directly (no daily RNG coin flip)
_orig_pof = plot_keep.plot_offers_for
_orig_c8 = ie._c8_plot_offers
_orig_fyp = sf.format_your_plot
_orig_c8w = ie._c8_plot_words
try:
    sf.format_your_plot = lambda c, cid, pl, tg: (pl, tg)
    ie._c8_plot_words = lambda *a, **k: None

    def _stub_init(conn_, fid, mem, ctx_, locs, pid_, nm):
        return {"plot": None, "choices": ("begin_plot",), "targets": {"begin_plot": [{"cid": "t1", "shown": "T"}]}}

    def _stub_c8(conn_, fid, cid, ctx_, bnd, pid_, nm):
        bnd["choices"] = tuple(list(bnd["choices"]) + ["begin_depose_plot"])
        bnd["targets"]["begin_depose_plot"] = [{"cid": "t2", "shown": "L"}]

    plot_keep.plot_offers_for = _stub_init
    ie._c8_plot_offers = _stub_c8
    _bp_calm = sum(1 for d in range(20)
                   if "begin_plot" in ie._plot_offers(conn, fort_id, {"cid": "pl_c"},
                                                      {"stress": 0, "outlook": 50}, {}, pid, (400000 + d) * 1440)[1])
    _bp_hot = sum(1 for d in range(20)
                  if "begin_plot" in ie._plot_offers(conn, fort_id, {"cid": "pl_c"},
                                                     {"stress": 60, "outlook": 50}, {}, pid, (400000 + d) * 1440)[1])

    plot_keep.plot_offers_for = lambda *a, **k: {
        "plot": {"plot_id": "p1", "my_role": "leader"},
        "choices": ("recruit", "seek_support", "strike_plot", "abandon_plot"),
        "targets": {"recruit": [{"cid": "r1"}], "seek_support": [{"cid": "s1"}]},
    }
    ie._c8_plot_offers = lambda *a, **k: None
    _cont_calm = ie._plot_offers(conn, fort_id, {"cid": "pl_c"},
                                 {"stress": 0, "outlook": 50}, {}, pid, 400000 * 1440)[1]
    check("T3d _plot_offers never RNG-blocks earned begin_plot/begin_depose_plot or continuing plot verbs",
          _bp_calm == 20 and _bp_hot == 20
          and set(_cont_calm) == {"recruit", "seek_support", "strike_plot", "abandon_plot"},
          f"calm={_bp_calm}/20 hot={_bp_hot}/20 cont={_cont_calm}")
finally:
    plot_keep.plot_offers_for = _orig_pof
    ie._c8_plot_offers = _orig_c8
    sf.format_your_plot = _orig_fyp
    ie._c8_plot_words = _orig_c8w

# _decide_understudy heat weighting + minor_fence source invariant
_u_base = {
    "cid": "u_test", "name": "Ulf", "traits": ["Vengeful"], "trait_names": ["Vengeful"],
    "hidden_traits": [], "outlook": 50, "values": [], "likes": [], "goals": [],
    "arc": None, "grudge": {"cid": "foe1", "name": "Foe"}, "player_grudge": False,
    "flame": None, "co_present": [], "duty_binds": True, "reach": [], "needs": None,
}
_u_calm_n = sum(1 for h in range(240)
                if ie._decide_understudy({**_u_base, "stress": 5, "now_min": h * 60})["intent"] == "begin_scheme")
_u_hot_n = sum(1 for h in range(240)
               if ie._decide_understudy({**_u_base, "stress": 60, "now_min": h * 60})["intent"] == "begin_scheme")
_u_blocked = sum(1 for h in range(60)
                 if ie._decide_understudy({**_u_base, "stress": 60, "offer_begin_scheme": False,
                                           "now_min": h * 60})["intent"] == "begin_scheme")
_us_src = inspect.getsource(ie._decide_understudy)
check("T3e _decide_understudy scales begin_scheme with heat, honours offer_begin_scheme=False, and keeps minor fence clean",
      _u_hot_n > _u_calm_n + 15 and _u_blocked == 0
      and "private_release" not in _us_src and "seek_drink" not in _us_src,
      f"calm={_u_calm_n} hot={_u_hot_n} blocked={_u_blocked}")

if ROOM and len(_grown_rows) == 2:
    conn.execute("MATCH (c:Character {id: $id}) SET c.gold = 500", {"id": B})
    tte.remove_temp_trait(conn, A, "Drunk")
    _thief_m = {"cid": A, "name": _grown_rows[0][1], "traits": {"Thief", "Wrathful"},
                "dob": _grown_rows[0][2], "age": 30}
    _plain_m = {"cid": A, "name": _grown_rows[0][1], "traits": set(),
                "dob": _grown_rows[0][2], "age": 30}
    _greedy_m = {"cid": A, "name": _grown_rows[0][1], "traits": {"Greedy"},
                 "dob": _grown_rows[0][2], "age": 30}
    _mark_m = {"cid": B, "name": _grown_rows[1][1], "traits": set(),
               "dob": _grown_rows[1][2], "age": 30}
    _c_locs = {A: ROOM, B: ROOM}
    _cr_calm = ie._crime_offers(conn, _thief_m, [_thief_m, _mark_m], _c_locs, pid, _now_db, grudge_cid=B, heat=-10)
    _cr_exhaust = ie._crime_offers(conn, _thief_m, [_thief_m, _mark_m], _c_locs, pid, _now_db, grudge_cid=B, heat=0, energy=10)
    _cr_plain = ie._crime_offers(conn, _plain_m, [_plain_m, _mark_m], _c_locs, pid, _now_db, grudge_cid=B, heat=0, mood="calm")
    _cr_angry = ie._crime_offers(conn, _plain_m, [_plain_m, _mark_m], _c_locs, pid, _now_db, grudge_cid=B, heat=0, mood="angry")
    tte.add_temp_trait(conn, A, "Drunk", 360, _now_db, source="probe")
    try:
        _cr_drunk = ie._crime_offers(conn, _plain_m, [_plain_m, _mark_m], _c_locs, pid, _now_db, grudge_cid=B, heat=0, mood="calm")
    finally:
        tte.remove_temp_trait(conn, A, "Drunk")
    from db import jealousy_heat as _jh_t
    _orig_ct = _jh_t.confront_target
    try:
        _jh_t.confront_target = lambda c, cid_: (B, _jh_t.RIVAL_HEAT) if cid_ == A else None
        _cr_jeal = ie._crime_offers(conn, _plain_m, [_plain_m, _mark_m], _c_locs, pid, _now_db, grudge_cid=None, heat=0, mood="calm")
    finally:
        _jh_t.confront_target = _orig_ct
    # Crowded room deterrence: 4 bystanders deter casual Greedy, but skilled Thief still dares
    _crowd_extra = [{"cid": f"cr_{i}", "name": f"Crowd {i}", "traits": set(), "age": 30} for i in range(3)]
    _crowd_locs = {A: ROOM, B: ROOM, **{m["cid"]: ROOM for m in _crowd_extra}}
    _cr_greedy_crowd = ie._crime_offers(conn, _greedy_m, [_greedy_m, _mark_m] + _crowd_extra, _crowd_locs, pid, _now_db, heat=0)
    _cr_thief_crowd = ie._crime_offers(conn, _thief_m, [_thief_m, _mark_m] + _crowd_extra, _crowd_locs, pid, _now_db, heat=0)
    check("T3f _crime_offers uses deterministic state unlocks (no RNG, angry/drunk/jealousy strike, exhaustion damp, crowd deterrence)",
          "steal" in _cr_calm["choices"] and "strike" in _cr_calm["choices"]
          and "strike" not in _cr_exhaust["choices"]
          and "strike" not in _cr_plain["choices"]
          and "strike" in _cr_angry["choices"]
          and "strike" in _cr_drunk["choices"]
          and "strike" in _cr_jeal["choices"]
          and "steal" not in _cr_greedy_crowd["choices"]
          and "steal" in _cr_thief_crowd["choices"],
          f"calm={_cr_calm['choices']} ex={_cr_exhaust['choices']} plain={_cr_plain['choices']} angry={_cr_angry['choices']} drunk={_cr_drunk['choices']} jeal={_cr_jeal['choices']} gc={_cr_greedy_crowd['choices']} tc={_cr_thief_crowd['choices']}")

import dialogue_prompts as _dp_t
check("T3g parley prompt distinguishes shove (no deed) / slap (slight, non-crime) / punch & kick (assault crime)",
      "no deed or court crime" in _dp_t.DLG_STATIC_SCHEMA
      and "remembered as a slight, not a court crime" in _dp_t.DLG_STATIC_SCHEMA
      and "open assault" in _dp_t.DLG_STATIC_SCHEMA)

# (review rev2 nit) the mood's node-type cache keeps only a type it read: an unread
# node is asked again, never pinned as None.
main._MOOD_NODE_TYPES.pop("loc_probe_unbuilt", None)
check("T4 _mood_node_type never caches an unread node's None",
      main._mood_node_type("loc_probe_unbuilt") is None
      and "loc_probe_unbuilt" not in main._MOOD_NODE_TYPES)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
