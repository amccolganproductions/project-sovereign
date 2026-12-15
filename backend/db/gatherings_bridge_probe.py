"""Wave 3 Slice 3C probe — HTTP router, tick/calendar, room view, and 5 dual-control LLM acts.

Runs on a COPY of the world (never the live file):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe gatherings_bridge_probe
"""
import datetime, json, os, sys, types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from fastapi.testclient import TestClient  # noqa: E402
import main  # noqa: E402
import gatherings_api as gapi  # noqa: E402
import dialogue_actions as dax  # noqa: E402
import dialogue_dynamic_ext as ddx  # noqa: E402
import tick_engine  # noqa: E402
from db import calendar_view, deed_menu, drama_engine as de, fresh_fixtures, noble_travel  # noqa: E402

PASSED, FAILED = [], []
def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" ({detail})" if detail and not cond else ""))

def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next(): out.append(res.get_next())
    return out

conn = main.conn
fresh_fixtures.materialize_player_fort(conn)
pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")[0][0]
pfort = noble_travel._fort_of(pid) or ""
forts = [r[0] for r in rows("MATCH (l:LocationNode) WHERE l.type = 'Fortification' RETURN l.id ORDER BY l.id")]
other_fort = next((f for f in forts if f != pfort), "")
prooms = [r[0] for r in rows("MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' RETURN r.id ORDER BY r.id", {"f": pfort})]
proom = prooms[0] if prooms else main.character_locations.get(pid, "")
other_room = prooms[1] if len(prooms) > 1 else ""
oroom_r = rows("MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' RETURN r.id ORDER BY r.id LIMIT 1", {"f": other_fort}) if other_fort else []
foreign_room = oroom_r[0][0] if oroom_r else ""
npcs = rows("MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false AND coalesce(c.is_placeholder, false) = false AND NOT 'Player' IN c.roles RETURN c.id, c.name ORDER BY c.id LIMIT 3")
npc_a, npc_a_nm = npcs[0][0], npcs[0][1]
npc_b, npc_b_nm = npcs[1][0], npcs[1][1]
today_ord = de.now_abs(conn) // 1440
main.character_locations[pid] = proom
main.character_locations[npc_a] = proom
main.character_locations[npc_b] = proom
client = TestClient(main.app)

# 1. All 13 routes mounted & fail-soft when hunts/tournaments absent
def _all_paths(routes):
    out = set()
    for r in routes:
        if getattr(r, "path", ""): out.add(r.path)
        if getattr(r, "original_router", None) is not None: out |= _all_paths(getattr(r.original_router, "routes", ()))
    return out
paths = _all_paths(main.app.routes)
expected = {"/api/hunts/state", "/api/hunts/options", "/api/hunts/start", "/api/hunts/act", "/api/hunts/slip_away",
            "/api/tournaments/state", "/api/tournaments/options", "/api/tournaments/proclaim", "/api/tournaments/enter",
            "/api/tournaments/invite_answer", "/api/tournaments/act", "/api/tournaments/favour", "/api/tournaments/wager"}
check("R1 all 13 gathering routes mounted on app", expected <= paths, str(sorted(expected - paths)))

class _PatchMods:
    def __init__(self, hm, tm): self.hm, self.tm, self.saved, self.db_saved = hm, tm, {}, {}
    def __enter__(self):
        import db as _db_pkg
        for attr, k, v in (("hunts", "db.hunts", self.hm), ("tournaments", "db.tournaments", self.tm)):
            self.saved[k] = sys.modules.get(k, Ellipsis)
            self.db_saved[attr] = getattr(_db_pkg, attr, Ellipsis)
            if v is None:
                sys.modules.pop(k, None)
                if hasattr(_db_pkg, attr): delattr(_db_pkg, attr)
            else:
                sys.modules[k] = v
                setattr(_db_pkg, attr, v)
        return self
    def __exit__(self, *a):
        import db as _db_pkg
        for k, v in self.saved.items():
            if v is Ellipsis: sys.modules.pop(k, None)
            else: sys.modules[k] = v
        for attr, v in self.db_saved.items():
            if v is Ellipsis:
                if hasattr(_db_pkg, attr): delattr(_db_pkg, attr)
            else: setattr(_db_pkg, attr, v)

with _PatchMods(None, None):
    hs0 = client.get("/api/hunts/state").json()
    ts0 = client.get("/api/tournaments/state").json()
    check("R2 fail-soft state when engines absent", hs0.get("live") is False and ts0.get("live") is False)
    check("R3 fail-soft room_gathering_view when absent", gapi.room_gathering_view(conn, pid, proom) is None)

# 2. Stub modules exercising every HTTP route, guard, location parity, room view & tick hook
calls = []
def _make_stubs(t_fort, t_room):
    hm = types.ModuleType("db.hunts")
    tm = types.ModuleType("db.tournaments")
    hm.active_ctx = {"kind": "hunt", "gathering_id": "hnt_1", "title": "Boar Chase", "phase": "track",
                     "host_cid": npc_a, "building_id": proom, "partners": [pid, npc_a], "plot_clue": {"detail": "a cut girth strap", "target_cid": pid, "target_name": "Lord"}}
    tm.active_ctx = {"kind": "tournament", "gathering_id": "trn_1", "title": "Autumn Lists", "phase": "joust_rounds",
                     "host_cid": npc_a, "building_id": t_room, "fort_id": t_fort, "partners": [pid, npc_a, npc_b],
                     "plot_clue": {"detail": "a sharpened lance head", "target_cid": pid, "target_name": "Lord"}}
    hm.options = lambda c, p, site_id="", fort_id="": (calls.append(("h.opt", p, site_id, fort_id)) or {"ok": True, "modes": ["local", "grand"], "poaching_warn": False, "companions": [{"cid": npc_a, "name": npc_a_nm}], "grand_cost_d": 240, "min_lead_days": 5})
    hm.start_hunt = lambda c, p, mode="local", **kw: (calls.append(("h.start", p, mode, kw.get("site_id"))) or {"ok": True, "hunt_id": "hnt_1", "building_id": proom, "scene": {"phase": "muster", "title": "Hunt", "narration": ["Horns sound."], "chips": []}})
    hm.state_for_player = lambda c, p: {"active": True, "kind": "hunt", "hunt_id": "hnt_1", "building_id": proom, "banner_line": "Boar Chase", "chip_label": "Rejoin hunt", "phase": "track", "scene": {"phase": "track", "title": "Boar Chase", "narration": [], "chips": []}}
    hm.act = lambda c, p, action, words="", locations=None: (calls.append(("h.act", p, action, words)) or {"ok": True, "scene": {"phase": "quarry", "title": "Boar Chase", "narration": ["Tracks ahead."], "chips": []}})
    hm.slip_away = lambda c, p, partner, locations=None: (calls.append(("h.slip", p, partner)) or {"ok": True, "narration": "*They slip into the fern.*", "spotted": False})
    hm.warn_accident = lambda c, sp, tg, gid="": (calls.append(("h.warn", sp, tg, gid)) or {"ok": True, "thwarted": True, "narration": "*A hunter warns of an ambush in the brake.*"})
    hm.arm_today = lambda c, d, events=None: calls.append(("h.arm", d)) or []
    hm.auto_settle_due = lambda c, d, events=None: calls.append(("h.settle", d)) or []
    hm.active_context_for = lambda c, cid, rid: hm.active_ctx
    tm.options = lambda c, p: {"ok": True, "tiers": [{"tier": "local", "coin_d": 120, "prize_d": 60, "food_pd": 10, "ok": True, "reason": ""}], "min_lead_days": 5, "chest_d": 1000}
    tm.proclaim = lambda c, h, tier, **kw: (calls.append(("t.proc", h, tier, kw.get("day_ord"))) or {"ok": True, "tourney_id": "trn_1", "event_id": "ev_trn_1", "day_ord": kw.get("day_ord"), "prize_d": 100, "invited": [npc_a], "lines": ["The herald cries the lists."]})
    tm.state_for_player = lambda c, p: {"active": True, "kind": "tournament", "tourney_id": "trn_1", "building_id": t_room, "fort_id": t_fort, "banner_line": "Autumn Lists", "chip_label": "Enter lists", "phase": "joust_rounds", "folio": {"tourney_id": "trn_1", "title": "Autumn Lists", "host_cid": npc_a, "host_name": npc_a_nm, "tier": "grand", "phase": "joust_rounds", "prize_d": 200, "entrants": [pid, npc_a], "bracket": [], "archery": {}, "melee": {}, "favours": {}, "wagers": [], "can_enter": True, "entered": False, "building_id": t_room, "fort_id": t_fort}}
    tm.enter_lists = lambda c, p, tid: (calls.append(("t.enter", p, tid)) or {"ok": True, "folio": tm.state_for_player(c, p)["folio"], "scene": {"phase": "opening_pavilion", "title": "Lists", "narration": [], "chips": []}})
    tm.answer_invite = lambda c, p, tid, acc: (calls.append(("t.ans", p, tid, acc)) or {"ok": True, "status": "accepted" if acc else "declined"})
    tm.act = lambda c, p, action, words="", locations=None: (calls.append(("t.act", p, action)) or {"ok": True, "scene": {"phase": "melee", "title": "Melee", "narration": [], "chips": []}, "fight": {"id": "f_melee_1", "active": True}})
    tm.bestow_favour = lambda c, g, ct, tid="": (calls.append(("t.fav", g, ct, tid)) or {"ok": True, "folio": {}, "narration": "*A silk favour is tied to the lance.*"})
    tm.place_wager = lambda c, b, opp, pk, st, tid="": (calls.append(("t.wag", b, opp, pk, st, tid)) or {"ok": True, "folio": {}, "narration": f"*Wager of {st}d laid.*"})
    tm.challenge_tilt = lambda c, ch, tg, tid="", outrance=False: (calls.append(("t.tilt", ch, tg, tid, outrance)) or {"ok": True, "narration": "*A tilt is demanded.*"})
    tm.warn_accident = lambda c, sp, tg, gid="": (calls.append(("t.warn", sp, tg, gid)) or {"ok": True, "narration": "*A quiet warning of foul play passes.*"})
    tm.arm_today = lambda c, d, events=None: calls.append(("t.arm", d)) or []
    tm.auto_settle_due = lambda c, d, events=None: calls.append(("t.settle", d)) or []
    tm.active_context_for = lambda c, cid, rid: tm.active_ctx
    return hm, tm

hm, tm = _make_stubs(pfort, proom)
with _PatchMods(hm, tm):
    hs = client.get("/api/hunts/state").json()
    check("H1 GET /api/hunts/state WarFieldState", hs.get("live") is True and hs.get("active") is True and hs.get("hunt_id") == "hnt_1")
    check("H2 GET /api/hunts/options", client.get("/api/hunts/options?site_id=s1&fort_id=f1").json().get("ok") is True and ("h.opt", pid, "s1", "f1") in calls)
    check("H3 POST /api/hunts/start local & invalid mode", client.post("/api/hunts/start", json={"mode": "local", "site_id": "s1"}).json().get("ok") is True and client.post("/api/hunts/start", json={"mode": "bogus"}).json().get("ok") is False)
    check("H4 POST /api/hunts/act", client.post("/api/hunts/act", json={"action": "track", "words": "steady"}).json().get("ok") is True)
    check("H5 POST /api/hunts/slip_away colocated", client.post("/api/hunts/slip_away", json={"partner_cid": npc_a}).json().get("ok") is True)
    if other_room:
        main.character_locations[npc_a] = other_room
        check("H6 POST /api/hunts/slip_away blocks non-colocated", client.post("/api/hunts/slip_away", json={"partner_cid": npc_a}).json().get("ok") is False)
        main.character_locations[npc_a] = proom
    ts = client.get("/api/tournaments/state").json()
    check("T1 GET /api/tournaments/state + folio", ts.get("live") is True and isinstance(ts.get("folio"), dict) and ts["folio"]["tourney_id"] == "trn_1")
    check("T2 GET /api/tournaments/options", client.get("/api/tournaments/options").json().get("ok") is True)
    tp = client.post("/api/tournaments/proclaim", json={"tier": "grand", "day_ord": today_ord + 10, "guest_ids": [npc_a]}).json()
    check("T3 POST /api/tournaments/proclaim", tp.get("ok") is True and tp.get("tourney_id") == "trn_1" and bool(tp.get("lines")))
    # Guest parity: host_cid is npc_a (not pid), player visiting same fort enters cleanly
    check("T4 POST /api/tournaments/enter guest parity", client.post("/api/tournaments/enter", json={"tourney_id": "trn_1"}).json().get("ok") is True)
    check("T5 POST /api/tournaments/invite_answer", client.post("/api/tournaments/invite_answer", json={"tourney_id": "trn_1", "accept": True}).json().get("status") == "accepted")
    ta = client.post("/api/tournaments/act", json={"action": "enter_melee"}).json()
    check("T6 POST /api/tournaments/act preserves fight handoff", ta.get("ok") is True and (ta.get("fight") or {}).get("id") == "f_melee_1")
    check("T7 POST /api/tournaments/favour", client.post("/api/tournaments/favour", json={"contender_cid": npc_a, "tourney_id": "trn_1"}).json().get("ok") is True)
    check("T8 POST /api/tournaments/wager valid & invalid", client.post("/api/tournaments/wager", json={"opponent_cid": npc_a, "pick_cid": npc_b, "stake_d": 20}).json().get("ok") is True and client.post("/api/tournaments/wager", json={"opponent_cid": npc_a, "pick_cid": npc_b, "stake_d": 0}).json().get("ok") is False)
    if foreign_room and other_fort:
        main.character_locations[pid] = foreign_room
        check("T9 location parity blocks remote enter/favour/wager", client.post("/api/tournaments/enter", json={"tourney_id": "trn_1"}).json().get("ok") is False and client.post("/api/tournaments/favour", json={"contender_cid": npc_a}).json().get("ok") is False and client.post("/api/tournaments/wager", json={"opponent_cid": npc_a, "pick_cid": npc_b, "stake_d": 10}).json().get("ok") is False)
        check("T10 remote invite_answer still allowed from own castle", client.post("/api/tournaments/invite_answer", json={"tourney_id": "trn_1", "accept": True}).json().get("ok") is True)
        main.character_locations[pid] = proom

    # 3. Captive & Dead guards across ALL mutating endpoints
    before_cap = len(calls)
    conn.execute("MATCH (c:Character {id: $p}) SET c.gaoled_until_day = $u", {"p": pid, "u": today_ord + 5})
    try:
        cap_res = [client.post(ep, json=pl).json() for ep, pl in (
            ("/api/hunts/start", {"mode": "local"}), ("/api/hunts/act", {"action": "track"}), ("/api/hunts/slip_away", {"partner_cid": npc_a}),
            ("/api/tournaments/proclaim", {"tier": "local", "day_ord": today_ord + 7}), ("/api/tournaments/enter", {"tourney_id": "trn_1"}),
            ("/api/tournaments/invite_answer", {"tourney_id": "trn_1", "accept": True}), ("/api/tournaments/act", {"action": "tilt"}),
            ("/api/tournaments/favour", {"contender_cid": npc_a}), ("/api/tournaments/wager", {"opponent_cid": npc_a, "pick_cid": npc_b, "stake_d": 10}))]
        check("G1 captive blocks all 9 mutating endpoints", all(r.get("ok") is False and "captive" in (r.get("reason") or "").lower() for r in cap_res) and len(calls) == before_cap)
        gv_cap = gapi.room_gathering_view(conn, pid, proom)
        check("G2 room_gathering_view sets can_join=False when captive", isinstance(gv_cap, dict) and gv_cap.get("can_join") is False)
    finally:
        conn.execute("MATCH (c:Character {id: $p}) SET c.gaoled_until_day = 0", {"p": pid})
    conn.execute("MATCH (c:Character {id: $p}) SET c.is_dead = true", {"p": pid})
    try: check("G3 dead player blocked on mutating route", client.post("/api/hunts/start", json={"mode": "local"}).json().get("ok") is False)
    finally: conn.execute("MATCH (c:Character {id: $p}) SET c.is_dead = false", {"p": pid})
    gh = client.get("/api/room").json().get("gathering_here")
    check("RM1 GET /api/room attaches gathering_here", isinstance(gh, dict) and gh.get("kind") == "tournament" and gh.get("id") == "trn_1" and gh.get("can_join") is True and bool(gh.get("prompt_text")))
    calls.clear(); tick_engine.run_day_passes(today_ord, [])
    check("TK1 tick_engine invokes hunts & tournaments arm_today + auto_settle_due",
          ("h.arm", today_ord) in calls and ("h.settle", today_ord) in calls and ("t.arm", today_ord) in calls and ("t.settle", today_ord) in calls)

    # 6. Dual-control LLM acts (deed_menu + DYN_GATHERING_* + dialogue_actions + post-LLM dispatch)
    player_rec, all_npcs = main.fetch_characters(conn)
    by_id = {c["id"]: c for c in all_npcs}
    sp_a = by_id.get(npc_a) or {"id": npc_a, "name": npc_a_nm, "roles": [], "role_desc": "someone"}
    sp_b = by_id.get(npc_b) or {"id": npc_b, "name": npc_b_nm, "roles": [], "role_desc": "someone"}
    all_c = [player_rec, sp_a, sp_b]
    sess = types.SimpleNamespace(members={pid, npc_a, npc_b})
    tm.active_ctx = None; hm.active_ctx = None
    m_none = deed_menu.build_deed_menu(conn, sp_a, all_c, sess, locations=main.character_locations, room_id=proom)
    v_none = {v["properties"]["verb"]["const"] for v in deed_menu.act_variants(m_none)}
    check("DM1 no gathering acts or prompt outside gathering", not (v_none & gapi.GATHERING_VERBS) and "Active gathering:" not in deed_menu.menu_prompt_lines(m_none)["people"])

    m_trn = deed_menu.build_deed_menu(conn, sp_a, all_c, sess, locations=main.character_locations, room_id=proom,
                                      gathering={"kind": "tournament", "gathering_id": "trn_1", "title": "Autumn Lists", "phase": "joust_rounds",
                                                 "partners": [pid, npc_b], "plot_clue": {"detail": "a filed lance head", "target_cid": pid, "target_name": player_rec["name"]}})
    m_trn["purse"] = 500
    v_trn = {v["properties"]["verb"]["const"] for v in deed_menu.act_variants(m_trn)}
    pl_trn = deed_menu.menu_prompt_lines(m_trn)["people"]
    check("DM2 tournament gates 4 acts (not slip_away) & renders DYN_GATHERING_*",
          {"bestow_favour", "challenge_tilt", "propose_wager", "warn_accident"} <= v_trn and "propose_slip_away" not in v_trn
          and "Autumn Lists" in pl_trn and "a filed lance head" in pl_trn)

    al_p, al_b = deed_menu.alias_for(m_trn, pid), deed_menu.alias_for(m_trn, npc_b)
    calls.clear()
    res_trn = (dax.execute_structured(conn, sp_a, {"grammar": "json_schema", "acts": [{"verb": "bestow_favour", "target": al_b}, {"verb": "challenge_tilt", "target": al_p, "outrance": True}]}, m_trn, locations=main.character_locations)
               + dax.execute_structured(conn, sp_a, {"grammar": "json_schema", "acts": [{"verb": "propose_wager", "pick": al_b, "amount": 25}, {"verb": "warn_accident", "target": al_p}]}, m_trn, locations=main.character_locations))
    check("DM3 dialogue_actions executes 4 tournament alias acts",
          len(res_trn) == 4 and all(r.get("ok") and r.get("executed") for r in res_trn)
          and ("t.fav", npc_a, npc_b, "trn_1") in calls and ("t.tilt", npc_a, pid, "trn_1", True) in calls
          and ("t.wag", npc_a, pid, npc_b, 25, "trn_1") in calls and ("t.warn", npc_a, pid, "trn_1") in calls)

    m_hnt = deed_menu.build_deed_menu(conn, sp_a, all_c, sess, locations=main.character_locations, room_id=proom,
                                      gathering={"kind": "hunt", "gathering_id": "hnt_1", "title": "Boar Chase", "phase": "track",
                                                 "partners": [pid], "plot_clue": {"detail": "a cut saddle girth", "target_cid": pid, "target_name": player_rec["name"]}})
    v_hnt = {v["properties"]["verb"]["const"] for v in deed_menu.act_variants(m_hnt)}
    check("DM4 hunt gates slip_away & warn_accident only",
          {"propose_slip_away", "warn_accident"} <= v_hnt and not ({"bestow_favour", "challenge_tilt", "propose_wager"} & v_hnt))
    calls.clear()
    res_hnt = dax.execute_structured(conn, sp_a, {"grammar": "json_schema", "acts": [
        {"verb": "propose_slip_away"}, {"verb": "warn_accident", "target": deed_menu.alias_for(m_hnt, pid)},
    ]}, m_hnt, locations=main.character_locations)
    check("DM5 dialogue_actions executes hunt slip_away + warn_accident",
          len(res_hnt) == 2 and all(r.get("ok") and r.get("executed") for r in res_hnt)
          and ("h.slip", npc_a, pid) in calls and ("h.warn", npc_a, pid, "hnt_1") in calls)

    # Fallback dispatch helper & chip_menu_block for Slice 3D DialoguePanel
    calls.clear()
    fb = gapi.dispatch_gathering_act(conn, npc_a, {"verb": "bestow_favour", "target_id": npc_b, "gathering_id": "trn_1"}, player_id=pid, locations=main.character_locations)
    check("DM6 dispatch_gathering_act fallback works", fb.get("ok") is True and ("t.fav", npc_a, npc_b, "trn_1") in calls)
    tm.active_ctx = {"kind": "tournament", "gathering_id": "trn_1", "title": "Autumn Lists", "phase": "joust_rounds", "partners": [npc_a, npc_b], "plot_clue": {"detail": "rigged lance", "target_cid": npc_a}}
    cmb = gapi.chip_menu_block(conn, pid, [npc_a, npc_b], proom, lambda c: npc_a_nm if c == npc_a else npc_b_nm)
    check("DM7 chip_menu_block matches DialoguePanel gathering_parley shape",
          isinstance(cmb, dict) and cmb.get("kind") == "tournament" and len(cmb.get("favour_targets") or ()) == 2 and len(cmb.get("warn_targets") or ()) == 1 and cmb.get("plot_clue") is True)
    # Post-crowning / bystander exclusion check
    tm.active_ctx = {"kind": "tournament", "gathering_id": "trn_1", "title": "Autumn Lists", "phase": "aftermath", "partners": [npc_a], "plot_clue": ""}
    cmb_after = gapi.chip_menu_block(conn, pid, [npc_a, npc_b], proom, lambda c: npc_a_nm if c == npc_a else npc_b_nm)
    check("DM8 post-crowning tournament offers zero stale favour/tilt/wager chips",
          isinstance(cmb_after, dict) and not cmb_after.get("favour_targets") and not cmb_after.get("tilt_targets") and not cmb_after.get("wager_targets"))
    tm.active_ctx = None
    hm.active_ctx = {"kind": "hunt", "gathering_id": "hnt_1", "title": "Boar Chase", "phase": "muster", "partners": [npc_a], "plot_clue": ""}
    cmb_h = gapi.chip_menu_block(conn, pid, [npc_a, npc_b], proom, lambda c: npc_a_nm if c == npc_a else npc_b_nm)
    check("DM9 hunt chip_menu_block filters slip_targets to hunt party (excludes bystander npc_b)",
          isinstance(cmb_h, dict) and [t["cid"] for t in (cmb_h.get("slip_targets") or ())] == [npc_a])

# 6b. Real (un-stubbed) end-to-end integration against db.hunts & db.tournaments!
from db import feasts as _feasts_r, hunts as _hunts_r, plots as _plots_r, tournaments as _tourneys_r
_tourneys_r.ensure_schema(conn); _hunts_r.configure(conn); _plots_r.ensure_schema(conn)
_h_p = _feasts_r.house_of(conn, pid)
if _h_p["pool"] and _h_p["pool"][0][0] == "title":
    conn.execute("MATCH (t:TitleNode {id: $i}) SET t.gold = 20000", {"i": _h_p["pool"][0][1]})
else:
    conn.execute("MATCH (c:Character {id: $i}) SET c.gold = 20000", {"i": pid})
conn.execute("MATCH (c:Character {id: $i}) SET c.gold = 2000", {"i": pid})
conn.execute("MATCH (c:Character {id: $i}) SET c.gold = 2000", {"i": npc_a})
tr_real = client.post("/api/tournaments/proclaim", json={"tier": "local", "day_ord": today_ord + 4, "guest_ids": [npc_a, npc_b]}).json()
check("INT1 real POST /api/tournaments/proclaim succeeds", tr_real.get("ok") is True and bool(tr_real.get("tourney_id")), str(tr_real))
if tr_real.get("ok"):
    _rtid = tr_real["tourney_id"]
    _tourneys_r.arm_today(conn, today_ord + 4)
    st_r = client.get("/api/tournaments/state").json()
    fol_r = st_r.get("folio") or {}
    check("INT2 real GET /api/tournaments/state returns fort_id & TournamentFolio-compatible list favours",
          st_r.get("live") is True and bool(st_r.get("fort_id")) and isinstance(fol_r.get("favours"), list), str(st_r))
    if foreign_room and other_fort:
        main.character_locations[pid] = foreign_room
        rem_f = client.post("/api/tournaments/favour", json={"contender_cid": npc_a, "tourney_id": _rtid}).json()
        check("INT3 real _tourney_loc_err blocks remote /api/tournaments/favour via real fort_id", rem_f.get("ok") is False, str(rem_f))
        main.character_locations[pid] = proom
    _tourneys_r.cancel_tourney(conn, _rtid, why="bridge_cleanup", day_ord=today_ord + 4)

# Real hunt warn_accident via dialogue_actions (no stub fallback!)
_h_st = _hunts_r.load_state(conn)
_rhid = "hunt_bridge_real_1"
_rpl = _plots_r.create_plot(conn, kind="kill", aim="blade", leader_id=npc_b, target_id=pid, court_id=pfort, state="ripe", started_min=today_ord * 1440, record_deed=False)
_h_st["hunts"][_rhid] = _hunts_r._new_rec(_rhid, "local", "active", "split_or_drive", today_ord, pid, fort_id=pfort, party=[pid, npc_a], invitees=[pid, npc_a],
                                          room_id=proom, building_id=proom, plot={"plot_id": _rpl, "target_id": pid, "leader_id": npc_b, "aim": "blade", "strength": 40, "clue_shown": True, "clue_text": "A braced crossbow glints in the brake.", "resolved": False})
_hunts_r.save_state(conn, _h_st)
m_real_h = deed_menu.build_deed_menu(conn, sp_a, all_c, sess, locations=main.character_locations, room_id=proom)
res_rh = dax.execute_structured(conn, sp_a, {"grammar": "json_schema", "acts": [{"verb": "warn_accident", "target": deed_menu.alias_for(m_real_h, pid)}]}, m_real_h, locations=main.character_locations)
check("INT4 real hunt warn_accident via dialogue_actions exposes real court_plots conspiracy",
      len(res_rh) == 1 and res_rh[0].get("ok") is True and (_plots_r.get_plot(conn, _rpl) or {}).get("state") == "exposed",
      f"res={res_rh} plot={_plots_r.get_plot(conn, _rpl)}")
_h_st2 = _hunts_r.load_state(conn); _h_st2["hunts"].pop(_rhid, None); _hunts_r.save_state(conn, _h_st2)

# 7. calendar_view emits tournament & grand_hunt with date, place, host, RSVP and honors fog-of-war
ev_day = today_ord + 3
ev_date = datetime.date.fromordinal(ev_day)
for eid, typ, subj, det in (
    ("ev_gb_trn", "tournament", npc_a, {"title": "Michaelmas Lists", "host_cid": npc_a, "host_name": npc_a_nm, "invitees": [pid], "answers": {pid: "yes"}, "place": "Castle Lists"}),
    ("ev_gb_hnt", "grand_hunt", pid, {"title": "Royal Stag Hunt", "host_cid": pid, "invitees": [npc_a], "place": "King's Wood"}),
    ("ev_gb_sec", "tournament", npc_b, {"title": "Uninvited Lists", "host_cid": npc_b, "invitees": [npc_a], "place": "Distant Field"}),
):
    conn.execute(
        "CREATE (e:EventNode {id: $id, description: $d, type: $t, fort_id: $f, room_id: $r, room_name: $rn, "
        "subject_id: $s, target_id: '', thread_id: '', template_key: $t, state: 'scheduled', juiciness: 5, "
        "is_public: true, abs_minute: $am, duration_min: 180, created_date: $cd, rumor_t0: 0, detail: $det})",
        {"id": eid, "d": det["title"], "t": typ, "f": pfort, "r": proom, "rn": det["place"], "s": subj,
         "am": ev_day * 1440 + 600, "cd": ev_date, "det": json.dumps(det)},
    )
mv = calendar_view.month_view(conn, pid, from_date=ev_date.isoformat(), days=2)
ents = mv["days"][0]["entries"]
trn_e = next((e for e in ents if e.get("ref") == "ev_gb_trn"), None)
hnt_e = next((e for e in ents if e.get("ref") == "ev_gb_hnt"), None)
sec_e = next((e for e in ents if e.get("ref") == "ev_gb_sec"), None)
dv_rows = calendar_view.day_view(conn, pid, date=ev_date.isoformat())["rows"]
check("CAL1 tournament entry has kind, date, place, host, RSVP",
      isinstance(trn_e, dict) and trn_e.get("kind") == "tournament" and trn_e.get("date") == ev_date.isoformat()
      and trn_e.get("place") == "Castle Lists" and (trn_e.get("host") or {}).get("cid") == npc_a and trn_e.get("rsvp") == "yes")
check("CAL2 grand_hunt entry emitted with host RSVP & in day_view",
      isinstance(hnt_e, dict) and hnt_e.get("kind") == "grand_hunt" and hnt_e.get("mine") is True and hnt_e.get("rsvp") == "host"
      and any(r.get("kind") == "grand_hunt" for r in dv_rows) and any(r.get("kind") == "tournament" for r in dv_rows))
check("CAL3 uninvited foreign tournament hidden by fog of war", sec_e is None)

print(f"\nSUMMARY: {len(PASSED)} passed, {len(FAILED)} failed")
if FAILED: print("FAILED:", FAILED); sys.exit(1)
