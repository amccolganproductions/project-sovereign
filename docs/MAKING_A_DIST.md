# Making a distributable (the recipe)

Everything runs from the MAIN checkout (`C:\Users\afoot\Documents\Project Sovereign`), not a worktree:
a worktree has no `.venv` and no `node_modules`. Use PowerShell. Logs go to `logs\tutorials\` and
`logs\dist\` (git-ignored). Quote every path; the repo path has a space.

## Before you start
- Close the game (Stop Game.bat). Ports 8000 / 8080 / 8188 must be free; every script aborts if not.
  Check for stray backends too: `Get-NetTCPConnection -LocalPort 8000,8080 -State Listen`.
- E: plugged in (the zip goes there). Disk: the folder is ~35 GB on C:, the zip ~35 GB on E:.
- The 31B model is present (the bake needs the `ultra` tier). It is never shipped; make_dist skips it.
- Keep the PC awake for the whole run (it sleeps after ~3 h and silently freezes everything):
  `Start-Process powershell -WindowStyle Hidden -ArgumentList '-File','"<repo>\tools\keep_awake.ps1"'`
  (stops after 8 h, or when `<repo>\logs\stop_awake.txt` appears; `-Hours` to change).
- Do not run probes or sims at the same time as a bake (memory pressure: commit, not RAM).
- Look for stray bake workers and forge leftovers from old sessions and kill them (`taskkill /PID <id> /T /F`):
  `Get-CimInstance Win32_Process -Filter "Name='python.exe'" | ? { $_.CommandLine -like '*bake_worker*' -or $_.CommandLine -like '*population_engine*' }`.
  Nothing may listen on :8188 either (an orphan ComfyUI from a cut-short forge).
- **Watch progress by reading the log now and then (`Get-Content <log> -Tail 5`), never with `tail -F`
  or a Monitor that holds the file open.** On 12-09 a `tail -F` on `forge_progress.log` made the script's
  own log write fail and `ErrorActionPreference=Stop` killed the forge mid-world. The scripts now retry
  a locked log write, but don't lean on it. Best of all: wait for the background job to end and read the log then.

## A. Re-forge and bake the tutorial worlds (skip if the shelf templates are still good)
**You do NOT need to rebuild `tutoria` / `tutrix` for code, UI, model-downloader, or doc releases.**
Only re-forge and re-bake when worldgen, estates, the castle, or ruler secrets changed. Files live in `tools\tutorial_worlds\`.
1. Edit `params_tutoria.json` / `params_tutrix.json` if the worlds should differ (`make_params.py` made them).
2. Forge: `powershell -File tools\tutorial_worlds\forge.ps1 -Names tutoria,tutrix`
   Backs up the old shelf to `Documents\sovereign-world-backups\tutorials-<date>-before-reforge`, boots a
   backend, forges each world (minutes to an hour), then QUITS the backend and prints `ports left: []`.
   World ids land in `logs\tutorials\wid_<name>.txt`. If it prints WARNING about a listening port, stop it.
3. Bake each world (31B; roughly 1-3 hours a world, figures ~1/min/worker):
   `powershell -File tools\tutorial_worlds\bake.ps1 -Wid <wid> -Name tutoria` (then `tutrix`).
   It points `active_world.json` at the world, boots with `SOVEREIGN_TEMPLATE_PREBAKE=1`, forces `ultra`,
   loops succession/prepare, carves figures for `template_cast.json`, quits, puts `machine_settings.json`
   and `active_world.json` back byte-for-byte (also on error or Ctrl+C), then paints offline.
   Read the end of `logs\tutorials\bake_<name>.log`. Check:
   - `figures: N ready of N met` (all ready; "no progress for 10 minutes" means some were not carved);
   - `wal left: False`;
   - `paint exit 0; faces on disk: ~70-130` (Tutoria ~74, Tutrix ~129 last time);
   - the sheets written: the last `pass ... finished` line shows nothing unwritten;
   - the last line says `BAKE DONE`. `BAKE INCOMPLETE` (exit 2) means figure jobs are still in `bodies\_jobs`
     or `bodies\_failed`: do NOT shelve; bake them or re-run (11-22: tutoria shipped a page with no body).
     `build_dist.ps1` refuses such a template anyway.
   A WAL left behind: `backend\.venv\Scripts\python.exe tools\fold_wal.py "<world dir>"`.
4. Shelve: `backend\.venv\Scripts\python.exe tools\tutorial_worlds\shelve.py --pair tutoria=<wid> --pair tutrix=<wid>`
   Refuses a WAL. Writes `backend\tutorials\<id>` (blurbs from `blurbs.json`) and moves the forged worlds
   to `Documents\sovereign-world-backups\tutorials-<date>-forged` so they leave the player's Load World list.
5. A second figure pass on a shelved template: `tools\tutorial_worlds\unshelve.py --template tutoria --wid <new id> [--cast <template_cast.json>]`,
   then bake.ps1 and shelve.py again.

## B. README
If the game changed, update `tools\dist_template\README.txt` (the player's guide: plain, non-technical).

## C. Build
Pick the edition you are building (all three ship `LICENSE`, `TRADEMARK.md`, `THIRD_PARTY_LICENSES.txt`, and `bug_dropbox.json` if present at the repo root, and automatically exclude dev probes/tests and `prompt_editor_api`):

1. **Unbundled Local Edition for itch.io (`-NoGguf`, ~24 GB — fits `butler`'s 30 GB cap!):**
   Players download Fast (E4B ~4 GB) / Full (26B ~14 GB) / Ultra (31B ~16 GB) in 1 click on first launch.
   `powershell -File tools\build_dist.ps1 -Out "C:\Users\afoot\Documents\Sovereign-local-N" -NoGguf -SkipZip`
2. **Cloud API Edition (`-Api`, ~7 GB — for ordinary PCs without an 8+ GB GPU):**
   No local llama, no ComfyUI, no Python 3.12; includes baked tutorials + 3D figure baker; uses player's Claude or NanoGPT key.
   `powershell -File tools\build_dist.ps1 -Out "C:\Users\afoot\Documents\Sovereign-api-N" -Api -SkipZip`
3. **Monolithic Bundled Local Edition (USB / offline hand-off, ~41 GB — bundles 26B + E4B GGUFs):**
   `powershell -File tools\build_dist.ps1 -Out "C:\Users\afoot\Documents\Sovereign-dist-N" -Zip "E:\Sovereign-dist-N.zip"`

Steps: refuse if :8000 listens; `VITE_SOVEREIGN_DIST=1 vite build`; `make_dist.py --tutorial tutoria --tutorial tutrix` (+ `--no-gguf` or `--api`);
`dist_smoke.ps1` (+ `-NoGguf` or `-Api`); `dist_clean.py`; optional `zip_dist.py`. It stops at the first failure with a message.
Switches: `-NoGguf` and `-Api` (mutually exclusive), `-SkipSmoke`, `-SkipZip`, `-Force` (only for a folder you just made). Number N past the newest dist.
Times: make_dist a few minutes, smoke ~5–15 min (faster on `-Api`/`-NoGguf`), zip ~6 min plus the file count.
Run the stages alone if needed: `tools\dist_smoke.ps1 -Dist <folder> [-NoGguf | -Api]`, `tools\dist_clean.py --dist <folder>`.

## D. What the smoke must show (`logs\dist\smoke_<name>.log`; the script exits 1 with FAIL lines otherwise)
- `LICENSE` and `THIRD_PARTY_LICENSES.txt` present in dist root.
- `fixup:` mentions anny; `comfy quick test exit=0`, the only import failure is `nodes_glsl` (skipped on `-Api`).
- `boot: model=ready` (bundled) or `model=unconfigured` (`-NoGguf` / `-Api`), never `booting`.
- `index.html 200` and `prompt-editor/systems: HTTP 404` (dev workbench disabled in dist).
- `intimacy: {"saved":"fade","locked":true,...}`: fade locked.
- Bundled: `llama-server: <dist folder>\...` (runs from inside the dist).
- `-NoGguf`: `llm/state: provider=unconfigured runtime=True models=e4b,26b,31b`.
- `-Api`: `llm/state: provider=unconfigured runtime=False`.
- `tutorial: tutoria '...' blurb=True` and `tutorial: tutrix '...' blurb=True`.
- `model tab:` JSON with `closedVisible:false, openVisible:true, closedAgainVisible:false` (Advanced toggles);
  pictures in `logs\dist\<name>_shots\` (look at them).
- Bundled & `-NoGguf`: `active: tutoria-... intro_pending=True`, `faces: shown N, hidden M`, dossier portraits ready, and `figures of N met: ready N` (all ready; if "waiting" never drops, the baker kit is missing).
- `ports after stop: []` and `dist bake workers left: 0`.
Then `dist_clean.py` prints its removals (including `install_id.txt` and `backend\models\*.part`) and `wal: False` for both tutorials.

## E. Hand-off (USB / itch.io `butler push`)
- **USB zip:** `E:\Sovereign-dist-N.zip` (stored zip64, one folder inside). Delete older/broken zips on E:. On the other PC extract it ONCE to a local drive (copying 30,000 small files off USB is the slow part), then run `Play Sovereign.bat`.
- **itch.io (`butler push` — delta-patches updates automatically; no zip needed!):**
  ```powershell
  butler push "C:\Users\afoot\Documents\Sovereign-local-N" <itch-user>/project-sovereign:windows-local --userversion 0.1.0
  butler push "C:\Users\afoot\Documents\Sovereign-api-N"   <itch-user>/project-sovereign:windows-api   --userversion 0.1.0
  ```
  See [docs/PUBLIC_LAUNCH_GUIDE.md](PUBLIC_LAUNCH_GUIDE.md) for the complete first-time setup walkthrough (Cloudflare bug drop-box, GitHub OSS repo, itch.io page, and `butler`).
- Keep `Documents\sovereign-world-backups\tutorials-*` until the user has played the new build.

## Traps we already hit
- Test the LOCAL model through a world switch (start screen -> Tutorial Worlds -> Begin), not only a fresh
  boot into a world: dist-8 lost every dossier portrait that way (free VRAM measured with the shared model
  still loaded read the 32 GB card as 'low' and switched portraits off; fixed 11-22). The smoke's dossier
  check should be made AFTER such a switch.
- Claude Code kills background jobs when the PC runs critically low on memory (twice on 11-22, both times in
  the figure pass with the 31B loaded and up to 8 bake workers). bake.ps1 now uses 2 workers and drops the
  model to `performance` before carving. If a run is killed anyway: restore `backend\worlds\active_world.json`
  and `machine_settings.json` from `logs\tutorials\*.user.json`, fold the world with `tools\fold_wal.py`, and
  resume from the step that stopped. Starting Claude Code with CLAUDE_CODE_DISABLE_BG_SHELL_PRESSURE_REAP=1
  turns the killing off.
- `powershell -File x.ps1 -Names a,b` passes ONE string "a,b" (forge.ps1 splits it now). In a script with
  `[Parameter(Mandatory)]`, PS 5.1 leaves `$PSScriptRoot` empty inside the param() defaults (the root is
  found after param() now).
- **A forge that dies mid-world leaves its children running** (12-09): `/api/quit` stops serve.py, but the
  world builder (`db\population_engine.py`) and the ComfyUI it started on :8188 live on and keep writing the
  half-made world. forge.ps1's `finally` now kills any `population_engine` and waits for :8188 too. If a forge
  is killed from OUTSIDE (Ctrl+C, a stopped job) that `finally` may not run: before relaunching, kill those
  processes by hand (see "Before you start"), then MOVE the half-made `backend\worlds\<name>-<id>` folder to
  `Documents\sovereign-world-backups\tutorials-<date>-aborted` (a moved folder fails on a locked file - that
  means a child is still alive). Relaunching onto live orphans starts a second ComfyUI fight on :8188.
- **Launch long jobs HIDDEN** (12-09): a bake or paint started in a visible console shows an empty window
  (output goes to the log), and closing that "empty" box kills the job mid-paint. Use
  `powershell -WindowStyle Hidden -File ...`, or for WMI `Win32_Process.Create` pass a `Win32_ProcessStartup`
  with `ShowWindow = 0`. A painter cut short is resumable: `paint_world.py --world <wid> --cast <template_cast.json>`
  skips faces already on disk (`--dry-run` first shows what is left).
- Two forges back to back: the backend answers 409 "A world is already being forged" for a few seconds after
  the first reports ready (forge.ps1 waits and retries).
- A stray backend on :8000 holds the PLAYER's world; the next step's own server fails to bind and its HTTP calls
  write into the player's world (11-22: 17 sheets into Ravenshold). Every script now aborts on a busy port, and forge.ps1 quits its backend.
- PowerShell 5.1 with `ErrorActionPreference=Stop` dies on a native tool's stderr (OpenCV warning in paint_world.py):
  call such tools through `cmd /c` or check exit codes (build_dist.ps1 does).
- Quote paths with spaces; call `Stop Sovereign.bat` through `cmd /c` from PowerShell, never from Git Bash.
- A worktree has no `node_modules` or `.venv`; build and boot from the main checkout. Playwright shots take the main checkout's path.
- The client skips the start screen under `navigator.webdriver`; the shots script hides it with `addInitScript`.
- Figures need `spikes/mannequin` (including the git-IGNORED `out/ship_bake` kit), `runtime/anny` and `runtime/anny-cache`
  (2.6 GB). `ANNY_CACHE_DIR` defaults to a dev-PC path in `common.py`; body_bake sets it beside the venv; the smoke removes it from the env to prove that. dist-7 had none: every soul a wisp.
- `lover_child_probe` and `appearance_probe` flake under `-j`; one red is not proof.
- Never `--force` onto an old folder (it writes over leftovers); build into a fresh one.
- The Kuzu WAL is the save state: shelve refuses a WAL; a killed backend needs `tools\fold_wal.py`.
- Write `machine_settings.json` from Python, never PowerShell `Set-Content` (a BOM reads as empty).
- Keep the PC awake; do not overlap a bake with probes or sims; kill stray bake workers from old sessions first.
- A smoke test writes into the dist (worlds, logs, active_world.json, bugs/): always run `dist_clean.py` before zipping.
