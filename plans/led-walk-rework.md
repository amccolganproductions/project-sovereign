# The led walk: one mover carries the party

## Context

A soul leading the player somewhere has been patched seven times in one day, each fix
correcting one symptom and exposing the next: the doorway freeze, the outrun, the table clip,
the parley dying mid-walk, the wander back to the doorway, the guide who vanishes through the
first door, the garderobe three floors up. The player's verdict after the last playtest: *"I'd
say it needs the rework."*

**The cause is that a led walk has two movers on two clocks.** The server steps the leader one
room per game minute (`_advance_leads`, `idle_engine.py:3570`); the client independently
re-paths the player at 2.4 m/s (`followAfterRoster`, `InteriorTier.ts:6662`). Neither is wrong
alone. Together they cannot converge, and every fix so far has been an attempt to make two
independent pathfinders agree about a moving target.

### The design already exists, in the opposite direction

The player observed that **nobody has these problems when an NPC follows *them*.** That is the
whole answer. A tail works because it has exactly one mover: the player walks under his own
power, and `_move_parley_hook` (`main.py:6287`) *carries* the follower — `character_locations
[tail] = new_node` — as he crosses each threshold. No second clock, no chase, no leash to break.

So this is not a new convoy system to invent. It is an existing, working mechanism to reuse.

## The rule

**A walk has exactly one mover. Everyone else in the party is carried.**

| Case | Mover | Carried | State today |
|---|---|---|---|
| NPC follows the player | the player | the NPC | **works** |
| NPC leads the player | **the player** | **the leader** | broken — leader moves himself |
| Page brings a fetched soul home | **the page** | **the fetched soul** | broken — both move themselves |

In a led walk the player still walks under his own power. This matters beyond feel: **his stride
is what buys the game minutes** (`WalkMeter` → `/api/pose` → `minutes_for_distance`, 1 minute per
5 metres). Keeping him the mover leaves the world clock untouched.

The leader stops being a locomotive and becomes two things:

1. **A route**: he names the next room toward the destination. The client already computes this
   (`roomIdPath`); the server already has `_first_step`.
2. **A key**: the party passes where *he* may pass. This is the point the player made — door
   access you lack is precisely why you would ask to be led. It turns a constraint into the
   reason the mechanic exists.

## The rules, as the player set them

- **He starts the walk himself**, the moment you accept — the same way a page sent to fetch
  someone simply goes. Errands already do this with `_instant_first_step`, which takes the first
  step without waiting for a clock tick. Reuse it.
- **The client walks you**; you do not click your way there. Your body genuinely moves, so your
  stride buys the minutes exactly as now.
- **He is never behind you.** Ahead, or side by side. If he is leading, he leads.
- **Any interruption cancels the lead outright.** No auto-resume; you ask him again, and he can
  be asked what the deal is.
- **If the interruption is a parley, he joins it** rather than standing mute while you talk —
  he is right there, and can be asked his intentions.

## What is deleted

Deletion is most of the work, and the measure of whether this is right:

- `_advance_leads` stepping the leader independently while the player is with him.
- ~~`steerLeader`'s doorway steering~~ — **kept, and re-pointed.** It was nearly right: it walks
  the leader toward a doorway, it simply aimed at the *current* room's door knowing nothing of
  the route. Given the next room on the way, "walk to that door" **is** leading, and it is what
  holds him in front of the lord rather than trailing him.
- `LEAD_WAIT_MAX` abandonment (`idle_engine.py:3708`). A carried leader cannot be left behind,
  so there is nothing to give up on.
- The `trailer_cid` / `waits` gate added to `_advance_searches` earlier today — case 3 becomes a
  carry, so the page never needs to wait at a door for someone he is bringing with him.
- `followAfterRoster`'s room-by-room chase, replaced by carry-on-threshold.

## What must be built

1. **Door law must invert.** Today `_move_parley_hook` asks whether the *tail* may enter the room
   the *player* chose. A led walk needs the opposite: the player admitted where the *leader* may
   go. Both sides need it — client `tryDoor` (`InteriorTier.ts:6153`, which halts the player with
   `offerBarredDoor` on a locked door) and server `_door_allows` / room entry.
2. **An end signal.** There is currently none: the blast-radius map confirms the client only ever
   *infers* that a lead is over. That absence caused the chip that would not clear. The room
   payload should say a lead is live and when it has ended, as `following_you` already does for
   the reverse case.
3. **Route advice on the payload** so the client knows the next room without guessing.

## Risks, from the blast-radius map

1. **Client door law blocking the follower** (`InteriorTier.ts:6153`) — the leader walks through
   a locked door and the player is stopped at it. Must be solved with (1) above, on both sides.
2. **Premature server abandonment** (`idle_engine.py:3708`) — `_advance_leads` counts `waits` on
   hop distance and converts the lead to a solo `goto` after three minutes.
3. **The fetch trail** (`idle_engine.py:3299, 3520`) — NPC↔NPC, the case with no player to pace
   it. Sequenced last, deliberately.

## Sequencing

- **Phase 1 — the player-led walk becomes a carry.** The bug actually being reported. Reuses the
  tail path; deletes the chase.
- **Phase 2 — door permission carries the party**, plus the end signal on the payload.
- **Phase 3 — the fetch return uses the same carry**, deleting today's `trailer_cid` wait gate.

Each phase merges and is hand-tested before the next. Phase 1 alone should fix the outrunning,
the vanishing guide, and the pacing.

## Verification

396 probe assertions must stay green and are the safety net for the deletions:
`follow_probe` 52, `errand_probe` 85, `intent_probe` 140, `door_probe` 29, `valet_probe` 90.
Plus `npm run typecheck`, and a hand-played walk — **no Playwright spec can test any of this**,
because `navigator.webdriver` disables the idle pulse.

**The reverse case must be re-tested too.** `_move_parley_hook` has been edited twice today, and
NPC-follows-player is both the thing that works and the thing this design copies. If it breaks,
the reference implementation breaks with it.
