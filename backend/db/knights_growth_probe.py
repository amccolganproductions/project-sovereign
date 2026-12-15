"""
knights_growth_probe.py — offline probe for Knights II Phase K7
(knights grow and age: one door for every skill change).

Covers:
  1. THE DOOR (`skills.add_skill`): materialises an unset (`-1`) skill first via
     `skill_of`, applies delta, clamps `0..20`, writes `c.<skill>`, and never
     re-derives a stored skill.
  2. SPAN WRITE SITES (`span_pursuits`): both player and NPC pastime skill
     writes route through `skills.add_skill` while preserving the once-per-span
     rule.
  3. BATTLE (`war_engine`): surviving knights roll +1 martial at 1 in 2 on their
     first battle ("blooded", counted on the soul: c.battles), else
     1 in 3 on a won battle, 1 in 5 on a lost battle (keyed on
     `(war_id, battle_key, cid)`).
  4. WOUNDS (`war_engine`): on a lost battle, 1 in 20 surviving knights takes
     `'Old Wound'` on `c.physical_traits` and loses -1 or -2 martial (keyed)
     via `skills.add_skill(..., 'wound')` at the stamp site only; no double
     penalty from derivation or repeat stamping.
  5. MONTHLY (`knights.knights_growth_month` & `finance_military.month_step`):
     for knights at home (`duty == 'hall'`), drill `'some'` grows at 1 in 24,
     `'hard'` at 1 in 12 (~2x `'some'`), `'none'` at 0; age decline is 0 before
     45, 1 in 36 for 45..54, and 1 in 24 from 55+. Plus the K4 patrol hook
     `knights.on_patrol_fight_survived` (1 in 4).
"""

import datetime
import inspect
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND_DIR = os.path.dirname(HERE)
sys.path.insert(0, BACKEND_DIR)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

try:
    import kuzu_stmt_cache
    kuzu_stmt_cache.install()
except Exception:
    pass

import kuzu  # noqa: E402
from db import finance_engine as fe  # noqa: E402
from db import finance_military as fm  # noqa: E402
from db import household_generator as hg  # noqa: E402
from db import knights  # noqa: E402
from db import lieges  # noqa: E402
from db import placeholder_generator as pg  # noqa: E402
from db import skills  # noqa: E402
from db import span_pursuits  # noqa: E402
from db import war_engine as we  # noqa: E402
from db import world_paths  # noqa: E402

PASS = 0
FAIL = 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}" + (f" -- {detail}" if detail else ""))


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _derive_of(conn, cid, name):
    """The derivation alone (skills._derive with the soul's own traits, roles
    and blood), without writing - what an unset skill WOULD settle to."""
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.visible_traits, "
               "c.hidden_traits, c.physical_traits, c.roles, "
               "coalesce(c.is_noble, false)", {"c": cid})
    if not row:
        return None
    traits = list(row[0] or []) + list(row[1] or []) + list(row[2] or [])
    return skills._derive(name, cid, traits, row[3] or [], bool(row[4]))


def _open_copy():
    src = (
        os.environ.get("SOVEREIGN_PROBE_SRC_DB")
        or os.environ.get("SOVEREIGN_PROBE_WORLD")
        or (
            os.path.join(os.environ["SOVEREIGN_WORLD_DIR"], "world.kuzu")
            if os.environ.get("SOVEREIGN_WORLD_DIR")
            else ""
        )
        or world_paths.db_file()
    )
    work_root = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.mkdtemp(
        prefix="knights_growth_probe_"
    )
    os.makedirs(work_root, exist_ok=True)
    dst_dir = os.path.join(work_root, "world_copy")
    if os.path.exists(dst_dir):
        shutil.rmtree(dst_dir)
    os.makedirs(dst_dir, exist_ok=True)
    if os.path.isdir(src):
        shutil.copytree(src, dst_dir, dirs_exist_ok=True)
        db_path = os.path.join(dst_dir, "world.kuzu")
    else:
        db_path = os.path.join(dst_dir, "world.kuzu")
        shutil.copy2(src, db_path)
        if os.path.exists(src + ".wal"):
            shutil.copy2(src + ".wal", db_path + ".wal")
    db = kuzu.Database(db_path)
    conn = kuzu.Connection(db)
    return db, conn, work_root


def _mint_test_knight(conn, cid, name, keep_id, age=30, today_date=datetime.date(1066, 9, 15), martial=-1):
    knights._ensure_home_col(conn)
    skills.ensure_schema(conn)
    dob = datetime.date(today_date.year - int(age), 1, 1)
    pg.insert_placeholder_char(
        conn,
        cid,
        name,
        dob,
        "Male",
        is_noble=True,
        roles=["Resident", "Household", "Household Knight"],
        dynasty="of Growthbrook",
    )
    conn.execute(
        "MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
        "CREATE (c)-[:LOCATED_IN]->(l)",
        {"c": cid, "l": keep_id},
    )
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.home_id = $h, c.martial = $m",
        {"c": cid, "h": keep_id, "m": int(martial)},
    )
    knights.assign_bed_for(conn, cid, keep_id)
    return cid


def _cleanup_char(conn, cid):
    conn.execute("MATCH (c:Character {id: $c}) DETACH DELETE c", {"c": cid})


def main():
    db, conn, _work_root = _open_copy()
    print("knights_growth_probe against world copy")

    fe.configure(conn)
    we.ensure_schema(conn)
    skills.ensure_schema(conn)

    pid = knights.player_id(conn)
    top_tid = lieges.top_title(conn, pid)
    fort_id = knights.seat_fort_of(conn, top_tid, holder_cid=pid)
    keep_id = knights.keep_of_fort(conn, fort_id) or fort_id
    base_date = hg._game_date(conn)

    knights.backfill_fort_knight_homes(conn, fort_id)
    knights.migrate_player(conn, title_id=top_tid)

    # ------------------------------------------------------------------
    # 1. THE DOOR: skills.add_skill materialises an unset skill and clamps
    # ------------------------------------------------------------------
    print("\n[1] skills.add_skill materialises unset skills, clamps 0..20, and never re-derives")
    k_door = _mint_test_knight(
        conn, "ch_probe_kg_door", "Sir Aldric of Growthbrook", keep_id,
        age=28, today_date=base_date, martial=-1,
    )
    conn.execute(
        "MATCH (c:Character {id: $c}) "
        "SET c.martial = -1, c.stewardship = -1, c.diplomacy = -1, "
        "    c.intrigue = -1, c.learning = -1, "
        "    c.visible_traits = ['Brave'], c.physical_traits = ['Strong']",
        {"c": k_door},
    )
    raw_before = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.martial", {"c": k_door})[0]
    derived_m = _derive_of(conn, k_door, "martial")
    after_plus_one = skills.add_skill(conn, k_door, "martial", 1, "test_materialise")
    stored_after = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.martial", {"c": k_door})[0]
    check(
        "add_skill materialises an unset (-1) skill via skill_of before applying delta",
        raw_before == -1 and after_plus_one == min(20, derived_m + 1) and stored_after == after_plus_one,
        f"raw_before={raw_before} derived={derived_m} after={after_plus_one} stored={stored_after}",
    )

    # Changing traits after materialisation does NOT re-derive the stored skill
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.visible_traits = ['Craven'], c.physical_traits = ['Frail']",
        {"c": k_door},
    )
    check(
        "stored skill is never re-derived after traits change",
        skills.skill_of(conn, k_door, "martial") == after_plus_one,
        f"skill_of={skills.skill_of(conn, k_door, 'martial')} expected={after_plus_one}",
    )

    # Clamp 0..20
    clamped_hi = skills.add_skill(conn, k_door, "martial", 50, "test_clamp_hi")
    clamped_lo = skills.add_skill(conn, k_door, "martial", -50, "test_clamp_lo")
    check(
        "add_skill clamps to 0..20 at both ends",
        clamped_hi == 20 and clamped_lo == 0,
        f"hi={clamped_hi} lo={clamped_lo}",
    )

    # All 5 skills work through add_skill
    all_five_ok = True
    for sk in skills.SKILLS:
        conn.execute(f"MATCH (c:Character {{id: $c}}) SET c.{sk} = -1", {"c": k_door})
        d_sk = _derive_of(conn, k_door, sk)
        v_sk = skills.add_skill(conn, k_door, sk, 2, "test_all_five")
        if v_sk != min(20, d_sk + 2):
            all_five_ok = False
    check(
        "all 5 skills in skills.SKILLS materialise and update through add_skill",
        all_five_ok,
    )

    # ------------------------------------------------------------------
    # 2. SPAN WRITE SITES: both player and NPC pastime writes use add_skill
    # ------------------------------------------------------------------
    print("\n[2] span_pursuits skill write sites route through skills.add_skill")
    bump_src = inspect.getsource(span_pursuits._bump_char_skill_once)
    full_span_src = inspect.getsource(span_pursuits)
    check(
        "span_pursuits._bump_char_skill_once calls skills.add_skill and has no raw SET c.<skill>",
        "add_skill(" in bump_src
        and "SET c." not in bump_src
        and "SET c.{skill" not in full_span_src
        and all(f"SET c.{sk}" not in full_span_src for sk in skills.SKILLS),
        bump_src,
    )

    conn.execute("MATCH (c:Character {id: $c}) SET c.martial = -1", {"c": pid})
    p_derived = _derive_of(conn, pid, "martial")
    span_box = {"pursuit": "practice_arms", "days": 30, "skill_bumps": {}}
    b1 = span_pursuits._bump_char_skill_once(
        conn, span_box, pid, "martial", 1, "pastime:practice_arms"
    )
    p_after_1 = skills.skill_of(conn, pid, "martial")
    b2 = span_pursuits._bump_char_skill_once(
        conn, span_box, pid, "martial", 1, "pastime:practice_arms"
    )
    p_after_2 = skills.skill_of(conn, pid, "martial")
    check(
        "player pastime write site materialises + bumps once via add_skill and enforces once-per-span",
        b1 == 1 and p_after_1 == min(20, p_derived + 1) and b2 == 0 and p_after_2 == p_after_1,
        f"b1={b1} p_after_1={p_after_1} b2={b2} p_after_2={p_after_2}",
    )

    conn.execute("MATCH (c:Character {id: $c}) SET c.stewardship = -1", {"c": k_door})
    npc_derived = _derive_of(conn, k_door, "stewardship")
    b_npc_1 = span_pursuits._bump_char_skill_once(
        conn, span_box, k_door, "stewardship", 1, "npc_pastime:keep_accounts"
    )
    npc_after_1 = skills.skill_of(conn, k_door, "stewardship")
    b_npc_2 = span_pursuits._bump_char_skill_once(
        conn, span_box, k_door, "stewardship", 1, "npc_pastime:keep_accounts"
    )
    npc_after_2 = skills.skill_of(conn, k_door, "stewardship")
    check(
        "NPC pastime write site materialises + bumps once via add_skill and enforces once-per-span",
        b_npc_1 == 1 and npc_after_1 == min(20, npc_derived + 1) and b_npc_2 == 0 and npc_after_2 == npc_after_1,
        f"b_npc_1={b_npc_1} npc_after_1={npc_after_1} b_npc_2={b_npc_2} npc_after_2={npc_after_2}",
    )

    # ------------------------------------------------------------------
    # 3. BATTLE: blooded (1/2) > won (1/3) > lost (1/5), keyed & state-persisted
    # ------------------------------------------------------------------
    print("\n[3] war_engine post-battle knight growth (blooded 1/2, won 1/3, lost 1/5)")
    n_trials = 600
    blooded_hits = 0
    won_hits = 0
    lost_hits = 0

    for i in range(n_trials):
        # First battle ("blooded"): battles count before == 0
        conn.execute("MATCH (c:Character {id: $c}) SET c.battles = 0, c.last_battle = ''", {"c": k_door})
        conn.execute("MATCH (c:Character {id: $c}) SET c.martial = 8", {"c": k_door})
        we._knight_post_battle(
            conn, k_door, "war_probe_k7", f"bat_trial_{i}", won=False
        )
        if skills.skill_of(conn, k_door, "martial") == 9:
            blooded_hits += 1

        # Veteran won battle: battles count before >= 1
        conn.execute("MATCH (c:Character {id: $c}) SET c.battles = 2, c.last_battle = ''", {"c": k_door})
        conn.execute("MATCH (c:Character {id: $c}) SET c.martial = 8", {"c": k_door})
        we._knight_post_battle(
            conn, k_door, "war_probe_k7", f"bat_trial_{i}", won=True
        )
        if skills.skill_of(conn, k_door, "martial") == 9:
            won_hits += 1

        # Veteran lost battle: battles count before >= 1 (use a fresh trait check for growth)
        conn.execute("MATCH (c:Character {id: $c}) SET c.battles = 2, c.last_battle = ''", {"c": k_door})
        conn.execute(
            "MATCH (c:Character {id: $c}) SET c.martial = 8, c.physical_traits = ['Old Wound']",
            {"c": k_door},
        )
        we._knight_post_battle(
            conn, k_door, "war_probe_k7", f"bat_trial_{i}", won=False
        )
        if skills.skill_of(conn, k_door, "martial") == 9:
            lost_hits += 1

    blooded_rate = blooded_hits / float(n_trials)
    won_rate = won_hits / float(n_trials)
    lost_rate = lost_hits / float(n_trials)
    check(
        "first battle blooding (~1/2) is more likely than a later battle (~1/3 won, ~1/5 lost)",
        0.42 <= blooded_rate <= 0.58 and blooded_rate > won_rate,
        f"blooded={blooded_rate:.3f} ({blooded_hits}/{n_trials}) won={won_rate:.3f}",
    )
    check(
        "a won battle (~1/3) grows more than a lost battle (~1/5)",
        0.26 <= won_rate <= 0.41 and 0.14 <= lost_rate <= 0.26 and won_rate > lost_rate,
        f"won={won_rate:.3f} ({won_hits}/{n_trials}) lost={lost_rate:.3f} ({lost_hits}/{n_trials})",
    )

    # The battle count lives on the SOUL (c.battles), never in war_state (the
    # war ledger holds only an engagement's facts); a battle already applied
    # to a knight is a no-op (crash-replay / engaged + passive paths).
    conn.execute("MATCH (c:Character {id: $c}) SET c.battles = 0, c.last_battle = ''", {"c": k_door})
    we._knight_post_battle(conn, k_door, "war_persist", "bat_1", won=True)
    we._knight_post_battle(conn, k_door, "war_persist", "bat_1", won=True)
    we._knight_post_battle(conn, k_door, "war_persist", "bat_2", won=False)
    ws_after = we._load_state(conn) or {}
    check(
        "the battle count lives on the knight (c.battles), a replayed battle counts once, and war_state holds none",
        we.knight_battles_of(conn, k_door) == 2 and "knight_battles" not in ws_after,
        f"battles={we.knight_battles_of(conn, k_door)} ws_keys={sorted(ws_after)[:8]}",
    )

    # K3 lost-battle lance casualties in _knight_post_battle:
    # A lost battle rolls 0..2 men lost via h01('knight_battle_lance|war|battle|cid')
    # and updates c.lance_men via knights.set_lance_men(why='battle'), idempotent with
    # c.last_battle; a won battle costs 0 men.
    loss_counts = {0: 0, 1: 0, 2: 0}
    won_loss_any = False
    for i in range(300):
        conn.execute("MATCH (c:Character {id: $c}) SET c.battles = 1, c.last_battle = ''", {"c": k_door})
        knights.set_lance_men(conn, k_door, 4, why="probe_reset")
        res_l = we._knight_post_battle(conn, k_door, "war_k3_lance", f"bat_l_{i}", won=False)
        rem_l = knights.lance_men(conn, k_door)
        diff_l = 4 - rem_l
        if diff_l in loss_counts and res_l.get("lance_lost") == diff_l:
            loss_counts[diff_l] += 1
        conn.execute("MATCH (c:Character {id: $c}) SET c.battles = 1, c.last_battle = ''", {"c": k_door})
        knights.set_lance_men(conn, k_door, 4, why="probe_reset")
        res_w = we._knight_post_battle(conn, k_door, "war_k3_lance", f"bat_w_{i}", won=True)
        if knights.lance_men(conn, k_door) != 4 or res_w.get("lance_lost", 0) != 0:
            won_loss_any = True
    check(
        "lost battle deducts 0..2 lance men (each outcome ~1/3) via set_lance_men(why='battle'); won battle deducts 0",
        sum(loss_counts.values()) == 300
        and all(loss_counts[d] >= 60 for d in (0, 1, 2))
        and not won_loss_any,
        f"loss_counts={loss_counts} won_loss_any={won_loss_any}",
    )

    bkey_idemp = next(
        f"bat_idemp_{i}" for i in range(50)
        if int(we.h01(f"knight_battle_lance|war_k3_idemp|bat_idemp_{i}|{k_door}") * 3) > 0
    )
    conn.execute("MATCH (c:Character {id: $c}) SET c.battles = 1, c.last_battle = ''", {"c": k_door})
    knights.set_lance_men(conn, k_door, 4, why="probe_idemp")
    r_id1 = we._knight_post_battle(conn, k_door, "war_k3_idemp", bkey_idemp, won=False)
    men_id1 = knights.lance_men(conn, k_door)
    r_id2 = we._knight_post_battle(conn, k_door, "war_k3_idemp", bkey_idemp, won=False)
    men_id2 = knights.lance_men(conn, k_door)
    check(
        "lost-battle lance loss is idempotent with c.last_battle guard on replay",
        r_id1.get("lance_lost", 0) > 0
        and men_id1 == 4 - r_id1["lance_lost"]
        and r_id2.get("lance_lost", 0) == 0
        and men_id2 == men_id1,
        f"r1={r_id1} men1={men_id1} r2={r_id2} men2={men_id2}",
    )

    # ------------------------------------------------------------------
    # 4. WOUNDS: Old Wound stamped on lost battle (1 in 20), costs -1..-2 once
    # ------------------------------------------------------------------
    print("\n[4] Old Wound stamping on lost battles and single martial penalty")
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.martial = -1, c.physical_traits = [], c.visible_traits = []",
        {"c": k_door},
    )
    d_unwounded = _derive_of(conn, k_door, "martial")
    delta_w1 = we._stamp_knight_old_wound(conn, k_door, "war_w1", "bat_w1")
    row_w1 = _one(
        conn,
        "MATCH (c:Character {id: $c}) RETURN c.martial, c.physical_traits",
        {"c": k_door},
    )
    m_after_w1, ptraits_w1 = int(row_w1[0]), list(row_w1[1] or [])
    d_with_wound_trait = _derive_of(conn, k_door, "martial")
    delta_w2 = we._stamp_knight_old_wound(conn, k_door, "war_w2", "bat_w2")
    m_after_w2 = skills.skill_of(conn, k_door, "martial")
    check(
        "Old Wound stamps c.physical_traits and costs -1 or -2 martial via add_skill once",
        (
            "Old Wound" in ptraits_w1
            and delta_w1 in (-1, -2)
            and m_after_w1 == max(0, d_unwounded + delta_w1)
            and delta_w2 == 0
            and m_after_w2 == m_after_w1
        ),
        f"d0={d_unwounded} delta1={delta_w1} m1={m_after_w1} delta2={delta_w2} m2={m_after_w2} traits={ptraits_w1}",
    )
    check(
        "skills._derive never counts Old Wound (no double penalty)",
        d_with_wound_trait == d_unwounded,
        f"d_with_wound={d_with_wound_trait} d_unwounded={d_unwounded}",
    )

    # Check 1-in-20 rate on lost battles vs 0 on won battles
    wound_trials = 1000
    lost_wounds = 0
    won_wounds = 0
    for i in range(wound_trials):
        conn.execute(
            "MATCH (c:Character {id: $c}) SET c.martial = 10, c.physical_traits = []",
            {"c": k_door},
        )
        res_l = we._knight_post_battle(
            conn, k_door, "war_wound_rate", f"bat_wl_{i}",
            won=False,
        )
        if res_l["wounded"]:
            lost_wounds += 1
        conn.execute(
            "MATCH (c:Character {id: $c}) SET c.martial = 10, c.physical_traits = []",
            {"c": k_door},
        )
        res_w = we._knight_post_battle(
            conn, k_door, "war_wound_rate", f"bat_ww_{i}",
            won=True,
        )
        if res_w["wounded"]:
            won_wounds += 1
    wound_rate = lost_wounds / float(wound_trials)
    check(
        "Old Wound triggers at ~1 in 20 on lost battles and never on won battles",
        0.025 <= wound_rate <= 0.080 and won_wounds == 0,
        f"lost_rate={wound_rate:.3f} ({lost_wounds}/{wound_trials}) won_wounds={won_wounds}",
    )

    # ------------------------------------------------------------------
    # 5. MONTHLY: drill ('hard' ~ 2x 'some', 'none' = 0) and age (30 vs 60)
    # ------------------------------------------------------------------
    print("\n[5] Monthly drill growth ('hard' ~ 2x 'some') and age decline (30 vs 50 vs 60)")
    k_30 = _mint_test_knight(
        conn, "ch_probe_kg_age30", "Sir Young of Growthbrook", keep_id,
        age=30, today_date=base_date, martial=10,
    )
    k_50 = _mint_test_knight(
        conn, "ch_probe_kg_age50", "Sir Mid of Growthbrook", keep_id,
        age=50, today_date=base_date, martial=10,
    )
    k_60 = _mint_test_knight(
        conn, "ch_probe_kg_age60", "Sir Old of Growthbrook", keep_id,
        age=60, today_date=base_date, martial=10,
    )

    st = fe._load_state(conn)
    knights.sync(conn, st, top_tid)
    mil_book = st.setdefault("military", {}).setdefault(top_tid, {})
    mil_book["patrol_cids"] = []
    mil_book["escort_cids"] = []

    n_months = 480
    gains_none = 0
    gains_some = 0
    gains_hard = 0
    declines_30 = 0
    declines_50 = 0
    declines_60 = 0

    for m_idx in range(n_months):
        m_key = f"1066-m-{m_idx}"
        for kc in (k_30, k_50, k_60):
            conn.execute("MATCH (c:Character {id: $c}) SET c.martial = 10", {"c": kc})
        mil_book["drill"] = "none"
        out_none = knights.knights_growth_month(conn, top_tid, st, day_ord=m_key)
        gains_none += len(out_none["drill"])
        aged_ids = {cid for cid, _ in out_none["age"]}
        if k_30 in aged_ids:
            declines_30 += 1
        if k_50 in aged_ids:
            declines_50 += 1
        if k_60 in aged_ids:
            declines_60 += 1

        for kc in (k_30, k_50, k_60):
            conn.execute("MATCH (c:Character {id: $c}) SET c.martial = 10", {"c": kc})
        mil_book["drill"] = "some"
        out_some = knights.knights_growth_month(conn, top_tid, st, day_ord=m_key)
        gains_some += sum(1 for cid, _ in out_some["drill"] if cid in (k_30, k_50, k_60))

        for kc in (k_30, k_50, k_60):
            conn.execute("MATCH (c:Character {id: $c}) SET c.martial = 10", {"c": kc})
        mil_book["drill"] = "hard"
        out_hard = knights.knights_growth_month(conn, top_tid, st, day_ord=m_key)
        gains_hard += sum(1 for cid, _ in out_hard["drill"] if cid in (k_30, k_50, k_60))

    ratio_hard_some = (gains_hard / float(gains_some)) if gains_some > 0 else 0.0
    check(
        "drill 'none' never grows; 'hard' (1/12) grows about twice 'some' (1/24) over a long run",
        gains_none == 0 and gains_some >= 35 and 1.5 <= ratio_hard_some <= 2.6,
        f"none={gains_none} some={gains_some} hard={gains_hard} ratio={ratio_hard_some:.2f}",
    )
    check(
        "a 30-year-old never declines; a 50-year-old (~1/36) and 60-year-old (~1/24) do",
        declines_30 == 0 and declines_50 >= 5 and declines_60 > declines_50,
        f"age30={declines_30} age50={declines_50} age60={declines_60}",
    )

    # Patrol hook check (1 in 4)
    patrol_hits = 0
    for i in range(400):
        conn.execute("MATCH (c:Character {id: $c}) SET c.martial = 8", {"c": k_30})
        if knights.on_patrol_fight_survived(conn, k_30, f"pf_{i}") == 9:
            patrol_hits += 1
    patrol_rate = patrol_hits / 400.0
    check(
        "K4 hook knights.on_patrol_fight_survived grows martial at ~1 in 4",
        0.18 <= patrol_rate <= 0.32,
        f"patrol_rate={patrol_rate:.3f} ({patrol_hits}/400)",
    )

    # Verify finance_military.month_step calls knights.knights_growth_month
    ms_src = inspect.getsource(fm.month_step)
    check(
        "finance_military.month_step calls knights.knights_growth_month",
        "knights_growth_month" in ms_src,
    )

    # K4 death side: death_engine._scrub_journeys and _scrub_visits scrub "knights"
    from db import death_engine as de
    de.ensure_schema(conn)
    orig_j = de._load_blob(conn, "journeys")
    orig_v = de._load_blob(conn, "noble_visits")
    try:
        de._save_blob(
            conn,
            "journeys",
            [
                {
                    "v": 2,
                    "is_player": True,
                    "char_id": pid,
                    "from": fort_id,
                    "party": {
                        "leader": pid,
                        "companions": [],
                        "guards": [],
                        "knights": [k_30, k_50],
                        "wounded": [k_30],
                    },
                    "visit": {
                        "companions": [],
                        "guards": [],
                        "knights": [k_30, k_50],
                        "home_locs": {k_30: keep_id, k_50: keep_id},
                        "beds": {},
                    },
                }
            ],
        )
        de._save_blob(
            conn,
            "noble_visits",
            [
                {
                    "leader": pid,
                    "companions": [],
                    "guards": [],
                    "knights": [k_30, k_50],
                    "home_locs": {k_30: keep_id, k_50: keep_id},
                    "beds": {},
                }
            ],
        )
        de._scrub_journeys(conn, k_30)
        de._scrub_visits(conn, k_30)
        j_after = de._load_blob(conn, "journeys")[0]
        v_after = de._load_blob(conn, "noble_visits")[0]
        check(
            "death_engine._scrub_journeys and _scrub_visits scrub 'knights' from party and visit lists",
            j_after["party"]["knights"] == [k_50]
            and j_after["party"]["wounded"] == []
            and j_after["visit"]["knights"] == [k_50]
            and v_after["knights"] == [k_50],
            f"j={j_after} v={v_after}",
        )
    finally:
        de._save_blob(conn, "journeys", orig_j)
        de._save_blob(conn, "noble_visits", orig_v)

    for c_del in (k_door, k_30, k_50, k_60):
        _cleanup_char(conn, c_del)
    knights.sync_player_titles(conn)

    conn.close()
    db.close()

    print(f"\n{PASS} passed, {FAIL} failed")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
