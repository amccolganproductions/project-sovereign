"""Targeted regression probe for Tournaments, War Overview, Invite Lapse & Trade Carts
(#24, #10, #4, #11, #12, #27, #7, #30).

Runs on a COPY of the world via run_probes.py:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe tourney_war_carts_fixes_probe
"""
from __future__ import annotations
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402
import gatherings_api  # noqa: E402
from db import (  # noqa: E402
    carts,
    diplomacy as DP,
    econ,
    econ_catalog as ec,
    feasts,
    finance_engine as fe,
    guests as G,
    merchant_travel as mt,
    purse,
    tournaments as T,
    war_engine as WE,
)

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail and not cond else ""))


conn = main.conn
gatherings_api.configure(conn)


def _one(q, p=None):
    res = conn.execute(q, p or {})
    return res.get_next() if res.has_next() else None


def _rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


pid = str(_one("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")[0])
today_ord = int(G._today_ord(conn))
p_house = feasts.house_of(conn, pid)
p_fort = feasts.seat_fort(conn, p_house)
conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 25000", {"c": pid})
for ep in p_house.get("pool") or []:
    if ep[0] == purse.TITLE:
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 25000", {"t": ep[1]})

# Pick local contenders & a distant NPC ruler
locals_p = [c for c in sorted(feasts.fort_souls(conn, p_fort, exclude=(pid,))) if T._elig(conn, c) and not G._char_health_and_age(conn, c)[1]]
distant_npcs = []
for cid, in _rows("MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) WHERE NOT coalesce(c.is_dead, false) RETURN DISTINCT c.id ORDER BY c.id"):
    cid = str(cid)
    if cid != pid and T._elig(conn, cid) and not G._char_health_and_age(conn, cid)[1]:
        rd = int(G.road_days(conn, cid, p_fort) or 0)
        if rd >= 1:
            distant_npcs.append((rd, cid))
distant_npcs.sort(reverse=True)
far_npc = distant_npcs[0][1] if distant_npcs else (locals_p[0] if locals_p else "")

# ---------------------------------------------------------------------------
# 1. #4: /api/tournaments/options min_lead_days aligns with proclaim + day_ord=0
# ---------------------------------------------------------------------------
opts_no_g = gatherings_api.tournaments_options("")
opts_far = gatherings_api.tournaments_options(far_npc)
expected_lead = T._min_lead(conn, p_fort, pid, [far_npc])
check("#4 options(guest_ids) min_lead_days matches proclaim _min_lead & earliest_day_ord",
      opts_no_g.get("min_lead_days") == 1
      and opts_far.get("min_lead_days") == expected_lead
      and opts_far.get("earliest_day_ord") == today_ord + expected_lead,
      f"opts_far={opts_far}, expected={expected_lead}")

# day_ord=0 via proclaim resolves to earliest valid day instead of failing lead_time
r_zero = T.proclaim(conn, pid, "local", day_ord=0, guest_ids=[far_npc] if far_npc else ())
check("#4 proclaim(day_ord=0) schedules at today + min_lead_days cleanly",
      r_zero.get("ok") is True and r_zero.get("day_ord") == today_ord + expected_lead,
      f"res={r_zero}")
if r_zero.get("tourney_id"):
    T.cancel_tourney(conn, r_zero["tourney_id"], why="probe_cleanup", day_ord=today_ord)

# ---------------------------------------------------------------------------
# 2. #24: Refused guests (low_regard) excluded from Grand Tournament backfill
# ---------------------------------------------------------------------------
refused_cid = locals_p[0] if locals_p else ""
if refused_cid:
    # Set opinion of refused_cid toward player to -60 so guests.invite refuses with low_regard
    conn.execute("MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) DELETE r", {"a": refused_cid, "b": pid})
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:OPINION_OF {score: -60}]->(b)", {"a": refused_cid, "b": pid})
    r_grand = T.proclaim(conn, pid, "grand", day_ord=today_ord + 2, guest_ids=[refused_cid])
    inv_row = next((x for x in (r_grand.get("invited") or []) if x.get("cid") == refused_cid), {})
    tid_g = r_grand.get("tourney_id") or ""
    T.arm_today(conn, today_ord + 2)
    st_g = T._load(conn)["tourneys"].get(tid_g) or {}
    check("#24 refused guest (low_regard) excluded from Grand Tournament entrants & spectators",
          r_grand.get("ok") is True
          and inv_row.get("status") == "refused"
          and refused_cid not in (st_g.get("entrants") or [])
          and refused_cid not in (st_g.get("spectators") or []),
          f"inv={inv_row}, entrants={st_g.get('entrants')}, spectators={st_g.get('spectators')}")
    if tid_g:
        T.cancel_tourney(conn, tid_g, why="probe_cleanup", day_ord=today_ord + 2)
    # Restore neutral opinion
    conn.execute("MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) SET r.score = 10", {"a": refused_cid, "b": pid})

# ---------------------------------------------------------------------------
# 3. #11: Wager distinguishes player short coin vs opponent short coin
# ---------------------------------------------------------------------------
tday_w = today_ord + 3
r_w = T.proclaim(conn, pid, "local", day_ord=tday_w)
tid_w = r_w.get("tourney_id") or ""
T.arm_today(conn, tday_w)
opp_cid = locals_p[1] if len(locals_p) > 1 else locals_p[0]
pick_cid = locals_p[0]
conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 500", {"c": pid})
conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 20", {"c": opp_cid})

w_opp_short = T.place_wager(conn, pid, opp_cid, pick_cid, 100, tid_w)
w_p_short = T.place_wager(conn, pid, opp_cid, pick_cid, 1000, tid_w)
check("#11 opponent short coin returns opponent_short_coin + short_party=opponent + narration",
      not w_opp_short.get("ok")
      and w_opp_short.get("reason") == "opponent_short_coin"
      and w_opp_short.get("short_party") == "opponent"
      and bool(w_opp_short.get("narration")),
      f"w_opp_short={w_opp_short}")
check("#11 player short coin returns short_coin + short_party=bettor + narration",
      not w_p_short.get("ok")
      and w_p_short.get("reason") == "short_coin"
      and w_p_short.get("short_party") == "bettor"
      and "your purse" in (w_p_short.get("narration") or "").lower(),
      f"w_p_short={w_p_short}")
conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 25000", {"c": pid})

# ---------------------------------------------------------------------------
# 4. #10 & #12: Eliminated player begin_melee narrates melee + leave_lists matches clock
# ---------------------------------------------------------------------------
st_w = T._load(conn)
rec_w = st_w["tourneys"][tid_w]
T._collect_entrants(conn, rec_w, include_pid=pid)
# Simulate player eliminated in joust Round 1: two NPCs are joust_winner & joust_runner_up
npc_a = next((c for c in rec_w["entrants"] if c != pid), opp_cid)
npc_b = next((c for c in rec_w["entrants"] if c not in (pid, npc_a)), pick_cid)
rec_w["joust_winner"] = npc_a
rec_w["joust_runner_up"] = npc_b
rec_w["phase"] = "melee"
T._save(conn, st_w)

res_m = T.act(conn, pid, "begin_melee")
narr_m = " ".join((res_m.get("scene") or {}).get("narration") or [])
check("#10 auto-resolved melee (eliminated player) narrates melee outcome before crowning",
      res_m.get("ok") is True
      and (res_m.get("scene") or {}).get("phase") == "crowning"
      and "melee" in narr_m.lower(),
      f"scene={res_m.get('scene')}")

T.act(conn, pid, "to_aftermath")
# Set clock to 08:00 AM (480) and verify leave_lists does NOT claim "evening"
conn.execute("MATCH (g:GameState) SET g.current_time = 480")
res_leave = T.act(conn, pid, "leave_lists")
leave_narr = " ".join((res_leave.get("scene") or {}).get("narration") or [])
check("#12 leave_lists at 08:00 AM says morning light, not evening",
      res_leave.get("ok") is True
      and "morning" in leave_narr.lower()
      and "evening" not in leave_narr.lower(),
      f"leave_narr={leave_narr}")

# ---------------------------------------------------------------------------
# 5. #27: Expired tourney_invite lapses out of /api/statecraft/pending
# ---------------------------------------------------------------------------
if far_npc:
    # Seed a tourney_invite whose day_ord is in the past
    past_day = today_ord - 2
    sent = DP.send(
        conn, "tourney_invite", far_npc, pid,
        {"tourney_id": "trn_expired_probe", "event_id": "ev_expired_probe",
         "title": "Past Tourney", "host_cid": far_npc, "host_name": "Lord Past",
         "fort_id": p_fort, "fort_name": "Old Hold", "day_ord": past_day,
         "tier": "local", "prize_d": 240},
        today_ord, immediate=True,
    )
    iid_exp = str((sent or {}).get("id") or "")
    pend_after_send = [p for p in DP.pending_for(conn, pid) if p.get("inst_id") == iid_exp]
    DP.daily_step(conn, today_ord + 1)
    st_dp = DP.load_state(conn)
    inst_exp = (st_dp.get("instruments") or {}).get(iid_exp) or {}
    check("#27 expired tourney_invite hidden from pending_for and voided by daily_step",
          bool(iid_exp)
          and len(pend_after_send) == 0
          and inst_exp.get("state") == "void"
          and inst_exp.get("void_why") == "tourney_expired"
          and iid_exp not in (st_dp.get("pending") or []),
          f"iid={iid_exp}, pend={pend_after_send}, inst={inst_exp}")

# ---------------------------------------------------------------------------
# 6. #7: war overview council.line when liege is at war & summons unanswered
# ---------------------------------------------------------------------------
# Find a real vassal/liege pair or check player's own realm_top
pid_w, top_w, kind_w = WE._player_war_title(conn)
ctx_w = WE.WarContext(conn, today_ord + 1)
rtop = ctx_w.realm_top(top_w) if top_w else ""
if top_w and rtop and rtop != top_w:
    # Seed a synthetic active war for the player's liege (rtop) with unanswered summons
    other_top = next((t for t in WE._evaluators(conn) if t not in (top_w, rtop)), "")
    if other_top:
        w_id = "war_probe_liege_7"
        det = json.dumps({"summons": {pid_w: {"side": "attacker", "sent_day": today_ord + 1,
                                              "due_day": today_ord + 15, "answer": "",
                                              "known": True}}})
        conn.execute(
            "CREATE (w:WarNode {id: $id, cb: 'border_raid', attacker_title: $atk, "
            "defender_title: $def, goal_title: $def, claimant_cid: '', "
            "started_day: $d, ended_day: 0, status: 'herald', outcome: '', "
            "score: 0, tier: 'border', holy: false, detail: $det, private: false})",
            {"id": w_id, "atk": rtop, "def": other_top, "d": today_ord + 1, "det": det},
        )
        lc = WE.lawful_causes(conn)
        check("#7 council.line distinguishes liege war / unanswered summons from player banner in field",
              lc.get("eligible") is False
              and "your banner is already in the field" not in (lc.get("line") or "").lower()
              and "liege" in (lc.get("line") or "").lower(),
              f"lawful_causes={lc}")
        conn.execute("MATCH (w:WarNode {id: $id}) DELETE w", {"id": w_id})
else:
    # Independent player: verify _tops_at_war branch still behaves properly
    check("#7 player has no distinct liege (independent); lawful_causes callable cleanly",
          isinstance(WE.lawful_causes(conn), dict))

# ---------------------------------------------------------------------------
# 7. #30: Trade Carts Duty 5 arbitrage works with partial-lot buying power & wider reach
# ---------------------------------------------------------------------------
w = mt.hop_table(conn)
held_tids = [r[0] for r in carts._held_titles_of(conn, pid)]
tid_c = held_tids[0]
held_cids = carts._held_counties_of(conn, pid, tid_c)
reach_c = carts._reachable_counties(w, held_cids)
check("#30 _reachable_counties tops up sparse road graphs beyond 3 hops",
      len(reach_c) >= min(4, len(w.get("market") or {})),
      f"reach_count={len(reach_c)}")

est = econ.load(conn)
econ.ensure_seeded(conn, est, today_ord=today_ord + 1, d=datetime.date.fromordinal(today_ord + 1))
est["carts"] = {}
est["edicts"] = {}
# Give destination county modest folk_spare (only enough for ~5 units, < LOT_UNITS=10)
o_c = held_cids[0]
d_c = next((c for c in reach_c if c != o_c), "")
if o_c and d_c:
    # Ensure all counties are Enough (so Duty 1 doesn't fire) and clear extra_want (so Duty 2 doesn't fire)
    for c_k in reach_c:
        cr = econ.county(est, c_k)
        cr["band"] = ec.BAND_ENOUGH
        cr["extra_want"] = {}
        cr["stock"]["wine_cask"] = 0.0
    econ.county(est, o_c)["stock"]["wine_cask"] = 8.0   # < LOT_UNITS(10), >= ARB_MIN_UNITS(2)
    econ.county(est, o_c)["price"]["wine_cask"] = 0.6
    econ.county(est, d_c)["stock"]["wine_cask"] = 0.0
    econ.county(est, d_c)["price"]["wine_cask"] = 2.0
    # Modest spare: buying_power ~ 200d (enough for ~3-5 units of wine_cask, NOT 10 units!)
    res_d = econ.folk_reserve(est, d_c)
    econ.county(est, d_c)["folk_d"] = res_d + 800
    econ.save(conn, est)
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 3000", {"t": tid_c})
    b1 = carts.buy(conn, pid, tid_c)
    b2 = carts.buy(conn, pid, tid_c)
    est = econ.load(conn)
    fin_st = fe._load_state(conn)
    mt._save_journeys(conn, [j for j in mt._journeys(conn) if j.get("kind") not in mt.MERCHANT_KINDS])
    carts.weekly(conn, fe, fin_st, datetime.date.fromordinal(today_ord + 1), today_ord + 1, econ=est)
    dispatched = [cid for cid, c in (est.get("carts") or {}).items() if c.get("trip")]
    check("#30 Duty 5 dispatches cart on profitable partial-lot arbitrage when buying_power < 1 full lot",
          bool(b1.get("ok") and b2.get("ok")) and len(dispatched) >= 1,
          f"dispatched={dispatched}, carts={est.get('carts')}")

print(f"\nTOTAL: {len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    print("FAILED:", FAILED)
    sys.exit(1)
