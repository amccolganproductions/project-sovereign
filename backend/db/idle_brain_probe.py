"""idle_brain_probe — Epic 1 Wave 1 offline probe for idle-brain repairs (§2A).

Pins:
  1. Self current_mood via mood_for(...) activating 'Your mood:' and angry unlocks.
  2. Non-health temp traits (Drunk, Grieving, Frustrated, Pregnant with unaware
     oracle protection), ailment detail (wound location), and physical_traits
     rendered even when trait_play is non-empty.
  3. ESTEEM_OF (score, admires, reproach) in snapshot_facts + idle_render._feel_phrase
     (preserving feel key set), plus unconditional ctx['jealousy'] wired into
     _scheme_offer_open and 1-line jealousy cue in idle_render._body (unknown rival safe).
  4. Removal of remaining 4 RNG gates (_tale_offers, _suspicion_offers, _gossip_offers,
     begin_scheme poison_plot coin flip) and urgency-driven accost_on_entry.
  5. Corruptible non-accuser officer bribe teeth (bury finding / stall inquiry on
     CaseNode.detail + secret complicity trail) vs Honest/Just automatic refusal
     + record_bribery, plus accurate idle_render bullets & IDLE_BODY_AND_HEART cleanup.
  6. Summons & paternity JSON reliability (thinking_budget_tokens=0, max_tokens=350/250,
     extract_json_block + reasoning_content fallback), quiet resolve:null turns, and
     extended travelling_roster (official dest+ETA vs veiled Spymaster 'out on business').

Run via:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe idle_brain_probe
"""
import contextlib
import io
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main                                  # noqa: E402
from db import challenge as ch               # noqa: E402
from db import deeds                         # noqa: E402
from db import drama_engine as de            # noqa: E402
from db import finance_engine as fe          # noqa: E402
from db import idle_engine as ie             # noqa: E402
from db import idle_render as ir             # noqa: E402
from db import jealousy_heat as jh           # noqa: E402
from db import justice_engine as je          # noqa: E402
from db import lifecycle_engine as le        # noqa: E402
from db import name_knowledge as nk          # noqa: E402
from db import noble_travel as nt            # noqa: E402
from db import rumours as ru                 # noqa: E402
from db import snapshot_facts as sf          # noqa: E402
from db import temp_traits_engine as tte     # noqa: E402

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
pid, pname = rows(
    "MATCH (c:Character) WHERE 'Player' IN c.roles "
    "RETURN c.id, c.name ORDER BY c.id LIMIT 1")[0]
fort_id = nt._fort_of(pid)
keep_rows = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type = 'Structure' RETURN s.id, s.name ORDER BY s.id", {"f": fort_id})
keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")), keep_rows[0][0])
main.travel_to_room(main.TravelRequest(room_id=keep_id))
ROOM = main.character_locations.get(pid)
room_ids = [r[0] for r in rows(
    "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
    "RETURN r.id ORDER BY r.id", {"s": keep_id})]
ROOM2 = next((r for r in room_ids if r != ROOM), ROOM)

souls = [(r[0], r[1]) for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "AND c.name IS NOT NULL RETURN c.id, c.name ORDER BY c.id LIMIT 20")]
assert len(souls) >= 7, "world needs at least 7 living enriched NPCs"
(A, A_n), (B, B_n), (C, C_n), (D, D_n), (O1, O1_n), (O2, O2_n), (SQ, SQ_n) = souls[:7]

NOW = de.now_abs(conn)
TODAY, _ = de.game_clock(conn)
ADULT_DOB = TODAY.replace(year=TODAY.year - 28, day=min(TODAY.day, 28))


def set_char(cid, *, vis=(), hid=(), phys=(), roles=None, gold=200, stress=15, outlook=50):
    conn.execute(
        "MATCH (c:Character {id: $id}) SET c.visible_traits = $v, c.hidden_traits = $h, "
        "c.physical_traits = $p, c.gold = $g, c.stress = $s, c.outlook = $o, c.dob = $dob, "
        "c.temp_traits = '[]'",
        {"id": cid, "v": list(vis), "h": list(hid), "p": list(phys),
         "g": int(gold), "s": int(stress), "o": int(outlook), "dob": ADULT_DOB})
    if roles is not None:
        conn.execute("MATCH (c:Character {id: $id}) SET c.roles = $r",
                     {"id": cid, "r": list(roles)})


def set_edge(a, b, rel, score):
    conn.execute(f"MATCH (x:Character {{id: $a}})-[r:{rel}]->(y:Character {{id: $b}}) DELETE r",
                 {"a": a, "b": b})
    conn.execute(f"MATCH (x:Character {{id: $a}}), (y:Character {{id: $b}}) "
                 f"CREATE (x)-[:{rel} {{score: $s}}]->(y)", {"a": a, "b": b, "s": int(score)})


def set_esteem(a, b, score, admires=False, reproach=False):
    conn.execute("MATCH (x:Character {id: $a})-[r:ESTEEM_OF]->(y:Character {id: $b}) DELETE r",
                 {"a": a, "b": b})
    conn.execute(
        "MATCH (x:Character {id: $a}), (y:Character {id: $b}) "
        "CREATE (x)-[:ESTEEM_OF {score: $s, admires: $m, reproach: $r, rolled: ''}]->(y)",
        {"a": a, "b": b, "s": int(score), "m": bool(admires), "r": bool(reproach)})


def member(cid, name, traits=(), role_key=None, roles=()):
    return {"cid": cid, "name": name, "role_key": role_key, "rank": "courtier",
            "gender": "Female", "traits": set(traits), "is_placeholder": False,
            "age": 28, "dob": ADULT_DOB, "roles": list(roles), "bed": None}


for cid, _nm in souls[:7]:
    set_char(cid)
    for rel in ("MARRIED_TO", "IS_LOVER", "IS_RIVAL"):
        conn.execute(f"MATCH (x:Character {{id: $a}})-[r:{rel}]->(y:Character) DELETE r", {"a": cid})
        conn.execute(f"MATCH (y:Character)-[r:{rel}]->(x:Character {{id: $a}}) DELETE r", {"a": cid})
    nk.ensure_knows_name(conn, A, cid, "probe", NOW)
    if cid != A:
        if not rows("MATCH (x:Character {id: $a})-[:HAS_MET]-(y:Character {id: $b}) RETURN 1",
                    {"a": A, "b": cid}):
            conn.execute("MATCH (x:Character {id: $a}), (y:Character {id: $b}) CREATE (x)-[:HAS_MET]->(y)",
                         {"a": A, "b": cid})

ie._is_asleep = lambda m, h, d: False
ie._parley_members = lambda: set()
ie._journey_riders = lambda: set()
de.live_overrides = lambda c_, f_: {}

mA = member(A, A_n, traits=("Brave",))
mB = member(B, B_n)
mC = member(C, C_n)
mD = member(D, D_n)
mO1 = member(O1, O1_n, role_key="guard", roles=("Guard",))
mO2 = member(O2, O2_n, role_key="guard", roles=("Guard",))
ROSTER = [mA, mB, mC, mD, mO1, mO2]
ie._roster_hint = lambda c_, f_: ROSTER
LOCS = {A: ROOM, B: ROOM, C: ROOM, D: ROOM2, O1: ROOM2, O2: ROOM2, pid: ROOM}

# ===========================================================================
# 1. Self current_mood via mood_for(...) + angry deterministic unlock
# ===========================================================================
main.character_moods.pop(A, None)
set_char(A, vis=["Brave"], stress=75, outlook=50)
snap1 = ie._snapshot_context(conn, fort_id, mA, ROSTER, LOCS, pid, NOW)
ren1 = ir.render(snap1)
check("1a _snapshot_context computes self current_mood via mood_for when character_moods empty",
      bool(snap1.get("current_mood")) and f"Your mood: {snap1['current_mood']}." in ren1,
      f"mood={snap1.get('current_mood')!r}")

_orig_mf = main.mood_for
try:
    set_char(A, vis=[], stress=10, outlook=50)
    set_edge(A, B, "OPINION_OF", -55)
    mA_plain = member(A, A_n, traits=())
    main.mood_for = lambda npc, now_abs=0, room_moods=None: "angry" if npc.get("id") == A else "calm"
    snap_ang = ie._snapshot_context(conn, fort_id, mA_plain, [mA_plain, mB, mC], LOCS, pid, NOW)
    check("1b live mood_for=='angry' unlocks strike & offer_begin_scheme for plain soul",
          snap_ang.get("current_mood") == "angry"
          and "strike" in (snap_ang.get("crime_choices") or ())
          and snap_ang.get("offer_begin_scheme") is True,
          f"mood={snap_ang.get('current_mood')} cc={snap_ang.get('crime_choices')} sch={snap_ang.get('offer_begin_scheme')}")
finally:
    main.mood_for = _orig_mf
set_edge(A, B, "OPINION_OF", 10)

# ===========================================================================
# 2. Non-health temp traits, ailment detail, physical_traits + unaware pregnancy guard
# ===========================================================================
set_char(A, vis=["Brave"], phys=["Scarred", "One-eyed"], stress=20)
tte.add_temp_trait(conn, A, "Wounded", 600, NOW, source="probe", detail="a sword cut to the shoulder")
tte.add_temp_trait(conn, A, "Drunk", 360, NOW, source="probe")
tte.add_temp_trait(conn, A, "Grieving", 1440, NOW, source="probe", detail="mourning his brother")
tte.add_temp_trait(conn, A, "Frustrated", 360, NOW, source="probe")
snap2 = ie._snapshot_context(conn, fort_id, mA, ROSTER, LOCS, pid, NOW)
ren2 = ir.render(snap2)
check("2a trait_play non-empty yet physical_traits, wound detail, and non-health temps all render",
      bool(snap2.get("trait_play"))
      and "Wounded" in (snap2.get("ailments") or ())
      and (snap2.get("ailment_details") or {}).get("Wounded") == "a sword cut to the shoulder"
      and "wounded (a sword cut to the shoulder)" in ren2
      and "Your body and bearing: Scarred and One-eyed." in ren2
      and "Passing states on you:" in ren2
      and "Drunk" in ren2 and "Grieving (mourning his brother)" in ren2 and "Frustrated" in ren2,
      ren2[:900])

tte.add_temp_trait(conn, A, "Pregnant", 1440, NOW, source="probe")
_orig_po = le.pregnancy_of
try:
    le.pregnancy_of = lambda c_, cid_, day_ord=None: {"known": False, "shows": False, "suspects": False, "months": 1}
    snap_un = ie._snapshot_context(conn, fort_id, mA, ROSTER, LOCS, pid, NOW)
    ren_un = ir.render(snap_un)
    check("2b unaware pregnancy never leaks 'Pregnant' into idle prompt",
          "Pregnant" not in " ".join(snap_un.get("temp_states") or ())
          and "unusually tired and queasy of late" in ren_un,
          str(snap_un.get("temp_states")))
    le.pregnancy_of = lambda c_, cid_, day_ord=None: {"known": True, "shows": True, "suspects": True, "months": 5}
    snap_kn = ie._snapshot_context(conn, fort_id, mA, ROSTER, LOCS, pid, NOW)
    check("2c known pregnancy renders cleanly in temp_states & _body",
          any("Pregnant" in x for x in (snap_kn.get("temp_states") or ()))
          and "Pregnant" in ir.render(snap_kn),
          str(snap_kn.get("temp_states")))
    # 2d (NIT #3): pregnancy_of returning None fails closed; months 3-4 (known, not showing) never says 'Showing'
    le.pregnancy_of = lambda c_, cid_, day_ord=None: None
    snap_none = ie._snapshot_context(conn, fort_id, mA, ROSTER, LOCS, pid, NOW)
    tte.add_temp_trait(conn, A, "Pregnant (Showing)", 1440, NOW, source="probe")
    le.pregnancy_of = lambda c_, cid_, day_ord=None: {"known": True, "shows": False, "suspects": True, "months": 3}
    snap_m3 = ie._snapshot_context(conn, fort_id, mA, ROSTER, LOCS, pid, NOW)
    check("2d pregnancy_of=None fails closed (no 'Pregnant' leak) & months 3-4 drops '(Showing)'",
          "Pregnant" not in " ".join(snap_none.get("temp_states") or ())
          and "Pregnant" in (snap_m3.get("temp_states") or ())
          and all("Showing" not in x for x in (snap_m3.get("temp_states") or ())),
          f"none={snap_none.get('temp_states')} m3={snap_m3.get('temp_states')}")
finally:
    le.pregnancy_of = _orig_po
set_char(A, vis=["Brave"], stress=20)

# ===========================================================================
# 3. ESTEEM_OF in snapshot_facts + _feel_phrase AND unconditional jealousy
# ===========================================================================
set_esteem(A, B, 55, admires=True, reproach=False)
set_esteem(A, C, 45, admires=False, reproach=True)
set_esteem(A, pid, -50, admires=False, reproach=False)
conn.execute("MATCH (a:Character {id: $a}), (c:Character {id: $c}) CREATE (a)-[:IS_RIVAL]->(c)",
             {"a": A, "c": C})
conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:MARRIED_TO]->(b)",
             {"a": A, "b": B})

_orig_ct, _orig_pd = jh.confront_target, jh.prompt_data
try:
    jh.confront_target = lambda c_, cid_: (B, 65) if cid_ == A else None
    jh.prompt_data = lambda c_, cid_: (
        [{"beloved": B, "beloved_name": B_n, "rival": D, "rival_name": D_n, "band": "burning", "heat": 65}]
        if cid_ == A else [])
    snap3 = ie._snapshot_context(conn, fort_id, mA, ROSTER, LOCS, pid, NOW)
    ren3 = ir.render(snap3)
    beside_by = {p["cid"]: p for p in (snap3["people_lines"]["beside"] or ())}
    check("3a ESTEEM_OF (admires, reproach, score) gathered & rendered; feel key set preserved",
          set(beside_by[B]["feel"]) == {"opinion", "trust", "fear", "attraction"}
          and (beside_by[B].get("esteem") or {}).get("admires") is True
          and (beside_by[C].get("esteem") or {}).get("reproach") is True
          and (beside_by[pid].get("esteem") or {}).get("score") == -50
          and "esteem: you deeply admire them" in ren3
          and "esteem: a living reproach — you envy what they are" in ren3
          and "esteem: beneath contempt by your measure" in ren3,
          f"B={beside_by.get(B, {}).get('esteem')} C={beside_by.get(C, {}).get('esteem')} pid={beside_by.get(pid, {}).get('esteem')}")
    check("3b ctx['jealousy'] computed unconditionally even when standing grudge exists, wired into _scheme_offer_open & _body",
          (snap3.get("grudge") or {}).get("cid") == C
          and (snap3.get("jealousy") or {}).get("heat") == 65
          and ie._scheme_offer_open(set(), 0, jealousy=snap3["jealousy"]) is True
          and f"Jealousy: you are burning with jealousy concerning {B_n} over {D_n}." in ren3,
          f"grudge={snap3.get('grudge')} jeal={snap3.get('jealousy')}")
    # Unnamed rival stays veiled ("over another")
    _r_anon = ir._body({"jealousy": {"beloved_name": B_n, "rival_name": "", "heat": 45, "band": "stirred"}})
    check("3c unknown rival stays veiled ('over another') in jealousy cue",
          any(f"concerning {B_n} over another." in ln for ln in _r_anon), str(_r_anon))
finally:
    jh.confront_target, jh.prompt_data = _orig_ct, _orig_pd

# ===========================================================================
# 4. Removal of 4 RNG gates + urgency-driven accost_on_entry
# ===========================================================================
# 4a. _tale_offers: deterministic (Deceitful always passes, Honest/calm never queries)
set_char(A, vis=["Deceitful"], stress=15)
set_edge(A, C, "OPINION_OF", -65)
ie._TALE_KEEP_CACHE.clear()
_orig_pc = ru._player_counties
try:
    _co_f = je.county_of(conn, fort_id)
    ru._player_counties = lambda c_: {_co_f} if _co_f else set()
    _ctx_dec = {"cid": A, "name": A_n, "trait_names": ["Deceitful"], "age": 28,
                "grudge": {"cid": C}, "admired": set(), "player_id": pid}
    _ctx_hon = {"cid": A, "name": A_n, "trait_names": ["Honest"], "age": 28,
                "grudge": {"cid": C}, "admired": set(), "player_id": pid}
    _t_hits = sum(1 for d in range(15)
                  if ie._tale_offers(conn, A, _ctx_dec, NOW + d * 1440, fort_id))
    _t_hon = ie._tale_offers(conn, A, _ctx_hon, NOW, fort_id)
    check("4a _tale_offers deterministic: Deceitful passes 15/15 days (no RNG), Honest blocked",
          _t_hits == 15 and _t_hon == [], f"hits={_t_hits}/15 hon={_t_hon}")
finally:
    ru._player_counties = _orig_pc

# 4b. _suspicion_offers: deterministic across days (no _h01 coin flip)
_did_unk = deeds.record(conn, "theft", D, victim_id=B, place_id=ROOM, fort_id=fort_id, minute=NOW)
deeds.learn(conn, A, _did_unk, "saw_unknown", NOW, feel=False, queue=False)
set_edge(A, C, "OPINION_OF", -70)
set_edge(A, C, "FEAR_OF", 0)
_orig_pc2, _orig_rh = ru._player_counties, ru._h01
try:
    _co_f = je.county_of(conn, fort_id)
    ru._player_counties = lambda c_: {_co_f} if _co_f else set()
    ru._h01 = lambda k: 0.9999   # would have failed the old SUSPECT_VOICE_P=0.3 roll
    _s_hits = sum(1 for d in range(8)
                  if ie._suspicion_offers(conn, A, {"fort_id": fort_id, "age": 28, "player_id": pid},
                                          NOW + d * 1440, [(B, B_n)], set()))
    check("4b _suspicion_offers has no daily _h01 gate (8/8 even with _h01=0.9999)",
          _s_hits == 8, f"hits={_s_hits}/8")
finally:
    ru._player_counties, ru._h01 = _orig_pc2, _orig_rh

# 4c. _gossip_offers: deterministic (no _h01 coin flip) + cooldown after gossip
_did_pub = deeds.record(conn, "assault", D, victim_id=C, place_id=ROOM, fort_id=fort_id, minute=NOW, witnesses=[A])
_gctx = {"age": 28, "held": False, "duty_binds": False, "player_id": pid, "player_name": pname,
         "people_lines": {"beside": [{"cid": B, "name": B_n, "stranger": False, "asleep": False}], "elsewhere": []}}
ie._notes.pop(A, None)
from db import word_spread as _ws_p
_orig_wsh = _ws_p._h01
try:
    _ws_p._h01 = lambda k: 0.9999  # would have killed the old gossip _h01 coin flip
    _g_hits = sum(1 for d in range(8) if ie._gossip_offers(conn, A, _gctx, NOW + d * 1440))
    ie._note(A)["gossip_at"] = NOW
    _g_cool = ie._gossip_offers(conn, A, _gctx, NOW + 30)
    check("4c _gossip_offers has no _h01 gate (8/8 with _h01=0.9999) and honours cooldown",
          _g_hits == 8 and _g_cool == [], f"hits={_g_hits}/8 cool={_g_cool}")
finally:
    _ws_p._h01 = _orig_wsh
ie._notes.pop(A, None)

# 4d. begin_scheme never coin-flips into poison_plot
set_char(A, vis=["Vengeful"], hid=["Murderer", "Sadistic"])
_bs_kinds = []
for d in range(25):
    _ctx_bs = {"cid": A, "name": A_n, "trait_names": ["Vengeful", "Murderer", "Sadistic"],
               "traits": ["Vengeful", "Murderer", "Sadistic"], "grudge": {"cid": C, "name": C_n},
               "flame": None, "admired": set(), "co_present": [], "held": False, "now_min": NOW + d * 1440}
    _orig_cwt = de.create_willed_thread
    try:
        de.create_willed_thread = lambda c_, f_, tk, m_, t_, dy: (_bs_kinds.append(tk) or "th_fake")
        ie._execute(conn, fort_id, _ctx_bs, {"intent": "begin_scheme", "target": {"cid": C, "name": C_n}},
                    LOCS, pid, [])
    finally:
        de.create_willed_thread = _orig_cwt
check("4d _execute begin_scheme never rolls blind poison_plot (25/25 feud)",
      len(_bs_kinds) == 25 and set(_bs_kinds) == {"feud"}, str(set(_bs_kinds)))

# 4e. accost_on_entry driven by relationship/state urgency + crowd pace cap
class _Die:
    def __init__(self, v): self.v = v
    def random(self): return self.v
    def uniform(self, a, b): return a

set_char(B, vis=[], roles=["Courtier"], stress=10)
set_char(C, vis=[], roles=["Courtier"], stress=10)
conn.execute("MATCH (c:Character) WHERE c.id IN $ids SET c.is_noble = true, c.serves_cid = ''",
             {"ids": [B, C]})
set_edge(B, pid, "OPINION_OF", 0)
set_edge(B, pid, "FEAR_OF", 0)
set_edge(C, pid, "OPINION_OF", 70)
set_edge(C, pid, "FEAR_OF", -25)
tte.add_temp_trait(conn, C, "Drunk", 360, NOW, source="probe")
conn.execute("MATCH (c:Character {id: $c}), (p:Character {id: $p}) CREATE (c)-[:IS_LOVER]->(p)",
             {"c": C, "p": pid})
_hall_rows = rows(
    "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
    "WHERE r.type = 'Room' RETURN r.id, r.name, r.blob ORDER BY r.id", {"s": keep_id})
HALL = next((r[0] for r in _hall_rows
             if (json.loads(r[2] or "{}").get("room_role") == "great_hall")
             or int(json.loads(r[2] or "{}").get("privacy") or 0) == 0), ROOM)
_acc_locs = {pid: HALL, B: HALL, C: HALL}
_acc_ros = [mB, mC]
ie._live_approaches.clear()
ie._notes.pop(B, None)
ie._notes.pop(C, None)
_orig_ap = ie.ACCOST_P
ie.ACCOST_P = 0.15
try:
    _acc_hit = ie.accost_on_entry(conn, fort_id, HALL, pid, _acc_locs, _acc_ros, NOW, rng=_Die(0.0))
    _acc_cap = ie.accost_on_entry(conn, fort_id, HALL, pid, _acc_locs, _acc_ros, NOW + 60, rng=_Die(0.999))
    ie.ACCOST_P = 0.0
    _acc_zero = ie.accost_on_entry(conn, fort_id, HALL, pid, _acc_locs, _acc_ros, NOW + 120, rng=_Die(0.0))
finally:
    ie.ACCOST_P = _orig_ap
check("4e accost_on_entry prioritizes urgent lover/warm/drunk soul over neutral peer and keeps crowd pace cap",
      (_acc_hit or {}).get("cid") == C and _acc_cap is None and _acc_zero is None,
      f"hit={_acc_hit} cap={_acc_cap} zero={_acc_zero}")

# ===========================================================================
# 5. Non-accuser officer bribe teeth + render bullets + IDLE_BODY_AND_HEART
# ===========================================================================
set_char(A, vis=["Deceitful"], gold=300)
set_char(O1, vis=["Greedy"], roles=["Guard"], gold=40)
set_char(O2, vis=["Honest"], roles=["Guard"], gold=40)
_b_did = deeds.record(conn, "theft", A, victim_id=B, place_id=ROOM, fort_id=fort_id, minute=NOW)
_case_id = je.mint_case(conn, "ev_ib_bribe", "theft", A, accuser_id=B, victim_id=B,
                        fort_id=fort_id, minted_minute=NOW, state="accused")
je._set_case(conn, _case_id, deed_id=_b_did)
je.add_findings(conn, _case_id, [{"k": "item", "c": [A], "r": "it_1", "by": O1, "d": NOW // 1440}])

_L_o1 = {A: ROOM, O1: ROOM, B: ROOM2, C: ROOM2, D: ROOM2, O2: ROOM2, pid: ROOM2}
ie._notes.pop(A, None)
_off_o1 = ie._bribe_offers(conn, mA, ROSTER, _L_o1, pid, NOW)

def _find_win_t(target_cid, loc_map):
    for k in range(1, 300):
        t = NOW + 15 * k
        o = ie._bribe_offers(conn, mA, ROSTER, loc_map, pid, t)
        if not o["choices"]:
            continue
        r = rows("MATCH (c:Character {id: $id}) RETURN c.name, coalesce(c.gold,0), c.visible_traits, c.hidden_traits, c.roles",
                 {"id": target_cid})[0]
        res = ch.roll_challenge(
            conn, {"id": A, "name": A_n, "gold": 300},
            {"id": target_cid, "name": r[0], "gold": int(r[1]),
             "visible_traits": list(r[2] or []), "hidden_traits": list(r[3] or []), "roles": list(r[4] or [])},
            "bribery", (ch.attempt_verdict("bribery", o["stake"]) or {}).get("tier") or "hard",
            ctx={"now_abs": t, "salt": o["key"], "bribe_amount": o["amount"], "apply": False})
        if res.get("band") in ("success", "partial_success"):
            return t
    return None

_t_win1 = _find_win_t(O1, _L_o1)
_ap_o1 = ie._execute_bribe(conn, fort_id, {"cid": A, "name": A_n, "age": 28, "dob": ADULT_DOB},
                           {"intent": "bribe"}, "bribe", _L_o1, pid, [], _t_win1)
_c_after = je.case_of(conn, _case_id) or {}
_det_after = _c_after.get("detail_obj") or {}
_comp = rows("MATCH (o:Character {id: $o})-[r:INVOLVED_IN]->(d:Deed) "
             "WHERE r.role = 'actor' AND d.kind = 'complicity' RETURN d.id, d.facts", {"o": O1})
check("5a corruptible non-accuser officer bribe buries finding, stamps bribed_officer (NOT cover_lead), mints secret complicity",
      _ap_o1 == "bribe:taken"
      and not any(A in (f.get("c") or ()) for f in (_det_after.get("found") or ()))
      and (_det_after.get("bribed_officer") or {}).get("by") == O1
      and (_det_after.get("bribed_officer") or {}).get("suppressed") is True
      and int((_det_after.get("bribed_officer") or {}).get("stalled_until_day") or 0) > NOW // 1440
      and "cover_lead" not in _det_after
      and "bribed_officer" in je.INQUIRY_KEEP
      and bool(_comp) and "bribery" in (_comp[-1][1] or ""),
      f"ap={_ap_o1} det={_det_after} comp={_comp}")

# 5a2 (Blocker #6): officer_missions honors bribed_officer (bends clues for briber, stalls inquiry until stalled_until_day,
# never mints false complicity on lord)
from db import officer_missions as _om_ib
_fake_clues = [{"k": "witness", "c": [A], "r": B, "direct": True}, {"k": "item", "c": [A, pid], "r": "it_1", "direct": False}]
_kept_b, _is_bent = _om_ib._inq_bend(conn, {"id": "m_ib_1", "officer_cid": O1}, _b_did, _fake_clues, [A], O1, pid, case=_c_after)
_lord_comp_b = rows("MATCH (p:Character {id: $p})-[r:INVOLVED_IN]->(d:Deed) WHERE r.role = 'actor' AND d.kind = 'complicity' RETURN d.id", {"p": pid})
_stall_d = int((_det_after.get("bribed_officer") or {}).get("stalled_until_day") or 0)
_st_inq = fe._load_state(conn)
_m_stall = {"id": "m_ib_stall", "kind": "inquire", "owner_pid": pid, "officer_cid": O1, "case_id": _case_id,
            "state": "running", "due_day": _stall_d - 3, "start_day": NOW // 1440}
conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $p", {"c": O1, "p": pid})
conn.execute("MATCH (k:CaseNode {id: $id}) SET k.state = 'inquiry'", {"id": _case_id})
_st_inq["missions"] = [_m_stall]
_om_ib.daily_step(conn, _st_inq, _stall_d - 2)
conn.execute("MATCH (k:CaseNode {id: $id}) SET k.state = 'accused'", {"id": _case_id})
conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = ''", {"c": O1})
check("5a2 _inq_bend protects briber (not lord) & daily_step stalls bribed officer's inquiry until stalled_until_day",
      _is_bent is True and not any(A in (c.get("c") or ()) for c in _kept_b)
      and any(pid in (c.get("c") or ()) for c in _kept_b)
      and not _lord_comp_b
      and _m_stall["state"] == "running" and int(_m_stall["due_day"]) >= _stall_d,
      f"kept={_kept_b} bent={_is_bent} m={_m_stall}")

# Honest officer ALWAYS refuses even in a winning roll bucket and records bribery
_L_o2 = {A: ROOM, O2: ROOM, B: ROOM2, C: ROOM2, D: ROOM2, O1: ROOM2, pid: ROOM2}
ie._notes.pop(A, None)
set_char(A, vis=["Deceitful"], gold=300)
_b_before = len(rows("MATCH (a:Character {id: $a})-[r:INVOLVED_IN]->(d:Deed) "
                     "WHERE r.role = 'actor' AND d.kind = 'bribery' RETURN d.id", {"a": A}))
_t_win2 = _find_win_t(O2, _L_o2) or (NOW + 15)
_ap_o2 = ie._execute_bribe(conn, fort_id, {"cid": A, "name": A_n, "age": 28, "dob": ADULT_DOB},
                           {"intent": "bribe"}, "bribe", _L_o2, pid, [], _t_win2)
_b_after = len(rows("MATCH (a:Character {id: $a})-[r:INVOLVED_IN]->(d:Deed) "
                    "WHERE r.role = 'actor' AND d.kind = 'bribery' RETURN d.id", {"a": A}))
_g_o2 = int(rows("MATCH (c:Character {id: $id}) RETURN coalesce(c.gold,0)", {"id": O2})[0][0])
check("5b Honest officer refuses bribe unconditionally, moves 0 coin, records bribery deed",
      _ap_o2 == "bribe:refused" and _g_o2 == 40 and _b_after == _b_before + 1,
      f"ap={_ap_o2} g={_g_o2} deeds={_b_before}->{_b_after}")

# 5c. Render bullets & IDLE_BODY_AND_HEART cleanup
_tail_all = "\n".join(ir._tail({
    "age": 30, "stress": 20, "outlook": 50,
    "crime_choices": ["steal", "strike", "pick_lock"],
    "crime_marks": {"steal": [{"cid": B, "name": B_n}], "strike": [{"cid": C, "name": C_n}],
                    "pick_lock": ROOM2, "pick_lock_name": "Solar"},
    "door_offer": {"choices": ["enter_uninvited", "listen_at_door"], "room_name": "Solar"},
    "bribe_offer": {"choices": ["bribe"], "bribee": {"cid": O1, "name": O1_n},
                    "matter": "the theft", "severity": 2, "amount": 32, "kind": "witness"},
    "gossip_offers": [{"listener_cid": B, "listener_name": B_n, "deed_id": _did_pub,
                       "line": f"{D_n} struck {C_n}"}],
}, "", "", ""))
check("5c idle_render bullets accurately state marks, court=moot/shire, steel lethality, fight risk, iron lock, housebreaking, non-criminal listen, bribe pence",
      f"marks: {B_n}" in _tail_all and "fight" in _tail_all and "moot or shire" in _tail_all
      and f"quarries: {C_n}" in _tail_all and "maim or kill" in _tail_all
      and "iron lock to the Solar" in _tail_all and "housebreaking" in _tail_all and "rattle" in _tail_all
      and "not a court crime" in _tail_all
      and f"press coin on {O1_n} (32 pence)" in _tail_all and "press the wrong at once" in _tail_all
      and "bribery crime" in _tail_all and "hearsay" in _tail_all,
      _tail_all)
check("5d IDLE_BODY_AND_HEART drops retired Sims bars & confront_person drops 'Costs ease'",
      all(bad not in ie.IDLE_BODY_AND_HEART for bad in (
          "sleeplessness collapses", "loneliness sours", "boredom frays", "idleness shames", "purpose", "amusement"))
      and "Costs ease" not in ie.IDLE_STATIC_RULES and "raises strain" in ie.IDLE_STATIC_RULES,
      ie.IDLE_BODY_AND_HEART)

# ===========================================================================
# 6. Summons & Paternity JSON reliability, resolve:null log spam, travelling_roster
# ===========================================================================
class _CapClient:
    def __init__(self, content, reasoning=""):
        self.calls = []
        outer = self
        class _C:
            def create(self, **kw):
                outer.calls.append(kw)
                msg = type("M", (), {"content": content, "reasoning_content": reasoning})()
                return type("R", (), {"choices": [type("Ch", (), {"message": msg})()]})()
        self.chat = type("Chat", (), {"completions": _C()})()

_c_sum = _CapClient("", reasoning='Thinking...\n```json\n{"reasoning": "duty", "accept": true, "line": "I come."}\n```')
_sum_res = ie._decide_summons_llm(_c_sum, {
    "name": A_n, "personality": "steady", "traits": [],
    "summons": {"kind": "summons", "principal_name": pname, "line": "Come."},
    "relations": {"opinion": 20, "trust": 10, "fear": 5}})
check("6a _decide_summons_llm uses thinking_budget=0, max_tokens=350, extract_json_block + reasoning_content fallback",
      _c_sum.calls[0]["max_tokens"] == 350
      and (_c_sum.calls[0].get("extra_body") or {}).get("thinking_budget_tokens") == 0
      and _sum_res["accept"] is True and _sum_res["line"] == "I come.",
      f"call={_c_sum.calls[0]} res={_sum_res}")

_c_pat = _CapClient(None, reasoning='Weighing it: {"choice": "told", "why": "honor"}')
_pat_res = ie._decide_paternity_llm(_c_pat, A, {"kind": "tell_husband", "name": A_n}, "Tell or keep?")
check("6b _decide_paternity_llm uses thinking_budget=0, max_tokens=250, extract_json_block + reasoning_content fallback",
      _c_pat.calls[0]["max_tokens"] == 250
      and (_c_pat.calls[0].get("extra_body") or {}).get("thinking_budget_tokens") == 0
      and _pat_res == "told",
      f"call={_c_pat.calls[0]} res={_pat_res}")

# 6c. resolve: null prints no log spam; missing resolve key logs
_buf_null, _buf_miss = io.StringIO(), io.StringIO()
with contextlib.redirect_stdout(_buf_null):
    ie._decide_llm(_CapClient(json.dumps({"intent": "brood", "target": None, "resolve": None})),
                   dict(snap1, letter=None))
with contextlib.redirect_stdout(_buf_miss):
    ie._decide_llm(_CapClient(json.dumps({"intent": "brood", "target": None})),
                   dict(snap1, letter=None))
check("6c explicit resolve:null avoids 'no resolve in' spam; missing resolve key still logs",
      "no resolve in" not in _buf_null.getvalue() and "no resolve in" in _buf_miss.getvalue(),
      f"null={_buf_null.getvalue()!r} miss={_buf_miss.getvalue()!r}")

# 6d. travelling_roster covers start_errand, knight_patrol, and veiled Spymaster rides
set_char(O2, roles=["Spymaster"])
_other_forts = rows("MATCH (l:LocationNode) WHERE l.type = 'Fortification' AND l.id <> $f "
                    "RETURN l.id, l.name ORDER BY l.id LIMIT 1", {"f": fort_id})
_dest_f, _dest_fn = (_other_forts[0][0], _other_forts[0][1]) if _other_forts else (ROOM2, "Wychhope")
_orig_j = rows("MATCH (g:GameState) RETURN coalesce(g.journeys, '[]')")[0][0]
_orig_st = fe._load_state(conn)
try:
    st_t = dict(_orig_st)
    st_t["missions"] = [
        {"id": "m_insp_1", "kind": "inspect_county", "officer_cid": B, "home_fort": fort_id,
         "dest_fort": _dest_f, "state": "running", "travel": True, "home_day": TODAY.toordinal() + 3},
        {"id": "m_spy_1", "kind": "covert_outing", "officer_cid": O2, "home_fort": fort_id,
         "dest_fort": _dest_f, "state": "running", "travel": True, "public": False, "home_day": TODAY.toordinal() + 2},
    ]
    fe._save_state(conn, st_t)
    _test_js = [
        {"v": 2, "kind": "npc_visit", "char_id": B, "char_name": B_n, "from": fort_id, "to": _dest_f,
         "mission_id": "m_insp_1", "public": False, "itinerary": [{}, {}, {}], "leg_index": 1,
         "visit": {"home": fort_id, "dest": _dest_f, "leader": B, "name": B_n, "mission_id": "m_insp_1"}},
        {"v": 2, "kind": "knight_patrol", "char_id": C, "char_name": C_n, "from": fort_id, "to": fort_id,
         "home_fort": fort_id, "waypoint_names": ["Wychhope", "Aldbury"], "itinerary": [{}, {}], "leg_index": 0,
         "party": {"leader": C, "companions": [SQ]}},
        {"v": 2, "kind": "npc_visit", "char_id": O2, "char_name": O2_n, "from": fort_id, "to": _dest_f,
         "mission_id": "m_spy_1", "public": False, "itinerary": [{}, {}], "leg_index": 0,
         "visit": {"home": fort_id, "dest": _dest_f, "leader": O2, "name": O2_n, "mission_id": "m_spy_1"}},
    ]
    conn.execute("MATCH (g:GameState) SET g.journeys = $j", {"j": json.dumps(_test_js)})
    _tr = {x["cid"]: x for x in ie.travelling_roster(conn, fort_id)}
    check("6d travelling_roster includes start_errand (dest+ETA), knight_patrol (+squire), and veils Spymaster ride",
          B in _tr and not _tr[B]["veiled"] and _dest_fn in _tr[B]["back_in"] and "day" in _tr[B]["back_in"]
          and C in _tr and "on patrol" in _tr[C]["back_in"] and "Wychhope" in _tr[C]["back_in"]
          and SQ in _tr and "on patrol" in _tr[SQ]["back_in"]
          and O2 in _tr and _tr[O2]["veiled"] is True and _tr[O2]["back_in"] == "out on business"
          and _dest_fn not in _tr[O2]["back_in"] and _tr[O2]["dest"] == "",
          str(_tr))
    _af = "\n".join(ir._away_far({"away_lines": list(_tr.values())}))
    check("6e idle_render._away_far displays official rides with dest+ETA and veils Spymaster as 'out on business'",
          _dest_fn in _af and "on patrol" in _af and f"- {O2_n}; out on business." in _af, _af)
finally:
    conn.execute("MATCH (g:GameState) SET g.journeys = $j", {"j": _orig_j})
    fe._save_state(conn, _orig_st)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    for f in FAILED:
        print("  FAILED:", f)
    sys.exit(1)
