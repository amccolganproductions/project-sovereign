"""
Fight engine probe — Epic B (Phase B2-core).

Part 1 (DB-free via fight.simulate):
  F1  20,000 fists fights between two average men (martial 8) -> 0 deaths
  F2  Strong fists -> deaths > 0 and < 3% of fights
  F3  sword duel_yield between average men -> deaths between 5% and 18%
  F4  two mailed knights (martial 14, protection 3) -> deaths < 2%
  F5  a knight (14, sword, prot 3) beats a commoner (4, knife) > 85%

Part 2 (on the world copy):
  F6  start() refuses a dead target, a child under 12, and a second fight
  F7  an interactive fight with the player stores fight_state and exchange() advances it
  F8  yield then spare ends it and clears fight_state
  F9  quick() between two NPCs returns an outcome and writes wound conditions

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe fight_probe
"""
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print(
        "REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
        "(the live world must never be opened by a probe)."
    )
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import fight  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(
        ("PASS " if cond else "FAIL ")
        + name
        + (f" — {detail}" if detail and not cond else ""),
        flush=True,
    )


# ---------------------------------------------------------------------------
# Part 1: DB-free balance checks via fight.simulate()
# ---------------------------------------------------------------------------

sim_fists = fight.simulate(
    {"martial": 8, "weapon": "fists"},
    {"martial": 8, "weapon": "fists"},
    "brawl",
    20000,
    "probe_avg_fists",
)
check(
    "F1 20,000 fists fights between two average men (martial 8) -> 0 deaths",
    sim_fists["deaths"] == 0,
    f"deaths={sim_fists['deaths']}",
)

sim_strong_fists = fight.simulate(
    {"martial": 8, "traits": ["Strong"], "weapon": "fists"},
    {"martial": 8, "traits": ["Strong"], "weapon": "fists"},
    "brawl",
    5000,
    "probe_strong_fists",
)
check(
    "F2 Strong fists -> deaths > 0 and < 3% of fights",
    sim_strong_fists["deaths"] > 0 and sim_strong_fists["death_rate"] < 0.03,
    f"deaths={sim_strong_fists['deaths']} rate={sim_strong_fists['death_rate']:.4f}",
)

sim_duel = fight.simulate(
    {"martial": 8, "weapon": "sword"},
    {"martial": 8, "weapon": "sword"},
    "duel_yield",
    5000,
    "probe_sword_duel_yield",
)
check(
    "F3 sword duel_yield between average men -> deaths between 5% and 18%",
    0.05 <= sim_duel["death_rate"] <= 0.18,
    f"deaths={sim_duel['deaths']} rate={sim_duel['death_rate']:.4f}",
)

sim_knights = fight.simulate(
    {"martial": 14, "weapon": "sword", "prot": 3},
    {"martial": 14, "weapon": "sword", "prot": 3},
    "duel_yield",
    5000,
    "probe_mailed_knights",
)
check(
    "F4 two mailed knights (martial 14, protection 3) -> deaths < 2%",
    sim_knights["death_rate"] < 0.02,
    f"deaths={sim_knights['deaths']} rate={sim_knights['death_rate']:.4f}",
)

sim_knight_vs_commoner = fight.simulate(
    {"martial": 14, "weapon": "sword", "prot": 3},
    {"martial": 4, "weapon": "knife", "prot": 0},
    "steel",
    5000,
    "probe_knight_vs_commoner",
)
check(
    "F5 knight (14, sword, prot 3) beats commoner (4, knife) > 85%",
    sim_knight_vs_commoner["win_rate_a"] > 0.85,
    f"win_rate_a={sim_knight_vs_commoner['win_rate_a']:.4f}",
)

# ---------------------------------------------------------------------------
# Part 2: World-copy DB checks
# ---------------------------------------------------------------------------

import main  # noqa: E402
import move_engine  # noqa: E402
from db import drama_engine as de  # noqa: E402


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


conn = main.conn
fight.configure(conn)

pid, pname = rows(
    "MATCH (c:Character) WHERE 'Player' IN c.roles "
    "RETURN c.id, c.name ORDER BY c.id LIMIT 1"
)[0]

souls = [
    (r[0], r[1])
    for r in rows(
        "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
        "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
        "AND c.name IS NOT NULL RETURN c.id, c.name ORDER BY c.id LIMIT 20"
    )
]
assert len(souls) >= 3, "the world copy needs at least three living NPCs"
(N1, N1_name), (N2, N2_name), (N3, N3_name) = souls[:3]

# Ensure a clean room and adult ages for the cast
room_id = main.character_locations.get(pid)
if not room_id:
    room_id = rows(
        "MATCH (r:LocationNode) WHERE r.type = 'Room' RETURN r.id ORDER BY r.id LIMIT 1"
    )[0][0]

move_engine._write_both(pid, room_id)
for cid in (N1, N2, N3):
    move_engine._write_both(cid, room_id)

d_row = rows("MATCH (g:GameState) RETURN g.current_date")
today = d_row[0][0] if d_row and d_row[0][0] else datetime.date(1066, 1, 1)
if isinstance(today, str):
    today = datetime.date.fromisoformat(today[:10])
adult_dob = datetime.date(today.year - 30, 1, 1)
child_dob = datetime.date(today.year - 8, 1, 1)

for cid in (pid, N1, N2, N3):
    conn.execute(
        "MATCH (c:Character {id: $id}) SET c.dob = $d, "
        "c.visible_traits = ['Calm'], c.hidden_traits = [], c.physical_traits = []",
        {"id": cid, "d": adult_dob},
    )

conn.execute("MATCH (g:GameState) SET g.fight_state = '', g.succession = ''")
now_min = de.now_abs(conn) or (today.toordinal() * 1440 + 720)

# F6a: start() refuses a dead target
conn.execute("MATCH (c:Character {id: $id}) SET c.is_dead = true", {"id": N3})
ref_dead = fight.start(
    conn,
    [pid],
    [N3],
    kind="brawl",
    room_id=room_id,
    now_min=now_min,
    aims={pid: "hurt", N3: "defend"},
    locations=main.character_locations,
    events_out=[],
)
conn.execute("MATCH (c:Character {id: $id}) SET c.is_dead = false", {"id": N3})
check(
    "F6a start() refuses a dead target",
    ref_dead.get("ok") is False,
    str(ref_dead),
)

# F6b: start() refuses a child under 12
conn.execute("MATCH (c:Character {id: $id}) SET c.dob = $d", {"id": N3, "d": child_dob})
ref_child = fight.start(
    conn,
    [pid],
    [N3],
    kind="brawl",
    room_id=room_id,
    now_min=now_min,
    aims={pid: "hurt", N3: "defend"},
    locations=main.character_locations,
    events_out=[],
)
conn.execute("MATCH (c:Character {id: $id}) SET c.dob = $d", {"id": N3, "d": adult_dob})
check(
    "F6b start() refuses a child under 12",
    ref_child.get("ok") is False,
    str(ref_child),
)

# F7a: interactive fight with the player stores fight_state
st_res = fight.start(
    conn,
    [pid],
    [N1],
    kind="brawl",
    room_id=room_id,
    now_min=now_min,
    aims={pid: "hurt", N1: "defend"},
    locations=main.character_locations,
    events_out=[],
)
cur_state = fight.current(conn)
pins = fight.fight_pins(conn)
check(
    "F7a interactive fight with player stores fight_state and pins NPC foe",
    st_res.get("ok") is True
    and cur_state is not None
    and cur_state.get("fight_id") == st_res.get("fight_id")
    and pins.get(N1) == room_id,
    f"start={st_res} cur={cur_state is not None} pins={pins}",
)

# F6c: start() refuses a second fight while fight_state is set
ref_second = fight.start(
    conn,
    [pid],
    [N2],
    kind="brawl",
    room_id=room_id,
    now_min=now_min,
    aims={pid: "hurt", N2: "defend"},
    locations=main.character_locations,
    events_out=[],
)
check(
    "F6c start() refuses a second fight while fight_state is set",
    ref_second.get("ok") is False,
    str(ref_second),
)

# F7b: exchange() advances the interactive fight
ex1 = fight.exchange(conn, "guard", now_min + 1, [], locations=main.character_locations)
check(
    "F7b exchange() advances the interactive fight",
    ex1.get("ok") is True and ex1.get("exchange") == 1 and bool(ex1.get("lines")),
    str(ex1),
)

# F8: yield then spare ends the fight and clears fight_state
# Give N1 a sev-3 wound in the active fight so N1 yields on the next exchange,
# then player chooses 'spare' to end it cleanly.
cur = fight.current(conn)
assert cur is not None, "fight should still be active after 1 guard exchange"
cur["fighters"][N1]["sev_taken"] = 3
conn.execute("MATCH (g:GameState) SET g.fight_state = $s", {"s": json.dumps(cur)})

ex_yield = fight.exchange(conn, "guard", now_min + 2, [], locations=main.character_locations)
check(
    "F8a wounded NPC foe yields and awaits player spare/finish decision",
    ex_yield.get("ok") is True
    and ex_yield.get("ended") is False
    and ex_yield.get("state", {}).get("awaiting_yield") is True,
    str(ex_yield),
)

ex_spare = fight.exchange(conn, "spare", now_min + 2, [], locations=main.character_locations)
check(
    "F8b spare ends the fight with ended_by='yield' and spared=True",
    ex_spare.get("ok") is True
    and ex_spare.get("ended") is True
    and (ex_spare.get("outcome") or {}).get("ended_by") == "yield"
    and (ex_spare.get("outcome") or {}).get("fighters", {}).get(N1, {}).get("spared") is True,
    str(ex_spare),
)
check(
    "F8c fight_state is cleared when the fight ends",
    fight.current(conn) is None,
    f"current={fight.current(conn)}",
)

# F9: quick() between two NPCs returns an outcome and writes wound conditions
conn.execute(
    "MATCH (c:Character {id: $id}) SET c.temp_traits = '[]', c.health = 100, c.martial = 20, "
    "c.visible_traits = ['Brave', 'Wrathful'], c.hidden_traits = [], c.physical_traits = []",
    {"id": N1},
)
conn.execute(
    "MATCH (c:Character {id: $id}) SET c.temp_traits = '[]', c.health = 100, c.martial = 0, "
    "c.visible_traits = ['Calm'], c.hidden_traits = [], c.physical_traits = []",
    {"id": N2},
)
q_res = fight.quick(
    conn,
    [N1],
    [N2],
    kind="brawl",
    room_id=room_id,
    now_min=now_min + 10,
    aims={N1: "kill", N2: "defend"},
    weapons={N1: "fists", N2: "fists"},
    surprise="a",
    locations=main.character_locations,
    events_out=[],
)
n2_conds = fight._conditions_of(conn, N2)
check(
    "F9a quick() between two NPCs returns an outcome dict",
    q_res.get("ok") is True
    and q_res.get("ended_by") in ("yield", "flee", "restrained", "out", "dead", "parted", "time")
    and N1 in (q_res.get("fighters") or {})
    and N2 in (q_res.get("fighters") or {}),
    str(q_res),
)
check(
    "F9b quick() writes wound conditions onto the wounded fighter",
    len(n2_conds) > 0 and fight._worst_sev(n2_conds) >= 1,
    f"n2_conds={n2_conds}",
)
check(
    "F9c fight_state remains cleared after quick()",
    fight.current(conn) is None,
    f"current={fight.current(conn)}",
)

# F10: R2-fix checks (awaiting_yield refusal, quick() player refusal, player inactive finishes fight)
q_player = fight.quick(
    conn,
    [pid],
    [N1],
    kind="brawl",
    room_id=room_id,
    now_min=now_min + 11,
    aims={pid: "hurt", N1: "hurt"},
    locations=main.character_locations,
    events_out=[],
)
check(
    "F10a quick() refuses when any fighter is the player",
    q_player.get("ok") is False and "player" in (q_player.get("reason") or ""),
    str(q_player),
)

conn.execute(
    "MATCH (c:Character) WHERE c.id IN $ids "
    "SET c.temp_traits = '[]', c.health = 100, c.martial = 10, c.is_dead = false",
    {"ids": [pid, N1, N2]},
)
st_ally = fight.start(
    conn,
    [pid, N1],
    [N2],
    kind="brawl",
    room_id=room_id,
    now_min=now_min + 12,
    aims={pid: "hurt", N1: "hurt", N2: "hurt"},
    weapons={pid: "fists", N1: "fists", N2: "fists"},
    locations=main.character_locations,
    events_out=[],
)
cur_ay = fight.current(conn)
cur_ay["awaiting_yield"] = True
cur_ay["fighters"][N2]["yielded"] = True
fight._save_fight_state(conn, cur_ay)
bad_ay = fight.exchange(conn, "strike", now_min + 12, [], locations=main.character_locations)
check(
    "F10b exchange() while awaiting_yield refuses moves other than spare or finish",
    bad_ay.get("ok") is False and bad_ay.get("reason") == "spare or finish",
    str(bad_ay),
)
# Reset awaiting_yield and have player yield while ally N1 still stands: fight ends for player at once
cur_ay = fight.current(conn)
cur_ay["awaiting_yield"] = False
cur_ay["fighters"][N2]["yielded"] = False
fight._save_fight_state(conn, cur_ay)
ex_py = fight.exchange(conn, "yield", now_min + 12, [], locations=main.character_locations)
check(
    "F10c when player yields while ally stands, remaining NPC exchanges finish and fight_state clears",
    ex_py.get("ok") is True and ex_py.get("ended") is True and fight.current(conn) is None,
    f"ex_py={ex_py} current={fight.current(conn)}",
)

# ---------------------------------------------------------------------------
# Part 3 (B8): the Taunt. DB-free: hand-built fights through _run_exchange.
#   T1  a taunt goads a Wrathful foe at the rate the formula says, a Craven never,
#       and the roll is the PLAYER's stream's (not the foe's)
#   T2  the goad is NOT active on the taunt's own exchange, IS on the next two, then lapses
#   T3  an active goad forces a Strike at the taunter, gives +1 attack / -3 defence,
#       and holds off yield/flee below severity 4
#   T4  a goad lapses when the taunter flees or yields
#   T5  taunt is offered only in the normal standing state
#   T6  a taunt-free seeded fight replays its dice exactly as before B8 (golden digest
#       taken from the pre-B8 fight.py)
# ---------------------------------------------------------------------------
import hashlib  # noqa: E402


def _mk_fight(fid, foe_traits=None, kind="brawl", weapon="fists", foe_aim=None):
    p = fight._fighter_from_spec(
        {"cid": "P", "name": "Lord", "martial": 8, "weapon": weapon}, "a", kind, "P")
    p["is_player"] = True
    spec = {"cid": "F", "name": "Foe", "martial": 8, "traits": list(foe_traits or []),
            "weapon": weapon}
    if foe_aim:
        spec["aim"] = foe_aim
    f = fight._fighter_from_spec(spec, "b", kind, "F")
    return {
        "fight_id": fid, "kind": kind, "room_id": "", "case_id": "", "now_min": 0,
        "exchange": 0, "surprise": "", "drew_first": "", "awaiting_yield": False,
        "a": ["P"], "b": ["F"], "fighters": {"P": p, "F": f}, "ended": False,
        "ended_by": "", "winner_side": "", "player_died": False, "log": [],
    }


def _taunt_once(fid, foe_traits):
    fl = _mk_fight(fid, foe_traits)
    lines = fight._run_exchange(None, fl, player_move="taunt")
    tl = [ln for ln in lines if ln.get("move") == "taunt"]
    return fl, tl[0] if tl else None


wrath_goaded = craven_goaded = calm_goaded = 0
roll_matches = True
N_T = 600
for i in range(N_T):
    fl, tl = _taunt_once(f"tw_{i}", ["Wrathful"])
    g = bool(tl and tl["band"] == "win")
    wrath_goaded += g
    if g != (fight._rng(f"tw_{i}", 1, "P").random() < 0.70):
        roll_matches = False
    craven_goaded += bool(_taunt_once(f"tc_{i}", ["Craven"])[1]["band"] == "win")
    calm_goaded += bool(_taunt_once(f"tk_{i}", ["Calm", "Patient"])[1]["band"] == "win")
check(
    "T1a a Wrathful foe is goaded about 70% of the time (formula 0.30+0.40)",
    0.62 <= wrath_goaded / N_T <= 0.78,
    f"{wrath_goaded}/{N_T}",
)
check("T1b a Craven foe is never goaded", craven_goaded == 0, f"{craven_goaded}")
check(
    "T1c Calm + Patient clamps to the 5% floor (goaded rarely)",
    calm_goaded / N_T <= 0.12,
    f"{calm_goaded}/{N_T}",
)
check("T1d the goad roll is the player's own rng stream's", roll_matches)

# Find a goaded seed once; everything below reuses it.
# (an unguarded taunter can be knocked senseless by the foe's blow that same exchange;
# take a seed where he is still in the fight, so the goad's window can be read)
goad_fid = next(
    f"tg_{i}" for i in range(500)
    if (lambda r: (r[1] or {}).get("band") == "win" and fight._is_active(r[0]["fighters"]["P"]))(
        _taunt_once(f"tg_{i}", ["Wrathful"]))
)
gf, gline = _taunt_once(goad_fid, ["Wrathful"])
foe_g = gf["fighters"]["F"]
check(
    "T1e a taunt line has the log shape and the fixed narration",
    gline["actor"] == "P" and gline["target"] == "F" and gline["sev"] == 0
    and gline["down"] is False and gline["dead"] is False
    and gline["text"] == "You taunt Foe. Foe comes at you in a fury.",
    str(gline),
)
_, ngl = next(((f, t) for f, t in (_taunt_once(f"tn_{i}", ["Calm", "Patient"]) for i in range(80))
              if t["band"] == "fail"))
check(
    "T1f a taunt that does not land has the 'does not rise to it' narration",
    ngl["text"] == "You taunt Foe. Foe does not rise to it.",
    str(ngl),
)
check(
    "T2a goad fields: from n+1, until n+2, set by the taunter",
    foe_g.get("goaded_by") == "P" and foe_g.get("goaded_from") == 2 and foe_g.get("goaded_until") == 3,
    str({k: foe_g.get(k) for k in ("goaded_by", "goaded_from", "goaded_until")}),
)
check(
    "T2b the goad is NOT active on the taunt's own exchange, IS on the next two, then lapses",
    [fight._goad_active(gf, foe_g, k) for k in (1, 2, 3, 4)] == [False, True, True, False],
)

# T3: forced strike (an aim-'defend' foe would guard 40% of the time), +1 / -3, no yield below sev 4.
all_strike = True
for k in range(60):
    gx = _mk_fight(f"tf_{k}", ["Wrathful"], foe_aim="defend")
    gx["fighters"]["F"].update({"goaded_by": "P", "goaded_from": 2, "goaded_until": 3})
    gx["exchange"] = 2
    mv, _r = fight._npc_pick_move(gx["fighters"]["F"], [gx["fighters"]["P"]], gx, 2, True)
    all_strike = all_strike and mv == "strike"
check("T3a an active goad forces the foe to Strike", all_strike)


class _Fixed:
    def randint(self, a, b):
        return 10

    def random(self):
        return 0.99


def _band(att_goaded=False, def_goaded=False):
    gx = _mk_fight("tb")
    gx["fighters"]["P"]["martial"] = 6   # defender 13 vs attacker 15: margin 2 = graze
    gx["fighters"]["F"]["martial"] = 10
    gx["exchange"] = 2
    if att_goaded:
        gx["fighters"]["F"].update({"goaded_by": "P", "goaded_from": 2, "goaded_until": 3})
    if def_goaded:
        gx["fighters"]["P"].update({"goaded_by": "F", "goaded_from": 2, "goaded_until": 3})
    return fight._resolve_strike(None, gx, 2, gx["fighters"]["F"], gx["fighters"]["P"],
                                 _Fixed(), def_move="")["band"]


check(
    "T3b the goaded striker gets +1 and the goaded defender -3 (margin 2 graze -> 3 hit / 5 hit)",
    _band() == "graze" and _band(att_goaded=True) == "hit" and _band(def_goaded=True) == "hit",
    f"{_band()} {_band(att_goaded=True)} {_band(def_goaded=True)}",
)
gm = _mk_fight("tm", [])
gm["fighters"]["F"].update({"goaded_by": "P", "goaded_from": 2, "goaded_until": 3, "sev_taken": 3})
check(
    "T3c a goaded foe does not yield at severity 3 while the goad is active",
    fight._morale_move(gm["fighters"]["F"], True, gm, 2) is None
    and fight._morale_move(gm["fighters"]["F"], True, gm, 4) == "yield",
)
gm["fighters"]["F"]["sev_taken"] = 4
check(
    "T3d ...but at severity 4 the goad no longer holds him",
    fight._morale_move(gm["fighters"]["F"], True, gm, 2) == "yield",
)

# T4: the goad lapses with the taunter
gl = _mk_fight("tl", ["Wrathful"])
gl["fighters"]["F"].update({"goaded_by": "P", "goaded_from": 2, "goaded_until": 3})
before = fight._goad_active(gl, gl["fighters"]["F"], 2)
gl["fighters"]["P"]["fled"] = True
fled_off = not fight._goad_active(gl, gl["fighters"]["F"], 2)
gl["fighters"]["P"]["fled"] = False
gl["fighters"]["P"]["yielded"] = True
yield_off = not fight._goad_active(gl, gl["fighters"]["F"], 2)
check("T4 the goad is inactive once the taunter has fled or yielded", before and fled_off and yield_off)

# T5: availability
gp = _mk_fight("tp")
pub = fight._public_state(gp)
check(
    "T5a taunt is offered in the normal standing state, naming its target",
    "taunt" in pub["available_moves"] and pub["taunt_at"] == "F",
    str(pub["available_moves"]),
)
gp["fighters"]["P"]["down"] = True
down_av = fight._public_state(gp)["available_moves"]
gp["fighters"]["P"]["down"] = False
gp["fighters"]["P"]["held_by"] = "F"
held_av = fight._public_state(gp)["available_moves"]
gp["fighters"]["P"]["held_by"] = ""
gp["awaiting_yield"] = True
wait_av = fight._public_state(gp)["available_moves"]
gp["awaiting_yield"] = False
gp["ended"] = True
end_av = fight._public_state(gp)["available_moves"]
check(
    "T5b taunt is absent when he is down, held, awaiting a yield, or the fight is over",
    all("taunt" not in a for a in (down_av, held_av, wait_av, end_av)),
    str((down_av, held_av, wait_av, end_av)),
)
check("T5c 'taunt' is a valid player move", "taunt" in fight.VALID_PLAYER_MOVES)


# T6: the golden digest (taken from the pre-B8 fight.py on 2026-10-29)
def _fixed_digest():
    h = hashlib.sha1()
    cycle = ["strike", "guard", "strike", "strike", "restrain", "flee", "yield"]
    for kind, weapon in (("brawl", "fists"), ("steel", "sword")):
        for traits in ([], ["Wrathful"], ["Craven"], ["Brave", "Strong"]):
            for i in range(40):
                fl = _mk_fight(f"gold_{kind}_{i}", traits, kind, weapon)
                k = 0
                while not fl["ended"] and k < 12:
                    mv = cycle[(i + k) % len(cycle)]
                    if fl["awaiting_yield"]:
                        mv = "spare" if i % 2 else "finish"
                    fl["player_target"] = ""
                    fight._run_exchange(None, fl, player_move=mv)
                    k += 1
                for ln in fl["log"]:
                    h.update(json.dumps(
                        [ln["n"], ln["actor"], ln["move"], ln["target"], ln["band"],
                         ln["sev"], ln["down"], ln["dead"], ln["text"]]).encode())
                h.update(b"|")
    return h.hexdigest()


_GOLDEN = "b5d8f9b90a8bcad66b4f8e16696a06a927de34ae"
check(
    "T6 taunt-free seeded fights replay their dice exactly as before B8",
    _fixed_digest() == _GOLDEN,
    _fixed_digest(),
)

# ---------------------------------------------------------------------------
# F11 (on-foot P2.1a, S3.1 / G#8 / R-W2 #4): flee by node type / doors
# ---------------------------------------------------------------------------
import travel_api as _travel_fp  # noqa: E402
from db import generate_on_demand as _god_fp  # noqa: E402


def _run_flee_at(tag, node_id):
    locs_f = {pid: node_id, N1: node_id}
    move_engine._write_both(pid, node_id)
    move_engine._write_both(N1, node_id)
    fl = _mk_fight(f"f11_{tag}", [], "brawl", "fists")
    fl["room_id"] = node_id
    # Swap synthetic ids to real pid / N1 so place_player / locations reflect real moves.
    fl["a"] = [pid]
    fl["b"] = [N1]
    pf = fl["fighters"].pop("P")
    ff = fl["fighters"].pop("F")
    pf["cid"] = pid
    ff["cid"] = N1
    ff["down"] = True  # active so fight runs, down so no parting strike knocks fleer out
    fl["fighters"] = {pid: pf, N1: ff}
    lines_f = fight._run_exchange(
        conn, fl, player_move="flee", now_min=now_min + 50,
        locations=locs_f, events_out=[],
    )
    flee_ln = next((ln for ln in (lines_f or [])
                    if ln.get("actor") == pid and ln.get("move") == "flee"), {})
    return pf, flee_ln, locs_f.get(pid)


_settle_r = rows("MATCH (l:LocationNode) WHERE l.type = 'Settlement' RETURN l.id ORDER BY l.id LIMIT 1")
_fort_r = rows("MATCH (l:LocationNode) WHERE l.type = 'Fortification' RETURN l.id ORDER BY l.id LIMIT 1")
_town_f11 = _settle_r[0][0] if _settle_r else None
_fort_f11 = _fort_r[0][0] if _fort_r else None
assert _town_f11 and _fort_f11, "world needs Settlement and Fortification nodes"

# F11a: town square -> succeeds with dest ''
_pf_t, _ln_t, _loc_t = _run_flee_at("town", _town_f11)
check("F11a flee in a town square succeeds with dest ''",
      bool(_pf_t.get("fled")) and _ln_t.get("band") == "win"
      and _ln_t.get("target") == "" and _loc_t == _town_f11,
      f"fled={_pf_t.get('fled')} ln={_ln_t} loc={_loc_t}")

# F11b: castle grounds (Fortification) -> succeeds with dest '', never moved into a Room
_pf_f, _ln_f, _loc_f = _run_flee_at("fort", _fort_f11)
check("F11b flee on castle grounds succeeds with dest '' and does NOT move lord into a Room",
      bool(_pf_f.get("fled")) and _ln_f.get("band") == "win"
      and _ln_f.get("target") == "" and _loc_f == _fort_f11,
      f"fled={_pf_f.get('fled')} ln={_ln_f} loc={_loc_f}")

# F11c: ship's deck -> barred
_travel_fp.ensure_deck(conn)
_pf_d, _ln_d, _loc_d = _run_flee_at("deck", _travel_fp.DECK_ROOM_ID)
check("F11c flee on the ship's deck is barred",
      not _pf_d.get("fled") and _ln_d.get("band") == "fail"
      and "barred" in (_ln_d.get("text") or ""),
      f"fled={_pf_d.get('fled')} ln={_ln_d}")

# F11d: camp -> succeeds with dest ''
_travel_fp.ensure_camp(conn)
_pf_c, _ln_c, _loc_c = _run_flee_at("camp", _travel_fp.CAMP_ROOM_ID)
check("F11d flee at camp succeeds with dest ''",
      bool(_pf_c.get("fled")) and _ln_c.get("band") == "win"
      and _ln_c.get("target") == "" and _loc_c == _travel_fp.CAMP_ROOM_ID,
      f"fled={_pf_c.get('fled')} ln={_ln_c} loc={_loc_c}")

# F11e/f/g: keep courtyard (unlocked vs locked) and indoor Room -> _adjacent_room as before
for _nid, _nname, _nblob in (
    ("loc_f11_courtyard", "Inner Courtyard", {"room_role": "courtyard"}),
    ("loc_f11_hall", "Hall", {"room_role": "great_hall"}),
    ("loc_f11_adj", "Passage", {"room_role": "passage"}),
):
    if not rows("MATCH (l:LocationNode {id: $id}) RETURN l.id", {"id": _nid}):
        _god_fp._insert_nodes_edges(conn, [{
            "id": _nid, "name": _nname, "type": "Room",
            "x": 0.0, "y": 0.0, "elevation": 0.0,
            "local_x": 0.0, "local_y": 0.0, "width": 10.0, "height": 10.0,
            "z_level": 0, "polygon": "[]", "blob": _nblob,
        }], [])
conn.execute(
    "MATCH (a:LocationNode {id: 'loc_f11_courtyard'})-[r:CONNECTS_TO]->(:LocationNode) DELETE r")
conn.execute(
    "MATCH (a:LocationNode {id: 'loc_f11_courtyard'}), (b:LocationNode {id: 'loc_f11_adj'}) "
    "CREATE (a)-[:CONNECTS_TO {locked: false, lock_dc: 0, path: '', kind: 'normal'}]->(b)")
_pf_cu, _ln_cu, _loc_cu = _run_flee_at("court_open", "loc_f11_courtyard")
check("F11e flee in unlocked keep courtyard moves to _adjacent_room",
      bool(_pf_cu.get("fled")) and _ln_cu.get("target") == "loc_f11_adj"
      and _loc_cu == "loc_f11_adj",
      f"fled={_pf_cu.get('fled')} ln={_ln_cu} loc={_loc_cu}")

conn.execute(
    "MATCH (a:LocationNode {id: 'loc_f11_courtyard'})-[r:CONNECTS_TO]->(b:LocationNode {id: 'loc_f11_adj'}) "
    "SET r.locked = true")
_pf_cl, _ln_cl, _loc_cl = _run_flee_at("court_locked", "loc_f11_courtyard")
check("F11f flee in locked keep courtyard is barred",
      not _pf_cl.get("fled") and _ln_cl.get("band") == "fail"
      and "barred" in (_ln_cl.get("text") or ""),
      f"fled={_pf_cl.get('fled')} ln={_ln_cl}")

conn.execute(
    "MATCH (a:LocationNode {id: 'loc_f11_hall'})-[r:CONNECTS_TO]->(:LocationNode) DELETE r")
conn.execute(
    "MATCH (a:LocationNode {id: 'loc_f11_hall'}), (b:LocationNode {id: 'loc_f11_adj'}) "
    "CREATE (a)-[:CONNECTS_TO {locked: false, lock_dc: 0, path: '', kind: 'normal'}]->(b)")
_pf_in, _ln_in, _loc_in = _run_flee_at("indoor", "loc_f11_hall")
check("F11g flee indoors moves to _adjacent_room unchanged",
      bool(_pf_in.get("fled")) and _ln_in.get("target") == "loc_f11_adj"
      and _loc_in == "loc_f11_adj",
      f"fled={_pf_in.get('fled')} ln={_ln_in} loc={_loc_in}")

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    for f in FAILED:
        print("  FAILED:", f)
    sys.exit(1)
