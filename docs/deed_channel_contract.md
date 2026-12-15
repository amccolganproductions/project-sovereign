# Deed channel — the shared contract (Epic A)

Every Epic A builder builds against THIS. If the code disagrees with it, stop and report; do
not improvise a variant.

## Laws
1. **Prose never changes the world.** Player `*asterisks*` and NPC `beat`/`speech` are flavour.
   Deeds come ONLY from the player's `ChatRequest.tokens` and the NPC's `acts` (+ the existing
   typed JSON keys `order`, `resolve`, `order_response`, `leave_room`, `vote`).
2. **Targets are ids, never words.** Every target in `acts` and in tokens is an id taken from
   the turn's `DeedMenu` (below). No word-overlap resolution anywhere on these lanes.
3. **One source.** ONE builder, `backend/db/deed_menu.py: build_deed_menu(...)`, produces BOTH
   the lists the prompt shows (names WITH ids) and the grammar enums. The prompt and the grammar
   can never disagree.
4. **The grammar is a fence** (llama.cpp `response_format={"type":"json_schema", ...}`), applied
   at sampling. The model never reads it; the meaning lives in the prompt.

## The DeedMenu (built per turn, per speaker)
```
DeedMenu = {
  "people":    [{"id": cid, "label": "<name as THIS speaker perceives them>"}],   # present, incl. player
  "members":   [cid, ...],                  # in the talk (subset of people)
  "stations":  [{"id": "<asset>:<slot>" | "<asset>", "label": "<furnishing name>",
                 "verbs": ["sit","lie",...], "free": bool}],
  "doors":     [{"id": "<door key>", "label": "the door to <room>", "state": "open|shut|bolted"}],
  "places":    [{"id": room_id, "label": "<room name>"}],        # WHERE YOUR FEET CAN TAKE YOU
  "offer_to_me": {"from": cid, "what": "<handshake verb>"} | None,  # a pending offer TO this speaker
  "pose":      {"verb": ..., "partners": [cid]} | None,            # this speaker's bind, if any
  "garments":  [{"id": item_id, "alias": "g<n>", "place": slot, "phrase": "<garment phrase>",
                 "worn": bool, "reach": "worn|carried|here|packed"}],  # what the speaker can put on NOW
  "attempt_ctypes": {cid: ["persuasion", ...]},  # what this speaker may TRY on each person
  "purse":     int | None,                  # bounds an `attempt` bribe's amount and an `arm_wrestle` stake
  "arm_wrestle_targets": [cid],             # who this speaker could challenge to a bout NOW (see the act)
}
```
Labels are fog-of-war masked exactly as the current prompt masks them (`perceived_player`,
`masked_turn_name`). The ids are opaque to the player; the client never shows them.

## The NPC turn schema (key ORDER is part of the contract)
```
{
  "thought":        string,
  "reply_to_offer": "accept" | "decline"         # PRESENT AND REQUIRED only if offer_to_me
  "acts":           [ Act, ... ]  (maxItems 3; [] is normal),
  "speech":         string        # words spoken aloud only; no *asterisks*, no [brackets]
  "beat":           string        # ONE short third-person stage direction; may be ""
  "feelings":       [ {"toward": person-id | "self", "stat": "opinion|trust|fear|attraction|stress",
                       "delta": int -2..2} ]  (maxItems 3; +/-25 net per game day, dialogue_actions.apply_felt)
  "mood":           CANONICAL_MOODS | null
  "voice":          "whisper" | "normal"      # sticky; the prompt states the current value
  "leave_room", "order", "resolve", "order_response", ["vote"], "note_to_self",
  "stated_facts"                               # UNCHANGED keys, unchanged meaning
}
```
`change_clothing` is REMOVED (clothes-values phase 2, 2026-09-28): clothing is values, changed
only by the `dress` / `undress` acts below. `action` is retired as a model key; the PAYLOAD keeps `action` = `beat` for the client until
Epic C (`parley.ts:477`, `BackendAPI.ts:3750`).

### Act (one object; the grammar is a oneOf per verb family)
| verb | fields | executes via |
|---|---|---|
| `sit` `lie` `kneel` `warm` `gaze` `work` | `target`: station id | `act_engine.perform_act` (idempotent, slot-exact) |
| `stand` | — | `perform_act("stand")` |
| `approach` | `target`: person id | existing stance lane |
| `withdraw` | — | existing stance lane (to the door) |
| `door` | `target`: door id, `do`: open/close/bolt/unbolt | existing door lane |
| `emote` | `do`: one of dialogue_actions' emote list; `target`: person id or null (gaze) | existing emote lane |
| `touch` `strike` | `target`: person id; `do` (required): touch `do` = touch/peck/stroke/caress (a barred target's variant has touch/peck only), strike `do` = punch/slap/shove/kick | existing contact lane |
| `offer` | `target`: person id; `what`: hug/embrace/kiss/dance/arm/hold_hands/lie_beside/lie_with/be_intimate | the handshake (A2) |
| `let_go` | — | `idle_engine.end_pose` for the speaker (A2) |
| `follow` / `unfollow` / `lead` | lead: `target` place id | existing follow/lead lanes |
| `go` | `target`: place id | existing goto lane |
| `give` | `target`: person id, `amount`: int pence | existing coin lane (`dialogue_actions._give_gold`). NPC act only - the player's gift is the `give` / `give_item` chip below, an OFFER the soul answers |
| `invite` | `target`: person id (a non-member present) | existing invite lane. NPC act; the player's is the `invite` chip below (`main._player_invite`, same admission door) |
| `command` | `target`: person id (ANY present), `do`: leave/go/fetch/release, `place`/`who`/`minutes` | A3b — a bystander answers via `order_engine.obedience_decision` |
| `attempt` | `target`: person id (never the speaker), `ctype`: persuasion/seduction/deception/extraction/intimidation/bribery/haggle, `stake`: small/favour/against/grave, `amount`: int pence or null (bribery only; bounded by the speaker's purse) | `parley_turn._npc_attempt` — the SAME dice as the player's chip (`challenge.attempt_verdict` → `roll_challenge`, the standing verdict, the hostile sting), rolled the turn it is made; the outcome is CARRIED (`carry_challenge`) to the target's own next turn (`build_directive`, the attempter named as the target knows them) and to the attempter's (`challenge.try_result_line`). At the PLAYER only persuasion/seduction/deception/intimidation (a separate variant): a deception that lands shows him nothing; a failed one shows the dice and a sensed-lie deed; intimidation shows the dice and a deed, and a landed one costs his stress (`affect.feel`); nothing is ever forced on him. Seduction is absent from every enum where the speaker or the target is not grown (`db/ages.is_minor`, unknown age = not grown); the challenge child guard stays as the second fence. At most one a turn. NPC bribes move no coin. No violence ctype — `strike` carries blows. |
| `arm_wrestle` | `target`: one of `arm_wrestle_targets`, `stake`: integer 0..the speaker's OWN purse (grammar maximum; 0 = for pride) | A CHALLENGE, not a pose: a dedicated act (NOT an `offer` what — those are pinned equal to the pose verbs). Offered only when the menu holds targets: the player or a MEMBER of the talk, met, neither a minor (unknown age fails closed), nothing pending to or from either, no door between, not barred by `fight_law.arm_wrestle_barred` (asleep, lying, held in a pose, seated apart on different furnishings, or the pair's 60-game-minute memory of a bout/refusal/lapse); and no targets at all in a formal sitting, on the road, in a chapel/crypt/bedchamber/solar, on an intrusion turn, with an order put to her, or in a mood of fear/grief. `parley_turn` puts it to the player as `turn.contact_offer` `{verb:'arm_wrestle', what, from_cid, from_name, amount, can_cover}` (his take/decline token settles it; the take holds the bout with the exact stake) or to a member via `handshake.hold_offer(amount=)` (her `reply_to_offer`, locked to `decline` when the stake exceeds the answerer's purse). Her same-turn give/offer/withdraw/farewell/go/lead and `leave_room` are dropped. Any held bout rides `turn.bout` `{winner, loser, wager, margin}` (the lord's take also carries `from_take` on the verdict's `bout`). |
| `drink` `eat` | — | A4 act lane |
| `dress` | `wear`: {slot: garment alias \| null} — one key per place the speaker has something reachable for; null leaves that place as it is. Offered only when a reachable garment is not worn | `db/dressing.enact` → `outfit_store.wear()` (reach re-checked on the minted wardrobe) |
| `undress` | — (offered while anything is worn) | `db/dressing.undress` → `wear()`; worn items kept "carried", `outfit.last` = the set taken off |
| `farewell` | — | existing end lane |

The executor produces the SAME result dicts `dialogue_actions.execute_actions` produces today
(`{verb,target,kind,ok,note,value?,move?}`) so every consumer in `parley_turn` keeps one shape.

### Hygiene (never executes)
- `speech` containing `*…*`: the spans are moved to `beat` (appended) and logged `[deeds] stray beat`.
- `speech` or `beat` containing `[…]`: stripped, logged `[deeds] stray bracket: <text>`, NEVER executed.
- An act naming an id not in the DeedMenu (possible only on the json_object fallback): dropped,
  logged `[deeds] unknown target`.
- An act restating the posture the speaker already holds: a no-op (body_truth, already in place).

## Player tokens (`ChatRequest.tokens`, list)
Existing shapes stay. New/confirmed:
```
{"verb": "sit"|"lie"|..., "target_id": "<station id>"}          # exact station
{"verb": "stand"} | {"verb": "drink"} | {"verb": "eat"} | {"verb": "let_go"}
{"verb": "dress", "worn": {slot: item_id | null}} | {"verb": "undress"} | {"verb": "redress"}
                                                        # clothes-values phase 2: the player's own
                                                        # reachable garments (db/dressing); not a
                                                        # posture, so it rides beside one
{"verb": "offer", "what": "<handshake verb>", "target_cid": cid}  # A2 (replaces hug/kiss/... tokens)
{"verb": "take", "target_cid": cid} | {"verb": "decline", "target_cid": cid}   # answer an NPC offer
{"verb": "emote", "do": "<emote>", "target_cid": cid|null}
{"verb": "attempt", "ctype": "<CHALLENGE_RULES key>", "stake": "small|favour|against|grave",
 "target_cid": cid, "amount": int?}                              # A3 (bribe carries amount)
{"verb": "command", "do": "leave|go|fetch|release|address|follow_me", "target_cid": cid,
 "place_id": room_id?, "who_cid": cid?, "minutes": int?}         # A3
{"verb": "give", "target_cid": cid, "amount": int}               # gifts (2026-10-25), below
{"verb": "give_item", "target_cid": cid, "item_id": item_id}
{"verb": "invite", "target_cid": cid}
{"verb": "repay", "target_cid": cid, "debt_key": str, "amount": int}
```
**Gifts, invitations and repayment (user, 2026-10-25).** The player acts in a talk ONLY through
chips; typed words and brackets never act. These four were left out of the deed overhaul and are
restored:
- `give` / `give_item` are OFFERS, answered by the ONE handshake: the token arms the reach (the
  armed `reach` carries `amount` pence, or `item_id` + `item_name`), the soul answers in her own
  turn with `reply_to_offer`, and the coin or the thing moves ONLY on an accept
  (`handshake._settle_gift`: the purse / the satchel is re-checked then; coin through
  `dialogue_actions._give_gold`, a thing through `dialogue_actions._give_item`; both note the gift
  through `supports.note_gift` - the gift deed, the receiver learns it). A refusal moves nothing
  and is a declined beat; an accept the lord can no longer make fails with a line of its own. An
  offer is refused at once, nothing moving, when the purse cannot cover it, the thing is not
  carried (or is a garment / the light kit), a reach is already armed (one offer a line), the door
  is shut (`_door_filter_tokens`), or the same line bribes the same soul (`_cap_turn_tokens`: the
  bribe wins). The prompt's offer block states what is held out and how much, never an example
  or a steer.
- `invite` executes at once (`main._player_invite` -> `_admit_to_parley`): a soul in his room,
  awake, not in the talk, with room in the circle, comes in and answers this line. Refused with a
  line otherwise.
- `repay` executes at once (`drama_actions.repay_debt`): a LOAN owed to that soul is paid from the
  treasury of the seal it was struck on (`finance_loans.repay`), a FINE (a judgment debt left by
  `justice_engine._owe`: bot, wite, wergild remainder, penance) from his purse
  (`justice_engine.pay_judgment`). The sum is cut to what is owed; a part is a payment.
- The payload carries what the chips need beside every `roster`: `chip_menu.invitable`
  `[{cid, name}]` and `chip_menu.debts_to` `{creditor_cid: [{debt_key, kind: "loan"|"fine",
  label, owed_d}]}` (`main.chip_menu_payload`). The carried items for `give_item` are the
  inventory the Plant chooser already reads (`GET /api/inventory/player`).
Plus a new top-level field: `ChatRequest.addressee: cid | "all" | None` (A3c).

## Addressing (A3c)
- `addressee` rides every player line when the talk has 2+ NPC members; the server files the
  history line with its addressee (`when.Said.to`: the `<label>`, or `all`) - an attribute on the
  line, never written into its words - and the transcript shows it in the label, `Name (to
  <label>, ...): "..."` / `Name (to all, ...)`. (Until 10-05 it was a `(to <label>)` text
  prefix, which the model copied into its own speech.)
- Bidding: the addressee is favoured; others win only by the existing interrupt threshold.
- A winner who is NOT the addressee gets a volatile line naming who was actually addressed and
  that they are cutting in.
- The addressee keeps priority until they speak or the player speaks again.

## Aliases (the model never sees a real id)
The DeedMenu's ids are long (a slot-qualified station 40+ chars, a door key ~90), so the
prompt and the grammar speak short ALIASES assigned by `build_deed_menu`: stations `s1…` in
the cached stations line's own order (byte-stable for a scene), doors `d1…`, places `p1…`,
people `c1…` (each sorted by real id), the player always `c0`, garments `g1…` (by item id). `menu["alias"]` = {alias: real},
`menu["alias_of"]` = {real: alias}; `id_tag(id, menu)` renders `[s3]`. `execute_structured`
maps every alias back to the real id FIRST, so result dicts and every consumer carry REAL ids;
a real id handed back (json_object fallback) maps to itself. Aliases are per menu (per turn,
per speaker) — nothing outside the turn may hold one. An alias copied into the free-text
`order`/`resolve` place/who is turned back into its label/true name (`alias_word`).
