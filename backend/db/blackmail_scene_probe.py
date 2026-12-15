"""
EPIC C7 PART 2 - the in-keep blackmail scene, the mind lane's ask, the witness hold, and the rumour retire, pinned.

  A. THE SCENE: open_scene(tone='blackmail') goes only with a standing in-person demand, flips it
     'open', is never a date, carries the mover's directive with the secret and the price filled in.
  B. THE ANSWER IS AN ACT: the pressed soul's own comply act pays (purse, exact), a refuse act
     refuses and exposes, a talk with lines and NO act leaves the demand OPEN (ruling c7.0 A -
     never auto-refused).
  C. OVERHEARD: a demand put aloud with a bystander in the room is the 'extorted' deed and the ear
     learns it; with nobody by, nobody learns it.
  D. THE MIND LANE: kind blackmail_ask builds a packet that offers hold + coin, 'hold' stamps the
     day, a coin choice from afar seals a signed letter demand; an unoffered choice holds.
  E. THE WITNESS HOLD: deed_witness._leverage holds real leverage (KNOWS_DEED -> blackmailable).
  F. THE RUMOUR RETIRE: drama_actions never offers or runs EventNode blackmail.

Runs on a COPY of the world:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe blackmail_scene_probe
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402  - boots the world copy exactly as uvicorn would

import parley_session as ps  # noqa: E402
import parley_turn as pt  # noqa: E402
from db import (blackmail, deed_witness, deeds, drama_actions, drama_engine as de, npc_scene,  # noqa: E402
                probe_harness as ph, purse, reaction_lane)
from db.drama_probe import pick_fort  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""))


ph.assert_single_identity()
conn = main.conn
rows = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731

fort, _n = pick_fort(conn)
prow = rows("MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id")
chain = ph.fort_room_chain(conn, fort, want=2) if fort else None
if not fort or not prow or not chain or len(chain) < 2:
    print("SKIP: no staffed fort with two connected rooms and a player in this world.")
    sys.exit(0)
player_id = prow[0][0]
R0, R1 = chain[0], chain[-1]
roster = de._load_roster(conn, fort)
NOW = (de.now_abs(conn) // 1440) * 1440 + 11 * 60
souls = [m for m in roster if not m["is_placeholder"] and m["cid"] != player_id
         and not m.get("is_player") and npc_scene._fit_to_speak(conn, m["cid"])]
if len(souls) < 5:
    print("SKIP: fewer than five enriched souls fit to speak.")
    sys.exit(0)
A, B, X, E, F = (souls[i]["cid"] for i in range(5))     # holder, pressed, the pressed's partner, an ear, a far soul
SA = {"cid": A, "name": souls[0]["name"]}
SB = {"cid": B, "name": souls[1]["name"]}
deeds.ensure_schema(conn)
blackmail.ensure_schema(conn)
locations = main.character_locations
LOC = {}


def stand(rooms):
    for cid, rm in rooms.items():
        LOC[cid] = rm
    locations.update(LOC)


MODE = {"act": None}          # what the pressed soul's act is: comply / refuse / None
BM = {"id": ""}
_TURN = {"n": 0}
_orig_resolve, _orig_reck, _orig_mem = pt.resolve_turn, main.fire_reckoning, main.generate_single_character_memory


def _fake_resolve(*a, **kw):
    winner = a[7]
    sess = kw["sess"]
    acts = []
    if winner["id"] == B and MODE["act"]:
        acts = [{"verb": MODE["act"], "kind": MODE["act"], "ok": True, "blackmail_id": BM["id"], "target": ""}]
    _TURN["n"] += 1
    speech = f"Turn {_TURN['n']}, spoken plainly and in full."
    sess.history.append((winner["name"], speech))
    for mid in list(getattr(sess, "members", []) or []):
        sess.witnessed.setdefault(mid, []).append((winner["name"], speech))
    return {"speech": speech, "action": "", "actions": acts, "leave_room": False}


_SEQ = {"n": 0}


def _secret(holder=None):
    """A fresh secret of B's (an affair with X, B wed elsewhere) that A knows; -> deed id."""
    _SEQ["n"] += 1
    did = deeds.record(conn, "intimacy", B, partner_ids=[X], facts=["married_other"], minute=NOW - 9000 - _SEQ["n"] * 37)
    deeds.learn(conn, holder or A, did, "told", NOW - 8000, queue=False)
    return did


def _clear():
    for r in list(blackmail.load_state(conn)["demands"].values()):
        if r["from_cid"] == A and r["to_cid"] == B and r["status"] in ("approaching", "open", "in_flight"):
            blackmail._store(conn, r, status="lapsed")      # one demand at a time stands between a pair


def _demand(did, amount=20):
    _clear()
    got = blackmail.open_demand(conn, A, B, did, "coin", via="in_person", status="approaching",
                                now_min=NOW, amount=amount)
    BM["id"] = got["demand"]["id"] if got.get("ok") else ""
    if not got.get("ok"):
        print("DEMAND REFUSED", got)
    return got


def _open(tone="blackmail"):
    ps.release_background()
    npc_scene._scene = None
    _TURN["n"] = 0
    ok = npc_scene.open_scene(conn, fort, SA, SB, R0, NOW, opening="I know what you did.", reason="probe",
                              tone=tone, locations=locations)
    sc_ = npc_scene.live()
    if sc_ is not None:
        sc_["labels"] = {}
        sc_["sess"].label_maps = {}
    return ok, sc_


def _run_out(limit=60):
    for _ in range(limit):
        npc_scene.advance(conn, fort, locations, roster, player_id, [], object(), NOW)
        if npc_scene.live() is None:
            return True
    return False


try:
    pt.resolve_turn = _fake_resolve
    main.fire_reckoning = lambda **kw: None
    main.generate_single_character_memory = lambda *a, **kw: None
    main.active_parley_members = set()
    purse.transfer(conn, None, ("char", B), 500, "probe_seed")
    stand({A: R0, B: R0, X: R1, E: "probe_elsewhere", F: "probe_elsewhere", player_id: "probe_lord_elsewhere"})

    # =====================================================================
    # A. THE SCENE
    # =====================================================================
    print("\n--- A. the blackmail scene ---")
    ok0, _s0 = _open()
    check("A0 no demand stands: a 'blackmail' scene does not open (and the keep is left free)",
          ok0 is False and npc_scene.live() is None and ps.background_parley() is None)
    d1 = _secret()
    got = _demand(d1)
    check("A1 the demand stands 'approaching'", got.get("ok") and got["demand"]["status"] == "approaching", str(got))
    ok, sc = _open()
    check("A2 the scene opens, tone blackmail, 5 turns, no date; the demand is now OPEN",
          ok and sc and sc["tone"] == "blackmail" and sc["max_turns"] == 5 and not sc.get("date")
          and sc["blackmail_id"] == BM["id"] and blackmail.get_demand(conn, BM["id"])["status"] == "open",
          str(sc and {k: sc.get(k) for k in ("tone", "date", "max_turns", "blackmail_id")}))
    te = (sc or {}).get("tone_extra") or {}
    check("A3 the target's directive is the text verbatim; the mover's names the secret and the price",
          te.get(B) == npc_scene.SCENE_TONE_BLACKMAIL_OTHER and "20 pence" in te.get(A, "")
          and "{" not in te.get(A, "") and te.get(A, "").startswith("You have sought this person out"),
          str(te)[:300])
    check("A4 the length rule follows the tone; the session carries the demand for deed_menu",
          npc_scene.length_rule("blackmail") == npc_scene.LENGTH_RULE_CONFRONT
          and (getattr(sc["sess"], "blackmail_put", None) or {}).get("id") == BM["id"])
    npc_scene.close("probe", conn=conn)

    # =====================================================================
    # B. THE ANSWER IS AN ACT
    # =====================================================================
    print("\n--- B. the answer is an act ---")
    MODE["act"] = "comply"
    d2 = _secret()
    _demand(d2, 25)
    b0, a0 = int(purse.balance(conn, ("char", B))), int(purse.balance(conn, ("char", A)))
    ok, sc = _open()
    done = _run_out()
    r = blackmail.get_demand(conn, BM["id"])
    check("B1 a comply act settles it: complied, the coin moved exactly through the purse",
          done and r["status"] == "complied" and int(purse.balance(conn, ("char", B))) == b0 - 25
          and int(purse.balance(conn, ("char", A))) == a0 + 25, str(r))

    MODE["act"] = "refuse"
    d3 = _secret()
    _demand(d3, 25)
    ok, sc = _open()
    done = _run_out()
    r = blackmail.get_demand(conn, BM["id"])
    check("B2 a refuse act settles it: refused", done and r["status"] == "refused", str(r))

    MODE["act"] = None
    d4 = _secret()
    _demand(d4, 25)
    b1 = int(purse.balance(conn, ("char", B)))
    ok, sc = _open()
    done = _run_out()
    r = blackmail.get_demand(conn, BM["id"])
    check("B3 lines and NO act: the demand stays OPEN (never auto-refused), no coin moved",
          done and r["status"] == "open" and int(purse.balance(conn, ("char", B))) == b1, str(r))

    # =====================================================================
    # C. OVERHEARD
    # =====================================================================
    print("\n--- C. overheard ---")
    MODE["act"] = None
    d5 = _secret()
    _demand(d5, 30)
    stand({E: R0})
    ok, sc = _open()
    sc["sess"].whispering = False
    _run_out()
    ex = blackmail.get_demand(conn, BM["id"]).get("extorted_deed_id")
    check("C1 a demand put aloud with a bystander in the room: the extorted deed exists and the ear learns it",
          bool(ex) and (deeds.get(conn, ex) or {}).get("kind") == "extorted" and deeds.via_of(conn, E, ex) != "",
          f"{ex} {deeds.via_of(conn, E, ex) if ex else ''}")
    # "nobody by" must hold on ANY world: a keep's room can hold other real
    # souls (their rooms come from the roster), so send every other roster
    # soul away for this case
    _was_at = {m["cid"]: locations.get(m["cid"]) for m in roster
               if m["cid"] not in (A, B, player_id)}
    stand({c: "probe_elsewhere" for c in _was_at})
    d6 = _secret()
    _demand(d6, 30)
    ok, sc = _open()
    _run_out()
    check("C2 with nobody by, nothing is overheard (no extorted deed)",
          not blackmail.get_demand(conn, BM["id"]).get("extorted_deed_id"))

    # =====================================================================
    # D. THE MIND LANE
    # =====================================================================
    print("\n--- D. blackmail_ask ---")
    kind = reaction_lane.KINDS.get("blackmail_ask")
    check("D1 the kind is registered with the day-scoped key",
          kind is not None and kind.key({"deed_id": "d", "day": 7}) == "d|7")
    _clear()
    d7 = _secret()
    entry = {"cid": A, "kind": "blackmail_ask", "key": "k", "minute": NOW, "tries": 0,
             "payload": {"deed_id": d7, "targets": [B], "day": NOW // 1440}}
    packet = kind.build(conn, entry, NOW)
    keys = [k for k, _w in (packet or {}).get("acts", ())]
    check("D2 the packet offers hold and coin, names the secret, and carries the opus system text",
          packet is not None and "hold" in keys and "coin" in keys
          and "could ruin" in packet["system"] and "{" not in packet["system"].replace('{"thought"', "").split("Reply with")[0],
          str(packet)[:300])
    parsed = reaction_lane.parse({"thought": "t", "choice": "coin", "opening": "A word."}, packet)
    check("D3 parse reads choice/opening/thought through the same door and holds choice to the offered words",
          parsed["act"] == "coin" and parsed["line"] == "A word." and parsed["act_ok"]
          and reaction_lane.parse({"choice": "poison_him"}, packet)["act"] == "")
    entry["meta"]["in_keep"] = False
    res = kind.apply(conn, entry, parsed, None)
    live_d = [v for v in blackmail.open_demands_on(conn, B)] + [r for r in blackmail.load_state(conn)["demands"].values()
                                                                if r["deed_id"] == d7]
    rec7 = next((r for r in blackmail.load_state(conn)["demands"].values() if r["deed_id"] == d7), None)
    check("D4 a coin choice with the target afar seals a LETTER demand (in flight, signed)",
          res == "blackmail:letter" and rec7 and rec7["via"] == "letter" and rec7["status"] == "in_flight"
          and rec7["demand_kind"] == "coin" and bool(rec7.get("letter_id")), f"{res} {rec7}")
    _clear()
    d8 = _secret()
    entry2 = {"cid": A, "kind": "blackmail_ask", "key": "k2", "minute": NOW, "tries": 0,
              "payload": {"deed_id": d8, "targets": [B], "day": NOW // 1440}}
    kind.build(conn, entry2, NOW)
    res2 = kind.apply(conn, entry2, reaction_lane.parse({"choice": "hold"}, {"stances": [], "acts": [("hold", "")]}), None)
    st = blackmail.load_state(conn)
    hold = st["holds"].get(f"{A}|{B}|{d8}") or {}
    check("D5 'hold' demands nothing and stamps the day so the soul is not asked again today",
          res2 == "blackmail:hold" and hold.get("last_demand_day") == NOW // 1440
          and not any(r["deed_id"] == d8 for r in st["demands"].values()), f"{res2} {hold}")
    res3 = kind.apply(conn, entry2, reaction_lane.parse({"choice": "ruin_him"}, {"stances": [], "acts": [("hold", "")]}), None)
    check("D6 a choice that was not offered holds", res3 == "blackmail:hold")
    # D7: a hunt that BEGAN ('seek:begin', 'seek:knock', 'seek:waits') leaves the demand approaching; only a
    # hunt that never began (the _SEARCH_FAIL-like codes) lapses it
    from db import idle_engine as _ie_d7
    _orig_bs = _ie_d7._begin_search
    try:
        outcomes = {}
        for code in ("seek:begin", "seek:knock", "seek:waits", "seek:not_here", "brood"):
            _clear()
            d_c = _secret()
            e_c = {"cid": A, "kind": "blackmail_ask", "key": "kc" + code, "minute": NOW, "tries": 0,
                   "payload": {"deed_id": d_c, "targets": [B], "day": NOW // 1440}}
            pk_c = kind.build(conn, e_c, NOW)
            e_c["meta"]["in_keep"] = True
            _ie_d7._begin_search = (lambda *a, _c=code, **k: _c)
            live_c = {"player_id": player_id, "locations": {B: {}}, "fort_id": fort, "roster": [],
                      "events_out": [], "now_min": NOW}
            kind.apply(conn, e_c, reaction_lane.parse({"choice": "coin"}, pk_c), live_c)
            r_c = next((r for r in blackmail.load_state(conn)["demands"].values() if r["deed_id"] == d_c), None)
            outcomes[code] = (r_c or {}).get("status")
    finally:
        _ie_d7._begin_search = _orig_bs
    check("D7 a hunt under way keeps the demand 'approaching'; one that never began lapses it",
          all(outcomes.get(c) == "approaching" for c in ("seek:begin", "seek:knock", "seek:waits"))
          and outcomes.get("seek:not_here") == "lapsed" and outcomes.get("brood") == "lapsed", str(outcomes))

    # =====================================================================
    # E. THE WITNESS HOLD
    # =====================================================================
    print("\n--- E. the witness hold ---")
    did9 = deeds.record(conn, "intimacy", B, partner_ids=[X], facts=["married_other"], minute=NOW - 5000)
    deeds.learn(conn, F, did9, "saw", NOW - 4900, queue=False)
    before = [d for d in blackmail.blackmailable_deeds(conn, F) if d["deed_id"] == did9]
    out = deed_witness._leverage(conn, F, deeds.get(conn, did9), deed_witness.doers_of(conn, did9), NOW)
    after = [d for d in blackmail.blackmailable_deeds(conn, F) if d["deed_id"] == did9]
    st = blackmail.load_state(conn)
    check("E1 _leverage keeps the memory AND holds leverage on each living adult doer",
          out.get("memory") and set(out.get("leverage") or ()) >= {B}
          and f"{F}|{B}|{did9}" in st["holds"] and after, f"{out} {before} {after}")

    # =====================================================================
    # F. THE RUMOUR RETIRE
    # =====================================================================
    print("\n--- F. rumour blackmail retired ---")
    check("F1 the verb stays armed (the chip row is unchanged) but is never applicable to a rumour",
          "blackmail" in drama_actions.ARMED_VERBS and "blackmail" in drama_actions.VERB_LABELS
          and drama_actions._verb_allowed(conn, "blackmail", player_id, B,
                                          {"subject_id": B, "target_id": "", "juiciness": 9, "state": "gossip", "detail_obj": {}},
                                          fort, {"now_min": NOW, "am_lord": True}) is False)
    res = drama_actions.resolve_verb(conn, {"id": player_id, "name": "lord"},
                                     {"id": B, "name": "pressed", "traits": []}, "blackmail", None, fort)
    check("F2 resolve_verb refuses it and writes no EventNode blackmail flag",
          res.get("ok") is False and res.get("applied") == "nothing", str(res)[:200])
finally:
    pt.resolve_turn = _orig_resolve
    main.fire_reckoning = _orig_reck
    main.generate_single_character_memory = _orig_mem
    ps.release_background()
    npc_scene._scene = None

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
