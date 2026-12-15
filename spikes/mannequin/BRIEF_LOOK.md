You are building one lane of a character-look spike for the game Project Sovereign (medieval dynasty sim, Babylon.js client). Offline Python/Blender tooling under `spikes/mannequin/`; nothing touches the shipped game. Read `AGENTS.md` at the repo root for house rules (Windows, worktrees).

## Setup (first)
Run `git merge --ff-only people-look`; if that fails, `git reset --hard people-look` (fresh worktree, nothing to lose). You must end up with `spikes/mannequin/ship/bake_ship.py` present. Work on your own branch; commit when done. Do not push or merge.

Python env (out of repo, built): `C:/Users/afoot/Documents/sovereign-envs/anny/Scripts/python.exe` (torch CPU, anny 0.6.0, warp, scipy, numpy, pillow, trimesh). Blender 5.1: `C:\Program Files\Blender Foundation\Blender 5.1\blender.exe`. Git Bash traps: never run `python -` reading stdin (it hangs) — write scripts to files; never create junctions/symlinks into the worktree. Do NOT run node/npm/npx/tsc/pytest or any game probe (`run_probes.py`). `spikes/mannequin/out/` is git-ignored build output you regenerate in your own worktree:
```
cd spikes/mannequin
python ship/build_ship.py     # ~1 min, writes out/ship/ship_op.npz
python ship/bake_ship.py      # ~4-8 min: solves bodies, bakes ship bodies, dresses them -> out/ship_bake/
python ship/render_ship.py    # Blender previews -> out/ship_bake/preview/ (the FULL set takes ~25 min: render only the sheets you need while iterating; read the script to see how to select)
```
Read `CONTRACT.md` (the GLB contract, including the appended "ship-mesh bake" section) before changing anything.

## Where the spike stands
- Bodies: `shape2/fit2.py` solves each person to frame-relative girths with a tone value; `ship/` turns them into one 8,688-triangle skin with a real head (skull, jaw, chin, nose, brows, sealed lips; eyes filled). Do not edit `shape2/`, `mapping.py`, `ship/build_ship.py`, `ship/apply.py`.
- Clothes: `garments/*.py` author each garment procedurally once on the neutral ship body and bind it to follow every body; `dress.py` / `dress_clothes.py` dress the eight sample souls in `picked_souls.json` from rolled outfit values (`outfit_values.py`, a read-only catalogue).
- The viewer material (owned by the orchestrator, do not edit `game/`): each garment primitive is painted `extras.hex`; `extras.dye2_hex` splits left/right (mi-parti). NEW and available to you: COLOR_0.B = 1 is cloth, **0.5 is TRIM** painted `extras.trim_hex` (a band at neck, cuff or hem; anything between 0.3 and 0.75 reads as trim), and a garment's INSIDE (back faces) is painted `extras.lining_hex` when present. Body primitives keep B = 0.

## The art direction (the user's own words, 11 November)
- He picked the **carved, painted wood** look: figures read as polychrome wooden carvings. "We will fail if we try and get it realistic." Stylised, bold, readable shapes. Chisel planes and deep grooves are a FEATURE; fine wrinkles and realism are not wanted.
- "The clothes need some serious work... the ones here currently look quite basic. We now have more triangles on the bodies, but if the clothes look bad, that's all for naught because clothes will often cover 90% of the body." "The sleeves don't fall naturally."
- "You can be a bit cheeky with time periods, because actually we are borrowing stuff from 1066 all the way to the 1400s."
- Reference: the game's painted portraits of these same kinds of people. LOOK at them first (Read these JPEGs): `C:/Users/afoot/Documents/Project Sovereign/.claude/worktrees/people-look/spikes/mannequin/out/portraits/portraits_0.jpg` ... `portraits_3.jpg`. What they have that the 3D clothes lack: layers (a chemise edge at neck and cuff, a sleeveless overtunic over a shirt, contrasting linings), structure (fitted bodices with square necklines, skirts gathered from a waist seam, sleeves that bag and hang), trim and hardware (fur collars, jewelled girdles, leather belts with buckles and pouches, a cross pendant, plate shoulders over mail), hair that frames the head.
- Figures are usually seen from a few metres away in a candle-lit hall (about 80 pixels tall), sometimes close. Silhouette and big colour shapes matter most; then the close view must not embarrass. Every body type (thin, heavy, busty, child, old) must wear everything.
- Budget: stay near the current triangle counts per figure (about 10-13k triangles dressed); spend triangles on silhouette, not on detail nobody sees. Keep draw primitives per figure few (each primitive is a draw call).

Judge with the player's eye at every look-and-fix round: will this read as a properly dressed medieval person of THEIR body type, and what would the player notice first that is wrong? How might a body the plan has not accounted for (very busty, very fat, a child, a dwarf scaled to 85%) break it?

## Rules of the lane
- At most 5 look-and-fix rounds (render, Read the PNG, fix), then stop and report what is still wrong, plainly. Never ship cloth with the body poking through; leave an item off and say so.
- The September-mesh bake (`bodies.py`, `dress.py`, `dress_clothes.py` with no new flags or env vars) must keep running; ship-only behaviour stays behind the existing `Body.mesh` / environment switches.
- No SMPL/SMPL-X assets. No new pip installs.
- Other lanes are running in parallel in their own worktrees. Stay inside the files this brief gives you; if you must touch a shared file, make the smallest additive change and list it in your report.

## Report back (this is how it will be checked)
The orchestrator will merge your branch, run the bake and the Babylon viewer, and open your PNGs. Reply with: branch and commit; exact regenerate commands; what you built, per item, with triangle counts; what you verified by looking at which image; what is still wrong or left off; every existing file you edited and why; and an `already_attempted` note (what existing code already solved a sub-problem and whether you reused it).

---

