"""Pose-book probe — one soul, one seat, and the ledger says so.

The laws under test:
  * a binding survives the store (it is JSON on GameState, not a process dict)
  * one chair holds one body; a bench holds three and refuses the fourth
  * leaving the room drops the binding
  * a resolved room is IDEMPOTENT -- the same roster at the same minute
    resolves to byte-identical stations, or the client would re-seat the hall
    on every pulse
  * no two souls are ever handed the same station+slot
  * every station handed out is a real AssetPoint the room CONTAINS
  * a furnishing that no longer exists resolves DEAD and the soul stands

Runs on a COPY of the world (never the live file):
    powershell -ExecutionPolicy Bypass -File backend\\db\\run_probe.ps1 pose_probe.py -World zoya-land-00d9e4
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probe.ps1 "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f"  {detail}" if detail and not cond else ""))


import main  # noqa: E402 — boots the world copy exactly as uvicorn would
from db import pose_book, posture  # noqa: E402
import act_engine  # noqa: E402

conn = main.conn


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


NOW = 10 * 60

# ---------------------------------------------------------------------------
# 0. The vocabulary
# ---------------------------------------------------------------------------
print("\n--- 0: capacity, mirrored from SpotManager ---")
check("a bench seats three", posture.capacity("Long Bench") == 3)
check("pews seat three", posture.capacity("Pews Row") == 3)
check("a chair seats one", posture.capacity("Chair") == 1)
check("a bed takes two — they squeeze in", posture.capacity("Lord's Bed") == 2
      and posture.capacity("Straw Pallet") == 2)
check("bench slots are named a/b/c", posture.slots_for("Bench") == ("a", "b", "c"))
check("a chair's one place is unnamed", posture.slots_for("Chair") == (None,))

# ---------------------------------------------------------------------------
# Find a furnished room to work in.
# ---------------------------------------------------------------------------
pose_book.ensure_column(conn)

room_id = None
assets = []
_all_rooms = rows("MATCH (r:LocationNode) WHERE r.type = 'Room' RETURN r.id")
_seen = {}
_fallback = None
for (rid,) in _all_rooms:
    aff = act_engine.affordances_for(conn, rid)["assets"]
    seats = [a for a in aff if posture.furniture_kind(a.get("name")) == "seat"]
    if not seats:
        continue
    for a in seats:
        _seen[a["name"]] = _seen.get(a["name"], 0) + 1
    singles = [a for a in seats if posture.capacity(a["name"]) == 1]
    multis = [a for a in seats if posture.capacity(a["name"]) > 1]
    # BOTH kinds, or half the laws below have nothing to run against: a hall
    # of pews alone can never exercise the one-chair-one-body rule.
    if singles and multis:
        room_id, assets = rid, aff
        break
    if _fallback is None and len(singles) >= 2:
        _fallback = (rid, aff)

if room_id is None and _fallback is not None:
    # No single room in this world carries both (keep interiors are LAZY, so a
    # fresh probe world is mostly vernacular buildings). Two chairs will still
    # exercise every law except the multi-slot ones, which section 2b covers
    # against whatever bench the world does have.
    room_id, assets = _fallback
    print("    NOTE: no room has both; falling back to a two-chair room")

print(f"    seat furniture in this world: {dict(sorted(_seen.items()))}")
check("found a room with seats to work in", room_id is not None)
if room_id is None:
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1)

seats = [a for a in assets if posture.furniture_kind(a.get("name")) == "seat"]
chair = next((a for a in seats if posture.capacity(a["name"]) == 1), None)
bench = next((a for a in seats if posture.capacity(a["name"]) > 1), None)
if bench is None:
    # A world with no multi-seat furnishing in the chosen room: run the
    # slot laws against a synthetic bench in the same room. The capacity
    # table is what is under test there, not the world's furniture.
    bench = {"id": (chair or seats[0])["id"] + "_synthbench",
             "name": "Long Bench", "kind": "seat",
             "x": (chair or seats[0]).get("x"), "z": (chair or seats[0]).get("z")}
    assets = assets + [bench]
    print("    NOTE: synthesised a bench to exercise the slot laws")
if chair is None:
    chair = next((a for a in seats if a["id"] != bench["id"]), None)
print(f"    room {room_id}: {len(assets)} assets, "
      f"chair={chair and chair['name']}, bench={bench and bench['name']}")

# ---------------------------------------------------------------------------
# 1. The store
# ---------------------------------------------------------------------------
print("\n--- 1: a binding survives the store ---")
for cid in ("probe_a", "probe_b", "probe_c", "probe_d", "probe_e"):
    pose_book.release(conn, cid)

r = pose_book.claim(conn, "probe_a", room_id, chair, "sit", NOW, assets=assets)
check("claiming a free chair succeeds", r["ok"], str(r))
got = pose_book.get(conn, "probe_a", NOW, assets=assets, room_id=room_id)
check("the binding reads back", got is not None and got["name"] == chair["name"],
      str(got))
check("it names the real asset",
      got and pose_book.split_slot(got["station"])[0] == chair["id"])
check("it carries a derived key, not a raw uuid",
      got and "|" in (got.get("key") or "") and "#" in (got.get("key") or ""),
      str(got and got.get("key")))

# ---------------------------------------------------------------------------
# 2. Occupancy law
# ---------------------------------------------------------------------------
print("\n--- 2: one chair, one body ---")
r2 = pose_book.claim(conn, "probe_b", room_id, chair, "sit", NOW, assets=assets)
check("a second soul is refused the same chair", not r2["ok"], str(r2))
check("the refusal names the occupant", r2.get("occupant") == "probe_a", str(r2))
check("the refusal reason is in-fiction-able", r2.get("reason") == "taken", str(r2))
check("re-claiming your OWN chair is idempotent",
      pose_book.claim(conn, "probe_a", room_id, chair, "sit", NOW,
                      assets=assets)["ok"])

print("\n--- 2b: a bench holds three and refuses the fourth ---")
slots = []
for cid in ("probe_b", "probe_c", "probe_d"):
    rr = pose_book.claim(conn, cid, room_id, bench, "sit", NOW, assets=assets)
    slots.append(rr.get("slot") if rr["ok"] else None)
check("three souls take the bench", all(s is not None for s in slots), str(slots))
check("and take DIFFERENT slots", len(set(slots)) == 3, str(slots))
r4 = pose_book.claim(conn, "probe_e", room_id, bench, "sit", NOW, assets=assets)
check("the fourth is refused", not r4["ok"], str(r4))
check("and told the bench is full", r4.get("reason") == "full", str(r4))

occ = pose_book.occupants(conn, room_id, NOW)
check("occupancy lists all three on the bench",
      len(occ.get(bench["id"], [])) == 3, str(occ.get(bench["id"])))

# ---------------------------------------------------------------------------
# 3. Leaving the room
# ---------------------------------------------------------------------------
print("\n--- 3: a body that walks out is not still sitting ---")
check("release_on_move drops a binding from another room",
      pose_book.release_on_move(conn, "probe_a", "somewhere_else"))
check("and the binding is gone",
      pose_book.get(conn, "probe_a", NOW, assets=assets, room_id=room_id) is None)
check("release_on_move into the SAME room keeps it",
      not pose_book.release_on_move(conn, "probe_b", room_id))

# ---------------------------------------------------------------------------
# 4. A furnishing that no longer exists
# ---------------------------------------------------------------------------
print("\n--- 4: a dead furnishing means the soul stands ---")
pose_book.claim(conn, "probe_a", room_id, chair, "sit", NOW, assets=assets)
# Same room, but the chair is no longer among its assets, and no same-named
# asset survives to rebind onto.
survivors = [a for a in assets
             if a["id"] != chair["id"] and a.get("name") != chair.get("name")]
check("a binding whose asset vanished resolves dead",
      pose_book.get(conn, "probe_a", NOW, assets=survivors,
                    room_id=room_id) is None)

print("\n--- 4b: but a REGENERATED room rebinds by its derived key ---")
pose_book.claim(conn, "probe_a", room_id, chair, "sit", NOW, assets=assets)
reminted = []
for a in assets:
    b = dict(a)
    b["id"] = "loc_regen_" + str(abs(hash(a["id"])) % 10**8)
    reminted.append(b)
new_chair = next(b for b, a in zip(reminted, assets) if a["id"] == chair["id"])
reb = pose_book.get(conn, "probe_a", NOW, assets=reminted, room_id=room_id)
check("the soul is still seated after every id changed", reb is not None, str(reb))
check("and is rebound onto the NEW id of the same chair",
      reb and pose_book.split_slot(reb["station"])[0] == new_chair["id"],
      str(reb and reb["station"]))

# ---------------------------------------------------------------------------
# 5. resolve_room — the idempotency pin
# ---------------------------------------------------------------------------
print("\n--- 5: a resolved room is the same room twice ---")
for cid in ("probe_a", "probe_b", "probe_c", "probe_d", "probe_e"):
    pose_book.release(conn, cid)

diners = [f"probe_d{i}" for i in range(8)]
acts = {c: "Dining in the hall" for c in diners}
one = pose_book.resolve_room(conn, room_id, diners, NOW, assets=assets,
                             activity_of=acts, write=False)
two = pose_book.resolve_room(conn, room_id, diners, NOW, assets=assets,
                             activity_of=acts, write=False)
check("resolving twice gives byte-identical stations", one == two)

placed = [v for v in one.values() if v["station_id"]]
check("the diners were actually seated", len(placed) > 0, str(len(placed)))
check("no two souls share a station",
      len({v["station_id"] for v in placed}) == len(placed))
asset_ids = {a["id"] for a in assets}
check("every station is an asset this room CONTAINS",
      all(v["asset_id"] in asset_ids for v in placed))
check("every seated soul got the seat stance",
      all(v["kind"] == "seat" for v in placed))
check("an assigned pose carries NO verb (nobody chose it)",
      all(v["verb"] is None for v in placed if v["source"] == "assigned"))
check("every placed soul names its furnishing",
      all(v["furniture_name"] for v in placed))

print("\n--- 5b: capacity is respected across the whole room ---")
per_asset = {}
for v in placed:
    per_asset.setdefault(v["asset_id"], []).append(v["slot"])
over = {aid: s for aid, s in per_asset.items()
        if len(s) > posture.capacity(
            next(a["name"] for a in assets if a["id"] == aid))}
check("no furnishing is over-subscribed", not over, str(over))

print("\n--- 5c: a bound soul holds their ground against a re-resolve ---")
pose_book.claim(conn, "probe_hold", room_id, chair, "sit", NOW, assets=assets)
res = pose_book.resolve_room(conn, room_id, diners + ["probe_hold"], NOW,
                             assets=assets, activity_of=acts, write=False)
check("the soul who CHOSE a seat keeps it",
      res["probe_hold"]["asset_id"] == chair["id"], str(res["probe_hold"]))
check("and is marked bound, not assigned",
      res["probe_hold"]["source"] == "bound")
check("nobody else was given that chair",
      sum(1 for v in res.values() if v["asset_id"] == chair["id"]) == 1)

print("\n--- 5d: a soul on a walking lane is never seated by her hour ---")
# Bug inbox 20261115-121655: Halla followed the lord into the parlour at the
# meal hour and the room read sat her on a chair (persisted) while she stood
# at his side. A tail, a lead or a walking hold stays on her feet; a seat the
# server gave her before she set off is dropped; one she CHOSE still binds.
pose_book.release(conn, "probe_hold")
_tail = "probe_tail"
pose_book.release(conn, _tail)
_acts_t = dict(acts)
_acts_t[_tail] = "Dining in the hall"
_free_r = pose_book.resolve_room(conn, room_id, [_tail], NOW,
                                 assets=assets, activity_of=_acts_t,
                                 write=True, moving={_tail})
check("a tail at the meal hour is left standing, free",
      _free_r[_tail]["station_id"] is None
      and _free_r[_tail]["kind"] == "stand"
      and _free_r[_tail]["source"] == "free", str(_free_r[_tail]))
check("and nothing was written to the book for her",
      pose_book.get(conn, _tail, NOW) is None)
# Seated by the schedule while still at her day, THEN she falls in behind.
_c_t = pose_book.claim(conn, _tail, room_id, chair, None, NOW,
                       src="assigned", assets=assets)
check("(setup) the schedule's seat was claimed", _c_t["ok"], str(_c_t))
_drop_r = pose_book.resolve_room(conn, room_id, [_tail], NOW, assets=assets,
                                 activity_of=_acts_t, write=True,
                                 moving={_tail})
check("the schedule's seat she held before she set off is dropped",
      _drop_r[_tail]["station_id"] is None
      and pose_book.get(conn, _tail, NOW) is None, str(_drop_r[_tail]))
# A seat she chose herself, in this room, holds.
pose_book.claim(conn, _tail, room_id, chair, "sit", NOW, assets=assets)
_keep_r = pose_book.resolve_room(conn, room_id, [_tail], NOW, assets=assets,
                                 activity_of=_acts_t, write=False,
                                 moving={_tail})
check("a seat she CHOSE still binds her",
      _keep_r[_tail]["asset_id"] == chair["id"]
      and _keep_r[_tail]["source"] == "bound", str(_keep_r[_tail]))
# Off the lane (bidden to stay), her hour seats her again.
pose_book.release(conn, _tail)
_back_r = pose_book.resolve_room(conn, room_id, [_tail], NOW, assets=assets,
                                 activity_of=_acts_t, write=False)
check("bidden to stay, the hour seats her again",
      _back_r[_tail]["source"] == "assigned", str(_back_r[_tail]))
# The live idle engine's notes are the default source of `moving`.
from db import idle_engine as _ie_p
_ie_p._note(_tail)["follow"] = {"t_cid": "probe_lord", "is_player": True}
try:
    _live_r = pose_book.resolve_room(conn, room_id, [_tail], NOW,
                                     assets=assets, activity_of=_acts_t,
                                     write=False)
    check("a live follow note keeps her standing (default `moving`)",
          _live_r[_tail]["source"] == "free", str(_live_r[_tail]))
finally:
    _ie_p._note(_tail).pop("follow", None)
pose_book.release(conn, _tail)

# ---------------------------------------------------------------------------
# 6. The pulse flag
# ---------------------------------------------------------------------------
print("\n--- 6: the client is told to look again ---")
# 5c left probe_hold on the chair; a REFUSED claim must not dirty the flag,
# so free it first or this section tests the wrong thing.
pose_book.release(conn, "probe_hold")
pose_book.pop_dirty()
check("a quiet moment is not dirty", not pose_book.pop_dirty())
refused = pose_book.claim(conn, "probe_z", room_id, bench, "sit", NOW,
                          assets=assets)
check("a claim onto a free place succeeds", refused["ok"], str(refused))
check("a claim sets the flag", pose_book.pop_dirty())
check("and draining it clears it", not pose_book.pop_dirty())

# ---------------------------------------------------------------------------
# 7. The phrase reads off the binding, never a re-guess
# ---------------------------------------------------------------------------
print("\n--- 7: one furnishing, one phrase ---")
st = posture.state_for_pose(
    {"kind": "seat", "furniture_name": "Long Bench", "at_table": "Refectory Table"},
    "Dining in the hall")
check("the phrase names the bound furnishing", "long bench" in st["phrase"], st["phrase"])
check("and the table it is at", "refectory table" in st["phrase"], st["phrase"])
check("and claims the meal from the activity", st["meal"] is True, st["phrase"])
st2 = posture.state_for_pose({"kind": "rest", "furniture_name": "Cot"}, None)
check("a lying body reads as lying", "lying on the cot" in st2["phrase"], st2["phrase"])
check("with no meal invented", st2["meal"] is False)

for cid in ("probe_a", "probe_b", "probe_c", "probe_d", "probe_e",
            "probe_hold", "probe_z", *diners):
    pose_book.release(conn, cid)


# ---------------------------------------------------------------------------
# 8. THE CLAIM OF THE EPIC: the words and the picture name the same bench.
#
# One resolution feeds both /api/room's pose block and the dialogue prompt's
# BODIES AROUND YOU. If they ever diverge, this is the check that says so —
# and against the old code it could not have passed, because the two sides
# resolved "the seat" independently: the client took any free station of the
# right kind, the prompt took the first regex match over a DEDUPED list of
# object names.
# ---------------------------------------------------------------------------
print("\n--- 8: one room, one answer, read twice ---")

hall = None
for (rid,) in _all_rooms:
    aff = act_engine.affordances_for(conn, rid)["assets"]
    if len([a for a in aff
            if posture.furniture_kind(a.get("name")) == "seat"]) >= 3:
        hall = (rid, aff)
        break

if hall is None:
    check("found a hall with several seats", False)
else:
    hid, hassets = hall
    diners = [f"probe_h{i}" for i in range(6)]
    for c in diners:
        pose_book.release(conn, c)
    acts = {c: "Dining in the hall" for c in diners}

    # What the SCREEN would be told (the /api/room path persists).
    screen = pose_book.resolve_room(conn, hid, diners, NOW, assets=hassets,
                                    activity_of=acts, write=True)
    # What the PROMPT would be told (never writes).
    prompt = pose_book.resolve_room(conn, hid, diners, NOW, assets=hassets,
                                    activity_of=acts, write=False)

    # The STATIONS must match; `source` legitimately differs, because the
    # screen's pass persisted the assignment and the prompt's pass then reads
    # it back as bound. That transition is the design, not a discrepancy.
    seats_screen = {c: (v["station_id"], v["furniture_name"], v["kind"])
                    for c, v in screen.items()}
    seats_prompt = {c: (v["station_id"], v["furniture_name"], v["kind"])
                    for c, v in prompt.items()}
    check("the screen and the prompt name the same furnishing for everyone",
          seats_screen == seats_prompt,
          str([(c, seats_screen[c], seats_prompt[c]) for c in seats_screen
               if seats_screen[c] != seats_prompt[c]][:2]))
    check("a persisted assignment reads back as BOUND",
          all(v["source"] == "bound" for v in prompt.values()
              if v["station_id"]),
          str({c: v["source"] for c, v in prompt.items()}))

    named = [(c, v) for c, v in screen.items() if v.get("furniture_name")]
    check("souls were actually bound", len(named) >= 3, str(len(named)))
    check("no two souls share a station in the hall",
          len({v["station_id"] for _c, v in named}) == len(named))

    # And the PHRASE each side would print names that same furnishing.
    bad = []
    for cid, v in named:
        phrase = posture.state_for_pose(v, acts[cid])["phrase"]
        if (v["furniture_name"] or "").lower() not in phrase.lower():
            bad.append((cid, v["furniture_name"], phrase))
    check("every phrase names that soul's OWN furnishing", not bad, str(bad[:2]))

    # The masked-hall bug in miniature: distinct souls must not all collapse
    # onto one name the way physical_state over a deduped list did.
    distinct = {v["furniture_name"] for _c, v in named}
    # HARNESS (northwatchmoor, 2026-10-27): a hall may hold several benches
    # that all bear the name "Bench", so the NAME set collapses to one. The law
    # is "not all on ONE furnishing", and a furnishing is a station (asset id,
    # slot stripped), not a name.
    _benches = {pose_book.split_slot(v["station_id"])[0] for _c, v in named}
    check("six diners do not all land on one bench", len(_benches) > 1
          or len(named) <= posture.capacity(list(distinct)[0]),
          f"{len(named)} souls over {distinct} / {len(_benches)} stations")

    for c in diners:
        pose_book.release(conn, c)


# ---------------------------------------------------------------------------
# 9. `work` is a thing you can DO, not only a thing you can be
# ---------------------------------------------------------------------------
print("\n--- 9: setting to work ---")
from db import act_match  # noqa: E402

check("work is an act verb now", posture.ACT_STANCES.get("work") == "work")
check("it costs a minute like the rest", act_engine._ACT_MINUTES.get("work") == 1)
check("a labour surface offers WORK, not 'stand'",
      act_engine._VERBS_BY_KIND.get("work") == ["work"],
      str(act_engine._VERBS_BY_KIND.get("work")))
check("it has a narration", "work" in act_engine._POSE_LINES)
_ws = posture.state_for_act("work", "Cook's Table")
check("and the phrase puts hands on the task",
      "cook's table" in _ws["phrase"] and "hands busy" in _ws["phrase"],
      _ws["phrase"])

print("    the matcher, which must lean toward the miss:")
for line, want in [("I set to work at the cook's table", "work"),
                   ("get to work at the counting table", "work"),
                   ("I take up the work", "work"),
                   # The false positives that would eat the fiction:
                   ("I work the land", None),
                   ("I work for the abbot", None),
                   ("my work is never done", None),
                   ("We shall work something out", None)]:
    # Read the line the way match_act does: the self-reference is peeled
    # FIRST (_strip_self), then the verb rows match from the start. 5c3e0ee
    # moved the "I " out of every pattern and into _strip_self, and this
    # loop kept feeding the rows the raw "I ..." line — so both "hits" sat
    # in the baseline as known failures while the engine read them fine.
    got = None
    stripped = act_match._strip_self(line)
    for pat, verb in act_match._VERB_ROWS:
        if pat.match(stripped):
            got = verb
            break
    check(f"    {'hits' if want else 'MISSES'}: {line!r}", got == want,
          f"got {got!r}")


# ---------------------------------------------------------------------------
# 10. Eyeshot: who is in a position to perceive
# ---------------------------------------------------------------------------
print("\n--- 10: everyone in eyeshot, and no one else ---")
from db import eyeshot  # noqa: E402

_locs = dict(main.character_locations or {})
_here = [c for c, r in _locs.items() if r == room_id]
if len(_here) < 3:
    # Stage real souls into the room. character_locations is populated from
    # play, so a freshly booted probe world can have nobody anywhere — the
    # eyeshot rules are about the dict, not about who happens to be standing
    # around, so a staged dict tests them exactly as well.
    for (_c,) in rows("MATCH (c:Character) WHERE c.is_dead = false "
                      "RETURN c.id LIMIT 5"):
        _locs[_c] = room_id
    _here = [c for c, r in _locs.items() if r == room_id]
# And one soul next door, who must NOT be in eyeshot.
_elsewhere = None
for (_c,) in rows("MATCH (c:Character) WHERE c.is_dead = false "
                  "RETURN c.id LIMIT 40"):
    if _c not in _here:
        _elsewhere = _c
        _locs[_c] = "loc_somewhere_else_entirely"
        break

check("there are bodies in the room to witness", len(_here) >= 2, str(len(_here)))
check("and one soul elsewhere, who must not be in eyeshot", _elsewhere is not None)
_actor = _here[0]
_seen = eyeshot.who_sees(conn, room_id, _actor, _locs, NOW)
_seen_ids = {w["cid"] for w in _seen}

check("the actor never witnesses themself", _actor not in _seen_ids)
check("witnesses are all in the room",
      all(_locs.get(w["cid"]) == room_id for w in _seen))
check("no sleeper is ever a witness", not any(w["asleep"] for w in _seen))
check("the list is deterministic",
      [w["cid"] for w in eyeshot.who_sees(conn, room_id, _actor, _locs, NOW)]
      == [w["cid"] for w in _seen])
check("every witness names the actor somehow",
      all(w["as_seen"] for w in _seen), str([w["as_seen"] for w in _seen][:3]))
check("an unknowing witness gets a descriptor, not a name",
      all(w["as_seen"] != w["name"] or w["identifies"] for w in _seen))
check("a soul in ANOTHER room is not in eyeshot",
      _elsewhere not in _seen_ids and
      not any(_locs.get(w["cid"]) != room_id for w in _seen))
check("the roster is capped", len(_seen) <= 12, str(len(_seen)))


class _FakeMain:
    def __init__(self):
        self.witnessed_history = {}
        self.active_parley_members = set()


_fm = _FakeMain()
_n = eyeshot.tell_the_room(conn, _fm, room_id, _actor, "Godwin",
                           "*Godwin sinks to their knees.*", _locs, NOW)
check("the beat reaches the room", _n == len(_seen), f"{_n} vs {len(_seen)}")
check("and lands in each witness's feed",
      all(cid in _fm.witnessed_history for cid in _seen_ids))
check("and it is the third-person beat, not the actor's own line",
      all(h[0][1].startswith("*") for h in _fm.witnessed_history.values()))

# The memory budget: this lane must write NOTHING.
_before = rows("MATCH (m:MemoryNode) RETURN count(m)")[0][0]
for _i in range(20):
    eyeshot.tell_the_room(conn, _fm, room_id, _actor, "Godwin",
                          "*Godwin settles onto the bench.*", _locs, NOW)
_after = rows("MATCH (m:MemoryNode) RETURN count(m)")[0][0]
check("twenty sits write ZERO MemoryNodes", _before == _after,
      f"{_before} -> {_after}")

_fm2 = _FakeMain()
_fm2.active_parley_members = set(list(_seen_ids)[:1])
_n2 = eyeshot.tell_the_room(conn, _fm2, room_id, _actor, "Godwin",
                            "*Godwin rises.*", _locs, NOW)
check("a soul already in the parley is not told twice",
      _n2 == len(_seen) - 1, f"{_n2} vs {len(_seen) - 1}")

# ---------------------------------------------------------------------------
print("\n--- 11: remember only what matters — the four-row whitelist ---")
import json as _json  # noqa: E402
from db import door_locks, drama_engine, order_engine  # noqa: E402

# The REAL world minute, not a synthetic one: memory and event rows carry a
# calendar date, and date_of_abs chokes on a probe clock near day zero.
_N11 = drama_engine.now_abs(conn)

# A deterministic cast: a commoner to transgress, a commoner to see it, and
# a noble to be knelt to. Real, non-placeholder souls (a masked witness
# cannot testify to a face), none of them the Player.
_cast = rows("MATCH (c:Character) WHERE c.is_dead = false AND "
             "coalesce(c.is_placeholder, false) = false AND "
             "NOT 'Player' IN c.roles "
             "RETURN c.id, c.name, coalesce(c.is_noble, false), c.roles LIMIT 30")
# "among equals" must be equal: the watcher stands at the kneeler's own station (a steward or a knight a
# commoner kneels to would be a better, and rightly remembered)
from db import outfit_store as _os11  # noqa: E402
_st11 = {c: _os11.station_of(False, roles) for c, n, nb, roles in _cast if not nb}
_kneeler = next(((c, n) for c, n, nb, _r in _cast if not nb), None)
_watcher = next(((c, n) for c, n, nb, _r in _cast
                 if not nb and c != (_kneeler or ("",))[0]
                 and _st11.get(c) == _st11.get((_kneeler or ("",))[0])), None)
_noble = next(((c, n) for c, n, nb, _r in _cast if nb), None)
check("a cast of three stands ready",
      _kneeler is not None and _watcher is not None and _noble is not None,
      f"kneeler={_kneeler} watcher={_watcher} noble={_noble}")

if _kneeler and _watcher and _noble:
    _kn, _kn_name = _kneeler
    _wt, _ = _watcher
    _nb, _ = _noble
    _actor_dict = {"id": _kn, "name": _kn_name, "roles": []}
    for _obs in (_wt, _nb):
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                     "CREATE (a)-[:HAS_MET]->(b)", {"a": _obs, "b": _kn})
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                     "CREATE (a)-[:KNOWS_NAME]->(b)", {"a": _obs, "b": _kn})

    _orig_blob = (door_locks._room_row(conn, room_id) or {}).get("blob") or {}

    def _set_owners(owners):
        b = dict(_orig_blob)
        b["owner_cids"] = owners
        conn.execute("MATCH (r:LocationNode {id: $id}) SET r.blob = $s",
                     {"id": room_id, "s": _json.dumps(b)})

    def _mems():
        return rows("MATCH (m:MemoryNode) RETURN count(m)")[0][0]

    _fm3 = _FakeMain()
    _locs3 = {_kn: room_id, _wt: room_id}

    # The negative first: a plain sit in an unowned room is worth nothing.
    _set_owners([])
    _b = _mems()
    _n = eyeshot.remember_if_transgression(conn, _fm3, room_id, _actor_dict,
                                           "sit", _locs3, _N11)
    check("a plain sit is remembered by no one", _n == 0 and _mems() == _b)

    # Row 1 — a stranger's bed. Unwitnessed first: unremembered, and the
    # cooldown must NOT arm, or the first soul to walk in would find nothing.
    _set_owners([_wt])
    _n = eyeshot.remember_if_transgression(conn, _fm3, room_id, _actor_dict,
                                           "lie", {_kn: room_id}, _N11)
    check("unwitnessed is unremembered", _n == 0)
    _b = _mems()
    _n = eyeshot.remember_if_transgression(conn, _fm3, room_id, _actor_dict,
                                           "lie", _locs3, _N11)
    check("a stranger's bed is remembered", _n == 1 and _mems() == _b + 1,
          f"wrote {_n}")
    check("and it minted the event",
          rows("MATCH (e:EventNode) WHERE e.type = 'pose_transgression' "
               "RETURN count(e)")[0][0] >= 1)
    _imp = rows("MATCH (w:Character {id: $w})-[:HAS_MEMORY]->(m:MemoryNode) "
                "WHERE m.id STARTS WITH 'mem_ev_pose_strange_bed' "
                "RETURN m.importance, m.subjective_summary",
                {"w": _wt})
    check("the witness holds it, below the keep-forever floor",
          len(_imp) == 1 and _imp[0][0] < 8, str(_imp))
    # The roster's display name and c.name can differ in form (epithets,
    # trade-names) — the law is "a NAME, not a descriptor", so the given
    # name is the honest pin.
    check("and it names the actor as the witness knows them",
          len(_imp) == 1 and _kn_name.split()[0] in _imp[0][1], str(_imp))
    _n = eyeshot.remember_if_transgression(conn, _fm3, room_id, _actor_dict,
                                           "lie", _locs3, _N11 + 5)
    check("the cooldown holds for two hours", _n == 0)
    _n = eyeshot.remember_if_transgression(
        conn, _fm3, room_id, _actor_dict, "lie", _locs3,
        _N11 + eyeshot.TRANSGRESSION_COOLDOWN_MIN + 1)
    check("and lapses after them", _n == 1, f"wrote {_n}")

    # Row 2 — a knee, bent before a better. Among equals it is nothing.
    _set_owners([])
    _n = eyeshot.remember_if_transgression(conn, _fm3, room_id, _actor_dict,
                                           "kneel", _locs3, _N11)
    check("a knee among equals is worth nothing", _n == 0)
    _locs3[_nb] = room_id
    _n = eyeshot.remember_if_transgression(conn, _fm3, room_id, _actor_dict,
                                           "kneel", _locs3, _N11)
    check("a knee before a noble is remembered by the noble",
          _n >= 1 and rows(
              "MATCH (w:Character {id: $w})-[:HAS_MEMORY]->(m:MemoryNode) "
              "WHERE m.id STARTS WITH 'mem_ev_pose_knee_bent' "
              "RETURN count(m)", {"w": _nb})[0][0] == 1, f"wrote {_n}")

    # Row 3 — lingering where you were ordered not to be.
    order_engine.give_order(conn, _kn, "avoid", room_id, "the hall", 120,
                            _N11, by_cid=_wt)
    _n = eyeshot.remember_if_transgression(conn, _fm3, room_id, _actor_dict,
                                           "sit", _locs3, _N11)
    check("defying an order is remembered", _n >= 1, f"wrote {_n}")
    check("and the memory says so",
          rows("MATCH (m:MemoryNode) WHERE m.id STARTS WITH "
               "'mem_ev_pose_defied_order' AND "
               "m.subjective_summary CONTAINS 'ordered out' "
               "RETURN count(m)")[0][0] >= 1)
    order_engine.clear(conn, _kn)

    # The budget, re-pinned WITH the whitelist live: twenty ordinary sits
    # still write nothing at all.
    _set_owners([])
    _b = _mems()
    for _i in range(20):
        eyeshot.remember_if_transgression(conn, _fm3, room_id, _actor_dict,
                                          "sit", _locs3, _N11 + _i)
    check("twenty ordinary sits STILL write zero memories", _mems() == _b,
          f"{_b} -> {_mems()}")

    _set_owners(_orig_blob.get("owner_cids") or [])

    # -----------------------------------------------------------------------
    print("\n--- 12: precedence — the dais over the chair over the bench ---")
    for _c in (_kn, _wt, _nb, "probe_a", "probe_b", "probe_c", "probe_d",
               "probe_e"):
        pose_book.release(conn, _c)
    _dining = {c: "At table, dining" for c in (_kn, _wt, _nb)}
    _res = pose_book.resolve_room(conn, room_id, [_kn, _wt, _nb], _N11,
                                  assets=assets, activity_of=_dining,
                                  write=False)
    check("everyone found a seat",
          all((_res.get(c) or {}).get("station_id")
              for c in (_kn, _wt, _nb)),
          str({c[:8]: (_res.get(c) or {}).get("furniture_name")
               for c in (_kn, _wt, _nb)}))

    def _proud(n):
        return pose_book._pref_rank("seat", n or "", True)

    _nb_seat = (_res.get(_nb) or {}).get("furniture_name") or ""
    _lowest = min(_proud((_res.get(_kn) or {}).get("furniture_name")),
                  _proud((_res.get(_wt) or {}).get("furniture_name")))
    check("the noble sits no humbler than any commoner",
          bool(_nb_seat) and _proud(_nb_seat) <= _lowest,
          f"noble={_nb_seat}")
    check("and takes the proudest seat the room offers",
          _proud(_nb_seat) <= _proud(chair and chair.get("name")),
          f"noble={_nb_seat} vs chair={chair and chair.get('name')}")
    _res2 = pose_book.resolve_room(conn, room_id, [_kn, _wt, _nb], _N11,
                                   assets=assets, activity_of=_dining,
                                   write=False)
    check("precedence stays idempotent", _res == _res2)

# ---------------------------------------------------------------------------
# 13. BODY AUTHORITY P1a: bookings follow rooms
# ---------------------------------------------------------------------------
print("\n--- 13: a soul who changes room leaves no booking behind ---")
from db import idle_engine as _ie_ba  # noqa: E402
import move_engine as _me_ba  # noqa: E402
import tick_engine as _te_ba  # noqa: E402
_BA = ("ba_walk", "ba_follow", "ba_sched", "ba_stay", "ba_floor", "ba_spot")
_ELSE = "ba_elsewhere"


def _ba_seat(c):
    return pose_book.get(conn, c, NOW, assets=assets, room_id=room_id)


for _c in _BA:
    pose_book.release(conn, _c)
    main.character_locations[_c] = room_id
for _c in ("ba_walk", "ba_follow", "ba_sched"):
    pose_book.claim(conn, _c, room_id, bench, "sit", NOW, assets=assets)
pose_book.claim(conn, "ba_stay", room_id, chair, "sit", NOW, assets=assets)
pose_book.hold_floor(conn, "ba_floor", room_id, "sit", NOW)
check("setup: the booked soul sits", _ba_seat("ba_walk") is not None)

# by the move engine (single-move writer)
_me_ba.set_npc_live("ba_walk", _ELSE)
check("set_npc_live: the booking left with her", _ba_seat("ba_walk") is None)
check("and the old room no longer lists her",
      all("ba_walk" != c for v in pose_book.occupants(conn, room_id, NOW).values()
          for c, _s in v))
# by a follow step (idle_engine's writer)
_ie_ba._set_room(conn, main.character_locations, "ba_follow", _ELSE)
check("a follow step: the booking left with her", _ba_seat("ba_follow") is None)
# by a schedule pass: a bare dict write, then ONE sweep
main.character_locations["ba_sched"] = _ELSE
_te_ba._sweep_bookings(1, main.character_locations)
check("a schedule pass sweep: the booking is gone", _ba_seat("ba_sched") is None)
check("a soul who did not move keeps her seat", _ba_seat("ba_stay") is not None)
check("a floor hold of a soul who stayed persists",
      (pose_book._load(conn).get("ba_floor") or {}).get("room") == room_id)
pose_book.claim(conn, "ba_spot", room_id, bench, "sit", NOW, assets=assets)
# occupants ignores a booking whose soul is known to be elsewhere
main.character_locations["ba_stay"] = _ELSE
check("occupants ignores a booking whose soul stands elsewhere",
      all("ba_stay" != c for v in pose_book.occupants(conn, room_id, NOW).values()
          for c, _s in v))
main.character_locations["ba_stay"] = room_id
# the sweep: floor hold drops, unknown soul keeps hers
main.character_locations["ba_floor"] = _ELSE
main.character_locations.pop("ba_spot", None)
_gone = pose_book.drop_moved_bookings(conn, main.character_locations)
check("a floor hold still drops when its soul left", "ba_floor" in _gone, str(_gone))
check("a soul the map does not know keeps her booking",
      "ba_spot" in pose_book._load(conn) and "ba_stay" not in _gone)
check("on_room_change into the same room is a no-op",
      not pose_book.on_room_change(conn, "ba_stay", room_id, room_id))
for _c in _BA:
    pose_book.release(conn, _c)
    main.character_locations.pop(_c, None)

# review fixes (p1): off-map departures release; old saves migrate
print("\n--- review fixes: off-map release, legacy station migration ---")
import idle_engine as _ie_p  # noqa: E402
from db import pose_store  # noqa: E402
pose_book.claim(conn, "ba_off", room_id, bench, "sit", NOW, assets=assets)
main.character_locations["ba_off"] = room_id
_ie_p._pop_room(conn, main.character_locations, "ba_off")
check("_pop_room: a soul sent off the map keeps no chair",
      pose_book.peek(conn, "ba_off", NOW) is None
      and "ba_off" not in main.character_locations)
pose_book.claim(conn, "ba_off2", room_id, bench, "sit", NOW, assets=assets)
check("on_room_change(new=None) releases the booking",
      pose_book.on_room_change(conn, "ba_off2", room_id, None)
      and pose_book.peek(conn, "ba_off2", NOW) is None)
pose_book.release(conn, "ba_mig")
pose_store.set_pose(conn, "ba_mig", {"kind": "room", "ref": room_id,
                                     "x": 1.0, "z": 1.0,
                                     "station": bench["id"], "verb": "sit"})
check("legacy station migrates into the book",
      pose_book.migrate_legacy_station(conn, "ba_mig", room_id, NOW)
      and (pose_book.peek(conn, "ba_mig", NOW) or {}).get("station"))
check("...and is stripped from pose_store",
      "station" not in (pose_store.get_pose(conn, "ba_mig") or {}))
pose_book.release(conn, "ba_mig")
pose_store.clear_pose(conn, "ba_mig")

# body authority P3: the client asks before it walks a soul off her place
print("\n--- P3: /api/pose/rise books a client-staged rise ---")
import player_api as _pa_r  # noqa: E402
_pid_r = _pa_r._player()[0]
_was_r = main.character_locations.get(_pid_r)
main.character_locations[_pid_r] = room_id
for _c in ("ba_rise", "ba_away"):
    pose_book.claim(conn, _c, room_id, bench, "sit", NOW, assets=assets)
    main.character_locations[_c] = room_id
main.character_locations["ba_away"] = _ELSE
_rr = _pa_r.npc_rise(_pa_r.RiseBody(cid="ba_rise"))
from db import drama_engine as _de_r  # noqa: E402
_rec_r = pose_book.peek(conn, "ba_rise", _de_r.now_abs(conn)) or {}
check("rise: a seated soul of the lord's room is booked standing",
      _rr.get("ok") and not _rec_r.get("station") and _rec_r.get("verb") == "stand",
      f"{_rr} {_rec_r}")
check("rise: its own short hold (RISE_HOLD_MIN), not FLOOR_HOLD_MIN (P4)",
      (_rec_r.get("until") or 0) - (_rec_r.get("since") or 0)
      == pose_book.RISE_HOLD_MIN and _rec_r.get("src") == pose_book.RISE_SRC,
      f"{_rec_r}")
check("rise: a closed talk restarts its last minutes (P4)",
      pose_book.rise_talk_closed(conn, ["ba_rise"], (_rec_r.get("since") or 0) + 10) == 1
      and (pose_book.peek(conn, "ba_rise", (_rec_r.get("since") or 0) + 20) or {}).get("verb") == "stand")
check("rise: a soul in another room is refused and keeps her seat",
      not _pa_r.npc_rise(_pa_r.RiseBody(cid="ba_away")).get("ok")
      and (pose_book.peek(conn, "ba_away", NOW) or {}).get("station"))
check("rise: the lord himself is never asked for here",
      not _pa_r.npc_rise(_pa_r.RiseBody(cid=_pid_r)).get("ok"))
for _c in ("ba_rise", "ba_away"):
    pose_book.release(conn, _c)
    main.character_locations.pop(_c, None)
if _was_r is None:
    main.character_locations.pop(_pid_r, None)
else:
    main.character_locations[_pid_r] = _was_r


# body authority P4: the server names where a babe is laid, and who corners
print("\n--- P4: infant places, pages in attendance ---")
from db import body_truth as _bt4  # noqa: E402
_fake = [{"id": "zz_cradle", "name": "Cradle"}, {"id": "zz_bed", "name": "Bed"}]
_ip = _bt4.infant_places(conn, "zz_room", [
    {"id": "i1", "sleeps_at": None}, {"id": "i2", "sleeps_at": "zz_room"},
    {"id": "i3", "sleeps_at": "elsewhere"}], {}, NOW, assets=_fake)
check("infants: a cradle first, her own room's bed next, else the floor (None)",
      _ip == {"i1": "zz_cradle", "i2": "zz_bed:a", "i3": None}, str(_ip))
check("infants: a place a grown body holds is never hers",
      _bt4.infant_places(conn, "zz_room", [{"id": "i1", "sleeps_at": None}],
                         {"x": {"station_id": "zz_cradle"}}, NOW,
                         assets=_fake) == {"i1": None})
check("infants: a whole bed - never the half beside a sleeper; never a rolled pallet",
      _bt4.infant_places(conn, "zz_room", [{"id": "i2", "sleeps_at": "zz_room"}],
                         {"x": {"station_id": "zz_bed:a"}}, NOW,
                         assets=[{"id": "zz_bed", "name": "Bed"},
                                 {"id": "zz_pal", "name": "Straw Pallet",
                                  "rolled": True}]) == {"i2": None})
_bed_r = {"id": "zz_bed2", "name": "Bed"}
_ip_w = _bt4.infant_places(conn, "zz_room", [{"id": "i9", "sleeps_at": "zz_room"}],
                           {}, NOW, assets=[_bed_r], write=True)
_adult_c = pose_book.claim(conn, "zz_adult", "zz_room", _bed_r, "lie", NOW,
                           slot="b", assets=[_bed_r])
_bound_r = pose_book.resolve_room(conn, "zz_room", ["zz_adult2"], NOW,
                                  assets=[_bed_r],
                                  activity_of={"zz_adult2": "Asleep"},
                                  write=False)
check("infants: a laid babe is booked, and no grown body claims or is given her bed",
      _ip_w == {"i9": "zz_bed2:a"} and not _adult_c.get("ok")
      and not (_bound_r.get("zz_adult2") or {}).get("station_id"),
      f"{_ip_w} {_adult_c} {_bound_r}")
for _c in ("i9", "zz_adult"):
    pose_book.release(conn, _c)
check("attendance: the lord's page attending, another's in_attendance; never asleep",
      _bt4.attending_of([
          {"id": "p1", "serves_you": True, "page_state": "attending"},
          {"id": "p2", "serves_you": True, "page_state": "errand"},
          {"id": "p3", "in_attendance": True},
          {"id": "p4", "in_attendance": True, "activity": "Asleep in the hall"},
          {"id": "p5", "activity": "Attending his lord"}]) == {"p1", "p3", "p5"})

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
