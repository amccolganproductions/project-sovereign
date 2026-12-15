# Project Sovereign — how to work here

**Read [AGENTS.md](./AGENTS.md) first.** It holds the project law — Kuzu, prompts, Windows,
worktrees, testing. It is written for any agent; everything in it binds you too. This file only
covers how the work is divided.

## The working method: three tiers, and you are the orchestrator

Since 2026-08-15 this project runs a multi-model split. You are on a Claude subscription that
runs out; the user holds a **Google AI Ultra** subscription that is comparatively
unconstrained. The codebase is also too large to read directly — `backend/main.py` is
~18,500 lines, `game/src/tiers/InteriorTier.ts` ~8,500. **Reading those files yourself is not
a cheaper option, it is an impossible one.**

The user's rule (2026-10-14, after the model benchmark; replaces the 2026-10-05 split; on
2026-11-12 Gemini 4 Hydrogen replaced Flash 3.8 in the reads slot; on 2026-11-19 Gemini 4 Neon
replaced Argon as the reviewer; Carbon has held the low-budget build slot since 11-12):
**Gemini Hydrogen for code reads and simple tasks; Gemini Neon for adversarial review (with
Carbon alongside on a finished diff); Gemini Carbon for building when Claude usage runs low; Sonnet for medium builds; Opus for the hardest and for all
UI. You orchestrate.** Claude models are reachable through agy too, on Google's meter, but only
as a last resort when this subscription is about to run out and the work needs the brains
(the agy Claude quota is small: one session's use hit "Individual quota reached", 4h44m reset).

- **Gemini 4 Hydrogen (`agy`, `gemini-4-hydrogen-high`)** — code reads (file:line
  investigations, "where is X, what calls Y, is Z still live") and simple tasks: mechanical
  single-file edits with a stop rule. Never put Claude on a code search: it is the token-
  expensive way to do the cheapest job. On the 11-12 bench it matched Flash 3.8's perfect score
  on two exhaustive reads at ~2x the speed and ~1/3-1/2 the tokens (user: "replace flash with
  hydrogen"). Its builds and deep traces are untested, so keep Flash's caution: Flash was
  SHALLOW at tracing "find every X" through runtime paths (1 of 7 on 10-14; a follow-up push
  naming what to re-check made it 3 of 7). A RUNTIME question (what runs, how long, how much memory) is answered by
  measuring, not reading: a fake server, a timer, a sampler beat every model on 10-14.
- **Gemini 4 Neon (`agy`, `gemini-4-neon-high`)** — the adversarial reviewer, TWICE per
  piece of work: on the plan before building, and on the finished diff before you show the
  user (the diff review runs Neon AND Carbon in parallel, findings merged). It replaced Argon on
  11-19 (user: "agreed"): replaying three of Argon's 11-10 reviews, Neon was ~2x faster
  (13-16 min against 23-27), found ~13.5 of 17 known defects against Argon's ~10, and invented
  1 quote in 173 against Argon's 25 in 158. Still run it in the background with a
  `--print-timeout`, and still open every citation a decision rests on.
- **Gemini 4 Carbon (`agy`, `gemini-4-carbon-high`)** — when Claude usage is LOW, Carbon takes
  the builds Sonnet or an Opus agent would have had (it built a probe 16/16 first run on 11-10)
  — never UI work — and is the second reviewer of a finished diff.
- **Sonnet (`Agent` with `model: sonnet`)** — medium tasks: multi-file plumbing that is fully
  specified but needs judgement in the joins (a payload builder plus its writer plus two
  readers, a helper with shared thresholds, a schema use), a new probe against a written spec,
  and every Agent-tool fan-out. Give it the design, the file list, and the same stop rules.
- **Opus** — the hardest tasks. That is you, the orchestrator: prompt text (every prior
  regression came from a prompt), Kuzu queries in trap files, designs, the audits, the
  verdict, the conversation with the user, and **all UI work** (the user prefers Opus's UI;
  never hand UI to Gemini). When a hard build must leave your context (a cross-cutting change
  whose design is still settling in the code, or a phase Sonnet has already failed), give it to
  `Agent` with `model: opus` — never by default.
- **The user** playtests. None of the models can — see the webdriver note below. So every review
  and build brief, to any model, asks for the player's eye (user, 2026-10-14): *will this work
  the way the player would expect, and how might they try something the plan hasn't accounted
  for?* The exact line lives in the agy-exec skill's prompt-composition rules.

What Gemini is bad at, measured, and how the brief compensates (Flash, Hydrogen, Argon, Neon and Carbon; and say in
every brief how the answer will be CHECKED — the stakes are the encouragement that works):

- **It reads what code DOES, never what it is FOR.** It will delete a guard whose comment
  records the bug it prevents. Name what must not change, and why, every time.
- **It never asks "has someone already fixed this?"** unless a required `already_attempted`
  field makes it. Found the prior fix in 3 of 3 narrow briefs with the field, 0 of 3 without.
- **It holds one concern per brief.** Two concerns in one dispatch and the second is done
  loosely or not at all. Split by file ownership and run them in parallel.
- **It forgets a constraint stated two briefs ago.** Restate every rule in every dispatch; a
  `--continue` session is cheaper but not a memory.
- **It improvises at the edge of the brief** (one extra rng draw, a station check widened "to
  be safe"). Audit the diff, never the summary — and fix small slips yourself rather than
  spending a round trip.
- **It hangs on any long subprocess.** Forbid npm/npx/tsc/pytest/probes in every dispatch.

Invoke the **`agy-exec`** skill for Gemini work; it holds the dispatch/audit loop, the worktree
rules and the flag reference. Do not quietly do Gemini- or Sonnet-sized work yourself because it
seems faster — that is how the budget disappears. And do not hand prompt text or a Kuzu query
in a trap file to either of them.

### Dispatch essentials

```bash
# brief + schema in files under logs/<task>/ (an apostrophe in -p '...' breaks the shell);
# from a BACKGROUND session the Write tool is refused in the shared checkout: use $CLAUDE_JOB_DIR/tmp
(agy -p "$(cat brief.txt)" --model gemini-4-hydrogen-high --effort high --mode plan \
    --dangerously-skip-permissions --add-dir "<repo or worktree>" --print-timeout 25m \
    --json-schema schema.json --output-format json < /dev/null > out.json 2> err.txt &)
```

**This exact form is verified (2026-10-20, five parallel runs, all first time); the agy-exec skill's
"COPY THIS FIRST" section has the details.** `out.json` stays 0 bytes until the run ends (Hydrogen
~1-4 min, Neon ~15, Carbon ~25) — wait with a background `until [ -s out.json ]`, never treat empty as hung.
The findings are in the result's `structured_output` field. Drop `--mode plan` for a build.

- **`--add-dir` is mandatory.** Without it `AGENTS.md` does not load and Gemini works lawless.
  Working directory counts for nothing.
- Dispatch through the **Bash** tool, not PowerShell — `< /dev/null` stops a headless run
  blocking on stdin.
- `--mode plan` for investigation: it can read and grep but physically cannot edit.
- **Never let it run npm/npx/tsc in a worktree** — there is no `node_modules` there and it will
  start an install and hang. Typechecking is yours, in the main checkout.
- `--json-schema <file>` forces structured findings. Include an `already_attempted` field:
  Gemini's one consistent weakness is that it will not ask "has someone already fixed this?"
  unless made to. It answered that question wrongly twice in one day, on code whose own comments
  described the bug as solved.
- Independent questions go out as **parallel dispatches**, not one broad one. Narrow briefs, each
  told which questions belong to other investigators.
- `--conversation <id>` continues a session — enormous cache reuse, much cheaper than restating.

### Auditing is not optional

Read the `## Summary of Changes` block, then check it against `git status --short` and
`git diff --stat`. Open real hunks only where they disagree, or where the change touched a
known-trap file (Kuzu query, LLM prompt, anything with a `LIMIT`). **Verify claims of "I changed
nothing" too** — that is exactly the claim that revealed a whole day's diagnosis was wrong.

## Testing law — what automation can and cannot reach

`navigator.webdriver` disables the client idle-pulse loop (`InteriorTier.ts:7669`, inside
`schedulePulse`; also `core/parley.ts:259` and `ui/menu/MenuManager.ts:70` and `:254`).
**No Playwright spec can exercise anything pulse-driven** — the world clock, the feet
lanes, idle turns. A UI run will pass a broken fix.

**But the gate is CLIENT-ONLY.** `/api/idle/pulse` has no such check, so two tiers do
reach pulse-driven mechanics:

- **Offline probes** — `backend/db/*_probe.py`, run through `backend/db/run_probes.py`. Works
  unchanged from the main checkout or a worktree, gives each probe a pristine world copy, and
  fails only on NEW breakage (see `backend/db/probe_baseline.json`). **Three tiers** (user,
  2026-10-27), with `backend/.venv/Scripts/python.exe backend/db/run_probes.py --tier <t>`:
  - **`--tier core` before EVERY merge, by you, the orchestrator, and it must be GREEN.** 56
    probes listed in `backend/db/probe_tiers.json` (money and coin conservation, food, death and
    succession, the parley, doors, saves), ~2 min at `-j 8`, never more than 15. A red core probe
    blocks the merge until its cause is fixed; parking it in the baseline is not a fix.
  - **`--tier weekly`** (everything in neither core nor soak, ~21 min at `-j 8`): once a week,
    and at the gate of a big epic.
  - **`--tier soak`** (`lifecycle_probe`, `probe_finances`, `span_probe`, `war_probe[5/5]`):
    overnight, PC held awake; an epic touching war, finance, manpower or demography also adds it
    at its gate. `SOVEREIGN_PROBE_YEARS` lengthens the first two.
  Tiers combine (`--tier core weekly soak` is the whole suite). Run at `-j 8`: at `-j 2` the whole
  suite took 2.5 hours on 10-27. A new probe lands in weekly; promote it to core only when it
  guards one of the six areas and no core probe already makes its check. Probes must pass on any
  world: on 10-27, 55 of 57 reds came from the testbed moving to a newer world (4d615dc4).
  A fix batch mid-work runs `run_probes.py --changed`: the probes whose file changed or whose
  source names a changed backend module. Never a tier mid-work, never "to see where we are".
  **Agents (Sonnet, Opus or Gemini) never run `--all`, `--tier` or `--soak`**: every brief says
  so explicitly and limits them to their own specific probe(s) — the ones they write or touch
  (`run_probes.py --probe <name>_probe`) — plus tsc. Gemini runs no probes at all (the hang rule
  above).
- **HTTP scenarios** — `backend/db/scenario_harness.py`. Boots real uvicorn on a world
  copy and drives the pulse over HTTP, no browser. `tow_scenario.py` is the worked example.

So the law is narrower than it was, and precise: **automation can test the MECHANICS of
pulse-driven behaviour; it cannot judge feel, prose, or anything the player must see.**
Never cite a green scenario as licence to skip a hand-test of those.

**Long runs hold the PC awake** (user, 2026-10-24): the machine sleeps after ~3 hours without
input, and a sleeping PC silently freezes every sim, soak probe and agent (10-24 lost 3h12m; the
only symptom is every log stopping at the same minute — check System events 42/107). Before an AFK
stretch or any run longer than an hour, hold it awake without touching power settings: a background
PowerShell calling `SetThreadExecutionState(0x80000001)` for the span (`backend/db/balance_sim.py`
does this itself).

Typechecking from a worktree (no `node_modules` there, and junctioning one in destroys the
real one): `python game/gen_worktree_tsconfig.py`, then run the MAIN checkout's
`game/node_modules/.bin/tsc.cmd --project <wt>/game/tsconfig.worktree.json` from PowerShell, or from Git Bash `node "<main>/game/node_modules/typescript/bin/tsc" --noEmit -p <wt>/game/tsconfig.worktree.json` — never `tsc.cmd` from Git Bash: the space in the path breaks it, it exits at once, and a grep for `error TS` then reads as zero errors. Check the exit code.

The standing rule that live-smoke is expected still holds for everything else.

## Branches

Epics land on **`worldtick-clock`**. `master` moves only when asked. Work in a worktree under
`.claude/worktrees/<epic>`; **never junction `.venv`, `worlds`, `ai`, `models` or
`node_modules` into one** — `git worktree remove` follows a junction and empties the REAL
directory. It has happened twice.

Remove worktrees with `python tools/wt_clean.py` (dry run by default;
`--apply --force --prune-branches` to act). It probes the five link sites by name, unlinks
with `rmdir` rather than a recursive delete, and checks the venv and node_modules survive
after every removal. Do not remove one by hand.
