"""
Fight law probe — guards, deeds, wergild, challenges, trial by combat, and
arm-wrestling (Epic B, Phase B5).

THE LAWS THIS PINS
------------------------------------------------------------------------------
  P1  The five new deed kinds (`spared_foe`, `struck_yielding`, `duel_fought`,
      `refused_challenge`, `looted_dead`) exist in `deed_catalog.CATALOG` with
      explicit `case=False` and in `virtues.DEED_VIRTUES`.
  P2  Fists fight (`kind == "brawl"`) with a guard in the room: the guard
      watches on exchange 1 (`guards_join` returns `[]`, does not join the
      fighters) and witnesses the resulting `brawl` deed.
  P3  Steel fight (`dl >= 1`): the guard in the room joins against the one who
      drew first with `aim == "subdue"`.
  P4  Hesitation before a ruler: when a living title holder drew steel, a
      common guard joins more rarely (`h01 < 0.25`, seeded).
  P5  A guard never joins against his own lord (the fort's ruler) or the
      ruler's spouse/children.
  P6  `record()` of a lawful duel death (`duel_yield` / `duel_death` / `trial`)
      records `duel_slaying` (`case=False`) and pays wergild to the victim's
      eldest kin with `slayer_gold + kin_gold` conserved before and after, and
      the shortfall recorded as `OWES_DEBT`.
  P7  `record()` of an unlawful open-fight death records `murder` (`case=True`).
  P8  `arm_wrestle` moves the exact wager from loser to winner via
      `purse.transfer` (coin conserved).
  P9  `challenge` and `trial_by_combat` (plus `shire_session` / `moot_session`
      hooks) settle through the court's own verdict path.

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe fight_law_probe
"""
import datetime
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

import main  # noqa: E402
from db import deed_catalog  # noqa: E402
from db import deeds  # noqa: E402
from db import fight  # noqa: E402
from db import fight_law  # noqa: E402
from db import justice_engine as je  # noqa: E402
from db import justice_model as jm  # noqa: E402
from db import moot_session as ms  # noqa: E402
from db import purse as coin  # noqa: E402
from db import shire_session as ss  # noqa: E402
from db import virtues as V  # noqa: E402
from db.placeholder_generator import insert_placeholder_char  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(
        ("PASS " if cond else "FAIL ")
        + name
        + (f" — {detail}" if detail and not cond else ""),
        flush=True,
    )


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


conn = main.conn
fight.configure(conn)
deeds.configure(conn)
je.ensure_schema(conn)


# --- P1: Five new deed kinds in the catalogue with case=False ----------------
_NEW_FIVE = (
    "spared_foe",
    "struck_yielding",
    "duel_fought",
    "refused_challenge",
    "looted_dead",
)
check(
    "P1a all five new fight deed kinds exist in deed_catalog.CATALOG",
    all(k in deed_catalog.CATALOG for k in _NEW_FIVE),
    str([k for k in _NEW_FIVE if k not in deed_catalog.CATALOG]),
)
check(
    "P1b all five new fight deed kinds have case=False and are not in CASE_KINDS",
    all(deed_catalog.CATALOG[k].case is False for k in _NEW_FIVE)
    and all(k not in deeds.CASE_KINDS.values() for k in _NEW_FIVE),
    str({k: deed_catalog.CATALOG[k].case for k in _NEW_FIVE}),
)
check(
    "P1c all five new fight deed kinds have DEED_VIRTUES entries matching spec",
    V.DEED_VIRTUES.get("spared_foe") == (("Compassionate",), ())
    and V.DEED_VIRTUES.get("struck_yielding") == ((), ("Compassionate", "Just"))
    and V.DEED_VIRTUES.get("duel_fought") == (("Brave",), ())
    and V.DEED_VIRTUES.get("refused_challenge") == ((), ("Brave",))
    and V.DEED_VIRTUES.get("looted_dead") == ((), ("Just",)),
    str({k: V.DEED_VIRTUES.get(k) for k in _NEW_FIVE}),
)


# --- Stage fixtures in a real keep room --------------------------------------
pid, pname = rows(
    "MATCH (c:Character) WHERE 'Player' IN c.roles "
    "RETURN c.id, c.name ORDER BY c.id LIMIT 1"
)[0]

# Find a room inside the player's seat fortification so the fort has a ruler.
room_rows = rows(
    "MATCH (p:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode)"
    "-[:CAPITAL_LOCATION]->(cap:LocationNode) "
    "OPTIONAL MATCH (cap)-[:CONTAINS]->(f:LocationNode {type: 'Fortification'}) "
    "RETURN coalesce(f.id, cap.id) ORDER BY t.id LIMIT 1",
    {"p": pid},
)
fort_id = room_rows[0][0] if room_rows else ""
r_rows = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(:LocationNode)"
    "-[:CONTAINS]->(r:LocationNode {type: 'Room'}) "
    "RETURN r.id ORDER BY r.id LIMIT 1",
    {"f": fort_id},
)
if not r_rows:
    r_rows = rows(
        "MATCH (r:LocationNode {type: 'Room'}) RETURN r.id ORDER BY r.id LIMIT 1"
    )
ROOM = r_rows[0][0]


def _mint(cid: str, name: str, *, roles=None, noble=False, gold=100, traits=None):
    conn.execute("MATCH (c:Character {id: $id}) DETACH DELETE c", {"id": cid})
    insert_placeholder_char(
        conn,
        cid,
        name,
        datetime.date(1036, 5, 1),
        "Male",
        is_noble=noble,
        roles=list(roles or ["Resident"]),
    )
    conn.execute(
        "MATCH (c:Character {id: $id}) "
        "SET c.gold = $g, c.visible_traits = $vt, c.is_placeholder = false",
        {"id": cid, "g": int(gold), "vt": list(traits or [])},
    )
    conn.execute(
        "MATCH (c:Character {id: $id}), (r:LocationNode {id: $r}) "
        "CREATE (c)-[:LOCATED_IN]->(r)",
        {"id": cid, "r": ROOM},
    )


_mint("fl_brawler_a", "Wulfstan", roles=["Resident"], gold=80)
_mint("fl_brawler_b", "Oswin", roles=["Resident"], gold=80)
_mint("fl_guard_1", "Godric the Watchman", roles=["Guard", "Resident"], gold=50)
_mint("fl_watcher_1", "Edith", roles=["Servant", "Resident"], gold=20)
_mint("fl_foreign_ruler", "Earl Sweyn", roles=["Noble"], noble=True, gold=500)
_mint("fl_kin_1", "Aelfric", roles=["Resident"], noble=False, gold=40)
_mint("fl_duelist_a", "Sir Ranulf", roles=["Knight", "Resident"], noble=True, gold=75, traits=["Brave"])
_mint("fl_duelist_b", "Sir Leofric", roles=["Knight", "Resident"], noble=True, gold=60, traits=["Calm"])

# Give fl_foreign_ruler a dummy TitleNode so he is a living title holder (ruler)
# who is NOT the ruler of `fort_id`.
conn.execute("MATCH (t:TitleNode {id: 'title_fl_probe_foreign'}) DETACH DELETE t")
conn.execute(
    "CREATE (t:TitleNode {id: 'title_fl_probe_foreign', name: 'Earldom of Probe', "
    "tier: 'County', gold: 0, military_strength: 0, succession_law: 'primogeniture', "
    "polygon: '', arms: '', independent_since: 0})"
)
conn.execute(
    "MATCH (c:Character {id: 'fl_foreign_ruler'}), "
    "(t:TitleNode {id: 'title_fl_probe_foreign'}) "
    "CREATE (c)-[:HOLDS_TITLE]->(t)"
)

locs = {
    "fl_brawler_a": ROOM,
    "fl_brawler_b": ROOM,
    "fl_guard_1": ROOM,
    "fl_watcher_1": ROOM,
    "fl_foreign_ruler": ROOM,
    pid: ROOM,
}
now_min = 10 * 1440 + 720  # noon


# --- P2: Fists fight with a guard in the room -> watcher, does not join ------
onl = fight_law.onlookers(
    conn,
    ROOM,
    exclude={"fl_brawler_a", "fl_brawler_b", "fl_foreign_ruler", pid},
    locations=locs,
    now_min=now_min,
)
check(
    "P2a onlookers classifies the guard and watcher in the room",
    "fl_guard_1" in onl["guards"] and "fl_watcher_1" in onl["watchers"],
    str(onl),
)

brawl_fight = {
    "fight_id": "fl_probe_brawl_1",
    "kind": "brawl",
    "room_id": ROOM,
    "exchange": 1,
    "drew_first": "",
    "a": ["fl_brawler_a"],
    "b": ["fl_brawler_b"],
    "fighters": {
        "fl_brawler_a": {"side": "a", "weapon": "fists", "out": False, "sev_taken": 0},
        "fl_brawler_b": {"side": "b", "weapon": "fists", "out": False, "sev_taken": 0},
    },
    "ended": False,
}
j_fists = fight_law.guards_join(conn, brawl_fight, now_min, locations=locs)
check(
    "P2b fists fight with a guard in the room: guard watches and does not join on exchange 1",
    j_fists == [],
    str(j_fists),
)


# --- P3: Steel fight -> guard joins against the one who drew first -----------
steel_fight = {
    "fight_id": "fl_probe_steel_1",
    "kind": "steel",
    "room_id": ROOM,
    "exchange": 1,
    "drew_first": "fl_brawler_a",
    "a": ["fl_brawler_a"],
    "b": ["fl_brawler_b"],
    "fighters": {
        "fl_brawler_a": {"side": "a", "weapon": "sword", "out": False, "sev_taken": 0},
        "fl_brawler_b": {"side": "b", "weapon": "fists", "out": False, "sev_taken": 0},
    },
    "ended": False,
}
j_steel = fight_law.guards_join(conn, steel_fight, now_min, locations=locs)
check(
    "P3 steel fight: guard joins against the one who drew first (side 'b') with aim 'subdue'",
    ("fl_guard_1", "b", "subdue") in j_steel,
    str(j_steel),
)


# --- P4: Ruler who drew -> joining is rarer (seeded 0.25 hesitation) ---------
ruler_joins = 0
for i in range(40):
    rf = {
        "fight_id": f"fl_probe_ruler_{i}",
        "kind": "steel",
        "room_id": ROOM,
        "exchange": 1,
        "drew_first": "fl_foreign_ruler",
        "a": ["fl_foreign_ruler"],
        "b": ["fl_brawler_b"],
        "fighters": {
            "fl_foreign_ruler": {"side": "a", "weapon": "sword", "out": False, "sev_taken": 0},
            "fl_brawler_b": {"side": "b", "weapon": "fists", "out": False, "sev_taken": 0},
        },
        "ended": False,
    }
    res_j = fight_law.guards_join(conn, rf, now_min, locations=locs)
    if any(g == "fl_guard_1" for g, _s, _a in res_j):
        ruler_joins += 1
check(
    "P4 a ruler who drew steel: common guard hesitates (joins rarely, ~25% of seeded trials)",
    0 < ruler_joins < 25,
    f"joined in {ruler_joins}/40 seeded trials",
)


# --- P5: A guard never joins against his own lord ----------------------------
conn.execute(
    "MATCH (c:Character {id: 'fl_guard_1'}) SET c.serves_cid = $p",
    {"p": pid},
)
own_lord_joins = 0
for i in range(20):
    lf = {
        "fight_id": f"fl_probe_ownlord_{i}",
        "kind": "steel",
        "room_id": ROOM,
        "exchange": 1,
        "drew_first": pid,
        "a": [pid],
        "b": ["fl_brawler_b"],
        "fighters": {
            pid: {"side": "a", "weapon": "sword", "out": False, "sev_taken": 0},
            "fl_brawler_b": {"side": "b", "weapon": "fists", "out": False, "sev_taken": 0},
        },
        "ended": False,
    }
    res_l = fight_law.guards_join(conn, lf, now_min, locations=locs)
    if any(g == "fl_guard_1" for g, _s, _a in res_l):
        own_lord_joins += 1
check(
    "P5 a guard never joins against his own lord",
    own_lord_joins == 0,
    f"joined {own_lord_joins}/20 times",
)


# --- P6: record() of a duel death pays wergild (coin conserved + OWES_DEBT) --
# Link fl_kin_1 as parent of fl_brawler_b (ceorl, wergild 200d).
# Give slayer fl_brawler_a 80d and kin fl_kin_1 40d -> total 120d before & after;
# 80d paid immediately, 120d shortfall recorded as OWES_DEBT.
conn.execute(
    "MATCH (p:Character {id: 'fl_kin_1'}), (c:Character {id: 'fl_brawler_b'}) "
    "CREATE (p)-[:IS_PARENT_OF]->(c)"
)
conn.execute("MATCH (c:Character {id: 'fl_brawler_a'}) SET c.gold = 80")
conn.execute("MATCH (c:Character {id: 'fl_kin_1'}) SET c.gold = 40")

before_slayer = je._gold_of(conn, "fl_brawler_a")
before_kin = je._gold_of(conn, "fl_kin_1")
before_sum = before_slayer + before_kin

duel_death_outcome = {
    "fight_id": "fl_probe_duel_death_1",
    "kind": "duel_death",
    "room_id": ROOM,
    "ended_by": "dead",
    "winner_side": "a",
    "drew_first": "fl_brawler_a",
    "fighters": {
        "fl_brawler_a": {
            "side": "a",
            "sev_dealt": 4,
            "sev_taken": 1,
            "dead": False,
            "fled": False,
            "yielded": False,
            "spared": False,
            "restrained": False,
            "weapon": "sword",
            "struck_yielding": False,
        },
        "fl_brawler_b": {
            "side": "b",
            "sev_dealt": 1,
            "sev_taken": 4,
            "dead": True,
            "fled": False,
            "yielded": False,
            "spared": False,
            "restrained": False,
            "weapon": "sword",
            "struck_yielding": False,
        },
    },
    "log": [],
}
duel_dids = fight_law.record(conn, duel_death_outcome, now_min, [], locations=locs)
after_slayer = je._gold_of(conn, "fl_brawler_a")
after_kin = je._gold_of(conn, "fl_kin_1")
after_sum = after_slayer + after_kin

debt_rows = rows(
    "MATCH (a:Character {id: 'fl_brawler_a'})-[d:OWES_DEBT]->"
    "(b:Character {id: 'fl_kin_1'}) "
    "WHERE d.kind = 'wergild' RETURN d.pence ORDER BY d.case_id"
)
expected_wergild = int(jm.WERGILD["ceorl"])  # 200d
check(
    "P6a duel death records duel_slaying (and no murder case)",
    any((deeds.get(conn, d) or {}).get("kind") == "duel_slaying" for d in duel_dids)
    and not any((deeds.get(conn, d) or {}).get("kind") == "murder" for d in duel_dids),
    str([deeds.get(conn, d) for d in duel_dids]),
)
check(
    "P6b duel death wergild conserves coin (slayer purse + kin purse unchanged)",
    before_sum == after_sum and after_slayer == 0 and after_kin == 120,
    f"before=({before_slayer}, {before_kin}) after=({after_slayer}, {after_kin})",
)
check(
    "P6c duel death wergild records the shortfall as OWES_DEBT to eldest kin",
    bool(debt_rows) and int(debt_rows[-1][0]) == expected_wergild - 80,
    f"debt_rows={debt_rows}, expected={expected_wergild - 80}",
)


# --- P7: Unlawful open-fight death records murder ----------------------------
open_death_outcome = {
    "fight_id": "fl_probe_open_death_1",
    "kind": "steel",
    "room_id": ROOM,
    "ended_by": "dead",
    "winner_side": "a",
    "drew_first": "fl_duelist_a",
    "fighters": {
        "fl_duelist_a": {
            "side": "a",
            "sev_dealt": 4,
            "sev_taken": 0,
            "dead": False,
            "fled": False,
            "yielded": False,
            "spared": False,
            "restrained": False,
            "weapon": "sword",
            "struck_yielding": False,
        },
        "fl_duelist_b": {
            "side": "b",
            "sev_dealt": 0,
            "sev_taken": 4,
            "dead": True,
            "fled": False,
            "yielded": False,
            "spared": False,
            "restrained": False,
            "weapon": "sword",
            "struck_yielding": False,
        },
    },
    "log": [],
}
murder_dids = fight_law.record(
    conn, open_death_outcome, now_min + 25, [], locations=locs
)
check(
    "P7 unlawful open-fight death records a murder deed",
    any((deeds.get(conn, d) or {}).get("kind") == "murder" for d in murder_dids),
    str([deeds.get(conn, d) for d in murder_dids]),
)


# --- P8: arm_wrestle moves the wager exactly (coin conserved) ----------------
conn.execute("MATCH (c:Character {id: 'fl_duelist_a'}) SET c.gold = 50")
conn.execute("MATCH (c:Character {id: 'fl_duelist_b'}) SET c.gold = 50")
bal_a0 = coin.balance(conn, (coin.CHAR, "fl_duelist_a"))
bal_b0 = coin.balance(conn, (coin.CHAR, "fl_duelist_b"))
aw = fight_law.arm_wrestle(conn, "fl_duelist_a", "fl_duelist_b", 15, now_min + 30)
bal_a1 = coin.balance(conn, (coin.CHAR, "fl_duelist_a"))
bal_b1 = coin.balance(conn, (coin.CHAR, "fl_duelist_b"))
win_bal = coin.balance(conn, (coin.CHAR, aw["winner"]))
los_bal = coin.balance(conn, (coin.CHAR, aw["loser"]))
check(
    "P8 arm_wrestle moves the exact wager from loser to winner (coin conserved)",
    aw["wager"] == 15
    and aw["margin"] >= 1
    and win_bal == 65
    and los_bal == 35
    and (bal_a0 + bal_b0) == (bal_a1 + bal_b1),
    f"aw={aw} win_bal={win_bal} los_bal={los_bal}",
)


# --- P9: challenge & trial_by_combat through court verdict path --------------
_mint("fl_craven", "Osbert the Timid", roles=["Noble"], noble=True, gold=100, traits=["Craven"])
ch_ref = fight_law.challenge(conn, "fl_duelist_a", "fl_craven", "duel_yield", now_min + 40)
check(
    "P9a Craven target refuses challenge outside court and records refused_challenge",
    ch_ref["accepted"] is False
    and bool(ch_ref["deed_id"])
    and (deeds.get(conn, ch_ref["deed_id"]) or {}).get("kind") == "refused_challenge",
    str(ch_ref),
)
ch_acc = fight_law.challenge(conn, "fl_craven", "fl_duelist_a", "duel_yield", now_min + 45)
check(
    "P9b Brave target accepts challenge",
    ch_acc["accepted"] is True and ch_acc["deed_id"] is None,
    str(ch_acc),
)

# Trial by combat on a hall case for a knight accused by a living noble.
county_id = je.county_of(conn, fort_id) or ""
conn.execute("MATCH (k:CaseNode {id: 'case_fl_probe_tbc'}) DELETE k")
conn.execute(
    "CREATE (k:CaseNode {id: 'case_fl_probe_tbc', state: 'accused', "
    "crime: 'assault', accused_id: 'fl_duelist_a', accuser_id: 'fl_duelist_b', "
    "victim_id: 'fl_duelist_b', fort_id: $f, county_id: $c, court: 'hall', "
    "event_id: 'fl_probe_tbc', deed_id: '', minted_minute: $m, detail: '{}'})",
    {"f": fort_id, "c": county_id, "m": int(now_min)},
)
ms.demand_trial_by_combat("case_fl_probe_tbc", True)
tbc_res = ms.trial_by_combat_for_case(conn, "case_fl_probe_tbc", now_min + 60)
settled_k = je.case_of(conn, "case_fl_probe_tbc")
check(
    "P9c trial_by_combat settles the case through the court's own verdict path",
    bool(tbc_res)
    and tbc_res.get("ok") is True
    and tbc_res.get("verdict") in ("acquitted", "guilty")
    and settled_k["state"] == "settled"
    and bool((settled_k.get("detail_obj") or {}).get("doom_applied")),
    f"tbc_res={tbc_res} case={settled_k}",
)


# --- P10: R2-fix checks ------------------------------------------------------
onl_with_player = fight_law.onlookers(conn, ROOM, exclude=(), locations=locs, now_min=now_min)
bj_with_player = fight_law.brawl_joiners(conn, brawl_fight, now_min, locations=locs)
check(
    "P10a onlookers and brawl_joiners never return the player as a joiner",
    pid not in onl_with_player["guards"]
    and pid not in onl_with_player["watchers"]
    and all(c != pid for c, _s in bj_with_player),
    f"onl={onl_with_player} bj={bj_with_player}",
)

ch_ruler_ref = fight_law.challenge(conn, "fl_brawler_a", "fl_foreign_ruler", "duel_yield", now_min + 70)
ch_death_ref = fight_law.challenge(conn, "fl_duelist_a", "fl_craven", "duel_death", now_min + 75)
check(
    "P10b ruler refuses non-ruler without shame and refusing duel_death carries no shame",
    ch_ruler_ref["accepted"] is False
    and ch_ruler_ref["deed_id"] is None
    and ch_death_ref["accepted"] is False
    and ch_death_ref["deed_id"] is None,
    f"ruler={ch_ruler_ref} death={ch_death_ref}",
)

aw_same = fight_law.arm_wrestle(conn, "fl_brawler_a", "fl_brawler_a", 10, now_min + 80)
conn.execute("MATCH (c:Character {id: 'fl_brawler_a'}) SET c.gold = 5")
aw_poor = fight_law.arm_wrestle(conn, "fl_brawler_a", "fl_brawler_b", 20, now_min + 81)
check(
    "P10c arm_wrestle refuses identical contestants and wagers either side cannot cover",
    aw_same.get("ok") is False
    and aw_poor.get("ok") is False
    and aw_poor.get("wager") == 0,
    f"same={aw_same} poor={aw_poor}",
)

# Commoner accuser vs noble accused is eligible for trial_by_combat, and champion is chosen.
# Mint a fresh living noble accused here (do not reuse fl_duelist_a, who fought a lethal
# sword trial in P9c — can_trial_by_combat deliberately requires both sides to be alive).
_mint("fl_noble_accused", "Sir Godwine", roles=["Knight", "Resident"], noble=True, gold=75, traits=["Brave"])
_mint("fl_common_accuser", "Ceorl Hod", roles=["Resident"], noble=False, gold=30)
_mint("fl_champ", "Osric the Tall", roles=["Guard", "Resident"], noble=False, gold=30)
conn.execute(
    "MATCH (c:Character {id: 'fl_champ'}) SET c.serves_cid = 'fl_common_accuser', c.martial = 18"
)
conn.execute("MATCH (k:CaseNode {id: 'case_fl_probe_tbc2'}) DELETE k")
conn.execute(
    "CREATE (k:CaseNode {id: 'case_fl_probe_tbc2', state: 'accused', "
    "crime: 'assault', accused_id: 'fl_noble_accused', accuser_id: 'fl_common_accuser', "
    "victim_id: 'fl_common_accuser', fort_id: $f, county_id: $c, court: 'hall', "
    "event_id: 'fl_probe_tbc2', deed_id: '', minted_minute: $m, detail: '{}'})",
    {"f": fort_id, "c": county_id, "m": int(now_min)},
)
can_common = fight_law.can_trial_by_combat(conn, "case_fl_probe_tbc2")
tbc2 = fight_law.trial_by_combat(conn, "case_fl_probe_tbc2", now_min + 90)
check(
    "P10d can_trial_by_combat allows commoner accuser vs noble accused and picks household champion with sword",
    can_common is True
    and tbc2.get("ok") is True
    and tbc2.get("champion") == "fl_champ"
    and ((tbc2.get("outcome") or {}).get("fighters") or {}).get("fl_champ", {}).get("weapon") == "sword",
    f"can={can_common} tbc2={tbc2}",
)

# Guard joins FOR own lord at once when foe holds steel, even if foe is a foreign ruler
lord_attacked = {
    "fight_id": "fl_probe_lord_def",
    "kind": "steel",
    "room_id": ROOM,
    "exchange": 1,
    "drew_first": "fl_foreign_ruler",
    "a": ["fl_foreign_ruler"],
    "b": [pid],
    "fighters": {
        "fl_foreign_ruler": {"side": "a", "weapon": "sword", "out": False, "sev_taken": 0},
        pid: {"side": "b", "weapon": "fists", "out": False, "sev_taken": 0},
    },
    "ended": False,
}
j_for_lord = fight_law.guards_join(conn, lord_attacked, now_min, locations=locs)
check(
    "P10e guard joins FOR his own lord at once with no ruler hesitation when foe holds steel",
    ("fl_guard_1", "b", "subdue") in j_for_lord,
    str(j_for_lord),
)

# Widow wergild fallback when MARRIED_TO was already turned into WIDOW_OF
_mint("fl_widow_1", "Hilda", roles=["Resident"], noble=False, gold=10)
_mint("fl_slain_husband", "Eadric", roles=["Resident"], noble=False, gold=0)
conn.execute(
    "MATCH (c:Character {id: 'fl_slain_husband'}) SET c.is_dead = true"
)
conn.execute(
    "MATCH (w:Character {id: 'fl_widow_1'}), (h:Character {id: 'fl_slain_husband'}) "
    "CREATE (w)-[:WIDOW_OF]->(h)"
)
conn.execute("MATCH (c:Character {id: 'fl_brawler_a'}) SET c.gold = 50")
wg_res = fight_law._pay_duel_wergild(conn, "fl_brawler_a", "fl_slain_husband", "fl_widow_test", 10)
check(
    "P10f _pay_duel_wergild falls back to living WIDOW_OF spouse",
    wg_res.get("kin") == "fl_widow_1" and wg_res.get("paid") == 50,
    str(wg_res),
)

# --- P11 (on-foot P2.1a, S3.6): same_room reads Settlement nodes via DB fallback ---
_settles = [r[0] for r in rows(
    "MATCH (l:LocationNode) WHERE l.type = 'Settlement' RETURN l.id ORDER BY l.id LIMIT 2"
)]
if len(_settles) < 2:
    from db import generate_on_demand as _god_fl
    while len(_settles) < 2:
        _sid = f"loc_fl_settle_{len(_settles)}"
        _god_fl._insert_nodes_edges(conn, [{
            "id": _sid, "name": f"Probe Town {len(_settles)}", "type": "Settlement",
            "x": 0.0, "y": 0.0, "elevation": 0.0,
            "local_x": 0.0, "local_y": 0.0, "width": 10.0, "height": 10.0,
            "z_level": 0, "polygon": "[]", "blob": {},
        }], [])
        _settles.append(_sid)
_sa, _sb = _settles[0], _settles[1]
import move_engine as _me_fl  # noqa: E402
_live_locs = _me_fl._get_locations()
for _c in ("fl_duelist_a", "fl_duelist_b"):
    if isinstance(_live_locs, dict):
        _live_locs.pop(_c, None)
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
                 {"c": _c})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                 "CREATE (c)-[:LOCATED_IN]->(l)", {"c": _c, "l": _sa})
same_settle = fight_law.same_room(conn, "fl_duelist_a", "fl_duelist_b", locations={})
room_a_out = fight_law._room_of(conn, "fl_duelist_a", locations={})
conn.execute("MATCH (c:Character {id: 'fl_duelist_b'})-[r:LOCATED_IN]->(:LocationNode) DELETE r")
conn.execute("MATCH (c:Character {id: 'fl_duelist_b'}), (l:LocationNode {id: $l}) "
             "CREATE (c)-[:LOCATED_IN]->(l)", {"l": _sb})
diff_settle = fight_law.same_room(conn, "fl_duelist_a", "fl_duelist_b", locations={})
check(
    "P11 same_room on two souls LOCATED_IN one Settlement is True, on two Settlements False",
    room_a_out == _sa and same_settle is True and diff_settle is False,
    f"room_a={room_a_out} same={same_settle} diff={diff_settle}",
)


print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
