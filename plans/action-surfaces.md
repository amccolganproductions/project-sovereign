# Action surfaces — each finds its purpose (playtest 2026-10-04, item 5 + 6B/6C)

Branch `action-surfaces`, worktree `.claude/worktrees/action-surfaces`, cut from
`playtest-1004b` (which already carries the Lie-together pickOffer fix).

## The three surfaces, by job

| Surface | Job | Keeps / gains | Loses |
|---|---|---|---|
| **Right-click** (ContextMenu) | the WORLD and your standing with a person, not a conversation | Speak with / Approach / Bring into the talk; Dossier; **Give an order…** (opens the parley, Command tab open, To = them); Gestures… (opens the wheel); doors (walk-then-act); stairs; items; wardrobe; listen; floor: Move here, **Sit here, Lie here**, Do something…; **covert crimes on someone NOT in your talk** (immediate) | drama verbs; Request they follow / Bid them stay; page errands (fetch, word, attend, wait, give leave); crimes on a talk member |
| **Wheel** (RadialMenu) | YOUR BODY | self: postures, stretch, dance a step, pray, **drink, eat, dress…, undress, dress again**; object: every station verb (one item list for middle- and right-click, in and out of a parley), sit/lie beside X; person: bow, curtsy, **turn away / face them, let go, shift positions**, contempt (**slap, shove, push away** — no roll) | punch, kick (→ Attempt › Violence › A blow, which already exists); Friendly/Romantic offer rings (→ parley Offer tab; one wedge "Offer…" opens it); duplicate altar wedge |
| **Parley box** (folio) | THE CONVERSATION | Emote; Offer (hug = friendly, one turn; embrace = romantic, lasting); Attempt (+ **Lift their purse**, **Plant something**; Violence and Bite stay); Command (+ **Send with a word**, **Attend me**, **Wait here / without**, **Give leave till the morrow**; Follow me / As you were absorb the follow requests); **Matters** tab (the drama verbs, all as chips); Voice | the Do tab becomes **Body…**, which opens the wheel anchored to the panel (in a parley the wheel arms chips) |

## Chips: the turn law

- Up to **three** armed chips ride one Send with the typed line. The armed drama
  intent counts as one of the three. A fourth is refused with a note; nothing is
  displaced.
- **At most one body movement** per turn. A second body-movement chip REPLACES the
  first (as the posture family does today). Body movement = posture/station verbs
  (sit, lie, kneel, stand, warm, gaze, work, mats, floor), hold offers (embrace,
  arm, dance, hold_hands, lie_beside, be_intimate, lie_together, hug), face/shift/
  let_go, door acts, contempt blows (slap/shove/push away). NOT body: drink, eat,
  dress family, emotes, commands, attempts, drama, peck.
  Classification lives ONCE per side: client `folioDeeds.isBodyMove(token)`; server
  `_is_body_move(token)` beside `_execute_player_tokens`. Server enforces it too
  (first body move wins, the rest refused with a logged verdict) and caps at 3.
- **Drama intent + tokens coexist.** Today `_armed_intent_turn` (main.py) returns
  early and drops every token (client rule R4). Change: the armed-intent turn runs
  `_execute_player_tokens` and `_deed_chips` FIRST (exactly as the normal turn does,
  same order), then its own resolution. No prompt text changes — deed beats already
  reach the reply through session_history. Lift R4 on the client.
- The **instant** drama verbs (gaol, dismiss, send_to_hundred, spread, quash,
  answer_call, beg_off, refuse, war_news, ask_around) become armed like the other
  ten ("words arm" now covers them all in a parley). Their resolver is unchanged;
  only WHEN it runs moves (at Send, inside the armed-intent turn).

## Token contracts (fixed here so the builders run in parallel)

- Drama: unchanged `ChatRequest.intent`; may now ride WITH `tokens`.
- Commands (`verb: 'command'`, `_COMMAND_DOS` gains): `word` {target_cid: page,
  who_cid, text?}, `attend` {target_cid}, `wait` {target_cid, where: 'here'|'without'},
  `dismiss_page` {target_cid}. Existing: leave, go, fetch, release, address, follow_me.
  Each new do calls the SAME helper its /api/page/* or /api/errand/* endpoint calls.
- Attempts (`verb: 'attempt'`): `ctype: 'pickpocket'` {target_cid} → crime_actions.
  pickpocket (its own notice roll, not challenge dice); `ctype: 'plant'` {target_cid,
  item_id} → crime_actions.plant_item. Bite and Violence unchanged.
- Door: `{verb: 'door', do: 'open'|'close'|'bolt'|'unbolt'|'lock'|'unlock', door_to}`
  → act_engine.perform_act(..., door=…, in_parley=True); counts as the body move.
  (Removes the "a door is walked to, not composed" exclusion at main.py ~19459 —
  update that comment to say why.)
- Floor: station verbs `sit`/`lie` with `target_id: 'floor'` → perform_act(...,
  ground='floor'). `/api/act` gains an optional `ground` field for the same.
- Contempt: unchanged bare verbs (slap/shove/push_away) with target_cid.

## Where to sit or lie (6B) and the floor (6C)

- The "Where?" ask (DialoguePanel.pickStation) gets: spatial labels from the tier
  ("the chair by the hearth", "the bench under the window"; nearest named feature,
  else a compass side), hover = `highlightStation`, a **"The floor"** option for
  sit/lie always, and **pick-in-the-room**: while the ask is open, clicking a
  furnishing proxy (metadata.station) answers it (mirror of pendingPersonPick).
- Right-click on bare floor offers Sit here / Lie here (walk there, then the ground
  pose), outside a parley; inside, they arm the floor chip.
- deed_menu.py ~405 suppresses the indoor floor station while a seat is free — that
  is the NPC menu; leave it.

## Doors (walk-then-act)

Outside a parley: open/close/bar/unbar/lock/unlock walk the player to a stand point
on his side of the doorway (as approachNpc / actAt do), then act; an interrupted walk
cancels the act. Inside a parley: a door chip (body move). onPlayerAct learns a.door
(mirror the turn.door_act handler ~8850). Knock and Listen also walk first.

## Covert crime caught → a parley

Today a caught covert crime only queues the witness's reaction for the NEXT /api/room
(sneak_state._pending, main.py ~17020-17125), so the confrontation lands rooms later.
Change: the four /api/crime/* endpoints, after the act, run the same pending-catch
pass inline (factor the /api/room block into one helper both call); if the witness
CONFRONTS, return `confrontation` (the EntryEvent shape) and the client hands it to the
existing handleCaughtSneaking (opens the parley, the witness speaks first). A
'challenge' choice returns the existing challenge payload; 'look_away' nothing.

**Drawing steel rolls (the user, 2026-10-04).** crime_actions.murder kills with no
contest. Change: on an AWAKE mark, the right-click Draw steel rolls the same Violence
dice the parley's Attempt › Violence › To kill rolls (db/challenge.py, `_mod_violence`
and the violence ctype — reuse the resolver, do not write a second one). Success = the
current murder path unchanged (witness glance, true cause, case, hue). Failure = the
mark lives (wounded if the violence resolver has a wound outcome for a failed kill —
use whatever it does), KNOWS it was the player (a memory + the same catch/case minting
an identified witness gets, the mark as accuser), and the confrontation opens on the
spot through the same `confrontation` payload (the mark confronts; a fearful mark
whose resolver outcome is flight raises the hue instead). A SLEEPING mark (or one the
bite code would call helpless — mirror `bite_is_automatic`'s asleep test, without its
"nobody else awake" clause) stays the automatic kill. Outlaw rule unchanged.

**The mark feels a plant too.** crime_actions.plant_item rolls only the bystanders'
glance; the pickpocket's `felt` roll on the MARK (justice_model.pickpocket_notice_p,
crc32-seeded on the time bucket) was never copied — no comment records a reason, so it
is a gap. Plant rolls the same `felt` check (same probability and modifiers, its own
seed key `plant-felt|…`). A felt plant is caught as a hand in their scrip: the mark
reads it as attempted theft (they do not learn what was left), the item STAYS planted,
and the catch takes the same confront path as a pickpocket.

## Right-click restyle

A card, not a list: header (portrait or icon, name, a one-line state), grouped sections
with icons and dividers, 15px rows, hints legible (13px, 75%), sub-menus slide in place,
keyboard nav kept. Same gold/parchment idiom and theme tokens. Measure with the real
row height instead of the 34px guess in ContextMenu.ts ~59.

## Small breakages folded in

Duplicate altar wedge; "Do something…" offered mid-parley but dead (hide it there);
compose ring drops souls/stations past 7 (use More…); in-parley middle-click vs
right-click on a chair give different wheels (one list); wheel Embrace sent `hug`.

## Phases and file ownership (parallel, separate worktrees off action-surfaces)

- **P1 server (Opus)** — backend/main.py token channel (`_execute_player_tokens`,
  `_deed_chips`, `_COMMAND_DOS`, `_armed_intent_turn`, the station-verb exclusion),
  backend/db/drama_actions.py (armed set), backend/act_engine.py (`ground` on
  /api/act), the crime endpoints + the factored confront helper. Probes it touches
  only.
- **P2 parley box (Opus)** — game/src/ui/DialoguePanel.ts, game/src/ui/folioDeeds.ts,
  game/src/core/parley.ts (drama arming), BackendAPI.ts types.
- **P3 world surfaces (Opus)** — game/src/tiers/InteriorTier.ts (onRightClick, wheel
  item builders, doors, floor, station pick + labels provider, crime confrontation,
  "Give an order…"), game/src/core/wheelMenu.ts, game/src/ui/RadialMenu.ts,
  game/src/ui/ContextMenu.ts, game/src/core/npcMenu.ts, game/src/core/affordances.ts,
  game/src/tiers/SettlementTier.ts (street menu loses the same entries),
  game/src/style/theme.css.
  P2↔P3 interface: `folio.stations()` returns {id, name, label, verbs} with the
  spatial label; `folio.pickStation?(onPick)` / `cancelPickStation?()` for
  pick-in-the-room; `folio.openBodyWheel?(anchorEl)`; `ui.dialogue.openCommand(cid)`
  for "Give an order…".
- **P4 me** — prompt text: hug/embrace wording (main.py ~3148, ~6953, ~7055;
  contact_engine CONSENT_ASKS/_BEATS/TENDER_WHY); consent_mechanical adds embrace to
  the attraction gate. dialogue_prompts.py is the user's WIP — not touched.

Gate: tsc; touched probes; full suite once at the end (me); Playwright where a spec
reaches it; hand-test list for the user.

## Adversarial review decisions (Gemini, 2026-10-04) — these OVERRIDE the text above

1. Tokens already run at the top of /api/chat BEFORE `req.intent` is read (main.py
   ~20700-20718); `_armed_intent_turn` must NOT call them again (double beats). Lifting
   client rule R4 is what lets them ride together.
2. `_armed_intent_turn` must accept and return the turn state the normal path returns:
   pose_engaged, pose_broken, fade, fade_choice, fade_events, lead_started, dismissed.
3. A drama intent may ride with body/emote/offer/dress chips but NOT with an attempt or
   command chip (`_armed_intent_turn` never resolves those). Client: arming one disarms
   the other, with a note. Server: intent wins, the attempt/command is refused with a
   logged verdict.
4. Contempt "Push away" sends `verb: 'push'` (contact_engine.MEAN_VERBS); alias
   `push_away` -> `push` server-side as a safeguard.
5. Door token: server maps `act = f"{do}_door"`, resolves `door_to` through
   act_engine.affordances_for(...)["doors"] into the door dict perform_act needs.
6. Doors outside a parley: walk FIRST (playerWisp.walkTo to the stand point), send the
   act only on an uninterrupted arrival — `actAt`'s stage hook does NOT wait. Knock and
   Listen the same.
7. Floor: `ActRequest.ground`; post_act and `_execute_player_tokens` accept
   target_id 'floor'/'ground' (or a ground noun) for sit/lie/kneel with no asset and
   pass `ground=` to perform_act.
8. Pickpocket/plant chips branch in `_deed_chips` BEFORE attempt_verdict (no stake, no
   challenge dice) and call crime_actions directly. If caught mid-parley, the turn
   carries the crime events and the target's reply gets an outcome directive (text
   supplied by the orchestrator — builders use the named constants given in their
   brief, never their own wording).
9. One helper `_resolve_pending_crime_catch(conn, player_id, room_id)` factored from
   the /api/room block (~17006-17134), INCLUDING its raise_hue branch; called by the
   four crime endpoints AND /api/item/take; returns `caught: EntryEvent | None`, which
   the client hands to handleCaughtSneaking (confront, challenge and hue all already
   ride EntryEvent).
10. "Give an order…" outside a parley goes through the orchestrator (openParleyWith /
    talkTo with an initial tab), not ui.dialogue alone.
11. act_probe.py ~633 asserts spread/answer_call are NOT armed — update it to the new
    law (every parley drama verb arms).
12. DialoguePanel.setDramaVerbs(verbs, npc), fed from parley.ts where turn.verbs is
    read, drives the Matters tab.
13. armToken: family/body-move replacement FIRST, then the 3-cap (intent counts).
14. FolioProvider gains highlightStation?(id|null), implemented in InteriorTier.
15. "Bid them stay" STAYS on right-click for a soul currently following you (a silent
    release, no talk turn); "Request they follow" moves to the parley as planned.
