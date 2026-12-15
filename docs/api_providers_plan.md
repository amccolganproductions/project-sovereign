# Dialogue model providers — Local, Claude API, NanoGPT (plan v2, 2026-11-21)

> **v2 = v1 + the Neon plan review (14 findings, all citations opened; 13 accepted, 1 corrected).
> §11 lists every amendment; where §3–§10 and §11 disagree, §11 wins.**

**Why.** Many playtesters cannot run the local models at an acceptable speed. Let the player pick
the engine in Settings: a local model (E4B / 26B / 31B), **Claude** with their own Anthropic key,
or **NanoGPT** with their own NanoGPT key. NanoGPT also paints portraits (Z-Image-Turbo — the
same model the local ComfyUI path already uses). Each cloud provider gets a short in-game
"how to get a key" page with clickable links.

**Branch:** `api-providers` (worktree `.claude/worktrees/api-providers`, off `worldtick-clock` 1aca5e8d).
**Status:** plan only. User decisions in (age floor 18 everywhere; guardian answers under 18).
v1 reviewed by Neon → v2. Nothing built.

---

## 1. What exists today (verified 11-21; citations opened)

- Every LLM call (≈60 sites) goes to an OpenAI-shaped server on `127.0.0.1:8080` with
  `model="default"` (`backend/main.py:2650`, `backend/db/population_engine.py:87`,
  `backend/prompt_editor_api.py:242` via raw httpx). **No call site knows which model answers** —
  that is the seam this plan uses. Nothing at the call sites changes.
- The "API edition" (merged 10-31): `backend/claude_bridge.py` (543 lines) is a FastAPI server
  that impersonates llama-server on :8080 and forwards to Anthropic. It is chosen **only at
  launch** by `SOVEREIGN_LLM=claude` (`backend/llama_launch.py:213` `api_mode()`, whose docstring
  says "never in Settings"), set by the `--api` distributable's `Play Sovereign.bat`
  (`tools/make_dist.py:221`). Key from `ANTHROPIC_API_KEY`, else `SOVEREIGN_API_KEY_FILE`, else
  `CLAUDE_API_KEY.txt` (`claude_bridge.py:67`). Model fixed at import: `claude-haiku-5-5`
  (`claude_bridge.py:46`).
- Settings (`game/src/ui/menu/SettingsScreen.ts`, tabs General / Graphics / Controls) has three
  local-model rows (GPU backend, performance tier, dialogue model incl. Qwen 9B trial), all
  hidden or relabelled when `/api/perf-mode` reports `llm: 'claude'`.
- Local model swaps reuse `_relaunch_model()` (`main.py:2543`): maintenance gate → drain (6 s) →
  `launch_llama` → clear. The three Settings endpoints each duplicate that block.
- Portraits: local ComfyUI + Z-Image-Turbo (`portrait_engine.py:674`, 8 steps, CFG 1); disabled
  outright in API mode (`portrait_engine.py:264`).

## 2. Traps the reads found (each one shapes the design)

| # | Trap | Where | Consequence if ignored |
|---|---|---|---|
| T1 | **`ROMANCE_MIN` is an import-time constant** (18 under Claude, 16 local) **copied by value into 16 modules** | `db/ages.py:49`; annals, bond_rules, generator, household_generator, kin_ages, lover_child, past_dealer (default arg!), physique, taste, … | A live switch cannot move the floor; a world forged at 16 keeps 16–17-year-old couples under a cloud model |
| T2 | Teardown branches on the **target** mode | `_terminate_model_proc` `main.py:2025`, `_is_claude_bridge` `:2038`, `_stop_orphan_llama` `:2076` | Cloud→Local leaves the bridge's python child holding :8080 |
| T3 | Bridge identified by `/props.model_path.startswith("claude")` | `main.py:2050-2056` | A NanoGPT model id ("google/…") reads as a stray llama-server and gets killed |
| T4 | Portrait gating cached at startup | `portrait_engine.py:248-282`, `main.py:2750` | Stale "this edition paints no portraits" after a switch |
| T5 | **Every upstream error becomes "I cannot find my words."** | `dialogue_call` `main.py:11063` → `FALLBACK_SPEECH` | Bad key / out of credit looks like a broken game; the player never learns why |
| T6 | Bridge caches key, model, prices and client as module globals | `claude_bridge.py:46,57,87,91-101` | Key/model change needs a bridge restart (fine — see §3) |
| T7 | Bridge hardcodes `thinking: {type: "disabled"}` | `claude_bridge.py:292,314` | **400 on Opus 5.5** (thinking cannot be disabled) and on **Sonnet 5.5** (needs `between_tools`) |
| T8 | No lock serialises model restarts | `set_perf_mode`/`set_dialogue_model` skip `wait_llama_boot` | A Settings change can race a cold boot or a forge model swap |
| T9 | `--api` dist ships no llama-server, no .gguf, no ComfyUI, and forces `SOVEREIGN_LLM=claude` in the .bat | `make_dist.py:197-226, 358-375, 500-503` | Picking Local on that install must say "not installed", never 500 |
| T10 | Small `max_tokens` (40 at `door_answer.py:275`, 96 at `pastime_engine.py:139`) | — | A reasoning-by-default cloud model spends the cap thinking and returns empty content |

Read wrongly by Hydrogen and **rejected**: "`import httpx2` at `claude_bridge.py:500` is a typo" —
`httpx2` 2.16.0 is installed (it ships with the anthropic SDK). Leave it.

## 3. The core decision: a provider change applies through a backend restart

The world-switch path already restarts the backend process: `world_manager.schedule_restart()`
(`world_manager.py:1077`) exits 42 and `backend/serve.py` relaunches uvicorn with the same
environment; `_bring_up_llama_body` then adopts or relaunches :8080. (Because serve.py passes the
environment through, the API build's `.bat` must stop setting `SOVEREIGN_LLM` — P6 — or it would
override the player's choice on every restart.) **A provider change uses the same
restart.** Reasons:

- It dissolves T1, T4, T6 and the import-time half of every other `api_mode()` site **without
  touching them**: on the fresh process `api_mode()` and `ROMANCE_MIN` evaluate against the new
  provider. Rewriting 17 modules' constants into runtime lookups is a large, risky diff for no
  player benefit.
- The player already knows this screen: it is the same "the realm holds its breath" wait as
  switching worlds. Expect ~5–10 s to a cloud provider, ~30–90 s back to local.
- Changing only the **model within the same provider** (Haiku → Sonnet, Gemma → DeepSeek) or the
  key restarts only the bridge child through `_relaunch_model`, not the backend. Local model
  changes stay exactly as they are today.

`api_mode()` keeps its name and meaning ("dialogue is in the cloud") but reads
`machine_settings.json["llm_provider"]` (`local` | `claude` | `nanogpt`); `SOVEREIGN_LLM`
still wins when set (probes, scenario harness, old installs). A new `llm_provider()` returns the
name; the three existing `== "claude"` checks (`db/ages.py:49`, `SettingsScreen.ts`, `/props`)
switch to "cloud" semantics.

## 4. Providers and models (the list the player sees)

`backend/llm_providers.py` (new, ~120 lines) — one table, the only place ids and prices live.
Prices are per million tokens (in / out). The "≈/hour" figures are scaled from the one Haiku
playtest (~$0.36/h unthrottled) by output price and are **estimates**; the UI shows a cost band
($ / $$ / $$$), never a promise.

**Local** — Fast (E4B), Full (26B), Deep (31B; Ultra tier). **Qwen 9B removed** from the UI and
from `MODELS` (keep the .gguf filename in `UNSHIPPED` only if a probe still names it — Hydrogen
checks first).

**Claude** (Anthropic key) — no portraits from Claude:
| Label | id | $/M | band | request shape |
|---|---|---|---|---|
| Claude Haiku 5.5 (default) | `claude-haiku-5-5` | 0.10 / 0.50 | $ | thinking disabled, effort low (today's shape) |
| Claude Sonnet 5.5 | `claude-sonnet-5-5` | 2 / 10 | $$$ | `thinking: {type:"between_tools"}`, effort low; `fallbacks:"default"` |
| Claude Opus 5.5 | `claude-opus-5-5` | 4 / 20 | $$$$ + **price warning** | omit `thinking`, effort low; `fallbacks:"default"` |

Refusal fallback (beta `server-side-fallback-2026-07-01`, `fallbacks: "default"`) on Sonnet/Opus:
a dark scene refused on one model is retried server-side instead of becoming silence. Haiku 5.5
has no server-side fallback; its refusals already map to `content_filter` (`claude_bridge.py:352`).

**NanoGPT** (NanoGPT key) — standard list (user, 11-21); Opus deliberately **not** here (≈$14/h):
| Label | id | $/M | subscription | band |
|---|---|---|---|---|
| Gemma 4 31B (default — the model the prompts were tuned on) | `google/gemma-4-31b-it` | 0.11 / 0.33 | **included** | $ |
| DeepSeek V4.1 Flash | `deepseek/deepseek-v4.1-flash-1017` | 0.10 / 0.60 | **included** | $ |
| Gemini 4 Hydrogen | `google/gemini-4-hydrogen` | 1.5 / 7.5 | top-up only | $$$ |
| Gemini 4 Argon | `google/gemini-4-argon` | 2 / 10 | top-up only | $$$ |

All four report `structured_output: true` on the live `/api/v1/models` (11-21). Use the **base**
ids, never `:thinking` variants. **Advanced → custom model id**: a free-text NanoGPT id (this is
how Opus or anything else is reached). On save, look it up in `/api/v1/models?detailed=true`:
unknown → refuse; `structured_output: false` → allow with a plain warning ("this model may
garble replies; bugs on it aren't the game's"); show its price and whether the subscription
covers it.

## 5. The bridge: one process, two upstream adapters

Rename `backend/claude_bridge.py` → `backend/cloud_bridge.py` (keep a 3-line `claude_bridge.py`
shim for old installs' .bat). Split by what Hydrogen mapped (generic vs Anthropic-specific):

- **Generic core** (kept as is): the llama-server mimic endpoints, lane classification
  (`id_slot==0` → dialogue, soul mark → soul, else background), the background token bucket, SSE
  re-emission, pre-first-token stream open, `_NO_RETRY`, usage file.
- **`/props`** adds `"bridge": "sovereign-cloud"` and `"provider"`; `_bridge_on_port` /
  `_is_claude_bridge` test that marker instead of the `"claude"` prefix (T3), and teardown always
  uses the tree-kill when the process on :8080 is the bridge, whatever the target mode (T2).
- **Anthropic adapter** = today's `_translate`/schema/caching code, plus the per-model request
  shape from §4 (fixes T7). Model and price from `llm_providers.py`, not module constants.
- **OpenAI-compatible adapter (NanoGPT)**, base `https://nano-gpt.com/api/v1`, Bearer key:
  - rewrite `model:"default"` → the chosen id;
  - strip `id_slot`, `thinking_budget_tokens`, `min_p`, `dry_*` (read `id_slot` for the lane first);
  - pass `temperature`, `frequency_penalty`, `max_tokens`, `stream`, `response_format`;
  - `json_schema` → pass through; on a 400 retry once as `json_object` and remember the schema
    name as refused (mirrors `_TOO_LARGE`). Callers already fall back on 400
    (`main.py:10709`, `door_answer.py:283`, `council_division.py:569,702`);
  - reasoning: send the lowest effort the model lists (`none` for DeepSeek, `low` for
    Hydrogen/Argon; Gemma base id has no reasoning) and floor `max_tokens` at 256 for models that
    can reason (T10) — the game reads only `content`;
  - usage: `prompt_tokens`/`completion_tokens` × that model's table price → the same usage file.
- **Errors carry a reason.** Every upstream failure is mapped to one of
  `bad_key` (401/403) · `no_credit` (402, Anthropic "credit balance", NanoGPT insufficient
  balance) · `rate_limited` (429 not our bucket) · `overloaded` (529/5xx) · `offline`
  (connection/timeout) · `model_gone` (404) and recorded as the bridge's `last_error` with a time.
  `GET /status` returns `{provider, model, last_error, session_cost}`.
- **Background budget**: `BG_PER_MIN` (default 4) scales down by cost band so Argon/Opus do not
  silently cost 20x Haiku in background lanes; dialogue is never throttled.
- **Keys** are read from `API_KEYS.json` at the install root (gitignored; nothing copies the
  install root into probe scratch, and it keeps keys out of the worlds tree and bug reports). Legacy `CLAUDE_API_KEY.txt` / env still read.
  The backend never returns a key to the client — only `…last4` and a "valid / checked at" stamp.

## 6. What the player sees

**Settings → new "Model" tab** (replaces the three rows on General; Opus builds it — UI rule):
1. **Where the voices come from**: three cards — *On this computer* / *Claude* / *NanoGPT*.
   On the API-only build the first card says "not installed in this edition" (T9), greyed, never
   an error.
2. Under the chosen card:
   - Local: the existing GPU / tier / model rows, moved here unchanged (Qwen gone).
   - Claude / NanoGPT: model picker with cost band and a one-line note ("covered by the NanoGPT
     subscription" / "pay-as-you-go only"); Opus row carries "≈$14 per hour of play — the
     dearest choice"; key field (masked) with **Check key** → `/key-check` → "✓ key works" or
     the mapped reason in plain words; **How do I get a key?** → the tutorial page (§7);
     *Advanced* (NanoGPT only) → custom model id.
   - "This session so far: ≈$0.07" from `/status` (estimate, labelled so).
3. **Apply** → if the provider changed: "Switching to NanoGPT restarts the realm (about 10
   seconds). Your game is saved." → same restart path as a world switch. State survives tab
   changes and closing Settings (today it does not — `llmBusy` is per-instance; hold it in the
   backend's `LLAMA_BOOT_STATUS` and re-read on mount).

**First run on the API-only build**: no provider configured → the start screen opens the Model
tab before the world wizard, instead of the old "paste into CLAUDE_API_KEY.txt" batch message.

**When a cloud call fails mid-game (fixes T5)**: the soul does not "speak" a canned line. The
parley shows a quiet out-of-world line in the folio bar's system style, e.g. *"The voices are
silent — NanoGPT says the balance is empty. Settings › Model."* (one per reason per 5 minutes,
cleared on the next good turn). This is UI text, not a soul's voice, so the no-canned-voice rule
holds; it is not a world-news toast either. `FALLBACK_SPEECH` stays for genuine parse failures.

## 7. The "How do I get a key?" pages

One in-game page per provider, opened from the Model tab, styled like the folio pages. The game
runs in Edge/Chrome `--app` mode with its own isolated profile (`Start Game.bat:95`,
`tools/dist_template/Play Sovereign.bat:58-61`) — not Electron — so a plain link would open in
that logged-out profile behind the fullscreen window. Each link is a button that calls
`POST /api/llm/open-url` (backend `webbrowser.open`, **allowlisted to `platform.claude.com` and
`nano-gpt.com` only**) so it opens in the player's own default browser, plus a **Copy link**
button beside it.

**Claude** — "Claude's voices are paid by the word, from credit you buy."
1. Make an account at **https://platform.claude.com/** (the developer console — separate from a
   Claude chat account).
2. Buy credit: **https://platform.claude.com/settings/billing** → *Buy credits*. A Claude Pro
   chat subscription does **not** pay for this. No free trial credit. Credit expires after a year.
3. Make a key: **https://platform.claude.com/settings/keys** → *Create key*, copy it (starts
   `sk-ant-`), paste it into Settings › Model › Claude, press *Check key*.
4. Rough cost: Haiku ≈ a few cents to tens of cents per hour; Opus several dollars per hour.
5. Portraits: Claude does not paint. (A full install with a strong graphics card still paints
   locally.)

**NanoGPT** — "One balance, many models, plus portraits."
1. Make an account at **https://nano-gpt.com/**.
2. Choose how to pay:
   - **Subscription** (https://nano-gpt.com/subscription) — covers the open models (Gemma 4 31B,
     DeepSeek) and includes daily portraits (Z-Image-Turbo is one of the included image models;
     ~100 images a day — check the page for the current price and limits).
   - **Top-up credit** (https://nano-gpt.com/balance) — pay as you go; needed for Gemini
     Hydrogen / Argon and any closed model.
3. Make a key at **https://nano-gpt.com/api** → *Create API key*; paste it into
   Settings › Model › NanoGPT; press *Check key*.
4. If you subscribe: in the key's settings → Billing, leave it on "subscription first" so the
   included models draw on the subscription before your balance.

The prices and limits on these pages are not hardcoded beyond the cost bands; the pages link out.

## 8. Portraits under NanoGPT

- Source order: NanoGPT provider → `z-image-turbo` over `POST https://nano-gpt.com/api/v1/images/generations`
  (`response_format: b64_json`, size `768*1024` or the nearest listed portrait size); else local
  ComfyUI when installed and the GPU is not blocked; else none (today's message).
- NanoGPT exposes **prompt and size only** (no seed, steps, CFG, negative prompt; prompt ≤1200
  characters). The portrait prompt builder must fit that cap; the look may drift from local —
  **A/B before it merges** (castle-look rule): 10 characters painted both ways on one page for
  the user's verdict.
- Budget: read `GET https://api.nano-gpt.com/api/subscription/v1/usage` (`limits.dailyImages`,
  used) at boot and every 50 paints; paint **on intent** (the existing portrait triggers), never a
  backlog flood; when the daily quota is spent, stop and say so in Settings ("portraits resume
  tomorrow"), unless the player ticks "also pay per portrait from my balance" (~$0.012 each).
- The painted file lands exactly where the ComfyUI path writes it, so nothing downstream changes.

## 9. Decisions (user, 11-21)

**Q1 — the romance age floor. DECIDED (user, 11-21): 18 everywhere**, local included ("removes
the 2 systems issue"). So:
- `db/ages.py:49` becomes `ROMANCE_MIN = 18` — no provider branch. The 16 importing modules
  need no change (they copy 18). T1 is gone.
- Worlds forged before this at 16: on open, if the world's meta lacks `age_floor: 18`, run the
  existing `tools/api_age_floor.py` pass once (it already does exactly this for the API
  edition's shipped worlds, `make_dist.py:634-660`) and stamp the meta. Probes on a pre-stamp
  world must expect the pass (Hydrogen lists which probes assert a 16/17-year-old romance).
- `wizard_options()` keeps reporting `romance_min` (`worlds_api.py:874`); it now always says 18.
- **Romance action gates** (user, 11-21): the chips and fences already go through
  `ages.is_romance_minor()` (`deed_menu.py:245,422,428`; `generator.py:858`), so they follow.
  But some romance/marriage paths **hardcode 16** instead of asking the floor — audit and point
  each at `ROMANCE_MIN` (never at `ADULT_AGE`, which stays 16 for knights, council, squires…):
  - `contracts.py:474,2018,2036` — a marriage contract's "minor" is `< 16`, so a 16–17-year-old
    answers a marriage offer as an adult (the wedding itself already waits for 18,
    `religion_mechanics.py:424-431`). **DECIDED (user, 11-21): the guardian answers** for anyone
    under the romance floor, exactly as for a child today — the contract's minor line becomes
    `ages.is_romance_minor()`; the betrothal holds and the wedding waits for the 18th birthday.
  - `drama_engine.py:1690,1723,3477` — drama casting `>= 16`; any affair/seduction drama must
    cast on the romance floor.
  - `court_plots.py:617` — plot actor `< 16`; check whether any plot is a seduction.
  - Stale comment `challenge.py:44,945` (says the evaluator's line is `< 16`; it reads the floor).
  Hydrogen lists every hardcoded 16/17 on a romance, marriage, intimacy or seduction path, with a
  follow-up push naming these files; I check each.

Assumptions taken (say if wrong): Claude provider never paints, but a full install still paints
locally under it (needs §11 A11's painter split — today `portrait_engine.py:265` blocks it); the
API-only build stays a separate, small download; Opus is reachable on NanoGPT only through the
custom id.

## 10. Build phases (tier per CLAUDE.md; each has a line budget + stop rule)

| P | What | Who | Budget |
|---|---|---|---|
| 0 | Hydrogen: confirm no probe/test names `qwen9b`; list every `/props` and `model_path` reader | Hydrogen | read |
| 1 | `llm_providers.py`; `api_mode()`/`llm_provider()` from machine_settings; provider-change restart via the world-switch exit; restart lock around `_relaunch_model` (T8); teardown by marker (T2, T3) | Sonnet | ≤250 |
| 2 | `cloud_bridge.py`: split, Anthropic per-model shape (T7), NanoGPT adapter, error reasons, `/status`, keys file | Sonnet (Opus agent if it fails) | ≤450 |
| 3 | Error surfacing (T5): `/api/llm/status`, reason on the chat stream's `done` event, folio-bar line | Sonnet backend + me UI | ≤150 |
| 4 | Settings "Model" tab, key check, cost line, tutorial pages, first-run routing | **me (Opus)** | ≤500 |
| 5 | NanoGPT portraits + quota + A/B page | Sonnet | ≤200 |
| 6 | Dist: drop `SOVEREIGN_LLM` from the API .bat, `API_KEYS.json` template, README, Qwen out of `MODELS` | Carbon | ≤80 |
| 7 | Age floor 18 everywhere + one-time `api_age_floor` pass on unstamped worlds at open | Sonnet | ≤80 |

**Testing** (no live smoke without the user's keys; never spend his credit unasked):
- A fake upstream server (Anthropic-shaped and OpenAI-shaped) in a new `cloud_bridge_probe.py`:
  field stripping, model rewrite, schema→json_object retry, each error code → reason, streaming,
  per-model Claude shape. Offline, free, deterministic.
- `scenario_harness` run: boot on a world copy with `llm_provider=nanogpt` against the fake
  upstream, drive a pulse, switch provider, confirm :8080 changes hands and no orphan remains.
- Per the 11-19 rule: no probe tiers and no merge until the user approves the work. tsc yes.
- Live: one short session per provider on the user's keys, only when he says so.

**Player's eye — things a tester will try that the plan must survive:** pastes the key with a
trailing space or the `Bearer ` prefix (trim both); pastes a NanoGPT key into the Claude box
(detect the `sk-ant-` shape and say so); runs out of credit mid-conversation (T5 line, the game
keeps running, no lost save); switches provider mid-parley (Apply waits for the turn, then
restarts); picks Opus and is surprised by the bill (warning + session cost); goes offline
(`offline` reason, retry quietly); subscribes but the key's billing mode is pay-as-you-go
(the tutorial step 4, and `/subscription/v1/usage` `routing.recommendedMode` shown in Settings).

---

## 11. v2 amendments (Neon plan review, 11-21 — each citation opened)

**A1 (critical) — the old provider's bridge survives the restart and is adopted.**
`schedule_restart()` exits with `os._exit(42)` and deliberately leaves the :8080 child alive
(`world_manager.py:1077-1096`); `_bring_up_llama_body` only rejects a *local* server under API
mode (`main.py:2247`). Cloud→Local and Claude↔NanoGPT would silently keep the old provider (and
keep spending on it). Fix: (a) a provider-change restart stops the :8080 child first
(`schedule_restart(stop_model=True)`), and tags `llama_runtime.json` with `provider`;
(b) `_bring_up_llama_body` always reads `/props` and kills :8080 when it doesn't match:
local wanted but `bridge == "sovereign-cloud"`, or cloud wanted but provider/model differ.
`population_engine.py:110-115` ignores a runtime record whose provider differs.

**A2 (critical) — probes and the scenario harness would inherit the player's provider.**
`machine_settings.json` is read from a hardcoded `backend/worlds/` path (`main.py:1729`,
`llama_launch.py:201`), not from the probe's scratch dir, and nothing sets `SOVEREIGN_LLM` for
probes. A dev who picks NanoGPT in Settings would make `llama_launch_probe` fail and could let a
live scenario spend real credit. Fix: `run_probes.py` (boot_master + run_job) and
`scenario_harness.build_env` set `SOVEREIGN_LLM=local` unless the caller set it;
`llm_provider()` returns `local` when `SOVEREIGN_PROBE=1` and no env override. One shared
`machine_settings_path()` used by main, llama_launch and portrait_engine.

**A3 (high) — the API-only build's first run.** `make_dist.py:197-205` swaps the NVIDIA check
for `_KEY_CHECK`, which aborts unless `CLAUDE_API_KEY.txt` holds an `sk-ant-` key — a NanoGPT
player could never start. And with no provider saved and no local files, the game would default
to a "local" that fails to boot. Fix: remove `_KEY_CHECK` and the `SOVEREIGN_LLM` line from the
API launcher (keep the NVIDIA check stripped). Add `llama_launch.local_available()` (a
llama-server.exe and a shipped .gguf exist). No saved provider + not local_available → if
`CLAUDE_API_KEY.txt` has a key, adopt `claude` (migrates existing API-edition players silently);
else provider `unconfigured`: counts as cloud (no nvidia-smi), boot status `unconfigured`, and
`/api/perf-mode` reports `local_available` and `configured` so the start screen routes to
Settings › Model.

**A4 (high) — "Check key" must not need the bridge.** The target provider's bridge isn't on
:8080 when the player is on Local, on first run, or switching providers. Fix:
`POST /api/llm/key-check {provider, model, key}` and `GET /api/llm/nanogpt/model?id=` live in the
main backend, sharing the adapters' request-shape helpers. Also `claude_bridge.py:401` (the
bridge's own key check) hardcodes `thinking: disabled` — Sonnet/Opus 5.5 would 400 there; it uses
the per-model shape too (forge's pre-check at `worlds_api.py:352` keeps calling it).

**A5 (high) — Settings goes blind during a reload.** `_maintenance_gate` 503s every route
except worlds/wizard/portraits/health/bugs/perf-llm (`main.py:245-249`), so a re-opened Settings
can't see a reload in progress. Fix: allowlist `/api/perf-mode` and `/api/llm/status`.

**A6 (high) — links: no Electron.** Applied in §7 (backend `open-url`, allowlisted, plus Copy link).

**A7 (high) — teardown gaps.** `_is_claude_bridge` matches the file name `claude_bridge.py`
(`main.py:2045`) — match `cloud_bridge.py` too and drop its `api_mode()` gate; `_stop_orphan_llama`
kills without `/T` (`main.py:2080`) and `population_engine.py:72` uses bare `terminate()` — use
the tree kill everywhere; `Start Game.bat:19-20` sweeps 8000/5173 and llama-server.exe only — add
:8080; `_launch_llama_body` walks the VRAM ladder and runs nvidia-smi on a failed cloud boot
(`main.py:2135-2184`) — one attempt, no ladder, under cloud.

**A8 (high) — the restart drops volatile state and leaves the client stranded.**
Corrected detail: `schedule_restart` *does* run `_pre_exit_callbacks`, but **not**
`run_pre_save_hooks()` (a quit does, `world_manager.py:1028`) — so scene company and sightings
snapshots are lost. **That is an existing bug on every world switch too**; fix it in
`schedule_restart` (benefits both). Open parley/council/moot state is in-memory and ends with
the process. Fix: Apply refuses (409, plain words) while a world forge runs; the confirmation
says honestly "any open conversation will close"; the client captures `boot_id`, waits for a new
one and reloads into the world, reusing the existing pattern (`SavesScreen.ts:172-215`,
`MenuManager.ts:82,220-255`).

**A9 (high) — NanoGPT adapter.** (1) Build the upstream body from an **allowlist** (model,
messages, temperature, max_tokens, stream, response_format, frequency_penalty) — `prompt_editor_api.py:251`
sends a literal `"extra_body"` key a denylist would forward. (2) Add
`stream_options: {include_usage: true}` on streams, or streamed dialogue costs read $0.
(3) Some callers read `reasoning_content` (`council_division.py:577`, `door_answer.py:294`,
`player_api.py:3489`, `population_engine.py:4805`, `main.py:2522`) — pass it through when present.
For models that reason, `max_tokens + 512` headroom, not a 256 floor. (4) Normalise `const`
schemas as the Claude path does (`claude_bridge.py:107-129`) and strip code fences from
non-streamed JSON replies (`:454-457`). (5) The Span second lane pins background calls to the
dialogue slot (`main.py:2678-2681`), so the bridge counts them as dialogue and the background
budget never applies — under cloud, don't repin.

**A10 (high) — silence outside the parley.** On a bad key or empty balance, council votes go
silent (`main.py:21831-21845`), doors sound empty (`door_answer.py:302-304`), the herald drops
announcements, arrivals stay thin, the intro chronicle falls back to a template, idle scenes go
mute. Fix: the bridge keeps a monotonic `error_seq` + reason; the backend piggybacks the latest
on `/api/idle/pulse` (which every client polls) and on the parley/council/moot/swearing/door
responses; the client shows the one quiet system line (§6) wherever the player is.
`dialogue_call` (`main.py:11063`) separates upstream errors from parse errors, so a bad key never
becomes "I cannot find my words." in the history. The "Claude"/"local llama-server" strings in
`worlds_api.py:356,359`, `prompt_editor_api.py:273,280`, `llm_meter_api.py:62`,
`main.py:2886,2903,2946,3003` become provider-neutral.

**A11 (high) — portraits.** `portrait_engine.py:264-265` blocks painting whenever `api_mode()`.
Replace with `painter_kind()` → `nanogpt` | `comfy` (ComfyUI installed and GPU not Vulkan —
**regardless** of the dialogue provider, so Claude on a full install still paints) | `none`.
`drain()` (`portrait_engine.py:730-785`) stops and restarts the model to free VRAM — skip that
under cloud (the bridge uses no VRAM). The forge's `paint_cast` → `prewarm` / `kill_llama_anywhere`
/ `start_comfy` (`population_engine.py:7324-7335`, `portrait_engine.py:840-885`) branch on the
painter. Twins: NanoGPT has no seed, so copy the anchor twin's painted file. The 1200-char cap:
trim the middle clothing/detail clauses, never the framing tail (`db/portrait.py:1189-1212`).
Top-up-only accounts: distinguish "no subscription" (pay per image, say the price) from "today's
quota spent".

**A12 (medium) — the lock.** Wrap `launch_llama()`, `stop_llama()` and `_bring_up_llama`'s
adopt-or-launch section in one lifecycle lock; route the three Settings endpoints and cloud
model/key switches through one locked helper (extending `_relaunch_model`).

**A13 (medium) — Qwen removal.** Add `"qwen9b": "e4b"` to `LEGACY_MODELS` (`llama_launch.py:151`)
or 8 GB players with Qwen saved fall onto the slow 26B; keep the file in `UNSHIPPED`; update
`llama_launch_probe.py` and `DialogueModelId` in `game/src/core/settings.ts`.

**A14 (medium) — the restart test.** `scenario_harness` treats exit 42 as fatal
(`scenario_harness.py:345-349`): the scenario asserts the first server exits 42, boots a second
on the same world copy, and checks :8080 changed hands; it skips if :8080 is held by something
else (the dev's own llama-server).

### Revised phases (supersedes §10's table; budgets are lines of diff)

| P | What | Who | Budget |
|---|---|---|---|
| 0 | Hydrogen reads: hardcoded romance 16/17s (§9), `/props` readers, probes naming qwen9b | Hydrogen | read |
| 1 | Provider setting + `llm_provider()` + `local_available` / `unconfigured` (A3) + probe isolation (A2) + shared settings path | Sonnet | ≤220 |
| 2 | Restart: `stop_model`, `run_pre_save_hooks` fix, `/props` validation + runtime tag (A1), teardown (A7), lifecycle lock (A12), forge 409 (A8) | Sonnet | ≤300 |
| 3 | `cloud_bridge.py`: split, per-model Claude shape incl. key check (T7, A4), NanoGPT adapter (A9), error seq, `/status` | Sonnet → Opus agent if it fails | ≤550 |
| 4 | Backend `/api/llm/*` (key-check, model lookup, status, open-url) + gate allowlist (A5) + error piggyback (A10 backend) + `dialogue_call` split | Sonnet | ≤280 |
| 5 | UI: Model tab, key check, cost line, tutorial pages, first-run routing, boot_id reload (A8), the quiet system line everywhere (A10) | **me (Opus)** | ≤600 |
| 6 | Portraits: `painter_kind` + NanoGPT painter + quota + twins + trim (A11); A/B page | Sonnet | ≤280 |
| 7 | Age floor 18 + guardian rule + one-time world pass + hardcoded-16 audit fixes | Sonnet | ≤150 |
| 8 | Dist + launchers + Qwen (A3, A7 bat sweep, A13) | Carbon | ≤100 |

Each phase audited against its diff; Neon + Carbon on the finished diff; tsc in the main checkout;
the fake-upstream probe and the A14 scenario run by me. No probe tiers, no merge until the user
approves (11-19 rule).

---

## 12. The `/api/llm/*` contract (P4 builds the backend, P5 the client; both follow this exactly)

All JSON. `<row>` = a model row from `llm_providers` (id, label, band, warn, note, subscription?,
in, out). Keys never leave the backend; only `key_hint` ("...ab12" / "set" / "").

| Route | Request | Response |
|---|---|---|
| `GET /api/llm/state` | — | `{provider, configured, local_available, models: {claude: [<row>], nanogpt: [<row>]}, chosen_model: {claude, nanogpt}, custom_nanogpt: <row>\|null, key_hint: {claude, nanogpt}, boot_status, session_cost, last_error}` |
| `POST /api/llm/key` | `{provider, key}` | `{ok: true, key_hint}`; 400 `detail` = `llm_providers.key_shape_problem` text |
| `POST /api/llm/key-check` | `{provider, model, key?}` (key omitted → the stored one) | `{ok, reason, message}` — reason ∈ bad_key, no_credit, rate_limited, overloaded, offline, model_gone, or "" |
| `GET /api/llm/nanogpt/model?id=` | — | `{ok: true, row}` (row from `custom_nanogpt_model`, incl. `structured_output`, `warn`) or `{ok: false, message}` |
| `POST /api/llm/apply` | `{provider, model}` | provider unchanged + cloud → bridge relaunched in-process: `{restart: false}`; provider changed → saved, `schedule_restart(stop_model=True)`: `{restart: true}`; 409 `detail` while a world forge runs |
| `POST /api/llm/open-url` | `{url}` | `{ok: true}`; 400 unless host ∈ `llm_providers.LINK_HOSTS` and scheme https |
| `GET /api/llm/status` | — | the bridge's `/status` passed through (`{provider, model, last_error, session_cost, calls, throttled}`), or `{provider: "local"}` |
| `GET /api/llm/sub-usage` | — | NanoGPT only: `{subscribed: bool, images_left: int\|null, recommended_mode}` from `/subscription/v1/usage`, cached 60 s |

`/api/llm/status` and `/api/llm/state` and `/api/perf-mode` bypass `_maintenance_gate` (A5).
`/api/chat/stream`'s final event gains `llm_error: {seq, reason, message}` when the turn failed
upstream. The client polls `/api/llm/status` every 10 s while a cloud provider is active and shows
the quiet line on a NEW `last_error.seq` (A10) — no per-endpoint piggyback needed.
