"""
Esteem wiring probe - the esteem-flags epic P3: deeds.react, life_deeds.know and
familiarity.ensure_fact reach virtues.judge (2026-10-20).

On its own tiny Kuzu database (the real schema, never the live world). Pins:
  1. B1 - a feast / a gift to another / prisoner_released / battle_fought move
     esteem for a valuer of the matching pole, THROUGH deeds.learn -> react,
     past react's gift/beneficiary early return (a gift to another reaches it).
  2. WEIGHT - a deed SEEN moves twice what one TOLD does.
  3. PARTIES - both actor and partner are judged; the knower never judges
     themself; intimacy between a MARRIED pair moves nothing.
  4. GRACE - a gift to an envier (graced) can win them over.
  5. HIDDEN TRAITS - learning one judges it ONCE; an appended second quote judges
     only the NEW trait; via='known' / 'claimed' judge nothing; the vampire path
     (crime_actions BITE_FACT_CLAIM) discloses 'Vampire'; the Player as knower
     or viewer moves nothing.
  6. life_deeds.know feels a virtuous kind by default (DEED_VIRTUES_LIVE).
  7. react()'s opinion/trust/fear effect for a theft is unchanged (pinned
     numbers: a victim's opinion -30, trust -25, no fear), with or without
     values.

    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe esteem_wiring_probe
"""
import contextlib
import io
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu                                  # noqa: E402
from db import probe_fixtures  # noqa: E402
from db import schema                        # noqa: E402
from db import virtues as V                  # noqa: E402
from db import deeds                         # noqa: E402
from db import life_deeds                    # noqa: E402
from db import familiarity as fam            # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    msg = name + (f" ({detail})" if detail and not cond else "")
    (PASSED if cond else FAILED).append(msg)
    print(("PASS " if cond else "FAIL ") + msg)


_work = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.gettempdir()
_tmp = tempfile.mkdtemp(prefix="esteemwire_", dir=_work)
_db = kuzu.Database(os.path.join(_tmp, "ew"))
conn = kuzu.Connection(_db)
with contextlib.redirect_stdout(io.StringIO()):
    schema.apply_schema(conn)
    schema.ensure_migrations(conn)
    deeds.ensure_schema(conn)
    fam.ensure_schema(conn)
conn.execute("CREATE (:GameState {id: 'game', current_date: date('1066-06-01'), "
             "current_time: 600, current_mode: '', world_name: '', "
             "country_style: ''})")
V.reset_tallies()


def mk(cid, values=(), vis=(), hidden=(), outlook=50, roles=("Noble",),
       gender="Male"):
    probe_fixtures.create_cypher(conn,
        "CREATE (:Character {id: $i, name: $i, dob: date('1030-01-01'), "
        "gender: $g, sexuality: 'Heterosexual', stress: 40, piety: 0, "
        "is_noble: true, is_placeholder: false, roles: $r, goals: [], "
        "visible_traits: $t, hidden_traits: $h, values: $v, outlook: $o, "
        "soul: ''})",
        {"i": cid, "g": gender, "r": list(roles), "t": list(vis),
         "h": list(hidden), "v": list(values), "o": outlook})


def mkdeed(did, kind, roles, crime_key="", victim=""):
    conn.execute("CREATE (:Deed {id: $d, kind: $k, crime_key: $c, "
                 "victim_id: $v, origin: 'play', minute: 1000})",
                 {"d": did, "k": kind, "c": crime_key, "v": victim})
    for cid, role in roles.items():
        conn.execute("MATCH (c:Character {id: $c}), (d:Deed {id: $d}) "
                     "CREATE (c)-[:INVOLVED_IN {role: $r}]->(d)",
                     {"c": cid, "d": did, "r": role})


def esteem(a, b):
    return V.esteem_row(conn, a, b)["score"]


def edge(a, b, tbl):
    r = conn.execute(f"MATCH (x:Character {{id:$a}})-[e:{tbl}]->"
                     f"(y:Character {{id:$b}}) RETURN e.score", {"a": a, "b": b})
    return r.get_next()[0] if r.has_next() else None


def learn(k, did, via):
    return deeds.learn(conn, k, did, via, 1000, queue=False)


GRACIOUS = ["Craven", "Humble", "Content", "Compassionate", "Forgiving",
            "Trusting", "Loyal"]

# ------------------------------------------------ 1. B1 + 2. weight (a gift)
mk("giver")
mk("other")
mk("greedy_saw", values=["Greedy"])
mk("greedy_told", values=["Greedy"])
mkdeed("d_gift", "gift", {"giver": "actor", "other": "beneficiary"})
learn("greedy_saw", "d_gift", "saw")
learn("greedy_told", "d_gift", "told")
s, t = esteem("greedy_saw", "giver"), esteem("greedy_told", "giver")
check("1. a gift to ANOTHER reaches judge (past react's beneficiary return): a "
      "Greedy valuer thinks the giver a fool",
      s == -V.ESTEEM_STEP, f"saw {s}")
check("2. a deed SEEN moves twice what a told one does",
      t == -round(V.ESTEEM_STEP * V.W_SECONDHAND) and s == 2 * t, f"{s} vs {t}")

mk("sponsor")
mk("generous_v", values=["Brave", "Compassionate", "Greedy"])
mkdeed("d_feast", "feast", {"sponsor": "actor"})
learn("generous_v", "d_feast", "saw")
check("1. a feast reaches judge (Greedy valuer: a spendthrift)",
      esteem("generous_v", "sponsor") == -V.ESTEEM_STEP,
      str(esteem("generous_v", "sponsor")))

mk("warrior")
mkdeed("d_battle", "battle_fought", {"warrior": "actor"})
mk("brave_v", values=["Brave"])
learn("brave_v", "d_battle", "saw")
check("1. battle_fought raises a Brave valuer's esteem",
      esteem("brave_v", "warrior") > 0, str(esteem("brave_v", "warrior")))

mk("merciful")
mk("captive_x")
mkdeed("d_rel", "prisoner_released",
       {"merciful": "actor", "captive_x": "victim"})
mk("comp_v", values=["Compassionate"])
learn("comp_v", "d_rel", "saw")
check("1. prisoner_released raises a Compassionate valuer's esteem",
      esteem("comp_v", "merciful") > 0, str(esteem("comp_v", "merciful")))

# ------------------------------------------- 3. parties, married, self-judge
mk("lover_a", gender="Male")
mk("lover_b", gender="Female")
mk("chaste_v", values=["Chaste"])
mkdeed("d_aff", "intimacy", {"lover_a": "actor", "lover_b": "partner"})
learn("chaste_v", "d_aff", "saw")
check("3. both actor and partner are judged (intimacy, unmarried)",
      esteem("chaste_v", "lover_a") < 0 and esteem("chaste_v", "lover_b") < 0,
      f"{esteem('chaste_v', 'lover_a')} {esteem('chaste_v', 'lover_b')}")

mk("spouse_a")
mk("spouse_b", gender="Female")
for x, y in (("spouse_a", "spouse_b"), ("spouse_b", "spouse_a")):
    conn.execute("MATCH (a:Character {id:$a}), (b:Character {id:$b}) "
                 "CREATE (a)-[:MARRIED_TO]->(b)", {"a": x, "b": y})
mkdeed("d_wed_night", "intimacy",
       {"spouse_a": "actor", "spouse_b": "partner"})
mk("chaste_v2", values=["Chaste"])
learn("chaste_v2", "d_wed_night", "saw")
check("3. intimacy between a MARRIED pair moves nothing",
      not V.esteem_row(conn, "chaste_v2", "spouse_a")["exists"]
      and not V.esteem_row(conn, "chaste_v2", "spouse_b")["exists"])

mk("selfish", values=["Greedy"])
mkdeed("d_self", "gift", {"selfish": "actor", "giver": "partner"})
deeds.react(conn, "selfish", "d_self")
check("3. the knower never judges themself (a doer-knower moves nothing of "
      "themself; the other doer is judged)",
      not V.esteem_row(conn, "selfish", "selfish")["exists"]
      and V.esteem_row(conn, "selfish", "giver")["exists"])

# ------------------------------------------------------------------ 4. grace
mk("envier", values=["Brave"], vis=GRACIOUS, outlook=100)
mk("lord")
conn.execute("MATCH (a:Character {id:'envier'}), (b:Character {id:'lord'}) "
             "CREATE (a)-[:ESTEEM_OF {score: 15, reproach: true, "
             "admires: false, rolled: 'Generous'}]->(b)")
mkdeed("d_grace", "gift", {"lord": "actor", "envier": "beneficiary"})
learn("envier", "d_grace", "saw")
row = V.esteem_row(conn, "envier", "lord")
check("4. a gift to an envier (graced) wins them over: reproach cleared, "
      "admires set", row["admires"] and not row["reproach"], str(row))

# ------------------------------------------------------------ 5. hidden traits
mk("heretic_s", hidden=["Heretic", "Thief", "Vampire"])
mk("zhv", values=["Zealous", "Honest"])
fam.ensure_fact(conn, "zhv", "heretic_s", "hidden_trait", via="told",
                claim="Heretic")
check("5. learning a hidden trait judges it ONCE (Zealous: Heretic -STEP)",
      esteem("zhv", "heretic_s") == -V.ESTEEM_STEP,
      str(esteem("zhv", "heretic_s")))
fam.ensure_fact(conn, "zhv", "heretic_s", "hidden_trait", via="told",
                claim="Heretic")
check("5. the same claim again judges nothing",
      esteem("zhv", "heretic_s") == -V.ESTEEM_STEP)
fam.ensure_fact(conn, "zhv", "heretic_s", "hidden_trait", via="told",
                claim="Thief")
check("5. an appended second quote judges only the NEW trait (Honest: Thief)",
      esteem("zhv", "heretic_s") == -2 * V.ESTEEM_STEP,
      str(esteem("zhv", "heretic_s")))

mk("kv", values=["Zealous"])
fam.ensure_fact(conn, "kv", "heretic_s", "hidden_trait", via="known",
                claim="Heretic")
check("5. via='known' (household seeding) judges nothing",
      not V.esteem_row(conn, "kv", "heretic_s")["exists"])
mk("cv", values=["Zealous"])
fam.ensure_fact(conn, "cv", "heretic_s", "hidden_trait", via="claimed",
                claim="Heretic")
check("5. via='claimed' judges nothing",
      not V.esteem_row(conn, "cv", "heretic_s")["exists"])

mk("vamp_v", values=["Zealous"])
from db import crime_actions                 # noqa: E402
fam.ensure_fact(conn, "vamp_v", "heretic_s", "hidden_trait", via="witnessed",
                claim=crime_actions.BITE_FACT_CLAIM)
check("5. the vampire path (BITE_FACT_CLAIM) discloses 'Vampire' and judges it",
      fam.disclosed_items(conn, "vamp_v", "heretic_s", "hidden_trait",
                          ["Heretic", "Thief", "Vampire"], strict=True)
      == ["Vampire"] and esteem("vamp_v", "heretic_s") == -V.ESTEEM_STEP,
      str(esteem("vamp_v", "heretic_s")))

mk("pl", values=["Zealous"], roles=("Player",))
fam.ensure_fact(conn, "pl", "heretic_s", "hidden_trait", via="told",
                claim="Heretic")
learn("pl", "d_gift", "saw")
check("5. the Player as viewer/knower moves nothing",
      conn.execute("MATCH (:Character {id:'pl'})-[e:ESTEEM_OF]->() "
                   "RETURN count(*)").get_next()[0] == 0)

# --------------------------------------------------- 6. life_deeds.know feels
mk("w1", values=["Greedy"])
mkdeed("d_know", "gift", {"giver": "actor"})
life_deeds.know(conn, "d_know", ["w1"], 1000, via="saw", kind="gift")
check("6. life_deeds.know feels a virtuous kind by default",
      esteem("w1", "giver") == -V.ESTEEM_STEP, str(esteem("w1", "giver")))
mk("w2", values=["Greedy"])
mkdeed("d_know2", "wedding", {"giver": "actor"})
life_deeds.know(conn, "d_know2", ["w2"], 1000, via="saw", kind="wedding")
check("6. a blameless kind is still not felt",
      not V.esteem_row(conn, "w2", "giver")["exists"])

# ------------------------------------------- 7. react unchanged for a theft
mk("thief")
mk("victim_nov")
mk("victim_val", values=["Honest"])
mkdeed("d_theft1", "theft", {"thief": "actor"}, crime_key="theft",
       victim="victim_nov")
mkdeed("d_theft2", "theft", {"thief": "actor"}, crime_key="theft",
       victim="victim_val")
learn("victim_nov", "d_theft1", "saw")
learn("victim_val", "d_theft2", "saw")
for k in ("victim_nov", "victim_val"):
    check(f"7. theft: {k}'s opinion -30, trust -25, no fear (unchanged)",
          edge(k, "thief", "OPINION_OF") == -30
          and edge(k, "thief", "TRUST_OF") == -25
          and edge(k, "thief", "FEAR_OF") is None,
          f"{edge(k, 'thief', 'OPINION_OF')} {edge(k, 'thief', 'TRUST_OF')} "
          f"{edge(k, 'thief', 'FEAR_OF')}")
check("7. ...and the Honest victim's esteem fell besides",
      esteem("victim_val", "thief") < 0)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    for f in FAILED:
        print("FAILED:", f)
    sys.exit(1)
