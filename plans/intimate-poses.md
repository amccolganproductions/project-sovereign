# Intimate poses — one Pose wedge, one vocabulary, words that say who did what

User report (2026-10-09, playtest in a garderobe with Rhiannon):
1. In an embrace, Pose chips Stand in front / Stand behind / Side by side are greyed "Let go first".
2. He can only make HER go behind HIM ("Hold from behind" in the Shift… wedge), never himself behind her.
3. "Rhiannon held from behind" reads as if SHE is held; in fact she holds him.
4. "Hold from behind" (Shift…) and "Stand behind" (Pose) do the same kind of thing from two menus.
5. Narration said she knelt; the 3D showed both standing.
User direction: no patch — think the logic through. "The hold positions could just include those from
placements, so there's no two different places and there is still a divide between them even if
functionally they would look similar."

## What the investigations found (Gemini, verified where marked)

- TWO positioning systems, deliberately exclusive since c563c99 (wheel-poses, 10-07):
  - PLACEMENTS — pose_book `place`/`place_to` (front | behind | beside), no contact; steered by
    steerPlacements. Wheel: Pose › Stand in front / Stand behind / Side by side.
  - HOLD SHAPES — idle_engine `_held_poses` variant + `variant_by`; steered by steerBindShapes. Wheel:
    Shift… (only while held), positions from bind_rules.VARIANTS by context (standing / lap / lying /
    kneeling).
  - Exclusive on purpose so two steering loops never fight over one pair: wheelMenu.ts:192 greys
    placements "Let go first" when held; bind_gate.py:888 refuses `place` when bound_pose.
- The from_behind direction is fixed: bind_gate.shift sets variant_by = the mover (bind_gate.py:987),
  VARIANT_ROLES from_behind = (held_from_behind, holding_from_behind). So the chip "Hold from behind"
  actually means "turn your back and be held". No act makes the mover the HOLDER.
- Status line: DialoguePanel.shapePhrase (~:176) says `held from behind` for the player's own move,
  rendered "with Rhiannon · held from behind" — no subject, reads as Rhiannon held.
- Kneel (VERIFIED in logs/backend.log): the only body event in the session is `[idle] pose begins:
  embrace` (:508). Her beats say "remains on her knees" (:443, :486), "pushes herself up from her knees"
  (:1049); no `kneel` act was ever emitted. The 3D was right; the prose invented the posture.
  Separate, UNVERIFIED render suspects for when a kneel IS real: placeLive early return for an NPC with
  pose_with (InteriorTier ~9192), steerBindShapes re-issuing walkTo every 250 ms so the arrival
  setPosture never runs (~15790), floorKindOf rejecting a bare kneel with no ground noun (~8563),
  body_truth leaving posture 'stand' for kneeling variants (~278).
- Wisp shaking: fixed separately (842faf8).

## The model

A pair's arrangement has two layers:

  WHERE   in front · behind · beside · face away · kneel before  (+ lying: front/behind/beside, on, under;
          seated: lap sideways/facing/away)
  CONTACT none (a placement) | holding (a hold shape: embrace, kiss, dance, hold_hands, lie_beside)

The player sees ONE vocabulary on ONE wedge (Pose). The chip always speaks from the player as subject
about where HE goes relative to HER. Underneath:
  - not held → `place` (pose_book), exactly as today;
  - held     → `shift` (hold shape), the hold carries on in the new arrangement.
The divide stays in the code (two records, two steering loops, one owner per pair at any moment); it
disappears from the menu. The Shift… wedge is retired: every shift do appears in Pose under the shared
word.

### Pose wedge by context (player = you, partner = her)

| Context | Chip | Not held (place) | Held (shift → shape, who is `variant_by`) |
|---|---|---|---|
| standing | Stand in front of her | place front | shape none (face to face) |
| standing | Stand behind her | place behind | **NEW** from_behind, variant_by = HER (you hold her) |
| standing | Turn your back to her | face away | from_behind, variant_by = YOU (she holds you) — today's only form |
| standing | Stand beside her | place beside | **NEW** `side` — side by side, an arm round the waist |
| standing | Face her / Stop facing | face toward/clear | face toward (clears a from_behind you made) |
| standing | Kneel before her | (self kneel, facing her) | waist (tender) / kneel_before_standing (intimate) — exists |
| lying | Lie behind her | place behind (lying) | **NEW** `spoon`, variant_by = HER (you curl behind her) |
| lying | Lie in front of her | place front (lying) | **NEW** `spoon`, variant_by = YOU (she curls behind you) |
| lying | Lie beside her | place beside | lying |
| lying | Lie on her / Lie under her | — (needs a hold) | on_top / underneath — exist |
| seated | On her lap: sideways / facing / away | — | lap_* — exist |
| kneeling together | Face her / Bend forward | — | kneeling / kneeling_forward — exist |

"Let go first" disappears for every chip with a held counterpart. A chip with NO counterpart in the
current hold (e.g. a kiss has no `side`) is offered tinted with "Ends the kiss" (the existing `ends`
warn path), never greyed — the player may break the hold by choice. Server: bind_gate.place, when the
actor is bound, routes to shift when the hold has the counterpart, else ends the hold then places (one
turn, one line).

### Asking HER to move

The partner's body is hers (AGENTS law: the player moves only his own body; a second body moves only
by her own act or a handshake she accepts). Today she can already choose `face`/`shift`/`place`/`kneel`
herself in her acts. OPEN QUESTION for the user: add "Ask her to…" chips (kneel, turn, come behind)
that arm a request she answers with her own act — or leave it to speech. Default proposal: leave it to
speech; the menu stays about your own body.

### Words — every line names who did what

One table of perspective lines per shape, two persons named, subject first:
  from_behind: you hold her → "You hold Rhiannon from behind" / she holds you → "Rhiannon holds you from
  behind" / third party → "Rhiannon holds Bohemond from behind". Same for spoon, side, kneel_before_*,
  lap_*, on_top/underneath, kneeling_forward. Status line format: "In an embrace — Rhiannon holds you
  from behind" (never a dangling participle). The deed line (_VARIANT_LINES) states the MOVE:
  "*Bohemond steps behind Rhiannon and holds her.*" / "*Bohemond turns his back; Rhiannon holds him
  from behind.*". Narration is fixed text (allowed); no soul's spoken line is canned.

### The story must not outrun the bodies

The beat invented a kneel. Act-menu read (Gemini): `kneel` IS offered to a held NPC (deed_menu.py:788,
the bare kneel, described for a supplicant/prayer); rule 1c already says an unacted posture has not
happened (dialogue_prompts.py:23). The model ignored it because in an intimate hold it had no deed that
MEANT what it wanted to narrate: the hold's positions (shift dos) are not named to her as acts in the
"YOUR OWN BODY, HELD" block (main.py ~7487), and the only kneel on offer reads as prayer. And when a
kneel shape IS held, body_truth._bind_fields (~278) still reports posture 'stand' — her body line
would then say "standing" while she kneels. Structural fix:
  - body_truth: kneeling roles (kneeling_before, kneeling_at_waist, kneeling, kneeling_forward,
    kneeling_behind) report posture/kind/stance 'kneel' (Sonnet, server phase).
  - deed_menu: a held NPC gets the SAME Pose vocabulary as the player — `place` dos map to the hold's
    shift dos (today place_dos_for returns [] while held, deed_menu.py:734).
  - prompt (orchestrator): the HELD block names the positions she can take within this hold, by the
    shared words, as acts; the indoor body_block (main.py:7068) names kneel among changes that need an
    act. Not a sniffer.

### 3D

Every shape in the table needs a staged pair (two anchors + facing + posture) in steerBindShapes; new
ones: from_behind with the roles reversed (geometry is the same shape with the holder swapped), side,
spoon (both directions). Verify the four render suspects above with look_bench, fix the real ones.
Kneel_before_standing must visibly kneel.

## Must NOT change
- Minor fence (contact_engine.romance_barred): lying front/behind/spoon/on/under fail closed.
- Handshake/consent law: a hold begins only by an accepted offer; shifts within it are the mover's own
  body (the partner may let go after).
- One steering owner per pair: a held pair is steered ONLY by steerBindShapes; a placement is cleared
  when a hold begins and a hold's end leaves no placement behind.
- bind_rules.py ⇄ bindRules.ts mirror (sync_check.py).
- Intimacy layer rule: posture changes never end an intimate/coupling hold.

## Phases (proposed)
1. Server vocabulary (Sonnet): bind_rules VARIANTS + roles + lines (from_behind by partner, side,
   spoon), bind_gate.shift `who`, bind_gate.place routing when held, deed_menu, mirror, probe.
2. Client menu + words (Gemini, single concern each): wheelMenu Pose by context, retire Shift…,
   shapePhrase/status perspective table.
3. 3D staging (Sonnet via agy or Agent): new shapes + the verified render suspects, look_bench shots.
4. Prompt (orchestrator): body fact + beat rule.
5. Gate: tsc, touched probes, full suite once, user hand-test.

## Review decisions (Gemini adversarial review, 2026-10-09) — these OVERRIDE the text above
1. Lifecycle: a hold beginning (idle_engine.begin_pose, handshake.accept) clears both bodies' placements
   and placements pointing at them; a hold ending leaves none. bind_gate.place while held with a
   counterpart executes the shift and returns place=None (the client must never attach `place` to a held
   soul). Without a counterpart: end the hold through the proper door (_end / end_coupling), release
   claims, then place.
2. Two fields, not one: `variant_by` keeps meaning "the body in role 0" (from_behind: the held one;
   spoon: the one curled in front). NEW `moved_by`: the body that moved. The client steers ONLY the
   moved_by body to its spot relative to the other; the other keeps anchor and heading. _VARIANT_LINES
   branch on moved_by == variant_by. bind_gate.shift derives variant_by from the do ('behind' → partner,
   face away → mover; 'front' lying → mover, 'behind' lying → partner).
3. New shapes `side` (standing beside, arm round the waist) and `spoon` (both directions via variant_by):
   VARIANTS standing += beside→side; lying += behind/front→spoon; ALL_VARIANTS; VARIANT_ROLES; shift_context
   accepts 'side' (and 'spoon' in lying); _VARIANT_LINES; mirror in bindRules.ts (sync_check);
   SHIFT_LABELS; main.py _pb_role_txt (orchestrator); DialoguePanel.shapePhrase; InteriorTier shapeFor /
   heldKindFor / BIND_RIGS (standing `side` needs no furnishing).
4. NPC parity: the server keeps `place` and `shift` as distinct acts; deed_menu offers a held NPC every
   shift do of her context (the same positions as the player's Pose wedge). Only the player's menu merges.
5. Fences that stay GREYED, never "ends" tint: coupling (hint "Finish first" — no placement may bypass
   the finish/withdraw roll); arm + face away (blocked); romance_barred → lying front/behind/spoon/on/
   under hidden; leaving lie_beside abed by a standing placement rises to the floor first.
6. Kneel labels follow the table cell: tender embrace → "Kneel, arms round her waist" (waist); intimate
   embrace or unheld → "Kneel before her" (kneel_before_standing / bare kneel facing her); kiss → "Kneel
   together" (both); dance → tinted "Ends the dance".

## Correction (2026-10-09, user + rotated log) — the kneel was REAL
The earlier "the prose invented the kneel" reading came from the POST-reload log; the launcher rotates the
previous run to logs/backend-<ts>.log. In backend-20261009-162058.log:6269/6298 Rhiannon, in ONE turn,
accepted the player's embrace offer (pose_answer accept) AND acted `kneel` (target null) — applied as a bare
floor kneel (kind pose, no station, no variant). `[idle] pose begins: embrace` printed AFTER the acts ran.
So: the kneel landed while she was not yet held (no bind rule → no waist / kneel_before_standing), then the
hold began standing. After the user's reload the hold (process memory) was gone and her solo kneel survived at
her own anchor — "kneeling in the middle of the room away from me".
Decisions:
7. Same-turn ordering: when a turn accepts a hold (pose_answer accept / handshake), the hold begins BEFORE
   that turn's posture acts, and those acts run through the bind table (kneel → waist / kneel_before_standing).
   Applies to the player's tokens as well as NPC acts.
8. Persistence: a hold (verb, nature, variant, variant_by, moved_by, partners) and its placements survive a
   save/load, validated on load (both present, same room, alive, still legal). Design from the persistence
   read.
9. Bed heights: every kneeling/lying/astride/lap shape on a bed sits on the mattress top (look_bench shots).
10. "On all fours" = kneeling_forward (to confirm); labelled honestly in the Pose wedge.
11. No "Ask her to…" chips (user, 10-09): asking is speech.
12. All Sonnet work through agy (`--model claude-sonnet-4-6`), not the Agent tool (user, 10-09).
13. NATURE GATING (user-approved 2026-10-09):
    - Not held (placements, no contact): stand in front/behind/beside, turn your back, face, kneel — always.
    - Any hold incl. tender embrace/kiss: face to face, hold from behind / turn your back, side (arm round
      waist), waist kneel, kneel together (kneeling), lap_sideways, lying (beside), spoon.
    - Intimate or coupling ONLY: kneel_before_standing, kneel_before_seated, kneeling_forward (all fours),
      on_top, underneath, astride, lap_facing.
    One data table (bind_rules, mirrored) marks each variant's minimum nature; shift_dos / deed_menu / the
    wheel filter on it; bind_gate.shift refuses a variant above the hold's nature (fails closed). Today
    kneeling_forward is reachable from a TENDER kiss (kiss+kneel → both kneeling → shift forward): closed.
    lap_away stays any-hold? → treat like lap_sideways (tender). Minor fence on top, unchanged.
