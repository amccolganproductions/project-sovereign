"""
Vampire parley probe — the bite and consensual feeding inside a talk
(vampires epic, builder D; plans/vampires.md R6, R8, V6).

What this pins:

  a. The bite's dice: challenge.attempt_verdict("bite", drain|turn|kill)
     (kill lethal; no generic stake), might-like and HOSTILE, never an NPC
     `attempt` ctype; a vampire target is harder and never an automatic
     success; a soul in the biter's arms is easier; its own directive bands.
  b. parley_turn._settle_bite: success -> crime_actions.bite with the stake's
     kind, the victim never in `blocked`, the company always; a partial
     success only drains; a kill fills the violence slot as `killed` (the
     end-of-turn roster strike); a failure bites nothing and leaves one
     no-LLM memory. _run_challenge refuses the bite chip of a mortal.
  c. The client: the Bite tile carries a vampire-only predicate and the
     panel filters ATTEMPT_TILES by it (a source check); its stakes match.
  d. offer_neck / ask_drink are in all three registries and ONE_TURN_VERBS;
     the settle intercepts them BEFORE any pose; an accepted one calls
     crime_actions.bite(willing=True, kind="drain") (biter = the vampire);
     a declined one and a gate-closed one call nothing.
  e. The deed menu: the `bite` act variant (drain | turn, never kill) and
     the ask_drink offer exist only for a vampire speaker; offer_neck only
     toward a vampire the speaker KNOWS is one (a claimed fact is not
     knowledge); the plain offer enum never carries a feeding verb.
  f. execute_structured routes `bite` through crime_actions.bite and never
     asks it for a kill — least of all of the player. V9: it ROLLS first
     (crime_actions.attempt_bite); a failed roll bites nothing, the band is
     carried to the victim's next turn (parley_turn._npc_bite_carry), the
     biter is barred for a day and the menu then offers no bite at all.

crime_actions.bite is ALWAYS replaced by a recorder here (no soul is truly
bitten, turned or killed); db/vampire is stubbed only while builder C's
module is absent. Runs on a COPY of the world:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe vampire_parley_probe
"""
import inspect
import json
import os
import re
import sys
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main            # noqa: E402
import move_engine     # noqa: E402
import parley_turn as pt   # noqa: E402
import dialogue_actions as dax  # noqa: E402
import db              # noqa: E402
from db import challenge as ch      # noqa: E402
from db import contact_engine as ce  # noqa: E402
from db import crime_actions        # noqa: E402
from db import deed_menu            # noqa: E402
from db import handshake as hs      # noqa: E402
from db import idle_engine as ie    # noqa: E402
from db.ages import is_infant       # noqa: E402

# db/vampire (builder C) — stubbed only while it is absent.
try:
    from db import vampire as _vamp  # noqa: F401
    VAMP_STUB = False
except Exception:
    _vamp = types.ModuleType("db.vampire")
    _vamp.is_vampire = lambda hidden: "Vampire" in list(hidden or [])
    sys.modules["db.vampire"] = _vamp
    db.vampire = _vamp
    VAMP_STUB = True

PASSED, FAILED = [], []


def check(name, cond):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name)


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


conn = main.conn
print(f"(db/vampire {'STUBBED' if VAMP_STUB else 'real'})")

# --- crime_actions.bite: a recorder, always --------------------------------
BITES = []
BITE_RET = {}


def _fake_bite(conn_, biter_id, target_id, kind, room_id, now_min,
               events_out, blocked=None, willing=False, **kw):
    BITES.append({"biter": biter_id, "target": target_id, "kind": kind,
                  "room": room_id, "blocked": set(blocked or ()),
                  "willing": bool(willing)})
    r = {"ok": True, "kind": kind, "died": kind == "kill",
         "turned": kind == "turn", "witnesses": [], "reason": None}
    r.update(BITE_RET)
    events_out.append("the probe's journal line")
    return r


_orig_bite = getattr(crime_actions, "bite", None)
crime_actions.bite = _fake_bite
if _orig_bite is not None:
    _params = inspect.signature(_orig_bite).parameters
    check("0 crime_actions.bite takes what this builder passes",
          all(k in _params for k in ("blocked", "willing", "locations")))
else:
    print("(crime_actions.bite absent — builder C has not landed; recorder only)")

# --- the cast: the player's keep, three grown souls ------------------------
pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")[0][0]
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
check("0 the player stands in a keep room", bool(ROOM))
_today = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]


def _grown(dob):
    try:
        return not is_infant((_today - dob).days // 365) \
            and (_today - dob).days >= 17 * 365
    except Exception:
        return False


souls = [r[0] for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "RETURN c.id, c.dob ORDER BY c.id") if _grown(r[1])][:3]
V, K, U = souls          # the Vampire, the one who Knows, the Unknowing
for _c in (V, K, U):
    move_engine._write_both(_c, ROOM)
player, npcs = main.fetch_characters(conn)
by_id = {n["id"]: n for n in npcs}
check("0 the cast is in the room", all(c in by_id for c in (V, K, U)))

VAMP = dict(by_id[V], hidden_traits=["Vampire"])
KNOW = dict(by_id[K], hidden_traits=[])
UNK = dict(by_id[U], hidden_traits=[])
PLAYER_M = dict(player, hidden_traits=[])
PLAYER_V = dict(player, hidden_traits=["Vampire"])
ALL = [PLAYER_M, VAMP, KNOW, UNK]

# ===========================================================================
# a. The bite's dice
# ===========================================================================
print("\n--- a. the bite rule ---")
_v = {s: ch.attempt_verdict("bite", s) for s in ("drain", "turn", "kill")}
check("a1 every bite stake has a verdict",
      all(_v[s] and _v[s]["ctype"] == "bite" and _v[s]["stake"] == s
          for s in _v))
check("a2 tiers: drain < turn <= kill, kill lethal, no other lethal",
      ch.tier_rank(_v["drain"]["tier"]) < ch.tier_rank(_v["turn"]["tier"])
      <= ch.tier_rank(_v["kill"]["tier"])
      and _v["kill"]["lethal"] and not _v["drain"]["lethal"]
      and not _v["turn"]["lethal"])
check("a3 a generic stake is no bite", ch.attempt_verdict("bite", "small")
      is None and ch.attempt_verdict("bite", "grave") is None)
check("a4 the bite is might-like and HOSTILE",
      ch.CHALLENGE_RULES.get("bite") is ch._mod_might and "bite" in ch._HOSTILE)
check("a5 the bite is never an NPC attempt ctype",
      "bite" not in ch.NPC_ATTEMPT_CTYPES
      and "bite" not in deed_menu.ATTEMPT_CTYPES)

_orig_mv = ch._mod_violence
_orig_sb = hs.shared_bind
try:
    # An unwatched sleeper: _mod_violence says automatic success.
    ch._mod_violence = lambda *a, **k: (
        0, [{"name": "asleep, nobody awake", "mod": 0}], True)
    hs.shared_bind = lambda a, b: None
    r_m = ch.roll_challenge(conn, PLAYER_V, UNK, "bite", "average",
                            {"now_abs": 1000, "salt": "a6", "apply": False})
    r_v = ch.roll_challenge(conn, PLAYER_V, VAMP, "bite", "average",
                            {"now_abs": 1000, "salt": "a6", "apply": False})
    check("a6 a sleeping mortal: an automatic success",
          r_m.get("auto_success") is True and r_m["band"] == "success")
    check("a7 a sleeping VAMPIRE is still diced, harder",
          not r_v.get("auto_success") and r_v.get("roll") is not None
          and any(p["name"] == "a vampire's body"
                  and p["mod"] == ch.BITE_MODS["vampire_target"]
                  for p in r_v.get("breakdown") or []))
    # Awake, no body state — but in the biter's arms.
    ch._mod_violence = lambda *a, **k: (0, [], False)
    hs.shared_bind = lambda a, b: {"verb": "embrace", "partners": [a, b]}
    r_h = ch.roll_challenge(conn, PLAYER_V, UNK, "bite", "average",
                            {"now_abs": 1000, "salt": "a8", "apply": False})
    check("a8 a throat in the biter's arms is easier",
          any(p["name"] == "in your arms"
              and p["mod"] == ch.BITE_MODS["held_close"]
              for p in r_h.get("breakdown") or []))
    hs.shared_bind = lambda a, b: None
    r_n = ch.roll_challenge(conn, PLAYER_V, UNK, "bite", "average",
                            {"now_abs": 1000, "salt": "a8", "apply": False})
    check("a9 ...and not otherwise",
          not any(p["name"] == "in your arms"
                  for p in r_n.get("breakdown") or []))
finally:
    ch._mod_violence = _orig_mv
    hs.shared_bind = _orig_sb
check("a10 the bite speaks its own bands",
      ch._BAND_TARGET_BITE["success"] in ch.build_directive(
          "bite", "success", False)
      and ch._BAND_ACTOR_BITE["full_failure"] in ch.build_directive(
          "bite", "full_failure", True, target_name="X"))
check("a11 the bite's stake is said", ch.BITE_STAKE_WORDS["turn"]
      in ch.stake_clause("bite", "turn"))

# ===========================================================================
# b. _settle_bite and _run_challenge
# ===========================================================================
print("\n--- b. the settle ---")
M = types.SimpleNamespace(character_locations={pid: ROOM, V: ROOM, K: ROOM,
                                               U: ROOM},
                          character_moods={})
SESS = types.SimpleNamespace(members={V, K, U}, challenge_rolls={})


def _settle(stake, band, target=UNK):
    BITES.clear()
    out = []
    cls = ch.attempt_verdict("bite", stake)
    words = pt._settle_bite(M, conn, PLAYER_V, target, cls, {"band": band},
                            SESS, "probe", now_min=5000, out=out)
    return words, out, list(BITES)


w, out, b = _settle("drain", "success")
check("b1 a landed drain bites once, drain, unwilling",
      len(b) == 1 and b[0]["kind"] == "drain" and not b[0]["willing"]
      and b[0]["biter"] == pid and b[0]["target"] == U)
check("b2 the victim is never blocked; the company is",
      U not in b[0]["blocked"] and {V, K} <= b[0]["blocked"]
      and pid not in b[0]["blocked"])
check("b3 the world's words follow, and the slot carries the journal",
      bool(w) and out and out[0]["killed"] is False
      and out[0]["events"] == ["the probe's journal line"])
w, out, b = _settle("turn", "success")
check("b4 a landed turn asks for a turning",
      b and b[0]["kind"] == "turn" and ch.BITE_OUTCOME["turn"] in w)
w, out, b = _settle("kill", "partial_success")
check("b5 a partial success only drains, whatever was meant",
      b and b[0]["kind"] == "drain")
w, out, b = _settle("kill", "success")
check("b6 a landed kill: killed in the slot (the roster strike), the death "
      "words", b and b[0]["kind"] == "kill" and out and out[0]["killed"]
      and "THIS IS YOUR DEATH" in w)
BITE_RET.update({"ok": False, "reason": "refused by the probe"})
w, out, b = _settle("drain", "success")
BITE_RET.clear()
check("b7 a refused bite says nothing happened", w == "" and not out)
w, out, b = _settle("drain", "full_failure")
_mem = rows("MATCH (c:Character {id: $c})-[:HAS_MEMORY]->(m:MemoryNode) "
            "WHERE m.id = $m RETURN m.subjective_summary",
            {"c": U, "m": f"mem_bite_{U}_5000"})
check("b8 a failure bites nothing, and the target remembers it",
      not b and w == "" and bool(_mem))
M.character_locations[U] = "somewhere_else"
w, out, b = _settle("drain", "success")
M.character_locations[U] = ROOM
check("b9 out of reach: nothing", not b and w == "")

_orig_roll = ch.roll_challenge
try:
    ch.roll_challenge = lambda *a, **k: {
        "ctype": "bite", "tier": "average", "dc": 50, "roll": 10, "mod": 0,
        "total": 10, "margin": 40, "band": "success",
        "directive": "OUTCOME.", "breakdown": []}
    main.character_locations[U] = ROOM
    BITES.clear()
    _out = []
    d_m, r_m2 = pt._run_challenge(
        main, conn, None, PLAYER_M, UNK, "line", trade_side_effects=True,
        tag="probe", sess=SESS, attempt={"ctype": "bite", "stake": "drain"},
        player=PLAYER_M, violence_out=_out)
    check("b10 a MORTAL's bite chip is refused before any dice",
          d_m is None and r_m2 is None and not BITES)
    d_v, r_v2 = pt._run_challenge(
        main, conn, None, PLAYER_V, UNK, "line", trade_side_effects=True,
        tag="probe", sess=SESS, attempt={"ctype": "bite", "stake": "drain"},
        player=PLAYER_V, violence_out=_out)
    check("b11 a vampire's bite chip rolls and settles",
          bool(d_v) and len(BITES) == 1 and BITES[0]["kind"] == "drain")
finally:
    ch.roll_challenge = _orig_roll

# ===========================================================================
# c. The client (a source check)
# ===========================================================================
print("\n--- c. the tile predicate ---")
_ui = os.path.join(os.path.dirname(__file__), "..", "..", "game", "src", "ui")
_fd = open(os.path.join(_ui, "folioDeeds.ts"), encoding="utf-8").read()
_dp = open(os.path.join(_ui, "DialoguePanel.ts"), encoding="utf-8").read()
_att = _fd[_fd.index("export const ATTEMPT_TILES"):]
_att = _att[:_att.index("];")]
_bite_row = re.search(r"\{\s*key:\s*'bite'[^}]*\}", _att)
check("c1 the Bite tile exists, shown only to a vampire player",
      bool(_bite_row) and re.search(r"show:\s*\(c\)\s*=>\s*c\.playerVampire\s*[,}]",
                                    _bite_row.group(0)) is not None)
check("c2 tileShown honours the predicate",
      re.search(r"return\s*!t\.show\s*\|\|\s*t\.show\(ctx\)", _fd) is not None)
check("c3 the panel filters ATTEMPT_TILES by it",
      "ATTEMPT_TILES.filter((t) => tileShown(t, attemptCtx))" in _dp and "...this.tileCtx()" in _dp)   # C6a: attemptCtx = tileCtx + shopKeeper
check("c4 the panel's Offer drawer filters too",
      "g.tiles.filter((t) => tileShown(t, ctx))" in _dp)
_bs = _fd[_fd.index("export const BITE_STAKES"):]
_bs = _bs[:_bs.index("];")]
check("c5 the client's bite stakes are the server's",
      set(re.findall(r"key:\s*'(\w+)'", _bs)) == set(ch.BITE_STAKES))
_ask = re.search(r"\{\s*key:\s*'ask_drink'[^}]*\}", _fd)
_neck = re.search(r"\{\s*key:\s*'offer_neck'[^}]*\}", _fd)
check("c6 Ask to drink: a vampire lord only; Offer your throat: any lord "
      "who knows a vampire",
      bool(_ask) and "show: (c) => c.playerVampire" in _ask.group(0)
      and bool(_neck)
      and "show: (c) => c.knownVampire" in _neck.group(0))

# ===========================================================================
# d. The feeding verbs: registries, the gate, the settle
# ===========================================================================
print("\n--- d. consensual feeding ---")
check("d1 offer_neck / ask_drink in all three registries and one-turn",
      all(w in ce.HANDSHAKE_WHATS and w in deed_menu.OFFER_WHATS
          and w in dax._OFFER_WHATS and w in ce.ONE_TURN_VERBS
          for w in ("offer_neck", "ask_drink")))
check("d2 the three registries still agree (handshake_probe's pin)",
      tuple(deed_menu.OFFER_WHATS) == tuple(ce.HANDSHAKE_WHATS)
      and set(dax._OFFER_WHATS) == set(ce.HANDSHAKE_WHATS))
_src = inspect.getsource(hs.settle)
check("d3 the settle intercepts feeding BEFORE any pose or bed",
      # (the bed is the _settle_lie_together call: NEEDS_INTIMACY is also
      # named earlier, by bf1107 B-SCENE-3's declined-offer memo, which
      # is no bed)
      _src.index("FEEDING_VERBS") < _src.index("_settle_lie_together(")
      < _src.index("begin_pose"))

# Knowledge: K learned it (a told fact naming the Vampire); U was only TOLD
# a claim — a claim is not knowledge.
conn.execute(
    "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
    "CREATE (a)-[:KNOWS_FACT {key: 'hidden_trait', via: 'said', "
    "source_id: '', claim: 'Vampire', learned_minute: 0}]->(b)",
    {"a": K, "b": V})
conn.execute(
    "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
    "CREATE (a)-[:KNOWS_FACT {key: 'hidden_trait', via: 'claimed', "
    "source_id: '', claim: 'Vampire', learned_minute: 0}]->(b)",
    {"a": U, "b": V})
check("d4 knows_vampire: a learned fact naming it", hs.knows_vampire(conn, K, V))
check("d5 ...a claim is not knowledge", not hs.knows_vampire(conn, U, V))
KNOW_V = dict(KNOW, hidden_traits=["Vampire"])
UNK_V = dict(UNK, hidden_traits=["Vampire"])
check("d6 the gate: ask_drink from a vampire to a mortal or known vampire",
      hs.feeding_open(conn, "ask_drink", VAMP, UNK)
      and hs.feeding_open(conn, "ask_drink", KNOW_V, VAMP)
      and not hs.feeding_open(conn, "ask_drink", UNK_V, VAMP)
      and not hs.feeding_open(conn, "ask_drink", UNK, VAMP)
      and not hs.feeding_open(conn, "ask_drink", KNOW, UNK))
check("d7 the gate: offer_neck to a vampire the offerer KNOWS (mortal or vampire)",
      hs.feeding_open(conn, "offer_neck", KNOW, VAMP)
      and hs.feeding_open(conn, "offer_neck", KNOW_V, VAMP)
      and not hs.feeding_open(conn, "offer_neck", UNK_V, VAMP)
      and not hs.feeding_open(conn, "offer_neck", UNK, VAMP)
      and not hs.feeding_open(conn, "offer_neck", KNOW, UNK))

_poses = []
_orig_bp = ie.begin_pose
ie.begin_pose = lambda *a, **k: _poses.append(a)
LOCS = dict(main.character_locations)
LOCS.update({V: ROOM, K: ROOM, U: ROOM, pid: ROOM})
try:
    BITES.clear()
    s1 = hs.settle(conn, "offer_neck", KNOW, VAMP, True, 6000,
                   locations=LOCS, player_id=pid, tag="probe")
    check("d8 an accepted offer_neck: the VAMPIRE drinks, willing, drain",
          s1["done"] and len(BITES) == 1 and BITES[0]["biter"] == V
          and BITES[0]["target"] == K and BITES[0]["willing"]
          and BITES[0]["kind"] == "drain")
    check("d9 ...and no pose was begun", not _poses
          and s1["pose_engaged"] is None)
    BITES.clear()
    s2 = hs.settle(conn, "ask_drink", VAMP, UNK, True, 6000,
                   locations=LOCS, player_id=pid, tag="probe")
    check("d10 an accepted ask_drink: the asker drinks, willing, drain",
          s2["done"] and len(BITES) == 1 and BITES[0]["biter"] == V
          and BITES[0]["target"] == U and BITES[0]["willing"]
          and BITES[0]["kind"] == "drain")
    BITES.clear()
    s4 = hs.settle(conn, "offer_neck", UNK, VAMP, True, 6000,
                   locations=LOCS, player_id=pid, tag="probe")
    check("d12 the gate shut (he does not know): nothing, said so",
          not s4["done"] and not BITES and s4["line"])
    BITES.clear()
    BITE_RET.update({"ok": False, "reason": "not enough blood to spare"})
    s5 = hs.settle(conn, "offer_neck", KNOW_V, VAMP, True, 6000,
                   locations=LOCS, player_id=pid, tag="probe")
    BITE_RET.clear()
    check("d12b vamp-to-vamp low-blood refusal emits clear factual line",
          not s5["done"] and len(BITES) == 1
          and "too little blood to spare" in (s5.get("line") or ""))
    BITES.clear()
    # Declined ask_drink exposes VAMP to the target — use a scratch mortal so
    # UNK stays genuinely ignorant for the menu/fence checks below.
    _DECL = {"id": "vp_parley_decl", "name": "Decliner", "roles": [], "hidden_traits": []}
    from db import probe_fixtures as _pf_d11
    _pf_d11.create_cypher(
        conn,
        "CREATE (c:Character {id: 'vp_parley_decl', name: 'Decliner', gold: 0, "
        "roles: [], visible_traits: [], hidden_traits: [], physical_traits: [], "
        "physique: '', health: 100, temp_traits: '[]', secret: ''})", {})
    LOCS["vp_parley_decl"] = ROOM
    s3 = hs.settle(conn, "ask_drink", VAMP, _DECL, False, 6000,
                   locations=LOCS, player_id=pid, tag="probe")
    check("d11 declined: nothing bitten, vampire exposed to target",
          not s3["done"] and not BITES and s3["line"]
          and s3.get("vampire_exposed") is True
          and hs.knows_vampire(conn, "vp_parley_decl", V))
    check("d13 no feeding verb ever began a pose", not _poses)
finally:
    ie.begin_pose = _orig_bp

# ===========================================================================
# e. The deed menu
# ===========================================================================
print("\n--- e. the grammar ---")
SESS_M = types.SimpleNamespace(members={V, K, U})


def _menu(speaker):
    return deed_menu.build_deed_menu(conn, speaker, ALL, SESS_M,
                                     locations=LOCS)


def _variants(menu, verb, what=None):
    out = []
    for v in deed_menu.act_variants(menu):
        pr = v["properties"]
        if pr["verb"].get("const") != verb:
            continue
        if what is not None and pr.get("what", {}).get("enum") != [what]:
            continue
        out.append(v)
    return out


def _targets(menu, v):
    return {deed_menu.real_id(menu, a)
            for a in v["properties"]["target"]["enum"]}


mV, mK, mU = _menu(VAMP), _menu(KNOW), _menu(UNK)
_bv = _variants(mV, "bite")
check("e1 a vampire speaker has the bite act: drain | turn, never kill",
      len(_bv) == 1
      and _bv[0]["properties"]["do"]["enum"] == ["drain", "turn"]
      and _targets(mV, _bv[0]) >= {pid, K, U})
check("e2 a mortal speaker has no bite act",
      not _variants(mK, "bite") and not _variants(mU, "bite"))
_ad = _variants(mV, "offer", "ask_drink")
check("e3 ask_drink: a vampire's, at mortals",
      len(_ad) == 1 and _targets(mV, _ad[0]) >= {pid, K, U}
      and not _variants(mK, "offer", "ask_drink"))
_on = _variants(mK, "offer", "offer_neck")
_mKV = deed_menu.build_deed_menu(conn, KNOW_V, [PLAYER_M, VAMP, KNOW_V, UNK],
                                 SESS_M, locations=LOCS)
_mUV = deed_menu.build_deed_menu(conn, UNK_V, [PLAYER_M, VAMP, KNOW, UNK_V],
                                 SESS_M, locations=LOCS)
_on_kv = _variants(_mKV, "offer", "offer_neck")
_ad_kv = _variants(_mKV, "offer", "ask_drink")
_ad_uv = _variants(_mUV, "offer", "ask_drink")
check("e4 offer_neck & ask_drink: vampire-to-vampire open when known, shut when unknown",
      len(_on) == 1 and _targets(mK, _on[0]) == {V}
      and not _variants(mU, "offer", "offer_neck")
      and not _variants(mV, "offer", "offer_neck")
      and len(_on_kv) == 1 and _targets(_mKV, _on_kv[0]) == {V}
      and not _variants(_mUV, "offer", "offer_neck")
      and len(_ad_kv) == 1 and V in _targets(_mKV, _ad_kv[0])
      and len(_ad_uv) == 1 and V not in _targets(_mUV, _ad_uv[0]))
_plain = [v for v in deed_menu.act_variants(mK)
          if v["properties"]["verb"].get("const") == "offer"
          and len(v["properties"]["what"]["enum"]) > 1]
check("e5 the plain offer enum never carries a feeding verb",
      _plain and not (set(_plain[0]["properties"]["what"]["enum"])
                      & set(deed_menu.FEEDING_WHATS)))
check("e6 the act lines are said only when offered",
      deed_menu.VAMPIRE_BITE_ACT_LINE in deed_menu.menu_prompt_lines(mV)["people"]
      and deed_menu.VAMPIRE_OFFER_NECK_LINE in deed_menu.menu_prompt_lines(mK)["people"]
      and deed_menu.vampire_act_lines(mU) == "")
try:
    json.dumps(deed_menu.turn_schema(mV))
    json.dumps(deed_menu.turn_schema(mK))
    _ok = True
except Exception as _jx:
    print(f"  schema: {_jx}")
    _ok = False
check("e7 the turn schema builds for both", _ok)

# ===========================================================================
# f. execute_structured never kills — least of all the player
# ===========================================================================
print("\n--- f. the NPC's bite act ---")
_ROLLS = []
_orig_roll_f = ch.roll_challenge


def _roll_as(band):
    def _r(conn_, actor, target, ctype, tier, ctx=None):
        _ROLLS.append({"ctype": ctype, "tier": tier, "actor": actor.get("id"),
                       "target": (target or {}).get("id"),
                       "apply": (ctx or {}).get("apply")})
        return {"ctype": ctype, "tier": tier, "dc": 50, "roll": 20, "mod": 0,
                "total": 20, "margin": 30 if band == "success" else -30,
                "band": band, "directive": "OUTCOME.", "breakdown": []}
    return _r


_kinds = []
ch.roll_challenge = _roll_as("success")
try:
    for do in ("kill", "drain", "turn", ""):
        BITES.clear()
        res = dax.execute_structured(
            conn, VAMP, {"acts": [{"verb": "bite", "target": "c0", "do": do}]},
            mV, tag="probe")
        _kinds.append((do, [b["kind"] for b in BITES],
                       [r for r in res if r.get("kind") == "bite"]))
finally:
    ch.roll_challenge = _orig_roll_f
check("f0 the act ROLLS (V9): the bite's dice, at the player no sting",
      len(_ROLLS) == 4 and all(r["ctype"] == "bite" and r["actor"] == V
                               and r["target"] == pid
                               and r["apply"] is False for r in _ROLLS)
      and all(r[0].get("band") == "success" for _d, _k, r in _kinds if r))
check("f1 a bite at the player is never a kill",
      all(ks and "kill" not in ks for _d, ks, _r in _kinds))
check("f2 drain unless the act carries turn",
      [ks[0] for _d, ks, _r in _kinds] == ["drain", "drain", "turn", "drain"])
check("f3 the victim is not blocked, the biter neither",
      all(pid not in b["blocked"] and V not in b["blocked"] for b in BITES))
check("f4 a landed bite leaves its line and journal",
      all(r and r[0]["ok"] and r[0]["history_line"] and r[0]["events"]
          for _d, _k, r in _kinds))
BITES.clear()
dax.execute_structured(
    conn, KNOW, {"acts": [{"verb": "bite", "target": deed_menu.alias_for(
        mK, U), "do": "drain"}]}, mK, tag="probe")
check("f5 a mortal's bite act (fallback) is dropped", not BITES)
_r_on = dax.execute_structured(
    conn, UNK, {"acts": [{"verb": "offer", "target": deed_menu.alias_for(
        mU, V), "what": "offer_neck"}]}, mU, tag="probe")
check("f6 an offer_neck the fence never offered is dropped",
      not [r for r in _r_on if r.get("kind") == "handshake"])
_r_ok = dax.execute_structured(
    conn, KNOW, {"acts": [{"verb": "offer", "target": deed_menu.alias_for(
        mK, V), "what": "offer_neck"}]}, mK, tag="probe")
check("f7 ...and one it did offer is carried to the handshake",
      [r.get("verb") for r in _r_ok if r.get("kind") == "handshake"]
      == ["offer_neck"])

# V9: a failed roll bites nothing; the band is carried to the victim; the
# biter is barred for a day, and the menu offers no bite while it stands.
from db import vampire as _vamp_real  # noqa: E402
_vphys = rows("MATCH (c:Character {id: $c}) RETURN c.physique", {"c": V})
if not (_vphys and _vphys[0][0]):
    conn.execute("MATCH (c:Character {id: $c}) SET c.physique = $p",
                 {"c": V, "p": json.dumps({"height": "average"})})
_ROLLS.clear()
BITES.clear()
ch.roll_challenge = _roll_as("full_failure")
try:
    _rf = dax.execute_structured(
        conn, VAMP, {"acts": [{"verb": "bite", "target": deed_menu.alias_for(
            mV, U), "do": "drain"}]}, mV, tag="probe")
finally:
    ch.roll_challenge = _orig_roll_f
_rfb = [r for r in _rf if r.get("kind") == "bite"]
check("f8 a failed roll bites nothing, and says so",
      _ROLLS and not BITES and _rfb and not _rfb[0]["ok"]
      and _rfb[0]["band"] == "full_failure" and _rfb[0]["rolled"]
      and not _rfb[0]["history_line"])
_nowf = main.drama_engine.now_abs(conn) if hasattr(main, "drama_engine") \
    else None
if _nowf is None:
    from db import drama_engine as _de_f
    _nowf = _de_f.now_abs(conn)
check("f9 retired 24h cooldown stays 0 and failed bite escalates to fight",
      _vamp_real.bite_barred_hours(conn, V, _nowf) == 0
      and bool(_rfb[0].get("escalate_fight")))
_SESS_C = types.SimpleNamespace(carried_challenges={}, label_maps={})
pt._npc_bite_carry(conn, _SESS_C, VAMP, _rfb[0], player_id=pid, tag="probe")
_car = _SESS_C.carried_challenges.get(U) or []
check("f10 the band is carried to the victim's next turn",
      len(_car) == 1 and _car[0]["ctype"] == "bite"
      and _car[0]["band"] == "full_failure" and _car[0]["role"] == "target")
_mV2 = _menu(VAMP)
check("f11 without retired cooldown, menu still offers bite",
      bool(_variants(_mV2, "bite")))
check("f12 ...and a bite act on unknown alias is dropped cleanly",
      not [r for r in dax.execute_structured(
          conn, VAMP, {"acts": [{"verb": "bite", "target": "c999",
                                 "do": "drain"}]}, _mV2, tag="probe")
           if r.get("kind") == "bite"])
_ok_wire = pt._npc_bite_carry(
    conn, _SESS_C, VAMP, dict(_rfb[0], target_id=pid,
                              roll={"ctype": "bite", "band": "full_failure",
                                    "roll": 20, "mod": 0, "dc": 50}),
    player_id=pid, tag="probe")
check("f13 the player bitten gets the dice on the wire, nothing carried",
      _ok_wire and _ok_wire.get("by") == V and pid not in
      _SESS_C.carried_challenges)

if _orig_bite is not None:
    crime_actions.bite = _orig_bite

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    print("FAILED:", FAILED)
sys.exit(1 if FAILED else 0)
