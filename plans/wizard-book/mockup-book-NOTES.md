# C2 — THE BOOK, second reading  (C plus: who bore each child, the A capsules, one tidy right page)
**What changed.** (1) *Kin* gains a **by** pill on every child ("by Consort ▾"): a small popover offers Fate · Consort · Wife 2.. · Concubine 1.. · Lover, only for women the
Household page really holds (a lady: Fate · Husband · Lover). The genogram now hangs the household's women on a bus beneath the lord (dotted line for a concubine, dashed
"Mother · by fate" and "Lover · by fate" ghosts), each child from its mother, twins from one birth node. R8 window under the age ("her window 0–8" / "fate, fitted to her
children"), R9 one womb (a twin refuses another woman, with the reason on hover; typing such an age goes red), R10 (lover's child: no age control, "fate, in her window",
**bastard** baton). "Known as" Secret / Public / Leave to fate; secret = gilt key on child, lover and lord, public = plain, fate = dim dashed key.
(2) *Soul* Character and *Body* Marks of birth use A's capsules: one joined capsule per pair, gold fill + check, the opposite dims, meter "n of 4", Marks of fate beneath.
(3) *Right page*: six type roles and one row grid written as custom properties at the top of the CSS; every right page is set from them and nothing else.
**Tokens (6 lines).** label = Cormorant SC 700 17/24 .04em, hairline under, 6px to its control · row/pill/capsule = Alegreya 500 15 · input 500 16 · note = Cormorant italic 16/20,
6px under ITS OWN control · tag = Cormorant italic 600 14, right-aligned before the die · grid = row 34–42px, label col 80 (28 for numerals in Brothers/Sisters), stepper col 116,
die col 28 at the right edge, gap 8 · sections 16–28px apart, highlight bleeds 8px so text keeps the heading's inset · closing rule = quiet footer pinned to the page foot.
**Decisions.** Kin now has two leaves (Parents & siblings | Children) — the by-controls and notes need the room, and a flagged row puts a flag on its leaf tab. Wife labels are
"Wife 2, Wife 3" (the consort is wife 1), matching the by-menu. Choosing Lover clears that child's age. A fate child hangs from a dashed "Mother by fate" (from the husband /
the late consort when that is the only possible parent). Concubine-born status is not shown. Stale mothers (faith cut the household) turn red, never clear.
**Hard.** Fitting 5 women + 5 children + 8 sibs in 510px: the two-up rows use numerals not names; the tree widens its viewBox and shortens labels tier by tier only when they collide.
The R9/R8 rules had to go through the same "enabled = no NEW issue names this field" test as ages, or one stale pick would freeze every option.
**Verified.** 170 state×page×leaf views at 1600×900 and 1920×1080: no inner scroll, no dense fallback; 34 click assertions pass (`_test.mjs`). `?state=hh5&page=6` etc. jump in.
**Cost for real.** Most: the genogram bus/birth-node layout with per-tier abbreviation (~250 lines), and porting R8–R10 through `kinAges.ts` + `kin_ages.py` with the enabled-test.
Then the by-popover (a11y, focus return), the two Kin leaves + tab flags, capsules (cheap), tokens (cheap, mostly a rename of the rows).
**Still rough.** Below ~1500×850 Realm, Soul and the fullest Kin overflow (no compact tier yet). 12 partners (Tengrism: consort, 7 wives, 4 concubines) shrink the tree to small print.
Concubine names are "Concubine 1" not names; the lover is never named. Mockup controls jump to every state (top-left pill) and are not part of the design.
