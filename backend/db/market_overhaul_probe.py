"""Market overhaul & outdoor polish regression probe (world-agnostic, NO_LLM)."""
import datetime, os, sys

_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" — {detail}" if detail and not cond else ""))


if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main, move_engine, player_api, world_api, world_clock  # noqa: E402
from db import drama_engine as de, econ, market_crimes as mc, market_stalls as ms  # noqa: E402
from db import merchant_stay as mst, merchant_travel as mt, needs, pose_store  # noqa: E402
from db import probe_harness as ph, purse as coin, schedule_model as sm  # noqa: E402
from db import street_crowd as sc, trade_catalog as tc, trade_engine as te  # noqa: E402
from db.generate_on_demand import ensure_layout_geometry, load_cached_layout, materialize_single_lot  # noqa: E402

conn, L = main.conn, main.character_locations
rows = lambda q, p=None: ph.rows(conn, q, p)
one = lambda q, p=None: (ph.rows(conn, q, p) or [None])[0]
PID = one("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")[0]


def set_clock(minute, g_date):
    conn.execute("MATCH (g:GameState) SET g.current_time = $t, g.current_date = $d",
                 {"t": int(minute) % 1440, "d": g_date})


# 1. Seasonal market hours, Alchemist catalog, and smooth phased_hour / order_key filtering
w_op, w_cl = world_clock.market_hours("1066-01-01", is_fair=False)
s_op, s_cl = world_clock.market_hours("1066-06-21", is_fair=False)
wf_op, wf_cl = world_clock.market_hours("1066-01-01", is_fair=True)
check("O1 seasonal market_hours winter < summer & fair extends close",
      460 <= w_op <= 510 and 970 <= w_cl <= 1030 and s_op == 420 and s_cl == 1050 and wf_cl > w_cl,
      f"win=({w_op},{w_cl}) sum=({s_op},{s_cl}) fair={wf_cl}")
check("O2 Alchemist registered in trade_catalog",
      bool(tc.SHOP_STOCK.get("Alchemist")) and bool(tc.BUYS.get("Alchemist")) and "Alchemist" in tc.TRADE_WEALTH_CLASS)
ph_seq = [world_clock.phased_hour("cid_probe_1", 1066 * 1440 + m, "shift")[0] for m in range(16 * 60 + 40, 17 * 60 + 5)]
check("O3 phased_hour is monotonic and converges by :00",
      all(a <= b for a, b in zip(ph_seq, ph_seq[1:])) and ph_seq[-1] == 17, str(ph_seq[-6:]))
churn = sum(1 for i in range(100)
            if sc.order_key(f"s_{i}", "1066-01-01", 16, minute=16 * 60 + 59)
            != sc.order_key(f"s_{i}", "1066-01-01", 17, minute=17 * 60))
check("O4 order_key rolling 90m epoch avoids :00 lockstep churn (<15/100)", churn < 15, f"churn={churn}")

# Find a Settlement with a Market lot (and one with a Fish Market)
TOWN = MKT_IDX = MSID = FISH_TOWN = None
for tid, _ in rows("MATCH (s:LocationNode {type: 'Settlement'}) RETURN s.id, s.name ORDER BY s.id"):
    ensure_layout_geometry(conn, tid)
    blds = (load_cached_layout(tid) or {}).get("buildings") or []
    m_i = next((i for i, b in enumerate(blds) if "market" in str((b or {}).get("name") or "").lower()
                and "fish" not in str((b or {}).get("name") or "").lower()), None)
    f_i = next((i for i, b in enumerate(blds) if "fish" in str((b or {}).get("name") or "").lower()
                and "market" in str((b or {}).get("name") or "").lower()), None)
    if f_i is not None and FISH_TOWN is None:
        FISH_TOWN = tid
    if m_i is not None and (TOWN is None or (f_i is not None and TOWN != FISH_TOWN)):
        TOWN, MKT_IDX, MSID = tid, m_i, blds[m_i].get("structure_id") or None
        if f_i is not None:
            break
check("substrate: found Settlement with Market lot", TOWN is not None, str(TOWN))
if not MSID and TOWN is not None and MKT_IDX is not None:
    MSID, _ = materialize_single_lot(conn, TOWN, MKT_IDX)
    MSID = MSID or mt.market_structure_of(conn, TOWN)
check("substrate: Market structure materialized", bool(MSID), str(MSID))

# 2. Doors check: open-air Market absent while Fish Market stays enterable
ws_doors = (world_api.world_settlement(TOWN) or {}).get("doors") or {}
check("O5 open-air Market excluded from /settlement doors", MSID not in ws_doors and f"lot:{MKT_IDX}" not in ws_doors)
if FISH_TOWN:
    fs_pay = world_api.world_settlement(FISH_TOWN)
    fs_blds = (fs_pay.get("layout") or {}).get("buildings") or []
    fi = next(i for i, b in enumerate(fs_blds) if "fish" in str((b or {}).get("name") or "").lower()
              and "market" in str((b or {}).get("name") or "").lower())
    f_key = fs_blds[fi].get("structure_id") or f"lot:{fi}"
    check("O6 Fish Market remains enterable in doors", f_key in (fs_pay.get("doors") or {}), f_key)

# 3. Morning local staffing, Market Warden schedule, and /life vs resolve_market_stalls parity (B1)
JAN1 = datetime.date(1066, 1, 1)
MKT_DAY = next(JAN1 + datetime.timedelta(days=k) for k in range(14) if sm._is_market_day(TOWN, JAN1 + datetime.timedelta(days=k)))
set_clock(9 * 60 + 30, MKT_DAY)
L[PID] = TOWN
_mlot = ms.market_lot_from_layout(load_cached_layout(TOWN)) or {"x": 50.0, "z": 50.0}
pose_store.set_pose(conn, PID, {"kind": "settlement", "ref": TOWN, "x": float(_mlot["x"]), "z": float(_mlot["z"]), "walk_carry_m": 0.0, "walk_carry_mpm": 40.0})
ms.clear_cache()
move_engine.seed_street(TOWN)
life = world_api.world_settlement_life(TOWN)
stalls = life.get("market_stalls") or []
open_stalls = [s for s in stalls if s.get("open")]
check("O7 /life morning market open with stalls & market_cross",
      life.get("market_open") is True and len(open_stalls) >= 1 and isinstance(life.get("market_cross"), dict),
      f"open={len(open_stalls)}/{len(stalls)}")
res_pack = ms.resolve_market_stalls(conn, TOWN, MSID, MKT_DAY, 9 * 60 + 30)
life_map = {s["id"]: s.get("keeper_cid") for s in stalls}
res_map = {s["id"]: s.get("keeper_cid") for s in (res_pack.get("stalls") or [])}
check("B1 /life vs resolve_market_stalls stall_id->keeper_cid exact parity", life_map == res_map and len(life_map) > 0)
ms.clear_cache()
cold_pack = ms.resolve_market_stalls(conn, TOWN, MSID, MKT_DAY, 9 * 60 + 30)
watch_cids = {r[0] for r in rows("MATCH (c:Character) RETURN c.id, c.roles") if set(r[1] or ()) & sm.TOWN_WATCH_ROLES}
cold_keepers = {s.get("keeper_cid") for s in (cold_pack.get("stalls") or []) if s.get("open")}
check("B1 cold resolve_market_stalls never assigns Town Watchmen as stallkeepers", not (cold_keepers & watch_cids))
wardens = [r[0] for r in rows("MATCH (c:Character) WHERE 'Market Warden' IN c.roles AND coalesce(c.is_dead,false)=false RETURN c.id ORDER BY c.id LIMIT 3")]
if wardens:
    w_act = (sm.resolve_schedule(conn, wardens[0]) or {}).get("activity")
    check("O8 Market Warden scheduled at market (not martial drill)", w_act in ("Overseeing the market", "At the market"), str(w_act))

# 4. Unmanned/off-stall rejection (B2), 18% local conservation, & inspect_stall_measures
world_api.world_settlement_life(TOWN)
unmanned = next((s for s in stalls if not s.get("open")), None)
local_st = next((s for s in open_stalls if s.get("kind") in ("local", "peddler") and s.get("keeper_cid")), None)
if unmanned:
    cv_u = te.counter_view(conn, PID, MSID, stall_id=unmanned["id"])
    b_u = te.buy(conn, PID, MSID, "loaf", stall_id=unmanned["id"])
    i_u = mc.inspect_stall_measures(conn, PID, MSID, unmanned["id"], g_date=MKT_DAY, locations=L)
    check("B2 unmanned stall rejected by counter_view, buy, and inspect_stall_measures",
          not cv_u.get("ok") and not b_u.get("ok") and not i_u.get("ok"), f"{cv_u} {b_u} {i_u}")
if local_st:
    off_good = next((k for k, _ in tc.SHOP_STOCK["Market"] if k not in (local_st.get("goods") or ())), None)
    if off_good:
        check("B2 off-stall good rejected on non-warden stall",
              not te.buy(conn, PID, MSID, off_good, stall_id=local_st["id"], keeper_cid=local_st["keeper_cid"]).get("ok"))
    check("B2 wholesale lot rejected on non-warden stall",
          not te.buy(conn, PID, MSID, "grain", stall_id=local_st["id"], keeper_cid=local_st["keeper_cid"]).get("ok"))
    good_k = next((k for k in local_st["goods"] if k in tc.GOODS), None)
    if good_k:
        coin.transfer(conn, None, (coin.CHAR, PID), 200, "probe")
        p0, k0 = coin.balance(conn, (coin.CHAR, PID)), coin.balance(conn, (coin.CHAR, local_st["keeper_cid"]))
        t0 = int((te.shop_of(conn, MSID)["shop"]).get("till", 0))
        rb = te.buy(conn, PID, MSID, good_k, stall_id=local_st["id"], keeper_cid=local_st["keeper_cid"])
        p1, k1 = coin.balance(conn, (coin.CHAR, PID)), coin.balance(conn, (coin.CHAR, local_st["keeper_cid"]))
        t1 = int((te.shop_of(conn, MSID)["shop"]).get("till", 0))
        paid = int(rb.get("paid_d") or 0)
        check("O9 local stall buy conserves pence 1:1 (player -> keeper + till)",
              rb.get("ok") and (p0 - p1) == paid and (k1 - k0) + (t1 - t0) == paid,
              f"paid={paid} dp={p0-p1} dk={k1-k0} dt={t1-t0}")
    i_spoof = mc.inspect_stall_measures(conn, PID, MSID, local_st["id"], keeper_cid="ch_fake_spoof", g_date=MKT_DAY, locations=L)
    i_ok = mc.inspect_stall_measures(conn, PID, MSID, local_st["id"], keeper_cid=local_st["keeper_cid"], g_date=MKT_DAY, locations=L)
    i_dup = mc.inspect_stall_measures(conn, PID, MSID, local_st["id"], keeper_cid=local_st["keeper_cid"], g_date=MKT_DAY, locations=L)
    check("B2 inspect_stall_measures rejects spoofed keeper_cid & enforces daily cap",
          not i_spoof.get("ok") and i_ok.get("ok") and not i_dup.get("ok") and bool(i_dup.get("already_checked")),
          f"spoof={i_spoof.get('ok')} ok={i_ok.get('ok')} dup={i_dup}")

# 5. Visiting merchant banner + 1:1 coin conservation & market_board_view
local_cty = mst.county_of(conn, TOWN)
other_cty = next((r[0] for r in rows("MATCH (c:LocationNode {type:'County'}) RETURN c.id ORDER BY c.id") if r[0] != local_cty), None)
v_cid = next((r[0] for r in rows("MATCH (c:Character) WHERE NOT 'Player' IN c.roles AND coalesce(c.is_dead,false)=false RETURN c.id ORDER BY c.id LIMIT 20")
              if r[0] not in {s.get("keeper_cid") for s in open_stalls}), None)
if other_cty and v_cid:
    st_e = econ.load(conn)
    st_e.setdefault("merchant_stays", {})[v_cid] = {
        "dst_sid": TOWN, "good": "wool", "until_day": MKT_DAY.toordinal() + 3,
        "run": {"char_name": "Probe Trader", "cargo": {"origin_county": other_cty}},
    }
    econ.save(conn, st_e)
    ms.clear_cache()
    v_det = next((d for d in mst.staying_merchants_detail(conn, TOWN, MKT_DAY, econ_st=st_e) if d["cid"] == v_cid), None)
    b = (v_det or {}).get("banner") or {}
    check("O10 visiting merchant carries origin county + RGB3 heraldry banner",
          bool(v_det and v_det.get("origin_county_name") and len(b.get("field") or ()) == 3 and len(b.get("charge") or ()) == 3), str(v_det))
    v_st = ms.stall_for_keeper(ms.resolve_market_stalls(conn, TOWN, MSID, MKT_DAY, 9 * 60 + 30).get("stalls"), v_cid)
    if v_st and v_st.get("open"):
        t_title = te._county_title_of(conn, local_cty)
        p0, m0 = coin.balance(conn, (coin.CHAR, PID)), coin.balance(conn, (coin.CHAR, v_cid))
        d0 = coin.balance(conn, (coin.TITLE, t_title)) if t_title else 0
        rv = te.buy(conn, PID, MSID, v_st["goods"][0], stall_id=v_st["id"], keeper_cid=v_cid)
        p1, m1 = coin.balance(conn, (coin.CHAR, PID)), coin.balance(conn, (coin.CHAR, v_cid))
        d1 = coin.balance(conn, (coin.TITLE, t_title)) if t_title else 0
        paid = int(rv.get("paid_d") or 0)
        check("O11 visiting merchant buy conserves pence 1:1 (player -> merchant + dues)",
              rv.get("ok") and (p0 - p1) == paid and (m1 - m0) + (d1 - d0) == paid,
              f"paid={paid} dp={p0-p1} dm={m1-m0} dd={d1-d0}")
mb = ms.market_board_view(conn, PID, TOWN)
check("O12 market_board_view returns charter summary, notices with detail, and market_hours",
      mb.get("ok") and isinstance((mb.get("charter_status") or {}).get("summary"), str)
      and all("detail" in n for n in (mb.get("notices") or [])) and isinstance(mb.get("market_hours"), dict))

# 6. Outdoor 40 m/min walk pace + walk_carry_mpm stability across mid-walk flushes (B3)
room_row = one("MATCH (r:LocationNode {type:'Room'}) RETURN r.id ORDER BY r.id LIMIT 1")
if room_row:
    pose_store.set_pose(conn, PID, {"kind": "room", "ref": room_row[0], "x": 1.0, "z": 1.0, "walk_carry_m": 2.5, "walk_carry_mpm": 5.0})
    L[PID] = TOWN
    mins = sum(int(player_api.set_player_pose(player_api.PoseBody(ref=TOWN, walked=10.0)).get("minutes") or 0) for _ in range(3))
    fp = pose_store.get_pose(conn, PID) or {}
    check("B3 mid-walk outdoor flushes scale carry ONCE (2.5m*8=20m + 30m = 50m -> 1 min, 10m carry)",
          mins == 1 and abs(float(fp.get("walk_carry_m") or 0) - 10.0) < 0.05 and float(fp.get("walk_carry_mpm") or 0) == 40.0,
          f"mins={mins} pose={fp}")

# 7. Town well drink (I1): mortal energy + rest comfort outdoors, refused indoors
player_api._WELL_LAST.pop(PID, None)
now_m = int(de.now_abs(conn))
needs.activate_player(conn, PID, now_m)
needs.set_level(conn, PID, now_m, energy=50.0)
e_before = float((needs.read(conn, PID, now_m) or {}).get("energy") or 0.0)
L[PID] = TOWN
wd_out = player_api.well_drink_for(conn, PID, L)
e_after = float((needs.read(conn, PID, int(de.now_abs(conn))) or {}).get("energy") or 0.0)
check("I1 well_drink outdoors advances 1m and refreshes mortal energy (or honest vampire note)",
      wd_out.get("ok") and (wd_out.get("vampire") or (wd_out.get("refreshed") and e_after > e_before)),
      f"before={e_before:.1f} after={e_after:.1f} resp={wd_out.get('note')}")
if room_row:
    L[PID] = room_row[0]
    check("I1 well_drink refused indoors", not player_api.well_drink_for(conn, PID, L).get("ok"))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
