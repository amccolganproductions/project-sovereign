"""
Vampire balance probe — the V8 guards on NPC vampires (db/vampire_balance.py).

THE LAWS THIS PINS (plans/vampires.md V8)
-----------------------------------------
  B1  each guard in isolation (pure): G1 kill cooldown, G2 one bite-death per
      fort per window, G3 bitten / weak prey, G4 turn cooldown + berserk +
      cap, G5 a berserk vampire only drains, G6 seen -> sleepers only.
  B2  the reads: the stamp keeps every other physique key; G2 reads the
      fort's death_slain events whose killer is an NPC vampire (the player's
      kills do not count); G6 reads the caught_biting event; G3 reads the
      bite's temp traits and health.
  B3  on the feed lane a guarded kill and a guarded turn become DRAINS; G3
      and G6 steer the picker; no prey after the guards = the lane falls
      back (False).
  B4  the PLAYER is untouched: his /api/crime/bite kill passes whatever the
      guards would have said, and neither main.post_bite nor
      crime_actions.bite knows vampire_balance.
  B5  a SIMULATION: ~30 souls of one fort, 2 NPC vampires (one Callous), 30
      days through the forced lane with crime_actions.bite stubbed to record
      its effects. STRESS SETTINGS (said in the table): the Callous kill line
      is raised to 40 (it would kill on every feed) and every other vampire
      asks to TURN on every bite. Asserts kills <= 1 per 14 days per fort,
      <= 1 per 30 days per vampire, vampires <= the cap.

crime_actions.bite is STUBBED (its own probe pins the resolution).

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe vampire_balance_probe
"""
import inspect
import json
import os
import sys
import zlib

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main            # noqa: E402
import move_engine     # noqa: E402
from db import probe_fixtures  # noqa: E402
from db import drama_engine as de          # noqa: E402
from db import idle_engine as ie           # noqa: E402
from db import crime_actions               # noqa: E402
from db import vampire                     # noqa: E402
from db import vampire_balance as vb       # noqa: E402
from db import temp_traits_engine as tte   # noqa: E402

PASSED, FAILED = [], []
DAY = 1440


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""), flush=True)


conn = main.conn


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


# =============================================================================
# B1 — natural caution, regard, and prey-fitness guards, pure
# =============================================================================
N = 1000 * DAY
kb = vb.kill_block
check("B1 G5 a berserk vampire may not kill",
      kb(berserk=True, heat=None) == vb.G5)
check("B1 G_HEAT active heat (open case or hue) forbids a kill",
      kb(berserk=False, heat="open_case") == vb.G_HEAT
      and kb(berserk=False, heat="hue") == vb.G_HEAT)
check("B1 no heat and not berserk allows a kill",
      kb(berserk=False, heat=None) is None)
tb = vb.turn_block
check("B1 G4 never while berserk",
      tb(berserk=True, regard={"trust": 90, "opinion": 90, "esteem_eff": 40}) == vb.G4_BERSERK)
check("B1 G4 never while Lunatic",
      tb(berserk=False, biter_traits=["Lunatic"],
         regard={"trust": 90, "opinion": 90, "esteem_eff": 40}) == vb.G4_LUNATIC)
check("B1 G4 natural turning requires trust>70, opinion>70, esteem_eff>=25",
      tb(berserk=False, regard={"trust": 70, "opinion": 80, "esteem_eff": 30}) == vb.G4_REGARD
      and tb(berserk=False, regard={"trust": 80, "opinion": 70, "esteem_eff": 30}) == vb.G4_REGARD
      and tb(berserk=False, regard={"trust": 80, "opinion": 80, "esteem_eff": 24}) == vb.G4_REGARD
      and tb(berserk=False, regard={"trust": 71, "opinion": 71, "esteem_eff": 25}) is None)
check("B1 a forbidden kill is a drain",
      vb.allowed_kind("kill", {"heat": "open_case"}, N) == ("drain", vb.G_HEAT))
check("B1 a forbidden turn is a drain",
      vb.allowed_kind("turn", {"berserk": True}, N) == ("drain", vb.G4_BERSERK)
      and vb.allowed_kind("turn", {"regard": {"trust": 10, "opinion": 10, "esteem_eff": 0}}, N)
      == ("drain", vb.G4_REGARD))
check("B1 an allowed kill stays a kill",
      vb.allowed_kind("kill", {}, N) == ("kill", None))
check("B1 a drain is always a drain",
      vb.allowed_kind("drain", {"berserk": True}, N) == ("drain", None))
bite_mark = [{"trait": "Wounded", "source": "bite", "until_min": N + 60}]
check("B1 G3 prey a bite marked is passed over",
      vb.prey_block(90, bite_mark, N) == vb.G3_BITTEN)
check("B1 G3 ...a Drained mark too (as JSON)",
      vb.prey_block(90, json.dumps([{"trait": "Drained", "source": "bite",
                                     "until_min": N + 1}]), N)
      == vb.G3_BITTEN)
check("B1 G3 ...an expired mark is not",
      vb.prey_block(90, [{"trait": "Wounded", "source": "bite",
                          "until_min": N - 1}], N) is None)
check("B1 G3 ...a wound from a fight is not a bite",
      vb.prey_block(90, [{"trait": "Wounded", "source": "violence",
                          "until_min": N + 60}], N) is None)
check("B1 G3 health under 50 is passed over; 50 is prey",
      vb.prey_block(49, [], N) == vb.G3_HEALTH
      and vb.prey_block(50, [], N) is None)
check("B1 G3 an UNSET health (0) is not a weak soul",
      vb.prey_block(0, [], N) is None)
check("B1 heat string triggers lying_low; None does not",
      vb.lying_low("open_case") and vb.lying_low("hue") and not vb.lying_low(None))

# =============================================================================
# The stage
# =============================================================================
pid, pname = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
                  "RETURN c.id, c.name ORDER BY c.id LIMIT 1")[0]
souls = [(r[0], r[1]) for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
    "AND NOT 'Player' IN c.roles "
    "AND c.name IS NOT NULL AND NOT 'Vampire' IN coalesce(c.hidden_traits, []) "
    "AND c.physique IS NOT NULL AND c.physique <> '' "
    "RETURN c.id, c.name ORDER BY coalesce(c.is_placeholder, false), c.id "
    "LIMIT 600")]
# HARNESS (northwatchmoor, 2026-10-27): a newer world keeps only ~22 enriched
# (non-placeholder) souls with a body, fewer than the 42 this probe needs, and
# the forced lane stands off any soul carrying a standing order. The cast is
# the enriched souls first, then bodied placeholders (the roster rows the probe
# feeds the lanes are built by member(), not read from the flag), order-free.
from db import order_engine as _oe_vb  # noqa: E402
_now_vb = de.now_abs(main.conn)
# ...and none of them housed under the lord's own roof: the real fort-cap guard
# (G4_FORT_CAP, two vampires a roof) counts the roster, and the probe turns a
# dozen of its cast into vampires.
from db import noble_travel as _nt_vb  # noqa: E402
from db import roster as _roster_vb  # noqa: E402
_home_fort_vb = _nt_vb._fort_of(pid)
_housed_vb = {m.get("id") or m.get("cid") for m in _roster_vb.fort_roster(
    main.conn, _home_fort_vb, with_casting=True, deep=True)} if _home_fort_vb else set()
souls = [s for s in souls if s[0] not in _housed_vb]
souls = [s for s in souls if not _oe_vb.active_order(main.conn, s[0], _now_vb)][:60]
assert len(souls) >= 42, f"the world needs 42 souls with a body ({len(souls)})"
SIM = souls[:30]
LANE = souls[30:42]

from db import noble_travel  # noqa: E402
fort_id = noble_travel._fort_of(pid)
keep_rows = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type = 'Structure' RETURN s.id, s.name ORDER BY s.id",
    {"f": fort_id})
keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")),
               keep_rows[0][0] if keep_rows else None)
main.travel_to_room(main.TravelRequest(room_id=keep_id))
ROOM = main.character_locations.get(pid)
room_ids = [r[0] for r in rows(
    "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
    "WHERE r.type = 'Room' "      # HARNESS: a bigger keep also holds non-rooms
    "RETURN r.id ORDER BY r.id", {"s": keep_id})]
ROOMS = [r for r in room_ids if r != ROOM][:4]
check("stage: a fort, the lord's room and four more rooms",
      bool(fort_id) and bool(ROOM) and len(ROOMS) == 4, f"{ROOMS}")
tte.ensure_temp_traits_schema(conn)

NOW = de.now_abs(conn)


def member(cid, name, traits=(), age=30):
    return {"cid": cid, "name": name, "role_key": None, "rank": "low",
            "gender": "", "traits": set(traits), "is_placeholder": False,
            "age": age, "roles": []}


def reset_soul(cid, health=80):
    conn.execute("MATCH (c:Character {id: $id}) SET c.health = $h, "
                 "c.temp_traits = '[]'", {"id": cid, "h": health})


def make_npc_vampire(cid):
    vampire.make_vampire(conn, cid, NOW, fresh=False)


def event(eid, tmpl, subject, fort, abs_min, detail=None):
    probe_fixtures.create_cypher(conn,
        "CREATE (e:EventNode {id: $id, type: 'drama_beat', template_key: $t, "
        "subject_id: $s, target_id: '', fort_id: $f, abs_minute: $a, "
        "state: 'occurred', detail: $d})",
        {"id": eid, "t": tmpl, "s": subject, "f": fort or "",
         "a": int(abs_min), "d": json.dumps(detail or {})})


# =============================================================================
# B2 — the graph reads (natural heat, regard, prey fitness)
# =============================================================================
(LV, LV_n), (LV2, LV2_n) = LANE[0], LANE[1]
(P1, P1_n), (P2, P2_n), (P3, P3_n) = LANE[2], LANE[3], LANE[4]
make_npc_vampire(LV)
make_npc_vampire(LV2)
# Clear any pre-existing open murder/bite cases in fort_id so heat starts clean
conn.execute("MATCH (k:CaseNode) WHERE k.fort_id = $f AND k.crime IN ['murder', 'bite'] "
             "SET k.state = 'settled'", {"f": fort_id})
check("B2 no heat in clean fort",
      vb.heat_active(conn, LV, fort_id, NOW) is None
      and vb.guard_kind(conn, LV, fort_id, "kill", NOW) == "kill")
probe_fixtures.create_cypher(
    conn,
    "CREATE (k:CaseNode {id: 'case_probe_vb_heat', event_id: '', crime: 'murder', "
    "state: 'inquiry', court: 'shire', accused_id: '', accuser_id: '', victim_id: '', "
    "fort_id: $f, county_id: '', minted_minute: $m, detail: '{}', deed_id: ''})",
    {"f": fort_id, "m": NOW - DAY})
check("B2 open murder CaseNode activates heat and downgrades kill to drain",
      vb.heat_active(conn, LV, fort_id, NOW) == "open_case"
      and vb.guard_kind(conn, LV, fort_id, "kill", NOW) == "drain"
      and vb.guard_kind(conn, LV2, fort_id, "kill", NOW) == "drain")
check("B2 another fort without heat still allows kill",
      vb.guard_kind(conn, LV2, "fort_probe_elsewhere", "kill", NOW) == "kill")
# Regard & turning gate
check("B2 guard_kind downgrades turn on unbonded stranger",
      vb.guard_kind(conn, LV, fort_id, "turn", NOW, target_cid=P3) == "drain")
for rel_t, sc in (("TRUST_OF", 80), ("OPINION_OF", 82)):
    conn.execute(f"MATCH (a:Character {{id: $a}})-[r:{rel_t}]->(b:Character {{id: $b}}) DELETE r",
                 {"a": LV, "b": P3})
    conn.execute(f"MATCH (a:Character {{id: $a}}), (b:Character {{id: $b}}) "
                 f"CREATE (a)-[:{rel_t} {{score: $s}}]->(b)", {"a": LV, "b": P3, "s": sc})
conn.execute("MATCH (a:Character {id: $a})-[r:ESTEEM_OF]->(b:Character {id: $b}) DELETE r",
             {"a": LV, "b": P3})
conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
             "CREATE (a)-[:ESTEEM_OF {score: 30, reproach: false, admires: true}]->(b)",
             {"a": LV, "b": P3})
reg_p3 = vb.target_regard(conn, LV, P3)
check("B2 target_regard reads TRUST_OF/OPINION_OF/ESTEEM_OF and unlocks turn",
      reg_p3["trust"] == 80 and reg_p3["opinion"] == 82 and reg_p3["esteem_eff"] >= 25
      and vb.guard_kind(conn, LV, fort_id, "turn", NOW, target_cid=P3) == "turn",
      str(reg_p3))
for c in (P1, P2, P3):
    reset_soul(c)
tte.add_temp_trait(conn, P1, "Wounded", 4320, NOW, source="bite",
                   detail="a bite at the throat")
conn.execute("MATCH (c:Character {id: $id}) SET c.health = 30", {"id": P2})
un = vb.unfit_prey(conn, [P1, P2, P3], NOW)
check("B2 G3 read: bitten and weak are passed over, the hale is prey",
      un.get(P1) == vb.G3_BITTEN and un.get(P2) == vb.G3_HEALTH
      and P3 not in un, str(un))

# =============================================================================
# B3 / B4 — the lane and the player (stubs, as vampire_feed_probe)
# =============================================================================
ASLEEP, PARLEY = set(), set()
ie._is_asleep = lambda m, hour, day_key: m["cid"] in ASLEEP
ie._parley_members = lambda: set(PARLEY)
ie._journey_riders = lambda: set()
ROSTER = []
ie._roster_hint = lambda conn_, fort_: ROSTER
THIRST = {}
ie._thirst_of = lambda conn_, cid, now_min: THIRST.get(cid)
ie._door_allows = lambda *a, **k: True
BITES = []
BITE_EFFECT = {"fn": None}


def _fake_bite(conn_, biter, target, kind, room_id, now_min, events_out,
               blocked=None, willing=False, **kw):
    rec = {"biter": biter, "target": target, "kind": kind, "room": room_id,
           "asleep": kw.get("victim_asleep"), "now": now_min}
    BITES.append(rec)
    if BITE_EFFECT["fn"]:
        return BITE_EFFECT["fn"](rec)
    return {"ok": True, "kind": kind, "died": kind == "kill",
            "turned": kind == "turn", "witnesses": [], "reason": None}


crime_actions.bite = _fake_bite


def lane_feed(vm, locs, thirst):
    THIRST[vm["cid"]] = thirst
    ie._notes.pop(vm["cid"], None)
    return ie._feed_forced(conn, fort_id, vm, ROSTER, locs, pid, [], NOW,
                           thirst)


# a Callous vampire under the kill line, with open heat in the fort (case_probe_vb_heat)
mLV = member(LV, LV_n, {"Vampire", "Callous"})
mP3 = member(P3, P3_n)
ROSTER[:] = [mLV, mP3]
ASLEEP.clear(); ASLEEP.add(P3)
BITES.clear()
lane_feed(mLV, {LV: ROOMS[0], P3: ROOMS[0]}, 5)
check("B3 a heat-guarded KILL becomes a drain on the lane (G_HEAT)",
      len(BITES) == 1 and BITES[0]["kind"] == "drain", str(BITES))
# turn: asked on the lane through _execute — unbonded stranger downgraded to drain
(LV3, LV3_n) = LANE[7]
make_npc_vampire(LV3)
BITES.clear()
reset_soul(P3)
ROSTER[:] = [member(LV3, LV3_n, {"Vampire"}), mP3]
THIRST[LV3] = 20
applied = ie._execute(conn, fort_id, {"cid": LV3, "name": LV3_n},
                      {"intent": "feed", "target": {"cid": P3, "name": P3_n},
                       "feed_kind": "turn", "doing": None, "again_min": None},
                      {LV3: ROOMS[1], P3: ROOMS[1]}, pid, [])
check("B3 a regard-guarded TURN becomes a drain (G4_REGARD)",
      len(BITES) == 1 and BITES[0]["kind"] == "drain", f"{applied} {BITES}")
# LV has high regard for P3 -> unguarded turn stands
(LV4, LV4_n) = LANE[8]
make_npc_vampire(LV4)
BITES.clear()
reset_soul(P3)
ROSTER[:] = [member(LV, LV_n, {"Vampire"}), mP3]
THIRST[LV] = 20
applied = ie._execute(conn, fort_id, {"cid": LV, "name": LV_n},
                      {"intent": "feed", "target": {"cid": P3, "name": P3_n},
                       "feed_kind": "turn", "doing": None, "again_min": None},
                      {LV: ROOMS[2], P3: ROOMS[2]}, pid, [])
check("B3 ...a deeply trusted/esteemed target may be turned",
      len(BITES) == 1 and BITES[0]["kind"] == "turn",
      f"{applied} {BITES}")
# G5: a berserk newborn only drains, even Callous and parched
(LV5, LV5_n) = LANE[9]
vampire.make_vampire(conn, LV5, NOW, fresh=True)
mLV5 = member(LV5, LV5_n, {"Vampire", "Callous", "Lunatic"})
ROSTER[:] = [mLV5, mP3]
reset_soul(P3)
BITES.clear()
lane_feed(mLV5, {LV5: ROOMS[3], P3: ROOMS[3]}, 5)
check("B3 G5 a berserk newborn only drains",
      len(BITES) == 1 and BITES[0]["kind"] == "drain", str(BITES))
# G3 in the picker: the bitten sleeper is passed over for the hale one
mP1, mP2 = member(P1, P1_n), member(P2, P2_n)
ROSTER[:] = [member(LV4, LV4_n, {"Vampire"}), mP1, mP2, mP3]
ASLEEP.clear(); ASLEEP.update({P1, P2, P3})
reset_soul(P3)
got = ie._pick_prey(conn, LV4, {LV4: ROOMS[2], P1: ROOMS[2], P2: ROOMS[2],
                                P3: ROOMS[2]}, ROSTER, pid, NOW, stalk=False)
check("B3 G3 the picker passes over the bitten and the weak",
      bool(got) and got["cid"] == P3, str(got))
got = ie._pick_prey(conn, LV4, {LV4: ROOMS[2], P1: ROOMS[2], P2: ROOMS[2]},
                    ROSTER, pid, NOW, stalk=False)
check("B3 G3 ...and with only them, there is no prey", got is None, str(got))
ROSTER[:] = [member(LV4, LV4_n, {"Vampire"}), mP1, mP2, mP3]
BITES.clear()
took = lane_feed(ROSTER[0], {LV4: ROOMS[2], P1: ROOMS[2], P2: ROOMS[2]}, 20)
check("B3 no prey after the guards: the forced lane falls back (False)",
      took is False and not BITES, f"{took} {BITES}")
# Heat caution: with case_probe_vb_heat active in fort_id, lone waking prey is skipped, sleepers taken
mLV2 = member(LV2, LV2_n, {"Vampire"})
ROSTER[:] = [mLV2, mP3]
ASLEEP.clear()
got = ie._pick_prey(conn, LV2, {LV2: ROOMS[0], P3: ROOMS[0]}, ROSTER, pid,
                    NOW, stalk=False, fort_id=fort_id)
check("B3 under active heat: a lone WAKING soul is not taken", got is None,
      str(got))
got = ie._pick_prey(conn, LV2, {LV2: ROOMS[0], P3: ROOMS[0]}, ROSTER, pid,
                    NOW, reckless=True, stalk=False, fort_id=fort_id)
check("B3 ...not even by a reckless one", got is None, str(got))
ASLEEP.add(P3)
got = ie._pick_prey(conn, LV2, {LV2: ROOMS[0], P3: ROOMS[0]}, ROSTER, pid,
                    NOW, stalk=False, fort_id=fort_id)
check("B3 ...a sleeper still is", bool(got) and got["cid"] == P3, str(got))
ASLEEP.clear()
conn.execute("MATCH (k:CaseNode {id: 'case_probe_vb_heat'}) DETACH DELETE k")
check("B3 once heat clears, a lone waking soul may be taken (control)",
      (ie._pick_prey(conn, LV4, {LV4: ROOMS[0], P3: ROOMS[0]},
                     [member(LV4, LV4_n, {"Vampire"}), mP3], pid, NOW,
                     stalk=False, fort_id=fort_id) or {}).get("cid") == P3)

# --- B4: the player is exempt --------------------------------------------------
def _set_player_vampire(on):
    r = rows("MATCH (c:Character {id: $id}) RETURN "
             "coalesce(c.hidden_traits, [])", {"id": pid})
    hid = [t for t in (list(r[0][0]) if r else []) if t != "Vampire"]
    if on:
        hid.append("Vampire")
    conn.execute("MATCH (c:Character {id: $id}) SET c.hidden_traits = $h",
                 {"id": pid, "h": hid})


_set_player_vampire(True)
(T, T_n) = LANE[10]
move_engine._write_both(T, main.character_locations.get(pid))
main.active_parley_members = []
# V9: the room menu bites only an unwatched sleeper (anyone else is bitten
# in a parley), and every bite rolls — the probe says both, so what is
# pinned here is the guards' absence.
from db import challenge as _ch_b4  # noqa: E402
_auto_b4, _roll_b4 = crime_actions.bite_is_automatic, _ch_b4.roll_challenge
crime_actions.bite_is_automatic = lambda *a, **k: True
_ch_b4.roll_challenge = lambda conn_, actor, target, ctype, tier, ctx=None: {
    "ctype": ctype, "tier": tier, "dc": None, "roll": None, "mod": 0,
    "total": None, "margin": None, "band": "success", "directive": "",
    "breakdown": [], "auto_success": True}
try:
    BITES.clear()
    res = main.post_bite(main.BiteRequest(target_id=T, kind="kill"))
    check("B4 the player's KILL passes (G1 stamp + a fort bite-death behind "
          "it)", len(BITES) == 1 and BITES[0]["biter"] == pid
          and BITES[0]["kind"] == "kill", f"{res} {BITES}")
    BITES.clear()
    res = main.post_bite(main.BiteRequest(target_id=T, kind="turn"))
    check("B4 the player's TURN passes (G4 stamp behind it)",
          len(BITES) == 1 and BITES[0]["kind"] == "turn", f"{res} {BITES}")
finally:
    crime_actions.bite_is_automatic = _auto_b4
    _ch_b4.roll_challenge = _roll_b4
check("B4 neither the player's door nor the one resolution knows the guards",
      "vampire_balance" not in inspect.getsource(main.post_bite)
      and "vampire_balance" not in open(
          crime_actions.__file__, encoding="utf-8").read())
_set_player_vampire(False)

# =============================================================================
# B5 — the simulation
# =============================================================================
vb.STATS.clear()
# The sim's fort starts clean: B2's fixture events would hold G2 shut.
conn.execute("MATCH (e:EventNode) WHERE e.id STARTS WITH 'ev_probe_vb_' "
             "OR e.id STARTS WITH 'evw_probe_vb_' DELETE e")
for c, _n in SIM:
    reset_soul(c, 80)
(VA, VA_n), (VB, VB_n) = SIM[0], SIM[1]
make_npc_vampire(VA)
make_npc_vampire(VB)
TRAITS = {VA: {"Vampire", "Callous"}, VB: {"Vampire"}}
LIVING = {c: n for c, n in SIM}
VAMPS = [VA, VB]
BERSERK_UNTIL = {}
ROOM_OF = {c: ROOMS[i % 4] for i, (c, _n) in enumerate(SIM)}
THIRST.clear()
THIRST.update({VA: 60, VB: 45})
ie.FEED_KILL_THIRST = 40            # STRESS: the Callous one kills on every feed
_feed_kind_real = ie._feed_kind


def _stress_kind(traits, thirst, asked=None, guard=None, *, target_rel=None):
    # STRESS: every non-Callous vampire asks to TURN on every bite.
    if "Callous" not in set(traits or ()):
        asked = "turn"
    return _feed_kind_real(traits, thirst, asked, guard=guard, target_rel=target_rel)


ie._feed_kind = _stress_kind
L = {}
GOTOS = []


def _fake_goto(conn_, fort_, cid, name, dest, dest_name, locations, now_min):
    locations[cid] = dest
    GOTOS.append((cid, dest))
    return "goto:begin"


ie._begin_goto = _fake_goto
T0_DATE = de.date_of_abs(NOW)
T0 = T0_DATE.toordinal() * DAY
LOG = {"bites": 0, "drains": 0, "kills": [], "turns": [], "seen": 0,
       "no_prey": 0}


def _sim_effect(rec):
    b, t, kind, now = rec["biter"], rec["target"], rec["kind"], rec["now"]
    LOG["bites"] += 1
    seen = (not rec.get("asleep")) or \
        zlib.crc32(f"{b}|{t}|{now}".encode()) % 6 == 0
    if seen:
        LOG["seen"] += 1
        event(f"evw_bite_sim_{b}_{now}", "caught_biting", b, fort_id, now)
    if kind == "kill":
        THIRST[b] = 100
        conn.execute("MATCH (c:Character {id: $id}) SET c.is_dead = true",
                     {"id": t})
        event(f"ev_death_sim_{t}", "death_slain", t, fort_id, now,
              {"true_cause": {"killer": b}})
        # A discovered body opens an inquiry case -> natural heat in fort_id!
        probe_fixtures.create_cypher(
            conn,
            "CREATE (k:CaseNode {id: $cid, event_id: '', crime: 'murder', "
            "state: 'inquiry', court: 'shire', accused_id: '', accuser_id: '', "
            "victim_id: $v, fort_id: $f, county_id: '', minted_minute: $m, "
            "detail: '{}', deed_id: ''})",
            {"cid": f"case_sim_kill_{t}_{now}", "v": t, "f": fort_id, "m": now})
        LIVING.pop(t, None)
        L.pop(t, None)
        LOG["kills"].append((now, b, t))
        return {"ok": True, "kind": "kill", "died": True, "turned": False,
                "witnesses": [], "reason": None}
    tte.add_temp_trait(conn, t, "Wounded", 4320, now, source="bite")
    if kind == "turn":
        THIRST[b] = min(100, THIRST[b] + 40)
        vampire.make_vampire(conn, t, now, fresh=True)
        TRAITS[t] = {"Vampire", "Lunatic"}
        THIRST[t] = 50
        VAMPS.append(t)
        LOG["turns"].append((now, b, t))
        return {"ok": True, "kind": "turn", "died": False, "turned": True,
                "witnesses": [], "reason": None}
    THIRST[b] = min(100, THIRST[b] + 70)
    LOG["drains"] += 1
    conn.execute("MATCH (c:Character {id: $id}) SET c.health = "
                 "CASE WHEN coalesce(c.health, 100) - 15 < 10 THEN 10 "
                 "ELSE coalesce(c.health, 100) - 15 END", {"id": t})
    tte.add_temp_trait(conn, t, "Drained", 1440, now, source="bite")
    return {"ok": True, "kind": "drain", "died": False, "turned": False,
            "witnesses": [], "reason": None}


BITE_EFFECT["fn"] = _sim_effect
DECAY_3H = 100 * 3 / 72.0
for day in range(30):
    for hour in range(0, 24, 3):
        now = T0 + (day + 1) * DAY + hour * 60
        d = de.date_of_abs(now)
        conn.execute("MATCH (g:GameState) SET g.current_date = $d, "
                     "g.current_time = $t", {"d": d, "t": hour * 60})
        night = hour >= 21 or hour < 6
        ASLEEP.clear()
        if night:
            ASLEEP.update(c for c in LIVING if c not in VAMPS)
        ROSTER[:] = [member(c, n, TRAITS.get(c, ())) for c, n in
                     sorted(LIVING.items())]
        by = {m["cid"]: m for m in ROSTER}
        for c in LIVING:
            L[c] = ROOM_OF[c]
        for v in sorted(VAMPS):
            if v not in LIVING:
                continue
            THIRST[v] = max(0.0, THIRST[v] - DECAY_3H)
            if THIRST[v] >= 34:
                continue
            for _attempt in range(2):     # a stalk, then the bite
                ie._notes.pop(v, None)
                took = ie._feed_forced(conn, fort_id, by[v], ROSTER, L, pid,
                                       [], now, int(THIRST[v]))
                if not took:
                    LOG["no_prey"] += 1
                    break
                if THIRST[v] >= 34:
                    break
    # the body mends a little each day (outside V8; the sim's own rule)
    for c in LIVING:
        conn.execute("MATCH (c:Character {id: $id}) SET c.health = "
                     "CASE WHEN coalesce(c.health, 100) + 5 > 100 THEN 100 "
                     "ELSE coalesce(c.health, 100) + 5 END", {"id": c})

kills = sorted(LOG["kills"])
print("\n=== SIMULATION: 30 souls, 2 NPC vampires (one Callous), 30 days ===")
print("stress: Callous kill line 40; every other vampire asks to TURN; +5 health/day")
print(f"{'bites':>6} {'drains':>7} {'kills':>6} {'turns':>6} {'seen':>5} {'no-prey':>8}")
print(f"{LOG['bites']:>6} {LOG['drains']:>7} {len(kills):>6} "
      f"{len(LOG['turns']):>6} {LOG['seen']:>5} {LOG['no_prey']:>8}")
print("guards fired:")
for k in (vb.G3_BITTEN, vb.G3_HEALTH, vb.G4_REGARD, vb.G4_BERSERK,
          vb.G4_LUNATIC, vb.G5, vb.G_HEAT):
    print(f"  {k:<22} {vb.STATS.get(k, 0)}")
print()
check("B5 the simulation fed (bites happened)", LOG["bites"] > 5,
      str(LOG["bites"]))
check("B5 natural heat capped kills after first open murder case",
      len(kills) <= 1, str(kills))
check("B5 natural regard blocked turning unbonded strangers",
      len(LOG["turns"]) == 0, str(LOG["turns"]))
check("B5 natural guards actually fired (G_HEAT or G4_REGARD)",
      vb.STATS.get(vb.G_HEAT, 0) + vb.STATS.get(vb.G4_REGARD, 0) > 0,
      str(dict(vb.STATS)))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    for f in FAILED:
        print("  FAILED:", f)
    sys.exit(1)
