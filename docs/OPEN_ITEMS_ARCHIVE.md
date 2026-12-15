# Open items — ARCHIVE (full text of the older items)

The detail behind every `OI-<n>` line in [OPEN_ITEMS.md](OPEN_ITEMS.md) (n = its line in the 11-29 OPEN_ITEMS, before the split). Closed items are gone from here and listed in [OPEN_ITEMS_RESOLVED.md](OPEN_ITEMS_RESOLVED.md). Status notes with nothing to do stay here as history and are not in the index. Delete an item here AND its index line when you close it.

## CASTLE DITCHES, MOATS AND CASTLES ON REAL GROUND (2026-11-16, branch `castle-ditch`; plans `logs/ditch/PLAN.md`, `FIX1.md`, `PLAN_T.md`) — leftovers
- **[OI-340]** 6 unwalled keeps on wet ground that rolled a moat get none (9607fe6e, 8dc3cfc6, 25c07f3c, b31ae825, 04410c63,
  8c62433e): the reserved curtain line reaches the grounds' edge. Re-measure after PLAN_FIT sizes the ground.
- **[OI-342]** KING'S ROAD (castle_reach_probe: one KR check still RED, 3 fixtures, all "near ... in the ward" with the curtain
  built): fix round 3 (11-16) aimed an unwalled keep's reserved gate at its road (curtain._site_ring/_gate_t), rooted
  the road there on a square stem (castle_grounds._site_roads) and string-pulled its outer leg. Left: a keep moat's or
  ditch's KNEE BRIDGE stays the king's road's (a track stops at the bank) and lands within the king's clearance of the
  built curtain: d43b0526 (1.5 m off the wall), fd2cb8_w (2.0 m) - the ward between the keep's moat and the reserved
  line is narrower than the landing plus 3.2 m; 7a8c7bc4 (0.2 m off a gate drum: the aimed gate now stands beside the
  door's knee). Fix idea: the reserved line keeps the keep moat's width + KING_CLEAR_M off the door's side, or the
  gate's drums slide off the door's column (tried in _site_ring: the ward's way to the knee then hugged the drum).
- **[OI-350]** (fix round 3) unwalled keeps' lots are laid afresh round the aimed gate: 74 of 82 fixture keeps' lots moved, and 4
  lose one lot against 95c19603 (9607fe6e, fbf23122, 43ab4867, v10). A lot's door stand now prefers a spot clear of
  another bench's apron + their level difference (`bench_of(wide)`), any spot after (45df4747's Barracks stepped 0.51 m).
- **[OI-353]** 752c6eac (scarp): the road's bearing (132.5) lies beside a steep ray (112.5) without being turned off it, so the
  king's road climbs round the slope to the grounds' corner (88 m; within the probe's 1.6 x). castle_site's turn reads
  only the nearest of the 16 rays.
- **[OI-356]** Ditch count fell 30 -> 22 in round 4 (pits removed; 4 castles whose ditch faced away from the road lost it:
  b8136c11, 330615e5, 36a1c19b, c52c10fc) and 4 ridge/scarp castles on plateaus smaller than the castle have none
  (0e2effeb, 43ab4867, 4b9b3333, v22). User wants MORE ditches: a straight cut across the approach, re-measured after
  PLAN_FIT FIT-1a (keep on the crown, walls to the brink).
- **[OI-360]** Keeps on steep ground are not moved by T3: 20 lone + 24 joined fixture keeps over KEEP_MAX_FALL_M 5 m (max 14.25 /
  31.2 m; citadel 9725db26 8.74 m). FIT-1a seats the keep on the crown.
- **[OI-362]** Steepest sites lose outbuildings to the fall limits (lone drops 28 -> 39: 43efc1c8, e2752f8d, 1e0af898, f0e69411).
- **[OI-365]** Old worlds: a stored town_joint lacks gate_z_m; castle_site.town_gate falls back to reading the town ground (approx.).
- **[OI-366]** A joined castle's river level_m comes from the castle's own site plan, its ground from the town: may differ slightly
  (untested: the probes exercise lone river castles only).
- **[OI-368]** 28 fixture doors meet a steep ramp 2-4 m out (0.3 up to ~1.2 m over a metre): a NEIGHBOURING bench's 3 m apron
  (usually the Keep's) where its level differs from the local ground - a limit of the R2 bench rule (5cc0f4fa counted,
  not enforced). Fix idea: aprons yield to door stands, or lots keep a door stand clear of another bench's apron.
- **[OI-371]** Old worlds: 91 unwalled keeps (not yet walled) lost the keep moat base served them - in 68 it had dry gaps round
  lots, which the user ruled out (FIX1 S2). Orchestrator kept the ruling over old-world byte-identity (11-16).
- **[OI-373]** castle_grounds._site_lots compares a joined castle's lot doors with the gatehouse's median, not the town gate level
  (plan["site"]["joint"] lacks grounds_m / gate_z_m). Minor.
- **[OI-375]** Client: a light on a curtain walk sits up to ~0.3 m off its course; abutment tops level under a pitched deck leave a
  small gap at the high end of a steep crossing.

## TOWN PLAN — no road down a cliff face: leftovers (2026-11-15, branch `f3d-cliff`)

- **[OI-380]** (F3-E, branch `f3e-spur-shore`: the riser town's king's road now climbs its spur's east flank as an
  early-turning serpentine, `_serp_trace` `early`.) That fallback runs only where the fixed-band serpentine finds
  nothing; its hairpins turn short of 180 deg where the contour has turned, so its legs may fan up to
  SERP_FAN_DEG + 10. Over the 379 it changed the king's roads of Easting (its 74 m pull over 12% gone),
  Hydewell and North New Hill Town (all pass the probe's hill checks); not yet looked at by the user.
- **[OI-385]** **West Great Isle Town** (crag town): its end-loop street crosses a scarp (43 m at up to 103%) that only exists
  AFTER `_river_gorge_quay` cuts its shelf and re-runs `_land_measures` (the scarp grows from 39.7k to 52.5k m2
  under streets already laid). Unrouted, so `lane_scarp_faults` should catch it - it is not in the probe's set.

## TOWN PLAN — boat trades still off the water (2026-11-15, branch `shore-boats`)

- **[OI-391]** `town_plan._place_shore` seats a Fishing Pier / Boathouse / Docks / Dockyard (and a Salt Pan) on the bank when no
  street runs along the water: within `SHORE_LANE_MAX` (40 m) of a street by a straight spur, else (F3-E, branch
  `f3e-spur-shore`) with a lane DOWN to it of up to `SHORE_ROUTE_MAX` (240 m; straight at a cart's grade, else a
  serpentine), laid as a lane in `spurs_and_trim` and kept free of buildings. Over the 379 Greyrockgard places 5
  of 49 boat trades still stand > 3 m off the water (13 before F3-E, 38 before `shore-boats`): West Great Isle
  Town's Docks and Boathouse (streets ~56 m above the sea, 105 m off: no lane fits even at 800 m - not looked
  into), the Fielddale and Over Wick boathouses (31 m, behind the gorge quay's docks) and Valwood's Dockyard
  (16 m), which keep a slip/none as before. The serpentine branch of `_shore_lane` is not exercised by any real
  place yet (every hillside village's lane holds a cart's grade straight).
## HEADS — SHAPE ONLY (branch `worktree-heads-shape`, 2026-11-15; plan `~/.claude/plans/heads-shape.md`) — leftovers

- **[OI-402]** **Identical twins who are Homely/Hideous are DEALT DIFFERENT FLAWS** (`portrait._ugly_features` seeds by
  each twin's own cid; `physique.TWIN_LOOK_TRAITS` copies the trait). The figure follows each twin's own
  dossier, so twins' faces differ where their words do. Fix belongs in portrait (seed by
  `physique.twin_anchor_of`), and then the figure follows for free. Also `mapping.to_phenotype`'s
  `proportions` jitter is seeded by cid, so twins' bodies differ slightly.
- **[OI-407]** **A cached figure is not rebuilt on a birthday or a trait change** until its key is next computed:
  `body_bake._index` returns the cached key without re-reading age/traits (key ticks every 2 years, at 13
  and at 18). Pre-existing.
- **[OI-410]** **Old `<key>.glb` files are never deleted** after a BAKE_VERSION bump (`<world>/bodies/<cid>/`).
- **[OI-411]** **Complexion range**: sheets never roll olive/swarthy/dark (no ancestry field), though `style.ts` FLESH
  has them; waits on "other races later in the game" (user 11-15).
- **[OI-413]** **The look sheet (`head_shape_sheet.py`) shows sample souls from raw sheets**: Morag of Marshgate without
  her derived nose/mouth/jaw, King Harald (Homely) without dealt flaws; the game's snapshot has both.
- **[OI-415]** **Hood worn UP renders as the shoulder drape** for some souls whose data says `wear: up` (Count Malcolm,
  Matilda Marsh on Greyrockgard) - seen in the dressed check, identical before/after; not investigated.
- **[OI-417]** **Dealt flaws barely show on some Hideous souls** (Ansel Marsh: patchy brows, drooping eyes are not
  shape). By design only shape flaws carve.
- **[OI-419]** **Later, user 11-15: a CARVED face** (Willow-figurine look, with the hair session's gouge/wash) — notes
  in the plan's "LATER" section.

---

## BUG BATCH 11-15 AFTERNOON (branch `bf1115b`: fade, picking, seats/holds, room bar) — leftovers

- **[OI-426]** **BODY AUTHORITY epic MERGED (86c795f6, 11-15; plan `~/.claude/plans/body-authority.md`):** the
  server's `pose_book` owns seat/posture semantics, the client only geometry (one apply path,
  `applyBody` in InteriorTier). Leftovers: (1) the fight engine books nothing in pose_book (fighters
  are left out of the drift diff while a fight is live); (4) the `[pose_drift]` detector rarely checks in busy rooms (most pulses move
  someone) and is blind after a clock move until the next /api/room; (5) the courtesy rise / a page
  rising at entry / walking a seated woman off by the hand are not yet seen
  in play; (4b) since 276572fa a drift the detector names is HEALED (the client re-applies the
  book's pose; NPCs only), so (4)'s blind spots now delay a heal as well as a log line; (4c) the
  steers that act on the HELD roster between a turn and the next room read can stand a body up out
  of a fresh pose (bug inbox 20261116-232927, the placement steer, fixed 99b894ab) — the aloof
  branch of the facing steer (`aloofByBind`, InteriorTier ~21564) has the same shape, unaudited;
  (4d) a floor kneel/sit/lie booked while the client ran was never drawn by a roster read (only the
  pulse heal, ~27 s later) — fixed c6e60279 (placeLive sets a no-furnishing soul's posture to the
  book's; Playwright-verified on a world copy, pulse off: drawn on the next roster read). The 11-16
  23:50 drawn-standing after a reload was most likely a HOLD begun while she knelt (user 11-17): the
  hold took no shape and the client drew a standing embrace over the book's kneel - fixed 6fe90c06
  (the hold keeps her knees: waist / kneel_before_standing); not yet seen in play. Repro kit (Playwright scripts, the
  scratch patch they need - __forcePulse, __healDrift, a setPosture stack logger, a dev floor route -
  and the boot/stage helpers): `logs/kneel-repro/` in the main checkout;
  (6) after a fade on_top/underneath, the upper body walks ~0.7 m back to its own bed half
  before lying down; (7) a turn that both engages a hold and stages a contact walk may flicker the rig
  ~250 ms. Scenario: `backend/db/body_authority_scenario.py` (HTTP, model-less, 22 steps; run by hand).
- **[OI-457]** Furniture pick boxes cover a prop's whole outline at full height (the floor right behind a chair
  back still picks the chair); GLB-replaced props are sized from their built-in shape.
- **[OI-459]** Hair follow-up (BAKE_VERSION 7, A/B in its fix worktree's `game/test/out/hair-1115-ab2/`): plaits
  now start in the cap (occiput / behind the ear) and the coils are bent to the head - awaiting the
  user's look. The coils sit ON the ear (they cover it), so from straight ahead they still stand
  ~2 cm wide of the cap; making them sit flatter would mean tucking them behind/over a squashed ear.
- **[OI-463]** Carved hair, round 2 (BAKE_VERSION 8, branch `carved-hair-2`, NOT merged; the user has seen round 1
  only - his verdict on it is built here, the shots are `logs/carved-hair/shots2/` in that worktree):
  `spikes/mannequin/garments/carve.py` cuts fitted hair and beards with the wash in COLOR_0.G
  (`SOVEREIGN_HAIR_CARVE` = strength, default 0.75, 0 off). Nothing is hammered any more: loose hair
  and beards in strands down the fall; a braided head's cap in lines that converge on the plait's
  root / each coil / the coronet, a parting cut down a two-sided head; shorn, tonsure, balding and
  cropped hair in small chips laid from a whorl at the crown; wavy and curly hair take the cut and
  the wash in the grooves they are authored with (no new triangles). `hairmass.lock_drop` ends every
  hem in a few big lobes seeded per soul (`locks` param, 8 variants). Left: the lines of a gathered
  cap are sampled on an ~11 mm mesh, so close up a strand's flanks are faceted; wavy / curly get the
  wash only where the authored mesh is concave enough (subtle on a wavy fall); a braided head's cap
  has no lobes behind the ears; a plait's and a coil's own lobes are cut but have no lock ends; the
  lock variants add up to 8 bindings per hair style to the shared binding cache; seen only in rest
  pose and only on made-up souls for bowl / cropped / crown braid / tonsure / the curly and wavy
  long falls; not seen under a bycocket or seated; +3-7.7k triangles a head (plait 2.3k -> 8.9k,
  two plaits 3.9k -> 11.6k, coils 2.4k -> 8.2k, shorn 1.2k -> 6.5k, cropped 1.7k -> 7.3k).
  Look-dev without a bake: `SOVEREIGN_HAIR_CARVE_DUMP=<dir>` then `python -m garments.carve_look`.

## BUG BATCH 11-15 (branch `worktree-bugs-1115`, the 11-08..11-15 inbox) — leftovers

- **[OI-489]** Castles and keeps still take '<County> Castle' (`poi_generator.py` ~2758, pinned by
  `name_probe.py:295`); towns in new worlds have their own names (6e033697); Greyrockgard is not
  migrated. Design question for the user: should castles have their own names too?
- **[OI-494]** Hair bug batch 11-15 (BAKE_VERSION 6; A/B in the fix worktree's `game/test/out/hair-1115-ab/`):
  under a bycocket the hair is cut 1.2 cm below the hat's band (`cut_under_hat(below=)`), and the
  turned-up back brim does not cover that: a sliver of scalp shows at the back. Long front hanks still
  hang plumb ~2 cm off the body below the
  bust (hairmass.settle only draws the mass in where cloth is under it). The hide-mask change (skin by an opening is kept) draws
  1-17% more body triangles. Not seen: settle on curly long hair, on a fur collar / mantle / plate.
  `sword.py` still skips `("belt",)` rather than `wkit.BELT_PARTS` (girdle-hung swords).
- **[OI-501]** The people-look worktree's `out/anim` is behind the game's `Pair_*` clips: run `anim/p35.py pairs`
  there before `ship_clips.py`, or it overwrites `Pair_Embrace` / `Pair_Kneel_*` with the old ones.
- **[OI-506]** Group-parley speaker bidding (`main.py` ~4312, `scene_prompt_block(..., npc=None)`) still sees the
  intrusion block when two companions walk into a house with the lord (review NIT).

## DOORS — loose ends (2026-11-12)

- **[OI-514]** Nobody locks a chamber behind them: a lock opened by hand stays open (`door_state.set_lock` is
  persistent). The user was offered "the last one out with the key locks up" on 11-12; not built.

## FUTURE EPIC: PEOPLE WHO MOVE, AND THE WEALTH AND HAPPINESS OF A PLACE (user, 2026-11-14) — NOT STARTED, deliberately deferred

The user: "New people and town/county wealth needs to be in the same system, so they would go together as a
separate epic." His design to start from:
- **[OI-521]** Each SETTLEMENT has its own wealth and its own happiness (unrest), "using the existing wealth system on a per
  settlement basis".
- **[OI-523]** The COUNTY figure is derived: each settlement weighted by its population and added together ("to get the county
  wealth and happiness"). One source of truth; a county cannot disagree with its own towns.
- **[OI-525]** MIGRATION: "existing people would move around, because of resources, happiness (unrest), wealth, etc."
  New people from abroad may arrive with the foreign cogs, "but that means people would have to leave with them too".
- **[OI-527]** Until then (town-layout epic): the minting of stranger households as settlers is switched off behind one
  constant in `town_growth`; plots can still empty, fall, burn and be rebuilt; the unhoused take empty houses.
  "What counts as prospering" was left unruled because it gated only settlers and decay.
To settle when it is planned (the orchestrator's notes, not his): where people OUTSIDE any settlement count (the
castle household, farms and POIs); what every county-wide reader of wealth or unrest does once the county figure
is a sum (prices, taxes, risings); the read `logs/townlay/out_H1.json` maps where unrest and wealth live today.

## SITES, WORKS, WALLS AND THE CASTLE BY ITS TOWN (2026-11-13) — PLAN WRITTEN, NOTHING BUILT

Plan: the main checkout's `logs/townlay/PLAN_D.md` (v2; the user's rulings of 11-13 are its section 0; five
questions for him in its section K). In short: sites for the lord's works are made at world forge and only there
(point count by county area, a rarity table, hidden sites found by prospecting, a real vineyard); a work is
available only where its site exists; the order says where; one standing foreman at the player's seat; the folk
know; castle walls and town walls as works with reserved ground; the real castle beside its town, level inside on
a terrace cut into the real ground, seen from the town and the town from the keep, with a walk between them.
New worlds only. Build order in its section J; it starts after round C of the town generator (`PLAN_C.md`).

P4a leftovers (2026-11-15, branch `p4a-castle-town`, fix round `p4a-castle-town-fix`; the real castle in a
joined/citadel seat town's plan):
- **[OI-546]** **The town's castle grounds are a RESERVATION sized by the fort's tier**: `settlement_setting.CASTLE_RESERVE_BY_TIER`
  {1: 70, 2: 100, 3: 130, 4: 160, 5: 160} m square (the top tiers = `castle_grammar.curtain.EXTENT_CAP` + 10 m;
  user 11-15: a small keep does not need 160 m). The castle plan (P4c) fits a town castle's curtain and bailey
  INSIDE this reservation (rooms unchanged; the bailey tighter in a town than in open country, as real town
  castles were) and turns its gate side to the joint's `facing_deg`. The joint is stored on the fort's blob at
  forge as `town_joint` (`town_plan.town_joint`: facing, bearing, plan/true distance, terrace z, grounds, gate,
  junctions, the reserved square, in town-plan metres); lazily it is `town_joint(town_layout.plan_v2(seat id,
  kind, seat blob))`.
- **[OI-554]** **castle_tier reads a player Duke/King's own seat as a count's** (`castle_tier.castle_tier`: the player is left
  out of the "ruler seated at the fort" queries and his realm title's capital is the duchy/kingdom node, so only
  his Count title counts: on the testbed world Stagcross Castle, the player duke's seat, is tier 3 where an NPC
  duke's Castle is 4). Probably a bug, but it sizes the player's household and castle in play and is not plainly
  one: NOT changed. `castle_tier.forge_titles(player_seat=True)` matches it, so the town reserves what the castle
  will be. Decide with the user.
- **[OI-560]** **The King's seat can be under-reserved on a Count start** (fix round 2, G7; Carbon's review, not fixed): on a
  Count start `population_engine` (~line 5040) marks `kingdom_capitals.setdefault(k, random.choice(k_duchies))`,
  which can pick `duchies[0]`, the duchy the world-gen Duke liege already holds; at first boot
  `generate_rulers._plan_seat_claims` seats the minted King at a FREE duchy instead (`pick_duchy`: `free(d)`). So
  the forge's `is_kingdom_capital` county gets the king's reserve while the real King's seat is reserved as a
  duke's (a Keep there: 130 m where `castle_tier` in play gives tier 4, 160 m: 30 m short). The forge does not
  know the real seat (it is chosen from title holdings at first boot), so it is not a small change to
  `castle_setting`. Fix at its root: on a Count start choose the kingdom capital among the duchies the liege does
  not hold (as the Duke branch does at ~line 5000). `town_castle_joint_probe` R checks only the testbed (a Duke start).
  (PLAN_CT2 T9, 2026-11-18) Since T9 a wrong-tier seat never draws a house its ground cannot hold: the spot's fits
  are re-read at the play tier (`assemble._tier_ground`, `castle_spot.packet_fits`) and, with no room, it takes the
  tier's smallest design. But the SPOT is still the forge tier's: forcing the 64 rule-2 seats to tier 4, 39 spots
  hold no tier-4 house (they get the enclosure), and 4 (seats 5, 55; by-the-town 27, 29) fall to the legacy ring.
  The root fix is the forge searching the spot AND reserving (`castle_fit.forge_stamp`) at the tier the seat will
  really have.
- **[OI-575]** **The castle stands nearer its town in the plan than in the world** (`true_dist_m` vs `plan_dist_m` on the
  feature): a joined castle sits at 0.95-1.10 map radii in the world, far past a town's built edge; the plan puts
  it at the wall's nominal reach so the two meet. The bearing is true, turned up to 90 deg for water, the map's
  edge, the roads in, the river's side, a shore town's flank (`place_castle`), 120 deg as a last resort, and
  past that only onto dry ground when nothing within 120 deg is dry (fix round 2, G3; a note says so).
- **[OI-580]** **A loop city's joined castle beyond the loop**: when no ground on the loop's side fits, it stands across the
  river and no arc joins it (the river is the wall there); `town_castle_joint_probe` notes 2 of 3 seeds.
- **[OI-585]** **Seed #3 failures outside the probe's default seeds** (fix round 3, 11-16; present at be8920ed too, not the
  high-ground work): with `SOVEREIGN_CASTLE_PROBE_SEEDS=6`, `town_castle_joint_probe` fails [Town bridge_town
  joined #3] "a bridge end stands in the water" and [Town castle_gate joined #3] one loose arc end (416.5, 199.8)
  by the castle. The default 3 seeds are green.

## TOWN GROWTH AND DECAY (branch `town-layout`, 2026-11-13; `db/town_growth.py`, probe `town_growth_probe`) — server built; leftovers

A monthly pass over the HOUSES of a v2 place (hooked in `finance_sweep._people_month`): a house whose household
is gone stands `empty`; the unhoused take empty houses by family; a prospering town builds the next spare plot by
`founded`; a long-empty house in a town that is not prospering falls; a ravaged county burns plots from the edge
in; those still unhoused camp on the green; the steward's account and the reeve's talk get one fact line a town.
- **[OI-596]** **THE USER HAS NOT RULED ON THREE CHOICES the builder made (11-13):** (1) "prospering" for a raised town is
  purses (`town_liberties.is_prosperous`) OR at least 4 living commoners, because placeholder townsfolk hold 0d
  and by purses alone every raised town would only decay; (2) SETTLERS are minted placeholder households that
  arrive in a prospering town when the county holds more folk than the town houses - new strangers, at a rate;
  (3) [CLOSED by P9, 11-14: a raid now burns houses, `db/raid_burn.py`; settlers are switched OFF, `town_growth.SETTLERS_MINT`].
- **[OI-601]** **P9 leaves (server only, no client):** the whole place does not flee to the bailey, only its burnt-out households;
  the walled-town spare reads `walls_built` on the settlement blob, which nothing sets until the town-wall work (P10);
  the grant of timber is `POST /api/town/rebuild/grant|refuse`, `GET /api/town/rebuild/pending`, with no chip or reeve line yet;
  the lord hears of the burnt houses by the raid word and the steward line only; a kin who left service hears nothing.
- **[OI-605]** **No client yet:** `plot_state` rides each building of the payload and `camp {count, cids, green}` is new;
  nothing draws an empty, fallen or burnt house or the tents.
- **[OI-607]** **An unraised town has no camp**: its burnt-out households fall back into the county's numbers.
- **[OI-608]** **Refugees are an explicit register** (`unhoused` on the settlement blob, written by `faith_policy._relocate`
  and by the burning): ~400 world-birth souls on the testbed sit on their node with `home_id` = the node, so
  "home is the node" alone would camp reeves and sheriffs. Anything else that strands souls on a node is not seen.
- **[OI-611]** **A fallen or burnt Structure is marked, not deleted** (no door; `world_building` answers 410; never refilled):
  anything that routes a soul to it by id other than `world_building` is not gated.
- **[OI-613]** **`render_ride.reeve_lines`** can now return 3 lines (its docstring says 2). The steward's letter
  (`bearer.render_digest_letter`) has no wording for the town line: it rides the fact list as data.
- **[OI-615]** **Cost:** a quiet month 0.4 s over 394 places warm (2.4 s cold); a month in which 201 places move houses
  ~3-3.6 s; drawing the layouts of 374 never-visited places took ~77 s ONCE (the first month of a new world) until the first-pulse fix: the forge now keeps the layouts it draws (poi_generator `save_layouts`, never a fit_rule seat), and town_growth draws at most `LAYOUT_DRAW_CAP` = 6 uncached places a month (id order) for an older world, so its towns grow over the first months instead of freezing the first click.
- **[OI-617]** **Monthly pass yields (deferred 11-25, first-pulse I).** A monthly finance pass holds `kuzu_guard` and the
  `day-pass` write section for its whole month step (~11-15 s on a fresh world): a click, a room peek, a save
  or a quit that needs them waits it out (saves are refused after 8 s). The opening day now runs this pass in
  the background behind the intro, so the same wait can touch the intro's first room previews. Yield points
  inside `finance_engine._run_month` were built and taken out after Neon's review (logs/firstpulse/out_neon_i.json):
  a guard-only yield broke the `writing -> kuzu_guard` lock order (deadlock with `hold_background`), and full
  yields let a save persist emptied strongboxes (`withdraw_all` runs before them), let player finance clicks race
  the unsaved month state, and dropped `conn.__dict__["_sov_title_seats"]` on a reopen. A safe version needs
  the strongbox withdraw moved to just before `_atomic`, state flushed before each yield, player finance writes
  serialised against an open pass, and per-connection caches carried over a reopen.

## TOWN LAYOUT v2 — B2 wired the server (2026-11-13; plan `logs/townlay/PLAN_B.md`; `db/town_layout.py`) — leftovers

- **[OI-630]** **`game/src/world/stamping.ts` levels each lot's pad in the MIRROR frame** (its local x is
  ox cos a - oz sin a: w along (cos a, -sin a)). Every other reader of a lot - the building
  renderer (`settlementBuildings.ts` `Frame(x, z, -angle)`), `generate_house_interior`, landmark
  plans, world_api's door, StreetPlan, InteriorTier's step-outside, and since the fix round
  town_plan - uses w along (cos a, sin a). So at an oblique angle the pad is the building's mirror
  about its centre, on v1 towns as on v2. Pre-existing (v1); not changed because it moves v1
  terrain. For the 3D wave: rotate the pad by +angle (lx = ox cos a + oz sin a, lz = -ox sin a +
  oz cos a) and A/B a v1 town.
- **[OI-638]** A v1 forge-raised building's blob has no `angle` (only the lazy raise and, since the fix round,
  the v2 forge write it): InteriorTier steps out of it as if at angle 0. Pre-existing, v1 untouched.
- **[OI-640]** `set_plot_state` writes the layout file outside world_api's generation lock (it may be called
  under kuzu_guard, which generation holders take after the lock): a generation that loaded the file
  before and saves after drops the state from the FILE (the blob, the store, keeps it; a redraw
  re-applies it). B6 may want `load_cached_layout` callers to re-apply blob states.
- **[OI-644]** A v2 town's forge-raised house of the county's faith carries no `faith` on its blob (the county's
  faith is not known at the forge; every reader falls back to the county's). The lazy raise writes it.
- **[OI-646]** Mid Field City (greyrockgard bench): City Hall unplaced ("no frontage site fits a 41 x 66 m
  yard") - present at the B2 head, not from the fix round.
- **[OI-648]** The county map's town blob (`blob.boundary_rings`) is still the siting scatter's (the keep-outs
  were cut from it); only `visual_buildings` / `visual_roads` come from the v2 plan.
- **[OI-650]** `setting.river.crossings` of a v2 record are ordered upstream -> downstream; the wilderness
  points' scene settings stay v 1 (open_country reads `crossings[0]`).
- **[OI-654]** **F3-C hill roads (branch `f3c-roads`, 2026-11-15; `town_plan._switchbacks` / `_serpentine`)**:
  a climb whose cart road must be 45 m+ longer than the route is laid as a serpentine. Round 2
  (`f3c-roads2`): round hairpins kept as laid, monotone near-parallel legs, gentle hill roads eased
  onto the land (`_lean_route`), no V where a road meets the switchbacks. Leftovers:
  (1) the gentle-hill easing only moves roads outside the core that cross the contours for 90 m+;
  many village roads still have a steep 40 m at 1.5-2x their mean grade (a valley floor then a side).
  (2) A hairpin itself climbs ~0.64x the slope (17-23% on East Foxholm's): on a plane slope no planar
  turn is flatter at its tip; hairpins now prefer gentler ground, but the land is not benched under
  them. (4) Legs still fan up to ~47 deg (a constant-grade zigzag fans 2 asin(g/G); legs go down to
  0.05 grade on steep ground to narrow it). (5) A climb in a map corner with no room keeps its
  straight route. (7) Two primary roads meeting at the nucleus can still form a spike/V (Easting,
  Ulwell; pre-existing in round 1).
  (6) Pre-existing tight street turns (radius ~1.5 m, present on `town-layout` too) in Valwood City,
  Edgeholm, West Great Isle Town (town streets, which `town_plan_probe.hill_road_faults` does not
  check) and Great Gorgarth's end loop (a village street; not among the probe's fixtures). North
  Oscliff's 351 road keeps a 56 m pull over 12% (its excess is under 45 m).

## INN & ARRIVAL (branch `inn-fixes`, 2026-11-12; plan `~/.claude/plans/inn-arrival.md`) — leftovers

From the 11-12 playtest (a ride to Deepford Town, a night at Tavern [2]). Built: skip-to-arrival stops
at the gate; who sleeps where at the counter (`lodging.default_placement` / `place_company`); REAL KEYS
(`db/keys.py`; inn chambers lock while rented; noon return; followers pass behind a key); the keeper's
ledger and the companion's bed in the prompt; arrival in the stables' yard / road mouth
(`db/town_arrival.py`); a town walked at real pace + Hasten; the street bows to a recognised lord;
plain-clothes prices at shops; purpose from town duties (`db/town_purpose.py`); the reeve's welcome,
the hall's guest chamber and the supper (`db/town_welcome.py`). Left:
- **[OI-680]** **The booked-guest pass** (`door_locks.booked_guest_pass`): while NO key to an inn chamber is out,
  the booking's party passes its lock — a safety net for a booking path that does not cut keys. Every
  path now calls `lodging.sync_keys`; the pass may be removed once that has held in play.
- **[OI-683]** **Keys die on an interior reset** (room ids are re-minted); an inn key only lives a night anyway.
- **[OI-684]** **A keyless roommate who walks back alone is refused** and must knock (her bedfellow holds the key).
- **[OI-685]** **The supper has no seated scene**: the parley opens through the appointment room view at the hall.
- **[OI-686]** **The reeve's welcome needs a WRITTEN head**: on the testbed every reeve is a placeholder until written
  (the seat circle is queued at boot; other towns' heads are written by the journey's arrival prep).
- **[OI-688]** **"Hearing the reeve's account"** fills purpose when the lord shares a keep room with a riding head on
  render day (`render_day._hear_accounts`) — no explicit "hear the account" act exists.
- **[OI-693]** **Live smoke (E4B, 11-12): the companion's bed line was carried but not used** - asked "Where are you
  sleeping tonight?", she said she had "not yet decided" (A5); the keeper DID read his ledger right
  ("you took the Dove Chamber"). Replay that turn before rewording `DYN_ROAD_LODGING_*`.
- **[OI-696]** **A thief's own walk on a stolen key** is recorded as housebreak only on the lord's moves and the
  follow lane; the idle engine's other NPC door steps do not call `key_deeds.stolen_key_entry` yet.
- **[OI-698]** **A town hall / castle guest chamber** is not `is_inn_bed_room`, so the client's "never shut inside"
  exit and "Walk through" only cover inn chambers (the server's `shut_in` covers all guest chambers).
- **[OI-700]** **Live smoke**: `backend/db/inn_arrival_live_smoke.py` (A1-A8; logs `logs/innbugs/live_smoke_*.txt`
  in the main checkout). The harness's backend STOPS a llama-server it finds on :8080 when it quits:
  restart the server between runs.

## TOWNS M2 + M6 (branch `towns-m2m6`, 2026-11-13 night) — built; leftovers

Plan, reviews and decisions in the main checkout's `logs/townlay/` (PLAN_A.md with its AFTER ARGON sections,
FIXES_A.md, out_rev*.json, out_drev*.json, FOLLOWUPS.md). Built: the mill counter and watching the measure (P1);
books copied at a Scribe and the Scholar's posts (P2); customs - the port ledger and searching a landed cog (P3);
take ship - `db/passage.py`, the deck, sea risk for passengers, arrival at the Docks (P4); the town muster yard
(P6); a town's character in its people's talk and the Towns book data (P8); debt for a liberty (P9); a strange
town's places learned by their signs (P10). Deferred by the user: confession (P5) and horses (P7), above.
- **[OI-712]** **NOT SEEN RUNNING:** every client piece (the service panels, the voyage journey bar, the learned directory)
  typechecks and nothing more: no browser, no check at UI zoom 2.
- **[OI-727]** **Sign range 7 m** (`SIGN_READ_M`, SettlementTier): in a dense town it may read the back door of a building a
  row over. Other screens (journey bar, interiors, the trade panel) were not checked for name leaks.
- **[OI-729]** **The service menu entries match furniture by NAME** (bins, millstone, counter, workbench, writing desk, weapon
  rack) and the building by its charter subcategory: a future interior generator with other piece names would
  hide them.
- **[OI-734]** **Take ship:** port to port only (no land + sea stitching); boarding is refused while carrying trade lots, so
  baggage lost in a wreck is not modelled; companions are not asked consent; pirates' takings leave the world
  through the same sink as road robbers' (`travel_events._spend`, `to=None`); an already-raised coastal port of
  an old world gets a Docks LOT on first serve but its Docks STRUCTURE only when the lot is clicked or the town is
  fully ensured; the Voronoi `_ensure_docks_lot` is covered by a standalone smoke, not a probe; deck weather (F9)
  has no offline check; an heir whose seat cannot be reached by road is left at the port (`stranded_at_port`).
- **[OI-740]** **Debt for a liberty:** a burgess loan that passed to a town's HEAD (`finance_loans._burgess_office_heir`) stays
  with that man after a new head is chosen, and no debt offer stands until a Warden holds it again (heads change
  in several writers: no single hook). `bearer.petition_letter` does not voice the debt (fields `forgive_d`,
  `debt_owed_d`, `debt_creditor_name`, `coin_d`, `debt_void`). A Warden who spent the coin before a
  partial-forgiveness return cannot return it (logged, not masked).
- **[OI-745]** **Customs:** landings logged before 11-13 have no `evaded` flag and fall back to the old rule (owed nothing and
  not exempt = smuggled), which can accuse an honest ship. "Away on a journey" for an officer has no probe.
- **[OI-747]** **`world_settlement_learn` computes the own-realm check on its refusal path** (2.6 ms a call on the testbed).
- **[OI-748]** **`town_character.of()` must not be called inside an open transaction** (it writes the blob once, under
  `kuzu_guard`): documented in a comment, not enforced.
- **[OI-750]** **Live smoke with the model:** see `logs/townlay/` for what was run; the town's character in talk, the deck
  scene and the miller were the things to replay.

## TOWNS — THE MISSING PIECES (branch `towns-missing`, 2026-11-12 night) — M1, M3, M4, M5 BUILT; leftovers

Handoff `~/.claude/plans/towns-missing-HANDOFF.md`; plan, reviews and decisions in the main checkout's
`logs/towns-missing/` (PLAN.md, PLAN_REVIEW.md, FIXES-1.md, FIXES-2.md, rev*.txt). Built: the two-layer crowd
(B1), errands by trade on real routes (B2), one venue resolver (B3), street talk overheard within earshot (B4),
ride-talk through the gate + his horse (B5), the town raised during the ride (B6), the head's household (B7),
souls written on a sign of intent (B8), calendar merchant/work/promised (B9), Towns book drill-ins (B10), the
render-day letter (B11), the league's urgency brought up to date (B12, user's ask 11-12).
- **[OI-761]** M2 and M6 were built on 11-13 on `towns-m2m6` (the section above), except confession and horses (deferred,
  below) and growth and decay, which waits on the new town layout (branch `town-layout`).
- **[OI-767]** **CONFESSION / ATONEMENT BY FAITH - its own epic (user, 11-13: deferred whole).** His design for Catholics: in a
  church or chapel (town church, the keep's chapel, the grounds chapel) the player arms a matter chip telling a sin;
  the priest names the penance by severity (prayers, or a monetary penance); accept / decline by chips. Found on
  11-13 (`logs/townlay/out_R3.json`): `church_court.penance_fee` and `deeds.set_outcome(absolved=...)` exist; no
  parley flow has all three steps (compose a held ask + `turn_contact_offer` + the offer banner); NO seal exists
  (`word_spread._spread` passes a 'secret' deed to TRUST>=50 intimates; `lapse_hushes` drops a hush at opinion < 0),
  so a confessed deed needs a non-lapsing hush. Other faiths need their own forms: Orthodox (fasting), Sunni and
  Jewish (no confession to a cleric: what the law asks, alms / amends to the wronged); Norse, Tengri, Slavic and
  Atheism have no sin per se (user) and get nothing; Cathar is in the catalog but not pickable in the wizard
  (user thinks unused); the Sisters undecided.
- **[OI-777]** Street earshot (G2): `npc_scene.street_spots` cost on a CITY street (~300 souls) is unmeasured (35 ms for 2 souls
  on the testbed town). Not mirrored from /life: the drawing budget and a sneaker's hiding (a hidden sneaker can be
  heard; a soul past the budget still has a spot).
- **[OI-780]** /life on a big city: warm ~110-165 ms (at the ~150 ms budget), the first call of a quarter hour 250-330 ms (the
  sweep + top-up); the far layer's "cheaper per-figure path" was not built.
- **[OI-784]** Plot SUPPORTERS get no plot urgency in the league (only leader/recruit act on plots).
- **[OI-786]** The settlement layout is no longer prefetched before arrival (it carried a stale `mounted`/arrival point):
  warming the town for a faster first paint is still open.
- **[OI-788]** B4 residual: a hail sent while a Join's /api/scene/join is in flight relies on request order.
- **[OI-789]** The herald's cry on castle grounds hangs over the lord when the herald is not on the grounds (interior rule).
- **[OI-790]** Not live-smoked by a person: see the live smoke report in `logs/towns-missing/` for what the model did.
- **[OI-791]** **GROUNDING (live smoke T4, 11-12):** the town head's CLERK, hailed in the street, said "I am a clerk of the
  keep" - he is the reeve's/mayor's clerk at the town hall. He is minted with roles ["Resident", "Clerk"] and no
  fact says whose clerk or where (placeholder_generator head_house staff; no role-duty table exists). Fix as a
  FACT in the soul's context (his master and the hall), replaying the turn ~30x before/after per the grounding
  rule - not a wording patch. Evidence: `logs/towns-missing/smoke_T4.txt`.
- **[OI-796]** **GROUNDING (live smoke T2, 11-12): the model mangles £sd in a letter.** The steward's render-day letter turned
  "£7 2s 8d" into "seven shillings, two shillings, and eight pence" and "about £2 9s" into "two shillings and nine
  shillings" (E4B), and "went home without being heard" into "without speaking a word to one another". Every
  model-facing money fact is `fmt_lsd` notation; no words formatter exists. Structural fix: one money-in-words
  formatter for facts handed to a letter/talk prompt (all lanes, not this letter), replayed before/after. Evidence:
  `logs/towns-missing/smoke_T2.txt`.

## LIVING TOWNS (branch `living-towns` off `prompt-shortening`, 2026-11-09/10; plan `~/.claude/plans/living-towns.md`) — NOT MERGED; leftovers

- **[OI-805]** Warm-up of the arrival layout REMOVED (F3, 11-12): JourneyBar fetched `/api/world/settlement/{to}` at 75% of the ride,
  but before arrival was recorded (so `arrival.mounted` and the approach point were stale) and over the last tick. If a
  warm-up is wanted, do it server-side after arrival is written, never from the ride.

**FX3 (11-12, the late diff reviews, Argon 1-9; probes `fx3_probe` + checks added to `cutpurse_probe`).**
- **[OI-812]** The first reeve's house is peopled WITH HIM when the town is raised (reeves.raise_house, called from
  generate_on_demand._populate_structure). NOT covered: the SEAT county's town at world birth (its houses are populated
  before its reeve is stamped), a head minted later after a death, older worlds.
- **[OI-821]** post_engine._head_household reads LOCATED_IN too. LEFT: placeholder_generator._place_in_house sets home_id only when a
  leader exists (townsfolk minted in play have home_id '' until the next boot's doctor): maybe deliberate, left alone.

**FX2 (night of 11-12, the second diff reviews: Carbon `outNightB` + the noon tavern both reviewers found).**

**LIVE SMOKE of the night's model paths (11-12 late, `backend/db/town_live_smoke.py` S1-S11, real Gemma 26B):** S1-S6 17/17; S8 the rite letter, S9 the lord names the head (letter, card 'Name him', confirm over HTTP), S10 a loan asked in person by the chip (the terms line carried; the Warden DECLINED a pound with GBP125 to lend, her mood 'sad' after a forced parley - one sample, the accept path not exercised), S11 the liberty petition letter (it invented granaries and muster rolls until the petition carried the town's true reason, `town_liberties.WHY`; rerun grounded) - all hard checks green. Logs: logs/towns2/live_smoke_late.txt, live_smoke_s11.txt, smoke_s8_s11/ (s8, s9b, s10, s11). The smoke run stops the llama-server at its end (start it again between `--only` runs). Prose is the user's to judge.
**VILLAGES (P8, night of 11-12; `db/village_life.py`, `village_life_probe` 78 checks, weekly; look-bench states
`village` / `village-feast`, driver `game/tools/ui_village_green.mjs`).**
**A TOWN'S LIBERTIES (night of 11-12; builder branch `worktree-agent-a882491ef4ee0242d`, probe `town_liberties_probe` 70, weekly; tsc 0).**
- **[OI-907]** Left: the reeve asks IN PERSON on render day (only the letter exists); a refusal is not a public deed (no `refuse_liberty` in the deed
  catalog, so the town judges by the regard bump, not by virtues); NPC lords grant nothing (P7 "by temper"); no liberty is ever withdrawn
  or lapses; walls/gates, a town court and freedom from toll are not liberties yet; the farm is reckoned on ONE month's share (the render
  is seasonal); undealt places outside the seat county keep the old rules; a granted village fair has no Market building/stalls of its own.
  PROMPT TEXT added (orchestrator owns wording): `petitions.PETITION_KINDS["liberty"]["why"]` (the opening writer's directive for the
  head's words at the door) and the letter facts of `reeve_choosing._letter_facts_named` / `town_liberties.ask_text`.

**TOWN SERVICES II (night of 11-12; builder branch `worktree-agent-a72ac6a0966e52da6`, probes `post_house_probe`
28, `stables_probe` 26, `loan_in_person_probe` 42, all weekly; tsc 0; stills `backend/db/look_bench_tmp/ts_out`).**

**FOURTH RUN (11-11; merged by fast-forward into `prompt-shortening` @ b5e3428c first, then built on;
designs, reviews and briefs in `logs/towns2/` IN THIS WORKTREE).** The user handed prompt text back to
the orchestrator ("I will simply revise as we go"). Built, each with its probe:
- **[OI-977]** FIXES-2 / FX1 (night 11-12, Argon's review `logs/towns2/outNightA.json`, the noon tavern excepted = FX2): 9 of 10
  findings fixed with failing-without checks (memo resets in `tick_engine.configure`; the hanging's witnesses at
  catch-up; `run_due` order and the lash's hold; `town_rites.close_out` cancellations on any day and `seed_church`
  marking the lord's attendance; the town court's grace/`summon_identified`/empty docket/walk-up flag;
  `petitions._stage` no `None` location; the fair's strangers restored before the street sweep; the clergy
  feast procession from the faith's own house and not in a storm). NOT DONE, left on purpose: (a) the
  tick_engine town loop still drops a rite's cast into `away` (their pottering draws are not taken inside the
  rite's window, as for a traveller; keeping the draws would mean copying the whole branch ladder);
  (b) `/api/town_court/convene` still answers `no_matters` when only chancellor-taken lesser matters wait
  (the keep's moot does the same; the chancellor dooms them). `town_rites.give_blessing` does not exist.
  *(Stocks catch-up home restoration resolved in Epic 2.5 Wave 1: `punishments.release_stocks` restores durable `LOCATED_IN` and moves live `locations[cid]` home on catch-up.)*
- **[OI-988]** HOLD COURT IN TOWN (plan 7c, night run 11-12, branch `worktree-agent-a2cc9533fc9d4ef37`, merged into living-towns):
  `db/town_court.py`. The lord standing in the HALL (the street door's room) of a Town / City Hall of a town
  of his own county, 07-20h, is offered "Hold court here" (`/api/room` `town_court`, `POST
  /api/town_court/convene`); an on-demand `town_court_sitting` (shire-style, one per town and day, three at
  most) with the moot's own hearing (reeve in the chair, the town's docket: cases with a party living there or the
  deed done there; the Hall is NOT cleared). `pass_` (tick) walks the town's WRITTEN souls with a real grievance
  up to him in the Hall (office hours 13-17, or while his court sits at doubled dice) through the petitions
  machinery (`_candidates(pool=, die_mult=)`, `open_petition(in_person=)`, `_stage`); a petitioner who cannot
  reach him is withdrawn. A doom given there is a public `judgement` deed (new kind, 146 now) witnessed by the
  written souls in the Hall (`witness_judgement`). `town_court_probe` 52. Left: no calendar entry (the moot is a
  fixed slot; a town court is opened by presence); a thin reeve is not a witness (thin souls hold no deeds); the
  Hall shown in stills is the OLD-kit Registry Hall (the testbed's halls predate the town hall plan), so the
  dais is not shown; no live walk-up still (needs the model's opener); a rural village has no Hall to hold court
  in; the keep's stand-in treats a lord in town as "away" (unchanged).
Left from this run:
- **[OI-1003]** Neighbouring keeps' servants visiting a NON-seat town (only forts already in play are read).
- **[OI-1007]** Selling plain wear back at the Tailor / Weaver; a purpose-built Tailor /
  Draper / Mercer interior (they use the generic one); clothes prices ignore the cloth-bolt economy.
- **[OI-1009]** THE JEWELLER, BACKEND (WP-J, branch `worktree-agent-a635edd2f11101db0`, merged into living-towns, 11-12 night; design
  logs/towns2/WP-J.md, Argon's review outRevJ.json, every decision adopted): accessory slots `ring`,
  `ring_2`, `brooch`, `neck`, `circlet`, `wrist` (worn stays {slot: ONE instance}; `OC.SLOT_ACCEPTS`
  lets ring_2 hold a ring), `OC.METALS` / `OC.STONES` (apart from FABRICS / TRIMS, tiers on the
  sumptuary axes), 11 pieces in `OC.JEWELLERY`, price = slot base x metal + stone + engraving, the
  Jeweler's weekly shelf on blob["clothes"] (capped by county wealth), silver_ring / arm_ring are
  wearable silver (`arms.JEWELLERY_GOODS`) with the sumptuary law at the counter, commissions at the
  Jeweler with the server-served ENGRAVING chips (none / arms / pious word / a known name),
  the clothing text names worn jewellery, a gift's real value and the engraved-name fact
  (`engraved_cid:`, doubles `deeds.severity_factor`) reach `supports.note_gift`. `jewellery_probe` 81.
  THE CLIENT (11-12 night, branch `worktree-agent-ae4f8c0815696ceed`): garmentShapes.ts draws ring /
  bangle / brooch / chain / pendant / circlet (and the six slots fall back to them); the Wardrobe's
  Jewellery place (a ring fills the free one of ring / ring_2, both taken it replaces the second, a
  chosen one toggles off; a ring chosen as the second stands under "Second ring"; a refused preview
  such as `clash` is said in the status line before Put these on); the shop panel at a Jeweler: The
  piece / The metal / The stone (optional) / The engraving / Confirm, barred metals and stones shown
  greyed with their reason, the engraving chips with a name list (kin first, 12 then "All N names"),
  the spec carries only the chip (`{kind}` / `{kind:"name", cid}`); Wares rows of jewellery under a
  "Jewellery" filter, a goods row's `refused` shown as a refused garment's. Stills
  logs/settlements/shots/jewel/review.html (look_bench state `jewel`, driver ui_jewel.mjs).
  LEFT: the per-rung prices on the picker are the menu's pence x the maker's multiplier (the day's
  haggling is only in the live quote); the barred metal list is every forbidden metal, not the piece's
  own (the menu does not serve a piece's full metal list: a gilt rung can show greyed on the hammer
  pendant, which comes in no gilt); the warm-regard auto-wear of a gift (the gift-picker wave). NPCs are rolled no jewellery (a noble
  owns a ring only by purchase or gift); the engraving is not in the clothing text (it is read off
  the piece); a gift of the same minute to the same soul is one deed (live_id).
- **[OI-1035]** The picker's "Not to be had here" is the counter's whole list, not the chosen garment's; a counter with
  nobody keeping it still sells off its shelf (older behaviour).
- **[OI-1044]** The lord's walk to a stall across the square can cost him most of an hour of game time (the
  existing street walk, strollTo -> setPose), and so carry him past the 15:30 close. Measure the
  street walk's minute cost before anything else in the market.
- **[OI-1049]** The bath and alms wedges were typechecked, not run in a client; the bath is offered on a bench /
  pool / tub in a room named Bathing Hall.
- **[OI-1051]** "Commoners speak freely to their equals" (user 11-09) not changed: measure a town talk first.

**PUBLIC JUSTICE SEEN (P6, 11-12 night run, `db/public_justice.py`, `public_justice_probe` 50).** The
stocks and the lash are staged for NOON of the county town's next MARKET day on its green (an
EventNode `public_justice`); the rope keeps its dawn and the SHIRE's rope now waits for it too
(the sheriff its judge of record). The condemned is held on the green by the schedule ("In the stocks
on the green", kneeling for the lash); a keyed share of the town's own people come to watch for the
hour (the schedule's die, so seed_street, the sweep and /life all agree; the life endpoint stands
them in a ring by the market cross, turned to him). The WITNESSES are the written souls who were
there (the schedule's crowd at that minute, the live street, the lord): each SAW the new public deed
`public_punishment` (the judge its actor) and judges him by its own values (the stocks show Just; the
lash betrays Forgiving; the rope Compassionate and Forgiving), and hears the crime cried. Nobody else
of the town learns it at once any more (the old `townsfolk` lesson): the Word carries it. A staging in
the lord's own county by another hand is told him on the spectacle's own node (the sheriff writes,
else the steward), and the calendar shows it (kind `justice`) once he knows. punishments.on_tick now
also runs from the tick wherever the lord stands (it ran only in a castle bubble). Left:
- **[OI-1075]** Stills `logs/settlements/shots/justice/` (main checkout): unjudged look.
THE TOWN'S RITES (night run 11-12, branch `worktree-agent-a1ed4ece31f0472d3`; `db/town_rites.py`, `town_rites_probe` 68, weekly):
a NOTABLE of a town of the lord's seat county (`reeves.town_notables`, re-read weekly) who is betrothed (or
whose child is: a wedding on the betrothal's day, 11:00), has a child born (baptism / naming rite a week after,
10:00), or dies (funeral the third day, 10:00) is a rite of the town. The family writes (the existing letter
path, purpose `town_rite`; the facts are who, church, date, hour); the rite is on the calendar (kind `rite`)
only once the letter is OPENED. At its hour the cast (principals, family, a few of the town) are in the town's
house of the principal's faith: `schedule_for` (hook in `resolve_schedule`), `town_tick` (beside
`outings.town_tick`; walks them in with `idle_engine.send_to`, out after), `seed_church` (presence_seed). The
lord in the church at the hour attends: public deed `rite_attended` (hosts warm by the regard rule; the rest by
`virtues`). At a baptism, in the church, he may OFFER to stand godfather (top-row chip `stand_godfather`, the
parent answers by `reply_to_offer`, `parley_rite_ask` like `parley_plot_ask`): public deed `godparent`
(`town_rites.godparents_of`); no kinship edge exists for it and none was made. Invited (letter opened before the
rite ended) and absent: the hosts' opinion -6 / trust -3, once; a letter never opened is no snub. Store:
`matters_state['town_rites']`. Left:
- **[OI-1090]** A wedding's REAL ceremony is only the rite for NOTABLES; a castle wedding keeps `religion_ceremonies`. The
  couple are placed in the church at the hour, but nothing marries them there (the edges are the lifecycle's,
  at midnight of the day); a rite is not an event the lord can take part in beyond standing in the church.
- **[OI-1093]** The cast stand in the entrance room; no seating, no officiant is added (the priest is whoever the town has).
- **[OI-1094]** A funeral shows no body or procession; the grave is not staged.
- **[OI-1095]** The lord's companions are not kept out of a cast they belong to (kin of a principal who ride with him).
- **[OI-1097]** The notables list lags a week: a notable made this week has no rite until the next re-read.
- **[OI-1098]** Hosts that are thin souls take the deed's regard (OPINION/TRUST edges) but `word_spread` ignores them.
- **[OI-1099]** The chip, the calendar entry and the letter are untested against a live model (prompt text lines are the
  orchestrator's: `word.LETTER_PURPOSES['town_rite']`, `dialogue_dynamic_prompts.DYN_RITE_GODFATHER_ASK`).

Built so far: town names of their own; the market on the market's lot; a companion arrives beside the
lord and keeps her home; staggered dinner and feet that step in a town; signs, names in the air (Z) and
the town's directory; the reeve as an office (`db/reeves.py`, `HEADS`); an order on the soul-writing
queue; the company lodged at an inn's counter; the actor loop in a town (`idle_engine.pump_town`).

Second run (11-10, day): the far-town ride, the unraised town and the stall sellers at scale 2 RUN in a
real client (headless, world copy; driver `game/tools/ui_far_town.mjs`); no Span on the road; the render
ride and render day (`db/render_ride.py`, `db/render_day.py`); the Towns book (`db/towns_book.py`,
`game/src/ui/TownsPanel.ts`, key O); the townsman's day (errands after noon, a gradual street, evenings,
weather); the "Go home" order; the seat town's notables; a dead lord's company goes home; two calendar
leaks; the kin road measured (42 of the seat keep's 90 household souls have a spouse, parent or child
in the seat county's towns: `restaff_with_locals` works). Handoff: `~/.claude/plans/living-towns-HANDOFF.md`.

- **[OI-1115]** **Never played by a person.** Everything on this branch is proven by probes, an HTTP scenario and
  headless client runs; none of it has been played. Not re-run in a client after their last edits: the
  Wait menu on the road, the raise's `town-raising` hold on Wait / "a minute", the unraised town's veil
  line, the Towns book's two caption fixes, the Go home tile.
- **[OI-1119]** **Every look is the user's to judge** (user, 11-10: he checks looks himself at the end). Stills in the
  main checkout: `logs/settlements/shots/` (signs, labels, directory, the crowd: accepted 11-09 or
  unjudged), `shots/journey/` (the far-town ride, the unraised town, sellers at scale 1 and 2),
  `shots/towns_book/` (T14, T15 and T24 show FIXTURE figures: the testbed has had no account day).
  **Strangers in a town stay faint: decided (user, 11-10), not an open question.**
- **[OI-1124]** **The raise, left:** Halt cannot cut into a CITY's first step (one request of 45-63 s: every building
  and room in one write; the request now waits 300 s); arriving at night was not seen (the bench lights
  every shot at noon); on arrival in West Den Town the lord stood alone at the town's edge in open snow.
- **[OI-1127]** **The lord's company in a town** (`journey_runtime`, `schedule_model._away_with_lord`, `travel_api`):
  - Left behind when the lord SETS OUT from a town, a companion now rides home alone (`db/ride_home.py`,
    journey kind `home_ride`; `travel_api._send_left_behind_home`; an hour's road or less, or no road,
    and she is home at once; she remembers being left). "GO HOME" IS A COMMAND TILE now (11-10: put
    to her in the talk, hers to accept; `ride_home.can_order_home` / `order_home_accepted`,
    `go_home_probe`; the accept branch in `parley_turn` needs a model turn and was not run; its one
    prompt line `DYN_ORDER_GO_HOME` is for the user's review). "WAIT HERE" IS DELIBERATELY NOT BUILT:
    a soul waiting in a town needs lodging of her own, an end to the waiting, and
    `_send_left_behind_home`, `_player_arrival` (which overwrites `last_trip`) and
    `schedule_model._away_with_lord` to know she waits. Still wanted: the soul's OWN decision to leave
    (a night with no bed: an idle intent, which
    is prompt text); the same for a lord who leaves a town by a hop too short to be a journey, or who
    leaves her at another lord's CASTLE (never from a castle: a house keeps its guests). Her ride is
    not on the lord's map and meets nobody on the road (not an `npc_` kind, by design). The wording
    of her memory ("... rode on from X without me, and I took the road home to Y alone.") is mine:
    review it.
    Review leftovers (Argon 11-10, checked): a KNIGHT riding home alone shows as "with the lord" in the
    roster until he lands (he is counted with `_with_lord_cids` so he is not sent on patrol or
    mustered; a state of his own is wanted); one the law holds when the lord leaves is dropped from
    his company and stays in the town, and nothing sends her home when she is let go; an heir who
    inherits while on a `home_ride` was not walked through (`heir_travel`); a soul with no bed goes
    home by `home_id`, which for a hired castle servant can be her old town house.
  - Away from any castle the party that rode out is COMMITTED to the ride back
    (`travel_api.invite_riders`): she cannot decline. Keep it until inns and the wild run a loop too.
  - After a save and load in a town the company stands at the town node; a follower's tail (in memory)
    is not re-armed, so she no longer follows him into buildings until asked again.
  - A tail on the lord in a town lasts 3 days (`COMPANY_AWAY_FOLLOW_MIN`); guards get feet, no tail.
  - `/life`'s `LIMIT 80` can cut a member of the party on very full castle grounds (a town's is 400 and
    its street is bounded by its budget, WP-M).
- **[OI-1156]** **Beds for the company.** Renting at the counter books them (`lodging.rent_at_counter`,
  `booked_room_of`) and the night puts them in their booked rooms and the common room in the morning
  (`main._company_to_bed` / `_company_rises`, `town_night_probe`). Left: a member with NO booking stands
  where she was all night; the counter's quote shown before paying is still for one head; a town with
  no inn, or a village, has no lodging at all; a night that ends in an ambush leaves them abed (not
  driven by the probe); an inn standing alone in a county is coded for but untested; her walk from the
  taproom up to his chamber in the morning (the follow pass, door law) is untested; the night spends
  ~11 h of her 3-day tail. `travel_api._social_room` has no ORDER BY and its "common" test could match
  the Common Loft. The lord can still sleep on a taproom floor for nothing (older item below).
- **[OI-1165]** **The seat county's circle** (`reeves.seat_circle`, boot block in `main.py`): the seat's head, the
  sheriff, the church head and the other towns' and villages' heads are named to the lord and his
  council (KNOWS_NAME via `seat-circle`) and queued to be written at `ENRICH_RANK_TOWN`. THE SEAT TOWN'S
  NOTABLES too (11-10, `reeves.town_notables` / `queue_town_notables`, `seat_cast_probe`): up to 12, the
  head, the inn and tavern keepers, the keepers of its other working buildings, and the heads of its
  three largest houses (the eldest adult of each), named to the lord and council and queued at boot and
  again when the town is first shown (its shop keepers exist only then). Not built: written burgher
  HOUSEHOLDS with a trade, an alliance and a grudge dealt at the forge (plan section 5; its
  prerequisite "a thin soul's dealt past is lost on its later enrichment" still stands, further down
  this file); the same for the county's other towns and for villages; other counties' towns (the
  reeve and a small arrival cast on the ride there); bonds between these officers and anyone. The kin
  road keep-to-town already works (measured 11-10: 42 of 90 household souls have close kin in town).
- **[OI-1177]** **The town actor loop, night run 11-12 (`town_sightings_probe`, branch of agent a79ae1ffe):** the town now
  has EYES, a HUNT and WITNESSES (idle_engine "THE TOWN'S EYES"). (1) SIGHTINGS: `_town_sight_sweep` each
  pulse - a roster soul notes the written souls (and the lord) in her room, and from a THRESHOLD room (a
  door to the street) the street; the trail (`_town_note_departures`) follows a soul through a door of her
  building, out into the street, or in at a door from the street, never across the town; kept per town
  (`_town_prev`, gap > 30 min = no departure), belief in the castle's own `_last_seen` (saved with the world).
  (2) SEEKING: `seek_person` / `confront_person` (and `seek_company` with nobody beside her, which becomes a
  seek of someone she has seen) may go for a soul with a FRESH sighting inside the town (`_town_reach`; the
  lord under her own roof is struck as a fix); the castle's `_advance_searches` takes a hook for a
  Settlement only: where the door graph says unreachable (two buildings, or a building and the street) the
  hunt crosses by `_town_hop` - a room at a time to the door inside the lord's own house, an abstract
  placement from a threshold or off his stage (send_to's rule). The talk opens where they meet as the
  TOWN's own scene; a seeker and her quarry stay on the roster while it runs (`town_engaged_ids` ->
  `_load_settlement_roster(extra=)`, main.py's one call site); a company soul's tail on the lord is given
  back when her hunt ends. The prompt's ELSEWHERE list in a town holds the souls she has seen, with a
  fact line "You last saw them at <place>" (idle_render `_person`, PROMPT TEXT, orchestrator owns
  wording). `follow_person`, `gossip`, `proselytise` stay at-hand only. (3) WITNESSES: the castle's
  deed-witness lane (roster souls only, rules die - no mind-lane entry, `mind=False`) and skulker-witness
  lane run in `pump_town`; `witness_react` is allowed by the town gate. NOT built: the street seeing
  into a house (no sight through a door), thin townsfolk as observers or targets, a hunt that follows a
  quarry ACROSS town on the pulse once he leaves the roster-building (it re-aims by belief/schedule and
  gives up at 5 looks / 45 min like the castle's), the mind lane, errands, doors, crimes, bodies
  and the courtship date lane in a town. MAIL (4) was read and left: in a town `_bubble_fort()` is None,
  so `post_engine._remote_replies` already answers a town soul's letter (a background reply, the
  understudy past the window); an idle-lane reply at her desk would double-answer it unless
  `_remote_replies` is told the town is a bubble - a live-play decision, not built; the street's own witnesses of a deed done on the street are only
  those on the roster (the lord's house or his street).
- **[OI-1204]** **The actor loop in a town is v1** (`pump_town`): the company and written souls beside the lord talk,
  brood, follow, write and answer a ride summons. NOT run there: errands, doors, crimes,
  bodies, the mind lane, mail, the romance date lane, obedience turns, the star sweep. A
  castle scene left running when he rode out is ended from the town only where its own advance would
  end it (the two parted, or it outran `SCENE_MAX_MIN`); a YOUNG castle talk still holds the one scene
  slot until it times out, and town talks brood meanwhile. Nothing closes a scene when the lord LEAVES
  a place (a castle pump will advance another castle's scene). Need bars do not run in a town at all
  (the fills read the castle rota): the company's hunger and sleep stand still there. Whether the town's
  client draws a soul's walk-up to the lord was not checked. The town lane's answer carries no `knock`
  / `interject_ready`. Overheard `scene_talk` is
  drawn only by the interior tier (street chatter is held by the user's choice, 11-09).
- **[OI-1221]** **The reeve**: "Reeve" is also an old castle office key (`bearer.py`, `council_session.py`), so the
  town office is found only by its `HEADS` edge. A head stamped at world birth on an unbuilt settlement
  (`_home_target == settlement_id`) has no house when `_mint_reeve` runs; `seat_stamped` moves him into
  the largest house once raised without minting kin later.
- **[OI-1225]** **The town hall's interior** (11-11, branch of agent a148c560, NOT merged: the user judges the A/B page
  `logs/settlements/shots/hall/review.html` first). `db/town_hall_plan.py` lays out every Town Hall / City
  Hall raised from now on (poi_generator's hall branch); a hall already built keeps the old kit (reroll).
  Leftovers: (1) the reeve still LIVES in the town's biggest house; the solar is `reserved` and empty
  until he moves in; (2) the guest chamber is `reserved` and nothing books it: the lord has no "sleep at
  the town hall" (arrivals.book_player_guest_chamber is fort-only); (3) the moot in town (living-towns
  plan: the lord's court in the Reeve's Hall) is not built; the shire still opens from any room of the
  county town's hall; (4) the charter's hall LOTS are big (Town Hall 15-25 x 25-45 m, City Hall
  25-40 x 40-70 m), and the plan tiles the whole lot, so a big one is many store rooms; shrinking the lots
  would change the town layouts (the user's call); (5) the reeve's chair stands ON the dais, drawn at
  floor height and sunk into it as the castle's throne is (the client lifts nothing onto a dais).
- **[OI-1236]** **The town shops' interiors** (11-12, branch of agent ab83446c, NOT merged: the user judges the A/B page
  `logs/settlements/shots/shops3d/review.html` first). `db/town_shop_plan.py` lays out every Blacksmith /
  Smithy, Bakery, Tailor, Draper, Mercer, Weaver, Tanner, Cooper, Carpenter, Alchemist and Jeweler raised
  from now on (poi_generator's shop branch, after the hall's); a shop already built keeps the old kit
  (reroll). Probe `town_shop_probe` (weekly). P8 (11-14, branch `p8-interiors`, NOT merged: the user judges
  `logs/townlay/shots/shops_p8/review.html` first): five FORMS (burgage, side entry, stall, yard, townhouse)
  chosen by the lot and the trade, the arrangement keyed on the town and the lot, party walls in a row, a fit
  pass that sheds clutter or refuses a form it cannot furnish; probe `shop_forms_probe`; the hands stand at the
  work room by day (presence_seed `work_room`). P8 leftovers: (a) the STREET DOOR stays the lot's front middle
  (the town plan's door, the one-frame law): moving it along the front needs town_plan._brec to draw it there
  and every consumer of `door_x` to agree; (b) ordinary HOUSES: built on branch `p8b-houses` (11-15, NOT merged:
  the user judges `logs/townlay/shots/houses_p8b/review.html` first), `db/town_house_plan.py`, ten forms for the
  Small House, Big House and Large Farm House, probe `house_forms_probe`. Its leftovers: the beds are laid for a
  planned household (the household is minted after its rooms); a larger one gets bedrolls on the first visit and
  a big family in a small house may still share (25 of 130 probe houses lay fewer beds than planned); the
  narrowest cottage lots (under 4.4 m wide, 7-8 m deep) have one arrangement; the open YARD of the courtyard house
  and the farm round a yard is a `courtyard`-kind room (open air in the client, like a castle court: never seen in
  3D yet); a ladder loft draws as the stair room (the shops' (a) ladder issue); Cottage, Longhouse and Farmhouse
  slot names and the wilderness Farmstead keep the old kit; (c) the furnishing reads the town's tier and the lot's size, not the
  keeper's own purse (he is minted after his rooms); (d) a keeper's faith marks are not laid in a shop (no
  keeper known at the mint). Leftovers of the look branch: (1) superseded by P8's work room; (2) the wares on show are
  catalogue pieces (a shelf's cloth boxes are the bolts, baskets the loaves, casks, racks): no stock meshes
  of their own (bread on a board, hung cloth, finished goods), nor any tie between the shop's real stock
  (`shop.stock`) and what stands on its shelves; (3) **resolved (`inbox-squash-20261206`)**: Scribe, Fletcher, Glassblower,
  Potter, Barber-Surgeon, and Brewery migrated onto `town_shop_plan.py` with front-door window/hearth clearance (`world_doctors._mig_shop_doors`, `InteriorTier.ts`, `poi_generator.py`). Remaining sub-items `(a)`, `(b)`, `(1)`, `(2)` stay open.
- **[OI-1261]** **The yearly choosing of the reeve** (11-11; `db/reeve_choosing.py`, probe `reeve_choosing_probe`
  weekly; specs `logs/towns2/WP-R.md`, `WP-R2.md`). Michaelmas, every place of the seat county: the
  town chooses (kept / crooked / long / dead / gaoled; the choice stands at once on the HEADS edge),
  the head writes to the lord (`word.LETTER_PURPOSES["reeve_choice"]`, held on that letter), the
  matter `reeve_choice:<sid>:<year>` (verbs `confirm_reeve` / `overrule_reeve`, direct) lapses to the
  town's choice after 30 days; overruling records the public deed `overrule_choice`. Leftovers: (1) NOT
  live-smoked: no model has written a `reeve_choice` letter yet (read one, and the facts' wording in
  `reeve_choosing.letter_facts`, which is model-read text); (2) an overruling on the account day
  updates the ride's record but a displaced head already standing in the hall stays until 17:00;
  (3) `crooked` is rare in play: only WRITTEN souls hold the skim (`render_ride._town_pieces_it_together`,
  at most two per skim), so a town with no written soul never turns on a thieving head; (4) heads
  minted at world birth carry the birth date, so `long` (7 years) cannot fire before 1073; (5) the
  calendar's Michaelmas line is kind `custom`, which `CalendarKind` (BackendAPI.ts) does not list (it
  draws with the fallback glyph); (6) a lord standing in the very town when the head writes gets a
  same-place letter by the local round, not a walk-up.
- **[OI-1276]** **The render ride and render day** (11-10; `db/render_ride.py`, `db/render_day.py`,
  `render_ride_probe`, `render_day_probe`; design `logs/settlements/WP-R.md`). The lord's SEAT county
  sends its render in its heads' hands; for that county the statistical roads and graft cuts are off
  and happen as a robbery roll per head (the coin to a real outlaw's purse, or back to the folk) and a
  crooked head's skim (into his own purse, an `embezzlement` deed); the steward's word tells the lord
  (with the deed, so he may press it); the heads stand in the hall 08:00-17:00 on the 1st. Left:
  - SETTLED BY RULE at the account-day pass, on purpose: a soul's road journey moves only on the Wait,
    the lord's own ride and the Span (`tick_engine._advance_journeys`; not on `world_clock.advance`
    or `jump_to`), and `noble_travel._build_trip` makes no row for a ride of 60 minutes or less. So the
    reeve is NOT a figure on the road map and cannot be met on the road. (That NPC journeys stand
    still while the lord walks, talks and sleeps is older than this epic and touches every visitor.)
  - LUMPY BY DESIGN, for the user to judge: the seat's mayor carries about three-quarters of the
    render (weights from `_render_base`), so one robbery of him is a heavy month. The old combined
    floor (never more than half lost) does not bind the events: 240 simulated months at banditry 80 /
    corruption 60 delivered 43%.
  - Only the SEAT county rides: a player's second county keeps the statistical cuts (its reeves would
    account to their governor). No escort order; a robbed reeve is never hurt; no reeve fakes a
    robbery; a skim is found only through the steward's gate (`council_intel.steward_gate`), there is
    no "go and count the stalls".
  - If `render_ride.resolve` raises, that month's render arrives whole (the drain was already called
    with the cuts off): a logged print, never a lost month.
  - `render_ride.reeve_lines` (two fact lines in the head's talk, under the existing CHEST section)
    and the two fact sentences in `render_ride.after_commit` are my wording: the user's review.
  - The heads are not visitors (no cry, no chamber, no snub). No chips of their own (Hear the account,
    Keep him the night). A head not yet written is written when first spoken to, as any thin soul.
- **[OI-1301]** **The Towns book** (11-10; key O): the seat county's places, each head, and what he REPORTED at the
  last account day, dated and named (`state["town_reports"]`, written by the render ride; the truth in
  `state["render_rides"]` is never sent). Links: the head's dossier, the calendar at the next market
  day, the Economy book. Left: nothing is "seen with your own eyes" yet (no store of the lord's own
  visits); no people, mood, order or works figures (nobody reports them yet); a second county is not
  listed; opening the calendar closes the book first (the calendar sits below the books); every place
  shows a market day because the rule gives every Settlement and Village one.
- **[OI-1308]** **Towns outside the seat county** (measured 11-10 on the testbed: 394 of 398 places had no Structure
  at all). `generate_on_demand.raise_town` gives a place the seat county's charter build once, IN STEPS
  and resumable (buildings and rooms in one write, then people a building a transaction; "still to
  do" is read from the world): `POST /api/world/raise/{node}` does ~3 s a request and the journey bar
  asks until `done` before the ride's first tick, showing "the road ahead N%"
  (`JourneyBar.raiseAhead`); the town's own page does the same when the lord already stands there.
  `far_town_scenario.py` plays it over HTTP (8/8). Left: the first step (every building and room of
  the place in one write) is still the long one for a CITY (timings in `logs/settlements/
  city_steps.txt`); a pulse or a save landing inside a step still shares the connection with a
  one-building transaction (as a lot click always has); a charter building that finds no free lot is
  dropped near the centre with no lot (the charter path's old fallback), more likely in a town with
  stray lots; the arrival cast (head + innkeepers, `reeves.queue_town_cast`) is queued only when the
  raise finishes, and the wider cast is not written; `prestaff` does not raise the towns of a county
  whose keep he rides to; `_charter_built` tells a charter by building NAMES (a lot is "<Kind> [n]").
- **[OI-1322]** **Old worlds** get reeves lazily (no revision bump; the town's page stamps one on first showing). The market heal relinks the lot but leaves the
  building's own geometry as it was built (the Town Hall sits on the "Cathedral" lot it swapped with;
  a cooperage on a tavern's lot stays): reroll.
- **[OI-1325]** **Shop names** (`db/shop_names.py`, `LocationNode.title`; user, 11-09): made by rule from the keeper or
  a sign, kept for ever once given, and a town's working buildings are peopled and named the first time
  it is shown (`generate_on_demand.ensure_keepers_and_titles`, budget 40 a request). The settlement
  payload sends each slot's `kind` and `title`. Left: the structure's `name` is still its kind word and
  code still reads kind from it (`_structure_subcategory` fallback, `schedule_model` `b.name CONTAINS
  'Church'`, `_resolve_subcategory`, `venues` `endswith(" Inn")`); interiors, prompts, the trade panel
  and letters still show the kind word, not the title; an heir never renames a shop; a shop with no
  living keeper has no title. A shop standing in a Residential district has a sign and no "Trade at
  the counter". The renderer draws every non-house of the Temple quarter as a church.
- **[OI-1334]** **The crowd** (WP-M, `db/street_crowd.py`, `move_engine.seed_street`, `world_api.world_settlement_life`,
  `town_crowd_probe`): a street draws by kind (village 12, town 36, city 48, +1/3 on market day, max 60),
  from the whole town in a (soul, day, hour) order, placed by activity. Left:
  - A WRITTEN town resident whose schedule puts her in the street now stays in it by day
    (`tick_engine._schedule_pass`, 11-10: the pass pulled every written resident home each tick, so a
    seller the lord hailed, whom the hail writes, walked off home). `_seed_town_street` still leaves
    written residents out of its own seeding (the pass places them); a written resident whose day is
    in ANOTHER building (her workplace, the church) is still at home unless she is the town's head.
  - Stills `logs/settlements/shots/crowd__*` and `crowd.html` (main checkout). An unmet soul is drawn
    as a faint outline, the game's standing look for strangers: THE USER DECIDED THEY STAY FAINT (11-10).
  - THE TOWNSMAN'S DAY (11-10, `schedule_model`'s commoner branch, `town_day_probe`): afternoon
    errands on a die of their own, a street that turns over a few faces at a time (2-hour buckets on
    each soul's own phase), the market closing at 15:30 with the client's stalls, "Taking the evening
    air" 18:00-20:00, and rain / a storm thinning or clearing the street. Left: NO HOLY DAY OR DAY OFF
    (the owner called days off important: a weekly day by the soul's own faith needs the faith of
    1,800 souls read in bulk, not per soul, and belongs with the congregation TODO in
    `schedule_model`'s clergy branch and `plans/schedule-epic-worship-and-daily-rhythm.md`); the
    morning before 09:00 and the fields are as they were; the new label "Taking the evening air" and
    the reeve's "At the keep with the month's render" are mine.
  - Review leftovers (Argon 11-10, checked): `StreetPlan.place` checks building footprints for the market and the cookshop door but not for
    a point on a road piece or the no-roads fallback; an engaged seller can lose her stall to
    another seller if the list changes mid-talk, and a soul brought INTO a talk is not held still
    (`marketSpots`, `holdFacing`, client); a soul with no house (anchored on the town node itself)
    who is already on that node is still drawn there at night.
- **[OI-1358]** **THE DAY OF REST (11-10 night, WP-H; `db/holy_day.py`, plan `logs/holyday/WP-H.md` in this worktree).**
  A townsman keeps his OWN faith's weekly day (one faith per hearth): the faithful gather at their
  house of worship's door half an hour before the office, are inside for the hour (written souls in
  its entrance room, door law kept; thin souls leave the street), talk at the door half an hour after.
  Catholic, Orthodox and Jewish keep a FULL day (no labour or fields before 18:00, more in the street,
  "Keeping the day at the hearth"); Sunni, Norse, Slavic and the Sisters keep the office only; a
  commonly_secret faith (Bogomil) shows nothing; Tengri and atheists keep no weekly day. A shop shuts
  by its living master's faith (all day, or the office window); the market, fish market, inns and
  taverns never shut, and their keepers and households keep the door; the watch and anyone the law
  holds are not sent. A keeper's talk knows his shop is shut, in it or met in the street. Probes:
  `holy_day_probe` (82), `holy_shop_probe` (19). Plan review + two diff reviews (Argon, Carbon), acted on.
  For the user to judge: THE MARKET KEEPS ITS DAY (a Sunday market day still fills, the medieval
  market after mass); Sunni Friday as the noon office only; the labels "Gathering for the office",
  "At the holy office", "After the office", "At prayer", "Keeping the day at the hearth"; the two shut
  lines at the counter and the keeper's two fact lines in `trade_engine.master_facts` (my wording).
  NOT PLAYED. Left: the haggle CHIP still rolls in a talk at a shut shop (`parley_turn` ~2183; the
  price note itself is not written); `shop_of`'s weekly restock runs on a shut shop's first touch;
  an inn made by `lodging.materialise_halt` after a town's first ask is not "manned" until the memo
  is forgotten; thin souls are not drawn inside the church; (feasts now change the town's day: see THE FEAST,
  THE FAIR AND THE MARKET DAY); the economy's hard-coded Sunday rest (`econ_step.py:585`) is still everyone's; the
  castle household's congregation, the lord's own attendance and its piety; the Towns book and the
  calendar do not show a town's holy day.
- **[OI-1380]** **Dearer bread on day one, for the user to judge (11-10, measured).** Since 74a83d0b a settlement is
  graded by its own `blob.kind`, so a rich county's further towns are Towns with a level-0 bakery to
  invest in, not Cities with one built on day 1. 13 of the testbed's 28 bakery counties now open with
  bread at 36-37d (3x its 12d base), the rest at 14-23d; every one is stocked a week. `econ_w2_probe`
  7b was recast to match (never at the 4x ceiling, most under 3x), as its ale clause was before.
- **[OI-1385]** **Flake seen once**: `world_clock_probe` crashed in a `--tier core -j 8` run on a locked iron door
  (`move_engine.MoveBarred` in `_crossing_costs_time`), passed alone and in the next two full runs (11-10).
- **[OI-1387]** Review findings NOT acted on (Argon, 11-10 round three, citations checked): at boot the soul-writing
  queue can write ONE soul out of rank order (the first thread through `_BOOT_BACKLOG_LOCK`), and a job
  queued after main is ready but before the model is up fails and leaves the soul thin for the next
  contact; `backfill_structure_occupants` opens a transaction per shop on the shared connection (the
  module's pattern; up to 40 on a town's first showing); `reeve_of(create=False)` heals dead or
  duplicate holders on a read; a new heir is not given the seat circle (`succession_prep`'s loading
  screen waits on the queue: adding the circle there lengthens it); two inns of one town can share a
  sign (the venue's own, now also the street's).
- **[OI-1395]** Review findings NOT acted on (Argon, 11-09, citations checked): `_street_home_sweep` writes a
  Structure id as a thin soul's live location. (Fixed 11-10 from this list: a lord who dies in a town
  now sends his company home before `last_trip` is wiped, `ride_home_probe` RH9; `_STREET_SWEPT` and
  render day's memo are cleared when `tick_engine.configure` is handed another world; the calendar
  names only people the lord can name in a wedding and shows a blood-price day only once word of the
  case has reached him, `calendar_probe`.)
- **[OI-1401]** Review of the second run (Argon, 11-10 afternoon, two reviews, citations checked; acted on: a
  gaoled or led-away head and the hall, a head in the lord's talk at 17:00, the record closed on a
  walk that only began, the robbery word teaching the outlaw's name, "Go home" offered outside his
  company or under his own roof, a road death sending a riding knight twice, state touched before
  the ride's sums were checked, the memos not cleared on a world switch). NOT acted on:
  - The "Go home" accept leaves the talk as a FETCH-GOER does (`leave_room`, `errand_exit`,
    `sess.members.discard`), not through `main._withdraw_from_parley`: her per-soul parley state
    (stances, a held pose other than the lord's arm or hand, a pending offer) is closed by the
    talk's own close, as it is for an errand. Never run with a model.
  - `heir_travel.convert_dead_party` takes companions, knights and guards as candidates to lead the
    dead lord's column home, not the wounded or a soul stashed at a halt (older than this epic).
  - The town pass's "her day is in the street" rule (day, and now evening) keeps a written resident
    on the town node tick after tick, so the pottering draws of LATER ticks differ from the old
    pass's; each tick alone is draw for draw (`venue_life_probe` T2).
- **[OI-1415]** **Not this epic's:** `posture_probe` fails 7 prompt-wording checks on `prompt-shortening` itself
  (one of the 14 listed under PROMPT SHORTENING below).

## THE SHOP INSIDE THE SHOP (2026-11-11, the shop redesign; `ui/TradePanel.ts`, `trade_api._refused_outside`) — leftovers

- **[OI-1425]** The counter sells at any hour, the keeper abed or not (only his card's item greys while he sleeps);
  shop hours were never a rule of the engine.
- **[OI-1427]** `town_live_smoke` S5a now steps the lord into the Tailor's for the order and back to his hall; not
  re-run (it needs the LLM).

## THE STALLS (Living Towns WP-M2, 2026-11-11: buying at a stall, market day; probe `market_stall_probe`, weekly) — leftovers
- **[OI-1434]** **One store, so stalls share stock.** Two bread stalls and the counter sell the same loaves: buying one
  stall out empties the others' bread too. The stall line is a face on the counter by design (WP-M2).
- **[OI-1439]** (Partly fixed on `markets-and-outdoors`): visiting merchants carry origin-county cargo + curios, peddlers carry border-county surplus + curios, and local pitches are thematic stall groups with dedicated extra stock/buys; local commoner keepers still rotate by `(settlement, day_ord, cid)` rather than locking permanently to household craft across days.

## MERCHANT STAYS (Living Towns WP-M3, 2026-11-11, `db/merchant_stay.py`; probe `merchant_stay_probe`, weekly) — leftovers
- **[OI-1443]** **Only a RAISED town keeps him** (a Market or an Inn structure standing); 394 of 398 settlements are not,
  so almost every train still turns for home at once. A stay is the lord's-town experience, by design.
- **[OI-1445]** **Not built:** rare goods beyond his cargo, orders taken for the next train, hailing a train on the road,
  the seller's own cut of his stall. His stall shows the RETAIL goods of his cargo's kind from the Market's
  counter (`trade_catalog.CARGO_TO_STALL_GOODS`); the bulk wain lot itself is not offered at his stall.
- **[OI-1448]** **His news is the county's, told once, on arrival**, and only where the lord can hear of it (the county
  he holds or stands in); a merchant keeps at most `COMMON_KNOWLEDGE_MAX` deeds. Asked "What is being said?"
  he answers from what he holds; a town whose written souls hold no common deed of his origin county
  brings nothing (most counties: the world has almost no written souls outside the lord's own).
- **[OI-1452]** **Beds are paid on the day pass, for the night just gone** (booking and coin together, retroactive); the
  loft is a commons, so an inn is never "full" for him. He is not shown walking to the inn at dusk.

## THE FEAST, THE FAIR AND THE MARKET DAY (Living Towns, night run 2026-11-12, `db/town_fair.py`; probe `town_fair_probe`, weekly) — leftovers
- **[OI-1460]** BUILT. A FEAST of the PLACE's faith (`holy_day.place_faith`) is a full holiday: `holy_day.day_of` returns it (office at the
  service hour if daytime, else 10:00), then the PROCESSION (`ACT_PROCESSION`, the hour after the office, the priest
  `ACT_LEADING`): the street places the faithful along the ROAD route (`StreetPlan.procession_route`, Dijkstra on the
  layout's roads, church door to the square, column spread behind its head) and in the afternoon 14-17 a share of the
  town stands at the ale on the green (`ACT_GREEN`, market ground); budget x1.25. THE FAIR, once a year for a Town/City
  (3 summer days, a hash of the id, `fair_dates`): budget x1.75 to a ceiling of 84; the Market's extra x2
  (`trade_engine._ensure_market_day`); stalls open to 18:00; taverns count it as a market day (`venue_life._is_fair`);
  STRANGERS = thin souls of the county's other places, seeded by `move_engine._seed_fair_strangers` (<= 35% of the budget,
  `town_fair.VISITING`, "Visiting the fair" until 18:00, then the street sweep sends them home); up to 3 PERFORMERS (the
  tavern's `pick_performer` with a daytime window; a market day or feast has one at most); a CONTEST-KEEPER (the richest
  ordinary soul with >= 240d, label "Keeping the contests at the green"): no contest system, his purse is his own and the
  lord's arm-wrestle chip / `fight_law.arm_wrestle` is the existing machinery. Calendar: "The fair at X (day n of 3)"
  (kind custom) and the feast's procession hour (kind feast), for the seat county's town and the counties he holds.
- **[OI-1473]** BUILT: CUTPURSES (market and fair days, `db/cutpurse.py`, one call in `idle_engine._pump_town` beside the town's eyes;
  probe `cutpurse_probe`, weekly). A keyed die per town per half hour (09:00-17:00, P 0.20, not in a storm, >= 8 souls in the
  street): a STRANGER (a fair stranger, or a benign soul whose home is another place) cuts a townsman's purse (3-12 pence,
  capped by what he carries; `purse.transfer` victim -> thief). The existing `theft` deed (id `deed_cut_<town>_<ord>_<slot>`
  = the idempotence), seen by <= 3 crowd souls (P 0.07 each), the warden (the reeve, when in the street, P 0.30) and the
  lord only if he stands in the street (P 0.60: a fixed narration line to events_out, and he is taught the deed). The victim
  finds the loss 20-120 min later (`deeds.learn` saw / saw_unknown: the held fact the talk already reads; no prompt line
  added) and, if he saw the face (P 0.35), PRESSES it (a case at the town: town_court's docket). A seen thief with the warden
  in the street is caught (P 0.60): coin back by `purse.transfer`, the warden presses, the stocks staged
  (`public_justice.stage`, noon of the next market day, its own word to the lord) and the case settled. Uncaught: the thief
  keeps the coin and leaves with the strangers. LEFT: the lord is NEVER a victim in this slice; no chip to tell the warden
  (no existing chip path); on a plain market day only a soul of another place standing in the street can be the thief (the
  fair is where strangers come); the crowd is the souls on the town node itself (the street), not a stall-by-stall
  position; the notice scan looks back 14 half-hour slots of today only. Not played. The FIGHTING challenge as a fair contest (fight_law brawl injures: not a sport); wrestling is the
  arm-wrestle only. The keeper OFFERS only by the model's own choice (his activity label; deed_menu's arm_wrestle act): no
  forced offer, no purse of the town (nothing funds a prize; the keeper's own gold is the stake). A town whose soul has
  no 240d in hand has no keeper. Merchants "counted": staying merchants (tier -1) are seeded first as before; no extra
  merchants arrive for the fair. Feasts of a faith other than the place's are not kept by the town (a minority keeps its
  own office via `day_of` but no procession is drawn for the place); a village keeps feasts (procession) but has no fair.
  Not played; the look is the user's (stills `logs/towns2/fair_stills`). The procession is a straight slow drift along
  the route over the hour (no per-soul walking animation); a soul in a storm skips it. The client does not show the
  fair's day (/life carries `town_day`).

## A CITY'S GUILDS, CATHEDRAL AND QUARTERS (Living Towns P8, night run 2026-11-12, `db/city_life.py`; probe `city_life_probe`, weekly) — leftovers
- **[OI-1515]** NOT BUILT / LEFT: liberties ("liberties asked" in the plan table) - no petition or charter of liberties from the guilds;
  a guild sets no prices, no apprenticeship, no entry fee or dues (a natural mechanism wants a till and a payer);
  the works view does not tell the lord that the guilds shortened a work (the weeks just come out shorter; `view`'s
  `startable.weeks` is the steward's figure only). Old worlds keep their cities without a Guildhall (the masters sit in the
  City Hall); a Guildhall's own "Guildmaster" occupants (OCCUPATIONS) are the hall's wardens and are NOT the guild masters.
  A master's shop is unattended on his sitting afternoon (nothing gates a trade on the keeper's presence). Guild
  quarters read the cached layout file (no layout cached: the generator's table `DISTRICT_OF`). The Cathedral's "feast
  procession from the Cathedral" holds only for the place's own faith (`house_of`), as the town's feasts do. Not played; the
  panel was not seen in a still (tsc 0 only).

## THE HALF-DAY (Living Towns WP-O, 2026-11-11, `db/outings.py`; probe `half_day_probe`, weekly) — leftovers
- **[OI-1526]** NOT PLAYED. On the holy day of her own faith (full-rest faiths only) half the keep's allowlisted
  servants are down at their close kin's house in a town within `OUTING_WALK_BOUND_UNITS` (16, not
  the review's ~10: on the testbed every county town lies 12-20 units off), the other half off duty in
  the keep (castle_room_target / castle_activity `off_duty`). Day-level rule memoised per (keep, date).
- **[OI-1530]** SECOND SLICE (night run 2026-11-12, `outings2_probe` 77, weekly; NOT PLAYED, not live-smoked): (1) NO KIN,
  STILL OUT: a servant with no kin the walk reaches goes to the nearest town (within the same 16 units) that
  keeps a market today (its Market Ground) or has a tavern (a Taproom, one of the town's by a keyed die);
  label "On her half-day, at the market / tavern in <town>", seated by `town_tick` like a kin visit; at her
  half's end she pays a loaf (market shelf list price) or an ale cup (venue_menu price) out of HER purse to the
  house's till (`lodging.pay_till`, strict) and is fed (hunger 90, company +20) only if she paid - no coin, no
  cup (on the testbed 25 of 34 servants carry 0 coin, so most go out and eat nothing until wages reach them).
  Thin souls (no bars) pay nothing and are fed nothing, as with kin. The loaf does not decrement the market's
  shelf stock. (2) FEAST DAYS: `holy_day.day_of` answers a feast as a full rest, so the same half-day falls on
  it (an office-only faith's feast is a half-day, not the office). (3) OFFICE-ONLY FAITHS: the servant is
  excused for the office's hour (the hour itself) to the keep's chapel (`bodies._chapel_only_for_fort`): a LOW
  override in `_castle_pass` (under the lord's goto orders, the valet shadow and drama), label "At the holy
  office", `idle_engine._schedule_room` agrees; the Sisters' 21:00 rite stands servants in the chapel at 21:00.
  (4) THE ATTENDANTS' COVERED HALF-DAY: a page/handmaid bound to a noble OTHER THAN THE LORD takes a half-day
  only in the half her pair does not (`outings._pair_halves`: the household's attendants of a kind in a
  date-keyed order, neighbours opposite; a lone one has no cover, no half-day). The cover is the pairing's
  guarantee, NOT a reassigned shadow: while A is out her noble has no page (B keeps her own).
- **[OI-1547]** Not done: the LORD'S OWN page/handmaid keeps the lord (the errand lane's `page_of` and the door answer rely
  on her; a covered half-day for her needs the other page to take the errands and the shadow); a squire, the
  nursemaid, guards, council, clergy, nobles keep the keep; an off-duty attendant who stays in the keep
  (nothing in reach) stops shadowing her noble but the castle target for her is her ordinary off-duty pick;
  a kin whose death sends her to the keep does not redirect her to the market/tavern; a road figure walking
  keep -> town (she walks out of the keep when the lord is in it, otherwise she leaves the map; the town sees
  her only as placed in the house); the town idle league does not include a visitor; an errand hunt already
  running when the target goes down to town ends "could not find" instead of aborting at once; a servant whose
  kin is in a village with no raised house (kin anchored on the node) goes to the market/tavern instead; kin
  in two towns: only the nearest; the tavern's patrons seat (`venue_life`) does not count the visitor.
- **[OI-1557]** The kin-alive look is made once a game minute; kin moved to another house after the day's table was
  built are not followed until the next date or `outings.reset_memo()`.

## GROUNDING (2026-11-10: the room she is in, who came and went, an approach as a state) — leftovers
- **[OI-1561]** NOT PLAYED. Replayed on models after the build, in the scene the user played (a woman summoned to the
  lord's solar, the page sent out as the talk began; 30 turns a cell). 26B: speaks of the departed page
  27 -> 7; tells him "come to your solar" 13 -> 2; names boards/wood in the beat 0 -> 11. Qwen 9B: page
  14 -> 6; solar 9 -> 7 (the weak reader: barely moved); stone in the beat 9 -> 0-2. Tools: the report's
  `replay/here.py` (bugs/triaged/20261109-200337-...).
- **[OI-1569]** THE PROMPT SHORTENING (11-08) is what let the shilling bug out, measured: the old static block on that
  night's ride prompt, same grammar, bent 0 of 37 turns (it used the gaze EMOTE 34 times); the shortened
  one 8 of 40. Old wording kept "gaze at a furnishing" and "an emote aimed at someone (a gaze, a bow)"
  apart; the shortened one said "aim moves at furniture or people (... gaze ...)". The fence fix makes
  this moot, but 46 dynamic templates were shortened too and only this one has been measured. The old
  static block did NOT help the page / solar / repeated approach (those facts were never supplied). To
  test any other line: `replay/mk_oldswap.py`, `mk_olddyn.py`, `cmp_static.py`, `cmp_dyn.py`.
- **[OI-1576]** The shortened beat rule asks for "5-sense details", which the old prompt never did; it may invite
  invented surroundings. The Underfoot line covers the floor; walls, light and hearth are still unsaid.
- **[OI-1578]** Her own thread can still point elsewhere: "resolved; to_stay: Great Hall" and "Where your schedule puts
  you: Great Hall" stood in the prompt of a woman standing in the solar. `came_to` on the summons entry
  covers a summons; a soul brought somewhere by other means (led, fetched, a walk-together) has no such line.
- **[OI-1581]** An approach now writes the placement `place` front writes (`parley_turn`, search "AN APPROACH ENDS
  BEFORE THEM"). The client STEERS a placed body to 0.75 m ahead of its target (InteriorTier
  `steerPlacements`), while its approach walk stops 0.9 m short on her own side: when the target does not
  face her, she may take a second short step after the approach. Unseen; watch for it in play.
- **[OI-1589]** SINCE YOU LAST SPOKE names a soul by the name BODIES AROUND YOU gives him (the raw name for an NPC,
  masked only for the lord), as the rest of the volatile prompt does; the dossier's stranger mask is not
  applied to it. The masked staff are compared only while their room holds six or fewer.
- **[OI-1592]** The bracket lane's `[approach]` (no target id) writes no placement and is not refused as "already
  there": only the structured lanes are.

## THE VERB FENCE (2026-11-10, branch of a7a02850) — leftovers
- **[OI-1596]** NOT PLAYED. Measured on replays of captured prompts and gated on probes only; the user's E4B playtest
  is the first real play. Tools and every number: `bugs/triaged/20261109-200337-she-just-gave-me-silver-for-some-reason/`.
- **[OI-1598]** `attempt` left the MODEL's acts (user, 11-10: used 2 times in 2326 replies). NPC-initiated bribery,
  seduction, extraction and haggling BY DICE no longer start from a model turn; a bribe is a plain `give`
  plus the ask, and the listener's own turn decides. `parley_turn._npc_attempt`, the player's chips and
  the idle engine's dice are untouched. If NPCs should try people again, it wants a server lane, not a verb.
- **[OI-1602]** The E4B (Fast) still does a deed nearly every turn (about 38 of 40; the 31B about 22) and touches the
  one it speaks with in roughly 1 turn in 5. No yes/no key cures deeds: asked outright it says it acted.
  The held look and the dropped strays hide most of it. Its `heart` key (llama_launch `heart_key`) keeps
  its feelings still on mundane talk; on charged scenes it says "changed" in about 1 turn in 6, where the
  31B shifts in over half. Hearts move slowly on the E4B: decide after the playtest whether that is right.
- **[OI-1609]** Weekly probes that drive fake turns were read, not run, after the fence (handshake, minor_fence, place,
  scene_walk, walk_offer, arm_wrestle_offer, room_sees, chaperone, vampire): the weekly tier will say.
- **[OI-1611]** body_beat / bind_rules / parley_first / hold_persist moved their off-menu strays to the fallback lane
  to keep testing the executor's own guards; on the fenced lane those strays are simply dropped
  (verb_fence_probe checks the drop). A per-guard fenced-lane assertion would be belt and braces.
- **[OI-1614]** On the road, the LORD's own leave / go command to a rider (`npc_order`) still runs the walk-out lanes;
  only her own `leave_room` / bare `go` is read as a farewell (`parley_turn`, search `_road_bye`).
- **[OI-1616]** The bracket lane (json_object fallback with no `acts`) still plays `[gaze at X]` as an emote every time:
  the held look's "no repeat" rule lives in the structured lane only.

## PROMPT EDITOR v2 (merged daa8b1a4, 2026-11-08) — leftovers
Plan `~/.claude/plans/prompt-editor-v2.md`; inventories and reviews in `logs/prompt-editor/`.
- **[OI-1642]** **Still read-only (each tab says why):** dicts of lines (npc_scene SCENE_TONES / LENGTH_RULES,
  moot COURT_ROLE / DOOM_WORDS, swearing tables, trait_play VISIBLE/HIDDEN, letter LETTER_PURPOSES);
  text shared across modules and baked in at import (gen_style MATURE_CONTENT / AUTHENTIC_PROSE,
  letter_form LETTER_PARTS_RULE / GIST_FIELD_TEXT ...) and the compositions built from them
  (IDLE_STATIC_SCHEMA, IDLE_REPLY_STATIC, word._NEWS_LETTER_SYS, pastime _VIGNETTE_SYS);
  edge_memory_engine STAGE1/2_SYSTEM (reassigned by .replace after their literal - keep the base
  under its own name to make it editable); population_engine ADULT/CHILD_FIELD_RULES and main's
  _adult/_child_field_rules (`+` of names).
- **[OI-1650]** **Not in the editor yet:** deed_menu's act lines (VAMPIRE_*, CHAPERONE_ACT_LINE, TELL_ACT_LINE,
  PUT_TO_ACT_LINE, BLACKMAIL_ACT_LINE, PLOT_ANSWER_ACT_LINE, BARE_KNEEL_LINE, arm_wrestle_act_line -
  .format-filled, need slot declarations); main.py MOOT_SILENT_NARRATION / MOOT_FACE_ABSENT_NARRATION;
  the ~136 per-dossier bullet lines inside main.get_known_facts_about_others (data-shaped f-strings);
  FADE_FINISH_CUE / SHIFT_WORDS (deed_menu), soul.strain_line / audience_line.
- **[OI-1655]** **Preview limits:** scenarios are turn ARGUMENTS only (talk, council chair, offers, command,
  outcome, act, decision) - a hold, a follow or a seat cannot be staged on the live game, so those
  sections show only in a real turn (the page says so). The preview still swaps live module
  attributes under a lock for the length of one call (R8's contextvar design not done): a real
  turn generating at that instant could read a draft.
- **[OI-1660]** **Lift-proof probes are opt-in:** prompt_lift_probe / _ext / _systems (`PROMPT_LIFT_EQUIV=1`) and
  prompt_snapshot_probe (`SNAP_MODE=write` before moving prompt text, `check` after; baseline in
  logs/prompt-editor/snap, git-ignored; 61/67 sections - away, war news, garments, plot ask,
  accused, blackmail need staging it lacks; two Kuzu lists of unstable order are compared sorted).
- **[OI-1664]** **Never live:** a save from the page mid-play reaching the next real turn's prompt (tested on a
  world copy through the API, no model); the fade's pair-only talk window and its new prompt text
  (23741c7a) - check `[fade] the narrator is given N lines` in backend.log on the next fade.

## FADE TO BLACK ON REQUEST (merged 772974fd, 2026-11-08) — to check
- **[OI-1669]** Never seen on screen: the strip's Fade to black button (italic, dim, before End / Withdraw / Finish) and the banner's "Not now" were typechecked and probed (fade_probe 11a-11f) but no screenshot was taken — check the layout at zoom.
- **[OI-1670]** Client stale-state edges left (Argon 11-07, judged minor): a hold broken by an NPC during a cut-in leaves the button showing until the next turn (a click answers "(The moment will not fade just now.)"); after "Lie together" from the how-far banner then "Not now", the strip still reads the hold as intimate (End, no Withdraw/Finish) until the next turn refreshes it.
- **[OI-1671]** "Not now" leaves `fade_flow._pending` set server-side; harmless (every new ask overwrites it) but untidy.

## CONSENT IN THE TALK + CALL THE PAGE + SEND HOURGLASS (bf1108, merged 4efcd7ab, 2026-11-08) — to check
- **[OI-1674]** Never live: the fade banner's Lie together as her offer turn (fade_flow.settle_ask), the warm decline beat and the narrator's talk block; the proposition scene's last-line moment (npc_scene._moment_step, two rounds); the bystander drawn into the talk (parley_turn._bystander_barrier); /api/page/call. All probed with the model stubbed.
- **[OI-1675]** Never seen on screen: the Call <page> button beside the purse (HUDBar) and the Send hourglass (theme.css `dlg-hourglass`) — typechecked only; check them at zoom.
- **[OI-1678]** A called page whose lord moves on mid-walk goes to the room he was called to, then the shadow brings him on; pressing Call again re-aims.
- **[OI-1681]** `OFFER_LAPSED_LINE` ("*X's offer does not reach Y.*", parley_turn.py) is placeholder wording.
- **[OI-1682]** Arm-wrestle challenges at a bystander are still dropped by their own earlier fence ("outside"); could use the draw-in.

## BUG INBOX 11-07 (bf1107, 43 reports from the 11-05/06 playtest) — leftovers (plan `logs/bf1107/PLAN.md` + `REVIEW_DECISIONS.md`)

- **[OI-1691]** **bf1107b/c untested paths (probes stub the model; never live):** the souls' own end-of-scene
  intercourse decision (`db/scene_consent.py`), the page's door talk across a threshold scene and his
  walks (`door_engine._open_door_talk`, `_page_walk` - in one room the page does not visibly walk to the
  door and back), NPC coin moving on a talk bribe (`parley_turn._npc_attempt`), the same-sex /
  repeat-be_intimate refusals at the reach gates, a repeat floor lie_beside, the player's Offer drawer
  gating. `dialogue_prompts.py:80` and `:474-481` (the user's) still name `lie_together` and describe an
  embrace without "usually clothed": the user edits those lines.
- **[OI-1698]** **Ymma "bored of Orm" vs "infatuated with Orm"** (bugs/triaged 20261106-204150): left to the user.
- **[OI-1699]** **NPCs repeat the same acts** (20261107-014006): flirt/seek_intimacy now capped once per target per
  game day (ledger-backed, `idle_engine._tried_today`), but routine acts are still absent from the
  ledger (`_LEDGER_ROUTINE`), so a soul never sees it has worked/brooded all day.
- **[OI-1702]** **Letter windows slow** (20261106-112241/112406): client requests cut 5->3 / 7->3-5 and
  `matters_for` builds light, but the live 5 s was never measured on a world with many matters.
- **[OI-1704]** **Bystander reactions** (`db/pda_reaction.py`): a pending model reaction and the per-(room,pair)
  cooldown live in memory - lost on restart (one reaction at most). Model asked only when the lord is in
  the room; elsewhere the server's deterministic pick.
- **[OI-1707]** **Untested paths (compile + reading only):** the page relay's Admit/storm room grant
  (`door_engine._step_return` / `_resolve_react`), the knock line's last-speaker skip
  (`parley_turn._last_voice`) and history_len bump, the two-body `beds` in `pose_engaged`
  (`handshake.settle` 'also' mover), `/api/scene/join` whisper stamping.
- **[OI-1715]** **on_top/underneath pose**: the upper body now lies on the bed over the lower (stills
  `docs/bind-rigs/shots/bf1107_*`), but still floats a little high.

## VISITS FOLLOW-UPS / DECISION LEDGER / CASTLE-BEDS (merged 2026-11-06) — to check

- **[OI-1720]** **`war_probe` shards run slower in the last gates** (each shard ~1900-2000 s in the 11-05 gates,
  2240-2380 s in the final one; shard 2 timed out at its 2400 s limit). Unknown whether it is machine
  load (another session ran alongside) or a per-day cost added by the decision ledger
  (`db/decisions.py`, `db/ruler_mind.py`) or castle-beds lodging (`db/noble_lodging.py`). A side-by-side
  run was started 11-06 (outputs `war_base.txt` / `war_epic.txt` in the orchestrator's scratchpad);
  next session: run `war_probe` alone on this commit and on f4f54817's successor b8ca9e65, compare shard
  times, and if this one is >10% slower profile one shard (the plot_facade fix pattern: memoise per pass).
  `wild_menu_probe` timed out in the same gate but runs 291 s alone vs 294 s on base (load).

## PATERNITY (2026-11-06, branch `paternity`; plan `~/.claude/plans/paternity.md` v1-v4) — leftovers

IS_PARENT_OF is LEGAL parentage; `(sire)-[:SIRED {deed_id}]->(child)` the biological father when he
differs; the truth is a Secret Child deed (kind intimacy, ref_id 'Secret Child', actor sire, partner
mother, child INVOLVED_IN role 'child'), minted at conception, known to nobody until the mother is
certain (3 months). `db/paternity.py` owns it; `paternity_probe` pins it.
- **[OI-1735]** **The family TREE does not draw a sire.** Only the dossier's "Their blood - True father" row shows
  what the lord knows. The player's own unacknowledged SIRED child is not on his House tree, intro
  slideshow or `player_api._family_of` (Argon A7); `home_doctor._whitelist` /
  `generate_rulers._player_kin_ids` do not keep a SIRED child homed at the sire's fort; and
  `edge_memory_engine.get_relationship_dynamics` still tells a mother and sire "no child together".
- **[OI-1740]** **The skin tell (user 11-05 D4) is not built**: a child whose skin band could not come from its two
  legal parents should let a viewer who knows all three faces piece the deed (`pieced_unknown`).
- **[OI-1742]** **Sterile as hard evidence is not built**: only `husband_away` at conception is; a husband who
  KNOWS he is Sterile should piece it too (no "knows his own hidden trait" read exists).
- **[OI-1744]** **A suspicion at belief 'heard' raises no matter**: the husband can put it to his wife with the
  existing put_to chip; his Own/Deny matter opens only at believed/certain. A Paranoid/Wrathful
  husband denying on suspicion alone (plan D5) is not built.
- **[OI-1747]** **The church court as the forum for a contested denial (plan P4b-later) is not built.**
- **[OI-1750]** **The mother's choice to tell when apart rides the existing letter composer / Tell chip**; an NPC
  mother in the keep walks and tells (idle engine), elsewhere confesses in the daily pass. There is
  no NPC letter for it.
- **[OI-1753]** **Old worlds keep the old shape** (both parents IS_PARENT_OF + 'bastard'); `settle_worldgen` runs
  at world creation only. Policy: reroll.
- **[OI-1758]** **The keep's paternity lane (idle_engine `_PAT_*`) has no probe**: it is pulse-driven; only the
  understudy path and the actions under it are pinned (paternity_probe). A scenario_harness run of a
  mother in the keep walking to tell her husband would close it.

---

## VISITS & LETTERS (2026-11-05; plan `~/.claude/plans/visits-and-letters.md`) — leftovers

- **[OI-1766]** **Visits between NPCs are server-side only** (no model): verdicts, come-anyway, answers.

---

## BUG INBOX 11-04 evening (bf1104c) — leftovers (2026-11-04; plan `logs/bf1104c/plan.md`)

- **[OI-1775]** **Same-sex MARRIAGE for the Sisters of the Moon — deferred (user 11-04: "leave it for now").**
  Only the gate is small (`religion_mechanics._man_first` / `_marry_rules`); the cost is everything
  that assumes husband + wife: whose house, dowry direction, divorce/widowhood, concubines and
  plural unions, heirs with no child of the body, titles ("consort"), NPC matchmaking and world-gen
  couples, ~9 marriage probes' `marry()` helpers. Sized as an epic like Marriage Under Strain.
- **[OI-1780]** **Canned NPC speech still canned (no-canned-voice rule), faith-neutral now**: `drama_actions.py`
  canned_speech (~540, 812, 881, 991, 1050, 1149, 1155), `drama_engine.py` rumour lines,
  `sneak_state.py` ~557, `affect.py` ~101, `main.py` nudge/refusal/forced-parley lines ("My lord — a
  word", "I had best keep to my own day", "Speak quickly", "watch your tongue"). Each wants the
  model-written opening path (`opening: ""` + `why`, as the valet greetings now use).
- **[OI-1785]** **The soul's `never_would` and the intro spotlight prose are not faith-guarded**: the model can
  still write "an oath sworn before a priest" for a faith with no priests (report 164555).
  `_guard_secret` now catches another faith's words and a monotheist "God" in SECRETS only.
- **[OI-1788]** **Client faith panels are neutral, not faith-specific** ("The faith", "the holy house", "the
  Holy Peace"): EconomyPanel / HUDBar / MilitaryPanel / JusticePanel / RulersPanel do not know
  the player's faith at those spots. A `faith` field on their payloads would let them say "the
  Moon Temple" or keep "the church" for a Catholic, as the server text now does
  (`religion_mechanics.holy_house` / `clergy_word` / `peace_name`).
- **[OI-1793]** **Against Nature by the viewer (user 11-04)**: judged by the knower's faith in
  `familiarity.ensure_fact`, `deeds._esteem_judge` and `deeds.render_known`. Not yet by audience:
  `blackmail.blackmailable_deeds` has no audience model (a Sister's secret love is leverage for
  anyone). The chip's description is static (`traits.json`, wizard only); the dossier sends trait
  names without descriptions. Worlds booted on the bf1104c branch before the viewer change may
  have had the trait stripped from Sisters by a since-removed doctor (dev only).
- **[OI-1799]** **The chancellor's evening word** does not say how many cases he took for the moot (no hook in
  `bearer.sweep`'s card-built digest); the Moot Roll is where the player sees them.
- **[OI-1803]** **The known-hidden-trait memory (W7, `player_api` dossier) has no end-to-end probe** - only
  `betray_probe`'s `_deed_known_hidden(..., why)` check.
- **[OI-1805]** **The opening writer's payload keys are gendered** (`your_opinion_of_him` etc. in
  `idle_engine._write_opening`), prompt text: a lady lord is "him" to the writer.
- **[OI-1807]** **A hidden Vampire's wizard-picked eye colour is stored unchanged** (only physical traits reach
  `check_picks` / `apply_picks`); the painter paints blood-red over it, the sheet text does not.

## MATTERS BY LETTER (bf1104 WP-A, `db/matter_post.py`) — leftovers (2026-11-04)

- **[OI-1817]** **Not every lapse clock freezes while an answer rides.** Frozen: petitions, a knight's raise /
  gate offer card, the chancellor's envoy suggestion, the geld default. Not frozen: the one-night
  answer (`contracts.nights_daily`), a seeker knight's own departure (`seekers`), a loan's grace.
  A letter that lands after its matter lapsed logs `[matter-post] ... failed` and does nothing.

## LETTERS + THE SPAN, 11-05 batch (bf1105) — design questions left

- **[OI-1827]** **A deliberate "close the borders" order** (user 11-04): the post now runs through a war (no
  letter is held at a war-closed border; `post_engine._dispatch_rider`, only sold secrets slip
  with a risk). A ruler choosing to SHUT his borders - to letters, merchants, travellers, spies -
  is a design of its own: who may order it (a king? a duke at war?), what it costs (trade, the
  people's mood, allies' regard), what still gets through (envoys under safe conduct? smugglers,
  at a risk, as C8's slip does), how the lord learns a border is shut (no omniscient notice: by a
  returned letter, a merchant's word), and how an NPC ruler decides it. Think it through before
  building.

## BUG INBOX 11-04 (bf1104) + the full suite — leftovers (2026-11-04; merged a80e2bce..)

- **[OI-1838]** **No LLM live smoke of the new letter `feelings` field was run overnight** (the probe pool held the
  machine): the reply prompt asks for it and the plumbing is probed with stubs only.
- **[OI-1840]** **`wild_map_probe` M19** (Bandit Hideout sunken lane): a bank dips 0.12 m against a 0.06 tolerance
  where natural rim ground shows under the bank (`wild_map._carve_lane`, 3c5a2cd0). A look change:
  needs an A/B before smoothing the rim or loosening the check.
- **[OI-1843]** **Lady of the keep may be a Dame knight** (`household_roles.lady_chain_candidates` noble fallback,
  ~line 488): on a world where the knights quota mints a Dame, the officers' wives become HER
  ladies-in-waiting. Design question; household_roles_probe R4g now seats men so it is independent.
- **[OI-1846]** **Heard hall cases leave Before You entirely** (WP-B, report 000809): the next sitting's most
  severe cases had no verb the lord could use. They are on the Moot Roll. If the lord should still
  SEE them in Before You (read-only), that is a UI choice.
- **[OI-1852]** **Other probes still restore by columns** (`probe_finances` H..M via `_fin_restore`): a branch that
  births or kills souls leaves them behind for the next. Section G now branches from a FILE copy
  (`_ReopenableConn.save_file/load_file`, 11a6353e) and catch-up is exact; move the others the same
  way if one of them starts to drift.

## Saves (2026-11-03)

- **[OI-1863]** **The saves list does not mark a damaged slot.** A restore of one is now refused with the reason
  (`world_manager.slot_damage`), but the list still offers it; Herlote's 20-09 slot is one.

## BUG INBOX 11-03 evening (bf1103c) — leftovers (2026-11-03)

- **[OI-1875]** **Other instrument letters may freeze a fogged name the same way.** The blackmail demand/reply
  bodies were rendered in the READER's knowledge at sealing; the fix renders them in the writer's.
  Other `origin="instrument"` letters (plot invites, betray offers, matches) were not audited.
- **[OI-1878]** **Letter estimates**: replies are not estimated, and `diplomacy.courier_days` (instruments'
  `arrive_day`) is a different, cruder model than `post_engine.estimate_days` — two estimators.
  A rider still out (`post_home` busy) delays a batch unforeseeably.
## BUG INBOX 11-03 batch (bf1103) — leftovers (2026-11-03; triage notes in `bugs/triaged/<report>/TRIAGE.md`)

- **[OI-1883]** **A blackmailer whose lord is never alone never confronts him.** `_stage_arrival` now thwarts a
  blackmail walk-up in company and lapses the approaching demand; nothing yet turns that into a
  letter or a later private moment beyond reaction_lane's next-day re-ask.
- **[OI-1890]** **Ex-spouse with a leftover 'Household' or 'Knight' role** still lists under Household/Staff or
  Court/Knights until `seekers.step_day` strips the role (player_api `player_circle`).
- **[OI-1892]** **Hawise's silent walk-up — root cause unproven.** The walk-up's words now wait at most 30 s
  (`WALK_UP_CAP_MS`) and a wisp hidden mid-walk now resolves its walk; Flash's "empty route" theory
  was wrong (`nav.refine` never returns []). Argon's other candidate - local avoidance near an
  intermediate waypoint never reaching it - is not addressed.
- **[OI-1896]** **Visible war/outfit reds on the `--changed` run** (war_probe[2/5] KeyError 'invest_day',
  [3/5] KeyError 'arrive_day'; outfit_values_probe IndexError on garments; wild_menu_probe and
  world_fold_probe timeouts at -j 8): untouched code, and war_probe + outfit_values_probe crash the
  same way on untouched worldtick-clock 9d7220b9 (run 11-03 on greyrockgard-fd886b). The testbed is
  now frostholdshire-da6a2f. Its core reds (war_want, trespass, works, loans, coin_conservation) were
  all probes casting what the old world happened to have, and were fixed before the merge. war_probe,
  outfit_values_probe and the timeouts are not yet re-checked on frostholdshire.
- **[OI-1908]** **The steward's focus is read from the TOP title only** (`castellans.weekly` ~1472, `player_barns`). A
  lord who sets 'stores' on a county while he holds a duchy still sees grain sent. Found by the
  coin_conservation fixer; it may be the intended design. Needs the user's call: does the Stewardship UI set
  the focus on the top title?

## bf1103b — the 11-03 triage follow-ups — leftovers (2026-11-03; plan `~/.claude/plans/bf1103b-plan.md`)

- **[OI-1915]** **Divorce decree gaps** (bf1103b-D): piety is not refunded when a death voids a pending decree; a
  stand-in crier (no sworn herald) cries with no spoken line (no stand-in decree prompt yet); the
  cleric paths (get, annulment) still dissolve at once, so the `how="annulment"` wording of her
  block is never reached from the chip; her one-shot cue is spent when the prompt is built, so a
  failed model call loses her reaction.
- **[OI-1923]** **One-sided toddler memories cover only the player's own pairs** (turn-0 edge memories exist for
  the player alone): grandparents, older siblings and NPC parents of their own toddlers get none.
- **[OI-1925]** **Letters: mechanical letters still canned outside the 11-03 brief** - blackmail, plot_betray,
  council minutes cover, dungeon (captive news), risings, war_declare, contracts, marriage_end
  letters were not audited for canned voice. Finance letters to NON-player creditors/debtors get
  no model cover (the cover lane is lord-recipient only).
- **[OI-1929]** **Letter memories are the cheap MemoryNode, not the talk summariser** (post_engine
  write_letter_memory holds the gist): the summariser is tied to witnessed turns and an LLM call.
- **[OI-1931]** **News by a bearer (bf1103b-B, db/bearer.py)**: an officer AWAY (at war, travelling) still
  writes the digest - a bearer need only be alive, adult, free and not the lord; the monthly /
  year-end account letter holds no card (no such matter exists); with no model a digest waits on
  the drafter, so its cards stay held until the 21-day or due-day valve (valves: the letter gone,
  read another way, past due, or 21 days - then the card shows without a bearer). Live-model digest
  and petition letters and the real open-to-release path are unexercised by a live run. Base reds
  seen by the builder, identical on 3f573598: matters_probe 'A the birth CREATE writes
  matters_state', knights_make_probe K1-cap, council_matters_probe 'G delegate is told',
  court_cast_probe 7.1-7.4/7.7, idle_gossip_probe section e (2).
- **[OI-1940]** **A soul-voiced letter (home, love) exists only once the model writes it**; with no model it
  never sends (a NO_LLM marker body only under SOVEREIGN_NO_LLM). Not live-smoked.

## POI INTERIORS P1 — what the backend fixes leave to the client (2026-11-01, branch `poi-p1`)

- **[OI-1945]** **The client seats every landmark roof at its own storey's wall head** (`InteriorTier.ts` ~4812, `eaveY: baseY + wallH(z)`); it never reads `landmark_roofs[].eave_h`. So a single-storey wing under a tall box cannot be roofed at the box's eave plane from the backend: the three two-storey cabins got a LOFT over the wing instead (`landmark_plans.V2_LOFTS`: Hunter's store loft, Alpine and Ranger's hay lofts). Also the exterior box's `h` (Hunter 4.6, Alpine/Ranger 5.6) is not the interior's z=1 wall head (STOREY 3.4 + 3.0 = 6.4): inside and outside eaves differ by 1-2 m; `exterior_of`'s massing is pinned by probes, so it is unchanged.
- **[OI-1946]** **A room that does not reach both of its box's eaves** (the Hunter's store loft over the larder, 1.25 m short of the stair head) gets a gable whose short slope the client runs down to the eaves; a ridge nearer an edge than a quarter of the room's span is served as a lean-to instead (`landmark_roofs`).
- **[OI-1947]** A test world that minted a v2 Hunter's/Alpine/Ranger's before the lofts has 6, 5 and 5 rooms where the plan now has 7, 6 and 6: its exterior falls back to the ground-floor box (`wild_map._landmark_local`'s minted-vs-plan check); reroll it.
- **[OI-1950]** **A rack flush to the wall still stands ~0.65 m from a door's opening** (`landmark_zones.APPROACH_SIDE` 0.35 on top of the castle keep-out's 0.3): the Hunter's fletching rack beside the inner door reads as a frame by the door. 0.5 m or more breaks `landmark_v2_probe`'s Diligent-tidy-rack check (Ferry/Ranger/Hunter must gain a rack in 3 of 6 houses); widening it needs the tidy mark to find a second wall.
- **[OI-1951]** **A charcoal burner's hut and several sheds now drop their tool rack** when no flush wall span clears every door's keep-out plus approach (racks are never laid free, `landmark_zones.BACKED`): Kiln 0/40 keys keep one; the hut still has its butt and sacks.

---

## THE MILL SLICE — client leftovers (2026-11-01; `game/src/world/machines/`, `render/wallKits.ts`; contract `logs/poi-mill/CONTRACT.md`)

- **[OI-1957]** The drive is read once per visit (the one `api.building` read on entry): a mill entered at 17:55 keeps grinding
  past the miller's hours until the lord leaves and comes back. Needs the drive on a payload the tier re-reads (the
  room read, or a refetch on the hour).
- **[OI-1960]** A new-plan mill's wheel hangs at the descriptor's `waterwheel.h` (MillDrive.wheelHubY), not at the water: the
  server must put the race under it; the train fits a 3.4 m storey only with the hub at ~1.2 m or less over the pad.
- **[OI-1962]** The sluice (shut) and the reefed sails are drawn at build only: a change mid-visit shows on the next entry.
- **[OI-1963]** The windmill's parts (windshaft, brake wheel, the sails as prime mover, furled cloths) are coded but unbenched;
  a per-building 2.6 m storey height is not supported (storeyH knows tall and normal only).
- **[OI-1965]** Flour dust is faint in a dim room by day; no walk through the train has been benched (the keep-outs are registered).
- **[OI-1966]** Server side is done (the race is dug to `hub - r + 0.42` and the hub kept at 1.05-1.2 m; benched on real data
  2026-11-01, `mill-real2`). Old (already-minted) mills keep their old interior and exterior: no re-mint yet (a guarded
  re-mint is a later phase, user to decide; plan v2 item 6).
- **[OI-1969]** Review fixes 2026-11-01 (backend): the leat's water line is now clipped to where its bed is dug (no sheet over the
  track), so the leat simply ends short of the road; the dug trench still lies near the door. Stamped mills minted
  BEFORE those fixes keep their old machine descriptor (windmill gears at x = 0 beside the stair, spouts on z1, a
  Titlecase kind the payload now lowercases) while the exterior is re-planned from the stamp (the windmill's sails may
  now face another way than the stored windshaft): reroll such a test mill; no migration was written.
- **[OI-1974]** Watermill: the new short dug leat's lower end crosses the track in front of the door (a pale strip; shallow water may
  block the walk in). Run it along the far side, or bridge it with a plank. It now serves only a mill with no river in
  reach (a mill outside a Riverbank, or one minted before 2026-11-01); a Riverbank mill first entered since is TURNED to
  its river instead (see the next item). The three parallel rivers (user: "why three rivers? ... a delta? Doesn't look
  very realistic") are gone for such a mill (its form is forced to the plain meander) but not for other biomes - P5.
- **[OI-1979]** Riverside watermill (2026-11-01, user: "why not rotate the building so the wheel is in line with the water?"): at the
  host step a Riverbank watermill with no rooms yet gets `blob.angle = river bearing -+ 90` (the stream side to the river,
  the door along the bank, to the side the road is on) and `blob.mill_bank = the bearing`; `wild_map.facts` lays the
  river along the wheel for such a mill only (`bank_mill`: river straight past the wheel, edge at the wall, level = the
  plan's hub - R + 0.42, a scoured pool under the wheel, banks held 0.1 m over the water so a ford cannot dip it). A
  mill minted earlier keeps its road-facing angle and its leat: no migration. Leftover: a road on the far side of the
  river makes the mill's track WADE the river at a ford (router cost 60); the wheel's rear half sits against the quay
  (the 1 m heightmap cell smears the pool's landward edge); the player's wading in the pool is not blocked client-side.
- **[OI-1987]** Windmill: still sited in woodland (user note; siting is P5); its ground floor holds the miller's hearth (now on the
  outer drum, opposite the stair) and bed, odd beside the meal floor (a fire under the flour): give the miller a
  cottage beside it, or a stove, in P4.
- **[OI-1990]** Windmill drive: `weather_at()["wind"]` is a unit direction (no speed); the drive reads storm/strength/sky plus a keyed
  three-hourly breeze instead.

## SLOW CARDS (8 GB) AND THE TRIAL QWEN 9B (2026-10-31)

- **[OI-1995]** **The E4B is the Fast model AGAIN (2026-11-10), for a playtest on an 8 GB-class setup.** Qwen 3.5 9B
  replaced it 10-31 ("the E4B simply can't handle the game"); re-tested 11-10, its "random silver"
  was the acts grammar (fixed separately) and its "thus" is gone on today's prompts. The E4B is the
  Settings "Fast (E4B)" choice, `llama_launch.FAST_MODEL` (forge / succession swap) and ships in the
  dist. Qwen is ON TRIAL again (`optional`: listed only where its file is installed, never
  shipped); a saved 'qwen9b' with no Qwen file reads as the E4B (`llama_launch.installed_choice`).
  The E4B's MTP drafter `mtp-gemma-4-E4B-it.gguf` is NOT in `backend/models` on the dev PC: it
  launches without speculative decoding (logged). Decide after the playtest: keep the E4B or Qwen
  as Fast, and drop the other's entry.
- **[OI-2004]** **llama-server can WEDGE a slot** (b11541, 2026-10-31): with `--cache-ram 4096`, two sheet
  writers queued on slot 1 plus talk on slot 0 left the next slot-1 task at 0 tokens forever
  (26B and Qwen alike; repro `logs/claudeapi/llama_wedge_repro.py`, prompts from `dump_sheet_prompts.py`). Fixed by `--cache-ram 0` on
  every tier. Proposed, NOT built (awaits the user): a watchdog that restarts llama-server when a
  request sees no token for ~2 min; and a trial of a newer llama.cpp build.
- **[OI-2009]** Tutorial templates PRE-WRITTEN on the 31B (10-31: tutoria 28/28, tutrix 22/22; backups
  `Documents\sovereign-world-backups\*-FINAL-written`). Redo with
  `logs/claudeapi/prewrite_template.ps1 -Template <id>` (needs perf_mode ultra) after any re-forge.
  Dists `E:\Sovereign-dist-6` and `E:\Sovereign-dist-api-2` carry everything through 8c307b80.

## BUG INBOX 10-29 — leftovers (2026-10-30; reports in `bugs/triaged/` and `bugs/inbox/`)

- **[OI-2017]** The cramped council hall: MERGED (user approved the A/B 10-31; generation-only, PLAN_VERSION 11 - built keeps such as Barrowmere's Stonehollow keep their rooms). Left: in a wide council the untucked chairs stand ~1 m clear of the board (castle_plan's seat offset); the board is still shortened to 58-72% where both enfilade doors sit on its end walls (off-centre end-wall doors would recover it).
- **[OI-2018]** **Round-drum rooms want a centrepiece furnishing** (10-31, report 20261029-222935): a split corner drum's chamber
  (`arch_enclosure` section 8B) left over after the roster is a one-bed guest room however big it is (Stonehollow's
  'Sun Room', a 7 m round floor). Not built: the unmerged `castle-beds` branch owns spare tower chambers. The
  evicted council now takes the gate range (bf1031 D3, new plans only); councils in the HALL suite are still often
  "reduced" (a gallery door on the board's long wall, or the suite split three parts to two: Havenhaven T4 5.5 x 5.6 m).

## BUG INBOX 10-31 batch (bf1031) — leftovers
- **[OI-2025]** **Seated in the air (20261031-130655) not reproduced**: the fixes (no seat-wanter takes a fallback bed/table; posture follows the body truth) remove the likeliest route. Lead if it recurs: bench end slots at ±0.85 m on a 1.6 m bench overhang by 5 cm.
- **[OI-2026]** **Walked in late (20261031-131034)**: carried lines now carry their real audience (memory/transcript no longer take unheard lines). The two lines on screen came between the player opening the door (13:10:02) and stepping in (13:10:16); `_player_sees` is same-room only, so how they reached the box is unproven.
- **[OI-2027]** **Cove switchback banks**: the 1 m heightmap still shows saw teeth at the foot of each bank and the first leg's cut (bf1031 wildlook; `x_smugglers_cove__notch0.png`). Finer heightmap patch or a bank mesh covering the ground's edge.
- **[OI-2028]** Wild ruts are softened everywhere rather than gated by how well-used a road is; a road with no landmark at its end still fades (coast dead-ends now continue as a shore path).
- **[OI-2029]** County map: a set-piece token can sit on a road junction (Valmont's nomad camp, where the cairn sat before). Camp props (cart, bedrolls, benches) are the plain generic kit. Farmsteads have no pen in their layout, so no animals.
- **[OI-2030]** A soul who wants to lie down in a room with no bed may take a chair or table drawn in that station's pose while its prompt says lying down.
- **[OI-2031]** Officer walk-ups: the older elbow asks (loan, geld, arrears, audit, lost train) still latch at staging and have no matters-window route of their own. `DialoguePanel.setChips` gained `disabled`/`title`, now unused.
- **[OI-2032]** Motions: the face-to-face accuse, petition presses and NPC witness presses call `deeds.press` without witnesses; shire and church courts summon no one (their witnesses weigh in `proof_of` only).

## EPIC C2 — plots in the player's keep — leftovers (2026-10-31, branch `schemes`; specs `logs/schemes/c2*.md`)
- **[OI-2036]** **A failed ambush trigger wakes him for nothing.** `/api/end-scene` shortens the sleep to the ambush minute before
  `plot_strike.trigger_night_ambush` runs; if the trigger then fails (rare: the fight could not start), he wakes at
  ~2am with no fight and no note. Catching up needs a second jump + need-fill. Fix: trigger before the jump, or sleep on.
- **[OI-2039]** **Not exercised live:** the recruit scene with a real model (the asked soul choosing `answer_plot`), the night
  ambush through real `/api/end-scene`, an informer walking to the lord. Part 5 (`plot_keep_live_probe`, an HTTP
  scenario) is the planned cover.
- **[OI-2042]** **An informer's warning to an NPC whose hunt gives up** is dropped (the lord's case falls back to her word).
- **[OI-2043]** **A waiting informer is not held at his door.** `idle_engine._stage_arrival` answers `seek:waits` when the lord
  already has a petitioner at hand: it sets her location but pins no beat, so the keep's placement pass can walk her
  home. Under NO_LLM the warning is taught before that (word._spoken_gossip); with a live model it is spoken on
  approach - check in the live run that a waiting informer still delivers (pre-existing in _stage_arrival, not C2).

## EPIC C4 — off-screen court plots — leftovers (2026-11-01, branch `schemes`)
- **[OI-2049]** **A poison struck MID-jump resolves one day late.** court_plots' pass runs after the whole lifecycle jump
  (world_clock._run_day_passes calls run_day_passes once for N days); the physician's cure is per-day in order
  (lifecycle_engine._run_day), but a poisoning that happens on day k of a jump has its doom checked at the next
  daily pass. Full fix: step every daily engine day by day across a jump (large, perf-sensitive).
- **[OI-2053]** An off-screen blade murder answers through the plot deeds + fight_law's own murder deed (no c4 strike-deed id).

## WAR PACING — war_probe[5/5] red on the base too (found at the Epic C gate, 2026-11-01)
- **[OI-2061]** To do: the pacing check should count raids apart (their own figures) and re-pin the baseline on the current world;
  decide whether ~7 raids/yr across ~100 courts is the wanted pace.

## EPIC C8 — depose plots and betrayal — leftovers (2026-11-01, branch `schemes`; specs `logs/schemes/c8*.md`)
- **[OI-2068]** **Coin riding with a traitor's payment is in no purse.** plot_betray escrows the price out of the payer's purse at
  the seal (purse.transfer to None) and lands or refunds it once; a world-total snapshot taken while the pay letter
  rides reads short by that sum. Exact over the letter's life; a balance sim that sums coin mid-flight will see it.
- **[OI-2071]** **The player's depose plot takes the FIRST open way.** plot_schemes._depose_entry picks the first entry of
  plot_depose.eligible_depose_aims for the aim (his own claim first, then a claimant he backs); the Intrigue Book offers
  no choice of claimant when several are open (e.g. pressing a secret child's claim over his own).
- **[OI-2074]** **Off-screen BETRAY plots have no weekly recruit/leak step** (depose plots got one in the review fixes); a brewing
  betray plot only ripens and strikes.
- **[OI-2076]** **plot_strike.can_strike_now does not read depose readiness** (a standing ultimatum, a live majority) for the keep's
  strike chip; strike_depose re-checks at the moment and defers, so it is a chip that answers "not now" late, not a
  wrong outcome.
- **[OI-2079]** plot_leaks does not recompute a depose plot's strength when a member withdraws (it is recomputed at the next step).
- **[OI-2080]** **A clock jump of 2+ days while the lord is home under siege** (not a night's sleep, which ends by morning: the
  storm is armed at midnight and resolved at the wake by war_leaguer.trigger_betrayed_gate) lets war_engine's sweep
  resolve the armed storm headlessly and spend a traitor's open gate without waking him. Fix belongs in the jump
  order (world_clock / war_engine._siege_pass), not the leaguer.

## NO REFEREES — six live referees remain (user rule 2026-10-29; deferred - not the next epic)
The rule: an outcome is never decided by a separate model call reading someone's words; the acting soul commits it
in its OWN JSON response (acts in its turn), the player by chips. New work obeys it (Epic C's recruitment, the
door's answer chips). An audit 2026-10-29 (Argon, Opus spot-checked; full text was
`arrivals/logs/arrivals/referee_audit.md`) found six LIVE referees in older code:
- **[OI-2090]** `db/reckoning.py` - at the close of every talk, council, moot, swearing and NPC scene it reads up to 60 lines and
  decides stress/piety changes, the facts each soul learned, wounds and grief. -> each soul's own turn (`feelings`
  toward self; a `disclose` act for facts); wounds/grief from the real deed/fight/death engines.
- **[OI-2096]** `db/pastime_engine` `_PLAN_SYS` - reads the player's TYPED "wait while doing..." activity, rules it plausible and
  sets stat drift (also breaks chips-only). -> fixed activity chips. (Partly fixed 2026-12-09: client "Wait while doing…" pastime UI retired in `WaitPicker.ts`; backend `pastime_engine._PLAN_SYS` route remains.)
- **[OI-2098]** `bidding_prompts.py` "Narrative Director" (`main.evaluate_unified_bids`) - reads the last lines and decides who
  speaks next, joins, interrupts. Stage management more than a verdict; lowest priority.
- **[OI-2100]** `db/council_division.propose_motion` - a third-person director writes the motion from the debate. -> the chair's
  own turn choosing from the matter's real options.

## MARRIAGE UNDER STRAIN - open items (2026-11-02, P1 `db/marriage_end.py`; plan `~/.claude/plans/marriage-under-strain.md`)
- **[OI-2116]** **The WEDDING dowry is still paid chest-to-chest at once** (`feasts._on_wedding` -> `pay_house`). User: money should ride with the post, like the divorce's (`marriage_end._pay`, an escrow on a letter). Left for P5; the stamp (`_stamp_dowry`) already records what moved.
- **[OI-2118]** **Live faith friction beyond P6's re-pricing**: `religion.interfaith_opinion` is applied only when opinion is first seeded; P6 re-applies it when a faith becomes public; a daily drift of regard by faith difference is not planned.
- **[OI-2119]** **P6 (Sisters of the Moon + atheism restored) leaves undone** (knowingly, 11-02): (a) **no UI**: the wizard's secret-faith picker (`worlds_api` options `secret_religions`), the "declare my faith" chip (`religion_mechanics.declare_faith`) and the "make it the realm's faith" chip (`declare_realm_faith`), and the faith map mode are the P4/P6-UI half; (b) **legitimation with no clergy** (the `Atheism has no route` item below) - there is no trivial secular route today (`petition` gates on `clergy_near`), so an atheist lord still cannot legitimise; the council motion (2 below) is its only door; (c) **an atheist realm's clergy / holy sites**: atheism keeps no buildings (`holy_sites.compute` skips `secret_only`) and no church court, so a realm that declares it has no temple at all and no one to receive a convert - only the declaration door and the ordinary rite of reception OUT of it exist; (d) **the drift to a declared-atheist state faith** pulls minorities by the monthly pass like any state faith, with no friction of its own and no crusade by the realm (a `secret_only` faith never raises a holy war: `war_catalog._valid_holy_war`); (e) the faith re-pricing (`religion.reprice_faith`) moves only the OTHER souls' regard of the changer, not his regard of them, and covers the souls with an OPINION_OF edge to him or who HAS_MET him (300 of each, by id); the exposure at a trial prices the hidden faith on fine / gaol / exile / excommunication verdicts, not on a recant or an execution; (f) the Sisters' lore is still placeholders (`# LORE (Opus)` in `religion_catalog.py`, `population_engine._FAITH_PRACTICE_TELLS`) and the deed line of `faith_declared` (`deed_kinds_new.py`, `# PROMPT (Opus)`).
- **[OI-2120]** **P4 (the player's side, backend) leaves undone** (knowingly, 11-02): (a) **no UI** - the three offer kinds ride GET /api/offers like every offer, but the self acts (`/api/player/faith/self_acts`, `/api/player/faith/declare`) and the two new petition kinds need the client; (b) the two walk-up directives (`petitions.PETITION_KINDS['khul_permission'|'concubine_leave']['why']`) are EMPTY, `# PROMPT (Opus)`; (c) a spouse who is a PRISONER is refused by `offer_eligibility._base_guard` ("held in captivity"), so the player cannot end that marriage by chip; (d) `marriage_player._arrive_khul_ask` and `_answer_ask` run `marriage_end.dissolve` inside a diplomacy arrive / answer hook whose in-memory state is saved afterwards: a diplomacy_state write the dissolve makes (`release_envoy_posts` of the leaver) can be overwritten - rare, silent; (e) a walk-up petition is on the docket from the day it mints, before she has reached his elbow (the petitions' own rule, `_adapt_petitions`), and a request pending past a petition's 30-day lapse is withdrawn so she asks afresh; (f) the player's DECLARED faith has no way back but the ordinary rite of reception (`petition('convert')`) with clergy near.
- **[OI-2121]** **P1 leaves undone** (knowingly): (a) a divorced wife's Page / Handmaid is FREED to the attendant law (`pass_attendants`), not carried with her over the road; (b) a wife away on a visit is struck from the stored `noble_visits` rows, but a `npc_return` journey ALREADY on the road carries its own copy of the visit and will still re-bed her at the old keep on arrival (the seekers pass then sends her off); (c) the escrow letter rides as betray-class mail, so a war-closed border lets it slip like a traitor's price (`post_engine._slip_closed_border`); (d) a `captivity` ending mints no deed of its own (the dungeon's `prisoner_concubine` tells it) and pays no dowry back; (e) the ex-wife's search is the knight's - a court takes her on only for a post `seekers._has_post` knows (lady-in-waiting, companion, page...), no new 'lady's place' rule; (f) the NPC and player CHIPS, the weekly strain rule, khul' permission and the NPC put-aside rule are P3/P4.

## THE FIGHT, WOUNDS AND SICKNESS (Epic B) — leftovers (branch `fight`, 2026-10-28; spec `logs/fight/spec.md` in that worktree; plan `~/.claude/plans/fighting-schemes-death.md` "EPIC B"; memory `fighting-schemes-death-survey`)

- **[OI-2125]** Wheel revamp (done 77bc3bc9) leftovers: in 12-wedge rings a long diagonal label ("Send for the physician") is set smaller than its
  neighbours; the rim chevrons marking a sub-ring are small and can read as carets; the 12-ring hub is large and mostly empty.
- **[OI-2127]** **The lord's trial-by-combat chip at the shire is BUILT BUT NEVER EXERCISED** (77bc3bc9: `_shire_chips` offers `vote_trial` when he is the
  accused and `fight_law.can_trial_by_combat` allows; `/api/shire/doom` answers `trial_pending` and calls the next matter; the client starts
  `api.fightTrial`). No probe stages a shire with the lord accused — add the check to `shire_court_turn_probe`. The moot has no player chip path
  (he is judge or spectator there).
- **[OI-2136]** Visitable graves, the churchyard, the family crypt as a place, the SEXTON, and the grounds chapel's interior look (A/B) — later phase
  (user agreed). `LIES_IN` already records `state 'buried'` + `place crypt|churchyard`. Town church sanctuaries also carry work_role
  `grounds_chapel` (`poi_generator` generic church/chapel branch) — rename to a neutral `sanctuary` when churchyards are built.
- **[OI-2139]** Drunkard off-screen drinking bouts (were in the retired `tick_temp_traits`) remain unbuilt.
- **[OI-2140]** The fight's spoken lines: exchanges show fixed narration from the dice; no fighter voices a line yet (B7 graded the condition cards only).
- **[OI-2141]** Personal battlefield combat (a commander's duel, a melee moment) — a future epic (user 10-28).

## THE HEIR (Epic A) + THE SWEARING (A9) — play on as a ruler of your house (branch `heir`, 2026-10-28; plan `~/.claude/plans/fighting-schemes-death.md` "EPIC A" + rounds 1-4; specs `logs/heir/spec.md`, `logs/heir/a9_spec.md`; memory `fighting-schemes-death-survey`)

- **[OI-2146]** **Never seen with the model up**: the swearers' spoken oaths (the bench runs headless, so every oath was the fixed narration of its verdict), the heir's first talk after a succession, a regent chairing a live council with a child listening.
- **[OI-2147]** **Pulse-driven, so automation could not reach it**: swearers WALKING to the hall (the bench stood them there by dev/place), the ride home playing out, a child heir attending the live council.
- **[OI-2148]** **The refusal rate needs a hand-test**: on blackwatergard two of four of a new countess's household refused (they hated her: the world's angry/starving household). Weights: swearing.BASE_WEIGHTS / TAG_WEIGHTS.
- **[OI-2149]** **A room keeps the dead lord's name** ("Baldwin's Solar" for his heir). Rooms are named for their owner when the keep materialises; nothing renames them on succession.
- **[OI-2150]** **The coronation is held in the seat's great hall**, the church head (or chaplain) officiating - not yet in the realm's chief church / cathedral, and no coronation FEAST (feasts.hold has no 'coronation' occasion).
- **[OI-2151]** **Homage to the lord's own liege is by letter at the swearing's close** - no ride to his court, no liege's envoy at the swearing.
- **[OI-2152]** **Playing a landless member of the house** (user, 10-28: a future thing) - the pick offers only rulers of the house.
- **[OI-2154]** **journal_item.read copies player_api's journal query and family lookup** - fold them into one shared reader.
- **[OI-2155]** **REGENCY FOR A CHILD LORD (11-05, `db/regency_rule.py`; user: "the player should only play as the child, and if it sucks in playtesting we can change it").** The regent of a MINOR player rules his realm as an AI ruler would: instruments to the child (alliance offers, calls to arms, peace terms, ransom demands, matches and the other arrangements for his house, visit proposals) are decided by the AI functions with the regent as decider and held from the child's desk; war is declared by the regent's temper; his hosts are ordered by it; he sues for peace when beaten; taxes, policy and appointments are the council's carried motions (enacted as his). The child hears of it as ONE digest letter from the regent every 14 days and at his majority (`officer_digest` lane, facts as data). A CAPTIVE lord's regent keeps ROUTINE powers only (`council_recs.add` now gates a captive's big motion to advice for his seal; the older all-motions path is closed). Since 11-05 (visits D2) `regency.stand_in` names a regent or, for an AWAY lord, the hall receiver, with ROUTINE powers only - untouched. EXCLUDED acts wait for the lord's majority and reach his docket then: the succession clause / legitimising (`succession_clause` motion), a manor-grant petition motion, peace terms that give the crown's title or vassalage away (`EXCLUDED_PEACE_TERMS`), and every seal-needing act of the child's own (still refused). The regent also TAKES THE INITIATIVE as an AI ruler does (11-05, same day): the ward's realm joins `matches.ai_month` (matches for the ward's house, never the ward himself), `alliances._ai_idle_offer` / `ai_war_offers` (pacts), `diplomacy._ai_envoys` (envoys, whose reports go to the regent), and `regency_rule.month_step` governs the ward's counties monthly (tax by `ruler_ai.tax_choice`, table, dearth, one work by return per penny, through `finance_sweep.apply_decision`; never an alienation); petitions roll and the regent settles them by his regard (`regency_rule.settle_petitions`; the sale of land waits, its clock held, off the docket); the war pass weighs neighbours by the REGENT's opinions, rivals, esteem and fear; the war's deed names the regent as declarer and the ward as its subject (`war_deeds._declarer`); a beaten ward's regent may cede a COUNTY in a lost war (`regency_rule.cedes_land_only`: a transfer of a title below the crown), never vassalage or the crown; the regent's digest has its own purpose (`regent_digest`). Each initiative is a data line in the digest.

---

## ECONOMY REBALANCE — prosper or decline by management, both able to swing back (branch `economy`, 2026-10-27/28; plan `~/.claude/plans/economy-rebalance.md`; memory `economy-rebalance-1027`)

Gate 10-28: `--tier core` 56/56 (twice, last on c27bed4f); weekly reds fixed on BOTH worlds; soak: lifecycle + span green, war_probe[5/5] red as on the base (below), probe_finances needs a quiet re-run (timed out at 5400 s with six sims beside it). Four Argon reviews folded. s15 (5 yrs, base/stew/tax) on the pre-review code: coin EXACT, famine episodic (99-100% of spells end < 24 months), but people -15% (war dead) and title chests draining into rulers' own purses - both causes found and fixed (4183c159, a537c1cb); the final s15 (r4) decides the merge.
- **[OI-2163]** Player aid chip: `feudal_dues.ask_aid` is ready; no chip yet for the player to ask his vassals the customary aid (his aids are never levied automatically).
- **[OI-2164]** Subsidy council motion + prompt directive: `subsidy.can_ask`/`ask` ready; the council cannot yet put it. Rulers/Span levy readers do not yet show the subsidy.
- **[OI-2166]** `FALLEN_DEAD_SHARE = 1/3` (war_engine, 4183c159): of the banners a host lost, the share that dies at the peace (the rest go home). Before it, every banner lost was a death and one kingdom war cost ~5% of the realm (ten years of F5 growth). A judgement - tune with the war thread. Also: a Duke's/King's knight banners are no one's people, yet their dead come out of the seat county (~3-4% of war dead).
- **[OI-2168]** `PRIVY_KEEP_D = 240` (ruler_ai, a537c1cb): what an NPC lord keeps in his own purse when he tops his chest up to his reserve. With no liege, a wite's king share is still taken from the culprit and goes nowhere (as before).
- **[OI-2171]** Daily pass ~2 s/game-day over a multi-year run (probe_finances ~60 min; same per day on the base) - the perf epic (X1-X6 batching). `council_engine._let_go_of` now runs on every NPC appoint_candidates call; a caller passing no state loads the finance state per call.
- **[OI-2172]** Food: mill/no-mill divide (grain 25 person-days -> flour 30 -> bread 36: a mill+bakery county gets up to +44% food from the same harvest; every best county in the 50-yr harness has a mill, no decliner does) - a food-value retune needs its own sim. Seed after a ruined harvest is min(seed_want, 15% of the lump) (seed loans answer it; a farmer keeps his seed first - consider it). An emptied county (0 souls) never draws settlers. (`manpower.SACKS_PER_FIELD_HAND` synced to 20.0 in Epic W1.)
- **[OI-2173]** Argon minors: a jump across the whole winter-sowing window sows only the spring half; age_cohorts' first call only stamps the year; the barn/seed capsules say only AFTER the click that the order waits for the next account; geld_call writes a fifth summary ledger line; `_pay_geld` does not stamp the geld's day on a catch-up; a rich miser at court is a moneylender before court_lenders merges; npc_debt's first bankrupt month on a world with no seekers store adds a legacy +1 to 'deserted'.
- **[OI-2174]** Probes: war_probe has no check that treaty ransoms move post-commit; `eyeshot.who_sees` caps at 12 souls (by id) and `masked_in_room` at 8 - in a crowded hall witnesses past the cap see nothing (decide: sample by nearness?); cell_block: some castle plans give the gaol a second locked gate and a released prisoner may be walked to the stairs; household_roles_probe R4g red on blackwatergard (also before): lady_of_keep's noble fallback finds a woman who does not live at the keep for the officer's wife to serve.
- **[OI-2175]** Also open from the plan: virtues._flip_once per-game-day memo vs a jump; door_engine.py:691 canned page line; Arrivals and the herald's welcome (A1-A5 approved, A5 done) - its own gate.

## WORLD TITLES — leftovers (2026-10-28, branch `world-titles`; plans in logs/world_titles/, logs/econ2/, logs/regard/)

- **[OI-2179]** **Forge-time enrichment of the lord's circle.** The user wants the lord's neighbouring rulers met at world gen; distant rulers are placeholders and the only writing door (`main.generate_placeholder_character_on_demand` / `materialize_cast`) lives in main.py, which the forge's child never loads. Today they are queued at the FIRST BOOT and meet him when written (`ruler_circle.meet_player_circle` / `after_enrichment`). Doing it in the forge needs that ~800-line, prompt-bearing door lifted into a db/ module (Opus; the prompt law).
- **[OI-2180]** **The player as a protector / a protection offer to the player.** `protection.py` never makes the player a protector and never asks him; a chip-driven offer (an independent asks the player for protection, or the player offers it) is unbuilt.
- **[OI-2182]** **Raids:** war_declare's composer can offer chest terms in a raid's ultimatum and those apply on a yield (not raid_terms); a peace landing inside `war_field._apply_outcome` may lose its `war_dead_log` entry (that function holds its own war state). (Stamped-raid `peace_terms` aligned to `raid_loot` / capped defender gold `cap_x=12000` in Epic W1.)
- **[OI-2183]** **war_probe on a fresh world (northwatchmoor-bfa082):** shards 1-4 each have one red, identical on the branch without its last fixes and red on base code there too: "two identical runs leave identical worlds" and "N daily passes == one N-day jump" (first divergence: `wars`) - looks like a real determinism defect a played world hides; "raid tribute moved gold loser -> winner" (moved -24290); "mid-war lance loss does not drift military_strength" (156 vs 165). On northwatchmoor-81ea56 only section J is red (pre-existing). Needs an owner (war thread).
- **[OI-2184]** **Fresh-world weekly reds.** With the runner's first-arrival boot (8e8ded65) ~58 weekly probes were still red on a never-played world (identical with base code): probes needing a cast a new world lacks (commoners, unmet souls, wardrobes, heirs, sleepers), non-player castle/captain/gaol shapes, a few money/war fixtures. Each should mint its cast on the copy (fresh_fixtures.py) - never a SKIP.

## PROBE TIERS — core / weekly / soak (2026-10-27, approved by the user and merged; page https://claude.ai/artifact/3P8h3nHBQFNz4bs2cLeBhu)

- **[OI-2195]** **ONE SIMULATED SPAN, MANY CHECKERS (user, 10-28: "seems foolish to have to run it twice when they take so long").** The long runs each march ONE engine alone on their own copy for years: war_probe D (5 y) and the soak decade [5/5] (10 y) both drive `war_engine.daily_pass` (D's checks could read the decade's first 5 years); lifecycle_probe drives only `lifecycle.daily_pass` (5 y); probe_finances only `finance_engine.daily_pass` (3 y); and `balance_sim` (s15, ~3 h) is the only run with every engine together - none of the soak probes sees another engine's effects (war dead never reach demography). Plan: the soak tier becomes one recorded full-world run (balance_sim already writes monthly CSVs + events.jsonl) and the war-pacing, demography and money assertions are ported to read that record; keep the short single-engine sections in weekly for pinpointing which engine broke. Saves ~2.5 h of soak probes beside the 3 h sim, and checks the engines as play runs them. A Sonnet build + Argon review, after world-titles.

## SCARCITY AND INVESTMENT — the economy that has to be played (2026-10-25, branch `scarcity` on `macro-econ`, NOT merged; plan `plans/scarcity-and-investment.md` (v2 BINDING + v2.10-v2.12 user answers), handoff `plans/scarcity-HANDOFF.md`)

**v2.19 and today's leftovers (2026-10-26).**
- **[OI-2201]** **The lords' share of a rich county.** s12b had title gold x0.42 and still falling, with wars
  collapsing to 1-2 because the lords are too poor to fill a war chest. In flight: multure in kind,
  chartered-market dues, a bolder survey, then s13. If the lords still decline, the user's fallback is a
  tax on bread.
- **[OI-2205]** **Manors:** guests are not routed to a manor yet (guests.lodge and noble_travel are fort-keyed); only
  the room pick exists.
- **[OI-2207]** **Burglary** records a housebreak deed but opens no court case; the thief faces only the victim's
  knowledge.
- **[OI-2209]** **A pilgrim** goes by distance and fame is not built yet (ways-up D5).

**fix1 leftovers (2026-10-25 night).** The review fix batch: the commons pay the render; the burns pay
the folk; NPC wages come from the chest; the war AI judges by the battle; pilgrimage needs a reason.
- **[OI-2217]** **Render modifiers now redistribute rather than create.** The commons pay the render and their board
  out of one purse.
  - A +10% render (wants met, the steward's skill, Harsh tax) takes more from them. When they are short,
    it only moves their coin from board to render; the coffers are no fuller (wants_probe G2, retired to
    an INFO line).
  - Harsh tax draining the commons is right. A CONTENT county should produce more: higher workshop
    value added, so higher wages, so more they can pay. The take should not simply rise.
  - Decide after the s10 sim.
- **[OI-2225]** **Holy sites (plan v2.18 B, approved) and war ambition (`plans/war-ambition.md`)** are built after s10.
- **[OI-2226]** **Small:** `officer_missions` mission costs flagged `folk` are credited by the player's waterfall
  only. An NPC lord's missions (if any are billed in `ruler_ai`) were not traced.

Built: food that bites (fixed arable, grain rot + overflow, seed corn, regional droughts), every
good consumed and every industry stopping at a ceiling, wider prices, more and bigger trains (perf:
lean journey rows + a route cache), NPC-sponsored trains, peddlers, outland lifeline cargoes;
untapped land (level-0 potentials, a seat mill + one native trade a county, bog iron and hill
veins, unified mines, harbours), works priced in months of income and paid monthly, NPC payback
building, modest starting chests (`world_reseed.py` for sim copies); wants (needs, comforts,
named luxury cravings), hunting lodges and vineyards, the court's table drawing from the store;
tiered feasts / weddings paid in opinion against rank expectations, negotiable dowries, church
endowments, NPCs doing all of it; NPC project loans from merchants, player project loans; the
pass-scoped memo (`db/pass_memo.py`). Knowingly left undone:

- **[OI-2240]** **Conversation actions lost when typed lines became chips (chip audit 2026-10-25,
  logs/scarcity/flash_chips_out.json), not yet chips:** asking to borrow or offering to lend in talk
  (loans come only from the Debts tab / a work's "Borrow for it"); agreeing a purchase or sale of goods
  inside the parley (trade is the separate TradePanel; inside a talk only Haggle exists, a die roll);
  SHOWING a carried letter, seal, charter or proof to someone (only Tell exists, in words). Give coin,
  give an item, invite to the talk and repay a debt/fine were restored as chips (B-CHIPS, 10-25).
- **[OI-2246]** **Works do not appear in the world** - a built work changes numbers only; the Economy book shows ink
  vignettes (ui/workArt.ts). Future epic: works appear and can be visited (plan, end).

- **[OI-2249]** **The knighting dubbing feast and the holy-day revels are still free** (ambience beats in
  `knights_make._schedule_dubbing_feast` / `religion_ceremonies.seed_holy_day`; `_rite_feast` still
  mints a free Generous `feast` deed). A lord can hold a costed feast for those occasions through
  the Household tab; to cost the dubbing itself, call `feasts.hold(..., "knighting")` from the dub
  (and show its price on the dub choice).
- **[OI-2254]** **The model's answer to a match proposal does not see the dowry** (`contracts.lane_proposal`'s
  prompt); the formula answer does.
- **[OI-2259]** **No NPC victory feast** (a won war is not cheaply detectable in the monthly step).
- **[OI-2263]** **Old (pre-scarcity) worlds** keep their seeded industries and every coastal town as a port;
  lodges/vineyards and bog iron appear only on new or rerolled worlds (user: reroll, no migration).
- **[OI-2265]** **The unrest of unmet staples** is softened (+2..-2) after the 5-year sim; judge at the hand-test.

---

## MACRO ECONOMY — NPC realms that go broke, get rich, rot and recover (2026-10-24, branch `macro-econ`, NOT merged; plan `plans/macro-economy.md`, handoff `plans/macro-economy-HANDOFF.md`)

Built: the NPC steward is real (finance snapshot follows the seated council steward); NPC riots
(flight); the ruler's purse pooled on his top title, tribute cascading up the tiers, households
by MEANS (0.85 x smoothed intake); deficits become debt -> receivership -> recovery
(`db/npc_debt.py`; the forgiving clamp is gone); chain graft (`db/graft.py`, County.blob
corruption drifting like banditry); export and production dues, minted margins capped; NPC levers
(table, largesse, stores focus, no works in debt, acute steward review, yearly audit); pressure
and risings (`db/risings.py`); realm facts for NPC courts and the folk (`db/realm_facts.py`); the
balance harness (`db/balance_sim.py`). The probe testbed is now northwatchmoor-81ea56 (seven
probes re-pinned). Knowingly left undone:

- **[OI-2287]** **NPC carts/cogs and river barges** not built (NPC realms SPONSOR trains since scarcity P1, and
  merchants lend to NPC rulers since P5). Merchant margins are capped (25% of origin value), not closed.
- **[OI-2289]** **realm_facts** wording is A/B'd against the live model only as far as the smoke recorded
  (`db/realm_facts_live_smoke.py`); judge the voice at the hand-test.
- **[OI-2291]** **balance_sim wrappers are fixed-arity**: a signature change in a wrapped engine function
  silently breaks that engine in the sim (council_swaps did, 10-24) — check the wrapper signature
  table when an engine's signature moves.
- **[OI-2294]** **probe_finances' `_fin_restore`** does not restore `TitleNode.military_strength`: any step that
  writes it inside the sweep will break daily == jump (war_engine.configure did, 10-24).

## COMMODITIES Waves 2-5 — carts, the sea, hunger as politics, war and want (2026-10-23, branch `commodities-w2`, NOT merged; build spec `plans/commodities-w2-build.md`)

Built: works that need materials (bought from the county store; `mat_wait`, never the coin
stall), real mills/mines from the legacy works, the granary, the cog work; the steward's
carts (`db/carts.py`, merchant_run rows with a `cart_id`); riding with a lot (carriage pace,
four lots, bandits take lots, any Market buys at the county price); the summer's weather in
the harvest (`weather.summer_wetness_at`); sea lanes and ports (`db/sea_lanes.py`), merchant,
outland and the lord's cogs (`db/cogs.py`), customs, storms, pirates, wrecks; luxuries; the
dearth matter and its edicts (`db/econ_edicts.py`), wrecks claimed or returned, five new
deeds, market crimes (`db/market_crimes.py`); NPC lords by temper (ruler_ai); armies eat and
ravage (`db/econ_war.py`), siege supply from the barn, the blockade; the Trade tab, the
Economy map mode (key 5), the county card's barns, TradePanel lots, wain and cog beads.
Knowingly left undone:

- **[OI-2311]** **Not seen on screen**: the Economy map mode. The look bench pins the overworld to Terrain
  (a `?mapmode=` hatch and `__sovereign.mapMode` both failed to hold it), so check it by hand:
  press 5 on the map. The county card's barns line and the Trade tab are likewise untested by eye.
- **[OI-2314]** **NPC lords buy no carts or cogs** (merchants serve their realms); no warehouse work; no river
  barges or ferry; skimming the barn not built; one outland shipmaster a port, not one a ship.
- **[OI-2319]** **The siege-end barn draw** runs in the war pass, which precedes the finance pass in a tick.
- **[OI-2320]** **FACTS** for carters, ship masters, the harbour's officers, edicts, ravaging and the blockade
  are written (econ_facts) but not yet A/B'd against the live model.

## COMMODITIES Wave 1 — "the shire breathes" (2026-10-23, branch `commodities`, NOT merged; plan `plans/commodities.md`, build spec `plans/commodities-w1-build.md`)

Built: county stores + food bands (`db/econ.py` the one writer of `GameState.econ_state`,
`db/econ_catalog.py`, `db/econ_step.py`), 16 goods and 13 industries running recipes, the worker
roll call and succession, the lord's barn behind the larder facade, counters as windows on the
store, real merchant souls on the road, the steward's first care and trade good, `ind:<kind>`
works, FACTS (`db/econ_facts.py`), the Stores tab. Knowingly left undone:

- **[OI-2334]** **Tuning**: 14 sacks a field worker, ale 20 pd a cask, breweries 30 a level. With NO trade the
  two-year step simulation measures famine in 4.0% of county-months (check bound 5%); the live
  world adds merchant trains on top. Judge the hungry gap at the hand-test.
- **[OI-2339]** **The weekly econ hook reads `manpower_state` once a week** (the spec's budget was per
  daily_pass call); measure with the perf epic's harness.
- **[OI-2341]** **The lord's barn**: one per lord (his top title's seat fort), filled by every held county's
  in-kind render as FOOD at the old larder scale (1d = 1 person-day) and rotting weekly like any
  store. Watch its level at the hand-test; a full barn is the lever for the dearth matter (wave 4).
- **[OI-2344]** **Review-driven fixes (Argon RD1/RD2, 10-23) are probe-covered**: one barn per lord, food-only
  render, focus once per holder off the top title, month idempotence by stamp, zero-people
  counties, processing capped at the target, merchants moved one day's worth a day, cargo
  conservation, the robbed merchant's fresh return row. Not live-smoked: the merchant's
  character_locations update reaches the live game only through `mainref.live_main()`.
- **[OI-2349]** Meeting a merchant on the road gives no talk (the "Hail them" roadside parley was never built,
  travel_events ~402). (He now stays a day or two in a RAISED town: MERCHANT STAYS, below.)
- **[OI-2351]** **Not built in the UI**: a Sponsor button (the backend `sponsor` now takes a county; the steward's
  trade focus sponsors on his own). (The county card's barns, TradePanel lots and the Span's famine
  wake came with waves 2-5.)

## DAILY PASS IS SLOW — planned epic (2026-10-23, measured)

- **[OI-2358]** Until then the soak probes run shorter by default: lifecycle_probe 5 game-years, probe_finances 3 (`SOVEREIGN_PROBE_YEARS` for the long sweeps).

## PROBE FIXES 10-23 (branch `worktree-probe-fixes-1023`) — leftovers

- **[OI-2362]** **An unmet rival is allowed (the user, 10-23: "that happens in real life")**, and so is knowing an unmet rival's forge secret (`annals._secret_knowers` counts a rival as an intimate). Play makes one when the lord's wife's affair is exposed (`drama_engine` ~2706 / ~3351) or he dismisses an officer he never met (`council_engine._record_dismissal`). Audited 10-23 (4 Flash reads + the endpoints measured on the testbed, which still holds 13 such rivals from before the 09-05 forge gate): prompts, idle/scheme lanes, deeds, letters and span menus already mask or gate on HAS_MET. Fixed (`unmet_rival_probe`, 32 checks): the dossier's regard bars / home and the family tree's root card treated any bond as intimacy (`player_api` has_bond now needs HAS_MET AND KNOWS_NAME - met in the dark and unnamed stays fogged), a masked tree root kept her birth date (the chart prints "b. YYYY"), the month calendar listed a rival's/friend's/lover's birthday by raw name (`calendar_view._acquainted`), and the intro's bond spotlights could pick one (on a rebuilt intro). Left as is, minor: `council_engine._record_dismissal` writes the rival edge ONE way (every other writer writes both); an NPC is told "your rival X was born this day" with no met check (`main.special_day_notes`) and the scene-memory summarizer names participants unmasked (`main.py` ~11878) - both are the NPC's own knowledge of whom they hate; the intro's bond lines name a kinsman's friends raw (`player_api._intro_bonds`, forge-time only); `/api/character-sheet/{cid}` is unmasked but no client code calls it.

## PROBE FIXES 10-27 (branch `probe-fixes`) — what the 57 world-dependent reds turned up

55 of the 57 non-economy reds passed on blackwatergard-392a3f and failed only on the testbed northwatchmoor-81ea56 (4d615dc4, 10-24): probes picked a cast by id or assumed blackwatergard's data. Every one is now fixed to pass on both worlds. Real defects found and fixed: `officer_missions._at_war` (loop variable shadowed its argument; wrong with 2+ wars), `wild_map` ferry rope moored in the water on a bending river and a fishing-shack track with no route when a river walls the map edge, castle staff with no `home_id` (new RUNTIME doctor `home-ids` in `world_doctors`). Left open:
- **[OI-2368]** **A round hall-and-tower keep has no gaol** (`castle_grammar/arch_hall_tower.py:689`, the round tower waives it since 5e74ee14). A lord seated in one who takes a captive gets `room=""`: nothing holds the prisoner. Northwatchmoor's player seat (Ashford Keep) is one. Options: a cell in the round tower's undercroft (a castle look change: A/B first) or `crime_actions.pick_cell` falling back to the county gaol. **User, 10-28: leave it for now** (do not re-ask; revisit only if they raise it or captives at a round keep come up in play).
- **[OI-2369]** **Which mint path writes LOCATED_IN without `home_id`** (137 castle staff on northwatchmoor at 'Keep [1]' and 'Valbay Keep'): not found; the `home-ids` runtime doctor heals it every boot meanwhile.
- **[OI-2370]** **Northwatchmoor's road network is fragmented**: 13 pieces, the player's seat a 10-place island, 12 fort-to-fort king's roads (blackwatergard 76), only 4 county inns (inns need roads). Possibly a world-gen defect, `poi_generator.py` ~2905-2960 and the county-road pass ~3451. Unexamined.
- **[OI-2371]** **Catch-up equivalence and the esteem flips**: `virtues._flip_once` keeps a once-per-day-per-pole memo in process memory (`_FLIPPED`, keyed on the game day). off_screen_probe now resets it between its daily and jump runs; whether a real N-day catch-up gets fewer esteem flips than N played days is unmeasured.
- **[OI-2372]** **A beard on a child**: an 11-year-old on northwatchmoor has `facial_hair: "short beard"`; `roll_facial_hair` is an adult style. Unverified whether every reader age-gates it.
- **[OI-2373]** `presence_seed.seed_structure_presence` re-runs the castle pass on every roster call while any soul is LOCATED_IN a keep but outside its rooms (cost, not correctness).

## KNIGHTS II (branch `worktree-knights-2`, with THE WORD merged in, 2026-10-27) — leftovers

Plan `~/.claude/plans/knights-2.md` (K1-K10 + both Argon fold sections + the 10-26 user rounds); build log `.claude/worktrees/knights-2/logs/knights2/progress.md` (deleted with the worktree - this list is the record).
- **[OI-2379]** **Hand-test** (automation cannot judge feel): the Military book's Knights leaf (no cap, the knights' wages, the Marshal's word per knight, duty words, lances), the Captain's sixth council seat and the watch link, a patrol met on the road (crossing card), the Marshal's suggestions in a talk with him, knighting a Dame under a faith that allows it, arrears departures and the paymaster's name, the skill curve in dossiers (most souls green, masters rare).
- **[OI-2380]** **Learning a knight's skill by watching drill** is NOT built: it needs a hook in `idle_engine` (the Word's file, mid-rewrite at the time). Battle and riding-with already teach it (K8).
- **[OI-2381]** **Full suite 10-27** (`--all --soak`, llama up, Knights II + the Word): every failure NEW to the two epics was fixed or proven pre-existing. The failures that ALSO fail on base `7134e2f9` were split with the user's OK: the **economy thread** owns purse, wants, econ_step, econ_w2, barn_sale, cogs, works_materials, contract, npc_loans (crash), ruler_ai M2/L6, policy "a season on", coin_conservation I4 (+ crash), toll_house, war_probe[5/5] soak; **the Knights II session** owns the rest (~56 probes - act, dark, door_law, voice_identity, vampire_*, wardrobe(_reach), room_preload, wild_map, council_probe `fiscal_matter`, walk_only, venue_life C1/T2, arm_of_law E2/E4/E4b/H3b, recognition, idle_snapshot "world too thin", vampire_balance "42 souls with a body", moot_court_turn, send_out, ...). Per-probe list: build log `suite_classified.txt`.
- **[OI-2383]** **Phantom checker gap**: `purse.balance(conn, purse.TITLE, tid)` binds three positionals (the third into `econ_st`) - pass B cannot see a wrong call shape that still binds; a real crash in `finance_military.month_step` hid this way (fixed e9fe756e).
- **[OI-2384]** **`castle-beds` branch** (Knights I) is still unmerged and needs the user's A/B look.

## KNIGHTS EPIC (branch `knights`, merged 2026-10-23) — leftovers

Plan: `~/.claude/plans/knights.md` (decisions D1-D4 + 10-23 rounds) and `knights-wave2-v2.md` (the wave-2 design, interfaces, file matrix, edge guards). Built by Gemini Argon / Flash and agy-Opus (UI), audited by the orchestrator with `~/.claude/skills/agy-exec/tools/phantom_check.py`, pyflakes and the probes.

- **[OI-2390]** **Hand-test first (no probe can judge these):** a knighting ceremony end to end - schedule it from a squire's parley Offers ("Dub a Knight..."), the vigil night in the chapel, walking into the Great Hall at the hour, the Matters 'dub' chip in the hall, the feast, the herald's cry; guests from other courts riding in the day before and home after; walking out of the hall before dubbing (it should wait, up to two hours); a lapsed ceremony's 'reschedule / let it go' matter.
- **[OI-2391]** **Offers need a known name:** no offer of any kind is shown for an unnamed placeholder soul whose name you have not learned (`offer_eligibility._is_nameless_soul`, the honest-stranger split). Ask his name first.
- **[OI-2392]** **Contracts answered by rules only:** fosterage, service, personal proposal, and letter-originated concubinage settle on the RULES answer; the model ('mind') answer is left as `# PROMPT:` hooks in `contracts.py` (`_ask_mind` returns False for non-betrothal kinds). Prompt text is the orchestrator's to write. (Partly fixed 2026-12-09: face-to-face concubinage now uses the parley `offer_concubine` chip + `reply_to_offer` `accept`/`decline`/`consider` with 1–3 day delayed resolution, `concubine_offer_probe`.)
- **[OI-2393]** **No withdrawing an offer** once made (by talk or letter): the backend has no withdraw verb; the composer says so.
- **[OI-2394]** **A letter offer and the letter itself travel separately:** an arrangement offered by letter rides as its own sealed instrument; the lord's written words are not judged by the recipient (pre-existing gap: judging a player-written letter has no backend).
- **[OI-2395]** **The Captain's watch** bends guard wages, sneak/hearing catch chances (`sneak_state`), the hue-and-cry pursuit (`crime_actions.hue_pursuit_check`) and sorties (`war_leaguer`). NOT wired: trespass challenges (`challenge.roll_challenge` ignores a modifier) and a hue-and-cry hop cap (none exists). A seat with no captain keeps a slightly looser watch (factor 1.15) by design.
- **[OI-2396]** **Knighting refusal reasons:** GET /api/offers lists only offers that are open, so the Military book's "Knight him..." cannot say why a squire is not eligible (rarely matters: the squires-of-age list is already filtered).
- **[OI-2397]** **Guests** are invited only from souls up to 28 days' ride; the lead time is 2 x the farthest guest's road + 1 day (courier there, answer back, the ride).
- **[OI-2398]** **Fealty from a free ruler** is decided by rules (relative strength, regard, his wars); the casus belli `cb_demand_fealty` is structural (border + strength ratio), not granted by a refusal.
- **[OI-2399]** **NPC courts** keep their quota knights and morning refills; only the player's titles run the roster (by design, plan P1).
- **[OI-2400]** **`castle-beds` branch (NOT merged - castle-look law), round 2 (11-05, after the user's A/B):** every bed head to a wall in rows (room_catalog THE BEDS STAND AGAINST THE WALLS), pallets in their own row, attendants' pallets on their own storey against a wall; the guest reserve (4 spare rooms free, the rest to the household by rank); a guest finding the keep full borrows the lowest-ranked lone resident's room; the visiting train bedded. Awaiting the user's second look (`game/test/out/castle-beds-ab2/`). Leftovers: the **enclosure** archetype has no guest chamber at all (its guests fall to lodge's pairing or a common bed) and hall_tower/palace have one spare each; a bed in a ROUND room stands against the inscribed rect, so it can read a little off the curved wall; a built keep's common rooms are re-furnished once from its cached plan (`bed_rows_v`) and lose the beds its walls cannot take (the sleepers keep the room, bar a guard room's, which are re-homed: `rehome_guard_overflow`). Round 3 (guard rooms keep their table and chair, fewer bunks where they must; no lone attendant's pallet in a room of bunks) awaits the user's look (`game/test/out/castle-beds-ab3/`). Round 4 (the day's rolled pallets stacked on a Roll Rack, one per common room or workroom with 2+ pallets; a room with no rack piles them in one neat stack) awaits the user's look (`game/test/out/castle-beds-ab4/`).
- **[OI-2401]** **Worthiness bar (the user's call):** a guard is 'worthy of knighthood' at martial band seasoned or better (`knights_make.is_worthy_guard`); on the bench world most of a seat's guards pass (12). 'Veteran' for guards (the captain at seasoned) would make raising a man rarer.

## BUG BATCH 10-21 EVENING (branch `bugs-1021-eve`, 2026-10-22) — leftovers

- **[OI-2405]** **Request: 'Skip to this day'** on the calendar's day order, opening the Span set to that day (report 20261021-224920). Not built.
- **[OI-2406]** **Overworld land clicks open the county's card** under the one entry rule (a double-click still descends) — one click longer than before; the user's call whether land clicks should descend directly.
- **[OI-2407]** **Not seen on screen:** the cards at a true UI scale 2 (1080p clamps 2 to 1.5) — hand-test at 5120x2160. (The parley Matters window, its book badge and an armed chip were seen at UI scale 1, 1.5 and 2 on 11-23.)
- **[OI-2408]** **Castle A/B (B6, 667df3ab):** the outer ward now springs from masonry; ~6 of 320 sweep castles take the free ring instead. The user must look at the before/after pairs before merge.
- **[OI-2409]** **Council edges not tested:** after a reload while the table sits without him, the rota could walk councillors out and the quorum wait would hold the business; a lord who watched from the hall and never rejoined is told 'the lord never came'. An occupied wait (a pastime) cut at the call ends the pastime as complete.
- **[OI-2410]** **Door play unreachable:** `door_engine.try_intercept` (the page's open-room play) is no longer called from `_stage_arrival` (barred rooms knock via `_begin_knock`); the pump keeps it for existing plays. Prune or re-home it.
- **[OI-2411]** **Waiters:** an open-room seeker waits at most twice (~2 hours) then gives up; 'keep waiting' is press=false on the first two asks.

## DEED REACTIONS P3 — contracts: the betrothal flow, appeals, the one-night matter (2026-10-21; `backend/db/contracts.py`, plan §7-8) — leftovers

- **[OI-2415]** **UI built (P6, 2026-10-21)**: Before You draws the match leaf (the pair, every party's standing, the
  sealed / lapsed state, (i) cards), the appeal and the night leaves; the letter composer's "Tell of a
  match…"; the Deeds window's "Awaiting your word" strip and row flag; the talk's telling carries no list of
  names (`matters._talk_choices`). Left: **a VOID / refused contract never reaches the docket** (`contracts.cards`
  shows open, sealed-untold and lapsed only) - the lord learns of a death or a refusal by letter (word.py law);
  the leaf can draw `void` if a later batch shows it. **The NPC's own line on the one-night chip** is still
  unwritten (no model line exists for it; the leaf shows none rather than a canned one).
- **[OI-2422]** **Judging a letter the player writes HIMSELF about a match** (plan §8: an enriched reader's model judges
  the actual words) has no backend: a letter carrying `contract_ids` tells its recipient by the rules
  (`contracts.on_letter`, channel 'letter'), whatever the lord wrote around it.
- **[OI-2425]** **The mind-lane hooks are WIRED** (reaction_lane kinds `proposal`, `contract_answer`, `appeal_answer`, `night`,
  registered at the foot of `contracts.py`): an ENRICHED soul's answer rides the lane, the row waits with a `mind`
  marker, a stale entry / lost queue (`_lane_backstop`, 5 days) / unreachable model strikes the rules answer. Left
  on rules: a proposer's OWN side consulted before his instrument exists (`consult_proposer`, no home for a
  waiting row); a told child under 12 (no act); no one-night/contract hook for AI-to-AI matches (no contract).
  The `match_reply` instrument letter the lord gets back (`matches._narrate_reply`, pre-P3, `dp._mint`
  narration=True + the model's covering line) is still fixed narration - the repo's instrument convention.
  Letters between NPC houses (`contracts._letter`: break / death) keep a fixed fact body: only the recipient's
  model reads it; the lord's are `word.send_word`.
- **[OI-2434]** **AI-to-AI matches carry no contract unless the lord is a party**: they still seal on arrival
  (`matches._arrive_offer`, "the world is the record"). A match an AI house makes for the LORD himself (or his
  child under 12 - he is then a guardian row) IS a contract: told by that ruler (under one roof, else a letter
  that carries it - `contracts._reach_player`, read -> `post_api.read_letter` -> `on_letter`), his row always
  awaited, answered only by him (`consent` / `appeal` on his docket - `contracts.answer_own`; drawn in P6).
- **[OI-2439]** **A dead arranging ruler VOIDS an unsealed contract** (`contracts._void_on_death`) - never handed to his
  heir (the heir did not propose it). Revisit if playtest wants the heir to inherit open matches.
- **[OI-2441]** **The lord cannot withdraw his own proposal at will** (only by relenting on an appeal); no `withdraw` verb.
- **[OI-2442]** **The appeal letter / reply roads are abstract** (`contracts._road`: courier days between where each soul is,
  none under one roof); a letter lost on the road (returned) frees its row, an envoy lost frees his.
- **[OI-2444]** **A bed between two unbound souls no longer makes lovers on the act** (`lovers.on_intimacy`: an intimate
  embrace makes nothing; a bed opens the one-night matter, only both yes binds - `lovers.bind`). Two NPCs settle
  when the night is over (`contracts.nights_daily`, after `NIGHT_SAME_MIN` with no bed). Tune by playtest.
- **[OI-2447]** **The appeal walk-up only reaches a lord in his own keep** (petitions.pass_): an appellant at another court
  waits on the docket.
- **[OI-2449]** **Dials are first guesses**: `contracts.DUE_DAYS` 90 (+ two road legs), `GRUDGE_OPINION` -20 / `GRUDGE_TRUST`
  -15, `CHANNEL_TERM` (+5 / 0 / -5 / -15), `JADED_OPINION` -15, `NIGHT_ANSWER_DAYS` 7, the NPC appeal odds.

---

## DEED REACTIONS P1 — the stance, the rules decider, the echo (2026-10-21, branch `deed-p0`; plan `~/.claude/plans/deed-reactions.md` §3-5, §10) — leftovers

- **[OI-2456]** **The world-gen past holds no stance.** `deed_batch` (the Annals) and the forge's own learners of a world-gen
  secret (its doers and dealt knowers - `deeds.write_entries`, ctx `backfill`) write `''` ("has taken no view");
  a world-gen deed LEARNED in play (confessed, pressed, told) takes a rules stance (`deeds.rule_stance`). A fresh world's
  souls therefore raise no past betrothal or birth in `known_lines` until something new is learned. No backfill
  (plan §3). If wanted, a one-off rules pass over KNOWS_DEED rows of play-relevant kinds would fill them.
- **[OI-2461]** **The echo reaches only souls under the subject's own fort** (`deeds._echo_into`, `_fort_now`): a village or
  town soul with no Fortification above them gets none. P4 (the word) is meant to carry the stance further.
- **[OI-2463]** **Beneficiary rules left out for want of data** (`deed_catalog.REACTIONS`): bribery → "whom it would shield"
  (`crime_actions.record_bribery` knows only the briber and the officer); brawl → the victim's rivals (the Span's
  brawl records no victim, only a partner). Add them when those mint sites name the soul.
- **[OI-2466]** **The office / rite weigher is barely reached live**: knighting, fosterage, apprenticeship, squire service and
  oath of fealty are Annals-only kinds today, and `office_granted` is not yet minted on appointment (the "later
  batches" list in the plan). The weigher is written and keyed; it waits for those mints.
- **[OI-2469]** **A betrothal's party move** (`deeds.PARTY_MOVE`, the subject's own regard of the ARRANGER by her stance) and
  the echo base (`ECHO_BASE` 20) are first guesses; tune by playtest.
- **[OI-2471]** **"The dead take no view" is checked against the deed's CAST only** (`deeds._dead_in_cast`, one read per deed):
  a dead soul handed to `learn` as a plain knower would still get a stance. Every knower list today is of the
  living (`kin_circle`, `household`, `spouses_of`); a new caller that is not must filter its own.
- **[OI-2474]** **No echo on crime and statecraft deeds** (`deeds._SCORED_SIDES`: sides 'wrong' / 'state') - `react` already
  moves the victim's circle by its own tie there; the echo runs for matches, slights, favours and rites only.

---

## DEED REACTIONS P2 — the mind lane (2026-10-21; `db/reaction_lane.py`; plan `~/.claude/plans/deed-reactions.md` §6) — leftovers

- **[OI-2481]** **The queue is in memory** (`reaction_lane._queue`, like `idle_engine._notes`): a reload loses it and the rules stance
  stands; a stale entry (3 game days; the witness 1) is dropped, the witness and the tryst fall to their RULES answer.
- **[OI-2483]** **The steward's skim is decided a MONTH AHEAD** (a sweep cannot wait on a model): month M's pass asks, month M+1 reads
  `reaction_lane.skim_choice`. The answer is also kept in `finance_state['skim_mind']` (survives a reload), and
  `finance_audit.ask_ahead` asks weekly for the NEXT account - but the very first account a steward is ever seen at
  has no snapshot to ask from and keeps the honesty roll. The pump's write of `skim_mind` is a plain load/save of
  finance_state and could be clobbered by a sweep that held an older copy (month_step copies it back from memory).
- **[OI-2488]** **A re-fired echo uses TODAY's positions**: `deeds.set_mind_stance` moves a receiver's echo by (new - old) computed now
  (the same fort rule); a receiver who had moved house since would show a zero difference though the old echo fired.
- **[OI-2490]** **go_to_them is skipped** for a soul outside the pump's keep (no roster / locations to hunt in) and says so in the log.
- **[OI-2491]** **The tryst for a LOVER who is the player**: `end_it` cuts the tie, mints `affair_ended` (the player is NOT taught it) and
  sends the facts by `word.send_word` with the soul as bearer; he learns it when she tells him. `carry_on` stamps no
  Adulterer (the adultery law does, at the next consummation). The pump runs only in a Fortification bubble, so while the
  lord is on the road or in an inn the mind lane is idle and its entries age toward stale.
- **[OI-2495]** **No HTTP scenario for the lane yet** (plan §10 P2 asked for probe + scenario): the lane is probed offline with a
  stubbed completion only; a live LLM smoke is still owed.
- **[OI-2497]** **'skim' and 'tryst' offer no/limited stances**: the verbatim system text asks for a stance; a skim shows no STANCES
  section (nothing to take a view on), a tryst offers the stances on the wedding.

---

## DRAMA ARCS - Stage C (colour past) leftovers (2026-10-20, branch worktree-drama-arcs; plan `~/.claude/plans/drama-arcs-and-secrets.md` v3)
- **[OI-2503]** **Known bastards from the one-night stands are DEFERRED**: Stage C mints no child soul post-insert; a one_night
  or courtship_ended never carries a child. The NPC-bastard roll belongs to Stage S (in memory, before enrichment).
- **[OI-2507]** **A rival or friend bond with a child gets no origin deed** when the pair share no year in which both were old
  enough (friend 5, rival 14): nothing true can be dated.
- **[OI-2511]** Arc and romance deeds are dealt only when a world is coloured (`annals_v`): an already-coloured world keeps
  its record as it was (reroll to see them).

## DRAMA ARCS - Stage S (secret past, `db/past_dealer.py`) leftovers (2026-10-20, same branch)
- **[OI-2517]** **A thin soul's dealt past is lost on its later on-demand enrichment**: main.py `_ondemand_write` rewrites the
  whole list from one fresh secret plus `secret_store.preserved` (Secret Child only), so a past adultery or crime
  entry staged on a TIER_APPROACH soul loses its words (and a crime deed with no other holder is deleted). The
  thin-soul enrichment hook (v3 build order step 3) must read the soul's deeds first.
- **[OI-2521]** **Traitor and Spy deal no deed**: no existing kind means what they mean (no invented kinds, Argon finding 7).
- **[OI-2522]** **A Murderer / Kinslayer with no gen-dead soul to have killed deals nothing** (today's free secret stands).
- **[OI-2523]** **Stamped wedding days can move after the dealer**: marriage years are reckoned in memory from
  `life_facts.wedding_day` over the first shared child; a child a realm doctor adds to an existing couple before
  `stamp_weddings` would shift that couple's stamped day from the one the dealer used.

## DRAMA ARCS - round 7 (no lone two-way trait; the wizard lover anchored to the lord) leftovers
- **[OI-2528]** **The forge's lone two-way deeds get no rolled knowers**: `past_dealer.settle_lone_two_way` runs after the
  Annals (so Stage C is untouched), and the Annals' colour pass is what rolls knowers at the forge. A thin soul
  gets them when written in play (`_ondemand_write` -> `roll_secret_knowers`); an eager court soul made a new
  partner by this pass does not. Its sheet prose was written before the pass, too: it holds the new trait and a
  plain narrated entry, but its personality text never mentions it.
- **[OI-2533]** **The thin-townsperson fallback never fired in 8 offline forges** (96 past deeds, all with a sheeted soul of
  the county: servants, rulers and their kin); it is proven only by the forced check
  (`logs/deed_audit/lone_two_way_check.py`). If the user wants commoners in these stories, rank thin first or
  mix them in.
- **[OI-2537]** **In-play mints born after ~1050 lose a two-way trait**: every forge deed is dated before 1066-01-01
  (`deeds.gen_deed_minute` caps years at 1065), so a soul under 16 then has no year to deal and the trait drops.
- **[OI-2539]** **Without the model, the wizard lover's affair has no deed of its own**: the lover's `secret_partner` is the
  lord and enrichment writes the Adulterer deed (one id on both sides via `law_lover`); in a forge without the
  model the lover's child's conceiving night is the only deed between them.
- **[OI-2542]** **A whole-list rewrite in play drops a thin soul's other narrated entries** (pre-existing): `_ondemand_write`
  writes the chosen secret + Secret Child only, so a second dealt past deed keeps its deed and roles but loses
  that soul's sentence.

## DRAMA ARCS - rounds 5 + 6 (Against Nature rate/partners; the adultery law over the live passes) leftovers
- **[OI-2547]** **Married lords lose fate's forge lover**: assign_player_bonds, the servant lover and the organic pass now
  skip a married lord unless both hold Adulterer; only the wizard's asked-for lover (lover's child) is kept
  and makes both Adulterers. Watch whether courts feel loveless.

---

## ESTEEM FLAGS — envy and admiration by deeds (2026-10-20, MERGED aff06f7d; plan `docs/esteem_flags_plan.md`) — leftovers
- **[OI-2559]** **Schemes are not deeds yet**: a feud's insults and sabotage are EventNode beats, so no witness
  judges them; envy can drive a scheme but nobody's esteem answers it. The next epic.
- **[OI-2565]** A secret confessed in a parley bridges to its deed `via="told"` (half weight) even when the
  speaker confesses their own (`reckoning._apply_learned` -> `familiarity._bridge_secret`); a
  world-gen secret's deed is `concealment` (Honest only) - the hidden-trait hook carries the rest.
- **[OI-2568]** **Trait likeness may now read too strong**: with four traits a soul, pairs sharing or clashing on
  two traits went 2.9% -> 9.1% (+-24 opinion at first meeting, `evaluate_trait_synergy` +-12). If the
  court feels quick to judge, trim it toward +-9.
- **[OI-2571]** The war cohort was re-baselined (median 125 -> 183 d, ~1 in 5 now a white peace) on the new
  trait/value draws - watch whether wars feel too long in play.
- **[OI-2573]** The wizard's appearance greying now mirrors `physique._strands_partner` (a Strong lord cannot pick
  gaunt flesh); eyeball the greyed picks in the character creator.

## HERALDRY — seals and shields (2026-10-19, branch `worktree-heraldry`, NOT merged; plan `~/.claude/plans/heraldry.md`)
Built: every noble and titled soul has a house (`db/houses.py`), every house and title has arms
(`db/heraldry.py`, `db/heraldry_store.py`), `/api/arms`, the letter seal's `sender_arms`, and the
renderer (`game/src/ui/heraldry/`). Bench: the "Heraldry Bench" artifact (notes in its db `notes`).
- **[OI-2586]** **An unsigned letter is still filed under its writer's thread** (`build_letters_book`), so the
  thread itself names him - older than heraldry; the seal and signature no longer add to it.
- **[OI-2590]** **Gentry have no arms**: household knights and ladies-in-waiting are deliberately houseless (their
  "of <keep>" is not the lord's house); they keep the initial disc. Arms of their own would need a
  gentry house to be drawn for them.
- **[OI-2593]** **A wife's shield**: world-gen spouses took the husband's dynasty, in-play brides keep their birth
  house, so a family tree mixes the two. Impalement (her father's arms beside her husband's) is the
  historical answer; deferred with the other differencing (heir's label, bastard's bordure).
- **[OI-2596]** **The player designs his own arms** (a wizard step): deferred by the user, 10-19.
- **[OI-2597]** **A house founded mid-day** (a title granted, a succession) and a newly proclaimed empire get their
  arms at the next midnight pass; until then the face keeps its disc.
- **[OI-2602]** `main.py` `_dynasty_of` / `_house_of` (~3232, ~4317) still slice a house off the NAME
  (`parts[2:]`), wrong for two-word names; they could read `Character.dynasty` now.

## THE PAST AS DEEDS — built 2026-10-19 (branch `worktree-past-deeds`; plan `~/.claude/plans/past-as-deeds.md` v3) — leftovers

Built: `deed_catalog.py` + `deed_kinds_new.py` (one spec per kind, 44 new kinds), the Annals
(`annals.py`, `deed_batch.py`: every soul's skeleton at the forge, class-appropriate colour on
enrichment, explain-the-roll, rolled secret knowers), live minting at the seams (`life_deeds.py`),
witnesses of ongoing secrets (`Deed.part_of`, pieced, complicity, the lord's six choices), the record
renderer (`deed_record.py`) feeding edge memories, first memories, the dialogue's present souls, the
intro pages and the dossier, the recall ranker (`recall.py`). WORLD_REVISION 12 (`annals`; old worlds
get the skeleton only). Left undone:
- **[OI-2615]** **Live gatherings** — playable hunts, feasts and tournaments (user: a later epic, with tournaments).
- **[OI-2616]** **The shared record in the dialogue prompt is pre-play only** (`main.get_known_facts_about_others`,
  `origins=("annals","worldgen")`, KV-cache law): a wedding minted in play is not in "What the record
  holds of you and them"; it reaches talk only through the dossier and, if shameful, `known_lines`.
- **[OI-2619]** **Lived vs heard**: `deeds.known_lines` does not skip a deed the soul already holds a memory of (plan 4f).
- **[OI-2620]** **Scene memory → deed** (R26): `generate_single_character_memory` writes `deed_id ''`; tracking
  `sess.witnessed_deeds` and stamping the scene's most severe deed is not built.
- **[OI-2622]** **Topic recall**: the dialogue's summoned lane is still exact 4+-letter word overlap
  (`main.py` ~6480); catalogue `words` stems are unused there (R29 prefix match).
- **[OI-2624]** **Hidden TRAITS** still use the crc32 gate (`familiarity.gate_knows_hidden`); secrets moved to KNOWS_DEED.
  Prompt and dossier both use the hash, so they agree.
- **[OI-2626]** **KNOWS_NAME is seeded at first boot, after the forge**: `deed_record` names a soul's own family and
  principal co-parties regardless; other first-memory prompts still see non-family as strangers.
- **[OI-2628]** **Forge cost**: eager souls' memories are a separate `memory_gen` call after the Annals (the merged
  whole-soul call asks for none now); the live smoke forge took ~190 s.
- **[OI-2630]** **The Chronicle book** is still its own store (`span_state`), not a view over deeds.

## Station follows the title — built 2026-10-19 (branch `worktree-station-title`; plan `~/.claude/plans/station-follows-title.md` v2) — leftovers

Built: whether a soul RULES is read from HOLDS_TITLE (`lieges.top_tiers_of` / `is_ruler`; dress, schedule,
chips, lord of the keep, council candidacy, prompt sheet); a dead lord's council passes to his top title's
heir or is released, his page passes or is freed (`council_engine.on_lord_gone`, `household_roles.
pass_attendants`, post-commit in `death_engine`); a lord deposed of every title keeps no council
(`titles.on_transferred`); old saves repaired once at boot (`death_engine.repair_lost_households`); the
realm-top door (`lieges.realm_top_title` / `realm_top_holder`; the geld, tolls, officer graph); the steward's
roof check; an invested siege pinned. The user's rule (2026-10-19): **an empty council seat stays empty until it
is filled** — an NPC ruler's at once, the PLAYER's never behind his back (the 30-day grace is retired). A
dismissed officer who keeps a lesser court office keeps `council_of` BY DESIGN (he still holds an office there).
Left undone:
- **[OI-2644]** **`station_role` callers with no connection in scope still read the stale role**: `main._station_word`
  (~5375; callers main ~7937, ~8804, `parley_turn` ~657), `main._associate_entry` (~13559),
  `council_session._station` (258), `idle_engine` earshot labels (~4525, the query returns no ids),
  `memory_gen._station_of` (204), `portrait.compose` (1341, 1496; it prefers `titles[0]`, so only a landless
  soul's caption can show "Duke"), `population_engine` 2785 / 2996 (world-gen? unverified). A deposed duke may
  still be named "the duke" in those lines.
- **[OI-2650]** **An empty crown seat**: with no living holder of the realm top the geld is assessed with no letter, and a
  market licence is granted unasked (nobody to refuse it).
- **[OI-2652]** **A held officer whose lord died with no heir** is released and ransoms only through the war fallback
  (`dungeon._liege_of`).
- **[OI-2654]** **The heir's council comes from his TOP title only**: when titles split between heirs, the lesser heirs get
  no officers (an NPC's `ensure_council` mints them at once).
- **[OI-2656]** **Stray `LIMIT 1` without `ORDER BY` / no alive check** found on the way, not touched: `drama_actions` 633,
  `drama_engine` 2365, `household_generator` 2964 / 3028, `portrait` 1679 / 1688, `statecraft_api` 486,
  `trade_api` 65, `finance_policy` 458, `justice_engine` 1405 (no alive check); `generate_rulers` 129 (gen).
- **[OI-2661]** **`bulk_reads` `ctx.titled`** has no alive check (harmless: the dead are not scheduled).

## The council sits without you — leftovers (merged 39b240c1, branch `council-absent`; plan `logs/bugs-1021/council_absent_plan.md` v2)

- **[OI-2666]** **Free questions are not advised on** (a free question left on the floor, the dawn's unstructured trouble): there is nothing to seal; dropped with a log line.
- **[OI-2667]** **The closed hall and the listeners were NOT exercised live** (no soul sought the hall in the smoke's 3-minute windows); `council_door_probe` covers them offline. Listener nature trio is Schemer / Paranoid / Deceitful (+ Spymaster, + a stake in the item); Ambitious / Jealous left out to keep them rare.
- **[OI-2668]** **The formal prompt's chair section** still says "Defer to your lord… he may take the matter from you" while the lord is away — not changed.
- **[OI-2669]** **Each item drew 2 debate lines in the live smoke** (2–4 by design); ~75–90 s real per item at one beat a pump.
- **[OI-2670]** **A seated councillor walking to the hall is not "busy"** (only those standing in it), so the smoke saw a `be_intimate` offer between two councillors on their way.

## Bug inbox 2026-10-21 overnight — leftovers (merged 2d7ffd41, branch `bugs-1021`)

- **[OI-2675]** **Room-entry shaking**: the general shake was the per-frame separation push (fixed 2d7ffd41); the
  frightened souls' thrash was the separation reading the mood tremble off the drawn root (fixed f6b56029).
  Awaiting hand-test. Not done: Argon's other suspect, the mover avoidance pushing an anchor off a short
  walk's goal (wisps.ts, ~0.15 m of the goal).
- **[OI-2679]** **interiorNav `refineLeg` can still route through a wall when no door waypoints are given**: when A*
  fails, `nearestWalkable` clamps the out-of-room start into the target room's grid, and the midpoint room
  pick is wrong for L-shaped rooms (Argon diff review). NPC cross-room walks now carry door waypoints, so this
  is the residual case; a stricter "both ends in the room or a doorway" rule was NOT taken, since it could
  strand the PLAYER's own walks.
- **[OI-2684]** **Canned "my lord" lines aimed at a female player** remain in main.py (bedroom-intrusion reaction, the
  approach nudge fallback, follow refusals, the forced-parley reaction). Use `valet_engine._honorific`.
- **[OI-2686]** **A walk-up with no opener at all** (writer failed) still leaves the soul mute: the client shows nothing.

## Bug inbox 2026-10-20 — leftovers (branch `worktree-bug-inbox-1020`)

- **[OI-2696]** **The lord has no deed-dealt memories at world-gen** (user's call, asked 10-20). `memory_gen` deals NPCs long-term memories from their own deeds (stamped `deed_id`, dated by the deed); the lord gets only `edge_history` standings from `edge_memory_engine`, so his opening Journal holds no dated events and the Deeds window's "Your memory of it" is empty for him until play. Fix would run the lord through the existing memory pass (one more LLM call at forge).
- **[OI-2697]** **Deed lines mix voices**: the lord's own wrongs read in the first person ("I took coin…", his INVOLVED_IN words) beside "You saw…" / "You were told…" in the same Deeds list. Existing render convention; decide one voice for the window.
- **[OI-2699]** **The Court window** (user request 10-20): "should list all the gentlefolk in the castle at the very least, organised nicer than a pure list"; it overlaps the Council and People I Know. Design question, not built.
- **[OI-2700]** **`/api/player/whereabouts/{cid}` cross-interior Go To** relies on `__sovereignShowRoom` being registered once the awaited `goto` resolves; untested in play.

## Bug inbox 2026-10-19 — deferred (branch `worktree-bugs-1019`)
- **[OI-2706]** **Figures shake hard on entering a room** (user: "the client catching up with the server, or an animation playing very fast"). A runtime question: MEASURE it (log per-figure position deltas and animation rates for the first seconds after a room load) before changing anything.
- **[OI-2707]** **Sight across open air is code-reasoned, not data-proven**: the courtyard seen from a room off it now shows up to 24 souls (8 for an indoor room) and rooms across the yard (2 hops through open air). Hand-test: count the yard from inside it and from the Inner Gate in the same minute.

## CASTLE FURNITURE: THE FOOTPRINT LAW — leftovers (2026-10-18, branch `worktree-place-backend`)

- **[OI-2711]** **Partition faces (2026-10-19, `worktree-desk-flush`):** `room_catalog.WALL_CLEAR` assumes every
  partition's face stands BASE_INNER (0.17) in, but the client draws it at WALL_THICKNESS / 2 (0.11):
  everything laid against a partition stands ~7 cm off it. The client now draws BACKED pieces (desk,
  shelf, cupboard, dresser) back flush (`InteriorTier.flushToWall`); beds, chests and the rest still
  keep the gap, and the backend's own placement (what `fits` tests) is unchanged.
  A piece laid to a CORNER STUB's line (a thick wall's end proud of the thin partition behind,
  `worktree-desk-flush-2`) slides clear of the stub and goes back up to `KINK_REACH` (0.6) to the
  real wall - the backend laid it ~0.5 m off that wall, which is the same face mismatch.

Backend placement is now footprint-based (`room_catalog.Fitter`, `castle_plan._door_keepouts_by_room`,
`castle_plan.fit_sleepers`); `test_castle_plan.py` fails on any piece in a doorway, outside its room,
overlapping, or shed > 1.5 m from its group. Left undone:
- **[OI-2723]** **Rooms under `strips.role_min` are not grown everywhere** (a diagnostic in `test_castle_plan.py`, 223
  of the 250-plan sweep): dorms in ranges 4.2-4.5 m deep (multi_ward, enclosure, double_court, manor),
  manor family chambers (band depth ~3.5 m), tower councils whose front strip is under 4.9 m deep. Only
  `arch_tower`, `arch_enclosure` and the legacy `_solve_tower` grow the council. The furnishing's smaller
  set and `fit_sleepers` (overflow sleepers to a free bed, then straw pallets in the servants' hall or
  great hall — 1,308 sleepers over the sweep) cover them; growing the dorms is the honest fix.
- **[OI-2729]** **Pieces a crowded room now drops** (named in each room's `[castle_plan] ... nowhere clear for` line):
  short wall-walk stubs' braziers/banners (a torch bracket keeps them lit), gaol-passage stool and bucket
  (as before), some study desks, one chapel pew row, a few
  kitchens' counter or cook's table (3.6 m kitchens with 4-5 doors).
- **[OI-2733]** **Existing worlds keep their castles** (B4 cancelled: no PLAN_VERSION / WORLD_REVISION bump; a
  re-emit loses owned chambers, valet pallets, prisoners' cells and poses — Argon blocker 5). A cached
  plan with no `sleepers_fit` stamp is fitted and re-saved once by `load_cached_plan`, so a keep not yet
  materialized and every serve-time reader (the windows) see the same fitted plan. A keep ALREADY
  materialized keeps its Kuzu furniture and SLEEPS_AT rows, which predate the footprint law; its windows
  are computed from the new furnisher's pass, so they can disagree with its old furniture.

## Matters epic (2026-10-17/18, branch `worktree-matters-plan`; plan `plans/matters.md`) — leftovers

Built: the docket (`db/matters.py`, a VIEW over every source; `/api/matters`), Before You (B, `ui/MattersPanel.ts`), the agenda replacing the proposal slot, the council hearing it (pop on settle, the absent table applying only what the lord tabled), the SUPPORTS retrofit (`deeds.GLAD_RULES`, the heir as a motive role, the oath rail's friend test), the talk's matter chips, petitions (`db/petitions.py`), and the sources sanctuary / reported deeds / feuds / the succession clause.

- **[OI-2757]** **Debt petitions' respite does nothing to the debt**: OWES_DEBT has no due day (`pence, case_id, kind, opened_day`) and `justice_engine._service_debts` collects monthly regardless; a granted debt petition moves regard and rests the soul, nothing else. Advancement and officer petitions move regard only (no household post is given, the officer's goal is not acted on).
- **[OI-2758]** **The instigator** (the one who commissioned a deed, culpable as accessory) is not built - `GLAD_RULES` takes another rule name for it when the plots-against-the-lord epic comes.
- **[OI-2759]** **The absent table hears at most 4 agenda items a sitting** (`matters.ABSENT_ITEMS_PER_SITTING`); the rest carry over, the account says how many.
- **[OI-2760]** **Overruling the table now costs the seat the matter belongs to** (`council_division.MOTION_SEAT`): `dismiss_officer` and `prisoner_fate` cost the CHANCELLOR's regard (they cost the steward's before).
- **[OI-2761]** **Ad-hoc sittings** (no EventNode) fall back to the register's matter on a walk-out, which convene overwrote with the agenda's first item; and after the chair finds the dawn matter answered, the strip can show that settled matter as the topic until the next question (cosmetic).
- **[OI-2763]** **Calendar deadlines** are not yet linked to their docket matters (the `sovereign:open-matters` event exists; calendar_view has no matter id to send).
- **[OI-2764]** **justice_engine's private helpers** are still called by `finance_sweep.release_sentence` and `matters` (`_let_out_of_cell`, `_release_word`, `_save_case_detail`); public wrappers `release_from_gaol` / `save_case_detail` exist - switch the callers.
- **[OI-2765]** **The feud and sanctuary adapters scan unindexed** (EventNode / Character); 105 ms for the whole cheap docket on the probe world, never measured on a decade-old world. The pulse builds the docket once per game hour per epoch.
- **[OI-2766]** `/api/drama/act` and `BackendAPI.dramaAct` are orphaned since the action-surfaces epic (unreachable `HUDBar.renderWar` deleted in Epic W1).
- **[OI-2767]** **Not built, out of the epic's scope**: a loan Withhold (the docket's loan matter is where it will live), geld refusal with teeth, vassals resisting a crown geld, licence requests reaching a player liege, the duchy charter / Empire through the council.

## A count's liege answers to a king (2026-10-18, branch `worktree-liege-kingdom`) — leftovers

New Count-start worlds now put the liege's duchy (`title_liege`) under the map kingdom that holds it, by its map name (it was a fixed "Duchy of Valerius" with no king in every world; the Duke start's "Kingdom of Valerius" too). That king keeps the realm faith; kings no longer share a keep with one of their own dukes (`generate_rulers._seat_for`); one war summons is owed at a time (`war_engine._send_summons`). Existing worlds were NOT repaired (user's call): Netherbyholt and every older Count world still has a kingless liege.

- **[OI-2773]** **Anyone's liege is now derived** (`db/lieges.py`, plan `plans/lieges.md`); the stamped `'Liege'` role is no longer read as "the player's liege". Old worlds keep the stamped role as inert legacy data (no migration, by the user's call); ruler-marker sets still accept it so their gen liege stays a ruler.
- **[OI-2774]** **The king is not HAS_MET** for a count (`station_meetings.targets` meets `up[0]` only). By design for now: known by name through the realm survey, listed as liege in the realms list and the Rulers window, met only if the player goes to him.
- **[OI-2775]** **A second summons is dropped, not queued**: while one war's summons to the player is still OPEN (unanswered, muster not closed), a second war that touches his realm (his duke's AND his king's) sends none and does not ask later; once the first is answered or closed, the next war may call him. `summons_state` shows the open one first; holding several open at once would mean a list there and in `player_answer`.
- **[OI-2776]** **A realm's war seat follows its holder** (`manpower.realm_seat_counties`), recomputed every march day. An INVESTED siege is now pinned (`war_engine.order_dest`, 2026-10-19), so a king's death no longer lifts it; a host still marching (no leaguer yet) re-targets to the heir's seat.
- **[OI-2777]** **The count's king keeps the realm faith, his seat county keeps its land's** (painted before rulers are seated): his keep's church and household may follow another faith. Same shape as the Duke start's king has always had.

## Open Country L2 (S0-S3) + weather — MERGED 4dcc85d5 (2026-10-18; plan `~/.claude/plans/open-country-l2.md`) — leftovers
- **[OI-2780]** S3b MERGED (kiln, outpost, hideout, windmill, watermill, monastery, farmstead). Not seen on the bench: the mill
  wheel (always behind the mill; may sink into the bank by the wall - the race bed is barely dug within 1 m of the
  footprint), the smoke columns' last change, the warm clamp in snow, the barn doors, the hideout's fire pit and gate
  leaves. Looks weak: the hideout's track cut shows a bare pinkish earth wall; the farmstead barn is a tall narrow
  box; the windmill's sails face the wind, often away from the approach; stakes read flat at a distance; gorse and
  bramble humps read faceted up close; the overshot launder reads as an aqueduct.
- **[OI-2786]** Mountainside still reads as rolling green hills, not a mountain: the "mountains" silhouettes are pale spikes, the
  rise behind the place too gentle, little snow from the road. A server + renderer round.
- **[OI-2788]** Cave Entrance rock still reads as a rounded lump.
- **[OI-2789]** Bench never saw: the S3 look's last tweaks (rubble core, wall-head tussocks, bramble colour, cairns, woodpile),
  Plains dene/ridge, Hills valley/crest, the ravine; the cove's rope rail close up; winter on the real high places.
- **[OI-2791]** No lanterns on jetties/ferry at night; the river-crossing ("Crossing") point not built; hedges have no bank.
- **[OI-2792]** Old places' props are re-placed from their stored positions (standing stones to a ring, ruin walls to spills).
- **[OI-2793]** Playtest owed (automation can't): walking the jetty/raft/walkway, the cove path into the cave, the barrow kerb
  gaps, the tower door, stepping onto low wall courses, the stilt hut's walkway and door.
- **[OI-2795]** Weather: NPC talk lines about the weather deliberately not written yet (prompt work, after the user's look).
- **[OI-2796]** lover_child_probe "SERVANT: the lover's child asked for is born" failed once in the full suite under load and
  passed alone twice (213/213 on worldtick-clock, 212/212 on oc-s1): flaky under parallel load.

## Playtest switches + dismissal / self-word return fixes (2026-10-17)

- **[OI-2801]** **The scene queue replaced the playtest deferral switch** (2026-10-17, branch `scene-queue`, plans/scene-queue.md): `idle_engine.DEFER_BUSY_SCENES` now means QUEUE (True, the default; False = the moment is lost as a brood, today's old switch-off). A talk / meet / flirt / proposition / seek-found chosen while the keep holds a scene is filed in `_note(cid)["pending_scene"]` and opens, unchanged and with NO model call, on the pulse the slot frees (`_drain_scene_queue`). `move_engine`'s abstract placement pass (on a player move) does NOT know waiters and will move one (the drain copes: she then hunts her target). `order_engine.CAP_SELF_ORDERS` is still OFF for the playtest (no keep-wide cap on souls away on their own word; only `DAILY_SELF_MIN` and `ATTENDANT_MAX_DWELL` restrain it) - decide after play: keep, restore, or delete the dead branch.
- **[OI-2803]** **Not touched**: the PLAYER's own typed command path (`parley_turn.py` ~3927, `_kind = "avoid" if leave`) still reads a `leave` + named place as "avoid that place"; it is tangled with the valet wait-state, so left alone. If the player says "leave, go to X" and sees the soul come back, that is the site.

## Trailer — Argon's first draft PARKED on branch `trailer-draft` (2026-10-17)

- **[OI-2807]** Gemini Argon built an in-engine `TrailerDirector` (6 acts, ~2m30s) plus a Playwright 1080p capture spec; the user judged the result unusable. Parked whole on `trailer-draft` (one commit on 76a4999), removed from `worldtick-clock`, rendered output deleted.
- **[OI-2808]** **Worth reusing**: the per-act world preparation (`prepareAct`: finds a keep, fort, county, talk partner, captive, war field), `animateRig` camera moves and `cinematicCamera` use, dip transitions, and the capture spec's segment-per-act recording.
- **[OI-2809]** **Strip before reusing**: the "Watch Trailer" start-screen button and the `?trailer=1` boot route in `main.ts` — a trailer is a dev/capture tool, not a player menu entry. A future attempt is UI/look work: Opus, with A/B stills shown to the user before any capture.

---

## The Span — the Intent, Turning and Chronicle books + household pursuits (2026-10-15; `game/src/ui/span/`, `backend/db/span_*.py`, `plans/the-span.md`) — leftovers

- **[OI-2821]** **No light theme**: the folio CSS has one palette (`--fo-*`); the book uses only those tokens.
- **[OI-2822]** **Narrow windows**: checked at 900x720 (the two-page spread holds); nothing narrower is laid out.
- **[OI-2823]** **Unread Chronicle** after a crash between the last step and the book is tracked client-side
  (`localStorage['sovereign.span.seen']`, the history's newest id); a new browser profile offers the
  newest kept Chronicle once.
- **[OI-2826]** **Game over mid-span** is not caught by the book (`/api/span/step` carries no `game_over`); the
  HUD's own detector still fires on its next refresh.

## Realm statecraft WAVE 3 — marriages, alliances, the ruler AI (2026-10-15; plan 3.1–3.4 + the Argon reviews) — leftovers

**The wave-3 suite (10-15, llama up, --all --soak)**: 260/263 (`home_probe` H1b fixed in `aef3561`; `wild_menu_probe` fixed by `auto_checkpoint=False` in `kuzu_stmt_cache.py` + Law #10 string columns in `7150353`, now **93/93 PASS**). `lifecycle_probe` timed out at 2400 s under the eight-way suite (as at the wave-2 gate); its solo re-time was killed by the machine running low on memory - STILL UNTIMED.

**Measured at the gate**: the finance+war decade with the ruler AI (the harness reopening every 30 days, see the crash above): 25 wars, 2.50/yr, mean 168.7 days (median 113; baseline 161), 0 negative treasuries at any stride, the AI month max 0.169 s (mean 0.025). AI works started per year: 71/56/45/27/15/6/6/3/2/2 (233; armoury 44, barracks 44, muster yard 46, stables 42, walls 39, mill 16, mine 2).

**Leftovers and decisions to confirm:**
- **[OI-2836]** **Decisions made in the build (veto any)**: ~~children are promised only to children (gap ≤ 6 when either is a minor)~~ VETOED 2026-10-19: CK3 rules, a match may be arranged at any age gap, the wedding waits for ADULT_AGE (a babe under INFANT_AGE is still not promised); same faith is still required to marry (the existing `can_marry` rule); no one is family until the wedding (a promise opens no inner circle, coffers or kin words); an ally sends half of his realm's banners (his vassals' too) and terms bind the two leaders only; an unanswered call lapses after 45 days (regard falls, the pact stands); declaring on an ally ends the pact (the AI may still do it); a ruler at war starts no works; the war-chest floor makes poorer AI rulers tax harsh more often.
- **[OI-2838]** **"His steward is building" fades by year ~6** (every affordable work is done; end focus: arming 48, treasury 61): a "keeps the works" word may be wanted.
- **[OI-2840]** **The ally's levy and knights are not token souls** in the host (`_levy_for` runs only for the leader's contributions); the lord as ally gets no armed vignette at the front (`war_field.arm_battle` gates on `_player_belligerent`); a lord who is a vassal inside an ally's realm is not called; a conflicted or gated call to the lord is voided silently (no letter says why).
- **[OI-2843]** **Three long wars (400–556 days)** in the decade were defender wins after a hunger fall of the goal — a war-engine oddity, not wave 3.
- **[OI-2844]** **AI-vs-AI priced peace** is built behind `SOVEREIGN_AI_PRICED_PEACE` (off) and never measured on a decade.
- **[OI-2845]** **A county the player conquers mid-build still gets the AI's paid-for work**; a withdrawn AI attacker drifts to a fatigue white peace.
- **[OI-2846]** **The covering line** (`db/instrument_cover.py`) is skipped when the ambient slot is busy (no retry) and lost on a restart before it lands — silence, by design.
- **[OI-2847]** **Market charters** are never AI-built (no NPC licence path); NPC rulers raise no retinue, drill or companies (wave 3 v1).
- **[OI-2848]** **UI not screenshotted**: the Offer-alliance form itself, the letter reader with a live match offer, a callable ally in the call form, a promised child of the lord's own house.

## Realm statecraft WAVE 2 — the orchestrator's gate notes (2026-10-14; read with the W2-B..W2-H sections below)

- **[OI-2852]** **The full suite ran once (256/258 green, llama up)** at fe234fb. The two failures:
  - `probe_finances` G: a restore gap, now fixed and measured (daily == jump over the whole database).
  - `lifecycle_probe` (the 20-year soak): timed out at 2400 s under the parallel suite. The wave's daily hooks cost tens of ms a game day: the met-by-station check was 19, now 11 ms. Over 7,300 days that is minutes, not the gap alone.
  - It was NOT re-run to completion (the user stopped the long runs, 10-14). Re-time it ALONE on the next `--soak`, and record its peak memory: ~13 GB was seen mid-run, with no earlier figure to compare.
- **[OI-2856]** **Silent seams (prompts still to write)**:
  - a resident envoy's monthly news by courier (`diplomacy.envoy_news` returns None, and nothing calls it yet);
  - the peace offer's covering line (wave 1).
- **[OI-2859]** **The concubine reaction prompt** (`dungeon_voice.CONCUBINE_REACT_STATIC`) was live-tested 10-14: sensible verdicts, in-character lines. The model reaches for "silk" in most lines; watch it in play before steering it.
- **[OI-2860]** **Worldgen doubles some realm styles in `TitleNode.name`** ("Kingdom of Kingdom of Bayness"). `rulers_api` and the client's `cleanStyle` paper over it; the fix is in worldgen plus a doctor.
- **[OI-2862]** **Mission odds** show for the first 12 targets of each kind only (`BOOK_ODDS`).
- **[OI-2863]** **The multi-ward castle's cell block** sits in the middle of the barracks floor (look polish).

## Realm statecraft W2-H — hire and fire the council (2026-10-14; plan 2.5) — leftovers

Code: `db/council_engine.py` (`appoint_candidates`, `appoint`, `dismiss_officer` — the one door the
council motion `finance_sweep._dismiss_officer` also uses — and the grace in the finance state's
`council.grace` block, read by `ensure_council`), the `officer_dismissed` statecraft deed
(`deeds.KINDS`, staked by `council_engine.dismissal_stake`), `statecraft_api.py` acts
`appoint_candidates` / `appoint` / `dismiss`, `CouncilPanel.ts` (Appoint… / Dismiss chips, the
list, the empty seat). Probe: `council_hire_probe`. Bench: the `council` state shoots
`council-hire-candidates` and `council-hire-empty`.

- **[OI-2876]** **Candidates are the souls UNDER HIS ROOF** (and his sitting councillors wherever they are): kin
  riding with the lord, or away on a visit, are not offered until they are home.

## Realm statecraft W2-G — the Rulers, Council and Prisoners windows (2026-10-14; plan 2.3/2.4) — leftovers

Code: `game/src/ui/folioWindow.ts` (the shared two-page book, Escape topmost-first),
`RulersPanel.ts` (R, the Realms tab, a political map click), `CouncilPanel.ts` (N, the Council
tab; the liege card lives here now), `PrisonersPanel.ts` (from the Military book, the Council
window, the war card), `instrumentComposer.ts` (the Letters window's instrument tab), the dossier's
Skills row (`CharacterCard.ts`), `OverworldTier.ts` (the map click), styles at the end of
`style/folio.css`. Bench states `rulers`, `council`, `prisoners` (`game/tools/look_bench.mjs`).

- **[OI-2893]** **Not built**: the plan's "a Ruler link on every realm hover label" (2.3) — the map click is
  the door for now.
- **[OI-2899]** **The Playwright probes `hud-probe` / `portrait-probe` were updated to the windows but not run**
  (PROBE=1 probes against a live game).

## Realm statecraft W2-F — missions both ways (2026-10-14; plan 2.2, Argon F5-F7) — leftovers

Code: `backend/db/officer_missions.py` (the CONTEST table, embassy / spy_on_realm, recall by post,
the weekly watch, standing duties, `ai_month`, `council_book`), `db/noble_travel.py` (errands:
`start_errand` / `end_errand` / `drop_errand`, `away_cids`), `db/diplomacy.py` (resident envoys,
`note_embassy` / `embassy_bonus`, the `mission_recall` / `envoy_recall` kinds and the `officer` /
`envoy` locators), `statecraft_api.py` (`GET /api/council/book`; acts `start_mission`,
`recall_mission`, `post_envoy`, `recall_envoy`). Probe: `council_missions_probe`.

- **[OI-2911]** **The envoy's news by courier is SILENT**: `diplomacy.envoy_news` is the seam; the prompt is
  the orchestrator's.
- **[OI-2913]** **Wave 3 reads what W2-F stores and nothing uses it yet**: the embassy's proposal bonus
  (`diplomacy.embassy_bonus`), an AI embassy in the lord's hall making its proposal in person, an
  envoy hand-delivering proposals.
- **[OI-2916]** **A caught foreign spy's chips** (hold for ransom / release / expel) are the dungeon's fates; they
  appear in the Prisoners window (a later UI phase), not on the tiding itself.
- **[OI-2918]** **AI-to-AI missions and envoys keep their time by days alone** (no journey row, no guest stay): no
  one sees them. Only the player's officers, foreign embassies and envoys bound for his hall ride.
- **[OI-2920]** **A recall that meets him on the road out** turns him from the nearer END of the road (its start or
  its end), not the exact point along it.
- **[OI-2922]** **Standing duties are the player's council only** (the chancellor's vassal-opinion tick, the
  chaplain's piety tick); AI councils keep none.
- **[OI-2930]** **Skills learned by station on a council or a moot he chairs** (plan 2.2) are not written; the
  battle (enemy commander's martial), the embassy and the spy report are.

## Realm statecraft W2-E — the dungeon (2026-10-14; plan 2.4, D1-D11) — leftovers

Code: `backend/db/dungeon.py` (THE door for every PRISONER_OF write/delete, `GameState.dungeon_state`,
the fates, ransom letters `ransom_demand`/`ransom_reply`, escape and search, the day pass),
`db/dungeon_voice.py` (the concubine's reaction seam), `dungeon_api.py` (`GET /api/dungeon`,
`POST /api/dungeon/act`). Probe: `dungeon_probe`.

- **[OI-2946]** **House arrest keeps him in his guest chamber every hour** (the castle pass override); he may walk the
  keep only between passes. The idle engine's own walks are confined by `idle_engine.send_to`'s gate.
- **[OI-2948]** **Banishment bars his court only through `send_to`** (a banished man is never SENT into the banisher's
  castle). A LIVE visit breaks on banishment (`crime_actions.banish` -> `visits.on_banished`, 11-05);
  A NEW visit by a banished soul to a host in that county is refused (`visits.verdict` code `banished`, 11-05).
- **[OI-2951]** **No fervour constant exists** for a sacrifice (D6 names one); piety and fear apply.
- **[OI-2952]** **`EMPLOYS` and `war_engine._evict_displaced_from_seat` do not exist** (D11/D9 name them): recruit
  clears `council_of` and adds the `Resident` role; a ceded title only moves HOLDS_TITLE and its de-facto liege.
- **[OI-2954]** **A `prisoner_fate` decreed over the table's count costs the steward's regard** (`council_division.settle_fiscal`
  charges the steward for any kind outside `MARSHAL_KINDS`); probably no officer should pay for it.

## Realm statecraft W2-C — the cell block and the gaoler (2026-10-14; plan 2.4) — leftovers

Code: `backend/db/castle_grammar/cells.py` (the carve, called once from `assemble.solve`),
`crime_actions.pick_cell` / `grant_way_in`, `tick_engine._gaoler_round`, the `gaoler` row at the end of
`household_generator.ROLE_CATALOG`, `castle_plan._furnish_fixed` ("cell", the gaol passage). A/B shots in
the W2-C worktree's `shots/cells/{before,after}/`. Probe: `cell_block_probe`.

- **[OI-2968]** **Round towers keep one gaol room.** A round hall-and-tower waives its gaol entirely (as before), and
  a manor whose SW corner is a drum keeps the drum as one gaol room: `cells.carve` cuts rects only. A
  tower whose undercroft corner is under ~3.2 m gets 1 cell, or none (its gaol stands whole).
- **[OI-2971]** **Counts short of the plan's**: the hall-tower's 3 m gaol yields 1-2 cells, not 3; an enclosure 2-3.
- **[OI-2972]** **Cells are lit by daylight only** (a cell on a range wall takes the gaol's small square light; the
  passage's torch burns on the windowless-passage schedule via `light_role`). Below grade (a tower's
  undercroft cells) they are pitch dark — light through the grille from the passage torch is not
  modelled (`light_state` has no spill between rooms).
- **[OI-2976]** **The escort's 45-minute grant** on the gaol passage means a newly jailed prisoner is not `shut_in`
  for those minutes (the goto hold keeps him in his cell); it lapses on its own.

## Realm statecraft wave 1 (2026-10-13; plan `plans/realm-statecraft.md`) — leftovers

- **[OI-2985]** **"[post] mint failed … duplicated ltr_" noise in the war_probe shards** (non-fatal; see the long-run item below).
- **[OI-2986]** **AI war rate** (10-14): the AI declares by temperament, not a flat gate. `war_engine.war_appetite(vals, martial)` gives each ruler a threshold (0.55 for the bold, ambitious and martial up to 1.2 for the cautious and compassionate, base `MIN_STRENGTH_RATIO` 0.8) and a cause multiplier (0.3x to 2.5x); the cause `base_p` values were re-based (`war_catalog`) and the raid truce is one year (user, 10-14). Measured on the master world decade: 2.6 wars/yr, mean war 161 days, 0 % white peace (was 212 days, 5 %); every declaration in the decade was at an attacker/defender ratio of 1.4 or more, so the floor never bound there. Wave 3's ruler AI will take over cause choice (and `cb_demand_fealty`, `cb_claim`, `cb_independence`, still `base_p` 0). Baseline: `backend/db/war_pacing_baseline.json`.
- **[OI-2988]** **An unanswered AI peace offer that outlives its war** stays on the pending list until its arrival day voids it. `peace_offer`/`peace_reply` carry a `cover` seam for a model-written covering line; none is written yet (silence, per the no-canned-voice law).
- **[OI-2991]** **The creditor talk chips (Finances II P6) were never built**; loans are taken from the Debts tab. Out of scope for statecraft (Chips §).
- **[OI-2992]** **Kuzu: a rolled-back STRING update over ~1.5 KB wedges the row** for good (memory note; seen while building 1.2). Never write a big JSON GameState blob inside a transaction that may roll back; write it post-commit.
- **[OI-2993]** **Seen in long runs, not yet reproduced**:
  - (a) a Kuzu native crash on `OCCUPIED_BY` after a decade-long run followed by a snapshot restore;
  - (b) `duplicated primary key ltr_…` on a letter around year 14 of a long run, and once in a probe rollback (a letter id minted from a key that repeats).
  - Both live in probe-only paths so far; chase them if either shows in play.

## Realm statecraft 1.4 — host orders, contact, relief, orders by courier (2026-10-13) — leftovers

- **[OI-3000]** **A headless march has no position.** Without the route engine (probes, the decade gate) a
  march is a 7-day ledger ETA with no route plan, so `hold` mid-march halts the host back at the
  place it set out from, and no march ever passes through the other's county. With the engine
  bound, `war_engine._route_plan` records the county per day and both work.
- **[OI-3004]** **A fort that is not the goal** is besieged on the ledger's own clock (never the player's
  leaguer pace) and its fall occupies it without score (`war_engine._outwork_fall`); only the
  goal's fall is +30. Once the GOAL has fallen no further leaguer is laid in that war.
- **[OI-3007]** **AI attackers never change orders** (wave 3: the ruler AI). The AI defender's relieve-or-hold
  (`host_orders.ai_week`) runs on Tier A wars only; Tier B stays positionless.

## Realm statecraft wave 2, phase B — realm knowledge (2026-10-14; `db/realm_knowledge.py`) — leftovers

- **[OI-3014]** **A vassal's view of his LIEGE's war** reads the true ratio: `war_view._balance` passes the war's
  own title, which is the liege's, not the lord's war title, so `perceived_ratio` does not gate it
  (Argon F2 scoped the gate to the player's war title). The liege is "live" by plan anyway; the
  enemy of a liege's war can still be an UNKNOWN realm.
- **[OI-3018]** **Kin of a ruler are not REAL by blood.** A ruling brother or spouse reads at the tier of his
  realm like anyone (`figures_tier`); the plan lists only his titles and de facto vassals as
  natural REAL. Decide whether family should open the ledger (the dossier used to, through trust).
- **[OI-3021]** **Claims an NPC makes aloud** (`familiarity.CLAIM_KEYS`: age, gold, military_strength, stress
  stored `via='claimed'`) are not figures from a screen and are not gated.
- **[OI-3025]** **The room gate is cached** for 8 s (`realm_knowledge.survey_cached`): a realm that changes hands
  or a ruler just met reads at the old tier for up to 8 s on `/api/room` and in prompts.

## Military options (2026-10-12) — leftovers

- **[OI-3030]** **AI war frequency restored to ~2 a year, target ~3 (realm statecraft wave 1, 2026-10-13).** After Military Options the master-world decade fell to 0.4 wars/yr (4 wars, mean 333 days, white-peace 0.25): realm households were small and spread out the strength ratios, and `manpower` never resolved a duke's/king's seat county (the capital is a Duchy/Kingdom node) so the 2 % people share was always 0 (fixed: `realm_seat_county`). Retuned `MIN_STRENGTH_RATIO` 0.8 -> 0.4 (the marshal's "even match" line keeps 0.8 as `COUNSEL_EVEN_RATIO`) and every AI cause `base_p` x10. Now 2.0 wars/yr (20 in the decade, mean 212 days, white-peace 0.05, 10 attacker / 8 defender / 1 fatigue); the forced cohort is unchanged (9 declared, mean 155 d). Odds knobs plateau at ~2.0-2.4/yr because the truces (raid 730 d, others 1825-2555 d) exhaust the pairs; measured with the raid truce 365 d the rate was 2.9/yr. To reach ~3, shorten `cb_border_raid` `truce_days` (an end-of-war rule, not touched). Wave 3 spreads the threshold by temperament. war_probe now runs as 5 shards (the decade alone in the fifth, ~1100 s under load, ceiling 1200 s: raise the war_probe timeout in `run_probes` if it trips). The probe's snapshot/restore now also covers the people, commanders' martial, deeds, regard edges and character locations, which two-run determinism needs once wars actually happen.
- **[OI-3031]** **Balance: the people's garrisons versus the roads.** `finance_roads.baseline` subtracts a twelfth of the county's strength; it was tuned when a seat county read 1,200–4,800 (genesis 200–800 × wealth). The people's pool is `total × arms share` (~80–320), read through `finance_model.GARRISON_BANDITRY_SCALE = 3.0` (one constant at `finance_engine._bulk_world`), which restores an ORDINARY county's banditry but leaves rich seats with relatively weaker garrisons than before — more banditry on the king's roads, a longer finance decade (`probe_finances` ~360 s solo, allowed 1200 in `run_probes.SLOW_PROBES`). Decide at the hand-test whether seats should keep a larger household garrison (raise `HOUSEHOLD_PEOPLE_SHARE` / the seat's default arms share) or the scale should bend by wealth. Every consumer of `TitleNode.military_strength` was calibrated to the old magnitude — grep before trusting a number.
- **[OI-3035]** **The trade pool of a county's people** (`manpower.multipliers['trade']`) multiplies nothing yet; the fields pool rides the demesne render (`finance_engine._people_and_governor_mult`) and the crafts pool stretches a work's weeks (`finance_works._weeks_needed`). Wanted: the trade multiplier on market/toll/train income (`merchant_travel`, `tolls`).
- **[OI-3036]** **`titles.transfer` and `titles.proclaim_empire` return deed descriptors that nothing dispatches** (no post-commit deed for a title changing hands); the war event news covers conquest; the deeds channel now has a statecraft kind (`declared_war`, realm statecraft 1.7, `db/war_deeds.py`): a `title_changed` deed can follow that door.
- **[OI-3037]** **The chancellor's 7-day audit** (`finance_audit`) still runs its own loop beside `officer_missions`; fold it into the mission engine (same state shape) when it is next touched.
- **[OI-3038]** **A discovered forgery** (`officer_missions` `forge_pretext`) costs the target ruler's opinion (−30) and voids the claim, but pins no `KNOWS_RUMOR`; the plan wanted a rumour too.
- **[OI-3040]** **A Wars / claims map tint in the political shader** (`atlas/politicalPaint.ts`) was a stretch goal and is not built.
- **[OI-3041]** **New worlds get 1–3 settlements by wealth** (`poi_generator`, G1); old worlds keep what they have (user's reroll policy) — the revision-7 doctor only counts their people.
- **[OI-3042]** **Hire options and companies live on the top title's book**; companies are not yet shown on the map or in the castle (banners, not bodies).

## Finances II — "Money Means Something" (merged 173c9e2, 2026-10-12) — leftovers

Plan `plans/finances-2-money-means-something.md`. Merged to `worldtick-clock` as 173c9e2 (the full probe suite was skipped at the user's word): works
(`finance_works`), loans over `OWES_DEBT` (`finance_loans`), envelopes/unrest/tallage
(`finance_policy`), the skim and the audit (`finance_audit`), the retinue placeholder
(`finance_military`), banditry as a drain (`finance_roads`), merchant trains (`merchant_travel`),
the council's fiscal matters (`finance_matters`), the sweep (`finance_sweep`), the Economy book
(`EconomyPanel.ts`). Knowingly left undone:

- **[OI-3054]** **"Works without you" (`works_auto`), hooked 2026-10-18**: "Ask me first" (`off`) / "His choice"
  (`pick`, the steward starts his pick himself at the account: tiding + "by steward" in Decided);
  "Repairs only" dropped (a saved one reads as `off`). Left as designed, worth a playtest eye: he
  starts the CHEAPEST affordable work (a lord saving for walls loses the surplus to a mill), and a
  corvée work docks the county's food render without asking.
- **[OI-3064]** **`expenses_est` is 0 until the sweep first writes it** (seen on the bench world after a struck
  account): the Economy book's "Next month" falls back to the last account's paid-out lines.
- **[OI-3066]** **Found by the Economy book's (i) cards read (2026-10-18), all left as they are; the cards and
  the corrected copy say the truth today.** Verified in the code:
  - **`renown` is dead**: `finance_policy.apply_flags` moves it ±1 a month by the table envelope
    and `finance_sweep` sends it, but nothing in backend/ or game/src reads or shows it. Its
    origin: one cell of `plans/finances-2-money-means-something.md` D3's envelope table (built in
    ca40e8c7, 10-12) — an EFFECT of the table, with no consumer ever planned; the military-options
    plan the same week recorded "No prestige or honour stat exists". No direction is set: give it
    a reader (the realm's regard, a marriage or ally score, a prestige the escapes of
    realm-statecraft 2.4 already speak of in prose) or drop it.
  - **The Arms tab's Escort number guards no train**: `finance_military.assign` stores it (men out
    of the hall, still paid), but `merchant_travel` reads only the per-train `cargo["escort"]`, and
    that as a boolean (`> 0` halves the robbery risk; 1 man = 12 men).
  - **"Decree it yourself" from the book costs nothing** (`finance_api.post_decide` →
    `apply_decision(by="decree")`): the only overrule cost is `council_division.OVERRULE_COST` at
    a live sitting. The copy no longer promises "they will have their say".
  Flash's reads, NOT yet verified:
  - the geld's `refused` record is never read; a squeeze the chest cannot cover says "the rest is
    owed in name" but stores nothing; a crown geld costs vassals' unrest only, no opinion.
  - a seat with no fort drops the 40% in-kind render (no larder to take it).
  - a tallage tabled by a duke/king on a vassal county credits the VASSAL's title gold.
  - the marshal's walls ask checks `walls == 0`, so never asks past level 1.
  - walls and barracks count in full even when worn (`state.military.walls` never decays;
    `has_barracks` tests condition > 0).
  - `finance_state.decisions` drops the failure reason, so the book can only say ", failed".
  - draw/deposit work from anywhere (`treasury_move`'s `at_fort` is unused).
  - the neighbour loan's muster favour (`state["favours"]`) is read by nothing.

- **[OI-3093]** **The lord's first morning: "the opening of the books."** Built 2026-10-19 (`worktree-couriers`):
  the steward brings the January account in person. Left: no seeded half-built work (he asks about
  his own pick, or nothing); if his staged walk-up fizzles (the lord walks away) the ask is spent
  (`elbow_done` stamps at staging) and the account goes to the desk when its 6-hour hold lapses.
- **[OI-3097]** **Couriers & the word (2026-10-19, `worktree-couriers`) — left undone:**
  - Riders are immortal on the road (`travel_events` spares a party's leader, and a courier rides
    alone); a dead courier's satchel is requeued at the origin nook at midnight. The user wants
    riders mortal "someday, not today": satchels lost, stolen, found then.
  - NPCs never steal letters (their `steal` intent pickpockets purses only); a letter lying in the
    post nook or on a desk can be taken only by the player.
  - An URGENT paper to a lord TRAVELLING on the road waits at his seat's nook until he is lodged or
    home; a liege's muster can close before he hears of it. A summons with no post nook at his
    seat keeps the old lane (queued at the liege's fort).
  - The Span's "while you are away" ledger lists incoming instruments still riding (a pre-existing
    leak of papers he has not received).
  - The 3D sheets on the desk refresh with the room payload (a pulse), not at the moment of a
    gather; an escritoire or lectern holds his letters as floor glints (only a writing desk/table
    draws them on its board).
  - `letter_form.split_letter` (the idle hour's letter) takes a greeting only when its line ends
    in a comma, colon or exclamation, and a closing only after a greeting was found.
  - The remaining canned letters (geld writ, court summons, ransom, home letters,
    `_understudy_reply`) are not yet form + model-written note like the steward's account.
  - `matters._adapt_sanctuary` still shows a fugitive while the hue runs, and the wergild group
    (the lord as the dead man's kin) is not told-gated: both are loud, public events.
  - Told before tried counts only cases on his own ground; `span_pursuits`' justice pursuit still
    dooms from the plain docket (the lord holding court hears what is brought before him).
  - Title seals: IN HAND on `worktree-heraldry` (see HERALDRY at the top).
  - A line beneath the lord's seal on an answered paper is recorded on the reply letter; no ruler
    reads it yet (the AI ruler's reply is not written by the model).
  - Telling a deed (in a talk or a letter) does not teach the doer's NAME: each listener hears it
    in their own knowledge of names (a description for a stranger); names still come by meeting.
  - A soul who saw a deed done by a figure they did not know (`saw_unknown`) counts as knowing
    it: the lord's telling does not upgrade them to the doer's identity (deeds._learn creates
    once). Only a told VICTIM is roused to act (press/confront); anyone else told keeps it.
  - An affair's parent deed renders as a one-off act in the charge sentence (deeds.render_charge
    has no "are carrying on" form).
- **[OI-3129]** **The post as the keep-bound lord's road.** `Ask the abbey / the Warden by letter`, `Repay by
  courier`, the proposal sent *under seal*: not built. Loans are taken in talk (the creditor
  chips, P6) or from the Debts tab; the book reaches every creditor without a visit, so the
  gameplay hole is small, but the letters are the plan's answer and are still owed.
- **[OI-3133]** **The elbow beat's chips, for the acute asks** (10-31: the officers' own asks — the opening's,
  a month's steward/marshal ask — now ride `entry_event.matter_offer` with the matter's verbs,
  held from the docket until raised; `finance_elbow` holds). The OTHER elbow asks
  (`pending_ask`: a loan due/missed, the geld, arrears, the audit, a lost train) still walk up
  with no chips — the lord answers in words or from the book — and are latched at staging, not
  delivery. Same ride: an `elbow_hold`-style flag naming their docket matter.
- **[OI-3139]** **The lord cannot refuse to pay a loan** (user, 10-12: "can I not purposefully decide to say
  'screw them all' and refuse to pay?"). Debt is the FIRST step of the waterfall
  (`finance_sweep.WATERFALL`), so the chest pays every instalment it can; neither
  `finance_loans` nor the Debts tab offers a withhold, and the steward's "let it lie"
  (`finance_elbow.py`) has no consumer. The only default today is an empty chest. Wanted: a
  per-loan **Withhold** (Debts tab, and the elbow's `Not now` chip once built) that drops that
  loan's charge from the month's waterfall and lets the existing path run (`loan_missed` →
  letter → `GRACE_D` → `_press`: gage, the burgess's `debt_default` case, the neighbour's −40).
  Consider a sharper cost for a WILFUL default than a poor one (regard of creditors and peers,
  `no_credit` beyond the one creditor). The king's geld already has a Refuse
  (`finance_engine` choice `refuse`) — the model to follow.
- **[OI-3154]** **Trains pay no tolls** (`merchant_travel` rows carry `tolls: []`), so "raise the pass toll"
  thins nothing yet; `raise_toll` is in `MOTION_KINDS` but applies nothing.
- **[OI-3156]** **The abbey's piety −1/month on a defaulted gage**, the `casus["debt"]` placeholder in
  `war_catalog`, the neighbour loan's marriage favour: not built (placeholders only).
- **[OI-3158]** **`OWES_DEBT` has no loan columns.** The real table is `(pence, case_id, kind, opened_day)`;
  `finance_loans` keeps principal/rate/day_due/gift/gage in `finance_state.loans[key]` and
  marks the edge `kind = 'loan:<kind>'`. A later ALTER via `schema.POST_BIRTH_MIGRATIONS` would
  let the edge carry its own terms.
- **[OI-3162]** **A Count's base retinue is ONE knight** (`ROLE_CATALOG` counts `(0,1,3,5,8)`), five with a
  barracks; the plan said two. The code's truth stands; raise the quota if the hall feels thin.
- **[OI-3166]** **From the live test (10-12, 12 steps driven over HTTP, LLM up, all mechanics held):**
  a creditor's ceiling is not netted against what is already owed (a second loan from the
  same man is simply refused until the first is cleared); the abbey's 10% gift surfaces as
  a last "owed" after the principal is paid (`finance_loans.repay`) — the Debts tab should
  show it up front; `finance_state.decisions` logs refused attempts too (ok false);
  `last_audit` carries the internal `told` key; a stranger's masked train cargo and "Market
  dues" on a player's account were not observed (no train reached the player's county in
  130 days — spawn is one per realm-week round-robin); a council sat on the king's geld and
  voted 0–7 against a light render for reasons about the geld — the motion and the matter on
  the floor can differ by design. **Not ours but it blocked the tester:** game-day ticks
  slow from ~3 s to ~400 s by day 130 on a world where the lord never sleeps (the control on
  `worldtick-clock` slowed the same way; stacks in the day passes — `war_engine._load_state`,
  `justice_engine._moot_sweep`, `off_screen_engine`; the server grew to ~16 GB).

## Next epics the user has asked for

- **[OI-3182]** **An oversized dialogue prompt still ships "I cannot find my words."** (found 2026-10-10 on the 8 GB playtest; deferred, not user-requested). A 10-seat council / 2-person bg scene built 12.0-12.4k-token prompts; the shed ladder (main.py ~7859, budget `max(3600, slot-1800-2048-512)`) had nothing left to cut — the unsheddable core (system prompt, rules, schema, persona, scene) is ~12k against a 7.9k budget at 12k/slot — so the request was refused (400 exceed_context_size) or the reply was cut off mid-"thought" ("Unterminated string"), and `run_dialogue_generation` (~8399-8418) shipped FALLBACK_SPEECH. The deeds-grammar path (~8111) also retries the same oversized prompt plain. The 2026-10-10 batch raised every fit tier to 24k/slot, so these prompts now fit; still open: a context-overflow 400 or a length-capped finish should trim harder and retry once instead of voicing the fallback, and `_est` (len/4) undercounts ~2%. Dialogue prompt code = Opus-only work.


- **[OI-3185]** **AMD / other graphics cards — the Vulkan path is BUILT (9b01c96a, 2026-10-30); leftovers here.** The player picks Settings -> Graphics card (NVIDIA CUDA / AMD or other Vulkan; the user wants NO vendor auto-detection), `backend/ai-vulkan` is llama.cpp b11541 Vulkan (fetched by hand from the ggml-org release, gitignored like `backend/ai`), no Auto tier under Vulkan, the painter is off under Vulkan (faces already painted still show), and the distributable ships two pre-painted tutorial worlds (Tutoria, Tutrix) so an AMD player still sees faces. Tested 10-30 on the 5090 through Vulkan (31B Ultra, 66 tok/s; the Ryzen iGPU is skipped by llama.cpp on its own). Still open: (1) a run on a REAL AMD card (the user's friend has the dist-4 build); (2) an AMD first launch boots the CUDA build, which falls back to the CPU and can take minutes before the switch applies — the switch waits it out (`set_gpu_backend` -> `wait_llama_boot(900)`); (3) AMD VRAM is not read (nvidia-smi only), so the Settings row shows no VRAM figure there; (4) portraits on AMD would need a ROCm/DirectML torch for ComfyUI; (5) the 10-09 note that a fresh Windows may lack `msvcp140.dll` (VC++ x64 Redistributable) still stands; (6) 10-30: once, `Stop Sovereign.bat` from the smoke test left uvicorn and llama running (the first smoke test that day it worked) — check before players rely on it.

- **[OI-3197]** **Codex Margins leftovers** (the HUD/map overhaul, 2026-10-10, branch codex-elm). Still open:
  - **Route dock:** it clips its companion list at 1080 px high (a pre-existing frame limit).
  - **Camp icon:** the route dock's camp icon still reads like a warning triangle.
  - **Night stops:** `core/travelFormat.stopIcon/stopLabel` still hold emoji for other callers, and `journey-probe.spec.ts` selects night stops by emoji.
  - **Context menu:** its new styling is not yet seen in a look-bench shot (no state opens it).
  - **Look-bench gaps:**
    - `--state riding,halt` fail at staging (`look_bench_states._stage_journey`: UnboundLocalError on `target`, pre-existing);
    - `--wide-sizes` is ignored for states (use `--size`);
    - `--eval` runs only for scenes, not states.
  - **Specs that already failed before the overhaul.** With `PROBE=1` on 8861d28, before the overhaul (2026-10-10), these failed with the same errors as after it:
    - `finance-playtest` (the satchel lacks "Coin");
    - `hud-probe` (a family-tree card click times out);
    - `menu-probe` "the forge reports progress (mocked)" (county 44/80 vs 80/80);
    - `return-menu-probe` ("player should stand in a settlement": a world-state assumption);
    - `sneak-probe` (a click times out).
  - **Not yet hand-tested by the user:** the margins in play, a council prompt landing in the gloss, parley open with the chronicle yielding, planning a ride, F1 Controls, and the folds (lord card, floors).

- **[OI-3214]** **A game trailer** (user, 2026-10-09; deferred for budget, the user will build it). A trailer to show the game to others alongside the distributable. Form and tooling (captured gameplay, the look bench `game/tools/look_bench.py` for fixed-pose shots, editing) are for the epic's design.

- **[OI-3216]** **The seeker's knock: talk through a barred door** (user, 2026-10-07; deferred for budget). **2026-10-12 (branch `seek-trail`): the KNOCK itself is built WITHOUT the talk through the door** — the user ruled the through-door talk unnecessary while the lord can answer: a refused step at a knockable door into the room she believes holds her quarry is a knock; the lord gets Answer / Let the page answer / Ignore; an unanswered knock offers trespass or listening. What below is still unbuilt: the through-door talk itself, the errands' same-room test, LEAVE US through the door, the page RELAY. The original design follows. Today a seeker (`idle_engine._advance_searches`) whose step a door refuses treats that room, and the guess she was walking toward, as rooms she cannot look into, and tries elsewhere (the halfway fix; `refuted` in the search state). Wanted instead — a barred door is never breached; she KNOCKS and a parley runs THROUGH THE SHUT DOOR, the mirror of the player's knock (`/api/door/knock`, `door_parley`, `door_words.door_clause`, `db/unseen.py`). Like darkness: neither side knows who is there until a voice is heard; a WHISPER is not heard at all; a voice at normal volume is recognised if known (`name_knowledge.recognises`; a servant knows the lord's). Her belief is EVIDENCE ONLY: a recognised voice or an opened door writes a sighting (`_note_sighting`); a lie works because nobody gave her evidence. When the talk ends (`_end_door_parley`, main.py — the ONE close for a door talk, not `_clear_parley_state`): evidence of her quarry = contact made, the errand finishes; none = the room is refuted and the hunt goes on. Opening the door = sight across the threshold, nobody crosses. "Come back later" is the player's LEAVE US through the door, whose span then rules her re-seeking. NPC-only rooms resolve mechanically and truthfully (someone awake answers; the quarry's voice gives them away unless hidden). Open decision: a knock while the lord is already in a talk (suggested: heard, she retries later — `door_parley` holds ONE partner). What it needs (Gemini reads 10-07, verified): (1) the door talk is one-directional — the grant and the client's "Step inside" chip (InteriorTier ~13877) would walk the lord OUT, the move hook (~9341) reads his step as "stepped inside", `door_clause` says "Someone knocked", `UNSEEN_PLAYER_NAME` is "whoever is at the door"; (2) no single point every spoken line passes (player line in /api/chat, NPC line in `parley_turn.resolve_turn_steps`; `notify_line_heard` serves only the player as listener); (3) EVERY errand treats not-same-room as failure — `errand_engine._co_located` (~344: fetch "could not find", word not_found), `_step_report` (~598: report "lost"), valet / courier / word bearers via `_stage_arrival` `seek:knocked_bar` (the courier drops the letter on the bed); (4) LEAVE US: `avoid_room = character_locations[cid]` records the soul's OWN room, wrong for one outside (main ~21697, ~22365); `no_seek_lord_until` is always 30 min whatever span was chosen (only the avoid order carries it, and searches ignore orders); a dismissal never ends a search (errand actors are exempt from the parley abort). The reversed direction also needs the unseen prompt filter (10-07: the door partner's prompt no longer describes an unseen lord) widened to the INSIDE room's occupants, who today would be listed to her by name in the dossier, "Those present", BODIES AROUND YOU and PRESENT BUT NOT PART OF IT.
  **The page answers the door** (user, 2026-10-07: fold into this epic). It EXISTS already as "the page at the door" (`db/door_engine.py`, commits 9734901 "audience management becomes theatre" and 1ff0866 "the doorman on post", 2026-07-19): `try_intercept` (~258, from `idle_engine._stage_arrival`) holds a cordial arrival at the threshold — the page meets her ("is it urgent, or can you come back later?"), she decides to press or go (`_step_ask`, LLM `DOOR_URGENCY_STATIC` / `_understudy_decision`), the page carries her line in (`_step_relay` → `queue_directed_line` → the client's `interject_ready` → `/api/parley/interject`, "*slips in at the door, with word.*"), the lord answers in plain chat (`maybe_catch_answer`, `DOOR_VERDICT_STATIC`: admit / refuse / wait), and the page takes it back (`_step_return`, `_resolve_react`: storm / wait / leave, with memories and opinion). A page told to WAIT WITHOUT the door is the ideal doorman. `door_answer.pick_answerer` also puts the page first for the PLAYER's knock. Gaps for the seeker's knock: (1) the search never reaches it — a refused door now refutes the room (halfway fix) and `_stage_arrival` only runs on a same-room find; (2) `try_intercept` runs only when the lord is BUSY (in parley or an approach pending, ~278) — a lord alone behind his barred door gets no doorman; (3) it is written for an OPEN doorway (the page "meets" her, "steps in front of" her) — a barred door needs the page to speak through the wood or open it to the threshold (`_knock_answerer_opens`); (4) it is a RELAY (the page is the go-between) where the knock design is a direct talk through the door — both should exist: page present and on duty → he answers and relays; no page → the direct talk. Evidence still follows the one rule: the page's voice says nothing of the lord, so "tell her I am not here" works with no extra logic; admitted = the door opens, she sees him, contact. NOTE the open item "Page-at-the-door live smoke, phases 1–6, fail" (Deeds/Doors section): "the seeker logs `seek:begin` but never reaches `_stage_arrival`" — CONFIRMED 10-07 by a re-run (model down, so the model-written phases were not judged): the seeker remembers the lord's room and the DOOR REFUSES HER (`[search] … cannot pass a door toward the lord (memory)`; the lord in his own chamber = PRIVACY), so she never stands in his room and `try_intercept` never runs; she sweeps five rooms and gives up. Before ed9e666 she stood at the door until the hunt timed out; same result. Note too that `_stage_arrival` checks `_door_allows` (→ `seek:knocked_bar`) BEFORE `try_intercept`, so even a caller one door away is refused before the page is asked: the smallest repair is to let the page's intercept run first when the lord's door refuses a cordial seeker and the page keeps it, and to hand a refused step at the lord's door to `_stage_arrival` from the threshold. Re-run `door_live_smoke.py` from the MAIN checkout (the worktree has no `models`) when it lands.

- **[OI-3219]** **Caught in the act — BUILT in Crimes & Punishment C3 (2026-10-11); what is left.** A soul who SEES an NPC deed in the player's bubble gets an urgent witness turn (`idle_engine._deed_witness_lane`, `db/deed_witness.py`): press | tell (the betrayed, the lord by the word door `deed_report`) | confront (a burst-in, tone 'confront', never a date) | leverage (a memory) | silent — one keyed die, no model call; the rest of the world runs the same choice overnight (`db/off_screen_engine.py`). Left undone: (1) a burst-in on a doer who is in the PLAYER's parley (the lane leaves it alone; wants `_admit_to_parley` with a structured outcome directive, never while the formal register is live); (2) `send_out.record_witnessing` (a seen private hour) still writes only memories - no KNOWS_DEED, so no witness turn; (3) leverage is only a memory - blackmail is a later chapter; (4) a church-forum wrong (adultery, fornication, incest under a strict faith) is now PRESSED to the church court (C4: `justice_engine.court_for` -> 'church' whatever the station) but nothing sits for it until C6 builds the court - the case waits in 'accused'; only a forum that is neither secular nor church is still carried by a tell; (5) a confront that cannot open (the keep converses) is retried `DEED_WITNESS_TRIES` pumps and dropped; (6) the overnight roll's doers are mostly placeholders (a median county holds ~11 souls, ~1 of them enriched): `off_screen_engine.ONLY_ENRICHED_DOERS` flips the strict reading.


- **[OI-3227]** **Council loose ends after the council-fixes epic** (2026-10-07). (1) A walk-out (`main._move_parley_hook`) drops the council parley but never hands the board to a table scene the way Take Leave does; the Take Leave excusal is INLINE in `post_parley_leave` (`close_scene_memories`, `_clear_parley_state`, `npc_scene.handoff_parley_to_npc_scene`, `on_parley_exit`), so there is no single function to route the walk-out through — extract one. Both now rise on their own through `main.council_rise_check` (half an hour after the lord left the board, or at the sitting's end). (2) An AD-HOC sitting (convened with no calendar entry, `ev_id ''`) has no EventNode, so `council_session.last_held` and the "has risen" lines never know it was held; mint a resolved node at its rising if that is wanted. (3) A lord who stands in the hall without opening the sitting keeps `sit_without_lord` from ever closing it (by design — he may be about to sit); nothing closes it by its hour while he stays.

- **[OI-3229]** **Caught red-handed belongs in the crimes and punishment revamp** (user, 2026-10-06). In the
  10-05 playtest the lord walked in on a courting pair in the Undercroft Stores and accused them in
  the parley ("Right, you out, before I call the guard") - it played well as talk, but nothing in
  the justice mechanics knows the lord CAUGHT them in the act. Catching someone in a deed (a tryst,
  a theft, a scheme) should be a witnessed fact the crime system can act on: accusation, guard,
  punishment.

- **[OI-3251]** **Buying clothes** (user, 2026-09-28: "buying next epic"). No tailor, draper or mercer exists in
  world generation. Village weavers and tanners sell basic ready-made wear; town tailors sell cut
  garments; city mercers and drapers sell silk, velvet and the finest cloth. It goes through the
  EXISTING trade counter (`trade_engine`, `/api/trade/buy`, `TradePanel.ts`), priced by fabric
  tier × dye tier + trim (`outfit_catalogue.PRICE`). Garments are filtered OUT of trade today
  (`outfit_store.not_garment`, `trade_engine` `_offer_for` / `sell`): the buying epic lifts that
  filter deliberately. Design notes: `docs/clothes_values_plan.md`.
- **[OI-3258]** **Hidden traits discovered and spread** (user, 2026-10-04: "I would like it to spread
  through discovery" — its own epic). Today a hidden trait is learned only by (a) the
  end-of-talk reckoning (`reckoning._apply_learned`: an LLM reads the closed transcript,
  the server checks the quote and `familiarity.provable`), either direction, and (b) a
  witnessed bite. NPCs otherwise "know" by a STATIC crc32 gate
  (`familiarity.gate_knows_hidden`, 20% intimate / 5% tier-2, disorders excluded) that is
  never written and never grows; gossip is shut since 09-03. First step, blocking the rest
  and secrets M2: a fact edge that says WHICH trait (KNOWS_FACT stores only the key and
  the quote). Then, deterministic where possible: caught in the act (a trait's deed with
  an unconcealed witness, as catch_sneaker and the bite witness already do); evidence
  items (letters, tokens) found by snooping; an accumulating suspicion per (knower,
  subject, trait) from time together and closeness, replacing the static gate; a
  deliberate "tell" act (a confidant, or a rival using it) decided with dice and only
  voiced by the model. The dossier tags (2026-10-04, `known_hidden_traits`,
  `hidden_traits_known_by`) read whatever this produces.
- **[OI-3273]** **Crimes, widened — C4 BUILT (2026-10-11); what is left.** The doom book
  (`justice_model.CRIMES`) now has assault, trespass, housebreaking, a wrong against a child
  (`child_wrong`, class `grave`: the cell or the rope), incest / adultery / fornication (class
  `church`), perjury and bribery of an officer, beside theft, embezzlement, poison, murder and
  bite; each is a DEED first (`crime_actions.record_assault / record_child_wrong /
  record_bribery`, `justice_engine.record_perjury`, `pick_lock`'s housebreak, the threshold's
  trespass) and a case only when PRESSED. **Trespass reversal (user, 2026-10-10):** the
  2026-09-28 "walking into a private room is no crime, no court case" rule is retired — it is a
  deed, a crime when pressed, the lowest severity (1); the hue is still NEVER raised for it
  (`main.generate_witness_reaction` keeps raise_hue -> confront). **13-15 is DEFERRED (user):** the
  minor fence refuses every romantic act with anyone under 16, but only an attempt on a child of 12
  or under (`deeds.CHILD_CRIME_AGE`) is recorded as a crime; 13-15 records nothing. A parent's
  stroke or caress of their own child is exempt (`tender=True`: the fence reads those as
  romantic). Still missing: arson, poaching (and forest law: Open Country lets the lord fish,
  forage and, from epic 2b, hunt in ANY county with no crime — user decision 2026-10-05, it waits
  for this design), kidnapping, treason, sumptuary, unnatural acts, heresy / apostasy as their own
  deeds (C6 owns the heresy thread), and the church's own doom menu (`dooms_for` gives a church
  class the secular wite / gaol menu for now). The reeve / justice / judge role keys do not exist
  in the household catalogue, so `crime_actions.OFFICER_ROLE_KEYS` stands in the guard, marshal,
  steward, chancellor and seneschal. `lifecycle_engine.consummate`'s minor-fence last door and
  `lovers.make`'s refusal record nothing (they are stagings, not attempts), and an NPC's
  `seek_intimacy` / `flirt` / `begin_courtship` at a child of 12 or under is recorded at the idle
  engine's fence (a deed no one saw, so only a later telling presses it).
- **[OI-3296]** **The moot, revised** (user, 2026-10-04). Today courts are OFF-SCREEN arithmetic in the
  justice daily pass (`justice_engine.daily_pass`): the lord's hall (a case he ignores is doomed
  by the steward's keyed die after `MOOT_AUTO_DAYS` = 7), the county's hundred every 28 days on a
  per-county offset (`hundred_day_offset`; compurgation oaths, ordeal, a summons
  `HUNDRED_SUMMONS_LEAD_D` = 3 days ahead), and the shire on the four quarter days
  (`is_shire_day`). The lord only hears the doom by word or post (`_court_word`). Nobody gathers,
  nothing is seen, the player cannot attend, plead, swear for a friend, or sit in judgement as a
  scene. Revised: the moot as a place and an event — accused, accuser, oath-helpers, reeve and
  presiding lord physically there; the player attends (or is summoned), speaks, swears or judges
  in a parley-like scene; the dice and dooms stay the server's. Depends on the schedule item below.
- **[OI-3306]** **Moots on the schedule** (user, 2026-10-04). Hundred and shire days become schedule entries:
  the souls with a stake in the docket (accused, accuser, oath-helpers, the county's lord and
  reeve) travel to the moot site on the day and come home after; everyone else's day is
  unchanged. Rides the schedule machinery (`schedule_model`; the worship schedule epic is still
  a placeholder).
- **[OI-3311]** **The lord's moot hearing - left undone by C5a (procedure half)** (2026-10-11). Built:
  `/api/moot/{convene,proceed,doom,adjourn,state}`, `parley_session` mode 'court', the court strip
  (`DialoguePanel.setCourt`), the room's `moot` field. Not built: (1) a SPECTATOR view of one's own
  moot while a justice judges it - the backend sits it unseen at the hour, `/api/moot/convene`
  refuses a non-judge, and `court_role: 'spectator'` exists in the payload with nothing to drive it;
  (2) the court UI is functional, not polished (no auto-run of the queue on the reading beat, no
  Moot Roll link from the strip); (3) `drama_actions._resolve_justice` carries two INLINE directive
  lines (appoint / dismiss the justice) - prompt text that wants Opus's pass, like moot_prompts.py;
  (4) the moot's no-voice beat narration (`MOOT_SILENT_NARRATION` etc. in main.py) is fixed UI
  narration, not in moot_prompts.py; (5) hand-test: a hearing with the model UP has only been run on
  a fake model (`moot_court_turn_probe`), never live.
- **[OI-3322]** **The shire as a scene - BUILT in C7 (2026-10-11); what is left.** Built: the county sheriff
  (`db/shire_session.py`, a placeholder officer stamped per county; birth + backfill doctors, no
  revision bump), `/api/shire/{convene,doom}` over the moot's own hearing (`/api/moot/proceed`,
  `/api/moot/state`), the doomsmen's keyed vote, the room's `shire` field and "Attend the shire",
  the summons + word when a deed of the lord's is pressed, and household kin away dawn-to-dusk on a
  shire / church sitting day. Not built: (1) a chair-and-doomsman VOICE: the doomsmen are silent
  (the vote is fixed narration) and the sheriff's pronouncement is narration - a model-written
  pronouncement wants a directive in `moot_prompts.py` (Opus), as do shire-flavoured chair /
  accuser / witness lines (today they say "the lord's moot") and `DOOM_WORDS` entries for the
  shire's fine (bot and wite together) and the wolf's head (the accused's answer to an outlawing is
  narration only); (2) kin away is a flag the castle tick honours (`tick_engine` `away`), not a
  journey - a household soul is not on the road, nor visible at the county town unless the lord
  sits the shire; commoners are not summoned (OPEN_ITEMS: commoner travel); (3) no spectator
  seat for a shire the lord is no party to; (4) the church court's sitting is arithmetic only -
  kin are summoned away for it, the lord cannot attend it; (5) a dead sheriff's successor is
  stamped on first ask, so a county's shire needs the county town's hall to be staffed for the
  sheriff to stand in it (`generate_placeholder_staff` seats him); (6) hand-test: a hearing with
  the model UP has only run on a fake model (`shire_court_turn_probe`), never live.
- **[OI-3340]** **Crimes & Punishment post-merge review + live test #2 (2026-10-11) - what is still open.**
  Fixed on 2026-10-11 (worktree-crimes-followup): law-10 CREATE maps, dead clergy, one crime->kind
  table, deed lines by KNOWS_NAME, batched deed reads, the chair's doom ends the gaol hold, no canned
  voice in drama acts, hue stale chaser + lapse-is-not-flight, the sanctuary clock, a speaker reads
  only what it HEARD (db/when RoomTranscript), crime-word deed recall, failed migrations retried,
  one judge test, the sheriff's schedule, non-Latin hygiene, the gaoled accused brought up, the
  chair enriched before the call, no officer sharing the lord's first name. Still open:
  (a) **Pressing against a face - BUILT (8fb0901), what is left:** the moot's chair/accuser
  directives do not say the charge was laid by face (identification is fixed narration; a chair
  line "the accuser saw a stranger and learned the name only in this hall" would want an A/B); a
  by-face matter against a NOBLE or a church-forum wrong is pressed as an ordinary named case (the
  shire and church court have no identification step); the player has no UI to press any deed — **built 2026-10-12 on `seek-trail`: the Accuse chip in a parley, Withdraw on the Moot Roll (see that section)**.
  (b) **The overnight roll's catch-up cost**: a 7-day catch-up is ~3,600 queries / ~5 s on the
  request thread. A scoped read-cache proxy cut it to 1,640 / ~3 s with a byte-identical world
  (branch `worktree-agent-a5614683d7d6e45f3`, 9d488de, `off_screen_identity_probe`) but was NOT
  merged: it decides staleness by parsing Cypher text, a silent-stale-read risk for 2 s on a long
  Wait. Better: a batched fresh-deed writer (UNWIND the deed + its rels) — it now EXISTS as
  `db/deed_batch.py` (Past as Deeds, 2026-10-19), not yet used by the overnight roll — or run the
  catch-up off the request thread.
  (c) The bidding prompt (who wants to speak, parley_turn ~569) still reads the shared transcript
  tail, not each bidder's heard view.
  (d) A prisoner held in a County Gaol in ANOTHER structure is off the map: the moot sets him at the
  gate and sends him home at the rise (court_cast_probe covers castle cells only); a held prisoner
  who walks out of the sitting before the rise is not returned.
  (e) Not driven live: the 40-day sanctuary run-out and abjuration, the heresy church path,
  excommunication's effects beyond the flag, the church_news word reaching the lord. (Live
  scenario #2 re-run on the follow-up + face pressing with the model: 158/159 - the one red an
  in-character silent doom reaction. Face pressing itself is probe-tested only.)
- **[OI-3377]** **Sumptuary scandal** (user: "later"). A commoner wearing finery above their station (worn
  garments above `SUMPTUARY[station]`) becomes a scandal, or a crime, when seen.

## Chip audit (merged fe4746f) + who moves (branch `pose-mover`), 2026-10-12 — leftovers

Probes: `chip_audit_probe`, `chip_tokens_probe`. Holds now carry `approach_by` (who offered); the client walks the offerer.

- **[OI-3384]** **Watch for**: the lord's walk to his partner is inside the 12 s walk-off grace (player_api.WALK_OFF_GRACE_S); a very long crossing could still break the hold. If a kiss across a big hall ends itself, raise the grace for an approach.
- **[OI-3385]** **Giving coin** has no reach / hand-over animation (only the transcript beat). New animation, not a fix — later.

## Seekers, the knock, trespass and the lord's own charge (branch `seek-trail`, 2026-10-12) — leftovers

From the 10-12 playtest log: seekers for the lord gave up after five rooms; a seek with a resolve dropped the resolve (councillors never reached the council); an NPC walk to the lord's solar died at the door and closed the scene.

- **[OI-3392]** **A bribed witness's silence is not stored**: a taken bribe drops the witness's queued turn (`_note["deed_witness"]`) and marks the matter done on the briber's in-memory note; an overnight or later witness lane may still press.
- **[OI-3393]** **The knock covers the search lane only**: errand bearers (valet, courier, word) at a refused door keep `_stage_arrival`'s old `seek:knocked_bar` toast-and-thwart.
- **[OI-3395]** **The listener hears the lord's voice only in a live, unwhispered parley** in that room: nothing records when the lord last spoke aloud.
- **[OI-3397]** **Trails are not written for the lord as a mover by the new sweep** (move_engine/main already write his departure, 581d671) and servants (placeholders) leave no trail.
- **[OI-3398]** **`{matter}` in the bribe and accuse lines is the crime's word** ("a theft"), not the deed sentence (no victim name).

## Walk together, by consent (merged bbedb73, 2026-10-11; plan `plans/walk-together.md`) — leftovers

- **[OI-3402]** **One hand in one hand** (render/pose.ts `poseOneHand`) is subtle on the cloaked figures — A/B
  shots in that session's scratchpad `lookab/`; the user to judge whether the reach wants more.
- **[OI-3404]** A walk the lord accepts from HER proposal goes to the room's centroid (her `go` names a room,
  not a spot).

## Calendar and appointments (branch `worktree-calendar`, 2026-10-11; plan `plans/calendar-and-appointments.md`) — leftovers

Built: the calendar sheet (click the clock's date, or H; `CalendarSheet.ts`, `/api/calendar`,
`/api/calendar/day`, `db/calendar_view.py`), the day's order, and multi-invitee appointments
(`db/appointment_engine.py`, `AppointmentComposer.ts`) through the page's Orders tile, the map
table / writing desks, or a calendar day. UI by Opus 5.5 agents, backend by Sonnet, prompt text
(`summons_ask`, `attendee_line` — AN APPOINTMENT YOU KEEP) by the orchestrator.

- **[OI-3415]** **Roster race to watch**: the dialogue rail shows EVERY attendee (the client calls `talkTo` (async) then `setRoster` — if the roster snaps back to one soul, that is the race).
- **[OI-3416]** **Live model check (2026-10-11, the real IDLE_SUMMONS_STATIC + `summons_ask` on the 26B):**
  three souls (warm; opinion −35 and resentful; fearful, asked alone to the inn) all ACCEPTED,
  each in voice and naming the other invitees and the matter. The −35 soul came because the
  shared summons prompt weighs "to refuse the Count is to invite his wrath" — the ride lane
  shares it. If declines feel too rare in play, that is the summons prompt (Opus), not the ask.
  The HTTP scenario boots with `SOVEREIGN_NO_LLM=1`, so it proves the understudy path only.
- **[OI-3426]** **Later chapters (user, 2026-10-11):** venues in ANOTHER settlement for an APPOINTMENT (both
  sides travel). (Invitations by letter to far souls are now VISITS — `db/visits.py`, 11-05.)
- **[OI-3428]** NPCs never ask the lord to a MEETING (an appointment); they do propose VISITS by letter (11-05).
- **[OI-3429]** **Souls look ahead in TALK only (2026-10-11, 2cc9894):** THE DAYS AHEAD (`main.days_ahead_line`)
  and AN APPOINTMENT YOU KEEP (now from the yes, with the day) ride the dialogue prompt; the
  idle brain's snapshot still carries only today (`idle_engine` `special_day`), so a soul does
  not yet DO anything ahead of a date (prepare for a feast, seek a gift for a birthday).
- **[OI-3433]** The night check reads the START minute only: a meeting may run past bedtime (the composer
  warns, the server allows).
- **[OI-3437]** An answer's pulse-tick reveal (`appointment_engine._word_ticks`) is in memory: after a reload
  the stored `word_at` (a clock minute) stands, so on a frozen clock the answer waits for time
  to move.
- **[OI-3440]** A purpose over 140 characters gets FastAPI's own 422 (a list), not `{reason, message}`; the
  client caps the input at 140 so only a hand-made request sees it.
- **[OI-3442]** Calendar: only the lord's OWN journey shows (rider_fog masks the rest); the wergild deadline
  covers cases where he is accused or accuser, not where he sits in judgement; the "Morning
  court" row is listed on council and moot days too; the weekly office and market are left off
  the month's marks on purpose (they are in both lists).
- **[OI-3446]** Unchanged and still open: "Moots on the schedule" (the calendar SHOWS moot and shire days;
  nobody travels to them), the worship schedule epic (the day's order shows the chaplain's office;
  nobody else attends — `schedule_model.py` TODO), the ad-hoc council sitting with no EventNode.
- **[OI-3449]** Found in passing, not fixed: the loading hint "Accused before the hundred court…"
  (`game/src/ui/menu/hints.ts`) names the hundred court C&P removed.

## Clothes (clothes as values, merged 318744b + 8a69016)

- **[OI-3454]** Townsfolk who get their traits only when hired or enriched keep the traitless clothes they were
  first dressed in; there is no re-dress on trait arrival. The wardrobe panel's preview cache
  (`dressing._VIRTUAL`) is keyed without traits.
- **[OI-3457]** `outfit_store.station_of` counts faith clergy titles (Imam, Rabbi, Perfect…) only when a
  faith is passed. Callers without one (the portrait, the client's `station_kind`, eyeshot) still
  read an Imam as laity.
- **[OI-3460]** NPCs do not pack, and do not open or steal from other people's chests; only the lord does.
- **[OI-3461]** `describe_outfit` sentences are dense (up to 250 characters) and ride every NPC prompt that
  shows clothing. Consider a shorter form for prompts if token cost bites.
- **[OI-3463]** `main.py` still parses a `change_clothing` slot in the dialogue tuple (~:7114, :7203) and
  `parley_turn` ignores it: a dead slot kept to avoid a signature change.
- **[OI-3465]** Old curated prose generators in `portrait.py` are unused and could be removed.
- **[OI-3466]** Garment ids are stable 3D asset keys, waiting on the mannequin character work (the
  mannequin-* / body-studio-* branches are unmerged).
- **[OI-3468]** **Lustful cut (2026-09-29).** A Lustful soul's SEEN torso garment always shows a low neck or a
  close fitting (`TRAIT_DRESS["Lustful"]["show_cut"]`, `outfit_values._ensure_cut`), but only
  in a roll. Souls already dressed in a live world keep their stored set until re-rolled (no
  doctor re-dresses them; Elfgifu of Crowsnest in hartsvale still wears the loose rubakha). And
  `dressing.dress`/`redress` from the wardrobe does not re-apply it: a spare is close-fitted
  only by the dice (about 33% of a Lustful woman's, 51% of a Lustful man's since the base rate
  of the cut, below, multiplies Lustful's weights; raise Lustful's `fitting` close to 14 / 66 to
  restore the old 71% / 89% lean). Since wg-tweaks T5 a Lustful ADULT WOMAN's seen garment is
  always LOW-NECKED in a roll (`_low_tier`, `_hides_neck`: no rubakha/kyrtill/deel/cote when a
  gown offers a low neck, no tabard/gardecorps/caftan over it) — 100% for every lay station and
  faith. Not for a woman under arms (arming gambeson, hauberk, cuir bouilli: close-fitted only,
  about 40% of martial women) nor in an office garment (habit, nun's habit, Cathar robe,
  shaman coat: close-fitted only); neither offers a neckline, and none was forced. The
  wardrobe/redress path and stored outfits do not get the T5 rules either.
- **[OI-3482]** **A base rate of the cut for everyone, and faith garments not always worn (2026-09-29).** An
  adult with no dress trait now shows a low neck or close fit on about 22% of women (nobles
  about 28%: the base low neckline stacks with the new 12%, raise women's `loose` weight from 7
  to 9-10 for 25%) and 8% of men; a faith's essential garment (rubakha, kyrtill, deel, thobe,
  jewish_tunic, and the sash and shoes) is worn 60% of the time, a Zealous soul's 97%. Existing
  worlds keep their stored outfits.
- **[OI-3495]** The painter's anti-strap tail (`portrait.py` ~:1369, ", long sleeves, the shoulders covered by
  a linen chemise") rides every garb with no "sleeve" in it, a low-necked one included. Whether
  it damps a low neck, and whether Z-Image paints "close-fitted" on a rubakha or caftan, is
  unbaked (GPU contract).

## Intimate poses (branch `worktree-intimate-poses`, 2026-10-09; plan `plans/intimate-poses.md`) — leftovers


Leftovers:
- **[OI-3504]** `sess.bed_rolled_with` (the once-per-talk child-roll ledger) is not persisted: a coupling restored after a load
  could roll once more per partner.
- **[OI-3506]** An NPC speaker's own offer settled at a non-member (the `_hs_h.settle` block in parley_turn) still runs after the
  act loop — the same-turn hoist covers accepting an offer, not making one.
- **[OI-3508]** look_bench's `__sovereignBinds.stage` hook takes no `moved_by`; it falls back to variant_by as the mover.
- **[OI-3509]** InteriorTier reads moved_by through a local cast (`HeldPairMoved`); HeldPair now has the field — the cast can go.
- **[OI-3510]** Lap facing away is gated TENDER (like sideways); the user approved the split but did not rule on that one.

## Deeds, parley and bodies

- **[OI-3514]** **Street figures float** (`SettlementTier`, by design): an NPC sitting on the street ground
  folds in mid-air. Grounding street figures changes every street figure's look, so it needs A/B
  stills and the user's approval first.
- **[OI-3517]** **Bed poses** (lying, on top, underneath, hand in hand abed) read as one translucent sheet,
  because the cloak figure has no limbs. They wait on the mannequin figures.
- **[OI-3519]** The **spin** emote is a motion and has never been hand-tested.
- **[OI-3520]** `kneel_before_seated` in front of a raised dais would sink the kneeler's knees: the kneel
  uses floor height, and there is no floor-height query at a point.
- **[OI-3522]** A bare kneel's body line reads "kneeling", not "kneeling on the ground".
- **[OI-3523]** The riding column and toll halts offer no ground postures (the column body line forbids them).
- **[OI-3524]** Under fade to black, two NPCs may go straight from an embrace to lying together (accepted by
  the orchestrator; their scenes are unseen).
- **[OI-3526]** A carried attempt outcome aimed at a bystander who never takes a turn is lost when the talk
  closes.
- **[OI-3528]** NPC bribes move no coin (standing law), and there is no trade or price lane for an NPC's
  haggle or bribery aimed at the player.
- **[OI-3530]** An observed identity slip: an NPC once referred to herself by her own name (the S6 live run,
  2026-09-27). Not reproduced or acted on.
- **[OI-3532]** **A body's in-room moves reach the transcript, with gaps** (2026-10-06, `body-beat`). The lord's
  parley files an NPC's own seat, rising, turn away, step toward someone (`approach`, now a deed),
  a hold the move ended, a cup and a door as bare stage lines under HER name in `session_history`
  (`parley_turn.resolve_turn_steps`, `_body_deeds`), and the lord's chips likewise
  (`main._execute_player_tokens`). Left undone: `withdraw` (to the door) still writes no line
  anywhere; a bystander's routine pose change is left to the BODIES AROUND YOU block; a background
  scene's souls file nothing (its history is index-aligned with `npc_scene` bookkeeping); and the
  lines are not added to `witnessed_history`, so a soul's memory of the talk omits them.
  (`main._threshold_beat` now files under the lord's name for the same reason. The ROAD beat in
  `run_dialogue_generation` still files "Narrator" — the same `history[-1][0]` hazard, unfixed.)

## Doors (doors epic, branch `worktree-doors`, 2026-09-28)

- **[OI-3545]** **Page-at-the-door live smoke, phases 1–6, fail on `worldtick-clock` too** (baseline run
  2026-09-28, before the doors epic touched anything): the page never holds the seeker, the relay
  never waits on the lord's parley, and the interject carries no page (`backend/db/door_live_smoke.py`,
  `backend/db/door_engine.py`). Phase 7 (the knock) passes live. Re-run 2026-10-05 after the
  smoke's picker was fixed (it now skips souls under standing orders): still 11/18, the same seven;
  the seeker logs `seek:begin` but never reaches `idle_engine._stage_arrival`, where `try_intercept`
  (`door_engine.py` ~354) would hold him. Adding `/api/tick` to the wait loop did not change it.
- **[OI-3552]** Only the gaol and some town front doors carry iron locks. Fitting locks to high-value rooms
  (treasury, solar, muniment room) needs a world doctor, so it would take WORLD_REVISION 5 (and the
  gated castle-grammar doctor would move to 6).
- **[OI-3557]** The transcript stamps the player's true name for any stranger. It is fixed only for the
  across-door partner (`witness_view_of_turns`); ordinary talks with strangers still leak it.
- **[OI-3559]** An answerer who opens to a knock may invent a reason for the talk ("I have a message"), because
  THE DOOR clause says who knocked but not that the knocker came to her (`backend/db/door_words.py`).
  This is prompt polish, to judge in a playtest.
- **[OI-3566]** The caught-confront `opener` path in `/api/room` (the witness speaks first) is only
  typechecked, not probed.
- **[OI-3568]** A key-holder walking through a locked door passes without the lock changing; there is no
  "lock it behind you" as he goes.
- **[OI-3570]** The door swing, the barred-door chips, the knock and the through-door talk have not been
  hand-tested; the webdriver gate keeps pulse-driven NPC walks out of Playwright.

## Overnight batch 2026-09-29 (charge hook, pick window, prose guard, rival and lover)

- **[OI-3575]** **The lord's own written secret is told on the "you" page only** (`_spotlight_self_facts`,
  2026-09-29, at the user's request). No other lane is handed its text: not the one-call
  chronicle's dossier, not the charge lane, not a kin or officer page. What other pages DO say
  are the bonds he is party to: the charge page's hook lane names a lover or rival at the board,
  officers who are rivals, an officer who despises him, a kin rival or kin lover, and the house
  dossier says "(also your lover)": his secret affair can therefore appear by its bond even
  though its text does not. The player is entitled to know it, so that is not a leak; the earlier
  commit messages that say the secret "cannot surface anywhere else" / "never his own secret" are
  wrong on that point.
- **[OI-3584]** The charge page is written by a second LLM call (`_generate_charge_body`) after the chronicle;
  it adds one call to the intro. The chronicle's own charge is the fallback.
- **[OI-3586]** `reconcile_prose_to_sheet` catches only closed-scale words on shoulders/chest/arms/waist/hips/
  legs/feet. Synonyms ("slender hips"), adverbs ("rather narrow"), body_shape via "frame"/"build"
  are not corrected. It runs on new enrichment writes only: existing worlds keep their prose.
- **[OI-3589]** A picked HEIGHT still has no family window (noted 09-28).
- **[OI-3590]** hartsvale-41f890 itself is not repaired (Gerd stays rival and lover there). Reroll to see the fixes.

## Skin line (colouring runs in families, 2026-09-28, 832db7f)

- **[OI-3594]** The realm doctor's families (`ensure_rulers`' ruler/consort/children/parents/siblings and
  `ensure_noble_matches`' children) roll their first-glance ATTRACTION/FEAR (taste.py reads complexion and hair) before
  the forge's whole-graph skin pass settles them, so those rolls saw the pre-settle colouring.
  The sheets and portraits are correct. A per-title call inside `ensure_rulers` would close it.
- **[OI-3598]** Not founder-settled, so a tanned soul there may keep light hair: `ensure_physique`'s backfill
  of empty sheets (old worlds only), `main.py` materialize when a placeholder has no sheet, and
  `generator.generate_character` sheets used outside the forge. Every `insert_placeholder_char`
  mint is settled.
- **[OI-3602]** Existing worlds are not migrated (no doctor, by design: reroll). Hair and eyes do not inherit;
  only the tanned line's dark-hair rule is enforced.

## Kin ages (wizard custom family, branch `kin-ages`, 2026-09-28)

- **[OI-3607]** A female anchor's husband is named the father of her children only if he was 16 at the birth,
  but in custom families only (`population_engine._pick_coparent`). Every other family (random
  presets, lieges, courtiers) still hands a much younger husband a child born before he was 16.
  Lifting the `is_custom` gate shifts nothing in the rolls; it was held back only to keep this
  change from touching non-custom worlds.

## Wizard book (branch `wizard-book`, 2026-09-29)

- **[OI-3615]** **Legitimacy epic — the church route alone is wired (user, 2026-10-04: wanted, NOT high priority).**
  Since 10-04 a baseborn child's dossier carries a "Legitimise" button (`legitimize` key from
  `religion_mechanics.legitimize_offer`, present only for the lord's own `concubine_born`/`bastard`
  child) that calls the clergy's existing `legitimize` petition: 30 piety, clergy of the lord's faith
  under his roof, sets `birth_status = 'legitimized'` and refreshes his titles' heirs. What remains,
  designed in conversation with the user and modelled on how it was actually done:
  1. ~~Legitimation by subsequent marriage~~ - DONE 2026-11-06 (paternity epic P5b,
     `religion_mechanics.wed`): the couple's common bastards are raised, adulterine ones excepted by the
     Secret Child deed's `married_other` fact. Gap: a sire married to ANOTHER at conception is not
     recorded, so his child by an unwed woman is not treated as adulterine.
  2. **The council decides the succession, not the stain.** Today a legitimised child stands by age
     (`death_engine.order_heirs`), so an elder bastard silently leaps a younger trueborn son. Make that
     a STRUCTURED council motion ("That <child> stand in the succession" — a fixed motion kind, never
     free text read by a classifier): carried → ranks by age; lost → legitimised but ranks behind every
     trueborn sibling (the Beaufort clause, *excepta dignitate regali*). Councillors divide by opinion of
     the lord, faith, and which heir they back; the displaced heir (and his mother) take a grievance
     either way. The division prompt is the orchestrator's to write.
  3. **Atheism has no route.** `petition` gates on `clergy_near(rid)`, and an atheist house has no
     clergy title, so an atheist lord can never legitimise; Atheism's succession law excludes the
     baseborn. The council route (2) would be its only door. (Inferred from the gate; not probed.)
  4. **NPC lords never legitimise.** Recommended: only when they would otherwise have NO eligible heir
     (historically when it happened — João of Avis, the Beauforts), with a news line for the realm.
- **[OI-3637]** **With BLANK tastes, the lover of a lover's child can be much older than the lord.** Since 2026-09-30 a
  lord who set tastes in the wizard gets no lover outside them (`population_engine._player_lover_matches`, a
  gate at all four forge sites — one less lover rather than a mismatch). With blank tastes
  `_player_lover_rank` still ranks by attraction alone, with no age preference: a 36-year-old lord's forced
  lover was 60, 57 and 46 across three forges. A soft preference for a lover within ~15 years of the lord
  would read better; left as a design call.
- **[OI-3643]** Ledger/tree detail: the Kin tree names concubines "Concubine 1" and the lover is never named (the lover is
  rolled at forge time, so the wizard cannot know her); and below ~1500x850 the book has no compact tier (the
  right page scrolls inside itself, the tree box has a 140px minimum).

## Shared-connection transactions (2026-09-28, keep-entry freeze fix)

- **[OI-3649]** `world_api._conn` is ONE Kuzu Connection shared by every request thread, the idle pump and the
  enrichment/warm threads. In Kuzu 0.11.3 any failing statement inside an open explicit
  transaction rolls it back, including one issued by ANOTHER thread, and COMMIT then raises
  "No active transaction for COMMIT". That is what cost a keep's hire its heads; the hire
  (`household_generator.ensure_castle_household`) now runs without BEGIN/COMMIT and heals on the
  next call. The same hazard remains in the explicit transactions of `castle_grounds`,
  `death_engine`, `finance_engine`, `generate_on_demand`, `generate_rulers`, `population_engine`,
  `war_engine` and `world_doctors`. A second Connection is not the cure (every other writer then
  fails "Only one write transaction at a time"). Each needs its own look: drop the transaction
  where the writes are self-healing, or serialise its writers.

## Keep first visits (2026-09-28, after the batched staffing and the background prestaff)

- **[OI-3662]** Entering a keep whose Structure was never built still builds it on the visit
  (`generate_on_demand.ensure_poi_structures`, inside BEGIN/COMMIT): ~3.2 s at Great Fell Keep even
  after `world_api.prestaff` staffed it. The prestaff deliberately stops at the grounds because
  background work must not open a transaction on the shared connection (see above).
- **[OI-3666]** `world_api.prestaff` is fed by planned journeys (confirm, set-out, edit route) and by the intro
  chronicle's spotlights. Not covered: a "simply travel there" walk too near to plan, NPC journeys,
  and a homeless spotlit soul (main._spotlight_home_fort falls back to the lord's capital; the
  prestaff only adds the lord's own keep).
- **[OI-3670]** A keep staffed BEFORE its interior exists (Great Fell Keep: 77 heads, all anchored on the
  Fortification node) gets zero station edges and zero below-stairs bonds, because
  `ensure_station_relations`' full pass and `ensure_staff_bonds` only enumerate STRUCTURE-anchored
  staff; yet `station_rel_v1` / `staff_bonds_v1` are set on the fort blob, so neither pass runs
  again after the staff are re-homed into rooms (until some later top-up hires a head). Pre-existing (same with the pre-2026-09-28 code);
  not changed here because the edge-identical rewrite had to keep it.

## Opening hook (2026-09-29, phase 1: feud and exposed; `db/opening_hook.py`)

- **[OI-3679]** Phase 2 kinds the user asked for are not built: "before my father died he did X" and a ruler
  threatening the border. Each needs a fact in the graph before a line may assert it (a dead
  parent's deed; a border rival with a stance). The seam is `opening_hook.KINDS` / `plan` /
  `describe` and the county blob keys `issue_kind` / `issue_cast` / `issue_trait`.
- **[OI-3683]** An exposure says "now known to the whole hall", which the graph does not hold:
  `secret_store`'s `known_to` has no writer (the exposure door, secrets epic M2 is blocked) and
  the pair's own secrets and every NPC's prompt still treat the affair as hidden. Nothing is
  written for its consequences (no piety, opinion or drama beat), by design.
- **[OI-3687]** An NPC-to-NPC affair is listed on no dossier page (`character_dossier` shows a lover only when
  the lover is the lord), so an exposure reaches the lord's dossiers only through "What they
  hide" (`KNOWS_FACT` 'secret', via 'opening'), which needs the party to hold a secret text.
  Both parties are forced to the eager tier so they do, unless the model fails them.
- **[OI-3691]** An exposure is rare: eligible in 10 of 30 offline forges (33%) and dealt in 5 (a feud in 19).
  To raise it, deal a scandal to a board member at the forge, or weight the kind draw.

## Vampires (branch `wg-tweaks`, 2026-09-29; plan `plans/vampires.md`)

- **[OI-3696]** **NPC vampires essentially never TURN anyone.** A turning needs the model to choose `feed` with
  `feed_kind: turn`, but the thirst lane (`_feed_forced`, below THIRST_FORCE) feeds them first and
  asks for no kind; in two live runs (`db/vampire_scenario.py`) the model chose `feed` 0 times.
  If the user wants NPC turnings, the forced lane needs a rule of its own (e.g. a lonely vampire and
  a soul it is fond of). The per-roof cap is 2 (`vampire_balance.FORT_VAMPIRE_CAP`).
- **[OI-3701]** A bite on a soul who already carries a `Wounded` card from another source (reckoning) leaves the
  old card, so the "bite at the throat" card never shows (`add_temp_trait` keeps one per name).
- **[OI-3703]** `temp_traits_engine.tick_temp_traits` retired (2026-10-28, `db/conditions.py` owns daily wound and sickness progression); Drunkard off-screen bouts unbuilt.
- **[OI-3706]** The sun is checked hourly and on idle pulses; clock writes that skip both (the war field, a
  journey's arrival) do not check the hours they skip.
- **[OI-3708]** The dossier's "Aged N" is the TRUE age; the portrait and the body show the turned age.
- **[OI-3709]** `vampire_scenario.py` starts llama-server itself from the main checkout with flags copied from
  `PERF_MODES["performance"]` (a worktree has no `models/`); it will drift if main's flags change.
- **[OI-3711]** **V9 identity masks (a bite's talk).** A victim masked from an unseen biter
  (`name_knowledge.mask_identity`) still reads the SCENE block's roof facts ("This roof is the
  private home of: Count ...", "... sleep(s) here") — a fact of the place, not the face, but a
  model may infer him. The entry reason is FIXED (main.BITE_ENTRY_MASKED / _KNOWN, 09-29). The player's masks lift only when the next talk opens through `/api/chat`
  (a hail- or NPC-opened talk keeps them until then).
- **[OI-3716]** **Rumour clocks with no listener.** murder and bite set an event's `rumor_t0`, but NPC-to-NPC
  gossip is SHUT (drama_engine `RUMOR_TOPIC_ODDS = 0`, 2026-09-03). A cleanup was proposed to the
  user 09-29 (a status header in drama_engine.py + an AGENTS.md line + comments that claim spread).

## Nursemaid (merged into `wg-tweaks`, 2026-09-29)

- **[OI-3724]** Children aged 5-6 keep no room by day, so their nurse follows the family's day.

## Forge lovers (2026-09-30: NPC 80/40, looks gate, servant lover)

- **[OI-3732]** The forge's NPC couples are 80 one way and 40 the other; every IN-PLAY NPC lover site still has
  its own thresholds and was left alone: `household_generator` below-stairs lovers (~:1807),
  `drama_engine` arcs (:238, :328), courtship (:3273) and affairs (:3283), `romance_engine` (:509),
  `reckoning.elevate_lover` (:678). Say if the user wants them brought to the same rule.
## Housekeeping


- **[OI-3746]** Unmerged branches deliberately kept: `mannequin-bake` / `-clothes` / `-heads` / `-view`,
  `body-studio-model` / `-page`, `worktree-anny-spike`, `worktree-backend-crash-faulthandler`,
  `worktree-garment-build`.

## Room entry (branch `room-entry`, 2026-10-04) — what the threshold preload does NOT cover

The preload (`db/room_preload.py` → `adjacent_presence[].preload`, placed by InteriorTier
`placePreloaded` / placeLive `'preload'`) covers same-storey neighbours of the room the last read
was taken in. Still on the old path (souls appear when the room's own read lands, fading in):
- **[OI-3756]** the exterior → interior first entry (`staticWisps`, the boot roster);
- **[OI-3757]** stairs: a room on another storey is never preloaded. (Since 10-21 a cross-floor walk is walked
  room by room like a same-floor one — one travel per threshold, the view cut at the stairs leg —
  so its rooms DO update as they are crossed; the stair room beyond the cut simply fades in on its
  read. A LED cross-floor walk and a route past `ROOM_PATH_CAP` keep the old single travel.);
- **[OI-3761]** a multi-room walk's rooms beyond the first neighbour, unless an intermediate leg's own read
  lands (carrying that room's neighbours) before the next threshold;
- **[OI-3763]** a door the player cannot open (locked/barred) is not preloaded; a refused door rolls back.
Also: `mood` is not in the preload (a soul's colour eases in when the room's read lands — no
movement); a dark far side is preloaded as shapes, fail closed, and the player's own carried light
may then name them on the room's read. Cold cost ~18 ms per preloaded neighbour per clock minute
(memoised per room per minute, ~4 ms on a hit) — see `room_preload_probe`'s COST line.

**Walk halted mid-route (Argon, 10-21, pre-existing, not fixed).** `walkToRoomAndEnter`'s per-room
loop returns straight out of an unreached or stopped leg (`if (!reached) return`, the
`!walkIsCurrent` returns) instead of breaking to the post-`finally` settlement, so a walk stopped
rooms short of its goal skips `walkMeter.settle()`, `sovereign:moved`, `announceTimeAdvance` and
`wakePulse` (the passed legs' own `.then` reads still land). Seam: break, await `pending`, settle
on `enteredRoom` (the halted block already does, since 10-21).

**Off-hours souls in the leisure rooms are told "Resting" (Argon, 10-21, not fixed).**
`schedule_model.castle_activity` answers "At leisure" for the off-hours bed-corner share only when
`by_role` is passed; `main.castle_time_activity` (~5464), `room_preload` (~198) and
`masked_presence` (~174) call it without, so a soul `castle_room_target` put in a parlour or
gallery reads "Resting" (stance `rest`) there. Since 10-21 "At leisure" seats, so passing the
fort's pools would sit them on the room's benches, and they would rise for the lord.

**Who rises for a RULER (design question for the user, 10-21).** `InteriorTier` reads the player
as rank 4 (`is_noble`) or 2 and `courtesy.COURTESY_GAP` is 2: servants and commoners rise for a
lord; officers, clergy and noble kin do not — the documented intended feel. A sovereign (rank 5)
would also raise the officers (3) if the player's real station were shipped on `/api/room`.

## 2026-09-30 batches (merged 30a8fbe, 336a85a, df55ae9) — open

- **[OI-3790]** Replay test not run: 20 replays of the Gunnora swap prompt, old wording vs the new "you (Name), speaking with" / "(to you)" tail, needs llama on :8080.
- **[OI-3791]** `/api/parley/allow_join` has no client caller (orphaned since doorway queuing was removed).

## Idle prompt v2 (merged 13a87be, 2026-10-06) — what is left

Plan and design record: `plans/idle_prompt_v2.md`. The idle decide prompt is one menu
(`idle_engine.IDLE_STATIC_RULES`) plus a headed-prose dossier (`db/idle_render.py`) built
from `_snapshot_context` / `db/snapshot_facts.py`; per-soul choices and the age-gated
licence ride the end of the user message. Sending out at a private hour (`db/send_out.py`);
scene budgets per tone, told to the speakers (`npc_scene.SCENE_TONES`, `DATE_TURNS_EACH` 8);
another soul's heart is a READ (`feel_words.read_of`). Full suite 173/173 before the merge.

- **[OI-3802]** **Things to watch** (feel and prose cannot be automated): the brood rate (the
  A/B bench on a probe world went 0 -> 8 of 60 picks once brood was described as "the honest
  choice when nothing calls you"; reword if it is a sink); whether strong-trait souls play too
  safe under the trimmed adult licence (the user's original wording can return in the licence
  slot, verbatim — never the static prefix; `.claude/review/user_prompt_tweaks_1006.md`);
  whether seek_person's longer errand scenes (7 a side) earn their length.
- **[OI-3808]** **The idle soul's own memories are third person.** The chronicle `doing` line ("Angharad of
  Cinderfall keeps to the lord's word…") is stored as the soul's memory and read back by both
  the idle prompt and the dialogue's short-term memories (which it also floods: up to 12
  near-identical lines, no dedupe, `main.py` ~5688). Fix at the writers: a first-person memory
  line beside the chronicle line, and a dedupe in the dialogue's STM reader.
- **[OI-3813]** **The first glance happens on MEETING, not on sight** (`acquaintance.py:93`, at HAS_MET), so a
  stranger across the hall feels no attraction or fear yet. Decide whether it should fire on
  first sight in the same room.
- **[OI-3816]** **A read is "nothing to read" when a feeling is exactly 0** — the dialogue's relation reader
  cannot tell a missing edge from a zero. Rare; fine unless it shows.
- **[OI-3818]** **Scene pacing**: one scene line per pulse and per game-minute, so a background talk shows a
  line every ~10-20 real seconds although each LLM call is ~3-4 s (10-06 session log). Consider
  more than one line per pulse when no one is waiting on the slot.
- **[OI-3821]** **The "X likes that" notice is the player's only** — in an NPC scene the other soul sees the
  spoken lines and its read of the speaker, never a notice. A visible reaction beat would be a
  new mechanic, if wanted.
- **[OI-3824]** **The prompt editor's idle preview is mock text** (`prompt_catalog.py` ~1070, the user's
  workbench): it renders a hand-written user message, and sends the licence when the age is
  unknown. Point it at `idle_render.render` on a real snapshot. It also cannot edit the
  per-soul choice texts (`idle_render._tail`, `FEED_CHOICE_TEXT`, `PHYSICIAN_CHOICE_TEXT`), and
  its save drops the code comments beside the constants it rewrites.
- **[OI-3829]** **`flirt` is built (2026-10-06, `idle-flirt`).** `idle_engine._execute`'s `flirt`
  branch opens an `npc_scene` with tone `flirt` (5 a side, `SCENE_TONES`), love +10 / social +10 to
  the flirter only, on a scene that really opened; the lord as target becomes a `seek_person`
  approach; the minor fence bars it at the same door as `seek_intimacy` (and `ROMANTIC_TONES`
  backstops `open_scene`). Watch: whether the five-line scene reads as play and not a speech; that
  a pair with an active courtship arc whose date is DUE gets the date dressing instead of the flirt
  tone (any tone does, by design — the fill is still paid); and DECIDE whether a flirt's
  reckoning may make lovers (`sess.bar_lover` is set for a proposition only, so a flirt's verdict
  can still `elevate_lover`, as a plain talk's can).

## The conductor, phase 1 (branch `conductor`, 2026-10-06; plan `plans/conductor.md`) - leftovers

- **[OI-3843]** **The HTTP scenarios were not re-run** (they need llama up): `scene_walk_scenario`,
  `courtship_date_scenario`, `idle_loops_scenario`, `parley_first_scenario`, `tow_scenario`,
  `wild_scenario` still pulse every 5.2 s; a scene line now lands one pulse AFTER its prompt is built,
  so a scenario that counts "lines per pulse" from a cold start sees the first line a pulse later.
- **[OI-3847]** **One model call is still buried in the BUILD half** of a scene line: a soul's FIRST line ever
  writes her sheet (`db/soul.ensure_soul`, "a one-time ~3s write", called from
  `run_dialogue_generation` ~5360) on the request thread, under the pump lock. It always did; it is
  once per soul and the pipeline does not make it worse, but it is the one place a pulse can block
  for seconds. Moving it onto the pipeline (write the sheet as its own job before the soul's first
  line) is the structural fix. (conductor_probe answers that request with an error so the writer
  falls back; the probe is not testing it.)
- **[OI-3862]** **Seven probes reach a live llama-server despite SOVEREIGN_NO_LLM=1** (measured 2026-10-14 with
  a fake server on :8080 naming each caller): act, door_law, drink, membership_block,
  parley_invite, street_body, venue_coin, 14 requests in all, every one /v1/chat/completions from
  an engine path that never reads the flag: the dialogue turn, the conversation-memory summary,
  the soul writer (enrichment) and the idle will. So their results can depend on whether a model
  is up (parley_invite and venue_coin are known to go red with one). `run_probes.LLM_PROBES` runs
  them one at a time; the structural fix is for those paths to honour SOVEREIGN_NO_LLM (or the
  probes to stub the client), after which the table can empty.
- **[OI-3870]** **war_probe's gate sections are slow in their own right** (measured 2026-10-14, solo, before the
  statement cache reached the probes): W 267 s, X 257, E 229, V 205, R 183, T 183, D 159, Y 154,
  S 146, U 124, Q 102, P 102, I 95; 59 `world_restore` calls at ~6 s each are ~13 % of it; the
  rest is real daily-pass work, heavier since the AI war rate went up ×10. Section D's 5-year
  march overlaps the (now soak) decade; shortening it is the next cut if the suite needs one.
- **[OI-3875]** **Two unchecked claims from the 2026-10-14 Argon review of 91b9473** (its two checked findings, the
  hidden-trait overwrite and the ruling-house placeholder body, were FIXED on `probe-tidy`; see
  temperament_probe T7): `level_up.level_up_child` never sets `outlook_rolled`, and the rev-8
  `temperament.backfill` misses heirs of a childless ruler (no HEIR_TO edge). Check before relying on either.
- **[OI-3879]** **A dealt ruling-house soul's physique sheet ignores its physical traits** (Argon review, 2026-10-14;
  true before 91b9473 too): `insert_placeholder_char` rolls the physique at mint with no physical traits,
  and `_ondemand_context` keeps that sheet (`pre_physique or ...`) after rolling the traits, so a Giant,
  Dwarf, Albino or Hunchbacked ruler has an ordinary body sheet. `physique.reconcile` only re-checks fields
  a change touched, and a full re-roll would undo the kin skin-line harmonisation; the fix is a trait
  application that moves just the locked fields.
- **[OI-3885]** **siting_probe e2e village spacing failed once under a -j 12 run** (2026-10-14) and passed on
  the re-run; watch it for flakiness.
- **[OI-3887]** **Prose still changes the world in a few kept lanes (law 1, `docs/deed_channel_contract.md`)**: the
  NPC prose lanes with a structured replacement are all removed (posture nets, then on 2026-10-06 the
  follow-agreement, lead/destination and whisper sniffers and the push-back "?" net after an accepted
  fetch; the `follow` / `lead` / `go` acts, the `voice` key and `order_response: defer` are their
  channels). Kept, because they do no world change or have no structured replacement; say which
  should go:
  - `dialogue_actions.infer_missing_brackets` (an emote animation from narration, no world state,
    `parley_turn` ~2125; the user kept it).
  - The NPC-only bed referee (`parley_turn` ~4030, `sniff_acts=True` from `npc_scene`; `bed_referee.
    classify_consummation`): an LLM reads two souls' prose and rolls a conception. No handshake
    exists between two NPCs, so there is no structured channel to move it to.
  - The name / fact / voice scan (`parley_turn` ~4287: `name_knowledge.scan_text_for_names`,
    `scan_text_for_facts`, `voice_unmask`): who learns whose name or which fact from words said
    aloud. Knowledge, not a deed; an introduction is words.
  - The bystander named in speech (`parley_turn` ~4436): a spoken name arms ONE bidding round, never
    a seat (`sess.named`). Turn-taking, not a move.
  - `idle_engine` pastime (`_execute`, ~8258): the soul's `reasoning` / `doing` is searched for which
    of her likes she gave the hour to; the prompt asks her to name it there, and a deterministic deal
    follows when she does not. Flavour of an hour, not a move.
- **[OI-3913]** **Deeds that lost their only door with the solo box (2026-10-06).** Nothing replaces these; each
  needs a chip (an id from a menu, never a word) before it exists again. In order of what is left of
  it in the code:
  - **The private hour** - the resolver's `release` flag opened `deed_engine._spend_private_hour`
    (ten-minute strides, so a knock or a soul walking in cuts it short; watchers remember; a
    pro-rated love fill; `release_fill_for`, the `RELEASE_*` lines). The machinery is KEPT in
    `deed_engine.py` with no caller. A chip needs: a menu row (self wheel / bed station), a route that
    refuses mid-parley and on game-over as `/api/solo/act` did, clears any pastime, calls
    `_spend_private_hour(M, player, <one fixed line of narration>)` (fixed text is allowed for
    narration, never for a spoken line) and returns the clock, the events and the lord's bars
    (`player_needs.attach`) for the client to apply.
  - **A rolled physical attempt at nobody** ("climb the curtain wall", "force the chest", "leap the
    gap"): `classify_deed` typed it agility / might / sneak with a difficulty tier,
    `challenge.roll_challenge` rolled the keyed die, and a band-performed narrative plus a witnessed
    `player_deed` EventNode (eyewitness rumour + memory, and the lord's own journal line) followed.
    All of that is DELETED. A chip needs: attempt rows built like `db/deed_menu` (a climbable wall, a
    stuck door or chest in the room: ctype + tier + target id), a route that calls `roll_challenge`
    and writes a fixed line per band (no model), and the witness/journal write re-done on top of
    `drama_engine._witness_memory` / `player_api._write_player_memory`. (The lock-pick, sneak and
    social-attempt chips are separate and still stand.)
  - **A typed activity that filled the lord's bars or moved his stats** ("I train with the men",
    "I study the psalter", "I inspect the stores", "I take an hour to myself"): the resolver model
    priced minutes, stress / piety / health / gold (clamped to 720 pence a scene) and which of
    hunger / energy / ease / purpose it served (`DEED_EASE` 15, `DEED_PURPOSE` 15, a carried roll 10,
    the act lane's own `DEED_ACT_EASE` 5 for a posture). What is left: eat / drink / sleep, the wild
    menu, council motions and dooms, and the Wait menu's "Wait while doing..." (an occupied wait,
    free text that is itself a pastime lane - see `db/pastime_engine`). What is gone: any ease or
    purpose fill by a plain deed, and a quick prayer's piety (the altar's "Pray here" is only a kneel).
    A chip needs: a station verb per bar with fixed minutes and a fixed stat line, e.g. "Set to work"
    at a work station paying `needs.fill(purpose=)`, "Study" at a desk, "Pray" paying piety.
  - **The household's reaction to a lord alone** (`evaluate_npc_reaction`: an `urgent` bystander
    forced a parley, a `casual` one offered "Hear them out"): gone with its model call. That was a
    bystander's act, not the lord's, so the way back is the conductor reading what souls witness
    (`db/eyeshot`), not a lord-side chip.
  - Leftovers with no caller, left in place (not part of this removal): `db/act_match.match_act`
    (the typed-prose matcher; only probes use it now - `act_probe`, `light_probe`, `pose_probe`,
    `body_truth_probe` pin it); `pastime_engine.begin_from_deed` (the sleep handoff); the
    `line_editor` `deed` channel and its prompt note; `sleepHere`'s `suggest` argument in
    `InteriorTier` (only the typed-sleep route passed it).

## The conductor, phase 2: the league in rounds (branch `cond-rounds`, 2026-10-06) - leftovers

- **[OI-3955]** **Still on the pulse metronome (deliberately, none spends a round turn):** the forced-needs lane,
  the mail lane, a courtship date's cooling/holds (`_cooling`, `_cooling_left`, `_held_dates`) and the
  obedience turn of a soul under someone else's order (~one per 45 pulses). On a frozen clock each can
  still repeat at that rate; none is a visible action, but the obedience ledger fill in particular is
  "hours of keeping an order in minutes" for an AFK lord. Gate them on game time too if that matters.
- **[OI-3960]** **The urgent extra turn covers a letter in hand and a fresh grievance** (a quarrel/insult/duel beat,
  victim side) only. A summons, a caught skulker and a door ask have their own lanes, outside the
  round, so need no jump. A soul released with `urge` + `next_after = now` (parley exit, council
  close, errand/door release) is NOT an urgent jump: she ranks high but waits for the next round if
  she has already had her turn in this one - say if the council's one-on-ones should jump.
- **[OI-3965]** **`ROUND_MIN = 10`** (`conductor.py`) and **`FEET_MS = 6000`** (the beat while only feet are
  afoot) are guesses; tune by playtest. A round is opened from the PULSE only (the tick no longer
  calls `pump`), and measured from the game minute at which it opened.
- **[OI-3968]** **"Quiet" (the 20 s beat) is now the common state**, so anything that rides the pulse must say so:
  `idle_engine._lanes_afoot` keeps the 6 s beat while a walk/hunt/tail/lead/summons/door ask, an
  errand, a door play, a staged approach, a waiting directed line, a standing muster or a soul whose
  talk-memory is still being written exists. A pulse-delivered lane that is NOT in that list (word by
  mouth, the valet's hello, travel's pulse-counted runners before the muster stands) now sees up to
  20 s of latency while the keep is otherwise quiet - check each by hand.
- **[OI-3974]** **The HTTP scenarios (`tow_scenario`, `wild_scenario`, `courtship_date_scenario`, ...) were not
  re-run** and some pump the same soul repeatedly on a frozen clock, expecting the old pulse-tick
  cooldown to re-pick her: under rounds she acts once per round.

## Intimacy and lovers are deeds (branch `intimacy-epic`, 2026-10-07) — leftovers

- **[OI-3982]** **Occupancy names are true names** (npc_scene._awake_others_in_room): not masked by what the
  arriving souls know.

## Separate chambers + the favourite's bed (10-06 evening, 8f4646f and after) — leftovers

- **[OI-3989]** **Past-hour reconstructions ignore the favourite**: `drama_engine` (~1944), `idle_engine`
  (~990), `sneak_state`, `death_narrative` and `post_engine` call `castle_room_target` with her
  real SLEEPS_AT, so "where was she last night" says her own chamber while the live pass had her
  in the lord's room. One shared night-bed helper would fix it.
- **[OI-3997]** **Co-wife jealousy has no mechanic of its own**: `drama_engine._spouse_of` keeps jealousy
  first-wife business (`LIMIT 1`); the favourite's memories are the only seed of rivalry between
  wives and concubines.

## The room sees hands, even under a whisper (10-06, branch `worktree-agent-aa229b20a8b3c0ba9`) — leftovers

- **[OI-4011]** **A non-whispered talk's body-move lines never reach a bystander**: a seat taken is told to the
  room by `act_engine` itself, but a turn away / shift / step toward someone (`_body_deeds`
  lines from `bind_gate`) reach a bystander only under a whisper (the new `tell_the_room` door,
  `unless_heard` so a seat is not told twice). Outside a whisper the bystanders get the speaker's
  whole turn (`response_text`) and not these lines.
- **[OI-4016]** **An NPC's `touch` has no love fill or unwanted-hand stress.** Only the lord's chip
  (`_execute_player_tokens`, `tender_fill` / `TOUCH_UNWANTED_STRESS`) pays a tender hand; an NPC's
  stroke, caress or peck at the lord or another soul is narrated and remembered by the room but
  moves no love bar and costs the touched soul no stress.

## Overnight 10-06 (merged fd7dc36): idle loops, courtship, the lord's talk first — leftovers

- **[OI-4023]** **`SOLO_BARE_GO = True`** (parley_turn): an NPC's bare `go` in the lord's talk is her own walk, not
  a "Follow to X" chip (the page used bare `go` 5 of 6 times when sent on an errand). One switch.
- **[OI-4025]** **Valet respite** ends only by `page_attend`, any order, or 60 game minutes - not by an errand
  fetch or a parley admission. Door-lingerers at a close get no respite or self-avoid.
- **[OI-4027]** **Date talk still spars in metaphor** for a dozen turns before it moves (overnight live run:
  mud/stars/storms, then a walk, then a touch). The per-date aims helped; tune by playtest.
- **[OI-4034]** **Quit mid-date**: settled without a model (fallback verdict); a final meeting is deferred, and a
  bed rolled mid-scene before the quit is recorded as undecided (no lovers minted).
- **[OI-4036]** **Sorcha and Morag of Merecombe** began a courtship arc in netherbyholt (the Count's wife and his
  sister?) - check the kin edges / affair rules there; `begin_arc`'s `_close_kin` did not stop it.
- **[OI-4040]** **Plots against the lord**: design draft at `plans/plots-against-the-lord.md`, five questions for
  the user at its end. Until then a scheme at the lord is a knock at his door.

## The conductor, phase 3 (branch `cond-bubbles`, 2026-10-06; plan `plans/conductor.md`) - leftovers

- **[OI-4045]** **`/api/scene/listen` is a retired no-op** (kept answering `listened: false`); the client has no call
  to it. Delete the endpoint once nothing outside the repo's own scripts could be calling it.
- **[OI-4047]** **`scene_thin_live_smoke.py` was re-pointed, not run** (needs llama and a booted world): it drove the
  watched talk with `/api/scene/listen`; it now pulses and checks the pulse's `scene_talk`.
- **[OI-4052]** **The room payload's `ambient` still carries a live scene** (`drama_engine.ambient_for_room`): nothing
  on the client reads it any more (`playAmbient` ignores `kind: 'scene'`). Drop it from the room
  payload when someone next touches that function; `talk_scene_probe` pins it as it stands.
- **[OI-4055]** **A pulse-less moment drops stale bubbles**: lines queued while the client sent no pulse (a menu, a
  long walk) older than `npc_scene.TALK_STALE_S` (60 s) are not shown, and only the last three are
  kept; so a long pause can skip lines of a talk the lord was in the room for.

## The conductor, phase 4 (branch `cond-join`, 2026-10-06; plan `plans/conductor.md`) - leftovers

- **[OI-4071]** **What a soul "heard of the lord's talk" is a heuristic at the edges.** `main.witnessed_history[cid]`
  already holds only lines said while she was in the room's cast (and no whispered ones), but it is
  cleared only when a scene ends, so `idle_engine._lord_talk_overheard` tells her the tail of THIS talk by
  a silence rule (`LORD_TALK_GAP_MIN`, 30 game minutes) - a long talk with a long silence in the
  middle reads as two. The NPC scene's record (`line_ears`) is exact.
- **[OI-4076]** **A scene holds at most `MAX_SCENE_SPEAKERS` (4) speakers**; a table of more the lord leaves keeps the
  rest in `sess.members`, listening (as before). A talk of more than two never walks (`_two_hander`).

## The conductor: the multi-person parley gate (branch `mp-pause`, 2026-10-06) - leftovers

- **[OI-4081]** **The gate** (user, 2026-10-06; `parley_session.multi_live()`, closed per pump by `idle_engine._mp_gate`,
  backstopped in `tick_engine.queue_background`): while the lord's parley holds TWO OR MORE NPCs - the
  circle that bids every turn, `select_speaker`'s `len(active_npcs) > 1` - the idle engine starts no new
  background MODEL job of any kind: no scene line, league decision, witness / summons / door answer, mail
  reply, word draft, enrichment or warm-up, valet hello. Why: his bid round (`run_unified_bid_query`) runs
  on that same slot, on his critical path (`/api/chat` waits for it), and queued 3-4 s behind whatever the
  conductor had in flight. A job already in flight finishes and is applied as usual; feet, hunts, doors,
  errands, needs and the inline turns go on; the league's round is frozen (neither opened nor spent) and a
  live scene resumes line by line when the gate lifts. **A one-on-one is exempt** (the user's 2026-09-27
  rule: background life goes on while he types), even when it occasionally runs a bystander bid round.
  Monitor lines: `[conductor] multi-person parley: background held` / `... resumed`.
- **[OI-4092]** **A scene's closing tail is not gated**: a line already in flight when the gate closes is applied as
  usual, and if it is the line that ENDS the talk, the close still fires its reckoning thread and (for a
  courtship date) the romance verdict model call (`npc_scene.close`). Rare (one scene, once); gate those
  two with `parley_session.defer_while_parley` if the log ever shows it hitting a bid.
- **[OI-4096]** **Parked work is released when the parley ENDS, not when it drops to one NPC**: an enrichment parked
  by the gate (`defer_while_parley`) starts with the rest of the drain once the lord's talk is over, as
  every enrichment already did.

## 10-05 playtest fixes (merged 28aa853)

- **[OI-4105]** **`InteriorTier.playTurn` (~17049)** calls `ctx.api.chat` directly, outside `parley.ts`, so it
  gets no emote/notice lines. Looks like a debug path; confirm and route or delete.
- **[OI-4107]** **Feelings day tally is in memory** (`dialogue_actions._FEEL_DAY_NET`): a restart forgets
  today's spent allowance. Persist it in the save snapshot if it matters.
- **[OI-4109]** **Uncapped feeling writers**: handshake feeding (`_apply_stat`, +3), violent-contact stress
  (`affect.feel`). Deeds, not talk; left uncapped on purpose.

## Scene walk (branch `scene-walk`, 2026-10-05)

- **[OI-4129]** **Two guards the brief did not ask for** (`npc_scene.WALK_TOPUPS_PER_SCENE` = 3, and the
  same-name rule in `_propose_walk`): the live run had a date lead itself from garderobe to
  garderobe four times in forty pulses, each arrival topping the turn budget up again, and the
  lord's clock (the only one that ends a scene by time) standing still. Only a talk's first three
  arrivals now buy turns; later walks still work. (A cap on WALKING was tried and read worse: the
  souls kept saying "almost there" with nobody moving.) Lift or tune them if they read wrong in play;
  the real cure may be a distinguishing name for rooms (the prompt lists every garderobe as
  "Garderobe").
- **[OI-4137]** **Not built**: a scene with a third soul in its session (a parley handed off) never walks; the
  follower is not a `follow` tail, both souls step in lockstep on the same route; a barred door or an
  errand that takes one of them closes the scene (reason in the monitor's `scene:close` row); the walk's
  narration lives in the room's transcript and both souls' memories, not in `sess.history`, so the
  reckoning's referee reads the words and not the stage directions.

## 10-01 playtest fixes (branch `worktree-solar-lead`)

- **[OI-4145]** **A lead to the lord's own solar** no longer dies at its door: `idle_engine._advance_leads`
  lets a leader who is walking WITH the lord through a door of his own room, mirroring e77a171.
  The floor-to-floor teleport loop the user saw afterwards was NOT explained by the log. It is
  assumed to follow from the dead lead. Watch for it.
- **[OI-4149]** **"Leave us" at someone outside the talk is immediate** (`main.py` `post_chat_turn`
  `_dismiss_one`): an avoid order, `_exit_destination`, `set_npc_live`, and no draw-in or floor
  bid. Targets resolve against the whole room, placeholders included. The picker offers
  "Everyone not in the talk" (`@outsiders`) and "All servants" (`@servants`, by
  `lamplighter.SERVANT_ROLES`, members included). The lord's word binds other people's
  attendants too (Claude's default, not ruled by the user). A dismissed soul now leaves through
  `main._withdraw_from_parley` (the one door out; a MEMBER gets `on_parley_exit`) and is struck
  from that turn's cast, so he cannot bid and be re-admitted. The client
  refreshes the room once via the `sovereign:dismiss` event. Probes: `dismiss_outsider_probe`,
  `parley_withdraw_probe`.

## Parley one-door-out (branch `bugsquash-1004`, 2026-10-04)

- **[OI-4167]** The chat door's stale-member prune (`post_chat_turn`, after `[chat-door]`) exempts the door
  partner, the lord's leaders and tails, a toll keeper, and EVERY member while the lord has a
  journey (`travel_api._player_journey`). A member with no known place is logged, not pruned.

## Room-change churn (2026-10-04, e-a-t-7ede62 playtest; the DB was NOT corrupt)

- **[OI-4188]** OPEN: every Kuzu call still shares one connection. The client's roster fan-out is single-flight
  on `room-entry`; the other heavy readers (dossier, `floor_doors` on a memo miss, known-facts
  lookups in a parley turn) were not moved to the reader connection. A reader connection is safe
  for pure reads (tested 10-04: concurrent reads during writes); never write through it.

## Playtest 10-04 b + action surfaces (branch `action-surfaces`)

Built and probed, not playtested:
- **[OI-4202]** **Hidden-trait tags** on dossiers; the lord's own page lists who knows each (fact ledger + kin
  via the prompt gate; earned-familiarity knowers are not reckoned, so empty = "no one you know of").

Known gaps left by the build:
- **[OI-4206]** The felt/witness directives ride `resolve_turn(system_extra=…)`, not SECTION 1.5
  (`outcome_directive` cannot take raw text from main.py; a hook in `parley_turn.resolve_turn` would
  move it). It costs one cold system prefix on that turn, and is dropped if another soul wins the
  floor.
- **[OI-4210]** A failed Draw steel mints no case and no caught event (the doom book has no assault; the
  `slaying` catch would claim a murder). On a partial success the mark knows only through the
  confrontation's entry reason. No beat for the attack is filed in session_history.
- **[OI-4213]** A witness admitted by a chip catch has no entry reason (the directive is a sentence, the slot a
  phrase).
- **[OI-4215]** `MURDER_FLIGHT_FEAR = 25` is the builder's choice (the violence resolver has no flight band).
- **[OI-4216]** The Wait menu (`UIOverlay.ts` ~417) still clamps with the old 34px row guess.

## Holds and the minor fence (branches `hold-lock`, `minor-fence`, 2026-10-04)

- **[OI-4223]** **Hold lock** (`steerHoldLock`, `sim/holdLock.ts`): arm-in-arm and hand-in-hand partners walk
  locked 0.5m off the lord's shoulder, single file 0.6m behind through doorways / blocked side
  spots, easing back out over 0.4s. A hand
  partner across a room change (whether the server carries a hand partner who is not also
  following is outside this change). No spec covers holds.
- **[OI-4228]** **Minor fence** (`contact_engine.romance_barred` — a minor OR an unknown age; the one test):
  romantic offers (embrace, kiss, lie_beside, be_intimate, lie_together, romantic hold_hands,
  caress, stroke) refused at the player token, handshake.settle, the NPC offer act, the NPC
  grammar, dialogue_actions, consent_mechanical; idle seek_intimacy / begin_courtship, proposition
  scenes, romance arcs, drama courtship/affair threads and adults beats never START for a barred
  pair; lifecycle.consummate refuses as the last door. Hold hands is romantic between adults and
  friendly with a child. minor_fence_probe 154 checks. Still open: already-running threads'
  beats are fenced only by consummate; a bed act the LLM writes inside an ordinary scene
  (bed_referee) has no mechanical fence; matchmaking/betrothal were not reviewed; the client
  `minor` flag rides only the parley roster (a fresh one-on-one before its first roster, or the
  wheel's Offer… at someone outside the talk, shows the full drawer until the server refuses).

## County Atlas (branch `worktree-county-atlas`, 2026-10-04)

- **[OI-4263]** **Traveler's Inns had no CONTAINS edge** (`poi_generator.py`, a bare `pass`). New worlds add it;
  in old worlds the county payload finds an orphaned inn by point-in-polygon (`world_api.py`
  `world_county`). Anything else that walks CONTAINS from a county still misses old worlds' inns.
- **[OI-4270]** **Found by the live smoke, pre-existing, not fixed:** (Backspace from a wilderness interior now
  goes to the county map or the point's scene: Open Country.) After a DOM button (PlaceCard, JourneyBar) the canvas has lost the
  keyboard and Backspace does nothing until the map is clicked; the parley's text box swallows it
  too. An "Isolated Monastery" can stand 10 units from a village (siting puts it on the mountain
  side, not away from people). (Villages sharing one name is fixed for NEW worlds, see the naming
  note under "Settlement setting"; old worlds keep "<County> Village" x3 until rerolled.)

## Settlement setting (branch `worktree-settlement-setting`, 2026-10-04, phase 1), new worlds only

- **[OI-4285]** **Tier 3 still draws its coast, river and King's Road from the flags alone.** The setting record
  (`blob.setting`: which side the sea, river and roads are on, slope/aspect/hilltop, woods by
  octant) is stored and served (`/api/world/county/{id}` members, `/api/world/settlement/{id}`),
  but `tier3_map_generator` / `test_tier3_voronoi` still pick a random coast edge, a random river
  pair and the first free edge for the King's Road. The tier-2 to tier-3 link reads it (the user's
  next step).
- **[OI-4291]** **Unique place names (naming phase, new worlds only; `db/place_names.py`, `name_probe`).** No full
  place name repeats in a new world. Base names (counties, duchies, kingdoms, seas, lakes,
  mountains, villages) are unique; everything else is "<nearest place> <Kind>"; every place stores
  its kind (`blob.kind`, and `charter_subcategory` on a wilderness landmark) and the readers take
  the kind first. Old worlds keep their names and their name rules (reroll policy). Left as they
  are, safe only because every generated name still ENDS with its kind word and no generated base
  contains a type word (`place_names.FORBIDDEN_FRAGMENTS`); move them to the stored kind if a name
  scheme ever drops the kind word: `generate_rulers._charter_of` ("City" in the settlement name),
  `household_generator._place_name` (strips " Keep"/" Castle"), `justice_engine` (an outlaw is
  parked at a LocationNode whose name contains "Hideout"), `RoutePlannerPanel.ts` (strips a trailing
  " Toll House" for the ledger), `schedule_model` / `tick_engine` (`b.name CONTAINS 'Inn'` over a
  settlement's own buildings).
- **[OI-4303]** **Every sea cell is named separately** ("Ashby Sea", "Dengate Sea"... a 300-county world has 350
  of them, all unique but each one a Voronoi cell, not a body of water); nothing reads them. Naming
  a connected sea once (and its lakes) would be the tidy version.
- **[OI-4306]** **The forge is not deterministic across runs** (two forges of one seed differ in their places,
  pre-existing): the Pass 2 road loops iterate sets of uuid4 ids (`for u, v in road_edges`), so the
  global `random` stream drifts. The names are crc32-keyed and draw nothing from `random`, so they
  are not the cause, but a "same seed, same world" test cannot be written until that is sorted.

## Probe audit (2026-10-05, branch `worktree-probe-tidy`)

Every test file was audited (a full suite with llama up, 156/158; all 26 hand-run smokes and
scenarios run live). Fixed on the branch: the appearance_probe D/G flake (a real forge bug in
`physique._resemble`), the two llama-up reds, and twelve hand-run files. Still open:

- **[OI-4317]** **WORLD DAMAGE — ROOT CAUSE FOUND AND FIXED (2026-10-05).** A Kuzu 0.11.3 storage bug (AGENTS.md
  Kuzu law 10): inserting a node with a STRING column NULL, after that column's values were all
  rewritten, re-encodes its index in place and scrambles the column for every row (reproduced:
  2998/3000 rows wrong, then 0xC0000005; '' instead of NULL is clean). The triggers were runtime
  LocationNode CREATEs leaving footprint / visual_buildings / visual_roads NULL (valet pallets,
  travel camp and column assets, war field) — fixed in deb43f1 — and the same exposure in
  Character (placeholder mint) and MemoryNode (`moments`, `narrative`) — fixed with
  `null_insert_probe` on the null-insert branch. Damage found: 9 of 11 worlds, all in those three
  LocationNode columns, mostly SILENT (no crash); Character was clean everywhere. ferncrossholt and
  sleeping-realm deleted (copies in `C:\Users\afoot\sovereign-forensics\2026-10-05\`); ashencrag,
  blackwatergard (probe testbed), deepfordmark, herlote (from its 09-17 save — its 09-20 save is
  damaged), monpoke and yarrowmere REPAIRED from their clean saves by UPDATE and verified (content
  check 0 violations, crash scan, row-for-row match, real boot). Still open:
  - **The boot damage scan's content check covers only LocationNode footprint / visual_buildings /
    visual_roads** (`db/damage_scan.py`; it flags a column with >= 10 invariant violations, and the
    client shows the verdict on the start screen and as a notice on entering the world). Character
    columns have no proven content invariant, so a silent scramble there (clothing / home_id /
    physique, the primed ones) would still read "clean" unless it crashes; MemoryNode is not
    scanned at all.
  - **Primed columns remain** (index min > 0, one NULL insert from damage): LocationNode's three
    repaired columns, and Character clothing / home_id / physique in herlote, blackwatergard and
    yarrowmere. Safe only while every insert writes ''. A forced compaction (EXPORT + IMPORT
    DATABASE, which rebuilds dictionaries) would disarm them.
  - **LadybugDB migration epic (user: "Ladybug later").** Kuzu is end-of-life (archived Oct 2025).
    The fork `ladybug` 0.21.x never reaches the trigger state (it drops orphaned dictionary entries
    on checkpoint), cannot open Kuzu files (`LBUG` magic, storage v47 vs 39), but Kuzu `EXPORT
    DATABASE` -> Ladybug `IMPORT DATABASE` copied all 65 tables losslessly in ~4 s. Watch: 0.21.2's
    Windows wheel needs OpenSSL DLLs it does not bundle; the fork has had its own string bugs
    (#992, #924); its storage version changes between releases (re-import, never open in place).
  - **File lifecycle (save / restore / quit): FIXED 45a6339** — verified atomic named save, crash-safe
    restore (Kuzu law 11), bounded quit quiesce + CHECKPOINT, launcher asks the old backend to quit
    first; `db/save_restore_scenario.py` 9/9. Left, by its builder's account: ambient-slot jobs write
    through many unmarked paths and get only a short grace at quit (a thread caught mid-statement is
    narrow but possible); a thread holding an old `conn` loses its write if a save rebinds the
    connection; background threads (keep-prestaff, inn-catchment) still share the one connection
    with requests and the tick. A quit can take up to ~10 s with LLM jobs in flight.
- **[OI-4353]** **A vacuous green.** `temp_traits_engine.tick_temp_traits` still fails to parse (`'Player' NOT IN
  c.roles`) and `lifecycle_engine.kill_character` does not exist (see the vampire section), so
  `vampire_bite_probe`'s "a bite wound never festers to death" passes because the sweep throws
  first, and `temp_traits_probe` never calls the tick. And NOTHING CALLS `tick_temp_traits` — it
  is an unwired draft from 0653712 (2026-08-06), never in any clock (`git log -S`). Switching it
  on is a small build, not a flag: fix the query, point the kill at `death_engine.kill` (estate,
  pending_deaths for a soul in parley), wire it into a clock pass, and choose a real rate (its
  "0.1% per tick" has no tick: per game minute that kills an untreated soul in ~17 h). It would
  also switch on the Drunkard's off-screen bout every 3 days for every Drunkard in the realm,
  and its sweep reads every Character each run. A design call for the user — parked by the user
  (2026-10-05) for when they next look at fighting and death (see the FIGHTING epic item).
- **[OI-4364]** `idle_live_smoke` 3/4 on the testbed: a nudged talk opens and the same turn arms the soul's own
  resolve walk (`idle_engine.py` ~7415-7430), so `npc_scene.py` ~890 closes it at once with 0 lines
  (99 times). On e-a-t-7ede62 the scene runs but does not close within the smoke's 420 s.
- **[OI-4367]** `deed_live_smoke` S7 (lie_together after a faded intimate hour, clock at dawn): the page
  answers with the council's hour and Fiona never does, so no deed is offered (2 of 2 runs).

## Kuzu null-insert guard (branch `worktree-agent-ac94415e56c01b2f2`, 2026-10-05)

Character and MemoryNode now write every STRING / STRING[] column on every runtime CREATE
(`placeholder_generator` x2 -> `values: [], soul: '', dynasty: '', council_of: ''`; fifteen
MemoryNode sites + `memory_gen` + `edge_memory_engine` -> `moments: ''`; `narrative` no longer
passed as None), and `db/null_insert_probe.py` fails the build if a node CREATE leaves a no-DEFAULT
STRING column out. Not covered, deliberately:
- **[OI-4389]** The probe reads the KEYS of each CREATE map; it cannot see a key whose PARAMETER is None at run
  time. Only Character / MemoryNode writers were audited for that (and `_write_memory_node`,
  `write_edge_memories`, the placeholder mint are driven by the probe's dynamic half). The other
  tables' writers (CaseNode, LedgerNode, WarNode, HostNode, EventNode, ItemNode, GameState,
  TitleNode) were NOT audited for a `None` parameter; their maps name every column.
- **[OI-4394]** Existing worlds keep `MemoryNode.moments` as a bare STRING (`ALTER` cannot add a DEFAULT to an
  existing column); only new worlds get `DEFAULT ''`. `LEGACY_NO_DEFAULT` in the probe records it.
  Columns already "primed" by past null inserts (clothing / home_id / physique in herlote,
  yarrowmere) are not repaired here.


## Older open threads (from before 2026-09-27; Claude keeps the detail in its memory notes)

- **[OI-4418]** A 3-minute freeze on the first visit into a keep, unattributed.

## Living Inn (branch living-inn, 2026-10-04) — deferred and future work

- **[OI-4424]** **Rooms and the ledger: still open.** (1) An inn built BEFORE `venues.plan_inn` (an old world) has no Common
  Loft and no guest chambers: a stay there is booked against a loft the building lacks, and no bed refusal fires
  (reroll the world). (2) The Common Loft is a commons with no capacity. (3) The ledger (`db/lodging.py`) holds
  only the PLAYER's party; NPC guests book nothing (real travellers, Coin & Trade). (4) The PLANNER's quote is
  the common price — it cannot know how the keeper will read him — so a lord who looks like gentry pays ×1.5 on
  arrival and a short purse then degrades the lodging (loft, then the taproom floor).

- **[OI-4431]** **County inns are still thin (user chose "build nearby + share", 2026-10-04).** Booking an inn halt or walking
  into a county inn builds the VILLAGES within 7.5 map units in the background (`db/inn_catchment`, one village
  per hold of the generation lock, thin residents only), and a settlement with its own tavern sends ~25% of its
  goers to the inn (`venue_life.INN_SHARE`). Still: an inn whose only neighbour is a Town or City stays quiet
  until the lord visits it (a town build holds the lock 30-36 s, so it is never built for this); on the testbed
  17 of 23 inns have no settlement within reach at all; a village-fed inn seats ~2 a night. **Real commoner
  travellers (Coin & Trade) are the fix that matters — give them priority there.** The background build runs a
  BEGIN/COMMIT on the shared connection (the same exposure a first visit has; `household_generator` records that
  another thread's failing statement can roll it back): it retries twice; other threads' writes inside its window
  could be lost on a rollback.

- **[OI-4442]** **The tavern habit, patrons: still open (performer visuals resolved in Epic 2.5 Wave 2).** Capacity binds in a big town with few taverns
  (a 954-adult town with two 14-seat houses seats ~3% at 19:00); overflow stays home, no second sitting. No audio (user, 2026-10-04).

- **[OI-4447]** **The board, the toast and dice: decisions to review (Claude's, 2026-10-04 night).** (1) Every meal fills
  hunger the same (`needs.eat`, 40) though pottage, supper and roast are priced 1/2/4d. (2) In a toast the lord
  stands the round AND drinks his own cup (`venue_menu.PLAYER_DRINKS`). (3) Loaded dice add +1 to every one of
  the lord's dice (cap 6) — they win ~85% unnoticed; a softer load (+1 on one die) is a one-line change.
  (4) A caught cheat is the pickpocket's catch (`kind="stealing"`): witness memories read "took what was not
  theirs", and the crime key is theft. (5) Garment buying is unbuilt, so a new world's lord CARRIES one plain
  riding set (`wardrobe.seed_plain_set`); there is no one-click "go plainly" — every rich piece must come off
  (the richest worn piece decides the station). `outfit_store.redress_for_age` would delete the set if the lord
  crossed an age band. (6) Recognition by sight (30% of locals in his seat county) and by retinue (two or more of
  his people with him) price him as gentry at an inn; in a TALK, a stranger's read follows only the cloth he
  wears (`name_knowledge.perceived_player`).

- **[OI-4459]** **Small things the builders found.** (1) Castle guest chambers named "The Star Room" etc. fall through the
  bedroom style rule to the hall style (the inn names its rooms "… Chamber" to avoid it; fixing castles is a look
  change and needs the user's A/B). (2) `poi_generator.connect_rooms` finds doors by polygon intersection and can
  miss one on a rotated lot by a rounding error (the inn branch buffers by 1e-6; the generic branches may share
  the latent flake). (3) The inn has no real cellar (the "Cellar & Storeroom" is on the ground floor). (4) Two
  orphan inns in the testbed world are both named "South Ford Inn" (world-gen quirk).

- **[OI-4466]** **The inn at night (2026-10-05): what is left.** The lights are `poi_generator`'s inn branch (torch brackets,
  hanging lamps, table candles in the taproom; lanterns in the yard; a torch in the cellar; sconces on the stairs;
  a candle by every guest bed) and the open rooms carry blob `light_role: "venue_open"` -> `late` hours
  (`light_state`: dusk to 23:30, or bedtime + 2.5 h in summer). (1) An inn minted BEFORE this pass (an old world)
  has neither the fittings nor the `light_role` and keeps the household's schedule: reroll. (2) A guest chamber is
  lit on the `late` hours, not by occupancy: a guest awake past the house's close finds his candle out (he can
  light it; the schedule is derived and has no notion of who is in a room). (3) There is no feast-night hour:
  `world_clock.bedtime` is dusk-based, so "later on feast nights" is only the summer's later bedtime. (4) A taproom
  is no longer `hall`, so its patrons no longer carry a candle each (`presence_carries`); the fittings light them.
  (5) The bench's `inn_yard` and `inn_chamber` obliques frame the taproom and a blank wall, not their own room
  (use `wide`/`here`).

- **[OI-4478]** **Found by the merge's live smoke (2026-10-05, `backend/db/inn_live_smoke.py`, 26/26 with the LLM).**
  (1) Every thin patron at the testbed's county inn held 0 coin, so the lord could dice with NONE of them ("A
  stranger has nothing left to stake"); the smoke stages 60d each on its copy. (2) A caught loaded-dice cheat is
  confronted by the model as if the lord were SNEAKING ("Stay thy step, shadow… not for skulking") — the catch
  rides the pickpocket/sneak confrontation (item 4 of "The board, the toast and dice"); the witness's prompt
  needs the true deed. Prompt work: Claude's. (3) `/api/end-scene` in a taproom is the lord's night: he slept
  ~15 h on the taproom floor with no room rented (`lodging.sleep_refusal` refuses only in an unrented bed room).
  (4) FIXED on `worktree-probe-tidy` (2026-10-05): the two probes that went red with llama up.
  (5) FIXED in the merge (d2760e1): /api/room listed a town tavern's patrons only if someone LIVED in the
  tavern; now the masked-presence door opens for anyone the live map stands in the room.

- **[OI-4489]** **A future FIGHTING epic (user, 2026-10-04): brawls and arm-wrestling at inns.** There is no group-fight
  mechanic: only single blows (Violence attempt, `contact_engine.MEAN_VERBS`, NPC `strike`) and murder;
  `wrestle` is parsed but unstaged (`dialogue_actions.py` lines 259-261 `_HANDSHAKE_VERBS`, lines 601-606
  `_staged = base != "wrestle"`).
  **2026-11-02: the player's arm-wrestle is now an OFFER** (Offer › A contest, stake or pride; she accepts or
  declines in her own words; plan `~/.claude/plans/arm-wrestle-glances.md`). Still open from it:
  - (NPCs now challenge too - the lord or a member of the talk - 2026-11-02.) The bare `wrestle` verb stays
    unstaged, and souls in a background scene with no lord do not challenge each other.
  - **NPC-vs-NPC fights have no visual**: `fight.quick` settles them off-screen, so the bystander glances
    (InteriorTier `drawLooks`) cannot turn toward one. Staging them is its own piece of work.
  - **The bout is a strain where they stand**, not at a table (user's choice, 2026-11-02); a walk to the nearest
    free table and a seated elbow-to-elbow pose would read better at an inn.
- **[OI-4501]** **Real NPC travellers at inns -> Coin & Trade epic (user, 2026-10-04).** NPC journeys run on autopilot
  (`noble_travel.py` `"auto": True`; `journey_runtime.py` bumps `leg_index` with no `at_stop` state and no
  stash/unstash), so seating one in a taproom would leave a ghost after dawn. Build it with commoner travellers.
- **[OI-4504]** **Dice purses never refill -> Coin & Trade.** Commoners are seeded once (`finance_model.SEED_PEASANT`) and never
  earn; a patron whose purse is empty declines to play.
- **[OI-4506]** **THE COIN-SITE INVENTORY for Coin & Trade.** The Living Inn added `db/purse.py` `pay()` as the one coin
  primitive but migrated only the plain sites. Every other place in `backend/` that changes a
  `Character.gold` or `TitleNode.gold` (one bullet per site, grouped by file):
  - `backend/db/castle_grounds.py`:
    - `castle_grounds.py:771` — journey provisions refund in `_clear_muster_at` (fallback when a room/structure with a pending trip muster is razed/remodeled).
  - `backend/db/crime_actions.py`:
    - `crime_actions.py:317` — pickpocket theft deduction from victim (`SET c.gold = c.gold - $g` in `pickpocket`).
    - `crime_actions.py:320` — pickpocket theft loot added to thief (`SET c.gold = coalesce(c.gold, 0) + $g` in `pickpocket`).
  - `backend/db/death_engine.py`:
    - `death_engine.py:875` — inheritance bequest of deceased character's purse to heir/spouse/child (`SET h.gold = coalesce(h.gold, 0) + $g` in `_kill_core`).
    - `death_engine.py:877` — deceased character's purse zeroed on death (`SET c.gold = 0` in `_kill_core`).
  - `backend/db/finance_engine.py`:
    - `finance_engine.py:141` — title gold redenomination factor migration (`SET t.gold = coalesce(t.gold, 0) * ...` in `_PHASES` / `ensure_money_scale`).
    - `finance_engine.py:147` — noble character purse redenomination migration (`SET c.gold = coalesce(c.gold, 0) * ...` in `_PHASES` / `ensure_money_scale`).
    - `finance_engine.py:152` — commoner character purse redenomination migration (`SET c.gold = coalesce(c.gold, 0) * ...` in `_PHASES` / `ensure_money_scale`).
    - `finance_engine.py:621` — monthly finance settlement applying net treasury income/expense delta to title (`SET t.gold = coalesce(t.gold, 0) + $d` in `daily_pass`).
    - `finance_engine.py:866` — royal geld tax payment deducted from vassal title treasury (`SET t.gold = CASE WHEN t.gold - $g < 0 THEN 0 ELSE t.gold - $g END` in `_pay_geld`).
    - `finance_engine.py:871` — royal geld tax payment credited to liege title treasury (`SET t.gold = coalesce(t.gold, 0) + $g` in `_pay_geld`).
    - `finance_engine.py:1132` — vault transfer (privy purse draw or deposit) modifying character purse (`SET c.gold = coalesce(c.gold, 0) + $d` in `vault_transfer`).
    - `finance_engine.py:1134` — vault transfer (privy purse draw or deposit) modifying title treasury (`SET t.gold = coalesce(t.gold, 0) + $d` in `vault_transfer`).
  - `backend/db/generator.py`:
    - `generator.py:136` — default character initialization (`self.gold = 0` in `Character.__init__`).
    - `generator.py:497` — world-gen purse seeding for landless noble (`char.gold = random.randint(*finance_model.SEED_LANDLESS_NOBLE)` in `generate_character`).
    - `generator.py:502` — world-gen purse seeding for peasant (`char.gold = random.randint(*finance_model.SEED_PEASANT)` in `generate_character`).
    - `generator.py:507` — world-gen privy purse seeding for titled ruler (`char.gold = int(char.realm_gold * finance_model.PURSE_FRAC)` in `generate_character`).
  - `backend/db/justice_engine.py`:
    - `justice_engine.py:335` — justice fines, damages (bót), wergild, and installment debts credited to character purse (`SET c.gold = coalesce(c.gold, 0) + $d` in `_add_gold`; also called by `crime_actions.py:246` for tithing fines).
    - `justice_engine.py:363` — judicial fines (wite) credited to title treasury (`SET t.gold = coalesce(t.gold, 0) + $p` in `_fine_to_title`; also called by `crime_actions.py:242` for tithing fines).
    - `justice_engine.py:1228` — outlawry confiscation zeroing outlaw's purse (`SET c.gold = 0` in `_outlawry`).
  - `backend/db/population_engine.py`:
    - `population_engine.py:6203` — player character creation privy purse seeding from realm starting wealth (`player.gold = int(player.realm_gold * 0.05)` in `generate_world`).
  - `backend/db/religion_conflict.py`:
    - `religion_conflict.py:131` — heresy fine deducted from accused character purse (`SET c.gold = c.gold - $g` in `_resolve_accusation`).
    - `religion_conflict.py:135` — heresy fine credited to fort lord's purse (`SET c.gold = c.gold + $g` in `_resolve_accusation`).
  - `backend/db/religion_mechanics.py`:
    - `religion_mechanics.py:410` — divorce settlement deducted from initiator character purse (`SET c.gold = c.gold - $g` in `divorce`).
    - `religion_mechanics.py:412` — divorce settlement paid to spouse character purse (`SET c.gold = c.gold + $g` in `divorce`).
    - `religion_mechanics.py:466` — alms giving deducted from character purse (`SET c.gold = c.gold - $g` in `give_alms`).
    - `religion_mechanics.py:625` — clergy petition fee (blessing host, etc.) deducted from character purse (`SET c.gold = c.gold - $g` in `petition_clergy`).
    - `religion_mechanics.py:724` — penance fee to lift excommunication deducted from character purse (`SET c.gold = c.gold - $g` in `petition_clergy`).
    - `religion_mechanics.py:815` — pagan animal sacrifice cost at blót deducted from character purse (`SET c.gold = c.gold - $g` in `sacrifice`).
  - `backend/db/tolls.py`:
    - `tolls.py:157` — toll house revenue credited to local Count title treasury (`SET t.gold = coalesce(t.gold, 0) + $g` in `credit_treasury`).
  - `backend/db/trade_engine.py`:
    - `trade_engine.py:197` — merchant wealth seeding/topping up purse (`SET c.gold = $g` in `_ensure_merchant_wealth`).
  - `backend/db/war_engine.py`:
    - `war_engine.py:1103` — scutage payment deducted from vassal title treasury (`SET t.gold = t.gold - $a` in `respond_to_muster`).
    - `war_engine.py:1105` — scutage payment credited to liege title treasury (`SET t.gold = t.gold + $a` in `respond_to_muster`).
    - `war_engine.py:1409` — captive ransom deducted from paying title treasury (`SET t.gold = t.gold - $a` in `demand_ransom`).
    - `war_engine.py:1411` — captive ransom credited to captor title treasury (`SET t.gold = t.gold + $a` in `demand_ransom`).
    - `war_engine.py:1418` — liege one-third ransom cut deducted from captor title treasury (`SET t.gold = t.gold - $a` in `demand_ransom`).
    - `war_engine.py:1420` — liege one-third ransom cut credited to liege title treasury (`SET t.gold = t.gold + $a` in `demand_ransom`).
    - `war_engine.py:1516` — own ransom payment deducted from prisoner's personal purse (`SET c.gold = c.gold - $a` in `pay_own_ransom`).
    - `war_engine.py:1518` — own ransom payment credited to captor title treasury (`SET t.gold = t.gold + $a` in `pay_own_ransom`).
    - `war_engine.py:2117` — armed-week army upkeep deducted from attacker title treasury (`SET t.gold = t.gold - $a` in `_war_stride`).
    - `war_engine.py:2121` — armed-week army upkeep deducted from defender title treasury (`SET t.gold = t.gold - $a` in `_war_stride`).
    - `war_engine.py:2242` — battle step war upkeep charge deducted from attacker title treasury (`SET t.gold = t.gold - $a` in `_war_stride`).
    - `war_engine.py:2245` — battle step war upkeep charge deducted from defender title treasury (`SET t.gold = t.gold - $a` in `_war_stride`).
    - `war_engine.py:2978` — war indemnity / reparations deducted from loser title treasury (`SET t.gold = t.gold - $a` in `_apply_consequence`).
    - `war_engine.py:2980` — war indemnity / reparations credited to winner title treasury (`SET t.gold = t.gold + $a` in `_apply_consequence`).
    - `war_engine.py:3081` — peace treaty bulk captive ransom deducted from paying title treasury (`SET t.gold = t.gold - $a` in `_apply_consequence`).
    - `war_engine.py:3083` — peace treaty bulk captive ransom credited to captor title treasury (`SET t.gold = t.gold + $a` in `_apply_consequence`).
    - `war_engine.py:3094` — peace treaty captive ransom liege one-third cut deducted from captor title treasury (`SET t.gold = t.gold - $a` in `_apply_consequence`).
    - `war_engine.py:3097` — peace treaty captive ransom liege one-third cut credited to liege title treasury (`SET t.gold = t.gold + $a` in `_apply_consequence`).
  - `backend/db/war_field.py`:
    - `war_field.py:1694` — battlefield war spoils taken from the dead credited to character purse (`SET c.gold = coalesce(c.gold, 0) + $g` in `_resolve_encounter_end`).
  - `backend/db/war_leaguer.py`:
    - `war_leaguer.py:605` — siege provisions purchased for besieged fort from title treasury (`SET t.gold = t.gold - $a` in `leaguer_prepare`).
    - `war_leaguer.py:613` — siege provisions purchased for besieged fort from character purse (`SET c.gold = c.gold - $a` in `leaguer_prepare`).
  - `backend/main.py`:
    - `main.py:12211` — on-demand character enrichment persisting generated purse (`c.gold = $gold` in `_ondemand_write`).
  - `backend/travel_api.py`:
    - `travel_api.py:844` — journey provisions purchase deducted from character purse (`SET c.gold = c.gold - $g` in `plan_journey`).
    - `travel_api.py:2133` — journey provisions refund credited to character purse (`SET c.gold = c.gold + $g` in `_refund_pending`).


## Open Country (branch `open-country`, 2026-10-05) — deferred and future work

Living Places epic 2. Plan `~/.claude/plans/open-country.md`. Every wilderness point is entered through ONE
open-air scene Structure (`db/open_country.py` `ensure_point_scene`); outdoor landmark kinds are scenes, twelve
are planned interiors (`db/landmark_plans.py`), four keep their old branch.

- **[OI-4588]** **User decisions (2026-10-05), so nobody "fixes" them.** (1) The lord's HUNT is its own epic (2b), next. (2)
  The Bandit Hideout, Smuggler's Cove and Swamp Witch's Hut are built, furnished and EMPTY: epic 3 (Outings)
  gives them bandits, smugglers and a witch with lives (`open_country.KINDS` `unpeopled`; the occupant backfill
  refuses them). (3) Fishing, foraging and (later) hunting in another lord's county is NOT a crime: forest law
  and poaching join "Crimes, widened" above.
- **[OI-4593]** **Old worlds.** A landmark entered BEFORE this epic keeps the walled Workshop it was given then (the
  interior is minted once), yet the county map now calls its kind "built" and the payload gives it wild grounds.
  A wilderness point of an old world has no stored setting: its water's side is a crc32 bearing of the point id
  (`scene_meta`), not the true river or shore. Reroll policy, no doctor.
- **[OI-4597]** **What a scene does not do yet.** Room props in a wild scene cast no projected shadows (the terrain's own
  trees and rocks do). The cove's "hidden" chamber is a locked door (no secret doors exist).
- **[OI-4599]** **Two wilderness kinds have no scene** (found 10-14): the county map draws **Mountain** (a range's peak) and **Crossing** (where the road crosses water) points (`game/src/world/county/places/landmarkKinds.ts` ~125, ~132), but neither is in `backend/db/open_country.BIOMES`, so `/api/building` answers 400 for them (`world_api.py` ~1664). Their card now offers only the travel chips (`CountyTier.NO_SCENE_POINTS`, 76c1319). Wanted: an open-air scene for each (a summit: scree, snow line, the view; a crossing: the ford or bridge, the road down to the water) in `BIOMES`/`KINDS` and `wild_map`, then drop them from `NO_SCENE_POINTS`. The same commit renamed the card's "Walk in" to **View** and made it the lead chip (the user read "Walk in" as travel).
- **[OI-4600]** **Side effects, intended.** Rain and snow now fall inside every open-air room, the roadside camp and the war
  field included. `/api/player/travel` now carries the lord's followers and drops a parley member who is not
  following ("stays behind"), as `/api/room/travel` already did — everywhere that endpoint is used.
- **[OI-4603]** **Pre-existing, seen here.** Toll houses keep the Workshop (County Atlas section).

### Open Country LOOK (the rebuild after the user rejected the first look, 2026-10-05) — merged unfinished, for the user to try in game

Plan `~/.claude/plans/open-country-look.md`. The interior tier hosts a wild place on real terrain (`db/wild_map.py`
600 m heightmap + `wild_layout`; `game/src/world/wild/` the outdoor renderer; a nearby built landmark HOSTS its
point's place). Merged with usage exhausted, WITHOUT a final render pass. Known open:
- **[OI-4610]** Renderer polish not yet benched together: the ground's macro patches, softer close crowns, the paler cliff stone,
  the rolled lip, the denser talus, the heather band (Gemini edits, typechecked only).
- **[OI-4612]** Weather over the terrain: DENSITY 4 not re-shot.

## Walk-only movement (branch `walk-only`, 2026-10-07)

- **[OI-4619]** **Courier delivery is still a placement inside the player's building** (walk-only epic): a walking delivery needs an in-transit letter state and an arrival handler in `_advance_gotos`. A sealed room holds the letter for the next round. (At the lord's own seat his mail is a placement ON HIS DESK by design since 2026-10-19 — he is not hunted down; only a guest lord is still sought out by the courier.)
- **[OI-4620]** **Drama-staged souls are still PLACED** (design R5): a beat has no walking lead time and resolves on the clock alone, so walking its participants would play scenes out with them mid-corridor. Needs a lead time (activate the override a few minutes early) and a gate on `_advance_events_once` for absent participants.
- **[OI-4621]** **Kept placements, by design** (each commented at its site): the page's introduction and morning greeting (the opening panel freezes time; a walking page deadlocks), a hail (co-presence: the client walks the lord over), the chaperone (rebuilt 2026-10-07: she comes through the door and a bolt does NOT stop her - the one placement exempt from the sealed-room refusal; see below), privacy send-outs and the page's wait outside (one step through a door), the party moving with the lord, boot / entering-a-building / company-reload settles. All of them refuse a room sealed by a bolt or a lock.
- **[OI-4622]** **Cross-structure moves** walk to the building's threshold room and are then placed, because structures in a fort connect only through the Fortification node and `sneak_state._adjacent_rooms` follows Rooms only. Nobody walks across the bailey yet.
- **[OI-4623]** **Chaperone and crime** (user, 2026-10-07; settled 2026-10-10): when a chaperone is called for an attempt on a child of 12 or under, the attempt is now a `child_wrong` deed (Crimes & Punishment C4). The 13-15 case (an affair-level crime) is DEFERRED by the user: nothing is recorded for it beyond the witnesses' memories. The chaperone flow itself is unchanged.

## The lord's lover pool and acquaintances (2026-10-18, branch `worktree-lover-pool`) — leftovers

- **[OI-4627]** **A household lover who is WED to another is not framed as adultery**: the intro's bond spotlight (`player_api._spotlight_bond_body`) and the dossier say "your lover" only; `affair_is_sin` frames blood kin only, and no `adultery` deed is minted for a starting lover (the user scoped the deed to kin). Household candidates (a courtier's wife) are judged by the same bar as the foreign court's married nobles always were.
- **[OI-4628]** **The sprinkle sees only the souls the forge has minted**: the castle's staff (`ensure_castle_household`) arrives after `sprinkle_lord_acquaintances` runs, so a lord's cooks and grooms are met only by the old paths (hail, the staff's own acquaint pass). Cost of the sprinkle: at most `LORD_ACQUAINT_CAP` (8) extra whole-soul enrichment calls at world-gen.
- **[OI-4629]** **A King start flattens the seat**: `_root_anchor_map` roots every soul at the player when there is no liege, so the household pool and the sprinkle then reach the whole realm's adults.

## THE WORD — gossip, rumours, earshot, hushing (2026-10-26, branch `worktree-word`, NOT merged; plan `~/.claude/plans/the-word.md`) — leftovers

The 10-21 P4 leftovers are folded in: the stance now rides a telling (W2b; grieving/aggrieved exempt), secret
and shameful deeds spread at their own odds (W2a: publicity x shame x freshness x fear x opinion), and the
"word to the lord skipped: '>' not supported between 'tuple' and 'int'" was `_tell_the_lord`'s sort (fixed W6a).

- **[OI-4637]** **Draw steel as a hush** (user, 10-26: "just leave out draw steel for now. Just have the placeholder for the
  future epic"): it belongs to the future improved FIGHTING epic. The hush store is ready for it: KNOWS_DEED
  `hushed_by` / `hush_day` / `hush_how = 'steel'` (reserved; `word.lapse_hushes` reads any hush_how). Today a
  hush is asked, paid or threatened only.
- **[OI-4650]** **The spymaster's secret** (`officer_missions._spy_secret`) is still learned 'evidence' on due_day; the officer's
  word only names it. (The life_deeds mint-time teaching is FIXED in W8a, ec52c519.)
- **[OI-4652]** **A killer's name, once hidden, is learned only by press / piecing / confession / a look into it**: a death
  heard of is 'told_unknown' (9c2d4fb6) and, like 'saw_unknown', a later plain 'told' does not upgrade an existing
  edge (`deeds._learn` returns early) - gossip from someone who knows the killer does not unmask him.
- **[OI-4655]** **Dossier**: a death in play shows only once he is told; a noble he cannot see shows his court, not his room
  (e058b417). Heirs and a commoner's trade/service role are still shown unasked (public law / seen on sight).
- **[OI-4659]** **The daily-pass events feed** (W7b/W8c, Flash read `logs/the_word/w8c_out2.json`): gated at the source - the
  abjuration (`justice_engine.lord_told`), other parties' road lines and arrivals (`tick_engine._advance_journeys`:
  only his own road, and an arrival in the fort he stands in; the Span's day pass inherits it), and a battle's
  company losses (only his own companies). No dedicated probe pins the journey gate yet. The demo courier line
  (`tick_engine`, `req.demo_journey`) is a debug path, left as is.
- **[OI-4669]** **Merchant trains carry no word**: `merchant_travel` trains have a char_id of their own
  (`train_<trip_id>`), not a rider soul, so `word_spread.carry` has nobody to carry from; only couriers
  (`post_engine.on_rider_arrival`) and visiting nobles (`noble_travel.on_arrival`, leader only) do.
- **[OI-4672]** **Nobody is a carrier on the road**: a soul on a journey is left out of the daily pass (tick_engine passes
  `travelling_cids`) and tells only on arrival; a party mid-road that meets another tells nothing.

## Deed reactions — future epics the user asked to log (ledger pass, 2026-10-21)

- **[OI-4677]** **Gatherings**: organise a feast, hunt, tournament or fair in live play (today only the Span's feast/hunt pursuits and holy-day feasts; tournaments and fairs are world-gen only).
- **[OI-4678]** **Pilgrimage**: shrines exist (small lots with keepers) but no pilgrimage sites and no travel to them. Low priority.
- **[OI-4679]** **Disease & calamity**: no epidemics; calamity is county-wide world-gen history (one deed per event, every soul 5+ in the county knows it).
- **[OI-4680]** **Religious orders**: vows are world-gen only (celibate-clergy faiths, unmarried); no live taking of orders.
- **[OI-4681]** **House ties**: journey_together and the like.
- **[OI-4682]** **Flight**: an unwilling soul whose appeal is refused runs to the countryside or elopes (user loved it; blocked today by the schedule pulling souls home). P3 leaves the hook: stance, the appeal deed and the ruler's answer, a grudge.
- **[OI-4684]** **A bare in-play placeholder enriched later re-rolls its hidden traits** (main.py on-demand without pre-rolled traits), which would drop an Adulterer granted in play. Dealt souls keep theirs.
- **[OI-4685]** **The world-gen history window** (annals HISTORY_YEARS = 40) means no soul 65+ has vows, none 56+ an apprenticeship.

## The herald (deed-reactions P5, backend only)

- **[OI-4689]** **He is not walked**: a cry rides the diplomacy courier spine as an abstract errand (like an envoy) and the herald is simply "at the place" on arrival (`db/herald.py`, marked `# LATER:`). He keeps his seat in the feet lanes meanwhile.
- **[OI-4691]** **Places beyond his own lands** (a neighbour's town, his liege's seat) are not offered: `herald_api._places` knows no "known places" store to draw them from.
- **[OI-4692]** **Wage billed only while seated** (`finance_model.HERALD_WAGE`, added in `finance_engine` step 2 via `herald_wage`, not in `_wage_quota`).
- **[OI-4693]** **A bare 'Herald' role still keys as a courier**: `household_generator.ROLE_SYNONYMS["herald"] = "courier"` (pre-existing), so staffing code counts a seated herald as a courier; the post is kept off him only while he rides a cry (`herald.riding_cids`). Give 'herald' its own role key.

## Deed reactions epic - the gate (2026-10-21)

- **[OI-4699]** **Fixed-text letters older than this epic**: `diplomacy._mint` writes `narration=True` letters from `narrate()` text for every instrument (match_offer, match_reply, ...); war_declare / council_cover / finance_* / alliances letters were not audited. The no-canned-voice rule says a written line is the model's.
- **[OI-4700]** **Judging a letter the lord writes himself** (kindness and insult both land on an enriched reader) has no backend yet.

- **[OI-4702]** **Painter on 8 GB cards: measure before batching** (user idea, 2026-10-22, deferred). On a card too small for the Z-Image transformer (~6 GB) and the Qwen encoder (~4 GB) together, ComfyUI swaps them for every face (`portrait_engine._render` sends one graph per face). The idea: encode every prompt first, then paint them all. Measure first: simulate 8 GB on the 5090 with ComfyUI `--reserve-vram`, time a batch, and check comfy_log.txt for reloads between faces. The swap may be a RAM→VRAM copy of about 1 s, in which case the change buys little. With 16 GB of system RAM it may be a disk reload, in which case it buys a lot. Works today on 8 GB, only slower (user, 10-22).

- **[OI-4704]** **API edition (Claude Haiku 5.5, merged 10-31; off unless SOVEREIGN_LLM=claude) - leftovers.** (1) Dialogue repetition on Haiku: the local model's DRY/min_p anti-repetition samplers are dropped (Haiku 5.5 rejects sampling params); a prompt-side fix needs care (prompt text). (2) The dialogue `turn` grammar is over the API's compile limit, so dialogue runs on a JSON-only instruction (parsed 8/8 in the playtest); a slimmed schema (acts checked by the game, not enumerated) would restore the hard guarantee if malformed turns appear. (3) Background budget 4/min is a first setting from one 22-minute playtest (~$0.36/h unthrottled).
- **[OI-4705]** **seek_belief_probe B9 flakes under `--tier core -j 8`** (10-30 and 10-31: red once, then 3/3 green alone). Owned: find the timing dependence.

- **[OI-4707]** **POI interiors P1, backend (2026-11-01) - leftovers.** (1) The Lighthouse's ROUND rooms (and the mills') keep `landmark_plans._RoundFurnisher` (centre-vs-disc, forced `must`): P1 only adds the keeper's log desk to the lighthouse; the oriented-shape upgrade the review asked for (F8) is not done because mill_probe pins the mills' furnishing. (2) `landmark_roofs` rings/ridges are served in the Room polygons' own frame (rotated by the lot's angle, moved to its place); CONTRACT section 2 says "structure-local metres after the rotation": if the client wants rotation only it subtracts the structure's local_x/local_y. A ground room under a two-storey box with no room above it (the Alpine byre) gets a roof at eave 3.0, not at the box's 5.6. (3) The backend has no latitude: `_landmark_kit`'s "north" (turf) is the cold biomes. (4) Underground (the mine's adit, gallery and ore face), the cove's cave rooms and the hideout's lookout are furnished by their v1 dress run through the zones engine (never forced) but have no vignettes of their own: P3/P4.

## CONVERSION - open items (2026-11-02; plan `~/.claude/plans/conversion.md`)
- **[OI-4710]** **V3 (ask a soul to convert; take your people's faith) leaves undone** (knowingly): (a) **no UI**: the offer chip "Ask Them to Take Your Faith" rides GET /api/offers like every offer, the NPC ask reaches the lord as a matter / letter with chips "Take their faith" / "Keep your own faith", the self act `take_people_faith` rides `/api/player/faith/self_acts` and POST `/api/player/faith/declare {which: "people"}`; none is drawn yet. (b) **every prompt is a placeholder**: `contracts.CONVERSION_ASK_TEXT` / `CONVERSION_FIRST` / `ACT_WORDS_CONVERSION` are empty, so an enriched soul asked to convert is still answered by the RULES (`conversion.rules_answer`) until Opus writes them. (c) **apostasy cases are not wired**: `converted` is a deed with no crime key (`life_deeds.mint` records every deed with `crime_key=""`), so a zealous witness cannot press an apostasy case against a convert FROM the county's faith through the deed -> case path; wanting it means `deeds.law_of` reading `converted` + a church-court county, and mint passing the key. (d) the folk majority behind "Take your people's faith" is a SAMPLE read like `realm_knowledge.folk_faith` (switch to `faith_policy.folk_majority` when V1 lands, TODO in `conversion.py`). (e) a convert who is a council CHAPLAIN, a church head, or a ruler keeps the seat / the realm's state faith unchanged (the chaplain-vs-new-faith clergy check and a ruler's realm following him are V1/V4). (f) the housemates' -20 and the new clergy's +15 of the rite of reception (`_convert_player`) are NOT applied to an ask conversion: the faith ire is `reprice_faith` alone.
- **[OI-4712]** **Folk majority is a plurality** (`faith_policy._plurality`, ties by faith id). A county split three ways is "turned" when the lord's faith leads; there is no 50% rule. The tally counts named souls (commoner placeholders and nobles alike), the player excepted, and is up to a month old (the monthly `_conversion_month` walk); a policy change reads the last stored tally.
- **[OI-4713]** **Tally lives in its own key** (`religion_state["faith_tally"]`, `{count title: {m, t}}`) rather than inside the policy record, so a tolerate county (no record) still has one; the policy record carries `old_faith`, `shocked`, `turned`, `pushed`, `ask`, `soul_rem`.
- **[OI-4715]** **Flight moves souls to the receiving county's TOWN node (the Settlement), not into a house.** The soul's LOCATED_IN and home_id change (as `seekers._settle` does for a settler); the in-memory location dict (`move_engine.place_npc`) is not synced, which the commoners do not need (they are not in it). A moved household keeps no bed; the town's own placeholder pass houses them. Nobody tells the lord.
- **[OI-4716]** **Refugee souls are chosen by a keyed die over households** of unbound plain-`Resident` commoners of the old faith (never nobles, council, church heads, bishops, staff roles, bound industry masters). A soul whose roles are anything but `["Resident"]` never flees, so a farmer who gained a role by some other pass stays; a mixed-faith household moves only its old-faith members who share the roof.
- **[OI-4717]** **The old church head who himself drifts to the new faith loses the office too** (`faith_policy.refit_church`): his title is the old faith's, and clergy_gen S2 needs the title to match the faith; a head of the new faith is stamped beside. The stripped man stays a plain placeholder.
- **[OI-4718]** **Apostasy:** nothing charges 'apostasy' today, so the gate in `church_court.church_sittings` (`faith_policy.apostasy_heard`) is dormant until V3/V4 charge it. Under Encourage/Enforce it hears only a soul gone to a THIRD faith (not the county's official, not the old faith being pressed).
- **[OI-4719]** **A county the lord loses while enforcing**: a transfer to a lord of the county's own (now official) faith keeps the record running (the heir continues the policy); to a lord of another faith the record falls to tolerate with the latch reset and the NEW holder is asked (player: the docket; NPC: by rule). A peace term that converts the realm (`war_engine convert_state_religion`) drops the title's record after commit (`faith_policy.reset`); a Duke/King title it converts has no record to drop, and the counties under it keep their own policy and faith.
- **[OI-4721]** **A county the player inherits is asked when the succession screen closes** (`heir.ack`, or `heir.on_succeeded(first=False)` after a pick; the finance month is the net). A county whose holder changed again before then is asked of whoever holds it.
- **[OI-4722]** **Unmeasured:** conversion rates over years (no faith should flip a realm in a year by drift alone: only counties under Encourage/Enforce move faster; the span run is V5's), and the effect of FAITH_FLIGHT_RATE (1% of the old faith's believers a month) on a long Enforce.
- **[OI-4723]** **V4b (church seizure O3, proselytisers C4, marriage O2; `db/faith_spread.py`) leaves undone** (knowingly): (a) **no UI**: the faith card's `seize_church` self act rides `/api/player/faith/self_acts`, POST `/api/player/faith/seize_church`; nothing draws the chip. (b) **the proselytise pursuit and idle intent are INERT until Opus writes their text**: `span_choice.MENU_TEXTS['proselytise']` and `faith_spread.PROSELYTISE_CHOICE_TEXT` (idle_render) are empty PROMPT placeholders, and the span also needs `span_tables.PURSUITS['proselytise']` + `NPC_PURSUITS` (the entry's fields are in the comment above `faith_spread.span_ready`); the OFF-SCREEN monthly conversion (`faith_spread.preach_month`, from `finance_sweep._people_month`) is live now. (c) the idle intent never names the PLAYER as the one asked (an NPC preacher at the lord is the chaplain mission's, V2), and no `goals.record_goal` is written for it. (d) O2 converts only in the ARRANGED branch of `matchmaking._wedding_scan` (a ruling house, `_arranged_mover`); a common wedding, an AI-picker marriage or a wedding the player makes through `rm.wed` elsewhere does not ask the mover. (e) the O3 seizure takes every qualifying county the ruler holds DIRECTLY (Count titles) in one act; the redemption share (20% of the folk's purse), +30 unrest, -50 opinion, +15 fervor and the NPC odds (3% Ambitious, 6% Greedy a month) are unmeasured constants at the head of `faith_spread.py`. (f) the -50 reaches NPC neighbouring rulers only (`faith_policy._bordering_rulers` never names the player).

## JEALOUSY - open items (2026-11-02; plan `~/.claude/plans/jealousy.md`)
- **[OI-4726]** (a) J1 is the disposition (`db/jealousy.py`: `jealousy_of`, `scar`, `band_word`), the esteem dial and the wronged step; J2 (`db/jealousy_heat.py`) reads it for heat and its outcomes and calls `scar` (see the J2 lines below).
- **[OI-4728]** (c) The shifts (Paranoid +15, Arrogant +10, Trusting -12, Content -12, Humble -10, die +/-12) and the band edges (20/40/60/80, so an average soul reads "watchful") are unmeasured constants; no playtest of the spread yet.
- **[OI-4729]** (d) The wronged step (`virtues.WRONGED_STEP` 10, scaled by the deed's weight, through the day cap) is applied to betraying deed kinds whose `stake_of` for the knower is 'betrayed' or 'victim' (statecraft kinds excluded). It stacks on top of a held-value step (a wronged husband who prizes Loyal takes both, bounded by the 15 day cap). A victim of ANY betraying deed (an assault victim, say) now takes it too - wider than the affair/plot cases the plan names; trim in `deeds._esteem_judge` if a playtest finds it heavy.
- **[OI-4730]** (e) Other `virtues.judge` callers (familiarity learning a hidden trait, feasts, knights) pass no `wronged`; a spouse learning of a hidden Adulterer trait takes no wronged step.
- **[OI-4731]** (f) The envy dial reaches `virtues._lean` (earn and grace rolls), `generator.esteem_core` / `calculate_esteem`, `regard_seed` and main.py's boot esteem backfill. Other readers of the envy flag are unchanged.
- **[OI-4732]** (g) The dossier carries `jealousy` (band word, tier 2 or oneself only); the card draws it as "Heart".
- **[OI-4733]** **Placeholders (Opus):** `jealousy_heat.JEALOUS_LINE` and `BAND_WORDS` (the soul's own "how jealous of whom" line, wired into the volatile `soul_turn_lines` in `main.py`), and `snapshot_facts._GRUDGE_OVER["jealousy"]` (the plain ground of a jealous confrontation; the tie renders as "you hold a grudge against them", written for a wrong, which wants a jealousy wording in `idle_render._tie_words`). The two new `eyeshot.ROMANCE_SIGHT_TEXT` entries (hold_hands, lie_beside) are marked `# Opus to review`.
- **[OI-4734]** **Evidence not yet on record:** a courtship (romance arc) is known to nobody by eyes or word today (no courtship deed exists, `deed_kinds_new` has only `courtship_ended`), so only a SEEN flirt, a learned affair (`intimacy`, `one_night`, `lovers_begun`) and a taken co-wife/concubine are heat. `DEED_WEIGHT["courtship"]` is wired for the day a deed of that kind is minted and told. Reassurance reads only recorded deeds both are in (a kiss, a night, a gift, a wedding); time together and an accepted embrace between a married pair leave no dated record, so they do not cool heat.
- **[OI-4735]** **Constants are guesses until measured:** weights (flirt 15, hand 5, affair 40, co-wife 20), the 30-day half-life, the standing floor 0.3, thresholds (confront 35, rival 60, grievance 60, plot D70 + heat 80, refusal term = heat - 15 as an opinion penalty on the bed's rules answer).
- **[OI-4736]** **IS_RIVAL is a weekly pass** (`jealousy_heat.weekly_rivals`, lifecycle step 4c) over souls that hold a romantic sight memory, a KNOWS_DEED of a relevant kind inside the horizon, or sit in a plural household (no disposition cut-off since 11-02; the curve scales the heat).
- **[OI-4737]** **A bound pair's own bed leaves no deed, so it cannot reassure** (11-02 review): `deeds.record_intimacy` and `eyeshot.remember_romantic_sight` mint no deed for an openly bound pair by design, so the intimacy/tenderness reassurance in `jealousy_heat._deed_evidence` is reachable only for a lover pair or a gift/wedding; a married couple's warm nights cool nothing. Not invented here; needs a dated, private "time together" record if wanted.
- **[OI-4738]** **Scar ledger is in-process** (`jealousy_heat._SCARRED`, 11-02): once per (knower, affair root / plot lead) holds within a session; across a restart a belief-upgrade repeat learn could scar a plot victim again (the affair case is also guarded by `deeds._reacted_to_affair`).
- **[OI-4739]** **Unknown doers are not read** (11-02): a deed learned `saw_unknown` / `told_unknown` adds no heat at all (the beloved is not identified to her); `eyeshot.remember_romantic_sight` still drops a witness who cannot identify the OTHER soul, so "she knows her husband's eyes turn elsewhere, not to whom" (`JEALOUS_RIVAL_UNKNOWN`) is reached only via a sight memory, never from a disguised rival (review finding left open).
- **[OI-4740]** **Standing evidence** (11-02 review, left open): a co-wife taken before her counts nothing and the 3-year age cut-off drops standing evidence to 0 despite `STANDING_FLOOR`; `marriage_strain.jealous_grievances` is wives-only (a concubine whose patron takes another gets no grievance).
- **[OI-4741]** The confrontation is only OFFERED: the jealous beloved becomes the soul's idle `grudge` (over `jealousy`); whether she goes is her own model turn (the headless understudy still confronts only the Vengeful-type grudge).

## People in the game (3D wooden people, branch `people-look`, first cut 2026-11-14; NOT merged)

Built: garment map + adapter (`spikes/mannequin/gamemap/`), packer (`shipasset/`), bake service
(`backend/db/body_bake.py`, `body_api.py`, N worker processes `gamemap/bake_worker.py`), client form
`'person'` (`game/src/render/people/`, `wisps.ts`), clips (`game/public/people/anim/`), 29 new pieces.
Contract: `spikes/mannequin/gamemap/GAME_INTERFACE.md`. Smoke: `backend/db/body_scenario.py` (11/11).
The core probe tier has NOT been run on this branch; it must be green before any merge.

**Carved hands (mittens, 2026-11-15, `garments/mitten.py`, BAKE 10).** The hand joint has no finger
bones, so the mitten is one rigid shape (a cupped hand, the thumb opposed). Left undone: (1) nothing the
3D person holds is attached to its hand yet - the blade and the instrument are still the hidden ghost's,
placed from the torso (`wisps.ts`); the bake now writes where a held thing lies (`extras.hands.grip`, per
hand, in the hand joint's frame) for whoever attaches them. (2) Hand in hand / arm in arm / an embrace
were NOT seen with mittens (the look-dev viewer does not run the game's reach rig): judge in game.
(3) The `Drink` clip holds the hand flat and upright, so a cup lies on its side in it.

- **[OI-4759]** **Bake speed**: ~18 s body solve + 1-11 s dressing per NEW body; not thread-bound (8 threads = 2).
  4 workers = 2.8x. A hall of thirty is still minutes. Levers not pulled: GPU solve (user ruled out for
  now), fewer than 500 solver steps (needs an A/B of body shapes), baking the seat household at world-gen.
- **[OI-4762]** **No bake during world-gen**, and readiness reaches the client by a 4 s poll, not the idle pulse.
- **[OI-4763]** **Never played**: every emote beat (user judges in play; `Add_Duck`, `Add_Perk`, `Add_Look` and the
  reworked giggle/weep/sob were never even rendered), mood idles in a room, paired poses (no hand
  contact; arms pass into the partner; fail on unequal heights), a dye change seen in the real client,
  a change of clothes mid-bake, quitting mid-bake, the setting toggled mid-parley.
- **[OI-4767]** **Client rough edges** (from the builder): `TWIST_SIGN` in `person.ts` is reasoned, not seen (flip it if
  listeners turn away); walk cadence clamps at 2.0x so fast walks slide; seats use fixed offsets
  (0.42 forward, 0.59 up); floor sitters kneel; instruments and blades follow the hidden ghost's torso,
  not the hands; hail
  and confront do not upgrade until the next roster refresh; first use of a clip is fetched and dropped
  if slower than 1.5 s; `heightM` still reports the ghost's height.
- **[OI-4775]** **Stale keys**: the index caches a soul's key until an outfit write invalidates it; ageing past a
  2-year band or a physique change is only picked up after a server restart.
- **[OI-4777]** **Palette side channel**: `host.ts` passes the palette into `PersonSlot.wear` through a module-level
  variable (`wearing()`); the clean fix is a palette argument on `wear` in `wisps.ts`.
- **[OI-4779]** **`TRIM_IS_MAIL = {'bascinet'}`** in `style.ts` names a garment; a bake-side `trim_fabric` extra should replace it.
- **[OI-4781]** **Not drawn (15 catalogue garments)**: breast_band, lunar_circlet, gauntlets, mail_voiders, poleyns,
  livery_badge, shears, tengri_talisman, circlet, dress_pin, ring_brooch, arm_ring, bracelet, plain_ring,
  signet_ring. Faith robes still share the one `cote`; `habit` stands for four different robes.
- **[OI-4784]** **New pieces unchecked** seated, kneeling, bowing, lying; plaits are hidden entirely under any hat.
- **[OI-4785]** **Hands/forearms**: weep on stout bodies sinks ~3 cm into the bust; `Recoil` throws an arm straight
  out; `Stomp` reads as a crouch; forearm twist over range on Recoil/Warm/Rest clips.
- **[OI-4788]** `garments/fit.py:95` RuntimeWarning (invalid value in multiply) on some bakes: unexplained.
- **[OI-4789]** Scratch left outside the repo: `Documents\sovereign-envs\scratch\` (bodies_test*, body_smoke shots, gm_*).
- **[OI-4790]** **MERGED into `prompt-shortening` 2026-11-14 (ff to 951e81c2; core tier 56/56).** The bake worker's INPUTS are
  not tracked: `spikes/mannequin/out/ship/ship_op.npz` and `out/ship_bake/` (`bodies_cache.npz`,
  `lod_neutral.npz`, `poses.json`, `rest_pose.json`, `souls.json`, `solve_cache.pt`, `garments/*.npz`,
  `shape2/`) are git-ignored bake output. They were COPIED by hand from the `people-look` worktree into
  the main checkout (26 MB) so the worker runs here; a fresh clone, another PC or the distributable has
  none, the worker dies at start, and every soul silently stays a ghost. Owed: a tracked kit (or a
  one-command rebuild: `ship/build_ship.py; ship/bake_ship.py`), `body_bake.enabled()` checking the kit
  is present, and a `[bodies]` line in the backend log when a worker exits early. Do not delete the
  `people-look` worktree's `out/` until the kit exists.
- **[OI-4799]** **No bodies are baked during world-gen** (user asked 11-14): owed, a hook after outfits are final that
  queues the player, the met starting cast and the seat household.
- **[OI-4814]** **F8 reports miss Babylon's own log** (`Logger` keeps the console functions it found at load, before
  `ui/BugReport.ts` wraps them): shader compile errors and Babylon warnings never reach `client.json`. Only
  WebGPU device errors are now re-sent as `[webgpu] ...` (gpuGate `surfaceGpuErrors`, installed per tier
  scene by the people host). A general fix would hook `Logger.OnNewCacheEntry` in BugReport.

## One castle, inside and out - Phase A1 lofts (2026-11-21, `db/castle_lofts.py`, plan `logs/unify/PLAN_LOFTS.md`)

- **[OI-4821]** **NO TRIMS in A1** (orchestrator 11-21, the user's "don't make the outside look worse"): a block the
  pass does not loft keeps its authored h and its old inside/outside gap (keep_dims still grows it where
  its rooms need more). Deferred to **A2 (ladders)**: blocks whose top storey has no same-storey door to a
  stairs room (`[lofts] ... as is: no stair reaches its top storey`; over 141 fixture/synthetic plans
  ~130 ranges, ~100 towers, ~70 gates), towers whose stair would rise through a neighbour's roof (68), and
  walks that open on a chamber (5).
- **[OI-4827]** **Curtains stay at their authored h** (7.8 m over a walk at 5.4 m, or 3.4 m on hall_tower): the
  walk-vs-crown gap is an A/B for the user (trim the wall, raise the walk, or leave it).
- **[OI-4829]** **Drum walks**: a round tower's interior walk sits at its body top, the exterior parapet 1.35 m above it
  (R1). Phase B moves the drum parapet, and owns the storey labels ("Loft", "Battlements"), the
  `!keepShell` eaves, ladders in `isTurretRoom`, and `CURTAIN_FACE` under a raised walk (R12).
- **[OI-4832]** **The v12 re-emit** (castle_grounds.upgrade_legacy_castles) steps the razed rooms' occupants into the
  entrance room; LIES_IN, EventNode.room_id, Deed.place_id and PlotNode room refs still dangle. It runs
  at boot only (world revision 24, the KEEPS doctor band, before the seat and the household standing
  up) and re-beds the souls in the keep at that moment; a resident who was away (in the bailey, on the
  road) when it ran is not re-bedded by it (unverified whether a later pass deals her one).
- **[OI-4837]** **Walk groups across blocks** (R3, fix round L12) and a neighbour tower holding a risen shaft are
  coded but no fixture/synthetic plan of the 141 has either (every non-curtain walk is one block's).

## Cutaway v2 (2026-11-21, branch `worktree-cutaway-v2`; plan `logs/cutaway/PLAN.md` in that worktree) — leftovers
- **[OI-4841]** The unfolded storey capsule (bottom 64 px, right margin) has always stood under the minimized-talk chip and the dressing pill (both bottom 96 px, right 14 px): a tall keep's capsule reaches past 96 px. Pre-P6 and unchanged by it (the wall capsule sits beside the floors' foot, clear of both); hide or shift the floors while either shows.
- **[OI-4842]** A low camera that has to cut a lower wing's shell away (keepCover) shows the gap; restoring the wing's interior there is deferred (K1).
- **[OI-4843]** Loft roofs inside: deferred to Phase S (the shell's roof); RB5 reverted.
- **[OI-4844]** **ROUND TOWERS HAVE SQUARE ROOMS (user, 11-21, parked: "a big job, leave it for now").** The castle planner lays
  every storey of a drum/round block out as a square (or a square plus a stair cell) inscribed in the circle
  (arch_tower drum keeps, hall_tower's round tower, curtain round towers). With Phase S showing the real drum
  below the floor on show, it is visible: (1) windows sit on the square room's walls and W projects them through
  up to ~3 m of solid drum to its face (the user: "How do the windows work if the interior is square?!");
  (2) on a round walk tower's top storey the square walk + square stair room leave the rest of the circle as solid
  drum, read as a "groove" in the cut cap (the user: "Why is there a groove in the floorplan for this tower? ...
  unless there were stairs there, why not use the full circle?"). The fix: drum blocks get polygonal rooms
  (12-16 sides) that follow the circle with a normal wall thickness; the stair a sector or a mural spiral, not a
  square cut. Rooms already support `poly`; `castle_grammar/tower_rooms` has drum helpers; W's drum-face windows
  and A1's 1:1 poly loft copy already cope. Needs: planner change (plan v13, cached plans re-planned in place as
  A1 did), furniture/bed fitting in round rooms, A/B stills. Do it before B-II (the walk on the crown lands on
  these towers).
- **[OI-4857]** **Phase S (the exterior cut at the floor on show) leftovers:** (1) the edge-click check is by hand only —
  a click or hover just past the floor's edge must stop on a cut shell (pixelPick `addPickOccluders`),
  never reach a lower storey; no automated pick test covers it. (2) Unserved (old-backend) towers: a drum
  with no `rooms` in keep_dims has no cut shell, so its storeys still stand as the interior's own stacked
  walls under the floor on show. (3) The cross-shell ledge mask (`keepLedgeMask`) covers keepCover's own
  shells only; the interior tier's standalone porch/gate shells (keepShell `only`, no `beside`) can still
  meet a cut shell's plinth coplanar. (4) A great door that straddles the cut is fitted lower (min 2.0 m),
  so on a 3.4 m grade storey it grows back to full height one storey up; a gate arch is dropped instead.

