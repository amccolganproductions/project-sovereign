# People in the game: the interface between the server, the bake worker and the client

First cut (2026-11-14). Three builders work from this file; none may change it. Where the
integration plan (`logs/people-game/PLAN.md`, draft 2) is richer, this file is the cut being built.

## What is simplified in the first cut (and owed later)
- (Closed 11-14: the cache key is GEOMETRY only and colour is a palette sent with the payload; a dye
  change is instant. See "Payloads" and "The key".)
- No bake during world-gen. Bodies bake when the server first sends a met soul (or the player).
- The client learns that a body became ready by polling a status endpoint, not by the idle pulse.
- No decimation, no far LOD.

## Files on disk
`<world_dir>/bodies/<cid>/<key>.glb`: one PACKED figure (below). `world_dir` = `db.world_paths.world_dir()`.
`<world_dir>/bodies/_jobs/<key>.json`: a job waiting for the worker.
`<world_dir>/bodies/_failed/<key>.json`: `{"cid", "key", "error"}`: the worker gave up on this key.

`cid` matches `^[0-9A-Za-z_-]{8,64}$`. `key` is 16 lowercase hex characters.

## The job file (server writes, worker reads and deletes)
```json
{"cid": "...", "key": "0123456789abcdef", "priority": 2, "out": "<absolute path of the .glb to write>",
 "snapshot": {"cid", "name", "gender", "age", "shown_age", "roles", "is_noble", "physical_traits",
              "physique": {...the parsed Character.physique sheet...},
              "outfit": {"worn": {...Character.outfit["worn"] as stored...}},
              "station", "band", "religion_id", "titles"}}
```
`snapshot` has exactly the keys `spikes/mannequin/gamemap/adapter.py adapt(snap)` reads (the same shape
as an entry of `out/gamemap/snapshots.json`). `priority`: 0 the player, 1 a soul in the room the player
is in, 2 any other met soul. The worker takes the lowest priority number first, then the oldest file.
The server writes a job atomically (write `<key>.json.tmp`, then rename) and never rewrites an
existing job except to lower its priority number.

## The worker (Anny environment, N processes, started by the server)
Several workers share one `bodies` folder (`SOVEREIGN_BODY_WORKERS`, 2 threads each). A worker claims a
job by creating `_jobs/_claimed/<key>.json` (O_EXCL, its pid inside); the job file itself stays in
`_jobs` until the bake is done, so the server's "does a job exist" logic is unchanged. Workers skip
claimed jobs; a starting worker deletes claims whose pid is dead. Each worker's scratch is
`_work/w<pid>/`; the garment bindings (`_work/garments/`) and the solve cache (`_work/solve_cache/`)
are shared and written tmp + rename.

`<anny python> spikes/mannequin/gamemap/bake_worker.py --bodies <world_dir>/bodies`
Loops: pick a job, solve the body, dress it through `adapter.adapt`, pack it to one primitive
(`shipasset/pack.py`), write `out` atomically (`.tmp` then rename), delete the job. On an exception:
write `_failed/<key>.json`, delete the job, carry on. Exits when the file `<bodies>/_stop` appears or
its parent process is gone. Prints one line per job to stdout (the server sends it to a log file).

## The packed figure file
A glTF binary with ONE mesh, ONE primitive, material `person`. Attributes POSITION, NORMAL, JOINTS_0,
WEIGHTS_0, COLOR_0 only. COLOR_0: R leg-fade mask, G baked ambient occlusion, B 0 body / 0.5 trim /
1 cloth, A = part index / 255. 21, 25 or 26 joints (the first 21 are the body; the rest are cloth
helper joints the client places each frame by rule). File-level extras (root, mirrored on asset, scene
and the mesh node): everything a dressed file carries (`cid`, `name`, `joints`, `rest`, `cloth`, ...)
plus `"packed": 1` and `"parts": [{"index", "name", "extras": {garment, slot, hex, dye2_hex?, trim_hex?,
lining_hex?, fabric, pattern, ...}, "vertices", "triangles"}]`. Part 0 is the body.

## Payloads (server to client)
Wherever a soul entry carries `figure`, it also carries
`"body": {"key": "<16 hex>", "ready": true|false, "palette": {...}}` when the soul is MET by the player (or
is the player) and the bake service is on, else `"body": null`. Never for an unmet soul: an unmet soul
stays a ghost.

`palette` is `{"<garment>": {"hex": "#rrggbb", "dye2_hex": "#rrggbb"|null, "trim_hex": ...|null,
"lining_hex": ...|null, "fabric": "<name>"|null, "pattern": "plain"|"mi_parti"}, ...}`, where `<garment>`
is EXACTLY the string in the packed file's `parts[i].extras.garment` of that part (a piece id such as
`cotehardie`, `buckle_belt`, `coif`). The client paints each named part from the palette, and a part the
palette does not name (the body, `hair:*`, `beard:*`) keeps the colours baked into the file. An OLD file
with a NEW palette therefore looks right; a payload with NO `palette` key (the server could not compute
one) is painted from the file, as before. The palette is always the CURRENT outfit's; the file's baked
colours are whatever the outfit was when it was baked.

## The key (server only)
`key` = first 16 hex of SHA-1 over `BAKE_VERSION` (9), the body fields (gender, shown age // 2 and
adulthood, physique sheet, physical traits, station, band, religion, is_noble, roles, titles, a Homely/Hideous soul's dealt `face_flaws`) and
`adapter.adapt(snapshot)["mapped_pieces"]` (each piece id + params, sorted: the SHAPE of the dressed
figure, hair and beard style included). NOT in it, so a change of any of them keeps the key, the file and
`ready`, writes no job, and only changes the palette: every garment's `dye`, `dye2`, `trim` and fabric, the
mi-parti `pattern`, and the trim / lining colours the adapter derives from them. (Hair colour is in the
physique sheet and stays in the key.) Where the adapter cannot be imported or raises, the key falls back
to the whole worn set and the payload carries no `palette`.

The worker bakes ONE PART PER PIECE (it does not merge small accessories by colour signature), so every
piece can be painted by its own palette entry and the shape never depends on colour. Fewer than 255 parts
(the part index is `COLOR_0.A * 255`).

## Endpoints
- `GET /api/body/{cid}/{key}` -> the `.glb` (`model/gltf-binary`), 404 if absent, 400 on a bad id or key.
  A key never changes its content, so the response may be cached for ever.
- `GET /api/body/status?ids=<cid>,<cid>,...` (at most 64 ids) ->
  `{"bodies": {"<cid>": {"key": "...", "ready": true|false, "palette": {...}} | null, ...}}`. `null` = no body will come
  (service off, or the soul is not met). Asking raises that soul's job to priority 1.

## Client rules
- `body.ready` -> fetch and show the person. Not ready -> stay a ghost and ask `/api/body/status` every
  4 seconds for the pending ids on screen; when ready, change in place.
- A palette change with the SAME key (a re-dye) repaints the existing mesh at once: nothing to fetch.
- A soul whose key changed (new clothes) keeps the OLD mesh until the new one is ready. Never back to a
  ghost once a person, except when the setting is turned off.
- `body: null` or the setting off -> the ghost, exactly as today.

## When the service is off (every payload says `body: null`)
`SOVEREIGN_BODIES=0`; or `SOVEREIGN_NO_LLM=1`; or `SOVEREIGN_PROBE=1`; or the Anny Python is missing
(`SOVEREIGN_ANNY_PY`, default `%USERPROFILE%\Documents\sovereign-envs\anny\Scripts\python.exe`); or
`spikes/mannequin/gamemap/bake_worker.py` is missing; or the world has no folder (legacy mode).
