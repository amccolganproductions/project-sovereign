"""
Fight paths probe (Phase B2-int) — every existing violent path runs on the
fight engine and conditions system.

THE LAWS THIS PINS
------------------------------------------------------------------------------
  FP1  Idle `strike` between two NPCs resolves via `fight.quick` (producing a
       structured `fight_outcome`), AND still records the `assault` deed and
       the victim's stress (+contact_engine.STRIKE_STRESS).
  FP2  The PLAYER stands as a candidate for idle `strike` ONLY (never `steal`)
       when in the same room under the same nature/opinion/grudge rules; a
       strike against the player calls `fight.start` (interactive) and is
       refused while another fight is already live.
  FP3  `drama_engine._resolve_duel` runs through `fight.quick(kind="duel_yield")`
       with swords lent to unarmed duelists, without rolling `DUEL_DEATH_P`,
       and preserves `duel_resolved`, `IS_RIVAL`, and loser stress.
  FP4  `crime_actions.murder` still refuses an NPC killing the player when
       `open_fight=False` ("beyond a soul's blade") and allows it when
       `open_fight=True`, running the player death / succession path cleanly.
  FP5  `war_engine._battle_fates` exposes a losing non-player ruler-commander
       (`cmd not in knights`) on the `fate_cmd` roll: dead (`de.request_death`
       + `host["commander_cid"] == ""`), captured (`_capture` +
       `host["commander_cid"] == ""`), or 25% sev-2 battle wound (`hp_cost=0`).

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe fight_paths_probe
"""
import inspect
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main                                 # noqa: E402
from db import conditions                   # noqa: E402
from db import contact_engine as ce        # noqa: E402
from db import crime_actions as ca          # noqa: E402
from db import death_engine as d_eng        # noqa: E402
from db import drama_engine as de           # noqa: E402
from db import fight                        # noqa: E402
from db import idle_engine as ie            # noqa: E402
from db import noble_travel                 # noqa: E402
from db import war_engine as we             # noqa: E402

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

# ===========================================================================
# Stage setup (using existing world souls so no NULL string columns are created)
# ===========================================================================
pid, pname = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
                  "RETURN c.id, c.name ORDER BY c.id LIMIT 1")[0]
souls = [(r[0], r[1]) for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "AND c.name IS NOT NULL RETURN c.id, c.name ORDER BY c.id LIMIT 30")]
assert len(souls) >= 10, "the world needs at least ten non-player souls"

(S_A, S_A_N), (S_B, S_B_N), (D_A, D_A_N), (D_B, D_B_N), \
    (R_DEAD, _), (R_CAP, _), (R_WND, _), (HEIR_C, _) = souls[:8]

fort_id = noble_travel._fort_of(pid)
keep_rows = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type = 'Structure' RETURN s.id, s.name ORDER BY s.id",
    {"f": fort_id})
keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")),
               keep_rows[0][0] if keep_rows else None)
main.travel_to_room(main.TravelRequest(room_id=keep_id))
ROOM = main.character_locations.get(pid)
NOW = de.now_abs(conn)
TODAY, _ = de.game_clock(conn)


def _years_ago(years):
    try:
        return TODAY.replace(year=TODAY.year - years)
    except ValueError:
        return TODAY.replace(year=TODAY.year - years, day=28)


def _set_traits(cid, vis=(), hid=(), phy=()):
    conn.execute(
        "MATCH (c:Character {id: $id}) SET c.visible_traits = $v, "
        "c.hidden_traits = $h, c.physical_traits = $p",
        {"id": cid, "v": list(vis), "h": list(hid), "p": list(phy)})


def _set_opinion(a, b, score):
    conn.execute("MATCH (x:Character {id: $a})-[r:OPINION_OF]->"
                 "(y:Character {id: $b}) DELETE r", {"a": a, "b": b})
    conn.execute("MATCH (x:Character {id: $a}), (y:Character {id: $b}) "
                 "CREATE (x)-[:OPINION_OF {score: $s}]->(y)",
                 {"a": a, "b": b, "s": int(score)})


def _clean_kin(cid):
    for rel in ("MARRIED_TO", "BETROTHED_TO", "IS_PARENT_OF", "IS_CHILD_OF", "IS_RIVAL"):
        conn.execute(f"MATCH (a:Character {{id: $c}})-[r:{rel}]->(:Character) "
                     f"DELETE r", {"c": cid})
        conn.execute(f"MATCH (:Character)-[r:{rel}]->(a:Character {{id: $c}}) "
                     f"DELETE r", {"c": cid})


def _stress_of(cid):
    return int(rows("MATCH (c:Character {id: $id}) RETURN coalesce(c.stress, 0)",
                    {"id": cid})[0][0])


def _health_of(cid):
    return int(rows("MATCH (c:Character {id: $id}) RETURN coalesce(c.health, 100)",
                    {"id": cid})[0][0])


for _c in (S_A, S_B, D_A, D_B, R_DEAD, R_CAP, R_WND):
    _clean_kin(_c)
    conn.execute("MATCH (c:Character {id: $id}) SET c.dob = $d, c.health = 100, "
                 "c.stress = 10, c.temp_traits = '[]'",
                 {"id": _c, "d": _years_ago(28)})

# ===========================================================================
# FP1 & FP2 — Idle strike between NPCs + player as strike target
# ===========================================================================
print("\n--- FP1 & FP2: Idle strike + player target ---")
_set_traits(S_A, vis=("Wrathful", "Greedy"))
_set_traits(S_B, vis=())
_set_opinion(S_A, S_B, -60)

def _mem(cid, name, traits):
    return {"cid": cid, "name": name, "traits": set(traits), "age": 28}


roster_fp = [_mem(S_A, S_A_N, ["Wrathful", "Greedy"]), _mem(S_B, S_B_N, [])]
locs_fp = {S_A: ROOM, S_B: ROOM}
ie._roster_hint = lambda conn_, fort_: roster_fp
ctx_a = {"cid": S_A, "name": S_A_N, "trait_names": ["Wrathful", "Greedy"],
         "age": 28}

offers_npc = ie._crime_offers(conn, roster_fp[0], roster_fp, locs_fp, pid, NOW)
strike_offer_npc = offers_npc.get("strike") or []
check("FP1a _crime_offers offers strike against despised NPC in room",
      any(o["cid"] == S_B for o in strike_offer_npc), str(offers_npc))

stress_b_before = _stress_of(S_B)
dec_npc = {"intent": "strike", "line": "", "thought": "Take that."}
ev_npc = []
res_npc = ie._execute_crime(conn, fort_id, ctx_a, dec_npc, "strike",
                            {"cid": S_B, "name": S_B_N}, locs_fp, pid,
                            ev_npc, NOW)
f_out = dec_npc.get("fight_outcome")
deed_rows = rows(
    "MATCH (a:Character {id: $a})-[r:INVOLVED_IN]->(d:Deed) "
    "WHERE r.role = 'actor' AND d.kind = 'assault' AND d.victim_id = $b "
    "RETURN d.id ORDER BY d.id", {"a": S_A, "b": S_B})
stress_b_after = _stress_of(S_B)

check("FP1b idle strike between NPCs returns a strike tag and runs fight.quick",
      str(res_npc).startswith("strike") and isinstance(f_out, dict)
      and bool((dec_npc.get("fight") or {}).get("ok")),
      f"res={res_npc} fight_outcome={f_out}")
check("FP1c idle strike records the assault deed and bumps victim stress",
      len(deed_rows) >= 1 and stress_b_after > stress_b_before,
      f"deeds={deed_rows} stress={stress_b_before}->{stress_b_after} "
      f"(STRIKE_STRESS={ce.STRIKE_STRESS})")

# Player in room: candidate for strike ONLY (never steal)
conn.execute("MATCH (c:Character {id: $id}) SET c.gold = 200", {"id": pid})
_set_opinion(S_A, pid, -60)
locs_with_player = {S_A: ROOM, pid: ROOM}
offers_pl = ie._crime_offers(conn, roster_fp[0], roster_fp, locs_with_player,
                             pid, NOW + 120)
check("FP2a player in room with quarrel/grudge is a strike target",
      any(o["cid"] == pid for o in offers_pl.get("strike") or []),
      str(offers_pl))
check("FP2b player is NEVER a steal target",
      all(o["cid"] != pid for o in offers_pl.get("steal") or []),
      str(offers_pl))

fight._clear_fight_state(conn)
dec_pl = {"intent": "strike", "line": "", "thought": "At the lord."}
res_pl = ie._execute_crime(conn, fort_id, ctx_a, dec_pl, "strike",
                           {"cid": pid, "name": pname}, locs_with_player, pid,
                           [], NOW + 120)
live_f = fight.current(conn)
check("FP2c strike at player starts interactive fight (fight.start)",
      str(res_pl).startswith("strike") and isinstance(live_f, dict)
      and pid in (live_f.get("fighters") or {}),
      f"res={res_pl} live={live_f}")

# While fight is live, another strike at player is refused
dec_pl2 = {"intent": "strike", "line": "", "thought": "Again."}
res_pl2 = ie._execute_crime(conn, fort_id, ctx_a, dec_pl2, "strike",
                            {"cid": pid, "name": pname}, locs_with_player,
                            pid, [], NOW + 121)
check("FP2d strike at player refused ('brood') while another fight is live",
      res_pl2 == "brood", f"res={res_pl2}")
fight._clear_fight_state(conn)

# ===========================================================================
# FP3 — drama_engine._resolve_duel runs through fight.quick(kind="duel_yield")
# ===========================================================================
print("\n--- FP3: drama_engine._resolve_duel ---")
duel_src = inspect.getsource(de._resolve_duel).split(chr(34) * 3, 2)[2]  # body, docstring cut
check("FP3a _resolve_duel uses fight.quick('duel_yield') and no DUEL_DEATH_P roll",
      "duel_yield" in duel_src and "DUEL_DEATH_P" not in duel_src,
      duel_src)

# Pick a synthetic event id that does not trigger the 20% flee/exile roll
duel_ev_id = next(
    f"ev_fp_duel_{i}" for i in range(1, 50)
    if de.h01(f"ev_fp_duel_{i}|flee") >= 0.2
)
duel_ev = {
    "id": duel_ev_id,
    "subject_id": D_A,
    "target_id": D_B,
    "abs_minute": NOW + 200,
    "duration_min": 15,
    "room_id": ROOM,
    "detail_obj": {"flags": {}, "room": ROOM},
}
de._resolve_duel(conn, duel_ev)
duel_out = duel_ev["detail_obj"].get("outcome") or {}
rival_rows = rows(
    "MATCH (a:Character {id: $a})-[:IS_RIVAL]-(b:Character {id: $b}) "
    "RETURN a.id ORDER BY a.id", {"a": D_A, "b": D_B})
cond_da = conditions.conditions_of(conn, D_A)
cond_db = conditions.conditions_of(conn, D_B)

check("FP3b _resolve_duel sets duel_resolved and winner/loser outcome",
      bool(duel_ev["detail_obj"]["flags"].get("duel_resolved"))
      and duel_out.get("winner") in (D_A, D_B)
      and duel_out.get("loser") in (D_A, D_B)
      and duel_out.get("winner") != duel_out.get("loser"),
      str(duel_ev["detail_obj"]))
check("FP3c _resolve_duel leaves engine wound condition or IS_RIVAL aftermath",
      bool(cond_da or cond_db or rival_rows),
      f"cond_a={cond_da} cond_b={cond_db} rivals={rival_rows}")

# ===========================================================================
# FP4 —war_engine._battle_fates ruler-commander branch (before player death)
# ===========================================================================
print("\n--- FP4: war_engine._battle_fates ruler-commander branch ---")
captor_titles = rows("MATCH (t:TitleNode) RETURN t.id ORDER BY t.id LIMIT 1")
captor_tid = captor_titles[0][0]
war_stub = {"id": "w_fp_ruler_probe", "attacker_title": captor_tid,
            "defender_title": captor_tid, "goal_title": captor_tid}

# Find deterministic day_ord values for dead, captured, and spared+wounded
day_dead = next(
    d for d in range(700000, 705000)
    if we.h01(f"fate_cmd|{war_stub['id']}|{d}|{R_DEAD}") < we.FATE_CMD_DEAD
)
day_cap = next(
    d for d in range(700000, 705000)
    if we.FATE_CMD_DEAD <= we.h01(f"fate_cmd|{war_stub['id']}|{d}|{R_CAP}")
    < we.FATE_CMD_DEAD + we.FATE_CMD_CAPTURED
)
day_wnd = next(
    d for d in range(700000, 705000)
    if we.FATE_CMD_DEAD + we.FATE_CMD_CAPTURED
    <= we.h01(f"fate_cmd|{war_stub['id']}|{d}|{R_WND}")
    < we.FATE_CMD_DEAD + we.FATE_CMD_CAPTURED + 0.25
)

# 1) Dead ruler-commander
ha_dead = {"id": "h_fp_dead", "side": "attacker", "owner_title": captor_tid,
           "knights": "[]", "levy": "[]", "commander_cid": R_DEAD}
hd_win = {"id": "h_fp_win", "side": "defender", "owner_title": captor_tid,
          "knights": "[]", "levy": "[]", "commander_cid": ""}
rep_dead = {}
we._battle_fates(conn, war_stub, ha_dead, hd_win, -5, day_dead, [], rep=rep_dead)
pend_dead = [p for p in d_eng._load_blob(conn, "pending_deaths")
             if p.get("cid") == R_DEAD]
check("FP4a losing ruler-commander death roll queues request_death and clears commander_cid",
      ha_dead["commander_cid"] == ""
      and bool(pend_dead)
      and any(f[0] == R_DEAD and f[4] == "dead" for f in rep_dead.get("fates", [])),
      f"cmd={ha_dead['commander_cid']} pending={pend_dead} fates={rep_dead.get('fates')}")

# 2) Captured ruler-commander
ha_cap = {"id": "h_fp_cap", "side": "attacker", "owner_title": captor_tid,
          "knights": "[]", "levy": "[]", "commander_cid": R_CAP}
rep_cap = {}
we._battle_fates(conn, war_stub, ha_cap, hd_win, -5, day_cap, [], rep=rep_cap)
pris_rows = rows("MATCH (c:Character {id: $c})-[p:PRISONER_OF]->(t:TitleNode) "
                 "RETURN t.id ORDER BY t.id", {"c": R_CAP})
check("FP4b losing ruler-commander capture roll creates PRISONER_OF and clears commander_cid",
      ha_cap["commander_cid"] == ""
      and len(pris_rows) >= 1
      and any(f[0] == R_CAP and f[4] == "captured" for f in rep_cap.get("fates", [])),
      f"cmd={ha_cap['commander_cid']} pris={pris_rows} fates={rep_cap.get('fates')}")

# 3) Spared + 25% sev-2 battle wound (hp_cost=0)
ha_wnd = {"id": "h_fp_wnd", "side": "attacker", "owner_title": captor_tid,
          "knights": "[]", "levy": "[]", "commander_cid": R_WND}
rep_wnd = {}
we._battle_fates(conn, war_stub, ha_wnd, hd_win, -5, day_wnd, [], rep=rep_wnd)
wnd_conds = conditions.conditions_of(conn, R_WND)
wnd_cond = wnd_conds[0] if wnd_conds else None
check("FP4c losing ruler-commander spared+wound roll adds sev-2 battle wound with hp_cost=0",
      isinstance(wnd_cond, dict)
      and wnd_cond.get("source") == "battle"
      and int((wnd_cond.get("cond") or {}).get("sev") or 0) == 2
      and _health_of(R_WND) == 100,
      f"cond={wnd_cond} health={_health_of(R_WND)}")

# ===========================================================================
# FP5 — crime_actions.murder open_fight gate on the player
# ===========================================================================
print("\n--- FP5: crime_actions.murder open_fight gate ---")
# R2-fix check: _crime_offers does not offer player while fight_state is set or in parley
conn.execute("MATCH (g:GameState) SET g.fight_state = '{\"fight_id\":\"busy\"}'")
offers_busy = ie._crime_offers(
    conn,
    {"cid": S_A, "name": "Cuthbert", "traits": ["Wrathful"]},
    [{"cid": S_A, "name": "Cuthbert"}, {"cid": pid, "name": "Lord"}],
    {S_A: ROOM, pid: ROOM},
    pid,
    NOW + 490,
)
conn.execute("MATCH (g:GameState) SET g.fight_state = ''")
check(
    "FP4d _crime_offers does not offer the player as a strike target while fight_state is set",
    all(t.get("cid") != pid for t in (offers_busy.get("strike") or [])),
    str(offers_busy),
)

# R2-fix check: shire_session.pronounce leaves case open with trial_pending when player demands trial
from db import shire_session as ss
from db import justice_engine as je
FORT = (de.BUBBLE_FORT or {}).get("id") or ""
conn.execute("MATCH (k:CaseNode {id: 'case_fp_shire_tbc'}) DELETE k")
conn.execute(
    "CREATE (k:CaseNode {id: 'case_fp_shire_tbc', state: 'bound_over', "
    "crime: 'assault', accused_id: $p, accuser_id: $a, "
    "victim_id: $a, fort_id: $f, county_id: '', court: 'shire', "
    "event_id: 'fp_shire_tbc', deed_id: '', minted_minute: $m, detail: '{}'})",
    {"p": pid, "a": S_A, "f": FORT, "m": int(NOW + 495)},
)
sh_res = ss.pronounce(conn, je.case_of(conn, "case_fp_shire_tbc"), NOW // 1440, [], [],
                      player_vote="trial", player_present=True)
sh_case = je.case_of(conn, "case_fp_shire_tbc")
check(
    "FP4e shire_session.pronounce returns trial_pending and leaves case open when player demands trial",
    sh_res.get("ok") is True
    and sh_res.get("verdict") == "trial_pending"
    and sh_case.get("state") == "bound_over"
    and not (sh_case.get("detail_obj") or {}).get("doom_applied"),
    f"sh_res={sh_res} sh_case={sh_case}",
)

# Ensure player has a living blood heir so succession does not escheat-end
conn.execute(
    "MATCH (p:Character {id: $p}), (h:Character {id: $h}) "
    "CREATE (p)-[:IS_PARENT_OF]->(h), (h)-[:IS_CHILD_OF]->(p)",
    {"p": pid, "h": HEIR_C})

m_closed = ca.murder(conn, S_A, pid, ROOM, {S_A: ROOM, pid: ROOM},
                     NOW + 500, [])
is_dead_closed = bool(rows("MATCH (c:Character {id: $p}) RETURN coalesce(c.is_dead, false)",
                           {"p": pid})[0][0])
check("FP5a murder(open_fight=False) refuses NPC killing player ('beyond a soul\\'s blade')",
      not m_closed.get("ok")
      and "beyond a soul's blade" in (m_closed.get("reason") or "")
      and not is_dead_closed,
      str(m_closed))

m_open = ca.murder(conn, S_A, pid, ROOM, {S_A: ROOM, pid: ROOM},
                   NOW + 505, [], open_fight=True)
is_dead_open = bool(rows("MATCH (c:Character {id: $p}) RETURN coalesce(c.is_dead, false)",
                         {"p": pid})[0][0])
check("FP5b murder(open_fight=True) allows NPC killing player and runs death/succession cleanly",
      bool(m_open.get("ok")) and m_open.get("dead") == pid and is_dead_open,
      str(m_open))

print(f"\n=== {len(PASSED)} passed, {len(FAILED)} failed ===")
sys.exit(0 if not FAILED else 1)
