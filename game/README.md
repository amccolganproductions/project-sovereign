# Project Sovereign — Game Client

Babylon.js (TypeScript) frontend for Project Sovereign. The Python backend in
`../backend` is the game's brain (KuzuDB world graph + local Gemma via
llama-server); this client is deliberately slim so the LLM keeps the VRAM.

## Commands

| Command            | What it does                                              |
| ------------------ | --------------------------------------------------------- |
| `npm run dev`      | Vite dev server (hot reload) at http://localhost:5173     |
| `npm run see`      | Playwright walk of all tiers → screenshots/stats/logs in `test/out/` |
| `npm run electron` | Desktop shell (loads the dev server; `SOVEREIGN_LOAD_DIST=1` for the build) |
| `npm run build`    | Typecheck + production bundle to `dist/`                  |
| `npm run typecheck`| TypeScript check only                                     |

## In-game

- **Camera**: left-drag / WASD / edge-scroll pan · wheel zoom (toward cursor) ·
  right-drag or Q/E rotate · Home resets. Pitch follows zoom (CK3-style).
- **Map modes** (overworld): Terrain / Kingdoms / Duchies / Counties chips
  bottom-right, or keys **1–4**.
- **Descend**: click settlements/castles/wilderness buildings. **Escape** surfaces.
- **Interiors**: click a floor to walk between rooms, click a wisp to talk
  (needs the LLM backend), PgUp/PgDn switch floors. **End Turn** advances the
  world (schedules, journeys, one idle-AI act); **Satchel** opens your things.
- **F3** — perf HUD (fps, draw calls, tris, texture VRAM vs. budget)
- **Ctrl+I** — Babylon Inspector (dev only, lazy-loaded)
- `window.__sovereign` — debug/automation API: `tier()`, `goto()`, `stats()`,
  `camera()`, `mapMode()`, `view()`, `probe()`, `tick()`, `meshes()`,
  `textures()`. This is the contract the Playwright harness drives.

## Backend modes

- World-shell dev (fast, no model): `SOVEREIGN_NO_LLM=1` — what
  `npm run see` boots automatically.
- Full game (dialogue, idle AI): run `backend` without the flag; llama-server
  loads Gemma on :8080. Then `$env:LLM='1'; npx playwright test dialogue`
  runs a real end-to-end conversation.
- M5 (Steam) is deliberately deferred: Electron shell exists (`npm run
  electron`); `electron-builder` + `steamworks.js` wiring needs an app id and
  a supervised overlay test.

## Layout

```
electron/   desktop shell (main + preload)
src/
  core/     engine bootstrap, scene manager (30fps cap), perf HUD, camera, debug API
  tiers/    Overworld / County / Settlement / Interior scenes
  render/   palette + stylized materials (toon pass lands later)
  net/      BackendAPI — fetch/SSE to the FastAPI backend
  ui/       DOM overlay: banner, veil; narration + cards arrive in M2
  style/    regal theme (Cinzel, parchment/wood/gold)
test/       Playwright observability harness → test/out/
```

## Doctrine (do not regress)

- 30 FPS cap; gameplay always renders (wisps keep frozen ticks alive) —
  on-demand rendering is for menus only.
- Thin instances for anything repeated; few materials; small textures.
- Budget: the whole client peaks at about **1 GB of VRAM** in any tier —
  textures, render targets, geometry and overhead together — and < ~1.5 GB
  RAM; <= 400 draw calls. The perf HUD turns red past it. "Best looking for
  low VRAM cost": small procedural textures WITH mips (and `selfHealMips`),
  thin instances, no heavy post stack (no SSAO, no DefaultRenderingPipeline).
