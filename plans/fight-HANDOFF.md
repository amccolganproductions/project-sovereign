# HANDOFF — Epic B: THE FIGHT, WOUNDS AND SICKNESS (2026-10-28)

Written at the end of the session that built Epic A (The Heir) and A9 (the swearing and the
coronation). Start a new thread here. **Read, in this order:** `AGENTS.md`, `CLAUDE.md`, this file,
then `~/.claude/plans/fighting-schemes-death.md` — its sections "USER DECISIONS — EPIC B round 1",
"USER DECISIONS — SICKNESS", the graveyard/chapel notes, and "EPIC B — v2" (the binding decisions and
the draft phases). Memory: `fighting-schemes-death-survey`.

## Where things stand

- The three-epic plan (user, 10-28): **A The Heir → B The Fight + Wounds → C Schemes & Plots**. A and A9
  are MERGED to `worldtick-clock` (branch `heir`, commits 8aa42c31..968c0ee7 + this file). B is next.
- The user merged A knowing six CORE probes are red — `coin_conservation`, `dearth_matter`, `drama`,
  `econ_step`, `mp_pause`, `needs` — red identically on base code: **the test world moved** (the probe
  testbed is the active world `northwatchmoor-81ea56`, which the user played at 17:09 on 10-28). Not a
  code regression. After `world-titles` merges, point `backend/db/probe_testbed.json` at a pristine,
  never-played world (that branch's runner adds the first-arrival boot a pristine world needs). Until
  then treat those six as known, and judge B's gate by "no NEW red vs `worldtick-clock`".
- Heir/A9 leftovers are in `docs/OPEN_ITEMS.md` ("THE HEIR (Epic A) + THE SWEARING (A9)").

## What A changed that B builds on

- **The player can die and play on**: `death_engine.kill` runs the ordinary death for the player and
  moves the `Player` role inside the transaction (`db/heir.py`: candidates / on_succeeded / choose / ack;
  `GameState.succession` holds the clock until the succession screen is answered). Game over only when
  no ruler of his house lives.
- **Lifted already**: a court may hang the player (`justice_engine._execute`; a GRAVE doom still outlaws
  him), an NPC kill-bite (`crime_actions.bite` -> `murder(..., weapon="bite")`), road deaths
  (`travel_events._maybe_road_deaths`), childbirth/miscarriage/stillbirth (`lifecycle_engine`).
- **STILL SEALED — B lifts it for OPEN fights**: an NPC's blade on the player.
  `crime_actions.murder` / `attempt_murder` refuse "the lord is beyond a soul's blade until the fighting
  is built" unless `weapon == "bite"`. B decides the open-fight path (a fight the player can see and
  answer); hidden killing / assassination stays sealed for epic C.
- The client converges on `sovereign:succession` / `sovereign:gameover` from the HUD, every tick path,
  the journey runner, road events, the war field and chat — a death in a fight only has to reach
  `death_engine.kill`; the screen follows.
- New deed kinds `refused_fealty`, `crowned` (deed_catalog + `virtues.DEED_VIRTUES`); `esteem_probe`
  pins the catalogue count (now 116) — B's new deeds bump it there too.
- `tick_temp_traits` (`temp_traits_engine`) is STILL broken and unwired — B1 replaces it.

## B — the user's binding decisions (short form; the plan file has the full text)

Fists never kill unless Strong (rarely); any weapon can; a bite is a weapon. A fight = a few exchanges;
martial skill (`skills.py`, 0-20) + traits on the dice (today `challenge._mod_might` reads ARMY SIZE —
fix). ONE Combat wheel (renames "Mean"): blows, a weapon drawn, Restrain, Flee, Yield; the talk's
Violence chip and right-click Draw steel retire into it. NPCs fight each other and the player in the
open. Challenge/duel + trial by combat. Inn brawls + arm-wrestling. Rulers mortal in battle (personal
battlefield combat = a future epic). Guards WATCH fist fights/brawls, INTERVENE in weapon fights,
HESITATE before any ruler. Weapons = the clothing `blade` slot (ONE store: the smith's trade goods become
the same garment-items); armour = clothing with a protective value, worn by knights and guards; knights
armed and dressed at dubbing. Looting a dead body. A corpse stays until servants carry it to the GROUNDS
chapel (bier, vigil, funeral there; family crypt; churchyards; a sexton). Sickness: NO contagion; random
onset (Frail more, Strong less); sickness and wounds are ONE condition model — a temp trait removed when
its recovery criterion is met (bed most, rest some, exertion none; the physician adds and stops
worsening; a daily worsening roll; death at the worst); a "keep to your bed" schedule override NPCs and
the player may ignore knowingly; the physician treats the player too.

## Code facts (Flash reads 10-28, key ones Opus-checked; re-verify before building)

- Violence surfaces: wheel "Mean" (`game/src/core/wheelMenu.ts` ~330; `main.py` ~25583); the talk's
  Attempt > Violence (`folioDeeds.ts` ~250, `parley_turn.py` ~1309-1489, `challenge.py` stakes ~80);
  right-click Draw steel (`InteriorTier.ts` ~20072 -> `/api/crime/murder` -> `crime_actions.attempt_murder`
  ~1712); NPC idle `strike` (`idle_engine` ~12229-12457, never at the player); NPC contact acts in a talk
  (`parley_turn` ~2865-2926, ~3348; no stress to the player ~3374). Feud duel `drama_engine._resolve_duel`
  (~2718; `lifecycle_engine.DUEL_DEATH_P` 0.12). Span feast brawl = a deed line only (`span_pursuits` ~2019).
- Animation: wisps are swept garments on a 4-bone rig; blows are procedural emotes (`render/wisps.ts`
  ~495-593 EMOTE_SPECS; `InteriorTier.stageContact` ~11012). No weapons shown, no guard/grapple/fall.
- Items: `ItemNode(id,name,value,bonus,blob)` + `OWNS_ITEM`; satchel vs chest (`inventory_api.py`);
  `trade_catalog.py` sells knife/bow/spear/shield/sword/mail_shirt as SATCHEL items that can't be worn or
  wielded; `outfit_catalogue.py` already has `armour`, `limb_armour`, `blade` slots with no combat stats;
  the violence armour check is a clothing-text substring (`challenge.py` ~769). Knights pay 240d for
  "horse and harness" and get nothing (`knights_make.py` ~1396). Worn items are buried with the dead
  (`death_engine` ~1140-1248).
- Health/wounds: `Character.health` 0-100, never regenerates; the physician (`physician_engine`)
  is NPC-only and never restores health; the sickbed (`lifecycle_engine.take_ill` / `_sickbed_end`) never
  sets a condition the physician treats; war wounds give -health + 'Old Wound' but no `Wounded`.
- The dead vanish: `kill()` severs LOCATED_IN at once (no body, no death pose); the funeral beat uses the
  KEEP's room chapel (`drama_engine` ~1007-1009); the castle also has a GROUNDS chapel lot
  (`castle_grounds.py` ~433).

## How A was built (what worked — repeat it)

- **One spec with FIXED interfaces** in `logs/<epic>/spec.md` (the worktree's git-ignored logs/), then
  parallel Gemini Argon builders split by FILE OWNERSHIP, each brief = phase text + a shared rules file
  (`logs/heir/rules.txt` is a good template), launched by a script file (`logs/heir/run.sh`:
  `agy-run.sh` watchdog, stream-json). Flash for exact small edits.
- **After every build**: read the summary (`logs/heir/summ.py`), `git diff --stat`, real hunks in trap
  files; then `phantom_check.py` with an added-lines map (`logs/heir/prep_check.py` builds the schema
  dump from a READ-ONLY world copy + the added-lines json) and pyflakes for undefined names. They caught
  invented helpers that would have silently disabled whole features (e.g. the swearing roster's officers).
- **Argon diff reviews in 2-3 parallel slices** (`logs/heir/review_run.sh`, `show_review.py`): each found
  real blockers. Verify each claim before acting; fix small ones yourself; send larger ones back as
  narrow briefs carrying the review's own decision.
- **Probes**: Gemini writes them blind; a SONNET agent runs and repairs them (probe-only fixes; code fixes
  only small and in-spec), and triages reds against the main checkout (`worldtick-clock`) as the base.
- **Live UI**: `game/tools/look_bench.py --state wait-turning --script <your.mjs>` on your own ports
  (8021+/5185+). Templates: `logs/heir/succession_shots.mjs`, `logs/heir/swearing_shots.mjs` (dev kill,
  dev teleport, dev place, the enter-home reload flag, taking leave of a walk-up talk). Under webdriver the
  idle pulse is off: nobody walks — stand souls with `/api/dev/place`. No model runs in the bench: spoken
  lines appear as the fixed narration.

## Gotchas hit in A (save yourself the time)

- The worktree guard refuses git/agy/sed commands it cannot verify: put agy runs and multi-step shell in
  a script file and run `bash <file>`; avoid `$(...)` and computed command names in Bash.
- PowerShell 5.1 + `git commit -m @'...'@` with double quotes splits the message: use `git commit -F
  <file>`, written with `Set-Content -Encoding ascii` (utf8 adds a BOM to the subject) or the Write tool.
- **Two `run_probes` runs at once prune each other's cached boot** (the runner's keep-3): hundreds of
  "crashed" jobs on a vanished world.kuzu. Never overlap runners (or look_bench, which shares the cache)
  until `world-titles` (which fixes the runner) is merged; tell the other sessions when you start one.
- The runner keeps failed world copies (0.5-3 GB each) under `backend/db/sovereign_probe_run_*` of
  whichever checkout ran it — delete after checking `LinkType` is empty.
- phantom_check boots `main.py` and drops `backend/worlds/active_world.json` in a worktree: remove it.
- Gemini over-gates (it gated read-only views under the regency) and invents helpers; it runs out of time
  reading 3,000+ line files — name line ranges and say "grep first".
- Prompt text is Opus's (`swearing_prompts.py` is the pattern: the verdict and its reasons as FACTS, no
  example lines, no quoted speech; fixed NARRATION only where a soul does not speak).

## Suggested first moves for B

1. Re-verify the code facts above with 2-3 parallel Flash reads (they move).
2. Opus designs B1 (the condition model) and B2 (the fight engine's dice: exchanges, outcomes, weapon/
   armour values, lethality) as numbers, then an Argon review of that spec BEFORE any build — the user's
   decisions are complete; the numbers are yours to propose.
3. Build in the order the plan file's B v2 lists (B1 conditions, B2 engine, B3 items, B4 bodies/burial,
   B5 guards/law, B6 the Combat wheel + duels/brawls + combat emotes (Opus), B7 fight prompt text (Opus)).
   Every UI/animation/3D piece is Opus; the user wants Argon/Flash for everything else.
4. Epic C (Schemes & Plots, incl. the off-screen court intrigue "C-OFF" and the spy network) is decided
   in the plan file's rounds 1-3 but not yet designed in detail.
