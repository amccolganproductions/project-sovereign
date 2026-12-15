# The animation spike (people-look, 2026-11-14)

Question: can borrowed, public-domain clips drive our dressed figures, and can
figures WALK instead of glide? Answer: **yes, the bones match and the clips
play on every body from one file.** What does not survive motion is the cloth
(skirts and cloaks are skinned to the legs), not the skeleton. Everything here
is a spike in the mannequin viewer; nothing touches the game, the rig, the
bake, the garments or `fit_tweaks.json`.

Evidence is in `spikes/mannequin/out/anim/sheets/` (untracked, like all of
`out/`): one contact sheet per clip and figure (`<clip>__<category>.jpg`, top
row from the side, bottom row three-quarter front, style D), two films of the
walk (`film_Walk_Loop.mp4/.gif`, `film_Walk_Formal_Loop.mp4/.gif`).

**Round two (the same day) is the section "Carriage" below**: the user found
round one's walks, idles and seat fit for soldiers only. Its evidence is the
`carriage_*` files in the same folder. Round one's sheets were NOT rendered
again: where a hand-made clip changed in round two (the standing pose's arms,
`Bow`, `Curtsey`, the kneel, `Mood_angry`) the old sheet shows the old clip.

**Round three (the same day) is the section "Cloth on helper joints"**: the
cloth no longer rides the legs. It DID touch the bake's export (garment skin
weights, five garment-only joints) and the viewer's player; it did not touch
the rest shape, the fit, the garments' authoring, the body rig or
`fit_tweaks.json`. Every sheet of rounds one and two (no `cloth_` prefix)
shows the cloth as it moved BEFORE that.

**Round four (the same day) is the section "Round four (P3.5): the missing
clips"**: mood layers for every mood, a beat for every body emote and the
emote table the game reads, recoil and stomp, the solo held poses (the bed
among them) and upper-body layers for the paired poses. Its evidence is the
`p35_*` sheets; the emote beats were checked by numbers, not on sheets.

## How to run it

All from `spikes/mannequin/`, with the out-of-repo Anny venv
(`C:\Users\afoot\Documents\sovereign-envs\anny\Scripts\python.exe`, numpy only
is used). `-I` wherever a script reads the downloaded packs: they are parsed
(JSON + numpy over the binary chunk), never executed.

    python -I anim/retarget.py                 # borrowed clips  -> out/anim/<clip>.json
    python -I anim/retarget.py --only Jog_Fwd_Loop   # any clip of either pack by name
    python -I anim/handmade.py                 # hand-made clips -> out/anim/<clip>.json
    python -I anim/carriage.py                 # the carriage profiles -> out/anim/<Profile>_*.json (after the two above)
    python anim/carriage_sheets.py             # their evidence -> out/anim/sheets/carriage_* (or: walk stand sit compare court mood kneel manners child film)
    python -I anim/verify.py                   # foot slide per body
    python -I anim/twist.py                    # limb twist per clip
    python -I anim/sticks.py Walk_Loop         # source skeleton over ours, out/anim/sticks/
    python anim/sheets.py Walk_Loop Bow        # contact sheets (lady + king)
    python anim/sheets.py --film "Walk_Loop:2.667" --name film_Walk_Loop
    python anim/sheets.py --seq "Walk_Formal_Loop:1.0,Sitting_Enter,Sitting_Idle_Loop:0.7" --name x --cats lady
    python anim/cloth_sheets.py                # how cloth moves, BEFORE / AFTER pairs -> out/anim/sheets/cloth_* (needs out/ship_wardrobe_before)
    python -I anim/cloth_rest_check.py         # the rest shape did not move: two wardrobe bakes compared to the bit

To watch a clip run in a browser:
`node spikes/mannequin/view/render_all.mjs --bake <wt>/spikes/mannequin/out/ship_wardrobe --serve`,
then `http://127.0.0.1:5191/mannequinview.html?shot=clipplay&style=D&seq=Walk_Loop&cats=lady,lord&travel=1&follow=1&anim=1&free=1`
(`repeat=1` restarts a one-shot; `over=Add_Shrug@1` lays a beat on top; `mood=sad`).

The packs live outside the repo (`SOVEREIGN_ANIM_SRC`, default
`C:\Users\afoot\Documents\sovereign-envs\anim_src`): Quaternius, Universal
Animation Library 1 and 2 (Standard), CC0, 65 bones, 43 clips each. The two
packs' skeletons are identical (checked: names, rest translations and
rotations to 1e-5), so one tool takes both.

## The clip file: `sovereign-clip-1`

One JSON per clip, the SAME file for every body (`anim/clipio.py`,
`game/src/dev/mannequinview/mqClip.ts`). 34 clips are 1.5 MB as JSON.

| field | meaning |
|---|---|
| `joints` | the 21 joint names, in skin order |
| `fps`, `frames`, `loop`, `duration` | 30 fps. A loop holds `frames` distinct frames and wraps (frame `frames` = frame 0); a one-shot holds its ends |
| `rot[f][j]` | the ABSOLUTE local quaternion `[x, y, z, w]` of joint j in frame f: `node.rotation = value`, exactly like a `poses.json` table |
| `pelvis[f]` | where the MIDPOINT OF THE TWO HIP SOCKETS (the thigh joints) is, in LEG LENGTHS, from the figure's root on the floor: x left, y up, z forward |
| `travel` | root motion over the whole clip, leg lengths `[x, z]` (walks). The clip itself is in place |
| `source` | borrowed (pack, clip, licence) or hand-made |
| `additive`, `mood` | see "Additive beats and moods" |
| `arms_free`, `arms`, `placed` | round four: see "Round four", "New in the clip file" |
| `carriage` | on a carriage clip: `{profile, arms_free}` -- whose way of moving it is, and how much of a mood's ARM posture may be laid over it (1 hanging at rest, 0.4 swinging in a walk, 0 held). See "Carriage" |

Per body, the player needs two numbers, both read off the rest pose:
**leg** = thigh + shin + the ankle's rest height (the hip socket's height with
the leg straight; 0.66 m on the child, 1.10 m on the knight), and the socket
midpoint in the hips joint's frame. Then

    hips.position = pelvis * leg - R_hips * socketLocal      (root at the floor, unrotated)
    figure x/z   += travel * leg * (time / clip length)      (if it should walk)

The rotations need nothing per body: the rest LOCAL rotations are identical on
all bodies (CONTRACT.md "Skeleton"), so one table poses them all.

## The retarget (borrowed clips)

Every one of our 21 joints has a counterpart (root, pelvis, spine_01/02/03,
neck_01, Head, clavicle, upperarm, lowerarm, hand, thigh, calf, foot); their
fingers and the `ball` (toe) bone have none. Their bone frames (Blender, Y
along the bone) and their reference pose (`A_TPose`) differ from ours, so
nothing is copied locally:

    W_ours_j(t) = W_src_b(t) . K_j        K_j = W_src_b(T-pose)^T . C_j . W_ours_j(rest)

with W = WORLD rotation. `C_j` carries our relaxed-standing rest onto their
T-pose: identity for hips, spine, neck, head and clavicles (both stand
upright), and for arms, legs, hands and feet the rotation that lines up OUR
anatomical frame at rest with THEIRS in the T-pose (bone direction, plus the
elbow/knee hinge for upper arm, thigh and shin; the palm normal for forearm and
hand; the foot's heading and "up" for the foot). Local rotations are then
`parent^T . child` on our own hierarchy; the pelvis track is the midpoint of
their thigh joints divided by their leg length (0.9335 m).

Where the anatomy comes from: their hinge = each bone's local +X (checked
against the axis their own clips turn the joint about: elbows 4.9 / 2.6
degrees off, knees 4.8 / 0.7, carrying 90-99 % of the rotation); their palm
from the finger roots; our hinge from the A-pose table's frames (the contract's
axis table); our palm and foot heading from the rigid hand's and foot's own
vertices (`anim/rig.py Rig.anatomy`).

**Verification** (every number is read back from the written file through our
own forward kinematics; `out/anim/_retarget_report.json`):

* world direction of every limb bone, source against ours, per frame: **0.003
  degrees** worst on the neutral body (that is the file's 5-decimal rounding),
  **4.3 degrees** worst over the eight souls with the same file (their rest
  poses differ by that much: CONTRACT.md's own figure is 4.5-7.7);
* trunk, neck, head, clavicles: the source's turn away from its T-pose against
  ours away from rest: 0.003 degrees;
* the stick figures (`out/anim/sticks/*.png`): the pack's skeleton and ours over
  each other, front and side;
* floor: the lowest sole point per frame. Standing clips sit within 0.4 cm on
  the neutral; walks dip to -1.4 cm (see "toe roll") -- per body -0.7 to -3.1 cm.

## Playback in the viewer

`mqClip.ts` (new): `loadClip`, `sampleClip`, `Timeline` (a run of clips, each
cross-faded into the next over 0.25 s against the OUTGOING clip still running;
the pose is a pure function of time), additive layers, moods.
`mqFigure.ts`: `Figure.play(timeline, start, travel)`; `tick` then drives the
joints from the clip, places the hips from the pelvis track, lays the breathing
delta over chest, mid spine and clavicles (not the head: the clip nods and
turns it), and walks the placement node by `travel`. A figure with no timeline
is posed by the static tables exactly as before (re-rendered: `hall`, `lineup`,
`glide_strip` in style D, all six poses stand).
`main.ts`: `shot=clip` (the contact sheet; a stool is put where a `Sitting*`
clip leaves the seat), `shot=clipplay` (figures playing, optionally walking;
`__mq.setT(t)` steps the clock for a film).
`view/render_all.mjs`: `--anim <dir>` (served at `/mq/anim/`), `--probe-dir`,
`name=` in a probe query, `--film`.

## The clips

Usable = I would put it in front of the player as it is; flaws = it plays and
reads, with the named problem; unusable = not for the purpose named.
Sheets: `out/anim/sheets/<name>__lady.jpg` and `__lord.jpg` unless noted.

### Borrowed, pack 1 (the brief's list)

| clip | verdict | notes |
|---|---|---|
| `Walk_Loop` | usable with flaws | A brisk, slightly forward-leaning walk, arms carried 15-20 degrees out (the pack's mannequin is bulky). Legs and feet good on king, knight, child (`Walk_Loop__child.jpg`, `__martial.jpg`). The GOWN and the CLOAK are the flaw (below). 0.91 m/s on the neutral |
| `Walk_Formal_Loop` | usable with flaws | The better court walk: upright, arms closer. Same stride and speed, same cloth problem |
| `Idle_Loop` | unusable as a court idle | It is a game "ready" stance: feet staggered, knees bent, arms held out. Fine technically. Use the hand-made `Stand_Idle_Loop` |
| `Idle_Talking_Loop` | usable with flaws | Hands gesturing in front of the chest reads well; it stands in the same ready stance |
| `Sitting_Enter` | usable | Stoops and sits; hands come to the knees |
| `Sitting_Idle_Loop` | usable | A forward slouch, hands on knees: a bench, not a throne |
| `Sitting_Talking_Loop` | usable | |
| `Sitting_Exit` | usable | Quick (1 s), a big forward lunge of the head |
| `Fixing_Kneeling` | unusable as THE kneel; usable as work | Down on a knee, hunched over, both hands working at the floor, face down: tending a fire, a wound, scrubbing. Not a kneel before a lord -> hand-made |
| `Interact` | usable | The left arm reaches out and handles something at chest height |

### Borrowed, judged useful (pack 1)

| clip | why | verdict |
|---|---|---|
| `PickUp_Table` | take a cup or a letter from a table | usable |
| `Death01` | the game kills people | usable with flaws: falls on its back; lying, the body is partly IN the floor (stout bodies most) and a gown stays a stiff bell you look into |
| `Sword_Attack` | duels, the yard | usable with flaws: a lunging dash (travel 1.6 leg lengths); the cloak wraps the body, a veil shows its inside |
| `Push_Loop` | cart, door, plough | usable with flaws: an all-out shove, very low; feet slide 4-10 cm a step; unwearable in a gown |

### Borrowed, pack 2 (one figure each)

| clip | sheet | verdict |
|---|---|---|
| `Consume` | `Consume__lady.jpg` | **not eating or drinking**: the source raises one arm out and up at full stretch (using an item), checked on the sticks (`sticks/Consume.png`). Retargets correctly; unusable for the purpose -> hand-made `Drink` |
| `Yes` | `Yes__lord.jpg` | **not a nod**: an arm thrown forward ("go on"). Unusable as a nod -> hand-made `Add_Nod` |
| `Idle_No_Loop` | `Idle_No_Loop__lord.jpg` | usable with flaws: the head lowered and shaking a little, in the ready stance |
| `Idle_FoldArms_Loop` | `Idle_FoldArms_Loop__lord.jpg` | usable with flaws: reads as folded arms from the room camera; the open rigid hands stick up at the chest and the forearms pass a little into each other on the stout king |
| `Walk_Carry_Loop` | `Walk_Carry_Loop__lady.jpg` | usable with flaws: a heavy load, leaning well back; empty arms |
| `LayToIdle` | `LayToIdle__lord.jpg` | usable with flaws: gets up from lying on the FLOOR (roll, crouch, stand). From a bed it needs the bed's height and the lying body lifted out of the floor |
| `Farm_Harvest` | `Farm_Harvest__lord.jpg` | usable: bends to the ground and gathers |
| `TreeChopping_Loop` | `TreeChopping_Loop__lord.jpg` | usable with flaws: a one-armed overhead swing; no haft for the second hand |
| `Sword_Block` | `Sword_Block__lord.jpg` | usable: drops into a guard |

### Hand-made (`anim/handmade.py`)

Keyed poses eased between keys, in mqPose's own terms (degrees about each
joint's axes on the standing pose or on `arms_down`); the legs are never keyed
as angles -- thigh and shin are solved every frame from the pelvis to where the
foot is, so a planted foot stays planted. Solved on the neutral; the other
bodies' lowest leg point stays within 0.3 cm in the bow, 1.6 cm in the curtsey,
3.1 cm in the kneel (the heavier knees go that far into the floor).

| clip | verdict | notes |
|---|---|---|
| `Bow` (2.6 s) | usable | REVISED in round two (see "Carriage": it was curled over): inclined from the hips with the back long, right hand laid on the breast, the left arm hanging, hips going back. Sheet `carriage_bow__lord.jpg` |
| `Curtsey` (2.7 s) | usable with flaws | REVISED in round two: sinks straight down with the back upright, right foot drawn back on its toes, the head inclined, hands lightly at the skirt. Sheet `carriage_curtsey__lady.jpg`. The skirt's back swings out with the drawn-back leg |
| `Kneel_Prayer_Down` (2.0 s), `Kneel_Prayer_Hold_Loop`, `Kneel_Prayer_Rise` (1.9 s) | usable with flaws | **THE everyday kneel** (round two): both knees down, the legs the same, trunk upright, hands together before the chest. See "Carriage" |
| `Kneel_Oath_Down` (1.7 s), `Kneel_Oath_Hold_Loop`, `Kneel_Oath_Swear` (2.8 s), `Kneel_Oath_Rise` (1.6 s) | usable with flaws | **The CEREMONIAL kneel** (an oath, a knighting, homage; the user's decision): round one's one-knee kneel under a new name (`Kneel_*` no longer exists), made erect in round two. See "Carriage". Round one's sheet `Kneel__*.jpg` shows it head-bowed, before the change |
| `Stand_Idle_Loop` (6 s) | usable | Quiet standing, the weight drifting side to side; the viewer breathes on top. The base for the moods. Round two: the arms now hang palm-in at the sides (they were turned palm-forward and held off the body); each carriage profile has a standing idle of its own |
| `Drink` (2.9 s) | usable with flaws | Right hand to the mouth and back (`Drink__lord.jpg`); an open rigid hand and no cup: it reads as a hand to the beard |
| `Add_Shrug`, `Add_Nod` | proof | additive beats, `beats_over_Sitting_Idle__lady.jpg` |
| `Mood_sad`, `Mood_angry` | proof | additive postures, `mood_idles__lord.jpg` |

Also on sheets: `seq_walk_sit_walk__lady.jpg` (walk, sit down, sit, rise, walk
on: the cross-fades), `film_*__frames.jpg` (six frames of each film).

## Carriage (round two, 2026-11-14)

The user on round one: *"slightly on the aggressive side rather than elegant
and defined. They lean forward and walk as if they are ready for a fight ... I
don't think you can use these walks and idles on nobility, and women and men
probably need different animations ... the typical kneel should be more of a
prayer kneel ... Even sitting is leaning quite far forward instead of
dignified."* Measured on the pack's clips: the chest is pitched **18 degrees**
forward in `Walk_Loop`, 14 in `Walk_Formal_Loop`, **23** in
`Sitting_Idle_Loop`; the arms are carried 15-20 degrees out and swing forward
only; round one's own standing pose turned the palms forward.

CARRIAGE is how a person of a given station and sex holds and moves the body.
Seven profiles, each a row of numbers in `anim/carriage.py` (`PROFILES`), each
giving a WALK, a STANDING IDLE and a SEAT (down, idle, rise):
`<Profile>_Walk_Loop`, `_Stand_Idle_Loop`, `_Sit_Down`, `_Sit_Idle_Loop`,
`_Sit_Rise` -- 35 clips, 2.9 MB, the same file for every body as before.
Measured back from the files: the chest is pitched between 4 degrees BACK and 7
forward in every profile's walk, stand and seat except the soldier's walk (10
forward, the pack's 18 nearly halved); the pack's seat was 23 forward.

### The profiles

Step, cadence and speed are on the neutral body (leg 0.873 m); every body
takes the same clip scaled by its own leg. The pack's walk: 61 cm, 90 steps a
minute, 0.91 m/s, the pelvis rising and falling 5.0 cm.

| profile | for | walk | posture | hands | standing | seated |
|---|---|---|---|---|---|---|
| `Martial` | soldiers, knights | 61 cm, 90 /min, 0.91 m/s, bob 4.4 cm: the pack's own stride | the pack's stoop nearly halved (chest 10 degrees forward) | hang a little OFF the body, 85 % of the pack's swing | feet apart, toes out, still | upright, knees apart, a hand on each knee |
| `NobleMan` | lords, kings | 49 cm, 80 /min, 0.65 m/s, bob 3.7 cm | upright, chest open, shoulders back and down, head level | hang quietly at the sides, palms in, 35 % swing | feet under the hips, barely moving | back upright, a hand on each thigh, knees a little apart |
| `NobleWoman` | ladies, queens | **26 cm, 109 /min**, 0.47 m/s, bob 1.5 cm, feet near one line, the foot hardly leaving the floor | upright, shoulders down, the eyes a little lowered | **clasped low in front**, right over left | feet together | back upright, **knees together, hands in the lap** |
| `CommonMan` | townsmen, peasants | 55 cm, 90 /min, 0.83 m/s, bob 3.2 cm | a little round-shouldered, head a little forward | hang loose, palms turning back, 60 % swing | **the weight on one leg**, the other foot out | a slight slouch, forearms along the thighs |
| `CommonWoman` | townswomen | 42 cm, 95 /min, 0.66 m/s, bob 2.2 cm | as the common man, less | hang loose, 45 % swing | feet close, a little on one leg | a slight slouch, hands on the thighs |
| `Servant` | household, attendants | 38 cm, 103 /min, 0.65 m/s (quick small steps) | shoulders forward, **head bowed 18-20 degrees** | **together at the waist** | feet close, still | perched upright, head bowed, hands in the lap |
| `Clergy` | priests, monks, nuns | 37 cm, **77 /min**, 0.47 m/s | upright, head inclined 7 degrees | **folded before the body at the waist** | feet close, still | upright, hands folded in the lap |

### How they are made

**One base clip, a table of numbers, no clip keyed per profile.**

* **The walk is the pack's `Walk_Loop` re-solved** (`carriage.walk`), on the
  neutral body: (1) the path of the BALL of each foot is shortened about its
  own middle (`stride`) and narrowed (`track`), the foot's heel-to-toe roll and
  its clearance scaled (`roll`, `lift`; the sole is never put under the floor,
  which also removes the pack's 1.4 cm toe dip); (2) the pelvis is put where an
  inverted pendulum would carry it -- per frame the height at which the
  straighter leg is all but straight, smoothed round the loop, `rise` of that
  kept -- so a short step makes its own small bob and the knees are not left
  bent; (3) the legs are solved again from the pelvis to the feet (the two-bone
  solve of `handmade.py`); (4) the upper body's MEAN pose is replaced by the
  profile's own posture and only a share of the pack's motion is kept on it
  (`trunk_amp`, `swing`, `head_amp`); (5) `tempo` is a resampling; (6) `travel`
  is fitted so the ball slides least on the nine bodies.
  `Martial` alone keeps the pack's own pelvis and 55 % of its posture: "tidy only".
* **Standing and sitting are keyed** from the same profile row: the posture, a
  stance, a weight shift; the seat is ONE eased move from the standing pose to
  the seat and back (`carriage.blend_bake`: the hips go back before they go
  down, the trunk folds 13-22 degrees at the hips and unfolds on the way, the
  head stays nearly level) -- no stop on the way, so nothing lurches. The seat
  itself: the hip sockets 0.59 leg lengths over the floor and **0.42 leg
  lengths BEHIND the root** (the feet stay where the figure stood).
* **Hands that must be somewhere are PLACED, not keyed as angles**
  (`handmade.Author.place_hands`, new): a wrist position from an anchor (the
  hip sockets, the chest joint), which way the palm faces, where the fingers
  point; a two-bone arm solve on the neutral body gives the rotations. That is
  what made hanging arms quiet, hands meet in front, lie in a lap, lie on the
  breast. It is solved on the NEUTRAL: every other body gets the same
  rotations, so a hand that touches on one body floats or sinks a few
  centimetres on another (see the flaws).

### Verdicts

Usable = I would put it in front of the player. Three look-and-fix rounds at
most per clip; flaws listed instead of a fourth. Sheets:
`out/anim/sheets/carriage_<Profile>_{walk,stand,sit}__<figure>.jpg`
(`sit` is: standing, sitting down, seated, rising, standing).

| profile | figure | walk | standing | seat |
|---|---|---|---|---|
| `Martial` | the knight | usable: a soldier's driving walk, less stooped; the open rigid hands still swing palm-forward | usable | usable: more upright than the pack's bench slouch; the hauberk skirt tents over the knees |
| `NobleMan` | the king | usable with flaws: upright, measured, quiet hands -- the knees still soften more in the swing than a stately walk would; the cloak rides the legs as before | usable | **usable**: back upright, hands on the thighs; the cloak hangs through the stool |
| `NobleWoman` | the lady | **usable with flaws: the walk reads composed, the GOWN is still not clean** (below) | usable | **usable**: upright, knees together, hands in the lap |
| `CommonMan` | the thin man | usable | usable: weight on one leg reads as "at ease" | usable |
| `CommonWoman` | the commoner woman | usable with flaws: the gown's hem as the lady's | usable with flaws: on her stout body in a full skirt the hanging hands lie against the skirt; on a slim body the same arms stand a little off it | usable with flaws: hands on the thighs, moved forward because a lap in front of a heavy belly swallowed them |
| `Servant` | the steward | usable: bowed head, hands together, quick steps -- reads as a servant by itself | usable | usable |
| `Clergy` | the priest | usable: slow, hands folded; the habit's hem rides the legs | usable | usable |

**The gown.** The noble woman's step was shortened in three rounds (32 -> 28
-> 26 cm, the foot lifted a quarter as high, its roll a third). The skirt now
swings far less than under the pack's walk and the body above it is still --
but the back hem STILL flips up and shows its lining on about two frames in
eight (`carriage_NobleWoman_walk__lady.jpg` 0.30-0.45 s, the film), because the
trailing shin must tilt back to bring the foot through however small the step.
**The shorter step makes the gown better, not acceptable; it needs the planned
garment-weights fix.** A clip cannot do more. (Round three made that fix:
`cloth_walk_lady.jpg`. The short step is still right for manners; the gown no
longer needs it.)

### Foot slide (`anim/verify.py`, cm per step over the nine bodies)

| clip | step, neutral | ball under 1.5 cm (round one's measure) | ball on the floor (within 0.5 cm) |
|---|---|---|---|
| `Walk_Loop` (the pack, before) | 61 cm | 0.9 - 5.7 | 0.2 - 1.0 |
| `Walk_Formal_Loop` (the pack) | 61 cm | 1.3 - 6.0 | 0.3 - 0.7 |
| `Martial_Walk_Loop` | 61 cm | 0.7 - 2.6 | 0.3 - 0.9 |
| `NobleMan_Walk_Loop` | 49 cm | 1.2 - 4.1 | 0.3 - 0.5 |
| `NobleWoman_Walk_Loop` | 26 cm | 2.8 - 4.1 | 0.4 - 1.2 |
| `CommonMan_Walk_Loop` | 55 cm | 0.9 - 2.2 | 0.3 - 0.4 |
| `CommonWoman_Walk_Loop` | 42 cm | 0.9 - 4.1 | 0.3 - 0.4 |
| `Servant_Walk_Loop` | 38 cm | 0.8 - 3.6 | 0.2 - 0.4 |
| `Clergy_Walk_Loop` | 37 cm | 1.2 - 3.8 | 0.3 - 0.7 |

In centimetres no walk slides more than the pack's did. **As a share of the
step the short walks look worse by round one's measure (the noble woman 11-18 %
against the pack's 2-9 %), and that is the measure, not the foot**: it counts a
foot as planted while the ball is within 1.5 cm of the floor, and a low flat
step keeps it under 1.5 cm for the first frame or two of the SWING, so the foot
leaving the floor is counted as sliding (the per-frame trace: the planted
frames move 0.00-0.05 cm, the counted centimetres are two frames at push-off).
The pack's own push-off does the same just above the threshold. The second
column counts only frames within 0.5 cm, and is the honest comparison.
`travel` in each file is the fitted value (within 1 % of stride x the pack's).

### Carriage and mood stack

**The clip IS the carriage; the mood is laid over it at run time**, unchanged
from round one: the mood's posture is post-multiplied on the carriage clip's
pose, its `rate` runs the clip's clock (and so the walk's speed: a sad walk is
slower and its feet still do not slide), breath and tremble as before. One
addition (`mqClip.ts addLayer`, `Timeline.armsFree`, `mqFigure.ts`): each
carriage clip says how free its arms are (`carriage.arms_free`), and the
mood's ARM joints take that share of the posture -- 0 where the hands are held
(a sad lady's hands stay clasped while her trunk rounds and her head hangs),
0.4 on swinging arms, 1 at rest; trunk, neck, head and shoulders always in
full. Sheets: `carriage_mood_walk__lady.jpg` (calm / sad / angry noblewoman
walking), `carriage_mood_walk__martial.jpg` (the soldier),
`carriage_mood_sit__lady.jpg`, `carriage_mood_stand__lord.jpg`.

* Sad reads on every carriage. Angry reads as tense and bristling; on a walk
  the forearms come a little forward (no fists; the hands are open).
* `Mood_angry`'s arm part was retuned: keyed in round one on the palm-forward
  stand, it threw the hands of the new palm-in arms out to the sides.
* An additive BEAT (a shrug) is not masked yet: over held hands it would pull
  them apart. Same mask, not wired.

### The two kneels, the bow, the curtsey

* **`Kneel_Prayer_*` is the default kneel** (the user's decision): down in 2.0 s
  (the right foot back, the right knee down, then the left), both knees on the
  floor and the legs the same, the trunk upright, the head a little bowed, the
  hands together before the chest (placed: wrists 4.4 cm apart, palms facing,
  fingers up -- rigid open hands, so they read as praying hands, not pressed
  palms). Sheets `carriage_kneel_prayer__lord.jpg`, `__lady.jpg`, `__child.jpg`.
  **Usable with flaws**: on the way up the arms pass through a forward reach
  (3.3 s on the sheet); the gown lies flat along the shins behind; solved on
  the neutral, the knees end between 2.8 cm IN the floor (the knight) and 1.3
  cm over it on the other bodies; the kneel ends 10 cm behind where the figure
  stood.
* **`Kneel_Oath_*` is the ceremonial kneel** (an oath, a knighting, homage):
  round one's one-knee kneel renamed, made formal: trunk erect, chest open, the
  head only 8 degrees down (an additive nod bows it), the right hand laid on
  the breast and free; `Kneel_Oath_Swear` raises it, palm forward, holds, and
  lays it back. Sheet `carriage_kneel_oath__martial.jpg` (the knight).
  **Usable with flaws**: the left hand at the raised knee is an open hand held
  in front of the knee; the jupon's skirt tents; the sword goes through the leg.
* **Bow**: was curled over (the spine carried 34 of its 39 degrees); now
  inclined from the hips with the back long (21 at the hips, 10 in the spine),
  the hand laid ON the breast (it hung a hand's breadth in front of it).
  `carriage_bow__lord.jpg`. **Usable.**
* **Curtsey**: was a half-sit with the trunk tipped forward and the hands held
  out like paws; now sinks 11 cm straight down with the back upright, the head
  inclined, the hands lightly at the skirt. `carriage_curtsey__lady.jpg`.
  **Usable with flaws** (the skirt's back still swings out with the foot).

### Does carriage read at the game camera's distance?

`carriage_court__gamecam.jpg` (all seven walking in the back row, standing in
the front, the room camera at radius 12), `carriage_court_seated__gamecam.jpg`,
and frame for frame on ONE body: `carriage_compare_men__side.jpg` / `__tq.jpg`
(martial / noble / common), `carriage_compare_women__side.jpg` / `__tq.jpg`
(noble / common / servant), `carriage_compare_men_stand__tq.jpg`, and round one
against round two: `carriage_compare_before_after__side.jpg`.

* **What reads at that distance: where the HANDS are** (clasped low = lady,
  together at the waist = servant, folded = priest, hanging = everyone else,
  off the body = soldier), **the trunk's lean** (the soldier), **the head**
  (servant, priest) and, in motion, **step and cadence** (the lady's small
  quick steps against the king's slow long ones).
* **Men against women: yes** -- by the hands and the step, in any view.
* **A noble man against a common man, standing still: barely.** Upright and
  square against a little slouched on one leg is visible close up and on the
  comparison sheet, not across a hall; clothes carry that difference. Walking,
  the nobleman's slower cadence and still arms do read.
* **The soldier against the common man walking** differ less than I would like
  (both swing their arms; the soldier leans more and carries them wider).

### What a game player needs, and how to pick a carriage (a suggestion; nothing built)

* **Pick** by, in order: (1) ROLE where the role moves the body -- clergy ->
  `Clergy`; a man under arms (knight, guard, captain, anyone armed and on
  duty) -> `Martial`; a servant on duty -> `Servant`; (2) otherwise STATION x
  SEX -- noble -> `NobleMan` / `NobleWoman`, else `CommonMan` / `CommonWoman`.
  A noble knight is `Martial` in the yard and `NobleMan` at table: role by
  what he is doing, not what he is. (3) AGE as a modifier, not a profile: a
  child plays its station's clips faster (rate ~1.15) -- the same file scaled
  by the leg already works (`carriage_NobleWoman_walk_sit__child.jpg`); the old
  want a slower rate and a rounded-trunk layer exactly like a mood (not made).
  A woman in a short dress or hose can take the man's walk of her station: the
  short step is for the floor-length gown as much as for manners.
* **Carriage changes mid-life** (a commoner ennobled, a servant freed, a child
  grown, a knight off duty): swap the clip set and cross-fade at the next loop
  boundary or over ~0.5 s; standing idles of all profiles share the feet's
  place within 12 cm, so the fade does not slide a foot far. Not rendered.
* **A walk interrupted into a seat or a kneel**: the run's cross-fade does it
  (`carriage_walk_into_sit__lady.jpg`, `carriage_walk_into_kneel__lord.jpg`);
  the snapshot blend for an arbitrary interruption is still not built.
* **Speed**: the profiles walk at 0.47-0.91 m/s on the neutral body. Two people
  walking together need one speed: play the slower one's clip faster (the
  lady at rate 1.4 keeps up with the king at 0.65 m/s at 150 steps a minute --
  too quick to be composed; better the king slows to her).
* **Per-body hands**: the placed hands are right on the neutral and within a
  few centimetres on the others (the king's hand on his breast, the stout
  woman's hands at her skirt). The real fix is the same arm solve at run time
  against the body's own surface -- the solve is 40 lines in `handmade.py`.
* **The seat** is 0.42 leg lengths behind the root and at 0.59 leg lengths:
  the game must stand the soul that far in front of the seat, and still needs
  round one's seat-height fix (a child's seat is 39 cm, a knight's 65).

### Flaws, in one place

* The gown and the cloak ride the legs (garment weights, not touched) -- as
  rounds one and two were made. Round three took them off the legs: see
  "Cloth on helper joints".
* Placed hands are exact on the neutral body only, and they twist the arm
  (upper arm 51-73 degrees, forearm up to 90 in a lap; `anim/twist.py`).
* Open rigid hands: clasped hands are two open hands laid over each other,
  praying hands do not press, an angry man has no fists.
* The noble man's knees soften in the swing; the pack's walk underneath is a
  game walk and not all of it can be scaled out.
* Stools in the sheets are drawn where each clip sits; the cloak hangs through.
* Round one's `Sitting_*`, `Idle_*` and `Walk_Formal_Loop` are left as they
  were; the carriage clips replace them for court use.

## Cloth on helper joints (round three, 2026-11-14)

The user and the sheets of rounds one and two: a floor-length gown's hem
follows the shins (it flips up behind, shows its lining and the foot, and
drags like a train -- two frames in eight even at the noble woman's 26 cm
step); kneeling, the skirt lies along the shins as a slab; a cloak's lower
half splits and wraps round the legs; a knee-length skirt lifts over the
raised thigh. All of it is one cause: hanging cloth was skinned to the LEGS.

### What was chosen, and why

Two ways were weighed.

* **Re-weighting only** (more hips and thigh, less or no shin). Rejected: the
  shin weights exist because a SEATED skirt must drape from the knee, and no
  fixed blend of the body's joints is right for both. Cloth on the hips hangs
  in a walk and stands down through the thighs in a seat; cloth on the thigh
  is a lap in a seat and a plank below the knee; cloth on the shin drapes in
  a seat and flips in a walk. The cloak has the same choice between "hangs"
  and "follows", and the legs are simply the wrong thing to follow.
* **Garment-only helper joints, placed by a rule** -- chosen. Hanging cloth
  keeps the weights it had, to the last digit, but on four joints of its own
  (`skirt_thigh.L/.R`, `skirt_shin.L/.R`) and a cloak's lower half on a
  fifth (`cloak`), appended after the 21. Each is a child of the joint it
  replaces with an identity local transform, so the rest shape cannot change
  and a consumer that ignores them gets the old motion. The player places
  them every frame from the body's pose alone -- no simulation, no state, no
  lag: the pose at any instant gives the cloth at that instant (a contact
  sheet, a cross-fade, an interrupted walk and a turn all just work).

The rule in one breath (CONTRACT.md "Cloth helper joints" has it exactly;
`game/src/dev/mannequinview/mqCloth.ts` is it): the upper skirt goes with the
thigh's swing, its rings staying near level in a stride and turning wholly
with the thigh once it is a lap; **the lower skirt hangs from the knee line
and never follows the shin** -- a knee coming down gathers it, a knee on the
floor lays it over the shin pressed low, and the foot pushes the hem along
the floor (a shear: the hem stays level, it cannot flip) only after it has
used up the room the hem had round the feet at rest; **the cloak's lower half
hangs from where the hips are and never from the legs**, pushed back by a
heel or a knee that comes through it.

### The rest shape did not change

`python -I anim/cloth_rest_check.py` (before = `out/ship_wardrobe_before`, a
real bake from the commit before; after = `out/ship_wardrobe`), all eight:
**93,594 vertices in 57 primitives: POSITION, NORMAL, COLOR_0 and indices
identical to the bit**; the body's skin identical; 12,033 garment vertices
re-jointed, the weights the same under a new joint (max error 0.0; the
cloak's sum 4e-8); the bind pose skinned through the new skin moves no vertex
(under 0.001 mm). In the viewer, `lineup` in style D from the two bakes:
13 of 1,440,000 pixels differ outside the hearth's flames (single pixels).
`fit_tweaks.json`, the fit, the bindings on disk and the body rig were not
touched; the re-jointing is the last step of `dress_wardrobe.assemble`.

### Verdicts

Evidence: `out/anim/sheets/cloth_<name>.jpg`, each ONE picture, BEFORE (the old
bake) above and AFTER below, the same clip, instants and cameras; two
after-films. Three look-and-fix rounds at most per kind.

| kind | what | verdict | sheet |
|---|---|---|---|
| floor gown | the noble woman's walk | **fixed**: hangs, hem level, no lining, no train | `cloth_walk_lady.jpg`, `cloth_film_NobleWoman_walk.mp4` |
| floor gown | the common woman (the heaviest body), the child | **fixed** | `cloth_walk_commoner_woman.jpg`, `cloth_walk_child.jpg` |
| floor gown | the pack's 61 cm stride in a gown | better with flaws: it hangs and stays level; the trailing shoe shows under the back hem on a frame or two | `cloth_walk_long_stride_lady.jpg` |
| floor gown | the priest's narrow habit | better with flaws: no flip; the hem is drawn back in a wedge behind the trailing heel (the habit has no room round the feet) | `cloth_walk_clergy.jpg` |
| floor gown | the seat | **no regression**: the seated frames are what they were | `cloth_sit_lady.jpg`, `cloth_sit_commoner_woman.jpg`, `cloth_walk_into_sit_lady.jpg` |
| floor gown | the prayer kneel | better with flaws: a low mound over the calves instead of a slab, the shoes showing behind it; going down (0.5 s) and rising (3.8 s) the skirt over the one raised knee is a flat wedge for about 0.4 s | `cloth_kneel_prayer_lady.jpg` |
| floor gown | the curtsey | **fixed**: the skirt gathers straight down, the knee pushes the front, nothing swings out behind | `cloth_curtsey_lady.jpg` |
| cloak | the king's walk, and the pack's stride | **fixed**: one piece hanging from the shoulders; a long stride's heel pushes the hem back | `cloth_walk_king.jpg`, `cloth_walk_long_stride_king.jpg`, `cloth_film_NobleMan_walk.mp4` |
| cloak | the seat | better with flaws: no split, no wrap; it hangs straight down behind him, through the back edge of the stool and into the floor (the rule knows no furniture) | `cloth_sit_king.jpg` |
| cloak | the prayer kneel, the bow | kneel **fixed** (it drapes back over the calves and feet); bow as before (it hangs from the hips, off the bowed back) | `cloth_kneel_prayer_king.jpg`, `cloth_bow_king.jpg` |
| knee skirts | the knight's walk (hauberk under jupon), the thin man's tunic | better with flaws: the hem no longer goes with the shins; the front still rises with a lifted thigh (it has to clear it) and from the side the hauberk's slit shows its pale lining | `cloth_walk_knight.jpg`, `cloth_walk_thin_man.jpg` |
| knee skirts | the knight's seat and oath kneel | as before (the skirt tents over the raised thigh) | `cloth_sit_knight.jpg`, `cloth_kneel_oath_knight.jpg` |
| all | seven walking at once under the game camera | reads: skirts and the cloak hang | `cloth_court__gamecam.jpg` |

Rounds used: floor gown 3 (the rule; rings level in a stride; toe and heel
kept inside the hem), knee skirts 3 (the rule; rings level in a stride; rings
flatter still -- no gain, not kept), cloak 2 (the rule; the heel, not the
ankle, pushes it).

### What it costs the game

* **Joints**: 4 more per dressed figure, 5 with a cloak (25 / 26 bone
  matrices in the uniforms instead of 21). Draw calls and vertices unchanged.
* **Per frame, per figure**: the legs' joints once more in the skeleton's
  space (8 joints), then a handful of 3 x 3 products per helper; one short
  bisection per leg only while a knee is near the floor. Measured in the
  viewer's 44-figure crowd (`render_all.mjs --only perf --styles D`, twice
  each): CPU frame 2.33 / 2.47 ms before, 2.83 / 2.86 ms after -- about 0.01 ms
  a figure, in spike code that allocates small arrays freely; a game player
  should write it without allocation.
* **The player must**: run the rule after posing and before skinning; give
  those bones a local MATRIX (shear and uneven scale: not a TRS -- in Babylon
  the bone is unlinked from its TransformNode); know the floor's height under
  each figure (a clip-driven figure: its root); read the file extras `cloth`.
* **The bake must**: call `motion.apply` last (milliseconds) and write
  `cloth` -- so whatever bakes bodies at run time (HANDOFF item 4) must too.
* **Clips**: unchanged, 21 joints; nothing is keyed for cloth.

### The player's eye: what the game does that a sheet does not

* **Walk into sit**: `cloth_walk_into_sit_lady.jpg`. **Walk into kneel, a
  walk interrupted anywhere**: the rule has no memory, so any pose on the way
  gives its own cloth; not rendered beyond the sit.
* **A turn on the spot**: everything is computed in the skeleton's own
  space, so turning or moving the root changes nothing. Not rendered. The
  cloth does not lag or swing out in a turn either: it has no inertia at all.
* **A child in a gown, the heaviest woman**: sheets above.
* **A gown AND a cloak**: none of the eight wears both; one was baked for
  this (the lady, her gown, the king's mantle) and looked at walking, sitting
  and kneeling -- both hang, the cloak outside the skirt, kneeling it drapes
  over the skirt's mound. Scratch, not kept.
* **Two layered skirts, a belt's hanging end, a girdle, a pouch**: all on the
  same four joints, so they move as one (the knight's hauberk under his
  jupon, the lady's girdle end in every lady sheet; the steward's shirt
  under his tunic only in the court sheet).
* **Hanging hands beside the skirt**: the fingertips-in-a-wide-skirt flaw at
  rest is unchanged; in a walk the hands now swing beside a skirt that stays
  where it hung.
* **Steps, a dais, a slope**: the floor the rule is given is one height.
  A hem over a step's edge will pass through it.

### Flaws, in one place

* A seated cloak passes through the back of the seat and into the floor.
* Rising from (and going down to) the prayer kneel in a gown: a flat wedge of
  skirt over the raised knee for about 0.4 s; kneeling, the shoes show behind.
* A narrow floor-length skirt (the habit) trails behind the heel; a long
  stride in a gown shows the trailing shoe under the hem.
* Knee-length skirts still rise with the thigh; the hauberk's slit shows its
  lining from the side.
* No inertia: cloth never swings, lags or settles. It reads as carved, which
  suits the look, but a sudden stop is a sudden stop.
* Lying down (`Death01`, `LayToIdle`): the skirt lies along the legs pressed
  low, a cloak's lower half goes under the floor. Not rendered this round.
* NOT from these weights, seen while looking: a dark shard on the thin man's
  tunic skirt at the lifted thigh in his walk (the leg through the cloth). It
  is in the BEFORE bake identically and does not move with any of the rule's
  numbers (`cloth_walk_thin_man.jpg`).
* Hanging sleeves, veils, hair and beards are as they were (rigid).

### Not verified (round three)

* Nothing was watched in motion: every `cloth_*` pair was looked at, and six
  frames of each film; the films were not played, and the live path
  (`anim=1`) was not opened.
* The pairs were rendered a last time after a 2 % tolerance was added to the
  gathering of a hem; of that last render the after-halves of
  `cloth_walk_lady`, `cloth_kneel_prayer_lady`, `cloth_sit_lady` and
  `cloth_walk_knight` were re-opened (small), the others not. Looked at in
  the render before it, full size: `walk_lady`, `kneel_prayer_lady`,
  `walk_into_sit_lady`, `walk_long_stride_king`, `sit_knight`, `bow_king`,
  `court__gamecam`; at half size, after-halves only: `sit_commoner_woman`,
  `curtsey_lady`, `kneel_prayer_king`, `sit_king`, `walk_king`,
  `walk_commoner_woman`, `kneel_oath_knight`, `walk_child`; at an earlier
  state of the rule only (the pair, full size): `walk_thin_man`.
* Bodies: the eight souls. The thirty Fit Studio people and the body types
  were not baked or looked at; their skirts' room round the feet is measured
  per figure, not checked by eye.
* Garments not on the eight: the kirtle, cote, surcoat, houppelande, the
  framework `mantle`, the hip-length pieces. They take the same hand-over
  (by slot), unseen.
* WebGPU, a hall of walking figures, and the game's own renderer.
* `dress.py` / `dress_clothes.py` outputs were not converted or re-run.
* The Fit Studio was not opened after the change (its dresser calls the same
  `assemble`; the viewer's contract check passes on its kind of file).

## Round four (P3.5, 2026-11-14): the missing clips

What the game asks of a body that rounds one to three had not made
(`logs/people-game/PLAN.md` draft 2, decisions 3 and 5): a mood layer for every
mood, a beat for every body emote, the two whole-body one-shots, the solo held
poses, and an upper-body layer for the paired poses so that **a person never
has to turn back into a ghost for a pose**. All hand-made on our own rig in
`anim/p35.py`; nothing reads the packs, nothing touches the bake, the rig, the
garments or `fit_tweaks.json`. 51 new clips, 124 in `out/anim/index.json`.

    python -I anim/p35.py            # the clips (or: moods beats listen pairs oneshots solo rest)
    python -I anim/p35.py --check    # the lying bodies' height over the bed; the mirror check
    python -I anim/p35_emotes.py     # out/anim/emote_table.json (fails if an emote id is unmapped)
    python -I anim/p35_check.py      # the round's checks by numbers (40 s; --fast = neutral only)
    python anim/p35_sheets.py        # evidence, out/anim/sheets/p35_* (port 5193; groups: moods beats listen oneshots solo rest pairs court eye)

**The user's rule for this round (2026-11-14): the emote animations are judged
by him in the game, not on sheets.** So the beats and one-shots were checked by
numbers (`p35_check.py`) and glanced at once on the sheets that already
existed; the other families were looked at once each. What that leaves unseen
is listed at the end of this section, and it is a lot.

### New in the clip file and the viewer's player

| field | on | meaning |
|---|---|---|
| `arms_free` | a held clip that is not a carriage clip (the kneels, the solo poses, the bed) | the same number as `carriage.arms_free`: 1 hanging, 0 held. `Timeline.armsFree` reads `carriage.arms_free ?? arms_free ?? 1` |
| `arms` | an additive clip | what its ARM joints mean: `free` (the default: laid on by the share `arms_free` of the clip underneath leaves), `small` (a tremble, a fidget: laid on in full over anything), `placed` |
| `placed` | an additive clip with `arms: "placed"` | `{joints, weight[frame]}`: for these joints `rot` is NOT a turn but the ABSOLUTE local rotation that puts the hand somewhere (arm IK on the neutral body against the standing trunk turned by the beat's own delta), and the player blends the figure's own arm TOWARD it by `weight` (slerp per joint). One clip then serves standing, seated, kneeling and lying holds, whatever the hands were doing |

`mqClip.ts addLayer(pose, clip, t, weight, scratch, armsFree)` does all three;
`mqFigure.ts` now passes `armsFree` to beats as well as to the mood (round two's
open item "a shrug over clasped hands is not masked" is closed: it is
shoulders only there). `index.json` lists `arms_free` and `arms`.
The viewer also gained `shot=board` (rows of held clips, columns of what is
laid over them), `box=` / `lift=` (a plain box by a figure, the height its
root rests on), more fields in `shot=court`'s `who=`, and `render_all.mjs
--port` (a second runner beside another, its own bake copy and vite cache).

Everything additive must be driven the same way by the game: **`pose = pose *
delta` per joint, the pelvis offset added, the mood's posture first, then the
beats in the order they started; placed joints last-writer-wins.**

### A. Moods: `Mood_<name>` for all ten profiles of `render/mood.ts`

happy, sad, angry (round one), afraid, proud, shy, flirty, disgust, uneasy,
dead. Each is a ONE-FRAME additive posture (`loop: true`, sampled at any time)
plus `mood: {rate, breath, breath_rate, tremble}`; `arms: free`, so held hands
keep their place and only trunk, neck, head and shoulders carry it. `rate`
runs the clip underneath, the WALK too, so it is pulled toward 1 (the ghost's
1.5 for happy and afraid would be a trot: 1.2 and 1.25). `dead` is rate 0,
breath 0, and no posture but the head fallen 12 degrees aside (a posture would
lift a lying head off the bed): the game must also freeze the base clip, which
`rate 0` does.

Looked at (`p35_moods__lady`, `__lord`, `__thin_man`: standing and seated,
held and free arms; re-rendered once after the last retune): **sad and afraid
read at once; proud, happy and shy read as a difference of carriage; flirty,
disgust and uneasy are small** -- a tilt and a turn of the head -- and over a
seated noble with the hands in the lap they are close to calm. `dead` on a
still is calm with the head aside; it is the stillness that reads. Afraid on
free arms draws the forearms up before the body (62 degrees of elbow): on the
king it is one hand held out, which can read as reaching.

### B. Beats: `Add_<Name>`, additive one-shots

Written as functions of time (a laugh is a bounce, a tremble a shake), from
"no change" to "no change". Over ANY hold and over a walk.

| clip | s | arms | what |
|---|---|---|---|
| `Add_Shake` | 1.1 | free | the head shaken, no |
| `Add_Laugh` | 1.7 | free | head back, chest lifted, shoulders bouncing |
| `Add_Chuckle` | 1.1 | free | head a little down, shoulders bouncing small |
| `Add_Giggle` | 1.25 | placed R | head tilted and ducked, the right hand to the mouth |
| `Add_Flinch` | 0.85 | free | head turned off and down, shoulders up, forearms coming up |
| `Add_Wince` | 0.75 | free | head ducked and tilted, one shoulder up |
| `Add_Gasp` | 0.95 | free | chest and shoulders lifted sharply, head back |
| `Add_Startle` | 0.85 | free | shoulders and arms jump, head snaps back (6 degrees) |
| `Add_Tremble` | 1.5 | small | a small fast shake of head, shoulders, hands |
| `Add_Shiver` | 1.5 | free | drawn in, shoulders up and forward, shaking |
| `Add_Sigh` | 1.9 | free | the breath drawn, then chest and head falling |
| `Add_Slump` | 2.1 | free | the whole trunk rounding, the head hanging |
| `Add_Weep` | 2.9 | placed R | head bowed, the right hand over the eyes |
| `Add_Sob` | 3.0 | placed LR | the face in both hands, the trunk folded, shoulders jolting |
| `Add_Bristle` | 1.3 | free | drawn up, shoulders raised and set back, arms off the body |
| `Add_Stretch` | 2.8 | placed LR | both arms up and out overhead, the back arched |
| `Add_Fidget` | 1.9 | small | the hands worrying, the head glancing aside |
| `Add_Sniff` | 0.9 | free | two small quick lifts of head and shoulders (it IS small without a face) |
| `Add_Incline` | 1.7 | free | a bow or curtsey made WITHOUT the feet: seated, kneeling, abed |
| `Add_Talk` | 1.3 | free | a speaking gesture, the right forearm lifted |
| `Add_Duck` | 1.5 | free | a shy duck of the head, aside (for the old ids `shy`, `coy`) |
| `Add_Perk` | 1.3 | free | drawing up (for `proud`, `perk`) |
| `Add_Look` | 2.0 | free | a held look: a small lean, the head level (for `gaze`; the game turns the head) |
| `Add_Shrug`, `Add_Nod` | | free | round one |

Where a hand travels (giggle, weep, sob, stretch) there is ONE clip, not a
variant per held pose: the `placed` arm. What the game must do is in the table
above; nothing else.

**The emote table: `out/anim/emote_table.json`** (`anim/p35_emotes.py`; the
game reads it). All 78 ids of `wisps.ts` `EMOTE_SPECS`, read from the source,
each one of: `beat` 36, `whole_body` 13, `face` 12 (no animation: smile, grin,
frown, scowl, glare, stare, pout, blush, pale, wink, beam, brighten),
`paired_later` 17 (with the `interim` layer to play meanwhile, or null). A
`held` map says what to play instead in a hold the clip cannot be laid over:
`bow` / `curtsy` seated, kneeling or abed -> `Add_Incline`; `recoil`, `struck`,
`stagger` -> `Add_Flinch`; `stomp` -> `Add_Bristle`. `{profile}` in a clip name
is the soul's carriage. The script fails if an id of `EMOTE_SPECS` or of
`dialogue_actions.EXPRESSIONS` is unmapped, if the face set is not the twelve,
or if a named clip is not in `index.json`.

### C. Whole-body one-shots

`Recoil` (1.45 s): a half step back with the right foot, the trunk leaning
off, the hands up open; then home. `Stomp` (1.4 s): the right foot lifted and
driven down, the trunk thrown forward. Legs solved, feet on the floor on every
body (-0.7..+0.2 cm). Both begin and end in the plain standing pose, so play
them as a `Timeline` segment cross-faded from and back to the carriage idle
(0.25 s), from standing only.

### D. Solo held poses

| clip | pose | notes |
|---|---|---|
| `Warm_Stand_Loop` (6 s) | `warm` | hands held open to a fire 0.95 m before the root, low; almost still |
| `Work_Stand_Loop` (3.2 s) | `work` | bent over a bench, hands at 0.93 m ON THE NEUTRAL (1.07 leg lengths: the bench is a fixed height, a child's hands are under it, the knight's over it), the right hand working back and forth |
| `Gaze_Loop` (10 s) | `gaze` | standing still, the hands joined behind the back |
| `Gaze_Sill_Loop` (9 s) | `gaze` at a window | the hands on a sill 0.97 m high (neutral), 0.2-0.4 m before the root |
| `Rest_Loop` (2 s), `Rest_Lie_Down` (2.0 s), `Rest_Rise` (1.8 s) | `rest` | abed on the back; lie-down starts and rise ends SITTING UP IN the bed, legs along it (getting onto the bed from the floor is not made) |

All `arms_free: 0` (the bed clips 0.5).

**The bed placement.** A lying clip is authored ON the bed: put the figure's
ROOT on the mattress top (`root.y = bed top`; the viewer's `lift=`), the hip
sockets are over the root, **the head lies toward the root's -z and the feet
toward +z** (a figure "facing" +z lies with its feet that way). On the back the
body reaches from 0.90 leg lengths behind the root (the crown) to 1.05 in
front (the toes): to centre a body on a bed, put the root 0.07 leg lengths
head-ward of the bed's middle. The pelvis track (0.122 leg lengths up on the
back, 0.261 on the side) seats the NEUTRAL body exactly on y = 0; the other
bodies lie between 0.6 cm over and 3.6 cm into the plane on the back (4.6 on
the steward's side: `p35.py --check`): a mattress gives that much, a board
would show it. No per-body number is needed for a first cut.

**`ride` (not built; what a mounted figure would need).** A seat clip of its
own (astride: the thighs spread about 35 degrees each and turned out, the
knees bent about 70, the feet in stirrups below and a little ahead of the
hips; `Sitting*` and the carriage seats have the knees together and cannot be
bent into it), per carriage or at least martial / other; the pelvis track
carried by the HORSE's back joint and its gait (a walk's 4-beat rock and a
trot's 2-beat rise as additive loops on the rider's hips and spine, phase
locked to the horse's clip); the rein hand PLACED before the navel and the
other free for beats; mount and dismount as whole-body one-shots anchored to
the horse's side; and cloth: a gown or a long cloak over a saddle is the
round-three cloth rule's hardest case (the skirt helper joints would need a
"seated astride" pose of their own). Riders stay ghosts until then (PLAN
decision 3).

### E. Solo-ised paired poses, and the listeners

* `Aloof_Stand_Loop` (7 s): arms closed across the chest, the head turned off
  22 degrees, the weight on one leg. The TIER turns the body away; the clip
  does not.
* `Rest_Side_R_Loop`, `Rest_Side_L_Loop` (`side_r`, `side_l`; static): on the
  side, the knees drawn up, the upper leg forward and across, the under arm
  before the face. `_L` is `_R` mirrored exactly. Same bed placement, but the
  body lies 0.25 leg lengths toward the side it lies on: shift the root that
  much the other way to centre it. Cross-fade between the two sides THROUGH
  `Rest_Loop`, never directly (the direct blend throws an arm up and lifts the
  body off the bed: seen on `p35_rest_sides__lady`).
* `Listen_Sway` (5.7 s), `Listen_Clap` (2.4 s, two claps): additive LOOPS for
  the `ListenStyle`s `sway` and `clap` (`still` plays nothing). Fade the layer
  weight in and out over ~0.4 s. The clap's hands are placed.
* `Pair_Embrace`, `Pair_Kiss` (4 s), `Pair_Handhold_L` / `_R` (5 s),
  `Pair_Dance` / `Pair_Dance_Mirror` (6 s): additive loops with placed arms,
  UPPER BODY ONLY. Each partner keeps its base clip (stand, seat, kneel, lie)
  at the tier's existing anchors and plays the layer: embrace and kiss the
  same clip on both; handhold `_L` on the partner whose LEFT side the other is
  on and `_R` on the other; dance `Pair_Dance` on one and `_Mirror` on the
  other.

**How they read with no hand contact solved** (`p35_pairs_facing__profile`,
`_side_by_side__front`, `__gamecam`): at the game camera's distance two adults
of like height read as an embrace, a kiss, a dance, hands held; the arms pass
INTO the partner's body or sleeves rather than round it, and nobody's hand is
on anybody. It fails where sizes differ: the knight embraces the air over the
child's head and his "held" hand hangs by her face; seated hand-in-hand the
hands are a hand's breadth apart. Nothing here knows where the partner is;
that is P6 (an anchor per pose + arm IK), as the fourth question below says.

### The player's eye

* **A laugh while seated at table, a weep kneeling in a gown**: one clip each,
  rendered over the seat and the prayer kneel (`p35_beats_mirth`, `_kneel`);
  the kneeling hands leave the prayer for the face and come back.
* **A beat fired mid-walk**: additive, so it rides the walk
  (`p35_beat_midwalk__*`, rendered, NOT looked at). A whole-body one-shot
  cannot: the game must hold `recoil` / `stomp` until the feet stop, or play
  the `held`-style fallback (`Add_Flinch`, `Add_Bristle`) while walking.
* **Two beats in quick succession**: they compose (`nod + shrug`, `laugh +
  flinch`, `weep + shake` on `p35_beats_gown_cloak`). Two PLACED beats at once
  fight for the arm: the later layer wins outright while its weight is 1. The
  game should cut the earlier placed beat's weight when a second arrives.
* **A mood changing under a beat**: the mood is its own layer, applied first;
  cross-fade the two postures' weights (0.6-1 s) and the beat is unaffected.
  Not rendered. `rate` must still drive an integrated phase (round one's note).
* **A bow asked of someone seated, kneeling or abed**: `Add_Incline`, by the
  emote table's `held` map. **A stomp at table**: `Add_Bristle`.
* **An emote on a lying body**: trunk beats work; a placed hand travels from
  the bed THROUGH the chest for a few frames on its way to the face (see
  flaws).
* **The dead**: `Mood_dead` over `Rest_Loop` (or any hold) and no beats; the
  game must not fire emotes at a corpse.

### Checks (`anim/p35_check.py`, exit 0; log `out/anim/_p35_check_log.txt`)

1. Coverage, read from the game's source: 10 mood profiles, 2 listen styles.
2. Every additive one-shot is "no change" in its first and last frame (every
   turned joint, the pelvis, every placed weight): it cannot leave a figure
   bent. Every additive loop closes. `Recoil` and `Stomp` end 0.59 degrees
   from where they began (the bake's own repeatability, the same on the bed
   clips' joins: lie-down -> loop -> rise -> lie-down within 0.52 degrees).
3. Ranges: no additive turn over 10-11 degrees on a trunk joint, 12 neck, 25
   head (the biggest: shy 18.8, shake 16.9), 17 clavicle; the summed fold of
   trunk and head at most 45.5 forward (sob) and 29 back (stretch; the laugh
   is 18.7, the startle 16: no head is snapped back); no step over 10 degrees
   a frame off the arms (flinch 9.5) or 22 on them. Twist of the PLACED arms:
   upper arm to 76, forearm to 73, hand to 34 -- inside what rounds one and
   two accepted (131 / 100).
4. Hands and the trunk: every additive layer over six holds (free-armed
   stand, held-hands stand, two seats, the prayer kneel, lying) on all nine
   bodies, laid exactly as `addLayer` lays it: hand and forearm points of the
   BARE body inside the bare trunk. This check CHANGED the clips: with the
   elbow tucked, the hand-to-face arms (solved on the neutral) ran the forearm
   8-10 cm into the bust of the stout bodies; the elbows now go out to the
   side (0-3.2 cm), and the clap moved 8 cm forward. Clothes are not in it.

Also: `anim/handmade.py` and `anim/p35.py` re-run give byte-identical files
(sha1 of every clip file before and after; the clips of rounds one to three are the same files as before this round); the one change to `handmade.py`
(`arms_free: 0` written on the `Kneel_*` clips) adds a field and touches no
track, so no accepted clip moved. `tsc --noEmit` on the worktree: exit 0.

### Flaws, in one place

* **Placed arms are solved on the neutral body.** A long-armed or short-armed
  body's hand lands a few centimetres off the eyes or the mouth; on the stout
  bodies the forearm still presses up to 3.2 cm into the bust (weep), and
  `Pair_Embrace`'s arms close 3-5 cm into the wearer's own bust. Per-body arm
  IK (P6) is the cure.
* **A placed hand's way there is a per-joint blend**, not a path: from a hand
  lying on the bed it crosses the chest (to 11.7 cm inside for about five
  frames: giggle, weep, sob abed).
* **A layer that folds the trunk forward** (slump, sigh, sad, afraid) carries
  the belly into hands the hold keeps before it: to 5.9 cm on the bare body
  (the lady's clasped hands sink into the gown's front for the beat).
* `Add_Talk` on a lying body lifts the forearm through the stout body's hip.
* **Twist on the whole-body clips is over round two's range** (`twist.py`):
  forearm 148 in `Recoil` (palms out), 131-143 in `Warm_Stand_Loop`, 136 at the
  sitting end of `Rest_Lie_Down` / `Rest_Rise` (hand 128), 111 on the side.
  Under sleeves on every sheet looked at; a bare forearm would show a wrung
  wrist.
* `Recoil`: as the hands come down (about 1.35 s) one arm passes straight out
  in front (keys blended joint by joint). `Stomp` reads as a crouch more than a
  stamp: the foot is lifted only 17 cm and the cloak hides it.
* `Aloof` and every placed hand: the hands are open and rigid (no fingers), so
  folded arms end in splayed hands.
* `Work`: the stout woman's belly is in the bench at the distance the bench
  was put; the tier must stand her 5-10 cm further off, or the bench is lower.
* `Rest_Side_*`: on a 0.95 m bed the under hand hangs over the edge unless the
  root is shifted as above; the gown is pulled between the crossed legs.
* Lying, the long cloth (gown, cloak) is the round-three rule's untested case:
  the skirt follows the legs along the bed and lies flat, the cloak is under
  the body and comes out at the sides.
* Wide gown sleeves cross the face in `Add_Stretch`.
* Subtle moods (flirty, disgust, uneasy) do not read at the game camera's
  distance on a seated figure.

### Not looked at (round four)

* **Nothing was watched in motion.** No films. Every judgement is from frozen
  instants.
* **The beats as they now are.** The five `p35_beats_*` sheets were glanced at
  ONCE, before these changes, and NOT rendered again: `Add_Giggle` (slower
  rise, elbow out), `Add_Weep` and `Add_Sob` (elbows out) have never been seen
  in their final shape; `Add_Duck`, `Add_Perk`, `Add_Look` have never been
  rendered at all. `p35_beat_midwalk__thin_man` and `__lady` were not opened.
* One-shots: `p35_recoil__lord` and `p35_stomp__lord` glanced at;
  `p35_recoil__lady` and `p35_stomp__commoner_woman` not opened.
* Solo: looked at `p35_warm__officer`, `p35_work__commoner_woman`,
  `p35_gaze__lord`, `p35_gaze_sill__lady`, `p35_aloof__martial`; NOT opened:
  `p35_warm__lady`, `p35_work__thin_man`, `p35_aloof__lady`.
* Rest: all five looked at; `p35_rest_side_r__martial` and
  `p35_rest_sides__lady` again after the upper leg was brought across (the one
  fix of that family); `p35_rest__lord`, `__lady`, `__child` were re-rendered
  with them and not re-opened (their clips did not change).
* Pairs and listeners: all four looked at; after the handhold's and the
  dance's palm were turned (forearm twist 104 -> 68, 102 -> 9) and the clap
  moved, `p35_listen_pair_layers` and `p35_pairs_side_by_side__front` were
  looked at again; `p35_pairs_facing__profile` and `p35_pairs__gamecam` were
  re-rendered and NOT re-opened.
* The `court` and `eye` groups of `p35_sheets.py` (moods, beats and solo poses
  under the game camera) were never rendered.
* Moods over the kneel, the bed and a walk; a mood changing; `Mood_dead` on a
  lying body: not rendered.
* The hand / trunk check is the bare body against the bare trunk in convex
  slices: garments, the head (a hand THROUGH the face would not be caught),
  the thighs (a hand into a lap) and the other arm are not in it.
* The live viewer paths (`anim=1`) were not opened this round either.

## Findings

### Where 21 joints are not enough

| what | what is seen | picture | recommendation |
|---|---|---|---|
| **Toe roll** | The source foot rolls over its ball joint at push-off; our rigid foot turns as one piece, so the toe tip dips 1.4 cm under the floor on the neutral, 0.7-3.1 cm over the eight | `toe_Walk_Loop__lord.jpg`; `Walk_Loop__martial.jpg` at 0.67 s | **Accept.** The floor hides it; boots and gowns hide the rest. If it ever shows: flatten the foot's pitch at push-off in the retarget (a clip-side fix, no rig change) before considering a toe joint |
| **Twist** | No twist joints, so a limb's whole twist lands on one joint. `anim/twist.py`: walks stay under 36 degrees; hands on the knees turn the WRIST 53-100 degrees (`Sitting_*`), reaching and pushing turn the upper arm 64-131 (`Interact`, `Fixing_Kneeling`, `Push_Loop`), the ready stance turns the shin 42 (the pack turns the foot out at the knee) | `twist_wrist_Sitting_Exit__thin_man.jpg`, `twist_shoulder_Push_Loop__thin_man.jpg` -- **I could not make it read as wrong** in the carved look at these sizes; sleeves cover it | **Accept for now**; watch tight sleeves and bare arms in a parley-distance shot before deciding. First candidate if it shows: a forearm twist joint per arm |
| **Fingers** | Hands are one rigid, slightly open shape: folded arms leave fingers sticking up, nothing can be held (cup, sword, axe haft), no fist for anger, a hand on a knee does not close | `Idle_FoldArms_Loop__lord.jpg`, `Drink__lord.jpg`, `mood_idles__lord.jpg` (angry) | **Accept** in the carved look. The cheap gain is not 30 finger joints but two or three whole-hand SHAPES (open, closed, holding) swapped per clip -- mesh work, no rig change |
| **Seat height** | A sitting clip leaves the hip sockets at 0.60 leg lengths: 39 cm over the floor on the child, 66 cm on the knight, so the seat each implies differs by a quarter of a metre, where a game bench is one height (46 cm) | `Sitting_Idle_Loop__*.jpg` (the stool is drawn where the clip sits) | **Fix when it goes in the game**: move the pelvis to the real seat and re-solve the legs to keep the feet down (the two-bone solve is in `handmade.py`, ~80 lines to port) |
| **Lying** | The pelvis track scales with the legs, not the body's depth: a lying body is partly under the floor (heels -4.6 to -7.8 cm in `LayToIdle`, backs and cloaks more) | `Death01__lord.jpg`, `LayToIdle__lord.jpg` | **Fix when it goes in**: for clips flagged as lying, lift the root by the body's own lowest point (the viewer's `settle` already measures that) |

**What a rig change costs.** The 21 joints are what is left after Anny's own
rig (102 bones) has its other bones folded in (`common.py rig_config`,
`bones_to_remove`); the toe, twist and finger bones exist there. Keeping one
more is a small change to the BODY's skin, but it invalidates everything that
stores weights or joint indices against the 21: every garment binding
(`out/garments/*.npz`, committed) must be rebuilt, the ship bake and the eight
dressed figures re-run, `poses.json`, `mqPose.ts`, the viewer's contract check
and CONTRACT.md updated, and the fit's fingerprints (`fitstudio/regress.py`)
re-written; the user's `fit_tweaks.json` should survive (the fit is solved in
the rest pose) but that must be looked at, garment by garment. Clips survive:
they name their joints, and a joint they do not name keeps its rest. **I did
not run a bake with a different joint set**; the list above is from reading
the contract, not from doing it. My recommendation is not to change the rig for
anything this spike found.

### Where skinned cloth breaks in motion

(As found in round one, with the cloth on the legs. Round three acted on the
first three rows -- "Cloth on helper joints" above has what became of each;
hanging sleeves, hair, veils and beards are as they were.)

| what | what is seen | picture | recommendation |
|---|---|---|---|
| **Floor-length skirt in the walk** -- the worst thing here | The skirt's leg-split weights carry the hem with the shins: every stride throws the hem forward and back, flips it up to show the lining and the foot, and drags a wedge of skirt behind like a train. The same on the child's gown | `Walk_Loop__lady.jpg`, `Walk_Formal_Loop__lady.jpg` (0.33-0.83 s), `Walk_Loop__child.jpg`, both films | **Needs a fix before any gowned figure walks.** It is a garment-weights matter (not touched here): let a long skirt follow the thighs and hips far more than the shins and feet, so the hem hangs and only the knees push the front. A clip-only stopgap is a short-stride walk for gowned figures (less swing, less travel) |
| **Knee-length skirts and the hauberk** | The front lifts and shows its inside as the thigh rises | `Walk_Loop__martial.jpg` 0.50 s, 1.17 s | Same fix, smaller |
| **Cloak / mantle** | Its lower half rides the legs: it splits and flaps round each leg in the walk, wraps to the front in a lunge, tents in a kneel, and hangs through a seat. A hand swept back comes through it | `Walk_Loop__lord.jpg` (three-quarter row), `Sword_Attack__lord.jpg`, `Sitting_Idle_Loop__lord.jpg` | **Needs a fix** of the same kind: a cloak should hang from shoulders and trunk and take nothing from the legs. Through-the-seat: accept |
| **Hanging sleeves** | Rigid with the forearm: they stick straight out when the arm lifts or reaches | `Idle_Talking_Loop__lady.jpg` 2.57 s, `Interact__lady.jpg`, `Consume__lady.jpg` | Accept for now; they are the next candidate for "falls by gravity" after the skirt |
| **Deep bends in a gown** | Kneeling, crouching, lying: the skirt folds flat with the shins or stays a stiff bell | `Fixing_Kneeling__lady.jpg`, `Push_Loop__lady.jpg`, `Death01__lady.jpg` | Accept for kneel and sit (they read); do not use the crouching work clips on gowned figures |
| **Belts, girdle chain, sword** | Ride the hips rigidly; nothing broke | all sheets | Accept |
| **Hair, veil, beard** | Rigid with the head; nothing broke at sheet size. A veil seen from above in a lunge shows its hollow inside | `Sword_Attack__lady.jpg` | Accept. Not looked at close up |

### Feet and hands

* **Foot sliding** (`anim/verify.py`, the ball of the foot while it is down, the
  figure moved by the clip's own travel times its leg): `Walk_Loop` 0.9-5.7 cm
  a step (2-9 % of a step), `Walk_Formal_Loop` 1.3-6.0 cm, `Walk_Carry_Loop`
  2.1-4.3 cm, `Push_Loop` 3.9-10.1 cm. It comes from our thigh:shin proportion
  differing from the pack's. **Accept** for walks.
* **Hands through skirts.** Not seen in the borrowed walks -- the pack carries
  the arms wide. Seen: hands into the folded skirt in `Fixing_Kneeling__lady`,
  a hand through its own hanging sleeve in `PickUp_Table__lady`, forearms a
  little into the chest in `Idle_FoldArms_Loop__lord`. The standing-pose
  fingertips-in-a-wide-skirt problem (HANDOFF) is unchanged. **Accept.**
* **Arms copied by direction** fit a slim mannequin: on a stout body a hand laid
  on the chest or the knee sits a little in or off it. A contact that matters
  (hand to mouth, hand on heart) needs the hand placed, not the arm copied.

### How the game might use it that the spike has not covered

* **A clip interrupted half way / walk into sit**: the run cross-fades and it
  looks right on the sheet (`seq_walk_sit_walk__lady.jpg`), but it blends two
  clips that are both known in advance. A real player must blend from whatever
  pose the figure is in at the moment of interruption (a snapshot). Not built.
* **A kneel started while turning**: the root joint is never touched by a clip,
  so facing and position stay the game's; untested with a root that turns.
* **A child**: the same file, scaled by its own leg (`Walk_Loop__child.jpg`):
  fine. **A very heavy body**: the king throughout: fine in the legs, arm
  contacts loose. **A floor-length gown**: see above.
* **Speed**: a walk's speed is the clip's (0.69 m/s child, 1.15 m/s knight). If
  the game moves a soul at another speed the feet slide in proportion; play the
  clip faster or slower to match rather than moving the figure independently.

## Additive beats and moods (the coordinator's questions)

**1. Can short emote beats be played additively over a held pose or a loop?
Yes; built and shown** (`beats_over_Sitting_Idle__lady.jpg`: a shrug at 0.35 s
and a nod at 1.9 s over the borrowed seated idle). An additive clip stores, per
joint, a turn to post-multiply onto whatever the figure is doing (`pose =
pose * delta`, about the joint's own axes), starting and ending at "no change".
It works on our rig for the same reason one pose table fits all bodies: the
joint frames are the same everywhere. What I learned about its limits:

* Trunk, neck, head and clavicle beats are safe over ANY pose (nod, shake,
  shrug's shoulders, sigh, slump, gasp, laugh's bounce).
* Arm beats mean what they were keyed to mean only where the arms are roughly
  hanging or resting; over arms already raised the same turn goes somewhere
  else. Beats that need a hand to ARRIVE somewhere (hand to mouth, to the face,
  to the heart) cannot be additive: make them per held pose (standing, seated,
  kneeling: three variants), or place the hand by IK.
* The viewer has: a list of layers, each a clip with a start time and a weight.
  A game player would also need: a per-joint mask (a nod must not fight a clip
  that is itself turning the head), a rule for two beats at once (today they
  simply compose), and variants chosen by the held pose.

**2. The 36 emotes.** FACE, dropped by the user's decision (12): smile, grin,
frown, scowl, glare, stare, pout, blush, pale, wink, beam, brighten. BODY (24):

* additive, upper body, worth hand-keying (19): nod, shake, shrug, laugh,
  chuckle, giggle, flinch, wince, gasp, startle, tremble, shiver, sigh, slump,
  weep, sob, bristle, stretch, fidget. (tremble / shiver are the mood's
  tremble as a short burst; weep / sob want a hand to the face -> per-pose
  variant; fidget wants fingers and will be forearms only.)
* whole-body one-shots, need the feet (4): bow and curtsy (made), recoil (a
  half step back), stomp.
* hardly readable without a face (1): sniff.

Two are made (`Add_Shrug`, `Add_Nod`); each took minutes once the tool existed.
At that rate the 19 are about two days including looking at each on a standing,
a seated and a kneeling figure.

**3. Mood idles: one base idle plus a per-mood layer, not a clip per mood.**
Shown: `mood_idles__lord.jpg` (calm, sad, angry on `Stand_Idle_Loop`). A mood is
(a) a held additive POSTURE (one frame: sad rounds the trunk, hangs the head,
drops the shoulders; angry lifts the chest, raises the shoulders, bends the
elbows) and (b) the scalars the ghost already has in `render/mood.ts`:
`rate` -> the idle's tempo, `breath` -> breathing depth and rate, `tremble` ->
a small fast shake of head and forearms, `lift` -> the posture's pelvis offset.
`sway` would scale the base idle's motion about its mean pose (needs each
clip's mean pose; not built). `drift`, `bob` and `wind` belong to the floating
ghost and have no counterpart on a standing figure with skinned cloth. The same
posture layers go over the seated and kneeling idles (trunk and head only).
Cost: ten moods are ten small tables, about a day with looking; a clip per mood
per stance would be forty clips for less control. When a mood changes the
player should cross-fade the posture weights over ~0.6-1 s and ease the
scalars; the tempo must drive a phase that is integrated (`phase += dt * rate`)
-- the spike's `time * rate` would jump if the rate changed mid-run. Angry
reads as "exasperated" more than angry: no fists.

**4. The 27 paired poses** (a judgement, nothing built). One clip per figure
cannot make two bodies of different sizes meet: directions are copied, contact
points are not. It needs both of:

* **an anchor per pose**: place figure B's root relative to A so that ONE named
  contact coincides (hips on a lap, chest to chest at the two bodies' own
  depths, shoulder to shoulder), computed from both bodies' joints and a girth
  measure read off the bind mesh;
* **arm IK** for the hands that must land (handhold, a hand on a shoulder or a
  back, seat_hands): the two-bone solve of `handmade.py`, run after the clip,
  aimed at the partner's joint or surface point. No leg IK.

Per-pair offsets alone will not do: bodies differ too much for a table of
pairs, and a child with a knight is exactly the case that breaks. Rough cost: anchor +
arm IK in the player 2-3 days; the 27 poses as keyed pairs about half a day
each including looking at three size pairings: two to three weeks. Cloth will
pass through cloth (cloak in an embrace, gown on a lap); accept.

## Not verified

Round two (carriage):

* Nothing was watched in motion: every `carriage_*` sheet was looked at, and
  six frames of each of the two films; the films were not played. Sheets
  rendered again after a late change and NOT re-opened in their last version:
  `carriage_NobleMan_sit__lord`, `carriage_NobleWoman_sit__lady` (looked at
  before the standing arms changed), `carriage_NobleMan_stand__lord` and
  `carriage_NobleWoman_stand__lady` (looked at in a framing that cut the
  heads), `carriage_kneel_prayer__lady` (before the hands were lowered 4 cm),
  `carriage_mood_walk__lady` and `carriage_mood_sit__lady` (before
  `Mood_angry` was retuned), `carriage_compare_men__side` (before the common
  man's stoop was reduced a little), `carriage_CommonWoman_walk` / `_stand`.
* Each profile was rendered on ONE fitting figure (and the men's and women's
  comparison on the steward and the lady); the other bodies are covered by the
  foot-slide and lowest-leg-point numbers only (`out/anim/_carriage_log.txt`).
* The live viewer paths (`anim=1`) were not opened; the arm mask was seen only
  on frozen sheets, and never across a cross-fade from a free-armed clip to a
  held-hands one.
* A change of carriage mid-life, the old, and a mood changing during a walk
  were not rendered. Additive beats over held hands were not rendered.
* Two souls walking together at one speed were not rendered.
* The game camera sheet is one still at radius 12; nearer or further was not tried.
* Twist was measured, not looked at close up: `anim/twist.py` on the carriage
  clips gives 51-73 degrees on the upper arm for held and placed hands and
  84-90 on the forearm for hands in a lap or on the thighs -- inside the range
  round one accepted (53-100 wrist, 64-131 shoulder), under sleeves.
* Round one's sheets were not rendered again (see the top of this file).

Round one:

* Nothing was watched in motion by eye: I looked at every contact sheet and at
  six frames of each film, not at the films playing. (`Walk_Loop__lady` and
  `__lord` were looked at on their first render and rendered again later from
  the same clip; the second files were not re-opened.)
* The live paths (`anim=1`, `repeat=1`, `free=1`) were not opened in a browser;
  only frozen-time renders and the stepped film went through the code.
* Only the lady, the king, the child and the knight were rendered in clips; the
  other four souls are covered by numbers only.
* WebGPU with clips, the cost of a clip per frame, and a hall full of walking
  figures were not measured.
* Babylon's `AnimatorAvatar` run-time retargeting was not tried; the offline
  route made it unnecessary.
* Twist: measured, but not caught looking wrong; a close bare-arm shot might.
* Additive beats over the kneel, and moods over the seated idle, were not rendered.
