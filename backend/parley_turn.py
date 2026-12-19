"""The shared parley turn engine (chat/banter unification).

/api/chat (the player's turn) and /api/banter (an NPC↔NPC turn) carried two
near-verbatim copies of the same pipeline: speaker bidding, the winner-meets-
everyone pass, the anti-sycophancy challenge roll, the dialogue generation,
the hidden [bracket] channel, membership bookkeeping and history/name-scan
plumbing. This module is that pipeline, once. The endpoints keep what is
genuinely theirs: solo mode, direct-engage/materialization, clock advance
(banter is deliberately clockless), whisper toggles, response payloads.

Both functions take `m` — the live main module (the endpoints pass
sys.modules[__name__]) — for the main-owned BRAINS: run_dialogue_generation,
run_unified_bid_query, ensure_has_met, character_locations. (classify_attempt,
the per-turn attempt referee, is retired: deed channel A3.)
Those are shared by every conversation in the world and rightly live in one place.

The conversation's own STATE does not. It arrives as `sess` (parley_session):
the transcript, who is in it, who is whispering, who heard what. This engine once
read that state off main's globals, which silently asserted that only ONE
conversation could ever exist — the player's. It cannot: two NPCs holding a
private scene in the solar would have had their words appended to the player's
transcript and their whispers narrowing the player's earshot. Pass a session and
the scene is its own; pass none and you get the player's, which is what every
caller meant before.

`player` may therefore be None. An NPC↔NPC scene has no lord standing in it, and
the behaviours that only make sense with one — falling in behind the player,
the player-was-told ledger, the player's own whisper narrowing who overhears —
simply do not fire.

Differences preserved as parameters, never reconciled silently:
  * direct_engage_id / one_on_one:   chat's extra bidding bypasses.
  * settle_if_last_spoke:            banter settles when the lone NPC just
                                     spoke (no soliloquies); chat does not.
  * actor / source_text:             whose line this turn answers — the
                                     player's message (chat) or the previous
                                     speaker's line (banter). It is never
                                     read for an attempt or an order now:
                                     those arrive as the player's armed
                                     chips (`attempt`, `command`).
  * trade_side_effects:              bribery escrow/transfer + haggle price
                                     notes fire only for the player's own
                                     attempts (chat). NPC↔NPC bribes move no
                                     coin — deliberate.
  * full_brackets:                   chat applies pose/end/invite outcomes;
                                     banter executes the channel (parity)
                                     but only carries emote/mood/whisper.
  * scene_acts:                      a background npc_scene's souls act on
                                     the room (door, command, farewell) and
                                     ask others in (recorded on
                                     turn["invited"], never seated here).
                                     npc_scene passes it; nothing else does
                                     (the absent council keeps its acts
                                     dropped).
  * scan_text / player_whisper_gate: the name-scan hears the player's line
                                     too in chat, and the player's own
                                     whisper narrows earshot there.
  * sniff_acts:                      retired (2026-10-06); the bed referee is
                                     gone and a bedding is deed-only in every
                                     lane. Retained in signature for callers.
"""
import random
import re

import parley_session as _psess
from db import posture
from db.idle_render import _the


# ---------------------------------------------------------------------------
# Stage 1 — who speaks.
# ---------------------------------------------------------------------------

# (`destination_from_prose` - "a place named in WORDS rather than in a bracket",
# a token match of destination names over a soul's speech and the lord's line -
# is REMOVED, 2026-10-06, user decision: prose never changes the world, deed
# channel contract law 1. It had no live caller since the referee's structured
# resolution replaced it. A place is named by id: the structured `lead` / `go`
# act's target, the lord's command chip, or a fallback bracket's [go to X].)


def _walking_hold_talk_partner(cid, sess):
    """The NPC this soul is in a WALKING HOLD with, when that NPC is a member
    of the talk (so a walk proposal can wait on her own turn), else None
    (plans/walk-together.md P2, item 4)."""
    try:
        from db import idle_engine as _ie
        members = set(getattr(sess, "members", ()) or ())
        for p in _ie.walking_hold_partners(cid):
            if p != cid and p in members:
                return p
    except Exception:
        pass
    return None


def _escort_walk_active(cid, dest_underway=False, arrived_counts=True,
                        follow_counts=False, conn=None):
    """True while this soul is in a walk WITH the lord (idle_engine.walk_state_of
    lane lead / lead_arrived / walk_together, or she follows him).
    `dest_underway`: only a walk with a destination (a lead lane, or the lord's
    accepted walk-together to a place). `arrived_counts=False`: the remembered
    arrival (lane lead_arrived) is no walk (R3-P4 2: it refuses only an
    unprompted new lead / walk proposal, never her own plain resolve).
    `follow_counts`: also count an active player `follow` lane (dest='')."""
    try:
        from db import idle_engine as _ie_ew
        st = _ie_ew.walk_state_of(cid, conn)
        if st and st.get("lane") == "lead_arrived" and not arrived_counts:
            return False
        return bool(st and st.get("escort") and st.get("is_player")
                    and (st.get("dest") or not dest_underway
                         or (follow_counts and st.get("lane") == "follow")))
    except Exception:
        return False


def _walk_offer_raise(m, sess, tag, winner, winning_id, pal, dest, reach,
                      turn_contact_offer, player):
    """Raise the walk offer a held soul's `go` stands for. ONE PENDING SLOT
    (decision, P2): `main._pending_reach["offer"]` holds one offer and lapses
    after one player turn, and an NPC<->NPC slot holds one per target - a walk
    offer is REFUSED (her `go` simply dropped, logged) while another offer is
    pending or was raised this turn, never evicting a hold offer. For the
    lord the offer dict is RETURNED for the caller to set as
    `turn_contact_offer` (None otherwise). Never raises past the caller's
    try."""
    if getattr(sess, "formal", False):
        print(f"[{tag}] formal sitting: {winner['name']}'s go is no walk offer")
        return None
    if (reach and reach.get("verb") == "walk"
            and winner["id"] == reach.get("target_cid")):
        return None                 # she is ANSWERING a walk; not proposing
    if dest["id"] == m.character_locations.get(winning_id):
        return None                 # the room she stands in: nothing to walk to
    try:
        from db import idle_engine as _ie_pw
        _pw = _ie_pw.player_walk()
        _lead = (_ie_pw.lead_info(winning_id) or {}).get("dest") \
            if _ie_pw.leading_target(winning_id) else None
    except Exception:
        _pw, _lead = None, None
    if dest["id"] in ((_pw or {}).get("place_id"), _lead):
        print(f"[{tag}] walk offer for {dest['name']!r} dropped: already "
              f"walking there")      # bug 20261120-223806
        return None
    if player and pal == player["id"]:
        _pend = (getattr(m, "_pending_reach", None) or {}).get("offer")
        if turn_contact_offer is not None or _pend:
            print(f"[{tag}] walk offer for {dest['name']!r} dropped: another "
                  f"offer is pending")
            return None
        print(f"[{tag}] {winner['name']} would walk the lord to "
              f"{dest['name']} - offered, nobody moves")
        return {"verb": "walk", "from_cid": winning_id,
                "from_name": winner["name"], "place_id": dest["id"],
                "place_name": dest["name"]}
    from db import handshake as _hs_w
    if pal in _hs_w._offers(sess):
        print(f"[{tag}] walk offer for {dest['name']!r} dropped: an offer "
              f"already waits for {pal}")
        return None
    _hs_w.hold_offer(sess, pal, "walk", winning_id, winner["name"],
                     place_id=dest["id"], place_name=dest["name"])
    print(f"[{tag}] {winner['name']} would walk {pal} to {dest['name']} - "
          f"answered on their own turn")
    return None


def _walking_hold_with_lord(cid, player_id=None):
    """True while this soul is in a WALKING HOLD with the LORD: walking
    arm-in-arm on his arm (an abreast follow note marking the player), or hand
    in hand with him (a `_held_poses` hold_hands entry naming him) - the two
    holds that walk (idle_engine.WALKING_HOLDS, plans/walk-together.md P1).
    Was `_on_lords_arm` (924da20); the guards that ask it are unchanged, they
    now cover the hand too."""
    try:
        from db import idle_engine as _ie
        f = (_ie._notes.get(cid) or {}).get("follow") or {}
        if f.get("abreast") and f.get("is_player"):
            return True
        return bool(player_id) and player_id in _ie.walking_hold_partners(cid)
    except Exception:
        return False


def _hold_with_lord(cid, player_id=None):
    """True while this soul holds ANY pose with the LORD: a walking hold
    (_walking_hold_with_lord) or a stationary one (embrace, kiss, dance, lap,
    lie_beside ...) in `_held_poses` naming him. bugs-1124 R3-P3: every
    DEPARTURE of such a soul lets go of him first, out loud (_let_go_of_lord) -
    a pose left standing across rooms is a body at two places at once."""
    if _walking_hold_with_lord(cid, player_id):
        return True
    try:
        from db import idle_engine as _ie
        return bool(player_id) and player_id in (
            (_ie.pose_of(cid) or {}).get("partners") or [])
    except Exception:
        return False


def _let_go_of_lord(conn, winner, player, now_min, tag, why, rolled=None):
    """An NPC act that ENDS a hold with the lord ends it OUT LOUD (chip audit
    2026-10-12): her [follow off] / bare leave used to pop the arm note and
    narrate "stays behind" (or walk off with the hand hold standing), the
    lord never told she had let go. The hold between the two goes through
    handshake.release_pair (both stores, only this pair), and the turn gets
    the "released" deed line.

    -> (deed, pose_broken) - the deed {who, text, style} for the turn's box and
    record and the wire's pose_broken block - or (None, None) when the pair
    held nothing. Never raises. (W4.2: the body is `_let_go_of`, which an NPC
    leaving an NPC's hold uses too.)"""
    return _let_go_of(conn, winner, player, now_min, tag, why,
                      player_id=(player or {}).get("id"), rolled=rolled)


def _let_go_of(conn, winner, other, now_min, tag, why, player_id=None,
               rolled=None):
    """`winner` lets go of `other` (the lord, or - W4.2 - another soul she
    holds), out loud: handshake.release_pair (both stores, only this pair; a
    coupling ends by release's law, a withdraw unless the man chose), and the
    coupling's release_line or the "released" deed line. -> (deed, pose_broken)
    or (None, None) when the pair held nothing. Never raises."""
    _lord = bool(player_id) and other.get("id") == player_id
    try:
        from db import handshake as _hs_lg
        from db import contact_engine as _ce_lg
        pid = other["id"]
        rel = _hs_lg.release_pair(conn, winner["id"], pid, now_min,
                                  player_id=player_id, rolled=rolled)
        if not rel:
            return None, None
        wnm = winner.get("name") or "Someone"
        pnm = other.get("name") or ("the lord" if _lord else "someone")
        if rel.get("nature") == "coupling":
            from db import bind_gate as _bg_lg
            line = _bg_lg.release_line(conn, rel, wnm, pnm)
        else:
            line = _ce_lg.deed_line(rel["verb"], wnm, pnm, "released")
        print(f"[{tag}] {wnm} lets go of {'the lord' if _lord else pnm} "
              f"({rel['verb']}): {why}")
        from db import body_truth as _bt_lg
        return (_hs_lg.deed(winner["id"], line, "done"),
                _bt_lg.broken_dict(conn, {"verb": rel["verb"]}, "released",
                                   rel.get("nature") or "tender",
                                   partners=[winner["id"], pid],
                                   now_min=now_min))
    except Exception as _lgx:
        print(f"[{tag}] let-go of {'the lord' if _lord else 'a partner'} "
              f"skipped: {_lgx}")
        return None, None


def _place_approach(m, conn, sess, tag, winner, winning_id, target_cid, player,
                    *, stand_first=False, only_if_far=False):
    """Stand (when `stand_first`) and place `winning_id` 'front' facing `target_cid`.
    Guarded by same room, street earshot, not bound_pose, and target not lying.
    When `only_if_far` and already `close_to(target_cid)`, faces without moving.
    Returns True if a front placement was written."""
    try:
        from db import pose_book as _pb_ap
        from db import bind_gate as _bg_ap
        from db import drama_engine as _de_ap
        _rm_ap = m.character_locations.get(winning_id)
        _now_ap = _de_ap.now_abs(conn)
        _se_ap = getattr(m, "_street_ears", None)
        _ears_ap = (_se_ap("approach_place")
                    if _se_ap is not None and player is not None else None)
        if not (_rm_ap and target_cid and target_cid != winning_id
                and m.character_locations.get(target_cid) == _rm_ap
                and (_ears_ap is None or _ears_ap.hears(target_cid)
                     or target_cid == (player or {}).get("id"))
                and not _bg_ap.bound_pose(winning_id)
                and not _bg_ap._is_lying(_bg_ap._book_rec(conn, target_cid, _now_ap))):
            return False
        if only_if_far and target_cid in _pb_ap.close_to(
                conn, winning_id, _rm_ap, _now_ap, locations=m.character_locations):
            _pb_ap.set_facing(conn, winning_id, "toward", _rm_ap, _now_ap,
                              to=target_cid, src="bracket")
            return False
        if stand_first:
            _pb_ap.clear_placement(conn, winning_id)
            _pb_ap.clear_placements_to(conn, winning_id)
            sess.poses.pop(winning_id, None)
            _pb_ap.hold_floor(conn, winning_id, _rm_ap, "stand", _now_ap,
                              src="bracket")
        if _pb_ap.set_place(conn, winning_id, "front", _rm_ap, _now_ap,
                            target_cid, lying=False, src="bracket"):
            _pb_ap.set_facing(conn, winning_id, "toward", _rm_ap, _now_ap,
                              to=target_cid, src="bracket")
            sess.stances.pop(winning_id, None)
            return True
    except Exception as _apx2:
        print(f"[{tag}] approach placement skipped: {_apx2}")
    return False


def _exit_destination(m, conn, cid):
    """Where a soul walking out of a parley actually GOES. Returns
    (room_id, room_name), either may be None.

    WALKING OUT IS NOT WANDERING OFF. This used to be `pick_adjacent_room`, a
    literal `random.choice` over the rooms sharing a wall — so a steward who
    excused himself to see to the accounts had an equal chance of ending up in
    a storeroom, a stair, or the gaol, and the reason he gave in his own words
    was contradicted by his feet a second later.

    Nothing new is invented here: the world already knows three different
    answers to "where does this soul mean to be", and they are asked in order
    of how deliberate they are.

      1. HER OWN STANDING WORD (order_engine.self_order) — a resolve she made,
         possibly in this very conversation via rule 7d. Nothing outranks it.
      2. THE HOUR'S DUTY (idle_engine._schedule_room) — the rota's answer, and
         the same one `_destinations_for` already surfaces to her as the
         'duty' destination.
      3. A NOTABLE ROOM OF THIS KEEP — the hall, the chapel, the kitchen: the
         'in this keep' entries of the list she was offered this turn, so she
         can only leave for somewhere the prompt admitted existed.
      4. Failing all of that, an adjoining room, as before — better a wall
         than a wedged soul.

    Deliberately does NOT arm a goto: the caller sets her live position and
    then fronts her on the idle queue (on_parley_exit), and idle_engine will
    step her onward from wherever she now stands. Arming _begin_goto here as
    well would be two hands on the same reins — the mistake the errand_exit
    branch already exists to avoid.
    """
    here = m.character_locations.get(cid)

    def _name_of(rid):
        try:
            r = conn.execute(
                "MATCH (l:LocationNode {id: $id}) RETURN l.name", {"id": rid})
            return (r.get_next()[0] if r.has_next() else None) or "another room"
        except Exception:
            return "another room"

    # OUTDOORS (on-foot P1.2b, S2.3 / S3.10): withdraw along the street toward
    # her own word (lifted off any Room), her schedule/home Structure, or a
    # place of this ground via send_out._exit_room — never into a keep Room via
    # CONNECTS_TO or _schedule_room.
    try:
        from db import deed_menu as _dm_ex
        if _dm_ex.place_of(conn, here)["outdoor_node"]:
            from db import drama_engine as _de_ox
            from db import location_chain as _lc_ox
            from db import order_engine as _oe_ox
            from db import send_out as _so_ox
            _now_ox = _de_ox.now_abs(conn)
            _self_ox = _oe_ox.self_order(conn, cid, _now_ox)
            if (_self_ox or {}).get("kind") == "goto" and _self_ox.get("room"):
                _sr = _self_ox["room"]
                _row = conn.execute(
                    "MATCH (l:LocationNode {id: $id}) RETURN l.type, l.name",
                    {"id": _sr})
                _rt, _rn = (_row.get_next() if _row.has_next() else ("", ""))
                if _rt == "Room":
                    _pr = conn.execute(
                        "MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode {id: $r}) "
                        "WHERE s.type = 'Structure' RETURN s.id, s.name "
                        "ORDER BY s.id LIMIT 1", {"r": _sr})
                    if _pr.has_next():
                        _sr, _rn = _pr.get_next()
                    else:
                        _sr = None
                if _sr and _sr != here and _lc_ox.one_ground(
                        _lc_ox.place_of_location(conn, _sr), here):
                    print(f"[parley] outdoor exit by own word -> {_sr}")
                    return _sr, (_rn or _name_of(_sr))
            _od_id, _od_nm = _so_ox._exit_room(
                conn, cid, here, _now_ox, m.character_locations)
            if _od_id:
                print(f"[parley] outdoor exit -> {_od_nm or _od_id}")
                return _od_id, (_od_nm or _name_of(_od_id))
            return None, None
    except Exception as _ox:
        print(f"[parley] outdoor exit lookup skipped: {_ox}")

    # 1. Her own word.
    try:
        from db import order_engine as _oe_e
        from db import drama_engine as _de_e
        _self = _oe_e.self_order(conn, cid, _de_e.now_abs(conn))
        # kind must be 'goto': an 'avoid' order names a room she is keeping
        # AWAY from, and walking her into it would invert her own word.
        if (_self or {}).get("kind") != "goto":
            _self = None
        _room = (_self or {}).get("room")
        if _room and _room != here:
            print(f"[parley] exit by own word -> {_room}")
            return _room, (_self.get("room_name") or _name_of(_room))
    except Exception as _ex1:
        print(f"[parley] exit: self-order lookup skipped: {_ex1}")

    # 2. The hour's duty.
    try:
        from db import idle_engine as _ie_e
        from db import drama_engine as _de_e2
        from db.household_generator import role_key_of as _rk_e
        _fort = _ie_e.fort_of_room(conn, here)
        if _fort:
            _member = {"cid": cid, "role_key": _rk_e(_roles_of(conn, cid))}
            _duty = _ie_e._schedule_room(conn, _fort, cid, _member,
                                         _de_e2.now_abs(conn))
            if _duty and _duty != here:
                print(f"[parley] exit toward the hour's duty -> {_duty}")
                return _duty, _name_of(_duty)
    except Exception as _ex2:
        print(f"[parley] exit: duty lookup skipped: {_ex2}")

    # 3. A notable room of this keep — the same list she was offered.
    try:
        for _d in m._destinations_for(conn, cid, with_player=True):
            if _d.get("kind") == "in this keep" and _d["id"] != here:
                print(f"[parley] exit into the keep -> {_d['name']}")
                return _d["id"], _d["name"]
    except Exception as _ex3:
        print(f"[parley] exit: destination list skipped: {_ex3}")

    # 4. Anywhere through a wall.
    return m.pick_adjacent_room(conn, here)


def _roles_of(conn, cid):
    try:
        r = conn.execute("MATCH (c:Character {id: $id}) RETURN c.roles",
                         {"id": cid})
        return (r.get_next()[0] if r.has_next() else []) or []
    except Exception:
        return []


# A structured turn's bare `go` is the soul's OWN walk, not an offer to the lord
# (see the SOLO DEPARTURE block in resolve_turn). False restores the narrow rule:
# only `withdraw` / `leave_room` + `go` is solo.
SOLO_BARE_GO = True


def _room_name_of(conn, room_id):
    """A room's name, '' when it cannot be told."""
    if not room_id:
        return ""
    try:
        r = conn.execute("MATCH (l:LocationNode {id: $id}) RETURN l.name",
                         {"id": room_id})
        return (r.get_next()[0] if r.has_next() else "") or ""
    except Exception:
        return ""


BARE_GO_HOLD_MIN = 20

def enrich_fetch_entry_reason(conn, cid, reason, *, members=(), locations=None):
    """Append '(found in <Room>)' to fetch-completion entry reasons when known."""
    low = str(reason or "").lower()
    if not reason or "found in " in low or not any(k in low for k in ("fetched", "sent for you", "summons to")): return reason
    found_rid, found_name = None, ""
    try:
        from db import errand_engine as _ee_fr, idle_engine as _ie_fr
        recs = sorted((r for r in (_ee_fr._errands or {}).values() if r.get("kind") == "fetch" and cid in (r.get("actor"), r.get("target"))),
                      key=lambda r: -(r.get("done_min") or r.get("asked_min") or r.get("created_min") or 0))
        if recs:
            r0 = recs[0]
            found_name, found_rid = str(r0.get("found_room_name") or "").strip(), (r0.get("found_room") or r0.get("target_room"))
            if not found_name and not found_rid and r0.get("actor") and r0.get("target") and (sg := _ie_fr._recall_sighting(r0["actor"], r0["target"])): found_rid = sg[0]
        if not found_name and not found_rid:
            found_rid = next((sg[0] for mc in (members or ()) if mc and mc != cid and (sg := _ie_fr._recall_sighting(cid, mc))), None)
    except Exception: pass
    if not found_name and found_rid and conn is not None: found_name = _room_name_of(conn, found_rid)
    if not found_name: return reason
    base = str(reason).rstrip()
    return f"{base[:-1]} (found in {found_name})." if base.endswith(".") else f"{base} (found in {found_name})"

def _kin_ids(conn, q, cid):
    try:
        r, out = conn.execute(q, {"c": cid}), set()
        while r.has_next():
            if (v := r.get_next()[0]): out.add(str(v))
        return out
    except Exception: return set()

def kinship_label(conn, observer_cid, target_cid):
    """Directional kinship label of `target_cid` from `observer_cid`'s POV."""
    if not conn or not observer_cid or not target_cid or observer_cid == target_cid: return ""
    g = ""
    try:
        if (r := conn.execute("MATCH (c:Character {id: $t}) RETURN coalesce(c.gender, '')", {"t": target_cid})).has_next(): g = str(r.get_next()[0] or "").strip().lower()
    except Exception: pass
    pick = lambda m_w, f_w, n_w: m_w if g == "male" else (f_w if g == "female" else n_w)
    if target_cid in _kin_ids(conn, "MATCH (a:Character {id: $c})-[:MARRIED_TO]-(b:Character) RETURN b.id", observer_cid): return f"your {pick('husband', 'wife', 'spouse')}"
    p_of = lambda x: _kin_ids(conn, "MATCH (p:Character)-[:IS_PARENT_OF]->(a:Character {id: $c}) RETURN p.id", x) | _kin_ids(conn, "MATCH (a:Character {id: $c})-[:IS_CHILD_OF]->(p:Character) RETURN p.id", x)
    k_of = lambda x: _kin_ids(conn, "MATCH (a:Character {id: $c})-[:IS_PARENT_OF]->(k:Character) RETURN k.id", x) | _kin_ids(conn, "MATCH (k:Character)-[:IS_CHILD_OF]->(a:Character {id: $c}) RETURN k.id", x)
    my_p, my_k, t_p = p_of(observer_cid), k_of(observer_cid), p_of(target_cid)
    if target_cid in my_k: return f"your {pick('son', 'daughter', 'child')}"
    if target_cid in my_p: return f"your {pick('father', 'mother', 'parent')}"
    if my_p & t_p: return f"your {pick('brother', 'sister', 'sibling')}"
    if any(target_cid in k_of(k) for k in my_k): return f"your {pick('grandson', 'granddaughter', 'grandchild')}"
    my_gp = set().union(*(p_of(p) for p in my_p)) if my_p else set()
    if target_cid in my_gp: return f"your {pick('grandfather', 'grandmother', 'grandparent')}"
    if t_p & ((set().union(*(k_of(p) for p in my_p)) - {observer_cid}) if my_p else set()): return f"your {pick('nephew', 'niece', 'sibling\'s child')}"
    if my_gp and (t_p & my_gp) and target_cid not in my_p: return f"your {pick('uncle', 'aunt', 'parent\'s sibling')}"
    return "your cousin" if (my_gp & (set().union(*(p_of(p) for p in t_p)) if t_p else set())) else ""

def build_memory_kinship_clause(conn, observer_cid, target_cid):
    lbl = kinship_label(conn, observer_cid, target_cid)
    return f"{lbl} (NOT your own child)" if any(w in lbl for w in ("niece", "nephew", "granddaughter", "grandson", "grandchild")) else lbl

def speaker_ids_from_turns(conn, witnessed_turns, candidate_ids=()):
    """Resolve ONLY actual speaker cids from `witnessed_turns` (never random silent bystanders)."""
    from db import when as _when
    out, names = [], []
    for it in (witnessed_turns or ()):
        if not isinstance(it, (list, tuple)) or not it:
            continue
        sp = str(it[0] or "").strip()
        if sp in ("", "Narrator", "The evening's end"):
            continue
        sid = _when.speaker_id_of(it[1]) if len(it) >= 2 else None
        if sid:
            sid = str(sid)
            if sid not in out:
                out.append(sid)
            continue
        if sp not in names:
            names.append(sp)
    if not names or conn is None:
        return out
    cmap, cids = {}, [str(c) for c in dict.fromkeys(candidate_ids or ()) if c]
    if cids:
        try:
            r = conn.execute("MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.name ORDER BY c.id", {"ids": cids})
            while r.has_next():
                cid, nm = r.get_next()
                if nm and nm not in cmap: cmap[nm] = cid
        except Exception: pass
    for sp in names:
        cid = cmap.get(sp)
        if not cid:
            try:
                r = conn.execute("MATCH (c:Character {name: $n}) RETURN c.id ORDER BY c.id LIMIT 1", {"n": sp})
                cid = r.get_next()[0] if r.has_next() else None
            except Exception: cid = None
        if cid and cid not in out: out.append(cid)
    return out


def _depart_solo(m, conn, winner, dest, tag, *, resolved=False):
    """She has left the circle for a place she named: begin the walk, take its
    first step at once (a parley turn spends no game minute before the lord's
    next line, so a walk that waited for the clock would leave her standing in
    the doorway - idle_engine.depart_after_parley is the established answer),
    and write her word to herself so the castle pass does not snap her back to
    the rota the moment she arrives (the lead lane's own rule) unless her own
    explicit `resolve` already wrote one in this talk (2026-11-15).
    Fails soft: the walk is a courtesy of the lane, not of the turn."""
    try:
        from db import idle_engine as _ie_d
        from db import drama_engine as _de_d
        from db import order_engine as _oe_d
        _now_d = _de_d.now_abs(conn)
        # A walk inside this building is her OWN goto (_begin_goto: no
        # purpose, so _end_goto clears her self order when a door bars her
        # and marks it arrived when she gets there). Only when that cannot
        # reach the place - an ADJOINING one outside this building, which
        # _begin_goto alone cannot cross a threshold to (R3 SHOULD:
        # 'goto:unreachable' left an escorting soul in the room, her lead
        # still live) - does send_to take her (walk | placed | already |
        # held). send_to for EVERY walk stamped purpose 'rota', whose barred
        # end never clears a self order: stranded (afk-1129 rev1).
        _verdict = _ie_d.depart_after_parley(
            conn, winner["id"], _now_d, locations=m.character_locations,
            dest=dest["id"], via_send_to=False)
        if _verdict == "goto:unreachable":
            _verdict = _ie_d.depart_after_parley(
                conn, winner["id"], _now_d, locations=m.character_locations,
                dest=dest["id"], via_send_to=True)
        print(f"[{tag}] {winner['name']} walks to {_the(dest['name'])}: "
              f"{_verdict}")
        if _verdict == "placed":
            # set down beyond the threshold with no goto armed: her walk with
            # the lord ends as _begin_goto ends it for a walk inside - one
            # pair of feet, so a follow (or his arm) ends too, or the next
            # pump pulls her back to his heels (afk-1129 rev1)
            _n_d = _ie_d._notes.get(winner["id"]) or {}
            _f_d = _n_d.pop("follow", None)
            if isinstance(_f_d, dict) and _f_d.get("t_cid"):
                try:
                    from db.goals import mark_done as _md_d
                    _md_d(conn, winner["id"], "follow_person",
                          _f_d["t_cid"], _now_d)
                except Exception as _gx_d:
                    print(f"[{tag}] follow goal close skipped: {_gx_d}")
            _n_d.pop("lead", None)
            _n_d.pop("lead_arrived", None)
            _ie_d.clear_arrived(winner["id"])
            _ie_d.cancel_pending(winner["id"], "she set out for another room")
        if _verdict in ("goto:begin", "walk", "placed", "already") and not resolved:
            _oe_d.set_self_order(
                conn, winner["id"], dest["id"], dest["name"],
                BARE_GO_HOLD_MIN, _now_d,
                why="I took my leave of the lord", origin="spoke",
                live_self_orders=0)
        if _verdict in ("placed", "already"):
            _oe_d.mark_arrived(conn, winner["id"], _now_d)
    except Exception as _dsx:
        print(f"[{tag}] solo departure walk skipped: {_dsx}")


def _session_for(m, player):
    """The player's conversation, as a session — the back-compat default.

    A caller that passes no `sess` means "the player's parley", which is what
    every caller meant before conversations became objects.
    """
    from parley_session import PlayerParley
    return PlayerParley(m, player["id"] if player else None)


# ---------------------------------------------------------------------------
# ADDRESSING (deed channel A3c) — whom the lord's line was FOR.
# ---------------------------------------------------------------------------
# A line in a talk of two or more carries the addressee the player chose. The
# addressee is FAVOURED in the bid round — lifted to the floor the bid prompt's
# own DIRECT ADDRESS rule asks of a named soul (8), and everyone else held
# under it — but the floor is NOT welded: a soul whose own raw bid is 10 with
# the interrupt flag (the urgency test main's who_next/interject already use)
# may still cut in. That is the difference from direct_engage_id, which
# bypasses the round entirely and must stay reserved for being DRAWN IN.
#
# The claim outlives one round: it rides the session (`owed_addressee`) until
# the addressee has spoken or the lord speaks again, so a cut-in does not rob
# them of the answer they were asked for.
ADDRESSEE_FLOOR = 8
CUT_IN_RAW_BID = 10
# C5f: a round whose highest bid is below this SETTLES (nobody wants the floor);
# the chamber window reads the same number for its "would speak" mark.
SETTLE_FLOOR = 4


def owed_addressee_of(sess):
    """The standing claim {"cid", "label"} on this conversation, or None.
    Fails closed: a stand-in session without the field owes nobody."""
    try:
        v = getattr(sess, "owed_addressee", None)
    except Exception:
        return None
    return v if isinstance(v, dict) and v.get("cid") else None


def set_owed_addressee(sess, val):
    try:
        sess.owed_addressee = val
    except Exception:
        pass


# ORCHESTRATOR TEXT (placeholder): the beat when an NPC's offer at a bystander
# cannot reach them (gone from the room, asleep, held elsewhere, no room in
# the circle). Narration may be fixed text; the soul's own answer never is.
OFFER_LAPSED_LINE = "*{actor}'s offer does not reach {target}.*"


def _bystander_barrier(m, conn, sess, winning_id, tid):
    """Why an NPC's offer cannot DRAW this bystander into the talk, or None
    when it can (user 2026-11-08: consent is the soul's own answer through the
    parley prompt, never a dice roll). Present in the speaker's room, alive,
    awake, not held by another talk or npc_scene, not walking off, a seat at a
    formal sitting, and a place in the circle."""
    # The talk's room is the PLAYER's (a door partner's is the far side).
    room = m.character_locations.get(sess.player_id)
    if not room or m.character_locations.get(tid) != room:
        return "not here"
    if tid == sess.player_id:
        return "the lord himself"
    try:
        if m._door_partner() and not m.door_parley.get("door_open"):
            return "behind the door"
    except Exception:
        pass
    try:
        if m._sneak_hidden(sess.player_id, tid):
            return "hidden"
    except Exception:
        pass
    try:
        r = conn.execute(
            "MATCH (c:Character {id: $id}) RETURN coalesce(c.is_dead, false), "
            "c.roles", {"id": tid})
        if not r.has_next():
            return "dead"
        _row_b = r.get_next()
        if _row_b[0]:
            return "dead"
        if "Player" in (_row_b[1] or []):
            return "the lord himself"
    except Exception:
        return "unknown"
    try:
        from db import verb_law as _vl_b
        from db import drama_engine as _de_b
        if _vl_b._asleep(conn, tid, _de_b.now_abs(conn)):
            return "asleep"
    except Exception:
        pass
    try:
        if tid in (set(_psess.busy_cids()) - set(sess.members)):
            return "in another talk"
    except Exception:
        pass
    try:
        import sys as _sys_b
        _sc_b = _sys_b.modules.get("db.npc_scene")
        if _sc_b is not None and tid in set(_sc_b.member_cids()):
            return "in a scene"
    except Exception:
        pass
    try:
        from db import idle_engine as _ie_b
        if tid in _ie_b.walking_cids():
            return "walking off"
    except Exception:
        pass
    if getattr(sess, "formal", False):
        try:
            if tid not in set(_psess.formal_seated() or ()):
                return "no seat"
        except Exception:
            return "no seat"
    if not _psess.has_room(sess.members):
        return "circle full"
    return None


def carry_order(sess, cid, proposal):
    """An order put to a soul who did not hold the floor waits for their own
    next turn (A3b). One per soul: a newer command replaces an older one."""
    if not cid or not proposal:
        return
    try:
        book = getattr(sess, "carried_orders", None)
        if book is not None:
            book[cid] = dict(proposal)
    except Exception:
        pass


def carry_note(sess, cid, text):
    """A one-turn VOLATILE note waiting for a soul's own next turn (the lord's
    accusation, 2026-10-12): every member of the talk is told what was said,
    and the one accused answers it. Several may wait; each soul's are taken
    (and spent) on their turn (take_carried_notes)."""
    if not cid or not text:
        return
    try:
        book = getattr(sess, "carried_notes", None)
        if book is not None:
            book.setdefault(cid, []).append(str(text))
    except Exception:
        pass


# C8 (Opus text 11-01): the lord's answer to a DEPOSE plot an NPC put to him
# face to face, as the one-turn VOLATILE act_note on the NPC's own next turn.
DEPOSE_ANSWER_NOTE = "The lord has given you an answer to your plot: {answer_words}."
_DEPOSE_ANSWER_WORDS = {
    "pledged": "he will back it",
    "refused": "he will have no part in it",
    "denounced": "he will have no part in it, and means to see it stopped",
}


def answer_plot_put_to_player(conn, sess, player_id, plot_id, choice):
    """The player's chip (join | back | refuse | report) answering the plot an
    NPC put to him FACE TO FACE: C5's one door settles it
    (plot_schemes.answer_invitation, channel "face" - the leader learns at
    once), and when the plot is a depose plot the leader hears the lord's
    answer on his next turn (DEPOSE_ANSWER_NOTE, carried). A letter is
    answered through /api/intrigue/answer or the letter's own chips instead.
    -> answer_invitation's dict."""
    from db import plot_schemes, plots
    plot = plots.get_plot(conn, plot_id)
    res = plot_schemes.answer_invitation(conn, plot_id, player_id, choice,
                                         channel="face")
    if res.get("ok"):
        note_depose_answer(sess, plot, choice)
    return res


def note_depose_answer(sess, plot, choice):
    """The depose plot's leader hears the lord's face-to-face answer on his own
    next turn (DEPOSE_ANSWER_NOTE, carried). A no-op for any other plot kind."""
    if not plot or plot.get("kind") != "depose":
        return
    words = _DEPOSE_ANSWER_WORDS["pledged" if choice in ("join", "back")
                                 else "refused" if choice == "refuse"
                                 else "denounced"]
    carry_note(sess, str(plot.get("leader_id") or ""),
               DEPOSE_ANSWER_NOTE.format(answer_words=words))


def take_carried_notes(sess, cid):
    try:
        book = getattr(sess, "carried_notes", None)
        return book.pop(cid, None) or [] if book else []
    except Exception:
        return []


def take_carried_order(sess, cid):
    try:
        book = getattr(sess, "carried_orders", None)
        return book.pop(cid, None) if book else None
    except Exception:
        return None


def pending_carried_order_cid(sess, valid_cids=None):
    """First member cid with a carried order waiting, when no other present
    member holds the floor claim (`owed_addressee` is None or that cid)."""
    try:
        book = getattr(sess, "carried_orders", None) or {}
        members = getattr(sess, "members", None) or ()
        owed = (owed_addressee_of(sess) or {}).get("cid")
        for cid in list(book):
            if cid in members and (valid_cids is None or cid in valid_cids) \
                    and not (owed and owed != cid and owed in members):
                return cid
    except Exception:
        pass
    return None


def carry_challenge(sess, cid, record):
    """An NPC's attempt (the `attempt` act) was rolled on the turn it was
    made; what it came to waits for a soul's OWN next turn — the target's
    (they were tried on) and the attempter's (what their try came to). A
    list per soul: one may be tried on by two people before speaking."""
    if not cid or not record:
        return
    try:
        book = getattr(sess, "carried_challenges", None)
        if book is not None:
            book.setdefault(cid, []).append(dict(record))
    except Exception:
        pass


def take_carried_challenge(sess, cid):
    """-> the records waiting for `cid` (spent), or []."""
    try:
        book = getattr(sess, "carried_challenges", None)
        return list(book.pop(cid, None) or []) if book else []
    except Exception:
        return []


def carried_challenge_directive(sess, cid, records):
    """The outcome words for records taken off the book for `cid`, in the
    order they were carried. A target reads the attempt through
    challenge.build_directive with the attempter's name as THIS soul knows
    it (a background scene's per-viewer label map, npc_scene F3); the
    attempter reads challenge.try_result_line."""
    from db import challenge as _chal_c
    lmap = {}
    try:
        lmap = (getattr(sess, "label_maps", None) or {}).get(cid) or {}
    except Exception:
        lmap = {}
    out = []
    for r in records or []:
        ctype, band = r.get("ctype"), r.get("band") or "full_failure"
        if r.get("role") == "target":
            nm = r.get("actor_name")
            nm = lmap.get(nm, nm) if nm else None
            if r.get("standing"):
                line = _chal_c.standing_directive(ctype, band, False,
                                                  actor_name=nm)
            else:
                line = _chal_c.build_directive(ctype, band, False,
                                               actor_name=nm)
            out.append(line + _chal_c.stake_clause(ctype, r.get("stake")))
        elif r.get("role") == "chaperone":
            out.append(r.get("directive") or "")
        elif r.get("role") == "attempter":
            out.append(_chal_c.try_result_line(
                ctype, band, r.get("target_label"),
                standing=bool(r.get("standing"))))
    return " ".join(x for x in out if x)


def addressee_label(label):
    """The addressee a player line in a talk of several is filed with
    (`when.Said.to`): whom it was for, as the PLAYER may name them
    (masked_turn_name). `label` None means the whole circle ("all").

    It rode the line's TEXT as "(to X) ..." until 10-05, and the model copied
    that shape into its own speech; the transcript now shows it in the line's
    LABEL (`when.render_line`: "Name (to X, ...): ...") and the words stay
    exactly as typed."""
    return label or "all"


# PROMPT TEXT — orchestrator owns wording
def cut_in_note(addressee_label):
    """The volatile line for a winner who is NOT the addressee: the
    words were for someone else, and they are cutting in."""
    # No name for the speaker of those words: this soul may not know them
    # (fog of war), and the transcript above already shows who spoke.
    who = addressee_label or "someone else"
    return (f"YOU ARE CUTTING IN — the last words spoken were for {who}, not "
            f"for you, and {who} has not yet answered. Nobody asked you. If "
            "you speak, you speak as one who interrupts: answer what stirred "
            "you, never as though the words had been put to you.\n\n")


# PROMPT TEXT — orchestrator owns wording
def addressee_bid_note(addressee_label):
    """The volatile line on the bid round naming whom the player addressed."""
    if not addressee_label:
        return ""
    return (f"THE LAST WORDS SPOKEN WERE ADDRESSED TO: {addressee_label}. "
            "They are owed the answer; another cuts in only if something "
            "truly stirs them to.")


def _last_voice(session_history, names):
    """The last history entry that is somebody's talk. bf1107 FX1 (Argon
    C-TRANSCRIPT-1): the knock banner is a stage direction filed under the
    KNOCKER's name (or "Someone"), who is in no parley - it must not read as
    "the last to speak", or a lone NPC who just spoke soliloquizes again and
    the bidding un-mutes her. Entries whose speaker is neither the lord nor a
    member (names) are skipped when they are door stage directions."""
    for ent in reversed(session_history or []):  # noqa
        who, txt = ent[0], (ent[1] if len(ent) > 1 else "")
        if who not in names and isinstance(txt, str) and txt.startswith("*") \
                and (txt.endswith(" is at the door.*")
                     or txt == "*Someone knocks at the door.*"):
            continue
        return ent
    return None


def select_speaker(m, conn, ai_client, player, npcs, npc_dict,
                   session_history, *, direct_engage_id=None,
                   one_on_one=True, settle_if_last_spoke=False, sess=None,
                   addressee=None, bypass_addressee=False):
    """The bidding round with its bypasses. Returns a dict:
    {settled, winning_id, highest_bid, winner_bid, bids, prompts,
     bidding_prompt}. settled=True means nobody claims the turn (the
    endpoint decides what a settle MEANS — chat closes the parley, banter
    just returns).

    `addressee` (deed channel A3c): the cid — or {"cid", "label"} — the
    lord's line was for. Favoured in the round, never welded (see
    ADDRESSEE_FLOOR). None reads the session's standing claim
    (`owed_addressee`), which is how the rounds AFTER the lord's line keep
    it; a session with no claim bids exactly as it always did."""
    sess = sess or _session_for(m, player)
    if isinstance(addressee, dict):
        _addr_cid = addressee.get("cid")
    elif addressee:
        _addr_cid = addressee
    else:
        _addr_cid = (owed_addressee_of(sess) or {}).get("cid")
    if _addr_cid == "all":
        _addr_cid = None
    winning_id = None
    highest_bid = -1
    winner_bid = {}
    bids = {}
    prompts = {}
    bidding_prompt = ""

    active_npcs = [npc for npc in npcs if npc["id"] in sess.members]

    # A thin soul can reach a direct address unminted (a courier who arrived on
    # the tick, staff nobody has spoken to). Mint them rather than falling
    # through to a bidding round they cannot be carded for.
    #
    # THE ROSTER IS THE CALLER'S. Rebinding `npcs`/`npc_dict` here only rebinds
    # this function's locals — the caller then does `npc_dict[winning_id]` on
    # its own stale dict and raises KeyError, turning a graceful fall-through
    # into a 500. So the refresh is REPORTED back (`roster_refreshed`) and the
    # caller re-reads before it looks the winner up.
    roster_refreshed = False
    if direct_engage_id and direct_engage_id not in npc_dict:
        print(f"[parley] direct_engage_id {direct_engage_id} not in npc_dict "
              "— materializing on demand")
        try:
            m.generate_placeholder_character_on_demand(conn, direct_engage_id)
            # The parley's cast: a door partner (doors WP5) stays in it.
            _pc = getattr(m, "_parley_cast", None)
            player, npcs = (_pc(conn) if _pc is not None
                            else m.fetch_characters(conn))
            npc_dict = {n["id"]: n for n in npcs}
            active_npcs = [npc for npc in npcs if npc["id"] in sess.members]
            roster_refreshed = direct_engage_id in npc_dict
        except Exception as _mex:
            print(f"[parley] direct_engage_id materialization failed: {_mex}")

    # WHO IS OWED A ROUND (2026-09-11).
    #
    # A bystander is anyone in the room who is not in the talk. Two things
    # buy them a bidding round even in a two-hander:
    #
    #   NAMED. Their name was spoken in the talk beside them. That is not
    #   being addressed and must not admit them (it did, and a soul made a
    #   member in silence never got the joiner note, so she answered a
    #   question the lord had put to someone else). It buys one round, in
    #   which she may step in or keep her peace.
    #
    #   THE FIFTH TURN. Otherwise a soul standing by a private talk is mute
    #   by construction, however long they stand there. Every fifth turn
    #   opens the floor to them. Not every turn: a round costs ~3s of
    #   latency, and a two-hander with nobody else in the room still skips
    #   the query entirely.
    _bystanders = [n for n in npcs
                   if n["id"] not in sess.members
                   and n["id"] != sess.player_id]
    _named_here = {n["id"] for n in _bystanders} \
        & set(getattr(sess, "named", set()) or set())
    _turns = int(getattr(sess, "turn_count", 0) or 0)
    _round_due = bool(_bystanders) and (
        bool(_named_here) or (_turns > 0 and _turns % 5 == 0))
    # Set when the ROUND BELOW IS THE ONE-ON-ONE'S: its result is read by
    # a different rule (see THE FORCED ROUND at the foot of this function).
    _forced_round = False

    _direct_id = direct_engage_id
    _direct_motive = "Addressed directly; answering."
    _direct_prompt = "Direct address: bidding bypassed."
    if (not _direct_id and bypass_addressee and _addr_cid
            and _addr_cid in npc_dict and _addr_cid in sess.members):
        _direct_id = _addr_cid
        _direct_motive = "Addressed directly; answering."
        _direct_prompt = "Direct To:<Name> address: bidding bypassed."
        print(f"[parley] direct To:{npc_dict[_direct_id].get('name')} bypass: skipping bid call")

    if _direct_id and _direct_id in npc_dict:
        # You spoke to them by name: they answer. The opening exchange
        # needs no bidding round — and a feast hall of eighty must not
        # sit for an eighty-card bid prompt before someone says hello.
        winning_id = _direct_id
        highest_bid = 7
        winner_bid = {"bid": 7, "interrupt": False,
                      "motive": _direct_motive}
        bids[winning_id] = winner_bid
        bidding_prompt = _direct_prompt
    elif one_on_one and len(active_npcs) == 1 and not _round_due:
        # A true ONE-ON-ONE: exactly one NPC is in the conversation. There is
        # no "who speaks up" question — the person you are talking with simply
        # answers. Bidding is only for a room of several active voices, so we
        # skip the whole bid query (faster) and it can never "settle" from low
        # bids. It ends via the NPC's own leave_room/transition_to_passive/
        # [farewell], the player walking away, or idle decay.
        winner = active_npcs[0]
        winning_id = winner["id"]
        highest_bid = 10
        winner_bid = {"bid": 10, "interrupt": False,
                      "motive": "One-on-one; answering."}
        bids[winning_id] = winner_bid
        bidding_prompt = "One-on-one: bidding bypassed."
        print("[parley] one-on-one: bidding bypassed")
    elif len(npcs) == 1:
        winner = active_npcs[0] if active_npcs else npcs[0]
        _lv = _last_voice(session_history, {winner["name"],
                                            (player or {}).get("name")})
        if settle_if_last_spoke and _lv \
                and _lv[0] == winner["name"]:
            # The lone NPC just spoke — they must not soliloquize.
            return {"settled": True, "winning_id": None, "highest_bid": 0,
                    "winner_bid": {}, "bids": {}, "prompts": {},
                    "bidding_prompt": "",
                    "roster_refreshed": roster_refreshed}
        winning_id = winner["id"]
        highest_bid = 10
        winner_bid = {"bid": 10, "interrupt": False,
                      "motive": "Direct turn-taking sequence engaged."}
        bids[winner["id"]] = winner_bid
        bidding_prompt = "Single active NPC present: bidding bypassed."
    else:
        # A one-on-one that fell through here did so because a round is
        # owed — it runs the SAME round as a full table, and only the
        # reading of the result differs.
        _forced_round = bool(one_on_one and len(active_npcs) == 1)
        if _forced_round:
            print("[parley] one-on-one: bid round held for "
                  + ("a named bystander" if _named_here
                     else "the fifth turn"))

        # THE ARBITER SEES FIVE LINES. At a two-hour council that is nothing:
        # a soul who has held the floor six times looks identical to one who has
        # never spoken, so the bidding cannot tell an eager voice from a hoarse
        # one. The tally is the same mechanical block the dialogue prompt gets —
        # counted, not generated, and free.
        _tally = ""
        if getattr(sess, "formal", False):
            try:
                from db import council_session as _cs_t
                _sp = getattr(sess, "spoke_count", None) or {}
                _ws = getattr(sess, "turns_since", None) or {}
                _rows = []
                for _n in sorted(npcs, key=lambda x: x.get("id") or ""):
                    if _n["id"] not in sess.members:
                        continue
                    _rows.append((_n.get("name") or "someone",
                                  m._station_word(_n.get("roles")),
                                  int(_sp.get(_n["id"], 0) or 0),
                                  int(_ws.get(_n["id"], 0) or 0)))
                _chair_nm = None
                for _n in npcs:
                    if _n["id"] == getattr(sess, "chair_id", None):
                        _chair_nm = _n.get("name")
                        break
                _ml_t, _mo_t = None, None
                try:
                    import parley_session as _ps_tb
                    if _ps_tb.formal_is_council():
                        _mo_t = _ps_tb.formal_motion() or ""
                        _ml_t = _ps_tb.formal_matter_line() or ""
                except Exception:
                    _ml_t, _mo_t = None, None
                _tally = _cs_t.tally_block(
                    _rows, decided=getattr(sess, "decided", ()) or (),
                    votes=getattr(sess, "votes", None),
                    chair_name=_chair_nm,
                    matter_line=_ml_t, motion=_mo_t)
            except Exception as _tx:
                print(f"[council] bid tally skipped: {_tx}")
                _tally = ""

        # WHAT BEING NAMED FEELS LIKE FROM OUTSIDE THE TALK. The bid card
        # reads `parley_bystander_note` for a PASSIVE soul, and this is the
        # whole of what the mention buys her: an invitation to bid, and
        # leave to decline it. Written for this round only, and only where
        # no other note already stands (the partner of an interrupted chat
        # has one, and hers says something truer).
        _notes_set = []
        _called_b = getattr(m, "parley_called_by_lord", None)
        for _nc in _named_here:
            if _nc not in m.parley_bystander_note:
                if _called_b is not None and _nc in _called_b:
                    # The lord called her by name, TO her (main's scan):
                    # being spoken to, not spoken of (report 223942).
                    m.parley_bystander_note[_nc] = (
                        "The lord has just called you by your name - "
                        "speaking to you, though you stand outside the talk. "
                        "He means you: if you answer, answer him.")
                else:
                    m.parley_bystander_note[_nc] = (
                        "Your name was spoken a moment ago in the talk beside "
                        "you. Being spoken of is not being spoken to: bid to "
                        "join only if you have something worth saying to them, "
                        "and hold your peace otherwise.")
                _notes_set.append(_nc)
        if _called_b is not None:
            _called_b.clear()

        # WHOM THE LORD ADDRESSED, said to the arbiter beside the tally
        # (A3c). The card name, not a masked one: the arbiter scores cards
        # by name and is no soul's eyes. The favour itself is mechanical,
        # below; this only keeps the arbiter's reasons honest.
        _addr_note = ""
        if _addr_cid and _addr_cid in npc_dict:
            _addr_note = addressee_bid_note(npc_dict[_addr_cid].get("name"))
        _tally = "\n".join(x for x in (_tally, _addr_note) if x)

        # Broadcast Stage 1 Bids in a single, unified room evaluation
        try:
            # bf1107 C-TRANSCRIPT-2 (user 11-06): the arbiter reads each
            # bidder only what that bidder HEARD (heard_only, the one filter).
            # Souls with the same view share one call; usually that is all of
            # them, so the common case is the single call it always was.
            from db import when as _when_bid
            _views = {}
            for _bn in npcs:
                _vh = _when_bid.heard_only(session_history, _bn["id"],
                                           _bn.get("name"))[-5:]
                _views.setdefault(tuple(id(x) for x in _vh), (_vh, []))[1].append(_bn)
            if len(_views) > 3:     # bound the cost: one call, what ALL heard
                _all = [_bn["id"] for _bn in npcs]
                _vh = [ln for ln in session_history
                       if all(_when_bid.heard_by(ln[1] if len(ln) > 1 else None, c)
                              for c in _all)][-5:]
                _views = {(): (_vh, list(npcs))}
            if len(_views) <= 1:
                _vh = next(iter(_views.values()))[0] if _views else session_history[-5:]
                bids_json, bidding_prompt = m.run_unified_bid_query(
                    ai_client, npcs, _vh, player, conn, tally=_tally)
            else:
                bids_json, bidding_prompt = {}, ""
                for _vh, _grp in _views.values():
                    _bj, _bp = m.run_unified_bid_query(
                        ai_client, _grp, _vh, player, conn, tally=_tally)
                    if isinstance(_bj, dict):
                        bids_json.update(_bj)
                    elif isinstance(_bj, list):     # the list shape find_fuzzy_bid reads
                        for _it in _bj:
                            if isinstance(_it, dict) and _it.get("name"):
                                bids_json[str(_it["name"])] = _it
                    bidding_prompt = (bidding_prompt + "\n\n=====\n\n" if bidding_prompt else "") + _bp
        finally:
            for _nc in _notes_set:
                m.parley_bystander_note.pop(_nc, None)
            # THE MENTION IS SPENT BY THE ROUND, not by the joining. She
            # was offered the floor; a second offer on the next turn would
            # be the engine asking again until it got the answer it wanted.
            try:
                sess.named.clear()
            except Exception:
                pass

        last_speaker_id = sess.player_id
        _lv = _last_voice(session_history,
                          {n["name"] for n in npcs} | {(player or {}).get("name")})
        if _lv:
            last_sp_name = _lv[0]
            for npc in npcs:
                if npc["name"] == last_sp_name:
                    last_speaker_id = npc["id"]
                    break

        # Structure bids matching the previous schema, enforcing last
        # speaker and pending requests cannot bid.
        # MEMBERSHIP WINS OVER PENDINGNESS: a soul in both sets is a stale
        # knock, not a doorway case — muting a full member because his old
        # join request was never discarded is the bug that let a two-voice
        # parley settle itself shut.
        _pending_only = set(sess.pending) - set(sess.members)
        for npc in npcs:
            npc_bid = m.find_fuzzy_bid(bids_json, npc["name"])
            if npc["id"] == last_speaker_id \
                    or npc["id"] in _pending_only:
                # INTERRUPT IS THE ONE EXEMPTION. The model has always been
                # asked for `interrupt` alongside the bid — "a high-stakes,
                # dramatic interrupt" — and this engine read only `bid` and
                # threw the flag away. Cutting in on the person who just spoke
                # is precisely what an interrupt IS, so it is the one case the
                # just-spoke silence does not cover. Pending joiners stay
                # barred either way: they have not been admitted yet.
                if (npc["id"] in _pending_only
                        or not bool((npc_bid or {}).get("interrupt"))):
                    npc_bid = {"bid": 0, "interrupt": False,
                               "motive": "I just spoke or am pending join "
                                         "approval and cannot bid."}
            bids[npc["id"]] = npc_bid
            prompts[npc["id"]] = bidding_prompt

        # THE FLOOR IS NOT SIMPLY THE LOUDEST VOICE.
        #
        # Two adjustments, and both only bite at a table of several — a
        # two-hander is bypassed long before here.
        #
        #   RECOGNITION: a chaired meeting has someone whose job is to decide
        #   who speaks next. Shaped exactly like the direct_engage bypass above
        #   (a fabricated bid above the floor), because "the chair recognises
        #   you" and "the lord addressed you" are the same act.
        #
        #   URGE: the idle engine has carried an anti-starvation device for
        #   years — a soul DENIED a turn accumulates `urge`, and it is what
        #   stops one loud soul owning the league. The parley had nothing of
        #   the kind, and its only response to silence was to throw you out
        #   after seven turns. Here the wait itself becomes a claim, so a quiet
        #   councillor eventually gets the floor instead of the door.
        #
        # NOT EVERYONE AT A TABLE NEEDS TO SPEAK. A shy councillor who would
        # rather listen is behaving correctly, and a council where all ten take
        # turns by rota is a worse scene than one where four argue and six
        # watch. The law is not "everyone is heard" — it is "nobody is MUTE BY
        # CONSTRUCTION". Silence must be a choice the soul makes, never a door
        # the engine has bolted.
        #
        # It was bolted, twice over. The urge bonus was guarded by `score > 0`,
        # so a soul the arbiter rated 0 accumulated nothing however long they
        # sat, and it capped at +3, so even a 1-bidder who waited all afternoon
        # topped out AT the settle floor and a 0-bidder below it. Meanwhile the
        # recognition bypass below read a mark that nothing anywhere set, so the
        # chair could not call on anyone either. Both doors shut: a live
        # ten-seat sitting heard its four officers trade a grain shortfall and
        # the quiet six could not have joined in had they wanted to.
        #
        # The ladder reaches 4 at five turns of silence — deliberately just
        # enough to fill a LULL, when nobody else wants the floor, and never
        # enough to displace an officer bidding 8. So a quiet soul is drawn out
        # by the silence itself rather than dragged into a crisis, and the two
        # deliberate doors — the chair recognizing them, or the lord naming
        # them (direct_engage_id, above) — clear the floor outright.
        _recognized = getattr(sess, "recognized_id", None)
        _formal_bid = bool(getattr(sess, "formal", False))
        # CHAIR PULLBACK (Option C): when debate on the active Matter has run
        # long or `move_motion` has stood without action, boost the Chair's bid
        # floor so the Chair gets the floor to pull wandering talk back in their
        # own voice (directive injected in resolve_turn when they actually speak).
        _chair_pb_id = None
        if _formal_bid:
            try:
                from db import council_session as _cs_pb
                if _cs_pb.chair_pullback_needed(sess):
                    _cid_pb = getattr(sess, "chair_id", None)
                    if (_cid_pb and _cid_pb in bids
                            and _cid_pb not in _pending_only
                            and _cid_pb != last_speaker_id):
                        _chair_pb_id = _cid_pb
            except Exception as _pbx:
                print(f"[council] chair pullback check skipped: {_pbx}")
                _chair_pb_id = None
        # THE ADDRESSEE'S FAVOUR (A3c) — only for a soul who may bid at all:
        # a pending knock stays barred, and a soul who just spoke has had
        # their answer (their claim is spent by then anyway).
        _addr_live = (_addr_cid if _addr_cid and _addr_cid in bids
                      and _addr_cid not in _pending_only
                      and _addr_cid != last_speaker_id else None)
        # A SOUL DRAWN IN BY AN OFFER IS OWED HER ANSWER before it lapses
        # (OFFER_WAIT_TURNS): the lord's claim, when one stands, comes first
        # and is met; the round after, she is floored like an addressee.
        _offer_live = None
        try:
            from db import handshake as _hs_ol
            _tc_ol = int(getattr(sess, "turn_count", 0) or 0)
            for _oc, _orec in list(_hs_ol._offers(sess).items()):
                if _orec.get("drawn_in") and _oc in bids \
                        and _oc not in _pending_only \
                        and _oc != last_speaker_id \
                        and _tc_ol - int(_orec.get("turn") or 0) \
                        <= _hs_ol.OFFER_WAIT_TURNS:
                    _offer_live = _oc
                    break
        except Exception:
            _offer_live = None
        if _addr_live:
            _offer_live = None
        for nid, bid_data in bids.items():
            score = int(bid_data.get("bid", 0) or 0)
            # The model's OWN number, stashed before recognition or the
            # ladder touches it. Urgency (the auto-played cut-in) must read
            # this: a soul laddered up from mere patience, or recognized by
            # the chair, has not chosen to break in over the lord.
            bid_data.setdefault("raw_bid", score)
            if _recognized and nid == _recognized:
                score = max(score, 7)
                bid_data["motive"] = ("Recognized by the chair. "
                                      + str(bid_data.get("motive") or ""))[:200]
            elif _formal_bid:
                waited = int((sess.turns_since or {}).get(nid, 0) or 0)
                if waited >= 2:
                    bump = min(5, waited - 1)
                    if bump:
                        score = min(10, score + bump)
                        bid_data["motive"] = (
                            f"Has sat silent {waited} turns. "
                            + str(bid_data.get("motive") or ""))[:200]
            if _addr_live:
                if nid == _addr_live:
                    if score < ADDRESSEE_FLOOR:
                        score = ADDRESSEE_FLOOR
                        bid_data["motive"] = (
                            "Addressed by the lord. "
                            + str(bid_data.get("motive") or ""))[:200]
                elif not (bool(bid_data.get("interrupt"))
                          and int(bid_data.get("raw_bid", 0) or 0)
                          >= CUT_IN_RAW_BID):
                    # Not asked, and not urgent enough to break in: held
                    # under the addressee. Only the interrupt path cuts in.
                    score = min(score, ADDRESSEE_FLOOR - 1)
            if _offer_live and nid == _offer_live \
                    and score < ADDRESSEE_FLOOR:
                score = ADDRESSEE_FLOOR
                bid_data["motive"] = (
                    "An offer waits for your answer. "
                    + str(bid_data.get("motive") or ""))[:200]
            elif _offer_live and nid != _offer_live \
                    and not (bool(bid_data.get("interrupt"))
                                      and int(bid_data.get("raw_bid", 0) or 0)
                                      >= CUT_IN_RAW_BID):
                # L1679: held under her as under an addressee - only an
                # urgent cut-in breaks in before her answer is owed.
                score = min(score, ADDRESSEE_FLOOR - 1)
            if (_chair_pb_id and nid == _chair_pb_id and not _addr_live
                    and not _offer_live):
                if score < 9:
                    score = 9
                bid_data["motive"] = (
                    "Pulling the council back to the active matter. "
                    + str(bid_data.get("motive") or ""))[:200]
            bid_data["bid"] = score
            if score > highest_bid or (
                    score == highest_bid
                    and (((_addr_live or _offer_live)
                          and nid in (_addr_live, _offer_live))
                         or (_chair_pb_id and nid == _chair_pb_id
                             and not _addr_live and not _offer_live))):
                highest_bid = score
                winning_id = nid

        # RECOGNITION IS SPENT WHEN IT IS USED. The chair calls on one soul for
        # one turn; leaving the mark set would re-recognize them every round
        # until someone else was named, handing the same councillor the floor
        # forever.
        if _recognized:
            try:
                sess.recognized_id = None
            except Exception:
                pass

    # THE FORCED ROUND. A round held inside a one-on-one is an OFFER to
    # whoever stands by, never a vote on whether the talk continues: its
    # only possible outcomes are "someone stepped in" and "nobody did".
    #
    # So it must never come back settled. `settled` closes the parley at
    # the chat endpoint, and a two-hander whose partner is mid-sentence
    # would be shut because a servant across the room declined to speak.
    if _forced_round:
        if not (winning_id and winning_id not in sess.members
                and highest_bid >= 4):
            winner = active_npcs[0]
            winning_id = winner["id"]
            highest_bid = 10
            winner_bid = {"bid": 10, "interrupt": False,
                          "motive": "One-on-one; answering (a round was "
                                    "held, nobody stepped in)."}
            bids[winning_id] = winner_bid

    settled = highest_bid < SETTLE_FLOOR
    return {"settled": settled, "winning_id": winning_id,
            "highest_bid": highest_bid, "winner_bid": winner_bid,
            "bids": bids, "prompts": prompts,
            "bidding_prompt": bidding_prompt,
            # True when a thin soul was minted mid-call: the caller's roster is
            # now stale and MUST be re-read before the winner is looked up.
            "roster_refreshed": roster_refreshed}


# ---------------------------------------------------------------------------
# The anti-sycophancy challenge — the referee judges, the SERVER rolls, the
# dialogue model performs a fixed outcome.
# ---------------------------------------------------------------------------

# PROMPT TEXT — orchestrator owns wording
CHAPERONE_ENTRY_DIRECTIVE = (
    "you have just come into this room because {child} called for a "
    "grown-up, and from the doorway you overheard the last of what passed "
    "between {child} and {offender}: talk no grown soul should put to a "
    "child. You are {relation}. Say that you heard it, rebuke {offender} "
    "for it plainly, as boldly as your station against theirs allows, and "
    "take {child} out of the room with you now. This is your one line here.")

# Chaperones summoned and not yet heard (the interject lane pops one: a soul
# who came through the door speaks NEXT, before the player can reply).
_PENDING_CHAPERONES = []
_CHAPERONE_TTL_S = 180


def _structure_of(conn, room):
    """The Structure (building) a room is in, else None."""
    if not room:
        return None
    try:
        rows = conn.execute(
            "MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode {id: $r}) "
            "WHERE s.type = 'Structure' RETURN s.id ORDER BY s.id LIMIT 1",
            {"r": room})
        return rows.get_next()[0] if rows.has_next() else None
    except Exception:
        return None


def _living_parents(conn, child_cid):
    """{parent cid: gender} of the child's living parents."""
    out = {}
    try:
        rows = conn.execute(
            "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character {id: $c}) "
            "WHERE coalesce(p.is_dead, false) = false "
            "RETURN p.id, p.gender", {"c": child_cid})
        while rows.has_next():
            pid, g = rows.get_next()
            out[pid] = g or ""
    except Exception as _px:
        print(f"[chaperone] parents unreadable: {_px}")
    return out


def pick_chaperone(m, conn, room, child_cid, exclude=()):
    """Who comes for a child in `room`: a living parent in the same BUILDING
    first; else the NEAREST grown soul in that building (door-graph steps,
    idle_engine._hops); else the nearest grown soul in the fort. Never an
    `exclude`d soul (the offender, the player) and never someone already in
    the room. -> (roster record, parent_gender or None) or (None, None)."""
    from db import idle_engine as _ie_c
    from db import drama_engine as _de_c
    from db import ages as _ages_c
    locs = m.character_locations
    fort = _ie_c.fort_of_room(conn, room)
    if not fort:
        return None, None
    skip = set(exclude) | {child_cid}
    cands = [r for r in _de_c._load_roster(conn, fort)
             if r["cid"] not in skip
             and not _ages_c.is_minor(r.get("age", 30))
             and locs.get(r["cid"]) and locs.get(r["cid"]) != room]
    if not cands:
        return None, None
    parents = _living_parents(conn, child_cid)
    here = _structure_of(conn, room)
    _sc = {}

    def _bld(r):
        loc = locs.get(r["cid"])
        if loc not in _sc:
            _sc[loc] = _structure_of(conn, loc)
        return _sc[loc]

    def _key(r):
        return (_ie_c._hops(conn, room, locs.get(r["cid"])),
                r.get("name") or "", r["cid"])
    in_b = [r for r in cands if here and _bld(r) == here]
    pool = [r for r in in_b if r["cid"] in parents] or in_b or cands
    chap = min(pool, key=_key)
    return chap, (parents.get(chap["cid"]) if chap["cid"] in parents
                  else None)


def summon_chaperone(m, conn, child, offender, tag, sess=None, player=None,
                     offender_label=None):
    """THE CHILD'S CALL FOR HELP (walk-only epic, 2026-10-07). A grown soul of
    the child's household comes THROUGH THE DOOR - a barred door does not
    stop them (user: no continuity): placed in the room now (Structure anchor,
    materialized), admitted to the parley through the ONE door, and filed as
    the NEXT speaker (the interject lane pops it) with CHAPERONE_ENTRY_DIRECTIVE
    carried to their turn. `child` / `offender` are character dicts (id,
    name); `offender_label` is how the chaperone would name them (the lord's
    label for a player), else their name. -> the chaperone's name, or None."""
    try:
        import time as _t
        import move_engine
        locs = m.character_locations
        room = locs.get(child["id"])
        if not room:
            return None
        excl = {(offender or {}).get("id"), (player or {}).get("id")}
        chap, pgender = pick_chaperone(m, conn, room, child["id"],
                                       exclude={e for e in excl if e})
        if chap is None:
            print(f"[{tag}] chaperone: nobody in the fort to call")
            return None
        came_from = locs.get(chap["cid"])
        anchor = _structure_of(conn, room) or room
        move_engine.place_npc(chap["cid"], room, anchor_id=anchor)
        conn.execute("MATCH (c:Character {id: $c}) "
                     "SET c.is_placeholder = false", {"c": chap["cid"]})
        _door_in = getattr(m, "_admit_to_parley", None)
        if _door_in is not None:
            _door_in(chap["cid"], why=f"{child['name']} called for you")
        elif sess is not None:
            sess.members.add(chap["cid"])
        if pgender:
            relation = (f"{child['name']}'s "
                        + ("mother" if str(pgender).lower().startswith("f")
                           else "father"))
        else:
            relation = f"a grown soul of {child['name']}'s household"
        if offender_label is None:
            offender_label = (offender or {}).get("name") or "them"
            if player is not None and (offender or {}).get("id") \
                    == player.get("id") and hasattr(m, "_lord_label_for"):
                offender_label = m._lord_label_for(
                    chap["cid"], player) or offender_label
        directive = CHAPERONE_ENTRY_DIRECTIVE.format(
            child=child["name"], offender=offender_label, relation=relation)
        if sess is not None:
            carry_challenge(sess, chap["cid"], {
                "role": "chaperone", "directive": directive})
        _PENDING_CHAPERONES.append({
            "cid": chap["cid"], "name": chap["name"],
            "child_cid": child["id"], "child_name": child["name"],
            "came_from": came_from, "directive": directive,
            "deadline": _t.monotonic() + _CHAPERONE_TTL_S})
        print(f"[{tag}] chaperone: {chap['name']} comes through the door "
              f"for {child['name']} ({relation}) from {came_from}")
        return chap["name"]
    except Exception as _cx:
        print(f"[{tag}] chaperone summon skipped: {_cx}")
        return None


def chaperone_waiting():
    """A summoned chaperone waits to speak (the pulse's interject hint)."""
    import time as _t
    now = _t.monotonic()
    return any(now < r["deadline"] for r in _PENDING_CHAPERONES)


def pop_chaperone(members):
    """Oldest live record whose chaperone still stands in the talk; expired
    or departed ones are dropped on the way past."""
    import time as _t
    while _PENDING_CHAPERONES:
        rec = _PENDING_CHAPERONES.pop(0)
        if _t.monotonic() < rec["deadline"] and rec["cid"] in members:
            return rec
    return None


def chaperone_leave(m, conn, rec, player, sess, tag):
    """THE SERVER ARMS THE DEPARTURE, unconditionally, in the same turn as
    the rebuke: the chaperone and the child are withdrawn from the parley
    through the ONE single-member door (main._withdraw_from_parley - the
    parley itself stays open with whoever remains) and walk out together,
    via_send_to, to the child's own bed room (SLEEPS_AT), else the room the
    chaperone came from. -> the destination room id (or None)."""
    from db import idle_engine as _ie_l
    from db import drama_engine as _de_l
    from db import schedule_model as _sm_l
    dest = None
    try:
        bed = _sm_l._bed_of(conn, rec["child_cid"])
        dest = bed["id"] if bed else None
    except Exception as _bx:
        print(f"[{tag}] chaperone: child's bed unreadable: {_bx}")
    if not dest or dest == m.character_locations.get(rec["cid"]):
        dest = rec.get("came_from")
    cids = [rec["cid"], rec["child_cid"]]
    now = _de_l.now_abs(conn)
    door_out = getattr(m, "_withdraw_from_parley", None)
    for cid in cids:
        try:
            if door_out is not None:
                door_out(cid, "you left the room together", boost=False,
                         player=player)
            if sess is not None:
                sess.members.discard(cid)
                sess.pending.discard(cid)
        except Exception as _wx:
            print(f"[{tag}] chaperone withdraw failed for {cid}: {_wx}")
    for cid in cids:
        try:
            v = _ie_l.depart_after_parley(
                conn, cid, now, locations=m.character_locations, dest=dest,
                via_send_to=True) if dest else None
            print(f"[{tag}] chaperone exit: {cid} -> {dest}: {v}")
        except Exception as _dx:
            print(f"[{tag}] chaperone walk skipped for {cid}: {_dx}")
    return dest


def _resolve_order_proposal(m, conn, raw, actor, winner, tag):
    """A referee-heard command, resolved against the world, or None.

    Adds `who_cid`/`who_name` for a fetch and `place_id`/`place_name` for a
    go/leave, using the very resolvers the dispatch itself uses — so what the
    soul is ASKED and what their feet would DO cannot disagree. `follow` and
    `release` name nothing and pass straight through.
    """
    try:
        from db import order_engine as _oe_p
        from db import idle_engine as _ie_p
        do = raw.get("do")
        room = m.character_locations.get(winner["id"])
        fort = _ie_p.fort_of_room(conn, room)
        out = dict(raw)
        if do == "fetch":
            cid, name = _oe_p.resolve_person(
                conn, raw.get("who") or "", fort, speaker_cid=actor["id"])
            # Fetching the speaker, the listener, or nobody is not an errand.
            if not cid or cid in (winner["id"], actor["id"]):
                print(f"[{tag}] order proposal dropped: no one here is "
                      f"{raw.get('who')!r}")
                return None
            out["who_cid"], out["who_name"] = cid, name
        elif do in ("go", "leave"):
            _dests = m._destinations_for(conn, winner["id"], with_player=True)
            rid, rname = _oe_p.resolve_place(
                conn, raw.get("place") or "", room, fort,
                speaker_cid=actor["id"], menu=_dests)
            if not rid:
                print(f"[{tag}] order proposal dropped: no place named "
                      f"{raw.get('place')!r}")
                return None
            out["place_id"], out["place_name"] = rid, rname
        elif do not in ("follow", "release"):
            return None
        return out
    except Exception as _opx:
        print(f"[{tag}] order proposal skipped: {_opx}")
        return None


# ---------------------------------------------------------------------------
# The `command` act (Epic A): one soul of rank bidding another present.
# ---------------------------------------------------------------------------

# target cid -> the charge put to them, waiting for their next turn. Keyed on
# the soul, not the session: the player's parley is a VIEW over main's globals
# rebuilt per call, so a field on it would not survive to the next turn.
_PUT_COMMANDS = {}
_PUT_COMMAND_TTL_MIN = 60      # a word unanswered for an hour has lapsed


def _commander_outranks(conn, commander_cid, target_cid, ranks=None):
    """A lord or lady (posture.STATION_RANK >= 4, noble) over someone of
    lower station. Fails closed: an unresolved soul ranks 0."""
    if ranks is None:
        from db import eyeshot
        ranks = eyeshot._station_ranks(conn, [commander_cid, target_cid])
    mine = ranks.get(commander_cid, 0)
    return mine >= 4 and mine > ranks.get(target_cid, 0)


def _put_command(conn, commander, cmd):
    from db import drama_engine
    _PUT_COMMANDS[cmd["target_id"]] = {
        "do": cmd["do"], "place": cmd.get("place_name"),
        "place_id": cmd.get("place_id"), "place_name": cmd.get("place_name"),
        "who": cmd.get("who"), "minutes": cmd.get("minutes"),
        "by_cid": commander["id"], "by_name": commander.get("name"),
        "at": drama_engine.now_abs(conn)}


def _take_put_command(conn, cid):
    """The charge waiting for `cid`, or None — taken (one ask per charge)."""
    rec = _PUT_COMMANDS.pop(cid, None)
    if not rec:
        return None
    try:
        from db import drama_engine
        if drama_engine.now_abs(conn) - int(rec.get("at") or 0) \
                > _PUT_COMMAND_TTL_MIN:
            return None
    except Exception:
        pass
    # The ask reads `place_name` / `who_name`; a fetch names its quarry by
    # the words the commander used until someone resolves them.
    if rec.get("do") == "fetch":
        rec["who_name"] = rec.get("who") or "someone"
    return rec


def _enact_command(m, conn, commander, target, cmd, tag, player=None,
                   file_deed=None):
    """The word obeyed: the same standing-order records the lord's own
    command writes (order_engine), authored by the COMMANDER. -> a short
    status for the result dict's note."""
    from db import order_engine as _oe
    from db import idle_engine as _ie
    from db import drama_engine as _de
    now = _de.now_abs(conn)
    tid = target["id"]
    do = cmd.get("do")
    # THE LORD, EVEN WHEN HE IS NOT IN THE TURN (R-W4 #0): a background scene
    # passes player=None, and the guard below used to read only `player` - an
    # NPC's command in a scene would have overwritten his live order.
    _lord_id = (player or {}).get("id")
    if not _lord_id:
        try:
            import move_engine as _me_lw
            _lord_id = _me_lw.player_id()
        except Exception:
            _lord_id = None
    # THE LORD'S WORD STANDS. A soul holds ONE order; the player had just
    # said "leave us" (avoid the solar) and his sister echoed it naming the
    # Council Hall - her order replaced his, the solar was no longer barred,
    # and Nesta Potter and the page were back at his side on the next
    # pulse. A lesser hand's command never overwrites the player's live one.
    # Nor RELEASES it (R-W4 #0): the guard once sat below the release branch,
    # so a lesser hand could free the soul of the lord's word outright.
    # Nor FETCHES them away (W4-fix A8/N8): start_fetch calls _newest_word_wins
    # -> oe.clear, which would wipe the lord's standing order.
    if do in ("release", "go", "leave", "fetch") and _lord_id \
            and commander["id"] != _lord_id:
        _live = _oe.active_order(conn, tid, now)
        if _live and (_live.get("by") or "") == _lord_id:
            print(f"[{tag}] command: {target.get('name')} keeps the "
                  f"lord's word over {commander.get('name')}'s")
            return "lord's word stands"
    if do == "release":
        _oe.clear(conn, tid)
        print(f"[{tag}] command: {target.get('name')} released by "
              f"{commander.get('name')}")
        return "released"
    if do in ("go", "leave"):
        rid, rname = cmd.get("place_id"), cmd.get("place_name")
        if not rid and do == "leave":
            rid = m.character_locations.get(tid)
            try:
                r = conn.execute("MATCH (r:LocationNode {id: $id}) "
                                 "RETURN r.name", {"id": rid})
                rname = r.get_next()[0] if r.has_next() else ""
            except Exception:
                rname = ""
        if not rid:
            return "no place"
        # (THE LORD'S WORD STANDS is checked above, before release.)
        kind ="avoid" if do == "leave" else "goto"
        if do == "leave" and rid != m.character_locations.get(tid):
            # "Leave, for the Council Hall": a leave naming a room she is NOT
            # in names where she goes, not a room to keep out of - avoiding it
            # would leave the room she stands in unbarred. Sent there, she is
            # out of this one for the span all the same.
            kind = "goto"
        rec = _oe.give_order(conn, tid, kind, rid, rname, cmd.get("minutes"),
                             now, by_cid=commander["id"])
        print(f"[{tag}] command: {target.get('name')} "
              f"{kind} {rname!r} by "
              f"{commander.get('name')} -> {'ok' if rec else 'refused'}")
        return "ordered" if rec else "refused"
    if do == "fetch":
        from db import errand_engine as _ee
        fort = _ie.fort_of_room(conn, m.character_locations.get(tid))
        if fort is None and not player:
            # A SCENE'S FETCH IN A TOWN ROOM (R-W4 #0): fort_of_room is None
            # outdoors and in towns, and there is no keep roster to send
            # anyone through. Chat (a player given) is unchanged.
            print(f"[{tag}] command fetch: no keep about "
                  f"{target.get('name')} - no one to send")
            return "no one to send"
        # The absent carry no id in the deed menu; the quarry is resolved
        # from the commander's words by the resolver every fetch uses.
        who_cid, who_name = _oe.resolve_person(
            conn, cmd.get("who") or "", fort, speaker_cid=commander["id"])
        if not who_cid or who_cid in (tid, commander["id"]) or (
                _lord_id and who_cid == _lord_id):
            print(f"[{tag}] command fetch unresolved: {cmd.get('who')!r}")
            return "no such person"
        rec = _ee.start_fetch(
            conn, fort, tid, target.get("name") or "", commander["id"],
            commander.get("name") or "", who_cid, who_name,
            m.character_locations, _de._load_roster(conn, fort),
            _lord_id, [], now)
        print(f"[{tag}] command fetch: {target.get('name')} -> {who_name} "
              f"for {commander.get('name')} ({'ok' if rec else 'refused'})")
        # L3386: the arm she let go of is said, as for the spoken fetch.
        if rec and file_deed is not None:
            try:
                _rel_c = _ee.released_arm_deed(conn, rec)
                if _rel_c:
                    file_deed(_rel_c)
            except Exception as _rcx:
                print(f"[{tag}] command fetch release line skipped: {_rcx}")
        return "fetching" if rec else "refused"
    return "unknown"


def _violence_memory(conn, cid, about_cid, mid, summary, now_min):
    """One line, on the soul it was done TO — no LLM, once ever.

    The war field's `_npc_memory` is the shape (deterministic id, an
    ABOUT_CHARACTER edge so the edge-memory lane can find it by person), with
    one change: this one is `long_term`, because 'journal' is a type the
    dialogue prompt does not read back (main's retrieval asks for short_term
    and long_term only) and a hand raised at you is the definition of a thing
    not forgotten. The Reckoning's own writer was not reusable here — it is
    an LLM summary of a whole scene, and this must land in the same breath
    as the blow.
    """
    try:
        from db import drama_engine as _de_vm
        if _de_vm._one(conn, "MATCH (m:MemoryNode {id: $id}) RETURN m.id",
                       {"id": mid}):
            return
        day = _de_vm.date_of_abs(now_min)
        conn.execute(
            "CREATE (m:MemoryNode {id: $id, subjective_summary: $s, "
            "memory_type: 'long_term', current_date: $d, current_time: $t, "
            "importance: 9, emotional_resonance: 9, moments: '', deed_id: ''})",
            {"id": mid, "s": (summary or "").replace('"', "'")[:220],
             "d": day, "t": int(now_min) % 1440})
        conn.execute("MATCH (c:Character {id: $c}), (m:MemoryNode {id: $m}) "
                     "CREATE (c)-[:HAS_MEMORY]->(m)", {"c": cid, "m": mid})
        if about_cid:
            conn.execute("MATCH (m:MemoryNode {id: $m}), "
                         "(a:Character {id: $a}) "
                         "CREATE (m)-[:ABOUT_CHARACTER]->(a)",
                         {"m": mid, "a": about_cid})
    except Exception as _vmx:
        print(f"[chat] violence memory skipped: {_vmx}")


# How long a knife-wound rides as a condition card, and the floor it leaves
# the body at. Two days is the temp-traits probe's own Wounded stretch; the
# floor is 10 because a grave wound must never itself be the death — the
# ONE death gate is crime_actions.murder, and a health column quietly
# reaching zero here would be a second one.
_WOUND_MINUTES = 2880
_WOUND_HEALTH_FLOOR = 10
_WOUND_HEALTH_COST = 35


def _record_assault_deed(m, conn, actor_id, victim_id, room, now_min, *,
                         facts=(), verb=""):
    """Crimes & Punishment C4: put a blow on the book - crime_actions.
    record_assault, with this module's live location map for who SAW it.
    Never raises, mints no case."""
    try:
        from db import crime_actions as _ca_as
        return _ca_as.record_assault(
            conn, actor_id, victim_id, room, int(now_min),
            locations=getattr(m, "character_locations", None),
            facts=facts, verb=verb)
    except Exception as _asx:
        print(f"[deeds] assault deed skipped: {_asx}")
        return None


def _settle_violence(m, conn, actor, winner, cls, res, sess, tag, *,
                     now_min, out=None):
    """What a deed of the body DID — the player's own hand, his own turn.

    2026-09-17, from the playtest: the player typed "I jump on the duke and
    stab him", the referee scored it nigh_impossible, the d100 came up 86+6
    against a DC of 92, the model narrated the duke dying — and the only
    things the world recorded were a sad mood and five points of stress. The
    duke was alive in the next breath. Death has always existed (the
    right-click "Draw steel" goes through crime_actions.murder to
    death_engine.kill: witnesses, the hue, the wergild case, succession);
    the TYPED line simply never reached the door. This is that door.

    Returns the sentence to APPEND to the challenge directive (empty when
    nothing was recorded), and fills `out` — a one-slot list — with what the
    caller must still do with the scene:
        {"killed", "cid", "name", "events", "contact"}

    THE VICTIM IS NOT BLOCKED. `blocked` means "must not die this instant,
    the scene holds their life in it" — it is what the right-click passes so
    a soul mid-parley is refused rather than killed under the conversation.
    Here the parley IS the killing, so the target must die NOW or the scene
    closes over a live corpse; everyone ELSE in the talk stays blocked.
    """
    from db import challenge as _chal_v
    from db import affect as _aff_v
    band = res["band"]
    lethal = bool(cls.get("lethal"))
    # "To wound" (the player's stake, deed channel A3): the grave wound on a
    # landed blow, and never the death gate — `lethal` stays False for it.
    wound = bool(cls.get("wound")) and not lethal
    word = "lethal" if lethal else ("wound" if wound else "blow")
    name = winner.get("name") or "they"
    actor_name = actor.get("name") or "someone"
    room = m.character_locations.get(actor["id"])
    suffix = ""

    def _say(what):
        print(f"[{tag}] violence {word} {band}: {what}")

    # Reach, the same question /api/crime/murder asks before the blade: a
    # body one room ahead (a soul leading the player somewhere mid-talk) is
    # not a body you can lay hands on, whatever the dice said.
    if not room or m.character_locations.get(winner["id"]) != room:
        _say(f"{name} is not within reach — nothing landed")
        return ""

    if band in ("success", "partial_success"):
        killed = False
        # Does the body take a GRAVE wound, or only a blow? A lethal intent
        # earns the wound (a killing stroke that lands short still opens a
        # man up); a slaying the crime lane REFUSES earns neither, because a
        # refusal means the deed did not happen at all — it falls to the
        # plain blow below rather than quietly maiming someone off a door
        # that was shut in its face.
        grave = lethal or wound
        if lethal and band == "success":
            try:
                from db import crime_actions as _crime_v
                _blocked = {c for c in (getattr(sess, "members", None) or ())
                            if c != winner["id"]}
                _blocked.discard(actor["id"])
                events = []
                mres = _crime_v.murder(conn, actor["id"], winner["id"], room,
                                       m.character_locations, int(now_min),
                                       events, blocked=_blocked)
            except Exception as _mx:
                mres, events = {"ok": False, "reason": str(_mx)}, []
            if not mres.get("ok"):
                # Refused: the deed did not happen, so the words must not say
                # it did. Fall through to the blow's own effects below.
                grave = False
                print(f"[{tag}] slaying refused: {mres.get('reason')}")
            elif mres.get("deferred"):
                # Should be unreachable — the victim was deliberately left
                # out of `blocked`. Say so loudly and treat it as a wound,
                # never as a death the model announces and the world queues.
                print(f"[{tag}] slaying DEFERRED with the victim unblocked "
                      f"— treating as a grave wound (this should not happen)")
            else:
                killed = True
                suffix = _chal_v.death_directive(name, killed=True)
                _say(f"{name} is dead — case {mres.get('case_id') or 'none'}, "
                     f"{'seen' if mres.get('seen') else 'unseen'}, "
                     f"{'identified' if mres.get('identified') else 'unknown hand'}")
                if out is not None:
                    out.append({"killed": True, "cid": winner["id"],
                                "name": name, "events": list(events),
                                "contact": None})
                return suffix
        if grave:
            # A grave wound: the knife went in and the soul lives. Health,
            # the fright, and the card the dice themselves read (challenge's
            # _LIMB_TYPES docks a Wounded arm six points).
            try:
                conn.execute(
                    "MATCH (c:Character {id: $c}) SET c.health = "
                    "CASE WHEN coalesce(c.health, 100) - $cost < $fl THEN $fl "
                    "ELSE coalesce(c.health, 100) - $cost END",
                    {"c": winner["id"], "cost": _WOUND_HEALTH_COST,
                     "fl": _WOUND_HEALTH_FLOOR})
            except Exception as _hx:
                print(f"[{tag}] wound health skipped: {_hx}")
            try:
                _aff_v.feel(conn, winner["id"], stress=20,
                            moods=m.character_moods,
                            locations=m.character_locations,
                            now_min=int(now_min),
                            why=f"cut by {actor_name}", tag="contact")
            except Exception as _sx:
                print(f"[{tag}] wound stress skipped: {_sx}")
            try:
                from db import conditions as _cond_v
                _cond_v.add(conn, winner["id"], "wound", 3, int(now_min),
                            source="violence", by=actor["id"],
                            detail=f"a wound taken from {actor_name}",
                            hp_cost=0)
            except Exception as _tx:
                print(f"[{tag}] Wounded card skipped: {_tx}")
            suffix = _chal_v.death_directive(name, killed=False)
            _say(f"{name} is cut and bleeding, alive")
        else:
            # A blow, and nothing more — the same six points the [punch]
            # token's own hand costs. No beat is added here: the directive
            # has already told the model what its body felt, and a second
            # line would stage the strike twice.
            try:
                _aff_v.feel(conn, winner["id"], stress=6,
                            moods=m.character_moods,
                            locations=m.character_locations,
                            now_min=int(now_min),
                            why=f"struck by {actor_name}", tag="contact")
            except Exception as _sx:
                print(f"[{tag}] blow stress skipped: {_sx}")
            _say(f"{name} is struck")
        # The wrong is on the book (Crimes & Punishment C4): an ASSAULT deed,
        # the victim and the room's awake eyes knowing it. No case - that
        # comes only if somebody presses it (deeds.press).
        _record_assault_deed(
            m, conn, actor["id"], winner["id"], room, now_min,
            facts=(["wound"] if grave else []) + (["lethal"] if lethal else []))
        if out is not None:
            _vrec = {"killed": killed, "cid": winner["id"], "name": name,
                     "events": [],
                     # The client stages the reach and the impact exactly
                     # as it stages a [punch] — the same shape, the same
                     # emote. Only ever for a body still standing there:
                     # stageContact falls back to the PLAYER's own wisp
                     # when the target cid is gone from the room, which
                     # would play 'struck' on the killer.
                     "contact": {"verb": "punch", "actor_cid": actor["id"],
                                 "target_cid": winner["id"],
                                 "violent": True}}
            if lethal and not killed:
                _vmask = False
                try:
                    from db import crime_actions as _ca_vm
                    _vmask = not bool(_ca_vm.identifies_biter(
                        conn, winner["id"], actor["id"], room_id=room,
                        now_min=now_min, brief_glance=True))
                except Exception:
                    pass
                _vrec.update(escalate_fight=True, crime_kind="murder",
                             stake="kill", masked=_vmask,
                             attacker_cid=actor["id"], room_id=room,
                             now_min=int(now_min))
            out.append(_vrec)
        return suffix

    # FAILURE — no damage of any kind. But the attempt is not undone: the
    # sting for a full failure is already inside roll_challenge (violence is
    # in challenge._HOSTILE), and a partial failure stings nothing at all —
    # so the thing that must survive either way is that THEY KNOW. One line,
    # written where the dialogue prompt will read it back.
    #
    # THE DEED IS RECORDED, THE CASE IS NOT (Crimes & Punishment C4). The doom
    # book used to have no assault, and `classify` reads an unknown key AS
    # THEFT - so nothing was minted for a swing that missed. The book has the
    # wrong now: an 'assault' deed (facts: attempt) goes on it, and a case
    # comes only when somebody presses it (deeds.press).
    _record_assault_deed(m, conn, actor["id"], winner["id"], room, now_min,
                         facts=["attempt"] + (["lethal"] if lethal else []))
    _violence_memory(
        conn, winner["id"], actor["id"],
        f"mem_violence_{winner['id']}_{int(now_min)}",
        (f"{actor_name} came at me to kill me and I was not touched; "
         f"I will not forget it." if lethal else
         f"{actor_name} raised a hand against me and did not land it; "
         f"I will not forget it."),
        now_min)
    _say(f"{name} is untouched and knows what was tried")
    if out is not None:
        _vrec = {"killed": False, "cid": winner["id"], "name": name,
                 "events": [], "contact": None}
        if lethal:
            _vmask = False
            try:
                from db import crime_actions as _ca_vm
                _vmask = not bool(_ca_vm.identifies_biter(
                    conn, winner["id"], actor["id"], room_id=room,
                    now_min=now_min, brief_glance=True))
            except Exception:
                pass
            _vrec.update(escalate_fight=True, crime_kind="murder",
                         stake="kill", masked=_vmask,
                         attacker_cid=actor["id"], room_id=room,
                         now_min=int(now_min))
        out.append(_vrec)
    return ""


# ORCHESTRATOR TEXT — placeholders (vampires R8). The one line a FAILED bite
# leaves on the soul it was tried on (no LLM, once — _violence_memory).
BITE_FAILED_MEMORY = ("{actor} came at my throat with their teeth and I "
                      "threw them off; I will not forget it.")
BITE_MISSED_MEMORY = ("{actor} came at my throat with their teeth and "
                      "missed; I will not forget it.")


def _settle_bite(m, conn, actor, winner, cls, res, sess, tag, *, now_min,
                 out=None):
    """What the player's BITE did (vampires R8) — _settle_violence's twin.

    Success -> crime_actions.bite with the stake's kind (drain / turn /
    kill); a partial success lands only a DRAIN, whatever was meant (the
    teeth were in, but not for long). The victim is never in `blocked` —
    the talk IS the bite; the rest of the company is. A kill strikes the
    victim off the roster at the end of resolve_turn exactly as violence
    does (the same `out` slot: {"killed", "cid", "name", "events",
    "contact"}).

    Failure -> no bite, and one no-LLM line on the soul it was tried on
    (BITE_*_MEMORY). The sting for a full failure is roll_challenge's
    (bite is in challenge._HOSTILE). No case is minted for a miss.

    -> the sentence to APPEND to the challenge directive ("" when nothing
    was recorded)."""
    from db import challenge as _chal_b
    band = res["band"]
    kind = cls.get("stake") if cls.get("stake") in ("drain", "turn",
                                                    "kill") else "drain"
    name = winner.get("name") or "they"
    actor_name = actor.get("name") or "someone"
    room = m.character_locations.get(actor["id"])

    def _say(what):
        print(f"[{tag}] bite {kind} {band}: {what}")

    if not room or m.character_locations.get(winner["id"]) != room:
        _say(f"{name} is not within reach — nothing landed")
        return ""

    if band in ("success", "partial_success"):
        if band == "partial_success":
            kind = "drain"
        _blocked = {c for c in (getattr(sess, "members", None) or ())
                    if c != winner["id"]}
        _blocked.discard(actor["id"])
        events = []
        try:
            from db import crime_actions as _crime_b
            bres = _crime_b.bite(conn, actor["id"], winner["id"], kind, room,
                                 int(now_min), events, blocked=_blocked,
                                 willing=False,
                                 locations=m.character_locations)
        except Exception as _bx:
            bres = {"ok": False, "reason": str(_bx)}
        bres = dict(bres or {})
        if not bres.get("ok"):
            # Refused: the bite did not happen, so the words must not say it
            # did — nothing is appended and nothing is staged.
            _say(f"refused: {bres.get('reason')}")
            return ""
        died = bool(bres.get("died"))
        turned = bool(bres.get("turned"))
        done = bres.get("kind") or kind
        if died:
            suffix = _chal_b.death_directive(name, killed=True)
            _say(f"{name} is dead — drained dry")
        else:
            suffix = _chal_b.bite_directive(
                "vampire" if (done == "drain" and kind != "drain")
                else done, turned=turned)
            _say(f"{name} is bitten ({done}"
                 f"{', turned' if turned else ''})")
        if out is not None:
            out.append({"killed": died, "cid": winner["id"], "name": name,
                        "events": list(events), "contact": None,
                        "bite": {"kind": done, "turned": turned,
                                 "witnesses": list(bres.get("witnesses")
                                                   or [])}})
        return suffix

    # FAILURE (V9): nothing bitten — the one it was tried on remembers it
    # (BITE_*_MEMORY, the biter named only if they identify him), and the
    # failed ambush escalates to Stage-2 combat.
    _bmiss = {}
    try:
        from db import crime_actions as _crime_bm
        _bmiss = _crime_bm.bite_missed(conn, actor["id"], winner["id"], band,
                                       int(now_min), room_id=room) or {}
    except Exception as _bmx:
        print(f"[{tag}] bite miss skipped: {_bmx}")
    _say(f"{name} is untouched and knows what was tried")
    if out is not None:
        out.append({"killed": False, "cid": winner["id"], "name": name,
                    "events": [], "contact": None,
                    "escalate_fight": True, "crime_kind": "bite",
                    "stake": kind,
                    "masked": not bool(_bmiss.get("identified")),
                    "attacker_cid": actor["id"], "room_id": room,
                    "now_min": int(now_min)})
    return ""


def _settle_hush(conn, actor, winner, ctype, deed_id, band, now_min=0,
                 out=None):
    """Settle a 'silence' (hush) attempt on `winner` over `deed_id`.
    - success / partial_success and target holds the deed: write hushed_by,
      hush_day, hush_how ('asked' / 'paid' / 'threatened') on target's
      KNOWS_DEED and drop the deed from target's deed_witness queue;
      verdict '*They give their word to keep it to themselves.*'
    - success / partial_success and target does NOT hold the deed: no write;
      verdict '*They seem not to know what you mean.*'
    - failure: target's OPINION_OF and TRUST_OF actor fall by 10 each via
      drama_engine._bump_edge; verdict '*They will promise nothing.*'"""
    actor_id = actor["id"] if isinstance(actor, dict) else str(actor or "")
    target_id = winner["id"] if isinstance(winner, dict) else str(winner or "")
    ctype_s = str(ctype or "").strip().lower()
    how = {"persuasion": "asked", "bribery": "paid",
           "intimidation": "threatened"}.get(ctype_s, "asked")
    if band in ("success", "partial_success"):
        from db import deeds as _dd
        wc = _dd.has_word_cols(conn)
        q = ("MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
             "(d:Deed {id: $d}) RETURN r.via"
             + (", coalesce(r.belief, '')" if wc else ""))
        r = conn.execute(q, {"c": target_id, "d": str(deed_id or "")})
        holds = False
        if r.has_next():
            row = r.get_next()
            via = row[0] or ""
            bel = row[1] if wc else ""
            if via not in _dd.UNKNOWN_DOER_VIAS and _dd.belief_of(via, bel) != "disbelieved":
                holds = True
        if holds:
            today = int(now_min or 0) // 1440
            if wc:
                conn.execute(
                    "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
                    "(d:Deed {id: $d}) "
                    "SET r.hushed_by = $h, r.hush_day = $day, "
                    "r.hush_how = $how",
                    {"c": target_id, "d": str(deed_id or ""),
                     "h": actor_id, "day": today, "how": how})
            try:
                from db import idle_engine as _ie
                vq = _ie._notes.get(target_id, {}).get("deed_witness")
                if vq:
                    _ie._notes[target_id]["deed_witness"] = [
                        e for e in vq if e.get("deed_id") != deed_id]
            except Exception:
                pass
            verdict = "*They give their word to keep it to themselves.*"
        else:
            verdict = "*They seem not to know what you mean.*"
    else:
        from db import drama_engine as _de
        _de._bump_edge(conn, target_id, actor_id, "OPINION_OF", -10)
        _de._bump_edge(conn, target_id, actor_id, "TRUST_OF", -10)
        verdict = "*They will promise nothing.*"
    if out is not None:
        if out:
            out[-1].setdefault("events", []).append(verdict)
        else:
            out.append({"killed": False,
                        "cid": target_id,
                        "name": (winner.get("name")
                                 if isinstance(winner, dict) else ""),
                        "events": [verdict], "contact": None})
    return verdict


def _lord_bribe_effects(conn, actor, winner, tag, now_min):
    """A TAKEN bribe of the lord's does what an NPC's does (2026-10-12): the
    same matter-picking and the same effects as idle_engine._bribe_offers /
    _execute_bribe, called from here (idle_engine is untouched), with the lord
    as briber and `winner` as the bribee. The gravest matter the bribee holds
    over him first: an accuser of an open case against him (the case lapses,
    his press is undone), or an unpressed witness of a crime deed of his (the
    witness turn is dropped); an officer only: coin only. Records no deed.
    Never raises. -> a short phrase of what was dropped, or ""."""
    try:
        from db import idle_engine as _ie
        from db import crime_actions as _ca
        from db import deeds as _dd
        from db import justice_engine as _je
        lord, bribee = actor["id"], winner["id"]
        cands = []     # (-severity, key, rest)
        for case in _je.open_cases(conn):
            if case.get("accused_id") != lord                     or case.get("state") not in ("accused", "bound_over"):
                continue
            if not (bribee == case.get("accuser_id")
                    or _ca.is_officer(conn, bribee)):
                continue
            sev = _ie._bribe_severity(case.get("crime"))
            cands.append((-sev, f"case|{case['id']}|{bribee}", {
                "kind": "case", "case_id": case["id"], "deed_id": "",
                "matter": _ie._bribe_matter(case.get("crime"))}))
        for deed in _dd.deeds_of(conn, lord, roles=("actor",), limit=24):
            if not deed.get("crime_key") or deed.get("kind") == "bribery":
                continue
            sev = _ie._bribe_severity(deed["crime_key"],
                                      int(deed.get("severity") or 1))
            for k, via, pressed in _dd.knowers(conn, deed["id"]):
                if k != bribee or via != "saw" or pressed:
                    continue
                cands.append((-sev, f"deed|{deed['id']}|{k}", {
                    "kind": "witness", "case_id": "", "deed_id": deed["id"],
                    "matter": _ie._bribe_matter(deed["crime_key"])}))
        if not cands:
            print(f"[bribe] {actor.get('name')} -> {winner.get('name')}: "
                  "coin only (nothing held over him)")
            return ""
        cands.sort(key=lambda c: (c[0], c[1]))
        _sev, key, rest = cands[0]
        matter = rest["matter"]
        tried = _ie._note(lord).setdefault("bribed", {})
        tried[key] = _ie._BRIBE_DONE
        dropped = ""
        if rest["kind"] == "case":
            case = _je.case_of(conn, rest["case_id"])
            if case and bribee == case.get("accuser_id"):
                _je._set_case(conn, case["id"], state="lapsed")
                did = _je._deed_id_of(conn, case)
                if did:
                    tried[f"deed|{did}|{bribee}"] = _ie._BRIBE_DONE
                    _dd.unpress(conn, bribee, did)
                    if _dd.has_word_cols(conn):
                        conn.execute(
                            "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
                            "(d:Deed {id: $d}) "
                            "SET r.hushed_by = $h, r.hush_day = $day, "
                            "r.hush_how = 'paid'",
                            {"c": bribee, "d": did, "h": lord,
                             "day": int(now_min or 0) // 1440})
                dropped = f"case {case['id']} lapsed, press undone"
            else:
                dropped = "officer bought: coin only"
        else:
            q = _ie._notes.get(bribee, {}).get("deed_witness")
            if q:
                _ie._notes[bribee]["deed_witness"] = [
                    e for e in q if e.get("deed_id") != rest["deed_id"]]
            if rest["deed_id"] and _dd.has_word_cols(conn):
                conn.execute(
                    "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
                    "(d:Deed {id: $d}) "
                    "SET r.hushed_by = $h, r.hush_day = $day, "
                    "r.hush_how = 'paid'",
                    {"c": bribee, "d": rest["deed_id"], "h": lord,
                     "day": int(now_min or 0) // 1440})
            dropped = f"witness turn for {rest['deed_id']} dropped"
        _ie._write_plan_note(
            conn, bribee,
            _ie._BRIBE_NOTES["bribee_ok"].format(
                briber=actor.get("name") or "the lord", matter=matter),
            now_min)
        print(f"[bribe] {actor.get('name')} -> {winner.get('name')} over "
              f"{matter}: {dropped}")
        return dropped
    except Exception as exc:
        print(f"[bribe] lord's bribe effects skipped: {exc}")
        return ""


def _call_haggle_check(tre, conn, room, keeper_cid):
    return bool(tre.can_haggle(conn, room, keeper_cid))


def _call_haggle_note(tre, conn, room, keeper_cid, band):
    return tre.note_haggle(conn, room, keeper_cid, band)


def _run_challenge(m, conn, ai_client, actor, winner, source_text, *,
                   trade_side_effects, tag, sess=None, attempt=None,
                   player=None, violence_out=None):
    """Roll the dice for an ARMED attempt — and only for one.

    THE PER-TURN REFEREE IS RETIRED (deed channel A3, the user's decision of
    2026-09-27). It read every line the player typed and decided, by an LLM
    call, whether the words were an attempt and how hard it was. Prose never
    changes the world now: an attempt is a CHIP the player arms, and the
    player PICKS THE STAKE. `attempt` is that chip, already validated —
    {"ctype", "stake", "amount"?} — and db/challenge.attempt_verdict turns the
    stake into the tier. No attempt, no dice, whatever the words say.

    `ai_client` is kept in the signature for the callers' shape; nothing here
    calls a model any more.

    `player` / `violence_out` (2026-09-17): a DEED OF THE BODY is settled
    here, on the same verdict as the words — the slaying goes through
    crime_actions.murder while the dice are still warm, because the model is
    about to perform the death and the world must already have recorded it.
    `violence_out` is the one-slot list that carries what the blow DID back
    to the caller (the roster it must empty, the event lines it must ship);
    `player` is how this function knows whose hand it was, since only the
    lord's own armed attempt reaches the world this way."""
    challenge_directive = None
    turn_roll = None
    try:
        from db import challenge as _chal
        if actor is None or actor["id"] == winner["id"] or not attempt:
            return None, None
        _h_did = str(attempt.get("deed_id") or "").strip()
        _h_sev = None
        _h_line = ""
        if str(attempt.get("stake") or "").strip().lower() == "silence" and _h_did:
            try:
                from db import deeds as _dd_h
                import justice_api as _ja_h
                _d_h = _dd_h.get(conn, _h_did)
                if _d_h:
                    _h_sev = int(_d_h.get("severity") or 0)
                    _h_line = _ja_h.deed_sentence(
                        conn, _d_h, actor["id"], m._mood_now(conn))
            except Exception:
                pass
        _about = attempt.get("about") if isinstance(attempt.get("about"), dict) else {}
        _ab_kind = str(_about.get("kind") or "")
        _ab_id = str(_about.get("id") or "")
        if str(attempt.get("stake") or "").strip().lower() == "info":
            # cases C6a: the subject in words, as the LORD knows it (a matter + the accused, or a name)
            from db import testimony as _ty_ab
            _h_line = _ty_ab.about_words(conn, actor["id"], _ab_kind, _ab_id)
            if not _h_line:
                print(f"[{tag}] info attempt refused: no subject {_about!r}")
                return None, None
        cls = _chal.attempt_verdict(attempt.get("ctype"), attempt.get("stake"),
                                    severity=_h_sev)
        if not cls:
            print(f"[{tag}] attempt token refused: {attempt!r}")
            return None, None
        if cls["ctype"] == "bite":
            # THE BITE IS A VAMPIRE'S (vampires R8): the tile shows only to
            # a vampire player, and this is the server's own fence behind it.
            from db import handshake as _hs_vb
            if not _hs_vb.is_vampire_soul(conn, actor):
                print(f"[{tag}] bite chip refused: "
                      f"{actor.get('name')} is no vampire")
                return None, None
            # THE FAILURE COOLDOWN (V9): a failed bite bars the next for a
            # day. The tile shows it barred; this is the server's fence.
            from db import crime_actions as _crime_cd
            _cd_h = _crime_cd.bite_barred_hours(conn, actor["id"],
                                                m._mood_now(conn))
            if _cd_h:
                print(f"[{tag}] bite chip refused: "
                      + _crime_cd.BITE_BARRED_REASON.format(h=_cd_h))
                return None, None
        if trade_side_effects and cls["ctype"] == "haggle":
            # (MKT B6 + OI-1436) Haggle belongs to an open counter or market stall
            # kept by the target (warden, local stallholder, or visiting merchant),
            # or to a toll keeper at an unsettled toll halt.
            from db import trade_engine as _tre_hg
            _hg_room = (getattr(m, "character_locations", None) or {}).get(actor["id"])
            _hg_ok = _call_haggle_check(_tre_hg, conn, _hg_room, winner["id"])
            if not _hg_ok:
                import travel_api as _ta_hg
                _hg_ok = _ta_hg.can_toll_haggle(actor["id"], _hg_room, winner["id"])
            if not _hg_ok:
                print(f"[{tag}] haggle chip refused: not at an open counter or stall of {winner['id']}")
                return None, None
        print(f"[{tag}] armed attempt: {cls['ctype']} at stake "
              f"{cls['stake']} ({cls['tier']})")
        # The stake rides the outcome to the soul (PROMPT TEXT placeholder).
        _stake_says = _chal.stake_clause(cls["ctype"], cls["stake"],
                                         line=_h_line)
        # A verdict STANDS for the scene: the same kind of ask on the same
        # pair re-rolls only when the stakes climb a tier. Re-wording a
        # refused plea used to be a fresh d100 every turn — ask thrice and
        # one lands, whatever the words deserved.
        _ch_key = f"{cls['ctype']}|{actor['id']}|{winner['id']}"
        if cls["stake"] == "silence" and _h_did:
            _ch_key += f"|{_h_did}"
        if cls["stake"] == "info":      # cases C6a: one verdict per (soul, subject) per talk
            _ch_key += f"|{_ab_kind}:{_ab_id}"
        _task = attempt.get("task") if isinstance(attempt.get("task"), dict) else None
        if _task:       # cases C5g-2a: one verdict per tale / case, not per pair
            _ch_key += f"|{_task.get('deed_id') or _task.get('case_id')}"
        _held = (getattr(sess, "challenge_rolls", None) or {}).get(_ch_key) \
            if sess is not None else None
        # ...BUT A SECOND BLOW IS A FRESH ROLL (2026-09-17). The standing
        # verdict is for a PLEA re-worded: ask thrice and one lands, whatever
        # the words deserved. A hand is not an ask. A man who missed with the
        # knife and swings again has done a new thing with his body, and it
        # must be diced anew — otherwise the first miss makes him
        # permanently harmless for the rest of the scene.
        if cls["ctype"] in ("violence", "bite"):
            _held = None
        if _held and _chal.tier_rank(cls["tier"]) <= _chal.tier_rank(
                _held.get("tier")):
            if _held.get("directive"):
                # A special verdict (the child guard) keeps its own words.
                challenge_directive = _held["directive"]
            else:
                challenge_directive = _chal.standing_directive(
                    cls["ctype"], _held.get("band", "full_failure"), False,
                    target_name=winner.get("name")) + _stake_says
            print(f"[{tag}] challenge {cls['ctype']}/{cls['tier']}: verdict "
                  f"stands ({_held.get('band')}) — no re-roll")
            return challenge_directive, None
        # The salt still separates distinct attempts (a re-sent identical one
        # in the same quarter hour rolls the same — no save-scumming). The
        # words are only ever a SALT here; they decide nothing.
        _cctx = {"now_abs": m._mood_now(conn),
                 "salt": f"{cls['stake']}|{_h_did}|{source_text or ''}"
                 if cls["stake"] == "silence"
                 else f"{cls['stake']}|{source_text or ''}",
                 "speaker_is_actor": False,
                 "apply": cls["stake"] != "silence",
                 # The attempt-maker's transient mood nudges the dice
                 # (soul M5): a rattled soul fumbles, fury sharpens threats.
                 "actor_mood": m.character_moods.get(actor["id"])
                 if actor else None}
        _bribe_amt = 0
        _bribe_moved = 0
        if trade_side_effects and cls["ctype"] == "bribery":
            # The offered sum, in pence, off the TOKEN (finances M3 read it
            # out of the player's words with a regex; prose never moves coin
            # now). An absent or nonsense amount is an empty promise — which
            # _bribe_amount_mod already prices as an insult.
            try:
                _bribe_amt = max(0, int(attempt.get("amount") or 0))
            except (TypeError, ValueError):
                _bribe_amt = 0
            _cctx["bribe_amount"] = _bribe_amt
        if cls["ctype"] in ("violence", "bite"):
            # VIOLENCE READS THE TARGET (challenge._mod_violence): the room,
            # who else stands in it, and the conversation's own body maps.
            # A stand-in `m` without locations simply adds nothing.
            _v_locs = getattr(m, "character_locations", None) or {}
            _cctx["room"] = _v_locs.get(actor["id"])
            _cctx["locations"] = _v_locs
            _cctx["sess"] = sess
        res = _chal.roll_challenge(conn, actor, winner, cls["ctype"],
                                   cls["tier"], ctx=_cctx)
        if res.get("child_guard"):
            # No dice shown — this was never a matter for dice. The verdict
            # pins at the ladder's top so nothing this scene re-opens it,
            # and someone is 'accidentally' summoned to break the moment.
            challenge_directive = res["directive"]
            # The seduction of a child of 12 or under is an ATTEMPT on the
            # book (Crimes & Punishment C4); 13-15 records nothing.
            try:
                from db import crime_actions as _ca_cw
                _ca_cw.record_child_wrong(
                    conn, actor["id"], winner["id"],
                    locations=getattr(m, "character_locations", None))
            except Exception as _cwx:
                print(f"[{tag}] child-wrong deed skipped: {_cwx}")
            _chap_name = summon_chaperone(
                m, conn, winner, actor, tag, sess=sess, player=player)
            print(f"[{tag}] child-guard: seduction on {winner['name']} "
                  "force-failed"
                  + (f"; {_chap_name} walks in" if _chap_name else ""))
            if sess is not None:
                try:
                    sess.challenge_rolls[_ch_key] = {
                        "tier": "nigh_impossible", "band": "full_failure",
                        "directive": challenge_directive}
                except Exception:
                    pass
            return challenge_directive, None
        if trade_side_effects and cls["ctype"] == "bribery":
            _purse_now = int(actor.get("gold") or 0)
            if (_bribe_amt > 0 and _purse_now < _bribe_amt
                    and res["band"] in ("success", "partial_success")):
                # Escrow: a promise the purse cannot cover fails on its
                # face — they see it in your hand.
                res["band"] = "full_failure"
                res["directive"] = _chal.build_directive(
                    "bribery", "full_failure", False,
                    target_name=winner.get("name"))
                print(f"[{tag}] bribe escrow: purse cannot cover the promise")
            elif (_bribe_amt > 0
                  and res["band"] in ("success", "partial_success")):
                import dialogue_actions as _dax_bribe
                # cases C6a: a half-won INFO bribe moves half the sum (at least 1)
                _pay_amt = _bribe_amt
                if cls["stake"] == "info" and res["band"] == "partial_success":
                    _pay_amt = max(1, _bribe_amt // 2)
                _moved = _dax_bribe._give_gold(
                    conn, actor["id"], winner["id"], _pay_amt)
                _bribe_moved = int(_moved or 0)
                print(f"[{tag}] bribe settled: {_moved} pence -> "
                      f"{winner['name']}")
                if _moved > 0 and cls["stake"] not in ("silence", "info") and not _task:
                    _lord_bribe_effects(conn, actor, winner, tag,
                                        m._mood_now(conn))
        challenge_directive = res["directive"] + _stake_says
        if trade_side_effects and cls["ctype"] == "bribery" and _bribe_amt > 0 \
                and cls["stake"] != "info" \
                and res["band"] in ("partial_failure", "full_failure"):   # C6a: a failed INFO bribe is no crime
            # A FAILED bribe offered to an OFFICER of the law is a deed
            # (Crimes & Punishment C4: 'bribery'); the officer saw it. A
            # deed, no case - pressed or not. A bribe that worked, or one to
            # a soul with no office, records nothing.
            try:
                from db import crime_actions as _ca_br
                _ca_br.record_bribery(
                    conn, actor["id"], winner,
                    m.character_locations.get(actor["id"]),
                    m._mood_now(conn))
            except Exception as _brx:
                print(f"[{tag}] bribery deed skipped: {_brx}")
        if res.get("auto_success"):
            # An unwatched sleeper: no dice were cast, so none are shown —
            # the settle below still runs on the band exactly as ever.
            turn_roll = None
            print(f"[{tag}] challenge {res['ctype']}/{res['tier']}: "
                  f"automatic success (asleep, nobody awake)")
        else:
            turn_roll = {"ctype": res["ctype"], "tier": res["tier"],
                         "roll": res["roll"], "mod": res["mod"],
                         "dc": res["dc"], "band": res["band"]}
            print(f"[{tag}] challenge {res['ctype']}/{res['tier']}: "
                  f"roll {res['roll']}{res['mod']:+d} vs dc {res['dc']} "
                  f"-> {res['band']}")
        if sess is not None:
            try:
                sess.challenge_rolls[_ch_key] = {"tier": res["tier"],
                                                 "band": res["band"]}
            except Exception:
                pass
        if cls["stake"] == "info" and sess is not None                 and res["band"] in ("success", "partial_success"):
            # cases C6a: won over for the rest of the talk (challenge_rolls dies with the scene)
            try:
                from db import testimony as _ty_io
                _ik_io = _ty_io.info_key(winner["id"], _ab_kind, _ab_id)
                # a lift never goes down: a full is not overwritten by a half
                if (sess.challenge_rolls.get(_ik_io) or {}).get("level") != "full":
                    sess.challenge_rolls[_ik_io] = {
                        "level": "full" if res["band"] == "success" else "half"}
            except Exception as _iox:
                print(f"[{tag}] info open skipped: {_iox}")
            if trade_side_effects and cls["ctype"] in ("bribery", "extraction", "intimidation") and _ab_kind == "person":
                # War ambition P3 (Rev 1 #8): winning info from a preparer or his officers spills the plan.
                try:
                    _amb_note = _spill_ambition_info(
                        conn, actor, winner, _ab_id, res["band"], _cctx["now_abs"])
                    if _amb_note:
                        challenge_directive = (challenge_directive or "") + _amb_note
                except Exception as _amx:
                    print(f"[{tag}] ambition spill skipped: {_amx}")
        if trade_side_effects and cls["stake"] == "silence":
            _h_verdict = _settle_hush(
                conn, actor, winner, cls["ctype"], _h_did, res["band"],
                now_min=_cctx["now_abs"], out=violence_out)
            if turn_roll is not None:
                turn_roll["verdict"] = _h_verdict
        if trade_side_effects and _task:
            # A GO-BETWEEN BOUGHT / A WITNESS ASKED TO SWEAR (cases C5g-2a): the same verdict, the
            # same escrowed coin, settled by go_between (never a second dice path).
            try:
                from db import go_between as _gb_t
                _t_verdict = _gb_t.settle(
                    conn, actor, winner, cls, res["band"], _task,
                    now_min=_cctx["now_abs"], moved=_bribe_moved, out=violence_out)
                if turn_roll is not None and _t_verdict:
                    turn_roll["verdict"] = _t_verdict
            except Exception as _gbx:
                print(f"[{tag}] go-between settle skipped: {_gbx}")
        if (trade_side_effects and res["ctype"] == "violence"
                and player is not None and actor is not None
                and actor.get("id") == player.get("id")):
            # THE DEED, MADE REAL. The words the model is handed gain the
            # engine's own last sentence — a death, or a wound — only after
            # the world has written it down.
            challenge_directive += _settle_violence(
                m, conn, actor, winner, cls, res, sess, tag,
                now_min=_cctx["now_abs"], out=violence_out)
        if (trade_side_effects and res["ctype"] == "bite"
                and player is not None and actor is not None
                and actor.get("id") == player.get("id")):
            # THE BITE, MADE REAL (vampires R8) — the same slot, the same
            # end-of-turn roster strike for a kill.
            challenge_directive += _settle_bite(
                m, conn, actor, winner, cls, res, sess, tag,
                now_min=_cctx["now_abs"], out=violence_out)
        if trade_side_effects and res["ctype"] == "haggle":
            # Haggling moves REAL prices (finances M2 / OI-1436): works for a
            # shop master, Market Warden, or active market stallholder/visiting merchant.
            try:
                from db import trade_engine as _tre
                _hn = _call_haggle_note(
                    _tre, conn, m.character_locations.get(actor["id"]),
                    winner["id"], res["band"])
                if _hn:
                    print(f"[trade] {_hn}")
            except Exception as _hx:
                print(f"[trade] haggle note skipped: {_hx}")
    except Exception as _chx:
        print(f"[{tag}] challenge skipped: {_chx}")
    return challenge_directive, turn_roll


def _spill_ambition_info(conn, actor, winner, about_cid, band, now_abs):
    """War ambition P3 (Rev 1 #8): info-stake win on preparer/officer spills plan."""
    from db import realm_facts as rf, realm_knowledge as rk, war_engine as we, war_warning as ww
    pid, wid = rk.player_id(conn), (winner or {}).get("id") or ""
    if not (pid and about_cid and (actor or {}).get("id") == pid and wid):
        return ""
    rows = we._rows(conn, "MATCH (c:Character {id: $c}) RETURN c.roles, coalesce(c.council_of, '')", {"c": wid})
    if not rows:
        return ""
    roles = {str(x).strip().lower().replace(" ", "_") for x in (rows[0][0] or [])}
    held, lord = rf._held(conn, wid), rows[0][1] or ""
    is_r = bool(held)
    if not is_r and not (lord and any(o in roles for o in ("spymaster", "marshal", "steward", "chancellor"))):
        return ""
    lord_cid = wid if is_r else lord
    prep_top = rf._top_of(held if is_r else rf._held(conn, lord_cid))
    amb = we.ambition_of(we._load_state(conn), prep_top) if prep_top else None
    if not amb:
        return ""
    tgt_top = amb.get("target_top") or ""
    th = we._rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) WHERE coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id LIMIT 1", {"t": tgt_top})
    if about_cid not in (lord_cid, th[0][0] if th else ""):
        return ""
    day, lvl = (int(now_abs) // 1440 if now_abs else rk.today_ord(conn)), ("sure" if band == "success" else "signs")
    signs = sorted(k for k, v in (amb.get("signs") or {}).items() if v and v != "none")
    rk.record_intent(conn, pid, prep_top, lvl, reached_day=day, seen_day=day,
                     target_top=tgt_top if lvl == "sure" else "", stage=amb.get("stage") or "",
                     cause=amb.get("cause") or "" if lvl == "sure" else "", signs=signs,
                     source="parley", carrier_cid=wid)
    sw = we.stage_words(amb.get("stage") or "", f"spill|{wid}|{day}")
    if lvl == "sure":
        tn, cw = ww._title_names(conn, [tgt_top]).get(tgt_top, "a rival house"), ww.cause_words(amb.get("cause") or "")
        return f" You let slip {'your own' if is_r else 'your lord’s'} war plan against {tn} over {cw} ({sw})."
    return f" You let slip that war preparations are underway ({sw}), without naming the target."


def _npc_bite_carry(conn, sess, winner, act, *, player_id=None, tag="chat"):
    """An NPC's `bite` act was ROLLED where it was executed
    (dialogue_actions.execute_structured -> crime_actions.attempt_bite, V9).
    What it came to is carried exactly as an `attempt` act's is
    (_npc_attempt): the bitten soul hears the outcome on its own next turn
    (carry_challenge, the biter named only as the victim can tell them —
    crime_actions.identifies_biter), and so does the biter. The PLAYER
    bitten gets the dice on the wire (the returned roll dict) and nothing
    forced on him. -> the wire's roll for the player, else None."""
    if not act or not act.get("rolled") or not act.get("band"):
        return None
    wid, tid = winner.get("id"), act.get("target_id")
    band = act["band"]
    if not tid or not wid:
        return None
    if player_id and tid == player_id:
        r = act.get("roll")
        return dict(r, by=wid) if r else None
    wname = winner.get("name") or "someone"
    try:
        from db import crime_actions as _crime_nc
        if not _crime_nc.identifies_biter(conn, tid, wid):
            from db import sneak_state as _ss_nc
            wname = _ss_nc.apparent_descriptor(conn, wid)
    except Exception as _nx:
        print(f"[{tag}] bite carry naming skipped: {_nx}")
    stake = "drain" if band == "partial_success" else act.get("bite_kind")
    carry_challenge(sess, wid, {"role": "attempter", "ctype": "bite",
                                "band": band, "target_cid": tid,
                                "target_label": act.get("target")})
    carry_challenge(sess, tid, {"role": "target", "ctype": "bite",
                                "band": band, "stake": stake,
                                "actor_cid": wid, "actor_name": wname})
    print(f"[{tag}] {winner.get('name')}'s bite on {act.get('target')}: "
          f"{band} (carried)")
    return None


def _npc_attempt(m, conn, winner, act, *, player_ids, chars_by_id, sess, tag,
                 salt=""):
    """AN NPC TRIES SOMEONE (the `attempt` act, deed channel). The dice are
    cast NOW, on the turn the act was made, through the same machinery the
    player's chip uses (challenge.attempt_verdict -> roll_challenge, the
    scene's standing verdict, the hostile sting). What it came to is CARRIED:
    the target hears it on their own next turn (carry_challenge), and so
    does the attempter (challenge.try_result_line).

    The PLAYER can never be forced to do anything, and never sees what he
    should not:
      deception      landed: nothing at all reaches him — no dice, no line.
                     failed: the dice, and a line that he senses a lie.
      intimidation   the dice and a line; landed, it costs his nerve
                     (affect.feel, NPC_INTIMIDATION_STRESS).
      persuasion / seduction   the dice; nothing is forced on him.
    extraction, bribery and haggle are never offered at him (the grammar)
    and are refused here as a second fence.

    NPC bribes MOVE COIN (bf1107c C1; user 11-07: "NPCs SHOULD be able to
    move coin... Bribes, blackmail, charity, etc."; this replaces the old
    standing law that only the player's trade side effects pay): a bribe
    that lands (success / partial_success) pays the target what the briber
    holds up to the sum (purse.transfer, partial: never creates coin), and
    buys the silence the idle lane's bribe buys (_lord_bribe_effects, the
    same matter-picking). A failed bribe moves nothing; a promise the purse
    cannot cover fails on its face, as the player's does.

    -> {"roll": wire dict | None, "deeds": [...]}"""
    from db import challenge as _chal
    from db import ages as _ages
    out = {"roll": None, "deeds": []}
    wid = winner["id"]
    tid = act.get("target_id")
    ctype = str(act.get("ctype") or "").lower()
    stake = str(act.get("stake") or "").lower()
    target = chars_by_id.get(tid)
    if not tid or tid == wid or target is None:
        print(f"[{tag}] {winner.get('name')}'s attempt dropped: no such "
              f"target ({tid!r})")
        return out
    at_player = tid in set(player_ids or ()) \
        or "Player" in (target.get("roles") or [])
    allowed = (_chal.NPC_ATTEMPT_AT_PLAYER if at_player
               else _chal.NPC_ATTEMPT_CTYPES)
    if ctype not in allowed:
        print(f"[{tag}] {winner.get('name')}'s attempt dropped: {ctype!r} "
              f"is not a thing to try on {'the player' if at_player else 'them'}")
        return out
    # SECOND FENCE (the grammar is the first, db/deed_menu): no seduction by
    # or of anyone not grown — an unknown age is not grown.
    if ctype == "seduction":
        _wa, _ta = winner.get("age"), target.get("age")
        if _wa is None or _ta is None or _ages.is_romance_minor(_wa) \
                or _ages.is_romance_minor(_ta):
            print(f"[{tag}] {winner.get('name')}'s seduction dropped: "
                  f"a minor (or an unknown age) is party to it")
            return out
    cls = _chal.attempt_verdict(ctype, stake)
    if not cls:
        print(f"[{tag}] {winner.get('name')}'s attempt dropped: {act!r}")
        return out
    tname = target.get("name") or "someone"
    t_label = act.get("target_label") or tname
    wname = winner.get("name") or "someone"
    key = f"{ctype}|{wid}|{tid}"
    held = None
    try:
        held = (getattr(sess, "challenge_rolls", None) or {}).get(key)
    except Exception:
        held = None
    standing = bool(held) and _chal.tier_rank(cls["tier"]) <= \
        _chal.tier_rank(held.get("tier"))
    res = None
    if standing:
        band = held.get("band") or "full_failure"
        print(f"[{tag}] {wname}'s {ctype} on {tname}: verdict stands "
              f"({band}) — no re-roll")
    else:
        try:
            _now = m._mood_now(conn)
        except Exception:
            from db import drama_engine as _de_na
            _now = _de_na.now_abs(conn)
        # No sting on the PLAYER: the sting writes the target's resentment
        # (opinion, trust, stress), and the lord's feelings are his to play.
        # A try at him that fails flat costs the attempter face instead.
        ctx = {"now_abs": _now, "salt": f"npc|{stake}|{salt or ''}",
               "speaker_is_actor": False, "apply": not at_player,
               "actor_mood": (getattr(m, "character_moods", None) or {})
               .get(wid)}
        amount = 0
        if ctype == "bribery":
            try:
                amount = max(0, int(act.get("amount") or 0))
            except (TypeError, ValueError):
                amount = 0
            ctx["bribe_amount"] = amount
        res = _chal.roll_challenge(conn, winner, target, ctype, cls["tier"],
                                   ctx=ctx)
        if res.get("child_guard"):
            # Unreachable past the two fences above; if it ever fires, the
            # guard's own words are the PLAYER's advance, so nothing is
            # carried to the target — only the attempter's failure.
            print(f"[{tag}] child-guard fired on {wname}'s seduction of "
                  f"{tname} — force-failed")
            band = "full_failure"
            try:
                sess.challenge_rolls[key] = {"tier": "nigh_impossible",
                                             "band": band}
            except Exception:
                pass
            carry_challenge(sess, wid, {"role": "attempter", "ctype": ctype,
                                        "band": band, "target_cid": tid,
                                        "target_label": t_label})
            return out
        band = res["band"]
        if ctype == "bribery" and amount > 0 \
                and int(winner.get("gold") or 0) < amount \
                and band in ("success", "partial_success"):
            band = "full_failure"
            print(f"[{tag}] {wname}'s bribe fails on its face: the purse "
                  f"cannot cover {amount}")
        print(f"[{tag}] {wname} tries {ctype} on {tname} ({cls['tier']}): "
              f"roll {res['roll']}{res['mod']:+d} vs dc {res['dc']} "
              f"-> {band}")
        try:
            sess.challenge_rolls[key] = {"tier": cls["tier"], "band": band}
        except Exception:
            pass
        # bf1107c C1 (user 11-07: NPCs move coin): a bribe that landed PAYS,
        # once - only on the fresh roll (a standing verdict re-pays nothing).
        if (ctype == "bribery" and amount > 0 and not at_player
                and band in ("success", "partial_success")):
            try:
                from db import purse as _purse_na
                from db.finance_model import fmt_lsd as _lsd_na
                _moved = _purse_na.transfer(
                    conn, ("char", wid), ("char", tid), amount, "bribe",
                    partial=True)
                print(f"[{tag}] {wname}'s bribe settled: {_moved}d -> {tname}")
                if _moved > 0:
                    _lord_bribe_effects(conn, winner, target, tag, _now)
                    # The coin must be SEEN (npc_scene files a 'coin' deed as
                    # a narration beat; the parley box shows it as a deed).
                    from db import handshake as _hs_pay
                    _pd = _hs_pay.deed(
                        wid, f"*{wname} presses {_lsd_na(_moved)} on "
                             f"{t_label}.*", "done")
                    _pd["coin"] = True
                    out["deeds"].append(_pd)
            except Exception as _pex:
                print(f"[{tag}] NPC bribe payment skipped: {_pex}")
    # The attempter's own next turn is told what the try came to — but NOT
    # a try at the lord (user, 2026-09-28): whether he was swayed, cowed or
    # fooled is his to show in his reply, and the NPC reads it from there.
    if not at_player:
        carry_challenge(sess, wid, {"role": "attempter", "ctype": ctype,
                                    "band": band, "target_cid": tid,
                                    "target_label": t_label,
                                    "standing": standing})
    if not at_player:
        carry_challenge(sess, tid, {"role": "target", "ctype": ctype,
                                    "band": band, "stake": cls["stake"],
                                    "actor_cid": wid, "actor_name": wname,
                                    "standing": standing})
        return out
    # --- the player was tried on -------------------------------------------
    if standing or res is None:
        return out      # nothing new happened to him: no dice, no line
    if band == "full_failure" and ctype in _chal._HOSTILE:
        try:
            from db import affect as _af_na
            _af_na.feel(conn, wid, stress=4, tag="challenge/lost-face")
        except Exception as _afx:
            print(f"[{tag}] lost-face stress skipped: {_afx}")
    landed = band in ("success", "partial_success")
    if ctype == "deception" and landed:
        # FOG OF WAR: a lie that lands is invisible to the one it fooled.
        return out
    out["roll"] = {"ctype": res["ctype"], "tier": res["tier"],
                   "roll": res["roll"], "mod": res["mod"], "dc": res["dc"],
                   "band": band, "breakdown": list(res.get("breakdown") or []),
                   "by": wid}
    from db import handshake as _hs_na
    if ctype == "deception":
        out["deeds"].append(_hs_na.deed(wid, _chal.sensed_lie_line(wname),
                                         "done"))
    elif ctype == "intimidation":
        out["deeds"].append(_hs_na.deed(
            wid, _chal.intimidation_line(wname, band), "done"))
        _cost = _chal.NPC_INTIMIDATION_STRESS.get(band, 0)
        if _cost:
            try:
                from db import affect as _aff_na
                _aff_na.feel(conn, tid, stress=_cost,
                             moods=getattr(m, "character_moods", None),
                             locations=getattr(m, "character_locations",
                                               None),
                             why=f"cowed by {wname}",
                             tag="challenge/intimidated")
            except Exception as _fx:
                print(f"[{tag}] intimidation stress skipped: {_fx}")
    return out


# A name can be SAID without being SPOKEN TO. "A letter has come for your hand,
# from Aethelflaed Cooper" names her; it does not address her, and the bystander
# scanner used to haul her into the circle to answer for herself.
#
# The tell is a third-person marker sitting immediately in front of the name.
# IMMEDIATELY is the whole discipline: an unbounded gap between marker and name
# matches almost every sentence in this register — "with the tithe unpaid,
# Godwin must answer" would be read as talk ABOUT Godwin when it is talk TO him.
# So the gap is two filler words at most, and it may not cross punctuation: a
# comma before a name is the mark of the vocative, which is exactly the case
# this filter must never swallow.
_SPOKEN_OF_MARKERS = (
    "from|about|regarding|concerning|of|for|with|against|by|toward|towards")


def _spoken_of_not_to(said_lower, name_lower):
    """True when `name_lower` reads as a third-person mention, not an address."""
    if not said_lower or not name_lower:
        return False
    pattern = (r"\b(?:" + _SPOKEN_OF_MARKERS + r")\s+"
               r"(?:[a-z']+\s+){0,2}"
               + re.escape(name_lower) + r"\b")
    return bool(re.search(pattern, said_lower))


# ---------------------------------------------------------------------------
# Stage 2 — the winner's turn, resolved.
# ---------------------------------------------------------------------------

class GenRequest:
    """The dialogue model call a turn is waiting on (the conductor's seam).

    `resolve_turn_steps` yields one of these where it used to call
    `m.run_dialogue_generation`. Three verbs, so the driver chooses the thread:

      run()          the whole call, synchronously - build, model, parse. This is
                     what the player's parley and every other caller gets, and it
                     is byte-for-byte the call the function used to make.
      build()        the pipeline's first half, on the REQUEST thread: every
                     database read the prompt needs, returning the plan.
      call(plan)     the pipeline's second half, on a BACKGROUND thread: the model
                     request and its parse. It never touches the database.
    """

    def __init__(self, m, args, kwargs):
        self.m = m
        self.args = args
        self.kwargs = kwargs

    def run(self):
        return self.m.run_dialogue_generation(*self.args, **self.kwargs)

    def build(self):
        return self.m.run_dialogue_generation(
            *self.args, defer_call=True, **self.kwargs)

    def call(self, plan):
        return self.m.dialogue_call(self.args[0], plan)


def drive_sync(gen):
    """Run a resolve_turn_steps generator to its end, answering every model
    request on the spot. An exception from the call is thrown INTO the frame
    that asked, exactly where the old inline call would have raised it."""
    try:
        req = next(gen)
    except StopIteration as done:
        return done.value
    while True:
        try:
            res = req.run()
        except BaseException as exc:
            try:
                req = gen.throw(exc)
            except StopIteration as done:
                return done.value
            continue
        try:
            req = gen.send(res)
        except StopIteration as done:
            return done.value


def resolve_turn(*args, **kwargs):
    """One turn, start to finish, on the calling thread - see resolve_turn_steps
    for what it does and every argument. This is the synchronous driver: the
    player's parley, the council, the banter loop and every probe come through
    here and see no difference from before the conductor split the function."""
    return drive_sync(resolve_turn_steps(*args, **kwargs))


def resolve_turn_steps(m, conn, ai_client, player, npcs, npc_dict, all_chars,
                       winner, winner_bid, *, actor, source_text,
                       trade_side_effects, full_brackets, scan_prefix="",
                       player_whisper_gate=False, sniff_acts=False, sess=None,
                       system_extra=None, tag="parley", player_acted=False,
                       reach=None, attempt=None, command=None, scene_note=None,
                       budget_note=None, outcome_directive=None,
                       expected_epoch=None, scene_acts=False):
    """THE TURN AS A GENERATOR (the conductor, 2026-10-06): it yields exactly
    once, a GenRequest, at the dialogue model call, and returns the turn's
    pieces when resumed with the model's answer. Drive it with drive_sync (that
    is resolve_turn) or, for a background scene line, in two halves a pulse apart.

    Everything between "the winner is chosen" and "the payload is
    shaped": bookkeeping, challenge, generation, brackets, membership,
    history, names, told-facts, decay. Returns the turn's pieces for the
    endpoint's own payload.

    `attempt` / `command` (deed channel A3) are the player's armed chips,
    validated and resolved to ids by the endpoint: an attempt
    {"target_cid", "ctype", "stake", "amount"?} rolls only when its target
    holds this floor; a command {"target_cid", "target_name", "proposal"} is
    put to its target now, or carried to their next turn. `player_acted` is
    kept for the callers' shape; the referee fallback it gated is retired.

    `scene_note` (npc_scene's walk, 2026-10-05) is a per-turn VOLATILE line a
    background scene hands one of its two speakers - it rides the user-message
    tail beside a cut-in's note, never the cached system prompt. It is None
    for every turn but the one an invitation to walk is put to.

    `budget_note` (npc_scene's told budget, 2026-10-06) is the same kind of
    line - how many lines this speaker has in the talk - and rides the same
    volatile tail: it is folded into `scene_note` here, after the walk's text,
    so the walk's own note stays exactly what the walk wrote.

    `outcome_directive` (the lord's moot, C5a) is a decided outcome this soul
    is to PERFORM - the doom just spoken on the accused. It is folded in with
    any challenge outcome and rides run_dialogue_generation's own
    `outcome_directive` (SECTION 1.5, THINK_DECIDED). None for every other
    caller, which then behaves exactly as before.

    `sess` is the CONVERSATION this turn belongs to (parley_session). Omit it and
    you get the player's parley — which is what every caller meant before a keep
    could hold two conversations at once. `player` may be None: an NPC↔NPC scene
    has no player in the room, and the handful of behaviours that only make sense
    with one (following the player, recording what the player was told, the
    player's own whisper narrowing earshot) simply do not fire.
    """
    try:        # the lord's cid in memory for walk_state_of (never a mid-turn query)
        from db import idle_engine as _ie_nl
        _ie_nl.note_lord((player or {}).get("id"))
    except Exception:
        pass
    sess = sess or _session_for(m, player)
    winning_id = winner["id"]

    # AN OFFER WAITING FOR THIS SOUL (deed channel A2): another member of the
    # talk offered them a deed of two bodies on an earlier turn. It is put to
    # them NOW, exactly as the player's reach is — the deed menu's
    # offer_to_me makes the grammar require their `reply_to_offer`, and the
    # reach settle below reads it. The player's own reach, when there is one,
    # goes first and this one keeps waiting.
    if reach is None:
        try:
            from db import handshake as _hs_take
            reach = _hs_take.take_offer(sess, winning_id)
            if reach:
                print(f"[{tag}] {reach.get('actor_name')}'s "
                      f"{reach.get('verb')} is put to {winner['name']}")
        except Exception as _hsx:
            print(f"[{tag}] pending offer skipped: {_hsx}")

    # A passive who wins the floor is marked pending FIRST — the prompt reads
    # this to tell them they are stepping into a talk already in progress
    # (joiner_note), and _meet_ids below counts them. They are promoted to a
    # full member after they have spoken; see THE JOINER IS IN THE TALK.
    is_new_joiner = winning_id not in sess.members
    if is_new_joiner:
        sess.pending.add(winning_id)
    else:
        sess.turns_since[winning_id] = 0

    # Trigger meeting: the winner meets the CONVERSATION, not the room.
    # Speaking in a parley is directed interaction with its members (and a
    # first-turn joiner meets whoever they interject with) — but the silent
    # bystanders across the hall stay strangers: presence is not
    # acquaintance, and two gossiping servants do not "meet" the sleeping
    # lord. (The room-wide loop here once minted the whole census met when
    # a mis-anchored world flooded the solar.)
    _meet_ids = set(sess.members) | set(sess.pending)
    if player is not None:
        _meet_ids.add(player["id"])
    for other_id in _meet_ids:
        if other_id != winner["id"]:
            m.ensure_has_met(conn, winner["id"], other_id)

    # Run Stage 2 Deep Dialogue Pass. A dramatic interrupt or a top-urgency
    # bid marks a charged moment — worth a deeper think; the rest stay quick.
    # (only REAL bids mark stakes — the single-NPC bypass fabricates a 10)
    stakes = len(npcs) > 1 and (bool(winner_bid.get("interrupt"))
                                or winner_bid.get("bid", 0) >= 9)

    # THE ADDRESSEE'S CLAIM (deed channel A3c). The lord's line named whom it
    # was FOR; that soul keeps priority on the rounds that follow until they
    # have spoken, or the lord speaks again (main re-stamps it every line).
    # A winner who is NOT that soul is cutting in, and is told so on the
    # volatile side — their words were not the ones asked for.
    if budget_note:
        scene_note = (scene_note or "") + budget_note
    turn_note = scene_note or None
    _owed = owed_addressee_of(sess)
    if _owed:
        if _owed.get("cid") == winning_id:
            set_owed_addressee(sess, None)      # the claim is met: they speak
        elif player is not None:
            _cut_note = cut_in_note(_owed.get("label"))
            turn_note = (scene_note + _cut_note) if scene_note else _cut_note
            print(f"[{tag}] {winner['name']} cuts in — the lord's words were "
                  f"for {_owed.get('label')}")

    # CHAIR PULLBACK VOLATILE DIRECTIVE (Option C): when the Chair takes the
    # floor while talk on the active Matter has run long or drifted, inject the
    # one-turn DYN_CHAIR_PULLBACK cue and record the cooldown so the Chair pulls
    # the table back in their own voice (never canned speech).
    if getattr(sess, "formal", False) and winning_id == getattr(sess, "chair_id", None):
        try:
            from db import council_session as _cs_pbd
            import parley_session as _ps_pbd
            _pb_directive = _cs_pbd.chair_pullback_needed(sess)
            if _pb_directive:
                _ps_pbd.note_pullback_fired()
                _pb_chunk = "\n" + _pb_directive + "\n"
                turn_note = (turn_note + _pb_chunk) if turn_note else _pb_chunk
                print(f"[{tag}] chair pullback directive injected for {winner['name']}")
        except Exception as _pbdx:
            print(f"[{tag}] chair pullback directive skipped: {_pbdx}")

    # NOTES CARRIED TO THIS SOUL'S TURN (the lord's accusation, 2026-10-12;
    # the matter chips, 2026-10-18): fixed lines main laid down when a chip
    # was picked; spent here. They are what the lord DID this turn, so they
    # ride as their own `act_note`, set beside his newest line at the very
    # tail of the prompt - the matters live smoke (10-18) showed a note
    # buried mid-prompt lost to his short line ("See it done." -> "See what
    # done, m'lord?"). Volatile tail, cache law kept.
    act_note = None
    if player is not None:
        _carried_notes = take_carried_notes(sess, winning_id)
        if _carried_notes:
            act_note = "".join(n.rstrip() + "\n" for n in _carried_notes)
            print(f"[{tag}] {len(_carried_notes)} carried note(s) put to "
                  f"{winner['name']}")

    # THE ATTEMPT IS A CHIP (deed channel A3). The per-turn referee that read
    # every typed line for the dice is retired: only the lord's own armed
    # attempt, aimed at the soul who answers, rolls. main engages the
    # attempt's target for exactly this reason, so a miss here means another
    # deed held the floor — the chip is spent without dice, and said so.
    _attempt = None
    if attempt and player and actor and actor.get("id") == player.get("id"):
        if attempt.get("target_cid") == winning_id:
            _attempt = attempt
        else:
            print(f"[{tag}] attempt at {attempt.get('target_cid')} not rolled: "
                  f"{winner['name']} holds the floor")
    # What the player's HAND did, if it did anything (2026-09-17). Settled
    # inside the roll — the world records a death before the model performs
    # one — and read back at the very END of this turn, because the roster
    # may not lose the victim until their last breath has been spoken.
    _violence = []
    challenge_directive, turn_roll = _run_challenge(
        m, conn, ai_client, actor, winner, source_text,
        trade_side_effects=trade_side_effects, tag=tag, sess=sess,
        attempt=_attempt, player=player, violence_out=_violence)
    _dying_turn = bool(
        _violence and _violence[0].get("killed")
        and _violence[0].get("cid") == winning_id)

    if outcome_directive:
        challenge_directive = (f"{challenge_directive} {outcome_directive}"
                               if challenge_directive else outcome_directive)

    # WHAT ANOTHER SOUL TRIED ON THIS ONE, AND WHAT THIS ONE'S OWN TRY CAME
    # TO (the `attempt` act): rolled on the turn it was made, heard now, on
    # this soul's own turn — beside the player's outcome when there is one.
    _carried_ch = take_carried_challenge(sess, winning_id)
    # A CHAPERONE'S ONE LINE (summon_chaperone): this turn is speech only.
    # The server arms the departure; nothing the model emits as an act moves
    # anybody (see where turn_actions is dropped below).
    _chap_turn = any(r.get("role") == "chaperone" for r in _carried_ch)
    if _carried_ch:
        _cc_words = carried_challenge_directive(sess, winning_id, _carried_ch)
        if _cc_words:
            challenge_directive = (f"{challenge_directive} {_cc_words}"
                                   if challenge_directive else _cc_words)
            print(f"[{tag}] {len(_carried_ch)} carried attempt outcome(s) "
                  f"put to {winner['name']}")

    # A COMMAND IS A CHIP TOO (deed channel A3b), put to the soul as a
    # decision (rule 8f's order_response). The referee that used to read
    # commands out of the lord's prose is gone with the dice: an order
    # exists only when a command token put it, already resolved to ids.
    #
    # Aimed at the soul who holds this floor, it is put now. Aimed at anyone
    # else, it is CARRIED to that soul's next turn — they are the addressee,
    # favoured in the next round, and the order waits for their own answer.
    # (Not order_engine.obedience_decision: that is the idle turn of a soul
    # ALREADY under a standing order, and routing a fresh command through it
    # would have them obey without ever being asked.)
    order_proposal = None
    if command and player and actor and actor.get("id") == player.get("id") \
            and command.get("proposal"):
        if command.get("target_cid") == winning_id:
            order_proposal = command["proposal"]
            take_carried_order(sess, winning_id)   # a newer word supersedes
        else:
            carry_order(sess, command.get("target_cid"), command["proposal"])
            print(f"[{tag}] order for {command.get('target_name')} carried to "
                  f"their next turn: {winner['name']} holds the floor")
    if order_proposal is None and player is not None:
        order_proposal = take_carried_order(sess, winning_id)
        if order_proposal:
            print(f"[{tag}] a carried order is put to {winner['name']}")
    # Pass floor claim to any member waiting on a carried order (after carry/take).
    if player is not None and not owed_addressee_of(sess):
        try:
            _co_next = next((c for c in list(getattr(sess, "carried_orders", None) or {})
                             if c != winning_id and c in sess.members), None)
            if _co_next:
                set_owed_addressee(sess, {"cid": _co_next,
                                          "label": (npc_dict.get(_co_next) or {}).get("name") or ""})
        except Exception as _cox:
            print(f"[{tag}] carried-order claim skipped: {_cox}")
    if order_proposal:
        print(f"[{tag}] order put to {winner['name']}: "
              f"{order_proposal.get('do')} "
              f"{order_proposal.get('who_name') or order_proposal.get('place_name') or ''}".rstrip())
        # The lord's request names the room and persists across turns until the
        # walk is armed, the player asks for somewhere else, or the parley ends.
        # A new movement command updates the request; a non-movement command
        # (fetch, leave) clears it.
        if order_proposal.get("do") == "go" and order_proposal.get("place_id"):
            _req_val = {"id": order_proposal["place_id"],
                        "name": order_proposal.get("place_name") or ""}
            if sess is not None:
                sess.requested_room = _req_val
            else:
                setattr(m, "parley_requested_room", _req_val)
        elif order_proposal.get("do") in ("fetch", "leave"):
            if sess is not None:
                sess.requested_room = None
            else:
                setattr(m, "parley_requested_room", None)

    # "TAKE ME TO X" — the convey-me regex that read a destination out of the
    # lord's prose when the referee heard none — is RETIRED with the referee
    # (prose never changes the world). A command token {do: go, place_id}
    # sets the same standing request above, by id.
    #
    # THE REFEREE'S READING OF THE BODY (try_referee_act on the player's
    # line) is retired likewise: the player's body moves by a token or a
    # click, never by a sentence. `player_act` stays in the turn's shape.
    player_act = None

    # Background scenes hang per-viewer label maps on the sess (npc_scene
    # F3): the transcript keeps true names, but the tail this speaker READS
    # signs a stranger's lines with what their eyes know. Player parleys
    # carry no maps — their bytes are untouched.
    # Full transcript, not a sliding tail: the generator lays history at
    # the TOP of the volatile prompt and trims in chunked strides, so an
    # append-only feed keeps the slot's KV prefix warm across the scene
    # (a [-5:] window shifted every turn and re-encoded the lot).
    # ONLY WHAT THIS SOUL HEARD (user, 2026-10-11): a line said before the
    # speaker came into earshot, or whispered between others, is not in their
    # view (db/when.heard_only; lines with no audience on record read as heard).
    from db import when as _when_h
    hist_tail = _when_h.heard_only(sess.history, winner["id"],
                                 winner.get("name"))
    _lmaps = getattr(sess, "label_maps", None)
    if _lmaps and (_vm := _lmaps.get(winner["id"]) or {}):
        try:
            from db import name_knowledge as _nk_ht
            _pairs_ht = [(k, v) for k, v in _vm.items() if k and v and k != v]
            hist_tail = [(_vm.get(_n0, _n0), _when_h.carry(_t0, _nk_ht._sub_names(str(_t0), _pairs_ht)) if (_t0 and _pairs_ht) else _t0) for _n0, _t0 in hist_tail]
        except Exception:
            hist_tail = [(_vm.get(_n0, _n0), _t0) for _n0, _t0 in hist_tail]
    # A COMMAND ANOTHER SOUL PUT TO THIS ONE (Epic A, the `command` act): a
    # lord or lady in the talk bade this member do something on an earlier
    # turn. It is put to them now through the SAME ask the player's command
    # uses (order_proposal -> "A WORD PUT TO YOU" -> order_response), and
    # settled below by _settle_put_command — never through the player-gated
    # order dispatch, whose authority is the lord's. The player's own
    # command, when there is one, goes first and this one waits.
    npc_put_order = None
    if order_proposal is None:
        npc_put_order = _take_put_command(conn, winning_id)
    # THE ONE SEAM (the conductor, 2026-10-06). The model call is the only place
    # this turn waits on a machine, so it is a `yield`: everything above is the
    # PREPARE half (database reads, the claims on the talk), everything below the
    # FINISH half (parse, feelings, deeds, history, memories). The synchronous
    # driver (resolve_turn / drive_sync) answers the request at once, so every
    # caller that is not the pipeline behaves exactly as before; the idle pump's
    # scene lines (npc_scene.advance_prepare / advance_commit) answer it a pulse
    # later, from a background thread, and resume this frame on the request
    # thread - every local below survives the wait.
    if (player is not None and getattr(sess, "ask_about", None) is None
            and getattr(m, "parley_ask_about", None) is not None):
        try:
            sess.ask_about = getattr(m, "parley_ask_about", None)
        except Exception:
            pass
    if (player is not None and not getattr(sess, "ask_news", False)
            and getattr(m, "parley_ask_news", False)):
        try:
            sess.ask_news = True
        except Exception:
            pass
    # "Ask about a matter" (cases C5b): the asked soul joins the case's circle BEFORE his prompt is
    # built, so his case block shows him the matter; the ask itself is cleared after the turn.
    # A NEW ask replaces a held one (the chip's global wins). When the lord addressed one soul of
    # several (the owed addressee) the ask is HIS: a cut-in does not take it or clear it - it
    # stands until the addressee has spoken, as put_to does; asked aloud to the room, it is the
    # soul who answers.
    if player is not None and getattr(m, "parley_ask_matter", None) is not None:
        try:
            sess.ask_matter = getattr(m, "parley_ask_matter", None)
            sess.ask_topic = getattr(m, "parley_ask_topic", None) or "general"   # cases C5c
            sess.case_press = getattr(m, "parley_case_press", None)              # cases C5d
        except Exception:
            pass
    _ask_ow = (owed_addressee_of(sess) or {}).get("cid")
    _ask_matter_mine = (not _ask_ow) or _ask_ow == winning_id
    if player is not None and getattr(sess, "ask_matter", None) and _ask_matter_mine:
        try:
            from db import justice_engine as _je_am
            _je_am.note_asked(conn, sess.ask_matter, winning_id)
        except Exception as _amx:
            print(f"[cases] ask_matter note skipped: {_amx}")
    if (player is not None and getattr(sess, "put_to", None) is None
            and getattr(m, "parley_put_to", None) is not None):
        try:
            sess.put_to = getattr(m, "parley_put_to", None)
        except Exception:
            pass
    # EPIC C7 part 3: a blackmailer who walked up (status 'approaching') has
    # now met the lord face to face - his demand opens before the speaker's
    # menu is built. The ledger, not the session, is the truth.
    if player is not None:
        try:
            from db import blackmail as _bm_act
            from db import drama_engine as _de_bma
            _bm_act.activate_face_to_face(
                conn, set(getattr(sess, "members", None) or ()) | {winning_id},
                player["id"], _de_bma.now_abs(conn))
        except Exception as _bmax:
            print(f"[{tag}] blackmail activate skipped: {_bmax}")
        if (getattr(sess, "blackmail_put", None) is None
                and getattr(m, "parley_blackmail_put", None) is not None):
            try:
                sess.blackmail_put = getattr(m, "parley_blackmail_put", None)
            except Exception:
                pass
    if hasattr(sess, "voice_of"):
        try: sess.whispering = sess.voice_of(winning_id)
        except Exception: pass
    if player is not None and isinstance(getattr(m, "parley_entry_reason", None), dict) and m.parley_entry_reason.get(winning_id):
        m.parley_entry_reason[winning_id] = enrich_fetch_entry_reason(
            conn, winning_id, m.parley_entry_reason[winning_id],
            members=getattr(sess, "members", ()), locations=getattr(m, "character_locations", None))
    (thought, action, speech, stated_facts, change_clothing, npc_whisper,
     leave_room, approve_join, move_to,
     deep_prompt, npc_order, npc_will) = yield GenRequest(
        m, (ai_client, winner, hist_tail, conn, all_chars),
        dict(
            high_stakes=stakes, outcome_directive=challenge_directive,
            system_extra=system_extra, sess=sess,
            order_proposal=(order_proposal or npc_put_order),
            # No player in the room = the idle engine's own scene: it never
            # touches the player's dialogue slot (main._pin_background_slot...).
            lane=("player" if player is not None else "background"),
            # The reach is put ONLY to the soul it was aimed at — their words
            # are the answer (composer epic M4).
            # `actor_cid` is the deed menu's offer_to_me (Epic A): the reply
            # rides the grammar's `reply_to_offer`.
            reach_ask=({"verb": reach["verb"],
                        "actor_name": reach.get("actor_name"),
                        "actor_cid": reach.get("actor_cid"),
                        # a `walk` offer names its place (P2)
                        "place_id": reach.get("place_id"),
                        "place_name": reach.get("place_name"),
                        # a `give` / `give_item` offer names its gift
                        # (2026-10-25): the sum in pence, or the thing
                        "amount": reach.get("amount"),
                        "item_name": reach.get("item_name"),
                        # a `demand_key` names the key asked back (inn-arrival FX-A):
                        # main's DYN_REACH_ACT_DEMAND_KEY reads key_label
                        "key_id": reach.get("key_id"),
                        "key_label": reach.get("key_label"),
                        # an `ask_way` names its kind, its lot and the facts of the
                        # way (Q2): main's reach block and the grammar lock read them
                        "way_kind": reach.get("way_kind"),
                        "way_lot": reach.get("way_lot"),
                        "way_sid": reach.get("way_sid"),
                        "way_name": reach.get("way_name"),
                        "way_facts": reach.get("way_facts"),
                        "way_resident": reach.get("way_resident")}
                       if reach and winner["id"] == reach.get("target_cid")
                       else None),
            # A cut-in's volatile line (A3c) — passed only when there is one, so
            # a stand-in `m` without the keyword still works.
            **({"turn_note": turn_note} if turn_note else {}),
            # The lord's act this turn (carried notes) - its own slot at the tail.
            **({"act_note": act_note} if act_note else {}),
            **({"dying_turn": True} if _dying_turn else {})))
    # THE TALK ENDED WHILE THE WORDS WERE BEING WRITTEN (PLAN_opener N13, review
    # N4/C6): `expected_epoch` is main.parley_epoch when the caller asked (the
    # opener lane). A close or a new talk bumped it during the model call - the
    # line was said to no one: nothing is filed, told, counted or remembered.
    if expected_epoch is not None \
            and getattr(m, "parley_epoch", expected_epoch) != expected_epoch:
        print(f"[{tag}] {winner.get('name')}'s word came after the talk ended; dropped")
        return {"stale": True}

    # Hidden [bracket] action channel: execute the known commands and strip
    # them from the words anyone sees or remembers.
    turn_actions = []
    turn_emote = None
    turn_emote_at = None       # [gaze at X] — who or what the body turns to
    # Romantic acts SEEN this turn - (actor cid, other cid, kind): a stroke or
    # caress that landed, a kiss/embrace/be_intimate/lie_together that was
    # taken. Settled into the bystanders' memory at the turn's end
    # (eyeshot.remember_romantic_sight), never for an openly bound pair.
    _romantic_sights = []
    turn_contact = None        # [touch X] / [punch X] — one body reaching another
    turn_handshake = None      # [hug X] / [dance X] — both bodies must agree
    turn_contact_offer = None  # the reach aimed at the PLAYER: their chip to answer
    turn_lead_offer = None     # a councillor urging one of the matter's courses (cases C5b)
    turn_testimony = None      # the answer a soul gave to a topic question (cases C5c)
    turn_pose_answer = None    # [take the embrace] — a reach accepted in words
    turn_pose_release = False  # [let go]/[step back]/[pull away]
    # The grammar's `reply_to_offer` (A2): "accept" | "decline" | None. The
    # ONLY answer a structured turn gives to an offer — a `let_go` act is a
    # release, never a refusal.
    turn_reply = None
    # WALK TOGETHER (plans/walk-together.md P2): set when an accepted `walk`
    # offer settles with the lord in the pair - {place_id, place_name, with}.
    turn_walk_together = None
    # The place a resident's accepted way-giving taught the lord (Q2): {settlement_id, lot}.
    turn_learned_place = None
    # THE DEEDS, FOR THE BOX (A2): every executed act, handshake outcome and
    # let-go this turn, as {who, text, style: done|declined}.
    turn_deeds = []
    # THE BODY'S OWN MOVES, for the record (2026-10-06). The deeds that are a
    # body changing its place or its posture in the room - a seat taken, a
    # rising, a turn away, a step toward someone, a hold the move ended - and
    # ONLY those: the list is filled at the sites that file them, never by
    # filtering `turn_deeds`, which also carries lines that are for the BOX
    # alone (an `attempt`'s sensed-lie line, a bite's). They reach the box
    # through `turn_deeds` as ever and the transcript through the append just
    # after the speaker's own line (search `_body_deeds` below).
    _body_deeds = []

    def _file_body_deed(deeds, box=True):
        """File one deed (or a list of them) for the box AND the record.
        box=False: the record only — for a move the box already draws from
        `actions` (parley.ts npcActLines), where a deed too read twice."""
        deeds = [deeds] if isinstance(deeds, dict) else list(deeds or ())
        if box:
            turn_deeds.extend(deeds)
        _body_deeds.extend(deeds)

    turn_pose_engaged = None   # a held pose entered this turn (wire)
    turn_pose_broken = None    # a held pose broken this turn (wire)
    turn_facing = None         # the `face` act's turn of the body (wire)
    turn_place = None          # the `place` act's placement of the body (wire)
    _let_go_finish = None      # a coupling's end: withdraw | finish
    _approach_tid = None       # whom a structured approach walks up to
    _approach_nm = ""          # ...and how the act named them
    response_text_reach_beat = None  # the reach's outcome, narrated after the words
    # An arm-wrestle bout HELD this turn (2026-11-02): its outcome line is filed
    # as a NEW stage entry after her accept speech, never inside her own turn
    # (format_recent_exchanges merges a reach beat into the speaker's turn, so
    # the next prompt would read the bout as something she said).
    turn_bout_line = None
    # The held bout itself ({winner, loser, wager, margin}) for the turn
    # payload: ANY bout this turn (the lord's, or two NPCs'), not only the
    # lord's own (turn_reach_verdict is player-only).
    turn_bout = None
    # An arm-wrestle CHALLENGE this soul raised this turn (to the lord's chip
    # or a member's own turn): nobody leaves while it hangs.
    _bout_challenge = False
    # THE VERDICT ON THE WIRE. The beat above only ever reached sess.history;
    # display_speech is the model's own words, so a refused [dance] showed
    # the player NOTHING (2026-09-05). This is the same outcome, structured,
    # for the box to print and the refuser's wisp to act out.
    turn_reach_verdict = None
    turn_mood = None
    turn_whisper = None
    turn_follow = None
    # The child's `chaperone` act was parsed this turn (summoned below).
    turn_chaperone = False
    # Set by the spoken-fetch branch: this soul leaves the parley on an
    # ERRAND, so the leave_room handler must not pick a room for them.
    errand_exit = False
    # A charge the referee already resolved to a real soul, carried past the
    # asking so the dispatch cannot lose a name the resolver found only in the
    # player's raw line.
    _pre_who_cid = None
    _pre_who_name = None
    # A fetch was COMMANDED this turn. The dispatch below used to say so by
    # clearing `_goto_match` in each of its four arms — but `_goto_match` is
    # unconditionally re-resolved further down, so every one of those writes
    # was dead and a [go to X] could still arm a walk on top of the errand.
    # A flag survives the reset; the four writes did not.
    _fetch_cmd = False
    # ...and when the fetcher is the lord's OWN page, the client is asked to
    # open the very picker the right-click uses instead (see the branch).
    fetch_prompt = None
    turn_lead = False          # [follow me] — asks the player to walk along
    # ...and whether it was an EXPLICIT `lead` act / [follow me] (as opposed to
    # `turn_lead` being switched on below because a `go` named a place). Only
    # the explicit one is an offer to the lord; a `go` with `withdraw` or
    # `leave_room` is a SOLO departure (see the block above the lord's request).
    _explicit_lead = False
    turn_goto = None           # [go to X] — means to truly walk somewhere
    turn_goto_resolved = None  # {"room_id","room_name"} once honored
    turn_pose = None           # [sit on X] truly taken (The Stage M4)
    turn_door_act = None       # [bolt the door] truly moved (The Stage M4)
    end_parley_requested = False
    # Membership churn, FOR THE CLIENT. Every mutation of active_parley_members
    # below also appends here — decay, step-back, walk-out, invite, approval —
    # because the box's roster can only be as honest as what the wire carries.
    # (The old way: the set mutated silently and the player never learned a
    # third party had joined or drifted off.) main.py masks the names.
    roster_events = []
    # THE STRUCTURED TURN (Epic A, docs/deed_channel_contract.md): the model
    # answered under the deed grammar, so its deeds are `acts` whose targets
    # are ids from the turn's DeedMenu — executed by id, never by word, and
    # the prose around them changes nothing. A turn that came back WITHOUT
    # `acts` (the json_object fallback) keeps the bracket lane below.
    _deeds = ((npc_will or {}).get("deeds")
              if isinstance(npc_will, dict) else None)
    _structured = bool(_deeds and _deeds.get("structured"))
    # THE ROAD (the verb fence, 2026-11-10): her `leave_room` in the riding
    # column is set aside HERE, before anything reads it (a hold broken by
    # walking off, the walk out, the withdrawal from the party); it is read
    # as a farewell below, where the departures are decided.
    _road_here = bool(isinstance(npc_will, dict) and npc_will.get("road"))
    _road_bye = bool(_road_here and leave_room)
    if _road_bye:
        leave_room = False
    # ON HIS ARM, MID-WALK (seekers-loading A1, Carbon review): set aside HERE
    # too, as the road's is, before anything reads it - the walk-out below
    # (`_walk_ch = "leave"` -> bind_gate.moved) ends a hand-in-hand hold and
    # the poses long before the later guard is reached. While a walk with the
    # lord is under way (not after arrival), her leave_room and a farewell are
    # the walk itself; an explicit let_go / unfollow keeps its own lane.
    _armwalk_on = False
    if player and not _road_here:
        try:
            _armwalk_on = bool(
                _walking_hold_with_lord(winning_id, player.get("id"))
                and _escort_walk_active(winning_id, dest_underway=True,
                                        arrived_counts=False, conn=conn))
        except Exception:
            _armwalk_on = False
    if _armwalk_on and leave_room:
        print(f"[{tag}] {winner['name']} is walking on the lord's arm - "
              f"her leave_room is the walk")
        leave_room = False
    turn_goto_id = None        # a structured [go]'s place id (no word match)
    # The offer put to THIS speaker (A2), and whether a fallback bracket
    # [let go] was its answer — the settle below reads both even when the
    # bracket channel had nothing to run.
    _reach_here = bool(reach and winner["id"] == reach.get("target_cid"))
    _release_is_answer = False
    _let_go_line = None        # the speaker's own let-go, narrated (A2)
    turn_commands = []         # structured `command` acts, enacted below
    turn_invites = []          # a scene's asks to join (scene_acts): npc_scene seats them
    turn_tells = []            # structured `tell` acts (deed ids, deduplicated)
    turn_put_to = []           # structured `admit` / `deny` acts: [(verb, deed_id)]
    turn_blackmail = []        # structured `comply` / `refuse` acts: [(verb, demand_id)]
    _npc_try = None            # the structured `attempt` act, rolled below
    turn_npc_roll = None       # its dice, when the PLAYER was tried on
    # SAME-TURN ORDER (plans/intimate-poses.md, correction 7): a turn that
    # ACCEPTS the offer put to this soul begins the hold BEFORE its posture
    # acts run, so a kneel in a tender embrace goes through the bind table
    # (-> the waist; an intimate one -> kneel_before_standing) and not as a
    # bare floor kneel the hold then stands up (backend-20261009-162058.log:
    # `[idle] pose begins: embrace` printed AFTER the acts). `_settle_reach`
    # is the former inline settle below, lifted into a closure so the act
    # loop can call it first; `_reach_early` records that it already ran.
    _reach_early = False

    def _settle_reach():
        nonlocal turn_pose_engaged, turn_pose, player_act
        nonlocal response_text_reach_beat, turn_reach_verdict
        nonlocal turn_walk_together, turn_bout_line, turn_bout
        nonlocal turn_learned_place
        _accept = None
        _by = "reply"
        if turn_reply is not None:
            _accept = turn_reply == "accept"
        elif not _structured and turn_pose_answer is not None:
            _accept, _by = True, "bracket"
        elif _release_is_answer:
            _accept, _by = False, "bracket"
        if _accept is None:
            _accept = False
            _by = "none"
            print("[reach] no reply -> decline")
        try:
            from db import handshake as _hs_r
            from db import drama_engine as _de_r
            _r_now = _de_r.now_abs(conn)
            _r_actor = reach.get("actor_cid")
            _r_player = bool(player and _r_actor == player["id"])
            _offerer = dict(
                player if _r_player else
                (npc_dict.get(_r_actor)
                 or next((c for c in all_chars
                          if c.get("id") == _r_actor), None)
                 or {"id": _r_actor, "roles": []}))
            _offerer["name"] = (reach.get("actor_name")
                                or _offerer.get("name") or "they")
            _st = _hs_r.settle(
                conn, reach["verb"], _offerer, winner, _accept,
                _r_now, locations=m.character_locations,
                player_id=(player or {}).get("id"), sess=sess,
                rolled=sess.bed_rolled_with, by=_by, tag="reach",
                place=(reach if reach.get("verb") == "walk" else None),
                gift=(reach if reach.get("verb") in _hs_r.GIFT_VERBS
                      else None),
                stake=(reach if reach.get("verb") in ("arm_wrestle", "loan", "demand_key",
                                                      "ask_way")
                       else None))
            if _st.get("learned_place"):
                turn_learned_place = _st["learned_place"]
            # THE BANNER'S LIE TOGETHER, REFUSED (db/fade_flow.settle_ask,
            # user 11-08): the lord asked through the fade banner and she
            # said no in her own turn - the transcript line is the warm
            # beat, not the plain "will not". The ask is settled by main
            # after this turn (the hour still fades as an intimate one).
            if (_r_player and not _accept
                    and _hs_r._ce().canonical_what(reach.get("verb"))
                    == "lie_together"):
                try:
                    from db import fade_flow as _ff_rb
                    from db import fade_scene as _fs_rb
                    # Only while the hold still stands (Argon 11-08): a
                    # refusal that let go or walked off this turn fades
                    # nothing, so it keeps its plain line.
                    if (_ff_rb.asking_for(player["id"], winner["id"])
                            and _ff_rb._held(player["id"], winner["id"])):
                        _st["line"] = _fs_rb.fade_declined_beat(
                            _offerer["name"], winner["name"])
                except Exception as _rbx:
                    print(f"[reach] fade-declined beat skipped: {_rbx}")
            if _st.get("pose_engaged"):
                turn_pose_engaged = _st["pose_engaged"]
            if _st.get("walk_together"):
                turn_walk_together = _st["walk_together"]
            if (_st.get("done") and _r_actor and _r_actor != winning_id
                    and reach.get("verb") != "walk"
                    and reach.get("verb") not in ("arm_wrestle", "loan", "demand_key",
                                                  "ask_way")
                    and reach.get("verb") not in _hs_r.GIFT_VERBS):
                # A romantic offer TAKEN by this soul (the lord's, or a
                # member's held for her turn): the room saw it.
                _romantic_sights.append((_r_actor, winning_id, reach["verb"]))
            _mv = _st.get("act") or {}
            if _mv.get("ok"):
                _mv_cid = ((_st.get("pose_engaged") or {})
                           .get("bed") or {}).get("cid")
                if _mv_cid == winning_id:
                    turn_pose = _mv.get("pose")
                elif player and _mv_cid == player["id"]:
                    try:
                        import act_engine as _ae_r
                        player_act = _ae_r.act_payload(_mv)
                    except Exception:
                        player_act = None
            response_text_reach_beat = _st["line"] or None
            if _st.get("bout"):
                turn_bout = _st["bout"]
                if getattr(sess, "has_player", False):
                    # The bout is a NEW event after her words: out of her own
                    # turn, into its own stage entry (filed below). The box
                    # still reads it as the turn's deed and the verdict's
                    # line. (A background scene keeps ONE history entry per
                    # turn: its history is index-aligned with its own
                    # bookkeeping, so the line stays in her turn there.)
                    turn_bout_line = response_text_reach_beat
                    response_text_reach_beat = None
            _offer_deed = _hs_r.deed(_st["who"], _st["line"], _st["style"])
            # An OFFER's answer: the client marks it with a check or a cross
            # (user, 2026-11-03: "only offers have a tick or a cross"); a
            # deed simply done stays a gilt line.
            if isinstance(_offer_deed, dict):
                _offer_deed["offer"] = ("accepted" if _st["done"]
                                        else "refused" if not _accept
                                        else "impossible")
                # bf1107b P5: what was offered and by whom (a CID - this
                # dict rides the wire, and a true name would unmask a
                # stranger), so the idle monitor can word the answer.
                _offer_deed["offer_verb"] = _st.get("verb") or reach.get("verb")
                _offer_deed["offer_by"] = _r_actor
            if _st["line"]:  # bf1107: a settle with no line (a repeat be_intimate) files no blank deed
                turn_deeds.append(_offer_deed)
            if _r_player:
                # The PLAYER's reach, answered — the wire's verdict
                # replaces his token's pending entry.
                turn_reach_verdict = {
                    "verb": reach["verb"],
                    "target_cid": winner["id"],
                    "target_name": winner["name"],
                    "actor_cid": _r_actor,
                    "outcome": ("accepted" if _st["done"]
                                else "refused" if not _accept
                                else "impossible"),
                    "line": _st["line"],
                    "refuser_cid": (None if _accept
                                    else winner["id"]),
                    # An arm-wrestle held: {winner, loser, wager, margin}
                    # for the client to stage (None for every other offer).
                    "bout": _st.get("bout"),
                }
        except Exception as _rx2:
            print(f"[reach] settle failed: {_rx2}")
            response_text_reach_beat = None

    try:
        import dialogue_actions as _dax
        if _structured:
            # Speech and beat were cleaned at the parse (main); nothing in
            # them is a command any more.
            _clean, _raws = speech, []
        else:
            _clean, _raws = _dax.parse_and_strip(speech)
        # A stage direction the model NARRATED but never bracketed: the text
        # says she bowed, the body never moved, and the player watches a
        # motionless wisp being described as bowing. The prompt forbids this in
        # three separate places and loses anyway, so it is repaired
        # mechanically (the one narration repair left: the posture matcher and
        # the whisper sniffer are removed - prose never changes the world).
        # Narration channel ONLY — the `action`
        # field and the *beats* — so a soul who ASKS someone else to kneel, or
        # reports that a man would not bow, moves nobody. Every inferred verb is
        # an emote, so a wrong guess costs one animation and no world state.
        try:
            _inferred = ([] if _structured
                         else _dax.infer_missing_brackets(action, speech, _raws))
            if _inferred:
                _raws = list(_raws) + _inferred
                print(f"[{tag}] unbracketed beats played for "
                      f"{winner['name']}: {', '.join(_inferred)}")
        except Exception as _ibe:
            print(f"[{tag}] bracket inference skipped: {_ibe}")
        if _dying_turn:
            speech = _clean
            leave_room = False
            end_parley_requested = False
        elif _raws or _structured:
            _present_by_name = {c["name"]: c["id"] for c in all_chars}
            if player:
                _present_by_name["player"] = player["id"]
            if _structured:
                _dm_in = _deeds.get("menu") or {}
                _conc_off = (_dm_in.get("offer_to_me")
                             if isinstance(_dm_in.get("offer_to_me"), dict)
                             and _dm_in["offer_to_me"].get("kind") == "concubine_ask"
                             else None)
                _conc_rto = _deeds.get("reply_to_offer") if _conc_off else None
                _dm_for_dax = ({**_dm_in, "offer_to_me": None} if _conc_off else _dm_in)
                turn_actions = _dax.execute_structured(
                    conn, winner, _deeds, _dm_for_dax,
                    names={c["id"]: c["name"] for c in all_chars}, tag=tag,
                    # THE HELD LOOK (verb fence): where each speaker's eyes
                    # rest, kept for the talk beside stances and poses.
                    looks=getattr(sess, "looks", None),
                    # the room's eyes witness a refused attempt on a child
                    locations=getattr(m, "character_locations", None))
                if _conc_off and player is not None and _conc_off.get("to") == winner["id"]:
                    try:
                        from db import drama_engine as _de_co, offers as _of_co
                        _co_v = _conc_rto if _conc_rto in ("accept", "decline", "consider") else "decline"
                        if _co_v == "consider" and not _conc_off.get("can_consider", True):
                            _co_v = "decline"
                        _co_res = _of_co.settle_parley_concubine(
                            conn, player["id"], winner["id"], _co_v,
                            day_ord=int(_de_co.now_abs(conn)) // 1440,
                            existing_iid=str(_conc_off.get("existing_iid") or ""))
                        setattr(m, "parley_concubine_ask", None)
                        if _co_res.get("narration"):
                            from db import handshake as _hs_co
                            _co_st = "done" if _co_res.get("verdict") in ("accept", "consider") else "declined"
                            turn_deeds.append(_hs_co.deed(winning_id, _co_res["narration"], _co_st))
                    except Exception as _cox:
                        print(f"[{tag}] concubine answer skipped: {_cox}")
                # THE BEAT TELLS NO DEED THAT DID NOT HAPPEN (bugs
                # 20261120-230406 / -230135): the beat said "she reaches back
                # to pull the door shut" while the fence dropped her misnamed
                # act, so the room heard of a door shut that stayed open. When
                # the fence dropped a deed and NO deed of hers ran this turn,
                # her beat is withheld - a mechanical rule, never a rewrite of
                # her prose (an expression or a held look is not a deed).
                _NOT_BODY_B = {"gaze", "look", "emote", "mood", "tell",
                               "whisper", "offer", "invite", "command",
                               "farewell", "decline", "?"} | set(
                    getattr(_dax, "_EMOTES", ()) or ())
                _dropped_b = [v for v in (_deeds.get("_dropped_acts") or [])
                              if v not in _NOT_BODY_B]
                # Judged by the result's KIND, never its verb: execute_structured
                # rewrites a door's verb to its do ("close") and a touch to
                # its manner ("caress") (Carbon diff review C2).
                _BODY_KINDS_B = {
                    "pose", "station", "door", "contact", "face", "place",
                    "shift", "pose_release", "follow", "lead", "goto", "gold",
                    "attempt", "bite", "consume", "dress", "break_up",
                    "handshake", "witch"}
                if _dropped_b and (action or "").strip() and (
                        _deeds.get("_midwalk_dropped") or not any(
                            str((_ta or {}).get("kind") or "") in _BODY_KINDS_B
                            and (_ta or {}).get("ok", True) is not False
                            for _ta in (turn_actions or [])
                            if isinstance(_ta, dict))):
                    print(f"[{tag}] beat withheld for {winner['name']}: "
                          f"it told of {', '.join(_dropped_b)}, which did "
                          f"not happen")
                    action = ""
            else:
                turn_actions = _dax.execute_actions(conn, winner, _raws,
                                                    _present_by_name)
            speech = _clean
            if _chap_turn and turn_actions:
                print(f"[{tag}] chaperone {winner['name']}: acts dropped "
                      f"({', '.join(str(_x.get('verb')) for _x in turn_actions)})"
                      " - their turn is speech only")
                turn_actions = []
            # SAME-TURN ORDER (plans/intimate-poses.md, correction 7): THIS is
            # where the order of an accepting turn is decided. The loop below
            # runs the acts in the order they were written (the acceptance,
            # `reply_to_offer`, is not one of them: it was settled AFTER the
            # loop, so a `kneel` beside it ran as a bare floor kneel and the
            # hold then began standing - backend-20261009-162058.log). So the
            # answer is read here first, and when it is an ACCEPT the hold
            # BEGINS now, ahead of every sit / lie / kneel / stand / face /
            # shift / place of the turn: those run through the bind table.
            # Not hoisted: a `let_go` in the same turn (released first, as
            # THE HOLD LET GO FIRST below has it) unless the verb is one that
            # needs the hold it lets go of (be_intimate, lie_together).
            for _pa in turn_actions:
                if _pa.get("kind") == "pose_answer" and _pa.get("ok"):
                    if _pa.get("note") == "reply_to_offer":
                        turn_reply = "accept"
                    elif turn_pose_answer is None:
                        turn_pose_answer = _pa
            _lg_first = any(
                _x.get("kind") == "pose_release" and _x.get("ok")
                and _x.get("note") != "reply_to_offer" for _x in turn_actions
            ) and (reach or {}).get("verb") not in (
                "be_intimate", "lie_together", "lie_with")
            if (_reach_here and not _lg_first
                    and (turn_reply == "accept"
                         or (turn_reply is None and not _structured
                             and turn_pose_answer is not None))):
                _settle_reach()
                _reach_early = True
            def _let_go_now():
                # The speaker's own let-go (A2): her hold ended, its break on
                # the wire and the line in the record. Moved here unchanged
                # from the deferred block below, so the loop runs it in order.
                nonlocal turn_pose_broken, turn_pose_engaged, _let_go_line
                try:
                    from db import handshake as _hs_l
                    from db import drama_engine as _de_l
                    _rel = _hs_l.release(conn, winning_id, _de_l.now_abs(conn),
                                         player_id=(player or {}).get("id"),
                                         finish=_let_go_finish,
                                         rolled=sess.bed_rolled_with)
                    if _rel:
                        from db import body_truth as _bt_nl
                        # An engage this turn made and the let-go then ended
                        # is no live hold (the ordered churn keeps both).
                        if turn_pose_engaged and set(
                                turn_pose_engaged.get("partners") or ()) <= set(
                                _rel.get("partners") or ()):
                            turn_pose_engaged = None
                        turn_pose_broken = _bt_nl.broken_dict(
                            conn, _rel, "released")
                        from db import contact_engine as _ce_rl
                        _ob_cid = next((c for c in _rel["partners"]
                                        if c != winning_id), None)
                        _ob_nm = (npc_dict.get(_ob_cid, {}).get("name")
                                  if _ob_cid else None) \
                            or next((c.get("name") for c in all_chars
                                     if _ob_cid and c.get("id") == _ob_cid),
                                    None) \
                            or "the other"
                        from db import bind_gate as _bg_rl
                        _lg_line = _bg_rl.release_line(
                            conn, _rel, winner["name"], _ob_nm)
                        _lg_deed = _hs_l.deed(winning_id, _lg_line, "done")
                        turn_deeds.append(_lg_deed)
                        # IN ITS ORDER (Carbon diff review #7): a body move
                        # already made this turn is filed before it, so the
                        # let-go joins those lines rather than jumping ahead
                        # of them on the words.
                        if getattr(sess, "has_player", False) and _body_deeds:
                            _body_deeds.append(_lg_deed)
                        else:
                            _let_go_line = _lg_line
                except Exception as _lx:
                    print(f"[{tag}] pose release skipped: {_lx}")

            # THE LET-GO IN THE ORDER IT WAS WRITTEN (bed-council BA1, B3.1):
            # a `let_go` used to be deferred past every shift / place / pose
            # of the turn, so "[shift front, let_go]" released AFTER the shift
            # it should have ended and "[let_go, lie]" dragged the hold into
            # the bed first. It now runs where it stands in the list. The two
            # guards that read the WHOLE turn are decided first, from the same
            # facts the old deferred block read (rev_bed R3): a bracket
            # [let go] that is the ANSWER to the reach (the settle consumes
            # it), and the accepted layer that needs the hold (live smoke
            # 09-28: be_intimate / lie_together / lie_with drop the let_go).
            _reply_pre = turn_reply
            for _pa in turn_actions:
                if _pa.get("ok") and _pa.get("note") == "reply_to_offer":
                    if _pa.get("kind") == "pose_answer":
                        _reply_pre = "accept"
                    elif _pa.get("kind") == "pose_release":
                        _reply_pre = "decline"
            _rel_any = any(
                _x.get("kind") == "pose_release" and _x.get("ok")
                and _x.get("note") != "reply_to_offer" for _x in turn_actions)
            _rel_held_back = _rel_any and (
                (_reach_here and not _structured and _reply_pre is None
                 and turn_pose_answer is None)
                or (_reach_here and _reply_pre == "accept"
                    and (reach or {}).get("verb") in (
                        "be_intimate", "lie_together", "lie_with")))
            _released_inline = False
            for _a in turn_actions:
                _k = _a.get("kind")
                # A "stat" entry (a feeling or stress, already written by
                # dialogue_actions.apply_felt: +/-1 a turn, +/-25 net a game
                # day, `value` the delta that landed) needs nothing more here.
                # It used to be summed into sess.bracket_deltas as PROVISIONAL
                # for the Reckoning to settle to (referee - brackets) at the
                # close; since 2026-10-05 the close moves no feeling, so the
                # turn's own move is the whole truth and nothing is recorded.
                if _k == "emote" and turn_emote is None:
                    turn_emote = _a.get("verb")
                    turn_emote_at = _a.get("target") or None
                elif _k == "contact" and _a.get("ok") and turn_contact is None:
                    turn_contact = {"verb": _a.get("verb"),
                                    "target": _a.get("target") or "",
                                    "violent": bool(_a.get("violent"))}
                    # A structured act names its target by ID (Epic A);
                    # the word match below is the bracket lane's alone.
                    if _a.get("target_id"):
                        turn_contact["target_cid"] = _a["target_id"]
                elif _k == "handshake" and _a.get("ok") \
                        and turn_handshake is None:
                    turn_handshake = {"verb": _a.get("verb"),
                                      "target": _a.get("target") or ""}
                    if _a.get("target_id"):
                        turn_handshake["target_cid"] = _a["target_id"]
                    if _a.get("amount") is not None:
                        turn_handshake["amount"] = _a["amount"]
                elif _k == "handshake" and not _a.get("ok") \
                        and _a.get("note") == "barred":
                    # THE MINOR FENCE (2026-10-04): dialogue_actions refused a
                    # romantic offer by or at a minor (or a soul of unknown
                    # age) before it reached the turn: the player is shown the
                    # UI line as a declined deed, nothing else happens.
                    try:
                        from db import handshake as _hs_bd
                        turn_deeds.append(_hs_bd.deed(
                            winning_id, _a.get("line") or "", "declined"))
                    except Exception as _bdx:
                        print(f"[{tag}] barred offer's line skipped: {_bdx}")
                elif _k == "pose_answer" and _a.get("ok") \
                        and _a.get("note") == "reply_to_offer":
                    turn_reply = "accept"
                elif _k == "pose_release" and _a.get("ok") \
                        and _a.get("note") == "reply_to_offer":
                    turn_reply = "decline"
                elif _k == "plot_answer" and _a.get("ok"):
                    # THE LORD'S PLOT PUT TO THIS SOUL (C5): his own verdict
                    # (accept | decline | report) settles through
                    # plot_schemes.apply_parley_verdict -> C2's door. Only the
                    # ask main armed for THIS soul counts; his words stand.
                    try:
                        _pa_ask = getattr(m, "parley_plot_ask", None) or {}
                        if (player is not None
                                and _pa_ask.get("to") == winner["id"]
                                and _pa_ask.get("plot_id") == _a.get("plot_id")):
                            from db import plot_schemes as _ps_pa
                            from db import drama_engine as _de_pa
                            _ps_pa.apply_parley_verdict(
                                conn, _a["plot_id"], _a.get("asker_id") or player["id"],
                                winner["id"], _a.get("role") or "",
                                _a.get("verdict") or "decline",
                                job=_a.get("job") or "",
                                now_min=_de_pa.now_abs(conn),
                                place_id=str(m.character_locations.get(winner["id"]) or ""),
                                earshot_cids=tuple(_pa_ask.get("earshot_cids") or ()),
                                locations=getattr(m, "character_locations", None))
                            setattr(m, "parley_plot_ask", None)
                    except Exception as _pax:
                        print(f"[{tag}] plot answer skipped: {_pax}")
                elif _k == "rite_answer" and _a.get("ok"):
                    # THE LORD'S OFFER TO STAND GODFATHER (Living Towns) or ASK TO STAND GODPARENT (Babies Epic):
                    try:
                        _ra_ask = getattr(m, "parley_rite_ask", None) or {}
                        if (player is not None
                                and _ra_ask.get("to") == winner["id"]
                                and _ra_ask.get("rite_id") == _a.get("rite_id")):
                            if _ra_ask.get("what") == "ask_godparent":
                                if (_a.get("verdict") or "decline") == "accept" and _ra_ask.get("child"):
                                    from db import religion_ceremonies as _rc_gp
                                    if hasattr(_rc_gp, "set_baptism_godparent"):
                                        _rc_gp.set_baptism_godparent(conn, _ra_ask["child"], winner["id"])
                            else:
                                from db import town_rites as _tr_ra
                                from db import drama_engine as _de_ra
                                _tr_ra.settle_godfather(
                                    conn, player["id"], winner["id"], _a["rite_id"],
                                    _a.get("verdict") or "decline", _de_ra.now_abs(conn),
                                    getattr(m, "character_locations", None))
                            setattr(m, "parley_rite_ask", None)
                    except Exception as _rax:
                        print(f"[{tag}] godfather answer skipped: {_rax}")
                elif _k == "infant_act" and _a.get("ok") and _a.get("history_line"):
                    try:
                        from db import handshake as _hs_inf
                        _file_body_deed(_hs_inf.deed(winning_id, _a["history_line"], "done"))
                    except Exception:
                        pass
                elif _k == "pose_answer" and _a.get("ok") \
                        and turn_pose_answer is None:
                    turn_pose_answer = _a
                elif _k == "pose_release" and _a.get("ok"):
                    turn_pose_release = True
                    _let_go_finish = _a.get("finish")
                    if not _rel_held_back and not _released_inline:
                        _released_inline = True
                        _let_go_now()
                elif _k in ("face", "shift") and _a.get("ok"):
                    # TURN AWAY / FACE THEM, and THE SHIFT (db/bind_gate).
                    try:
                        from db import bind_gate as _bg_fs
                        if _k == "face":
                            _fs = _bg_fs.face(
                                conn, winner, _a.get("do"),
                                _a.get("target_id"),
                                player_id=(player or {}).get("id"))
                        else:
                            _fs = _bg_fs.shift(conn, winner, _a.get("do"))
                        if _fs.get("ok"):
                            _file_body_deed(_fs.get("deeds"))
                            _fsb = _fs.get("bind") or {}
                            if _fsb.get("pose_engaged"):
                                turn_pose_engaged = _fsb["pose_engaged"]
                            if _fsb.get("pose_broken"):
                                turn_pose_broken = _fsb["pose_broken"]
                            if _fs.get("facing"):
                                turn_facing = {"cid": winning_id,
                                               "facing": _fs["facing"],
                                               "to": _fs.get("facing_to")}
                    except Exception as _fsx:
                        print(f"[{tag}] {_k} act skipped: {_fsx}")
                elif _k == "place" and _a.get("ok"):
                    # THE PLACEMENT (db/bind_gate.place): stand in front of /
                    # behind / beside a soul, or lie so on the bed or floor
                    # they share. The gate refuses what the body cannot do
                    # (held, a bed not shared, a child) and the act simply
                    # does not happen: no deed, no line. Filed for the box
                    # AND the record, like `face`.
                    try:
                        from db import bind_gate as _bg_pl
                        _pl = _bg_pl.place(
                            conn, winner, _a.get("do"), _a.get("target_id"),
                            player_id=(player or {}).get("id"))
                        if _pl.get("ok"):
                            _file_body_deed(_pl.get("deeds"))
                            # A held soul's place BECAME a shift, or ended
                            # her hold and then placed her: pass the hold's
                            # new shape / its end on exactly as the `shift`
                            # act above does.
                            _plb = _pl.get("bind") or {}
                            if _plb.get("pose_engaged"):
                                turn_pose_engaged = _plb["pose_engaged"]
                            if _plb.get("pose_broken"):
                                turn_pose_broken = _plb["pose_broken"]
                            # `place` rides the payload only when a placement
                            # was written AND she is no longer held (a hold
                            # and a placement are never both on one body);
                            # a place that became a shift has none.
                            if _pl.get("place") and _pl.get("place_to") \
                                    and not _bg_pl.bound_pose(winning_id):
                                if not _pl.get("place_lying"):
                                    # She rose to stand: the conversation's
                                    # own stance and acted pose for her are
                                    # stale.
                                    sess.stances.pop(winning_id, None)
                                    sess.poses.pop(winning_id, None)
                                turn_place = {"cid": winning_id,
                                              "do": _pl["place"],
                                              "to": _pl["place_to"],
                                              "place_lying": bool(
                                                  _pl.get("place_lying"))}
                                turn_facing = (
                                    {"cid": winning_id,
                                     "facing": _pl["facing"],
                                     "to": _pl.get("facing_to")}
                                    if _pl.get("facing") else None)
                    except Exception as _plx:
                        print(f"[{tag}] place act skipped: {_plx}")
                elif _k == "consume" and _a.get("ok") \
                        and _a.get("history_line"):
                    try:
                        from db import handshake as _hs_c
                        _file_body_deed(_hs_c.deed(
                            winning_id, _a["history_line"], "done"))
                    except Exception:
                        pass
                elif _k == "break_up" and _a.get("ok"):
                    _bu_tid = _a.get("target_id")
                    if _bu_tid:
                        try:
                            from db import lovers as _lovers_pt
                            from db import send_out as _send_out_pt
                            from db import drama_engine as _de_pt
                            from db import handshake as _hs_pt
                            _now_bu = _de_pt.now_abs(conn)
                            _actor_nm = winner.get("name") or "someone"
                            _other_nm = _a.get("target") or next((c["name"] for c in all_chars if c.get("id") == _bu_tid), "someone")
                            if _lovers_pt.break_up(conn, winning_id, _bu_tid, _now_bu):
                                _send_out_pt._write_memory(
                                    conn, winning_id,
                                    f"I ended what was between {_other_nm} and me; we are lovers no more.",
                                    _now_bu, "breakup", long_term=False, importance=7)
                                _send_out_pt._write_memory(
                                    conn, _bu_tid,
                                    f"{_actor_nm} ended what was between us; we are lovers no more.",
                                    _now_bu, "breakup", long_term=False, importance=7)
                                _file_body_deed(
                                    _hs_pt.deed(winning_id, f"*{_actor_nm} ends it with {_other_nm}.*", "done"),
                                    box=True)
                        except Exception as _bux:
                            print(f"[{tag}] break_up act failed: {_bux}")
                elif _k == "witch" and _a.get("ok") and _a.get("history_line"):
                    try:
                        from db import handshake as _hs_wt
                        _file_body_deed(
                            _hs_wt.deed(winning_id, _a["history_line"], "done"),
                            box=True)
                    except Exception:
                        pass
                elif _k == "mood" and _a.get("ok"):
                    turn_mood = _a.get("value")
                elif _k == "whisper" and _a.get("ok"):
                    turn_whisper = bool(_a.get("value"))
                elif _k == "follow" and _a.get("ok"):
                    turn_follow = bool(_a.get("value"))
                elif _k == "station" and _a.get("ok"):
                    # [approach X] / [withdraw to the door] — the two coarse
                    # placements that replaced the move_to JSON key. A real
                    # pose still wins (it names a furnishing and truly moves
                    # the body), so this only lands when none resolved.
                    if move_to == "none":
                        move_to = _a.get("value") or "none"
                        _approach_tid = _a.get("target_id")
                        _approach_nm = _a.get("target") or ""
                elif full_brackets and _k == "lead" and _a.get("ok"):
                    turn_lead = True
                    _explicit_lead = True
                elif full_brackets and _k == "goto" and _a.get("ok") \
                        and _a.get("target"):
                    turn_goto = str(_a.get("target"))
                    # Structured: the place is an id off the very list
                    # the prompt offered — no resolver guesses it.
                    turn_goto_id = _a.get("target_id") or None
                elif (full_brackets or scene_acts) and _k == "command" \
                        and _a.get("ok"):
                    turn_commands.append(_a)
                elif _k == "attempt" and _a.get("ok"):
                    # TRY SOMEONE: one a turn (the executor keeps only the
                    # first); rolled below, once the words are in. Not gated
                    # on full_brackets — a background scene's souls try each
                    # other too.
                    if _npc_try is None:
                        _npc_try = _a
                elif _k == "chaperone" and _a.get("ok"):
                    turn_chaperone = True
                elif _a.get("verb") == "tell" and _a.get("deed_id"):
                    if _a["deed_id"] not in turn_tells:
                        turn_tells.append(_a["deed_id"])
                elif _a.get("verb") in ("admit", "deny") and _a.get("deed_id"):
                    _pt_pair = (_a["verb"], _a["deed_id"])
                    if _pt_pair not in turn_put_to:
                        turn_put_to.append(_pt_pair)
                elif _a.get("verb") in ("comply", "refuse") and _a.get("blackmail_id"):
                    _bm_pair = (_a["verb"], _a["blackmail_id"])
                    if _bm_pair not in turn_blackmail:
                        turn_blackmail.append(_bm_pair)
                elif _k == "bite":
                    # A VAMPIRE'S BITE (the `bite` act, vampires V6): already
                    # ROLLED and resolved by execute_structured (V9:
                    # crime_actions.attempt_bite — the Attempt's own dice;
                    # drain or turn, never a kill from an act). Here its
                    # line joins the deeds, its journal lines ride the
                    # turn's one `violence` slot when it is free, and the
                    # band is carried as an attempt's is (_npc_bite_carry).
                    try:
                        _bt_roll = _npc_bite_carry(
                            conn, sess, winner, _a,
                            player_id=(player or {}).get("id"), tag=tag)
                        if _bt_roll and turn_npc_roll is None:
                            turn_npc_roll = _bt_roll
                    except Exception as _btx:
                        print(f"[{tag}] bite carry skipped: {_btx}")
                    if _a.get("ok") and _a.get("history_line"):
                        try:
                            from db import handshake as _hs_bt
                            turn_deeds.append(_hs_bt.deed(
                                winning_id, _a["history_line"], "done"))
                        except Exception:
                            pass
                    if _a.get("ok") and _a.get("events") and not _violence:
                        _violence.append({
                            "killed": False, "cid": _a.get("target_id"),
                            "name": _a.get("target") or "someone",
                            "events": list(_a["events"]), "contact": None})
                    elif not _a.get("ok") and _a.get("escalate_fight") and not _violence:
                        try:
                            from db import drama_engine as _de_btesc
                            _now_bt_esc = int(_de_btesc.now_abs(conn) or 0)
                        except Exception:
                            _now_bt_esc = 0
                        _violence.append({
                            "killed": False, "cid": _a.get("target_id"),
                            "name": _a.get("target") or "someone",
                            "events": list(_a.get("events") or []),
                            "contact": None,
                            "escalate_fight": True,
                            "crime_kind": _a.get("crime_kind") or "bite",
                            "stake": _a.get("stake") or _a.get("bite_kind") or "drain",
                            "masked": bool(_a.get("masked")),
                            "attacker_cid": winning_id,
                            "room_id": (_a.get("room_id")
                                        or m.character_locations.get(winning_id) or ""),
                            "now_min": _now_bt_esc})
                elif _k == "pose":
                    # REAL now (The Stage M4): the named furnishing is
                    # resolved against the room and the body truly moves —
                    # sess.poses carries the verb+name into the next
                    # prompt's body block. move_to stays as the coarse
                    # client fallback for wisp staging.
                    #
                    # NOT gated on `full_brackets`. That flag guards the lanes
                    # that reach the PLAYER — gold, invitations, the walk-out
                    # chips — and a pose is none of those: it is where a body
                    # is standing. Gated, a soul in a banter or background
                    # scene could write [stand] perfectly, have it parsed and
                    # resolved right here, and then have it thrown away
                    # unexecuted — so they narrated rising and stayed seated,
                    # and the next prompt's body block agreed they were sat.
                    _pose_tried = False
                    try:
                        import act_engine as _ae_npc
                        from db import act_match as _am_npc
                        _pv = {"sit": "sit", "perch": "sit", "lean": "sit",
                               "rest": "lie", "lie": "lie", "lay": "lie",
                               "recline": "lie", "sprawl": "lie",
                               "kneel": "kneel", "crouch": "kneel",
                               "pray": "kneel", "homage": "kneel",
                               "warm": "warm", "gaze": "gaze",
                               "work": "work", "labour": "work",
                               "stand": "stand"}.get(_a.get("verb"))
                        _aff_p = _ae_npc.affordances_for(
                            conn, m.character_locations.get(winning_id))
                        # HER OWN FURNISHING FIRST: resolve_asset breaks a
                        # word-overlap tie by list order, so a restated
                        # "[lie on the bed]" from the second of two beds
                        # used to resolve to the first and walk her across
                        # the room to lie down again (playtest 2026-09-26).
                        _slot_p = None
                        # THE GROUND (db/deed_menu's virtual station): no
                        # furnishing to resolve — perform_act books a floor
                        # hold on the bare ground or floor.
                        _ground_p = _a.get("ground") or None
                        if _ground_p:
                            _tgt_p = None
                        elif _a.get("asset_id"):
                            # STRUCTURED (Epic A): the station id names the
                            # furnishing AND the place on it (`<asset>:b`).
                            # No word match, no tie to break: the body goes
                            # exactly where the id says, and perform_act's
                            # own ledger refuses a taken place in fiction.
                            _tgt_p = next((x for x in _aff_p["assets"]
                                           if x.get("id") == _a["asset_id"]),
                                          None)
                            _slot_p = _a.get("slot")
                        else:
                            _tgt_p = _am_npc.resolve_asset(
                                _a.get("target") or "",
                                _ae_npc.held_first(conn, winning_id,
                                                   _aff_p["assets"]),
                                want_stance={"sit": "seat", "lie": "rest",
                                             "work": "work"}.get(_pv))
                        if _pv and (_tgt_p or _pv in ("stand", "kneel")
                                    or (_ground_p and _pv in ("sit", "lie"))):
                            _pose_tried = True
                            # A KNEEL'S MANNER (pose_book.KNEEL_MANNERS), and
                            # whom a homage is paid before. A swearer's kneel
                            # at the swearing of fealty IS homage, to the lord.
                            _mn_p = _a.get("manner") or (
                                _a.get("verb") if _a.get("verb")
                                in ("pray", "homage") else None)
                            _bf_p = _a.get("before")
                            if tag == "swearing" and _pv == "kneel" \
                                    and not _mn_p:
                                _mn_p = "homage"
                                _bf_p = _bf_p or (player or {}).get("id")
                            _bf_nm = ((player or {}).get("name")
                                      if _bf_p and _bf_p == (player or {}).get("id")
                                      else (npc_dict.get(_bf_p) or {}).get("name")
                                      if _bf_p else None)
                            _res_p = _ae_npc.perform_act(
                                conn, winner, _pv, target=_tgt_p,
                                in_parley=True, source="bracket",
                                sess=sess, slot=_slot_p, ground=_ground_p,
                                manner=_mn_p if _pv == "kneel" else None,
                                before=_bf_nm)
                            if _res_p.get("ok"):
                                turn_pose = _res_p.get("pose")
                                if _pv == "kneel" and _bf_p and _tgt_p is None:
                                    # Turned toward the one she kneels before.
                                    from db import pose_book as _pb_bf
                                    from db import drama_engine as _de_bf
                                    _pb_bf.set_facing(
                                        conn, winning_id, "toward",
                                        m.character_locations.get(winning_id),
                                        _de_bf.now_abs(conn), to=_bf_p)
                                if tag == "swearing" and _mn_p == "homage" \
                                        and turn_pose:
                                    # The oath beat: the swearer's raised hand
                                    # (the client's Kneel_Oath_Swear).
                                    turn_pose = {**turn_pose, "oath": True}
                                if _res_p.get("history_line"):
                                    from db import handshake as _hs_p
                                    _file_body_deed(_hs_p.deed(
                                        winning_id, _res_p["history_line"],
                                        "done"))
                            # THE BIND GATE (db/bind_gate): the partner
                            # brought along, a new shape, or the hold ended.
                            _bo_p = _res_p.get("bind") or None
                            if _bo_p:
                                _file_body_deed(_bo_p.get("deeds"))
                                if _bo_p.get("pose_engaged"):
                                    turn_pose_engaged = _bo_p["pose_engaged"]
                                if _bo_p.get("pose_broken"):
                                    turn_pose_broken = _bo_p["pose_broken"]
                    except Exception as _npx:
                        print(f"[{tag}] npc pose act skipped: {_npx}")
                    # The coarse move is for a pose that named nothing the
                    # room holds. A pose the act lane TRIED already has its
                    # answer: taken (turn_pose names the very station) or
                    # refused (the seat is someone's) — staging a seat of
                    # the same kind anyway drew her in a chair the book
                    # never gave her.
                    if _a.get("move") and move_to == "none" \
                            and not _pose_tried:
                        move_to = _a["move"]  # a pose reuses a real station
                elif (full_brackets or scene_acts) and _k == "door" \
                        and _a.get("ok"):
                    # [close the door] / [bolt the door to the Great Hall]:
                    # the same primitive the player uses — gaol iron and
                    # ownership refuse inside it, so no extra guard here.
                    try:
                        import act_engine as _ae_door
                        from db import act_match as _am_door
                        _aff_d = _ae_door.affordances_for(
                            conn, m.character_locations.get(winning_id))
                        if _a.get("door_room_id"):
                            # STRUCTURED (Epic A): the door is an id; its
                            # adjoining room comes off the deed menu.
                            _door_d = next(
                                (d for d in _aff_d["doors"]
                                 if d.get("room_id") == _a["door_room_id"]),
                                None)
                        else:
                            _door_d = _am_door.resolve_door(
                                _a.get("target") or "", _aff_d["doors"])
                        if _door_d:
                            _res_d = _ae_door.perform_act(
                                conn, winner, _a.get("act"), door=_door_d,
                                in_parley=True, source="bracket",
                                sess=sess, bill=bool(full_brackets))
                            if _res_d.get("ok"):
                                turn_door_act = _res_d.get("door")
                                if _res_d.get("history_line"):
                                    from db import handshake as _hs_d
                                    _file_body_deed(_hs_d.deed(
                                        winning_id, _res_d["history_line"],
                                        "done"))
                    except Exception as _ndx:
                        print(f"[{tag}] npc door act skipped: {_ndx}")
                elif (full_brackets or scene_acts) and _k == "end":
                    if _armwalk_on:
                        # (seekers-loading A1) a farewell on his arm mid-walk
                        # would close the talk and drop the arm as they go.
                        print(f"[{tag}] {winner['name']}'s farewell set aside "
                              f"- she walks on the lord's arm")
                    else:
                        end_parley_requested = True
                elif scene_acts and not full_brackets and _k == "invite" \
                        and _a.get("ok") and _a.get("value"):
                    # A SCENE'S ASK ONLY (W4.1): recorded, never seated here.
                    # The scene's roster is npc_scene's; it puts each ask
                    # through the drain's availability law and `can_join`.
                    _iid = _a["value"]
                    if _iid != sess.player_id and _iid not in sess.members \
                            and _iid not in turn_invites:
                        turn_invites.append(_iid)
                elif full_brackets and _k == "invite" and _a.get("ok") \
                        and _a.get("value"):
                    _iid = _a["value"]
                    if _iid != sess.player_id \
                            and _iid not in sess.members:
                        if not _psess.has_room(sess.members):
                            # A full circle refuses OUT LOUD. Silently
                            # swallowing the eleventh is how the overflow used
                            # to go mute — invited, believed to be in the
                            # talk, and unable to bid a word.
                            roster_events.append({"kind": "full",
                                                  "cid": _iid,
                                                  "how": "invited"})
                            print(f"[{tag}] invite refused: the circle is "
                                  f"full ({len(sess.members)})")
                        else:
                            sess.members.add(_iid)
                            sess.turns_since[_iid] = 0
                            # HELD, NOT ARMED YET. main._invite_engage is what
                            # makes a called-over soul actually answer, and it
                            # is checked against the transcript LENGTH — set
                            # here it is off by one, because the inviter's own
                            # line has not been appended yet, and
                            # post_chat_turn drops it as stale. Armed just
                            # after that append instead (search invited_cid).
                            sess.invited_cid = _iid
                            roster_events.append({"kind": "joined",
                                                  "cid": _iid,
                                                  "how": "invited"})
                            if player:
                                try:
                                    m.ensure_has_met(conn, player["id"], _iid)
                                except Exception:
                                    pass
            # A PLACEMENT LANDED THIS TURN: a step toward someone or to the
            # door asked in the same breath is superseded by it - the spot
            # IS where she was going, and the walk's own bookkeeping below
            # (a fresh floor hold, a hold ended by walking off) would
            # otherwise wipe the placement the deed line just announced.
            if turn_place is not None and move_to in ("approach", "door"):
                move_to = "none"
                _approach_tid = None
                _approach_nm = ""
            if turn_contact:
                # Who was reached: the named soul among those PRESENT (the
                # player included). No name resolved = the deed plays into
                # the air (a kicked bench, a punch at nothing).
                _tgt_l = (turn_contact["target"] or "").lower()
                # A structured act arrived with its id (Epic A): no words.
                _tid = turn_contact.get("target_cid")
                if _tgt_l and not _tid:
                    for _nm2, _cid2 in _present_by_name.items():
                        _l = (_nm2 or "").lower()
                        if _l and _cid2 != winning_id \
                                and (_l in _tgt_l or _tgt_l in _l):
                            _tid = _cid2
                            break
                turn_contact["target_cid"] = _tid
                # THE MINOR FENCE (2026-10-04): a stroke or a caress is a
                # ROMANTIC touch (contact_engine.ROMANTIC_TOUCHES; touch is
                # friendly). The grammar's `touch` act is only the friendly
                # one — a stroke or caress reaches this block through the
                # json_object fallback's bracket alone, and never at a minor
                # (or a soul of unknown age), the lord included. Dropped
                # before it is narrated ("X caresses Y") or shown as a deed:
                # a UI line, never a spoken one. Closed after the block.
                if _tid and not turn_contact["violent"]:
                    try:
                        from db import contact_engine as _ce_tf
                        from db import handshake as _hs_tf
                        if _ce_tf.romance_refused(
                                conn, turn_contact["verb"], winning_id, _tid):
                            turn_contact["barred"] = True
                            turn_deeds.append(_hs_tf.deed(
                                winning_id, _ce_tf.BARRED_LINE, "declined"))
                            print(f"[{tag}] {winner['name']}'s "
                                  f"{turn_contact['verb']} dropped: a minor "
                                  f"(or an unknown age) is party to it")
                            # An ATTEMPT on a child of 12 or under is a crime
                            # (Crimes & Punishment C4); 13-15 records nothing.
                            from db import crime_actions as _ca_cw
                            _ca_cw.record_child_wrong(
                                conn, winning_id, _tid, tender=True,
                                locations=m.character_locations)
                    except Exception as _tfx:
                        # Fail closed: a fence that cannot tell does not open.
                        turn_contact["barred"] = True
                        print(f"[{tag}] minor fence failed closed: {_tfx}")
                # A STRIKE ENDS ANY HOLD, dealt or taken (db/bind_rules): the
                # striker's own, and the struck soul's. A coupling broken by
                # a blow rolls nothing.
                if turn_contact["violent"]:
                    try:
                        # (contact_engine.strike_holds - shared with the
                        # idle engine's `strike`, C2b)
                        from db import contact_engine as _ce_st
                        _own_s, _hit = _ce_st.strike_holds(
                            conn, winner, _tid,
                            player_id=(player or {}).get("id"))
                        if _own_s:
                            _file_body_deed(_own_s.get("deeds"))
                            if _own_s.get("pose_broken"):
                                turn_pose_broken = _own_s["pose_broken"]
                        if _tid:
                            if _hit and turn_pose_broken is None:
                                from db import body_truth as _bt_st
                                turn_pose_broken = _bt_st.broken_dict(
                                    conn, _hit, "struck",
                                    _hit.get("nature"))
                    except Exception as _stx:
                        print(f"[{tag}] strike's hold skipped: {_stx}")
                # A blow costs the struck soul: stress through the ONE door
                # (affect.feel — caps, break point and the mood stamp all
                # live there). Feelings toward the striker remain the
                # Reckoning's business, as with every bracket.
                if turn_contact["violent"] and _tid \
                        and _tid != (player or {}).get("id"):
                    try:
                        from db import contact_engine as _ce_ss
                        _ce_ss.strike_stress(
                            conn, _tid, winner["name"],
                            moods=m.character_moods,
                            locations=m.character_locations)
                    except Exception as _cex:
                        print(f"[{tag}] contact stress skipped: {_cex}")
                # The blow is an ASSAULT on the book (Crimes & Punishment C4)
                # - the lord struck too, not only a soul beneath him. A deed,
                # no case: it is pressed or it is not.
                if turn_contact["violent"] and _tid and _tid != winning_id:
                    try:
                        from db import drama_engine as _de_as
                        _record_assault_deed(
                            m, conn, winning_id, _tid,
                            m.character_locations.get(winning_id),
                            _de_as.now_abs(conn),
                            verb=str(turn_contact.get("verb") or ""))
                    except Exception as _asx:
                        print(f"[{tag}] assault deed skipped: {_asx}")
            if turn_contact and turn_contact.get("barred"):
                turn_contact = None
            if turn_contact and not turn_contact.get("violent") \
                    and turn_contact.get("target_cid") \
                    and turn_contact.get("target_cid") != winning_id \
                    and turn_contact.get("verb") in ("stroke", "caress"):
                # A lover's hand LANDED (the fence let it through): the room
                # saw it (settled below, once the turn is told).
                _romantic_sights.append((winning_id,
                                         turn_contact["target_cid"],
                                         turn_contact["verb"]))
                # bf1107 caress_desire_stir (user 11-07): the caress stirs
                # desire in each of the two whose orientation runs toward the
                # other, bond or no bond (the minor fence above already let it
                # through; tender_fill skips a child's bar).
                try:
                    from db import contact_engine as _ce_cs
                    from db import drama_engine as _de_cs
                    _ce_cs.tender_fill(conn, winning_id,
                                       turn_contact["target_cid"],
                                       turn_contact["verb"],
                                       _de_cs.now_abs(conn),
                                       amount=_ce_cs.TOUCH_LOVE,
                                       why="a caress")
                except Exception as _csx:
                    print(f"[{tag}] caress desire skipped: {_csx}")
            # A2 — THE HOLD LET GO FIRST. A `let_go` act ends the bind the
            # speaker stands in (a held pose, or their side of an arm walk)
            # BEFORE any answer below binds them anew. On the json_object
            # fallback a bracket [let go] / [step back] may instead be the
            # answer to a reach aimed at the speaker (the bracket lane's old
            # reading) — then the settle consumes it and nothing is released.
            _reach_here = bool(reach and winner["id"] == reach.get("target_cid"))
            _release_is_answer = (_reach_here and not _structured
                                  and turn_reply is None
                                  and turn_pose_answer is None
                                  and turn_pose_release)
            # AN ACCEPTED LAYER KEEPS ITS HOLD (live smoke 09-28): be_intimate
            # and lie_together are laid on the hold the two already share, so
            # a `let_go` in the same turn as "accept" would break the very
            # hold the yes needs, and the settle then refused a willing soul
            # ("pulls back just enough to look at his face" + let_go). The
            # yes wins; the let_go is dropped, logged.
            if (turn_pose_release and _reach_here and turn_reply == "accept"
                    and reach.get("verb") in ("be_intimate", "lie_together",
                                              "lie_with")):
                print(f"[{tag}] let_go dropped: {winner['name']} took "
                      f"{reach.get('verb')}, which needs the hold")
                turn_pose_release = False
            if (turn_pose_release and not _release_is_answer
                    and not _released_inline):
                _let_go_now()   # (run in the loop, in its place, as a rule)

            # THE STEP TOWARD SOMEONE, SAID. `[approach X]` set `move_to` and
            # nothing else, so the next speaker was never told she had crossed
            # the room: the record (`_body_deeds`) now carries it. The RECORD
            # ONLY (box=False): the box already draws the step from `actions`
            # ("X comes over to you", parley.ts npcActLines), and a deed as
            # well read twice (playtest 2026-10-06). Only when the step stood:
            # a seat taken the same turn (turn_pose) outranks the stance
            # below, and a soul walking out is not stepping closer. Fixed
            # narration, never her voice; the name is the act's own.
            if move_to == "approach" and _approach_tid and not leave_room \
                    and turn_pose is None:
                try:
                    from db import handshake as _hs_ap
                    _file_body_deed(_hs_ap.deed(
                        winning_id,
                        f"*{winner['name']} steps closer to "
                        f"{_approach_nm or 'them'}.*", "done"), box=False)
                except Exception as _apx:
                    print(f"[{tag}] approach line skipped: {_apx}")
            # WALKING OFF ENDS A HOLD (db/bind_rules: approach someone
            # ELSE, withdraw to the door, go somewhere, leave the room) —
            # except arm-in-arm, where the walk IS the hold. A coupling
            # broken by walking off rolls nothing.
            _walk_ch = None
            _walk_to = None
            if leave_room:
                _walk_ch = "leave"
            elif turn_goto:
                _walk_ch = "walk"
            elif move_to == "door":
                _walk_ch = "walk"
            elif move_to == "approach" and _approach_tid:
                _walk_ch, _walk_to = "walk", _approach_tid
            # W4.2 (G#18, user U2): in a BACKGROUND talk a soul walking out of
            # a COUPLING lets go by her own hand (the leave_room let-go below,
            # handshake.release_pair: a withdraw unless the man chose - one
            # roll), never the walk-off's no-roll break. The lord's talks keep
            # the walk-off as it was.
            if _walk_ch == "leave" and not player:
                try:
                    from db import idle_engine as _ie_wc
                    if (_ie_wc.pose_of(winning_id) or {}).get(
                            "nature") == "coupling":
                        _walk_ch = None
                except Exception:
                    pass
            elif _walk_ch == "walk" and not player:
                # W4-fix (A1/C3, user U2): stepping to the door or approaching
                # a third soul in a background talk never breaks a coupling
                # unrolled through bind_gate.moved; release it through
                # _let_go_of with sess.bed_rolled_with so it rolls once.
                try:
                    from db import idle_engine as _ie_wc
                    _p_wc = _ie_wc.pose_of(winning_id) or {}
                    _own_wc = set(_p_wc.get("partners") or ())
                    if _p_wc.get("nature") == "coupling" and not (
                            _walk_to and _walk_to in _own_wc):
                        from db import drama_engine as _de_wc
                        _now_wc = _de_wc.now_abs(conn)
                        _rolled_wc = getattr(sess, "bed_rolled_with", None)
                        for _p_cid in [p for p in (_p_wc.get("partners") or ())
                                       if p != winning_id]:
                            _p_nm = ((npc_dict or {}).get(_p_cid) or {}).get("name")
                            if not _p_nm:
                                from db import bind_gate as _bg_wc
                                _p_nm = _bg_wc._name_of(conn, _p_cid)
                            _lg_d, _lg_b = _let_go_of(
                                conn, winner, {"id": _p_cid, "name": _p_nm},
                                _now_wc, tag, "she stepped away",
                                rolled=_rolled_wc)
                            if _lg_d:
                                _file_body_deed(_lg_d)
                                turn_pose_broken = _lg_b
                        try:
                            from db import pose_book as _pb_wc
                            _pb_wc.clear_placement(conn, winning_id)
                        except Exception:
                            pass
                        _walk_ch = None
                except Exception as _wcx:
                    print(f"[{tag}] walk-off coupling let-go skipped: {_wcx}")
            if _walk_ch:
                try:
                    from db import bind_gate as _bg_w
                    _wk = _bg_w.moved(conn, winner, _walk_ch,
                                      player_id=(player or {}).get("id"),
                                      target_cid=_walk_to)
                    if _wk:
                        _file_body_deed(_wk.get("deeds"))
                        if _wk.get("pose_broken"):
                            turn_pose_broken = _wk["pose_broken"]
                except Exception as _wkx:
                    print(f"[{tag}] walk-off hold skipped: {_wkx}")

            if turn_handshake:
                # BOTH BODIES MUST AGREE (deed channel A2). The offer aimed at
                # the player becomes his chip to answer (turn.contact_offer —
                # a take / decline token). Aimed at a MEMBER of the talk, it
                # waits for that soul's own next turn, where the grammar
                # requires their reply_to_offer. Only a bystander outside the
                # talk — who has no turn to answer in — is answered by the
                # mechanical mind, never a second LLM call inside a turn.
                _hs_verb = turn_handshake["verb"]
                _hs_tgt = (turn_handshake["target"] or "").lower()
                _hs_tid = turn_handshake.get("target_cid")
                try:
                    from db import contact_engine as _ce_ni
                    from db import handshake as _hs_ni
                    _hs_verb = _ce_ni.canonical_what(_hs_verb)
                    # The json_object fallback names its target by word only:
                    # resolve it HERE, before the pre-gates below, which all
                    # need an id. A feeding offer is never word-matched (a
                    # throat is offered by id or not at all; the gate below
                    # clears _hs_tgt for it).
                    if _hs_tgt and not _hs_tid \
                            and _hs_verb not in _ce_ni.FEEDING_VERBS:
                        for _nm3, _cid3 in _present_by_name.items():
                            _l3 = (_nm3 or "").lower()
                            if _l3 and _cid3 != winning_id \
                                    and (_l3 in _hs_tgt or _hs_tgt in _l3):
                                _hs_tid = _cid3
                                break
                    # The json_object fallback names its target by word only:
                    # resolve it HERE, before the pre-gates below, which all
                    # need an id. A feeding offer is never word-matched (a
                    # throat is offered by id or not at all; the gate below
                    # clears _hs_tgt for it).
                    if _hs_tgt and not _hs_tid \
                            and _hs_verb not in _ce_ni.FEEDING_VERBS:
                        for _nm3, _cid3 in _present_by_name.items():
                            _l3 = (_nm3 or "").lower()
                            if _l3 and _cid3 != winning_id \
                                    and (_l3 in _hs_tgt or _hs_tgt in _l3):
                                _hs_tid = _cid3
                                break
                    # THE CHILD DEED is offered only inside a hold the two
                    # already share that the one gate opens (2026-09-27;
                    # handshake.lie_together_open: an intimate one; under
                    # fade, any): refused as blocked otherwise, before
                    # anyone is asked.
                    if _hs_verb in _ce_ni.NEEDS_INTIMACY and _hs_tid \
                            and not _hs_ni.lie_together_open_between(
                                winning_id, _hs_tid,
                                _hs_ni.intimacy_mode(m)):
                        _ni_nm = (npc_dict.get(_hs_tid, {}).get("name")
                                  or ((player or {}).get("name")
                                      if _hs_tid == (player or {}).get("id")
                                      else None)
                                  or turn_handshake["target"] or "someone")
                        _ni_line = _ce_ni.deed_line(
                            _hs_verb, winner["name"], _ni_nm, "not_intimate")
                        turn_deeds.append(_hs_ni.deed(winning_id, _ni_line,
                                                      "declined"))
                        print(f"[{tag}] {_hs_verb} refused: not an "
                              f"intimate hold")
                        _hs_tid = None
                        _hs_tgt = ""
                    # bf1107 same_sex_intercourse_and_repeat_intimate (user
                    # 11-07): intercourse only between a man and a woman; a
                    # be_intimate on an already intimate/coupling hold is
                    # dropped quietly - both before anyone is asked.
                    if _hs_verb == "lie_together" and _hs_tid \
                            and not _hs_ni.opposite_sex(conn, winning_id,
                                                        _hs_tid):
                        _ss_nm = (npc_dict.get(_hs_tid, {}).get("name")
                                  or ((player or {}).get("name")
                                      if _hs_tid == (player or {}).get("id")
                                      else None)
                                  or turn_handshake["target"] or "someone")
                        turn_deeds.append(_hs_ni.deed(
                            winning_id,
                            _ce_ni.deed_line(_hs_verb, winner["name"],
                                             _ss_nm, "same_sex"),
                            "declined"))
                        print(f"[{tag}] {_hs_verb} refused: same sex")
                        _hs_tid = None
                        _hs_tgt = ""
                    if _hs_verb == "be_intimate" and _hs_tid:
                        _bi_h = _hs_ni.shared_bind(winning_id, _hs_tid)
                        if _bi_h is not None and (
                                _bi_h.get("intimate")
                                or _bi_h.get("nature") in ("intimate",
                                                           "coupling")):
                            print(f"[{tag}] be_intimate ignored: the hold "
                                  f"is already intimate")
                            _hs_tid = None
                            _hs_tgt = ""
                    # CONSENSUAL FEEDING (vampires R6): the one gate
                    # (handshake.feeding_open) — the grammar already
                    # fences it; this is the second fence, before anyone
                    # is asked.
                    if _hs_verb in _ce_ni.FEEDING_VERBS and _hs_tid \
                            and not _hs_ni.feeding_open(conn, _hs_verb,
                                                        winner, _hs_tid):
                        _fg_line = _ce_ni.deed_line(
                            _hs_verb, winner["name"],
                            (npc_dict.get(_hs_tid, {}).get("name")
                             or turn_handshake["target"] or "someone"),
                            "not_known")
                        turn_deeds.append(_hs_ni.deed(winning_id, _fg_line,
                                                      "declined"))
                        print(f"[{tag}] {_hs_verb} refused by the feeding "
                              f"gate")
                        _hs_tid = None
                        _hs_tgt = ""
                    elif _hs_verb in _ce_ni.FEEDING_VERBS and not _hs_tid:
                        # No word-matched target for a feeding offer: a
                        # throat is offered by id or not at all.
                        _hs_tgt = ""
                except Exception as _nix:
                    print(f"[{tag}] child-deed gate skipped: {_nix}")
                # THE MINOR FENCE (2026-10-04) — SECOND FENCE (the grammar is
                # the first, db/deed_menu: a barred soul's `offer` enum has no
                # romantic verb): no romantic offer by or at a minor, or at a
                # soul of unknown age, however the act came to be (the
                # json_object fallback's bracket included). Dropped before the
                # player is shown it, a member holds it or a bystander is
                # asked; hold_hands is friendly then and passes. A UI line,
                # never a spoken one.
                if _hs_tid and _hs_tid != winning_id:
                    try:
                        from db import contact_engine as _ce_mf
                        from db import handshake as _hs_mf
                        if _ce_mf.romance_refused(conn, _hs_verb, winning_id,
                                                  _hs_tid):
                            turn_deeds.append(_hs_mf.deed(
                                winning_id, _ce_mf.BARRED_LINE, "declined"))
                            print(f"[{tag}] {winner['name']}'s {_hs_verb} "
                                  f"dropped: a minor (or an unknown age) is "
                                  f"party to it")
                            # An ATTEMPT on a child of 12 or under is a crime
                            # (Crimes & Punishment C4); 13-15 records nothing.
                            from db import crime_actions as _ca_cw
                            _ca_cw.record_child_wrong(
                                conn, winning_id, _hs_tid,
                                locations=m.character_locations)
                            _hs_tid = None
                    except Exception as _mfx:
                        # Fail closed: a fence that cannot tell does not open.
                        print(f"[{tag}] minor fence failed closed: {_mfx}")
                        _hs_tid = None
                # AN ARM-WRESTLE CHALLENGE (2026-11-02): third fence, after the
                # menu's gate and dialogue_actions': a bout is put to the lord
                # or to a MEMBER of the talk, never settled over a bystander's
                # head by the mechanical mind, and never when the body bars it
                # (re-read now: the menu was built before this turn).
                if _hs_verb == "arm_wrestle" and _hs_tid:
                    try:
                        from db import fight_law as _fl_aw
                        from db import handshake as _hs_aw
                        from db import drama_engine as _de_aw
                        _aw_in = (_hs_tid == (player or {}).get("id")
                                  or _hs_tid in (set(sess.members)
                                                 | set(sess.pending)))
                        _aw_why = ("outside" if not _aw_in else
                                   _fl_aw.arm_wrestle_barred(
                                       conn, winning_id, _hs_tid,
                                       _de_aw.now_abs(conn),
                                       check_cooldown=True))
                        if _aw_why:
                            print(f"[{tag}] arm_wrestle challenge dropped: "
                                  f"{_aw_why}")
                            _hs_tid = None
                    except Exception as _awx:
                        print(f"[{tag}] arm_wrestle fence failed closed: "
                              f"{_awx}")
                        _hs_tid = None
                _aw_amount = None
                if _hs_verb == "arm_wrestle":
                    try:
                        _aw_amount = max(0, int(
                            turn_handshake.get("amount") or 0))
                    except (TypeError, ValueError):
                        _aw_amount = 0
                # ONE PENDING SLOT (P2, _walk_offer_raise's own rule; G#21):
                # an offer at the lord while another still waits for his
                # answer (two souls speaking back to back on the interject
                # lane, no line of his between) is dropped, never evicting it.
                if _hs_tid and player and _hs_tid == player["id"] \
                        and (getattr(m, "_pending_reach", None)
                             or {}).get("offer"):
                    print(f"[{tag}] {winner['name']}'s {_hs_verb} at the "
                          f"lord dropped: another offer is pending")
                    _hs_tid = None
                if _hs_tid and player and _hs_tid == player["id"]:
                    turn_contact_offer = {
                        "verb": _hs_verb,
                        "from_cid": winning_id,
                        "from_name": winner["name"],
                        # (2026-11-15) the offer strip names her with her own
                        # pronoun ("a place to lie beside her"), never "their"
                        "from_gender": winner.get("gender") or "",
                    }
                    if _hs_verb == "arm_wrestle":
                        # The stake rides the offer; `can_cover` lets the
                        # banner disable Accept on a purse that cannot meet
                        # it (settle re-checks both purses all the same).
                        _bout_challenge = True
                        turn_contact_offer["what"] = "arm_wrestle"
                        turn_contact_offer["amount"] = _aw_amount
                        try:
                            from db import purse as _pu_aw
                            turn_contact_offer["can_cover"] = bool(
                                int(_pu_aw.balance(
                                    conn, ("char", player["id"])) or 0)
                                >= _aw_amount)
                        except Exception:
                            turn_contact_offer["can_cover"] = False
                elif _hs_tid and _hs_tid != winning_id:
                    try:
                        from db import contact_engine as _ce_h
                        from db import idle_engine as _ie_h
                        from db import drama_engine as _de_h
                        from db import handshake as _hs_h
                        _hs_now = _de_h.now_abs(conn)
                        _hs_target = (npc_dict.get(_hs_tid)
                                      or next((c for c in all_chars
                                               if c.get("id") == _hs_tid),
                                              None)
                                      or {"id": _hs_tid, "roles": [],
                                          "name": turn_handshake["target"]
                                          or "someone"})
                        _hs_tnm = _hs_target.get("name") or "someone"
                        # THE THIRD SOUL: a target held by someone else
                        # refuses by the pose, before any ask.
                        _hs_pose = None
                        try:
                            _hs_pose = _ie_h.pose_of(_hs_tid)
                        except Exception:
                            _hs_pose = None
                        _hs_members = set(sess.members) | set(sess.pending)
                        if _hs_pose and _hs_verb in _ce_h.PAIR_ONLY \
                                and winning_id not in (_hs_pose.get("partners")
                                                       or []):
                            _pn_h = next(
                                (c.get("name") for c in all_chars
                                 if c.get("id") in (_hs_pose.get("partners")
                                                    or [])), None) \
                                or "another"
                            _hs_line = _ce_h.third_refusal(
                                _hs_pose.get("verb") or _hs_verb,
                                winner["name"], _hs_tnm, _pn_h)
                            # 11-08: this read `_st_h["line"]`, unbound in this
                            # branch (NameError -> "handshake skipped"), so a
                            # third soul's refusal never showed.
                            if _hs_line:  # bf1107: no blank deed for an empty settle
                              turn_deeds.append(_hs_h.deed(
                                _hs_tid, _hs_line, "declined"))
                            turn_contact = {
                                "verb": _hs_verb, "target": _hs_tnm,
                                "target_cid": _hs_tid, "violent": False,
                                "handshake": True, "consented": False,
                                "reciprocal": _hs_verb in _ce_h.RECIPROCAL,
                                "refused": True, "line": _hs_line}
                        elif _hs_tid in _hs_members:
                            _hs_h.hold_offer(sess, _hs_tid, _hs_verb,
                                             winning_id, winner["name"],
                                             amount=_aw_amount)
                            if _hs_verb == "arm_wrestle":
                                _bout_challenge = True
                                # Seen by the player (a fixed narration line
                                # naming both and the stake) and answered
                                # next: the challenged member is the soul the
                                # floor is owed to, as when the lord addresses
                                # one. A standing claim of the lord's is not
                                # overwritten.
                                try:
                                    turn_deeds.append(_hs_h.deed(
                                        winning_id,
                                        _hs_h.arm_wrestle_line(
                                            "offered", winner["name"],
                                            _hs_tnm, stake=_aw_amount),
                                        "done"))
                                    if not owed_addressee_of(sess):
                                        set_owed_addressee(
                                            sess, {"cid": _hs_tid,
                                                   "label": _hs_tnm})
                                except Exception as _owx:
                                    print(f"[{tag}] challenge note "
                                          f"skipped: {_owx}")
                            print(f"[{tag}] {winner['name']} offers "
                                  f"{_hs_tnm} a {_hs_verb}: answered on "
                                  f"their own turn")
                        elif player is not None:
                            # A BYSTANDER IS DRAWN INTO THE TALK, THEN ASKED
                            # (user 2026-11-08: "consent should always be an
                            # LLM question through the parley dialogue
                            # prompt"). The door is the NPC `invite` act's
                            # own (members.add / _admit_to_parley, a placeholder
                            # minted as _player_invite does, the circle's cap
                            # and a council's seats kept); the offer is then
                            # held exactly as for a member and answered on her
                            # own turn with the talk in front of her. One that
                            # cannot be drawn in LAPSES: no roll, no settle.
                            # (The player-less scene, npc_scene's, keeps the
                            # roll below until its own consent lane lands.)
                            _hs_why = _bystander_barrier(
                                m, conn, sess, winning_id, _hs_tid)
                            _hs_ph = False
                            if _hs_why is None:
                                try:
                                    _r_ph = conn.execute(
                                        "MATCH (c:Character {id: $id}) RETURN "
                                        "coalesce(c.is_placeholder, false)",
                                        {"id": _hs_tid})
                                    _hs_ph = bool(_r_ph.get_next()[0]) \
                                        if _r_ph.has_next() else False
                                except Exception:
                                    _hs_ph = False
                            if _hs_ph:
                                try:
                                    m.generate_placeholder_character_on_demand(
                                        conn, _hs_tid)
                                except Exception as _plx:
                                    print(f"[{tag}] bystander mint failed: "
                                          f"{_plx}")
                                    _hs_why = "cannot be called"
                                # THE LEDGER DECIDES (as npc_scene._fit_to_
                                # speak and post_parley_invite._mint do): the
                                # build can return None and leave the sheet
                                # thin. Re-read; refresh the target and name.
                                try:
                                    _r_ph2 = conn.execute(
                                        "MATCH (c:Character {id: $id}) RETURN "
                                        "coalesce(c.is_placeholder, false), "
                                        "c.name, c.roles", {"id": _hs_tid})
                                    if not _r_ph2.has_next():
                                        _hs_why = "cannot be called"
                                    else:
                                        _row_ph = _r_ph2.get_next()
                                        if _row_ph[0]:
                                            _hs_why = "cannot be called"
                                        else:
                                            _hs_target = dict(
                                                _hs_target,
                                                name=_row_ph[1] or _hs_tnm,
                                                roles=_row_ph[2] or [])
                                            _hs_tnm = (_row_ph[1]
                                                       or _hs_tnm)
                                except Exception:
                                    _hs_why = "cannot be called"
                            if _hs_why is not None:
                                print(f"[{tag}] {winner['name']}'s {_hs_verb} "
                                      f"at {_hs_tnm} lapsed: {_hs_why}")
                                turn_deeds.append(_hs_h.deed(
                                    winning_id, OFFER_LAPSED_LINE.format(
                                        actor=winner["name"], target=_hs_tnm),
                                    "declined"))
                            else:
                                if getattr(sess, "has_player", False):
                                    m._admit_to_parley(
                                        _hs_tid, why=f"{winner['name']} "
                                        f"offered you a {_hs_verb} and drew "
                                        "you into the talk")
                                else:
                                    sess.members.add(_hs_tid)
                                sess.pending.discard(_hs_tid)
                                sess.turns_since[_hs_tid] = 0
                                roster_events.append({
                                    "kind": "joined", "cid": _hs_tid,
                                    "how": "invited"})
                                if player:
                                    try:
                                        m.ensure_has_met(
                                            conn, player["id"], _hs_tid)
                                    except Exception:
                                        pass
                                _hs_h.hold_offer(sess, _hs_tid, _hs_verb,
                                                 winning_id, winner["name"],
                                                 amount=_aw_amount,
                                                 drawn_in=True)
                                # The floor is owed to her next; a standing
                                # claim of the lord's is not overwritten (the
                                # offer then waits its turns for her: the bid
                                # round floors a drawn-in soul's held offer,
                                # select_speaker's _offer_live).
                                if not owed_addressee_of(sess):
                                    set_owed_addressee(
                                        sess, {"cid": _hs_tid,
                                               "label": _hs_tnm})
                                    sess.invited_cid = _hs_tid
                                print(f"[{tag}] {winner['name']} offers "
                                      f"{_hs_tnm} (a bystander, drawn into "
                                      f"the talk) a {_hs_verb}: answered on "
                                      f"their own turn")
                        elif scene_acts and not full_brackets:
                            # W4-fix (A4/C1): a background scene speaker who
                            # offers a hold to a room bystander never settles
                            # it mechanically. Route her through the scene's
                            # own invite door (turn_invites -> _seat_invited:
                            # unfree_why + can_join) and hold the offer for her
                            # own turn; if she cannot join, _seat_invited pops
                            # the offer so it lapses cleanly.
                            if leave_room or end_parley_requested:
                                print(f"[{tag}] {winner['name']}'s {_hs_verb} "
                                      f"at {_hs_tnm} skipped: speaker is leaving")
                            else:
                                _lord_hs = getattr(sess, "player_id", None)
                                if not _lord_hs:
                                    try:
                                        import move_engine as _me_hs
                                        _lord_hs = _me_hs.player_id()
                                    except Exception:
                                        _lord_hs = None
                                if _hs_tid != _lord_hs:
                                    if _hs_tid not in turn_invites:
                                        turn_invites.append(_hs_tid)
                                    _hs_h.hold_offer(
                                        sess, _hs_tid, _hs_verb, winning_id,
                                        winner["name"], amount=_aw_amount,
                                        drawn_in=True)
                                    print(f"[{tag}] {winner['name']} offers "
                                          f"{_hs_tnm} (a scene bystander, asked "
                                          f"in) a {_hs_verb}: held for their own "
                                          f"turn if they join")
                        else:
                            _hs_ok = _ce_h.consent_mechanical(
                                conn, _hs_tid, winning_id, _hs_verb, _hs_now)
                            _st_h = _hs_h.settle(
                                conn, _hs_verb, winner, _hs_target, _hs_ok,
                                _hs_now, locations=m.character_locations,
                                player_id=(player or {}).get("id"),
                                sess=sess, rolled=sess.bed_rolled_with,
                                by="npc", tag=tag)
                            if _st_h.get("pose_engaged"):
                                turn_pose_engaged = _st_h["pose_engaged"]
                            if _st_h.get("done"):
                                # A romantic offer TAKEN at a bystander: seen.
                                _romantic_sights.append(
                                    (winning_id, _hs_tid, _hs_verb))
                            if _st_h["line"]:  # bf1107: no blank deed for an empty settle
                              turn_deeds.append(_hs_h.deed(
                                _st_h["who"], _st_h["line"], _st_h["style"]))
                            turn_contact = {
                                "verb": _hs_verb, "target": _hs_tnm,
                                "target_cid": _hs_tid, "violent": False,
                                "handshake": True,
                                "consented": bool(_st_h["done"]),
                                "reciprocal": _hs_verb in _ce_h.RECIPROCAL,
                                "refused": not _st_h["done"],
                                "line": _st_h["line"]}
                    except Exception as _hx:
                        print(f"[{tag}] handshake skipped: {_hx}")

            if turn_mood:
                # Through the gate, not the dict: moods have inertia now —
                # a [mood:x] within MOOD_HOLD_MIN of the last change is
                # ignored, so the opening pleasantry of a conversation
                # cannot erase the temper the hour earned.
                if not m.set_mood(winning_id, turn_mood,
                                  m._mood_now(conn)):
                    turn_mood = None
                    print(f"[{tag}] mood change held back (inertia)")
            # A LORD'S OR LADY'S WORD TO SOMEONE PRESENT (the `command` act).
            # Authority first (a lord's rank over the one bidden). A member
            # of the talk is ASKED — the charge is put to them on their next
            # turn through the order-proposal ask, and their order_response
            # settles it. A bystander is not in the talk to answer: the word
            # is recorded as a standing order, and the idle pump keeps it
            # through order_engine.obedience_decision.
            for _cmd in turn_commands:
                try:
                    if not _commander_outranks(conn, winning_id,
                                               _cmd["target_id"]):
                        _cmd.update(ok=False, note="no authority")
                        print(f"[{tag}] command refused: {winner['name']} "
                              f"has no authority over {_cmd.get('target')}")
                        continue
                    if _cmd["target_id"] in sess.members:
                        _put_command(conn, winner, _cmd)
                        _cmd["note"] = "put to them"
                        print(f"[{tag}] command put to {_cmd.get('target')}: "
                              f"{_cmd.get('do')}")
                    else:
                        _cmd["note"] = _enact_command(
                            m, conn, winner,
                            {"id": _cmd["target_id"],
                             "name": _cmd.get("target")},
                            _cmd, tag, player=player,
                            file_deed=_file_body_deed)
                except Exception as _cmx:
                    print(f"[{tag}] command skipped: {_cmx}")
            if full_brackets:
                print(f"[{tag}] bracket actions: {turn_actions}")
    except Exception as _dxe:
        print(f"[{tag}] bracket action channel skipped: {_dxe}")

    # THE REACH SETTLES HERE (composer epic M4; deed channel A2): an
    # offer was put to THIS soul — the player's, or another member's
    # held for their turn — and this turn is the answer. The answer
    # is the grammar's `reply_to_offer`, required whenever an offer
    # is pending. There is no checker and no second ask: a turn with
    # no reply (the json_object fallback that bracketed nothing) is a
    # DECLINE, logged. Either way the outcome's line narrates after
    # the words, so the player always sees an answer.
    # SAME-TURN ORDER (plans/intimate-poses.md, correction 7): an ACCEPTING
    # turn already settled ABOVE, ahead of its posture acts, so they ran
    # through the hold's bind table; only the other answers settle here.
    if _reach_here and not _reach_early and not _dying_turn:
        _settle_reach()

    # THE SPEAKER'S OWN BODY MOVES BY HER ACTS ALONE (deed channel contract, law 1:
    # prose never changes the world). The two nets that used to sit here - the
    # deterministic matcher (act_engine.try_prose_act on her *beats*) and the body
    # referee (classify_body, an LLM read of her speech) - turned an NPC's WORDS
    # into a posture and are REMOVED (2026-10-06, user decision). A soul sits,
    # stands, kneels, lies or warms herself only through a structured `pose` act
    # (or a bracket on the json_object fallback lane), never because her prose
    # said she did.

    # Facing the lone lord, a wrong-sexed CONTRACTION ("m'lady" to a
    # duke) is a token slip the sheet's lady-language keeps inducing —
    # corrected deterministically; "my lady"/"Lady Mabel" references to
    # whom they serve pass untouched (dialogue_actions.fix_misaddress).
    try:
        if player and player.get("gender") in ("Male", "Female") \
                and sess.members == {winning_id}:
            import dialogue_actions as _dax_fix
            _sp_fixed = _dax_fix.fix_misaddress(speech, player["gender"])
            _ac_fixed = _dax_fix.fix_misaddress(action, player["gender"])
            if _sp_fixed != speech or _ac_fixed != action:
                print(f"[{tag}] misaddress corrected for {winner['name']}")
            speech, action = _sp_fixed, _ac_fixed
    except Exception as _mfe:
        print(f"[{tag}] misaddress guard skipped: {_mfe}")

    # A *beat* is read by a NARRATOR, in the third person. Rule 1b has always
    # said so, but the `action` key's own schema line — the one place a model
    # reliably looks — says only "optional opening physical action" and repeats
    # none of it, so the channel drifts into the speaker's own voice mid-scene
    # and the player reads narration that has quietly become dialogue. Repaired
    # here, beside the other deterministic prose fix, on the SAME two fields.
    # Spoken words are never touched: a soul may perfectly well say "I am
    # afraid" and it must stay hers.
    try:
        import dialogue_actions as _dax_person
        _np_a, _np_s = _dax_person.fix_narration_person_all(
            action, speech, winner.get("name"), winner.get("gender"))
        if _np_a != action or _np_s != speech:
            print(f"[{tag}] narration put back in the third person for "
                  f"{winner['name']}")
        action, speech = _np_a, _np_s
    except Exception as _npe:
        print(f"[{tag}] narration-person guard skipped: {_npe}")

    # Rule 8c — an ACCEPTED movement order becomes a STANDING RECORD
    # (order_engine): the castle pass and the idle pump keep the word long
    # after this parley forgets it ("leave for an hour" used to mean three
    # minutes — the rota stood them straight back). Player-lane only:
    # authority rides the lord's presence; NPC<->NPC scenes have no lord
    # to obey.
    # A FOLLOW-BID IS NOT A MOVEMENT ORDER.
    #
    # FROM PLAY: met again in the chapel, told to follow — "the conversation
    # simply ended and she walked away". Rule 8c teaches a soul to record any
    # command that moves her feet, and "follow me" is exactly that shape, so
    # the model recorded it: do='leave' sets leave_room true (she exits the
    # parley and walks to a random adjoining room) and do='go' sends her to a
    # room ALONE. Either way the lord is left standing, having just asked her
    # to come WITH him.
    #
    # AN ORDER EXISTS ONLY WHEN A COMMAND TOKEN PUT IT (deed channel A3b).
    # The model's own `order` key was how rule 8c recorded a command it heard
    # in the lord's PROSE — prose changing the world. It now counts only as an
    # answer to the order actually put this turn (see THE ANSWER below); with
    # nothing put, it is dropped, and said so.
    if npc_order and not (order_proposal and player):
        print(f"[{tag}] model order key dropped — no command was put: "
              f"{npc_order}")
        npc_order = None
    # ...and only as an answer to THAT command (user 11-08: with another chip
    # put, a model `order` of do='address' fell through and stored the lord's
    # last spoken line as his form of address).
    if npc_order and order_proposal \
            and npc_order.get("do") != order_proposal.get("do"):
        print(f"[{tag}] model order key dropped — not the command put "
              f"({order_proposal.get('do')}): {npc_order}")
        npc_order = None

    # The rule now carves it out in words, but a rule is a request. This is
    # the guard, and it reads the ASK as well as her answer. The ask is the
    # command TOKEN now (follow_me), never the lord's words: the regex that
    # read "come with me" out of his prose is retired with the referee.
    _asked_to_follow = bool(order_proposal
                            and order_proposal.get("do") == "follow")
    if npc_order and npc_order.get("do") in ("leave", "go") \
            and (turn_follow is True or _asked_to_follow):
        print(f"[{tag}] '{npc_order.get('do')}' order dropped: she agreed to "
              f"FOLLOW, and following is not being sent away")
        npc_order = None
        leave_room = False

    # THE ANSWER TO A WORD PUT TO THEM (rule 8f).
    #
    # This is the whole point of the pre-pass. The intent lives in the
    # PLAYER'S line, so it can be read before this soul speaks and put to them
    # as a decision they must take — which means the answer can no longer be
    # forgotten the way a bare `order` key was, and a refusal is a real
    # answer rather than an omission that looks identical to one.
    #
    # An `accept` OVERRIDES whatever the model put in its own `order` key: it
    # answered the charge we named, and the charge is already resolved against
    # the world. Silence falls through to everything that used to run.
    _ord_resp = (npc_will or {}).get("order_response")
    # SILENCE WITH THE SAME KEY IS A YES. With no order_response, a model that
    # wrote the very charge that was put into its own `order` key has taken
    # it — but the charge carried out is the PROPOSAL's, resolved to ids,
    # never the model's echo of the words.
    if order_proposal and player and not _ord_resp and npc_order \
            and npc_order.get("do") == order_proposal.get("do"):
        _ord_resp = "accept"
    # Pre-resolved place of an accepted go/leave (A3b): the dispatch below
    # walks to THIS id instead of re-resolving a name.
    _pre_place_id = None
    _pre_place_name = None
    # Set only when the charge PUT is accepted and becomes the order below.
    _order_from_chip = False
    if order_proposal and player:
        if _ord_resp == "accept" and order_proposal["do"] == "follow":
            # FOLLOW IS NOT A STANDING ORDER, and the dispatch below has no
            # arm for it — it would fall to the go/leave else and try to
            # resolve a place that was never named. Coming along with someone
            # is the follow lane's business ([follow], the `follow` act,
            # idle_engine._begin_follow), so hand it there.
            turn_follow = True
            print(f"[{tag}] {winner['name']} ACCEPTS: follow")
        elif _ord_resp == "accept" and order_proposal["do"] == "fetch_order":
            # FETCH MY ORDER (Q1, 2026-11-14): a household servant takes the road to the shop
            # for the lord's order. The same shape as go_home: no standing order and no room to
            # walk to - the errand journey (db/errand_journey, another builder's module) owns his
            # feet and moves the coin ONLY here, on his own accept, never when the chip is armed.
            # Refused at settle if a shut door stands between them or dispatch returns not ok
            # (coin spent meanwhile, order collected, servant ineligible), with narration in
            # `turn_deeds` (never silent, never a toast) and any walking hold left intact.
            if npc_order and npc_order.get("do") == "fetch_order":
                npc_order = None
            print(f"[{tag}] {winner['name']} ACCEPTS: fetch the order "
                  f"{order_proposal.get('order_id') or '?'}")
            _drec_fo = dict(getattr(m, "door_parley", None) or {})
            if (_drec_fo.get("cid") == winning_id
                    and _drec_fo.get("from_room") and _drec_fo.get("room")
                    and callable(getattr(m, "_door_parley_sync", None))):
                try:
                    _drec_fo = dict(m._door_parley_sync(conn) or {})
                except Exception:
                    pass
            _door_shut_fo = bool(
                _drec_fo.get("cid") == winning_id
                and (not _drec_fo.get("door_open")
                     or (isinstance(turn_door_act, dict)
                         and turn_door_act.get("state") in ("closed", "locked", "bolted"))))
            _bout_fo = bool(_reach_here and (reach or {}).get("verb") == "arm_wrestle"
                            and turn_reply == "accept")
            _had_arm_fo = False
            if _door_shut_fo:
                _fo_res = {"ok": False, "reason": "door_shut"}
            elif _bout_fo:
                _fo_res = {"ok": False, "reason": "arm_wrestle"}
            else:
                try:
                    from db import idle_engine as _ie_fo
                    _had_arm_fo = (_ie_fo.walking_holds_of(winning_id).get(
                        (player or {}).get("id")) == "arm")
                except Exception:
                    _had_arm_fo = False
                try:
                    from db import errand_journey as _ej_o
                    _fo_res = _ej_o.order_errand_accepted(
                        conn, player["id"], winning_id, order_proposal.get("order_id"))
                except Exception as _fo_ex:
                    print(f"[{tag}] fetch-order errand skipped: {_fo_ex}")
                    _fo_res = {"ok": False, "reason": "error"}
            if _fo_res.get("ok"):
                try:
                    from db import drama_engine as _de_fo
                    _fo_deed, _fo_broken = (None, None)
                    if _hold_with_lord(winning_id, player.get("id")):
                        _fo_deed, _fo_broken = _let_go_of_lord(
                            conn, winner, player, _de_fo.now_abs(conn), tag,
                            "he is going on the lord's errand",
                            rolled=getattr(sess, "bed_rolled_with", None))
                    elif _had_arm_fo:
                        from db import contact_engine as _ce_fo
                        from db import handshake as _hs_fo2
                        _wnm_fo = winner.get("name") or "Someone"
                        _pnm_fo = player.get("name") or "the lord"
                        _fo_deed = _hs_fo2.deed(
                            winning_id,
                            _ce_fo.deed_line("arm", _wnm_fo, _pnm_fo, "released"),
                            "done")
                        _fo_broken = {"verb": "arm",
                                      "partners": [winning_id, player["id"]],
                                      "why": "released", "nature": "tender"}
                    if _fo_deed:
                        _file_body_deed(_fo_deed)
                        turn_pose_broken = _fo_broken
                except Exception as _fox:
                    print(f"[{tag}] fetch-order let-go skipped: {_fox}")
                turn_follow = None
                turn_lead = False
                leave_room = True
                errand_exit = True
                if sess and winning_id in sess.members:
                    sess.members.discard(winning_id)
            else:
                _fo_why = str(_fo_res.get("reason") or "error")
                print(f"[{tag}] fetch-order not begun: {_fo_why}")
                try:
                    from db import handshake as _hs_fo
                    _fo_nm = winner.get("name") or "They"
                    if _fo_why == "door_shut":
                        _fo_line = "*The door stands shut between you; no hand passes through the wood.*"
                    elif _fo_why == "your purse cannot meet it":
                        _fo_line = f"*{_fo_nm} would go on the errand, but your purse cannot meet what is owed.*"
                    elif _fo_why == "a servant is already fetching that order":
                        _fo_line = f"*{_fo_nm} would go on the errand, but a servant is already on the road for that order.*"
                    elif _fo_why in ("that order is no longer waiting at the shop",
                                     "you have no such order"):
                        _fo_line = f"*{_fo_nm} would go on the errand, but that order is no longer waiting at the shop.*"
                    elif _fo_why in ("no counter there", "the shop is gone"):
                        _fo_line = f"*{_fo_nm} would go on the errand, but the shop is no longer there.*"
                    elif _fo_why == "arm_wrestle":
                        _fo_line = f"*{_fo_nm} cannot set out on the errand while the bout holds here.*"
                    else:
                        _fo_line = f"*{_fo_nm} would go on the errand, but cannot be sent now.*"
                    turn_deeds.append(_hs_fo.deed(
                        (player or {}).get("id") or winning_id, _fo_line, "declined"))
                except Exception as _fodx:
                    print(f"[{tag}] fetch-order refusal deed skipped: {_fodx}")
        elif _ord_resp == "accept" and order_proposal["do"] == "go_home":
            # GO HOME (Living Towns): no standing order and no room to walk
            # to - the road home owns her feet (ride_home: a home_ride, or
            # her own house at once when the road is an hour or less), her
            # tail on the lord ends and she leaves his company. She takes
            # her leave of the talk as an errand-goer does: no exit walk,
            # no idle boost on top of the ride.
            if npc_order and npc_order.get("do") == "go_home":
                npc_order = None
            print(f"[{tag}] {winner['name']} ACCEPTS: go home to "
                  f"{order_proposal.get('place_name') or '?'}")
            try:
                if _hold_with_lord(winning_id, player.get("id")):
                    from db import drama_engine as _de_gh
                    _gh_deed, _gh_broken = _let_go_of_lord(
                        conn, winner, player, _de_gh.now_abs(conn), tag,
                        "she is going home",
                        rolled=getattr(sess, "bed_rolled_with", None))
                    if _gh_deed:
                        _file_body_deed(_gh_deed)
                        turn_pose_broken = _gh_broken
            except Exception as _ghx:
                print(f"[{tag}] go-home let-go skipped: {_ghx}")
            from db import ride_home as _rh_o
            _gh_res = _rh_o.order_home_accepted(conn, winning_id)
            if _gh_res.get("ok"):
                turn_follow = None
                turn_lead = False
                leave_room = True
                errand_exit = True
                if sess and winning_id in sess.members:
                    sess.members.discard(winning_id)
        elif _ord_resp == "accept":
            npc_order = {"do": order_proposal["do"],
                         "who": order_proposal.get("who"),
                         "place": order_proposal.get("place"),
                         "minutes": order_proposal.get("minutes")}
            # Pre-resolved: the dispatch below re-resolves from these words
            # and will land on the same soul/room, but carrying the cids means
            # a name the resolver only found via the player's raw line cannot
            # be lost between the asking and the doing.
            _pre_who_cid = order_proposal.get("who_cid")
            _pre_who_name = order_proposal.get("who_name")
            _pre_place_id = order_proposal.get("place_id")
            _pre_place_name = order_proposal.get("place_name")
            _order_from_chip = True
            print(f"[{tag}] {winner['name']} ACCEPTS: {npc_order['do']} "
                  f"{_pre_who_name or order_proposal.get('place_name') or ''}".rstrip())
        elif _ord_resp == "refuse":
            # They said no. The words carry it; nothing moves. Their own
            # `order` key cannot smuggle the same charge back in.
            if npc_order and npc_order.get("do") == order_proposal["do"]:
                npc_order = None
            print(f"[{tag}] {winner['name']} REFUSES: {order_proposal['do']}")
        elif _ord_resp == "defer":
            # "Shall I, m'lord?" — neither taken nor refused. This is what the
            # `_has_question` regex (removed 2026-10-06, with the push-back
            # prose net after a started errand) used to approximate by looking
            # for a '?' in the reply; asked plainly, it does not need guessing.
            if npc_order and npc_order.get("do") == order_proposal["do"]:
                npc_order = None
            turn_lead = False
            print(f"[{tag}] {winner['name']} DEFERS: {order_proposal['do']}")
    # ...AND ONLY THE CHARGE THAT WAS PUT. A model `order` naming some OTHER
    # charge than the one on the table (a fetch put, a "go" written back) is
    # the prose lane by another door: it never reaches the dispatch.
    if npc_order and not _order_from_chip:
        print(f"[{tag}] model order key dropped — not the charge that was "
              f"put: {npc_order}")
        npc_order = None

    # THE ANSWER TO ANOTHER SOUL'S COMMAND (Epic A, the `command` act). Put
    # to this member above, settled HERE, with the COMMANDER's authority —
    # the dispatch below records the lord's. Her own `order` key cannot
    # re-record the same charge under the lord's name.
    if npc_put_order:
        if npc_order and npc_order.get("do") == npc_put_order.get("do"):
            npc_order = None
        if _ord_resp == "accept":
            try:
                _st_pc = _enact_command(
                    m, conn, {"id": npc_put_order.get("by_cid"),
                              "name": npc_put_order.get("by_name")},
                    winner, npc_put_order, tag, player=player,
                    file_deed=_file_body_deed)
                if npc_put_order.get("do") == "leave" \
                        and not npc_put_order.get("place_id") \
                        and _st_pc == "ordered":
                    leave_room = True
                print(f"[{tag}] {winner['name']} ACCEPTS "
                      f"{npc_put_order.get('by_name')}'s word: "
                      f"{npc_put_order.get('do')} ({_st_pc})")
            except Exception as _pcx:
                print(f"[{tag}] put command skipped: {_pcx}")
        else:
            print(f"[{tag}] {winner['name']} "
                  f"{(_ord_resp or 'says nothing to').upper()} "
                  f"{npc_put_order.get('by_name')}'s word: "
                  f"{npc_put_order.get('do')}")

    # THE SPOKEN-FETCH SNIFFER IS RETIRED (deed channel A3). It read "fetch
    # Sarra" / "bring the steward" out of the lord's line AND the soul's own
    # speech with a regex and synthesized an errand from whatever name it
    # caught — prose changing the world, and a quarry chosen by word overlap.
    # A fetch is a command token now ({do: fetch, who_cid}), put to the soul
    # above and answered through order_response like every other order.

    if npc_order and player:
        try:
            from db import order_engine as _oe
            from db import idle_engine as _ie_o
            from db import drama_engine as _de_o
            _now_o = _de_o.now_abs(conn)
            _room_o = m.character_locations.get(winning_id)
            _fort_o = _ie_o.fort_of_room(conn, _room_o)
            if npc_order.get("do") == "release":
                # "As you were" — the standing order dies, the soul's
                # hours are their own again.
                _oe.clear(conn, winning_id)
                print(f"[{tag}] order released: {winner['name']}")
            elif npc_order.get("do") == "fetch" or (npc_order.get("who") and npc_order.get("do") in ("go", "leave")):
                # A SPOKEN fetch rides the same errand engine as the
                # right-click ("asking him in parley did nothing" — live
                # play): resolve the name, start the hunt, and walk the
                # fetcher out of the parley so the search owns their feet.
                from db import errand_engine as _ee_o
                _fetch_cmd = True
                # THE LORD'S OWN PAGE IS ASKED, NOT GUESSED AT.
                #
                # Resolving a spoken name is a guess by construction — "fetch
                # her", an office nobody holds, two Ediths under one roof — and
                # a wrong guess is worse than none: the page bows, walks out,
                # and comes back with the wrong soul or nobody. When the fetcher
                # is the player's OWN page, the client is told to open the SAME
                # picker the right-click on him opens, and the player names the
                # quarry in one click. It posts to /api/errand/fetch exactly as
                # the right-click does — one lane, one function, no ambiguity.
                # Anyone else's servant still resolves as before.
                _my_page = None
                try:
                    from db.household_generator import page_of as _page_of_f
                    _my_page = _page_of_f(conn, player["id"])
                except Exception as _pfx:
                    print(f"[{tag}] page lookup skipped: {_pfx}")

                _target_who = str(npc_order.get("who") or "").strip()
                if _pre_who_cid:
                    # Already resolved when the charge was PUT to them, off
                    # the player's own line. Re-resolving from the model's
                    # echo can only lose ground.
                    _t_cid, _t_name = _pre_who_cid, _pre_who_name
                else:
                    _t_cid, _t_name = _oe.resolve_person(
                        conn, _target_who, _fort_o, speaker_cid=player["id"])

                # (The fallback that re-resolved the quarry out of the lord's
                # raw line is retired with the prose lanes, deed channel A3:
                # a fetch arrives as a command token with its who_cid.)

                # 1. If target resolves unambiguously to a character, start the fetch errand directly!
                if _t_cid and _t_cid != winning_id \
                        and _t_cid != player["id"] \
                        and not _ee_o.page_engaged(winning_id, ignore_parley=True):
                    _rec_f = _ee_o.start_fetch(
                        conn, _fort_o, winning_id, winner["name"],
                        player["id"], player["name"], _t_cid, _t_name,
                        m.character_locations,
                        _de_o._load_roster(conn, _fort_o), player["id"],
                        [], _now_o)
                    print(f"[{tag}] spoken fetch: {winner['name']} -> "
                          f"{_t_name} ({'ok' if _rec_f else 'refused'})")
                    if _rec_f:
                        # chip-audit leftover: the arm she let go of is said.
                        try:
                            _rel_f = _ee_o.released_arm_deed(conn, _rec_f)
                            if _rel_f:
                                _file_body_deed(_rel_f)
                        except Exception as _rfx:
                            print(f"[{tag}] fetch release line skipped: {_rfx}")
                        _t_loc = m.character_locations.get(_t_cid)
                        _p_loc = m.character_locations.get(winning_id)
                        # THE PUSH-BACK PROSE NET IS REMOVED (2026-10-06, user
                        # decision; deed channel contract law 1: prose never
                        # changes the world). It read the page's own SPEECH for
                        # a "?" or "perhaps / shall I / would you / instead" and,
                        # finding one, kept her sitting in the parley although
                        # the errand had begun - a word deciding whether her
                        # feet move. The channel for "not yet - I ask first" is
                        # the typed `order_response` key: "defer" (settled above
                        # - it drops the charge, nothing is started), as the
                        # note at rule 8f says. An `accept` is an accept: the
                        # errand owns her feet and she takes her leave.
                        if _t_loc and _p_loc and _t_loc == _p_loc:
                            leave_room = False
                            errand_exit = False
                            turn_lead = False
                            fetch_prompt = None
                            print(f"[{tag}] target {_t_name} is in room — page stays")
                        else:
                            leave_room = True   # they take their leave to search the keep
                            errand_exit = True
                            turn_lead = False
                            fetch_prompt = None
                            if sess and winning_id in sess.members:
                                sess.members.discard(winning_id)
                # 2. If target didn't resolve or was vague, but speaker is a page/servant, ask via dropdown picker!
                elif (_my_page and _my_page == winning_id) \
                        or "Page" in (winner.get("roles") or []) \
                        or winner.get("serves_cid") == player["id"]:
                    fetch_prompt = {
                        "cid": winning_id, "name": winner["name"],
                        "who": _target_who}
                    turn_lead = False
                    leave_room = False  # Page STAYS until player picks in the dropdown!
                    errand_exit = False
                    print(f"[{tag}] spoken fetch -> picker: {winner['name']} "
                          f"asked for {fetch_prompt['who']!r}")
                # 3. Otherwise unresolved
                else:
                    _who_f = _target_who
                    turn_lead = False
                    print(f"[{tag}] spoken fetch unresolved: {_who_f!r}")
                    try:
                        from db import idle_engine as _ie_f
                        _ie_f._write_plan_note(
                            conn, winning_id,
                            (f"I was bid fetch {_who_f or 'someone'}, and "
                             "I know no one of that name or office in this "
                             "house — I must say so plainly."),
                            _now_o, kind="status")
                    except Exception as _fnx:
                        print(f"[{tag}] fetch note skipped: {_fnx}")
            elif npc_order.get("do") == "address":
                # UNREACHABLE since 11-08: the `address` chip is settled in
                # main.py (_deed_chips, do == "address") and never becomes an
                # order_proposal, so npc_order is never "address" here.
                # "Call me by my name" — the wish is the player's OWN
                # spoken line, stored verbatim (never the model's echo),
                # so nuance like "when we are alone" survives. The style
                # line and the ADDRESS CHECK tail quote it back each turn.
                from db import address_pref as _ap
                _wish_line = ""
                try:
                    _pname = player.get("name") or ""
                    for _sp_a, _tx_a in reversed(sess.history):
                        if _sp_a == _pname:
                            _wish_line = _tx_a
                            break
                except Exception:
                    _wish_line = ""
                if not _wish_line:
                    _wish_line = source_text or ""
                _wish_line = re.sub(r"\*[^*\n]*\*", " ", _wish_line).strip()
                if _ap.is_restore_line(_wish_line):
                    # The proper style is the default — restoring it is a
                    # clear, not a wish to carry around.
                    _ap.clear_wish(conn, winning_id)
                    print(f"[{tag}] address wish cleared: {winner['name']}")
                elif _wish_line:
                    _ap.set_wish(conn, winning_id, _wish_line,
                                 player["id"], _now_o)
                    print(f"[{tag}] address wish: {winner['name']} <- "
                          f"{_wish_line!r}")
            else:
                _kind = "avoid" if npc_order.get("do") == "leave" else "goto"
                if _pre_place_id:
                    # The command token named the room by id (A3b): targets
                    # are ids, never words, so nothing is re-resolved here.
                    _rid, _rname = _pre_place_id, _pre_place_name
                else:
                    _rid, _rname = _oe.resolve_place(
                        conn, npc_order.get("place"), _room_o, _fort_o,
                        speaker_cid=player["id"])
                if _rid:
                    _rec = _oe.give_order(
                        conn, winning_id, _kind, _rid, _rname,
                        npc_order.get("minutes"), _now_o,
                        by_cid=player["id"])
                    print(f"[{tag}] standing order: {winner['name']} "
                          f"{_kind} {_rname!r} until "
                          f"{_rec['until'] if _rec else '?'}")
                    if ((_kind == "avoid" and _rid == _room_o)
                            or (_kind == "goto" and _rid != _room_o)) \
                            and not leave_room:
                        # The mouth accepted "leave this room" but the
                        # JSON left leave_room false — the order walks
                        # them out anyway (rule 8c's own fine print).
                        leave_room = True
                    try:
                        from db.household_generator import page_of as _page_of_sync
                        if player and winning_id == _page_of_sync(conn, player["id"]):
                            from db import valet_engine as _ve_sync
                            _vplace = str(npc_order.get("place") or "").strip().lower()
                            _vwhere = "without" if (_vplace in ("outside", "without", "without the door", "outside the door", "out") or npc_order.get("do") == "leave") else "here"
                            _vblob = _ve_sync._load(conn)
                            _vblob["dismissed_until"] = 0
                            _vtarget_room = _rid if (_rid and _rid != _room_o) else _rid or _room_o
                            _vblob["wait"] = {"room": _vtarget_room, "where": _vwhere, "until": _ve_sync._next_morning(_now_o)}
                            _ve_sync._save(conn, _vblob)
                            # ONE STEP OUT OF THE DOOR IS NOT A LEAP ACROSS
                            # THE KEEP.
                            #
                            # This relocation was written for "wait without
                            # the door": the valet takes a single step into
                            # the adjoining room, and there is no walk there
                            # worth simulating. Applied to a GOTO it put the
                            # page inside the destination the instant he
                            # agreed to it — so when the lord asked to be LED
                            # to the garderobe, Miles was already standing in
                            # the garderobe before he finished his sentence.
                            #
                            # Everything downstream then asks the same
                            # question — "is the destination anywhere other
                            # than where he stands?" — and got NO. The lord's
                            # remembered request was discarded as already
                            # satisfied, the lead lane had no
                            # destination to offer, and no consent chip was
                            # ever shown. The log said only "valet wait state
                            # synced for page Miles Marsh (here)".
                            #
                            # The order itself is recorded either way, above.
                            # Feet with somewhere to walk should walk.
                            # ...unless he is locked in where he stands (the
                            # door law): then he cannot step out at all, and
                            # waits where he is — the wait is still on record.
                            _v_shut = False
                            if _vwhere == "without":
                                try:
                                    from db import door_locks as _dl_v
                                    _v_here = m.character_locations.get(winning_id)
                                    _v_shut = bool(
                                        _v_here and _v_here != _vtarget_room
                                        and _dl_v.shut_in(
                                            conn, winning_id, _v_here, _now_o,
                                            m.character_locations))
                                except Exception as _vsx:
                                    print(f"[{tag}] valet shut-in check skipped: {_vsx}")
                            if _vwhere == "without" and not _v_shut:
                                # One step through the door the lord opened, to stand outside it.
                                from db import idle_engine as _ie_vs
                                _ie_vs._set_room(conn, m.character_locations,
                                                 winning_id, _vtarget_room)
                            print(f"[{tag}] valet wait state synced for page {winner['name']} ({_vwhere})")
                    except Exception as _vse:
                        print(f"[{tag}] valet state sync skipped: {_vse}")
                else:
                    print(f"[{tag}] order place unresolved: "
                          f"{npc_order.get('place')!r}")
        except Exception as _oex:
            print(f"[{tag}] standing order skipped: {_oex}")

    # The deterministic RESTORE net under rule 8c's address lane (a regex
    # that cleared a standing wish whenever the lord's line read "call me
    # m'lord again") is retired with the other prose listeners (deed channel
    # A3): prose never changes the world. A command token {do: address}
    # sets or clears the wish, by the endpoint, on the soul it names.

    # A chosen posture is REMEMBERED for the scene: next turn's prompt says
    # "you are seated" instead of letting the schedule's word win back.
    # Walking out stands them up again.
    try:
        if leave_room:
            sess.stances.pop(winning_id, None)
            sess.poses.pop(winning_id, None)  # walking out stands them up
        elif turn_pose is not None:
            # A FURNITURE ACT OUTRANKS ANY STANCE. The stance masks the book
            # in the body lines (db/body_truth), so a stale [approach] kept
            # a soul who had since sat down "standing by you" in her own
            # prompt while her wisp sat. The act lane already clears it; this
            # also stops a same-turn move_to from writing a fresh one over
            # the seat she just took. Both maps: the conversation's own and
            # the player-parley globals (the fallback the prompt reads when
            # no session is passed).
            sess.stances.pop(winning_id, None)
            try:
                m.parley_stances.pop(winning_id, None)
            except Exception:
                pass
        elif move_to and move_to != "none" \
                and move_to in posture.MOVE_STANCES:
            sess.stances[winning_id] = move_to
            # ANY walk ends a placement (db/bind_gate.place): the hearth, the
            # window and the board as well as the approach and the door.
            try:
                from db import pose_book as _pb_pl
                _pb_pl.clear_placement(conn, winning_id)
                # ...and whoever stood before HER is no longer before her:
                # she has walked off (to the window, the hearth, a seat, the
                # door). Left standing, his body line still read "standing
                # before her" and `approach` at her was withheld from him.
                _pb_pl.clear_placements_to(conn, winning_id)
            except Exception as _plx:
                print(f"[{tag}] placement clear skipped: {_plx}")
            # [approach] / [withdraw to the door] take her OFF her seat — the
            # client already releases her station for both. The book must
            # agree, or the room read (and the next prompt, once the stance
            # is gone) put her straight back on it; and her acted pose must
            # go, or the body line said "seated on the bench" over a soul
            # standing at your elbow.
            if posture.MOVE_STANCES.get(move_to) == "stand":
                sess.poses.pop(winning_id, None)
                try:
                    from db import pose_book as _pb_st
                    from db import drama_engine as _de_st
                    _pb_st.hold_floor(
                        conn, winning_id,
                        m.character_locations.get(winning_id), "stand",
                        _de_st.now_abs(conn), src="bracket")
                except Exception as _hfx:
                    print(f"[{tag}] floor hold skipped: {_hfx}")
            # AN APPROACH ENDS BEFORE THEM (grounding, 2026-11-10). The step
            # recorded nothing, so her next prompt never said she now stood
            # before him, the menu offered the step again, and a small model
            # crossed to a lord already at her elbow twice in two minutes.
            # It now ends in the very placement `place` front writes
            # (pose_book.set_place + set_facing, as bind_gate.place does for
            # a standing front) - on the fresh floor hold just taken above,
            # so the walk-off clear before it still ends any OLD placement.
            # Written directly, not through bind_gate.place: an approach
            # takes on none of its hold rules (a shift, a hold ended). Not
            # while held (a hold and a placement are never both on one body),
            # not at a body lying where she does not (place's own refusal),
            # and only while they share the room.
            if move_to == "approach" and _approach_tid and not leave_room:
                _place_approach(m, conn, sess, tag, winner, winning_id,
                                _approach_tid, player)
        elif (turn_contact and not turn_contact.get("barred")
              and not turn_contact.get("refused")
              and turn_contact.get("target_cid")
              and not leave_room and turn_pose is None
              and move_to in (None, "none")):
            _place_approach(m, conn, sess, tag, winner, winning_id,
                            turn_contact["target_cid"], player,
                            stand_first=True, only_if_far=True)
    except Exception as _pse:
        print(f"[{tag}] stance record skipped: {_pse}")

    # LINGERING BY THE EXIT IS A DEPARTURE THAT HAS NOT HAPPENED YET.
    # move_to='door' walks the body onto the threshold, and nothing ever
    # moved it on — the doorway is where souls were found standing long
    # after the talk ended. Note it here; main.release_door_lingerers gives
    # them somewhere to be when the parley closes. Walking out clears it:
    # they are already gone.
    try:
        _lingerers = getattr(m, "parley_door_lingerers", None)
        if _lingerers is not None and player:
            if move_to == "door" and not leave_room:
                _lingerers.add(winning_id)
            else:
                _lingerers.discard(winning_id)
    except Exception as _dle:
        print(f"[{tag}] door lingering not noted: {_dle}")

    # Whisper is a STICKY toggle: the [whisper]/[whisper off] bracket (the
    # json_object fallback lane) wins, else the `voice` key / JSON boolean
    # (main.run_dialogue_generation hands it over as `npc_whisper`).
    #
    # THE PROSE WHISPER SNIFFER IS REMOVED (2026-10-06, user decision; deed
    # channel contract law 1: prose never changes the world). It read a
    # whisper out of the *beats* ("lowers her voice", "murmurs") when neither
    # channel spoke. A narrated whisper is flavour now; the channel that
    # lowers a voice is the `voice` key ("whisper" / "normal", sticky, stated
    # in the prompt each turn).
    _want_w = turn_whisper if turn_whisper is not None else npc_whisper
    if _want_w is True and not getattr(sess, "formal", False) and not getattr(sess, "across_door", None):
        from db import body_truth as _bt_wp
        _locs_w = getattr(m, "character_locations", None) or {}
        _t_wp = list(getattr(sess, "members", ()) or ()) + ([player["id"]] if player and player.get("id") else [])
        if not _bt_wp.ensure_whisper_proximity(conn, _locs_w.get(winning_id), winning_id, _t_wp, sess=sess, locations=_locs_w):
            _want_w = False
    if _want_w is not None:
        sess.set_voice(winning_id, _want_w) if hasattr(sess, "set_voice") else setattr(sess, "whispering", _want_w)

    _will = npc_will or {}

    # HER NOTE IS BUFFERED, NOT WRITTEN.
    #
    # mem_plan_<cid> is ONE node rewritten in place, and a parley runs many
    # turns — writing per turn would have her overwrite her own aim four times
    # in one conversation and keep only the last shrug. The close settles it
    # once, the way SPOKE_WITH minutes are banked on the session and settled
    # at the close.
    if _will.get("note_to_self") and not _dying_turn:
        try:
            # KEYED BY AUTHOR. Buffering a bare string meant the close had to
            # GUESS whose plan it was — and it guessed off a set, so in a
            # scene with two NPCs (or any NPC<->NPC scene, where player_id is
            # None and the filter excludes nobody) one soul's private aim was
            # written into the other's mem_plan_ node, and read back to her
            # next parley as her own words.
            _buf = dict(getattr(sess, "pending_note", None) or {})
            _buf[winning_id] = str(_will["note_to_self"]).strip()[:400]
            sess.pending_note = _buf
        except Exception:
            pass

    # THE DIVISION (rule 8e) — A VOTE IS A JSON KEY, NEVER A BRACKET.
    #
    # The small model under-emits brackets; that is a documented weakness of it,
    # and it is why standing orders ride the `order` key rather than [order ...].
    # A dropped bracket costs a gesture. A dropped VOTE costs the decision the
    # whole sitting was called to make, and nothing downstream could tell the
    # difference between "he abstained" and "the model forgot".
    #
    # ...AND IT IS NOW GUARDED ON THE DIVISION ACTUALLY BEING CALLED, not on a
    # motion merely standing. `formal_motion()` is true for the whole of a
    # debate, which is why a table used to be half-voted before anyone put the
    # question. `voting_open()` is true only inside the division itself, which
    # is a phase no dialogue turn runs in — so this is a belt-and-braces catch
    # for a stray declaration rather than a lane anything travels.
    #
    # The prompt no longer asks for the key at all (see the motion block in
    # main.py). A model that volunteers one anyway is telling us it wants to
    # vote out of turn, and the honest answer is to log it and drop it.
    if _will.get("vote") and getattr(sess, "formal", False):
        try:
            import parley_session as _ps_v
            _v = _will.get("vote")
            if isinstance(_v, str):
                _v = {"cast": _v}
            _cast = str((_v or {}).get("cast") or "").strip().lower()
            if _cast not in ("for", "against", "abstain"):
                pass
            elif _ps_v.voting_open():
                sess.votes[winning_id] = _cast
                _why = str((_v or {}).get("why") or "").strip()[:120]
                print(f"[council] {winner['name']} votes {_cast}"
                      + (f" — {_why}" if _why else ""))
            else:
                print(f"[council] {winner['name']} declared '{_cast}' mid-debate"
                      f" — not counted; the chair has not called the division")
        except Exception as _vex:
            print(f"[council] vote not recorded: {_vex}")

    # PROPOSE_LEAD (cases C5b): a councillor urging one of the courses open on the matter. Validated
    # against the courses the table really has NOW (the same list the prompt offered); an id that is
    # not among them is dropped - never a failed turn. Urging settles nothing: it only becomes the
    # lord's chip, and only his decree carries it.
    if _will.get("propose_lead") and getattr(sess, "formal", False) and player is not None:
        try:
            from db import deed_menu as _dm_pl
            _pl_ctx = m._council_active_matter_context(conn, pid=player.get("id"))
            # the same predicate the prompt and the schema used (formal council, matter
            # discussion only, the speaker seated, >= 2 courses)
            _pl_n = len([c for c in (_pl_ctx.get("matter_choices") or ())
                         if c.get("id") and c.get("spec")])
            turn_lead_offer = (_dm_pl.lead_offer(
                _will.get("propose_lead"), _pl_ctx, winning_id, winner.get("name"))
                if _dm_pl.lead_open(winning_id, _pl_n) else None)
            if turn_lead_offer is None:
                print(f"[council] {winner.get('name')} urged an unknown course "
                      f"{_will.get('propose_lead')!r} - dropped")
        except Exception as _plx:
            print(f"[council] propose_lead dropped: {_plx}")

    if _will.get("lean") in ("for", "against") and getattr(sess, "formal", False) and not sess.whispering:
        try:
            from db import deed_menu as _dm_ln
            _ln_mid = _dm_ln.council_lean_matter(winning_id)
            if _ln_mid:
                if player is not None and hasattr(m, "_council_active_matter_context"):
                    _ln_mid = m._council_active_matter_context(conn, pid=player.get("id")).get("matter_id") or _ln_mid
                _psess.set_expressed_lean(_ln_mid, winning_id, _will["lean"], " ".join(str(speech or "").split())[:160])
        except Exception as _lnx:
            print(f"[council] lean not recorded: {_lnx}")

    # TESTIFY (cases C5c): the id a soul chose to answer a topic question. Valid only if it is one
    # the menu OFFERED this turn (the same list the prompt and the schema used); an id that is not
    # is dropped with a log line - never a failed turn. A valid one is recorded as a `testified`
    # deed (the lord and the souls in earshot hold it) and rides out as the turn's `testimony`.
    if _will.get("testify") and player is not None:
        try:
            from db import testimony as _ty
            _ty_menu = (((_will.get("deeds") or {}).get("menu") or {})
                        if isinstance(_will.get("deeds"), dict) else {})
            _ty_blk = _ty_menu.get("testimony") or {}
            _ty_opt = _ty.pick_option(_ty_blk, _will.get("testify"))
            if _ty_opt is None:
                print(f"[testimony] {winner.get('name')} chose {_will.get('testify')!r} - "
                      f"not offered, dropped")
            else:
                from db import justice_engine as _je_ty
                _ty_case = _je_ty.case_of(conn, _ty_blk.get("case_id") or "")
                if _ty_case:
                    # EARSHOT = the turn's real hearers (as the speech / tell listeners): aloud, all in
                    # earshot; whispered, the circle - minus a shut-door partner
                    _ty_whisp = bool(sess.whispering or (player_whisper_gate and sess.player_whispering))
                    _ty_ears = {c["id"] for c in all_chars
                                if not _ty_whisp or c["id"] in sess.members or c["id"] == sess.player_id}
                    _ty_ears.add(player.get("id"))
                    try:
                        _ty_dr = dict(getattr(m, "door_parley", None) or {})
                    except Exception:
                        _ty_dr = {}
                    if _ty_whisp and _ty_dr.get("cid") and not _ty_dr.get("door_open"):
                        _ty_ears.discard(_ty_dr["cid"])
                    _ty.record(conn, winning_id, _ty_case, _ty_blk.get("topic") or "", _ty_opt,
                               ears=_ty_ears, at_court=not _ty_whisp)   # C5i: said aloud at a court sitting, the hall hears it (court_hall scopes it)
                    turn_testimony = _ty.payload(
                        conn, winning_id, _ty_case, _ty_blk.get("topic") or "", _ty_opt,
                        by_name=m.masked_turn_name(player.get("id"), winning_id,
                                                   winner.get("name") or "", winner.get("roles")),
                        lord=player.get("id") or "")
        except Exception as _tyx:
            print(f"[testimony] testify dropped: {_tyx}")
    elif _will.get("testify") and player is None and getattr(sess, "question_ctx", None):
        # CASES C7b: an NPC questioning scene (npc_scene tone "question"): the soul asked answers from the
        # same menu; the answer is recorded as a `testified` deed with the INVESTIGATOR as hearer (and the
        # lord when he is by - npc_scene stamps `ears`), then lands on the officer's board.
        try:
            from db import testimony as _ty
            from db import justice_engine as _je_tq
            from db import officer_missions as _om_tq
            _tq = sess.question_ctx
            _tq_blk = (((_will.get("deeds") or {}).get("menu") or {})
                       if isinstance(_will.get("deeds"), dict) else {}).get("testimony") or {}
            _tq_opt = _ty.pick_option(_tq_blk, _will.get("testify"))
            if _tq.get("answered"):
                print(f"[testimony] {winner.get('name')} already answered in this questioning - dropped")
            elif _tq_opt is None or winning_id != _tq.get("witness"):
                print(f"[testimony] {winner.get('name')} chose {_will.get('testify')!r} in a questioning - "
                      f"not offered, dropped")
            else:
                _tq_case = _je_tq.case_of(conn, _tq_blk.get("case_id") or "")
                if _tq_case:
                    _tq["answered"] = 1          # one answer a questioning: npc_scene stops handing him the block
                    _tq_did = _ty.record(conn, winning_id, _tq_case, _tq_blk.get("topic") or "", _tq_opt,
                                         ears=tuple(_tq.get("ears") or ()))
                    _om_tq.note_scene_heard(conn, _tq.get("mid") or "", winning_id,
                                            _tq_blk.get("topic") or "", _tq_opt, _tq_did)
        except Exception as _tqx:
            print(f"[testimony] questioning testify dropped: {_tqx}")

    # A NAMED PLACE BEATS A BARE EXIT.
    #
    # THE BUG THIS KILLS (live play): the player asked "shall we go somewhere
    # else?", the lady answered "yes — the gallery is cooler" and emitted
    # [go to Long Gallery]... and also set leave_room true, which is honest
    # enough, she IS leaving. But the goto branch below is gated on
    # `not leave_room`, so the place she had just named was thrown away and
    # pick_adjacent_room put her in a random.choice of adjoining rooms
    # instead. She walked off to a storeroom, alone, and the parley closed.
    #
    # So resolve the destination FIRST. If she named somewhere the server can
    # actually walk her, that place wins and this is not a walk-OUT at all —
    # it is a walk-TO, with the talk carried along (a lead keeps stepping
    # while its owner is in parley, which is the whole point of the lane).
    _req_room = (sess.requested_room if sess is not None
                 else getattr(m, "parley_requested_room", None))
    # WHAT THE LORD ASKED FOR IS TESTED BY DOORS, NOT BY PROMPT HEADROOM.
    #
    # This used to require the requested room to appear in _destinations_for —
    # and that list is capped at ten to keep the PROMPT small. So the third
    # incarnation of the Solar Scar: the lord asked for the undercroft, which
    # sits below stairs and well down a nearest-first list, it fell off the
    # cap, his standing request was thrown away, and the chip offered the
    # passage his page had named as a first leg instead.
    #
    # A cap that exists to protect a context window has no business deciding
    # where a man may be taken. The honest question is whether his page can
    # WALK there — room_path is the very function the walk itself uses, and it
    # answers empty when the rooms are not joined by doors within a walk's
    # reach. The menu is still consulted first, but only for the room's
    # canonical name.
    _req_match = None
    if player and _req_room and isinstance(_req_room, dict) and _req_room.get("id"):
        try:
            _cur_room_rq = m.character_locations.get(winning_id)
            _dests_rq = m._destinations_for(conn, winning_id, with_player=True)
            _dest_rq_ids = {d["id"]: d["name"] for d in _dests_rq}
            _r_pid = _req_room.get("id")
            if _r_pid and _r_pid != _cur_room_rq:
                _r_name = _dest_rq_ids.get(_r_pid) or _req_room.get("name") or ""
                if _r_pid in _dest_rq_ids:
                    _req_match = {"id": _r_pid, "name": _r_name}
                else:
                    import move_engine as _me_rq
                    if _me_rq.walk_reachable(_cur_room_rq, _r_pid,
                                             cid=winning_id,
                                             locations=m.character_locations):
                        if str(_r_pid).startswith("lot:"):
                            _slot_rq = _me_rq._lot_slot(_r_pid, _cur_room_rq)
                            if not _r_name:
                                _r_name = ((_slot_rq or {}).get("name") or "").strip()
                            if (_slot_rq or {}).get("structure_id"):
                                _r_pid = _slot_rq["structure_id"]
                        elif not _r_name:
                            _nr = conn.execute(
                                "MATCH (l:LocationNode {id: $id}) RETURN l.name",
                                {"id": _r_pid})
                            if _nr.has_next():
                                _r_name = _nr.get_next()[0] or ""
                        if _r_pid != _cur_room_rq:
                            _req_match = {"id": _r_pid, "name": _r_name}
                    else:
                        print(f"[{tag}] the lord's {_r_name or _r_pid} is not "
                              f"walkable from here; his request stands unmet")
        except Exception as _rpx:
            print(f"[{tag}] requested room resolve failed: {_rpx}")

    _goto_match = None
    if turn_goto and player:
        try:
            from db import idle_engine as _ie_pr
            from db import order_engine as _oe_pr
            _cur_room = m.character_locations.get(winning_id)
            _fort_pr = _ie_pr.fort_of_room(conn, _cur_room)
            _dests_pr = m._destinations_for(conn, winning_id, with_player=True)
            if turn_goto_id:
                # STRUCTURED (Epic A): the place came as an id off this very
                # list (the deed menu's `places`); no resolver guesses it.
                _goto_match = next((_d for _d in _dests_pr
                                    if _d.get("id") == turn_goto_id),
                                   {"id": turn_goto_id,
                                    "name": str(turn_goto)})
                _grid, _grname = None, None
            else:
                _grid, _grname = _oe_pr.resolve_place(
                    conn, str(turn_goto), _cur_room, _fort_pr,
                    speaker_cid=winning_id, menu=_dests_pr)
            if _goto_match is not None:
                pass
            elif _grid:
                _goto_match = {"id": _grid, "name": _grname}
            else:
                _want_pre = re.sub(r"^(?:the|a|an)\s+", "",
                                   str(turn_goto).strip().lower())
                for _d in _dests_pr:
                    _dn_pre = (_d["name"] or "").lower()
                    if _want_pre == _dn_pre or _want_pre in _dn_pre \
                            or _dn_pre in _want_pre:
                        _goto_match = _d
                        break
        except Exception as _gpx:
            print(f"[{tag}] goto pre-resolve failed: {_gpx}")

    # THE LEAD-AGREEMENT PROSE SNIFFER IS REMOVED (2026-10-06, user decision;
    # deed channel contract law 1: prose never changes the world). It read
    # "I shall lead the way" / "follow me" / "this way" out of a soul's speech
    # (or a leading beat) and, with the lord's outstanding request in hand,
    # armed a lead offer. Words offer nothing now. The channel for a walk the
    # lord is invited on is the structured `lead` act (turn_lead /
    # _explicit_lead above - its place id is the destination, and the lord's
    # outstanding request still wins below), a `go` to the room he asked for,
    # or the json_object fallback lane's [follow me] / [go to X] brackets.

    # A SOLO DEPARTURE IS NOT A LEAD OFFER (user, 10-06 - "NPCs should feel
    # like real role-playing players").
    #
    # THE BUG THIS KILLS (10-05 log): Nesta Potter, wanting to be away from the
    # lord, answered "It is all, m'lord. I shall return to the Great Hall then"
    # with the acts [withdraw, go p9]. The code below read the `go` as "an NPC
    # proposing a walk unprompted" and turned her departure into a "Follow to
    # Great Hall" chip for the lord - an invitation she had never made. He
    # declined it, nothing was armed to cancel, and she stood in the solar.
    #
    # A `withdraw` (or `leave_room`) together with a `go` to a place says she is
    # LEAVING, to THAT place, on her own feet. A lead offer to the lord comes
    # only from an explicit `lead` act (or [follow me]). Decided here, before the
    # lord's outstanding request below is allowed to turn her walk into one, and
    # confirmed after the leave-order / errand overrides have had their say.
    # The lord's own live command (`npc_order`: a `command` chip - leave, go,
    # fetch) is HIM, not her, and keeps every one of its own lanes.
    _withdrew_act = bool(
        move_to == "door"
        or any((_a_w or {}).get("verb") == "withdraw"
               for _a_w in (turn_actions or [])))
    # A BARE `go` (no withdraw, no leave_room, no `lead`) IS ALSO HER OWN WALK -
    # in a STRUCTURED turn, where the grammar already says so: 'lead' sets off
    # with the one you speak to at your side, 'go' walks there yourself. The live
    # model's way of taking its leave is exactly that (a page told to see to his
    # duties answered `go` five times in six, never `withdraw`), and every one
    # of them put a "Follow to ..." chip in front of the lord. It stays an offer
    # where it has always been one: the lord has an OUTSTANDING REQUEST for a
    # room (`_req_match` - she is agreeing to take him), a sitting of the
    # council (nobody walks out of a formal table on a `go`), and the bracket
    # lane's `[go to X]`, which has always meant "shall we walk?".
    # Flip SOLO_BARE_GO off to restore the narrow rule (withdraw / leave_room).
    _bare_go = bool(SOLO_BARE_GO and _structured and _req_match is None
                    and not getattr(sess, "formal", False))
    # NOT A SOLO DEPARTURE ON HIS ARM (playtest 2026-10-11): Nesta took the
    # lord's offered arm ("We'll go together") and named the Council Hall in
    # the same turn; the `go` read as her own walk, she withdrew from the talk
    # and left him standing. Arm-in-arm the walk IS the hold - the lord leads,
    # so her `go` neither departs nor offers a lead. His own command
    # (npc_order) keeps its lanes.
    # WALK TOGETHER, BY CONSENT (plans/walk-together.md P2, law 2): in a
    # walking hold a `go` / `lead` aimed at another room is not her own
    # going - and it is not nothing either: it is a PROPOSAL to the one she
    # holds. With the lord it becomes `turn.contact_offer` (verb walk; his
    # take / decline token settles it); with an NPC member of the talk it
    # waits on that soul's own turn (handshake.hold_offer -> reply_to_offer).
    # NOBODY moves until it is answered: no leave_room, no solo departure, no
    # lead chip, no goto. This guard WINS over the lord's outstanding request
    # below (`_req_match` would otherwise turn a place-less `lead` back into a
    # lead chip) and keeps the npc_order / errand_exit / fetch_prompt
    # exclusions. A formal sitting (council) never turns a `go` into an offer.
    _hold_pal = None
    if player and not npc_order and not errand_exit and not fetch_prompt:
        if _walking_hold_with_lord(winning_id, (player or {}).get("id")):
            _hold_pal = player["id"]
        else:
            _hold_pal = _walking_hold_talk_partner(winning_id, sess)
    _hold_dest = _goto_match
    if _hold_dest is None and turn_lead and _req_match is not None:
        _hold_dest = _req_match
    if _hold_pal and _hold_dest is not None and _req_match is None             and _escort_walk_active(winning_id, dest_underway=True, conn=conn):
        # bugs-1124 P4: a walk TO A PLACE is already under way (her lead, or his
        # accepted walk-together) - an UNPROMPTED proposal to another room is
        # dropped; a bare arm/hand hold is no destination (that proposal is the
        # consent flow's), and his own request (_req_match) is the redirect.
        print(f"[{tag}] {winner['name']} is already walking with the lord - "
              f"her go to {_hold_dest['name']!r} is dropped")
        _hold_dest = None
        # ...and with no `_hold_dest` the block below (which clears these three
        # for a proposal) is skipped, so the dropped go would fall through into
        # a SOLO leave_room exit that lets go of the lord (R-P4 1).
        _goto_match = None
        turn_lead = False
        leave_room = False
    if (_hold_pal and _hold_pal == (player or {}).get("id")
            and _hold_dest is None
            and (leave_room or turn_lead) and turn_follow is not False
            and _escort_walk_active(winning_id, dest_underway=True,
                                    arrived_counts=False, conn=conn)):
        # ON HIS ARM, MID-WALK, HER GOING IS THE WALK (seekers-loading A1, bug
        # 20261202-215905). During the walk deed_menu offers her no lead/go
        # (escort_walk), so a reply of [lead][go] + leave_room loses both
        # verbs as unoffered and reaches here with no destination: the P4
        # guard above (which needs one) never fired, and her leave_room fell
        # through to the "she is leaving" let-go - she dropped his arm and the
        # talk closed as he walked off alone. Mid-walk her leave_room is the
        # walk itself. Not after arrival (arrived_counts=False: her own going
        # from the room they reached stays hers, R3-P4 2); an explicit unfollow
        # (turn_follow False) or let_go keeps its own lane.
        print(f"[{tag}] {winner['name']} is walking on the lord's arm - "
              f"her going is the walk, not a departure")
        _goto_match = None
        turn_lead = False
        leave_room = False
    if _hold_pal and _hold_dest is not None:
        # The lord asked for a room and she agrees to take him: his word
        # names the place (the same override the lead lane below applies).
        if _req_match is not None and _hold_pal == (player or {}).get("id"):
            _hold_dest = _req_match
        print(f"[{tag}] {winner['name']} is in a walking hold - "
              f"[go {_hold_dest['name']}] is not her own going")
        try:
            _wo = _walk_offer_raise(m, sess, tag, winner, winning_id,
                                    _hold_pal, _hold_dest, reach,
                                    turn_contact_offer, player)
            if _wo is not None:
                turn_contact_offer = _wo
        except Exception as _wox:
            print(f"[{tag}] walk offer skipped: {_wox}")
        _goto_match = None
        leave_room = False
        turn_lead = False
    if _bout_challenge:
        # The challenge hangs on an answer: she does not walk out on it.
        leave_room = False
    # THE ROAD (the verb fence, 2026-11-10): in the riding column there is no
    # room to walk to - the walk out was unreachable from the column room, and
    # her withdrawal struck her off the party mid-ride. So a `leave_room` or a
    # bare `go` there is a FAREWELL: the talk ends and she rides on with the
    # column. (A `go` the fence dropped still counts: it is what she meant.)
    # Her `leave_room` was already set aside where it was read (_road_bye).
    # The LORD's own command (npc_order, an errand, the fetch picker) keeps
    # its lanes: that is him, not her.
    if _road_here and not _bout_challenge and not _chap_turn \
            and not npc_order and not errand_exit and not fetch_prompt:
        _road_go = (_goto_match is not None or turn_goto is not None
                    or any(isinstance(_x, dict)
                           and str(_x.get("verb") or "").strip().lower()
                           == "go"
                           for _x in ((_deeds or {}).get("acts") or [])[:3]))
        if _road_bye or _road_go:
            print(f"[{tag}] {winner['name']} is riding in the column - "
                  f"{'go' if _road_go else 'leave_room'} read as farewell")
            leave_room = False
            _goto_match = None
            turn_lead = False
            if full_brackets:
                end_parley_requested = True
    _solo_pre = bool(
        player and getattr(sess, "has_player", False)
        and _goto_match is not None and not _explicit_lead
        and (leave_room or _withdrew_act or _bare_go)
        and not npc_order and not errand_exit and not fetch_prompt
        and not turn_follow and not _asked_to_follow
        and _goto_match["id"] != m.character_locations.get(winning_id))
    if _solo_pre:
        turn_lead = False
    elif (turn_follow or _asked_to_follow) \
            and (leave_room or _withdrew_act or _bare_go) \
            and ((_goto_match is not None
                  and _goto_match["id"] != m.character_locations.get(winning_id))
                 # A YES TO FOLLOW WITH A BARE leave_room (bug inbox
                 # 20261130-010640, user: "even follow is really broken"):
                 # "I will follow, m'lord" came with leave_room=true and a
                 # resolve for the Courtyard but no [go], so this guard -
                 # which read only a named room - let leave_room stand, the
                 # follow lane below (`not leave_room`) never ran, and her
                 # own resolve walked her out alone ("exit by own word").
                 or (_goto_match is None and turn_follow is True)):
        turn_lead = False
        # Her own [leave]/[withdraw] would skip the follow branch below
        # (`not leave_room`); she leaves WITH the lord, not ahead of him.
        leave_room = False
        print(f"[{tag}] {winner['name']} agreed to follow - her own going is not a solo departure")

    # THE LORD'S REQUEST NAMES THE ROOM AND PERSISTS.
    #
    # THE BUG THIS KILLS: a chip that offered the stairs because the page
    # proposed them on the way. The lord asked for the undercroft, but the
    # page said "I shall show you the way to the stairs first" and emitted
    # [go to stairs]. The machinery took his intermediate waypoint as the
    # destination, and the lord's actual request evaporated two turns earlier.
    #
    # The lord's request names the room and persists across turns until the walk
    # is armed, a different room is asked for, or the parley ends.
    # When a lead is armed, the destination is the OUTSTANDING REQUEST if there
    # is one. The NPC's own named room is used only when the player named none
    # — an NPC proposing a walk unprompted must still work.
    # bf1107 C-WHERE-2 (user report 20261106-191257: Bjorn was already
    # leading the lord to the Great Hall and offered "Go with Bjorn to the
    # Great Hall" again, mid-walk): a lead or go to the place she is ALREADY
    # leading the lord to is no new offer - the chip is not raised again.
    try:
        from db import idle_engine as _ie_al
        _al_dest = ((_ie_al.lead_info(winning_id) or {}).get("dest")
                    if _ie_al.leading_target(winning_id) else None)
    except Exception:
        _al_dest = None
    if _al_dest:
        if _goto_match is not None and _goto_match["id"] == _al_dest:
            print(f"[{tag}] {winner['name']} already leads the lord to "
                  f"{_goto_match['name']} - the lead is not offered again")
            _goto_match = None
            turn_lead = False
        elif turn_lead and _goto_match is None and _req_match is not None \
                and _req_match["id"] == _al_dest:
            turn_lead = False
    if player and not _solo_pre \
            and not turn_follow and not _asked_to_follow \
            and (turn_lead or _goto_match is not None):
        if _req_match is not None:
            if _goto_match is not None and _goto_match["id"] != _req_match["id"]:
                print(f"[{tag}] lead destination override: waypoint {_goto_match['name']!r} -> "
                      f"requested {_req_match['name']!r}")
            _goto_match = _req_match
            turn_lead = True
        elif _goto_match is not None:
            # No outstanding player request; NPC proposed the walk unprompted.
            turn_lead = True
    # bf1107 FX1 (Argon C-WHERE-2): the override above can put the requested
    # room BACK on a waypoint the pre-check let pass - still no duplicate lead.
    if _al_dest and _goto_match is not None \
            and _goto_match["id"] == _al_dest:
        print(f"[{tag}] {winner['name']} already leads the lord to "
              f"{_goto_match['name']} - the lead is not offered again (post-override)")
        _goto_match = None
        turn_lead = False
    # bugs-1124 P4 (the 11-24 Denise bug: led the lord to the solar and, in the
    # same talk, on to the larder): while ANY escort lane is live (lead, arrived,
    # arm / hand in hand, she follows him) a lead or go to ANOTHER room is
    # refused unless the lord asked for it - his _req_match (override above) is
    # the redirect, and _begin_lead supplants the old lane cleanly.
    # R3-P4 2: a SOLO departure (`_solo_pre`: her own `go` / leave) is her own
    # feet, not a lead or a walk proposal - the arrival and the walk refuse
    # only the unprompted lead; a solo go ends her escort through the ordinary
    # goto (_begin_goto drops the lead / follow / arrival).
    if player and _req_match is None \
            and (turn_lead or (_goto_match is not None and not _solo_pre)) \
            and _escort_walk_active(winning_id, conn=conn):
        print(f"[{tag}] {winner['name']} is already walking with the lord - "
              f"an unprompted lead elsewhere is refused")
        _goto_match = None
        turn_lead = False

    # Still nowhere? Then do not offer the walk at all. An accepted lead with
    # no destination arms the CLIENT to trail her while the server has given
    # her nothing to do — the player follows someone who will never move,
    # which reads as a dead game rather than a quiet moment.
    if turn_lead and _goto_match is None:
        print(f"[{tag}] [follow me] resolves nowhere — the offer is dropped")
        turn_lead = False

    _is_leave_order = bool(
        npc_order and isinstance(npc_order, dict)
        and (npc_order.get("do") == "leave"
             or str(npc_order.get("place") or "").strip().lower() in
             ("outside", "without", "without the door", "outside the door", "out")))

    if _is_leave_order:
        print(f"[{tag}] leave/wait-outside order active — dropping lead/goto overrides")
        turn_lead = False
        _goto_match = None
        leave_room = True

    if fetch_prompt:
        turn_lead = False
        _goto_match = None
        leave_room = False
        errand_exit = False
    elif errand_exit:
        turn_lead = False
        _goto_match = None
    elif _fetch_cmd and _goto_match:
        # A fetch is a hunt, not a destination: the errand engine owns these
        # feet now, and a [go to X] resolved off the same breath would send
        # them somewhere else entirely.
        print(f"[{tag}] fetch commanded — [go to {_goto_match['name']}] dropped")
        _goto_match = None
        turn_lead = False

    _solo_dest = None
    if _solo_pre and _goto_match is not None and not _is_leave_order \
            and not errand_exit and not fetch_prompt and not _fetch_cmd:
        _solo_dest = {"id": _goto_match["id"], "name": _goto_match["name"]}
        leave_room = True
        turn_lead = False
        print(f"[{tag}] {winner['name']} takes leave for "
              f"{_the(_solo_dest['name'])} - a solo departure, not a lead offer")

    if _solo_dest is None and leave_room and not errand_exit and _goto_match \
            and _goto_match["id"] != m.character_locations.get(winning_id):
        print(f"[{tag}] leave_room yields to [go to {_goto_match['name']}]")
        leave_room = False

    if (player and getattr(sess, "has_player", False)
            and leave_room and _solo_dest is None and _goto_match is None
            and not npc_order and not errand_exit and not fetch_prompt
            and not _is_leave_order and not _withdrew_act
            and turn_follow is not False
            and _escort_walk_active(winning_id, dest_underway=True,
                                    arrived_counts=False, follow_counts=True,
                                    conn=conn)):
        print(f"[{tag}] {winner['name']} is escorting the lord - "
              f"bare leave_room dropped (not a solo departure)")
        leave_room = False
        turn_lead = False

    if _chap_turn:
        # SPEECH ONLY: nothing the chaperone's model output asked for may
        # walk anyone or end the talk - the server arms their exit
        # (chaperone_leave, in the interject lane, in this same call).
        if leave_room or turn_lead or errand_exit or _goto_match                 or end_parley_requested or turn_follow is not None:
            print(f"[{tag}] chaperone {winner['name']}: leave/lead/goto/"
                  "farewell/follow dropped")
        leave_room = False
        turn_lead = False
        errand_exit = False
        _goto_match = None
        _solo_dest = None
        end_parley_requested = False
        turn_follow = None
        fetch_prompt = None

    # A BOUT ACCEPTED IS A BOUT HELD HERE (2026-11-02): she set her elbows at
    # once, so nothing else of her model output may walk her out of the room,
    # lead the lord off, follow or close the talk in the same turn (her `go` /
    # `lead` / `withdraw` / `give` / `attempt` acts were already dropped in
    # dialogue_actions.execute_structured).
    if (_reach_here and (reach or {}).get("verb") == "arm_wrestle"
            and turn_reply == "accept"):
        if (leave_room or turn_lead or errand_exit or _goto_match
                or end_parley_requested or turn_follow is not None):
            print(f"[{tag}] {winner['name']} accepted an arm-wrestle: "
                  "leave/lead/goto/farewell/follow dropped")
        leave_room = False
        turn_lead = False
        errand_exit = False
        _goto_match = None
        _solo_dest = None
        end_parley_requested = False
        turn_follow = None

    # THRESHOLD DOOR TALK (door_engine door_talk, across_door == "open"):
    # Neither speaker walks off to another room while the caller waits at the
    # threshold for the lord's answer. Keep leave_room intact so npc_scene
    # still closes the door talk cleanly and hands word to the page.
    _across_open_door = getattr(sess, "across_door", None) == "open"
    if _across_open_door and (_goto_match or _solo_dest is not None):
        _goto_match = None
        _solo_dest = None

    # FORMAL COUNCIL GUARD (council-intro-rethink): seated councillors stay at
    # the board during a formal council sitting instead of walking out mid-debate
    # to fetch imaginary ledgers — unless the lord explicitly commanded them out
    # (`npc_order` / `errand_exit` / `fetch_prompt`).
    _in_formal_council = False
    try:
        import parley_session as _ps_fc
        _in_formal_council = bool(getattr(sess, "formal", False)
                                  and _ps_fc.formal_is_council())
    except Exception:
        _in_formal_council = False
    if (_in_formal_council and not npc_order and not errand_exit
            and not fetch_prompt and not _chap_turn):
        if (leave_room or turn_lead or _goto_match
                or _solo_dest is not None or end_parley_requested):
            print(f"[{tag}] formal council sitting — suppressing unprompted "
                  f"exit/go for {winner['name']}")
        leave_room = False
        turn_lead = False
        _goto_match = None
        _solo_dest = None
        end_parley_requested = False

    # THE CHILD CALLS FOR HELP: the parsed `chaperone` act (offered only to a
    # speaker who is a minor; a grown speaker's was dropped at the parse).
    # Needs a lord in the talk - a background scene has no door to the interject
    # lane that lets the household speak.
    if turn_chaperone and player is not None             and getattr(sess, "has_player", False) and not leave_room             and not _chap_turn:
        _off = None
        for _sp_o, _tx_o in reversed(sess.history):
            if _sp_o == winner["name"] or _sp_o == "Narrator":
                continue
            _off = next((c for c in all_chars if c.get("name") == _sp_o), None)
            break
        _off = _off or player
        # The child's call for help names an offender: an ATTEMPT on a child
        # of 12 or under goes on the book (Crimes & Punishment C4; 13-15
        # records nothing - the chaperone flow below is unchanged).
        try:
            from db import crime_actions as _ca_cw
            _ca_cw.record_child_wrong(
                conn, (_off or {}).get("id"), winner["id"],
                locations=getattr(m, "character_locations", None))
        except Exception as _cwx:
            print(f"[{tag}] child-wrong deed skipped: {_cwx}")
        _cn = summon_chaperone(m, conn, winner, _off, tag, sess=sess,
                               player=player)
        print(f"[{tag}] {winner['name']} calls for help"
              + (f"; {_cn} comes" if _cn else "; nobody comes"))
    elif turn_chaperone:
        print(f"[{tag}] chaperone act dropped: no lord in this talk "
              f"(or {winner['name']} is leaving)")

    # Handle NPC leaving the parley and the room — they walk to a REAL
    # adjacent room.
    # AN EMPTY ACTION IS NO BEAT. The schema invites the model to leave
    # `action` empty and weave its beats into speech, and it does — then
    # this line wrote "** Mmm... *she hums...*" into the transcript. The
    # client peels beats as asterisk PAIRS, so the empty pair shifted every
    # pairing by one: speech rendered as narration, narration as speech,
    # and a lone quoted "*" on its own row (Earth 2026-09-17, a carried
    # scene line). The live parley never showed it because it ships
    # `action` separately; the history did, to the model and to the lord.
    _lead = f"*{action}* " if (action or "").strip() else ""
    # A BARE LEAVE ON THE LORD'S ARM OR HAND LETS GO OUT LOUD (chip audit
    # 2026-10-12). The walking-hold guard above only catches a leave that
    # names a destination; a destination-less [leave] / [withdraw] reached
    # depart_after_parley -> _begin_goto, which pops the arm note in silence
    # (and a hand hold simply stood while she walked off).
    # EVERY DEPARTURE LETS GO (bugs-1124 R3-P3): an accepted leave / goto
    # order (leave_room is forced for it above: a hold left standing is walked
    # along by the goto lane, the lord's own entry dragged with her), an
    # errand_exit and a go_home (their own branches release the same way,
    # above), and ANY pose with him, stationary too (embrace, kiss, dance, lap,
    # lie_beside). One release path: _let_go_of_lord.
    if leave_room and player and not fetch_prompt \
            and _hold_with_lord(winning_id, (player or {}).get("id")):
        try:
            from db import drama_engine as _de_lv
            _lg_deed, _lg_broken = _let_go_of_lord(
                conn, winner, player, _de_lv.now_abs(conn), tag,
                "she is leaving",
                rolled=getattr(sess, "bed_rolled_with", None))
            if _lg_deed:
                _file_body_deed(_lg_deed)
                turn_pose_broken = _lg_broken
        except Exception as _lvx:
            print(f"[{tag}] leave let-go skipped: {_lvx}")
    elif leave_room and not player and not fetch_prompt:
        # W4.2 (G#18): a soul walking out of a BACKGROUND talk lets go of
        # whoever she holds, out loud - her own let-go (release's law: a
        # withdraw, or the man's own choice), never her partner dragged a room.
        try:
            from db import idle_engine as _ie_lv
            from db import drama_engine as _de_lv2
            _lv_now = _de_lv2.now_abs(conn)
            _lv_rolled = getattr(sess, "bed_rolled_with", None)
            _lv_held = [p for p in ((_ie_lv.pose_of(winning_id) or {}).get(
                "partners") or []) if p != winning_id]
            _lv_held += [p for p in _ie_lv.walking_holds_of(winning_id)
                         if p not in _lv_held]
            _lv_done = []
            for _lv_p in _lv_held:
                _lv_nm = ((npc_dict or {}).get(_lv_p) or {}).get("name")
                if not _lv_nm:
                    from db import bind_gate as _bg_lv
                    _lv_nm = _bg_lv._name_of(conn, _lv_p)
                _lg_deed, _lg_broken = _let_go_of(
                    conn, winner, {"id": _lv_p, "name": _lv_nm},
                    _lv_now, tag, "she is leaving", rolled=_lv_rolled)
                if _lg_deed:
                    _file_body_deed(_lg_deed)
                    turn_pose_broken = _lg_broken
                    _lv_done.append(_lv_p)
            # W4-fix (A6/C4): dress the leaver and every partner released, even
            # if depart_after_parley is refused at a locked/barred door or a
            # 3+ speaker talk goes on without her.
            from db import dressing as _dr_lv
            _dr_lv.redress_many(conn, [winning_id] + _lv_done)
        except Exception as _lvx:
            print(f"[{tag}] leave let-go skipped: {_lvx}")

    # THE LORD'S STANDING WORD IS SPENT WHEN SHE TAKES HER LEAVE OF HIM
    # (2026-11-15, bug 20261115-001423: Leofflaed Wright ended her talk with
    # the lord in his solar — leave_room true, resolve Long Gallery for 15m —
    # had her resolve refused as `under_orders`, walked out, and was pulled
    # straight back into the solar by his earlier `goto` order). When the lord
    # himself is a party to this talk and she leaves on her own turn (never an
    # order accepted this turn), a live `goto` order he gave her is spent
    # before her resolve is applied and before her leave walk begins. Orders
    # from anyone else (the council's empty `by`, another noble, `sent_out`)
    # and any `avoid` order from the lord stay in force.
    if (leave_room
            and player is not None
            and getattr(sess, "has_player", False)
            and player.get("id")
            and player.get("id") in sess.members
            and _ord_resp != "accept"
            and not errand_exit
            and not npc_order):
        try:
            from db import order_engine as _oe_sp
            from db import drama_engine as _de_sp
            _rec_sp = _oe_sp.active_order(conn, winning_id,
                                          _de_sp.now_abs(conn))
            # Only a word that holds her HERE is spent (review 11-15): "go to
            # the Great Hall" given in the solar must survive her leaving the
            # solar on her way there.
            _here_sp = (getattr(m, "character_locations", None)
                        or {}).get(winning_id)
            if (_rec_sp
                    and _rec_sp.get("kind") == "goto"
                    and _rec_sp.get("by") == player.get("id")
                    and _rec_sp.get("origin") != "sent_out"
                    and _here_sp and _rec_sp.get("room") == _here_sp):
                _oe_sp.clear(conn, winning_id, keep_avoid=True)
                try:
                    from db import valet_engine as _ve_sp
                    _ve_sp.clear_wait(conn, winning_id, room_id=_here_sp)
                except Exception as _vex:
                    print(f"[{tag}] valet wait clear skipped: {_vex}")
                print(f"[{tag}] {winner['name']}: the lord's word is spent - "
                      f"she took her leave of him")
        except Exception as _spx:
            print(f"[{tag}] spending the lord's word skipped: {_spx}")

    # RULE 8d — HER OWN RESOLVE, formed in conversation.
    #
    # A parley could always READ a soul's private aim (main's SECTION 0.95) and
    # never write one, which is backwards: a conversation is where people
    # actually decide things. "I shall be in the solar till supper, and I would
    # not be disturbed" is an intention formed in words, and until now it
    # evaporated the moment the talk ended and the rota took her back.
    #
    # Resolved against the SAME list the prompt offered, so she can only bind
    # herself to a place the server will truly walk her to. Runs here (2026-11-15)
    # once `leave_room` is settled and any spent word of the lord's is cleared,
    # and before the departure walk below reads `self_order`.
    # NO `and player` HERE. An NPC<->NPC scene passes player=None, and that is
    # exactly the case dest_block was ungated for — two souls agreeing to meet
    # in the chapel. Gated on the player, this parsed the resolve, validated
    # it, and threw it away in the only scenes that needed it. (The follow
    # lane below IS rightly player-gated: there is no mark to follow when
    # nobody is leading. A resolve needs nobody.)
    _resolved_room = None
    if errand_exit:
        _will["resolve"] = None
    # ON THE LORD'S ARM SHE GOES WHERE HE GOES (playtest 2026-10-11). Taking
    # the arm cleared her own order (handshake: clear_self) and put her on his
    # tail; a resolve on the same breath ("the Council Hall") wrote it back and
    # was walked when the talk closed - _begin_goto pops the follow it lands
    # on, so she let go and went alone. The arm has the reins, as a tow does.
    if _will.get("resolve") and player and _walking_hold_with_lord(winning_id, (player or {}).get("id")):
        print(f"[{tag}] {winner['name']} is on the lord's arm - her resolve "
              f"for {_will['resolve'].get('place')!r} is his walk, not hers")
        _will["resolve"] = None
    if _will.get("resolve") and player \
            and _escort_walk_active(winning_id, arrived_counts=False, conn=conn):
        # bugs-1124 P4: leading / following the lord, her own resolve to a room
        # would overwrite the walk's self_order - his walk is hers.
        print(f"[{tag}] {winner['name']} is walking with the lord - her "
              f"resolve for {_will['resolve'].get('place')!r} is dropped")
        _will["resolve"] = None
    if _will.get("resolve") and player and turn_follow is True:
        # SHE HAS JUST SAID YES TO FOLLOWING HIM (bug inbox 20261130-010640):
        # the follow lane arms below, so _escort_walk_active cannot see it
        # yet - and a resolve on the same breath ("the Courtyard, to speak
        # privately with the Duke") became her self_order and walked her out
        # ahead of him. Where he goes is where she goes.
        print(f"[{tag}] {winner['name']} agreed to follow the lord - her "
              f"resolve for {_will['resolve'].get('place')!r} is his walk")
        _will["resolve"] = None
    if player and turn_follow is True:
        # ...and a resolve from an EARLIER turn of this talk goes too (review
        # Carbon #1): her self_order and the walk deferred to the close
        # (parley_deferred_walks) took her off his tail the moment the talk
        # ended. Taking the arm already clears it (handshake: clear_self).
        try:
            from db import order_engine as _oe_fs
            _oe_fs.clear_self(conn, winning_id)
        except Exception as _fsx:
            print(f"[{tag}] follow: own word not cleared: {_fsx}")
        try:
            getattr(m, "parley_deferred_walks", {}).pop(winning_id, None)
        except Exception:
            pass
    if _will.get("resolve") and not errand_exit and not _dying_turn:
        try:
            from db import order_engine as _oe_w
            from db import drama_engine as _de_w
            from db import idle_engine as _ie_w
            _rv = _will["resolve"]
            _now_w = _de_w.now_abs(conn)
            _here_w = m.character_locations.get(winning_id)
            _rid_w, _rnm_w = None, None
            if str(_rv["place"]).strip().lower() in ("here", "this room"):
                _rid_w = _here_w
                _rnm_w = "here"
            else:
                _rid_w, _rnm_w = _ie_w._resolve_place_named(
                    conn, winning_id, _rv["place"])
            if _rid_w:
                _rec_w = _oe_w.set_self_order(
                    conn, winning_id, _rid_w, _rnm_w or "", _rv["minutes"],
                    _now_w, why=_rv.get("because") or "", origin="spoke")
                if isinstance(_rec_w, dict):
                    _resolved_room = _rid_w
                    print(f"[{tag}] {winner['name']} resolves: "
                          f"{_the(_rnm_w)} for {_rv['minutes']}m")
                    if _rid_w != _here_w:
                        # A RESOLVE IS AN INTENTION, NOT A DEPARTURE — while
                        # the lord is in the room.
                        #
                        # THE BUG (live play): the lord asked his page to take
                        # him to the undercroft; the page said "at once,
                        # m'lord, I shall lead the way" and this lane armed
                        # his goto on the same breath. The minutes the talk
                        # itself cost pumped the lane, he stepped into the
                        # passage, and the lord's very next line found an
                        # empty room — nobody bid, the parley settled, and he
                        # was left talking to himself. He had consented to
                        # nothing; the chip was still sitting unclicked.
                        #
                        # The order is still WRITTEN above — he means it, and
                        # swallowing it would make him a liar next turn. Only
                        # the feet wait, and main.release_door_lingerers walks
                        # him the moment the scene closes. (When `leave_room`
                        # is true this turn, she is already walking out right
                        # below — nothing is held back for the close.) An
                        # NPC<->NPC scene (player is None) has no one to walk
                        # out on and is untouched: two souls agreeing to meet
                        # in the chapel still go straight there.
                        if player:
                            if not leave_room:
                                try:
                                    _dw = dict(getattr(m, "parley_deferred_walks",
                                                       None) or {})
                                    _dw[winning_id] = {"id": _rid_w,
                                                       "name": _rnm_w or ""}
                                    m.parley_deferred_walks = _dw
                                    print(f"[{tag}] {winner['name']} holds that "
                                          f"resolve until the lord is done")
                                except Exception as _dfx:
                                    print(f"[{tag}] resolve not deferred: {_dfx}")
                        else:
                            # A SOUL UNDER TOW IS ALREADY BEING WALKED — her
                            # resolve is a WORD, not a second pair of feet.
                            #
                            # The page fetches her and she consents; the errand
                            # puts her on his tail, and one mover carries the
                            # party. If her own line then names the very room he
                            # is taking her to ("I shall attend him"), this lane
                            # used to arm her goto on top of it — _begin_goto
                            # pops the `follow` it lands on, so she cut the tail
                            # and raced the page there under her own power. She
                            # reached the lord's solar before the page had set
                            # out, which is the tell the user reported: she did
                            # not follow him back, she teleported ahead of him.
                            #
                            # The order is still WRITTEN above — she means it,
                            # and it will drive her feet the moment the tow ends
                            # or breaks. Only the goto waits. This is the same
                            # law as the `if player` arm overhead: a resolve is
                            # an intention, and something else already has the
                            # reins.
                            _tow_w = (_ie_w._notes.get(winning_id)
                                      or {}).get("follow")
                            _fetched_w = False
                            if not _tow_w:
                                try:
                                    from db import errand_engine as _ee_w
                                    _fetched_w = (winning_id
                                                  in _ee_w.fetch_target_cids())
                                except Exception:
                                    _fetched_w = False
                            if _tow_w or _fetched_w or _across_open_door:
                                if _across_open_door:
                                    print(f"[{tag}] {winner['name']} holds that "
                                          f"resolve while waiting at the open threshold")
                                else:
                                    _by_w = ((_tow_w or {}).get("t_name")
                                             or "the one sent for her")
                                    print(f"[{tag}] {winner['name']} holds that "
                                          f"resolve — she is already being brought "
                                          f"by {_by_w}")
                            else:
                                _fort_w = _ie_w.fort_of_room(conn, _here_w)
                                _ie_w._begin_goto(conn, _fort_w, winning_id,
                                                  winner["name"], _rid_w,
                                                  _rnm_w or "",
                                                  m.character_locations,
                                                  _now_w)
                else:
                    print(f"[{tag}] {winner['name']}'s resolve refused: {_rec_w}")
            else:
                print(f"[{tag}] resolve named {_rv['place']!r} — not a place "
                      f"she was offered; ignored")
        except Exception as _wex:
            print(f"[{tag}] resolve failed: {_wex}")

    # Her first-turn context as it stands BEFORE a walk-out takes her out of the
    # circle (which drops it): her first line, filed below, still tells the
    # word she carried (main._seek_first_line ctx=, review N2/C1).
    _seek_pre = None
    if leave_room and getattr(sess, "has_player", False):
        _seek_pre = (getattr(m, "parley_seek_context", None) or {}).get(winning_id)
    if leave_room:
        try:
            from db import handshake as _hs_lv
            _offs_lv = _hs_lv._offers(sess)
            for _ok_lv in [
                k for k, r in list(_offs_lv.items())
                if k == winning_id
                or (isinstance(r, dict) and r.get("actor_cid") == winning_id)
            ]:
                _offs_lv.pop(_ok_lv, None)
        except Exception:
            pass
        # A resolve spoken on an earlier turn of this talk parked her walk in
        # parley_deferred_walks for the close (2026-11-15); she is leaving now,
        # so release_door_lingerers must not walk her a second time at close.
        _deferred_walk = None
        try:
            _dw_lv = getattr(m, "parley_deferred_walks", None)
            if isinstance(_dw_lv, dict) and winning_id in _dw_lv:
                _deferred_walk = _dw_lv.pop(winning_id, None)
        except Exception:
            pass
        new_loc = new_loc_name = None
        _walk_armed = False
        # Where she stood, for the avoidance record below: the room the lord's
        # talk was held in, read BEFORE she moves.
        _left_room = m.character_locations.get(winning_id)
        if _across_open_door:
            # Waiting at the open threshold: do not depart_after_parley to
            # another room while the page carries word to the lord.
            new_loc = new_loc_name = None
        elif _solo_dest is not None:
            # A SOLO DEPARTURE names its own place: she is not placed there by
            # a dict write (the old walk-out) but WALKS, below, once she is out
            # of the circle.
            new_loc, new_loc_name = _solo_dest["id"], _solo_dest["name"]
        elif not errand_exit:
            new_loc, new_loc_name = _exit_destination(m, conn, winning_id)
            if new_loc:
                from db import idle_engine as _ie_exit
                from db import drama_engine as _de_exit
                # ONE LANE OWNS HER FEET (the "two hands on the same reins"
                # rule in _exit_destination's docstring): depart_after_parley
                # commits the walk AND takes the first step at once (the
                # doorway-freeze fix), through send_to's cases so a structure
                # exit works; on_parley_exit below then does NOT boost her.
                _verdict_exit = _ie_exit.depart_after_parley(
                    conn, winning_id, _de_exit.now_abs(conn),
                    locations=m.character_locations, dest=new_loc,
                    via_send_to=True)
                if _verdict_exit == "walk":
                    _walk_armed = True
                elif _verdict_exit != "placed":
                    # Refused (barred/unreachable/busy): stays where she is.
                    new_loc = new_loc_name = None
        _door_out = getattr(m, "_withdraw_from_parley", None)
        if _solo_dest is not None and _door_out is not None:
            # THE ONE DOOR OUT OF THE CIRCLE (main._withdraw_from_parley): it
            # clears everything kept per soul, strikes her off the door
            # lingerers, and runs on_parley_exit - without the idle boost,
            # because the walk begun below owns her feet (a second hand on the
            # same reins, as the errand exit already warns).
            try:
                _door_out(winning_id, "you walked out", boost=False,
                          player=player)
            except Exception as _wdx:
                print(f"[{tag}] withdraw door failed: {_wdx}")
        if winning_id in sess.members:
            sess.members.remove(winning_id)
            if getattr(sess, "has_player", False) \
                    and getattr(m, "_drop_seek_state", None) is not None:
                m._drop_seek_state(winning_id)      # out of the circle (C5)
        if winning_id in sess.pending:
            sess.pending.remove(winning_id)
        try:
            # They left with intent: front of the idle queue (farm-proof,
            # and held a breath so their memory of this talk lands first).
            # NOT for an errand exit — the hunt already owns their feet and
            # has stepped them off; an idle turn on top of it is a second
            # hand on the same reins. (Nor for a solo departure, whose own
            # walk is begun below, or whose door - _withdraw_from_parley -
            # has just run the hook.)
            if not errand_exit and not (_solo_dest is not None
                                        and _door_out is not None):
                from db import idle_engine as _ie_x
                from db import drama_engine as _de_x
                # WHO she walked out on — only when there is a lord in the
                # talk at all. resolve_turn also drives NPC-only scenes, and
                # naming the player as the other party in one of those would
                # put a man in her memory who was never in the room.
                if player is not None and getattr(sess, "has_player", False):
                    _wl_x = m._lord_label_for(winning_id, player)
                else:
                    _vm_x = (getattr(sess, "label_maps", None) or {}).get(winning_id) or {}
                    _others_x = [_vm_x.get(c.get("name"), c.get("name")) for c in (all_chars or ())
                                 if c.get("id") and c.get("id") != winning_id and c.get("id") in (getattr(sess, "members", None) or ()) and c.get("name")]
                    _wl_x = " and ".join(_others_x) if _others_x else "someone"
                _ie_x.on_parley_exit(
                    winning_id, _de_x.now_abs(conn),
                    how="you walked out", with_label=_wl_x,
                    lord_talk=bool(player is not None
                                   and getattr(sess, "has_player", False)),
                    boost=(_solo_dest is None and not _walk_armed
                           and not _across_open_door))
        except Exception:
            pass
        if _solo_dest is not None:
            try:
                m.parley_door_lingerers.discard(winning_id)
            except Exception:
                pass
            # Keep the minutes/why of a self_order she wrote in THIS talk for
            # that destination — either on this turn (_resolved_room) or on an
            # earlier turn whose deferred walk just popped above (2026-11-15).
            _resolved_for_dest = (_resolved_room == _solo_dest["id"])
            if (not _resolved_for_dest
                    and isinstance(_deferred_walk, dict)
                    and _deferred_walk.get("id") == _solo_dest["id"]):
                try:
                    from db import order_engine as _oe_rd
                    from db import drama_engine as _de_rd
                    _so_rd = _oe_rd.self_order(conn, winning_id,
                                               _de_rd.now_abs(conn))
                    _resolved_for_dest = bool(
                        _so_rd and _so_rd.get("room") == _solo_dest["id"])
                except Exception:
                    _resolved_for_dest = False
            _depart_solo(m, conn, winner, _solo_dest, tag,
                         resolved=_resolved_for_dest)
        # HER OWN WILL, REMEMBERED. A soul who walked out on the lord of her
        # own accord - no command of his, no errand - is given a respite from
        # the valet shadow and, if she WITHDREW, a short avoidance of the room
        # he stands in, or the next castle pass puts her straight back
        # (Nesta Potter, 10-05: back by the map table fifteen minutes later).
        if player is not None and getattr(sess, "has_player", False) \
                and not errand_exit and not npc_order and not npc_put_order:
            try:
                from db import order_engine as _oe_od
                from db import drama_engine as _de_od
                _oe_od.note_own_departure(
                    conn, winning_id, _left_room,
                    _room_name_of(conn, _left_room),
                    _de_od.now_abs(conn), withdrew=_withdrew_act)
            except Exception as _odx:
                print(f"[{tag}] own departure not recorded: {_odx}")
        exit_msg = (f"*{winner['name']} exits the parley and walks to the "
                    f"{new_loc_name}.*" if new_loc
                    else f"*{winner['name']} withdraws from the parley.*")
        response_text = f"{_lead}{speech} {exit_msg}"
        roster_events.append({"kind": "left", "cid": winning_id,
                              "how": "walked_out"})
    # transition_to_passive is GONE. It was a second, redundant door out of a
    # conversation: a soul who stops speaking is already passive, and anyone
    # still standing in the room already overhears everything (rule 6), so
    # "stepping back to observe" described a state the world models anyway.
    # Leaving is [farewell] (stay put, talk closes) or leave_room (walk out).
    else:
        response_text = f"{_lead}{speech}"

    # THE FOLLOW-AGREEMENT PROSE SNIFFER IS REMOVED (2026-10-06, user decision;
    # deed channel contract law 1: prose never changes the world). It armed
    # the tail from "I will follow" / "at your heels" in a soul's speech, or a
    # "falls in behind" beat, when the model emitted no token. A soul follows
    # only through the structured `follow` act (`turn_follow`, set by
    # execute_structured), the lord's accepted follow-bid (the command chip,
    # `order_proposal.do == "follow"`, above), or the json_object fallback
    # lane's [follow] bracket.

    # [follow] arms the server tail with the player as mark — the lock is
    # CONFIRMED in the transcript and worn as following_you in the room
    # payload; [follow off] / [stay behind] releases it. There is no mark to
    # follow in an NPC↔NPC scene: two souls talking in the solar cannot fall in
    # behind a lord who is not there.
    if turn_follow is not None and not leave_room and player:
        try:
            from db import drama_engine as _de_f
            from db import idle_engine as _ie_f
            _now_f = _de_f.now_abs(conn)
            # (There was a release GRACE here - `refollow_grace_until`, stamped
            # by the lord's release and by [follow off] - that muted only the
            # prose follow sniffer's echo. Removed with the sniffer, 2026-10-06:
            # the deliberate `follow` act / [follow] token always re-armed.)
            _wh_lord = _walking_hold_with_lord(winning_id, player["id"])
            # A walking hold with ANOTHER soul (an NPC pair's abreast note):
            # a plain follow would overwrite it, and a [follow off] would pop
            # it silently (chip audit 2026-10-12).
            _wh_npc = [p for p in _ie_f.walking_hold_partners(winning_id)
                       if p != player["id"]]
            # A STATIONARY hold with the lord (embrace, dance, kiss, bed):
            # her [follow] is a walk, which ends it - out loud.
            _sh_lord = None
            if turn_follow and not _wh_lord:
                _sh_p = _ie_f.pose_of(winning_id) or {}
                if player["id"] in (_sh_p.get("partners") or []):
                    _sh_lord = _sh_p
            if turn_follow and _wh_lord:
                # Already on his arm / in his hand: she walks at his side
                # already. A plain follow here REPLACED the abreast hold note,
                # so the hold vanished and the walk she proposed in the same
                # breath was refused as "no hold stands between them" when the
                # lord said yes (2026-10-12 playtest).
                print(f"[{tag}] follow bracket: {winner['name']} is in a "
                      f"walking hold with the lord - already at his side")
            elif _wh_npc and not _wh_lord:
                print(f"[{tag}] follow bracket: {winner['name']} walks in a "
                      f"hold with another soul - "
                      f"{'follow' if turn_follow else 'follow off'} is a "
                      f"no-op")
            elif turn_follow:
                if _sh_lord:
                    _lg_deed, _lg_broken = _let_go_of_lord(
                        conn, winner, player, _now_f, tag,
                        f"[follow] from a {_sh_lord.get('verb')}",
                        rolled=getattr(sess, "bed_rolled_with", None))
                    if _lg_deed:
                        _file_body_deed(_lg_deed)
                        turn_pose_broken = _lg_broken
                    # She is on her feet now: a seat or a bed she was
                    # booked to must not keep the prompt saying she sits
                    # (the same stand as an [approach], above).
                    sess.poses.pop(winning_id, None)
                    try:
                        from db import pose_book as _pb_sf
                        _pb_sf.hold_floor(
                            conn, winning_id,
                            m.character_locations.get(winning_id), "stand",
                            _now_f, src="bracket")
                    except Exception as _sfx:
                        print(f"[{tag}] floor hold skipped: {_sfx}")
                # Walk-up fort resolution, and arm regardless of the answer:
                # the old fixed two-hop MATCH returned None for any deeper
                # nesting (and every outdoor parley), and the `if fort:`
                # guard then swallowed the whole consent — the single root
                # of "they agreed to follow and never moved".
                _fort_f = _ie_f.fort_of_room(
                    conn, m.character_locations.get(winning_id))
                _res = _ie_f._begin_follow(
                    conn, _fort_f, winning_id, winner["name"],
                    {"is_player": True, "cid": player["id"],
                     "name": player["name"]},
                    m.character_locations, [], player["id"], None, _now_f,
                    reason="bidden in parley", on_lost="seek")
                if _res == "follow:begin":
                    response_text += (f" *{winner['name']} falls in behind "
                                      f"you — they will keep to your heels.*")
                # A silent no-op here cost a live-debug cycle once: say why.
                print(f"[{tag}] follow bracket: room="
                      f"{m.character_locations.get(winning_id)} "
                      f"fort={_fort_f} -> {_res}")
            elif _wh_lord:
                # [follow off] on the lord's arm / in his hand ends the walk,
                # and the hold with it - out loud, never "stays behind" over
                # a hold that stands (chip audit 2026-10-12).
                _lg_deed, _lg_broken = _let_go_of_lord(
                    conn, winner, player, _now_f, tag, "[follow off]",
                    rolled=getattr(sess, "bed_rolled_with", None))
                if _lg_deed:
                    _file_body_deed(_lg_deed)
                    turn_pose_broken = _lg_broken
                else:
                    _ie_f._end_follow(
                        conn, winning_id, _now_f,
                        note="I was bidden to stay behind; so I did.")
                    response_text += f" *{winner['name']} stays behind.*"
            else:
                _ie_f._end_follow(conn, winning_id, _now_f,
                                  note="I was bidden to stay behind; so I did.")
                response_text += f" *{winner['name']} stays behind.*"
        except Exception as _fex:
            print(f"[{tag}] follow action failed: {_fex}")

    # Handle active NPC approving a pending join request
    if approve_join:
        pending_chars = [c for c in all_chars
                         if c["id"] in sess.pending]
        matched_id = None
        pc = None
        for pc in pending_chars:
            if approve_join.lower() in pc["name"].lower() \
                    or pc["name"].lower() in approve_join.lower():
                matched_id = pc["id"]
                break
        if matched_id:
            sess.members.add(matched_id)
            sess.pending.remove(matched_id)
            sess.turns_since[matched_id] = 0
            roster_events.append({"kind": "joined", "cid": matched_id,
                                  "how": "approved"})
            approval_msg = (f"*{winner['name']} accepts {pc['name']}'s "
                            f"interjection, motioning for them to join.*")
            response_text += f" {approval_msg}"

    # [go to X] — the walker agrees or proposes to walk somewhere (walk-and-talk S6):
    # resolve the name against the fort's rooms and offer the walk on the payload
    # (lead_request and goto) so the client presents the chip ('Go with X to Y').
    #
    # AN OFFER ONLY, NOT AN ARMED WALK:
    # Do NOT arm _begin_lead or commit self-orders here. Arming before the player
    # consents caused the consent gap (a lord walked off on a journey he never
    # agreed to, with no chance to refuse or say no). The lead lane is armed
    # if and only if the player accepts the offer by clicking the chip, which
    # posts to /api/lead/request/{cid}.
    if _goto_match and not leave_room and player and not turn_follow:
        try:
            _match = _goto_match     # resolved once, above the leave_room fork
            if _match and _match["id"] != m.character_locations.get(winning_id):
                turn_lead = True
                turn_goto_resolved = {"room_id": _match["id"],
                                      "room_name": _match["name"]}
                # THE OFFER IS REMEMBERED, NOT ONLY SHOWN. The chip rides the
                # payload and the server kept nothing, so declining it found
                # "nothing to cancel" (lead_decline) and a soul who had named a
                # place - and meant to go - was dropped where she stood, or
                # sent to her rota at the close. The place she named is filed
                # in her own idle note; lead_decline sends her there alone,
                # depart_after_parley takes it before the schedule room.
                try:
                    from db import idle_engine as _ie_lo
                    from db import drama_engine as _de_lo
                    _ie_lo._note(winning_id)["lead_offer"] = {
                        "dest": _match["id"], "dest_name": _match["name"],
                        "name": winner["name"],
                        "min": _de_lo.now_abs(conn)}
                except Exception as _lox:
                    print(f"[{tag}] lead offer not filed: {_lox}")
            print(f"[{tag}] goto: bracket={turn_goto!r} -> "
                  f"{_match['name'] if _match else None}"
                  f"{' (from his request)' if not turn_goto else ''}")
        except Exception as _gex:
            print(f"[{tag}] goto action failed: {_gex}")

    # The bed referee is retired (2026-10-06). A bedding is now ONLY the
    # `be_intimate` / `lie_together` deed (db/handshake.py), offered and
    # answered, in every lane — the player's talk and NPC-only background
    # scenes alike. Conception and need clears ride that deed path alone.

    # DRESS / UNDRESS (clothes-values phase 2): the speaker's own `dress` /
    # `undress` act, enacted through db/dressing — the reach re-checked
    # against the minted wardrobe, the write through wear(). A visible beat,
    # like the coin: the room sees it and the next reply can answer it.
    for _a in turn_actions:
        if _a.get("kind") != "dress" or not _a.get("ok"):
            continue
        try:
            from db import dressing as _dr_t
            _dres = _dr_t.enact(
                conn, winning_id, _a.get("verb"), _a.get("worn"),
                name=winner["name"],
                locations=getattr(m, "character_locations", None))
        except Exception as _drx:
            print(f"[{tag}] {_a.get('verb')} act skipped: {_drx}")
            continue
        if not _dres.get("ok"):
            print(f"[{tag}] {_a.get('verb')} act refused for "
                  f"{winner['name']}: {_dres.get('reason')}")
            continue
        if not _dres.get("changed", True):
            continue
        response_text += f" {_dres['line']}"
        try:
            from db import handshake as _hs_dr
            turn_deeds.append(_hs_dr.deed(winning_id, _dres["line"], "done"))
        except Exception:
            pass

    # TRY SOMEONE (the `attempt` act): the dice are cast now, on the words
    # just spoken; the target and the attempter hear what it came to on
    # their own next turns (carry_challenge). A player it was tried on sees
    # only what _npc_attempt lets him see.
    if _npc_try is not None:
        try:
            _try_menu = ((_deeds or {}).get("menu") or {}) \
                if isinstance(_deeds, dict) else {}
            _try_pids = list(_try_menu.get("player_ids") or ())
            if player is not None and player["id"] not in _try_pids:
                _try_pids.append(player["id"])
            _try_chars = {c["id"]: c for c in all_chars if c.get("id")}
            if player is not None:
                _try_chars.setdefault(player["id"], player)
            _tried = _npc_attempt(m, conn, winner, _npc_try,
                                  player_ids=_try_pids,
                                  chars_by_id=_try_chars, sess=sess, tag=tag,
                                  salt=(speech or "")[:24])
            turn_npc_roll = _tried.get("roll") or turn_npc_roll
            turn_deeds.extend(_tried.get("deeds") or [])
        except Exception as _tyx:
            print(f"[{tag}] attempt act skipped: {_tyx}")

    # A real coin transfer becomes a visible transcript beat: the referee and
    # every witness must SEE the gift, not just the ledger (soul M4 — a gift
    # used to move coin and produce literally no reaction anywhere).
    for _a in turn_actions:
        if _a.get("kind") == "gold" and _a.get("ok"):
            _gold_line = (f"*{winner['name']} hands {_a.get('value')} "
                          f"silver to {_a.get('target')}.*")
            response_text += f" {_gold_line}"
            try:
                from db import handshake as _hs_g
                turn_deeds.append(_hs_g.deed(winning_id, _gold_line, "done"))
            except Exception:
                pass

    # A contact deed becomes a visible transcript beat too (same law as the
    # coin): the one REACHED answers on their OWN turn, and they can only
    # answer what the transcript shows them.
    # A pose broken by the speaker's own let_go is SEEN — first, because the
    # hold was let go before any answer below bound anyone anew.
    #
    # THE TURN'S STAGE LINES (`_stage_lines`): the lines of her BODY this turn
    # added to the record - the hold let go, a reach settled, an offer settled
    # at a bystander, the hand laid. A WHISPERED talk's words reach its members
    # alone, but what hands do is seen by everyone in the room (user,
    # 2026-10-06): these, and her body-move lines (`_body_deeds`), go to the
    # souls in eyeshot outside the talk through eyeshot.tell_the_room, below -
    # never her words.
    _stage_lines = []
    if _let_go_line:
        response_text += f" {_let_go_line}"
        _stage_lines.append(_let_go_line)
    # A settled REACH narrates its outcome right after the words — the
    # player always sees an answer, accepted or declined.
    if response_text_reach_beat:
        response_text += f" {response_text_reach_beat}"
        _stage_lines.append(response_text_reach_beat)

    if turn_contact and turn_contact.get("handshake"):
        # The speaker's own offer, settled at a bystander (or refused by a
        # third soul's pose): the line the settle wrote — refusals included,
        # a stepped-back embrace is SEEN, and the refuser's own next turn can
        # answer it.
        if turn_contact.get("line"):
            response_text += f" {turn_contact['line']}"
            _stage_lines.append(turn_contact["line"])
    elif turn_contact:
        _cb = {"touch": "touches", "kiss": "kisses", "stroke": "strokes",
               "caress": "caresses", "punch": "strikes", "slap": "slaps",
               "shove": "shoves", "kick": "kicks",
               "push": "pushes", "peck": "kisses"}.get(turn_contact["verb"])
        # A peck's line has a tail, as the player's chip words it
        # (main._execute_player_tokens): "kisses <name> lightly on the cheek".
        _cb_tail = (" lightly on the cheek"
                    if turn_contact["verb"] == "peck" else "")
        if _cb and turn_contact.get("target"):
            _c_line = (f"*{winner['name']} {_cb} "
                       f"{turn_contact['target']}{_cb_tail}.*")
            response_text += f" {_c_line}"
            _stage_lines.append(_c_line)
            # No deed for the box: since e8d7c3f (10-05) the box draws a plain
            # touch from `actions` ("X touches you", parley.ts npcActLines,
            # CONTACT_PHRASES), and this deed beside it read twice (playtest
            # 2026-10-06). The record still carries the line, in response_text.

    # Append formatted bubble text
    _npc_voice = None
    if getattr(sess, "whispering", False):
        try:
            from db.when import is_stage_direction as _is_sd
            if not _is_sd(response_text):
                _npc_voice = "whisper"
        except Exception:
            _npc_voice = "whisper"
    _th_val = str(thought).strip() if thought and str(thought).strip() else None
    if _npc_voice:
        try:
            from db import when as _when
            _resp_stamped = _when.said(response_text, _when.current_abs(), voice=_npc_voice,
                                      thought=_th_val, speaker_id=winning_id)
            # WHAT HANDS DID UNDER THE WHISPER (bug 20261120-223122, user
            # 11-21): everything this turn glued after her words - the coin,
            # a dress, a let-go, a reach, a touch, a follow, a walk out - is
            # filed apart as the line's `deeds`, so one who shared the room
            # but not the whisper (a later joiner, db/when.seen_as) gets the
            # veil AND these, never the words. The line's text is untouched.
            try:
                _w_head = f"{_lead}{speech}"
                if response_text.startswith(_w_head):
                    import re as _re_wd
                    _resp_stamped.deeds = tuple(_re_wd.findall(
                        r"\*[^*]+\*", response_text[len(_w_head):]))
            except Exception as _wdx:
                print(f"[{tag}] whispered turn's deeds unfiled: {_wdx}")
        except Exception:
            _resp_stamped = response_text
    else:
        try:
            from db import when as _when
            _resp_stamped = _when.said(response_text, _when.current_abs(),
                                      thought=_th_val, speaker_id=winning_id)
        except Exception:
            _resp_stamped = response_text

    # An upstream failure (bad key, no credit) is not her words: not filed.
    if not (isinstance(npc_will, dict) and npc_will.get("upstream_error")):
        sess.history.append((winner["name"], _resp_stamped))
        # A SEEKER'S FIRST REAL LINE, on any route (PLAN_opener N13): her one-turn
        # context goes and word she carried is told (main._seek_first_line).
        # FALLBACK_SPEECH is nobody's words and delivers nothing.
        if getattr(sess, "has_player", False) and (speech or "").strip() \
                and (speech or "").strip() != getattr(m, "FALLBACK_SPEECH", None):
            try:
                m._seek_first_line(conn, winning_id, speech,
                                   name=winner["name"], ctx=_seek_pre)
            except Exception as _sfx:
                print(f"[{tag}] seeker first-line hook skipped: {_sfx}")
    # HER BODY'S MOVES, IN THE RECORD (2026-10-06). A seat taken, a rising, a
    # turn away, a step toward someone reached the BOX as a gold deed line and
    # went no further - the next speaker never read that it had happened (only
    # a let-go and a settled reach ride `response_text`, and so the history).
    # Each done move not already said inside her own line follows it as a bare
    # stage line (asterisk-wrapped: main._render_history_line renders it
    # without a name), once, in the order it happened.
    #
    # FILED UNDER HER OWN NAME, NOT "Narrator": the readers of "who spoke
    # last" take `history[-1][0]` (select_speaker's just-spoke bar and the lone
    # NPC's no-soliloquy settle; the bid query; the dialogue prompt's tail,
    # "what {LS} just said"). A "Narrator" line last made all of them see the
    # lord, or the word Narrator. This is the shape /api/act files a body's
    # move in (the actor's name over a stage line).
    #
    # The lord's talk only: a background scene's history is index-aligned with
    # its own bookkeeping (npc_scene `hist_heard` / `real_lines`), so a line
    # added there would shift it. `witnessed` is left alone - it feeds memories
    # and the leaver's `len(history) < 3` gate.
    if getattr(sess, "has_player", False) and _body_deeds:
        _said_sd = set()
        for _bd in _body_deeds:
            if (_bd or {}).get("style") != "done":
                continue
            _bd_t = str(_bd.get("text") or "").strip()
            if not _bd_t or _bd_t in _said_sd or _bd_t in response_text:
                continue
            _said_sd.add(_bd_t)
            sess.history.append((winner["name"], f"*{_bd_t}*"))
    # THE BOUT, AFTER HER WORDS (2026-11-02): a held arm-wrestle is a stage
    # entry of its own, FILED UNDER THE LORD'S NAME (the challenger; /api/act
    # files his body's moves the same way) and not under hers - a line under
    # her name reads, in her next prompt, as something she said and did, and
    # not under "Narrator", which the readers of history[-1][0] take for a
    # speaker. A stage direction renders bare, so it reads as a new event.
    _bout_entry = None
    if turn_bout_line and player is not None:
        # Filed under the FLOOR WINNER's name, so select_speaker (which reads
        # history[-1][0] as the last speaker) still bars the soul who just
        # spoke and not the challenger who did not; STAMPED with the
        # challenger's id (the reach's actor, else the lord), so
        # format_recent_exchanges does not read it as the winner's own line
        # and merge it into her turn, and the taste cue does not stop on it.
        _bout_sid = (reach or {}).get("actor_cid") or player["id"]
        try:
            from db import when as _when_bt
            _bout_txt = _when_bt.said(turn_bout_line, _when_bt.current_abs(),
                                      speaker_id=_bout_sid)
        except Exception:
            _bout_txt = turn_bout_line
        _bout_entry = (winner["name"], _bout_txt)
        sess.history.append(_bout_entry)
        _stage_lines.append(turn_bout_line)
    # One more turn gone by. The fifth of them opens the floor to whoever
    # stands in the room but not in the talk (select_speaker).
    try:
        sess.turn_count = int(getattr(sess, "turn_count", 0) or 0) + 1
    except Exception:
        pass

    # THE SOUL AN NPC CALLED IN ANSWERS, exactly as one the PLAYER called in
    # does. `[invite X]` admitted her to the circle and nothing else: she was
    # an ordinary ACTIVE card in the next bid round, greeted by name, and
    # passed. main._invite_engage is the door that fixes that, and it is armed
    # HERE — immediately after the inviter's line lands — because
    # post_chat_turn validates it against len(session_history) and would drop
    # a mark set one line early. (PlayerParley.history IS main.session_history,
    # by reference, so this length is the one that check reads.)
    _inv_cid = getattr(sess, "invited_cid", None)
    if _inv_cid:
        if getattr(sess, "has_player", False):
            try:
                m._invite_engage["cid"] = _inv_cid
                m._invite_engage["history_len"] = len(sess.history)
                # [PLACEHOLDER WORDING — Claude owns this phrase.]
                # A reason set at admission (the offer that drew her in) is
                # kept; only a bare invite gets the generic one.
                if not m.parley_entry_reason.get(_inv_cid):
                    m.parley_entry_reason[_inv_cid] = \
                        f"{winner['name']} called you in"
            except Exception as _ivx:
                print(f"[{tag}] invite engage handoff skipped: {_ivx}")
        sess.invited_cid = None
    # The Reckoning's roll of who actually spoke this conversation.
    try:
        if not _dying_turn:
            sess.participants.add(winning_id)
        if actor is not None:
            sess.participants.add(actor["id"])
    except Exception:
        pass

    # Track winning NPC turn in witnessed_history for present npcs
    # (respect whisper memory isolation)
    try:
        _door_rec = dict(getattr(m, "door_parley", None) or {})
    except Exception:
        _door_rec = {}
    _door_partner = _door_rec.get("cid")

    for npc in npcs:
        if _dying_turn and npc["id"] == winning_id:
            continue
        # a whisper does not pass a shut door
        if (sess.whispering and _door_partner and not _door_rec.get("door_open")
                and winning_id != _door_partner and npc["id"] == _door_partner):
            continue
        if not sess.whispering or npc["id"] in sess.members:
            if npc["id"] not in sess.witnessed:
                sess.witnessed[npc["id"]] = []
            # Nor filed as what the room heard: an upstream failure is not her words.
            if not (isinstance(npc_will, dict) and npc_will.get("upstream_error")):
                sess.witnessed[npc["id"]].append(
                    (winner["name"], _resp_stamped))
            if _bout_entry:
                sess.witnessed[npc["id"]].append(_bout_entry)

    # The clock, once — the name scan, the minutes and the claims ledger below
    # all stamp themselves with it.
    try:
        from db import drama_engine as _de_nk
        now_nk = _de_nk.now_abs(conn)
    except Exception:
        now_nk = 0

    # THE ROOM SEES HANDS, EVEN UNDER A WHISPER (user, 2026-10-06). Words stay
    # private; bodies do not. A WHISPERED talk wrote this turn into its
    # members' witnessed feed alone (above): every awake soul in the room who
    # is not in the talk still gets the STAGE lines - her hand, her let-go, a
    # settled reach or offer, her body's moves - through the one eyeshot door,
    # never her words. (A talk that is NOT whispered already wrote the whole
    # turn, stage lines inside it, to every present soul above: nobody is told
    # twice.) The lord is never told here - he has the box.
    if sess.whispering:
        try:
            from db import eyeshot as _eye_w
            _w_room = m.character_locations.get(winning_id)
            _w_lines = list(_stage_lines)
            for _bd in _body_deeds or ():
                if (_bd or {}).get("style") != "done":
                    continue
                _bd_t = str(_bd.get("text") or "").strip()
                _bd_l = f"*{_bd_t}*"
                if (not _bd_t or _bd_t in response_text
                        or _bd_l in _w_lines):
                    continue
                _w_lines.append(_bd_l)
            _w_skip = set(sess.members)
            if player:
                _w_skip.add(player["id"])
            if _w_room:
                for _wl in _w_lines:
                    _eye_w.tell_the_room(conn, m, _w_room, winning_id,
                                         winner["name"], _wl,
                                         m.character_locations, now_nk,
                                         exclude=_w_skip,
                                         unless_heard=True)
        except Exception as _wsx:
            print(f"[{tag}] the room's sight of a whispered turn skipped: "
                  f"{_wsx}")

    # A ROMANTIC ACT SEEN, REMEMBERED (user, 2026-10-06): a lover's hand that
    # landed, or a kiss / embrace / be_intimate / lie_together that was taken,
    # between two who are NOT openly bound - the witnesses who know both
    # faces keep it (eyeshot.remember_romantic_sight owns the caps). Whispered
    # or not: only the stage was ever seen.
    for _rs_a, _rs_b, _rs_kind in _romantic_sights:
        try:
            from db import eyeshot as _eye_r
            _eye_r.remember_romantic_sight(
                conn, m, m.character_locations.get(winning_id), _rs_a, _rs_b,
                _rs_kind, m.character_locations, now_nk)
            # bf1107 U4: the bystanders react (a repeat of handshake.settle's call is spent by its cooldown)
            from db import pda_reaction as _pda_r; _pda_r.react(conn, _rs_a, _rs_b, _rs_kind, now_nk, locations=m.character_locations, player_id=(player or {}).get("id"), M=m)
        except Exception as _rsx:
            print(f"[{tag}] romantic sight skipped: {_rsx}")

    # Names travel by speech: a co-present name SPOKEN aloud this turn is
    # learned by everyone within earshot — whispers teach only their audience.
    try:
        from db import name_knowledge as _nk
        participants_nk = [(c["id"], c["name"]) for c in all_chars]
        # The player always hears what is said in their own parley (they are
        # standing in it). Off-player, `player_id` is None and matches nobody —
        # a lowered voice in the solar teaches its names only to the two heads
        # bent together over it.
        if player_whisper_gate:
            listeners_nk = [c["id"] for c in all_chars
                            if (not sess.whispering
                                and not sess.player_whispering)
                            or c["id"] in sess.members
                            or c["id"] == sess.player_id]
        else:
            listeners_nk = [c["id"] for c in all_chars
                            if not sess.whispering
                            or c["id"] in sess.members
                            or c["id"] == sess.player_id]
        # a whisper does not pass a shut door
        try:
            _door_rec = dict(getattr(m, "door_parley", None) or {})
        except Exception:
            _door_rec = {}
        _door_partner = _door_rec.get("cid")
        _is_whispering = (sess.whispering or sess.player_whispering) if player_whisper_gate else sess.whispering
        if (_is_whispering and _door_partner and not _door_rec.get("door_open")
                and winning_id != _door_partner):
            listeners_nk = [cid for cid in listeners_nk if cid != _door_partner]
        _scan = (f"{scan_prefix}\n{speech or ''}" if scan_prefix
                 else (speech or ""))
        # Only what was VOICED teaches: *asterisked beats* are the narrator
        # naming souls for the audience, not a name said aloud in the room.
        _scan = _nk.strip_narration(_scan)
        # WHO SPOKE, for the line-hooks (identity by voice, doors WP4): the
        # player's own words when he spoke this turn, then the winner's.
        _voiced_nk = []
        if scan_prefix and player:
            _voiced_nk.append((player["id"], scan_prefix))
        _voiced_nk.append((winning_id, speech or ""))
        # A BITE'S TALK (V9): a masked victim may know the biter by the
        # voice — voiced words only, a known voice or a name said
        # (name_knowledge.voice_unmask); before the scan, whose name lesson
        # the mask would otherwise refuse.
        for _vspk, _vwords in _voiced_nk:
            try:
                _nk.voice_unmask(conn, _vspk, _vwords, listeners_nk, now_nk)
            except Exception as _vux:
                print(f"[names] voice unmask skipped: {_vux}")
        _nk.scan_text_for_names(conn, _scan,
                                participants_nk, listeners_nk, now_nk,
                                voiced=_voiced_nk)
        # A STATED FACT is the SPEAKER's own voiced words. `_scan` leads with
        # the lord's line (scan_prefix - right for NAMES, which any mouth
        # may say), so scanning it here would credit the winner with what
        # the LORD said: "you look forty" would teach her age.
        _nk.scan_text_for_facts(conn, _nk.strip_narration(speech or ""),
                                winning_id, participants_nk, listeners_nk,
                                now_nk)
    except Exception as e:
        print(f"[names/facts] turn scan skipped: {e}")

    # THE WORD (W4a): in a player parley, each executed `tell` act teaches
    # every soul in `listeners_nk` (except the speaker) via deeds.learn,
    # propagates cast names, and adds a narration deed when the player newly
    # learns it. Off-player (`player is None`), `turn["tells"]` is applied by
    # npc_scene after its speech guards.
    if player is not None:
        try:
            if getattr(sess, "ask_about", None) is not None:
                sess.ask_about = None
            if getattr(m, "parley_ask_about", None) is not None:
                setattr(m, "parley_ask_about", None)
            if _ask_matter_mine:     # a bystander's cut-in leaves the addressee's ask standing
                if getattr(sess, "ask_matter", None) is not None:
                    sess.ask_matter = None
                if getattr(m, "parley_ask_matter", None) is not None:
                    setattr(m, "parley_ask_matter", None)
                if getattr(m, "parley_ask_topic", None) is not None:
                    setattr(m, "parley_ask_topic", None)    # cases C5c: the topic goes with the ask
                if getattr(sess, "ask_topic", None) is not None:
                    sess.ask_topic = None
                if getattr(m, "parley_case_press", None) is not None:
                    setattr(m, "parley_case_press", None)       # cases C5d: the press goes with the ask
                if getattr(sess, "case_press", None) is not None:
                    sess.case_press = None
            if getattr(sess, "ask_news", False):
                sess.ask_news = False
            if getattr(m, "parley_ask_news", False):
                setattr(m, "parley_ask_news", False)
            # put to HIM: it stands until the one it was put to has spoken
            # (a bystander who won the turn does not wipe the charge).
            _pt_cur = (getattr(sess, "put_to", None)
                       or getattr(m, "parley_put_to", None) or {})
            if not _pt_cur.get("target_cid") \
                    or _pt_cur.get("target_cid") == winning_id:
                if getattr(sess, "put_to", None) is not None:
                    sess.put_to = None
                if getattr(m, "parley_put_to", None) is not None:
                    setattr(m, "parley_put_to", None)
        except Exception:
            pass
    if turn_tells and player is not None:
        try:
            from db import deeds as _deeds_tl
            from db import deed_record as _dr_tl
            from db import word_spread as _ws_tl
            from db import handshake as _hs_tl
            _pid_tl = player["id"]
            _mems_tl = set(getattr(sess, "members", None) or ())
            _spid_tl = getattr(sess, "player_id", None) or _pid_tl
            _w_tl = bool(getattr(sess, "whispering", False))
            if player_whisper_gate:
                _w_tl = _w_tl or bool(getattr(sess, "player_whispering", False))
            _listeners_tl = [
                c["id"] for c in all_chars
                if not _w_tl or c["id"] in _mems_tl or c["id"] == _spid_tl
            ]
            if _pid_tl not in _listeners_tl:
                _listeners_tl.append(_pid_tl)
            try:
                _drec_tl = dict(getattr(m, "door_parley", None) or {})
            except Exception:
                _drec_tl = {}
            _dp_tl = _drec_tl.get("cid")
            if (_w_tl and _dp_tl and not _drec_tl.get("door_open")
                    and winning_id != _dp_tl):
                _listeners_tl = [c for c in _listeners_tl if c != _dp_tl]
            _hearers_tl = [c for c in _listeners_tl if c and c != winning_id]
            if _hearers_tl:
                _inv_tl = _deeds_tl.cast_bulk(conn, turn_tells)
                _kname_tl = {
                    (r[0], r[1]) for r in _ws_tl._rows(
                        conn,
                        "MATCH (a:Character)-[:KNOWS_NAME]->(b:Character) "
                        "WHERE a.id IN $hs RETURN a.id, b.id",
                        {"hs": _hearers_tl})
                }
                _ntodo_tl = []
                _p_new_deeds = []
                for _did_tl in turn_tells:
                    from db import plots as _plots_cl
                    _cast_tl = _plots_cl.exposed_cast(
                        _deeds_tl.get(conn, _did_tl), _inv_tl.get(_did_tl, ()))
                    for _hc in _hearers_tl:
                        _new = _deeds_tl.learn(
                            conn, _hc, _did_tl, "told", now_nk,
                            queue=False, source=winning_id)
                        if _hc == _pid_tl and _new:
                            _p_new_deeds.append(_did_tl)
                        _ws_tl._queue_cast_names(
                            _hc, _cast_tl, _kname_tl, _ntodo_tl)
                    if _hearers_tl:
                        # a lapsed hush told is a broken confidence (W4b)
                        _ws_tl.on_told_by(conn, winning_id, _did_tl, now_nk)
                _ws_tl._flush_names(conn, _ntodo_tl, now_nk)
                for _did_tl in _p_new_deeds:
                    _d_obj = _deeds_tl.get(conn, _did_tl)
                    if not _d_obj:
                        continue
                    _cast_tl = _inv_tl.get(_did_tl, ())
                    _p_namer = _deeds_tl.viewer_namer(conn, _pid_tl)
                    _line_tl = _deeds_tl.render_known(
                        conn, _pid_tl, _d_obj, "told", now_nk,
                        namer=_p_namer, inv=_cast_tl)
                    if not _line_tl:
                        _line_tl = _dr_tl.render(
                            _d_obj, _cast_tl, nm=_p_namer,
                            viewer=_pid_tl, secret_ok=True)
                    _line_tl = (_line_tl or "").rstrip(".")
                    if _line_tl:
                        _spk_nm = winner.get("name") or "Someone"
                        # PROMPT TEXT — orchestrator owns wording
                        turn_deeds.append(_hs_tl.deed(
                            winning_id,
                            f"*{_spk_nm} tells you what they know: {_line_tl}.*",
                            "done"))
        except Exception as _tlx:
            print(f"[{tag}] tell act skipped: {_tlx}")
    if turn_put_to and player is not None:
        try:
            from db import deeds as _deeds_pt
            from db import word_spread as _ws_pt
            from db import handshake as _hs_pt
            _pid_pt = player["id"]
            _mems_pt = set(getattr(sess, "members", None) or ())
            _spid_pt = getattr(sess, "player_id", None) or _pid_pt
            _w_pt = bool(getattr(sess, "whispering", False))
            if player_whisper_gate:
                _w_pt = _w_pt or bool(getattr(sess, "player_whispering", False))
            _listeners_pt = [
                c["id"] for c in all_chars
                if not _w_pt or c["id"] in _mems_pt or c["id"] == _spid_pt
            ]
            if _pid_pt not in _listeners_pt:
                _listeners_pt.append(_pid_pt)
            try:
                _drec_pt = dict(getattr(m, "door_parley", None) or {})
            except Exception:
                _drec_pt = {}
            _dp_pt = _drec_pt.get("cid")
            if (_w_pt and _dp_pt and not _drec_pt.get("door_open")
                    and winning_id != _dp_pt):
                _listeners_pt = [c for c in _listeners_pt if c != _dp_pt]
            _hearers_pt = [c for c in _listeners_pt if c and c != winning_id]
            _spk_nm_pt = winner.get("name") or "Someone"
            for _pt_verb, _did_pt in turn_put_to:
                if _pt_verb == "admit":
                    if _hearers_pt:
                        from db import plots as _plots_cp
                        _cast_pt = _plots_cp.exposed_cast(
                            _deeds_pt.get(conn, _did_pt),
                            _deeds_pt.cast_of(conn, _did_pt))
                        _kname_pt = {
                            (r[0], r[1]) for r in _ws_pt._rows(
                                conn,
                                "MATCH (a:Character)-[:KNOWS_NAME]->(b:Character) "
                                "WHERE a.id IN $hs RETURN a.id, b.id",
                                {"hs": _hearers_pt})
                        }
                        _ntodo_pt = []
                        for _hc in _hearers_pt:
                            _deeds_pt.learn(
                                conn, _hc, _did_pt, "confessed", now_nk,
                                queue=False, source=winning_id)
                            _deeds_pt.set_belief(
                                conn, _hc, _did_pt, "certain", minute=now_nk)
                            _ws_pt._queue_cast_names(
                                _hc, _cast_pt, _kname_pt, _ntodo_pt)
                        _ws_pt._flush_names(conn, _ntodo_pt, now_nk)
                    _deeds_pt.set_belief(
                        conn, _pid_pt, _did_pt, "certain", minute=now_nk)
                    try:
                        from db import plots as _plots_pt
                        _plots_pt.on_plot_deed_confronted(
                            conn, _did_pt, _pid_pt, winning_id, "admit",
                            minute=now_nk)
                    except Exception as _pcx:
                        print(f"[{tag}] plot confront (admit) skipped: {_pcx}")
                    # PROMPT TEXT — orchestrator owns wording
                    turn_deeds.append(_hs_pt.deed(
                        winning_id, f"*{_spk_nm_pt} owns it.*", "done"))
                elif _pt_verb == "deny":
                    try:
                        from db import plots as _plots_pt
                        _plots_pt.on_plot_deed_confronted(
                            conn, _did_pt, _pid_pt, winning_id, "deny",
                            minute=now_nk)
                    except Exception as _pcx:
                        print(f"[{tag}] plot confront (deny) skipped: {_pcx}")
                    # PROMPT TEXT — orchestrator owns wording
                    turn_deeds.append(_hs_pt.deed(
                        winning_id, f"*{_spk_nm_pt} denies it.*", "done"))
        except Exception as _ptx:
            print(f"[{tag}] put_to act skipped: {_ptx}")

    # EPIC C7 part 3 - FACE-TO-FACE BLACKMAIL, both ways, for a player parley
    # AND a background scene (player is None). The ledger (blackmail_state) is
    # the truth: the demand stays 'open' across turns until the pressed soul's
    # OWN `comply` / `refuse` act settles it (ruling c7.0 A) - an ambiguous
    # line is never an auto-refusal, and a bystander speaking first changes
    # nothing. Only with no model (SOVEREIGN_NO_LLM) does the keyed rule speak
    # for the pressed soul on his turn. A demand put aloud with ears present
    # (anyone but the two of them hearing, a whisper keeping it among the
    # members) is itself a deed: blackmail.record_extorted.
    try:
        from db import blackmail as _bm_t
        from db import handshake as _hs_bm
        _mem_bm = set(getattr(sess, "members", None) or ())
        if player is not None:
            _mem_bm.add(player["id"])
        _bm_live = _bm_t.active_in_person_for_speaker(conn, winning_id, _mem_bm)
        # (1) overheard: who stood by while it was said
        # (player-less = npc_scene: ITS turn settles the answer, once, after its own cancellation / echo
        # guards - never here, on a turn whose speech may yet be dropped.)
        if player is None:
            turn_blackmail = []
        # a player's parley hears the demand ONCE, on the first turn it is spoken in: a later unrelated
        # un-whispered line does not retroactively make a whispered demand overheard
        if (_bm_live and not _bm_live.get("extorted_deed_id")
                and (player is None or not _bm_live.get("ears_checked"))):
            if player is not None:
                _bm_t._store(conn, _bm_t.get_demand(conn, _bm_live["id"]) or _bm_live, ears_checked=True)
            _w_bm = bool(getattr(sess, "whispering", False))
            if player_whisper_gate:
                _w_bm = _w_bm or bool(getattr(sess, "player_whispering", False))
            _spid_bm = getattr(sess, "player_id", None) or (
                player["id"] if player is not None else None)
            if player is not None:
                _aud_bm = m._room_audience("whisper" if _w_bm else None)
                if _aud_bm is not None:
                    from db import verb_law as _vl_bm
                    _lis_bm = sorted(
                        c for c in m._able_ears(_aud_bm)
                        if c and not _vl_bm._asleep(conn, c, now_nk))
                else:
                    _lis_bm = [c["id"] for c in all_chars
                               if not _w_bm or c["id"] in _mem_bm or c["id"] == _spid_bm]
            else:
                _lis_bm = [c["id"] for c in all_chars
                           if not _w_bm or c["id"] in _mem_bm or c["id"] == _spid_bm]
            try:
                _drec_bm = dict(getattr(m, "door_parley", None) or {})
            except Exception:
                _drec_bm = {}
            _dp_bm = _drec_bm.get("cid")
            if (_w_bm and _dp_bm and not _drec_bm.get("door_open")
                    and winning_id != _dp_bm):
                _lis_bm = [c for c in _lis_bm if c != _dp_bm]
            _ears_bm = [c for c in _lis_bm
                        if c and c not in (_bm_live["from_cid"], _bm_live["to_cid"])]
            if _ears_bm:
                _bm_t.record_extorted(conn, _bm_live, _ears_bm, now_nk)
        # (2) the pressed soul's own answer, else the keyed rule with no model
        if (player is not None and not turn_blackmail and _bm_live and _bm_live.get("role") == "target"
                and _bm_t._no_llm()):
            turn_blackmail.append(
                (_bm_t.npc_decide_response(conn, _bm_live["id"]), _bm_live["id"]))
        _spk_nm_bm = winner.get("name") or "Someone"
        for _bm_verb, _bmid in turn_blackmail:
            _bm_rec = _bm_t.get_demand(conn, _bmid)
            if not _bm_rec or _bm_rec.get("to_cid") != winning_id:
                continue
            _bm_res = _bm_t.settle_response(conn, _bmid, _bm_verb, now_nk)
            if _bm_res.get("ok") and _bm_res.get("narration"):
                # the instrument's third-person terms (blackmail.narrate_reply)
                turn_deeds.append(_hs_bm.deed(
                    winning_id, f"*{_bm_res['narration']}*", "done"))
            elif not _bm_res.get("ok"):
                print(f"[{tag}] blackmail {_bm_verb} not settled: "
                      f"{_bm_res.get('reason')}")
        # the charge on the session stands until the one it was put to speaks
        if _bm_live and _bm_live.get("role") == "target":
            if getattr(sess, "blackmail_put", None) is not None:
                sess.blackmail_put = None
            if getattr(m, "parley_blackmail_put", None) is not None:
                setattr(m, "parley_blackmail_put", None)
    except Exception as _bmx:
        print(f"[{tag}] blackmail act skipped: {_bmx}")

    # The hours accrue (db/familiarity.py). Counted with dialogue_time_cost —
    # the SAME call that advances the world clock — so the ledger and the clock
    # tell the same story about how long they stood there talking. Banked on the
    # session and settled onto the pair's edge at the close.
    try:
        sess.talk_minutes = (sess.talk_minutes or 0) + m.dialogue_time_cost(
            scan_prefix or "", speech or "")
        sess.talk_exchanges = (sess.talk_exchanges or 0) + 1
    except Exception as e:
        print(f"[facts] the minutes went uncounted: {e}")

    # Update Player Was Told system. It is a ledger of what the PLAYER was told
    # to their face; two NPCs gossiping in the buttery tell them nothing.
    for target_name, facts in (stated_facts.items() if player else ()):
        target_id = None
        for c in all_chars:
            if target_name.lower() in c["name"].lower() \
                    or c["name"].lower() in target_name.lower():
                target_id = c["id"]
                break
        if not target_id:
            for c in all_chars:
                if target_name.lower() in c["role_desc"].lower():
                    target_id = c["id"]
                    break
        if target_id:
            if target_id not in sess.was_told:
                sess.was_told[target_id] = {}
            for stat_key, stat_val in facts.items():
                if stat_val:
                    sess.was_told[target_id][stat_key] = {
                        "value": stat_val,
                        "told_by": winner["name"],
                    }
                    # ...and to the ledger, so it survives a restart (this was an
                    # in-process dict for its whole life). A CLAIM IS NOT
                    # KNOWLEDGE: stated_facts records what a speaker ASSERTED —
                    # lies included — so these ride via='claimed', are filtered
                    # out of learned_facts(), count toward no tier and unlock no
                    # field. They are only ever "Godwin told you she is fifty-six".
                    try:
                        from db import familiarity as _fam_c
                        _fam_c.ensure_fact(
                            conn, sess.player_id, target_id, stat_key,
                            via=_fam_c.CLAIMED, minute=now_nk,
                            source_id=winning_id, claim=stat_val)
                    except Exception as e:
                        print(f"[facts] claim not filed: {e}")

    # A soul who spoke has waited no turns, and the tally counts the speaking.
    if winning_id:
        try:
            sess.turns_since[winning_id] = 0
            sess.spoke_count[winning_id] = \
                int((sess.spoke_count or {}).get(winning_id, 0)) + 1
            # C5f: the chamber window's "spoken" is what a soul said AT THIS SITTING
            if getattr(sess, "formal", False) and _psess.formal_is_council():
                _psess.note_sitting_spoke(winning_id)
                if getattr(sess, "has_player", False):
                    _psess.note_floor_bids({})
        except Exception:
            pass

    # THE CHAIR'S WORD — the other half of select_speaker's recognition bypass,
    # which shipped reading a mark that NOTHING in the codebase ever set. The
    # bypass grants a recognized soul a floor-clearing bid; without a writer it
    # was unreachable, so "the chair keeps order" was a comment rather than a
    # mechanism, and a ten-seat table was owned by whichever officers had a
    # professional stake in the matter.
    #
    # Deliberately mechanical: no extra LLM call, no bracket the small model
    # under-emits. If the chair speaks a councillor's name, that councillor has
    # been called upon — which is what naming someone across a council table
    # MEANS. Longest match wins so "Joan Carter" is preferred over a bare
    # "Joan", and a 4-character floor keeps short common words from matching.
    if winning_id and getattr(sess, "formal", False) \
            and winning_id == getattr(sess, "chair_id", None):
        try:
            _raw_said = str(response_text or "")
            _SKIP_TOK = {
                "sir", "lady", "lord", "the", "of", "de", "fitz", "father",
                "brother", "sister", "master", "mistress", "dame", "count",
                "countess", "earl", "baron", "baroness", "duke", "duchess",
                "bishop", "abbot", "prior",
            }
            _SURNAME_PREFIX_OK = _SKIP_TOK | {
                "steward", "marshal", "chancellor", "chaplain", "spymaster",
                "constable", "castellan", "captain", "reeve", "sheriff",
                "bailiff", "goodman", "goodwife", "young", "old", "elder",
                "younger", "and", "but", "or", "nor", "for", "yet", "so",
                "if", "as", "at", "by", "in", "on", "to", "from", "with",
                "about", "what", "who", "where", "when", "why", "how",
                "will", "would", "shall", "should", "can", "could", "may",
                "might", "must", "does", "did", "do", "has", "have", "had",
                "is", "are", "was", "were", "let", "ask", "hear", "call",
                "tell", "speak", "answer", "now", "well", "then", "still",
                "surely", "perhaps", "indeed", "come", "wait", "hold",
                "see", "look", "listen", "pray", "please", "thank", "pardon",
                "forgive", "quiet", "silence", "order", "next", "first",
                "last", "only", "even", "also", "no", "yes", "aye", "nay",
                "not", "neither", "either", "both", "all", "some", "here",
                "there",
            }
            # Count shared surnames across seated members so an ambiguous
            # bare surname does not arbitrarily recognize one kinsman.
            _tok_counts = {}
            for _cid0 in list(sess.members):
                if _cid0 in (sess.player_id, winning_id):
                    continue
                _nm0 = str((npc_dict.get(_cid0) or {}).get("name") or "")
                _sig0 = [t.strip(",.").lower() for t in _nm0.split()
                         if len(t.strip(",.")) >= 4
                         and t.strip(",.").lower() not in _SKIP_TOK]
                for _t0 in set(_sig0):
                    _tok_counts[_t0] = _tok_counts.get(_t0, 0) + 1

            def _surname_ok(raw_text, match_obj, own_lower):
                prefix = raw_text[:match_obj.start()]
                # Look at the word immediately before the surname across spaces
                # only (no sentence/clause punctuation separating them).
                m_prev = re.search(r"([A-Za-z][A-Za-z'-]*)[ \t]+$", prefix)
                if not m_prev:
                    return True
                prev = m_prev.group(1)
                if not prev[:1].isupper():
                    return True
                pl = prev.lower()
                if pl in own_lower or pl in _SURNAME_PREFIX_OK:
                    return True
                # Immediately preceded by a DIFFERENT capitalized given name
                # (e.g. "Sebbi Thatcher" must NOT recognize Duncan Thatcher).
                return False

            _best, _blen = None, 0
            for _cid in list(sess.members):
                if _cid in (sess.player_id, winning_id):
                    continue
                _nm = str((npc_dict.get(_cid) or {}).get("name") or "").strip()
                if not _nm:
                    continue
                _sig = [t.strip(",.") for t in _nm.split()
                        if len(t.strip(",.")) >= 4
                        and t.strip(",.").lower() not in _SKIP_TOK]
                _own_lower = {t.lower() for t in _sig}
                _given = _sig[0].lower() if _sig else ""
                # 1. Full name match
                if len(_nm) >= 4 and len(_nm) > _blen:
                    if re.search(r"\b" + re.escape(_nm) + r"\b", _raw_said, re.I):
                        _best, _blen = _cid, len(_nm)
                        continue
                # 2. Individual name tokens (given vs surname)
                for _tok in _sig:
                    _tl = _tok.lower()
                    if len(_tl) < 4 or len(_tl) <= _blen:
                        continue
                    if _tok_counts.get(_tl, 0) > 1:
                        continue
                    _is_surname = (_tl != _given)
                    for _mo in re.finditer(
                            r"\b" + re.escape(_tok) + r"\b", _raw_said, re.I):
                        if _is_surname and not _surname_ok(_raw_said, _mo, _own_lower):
                            continue
                        _best, _blen = _cid, len(_tl)
                        break
            if _best:
                sess.recognized_id = _best
                print("[council] the chair recognizes "
                      f"{(npc_dict.get(_best) or {}).get('name')}")
        except Exception as exc:
            print(f"[council] recognition skipped: {exc}")

    # THE JOINER IS IN THE TALK.
    #
    # The bid prompt tells the model, in these words, that a passive who bids
    # >= 4 and wins "will transition to ACTIVE" (main.py, ATTENTION STATE
    # MECHANICS). It was not true. The winner was put in `pending` and left
    # there: the only doors out were an `approve_join` key the small model
    # under-emits, and /api/parley/allow_join, which the modern client never
    # calls (its only UI is the legacy embedded HTML). So a bystander could
    # out-bid the whole room, say their piece, and be a bystander again on the
    # very next turn, needing to out-bid it all over again to say a second.
    #
    # Winning the floor IS the joining. It runs here, AFTER the prompt was
    # built, so the joiner still reads their "you are stepping into a talk
    # already in progress" note on the turn they arrive.
    # A COUNCIL IS A CLOSED SESSION. Seating has always been governed —
    # SEAT_CAP, ADULT_AGE, ranks of note, and the hall is even cleared of the
    # unseated ten minutes before the hour — but NONE of that governed who
    # could later be pulled into the live conversation. A servant who wandered
    # back in during a two-hour sitting, or a child of the house, could be
    # hauled to the board by winning a bid as a passive (just below) or by
    # being named aloud (the bystander scanner further down). Reported from
    # play: "some servants and kids (kin) joined."
    #
    # At a formal sitting, only those with a seat may JOIN the talk. Everyone
    # else in the hall may listen; they have no standing to be drawn in. (The
    # lord addressing someone directly is left alone — a lord may speak to whom
    # he pleases at his own board, and that is his choice rather than a drift.)
    _formal_now_b = bool(getattr(sess, "formal", False))
    _seated_b = set(_psess.formal_seated() or ()) if _formal_now_b else set()

    if is_new_joiner and winning_id in sess.pending:
        if _formal_now_b and winning_id not in _seated_b:
            # No seat, no voice. The bid prompt invites a passive to bid >= 4
            # to join, which is right in a hall and wrong at a board — this is
            # the second door the unseated came through.
            sess.pending.discard(winning_id)
            print(f"[{tag}] {winner['name']} spoke up at the council but holds "
                  f"no seat — not made a member")
        elif _psess.has_room(sess.members):
            sess.members.add(winning_id)
            sess.turns_since[winning_id] = 0
            sess.pending.discard(winning_id)
            roster_events.append({"kind": "joined", "cid": winning_id,
                                  "how": "spoke up"})
            print(f"[{tag}] {winner['name']} won the floor and joins the talk")
        else:
            # The circle is full. They spoke this once; they are not made a
            # member over the cap, and the room opens when someone leaves.
            print(f"[{tag}] {winner['name']} spoke up, but the circle is "
                  f"full ({len(sess.members)}) — not made a member")

    # A BYSTANDER SPOKEN OF BY NAME IS OWED A ROUND — NOT A SEAT.
    #
    # The same mechanical scan as the chair's recognition above, and for the
    # same reason: a bracket the small model under-emits is no way to carry
    # a name spoken aloud. But that one iterates sess.members, so it could
    # only ever recognise souls already in the conversation.
    #
    # IT USED TO ADMIT THEM ON THE SPOT, and that was wrong twice over.
    # Being named is not being addressed — "I am handmaid to Lady Rhiannon"
    # is a fact about Rhiannon, not a word to her. And a soul made a member
    # in silence is not a new joiner when she finally speaks, so she never
    # got the joiner note and read the lord's earlier question as put to
    # her. Reported from play, 2026-09-11.
    #
    # So the mention ARMS ONE BIDDING ROUND (select_speaker reads
    # `sess.named`): she may step in by the ordinary passive door — bid 4
    # and win, which marks her pending and DOES deal the joiner note — or
    # she may hold her peace. Nor is she met: naming someone across a room
    # is not an introduction.
    #
    # The circle's cap still holds: at ten, a named bystander stays a listener.
    # ONLY HER SPOKEN WORDS, ONLY A NAME THAT IS THEIRS (bug inbox
    # 20261130-010604, user: "Did anyone say her name?!"). This read the
    # whole response_text - the beat and the deed lines too - and matched any
    # 4+ letter token of a bystander's name: "*Wulfrun de Mowbray takes Duke
    # Reynold de Mowbray's arm*" found "mowbray", and Angharad de Mowbray
    # "glanced over at the sound of her name" that nobody spoke. Now: the
    # speech, stage directions stripped, matched on the bystander's GIVEN
    # name or full name as whole words - never a surname the family shares -
    # and never a whisper, which a bystander does not hear.
    if winning_id and player and speech \
            and not getattr(sess, "whispering", False):
        try:
            from db import name_knowledge as _nk_b
            _said_b = _nk_b.strip_narration(str(speech)).lower()
            _cand_b, _len_b = None, 0
            for _oc_b2 in npcs:
                _cid_b = _oc_b2["id"]
                if _cid_b in sess.members or _cid_b == winning_id \
                        or _cid_b == sess.player_id:
                    continue
                if _formal_now_b and _cid_b not in _seated_b:
                    continue
                # Full name, style + given, or the given name alone, word-
                # bounded; a bare honorific or a shared surname never.
                _pat_b = _nk_b._name_pattern(str(_oc_b2.get("name") or ""))
                for _mb in (_pat_b.finditer(_said_b) if _pat_b else ()):
                    _c2 = _mb.group(0).lower()
                    if len(_c2) <= _len_b:
                        continue
                    if _spoken_of_not_to(_said_b, _c2):
                        continue
                    _cand_b, _len_b = _cid_b, len(_c2)
            if _cand_b:
                if not _psess.has_room(sess.members):
                    print(f"[{tag}] named bystander stays a listener: the "
                          f"circle is full ({len(sess.members)})")
                else:
                    sess.named.add(_cand_b)
                    roster_events.append({"kind": "named", "cid": _cand_b,
                                          "how": "named"})
                    print(f"[{tag}] {winner['name']} spoke of "
                          f"{(npc_dict.get(_cand_b) or {}).get('name')} by "
                          "name — a bid round is due")
        except Exception as _bnx:
            print(f"[{tag}] bystander recognition skipped: {_bnx}")

    # Increment silent turns for all OTHER active NPCs
    _formal = bool(getattr(sess, "formal", False))
    for active_id in list(sess.members):
        if active_id != sess.player_id and active_id != winning_id:
            sess.turns_since[active_id] = \
                sess.turns_since.get(active_id, 0) + 1
            # NOBODY IS SHOWN THE DOOR OF A MEETING FOR LISTENING TO IT.
            #
            # One speaker per turn resets only that speaker, so at a table of
            # ten every other member's counter climbs every single turn: the
            # sitting would mechanically shed its members from turn eight and
            # keep shedding, narrating each one "drifts out of the conversation
            # and begins studying the room's architecture". That is a fine line
            # for a hall and an absurd one for a council the lord summoned.
            #
            # In a formal sitting the wait is a CLAIM instead — select_speaker
            # reads the same counter as urge and pushes a quiet soul toward the
            # floor. Silence earns you a turn here, not an exit.
            if _formal:
                continue
            if sess.turns_since[active_id] >= 7:
                # Decay! Remove from active parley members
                sess.members.remove(active_id)
                if active_id in sess.turns_since:
                    del sess.turns_since[active_id]
                roster_events.append({"kind": "left", "cid": active_id,
                                      "how": "drifted"})

                # Add idle decay narrative to feed and witnessed_history
                decay_name = npc_dict[active_id]["name"]
                decay_narrative = random.choice([
                    "*{name} drifts out of the conversation and begins studying the room's architecture.*",
                    "*{name} falls into a quiet reverie, drifting out of the active conversation.*",
                    "*{name} steps back slightly, their attention wandering away from the parley.*",
                    "*{name} goes quiet, shifting their gaze and drifting to a passive stance.*",
                    "*{name} ceases speaking, quietly stepping back to observe.*",
                ]).format(name=decay_name)

                sess.history.append((decay_name, decay_narrative))
                for n in npcs:
                    if not sess.whispering \
                            or n["id"] in sess.members:
                        if n["id"] not in sess.witnessed:
                            sess.witnessed[n["id"]] = []
                        sess.witnessed[n["id"]].append(
                            (decay_name, decay_narrative))

    # Determine if we should mask speech for a passive player. (Off-player there
    # is nobody to mask it FOR — the scene is not being shown to anyone.)
    is_player_passive = bool(player) and (player["id"] not in sess.members)
    display_speech = speech
    if sess.whispering and is_player_passive:
        display_speech = "*whispering*"

    # The narrator must not out-know the player: the action channel (and any
    # *beat* smuggled inside the speech string) is stage direction written
    # with true names — swap a stranger's name for their descriptor before
    # anything is SHOWN. The name scan above already ran, so a name genuinely
    # spoken this turn is known by now and passes through untouched.
    display_action = action
    if player is not None:
        try:
            from db import name_knowledge as _nk_mask
            display_action = _nk_mask.mask_names_in_text(
                conn, player["id"], action, all_chars)
            if display_speech == speech:
                display_speech = _nk_mask.mask_names_in_text(
                    conn, player["id"], display_speech, all_chars,
                    spans_only=True)
        except Exception as e:
            print(f"[names] narration mask skipped: {e}")

    # Check who is still physically in the player's room and summarize
    # leavers in the background. A LEADER one door ahead is not a leaver —
    # they stepped out mid-sentence to walk the player somewhere (S6), and
    # a spurious LTM summary here would poison summarized_characters for
    # the rest of a walk that is still one conversation.
    if player:
        player_room = m.character_locations.get(player["id"])
        try:
            from db import idle_engine as _ie_lv
            _leading = _ie_lv.player_leaders()
        except Exception:
            _leading = set()
        # THE SOUL BEHIND THE DOOR (doors epic WP5) is no leaver: she answered
        # a knock and talks through the wood from her own room — so long as
        # she still stands in it.
        try:
            _door_rec = dict(getattr(m, "door_parley", None) or {})
        except Exception:
            _door_rec = {}

        # A TOWN STREET (db/earshot): here = in his earshot, not anywhere in the town.
        _se = getattr(m, "_street_ears", None)
        _ears_lv = _se() if _se is not None else None

        def _still_here(n):
            _r = m.character_locations.get(n["id"])
            if _r == player_room:
                return _ears_lv is None or _ears_lv.hears(n["id"])
            if _ears_lv is not None and _ears_lv.fort and _ears_lv.outside(
                    n["id"], m.character_locations):
                return _ears_lv.hears(n["id"])     # (P1b) the drawn castle's bailey
            if _ears_lv is None:
                from db import earshot as _ear_lv
                if _ear_lv.hamlet_speaker(player_room, n["id"], m.character_locations, getattr(m, "active_parley_members", None)): return True
            if _door_rec.get("cid") == n["id"] \
                    and _r == _door_rec.get("room"):
                return True
            if n["id"] in _leading:
                try:
                    return _ie_lv._hops(conn, player_room, _r) <= 1
                except Exception:
                    return False
            return False

        current_npcs = [n for n in npcs if _still_here(n)]
        if _ears_lv is not None:    # one who drifted out of earshot has not left the town
            # (live: one who walked indoors THIS turn has left, the entry snapshot aside)
            m.check_and_summarize_leavers(
                current_npcs, still_here=_ears_lv.bystanders_now(m.character_locations))
        else:
            m.check_and_summarize_leavers(current_npcs)

        # Multi-person parley handoff: the PLAYER is no longer where the talk
        # is, and 2+ members stand together in the room he left — the idle
        # engine carries their talk on without him.
        #
        # (2026-09-27) This used to test `player["id"] not in current_npcs`
        # — a list of NPCs, so ALWAYS true — or `leave_room`, which is the
        # SPEAKER's flag, not the player's. Every turn of any parley with two
        # NPCs spawned a phantom background scene in the player's own room,
        # which the next pulse closed again ("the lord joined them"): the
        # playtest printed it on every one of Isabella's turns. The explicit
        # leave paths (main /api/parley/leave) own the ordinary handoff; this
        # catches only a player who has walked out mid-talk.
        remaining_cids = [cid for cid in sess.members if cid != player["id"]]
        _rooms_ho = {m.character_locations.get(cid) for cid in remaining_cids}
        _talk_room = next(iter(_rooms_ho)) if len(_rooms_ho) == 1 else None
        _handoff = bool(len(remaining_cids) >= 2 and _talk_room
                        and _talk_room != player_room)
        # A COUNCIL SITTING IS NEVER HANDED TO A CHAT (council-absent P4): the
        # lord walking out mid-turn leaves the table to the absent driver,
        # which works the agenda; a background "talk" beside it would be two
        # tables in one hall.
        if _handoff:
            try:
                if (_psess.formal_is_council()
                        and _talk_room == _psess.formal_room()):
                    _handoff = False
                    from db import council_absent as _ca_ho
                    _ca_ho.begin(conn, list(sess.history))
                    # He walked out: he is EXCUSED, stamped as Take Leave
                    # stamps it, so walking back in rejoins him (Argon 10-21:
                    # unstamped, the driver ran with no excusal to end).
                    if _psess.formal_excused_at() is None:
                        from db import drama_engine as _de_ex
                        _psess.set_excused(_de_ex.now_abs(conn))
            except Exception as _cax:
                print(f"[{tag}] council driver handoff failed: {_cax}")
        if _handoff:
            try:
                from db import npc_scene as _ns_ho
                _scope_ho = _ns_ho.scene_scope_of(conn, _talk_room)
                if _scope_ho:
                    from db import drama_engine as _de_ho
                    now_min = _de_ho.now_abs(conn)
                    _ns_ho.handoff_parley_to_npc_scene(conn, _scope_ho, remaining_cids, _talk_room, now_min, sess.history)
            except Exception as _hox:
                print(f"[{tag}] handoff to background scene failed: {_hox}")

    # THE SLAIN LEAVE THE TALK — AFTER THEY HAVE SPOKEN (2026-09-17).
    #
    # The kill was written back at the roll, because the model had to be told
    # to perform a death the world already held. The ROSTER is the other
    # half, and its timing is the opposite: this turn's reply IS the victim's
    # last breath, so they may not be struck off the conversation until it is
    # in hand. Hence here, at the end, and not in _settle_violence.
    #
    # The leaving is the ordinary one — the member set the walk-out and the
    # decay both use, and a `left` roster event, so the box's roster stays as
    # honest as the wire. What is deliberately NOT done is idle_engine's
    # on_parley_exit: that hands a soul a turn to brood on the talk they just
    # left, and the dead have no turns. (death_engine.kill has already called
    # idle_engine.forget on them, severed LOCATED_IN and popped them out of
    # character_locations; the parley's own membership is the one thing it
    # does not know about.)
    #
    # And the CLOSE is not forced from here either: the caller already closes
    # a parley whose last NPC is gone (main's `active_npc_count == 0` path,
    # with its memories, reckoning and _clear_parley_state). Killing the only
    # soul in the talk empties the roster, so that existing door does it.
    if _violence and _violence[0].get("killed"):
        _slain_cid = _violence[0]["cid"]
        try:
            sess.members.discard(_slain_cid)
        except Exception:
            pass
        sess.pending.discard(_slain_cid)
        sess.turns_since.pop(_slain_cid, None)
        try:
            sess.named.discard(_slain_cid)
        except Exception:
            pass
        roster_events.append({"kind": "left", "cid": _slain_cid,
                              "how": "slain"})
        print(f"[{tag}] {_violence[0]['name']} is struck from the talk — slain")

    escalated_fight = None
    if _violence and _violence[0].get("escalate_fight") and not _violence[0].get("killed"):
        _ev_v = _violence[0]
        try:
            import fight_api as _fapi_esc
            from db import fight as _fight_esc
            if _fight_esc.current(conn) is None:
                _ef_events = []
                _ef_res = _fapi_esc.start_ambush_fight(
                    conn, _ev_v.get("attacker_cid") or (actor or {}).get("id") or "",
                    _ev_v.get("cid") or "", _ev_v.get("room_id") or "",
                    int(_ev_v.get("now_min") or 0),
                    crime_kind=_ev_v.get("crime_kind") or "bite",
                    stake=_ev_v.get("stake") or "drain",
                    locations=getattr(m, "character_locations", None),
                    masked=bool(_ev_v.get("masked")),
                    events_out=_ef_events)
                if isinstance(_ef_res, dict) and _ef_res.get("ok"):
                    escalated_fight = _ef_res
                    if _ef_events:
                        _ev_v.setdefault("events", []).extend(_ef_events)
                    end_parley_requested = True
                    print(f"[{tag}] ambush escalated to fight ({_ev_v.get('crime_kind')})")
        except Exception as _efx:
            print(f"[{tag}] ambush fight escalation skipped: {_efx}")

    # THE WIRE POSE READS THE ONE RESOLVER (db/body_truth) — the same answer
    # the room roster and the next prompt's body line give — so the client
    # walks her to the place the book holds, slot and all (`station_id`
    # `<asset>:b`), and knows who shares it.
    if turn_pose is not None:
        try:
            from db import body_truth as _bt_tp
            _t_tp = _bt_tp.body_truth(conn, winning_id, sess, M=m,
                                      is_player=False)
            if _t_tp:
                turn_pose = {
                    **turn_pose,
                    "station_id": (_t_tp.get("station_id")
                                   or turn_pose.get("station_id")),
                    "slot": _t_tp.get("slot") or turn_pose.get("slot"),
                    "kind": _t_tp.get("kind") or turn_pose.get("kind"),
                    "sharing": list(_t_tp.get("sharing") or []),
                }
        except Exception as _tpx:
            print(f"[{tag}] turn pose truth skipped: {_tpx}")

    _tails_out = []
    try:
        from db import idle_engine as _ie_t_chk
        _tails_cids = _ie_t_chk.player_tails()
        for _tc in _tails_cids:
            try:
                _t_row = conn.execute("MATCH (c:Character {id: $id}) RETURN c.name", {"id": _tc})
                _t_nm = (_t_row.get_next()[0] if _t_row.has_next() else None) or "someone"
            except Exception:
                _t_nm = "someone"
            _tails_out.append({"id": _tc, "name": _t_nm})
    except Exception as _tex:
        print(f"[names] tails payload generation skipped: {_tex}")

    # THE LORD'S PLOT PUT TO A SOUL is a one-turn ask: whatever the turn came to (no structured answer, a fallback line, a
    # witness who spoke instead), it does not stay armed for the next. Put aloud, the room still heard the scheme named.
    # THE LORD'S OFFER TO STAND GODFATHER is a one-turn ask too: answered or not, it does not stay armed.
    try:
        if getattr(m, "parley_rite_ask", None) and player is not None:
            setattr(m, "parley_rite_ask", None)
    except Exception as _rlx:
        print(f"[{tag}] godfather ask not cleared: {_rlx}")
    try:
        if getattr(m, "parley_concubine_ask", None) and player is not None:
            setattr(m, "parley_concubine_ask", None)
    except Exception as _clx:
        print(f"[{tag}] concubine ask not cleared: {_clx}")
    try:
        _pa_left = getattr(m, "parley_plot_ask", None)
        if _pa_left and player is not None:
            setattr(m, "parley_plot_ask", None)
            if not _pa_left.get("whispered") and _pa_left.get("plot_id"):
                from db import drama_engine as _de_pl
                from db import plot_schemes as _ps_pl
                for _bc in _pa_left.get("earshot_cids") or ():
                    if _bc and _bc not in (player["id"], _pa_left.get("to")):
                        _ps_pl._learn_quiet(conn, _bc, _ps_pl.begun_deed_id(_pa_left["plot_id"]), "saw",
                                            _de_pl.now_abs(conn), source=player["id"])
    except Exception as _plx:
        print(f"[{tag}] plot ask cleanup skipped: {_plx}")

    return {
        "thought": thought,
        "action": action,
        "display_action": display_action,
        "speech": speech,
        "display_speech": display_speech,
        "move_to": move_to,
        # who-moves audit 2026-10-12: the cid an [approach X] walks up to,
        # so the client moves HER body to that soul. Null when she
        # approaches the lord (the client's own lord-ward step) or nobody.
        "approach_cid": (_approach_tid if move_to == "approach"
                         and _approach_tid
                         and _approach_tid != (player or {}).get("id")
                         else None),
        "leave_room": leave_room,
        "emote": turn_emote,
        # [gaze at X]: who or what the body turns toward — the client
        # resolves the name against the player, the room and its furniture.
        "emote_at": turn_emote_at,
        # [touch X] / [punch X]: the client stages the approach, the reach,
        # and the receiver's answer (a stagger for a blow, a flush for a
        # tenderness).
        "contact": turn_contact,
        # A two-body reach aimed at the PLAYER: the chips arm answer TOKENS
        # ([take the embrace] / [step back]) — the player IS the reply.
        "contact_offer": turn_contact_offer,
        # cases C5b: {by, by_name, choice_id, label, spec, matter_id} or None - the client's chip
        "lead_offer": turn_lead_offer,
        # cases C5c: {case_id, topic, kind, by, by_name, refs_named} or None
        "testimony": turn_testimony,
        # An accepted walk offer with the lord in the pair (P2): the client
        # walks him to {place_id} with the partner at his side.
        "walk_together": turn_walk_together,
        # The way the lord was just told (Q2): {settlement_id, lot}, or None.
        "learned_place": turn_learned_place,
        # Held-pose churn this turn (the pose epic): the client sets both
        # bodies' postures on engage and releases them on break.
        "pose_engaged": turn_pose_engaged,
        "pose_broken": turn_pose_broken,
        # The `face` act's turn of the speaker's body (db/bind_gate.face):
        # {"cid", "facing": away|toward, "to": cid|None} or None.
        "facing": turn_facing,
        # The `place` act's placement of the speaker's body
        # (db/bind_gate.place): {"cid", "do": front|behind|beside, "to": cid,
        # "place_lying": bool} or None.
        "place": turn_place,
        # The player's reach, answered: accepted or refused, with the beat.
        "reach_verdict": turn_reach_verdict,
        # An arm-wrestle HELD this turn, whoever wrestled: {winner, loser,
        # wager, margin} or None. The client stages any bout in the room.
        "bout": turn_bout,
        # THE DEEDS (deed channel A2): every executed act of the speaker, the
        # handshake's outcome and any let-go, in order, for the box —
        # [{"who": cid, "text": third-person line, "style": done|declined}].
        # True names; main masks them for the player's eyes.
        "deeds": turn_deeds,
        "actions": turn_actions,
        "roll": turn_roll,
        # An NPC's `attempt` act ON THE PLAYER, when its dice are his to see
        # (a deception that landed never shows): the same shape as `roll`,
        # plus `by` (the attempter's cid) and `breakdown`. `roll` stays the
        # player's own attempt — the toll bar reads it as his.
        "npc_roll": turn_npc_roll,
        # The PLAYER'S own body, when the referee was the one who saw it move
        # (the prose matcher having missed). Same shape as chat's `act` key —
        # the endpoint merges it there so the client stages it exactly as a
        # typed act.
        "player_act": player_act,
        "deep_prompt": deep_prompt,
        "end_parley_requested": end_parley_requested,
        # A background scene's asks to join (scene_acts only): cids, for
        # npc_scene to put through its own door. Empty everywhere else.
        "invited": turn_invites,
        "is_new_joiner": is_new_joiner,
        "roster_events": roster_events,
        # The player's own hand, settled (2026-09-17): {"killed", "cid",
        # "name", "events", "contact"} when a typed deed of the body landed,
        # None otherwise. The endpoint ships `events` (the crime lane's own
        # journal lines — the hue, the body found) and stages `contact` the
        # way it stages a [punch]. The roster has already been emptied of a
        # slain soul above.
        "violence": (_violence[0] if _violence else None),
        "escalated_fight": escalated_fight,
        # Walk-and-talk S6: [follow me] asks the player along (the client
        # offers the chip); [go to X] resolved means the walk has begun.
        "lead_request": ({"cid": winning_id, "name": winner["name"],
                          # her lead answers HIS standing request for a room
                          # (R-P4 5): the client draws it even when he walks
                          # behind another soul
                          "answers_request": _req_match is not None}
                         if turn_lead else None),
        "goto": turn_goto_resolved,
        # The lord bade his own page fetch someone: the client opens the SAME
        # picker the right-click opens, and the chosen name posts to
        # /api/errand/fetch with in_parley — one errand lane, named not guessed.
        "fetch_prompt": fetch_prompt,
        # The Stage M4: what the speaker's brackets truly did — the client
        # walks the wisp to the furnishing / swings the leaf.
        "pose": turn_pose,
        "door_act": turn_door_act,
        "tails": _tails_out,
        "tells": turn_tells,
    }


# resolve_turn IS resolve_turn_steps, driven to its end on the calling thread - so
# introspection (inspect.signature, and the probes that pin the turn engine by
# reading its source: council_probe, intent_probe, parley_first_probe) reads the
# real body, not the two-line driver.
resolve_turn.__wrapped__ = resolve_turn_steps
