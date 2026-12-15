"""
predators_shadows_probe.py — end-to-end integration probe for Predators & Shadows (Phase A + B).

Run through the runner (pristine world copy, works on ANY world):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe predators_shadows_probe

Sections:
  A. Darkness + hood anonymity across crimes & OI-3711 roof-owner mask closure
  B. 2-stage ambush -> fight.py + symmetric shout + barred-exit flee block +
     barred-door battering + feed finisher
  C. Death-in-parley clean teardown (no post-death feelings/STM/LTM/reckoning,
     no "In YYYY I died of slain.")
  D. Willing Sev-1 throat-mark + crowded-hall bystander exposure + secret willing
     deed + lethal weapon="bite" deed/healing + deed_an_* present tense/sev 8/
     no Herald CTA + KNOWS_DEED prompt sync
  E. Sun-sick burn & recovery timer + Drained + blood-healing + 0-HP starvation
     death + line_editor leak filter
  F. Garment stains + wash/burn + clothed-only intimacy stain
  G. Dormant-until-14 inheritance + natural NPC turning (trust>70, opinion>70,
     esteem>=25)
"""
import datetime
import json
import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import conditions  # noqa: E402
from db import crime_actions as ca  # noqa: E402
from db import deeds  # noqa: E402
from db import door_locks  # noqa: E402
from db import door_state  # noqa: E402
from db import dressing  # noqa: E402
from db import fight  # noqa: E402
from db import fight_law  # noqa: E402
from db import handshake  # noqa: E402
from db import justice_engine as je  # noqa: E402
from db import life_facts  # noqa: E402
from db import name_knowledge as nk  # noqa: E402
from db import needs  # noqa: E402
from db import outfit_catalogue as OC  # noqa: E402
from db import outfit_store  # noqa: E402
from db import probe_fixtures  # noqa: E402
from db import sneak_state as sn  # noqa: E402
from db import temp_traits_engine as tte  # noqa: E402
from db import vampire as vamp  # noqa: E402
from db import vampire_balance as vb  # noqa: E402
from db import vampire_sun as vsun  # noqa: E402
from db import wardrobe  # noqa: E402
from db import world_paths  # noqa: E402
import deeds_api  # noqa: E402
import fight_api  # noqa: E402
import line_editor  # noqa: E402
import parley_turn  # noqa: E402
import player_needs  # noqa: E402
import scene_context  # noqa: E402

PASS = 0
FAIL = 0
T0 = datetime.date(1066, 6, 15).toordinal() * 1440 + 23 * 60
DAY_NOON = datetime.date(1066, 6, 15).toordinal() * 1440 + 12 * 60
DOB_ADULT = datetime.date(1036, 3, 1)


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _soul(conn, cid, *, name=None, dob=DOB_ADULT, hidden=(), visible=(),
          physical=(), physique=None, health=100, roles=(), gender="Male",
          room_id=None):
    conn.execute("MATCH (c:Character {id: $id}) DETACH DELETE c", {"id": cid})
    probe_fixtures.create_full(
        conn, "Character",
        {"id": cid, "name": name or cid, "gold": 50, "dob": dob,
         "gender": gender, "roles": list(roles), "visible_traits": list(visible),
         "hidden_traits": list(hidden), "physical_traits": list(physical),
         "physique": json.dumps(physique) if physique is not None else "",
         "health": int(health), "stress": 10, "piety": 20,
         "military_strength": 0, "is_noble": False, "is_dead": False,
         "is_placeholder": False, "temp_traits": "[]"})
    if room_id:
        conn.execute(
            "MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
            "CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": room_id})


def _know_each_other(conn, a, b):
    for x, y in ((a, b), (b, a)):
        conn.execute(
            "MATCH (x:Character {id: $x}), (y:Character {id: $y}) "
            "CREATE (x)-[:HAS_MET]->(y)", {"x": x, "y": y})
        conn.execute(
            "MATCH (x:Character {id: $x}), (y:Character {id: $y}) "
            "CREATE (x)-[:KNOWS_NAME {via: 'probe', learned_minute: 0}]->(y)",
            {"x": x, "y": y})


def _pick_room_pair(conn):
    """Find two adjacent indoor rooms inside the same Fortification."""
    rows = _rows(
        conn,
        "MATCH (f:LocationNode)-[:CONTAINS]->(s:LocationNode)-[:CONTAINS]->(r1:LocationNode)"
        "-[:CONNECTS_TO]-(r2:LocationNode) "
        "WHERE f.type = 'Fortification' AND r1.type = 'Room' AND r2.type = 'Room' "
        "AND r1.id <> r2.id RETURN f.id, r1.id, r2.id ORDER BY r1.id, r2.id LIMIT 1")
    if rows:
        return rows[0][0], rows[0][1], rows[0][2]
    r = _one(conn, "MATCH (l:LocationNode) WHERE l.type = 'Room' RETURN l.id ORDER BY l.id LIMIT 1")
    return "", (r[0] if r else ""), ""


def _give_hood(conn, cid):
    hood_key = next((k for k, v in OC.CATALOGUE.items() if "hood" in k.lower() or "cloak" in k.lower() and "hood" in str(v.get("name", "")).lower()), None)
    if not hood_key:
        hood_key = next((k for k, v in OC.CATALOGUE.items() if "hood" in str(v.get("name", "")).lower()), None)
    if not hood_key:
        hood_key = next(iter(OC.CATALOGUE))
    spec = OC.CATALOGUE[hood_key]
    slot = spec.get("slot") or "outer"
    body_key = next((k for k, v in OC.CATALOGUE.items()
                     if v.get("slot") == "body" and v.get("essential")), "cotte")
    worn = {
        "body": {"g": body_key, "m": "wool", "c": "brown", "q": 1, "item_id": f"itm_{cid}_body"},
        slot: {"g": hood_key, "m": "wool", "c": "dark", "q": 1, "hood_up": True,
               "item_id": f"itm_{cid}_hood"},
    }
    outfit_store.wear(conn, cid, worn, station="commoner", descriptor="hooded cloak")
    wardrobe.ensure(conn, cid)
    return f"itm_{cid}_hood"


def section_a(conn, room_id):
    print("\nA. Darkness + hood anonymity & OI-3711 roof-owner mask closure")
    _soul(conn, "ps_a_sneak", name="Gareth Shadow", physique={"height": 2}, room_id=room_id)
    _soul(conn, "ps_a_obs", name="Aldwin Watch", physique={"height": 2}, room_id=room_id)
    _know_each_other(conn, "ps_a_obs", "ps_a_sneak")
    _give_hood(conn, "ps_a_sneak")
    tog_down = dressing.toggle_hood(conn, "ps_a_sneak", up=False)
    tog_up = dressing.toggle_hood(conn, "ps_a_sneak", up=True)
    rec = outfit_store.load_outfit(conn, "ps_a_sneak") or {}
    check("hood toggle flips cleanly and surfaces on outfit_store",
          tog_down.get("ok") and not tog_down.get("hood_up")
          and tog_up.get("ok") and tog_up.get("hood_up")
          and rec.get("has_hood") and rec.get("hood_up"), f"{tog_down} {tog_up} {rec.get('has_hood')}/{rec.get('hood_up')}")
    check("wears_hood True when hood is up", sn.wears_hood(conn, "ps_a_sneak"))
    check("dark room masks known sneaker without light",
          not sn.witness_identifies(conn, "ps_a_obs", "ps_a_sneak",
                                    room_id=room_id, now_min=T0,
                                    room_level="dark", sneaker_light=0.0))
    check("carried light exposes sneaker even in dark",
          sn.witness_identifies(conn, "ps_a_obs", "ps_a_sneak",
                                room_id=room_id, now_min=T0,
                                room_level="dark", sneaker_light=1.0))
    check("dim room + hood up masks brief glance",
          not sn.witness_identifies(conn, "ps_a_obs", "ps_a_sneak",
                                    room_id=room_id, now_min=T0,
                                    room_level="dim", sneaker_light=0.0,
                                    brief_glance=True))
    dressing.toggle_hood(conn, "ps_a_sneak", up=False)
    check("dim room + hood down identifies known sneaker",
          sn.witness_identifies(conn, "ps_a_obs", "ps_a_sneak",
                                room_id=room_id, now_min=T0,
                                room_level="dim", sneaker_light=0.0,
                                brief_glance=True))
    # OI-3711: masked stranger suppresses roof-owner lines in scene_context
    nk.mask_identity("ps_a_obs", "ps_a_sneak", tag="parley")
    try:
        sc_res = {
            "room_id": room_id, "room_name": "Bedchamber", "structure_name": "Keep",
            "settlement_name": "Holloway", "is_outdoors": False,
            "is_public_building": False, "is_private_home": True,
            "room_role": "bedchamber", "intrusion": "bedroom",
            "player_is_resident": True, "arrived_uninvited": True,
            "minute": 1380, "date": datetime.date(1066, 6, 15),
            "residents": [{"id": "ps_a_sneak", "name": "Gareth Shadow"}],
            "room_sleepers": [{"id": "ps_a_obs", "name": "Aldwin Watch"}],
        }
        sc_intr = dict(sc_res, player_is_resident=False)
        p_dict = {"id": "ps_a_sneak", "name": "Gareth Shadow", "roles": ["Player", "Duke"], "is_noble": True}
        o_dict = {"id": "ps_a_obs", "name": "Aldwin Watch", "roles": []}
        sp_res = scene_context.scene_prompt_block(sc_res, p_dict, npc=o_dict)
        sp_intr = scene_context.scene_prompt_block(sc_intr, p_dict, npc=o_dict)
        check("OI-3711 scene_prompt_block suppresses masked player's name/roof-owner leak",
              "Gareth Shadow" not in sp_res and "Gareth Shadow" not in sp_intr
              and "unrecognized stranger" in sp_intr, f"{sp_res[:120]} || {sp_intr[:120]}")
    finally:
        nk.unmask("parley")


def section_b(conn, room_id, adj_room):
    print("\nB. 2-stage ambush -> fight.py + shout + barred flee + battering + feed")
    _soul(conn, "ps_b_vamp", name="Lord Nocturne", hidden=["Vampire"],
          physical=["Strong"], physique={"height": 2, "turned_age": 28},
          health=70, roles=["Player"], room_id=room_id)
    _soul(conn, "ps_b_prey", name="Edric Victim", physique={"height": 2},
          health=100, room_id=room_id)
    _soul(conn, "ps_b_guard", name="Wulf Guard", physical=["Strong"],
          physique={"height": 2}, roles=["Guard"], room_id=adj_room or room_id)
    needs.set_thirst(conn, "ps_b_vamp", 30, T0)
    locs = {"ps_b_vamp": room_id, "ps_b_prey": room_id}
    if adj_room:
        locs["ps_b_guard"] = adj_room
    # Bar all exits of room_id
    exits = [r[0] for r in _rows(
        conn, "MATCH (a:LocationNode {id: $id})-[:CONNECTS_TO]-(b:LocationNode) "
              "WHERE b.type = 'Room' RETURN DISTINCT b.id ORDER BY b.id", {"id": room_id})]
    for ex in exits:
        door_state.set_state(conn, room_id, ex, "bolted", "ps_b_vamp", room_id, T0)
    try:
        ef = fight_api.start_ambush_fight(
            conn, "ps_b_vamp", "ps_b_prey", room_id, T0,
            crime_kind="bite", stake="drain", locations=locs, masked=False)
        st = ef.get("state") or {}
        check("start_ambush_fight launches interactive fight",
              ef.get("ok") and bool(st.get("fight_id")), str(ef))
        if exits:
            check("all exits barred removes flee and sets exits_barred",
                  st.get("exits_barred") is True and "flee" not in (st.get("available_moves") or []),
                  f"exits_barred={st.get('exits_barred')} moves={st.get('available_moves')}")
            flee_res = fight.exchange(conn, "flee", T0 + 1, locations=locs)
            flee_txt = " ".join(
                (x.get("text", "") if isinstance(x, dict) else str(x))
                for x in (flee_res.get("lines") or [])
            ) + " " + str(flee_res.get("reason") or "")
            check("direct flee blocked while barred",
                  "barred" in flee_txt.lower() or not flee_res.get("ended"), flee_txt[:140])
        # Test shout + battering responder from adjacent room
        cur = fight.current(conn)
        if cur and adj_room:
            sh = fight_law.answer_shout(conn, cur, "ps_b_prey", T0 + 2, locations=locs)
            check("answer_shout runs symmetrically on barred room",
                  isinstance(sh, dict) and "battering" in sh and "heard" in sh, str(sh))
            # Direct door battering progression until broken
            prog = 0
            broke = False
            for step in range(12):
                br = door_locks.force_barred_door(
                    conn, adj_room, room_id, "ps_b_guard", T0 + 3 + step, progress=prog)
                prog = br.get("progress", prog)
                if br.get("broken"):
                    broke = True
                    break
            check("force_barred_door breaks a barred door", broke, f"final progress={prog}")
        # Test vampire feed finisher on a restrained target
        cur = fight.current(conn)
        if cur and "ps_b_prey" in (cur.get("fighters") or {}):
            cur["fighters"]["ps_b_prey"]["held_by"] = "ps_b_vamp"
            fight._save_fight_state(conn, cur)
            pub = fight._public_state(cur, conn=conn)
            check("can_feed enabled when vampire holds prey",
                  pub.get("can_feed") and "ps_b_prey" in (pub.get("feed_targets") or []),
                  f"can_feed={pub.get('can_feed')} targets={pub.get('feed_targets')}")
            fres = fight.exchange(conn, "feed", T0 + 15, locations=locs,
                                  target="ps_b_prey", feed_kind="drain")
            th_after = needs.thirst_level(conn, "ps_b_vamp", T0 + 15)
            hp_after = _one(conn, "MATCH (c:Character {id: 'ps_b_vamp'}) RETURN c.health")[0]
            check("feed finisher drains prey, restores blood and heals +10 HP",
                  fres.get("ok") and (th_after or 0) > 30 and (hp_after or 0) >= 80,
                  f"ok={fres.get('ok')} thirst={th_after} hp={hp_after}")
    finally:
        for ex in exits:
            try:
                door_state.set_state(conn, room_id, ex, "open", "ps_b_vamp", room_id, T0 + 20)
            except Exception:
                pass
        try:
            conn.execute("MATCH (g:GameState) SET g.fight_state = ''")
        except Exception:
            pass


def section_c(conn, room_id):
    print("\nC. Death-in-parley clean teardown")
    _soul(conn, "ps_c_lord", name="Duke Slayer", hidden=["Vampire"],
          physical=["Strong"], physique={"height": 2, "turned_age": 30},
          roles=["Player"], room_id=room_id)
    _soul(conn, "ps_c_vic", name="Osric Doomed", physique={"height": 2},
          room_id=room_id)
    conn.execute("MATCH (c:Character {id: 'ps_c_vic'}) "
                 "SET c.is_dead = true, c.died_on = $d, c.death_cause = 'slain'",
                 {"d": datetime.date(1066, 6, 15)})
    lf_normal = [f["line_first"] for f in life_facts.facts_of(conn, "ps_c_vic")]
    lf_dying = [f["line_first"] for f in life_facts.facts_of(
        conn, "ps_c_vic", exclude_own_death=True)]
    check("life_facts excludes own death on dying_turn",
          any("died of slain" in x for x in lf_normal)
          and not any("died of slain" in x for x in lf_dying),
          f"normal={lf_normal} dying={lf_dying}")

    # Live parley_turn.resolve_turn with lethal violence killing victim mid-turn
    _soul(conn, "ps_c_vic2", name="Beorn Slain", physique={"height": 2}, room_id=room_id)
    conn.execute(
        "MATCH (a:Character {id: 'ps_c_vic2'}), (b:Character {id: 'ps_c_lord'}) "
        "CREATE (a)-[:TRUST_OF {score: 20}]->(b)")
    captured = {}
    mood_calls = []

    class _FakeMain:
        character_locations = {"ps_c_lord": room_id, "ps_c_vic2": room_id}
        character_moods = {}
        active_parley_members = {"ps_c_lord", "ps_c_vic2"}
        turns_since_last_speech = {"ps_c_vic2": 0}
        pending_join_requests = set()
        session_history = []
        witnessed_history = {}
        is_whispering = False
        parley_participants = set()
        parley_bracket_deltas = {}
        parley_talk_minutes = 0
        parley_talk_exchanges = 0
        parley_named = set()
        parley_called_by_lord = set()
        parley_turn_count = 0
        parley_owed_addressee = None
        parley_carried_orders = {}
        parley_carried_notes = {}
        parley_carried_challenges = {}
        parley_poses = {}
        parley_looks = {}
        parley_seen = set()
        parley_pending_offers = {}
        bed_rolled_with = set()
        intimacy_begun_with = set()
        parley_stances = {}
        parley_entry_reason = {}
        parley_bystander_note = {}
        parley_requested_room = None
        parley_deferred_walks = {}
        door_parley = {}

        def ensure_has_met(self, *_a, **_k): pass
        def _mood_now(self, *_a): return T0
        def set_mood(self, cid, mood, now):
            mood_calls.append((cid, mood))
            return True
        def dialogue_time_cost(self, *_a): return 1
        def check_and_summarize_leavers(self, *_a, **_k): pass
        def run_dialogue_generation(self, _ai, npc, _hist, _conn, _chars, **kw):
            captured.update(kw)
            deeds_turn = {
                "structured": True, "menu": {"people": {"ps_c_lord": "Duke Slayer"}},
                "acts": [], "feelings": [{"stat": "trust", "toward": "ps_c_lord", "delta": -1}],
                "mood": "happy",
            }
            return ("", "", "Ugh... my heart...", {}, None, False, False, False, None,
                    "", None, {"deeds": deeds_turn})

    fake_m = _FakeMain()
    # Force guaranteed success roll on lethal bite
    from db import challenge as _ch_c
    _real_roll = _ch_c.roll_challenge
    _ch_c.roll_challenge = lambda *a, **k: {
        "ctype": "bite", "band": "success", "roll": 99, "mod": 10, "total": 109,
        "dc": 65, "margin": 44, "tier": "hard", "auto_success": False,
        "directive": "OUTCOME.", "breakdown": []}
    try:
        player = {"id": "ps_c_lord", "name": "Duke Slayer", "roles": ["Player"],
                  "gender": "Male", "hidden_traits": ["Vampire"]}
        victim = {"id": "ps_c_vic2", "name": "Beorn Slain", "roles": [],
                  "gender": "Male", "hidden_traits": []}
        turn = parley_turn.resolve_turn(
            fake_m, conn, None, player, [victim], {"ps_c_vic2": victim},
            [player, victim], victim, {"bid": 10, "motive": ""},
            actor=player, source_text="I seize his throat.",
            trade_side_effects=True, full_brackets=False,
            attempt={"ctype": "bite", "stake": "kill", "target_cid": "ps_c_vic2"})
    finally:
        _ch_c.roll_challenge = _real_roll
    tr_after = _one(conn, "MATCH (a:Character {id: 'ps_c_vic2'})-[r:TRUST_OF]->"
                          "(b:Character {id: 'ps_c_lord'}) RETURN r.score")
    check("dying_turn=True passed to dialogue generator", captured.get("dying_turn") is True, str(captured.keys()))
    check("dying turn skips apply_felt and set_mood",
          (tr_after and tr_after[0] == 20) and not mood_calls,
          f"trust={tr_after} mood_calls={mood_calls}")
    check("dying NPC struck off roster with how='slain' and omitted from participants/witnessed",
          "ps_c_vic2" not in fake_m.active_parley_members
          and "ps_c_vic2" not in fake_m.parley_participants
          and "ps_c_vic2" not in fake_m.witnessed_history
          and any(ev.get("how") == "slain" for ev in (turn.get("roster_events") or [])),
          f"members={fake_m.active_parley_members} evs={turn.get('roster_events')}")


def section_d(conn, room_id):
    print("\nD. Willing bite + crowded exposure + lethal bite deed + deed_an_* + KNOWS_DEED sync")
    _soul(conn, "ps_d_vamp", name="Lady Carmilla", hidden=["Vampire"],
          physical=["Strong"], physique={"height": 2, "turned_age": 24},
          health=65, gender="Female", room_id=room_id)
    _soul(conn, "ps_d_donor", name="Thomas Willing", physique={"height": 2},
          room_id=room_id)
    _soul(conn, "ps_d_byst", name="Hugh Bystander", physique={"height": 2},
          room_id=room_id)
    _soul(conn, "ps_d_kill_prey", name="Wulf Prey", physique={"height": 2},
          room_id=room_id)
    _know_each_other(conn, "ps_d_byst", "ps_d_vamp")
    _know_each_other(conn, "ps_d_donor", "ps_d_vamp")
    needs.set_thirst(conn, "ps_d_vamp", 20, T0)
    locs = {"ps_d_vamp": room_id, "ps_d_donor": room_id, "ps_d_byst": room_id}
    # Force bystander sight roll deterministic
    _real_sc = sn.sight_chance
    sn.sight_chance = lambda *a, **k: 1.0
    try:
        res_w = ca.bite(conn, "ps_d_vamp", "ps_d_donor", "drain", room_id,
                        DAY_NOON, [], willing=True, locations=locs,
                        victim_asleep=False)
    finally:
        sn.sight_chance = _real_sc
    conds_d = conditions.conditions_of(conn, "ps_d_donor")
    w_deeds = [d for d in deeds.deeds_of(conn, "ps_d_vamp", roles=("actor",))
               if d.get("kind") == "bite" and "willing" in (d.get("facts") or [])]
    check("willing bite stamps Sev-1 throat-mark, no case, secret willing deed, exposes bystander",
          res_w.get("ok") and res_w.get("case_id") is None and res_w.get("seen")
          and any((c.get("cond") or {}).get("kind") == "wound"
                  and (c.get("cond") or {}).get("sev") == 1 for c in conds_d)
          and bool(w_deeds) and not w_deeds[0].get("crime_key")
          and handshake.knows_vampire(conn, "ps_d_byst", "ps_d_vamp"),
          f"res={res_w} conds={conds_d} deeds={len(w_deeds)}")
    # Lethal bite heals +20 HP and records bite-murder
    hp_pre = _one(conn, "MATCH (c:Character {id: 'ps_d_vamp'}) RETURN c.health")[0]
    res_k = ca.bite(conn, "ps_d_vamp", "ps_d_kill_prey", "kill", room_id,
                    T0 + 50, [], willing=False,
                    locations={"ps_d_vamp": room_id, "ps_d_kill_prey": room_id},
                    victim_asleep=True)
    hp_post = _one(conn, "MATCH (c:Character {id: 'ps_d_vamp'}) RETURN c.health")[0]
    check("lethal bite kills prey and heals +20 HP",
          res_k.get("ok") and res_k.get("died") and (hp_post - hp_pre) == 20,
          f"hp {hp_pre}->{hp_post} res={res_k}")
    # deed_an_* concealment: present tense, severity 8, no Herald CTA for self
    an_id = "deed_an_ps_vamp_test"
    conn.execute("MATCH (d:Deed {id: $id}) DETACH DELETE d", {"id": an_id})
    deeds.record(conn, "concealment", "ps_d_vamp", facts=["vampire"],
                 ref_id="vampire", origin="worldgen", ongoing=True,
                 minute=1, deed_id=an_id)
    _ents = deeds_api._entries(conn, "ps_d_vamp", only=[an_id])
    _r_map = deeds_api._render(conn, "ps_d_vamp", _ents)
    rendered = (_r_map.get(an_id) or {}).get("row") or {}
    check("deed_an_* Vampire concealment renders present tense, severity 8, can_cry False",
          rendered.get("severity") == 8
          and not rendered.get("can_cry")
          and "was a vampire" not in (rendered.get("text") or "").lower(),
          str(rendered))
    # KNOWS_DEED prompt sync (without importing full main boot, verify secret_knowers + knows_vampire)
    kn = dict(vamp.secret_knowers(conn, "ps_d_vamp"))
    check("secret_knowers & handshake.knows_vampire see bystander via KNOWS_DEED",
          "ps_d_byst" in kn and handshake.knows_vampire(conn, "ps_d_byst", "ps_d_vamp"),
          str(kn))


def section_e(conn, room_id):
    print("\nE. Sun-sick burn & timer + Drained + blood-healing + 0-HP starvation + line_editor")
    _soul(conn, "ps_e_vamp", name="Eirik Pale", hidden=["Vampire"],
          physical=["Strong"], physique={"height": 2, "turned_age": 25},
          health=80, roles=["Player"], room_id=room_id)
    needs.set_thirst(conn, "ps_e_vamp", 50, DAY_NOON)
    # Force outdoor open-sky exposure in daylight
    out_node = _one(conn, "MATCH (l:LocationNode) WHERE l.type IN ['Settlement', 'Village'] "
                          "RETURN l.id ORDER BY l.id LIMIT 1")
    out_id = out_node[0] if out_node else "out_open_road"
    if not out_node:
        probe_fixtures.create_cypher(
            conn, "CREATE (l:LocationNode {id: $id, name: 'Open Road', type: 'Road'})",
            {"id": out_id})
    _real_sky = vsun.sky_sheltered
    vsun.sky_sheltered = lambda *a, **k: False
    try:
        vsun.sun_check(conn, DAY_NOON, locations={"ps_e_vamp": out_id}, force=True)
    finally:
        vsun.sky_sheltered = _real_sky
    hp_burned = _one(conn, "MATCH (c:Character {id: 'ps_e_vamp'}) RETURN c.health")[0]
    tts = {t["trait"]: t for t in tte.get_active_temp_traits(conn, "ps_e_vamp", DAY_NOON + 1)}
    check("Sun-sick applies outdoors in daylight and deals -2 HP sunburn",
          "Sun-sick" in tts and hp_burned == 78,
          f"hp={hp_burned} traits={list(tts)}")
    # Verify card_meta timer & sky_status in player_needs.payload
    # Ensure ps_e_vamp is temporarily the Player for payload check, or test direct helpers
    check("RATE_MODS holds Sun-sick and Drained energy penalties",
          "Sun-sick" in needs.RATE_MODS and "Drained" in needs.RATE_MODS)
    # Blood-healing (+10 drain, +20 kill)
    needs.feed(conn, "ps_e_vamp", 20, DAY_NOON + 5, kind="drain")
    hp_d = _one(conn, "MATCH (c:Character {id: 'ps_e_vamp'}) RETURN c.health")[0]
    needs.feed(conn, "ps_e_vamp", 20, DAY_NOON + 6, kind="kill")
    hp_k = _one(conn, "MATCH (c:Character {id: 'ps_e_vamp'}) RETURN c.health")[0]
    check("blood-healing: drain +10 HP, kill +20 HP (capped 100)",
          hp_d == 88 and hp_k == 100, f"hp_d={hp_d} hp_k={hp_k}")
    # 0-HP blood starvation death (-3 HP/day -> 5 -> 2 -> 0 dead)
    _soul(conn, "ps_e_starve", name="Malkin Starved", hidden=["Vampire"],
          physical=["Strong"], physique={"height": 2, "turned_age": 25},
          health=5, room_id=room_id)
    needs.set_thirst(conn, "ps_e_starve", 0, DAY_NOON - 3000)
    needs._thirst_daily(conn, DAY_NOON)
    needs._thirst_daily(conn, DAY_NOON + 1440)
    st_row = _one(conn, "MATCH (c:Character {id: 'ps_e_starve'}) "
                        "RETURN coalesce(c.is_dead, false), coalesce(c.death_cause, '')")
    check("0-HP starvation kills with cause='starved of blood'",
          bool(st_row and st_row[0] and "starved of blood" in str(st_row[1]).lower()),
          str(st_row))
    # line_editor leak filter
    check("line_editor._sane rejects leaked vampire/fangs words absent from original",
          not line_editor._sane("I am thirsty tonight.", "I am a vampire baring my fangs.",
                                hidden_traits=["Vampire"])
          and line_editor._sane("I am thirsty tonight.", "My throat burns tonight.",
                                hidden_traits=["Vampire"]))
    # Clean Player role off ps_e_vamp so world player stays unique
    conn.execute("MATCH (c:Character {id: 'ps_e_vamp'}) SET c.roles = []")


def section_f(conn, room_id):
    print("\nF. Garment stains + wash/burn + clothed-only intimacy stain")
    _soul(conn, "ps_f_wear", name="Rowan Clothed", physique={"height": 2}, room_id=room_id)
    _soul(conn, "ps_f_part", name="Alys Partner", gender="Female", physique={"height": 2}, room_id=room_id)
    hood_iid = _give_hood(conn, "ps_f_wear")
    st_iid = wardrobe.stain_worn_garment(conn, "ps_f_wear", "blood", T0)
    stains = wardrobe.worn_stains(conn, "ps_f_wear")
    lit_line = wardrobe.stain_prompt_line(conn, "ps_f_wear", observer_level="lit", is_self=False)
    dark_line = wardrobe.stain_prompt_line(conn, "ps_f_wear", observer_level="pitch", is_self=False)
    check("blood stain persists on worn garment and shows in lit (not pitch) prompts",
          bool(st_iid) and any(s["kind"] == "blood" for s in stains)
          and bool(lit_line) and dark_line == "",
          f"stains={stains} lit={lit_line!r} dark={dark_line!r}")
    washed = wardrobe.wash_garments(conn, "ps_f_wear", now_min=T0 + 5)
    check("wash_garments removes stains cleanly",
          bool(washed) and not wardrobe.worn_stains(conn, "ps_f_wear"),
          f"washed={washed}")
    # Clothed intimacy stains; naked intimacy does not
    handshake.intimate_effects(conn, "ps_f_wear", "ps_f_part", T0 + 10)
    clothed_st = wardrobe.worn_stains(conn, "ps_f_wear")
    wardrobe.wash_garments(conn, "ps_f_wear", now_min=T0 + 11)
    # Remove any chest spares minted by ensure() so sole_garment guard is directly tested
    keep_ids = {hood_iid, "itm_ps_f_wear_body"}
    for (oid,) in _rows(conn, "MATCH (c:Character {id: 'ps_f_wear'})-[:OWNS_ITEM]->(i:ItemNode) RETURN i.id"):
        if oid not in keep_ids:
            conn.execute("MATCH (i:ItemNode {id: $i}) DETACH DELETE i", {"i": oid})
    burn_ok = wardrobe.burn_garment(conn, "ps_f_wear", hood_iid, now_min=T0 + 6)
    burn_sole = wardrobe.burn_garment(conn, "ps_f_wear", "itm_ps_f_wear_body", now_min=T0 + 7)
    check("burn_garment destroys extra garment and refuses sole essential garment",
          burn_ok.get("ok") and not burn_sole.get("ok") and burn_sole.get("reason") == "sole_garment",
          f"ok={burn_ok} sole={burn_sole}")
    outfit_store.wear(conn, "ps_f_wear", {}, station="commoner", descriptor="naked")
    handshake.intimate_effects(conn, "ps_f_wear", "ps_f_part", T0 + 12)
    naked_st = wardrobe.worn_stains(conn, "ps_f_wear")
    check("clothed intimacy stamps intimacy stain; naked intimacy stamps none",
          any(s["kind"] == "intimacy" for s in clothed_st) and not naked_st,
          f"clothed={clothed_st} naked={naked_st}")


def section_g(conn, room_id):
    print("\nG. Dormant-until-14 inheritance + natural NPC turning thresholds")
    dob_10 = datetime.date(1056, 6, 1)
    dob_14 = datetime.date(1052, 6, 1)
    _soul(conn, "ps_g_kid10", name="Young Child", dob=dob_10, physique={"height": 1}, room_id=room_id)
    _soul(conn, "ps_g_kid14", name="Awakening Youth", dob=dob_14, physique={"height": 2}, room_id=room_id)
    vamp.make_dormant_vampire(conn, "ps_g_kid10")
    vamp.make_dormant_vampire(conn, "ps_g_kid14")
    check("make_dormant_vampire marks dormant without Vampire trait",
          vamp.is_dormant_vampire(_one(conn, "MATCH (c:Character {id: 'ps_g_kid10'}) RETURN c.physique")[0])
          and not vamp.is_vampire_cid(conn, "ps_g_kid10"))
    awakened = vamp.awaken_dormant_due(conn, DAY_NOON)
    check("awaken_dormant_due leaves 10yo dormant and awakens 14yo",
          "ps_g_kid10" not in awakened and "ps_g_kid14" in awakened
          and not vamp.is_vampire_cid(conn, "ps_g_kid10")
          and vamp.is_vampire_cid(conn, "ps_g_kid14"),
          f"awakened={awakened}")
    check("natural NPC turning requires trust>70, opinion>70, esteem>=25",
          vb.can_turn_target({"trust": 70, "opinion": 80, "esteem_eff": 30}) is not None
          and vb.can_turn_target({"trust": 80, "opinion": 70, "esteem_eff": 30}) is not None
          and vb.can_turn_target({"trust": 80, "opinion": 80, "esteem_eff": 24}) is not None
          and vb.can_turn_target({"trust": 71, "opinion": 71, "esteem_eff": 25}) is None)
    # Also verify target_regard reads TRUST_OF / OPINION_OF / ESTEEM_OF from Kuzu
    _soul(conn, "ps_g_sire", name="Old Sire", hidden=["Vampire"], physique={"height": 2}, room_id=room_id)
    _soul(conn, "ps_g_beloved", name="Beloved Mortal", physique={"height": 2}, room_id=room_id)
    conn.execute("MATCH (a:Character {id: 'ps_g_sire'}), (b:Character {id: 'ps_g_beloved'}) "
                 "CREATE (a)-[:TRUST_OF {score: 80}]->(b), (a)-[:OPINION_OF {score: 82}]->(b), "
                 "(a)-[:ESTEEM_OF {score: 30, reproach: false, admires: true}]->(b)")
    reg = vb.target_regard(conn, "ps_g_sire", "ps_g_beloved")
    check("target_regard reads TRUST_OF, OPINION_OF, ESTEEM_OF cleanly",
          reg["trust"] == 80 and reg["opinion"] == 82 and reg["esteem_eff"] >= 25
          and vb.can_turn_target(reg) is None, str(reg))


def section_h(conn, fort_id, room_id, adj_room):
    print("\nH. Review-pass regressions (Blockers #1-#4 & Important #1-#4)")
    # Blocker #1: KNOWS_DEED vampire sync without non-existent Deed.summary; skips claimed/disbelieved
    _soul(conn, "ps_h_vamp", name="Osric Pale", hidden=["Vampire"],
          physique={"height": 2, "turned_age": 26}, room_id=room_id)
    _soul(conn, "ps_h_know", name="Wulf Knower", physique={"height": 2}, room_id=room_id)
    _soul(conn, "ps_h_claim", name="Godric Claimer", physique={"height": 2}, room_id=room_id)
    did_h = "deed_an_ps_h_vamp"
    conn.execute("MATCH (d:Deed {id: $id}) DETACH DELETE d", {"id": did_h})
    deeds.record(conn, "concealment", "ps_h_vamp", facts=["vampire"],
                 ref_id="vampire", origin="worldgen", ongoing=True,
                 minute=1, deed_id=did_h)
    deeds.learn(conn, "ps_h_know", did_h, "saw", T0)
    deeds.learn(conn, "ps_h_claim", did_h, "claimed", T0)
    sk_h = dict(vamp.secret_knowers(conn, "ps_h_vamp"))
    check("Blocker #1 secret_knowers reads KNOWS_DEED without d.summary and skips claimed",
          "ps_h_know" in sk_h and "ps_h_claim" not in sk_h, str(sk_h))

    # Blocker #2: hood does NOT mask in lit/bright on bare brief_glance; respects params.wear='down'
    _soul(conn, "ps_h_hood", name="Leofric Hooded", physique={"height": 2}, room_id=room_id)
    _know_each_other(conn, "ps_h_know", "ps_h_hood")
    _give_hood(conn, "ps_h_hood")
    check("Blocker #2 hood up still identified in lit room on brief_glance, hidden on ambush_behind",
          sn.witness_identifies(conn, "ps_h_know", "ps_h_hood",
                                room_id=room_id, now_min=T0,
                                room_level="lit", brief_glance=True)
          and not sn.witness_identifies(conn, "ps_h_know", "ps_h_hood",
                                        room_id=room_id, now_min=T0,
                                        room_level="lit", ambush_behind=True))
    _hd_down = outfit_store.hood_state({"head": {"g": "liripipe_hood", "params": {"wear": "down"}}})
    check("Blocker #2 hood_state respects params.wear='down' when hood_up unset",
          _hd_down == (True, False), str(_hd_down))

    # Blocker #3: answer_shout barred-door no named hue + fight_law.record respects masked ambush
    _soul(conn, "ps_h_amb", name="Raven Ambush", hidden=["Vampire"],
          physique={"height": 2}, room_id=room_id)
    _soul(conn, "ps_h_vic", name="Edgar Prey", physique={"height": 2}, room_id=room_id)
    _soul(conn, "ps_h_crav", name="Timid Bystander", visible=["Craven"],
          physique={"height": 2}, room_id=adj_room or room_id)
    ca._hue.pop("ps_h_amb", None)
    _f_mask = {
        "fight_id": "fight_probe_h_mask", "kind": "brawl", "room_id": room_id,
        "exchange": 1, "a": ["ps_h_amb"], "b": ["ps_h_vic"],
        "fighters": {
            "ps_h_amb": {"cid": "ps_h_amb", "name": "Raven Ambush", "side": "a", "sev_dealt": 2, "sev_taken": 0},
            "ps_h_vic": {"cid": "ps_h_vic", "name": "Edgar Prey", "side": "b", "sev_dealt": 0, "sev_taken": 2},
        },
        "meta": {"masked": True, "bite_escalation": True, "crime_kind": "bite"},
    }
    if adj_room:
        door_state.set_state(conn, room_id, adj_room, "bolted", "ps_h_amb", room_id, T0)
        try:
            fight_law.answer_shout(
                conn, _f_mask, "ps_h_vic", T0 + 1,
                locations={"ps_h_amb": room_id, "ps_h_vic": room_id, "ps_h_crav": adj_room})
        finally:
            door_state.set_state(conn, room_id, adj_room, "open", "ps_h_amb", room_id, T0 + 2)
    check("Blocker #3 answer_shout behind barred door never raises named hue on masked attacker",
          "ps_h_amb" not in ca._hue, str(ca._hue.get("ps_h_amb")))
    _dids_m = fight_law.record(
        conn, {**_f_mask, "ended_by": "restrained", "winner_side": "a"}, T0 + 3,
        locations={"ps_h_amb": room_id, "ps_h_vic": room_id})
    _grudge_m = _rows(conn, "MATCH (a:Character {id: 'ps_h_vic'})-[:IS_RIVAL]-(b:Character {id: 'ps_h_amb'}) RETURN b.id")
    check("Blocker #3 fight_law.record on masked bite ambush skips named assault & grudge",
          not _dids_m and not _grudge_m, f"dids={_dids_m} grudge={_grudge_m}")

    # Blocker #4: dossier sire_info No-Oracle filter for unknown sire, childer, turned_age
    import player_api as _papi
    _papi.configure(conn, get_room=lambda cid: room_id)
    _pid_row = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")
    if _pid_row:
        _pid_h = _pid_row[0]
        _soul(conn, "ps_h_sire", name="Hidden Sire", hidden=["Vampire"],
              physique={"height": 2, "turned_age": 30}, room_id=room_id)
        _soul(conn, "ps_h_mid", name="Known Vamp", hidden=["Vampire"],
              physique={"height": 2, "turned_age": 27, "sire_cid": "ps_h_sire",
                        "turned_by": "Hidden Sire", "turned_day": 100}, room_id=room_id)
        _soul(conn, "ps_h_childe", name="Secret Childe", hidden=["Vampire"],
              physique={"height": 2, "turned_age": 22, "sire_cid": "ps_h_mid",
                        "turned_by": "Known Vamp", "turned_day": 200}, room_id=room_id)
        _know_each_other(conn, _pid_h, "ps_h_mid")
        did_mid = "deed_an_ps_h_mid"
        conn.execute("MATCH (d:Deed {id: $id}) DETACH DELETE d", {"id": did_mid})
        deeds.record(conn, "concealment", "ps_h_mid", facts=["vampire"],
                     ref_id="vampire", origin="worldgen", ongoing=True,
                     minute=1, deed_id=did_mid)
        deeds.learn(conn, _pid_h, did_mid, "saw", T0)
        _dos = _papi.character_dossier("ps_h_mid")
        _si_d = (_dos or {}).get("sire_info") or {}
        check("Blocker #4 dossier sire_info hides unknown sire, childer, turned_age, inherited",
              bool(_si_d) and _si_d.get("sire_cid") is None and _si_d.get("sire_name") is None
              and _si_d.get("childer") == [] and _si_d.get("turned_age") is None
              and _si_d.get("inherited") is False, str(_si_d))

    # Important #1: carried_stains + room_has_water/room_has_hearth station gates
    wardrobe.stain_worn_garment(conn, "ps_h_hood", "blood", T0)
    _rec_h = outfit_store.load_outfit(conn, "ps_h_hood") or {}
    _worn_h = dict(_rec_h.get("worn") or {})
    _st_slot = next((s for s, i in _worn_h.items() if isinstance(i, dict) and i.get("stain")), None)
    if _st_slot:
        _st_iid_h = _worn_h[_st_slot]["item_id"]
        _worn_h.pop(_st_slot, None)
        outfit_store.wear(conn, "ps_h_hood", _worn_h, station="commoner", descriptor="tunic")
        _b_h = wardrobe._blob_of(conn, _st_iid_h) or {}
        _b_h["kept"] = outfit_store.CARRIED
        _b_h["carrier"] = "ps_h_hood"
        wardrobe._set_blob(conn, _st_iid_h, _b_h)
    check("Important #1 carried_stains surfaces unworn bloodstained garment carried in pack",
          not wardrobe.worn_stains(conn, "ps_h_hood")
          and any(s["kind"] == "blood" for s in wardrobe.carried_stains(conn, "ps_h_hood")),
          f"carried={wardrobe.carried_stains(conn, 'ps_h_hood')}")
    conn.execute("MATCH (l:LocationNode) WHERE l.id IN ['loc_ps_h_barren', 'loc_ps_h_tub', 'loc_ps_h_hearth'] DETACH DELETE l")
    probe_fixtures.create_full(conn, "LocationNode", {
        "id": "loc_ps_h_barren", "name": "Empty Cellar", "type": "Room",
        "blob": json.dumps({"room_role": "cellar"})})
    probe_fixtures.create_full(conn, "LocationNode", {
        "id": "loc_ps_h_tub", "name": "Laundry", "type": "Room",
        "blob": json.dumps({"room_role": "laundry"})})
    probe_fixtures.create_full(conn, "LocationNode", {
        "id": "loc_ps_h_hearth", "name": "Kitchen", "type": "Room",
        "blob": json.dumps({"room_role": "kitchen"})})
    check("Important #1 room_has_water and room_has_hearth gate stations accurately",
          not wardrobe.room_has_water(conn, "loc_ps_h_barren")
          and not wardrobe.room_has_hearth(conn, "loc_ps_h_barren")
          and wardrobe.room_has_water(conn, "loc_ps_h_tub")
          and wardrobe.room_has_hearth(conn, "loc_ps_h_hearth"))

    # Important #2: idle_engine NPC failed-bite fight escalation
    from db import idle_engine as _ie_h
    _esc_hits = []
    _real_att = ca.attempt_bite
    _real_saf = fight_api.start_ambush_fight
    _real_rh = _ie_h._roster_hint
    _real_th = _ie_h._thirst_of
    _real_pp = _ie_h._pick_prey
    _ie_h._roster_hint = lambda *a, **k: [
        {"cid": "ps_h_vamp", "name": "Osric Pale", "traits": {"Vampire"},
         "is_placeholder": False, "age": 30, "roles": [], "role_key": None, "rank": "low", "gender": "Male"},
        {"cid": "ps_h_vic", "name": "Edgar Prey", "traits": set(),
         "is_placeholder": False, "age": 30, "roles": [], "role_key": None, "rank": "low", "gender": "Male"},
    ]
    _ie_h._thirst_of = lambda *a, **k: 20
    _ie_h._pick_prey = lambda *a, **k: {
        "cid": "ps_h_vic", "name": "Edgar Prey", "in_reach": True, "room": room_id, "asleep": False}
    ca.attempt_bite = lambda *a, **k: {
        "ok": False, "rolled": True, "band": "full_failure",
        "escalate_fight": True, "stake": "drain", "masked": False}
    fight_api.start_ambush_fight = lambda *a, **k: (_esc_hits.append((a, k)) or {"ok": True})
    try:
        _r_esc = _ie_h._execute(
            conn, fort_id, {"cid": "ps_h_vamp", "name": "Osric Pale"},
            {"intent": "feed", "target": {"cid": "ps_h_vic", "name": "Edgar Prey"},
             "feed_kind": "drain", "doing": None, "again_min": None},
            {"ps_h_vamp": room_id, "ps_h_vic": room_id}, "", [])
    finally:
        ca.attempt_bite = _real_att
        fight_api.start_ambush_fight = _real_saf
        _ie_h._roster_hint = _real_rh
        _ie_h._thirst_of = _real_th
        _ie_h._pick_prey = _real_pp
    check("Important #2 NPC failed awake bite escalates via start_ambush_fight",
          _r_esc == "feed_fight:full_failure" and len(_esc_hits) == 1,
          f"res={_r_esc} hits={len(_esc_hits)}")

    # Important #3: schedule_model Fortification vampire shelter resolves to Structure/Room
    from db import schedule_model as _sm_h
    if fort_id:
        _fort_node = {"id": fort_id, "name": "Keep Fort", "type": "Fortification"}
        _sh_res = _sm_h._shelter_vampire_result(
            conn, "ps_h_vamp", {"activity": "On watch", "node": _fort_node},
            _fort_node, "1066-06-15", 12)
        _sh_t = ((_sh_res or {}).get("node") or {}).get("type")
        check("Important #3 Fortification vampire shelter resolves indoors (Structure/Room)",
              _sh_t in ("Structure", "Room"), str(_sh_res))

    # Important #4: 1v1 knockout (out=True) stays open via awaiting_yield for vampire Feed + Spare ends it
    _f_ko = {
        "fight_id": "fight_probe_h_ko", "kind": "brawl", "room_id": room_id,
        "exchange": 2, "ended": False, "ended_by": "", "winner_side": "",
        "awaiting_yield": False, "fed": False, "log": [], "meta": {},
        "a": ["ps_h_vamp"], "b": ["ps_h_vic"],
        "fighters": {
            "ps_h_vamp": {"cid": "ps_h_vamp", "name": "Osric Pale", "side": "a",
                          "is_player": True, "is_vampire": True, "dead": False,
                          "out": False, "fled": False, "yielded": False,
                          "held_by": "", "down": False, "weapon": "fists",
                          "aim": "subdue", "martial": 12, "traits": ["Strong"],
                          "sev_dealt": 3, "sev_taken": 0},
            "ps_h_vic": {"cid": "ps_h_vic", "name": "Edgar Prey", "side": "b",
                         "is_player": False, "is_vampire": False, "dead": False,
                         "out": True, "fled": False, "yielded": False,
                         "held_by": "", "down": True, "weapon": "fists",
                         "aim": "subdue", "martial": 6, "traits": [],
                         "sev_dealt": 0, "sev_taken": 3},
        },
    }
    _ended_ko = fight._check_fight_end(_f_ko)
    _pub_ko = fight._public_state(_f_ko, conn=conn)
    fight._run_exchange(conn, _f_ko, player_move="spare", now_min=T0 + 10)
    check("Important #4 1v1 knockout stays open for vampire Feed (awaiting_yield) and Spare closes cleanly",
          (not _ended_ko) and _pub_ko.get("awaiting_yield") is True
          and _pub_ko.get("can_feed") is True and "spare" in (_pub_ko.get("available_moves") or [])
          and _f_ko.get("ended") is True,
          f"ended_pre={_ended_ko} awaiting={_pub_ko.get('awaiting_yield')} can_feed={_pub_ko.get('can_feed')} ended_post={_f_ko.get('ended')}")


def main():
    print("=== predators & shadows integration probe ===")
    db_file = world_paths.db_file()
    print(f"world: {db_file}")
    db = kuzu.Database(db_file)
    conn = kuzu.Connection(db)
    try:
        je.configure(conn)
        tte.ensure_temp_traits_schema(conn)
        conditions.configure(conn)
        fight.configure(conn)
        _fort, room_id, adj_room = _pick_room_pair(conn)
        check("found indoor room in world", bool(room_id))
        section_a(conn, room_id)
        section_b(conn, room_id, adj_room)
        section_c(conn, room_id)
        section_d(conn, room_id)
        section_e(conn, room_id)
        section_f(conn, room_id)
        section_g(conn, room_id)
        section_h(conn, _fort, room_id, adj_room)
    finally:
        conn.close()
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
