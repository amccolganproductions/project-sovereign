"""breaks_virtues_probe.py — Epic 2 Wave 1 Slice 1 (Loop 1 & Loop 5) verification probe.

Pins on a pristine world copy (never the live world):
  1. Loop 1 — affect.break_soul():
     - alone: spends stress, stamps last_break_day, leaks nothing
     - confess: honours confession seal (never leaks hush_how='seal'), teaches
       unrevealed shameful deed via 'confessed' to co-present peers, routes
       through virtues.judge(), and sends household word when overheard
     - strike: picks hated/rival co-present adult (never child), mints real
       'assault' deed + room witnesses + witness MemoryNodes + household word
     - weep / freeze / collapse: witness MemoryNodes (all STRING cols non-NULL)
       + household word for councillor/kin + collapse sickness condition
  2. Loop 1 — recently_broken() + DYN_RECENT_BREAK + council_division.voter_block
  3. Loop 1 — Withdrawal: temp_traits_engine.in_withdrawal(), +1 stress/hr in
     affect.hourly_tide, -1 roll penalty in challenge.roll_challenge, cleared by drink
  4. Loop 5 — virtues.py grace & disillusion flips: importance=8 MemoryNode on
     knower about actor + household word nudge for player's circle (not strangers)
  5. Loop 5 — council_division.voter_block: reproach/admires toward mover/subject
     & pious/clergy under excommunicated lord (never Cynical or different faith)
  6. Loop 5 — swearing._why_tags: 'envious' (reproach) & 'excommunicated_lord'
     (same faith only) + TAG_WEIGHTS
  7. Loop 5 — alliances.alliance_p: EXCOM_ALLIANCE_PENALTY for pious same-faith
     rulers only (not Cynical, not different faith)

Run via:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe breaks_virtues_probe
"""
import datetime
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu_stmt_cache  # noqa: E402
kuzu_stmt_cache.install()

import kuzu  # noqa: E402
import dialogue_dynamic_ext as ddx  # noqa: E402
from db import affect, alliances, challenge, council_division as cdiv  # noqa: E402
from db import deeds, drama_engine as de, probe_fixtures, religion  # noqa: E402
from db import religion_mechanics as rm, swearing, temp_traits_engine as tte  # noqa: E402
from db import virtues, word, world_paths  # noqa: E402
from db.placeholder_generator import insert_placeholder_char  # noqa: E402

PASSED, FAILED = [], []
P = "pbv_"


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" ({detail})" if detail and not cond else ""), flush=True)


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def one(conn, q, p=None):
    r = rows(conn, q, p)
    return r[0] if r else None


def mk_char(conn, tag, name, age, gender="Male", *, roles=("Resident",), vis=(), vals=(),
            faith="rel_catholic", piety=50, stress=30, outlook=50, council_of="", room=""):
    cid = P + tag
    conn.execute("MATCH (c:Character {id: $id}) DETACH DELETE c", {"id": cid})
    dob = datetime.date(1066 - age, 5, 10)
    insert_placeholder_char(conn, cid, name, dob, gender, is_noble=True, roles=list(roles))
    conn.execute(
        "MATCH (c:Character {id: $id}) SET c.visible_traits = $vis, c.hidden_traits = [], "
        "c.values = $vals, c.piety = $pi, c.stress = $st, c.outlook = $ol, "
        "c.council_of = $co, c.excommunicated = false, c.last_break_day = 0",
        {"id": cid, "vis": list(vis), "vals": list(vals), "pi": int(piety),
         "st": int(stress), "ol": int(outlook), "co": council_of})
    if faith:
        religion.follow(conn, cid, faith)
    if room:
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                     {"c": cid, "l": room})
    return cid


def word_events(conn, kind, subject_cid):
    out = []
    for eid, raw in rows(conn, "MATCH (e:EventNode) WHERE e.template_key = $tk RETURN e.id, e.detail ORDER BY e.id",
                         {"tk": f"word_{kind}"}):
        try:
            w = (json.loads(raw or "{}").get("word") or {})
        except Exception:
            w = {}
        if subject_cid in (w.get("subjects") or []):
            out.append((eid, w))
    return out


def main():
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        affect.configure(conn)
        deeds.configure(conn)
        tte.ensure_temp_traits_schema(conn)
        rm.ensure_schema(conn)
        religion.ensure_religions(conn)

        pid_r = one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id, p.name ORDER BY p.id LIMIT 1")
        check("0. player exists in world copy", bool(pid_r))
        if not pid_r:
            return
        pid, _pname = pid_r
        seat_fort = word.seat_of(conn, pid) or ""
        rm_r = one(conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS*1..3]->(r:LocationNode {type: 'Room'}) "
                         "RETURN r.id ORDER BY r.id LIMIT 1", {"f": seat_fort}) if seat_fort else None
        if not rm_r:
            rm_r = one(conn, "MATCH (r:LocationNode {type: 'Room'}) RETURN r.id ORDER BY r.id LIMIT 1")
        room_a = rm_r[0]
        other_rm_r = one(conn, "MATCH (r:LocationNode {type: 'Room'}) WHERE r.id <> $r RETURN r.id ORDER BY r.id LIMIT 1",
                         {"r": room_a})
        room_b = other_rm_r[0] if other_rm_r else room_a
        base_day = datetime.date(1066, 7, 10).toordinal()
        base_min = base_day * 1440 + 600
        conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = 600",
                     {"d": datetime.date.fromordinal(base_day)})
        religion.follow(conn, pid, "rel_catholic")
        conn.execute("MATCH (c:Character {id: $p}) SET c.excommunicated = false", {"p": pid})

        # =====================================================================
        # 1. Loop 1 — Real affect.break_soul()
        # =====================================================================
        breaker = mk_char(conn, "breaker", "Oswald", 32, roles=("Steward",), vis=("Honest",),
                          vals=("Honest",), council_of=pid, room=room_a)
        wit1 = mk_char(conn, "wit1", "Wulfric", 29, vis=("Honest", "Calm"), vals=("Honest", "Calm"), room=room_a)
        priest = mk_char(conn, "priest", "Father Bede", 45, roles=("Chaplain", "Priest"), vis=("Zealous",),
                         vals=("Zealous",), piety=80, room=room_b)
        rival_adult = mk_char(conn, "rival", "Hugh", 34, vis=("Wrathful",), vals=("Calm",), room=room_a)
        child_peer = mk_char(conn, "child", "Little Pip", 10, roles=("Child",), room=room_a)

        # 1a. Confess honours confession seal (sealed deed NEVER leaked!)
        d_sealed = deeds.record(conn, "theft", breaker, place_id=room_a, minute=base_min - 5000,
                                deed_id=f"deed_{P}sealed")
        deeds.learn(conn, priest, d_sealed, "confessed", minute=base_min - 4000,
                    feel=False, queue=False, source=breaker, hushed_by=breaker, hush_how="seal")
        locs_conf = {breaker: room_a, wit1: room_a, pid: room_b}
        m_seal = affect.break_soul(conn, breaker, locations=locs_conf, now_min=base_min, mode="confess")
        check("1a. break_soul(confess) never leaks a confession-sealed deed",
              m_seal == "confess" and not deeds.via_of(conn, wit1, d_sealed),
              f"via={deeds.via_of(conn, wit1, d_sealed)}")

        # 1b. Confess teaches unrevealed unsealed shameful deed via 'confessed' + sends household word
        d_open = deeds.record(conn, "theft", breaker, place_id=room_a, minute=base_min - 3000,
                              deed_id=f"deed_{P}open")
        day2 = base_day + 6
        min2 = day2 * 1440 + 600
        conn.execute("MATCH (g:GameState) SET g.current_date = $d", {"d": datetime.date.fromordinal(day2)})
        est_before = virtues.esteem_row(conn, wit1, breaker)["score"]
        virtues.reset_tallies()
        m_conf = affect.break_soul(conn, breaker, locations=locs_conf, now_min=min2, mode="confess")
        est_after = virtues.esteem_row(conn, wit1, breaker)["score"]
        conf_words = [w for _, w in word_events(conn, "deed_report", breaker) if w.get("deed_id") == d_open]
        check("1b. break_soul(confess) teaches unsealed deed via 'confessed', skips sealed, moves esteem, sends household word",
              m_conf == "confess"
              and deeds.via_of(conn, wit1, d_open) == "confessed"
              and not deeds.via_of(conn, wit1, d_sealed)
              and est_after < est_before
              and bool(conf_words) and conf_words[0].get("scope") == word.HOUSEHOLD,
              f"via={deeds.via_of(conn, wit1, d_open)} est={est_before}->{est_after} words={len(conf_words)}")

        # 1c. Strike picks hated/rival adult (not child), mints real 'assault' deed + witnesses + esteem + word
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:IS_RIVAL]->(b)",
                     {"a": breaker, "b": rival_adult})
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:OPINION_OF {score: -80}]->(b)",
                     {"a": breaker, "b": rival_adult})
        day3 = day2 + 6
        min3 = day3 * 1440 + 600
        conn.execute("MATCH (g:GameState) SET g.current_date = $d", {"d": datetime.date.fromordinal(day3)})
        virtues.reset_tallies()
        est_wit_pre = virtues.esteem_row(conn, wit1, breaker)["score"]
        locs_strike = {breaker: room_a, wit1: room_a, rival_adult: room_a, child_peer: room_a, pid: room_b}
        m_str = affect.break_soul(conn, breaker, locations=locs_strike, now_min=min3, mode="strike")
        assaults = [d for d in deeds.deeds_of(conn, breaker, roles=("actor",), limit=None)
                    if d.get("kind") == "assault" and d.get("victim_id") == rival_adult]
        est_wit_post = virtues.esteem_row(conn, wit1, breaker)["score"]
        strike_words = [w for _, w in word_events(conn, "deed_report", breaker)
                        if assaults and w.get("deed_id") == assaults[0]["id"]]
        check("1c. break_soul(strike) mints real assault against rival adult (not child), alerts witnesses, moves esteem & sends word",
              m_str == "strike" and bool(assaults)
              and deeds.via_of(conn, wit1, assaults[0]["id"]) == "saw"
              and deeds.via_of(conn, rival_adult, assaults[0]["id"]) == "saw"
              and est_wit_post < est_wit_pre
              and bool(strike_words),
              f"assaults={len(assaults)} est={est_wit_pre}->{est_wit_post} words={len(strike_words)}")

        # 1d. Weep / Freeze / Collapse: witness MemoryNodes (no NULL STRINGs) + household word for councillor
        for idx, bmode in enumerate(("weep", "freeze", "collapse"), start=1):
            d_i = day3 + 6 * idx
            m_i = d_i * 1440 + 600
            conn.execute("MATCH (g:GameState) SET g.current_date = $d", {"d": datetime.date.fromordinal(d_i)})
            got_m = affect.break_soul(conn, breaker, locations={breaker: room_a, wit1: room_a, pid: room_b},
                                      now_min=m_i, mode=bmode)
            mid = f"mem_break_wit_{breaker}_{wit1}_{d_i}"
            mrow = one(conn, "MATCH (w:Character {id: $w})-[:HAS_MEMORY]->(m:MemoryNode {id: $m})-[:ABOUT_CHARACTER]->(s:Character {id: $s}) "
                             "RETURN m.subjective_summary, m.memory_type, m.moments, m.deed_id",
                       {"w": wit1, "m": mid, "s": breaker})
            bwords = word_events(conn, "breaking_point", breaker)
            check(f"1d.{idx} break_soul({bmode}) writes non-NULL witness MemoryNode & household word for councillor",
                  got_m == bmode and mrow is not None
                  and all(x is not None for x in mrow) and bool(mrow[0])
                  and len(bwords) >= idx,
                  f"mode={got_m} mrow={mrow} words={len(bwords)}")

        # =====================================================================
        # 2. Loop 1 — recently_broken + DYN_RECENT_BREAK + voter_block cue
        # =====================================================================
        last_bday = day3 + 18
        cue_now = affect.recent_break_cue(conn, breaker, day_ord=last_bday + 1)
        cue_old = affect.recent_break_cue(conn, breaker, day_ord=last_bday + 3)
        reg_ids = [e["id"] for e in ddx.EXT_REGISTRY]
        vb_recent = cdiv.voter_block({"id": breaker, "name": "Oswald", "visible_traits": ["Honest"]},
                                     "", conn=conn, day_ord=last_bday + 1)
        vb_stale = cdiv.voter_block({"id": breaker, "name": "Oswald", "visible_traits": ["Honest"]},
                                    "", conn=conn, day_ord=last_bday + 3)
        check("2a. recently_broken & recent_break_cue fire within 2d and expire after 2d",
              affect.recently_broken(conn, breaker, last_bday)
              and affect.recently_broken(conn, breaker, last_bday + 2)
              and not affect.recently_broken(conn, breaker, last_bday + 3)
              and cue_now == ddx.DYN_RECENT_BREAK and cue_old == "",
              f"now={bool(cue_now)} old={bool(cue_old)}")
        check("2b. DYN_RECENT_BREAK is <=1 sentence, zero quotes, registered once in EXT_REGISTRY",
              reg_ids.count("recent_break") == 1
              and ddx.DYN_RECENT_BREAK == ddx.DYN_RECENT_BREAK.strip()
              and '"' not in ddx.DYN_RECENT_BREAK
              and ddx.DYN_RECENT_BREAK.count(".") == 1,
              ddx.DYN_RECENT_BREAK)
        check("2c. council_division.voter_block surfaces falter/abstain cue within 2d only",
              "falter or abstain" in vb_recent and "falter or abstain" not in vb_stale)

        # =====================================================================
        # 3. Loop 1 — Withdrawal (temp_traits_engine, hourly_tide, challenge)
        # =====================================================================
        drunkard = mk_char(conn, "drunk", "Bram", 36, vis=("Drunkard", "Brave", "Honest", "Just"),
                           stress=30, outlook=50, room=room_a)
        sober = mk_char(conn, "sober", "Edgar", 35, vis=("Calm", "Brave", "Honest", "Just"),
                        stress=57, outlook=50, room=room_a)
        t0 = (last_bday + 5) * 1440 + 600
        conn.execute("MATCH (c:Character {id: $c}) SET c.last_drink_min = $ld, c.temp_traits = '[]'",
                     {"c": drunkard, "ld": t0 - 1500})
        check("3a. in_withdrawal True for >24h sober Drunkard, False for non-Drunkard",
              tte.in_withdrawal(conn, drunkard, now_min=t0)
              and not tte.in_withdrawal(conn, sober, now_min=t0))

        # Hourly tide: stamp cursor at t0, advance 3 hours -> Drunkard +3 stress, sober drifts down
        conn.execute("MATCH (g:GameState) SET g.affect_tide_hour = 0")
        affect.reset_memo()
        affect.hourly_tide(conn, [drunkard, sober], t0)
        affect.hourly_tide(conn, [drunkard, sober], t0 + 180)
        s_drunk = affect.get_stress(conn, drunkard)
        s_sober = affect.get_stress(conn, sober)
        check("3b. hourly_tide adds +1 stress/hr while sober in Withdrawal (non-withdrawal drifts down)",
              s_drunk == 33 and s_sober < 57, f"drunk={s_drunk} sober={s_sober}")

        # Challenge roll penalty (-1) when in Withdrawal vs after drinking
        d_actor = {"id": drunkard, "name": "Bram", "visible_traits": ["Drunkard"], "hidden_traits": [],
                   "physical_traits": [], "stress": 30, "health": 80, "age": 36}
        d_tgt = {"id": sober, "name": "Edgar", "visible_traits": ["Calm"], "hidden_traits": [],
                 "physical_traits": [], "stress": 30, "health": 80, "age": 35}
        r_with = challenge.roll_challenge(conn, d_actor, d_tgt, "persuasion", "average",
                                          ctx={"now_abs": t0, "salt": "wtest", "apply": False})
        has_w_part = any(p.get("name") == "withdrawal" and p.get("mod") == -1 for p in r_with["breakdown"])
        conn.execute("MATCH (c:Character {id: $c}) SET c.last_drink_min = $ld", {"c": drunkard, "ld": t0 - 60})
        r_ok = challenge.roll_challenge(conn, d_actor, d_tgt, "persuasion", "average",
                                        ctx={"now_abs": t0, "salt": "wtest", "apply": False})
        check("3c. challenge.py applies -1 roll penalty for Withdrawal and clears when not withdrawing",
              has_w_part and (r_ok["mod"] - r_with["mod"] == 1),
              f"with={r_with['mod']} ok={r_ok['mod']} parts={r_with['breakdown']}")

        # Taking a drink clears explicit Withdrawal too
        tte.add_temp_trait(conn, drunkard, "Withdrawal", 1440, t0)
        check("3d. explicit Withdrawal detected then cleared by Tipsy",
              tte.in_withdrawal(conn, drunkard, now_min=t0 + 5)
              and tte.add_temp_trait(conn, drunkard, "Tipsy", 180, t0 + 10)
              and not tte.in_withdrawal(conn, drunkard, now_min=t0 + 20))

        # =====================================================================
        # 4. Loop 5 — virtues.py grace & disillusion flips (MemoryNode + word)
        # =====================================================================
        day_v = last_bday + 10
        conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = 600",
                     {"d": datetime.date.fromordinal(day_v)})
        k_env = mk_char(conn, "kenv", "Giles", 33, vis=("Craven", "Arrogant", "Ambitious", "Greedy"),
                        vals=("Brave",), outlook=50, council_of=pid, room=room_a)
        conn.execute("MATCH (k:Character {id: $k}), (a:Character {id: $a}) "
                     "CREATE (k)-[:ESTEEM_OF {score: 15, reproach: true, admires: false, rolled: 'Brave'}]->(a)",
                     {"k": k_env, "a": pid})
        grace_did = next(
            f"deed_{P}gr_{i}" for i in range(200)
            if virtues._roll(f"esteem-grace:{k_env}:{pid}:deed_{P}gr_{i}",
                             virtues._lean({"Craven", "Arrogant", "Ambitious", "Greedy"}, 50, 50) + virtues.GRACE_LEAN)
        )
        virtues.reset_tallies()
        res_g = virtues.judge(conn, k_env, pid, ("Generous",), (), 1.0, "gift deed", deed_id=grace_did, graced=True)
        g_mems = rows(conn, "MATCH (k:Character {id: $k})-[:HAS_MEMORY]->(m:MemoryNode)-[:ABOUT_CHARACTER]->(a:Character {id: $a}) "
                            "WHERE m.id STARTS WITH 'mem_virtue_grace_' RETURN m.importance, m.subjective_summary, m.moments, m.deed_id",
                      {"k": k_env, "a": pid})
        g_words = word_events(conn, "esteem_flip", k_env)
        check("4a. virtues.py grace flip writes importance=8 non-NULL MemoryNode & player-circle household word",
              "grace" in (res_g.get("events") or [])
              and bool(g_mems) and g_mems[0][0] == 8 and all(x is not None for x in g_mems[0])
              and bool(g_words),
              f"events={res_g.get('events')} mems={g_mems} words={len(g_words)}")

        k_adm = mk_char(conn, "kadm", "Matilda", 28, gender="Female", vis=("Deceitful", "Humble"),
                        vals=("Honest",), outlook=80, council_of=pid, room=room_a)
        conn.execute("MATCH (k:Character {id: $k}), (a:Character {id: $a}) "
                     "CREATE (k)-[:ESTEEM_OF {score: 25, reproach: false, admires: true, rolled: 'Honest'}]->(a)",
                     {"k": k_adm, "a": pid})
        virtues.reset_tallies()
        res_d = virtues.judge(conn, k_adm, pid, (), ("Honest",), 1.0, "theft deed", deed_id=f"deed_{P}dis")
        d_mems = rows(conn, "MATCH (k:Character {id: $k})-[:HAS_MEMORY]->(m:MemoryNode)-[:ABOUT_CHARACTER]->(a:Character {id: $a}) "
                            "WHERE m.id STARTS WITH 'mem_virtue_disill_' RETURN m.importance, m.subjective_summary, m.moments, m.deed_id",
                      {"k": k_adm, "a": pid})
        d_words = word_events(conn, "esteem_flip", k_adm)
        check("4b. virtues.py disillusion flip writes importance=8 non-NULL MemoryNode (natural noun) & player-circle household word",
              "disillusion:Honest" in (res_d.get("events") or [])
              and bool(d_mems) and d_mems[0][0] == 8 and all(x is not None for x in d_mems[0])
              and "betray honesty" in str(d_mems[0][1])
              and bool(d_words),
              f"events={res_d.get('events')} mems={d_mems} words={len(d_words)}")

        # Non-circle stranger writes MemoryNode but does NOT send household word
        stranger = mk_char(conn, "strang", "Ranulf", 40, vis=("Deceitful",), vals=("Honest",), council_of="", room=room_b)
        conn.execute("MATCH (k:Character {id: $k}), (a:Character {id: $a}) "
                     "CREATE (k)-[:ESTEEM_OF {score: 25, reproach: false, admires: true, rolled: 'Honest'}]->(a)",
                     {"k": stranger, "a": pid})
        virtues.reset_tallies()
        res_s = virtues.judge(conn, stranger, pid, (), ("Honest",), 1.0, "theft deed", deed_id=f"deed_{P}dis_s")
        s_mems = rows(conn, "MATCH (k:Character {id: $k})-[:HAS_MEMORY]->(m:MemoryNode)-[:ABOUT_CHARACTER]->(a:Character {id: $a}) "
                            "WHERE m.id STARTS WITH 'mem_virtue_disill_' RETURN m.importance", {"k": stranger, "a": pid})
        check("4c. non-circle disillusion writes MemoryNode without spamming household word",
              "disillusion:Honest" in (res_s.get("events") or []) and bool(s_mems)
              and not word_events(conn, "esteem_flip", stranger))

        # =====================================================================
        # 5. Loop 5 — council_division.voter_block (reproach/admires/excommunicated)
        # =====================================================================
        v_env = mk_char(conn, "venv", "Tostig", 35, vis=("Greedy",), vals=("Generous",), faith="rel_catholic", piety=30)
        v_adm = mk_char(conn, "vadm", "Edith", 31, gender="Female", vis=("Humble",), vals=("Brave",), faith="rel_catholic", piety=40)
        v_pio = mk_char(conn, "vpio", "Brother Anselm", 48, roles=("Chaplain",), vis=("Zealous",), vals=("Zealous",), faith="rel_catholic", piety=80)
        v_cyn = mk_char(conn, "vcyn", "Drogo", 39, vis=("Cynical",), vals=("Cynical",), faith="rel_catholic", piety=20)
        v_oth = mk_char(conn, "voth", "Bjorn", 37, vis=("Zealous",), vals=("Zealous",), faith="rel_norse", piety=85)
        mover_c = mk_char(conn, "mover", "Sir Baldwin", 34, faith="rel_catholic")
        subj_c = mk_char(conn, "subj", "Lady Agnes", 30, gender="Female", faith="rel_catholic")
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:ESTEEM_OF {score: 20, reproach: true, admires: false, rolled: ''}]->(b)",
                     {"a": v_env, "b": mover_c})
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:ESTEEM_OF {score: 30, reproach: false, admires: true, rolled: ''}]->(b)",
                     {"a": v_adm, "b": subj_c})
        conn.execute("MATCH (c:Character {id: $p}) SET c.excommunicated = true", {"p": pid})

        b_env = cdiv.voter_block({"id": v_env, "name": "Tostig"}, "", conn=conn, mover_id=mover_c, lord_id=pid)
        b_adm = cdiv.voter_block({"id": v_adm, "name": "Edith"}, "", conn=conn, subject_id=subj_c, lord_id=pid)
        b_pio = cdiv.voter_block({"id": v_pio, "name": "Brother Anselm"}, "", conn=conn, lord_id=pid)
        b_cyn = cdiv.voter_block({"id": v_cyn, "name": "Drogo"}, "", conn=conn, lord_id=pid)
        b_oth = cdiv.voter_block({"id": v_oth, "name": "Bjorn"}, "", conn=conn, lord_id=pid)
        check("5a. voter_block surfaces envy cue for mover & admiration cue for subject (no quotes)",
              "bitter envy" in b_env and "Sir Baldwin" in b_env
              and "deeply admire" in b_adm and "Lady Agnes" in b_adm
              and '"' not in b_env and '"' not in b_adm)
        check("5b. voter_block surfaces excommunicated-lord cue for pious/clergy same-faith voter only",
              "excommunicated" in b_pio
              and "excommunicated" not in b_cyn
              and "excommunicated" not in b_oth,
              f"pio={'excommunicated' in b_pio} cyn={'excommunicated' in b_cyn} oth={'excommunicated' in b_oth}")

        # =====================================================================
        # 6. Loop 5 — swearing._why_tags ('envious' & 'excommunicated_lord')
        # =====================================================================
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:ESTEEM_OF {score: 20, reproach: true, admires: false, rolled: ''}]->(b)",
                     {"a": v_env, "b": pid})
        tags_env = swearing._why_tags(conn, pid, v_env)
        tags_oth = swearing._why_tags(conn, pid, v_oth)
        check("6a. swearing._why_tags emits 'envious' & 'excommunicated_lord' for same-faith, omits excom for different faith",
              "envious" in tags_env and "excommunicated_lord" in tags_env
              and "excommunicated_lord" not in tags_oth,
              f"env={tags_env} oth={tags_oth}")
        check("6b. swearing.TAG_WEIGHTS penalises 'sworn' and boosts resistance for both tags",
              swearing.TAG_WEIGHTS["envious"]["sworn"] < 0 and swearing.TAG_WEIGHTS["envious"]["refused"] > 0
              and swearing.TAG_WEIGHTS["excommunicated_lord"]["sworn"] < 0
              and swearing.TAG_WEIGHTS["excommunicated_lord"]["refused"] > 0)

        # =====================================================================
        # 7. Loop 5 — alliances.alliance_p excommunication penalty
        # =====================================================================
        t_a = f"t_{P}a"
        t_b = f"t_{P}b"
        for tid, nm in ((t_a, "County of Probe A"), (t_b, "County of Probe B")):
            conn.execute("MATCH (t:TitleNode {id: $t}) DETACH DELETE t", {"t": tid})
            probe_fixtures.create_cypher(
                conn,
                "CREATE (t:TitleNode {id: $t, name: $n, tier: 'Count', gold: 100, military_strength: 100, succession_law: 'primogeniture'})",
                {"t": tid, "n": nm})
        conn.execute("MATCH (c:Character {id: $p}) SET c.excommunicated = false", {"p": pid})
        p_pio_clean = alliances.alliance_p(conn, pid, v_pio, t_a, t_b, day_v)
        p_cyn_clean = alliances.alliance_p(conn, pid, v_cyn, t_a, t_b, day_v)
        p_oth_clean = alliances.alliance_p(conn, pid, v_oth, t_a, t_b, day_v)
        conn.execute("MATCH (c:Character {id: $p}) SET c.excommunicated = true", {"p": pid})
        p_pio_ex = alliances.alliance_p(conn, pid, v_pio, t_a, t_b, day_v)
        p_cyn_ex = alliances.alliance_p(conn, pid, v_cyn, t_a, t_b, day_v)
        p_oth_ex = alliances.alliance_p(conn, pid, v_oth, t_a, t_b, day_v)
        check("7. alliances.alliance_p applies EXCOM_ALLIANCE_PENALTY to pious same-faith rulers only",
              abs((p_pio_clean - p_pio_ex) - alliances.EXCOM_ALLIANCE_PENALTY) < 1e-9
              and abs(p_cyn_clean - p_cyn_ex) < 1e-9
              and abs(p_oth_clean - p_oth_ex) < 1e-9,
              f"pio_drop={p_pio_clean - p_pio_ex} cyn_drop={p_cyn_clean - p_cyn_ex} oth_drop={p_oth_clean - p_oth_ex}")

        # =====================================================================
        # 8. Wave 2 Integration — idle_engine Withdrawal drink/bottle priority
        # =====================================================================
        from db import idle_engine as ie, keep_table as kt, room_items as RI
        wd_soul = mk_char(conn, "wdidle", "Cuthbert Dry", 32, vis=("Honest",), vals=("Honest",))
        now_wd = day_v * 1440 + 600
        tte.add_temp_trait(conn, wd_soul, "Withdrawal", 720, now_wd, source="addiction")
        btl_wd = kt.mint_bottle(conn, "wine_bottle", owner_cid=pid, room_id=room_a, now_min=now_wd)
        m_wd = {"cid": wd_soul, "name": "Cuthbert Dry", "traits": {"Honest"}, "age": 32}
        off_wd = ie._crime_offers(conn, m_wd, [m_wd], {wd_soul: room_a, pid: room_b}, pid, now_wd)
        off_no = ie._crime_offers(conn, m_wd, [m_wd], {wd_soul: room_a, pid: room_b}, pid, now_wd, in_withdrawal=False)
        RI.destroy_item(conn, btl_wd)
        base_ctx = {"cid": wd_soul, "name": "Cuthbert Dry", "age": 32, "traits": ["Honest"], "values": [],
                    "arc": None, "grudge": None, "player_grudge": False, "flame": None, "goals": [],
                    "co_present": [], "stress": 20, "outlook": 50, "needs": {}, "health": 80, "likes": []}
        picks_wd = {ie._decide_understudy({**base_ctx, "in_withdrawal": True, "now_min": h * 60})["intent"] for h in range(40)}
        picks_no = {ie._decide_understudy({**base_ctx, "in_withdrawal": False, "now_min": h * 60})["intent"] for h in range(40)}
        check("8. idle_engine elevates seek_drink in understudy & unlocks bottle-pilfering under Withdrawal",
              "steal" in off_wd["choices"] and bool(off_wd["steal"]) and off_wd["steal"][0].get("kind") == "bottle"
              and "steal" not in off_no["choices"]
              and "seek_drink" in picks_wd and "seek_drink" not in picks_no,
              f"off_wd={off_wd['choices']} off_no={off_no['choices']} wd={picks_wd} no={picks_no}")

        # Blocker #7 regression: council_division has no global _POLL_CTX raw conn cache & requires explicit conn
        b_noconn = cdiv.voter_block({"id": v_env, "name": "Tostig"}, "")
        check("9. council_division drops _POLL_CTX global conn cache & reads explicit conn/mover_id/lord_id only",
              not hasattr(cdiv, "_POLL_CTX") and "bitter envy" not in b_noconn and "excommunicated" not in b_noconn,
              f"has_poll_ctx={hasattr(cdiv, '_POLL_CTX')} b_noconn={b_noconn!r}")
    finally:
        conn.close()
        db.close()

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    for f in FAILED:
        print("  FAILED: " + f)
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
