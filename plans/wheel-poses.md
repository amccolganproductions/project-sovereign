# Wheel poses — the person wheel gets Friendly / Romantic / Mean / Pose, an Action tab, and placements

User asks (2026-10-07):
1. touch, peck, stroke, caress are simple one-sided acts (TENDER_HANDS, no handshake) — move them out of
   the parley Offer drawer onto the person wheel.
2. stroke and caress are mechanically identical (same love/stress, same minor fence, same prompt line;
   only the arm animation and the verb word differ) — FOLD stroke into caress.
3. Person wheel: categories Friendly (Bow, Curtsy, Touch, Peck), Romantic (Caress), Mean (unchanged),
   Pose (Face away [rename of Turn away], Face towards, Stand in front, Stand behind, Side by side).
4. Placements must work standing AND lying (when the other is lying too).
5. NPCs get the same placements as a parley act, in their prompts.
6. A parley button "Action" before Body…: opens the partner's person wheel; with several members, a ring
   of members first.

## Contract shared by all builders

Token (player, armed in the parley pen, rides Send):
  `{ verb: 'place', do: 'front' | 'behind' | 'beside', target_cid }`
NPC act (structured parley act): `{ "verb": "place", "do": "front"|"behind"|"beside", "target": <person id> }`

Server pose record (pose_book, beside the existing `facing`/`facing_to`):
  `place` ('front'|'behind'|'beside'|None), `place_to` (cid|None), `place_lying` (bool).
body_truth exposes them on the character pose payload as `place`, `place_to`, `place_lying` — only when
`place_to` is present in the same room. Client type: `Character.pose.place?`, `.place_to?`, `.place_lying?`.
NPC parley turn payload adds `place: { cid, do, target_id, lying } | null`.

Rules (bind_gate.place — the ONE door, used by the player token and the NPC act):
- No target / target not in the actor's room → refused.
- Actor in any held pose (bound_pose) → refused "Not while you are held." (let go first).
- LYING mode when both lie: both records verb 'lie' and (same bare bed asset — station ids share the part
  before ':' — or both `ground == 'floor'`). Target lies but they do not lie together → refused
  (use the Lie beside offer — that is the consent door into someone's bed; placements never bypass it).
- Lying `front`/`behind` with `contact_engine.romance_barred` → refused "That is not for a child."
  Lying `beside` is allowed (they already share the bed or floor).
- STANDING mode otherwise: if the actor sits/kneels/lies, they rise (pose_book.hold_floor(...,'stand'),
  exactly as the parley approach path does), then are placed. A seated/kneeling target is fine.
- Sets facing: standing front/behind → facing 'toward' target; lying behind → 'toward'; lying front →
  'away' from target; beside (both modes) → facing cleared (same heading as the target).
- Cleared wherever facing is cleared today, plus: the actor claims a station, walks (approach/withdraw/door),
  follows, enters a handshake pose, or leaves the room.
- No feelings move. A placement is a body deed: its line is filed like the approach line
  (`_file_body_deed(..., box=False)`) so the next speaker reads it.

Lines (fixed narration — allowed; never a soul's spoken line). bind_rules.place_line(do, lying, nm, tnm):
- standing: front `*{nm} steps in front of {tnm}.*` · behind `*{nm} steps behind {tnm}.*` ·
  beside `*{nm} comes to stand at {tnm}'s side.*`
- lying: front `*{nm} settles close before {tnm}, back turned to {tnm}.*` · behind
  `*{nm} settles close behind {tnm}.*` · beside `*{nm} lies at {tnm}'s side.*`

Client geometry (fwd(yaw) = (sin, 0, cos); side(yaw) = (cos, 0, -sin)):
- standing front: T.anchor + fwd(T.yaw)*0.75, face T. behind: T.anchor - fwd(T.yaw)*0.7, face T.
  beside: T.anchor ± side(T.yaw)*0.6 (the side nearer the actor), face T's heading. Clamp to walkable
  floor (nav). Distances ≥ 0.6 so the 0.5 m resting de-overlap push never fights it.
- lying on the same bed: the actor stays in its own slot; behind → roll onto the side facing T
  (side_r/side_l), drawn 0.05 toward T; front → roll onto the side facing AWAY from T, drawn 0.05;
  beside → plain 'rest'. Floor: beside = T.anchor ± side*0.6 lying, front/behind likewise with the roll.
- Steering: ONE loop (every 250 ms) places every figure (player and NPCs) whose pose carries a placement:
  skip when the figure or target is walking, following, held, or the target is > 3 m away; walk/amble
  there when > 0.3 m off. placeLive and roster reconcile must not yank a placed figure.

Stroke fold: client drops the Stroke tile; server maps `stroke` → `caress` at player-token ingest and at
NPC act/bracket parse; deed_menu stops offering `stroke`; prompt line names caress alone. The sets that
still list stroke (ROMANTIC_TOUCHES, TENDER_TOUCH_VERBS, eyeshot) stay — harmless legacy acceptance.

## Builders (file ownership)
- A (client menus): game/src/core/wheelMenu.ts, game/src/ui/folioDeeds.ts, game/src/ui/DialoguePanel.ts.
- B (server): backend/db/bind_gate.py, pose_book.py, body_truth.py, bind_rules.py, deed_menu.py,
  backend/dialogue_actions.py, backend/parley_turn.py, backend/main.py (token branch, stroke alias),
  new backend/db/place_probe.py.
- C (client stage): game/src/tiers/InteriorTier.ts, game/src/net/BackendAPI.ts.
- Orchestrator: prompt text (backend/dialogue_prompts.py and the body lines), audits, merge.

## Review decisions (Gemini adversarial review, 2026-10-07) — these OVERRIDE the text above
1. "Lying" = record kind 'rest' OR verb 'lie' OR stance_for(name)=='rest' OR ground in ('floor','ground').
   Schedule-assigned sleepers have verb None. Floor-together = both have a `ground` value.
2. A player floor-click walk clears the player's placement: client clears its local pose fields at once;
   the server clears `place` in player_api.set_player_pose when a pose post moves the player > 0.3 m.
3. placeLive: a placed NPC's spot is its placement anchor — skip crowdFor/driftAround for it.
4. steerBindShapes' turned-away branch skips lying bodies (kind rest family / place_lying).
5. NO draw-in when lying (slots are 0.6 m apart; the de-overlap push starts at 0.5 m). Floor lying offset 0.6.
6. steerNpcTails skips an NPC with a placement; steerFollow skips the player with a placement. (And
   following clears a placement server-side.)
7. Person wheel minor fence: Romantic shows only when the NPC is a parley member NOT flagged minor
   (DialoguePanel.isMinor(cid) === false). Unknown → hidden (fail closed, like romance_barred).
8. deed_menu: while the speaker lies, `place`'s `do` enum is ["beside"] if romance is barred between the
   speaker and ANY person in the room; else all three.
9. Target lifecycle: pose_book drops every placement pointing AT a cid whenever that cid's record is
   replaced (claim, hold_floor), released, or moved rooms. body_truth emits a placement only if place_to
   is in the same room.
10. A landed blow (strike: punch/slap/shove/kick/push) clears placements of striker and struck.
11. place/place_to/place_lying live ON the pose_book record (claim/hold_floor overwrite → cleared).
    Add pose_book.set_place(...) and pose_book.clear_placement(conn, cid).
12. Prompt rendering (main.py body_block ~6862 and other-bodies lines ~6920) — ORCHESTRATOR does it.
13. Turn payload: `place: { cid, do, to, place_lying } | null` (matches turn.facing's `to`). Client types
    go on RoomNpc['pose'] and RoomPlayer['pose'] in BackendAPI.ts.
14. Placement deed lines file with box=True (like bind_gate.face), not box=False.
15. Stroke fold: deed_menu TOUCH_DOS drops 'stroke'; update minor_fence_probe.py and body_beat_probe.py
    assertions; 'stroke' still parses as an alias → caress.
