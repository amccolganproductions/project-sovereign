"""Offline probe for W3 — THE WORD: idle gossip, the Word made visible.

Verifies:
  (a) offering & prompt rendering (`_gossip_offers`, at most 2 offers,
      verbatim `- gossip: tell ...` line in `idle_render.render(ctx)`,
      and negative gates: doer, stale, disbelieved, hushed, saw_unknown,
      already known by listener, held, under 12, mid-shift);
  (b) invalid target demotes to `brood` in `_decide_llm` and `_execute`;
  (c) co-present NPC listener + bystander earshot on a public clean deed
      (both listener and bystander learn `KNOWS_DEED(via='told', source=teller)`
      and `KNOWS_NAME` for the deed's cast);
  (d) crime-side / shameful / whispered deed stays between the two
      (listener learns `KNOWS_DEED`; bystander does NOT);
  (e) walking to an elsewhere listener (`seek:begin` -> `_advance_searches` ->
      listener does not hold `KNOWS_DEED` before arrival, and learns it once
      they meet and the opening line is spoken);
  (f) telling the lord (`gossip` at `player_id` stages arrival with `tell_deed`
      on the note, and `word.on_opening_delivered` teaches the lord
      `KNOWS_DEED(via='told', source=teller_cid)` and cast names);
  (g) muted / unvoiced scene (if the scene ends without a spoken opening line,
      neither listener nor bystander learns the deed).

Run via the probe runner:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe idle_gossip_probe
"""
import json
import os
import sys

os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
sys.stdout.reconfigure(encoding="utf-8")

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
for p in (HERE, BACKEND):
    if p not in sys.path:
        sys.path.insert(0, p)

import kuzu_stmt_cache
kuzu_stmt_cache.install()
import kuzu

# `from db import ...`, as the engines import each other: a bare
# `import npc_scene` would be a SECOND copy of the module (its own live scene).
from db import acquaintance
from db import deeds
from db import drama_engine as de
from db import idle_engine as ie
from db import idle_render as ir
from db import name_knowledge as nk
from db import npc_scene
from db import word
from db import word_spread as ws

WORLD_DIR = os.environ.get("SOVEREIGN_WORLD_DIR")
if not WORLD_DIR:
    sys.exit("Refusing to run without SOVEREIGN_WORLD_DIR (must be a temp copy).")
DB_PATH = os.path.join(WORLD_DIR, "world.kuzu")

failures = []


passed = [0]


def check(label, cond, detail=""):
    mark = "PASS" if cond else "FAIL"
    suffix = f" ({detail})" if detail else ""
    print(f"  [{mark}] {label}{suffix}")
    if cond:
        passed[0] += 1
    else:
        failures.append(f"{label}{suffix}")


def _holds_deed(conn, cid, did):
    r = de._one(
        conn,
        "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
        "RETURN r.via, coalesce(r.source, '')",
        {"c": cid, "d": did},
    )
    return (r[0], r[1]) if r else None


def _knows_name(conn, viewer, subject):
    r = de._one(
        conn,
        "MATCH (a:Character {id: $a})-[:KNOWS_NAME]->(b:Character {id: $b}) "
        "RETURN b.id",
        {"a": viewer, "b": subject},
    )
    return bool(r)


def _clear_deed_for(conn, cids, did):
    conn.execute(
        "MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
        "WHERE c.id IN $cs DELETE r",
        {"cs": list(cids), "d": did},
    )


def _ensure_bond_and_acquaintance(conn, a_cid, b_cid, now_min):
    acquaintance.ensure_has_met(conn, a_cid, b_cid)
    nk.ensure_knows_name(conn, a_cid, b_cid, "told", now_min)
    nk.ensure_knows_name(conn, b_cid, a_cid, "told", now_min)
    for x, y in ((a_cid, b_cid), (b_cid, a_cid)):
        if not de._one(
            conn,
            "MATCH (a:Character {id: $a})-[:OPINION_OF]->(b:Character {id: $b}) "
            "RETURN b.id",
            {"a": x, "b": y},
        ):
            conn.execute(
                "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                "CREATE (a)-[:OPINION_OF {score: 85}]->(b)",
                {"a": x, "b": y},
            )
        else:
            conn.execute(
                "MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) "
                "SET r.score = 85",
                {"a": x, "b": y},
            )
        if not de._one(
            conn,
            "MATCH (a:Character {id: $a})-[:TRUST_OF]->(b:Character {id: $b}) "
            "RETURN b.id",
            {"a": x, "b": y},
        ):
            conn.execute(
                "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                "CREATE (a)-[:TRUST_OF {score: 85}]->(b)",
                {"a": x, "b": y},
            )
        else:
            conn.execute(
                "MATCH (a:Character {id: $a})-[r:TRUST_OF]->(b:Character {id: $b}) "
                "SET r.score = 85",
                {"a": x, "b": y},
            )
    if not de._one(
        conn,
        "MATCH (a:Character {id: $a})-[:IS_FRIEND]-(b:Character {id: $b}) "
        "RETURN b.id",
        {"a": a_cid, "b": b_cid},
    ):
        conn.execute(
            "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
            "CREATE (a)-[:IS_FRIEND]->(b)",
            {"a": a_cid, "b": b_cid},
        )


def main():
    db = kuzu.Database(DB_PATH)
    conn = kuzu.Connection(db)
    de.ensure_schema(conn)
    deeds.ensure_schema(conn)

    # Setup as talk_scene_probe does it (drama_engine has no _player_id /
    # _fort_of / _locations_map - orchestrator, W3 audit).
    _p = de._one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                       "RETURN p.id, p.name ORDER BY p.id")
    player_id = _p[0] if _p else None
    player_name = (_p[1] if _p else None) or "the lord"
    fort_id = word.seat_of(conn, player_id)
    roster = de._load_roster(conn, fort_id)
    now_min = (de.now_abs(conn) // 1440) * 1440 + 11 * 60   # mid-morning
    locations = {}
    for _m in roster:
        try:
            _rm = ie._schedule_room(conn, fort_id, _m["cid"], _m, now_min)
        except Exception:
            _rm = None
        if _rm:
            locations[_m["cid"]] = _rm

    # Pick 6 grown non-placeholder souls in the keep.
    grown = [
        m for m in roster
        if not m.get("is_placeholder")
        and m["cid"] != player_id
        and (ie._true_age(m, now_min) or 30) >= 20
        and locations.get(m["cid"])
    ]
    assert len(grown) >= 6, f"Expected >= 6 grown souls, got {len(grown)}"
    teller_m, l1_m, l2_m, l3_m, bystander_m, subject_m = grown[:6]
    teller = teller_m["cid"]
    teller_name = teller_m["name"]
    l1, l1_name = l1_m["cid"], l1_m["name"]
    l2, l2_name = l2_m["cid"], l2_m["name"]
    l3, l3_name = l3_m["cid"], l3_m["name"]
    bystander, bystander_name = bystander_m["cid"], bystander_m["name"]
    subject, subject_name = subject_m["cid"], subject_m["name"]

    # Ensure teller has Gossip trait so tell_odds is high (~0.99+ with IS_FRIEND + public deed).
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.visible_traits = ['Gossip', 'Gregarious']",
        {"c": teller},
    )
    for other_cid in (l1, l2, l3, bystander, player_id):
        _ensure_bond_and_acquaintance(conn, teller, other_cid, now_min)
    nk.ensure_knows_name(conn, teller, subject, "told", now_min)

    # Clear any prior deeds known by teller so our test deeds are the only ones.
    conn.execute(
        "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(:Deed) DELETE r",
        {"c": teller},
    )

    room_a = locations[teller]
    # Find an adjacent connected room in the keep for test (e).
    adj_row = de._one(
        conn,
        "MATCH (a:LocationNode {id: $r})-[:CONNECTS_TO]-(b:LocationNode) "
        "WHERE b.type = 'Room' AND b.id <> $r "
        "RETURN b.id, b.name ORDER BY b.id LIMIT 1",
        {"r": room_a},
    )
    room_b = adj_row[0] if adj_row else room_a

    # Whether a teller offers a deed to a listener is a keyed hash against
    # tell_odds (a public deed is told at ~0.3, a private one at ~0.12), so
    # the probe picks the deed's minute (and so its id) such that the hash
    # passes for the listeners it needs - deterministic, never random.
    day_key = int(now_min) // 1440

    def _pick_minute(kind, victim, listeners, thresh):
        for k in range(5, 900):
            souls = [subject, victim]
            did = deeds.live_id(kind, souls, now_min - k, room_a)
            if all(ws._h01(f"gossip|{day_key}|{teller}|{lc}|{did}") < thresh
                   for lc in listeners):
                return now_min - k
        raise AssertionError("no minute passes the gossip hash")

    # Record a public clean deed (open_granary: public, statecraft, not a
    # shame, no crime) with subject as actor.
    pub_did = deeds.record(
        conn,
        "open_granary",
        subject,
        place_id=room_a,
        fort_id=fort_id,
        minute=_pick_minute("open_granary", "", [l1, l2, l3], 0.28),
        witnesses=[teller],
    )
    check("public deed recorded and known to teller", bool(pub_did and _holds_deed(conn, teller, pub_did)))

    # ------------------------------------------------------------------
    # (a) Offering & prompt rendering + negative gates
    # ------------------------------------------------------------------
    print("\n=== (a) Offering, prompt rendering, and eligibility gates ===")
    base_ctx = {
        "cid": teller,
        "name": teller_name,
        "age": 28,
        "held": False,
        "duty_binds": False,
        "shift_end_hour": None,
        "duty": "at leisure",
        "player_id": player_id,
        "player_name": player_name,
        "people_lines": {
            "beside": [
                {"cid": l1, "name": l1_name, "stranger": False, "asleep": False},
                {"cid": l2, "name": l2_name, "stranger": False, "asleep": False},
                {"cid": l3, "name": l3_name, "stranger": False, "asleep": False},
            ],
            "elsewhere": [],
        },
    }
    offers = ie._gossip_offers(conn, teller, base_ctx, now_min)
    check("at most 2 offers returned when 3 listeners qualify", len(offers) == 2, f"got {len(offers)}")
    check(
        "offer shape has listener_cid, listener_name, deed_id, line",
        all(
            set(o.keys()) == {"listener_cid", "listener_name", "deed_id", "line"}
            and o["deed_id"] == pub_did
            and o["line"]
            for o in offers
        ),
        repr(offers),
    )

    render_ctx = dict(base_ctx, gossip_offers=offers, wants=["You want company."])
    rendered = ir.render(render_ctx)
    o0 = offers[0]
    # Pinned to the CONCEPT, not the wording (recast 2026-11-10 after the prompt
    # shortening, which reworded this choice): the "- gossip: tell <listener>
    # what you know — <the line>" head, the listener named as the target, the
    # hushed-telling rule (low, for their ears alone), and the want it answers.
    _gline = [ln for ln in rendered.splitlines() if ln.startswith("- gossip:")]
    _g0 = " ".join(_gline)
    check("idle_render.render(ctx) contains verbatim Q8 gossip choice string",
          len(_gline) == len(offers)
          and f"- gossip: tell {o0['listener_name']} what you know — {o0['line'].rstrip('.')}" in _g0
          and _g0.count(o0["listener_name"]) >= 2
          and "target" in _g0 and "low" in _g0 and "ears alone" in _g0
          and "remembered as coming from you" in _g0
          and "Answers company" in _g0)

    # Gate: held -> []
    check("held teller gets []", ie._gossip_offers(conn, teller, dict(base_ctx, held=True), now_min) == [])
    # Gate: under 12 -> []
    check("child under 12 gets []", ie._gossip_offers(conn, teller, dict(base_ctx, age=10), now_min) == [])
    # Gate: mid-shift on post (not at meal) -> []
    check(
        "teller on post mid-shift gets []",
        ie._gossip_offers(conn, teller, dict(base_ctx, duty_binds=True, shift_end_hour=18, duty="keeping the gate"), now_min) == [],
    )
    # Gate: mid-shift but at dinner -> offered
    check(
        "teller at dinner during shift still gets offers",
        len(ie._gossip_offers(conn, teller, dict(base_ctx, duty_binds=True, shift_end_hour=18, duty="Dining in the hall"), now_min)) == 2,
    )
    # Gate: listener already knows the deed -> excluded
    deeds.learn(conn, l1, pub_did, "told", now_min, queue=False, source=teller)
    deeds.learn(conn, l2, pub_did, "told", now_min, queue=False, source=teller)
    deeds.learn(conn, l3, pub_did, "told", now_min, queue=False, source=teller)
    check(
        "listeners who already hold KNOWS_DEED are not offered",
        ie._gossip_offers(conn, teller, base_ctx, now_min) == [],
    )
    _clear_deed_for(conn, [l1, l2, l3], pub_did)

    # Gate: disbelieved / hushed / saw_unknown / stale / doer
    conn.execute(
        "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
        "SET r.belief = 'disbelieved'",
        {"c": teller, "d": pub_did},
    )
    check("disbelieved deed is not offered", ie._gossip_offers(conn, teller, base_ctx, now_min) == [])
    conn.execute(
        "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
        "SET r.belief = 'believed', r.hushed_by = $h",
        {"c": teller, "d": pub_did, "h": subject},
    )
    check("hushed deed is not offered", ie._gossip_offers(conn, teller, base_ctx, now_min) == [])
    conn.execute(
        "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
        "SET r.hushed_by = '', r.via = 'saw_unknown'",
        {"c": teller, "d": pub_did},
    )
    check("saw_unknown deed is not offered", ie._gossip_offers(conn, teller, base_ctx, now_min) == [])
    conn.execute(
        "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
        "SET r.via = 'saw'",
        {"c": teller, "d": pub_did},
    )
    # Stale (>30 days old):
    check("stale deed (>30d) is not offered", ie._gossip_offers(conn, teller, base_ctx, now_min + 120 * 1440) == [])
    # Doer of the deed:
    doer_ctx = dict(base_ctx, cid=subject, name=subject_name)
    doer_offers = ie._gossip_offers(conn, subject, doer_ctx, now_min)
    check(
        "doer of the deed does not offer their own deed as gossip",
        _holds_deed(conn, subject, pub_did) and all(o.get("deed_id") != pub_did for o in doer_offers),
        repr(doer_offers),
    )

    # ------------------------------------------------------------------
    # (b) Invalid target demotes to brood
    # ------------------------------------------------------------------
    print("\n=== (b) Invalid target demotes to brood ===")
    offers = ie._gossip_offers(conn, teller, base_ctx, now_min)
    ctx_with_offers = dict(
        base_ctx,
        gossip_offers=offers,
        co_present=[{"cid": bystander, "name": bystander_name, "stranger": False}],
        people=[],
        trait_names=["Gossip"],
    )
    bad_dec = {
        "intent": "gossip",
        "target": {"cid": bystander, "name": bystander_name},
        "doing": f"{teller_name} goes to gossip.",
        "reasoning": "Tell someone who was not offered.",
        "opening": "Did you hear?",
    }
    applied_bad = ie._execute(conn, fort_id, ctx_with_offers, bad_dec, locations, player_id, [])
    check("executing gossip at an unoffered listener demotes to brood", applied_bad == "brood", f"got {applied_bad}")

    # ------------------------------------------------------------------
    # (c) Co-present NPC listener + bystander earshot on a public clean deed
    # ------------------------------------------------------------------
    print("\n=== (c) Co-present NPC listener + bystander earshot on public clean deed ===")
    npc_scene.close("probe reset")
    ie._notes.pop(teller, None)
    ie._notes.pop(l1, None)
    _clear_deed_for(conn, [l1, l2, l3, bystander], pub_did)
    # Remove KNOWS_NAME from l1 and bystander toward subject so we can verify cast names travel.
    conn.execute(
        "MATCH (a:Character)-[r:KNOWS_NAME]->(b:Character {id: $s}) "
        "WHERE a.id IN $hs DELETE r",
        {"hs": [l1, bystander], "s": subject},
    )
    locations[teller] = room_a
    locations[l1] = room_a
    locations[bystander] = room_a
    locations[player_id] = room_b  # keep player in another room for this check

    c_ctx = dict(
        base_ctx,
        people_lines={
            "beside": [{"cid": l1, "name": l1_name, "stranger": False, "asleep": False}],
            "elsewhere": [],
        },
    )
    c_offers = ie._gossip_offers(conn, teller, c_ctx, now_min)
    check("l1 offered for public deed", len(c_offers) == 1 and c_offers[0]["listener_cid"] == l1)
    c_ctx["gossip_offers"] = c_offers

    c_dec = {
        "intent": "gossip",
        "target": {"cid": l1, "name": l1_name},
        "tell_deed": pub_did,
        "opening": f"Have you heard? {subject_name} was made marshal!",
        "doing": f"{teller_name} shares word with {l1_name}.",
        "reasoning": "Good news for the hall.",
    }
    applied_c = ie._execute(conn, fort_id, c_ctx, c_dec, locations, player_id, [])
    sc = npc_scene.live()
    check("co-present gossip opens npc_scene (seek:found)", applied_c == "seek:found" and sc is not None, f"applied={applied_c}")
    if sc and sc.get("opening") and not sc.get("lines"):
        npc_scene._speak_opening(conn, sc, sc["a"], sc["opening"], now_min, locations, player_id)
    l1_hold = _holds_deed(conn, l1, pub_did)
    by_hold = _holds_deed(conn, bystander, pub_did)
    check("listener learned public deed via 'told' from teller", l1_hold == ("told", teller), repr(l1_hold))
    check("bystander in same room also learned public clean deed via 'told'", by_hold == ("told", teller), repr(by_hold))
    check("listener learned cast member's name (KNOWS_NAME)", _knows_name(conn, l1, subject))
    check("bystander learned cast member's name (KNOWS_NAME)", _knows_name(conn, bystander, subject))
    _hops = de._one(
        conn,
        "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
        "RETURN coalesce(r.hops, 0)", {"c": l1, "d": pub_did})
    _t_hops = de._one(
        conn,
        "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
        "RETURN coalesce(r.hops, 0)", {"c": teller, "d": pub_did})
    check("listener's hops = teller's hops + 1",
          bool(_hops and _t_hops) and int(_hops[0]) == int(_t_hops[0]) + 1,
          f"listener={_hops} teller={_t_hops}")
    # Nothing is taught twice: the scene's tell_deed was spent on the first
    # spoken line, so a second line (even from the listener) teaches no one.
    _clear_deed_for(conn, [l1, bystander], pub_did)
    if sc:
        npc_scene._speak_opening(conn, sc, sc["b"], "Is that so?", now_min,
                                 locations, player_id)
    check("a second spoken line teaches nothing again",
          _holds_deed(conn, l1, pub_did) is None
          and _holds_deed(conn, bystander, pub_did) is None)
    npc_scene.close("probe c done")

    # ------------------------------------------------------------------
    # (d) Crime-side / shameful / whispered deed stays between the two
    # ------------------------------------------------------------------
    print("\n=== (d) Crime-side / shameful deed stays between teller and listener ===")
    ie._notes.pop(teller, None)
    ie._notes.pop(l1, None)
    conn.execute(
        "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(:Deed) DELETE r",
        {"c": teller},
    )
    crime_did = deeds.record(
        conn,
        "theft",
        subject,
        victim_id=l2,
        place_id=room_a,
        fort_id=fort_id,
        minute=_pick_minute("theft", l2, [l1, player_id], 0.10),
        witnesses=[teller],
    )
    _clear_deed_for(conn, [l1, bystander], crime_did)
    d_offers = ie._gossip_offers(conn, teller, c_ctx, now_min)
    check("l1 offered for crime deed", len(d_offers) == 1 and d_offers[0]["deed_id"] == crime_did, repr(d_offers))
    d_ctx = dict(c_ctx, gossip_offers=d_offers)
    d_dec = {
        "intent": "gossip",
        "target": {"cid": l1, "name": l1_name},
        "tell_deed": crime_did,
        "opening": f"Keep this between us — I saw {subject_name} steal from {l2_name}.",
        "doing": f"{teller_name} draws {l1_name} aside.",
        "reasoning": "Warn my friend of the thief.",
    }
    applied_d = ie._execute(conn, fort_id, d_ctx, d_dec, locations, player_id, [])
    sc_d = npc_scene.live()
    if sc_d and sc_d.get("opening") and not sc_d.get("lines"):
        npc_scene._speak_opening(conn, sc_d, sc_d["a"], sc_d["opening"], now_min, locations, player_id)
    check("listener learned crime deed via 'told'", _holds_deed(conn, l1, crime_did) == ("told", teller))
    check("bystander did NOT learn crime deed", _holds_deed(conn, bystander, crime_did) is None)
    npc_scene.close("probe d done")

    # ------------------------------------------------------------------
    # (e) Walking to an elsewhere listener
    # ------------------------------------------------------------------
    print("\n=== (e) Walking to an elsewhere listener ===")
    ie._notes.pop(teller, None)
    ie._notes.pop(l1, None)
    _clear_deed_for(conn, [l1, bystander], crime_did)
    locations[teller] = room_a
    locations[l1] = room_b
    # Give teller a sight belief that l1 is in room_b so the hunt steps straight there.
    ie._last_seen.setdefault(teller, {})[l1] = (room_b, de.now_abs(conn))   # fresh on the REAL clock the hunt steps from (a fix is good for 60 min; the probe's mid-morning stamp is stale on a world clocked later)
    e_ctx = dict(
        base_ctx,
        people_lines={
            "beside": [],
            "elsewhere": [{"cid": l1, "name": l1_name, "in_keep": True, "stranger": False, "asleep": False}],
        },
        gossip_offers=d_offers,
    )
    e_dec = {
        "intent": "gossip",
        "target": {"cid": l1, "name": l1_name},
        "tell_deed": crime_did,
        "opening": f"I came looking for you — {subject_name} stole from {l2_name}.",
        "doing": f"{teller_name} sets out to find {l1_name}.",
        "reasoning": "Seek them out with word.",
    }
    applied_e = ie._execute(conn, fort_id, e_ctx, e_dec, locations, player_id, [])
    check("elsewhere listener begins a search (seek:begin)", applied_e == "seek:begin", f"got {applied_e}")
    check("listener does NOT hold KNOWS_DEED before arrival", _holds_deed(conn, l1, crime_did) is None)
    # Advance the search so teller walks into room_b and finds l1.
    # (_execute stamps the hunt at the world's real clock, so step from it.)
    real_now = de.now_abs(conn)
    for _step in range(1, 8):
        ie._advance_searches(conn, fort_id, locations, roster, player_id, [],
                             real_now + 2 * _step)
        if npc_scene.live() or not (ie._note(teller).get("search")):
            break
    sc_e = npc_scene.live()
    check("search arrival opened npc_scene with tell_deed", sc_e is not None and sc_e.get("tell_deed") == crime_did)
    check("listener still does NOT hold KNOWS_DEED before opening line is spoken", _holds_deed(conn, l1, crime_did) is None)
    if sc_e and sc_e.get("opening"):
        npc_scene._speak_opening(conn, sc_e, sc_e["a"], sc_e["opening"], now_min + 2, locations, player_id)
    check("listener holds KNOWS_DEED after opening line is spoken", _holds_deed(conn, l1, crime_did) == ("told", teller))
    npc_scene.close("probe e done")

    # ------------------------------------------------------------------
    # (f) Telling the lord
    # ------------------------------------------------------------------
    print("\n=== (f) Telling the lord ===")
    ie._notes.pop(teller, None)
    ie._live_approaches.clear()
    _clear_deed_for(conn, [player_id], crime_did)
    conn.execute(
        "MATCH (a:Character {id: $p})-[r:KNOWS_NAME]->(b:Character {id: $s}) DELETE r",
        {"p": player_id, "s": subject},
    )
    locations[teller] = room_a
    locations[player_id] = room_a
    f_ctx = dict(
        base_ctx,
        people_lines={
            "beside": [{"cid": player_id, "name": player_name, "is_lord": True, "stranger": False, "asleep": False}],
            "elsewhere": [],
        },
    )
    # (bug inbox 11-03) only news that concerns the lord is walked up to him
    # (db/bearer.concerns_lord; the stranger case is proved in
    # bearer_docket_probe): this theft's victim sits at his own table / hall.
    # (bf1104c W3) a CRIME counts only through his close circle (kin, council): make the
    # victim a councillor of his so the check no longer leans on the household clause
    # or the old county clause.
    conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $p",
                 {"c": l2, "p": player_id})
    f_offers = ie._gossip_offers(conn, teller, f_ctx, now_min)
    check("lord is offered as a gossip listener (the theft touches his council)",
          len(f_offers) == 1 and f_offers[0]["listener_cid"] == player_id, repr(f_offers))
    f_ctx["gossip_offers"] = f_offers
    f_dec = {
        "intent": "gossip",
        "target": {"is_player": True, "cid": player_id, "name": player_name},
        "tell_deed": crime_did,
        "opening": f"My lord, word has reached me of {subject_name}'s theft.",
        "doing": f"{teller_name} approaches the lord.",
        "reasoning": "Bring the matter to the lord.",
    }
    # A realm WITH a voice (PLAN_opener, 11-30): her first word is a parley turn, and the
    # word is told on it; with no voice at all it is told on arrival (none would come).
    _nl_g, _rv_g = os.environ.get("SOVEREIGN_NO_LLM"), ie._realm_has_voice
    os.environ["SOVEREIGN_NO_LLM"] = "0"
    ie._realm_has_voice = lambda: True
    try:
        applied_f = ie._execute(conn, fort_id, f_ctx, f_dec, locations, player_id, [])
    finally:
        ie._realm_has_voice = _rv_g
        if _nl_g is None:
            os.environ.pop("SOVEREIGN_NO_LLM", None)
        else:
            os.environ["SOVEREIGN_NO_LLM"] = _nl_g
    check("gossip at the lord stages arrival (seek_player)", applied_f == "seek_player", f"got {applied_f}")
    check("teller's note holds tell_deed before opening delivery", ie._note(teller).get("tell_deed") == crime_did)
    check("lord does NOT hold KNOWS_DEED before opening is delivered", _holds_deed(conn, player_id, crime_did) is None)
    delivered = word.on_opening_delivered(conn, teller, f_dec["opening"])
    check("word.on_opening_delivered returns True for gossip walk-up", delivered is True)
    check("lord now holds KNOWS_DEED(via='told', source=teller)", _holds_deed(conn, player_id, crime_did) == ("told", teller))
    check("lord learned cast member's name (KNOWS_NAME)", _knows_name(conn, player_id, subject))
    check("a second delivery of the same walk-up teaches the lord nothing again",
          word.on_opening_delivered(conn, teller, f_dec["opening"]) is False)
    _n_lord = de._one(
        conn,
        "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
        "RETURN count(r)", {"c": player_id, "d": crime_did})
    check("the lord holds the deed exactly once", bool(_n_lord) and _n_lord[0] == 1, repr(_n_lord))

    # ------------------------------------------------------------------
    # (g) Muted / unvoiced scene teaches nobody
    # ------------------------------------------------------------------
    print("\n=== (g) Muted / unvoiced scene teaches nobody ===")
    npc_scene.close("probe g reset")
    ie._notes.pop(teller, None)
    ie._notes.pop(l1, None)
    _clear_deed_for(conn, [l1, bystander], pub_did)
    locations[teller] = room_a
    locations[l1] = room_a
    locations[bystander] = room_a
    opened = npc_scene.open_scene(
        conn,
        fort_id,
        {"cid": teller, "name": teller_name},
        {"cid": l1, "name": l1_name},
        room_a,
        now_min,
        opening=None,
        reason="gossip",
        tone="talk",
        locations=locations,
        tell_deed=pub_did,
        tell_from=teller,
    )
    check("muted scene opened without spoken opening", opened is True)
    npc_scene.close("ended before a word was spoken")
    check("listener did NOT learn deed from unvoiced scene", _holds_deed(conn, l1, pub_did) is None)
    check("bystander did NOT learn deed from unvoiced scene", _holds_deed(conn, bystander, pub_did) is None)

    conn.close()
    db.close()

    print(f"\n{passed[0]} passed, {len(failures)} failed")
    if failures:
        # one "FAILED: <name>" line per failure: the runner (run_probes.py)
        # names a red check from that shape; "FAILED (1):" + "- name" left
        # it reported as an "unnamed failure".
        print(f"\nFAILED ({len(failures)}):")
        for f in failures:
            print(f"  - {f}")
        for f in failures:
            print(f"FAILED: {f}")
        sys.exit(1)
    print("\nAll W3 idle_gossip_probe checks passed.")


if __name__ == "__main__":
    main()
