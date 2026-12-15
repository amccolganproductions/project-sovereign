# Walk together, by consent

User design, 2026-10-11 (after Nesta took the lord's arm and walked off alone, 924da20).

## The law

1. **Two holds walk:** arm-in-arm and hand-in-hand. Both are *walking holds*. Every other hold
   (embrace, kiss, dance, lie_beside, couplings) stays stationary and ends on a walk, as today.
2. **A walking hold moves only by consent.** Either partner may propose walking to a place. NOBODY
   moves — not the proposer either — until the partner answers. Accept: both walk there together.
   Decline: both stay where they are, still holding; her words say why.
3. **To go alone, let go first** (the existing `let_go` / Let go chip), then walk.
4. **In a talk, walking is a chip for the lord** (user, 10-11). Right-click → "Move here" (and
   door "Walk through", stairs, a left-click on the floor) while a parley is open does NOT move
   him: it ARMS a Walk chip, sent with his next line like every other deed. Also a "Walk to…"
   chip (place picker) in the parley drawer.
   - Not in a hold: on send, his line is said, then he walks; leaving the room ends the talk as
     walking out does today. Within the room he simply moves.
   - In a walking hold, to another room: the sent chip IS the proposal; he does not move until she
     answers. Within the room the pair moves together freely (hold lock) — no offer.
   - **No talk open: Move here stays instant**, as today (user's choice). In a walking hold with no
     talk open, a move to another room opens the talk with the partner and arms the walk chip
     there (it cannot be instant: she has to agree).
5. **Whoever offered the hold leads the pair** (user's standing rule, like a follow). For a pair
   with the lord, the CLIENT walks the lord's body and the partner is locked at his side either
   way (steerHoldLock); "leading" means whose proposal chose the destination. For NPC↔NPC pairs
   the leader's feet carry the partner (one mover carries the party).
6. **NPC↔NPC pairs walk too**, by the same proposal-and-answer.
7. **A talk that ends releases EVERY hold** (user, 10-11) — the lord's parley AND an NPC↔NPC
   scene. Immediately, or, for a pair the talk left abed (the proposition's hour, `npc_scene`
   ~1143 `next_after = t0 + 60`; the fade's `FADE_MINUTES = 60`), when that hour is up. This
   includes arm-in-arm (today it deliberately survives the close, main ~9839) — so there is no
   hold without a talk, and no "moving in a hold with no talk open" case.
8. **Hand in hand is ONE hand in ONE hand** (user) — the romantic twin of arm-in-arm. The
   `handhold` rig (render/pose.ts ~466) reaches BOTH hands out because it does not know the
   partner's side; feed it the side (`armSideFor`) so only the near hand reaches. Same for
   `seat_hands`/`rest_hands`. A look change: A/B screenshots before merge.

## Decisions (after the Fable review, 10-11)

- D1. Lord pairs: no new "abreast lead" lane. When the lord accepts HER proposal, the client
  walks the lord to her place with her locked at his side — side by side, nobody visibly leads.
- D2 (REVISED — the review's BLOCKER). hold_hands STAYS in `_held_poses`; arm stays in the abreast
  follow note. Moving hand-in-hand into the note would kill the lord's hand rig (`pose_of` only
  answers the note on the FOLLOWER, idle_engine ~6943; roster `pose_with` = `pose_of(player)`),
  pose variants, walk-off grace, hold persistence and intimacy. Instead ONE predicate,
  `idle_engine.walking_hold_partners(cid)`: the union of an abreast follow note (EITHER side) and
  a `_held_poses` entry whose verb is in `WALKING_HOLDS`. Every "walks together" test goes
  through it (one question, one place — the one-store rule is met by one accessor, as `pose_of`
  is for reads).
- D3. NPC proposal channel = her existing `go` / `lead` act aimed at a place WHILE in a walking
  hold with the one she speaks to. Becomes an offer to her partner; no new grammar act. The lord's
  proposal = a new player token `{verb: "walk", place_id}`; the NPC answers with the existing
  `reply_to_offer` key (reach verb `walk` + place).
- D4. No body freeze machinery: the walk is not started until the answer settles.
- D5. A walking hold does not expire on a timer mid-walk: arm's `max_min=240` would silently drop
  her mid-stroll (idle_engine ~6556). While a walking hold stands, no expiry; it ends by
  let_go, death, journey, or a stationary change the bind table ends.

## Phases

### P1 — walking holds walk (backend, Sonnet)
- `WALKING_HOLDS = ("arm", "hold_hands")`, one place. `walking_hold_partners(cid)` as D2.
- Route through it: `_on_lords_arm` (924da20 guards, parley_turn) → any walking hold with the
  addressed partner; `player_api._walk_off` exemption (~6202); league veto (`_league_pick`
  ~11534) and `_needs_forced_lane` (~11277) — anyone in a walking hold (either side) is spoken
  for; the roster gains `hold` (verb) from it; the two-arm cap refusal (main ~23218) counts
  hand partners too.
- `bind_rules`: hold_hands `walk`/`leave` → solo (like arm).
- `_advance_poses` (~7055): a WALKING hold whose participants all stand in one room is NOT
  broken — re-stamp `room`. (Today "together" only decides the coupling roll; the pose ends.)
- `_move_parley_hook` (main ~10040): the lord's travel carries his `_held_poses` hand partner
  across the threshold, as it carries tails.
- `handshake.settle` arm, NPC↔NPC: the ANSWERER follows the OFFERER (abreast). The note must
  survive `_advance_follows`' parley check (~6539-6549 ends an in-parley follower unless
  `is_player`/`on_lost=="end"`/summons/errand): give it `reason="hold"` and teach that check.
- `release`: an NPC leader (arm) can let go; hold_hands already symmetric.
- D5 expiry for arm notes in a walking hold.
- Law 7: the lord's parley close (main ~9839-9848) ends EVERY hold incl. arm (after
  `_close_couplings`); npc_scene's close (~1131) ends the pair's holds too — at once, or for a
  pair abed, at `next_after` (a pulse check). Retire `except_arm` callers accordingly.
- Carry: a NEW carry in `_advance_gotos`' step — when a walking-hold leader steps, a partner who
  stands in the leader's from_room and whose hold names the leader moves in the same step, door
  asked via `_door_allows`. The tow's "both halves agree" test is REPRODUCED, not moved; the
  search-lane tow is untouched.
- Goto pause (~7801): `_advance_gotos` parks a parley member's goto (only `scene_walk` exempt).
  Exempt a new `walk_together` purpose so an NPC↔NPC walk agreed in the lord's parley moves.
- Persistence: `scene_company` saves player follows only; add the hold kind; NPC↔NPC arm notes
  ride the same save (or `restore_holds` — whichever already round-trips; probe it).
- Probe: new `walking_hold_probe.py` (hand-in-hand pair crosses a door and is still held; NPC
  leader carries partner; league skips both; parley does not tear the NPC↔NPC note) + touched:
  handshake, abreast, bind_rules, company_reload, tow, hold_persist.

### P2 — the walk offer (backend, Sonnet)
- Lord → NPC: token `{verb:"walk", place_id}` in `_execute_player_tokens`; a BODY MOVE in
  `_is_body_move` (~22937) so it does not stack with a sit. In a walking hold with the addressed
  NPC and a different reachable room → `reach = {verb:"walk", target_cid, place_id, place_name}`;
  her `reply_to_offer` settles it. Accept → the turn carries `walk_together: {place_id,
  place_name, with:[cid]}`. Decline → fixed narration deed line; hold kept. Not in a hold, or the
  same room → the turn carries `walk_self: {place_id | point}` for the client to perform.
- NPC → lord: in a walking hold with the lord, her `go`/`lead` to another room becomes
  `turn.contact_offer = {verb:"walk", from_cid, place_id, place_name}`; no leave_room, no solo,
  no lead chip. Built at the 924da20 guard (~4198), which must also WIN over the `_req_match`
  override (~4246) and keep the `npc_order`/`errand_exit`/`fetch_prompt` exclusions. A formal
  session (council) never turns a `go` into a walk offer.
- `_pending_reach["offer"]` is ONE slot (main ~22887) lapsing after one player turn: a walk
  offer must not evict a pending hold offer silently — newest wins and the evicted one gets its
  lapse line (or refuse the walk offer while another is pending; pick one and say which).
- **P2 decision (built):** a walk offer is REFUSED while another offer is pending (`_pending_reach`
  for the lord; one waiting offer per target for NPC↔NPC) - her `go` is dropped with a log line,
  the older hold offer is never evicted. Whoever proposes leads for THAT walk (an arm note the
  other way round is re-pointed by `idle_engine.begin_walk_together`).
- NPC → NPC in a parley: `hold_offer`/`take_offer` carry `place_id`; accept → leader's
  `walk_together` goto + carry (P1).
- npc_scene `_begin_walk` (~2123) for a held pair: leader's goto + carry; `_walk_tick`
  (~2176) and `_arrive`/`_drop_walk_goto` accept a carried follower with no goto of her own.
- Deed lines (contact_engine `_DEED_LINES_MORE`): walk offered / accepted / declined — narration.
- Probe: extend walking_hold_probe (offer both ways, accept, decline, evicted offer, scene pair).

### P3 — prompts (Opus, me)
- dialogue_prompts static schema: in a walking hold a go/lead is an ask; let_go to go alone.
- pose_block tail for a walking hold; reach_block `walk` line; npc_scene WALK_INVITE for a held
  pair. Volatile values stay in the tail (CACHE LAW).

### P4 — client: walking is a chip in a talk (Sonnet; Opus if it fails)
- Precedent: door verbs and floor poses already ARM chips in a parley (`doorVerb` ~15036,
  `floorPose`/`armedFloorAt` ~15073, executed in `onPlayerAct` ~11489). Follow it.
- While a parley is open: floor click, right-click Move here, door Walk through, stairs → ARM a
  Walk chip `{verb:"walk", place_id | point}`; plus a "Walk to…" chip (place picker =
  `folio.places()`) in the Body drawer. `folioDeeds.isBodyMove` knows `walk`.
- The click-time `followMode.stop('own course')` (~15158, tryDoor ~13762, stairs ~18358) and
  `stopWalking()` (~15150) move to EXECUTION time, not arm time.
- On the turn's return: `walk_self` → perform the walk as the input would have
  (walkToRoomAndEnter / walkTo); the talk ends or continues exactly as walking does today
  (`_move_parley_hook` keeps it when someone is carried). `walk_together` → walkToRoomAndEnter
  to the place; the partner is locked at his side. Decline → nothing moves.
- Offer banner for `walk` ("Nesta would walk with you to the Council Hall": Go together / Stay).
- No parley open: movement stays INSTANT (law 7: no hold outlives its talk).
- Untouched (stay instant): followMode lead legs (~16892), `approachNpc` walk-to-talk (~13831),
  `stepOutside`/Backspace (~7796), `walkThenAct` door-act approach.
- holdLock: read the roster `hold`; hand-in-hand keeps its rig via `pose_with` (unchanged by D2).
- Law 8: one hand in one hand — the rig takes the partner's side; A/B shots via look_bench.

## Must not change
- The tow's "both halves agree" check; walk-only stepping (one room per pass, every door asked);
  `_move_parley_hook` owner-door pass; FollowMode armed only by a clicked offer chip.
- Stationary holds' bind table rows. The same-turn order (accept settles first, parley_turn ~2500).
- `OFFER_WHATS == HANDSHAKE_WHATS == _OFFER_WHATS` (probes pin it) — `walk` is NOT a deed of two
  bodies; it does not join those lists.

## Testing
Each phase runs only its own probes + tsc. Full suite once by Opus before merge. Hand-test (pulse
and feel are out of automation's reach): offer arm → propose a walk both ways, decline both ways,
let go and walk alone, hand-in-hand walk through a door, NPC couple strolling in a scene.
